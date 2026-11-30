"""Small stochastic dual dynamic programming (SDDP) solver for a NEWAVE-style hydrothermal model, on HiGHS (highspy).

One linear problem per month with B representative-day load blocks (durations w_b, sum 1): aggregated equivalent
reservoirs (monthly water balance, turbining per block), thermal plants, submarkets with per-block interchange and
group limits, deficit, and daily-cycling batteries per submarket (charge/discharge per block, a day's discharge <=
efficiency x its charge and <= the energy capacity). State = stored energy and the standardised inflow of the
previous month (periodic AR(1)); uncertainty = a fixed set of inflow openings per stage (historical residual
vectors, so the REEs stay correlated); risk measure = (1 - lambda) E + lambda CVaR_alpha (NEWAVE's CVaR mix);
Benders cuts on the cost-to-go built in the backward pass. With p["nw"] (NEWAVE REE functions of the stored energy at
the start of the month: controllable-energy correction, GHmax, minimum-outflow energy, evaporation; run-of-river loss
lines) the functions are constants of each solve and their derivatives are added to the cut gradients.
"""
import math
import time

import highspy
import numpy as np

INF = highspy.kHighsInf


class Stage:
    """LP of one month. Column groups are recorded in self.col (name -> index array)."""

    def __init__(self, p, t):
        self.p, self.t = p, t
        R, J, K, F, B = p["n_ree"], p["n_th"], p["n_sub"], p["n_flow"], p["B"]
        self.R, self.J, self.K, self.F, self.B = R, J, K, F, B
        m = p["month"][t]
        w = np.asarray(p["w"])
        cost = p["discount"][t] * p["hours"][t] / 1e6          # R$/MWh x MWmed -> million R$ (discounted)
        self.cost, self.w = cost, w
        lb, ub, c = [], [], []
        self.col = {}

        def add(name, shape, lo, hi, cc):
            n = int(np.prod(shape))
            idx = np.arange(len(lb), len(lb) + n).reshape(shape)
            lb.extend(np.broadcast_to(lo, shape).ravel().tolist())
            ub.extend(np.broadcast_to(hi, shape).ravel().tolist())
            c.extend(np.broadcast_to(cc, shape).ravel().tolist())
            self.col[name] = idx

        add("s", (R,), 0.0, np.asarray(p["smax"], float), 0.0)
        add("z", (R,), -INF, INF, 0.0)
        add("v", (R,), 0.0, INF, 0.0)
        add("u", (R,), 0.0, INF, p["slack_cost"] * cost)
        add("fio", (R,), 0.0, INF, 0.0)                         # run-of-river inflow used in the month
        add("uf", (R,), 0.0, INF, p["slack_cost"] * cost)       # slack: negative sampled run-of-river inflow
        vmin = np.asarray(p["vmin"][t], float)                  # VminOp (MWmonth), NaN = no curve
        add("viol", (R,), 0.0, np.where(np.isnan(vmin), 0.0, INF), p["vmin_cost"] * cost)
        ghmax = np.asarray(p["ghmax"][t], float)                # static upper bound (maximum storage)
        nwf = p.get("nw")                                       # NEWAVE storage functions (ree_energy), or None
        self.nwf = nwf
        add("evs", (R,), 0.0, INF if nwf is not None else 0.0,
            (nwf["evmin_cost"] if nwf is not None else 0.0) * cost)   # minimum-outflow energy not met
        add("g", (R, B), 0.0, np.repeat(ghmax[:, None], B, 1), 0.0)
        gmax = np.asarray(p["gmax"][t], float)
        gmin = np.minimum(np.asarray(p["gmin"][t], float), gmax)
        add("gt", (J, B), np.repeat(gmin[:, None], B, 1), np.repeat(gmax[:, None], B, 1),
            np.outer(np.asarray(p["cvu"], float), w) * cost)
        add("d", (K, B), 0.0, INF, np.outer(np.full(K, p["deficit_cost"]), w) * cost)
        add("e", (K, B), 0.0, INF, 0.0)
        add("f", (F, B), 0.0, np.asarray(p["flow_max"][t], float), 0.0)
        bp = np.asarray(p["bat_p"][t], float)
        add("ch", (K, B), 0.0, np.repeat(bp[:, None], B, 1), 0.0)
        add("dc", (K, B), 0.0, np.repeat(bp[:, None], B, 1), 0.0)
        last = t == p["T"] - 1
        add("theta", (1,), 0.0, 0.0 if last else INF, 1.0)
        self.ncol = len(lb)

        h = highspy.Highs()
        h.setOptionValue("output_flag", False)
        h.setOptionValue("solver", "simplex")
        h.setOptionValue("presolve", "off")
        h.addVars(self.ncol, np.array(lb), np.array(ub))
        h.changeColsCost(self.ncol, np.arange(self.ncol, dtype=np.int32), np.array(c))
        rows_lo, rows_hi, starts, idx, val = [], [], [], [], []

        def row(cols, coefs, lo, hi):
            starts.append(len(idx)); idx.extend(int(x) for x in cols); val.extend(float(x) for x in coefs)
            rows_lo.append(lo); rows_hi.append(hi)
            return len(rows_lo) - 1

        C = self.col
        # rows 0..R-1: z_r = phi * z_prev + eps   (bounds set per solve)
        for r in range(R):
            row([C["z"][r]], [1.0], 0.0, 0.0)
        # rows R..2R-1: storable inflow into storage; generation beyond the run-of-river inflow used comes from it:
        #   s - a*sd*z + sum_b w_b g_b - fio + v - u = s_prev + a*mu + ena_add     (bounds set per solve)
        #   (a = storable share x its usable share; run-of-river row uses (1 - a) x its usable share)
        a = np.asarray(p["alpha"][m], float)                    # storable share of the inflow, by REE
        # usable shares (empirical calibration, ni.unusable_inflow): multipliers on the run-of-river and storable parts
        fu = np.asarray(p.get("fio_use", {}).get(m, np.ones(R)), float)
        su = np.asarray(p.get("sto_use", {}).get(m, np.ones(R)), float)
        a_fio = (1 - a) * fu
        a = a * su
        self.alpha, self.a_fio = a, a_fio
        for r in range(R):
            row([C["s"][r], C["z"][r], *C["g"][r], C["fio"][r], C["v"][r], C["u"][r]],
                [1.0, -a[r] * p["sd"][m][r], *w, -1.0, 1.0, -1.0], 0.0, 0.0)
        # run-of-river inflow: fio <= (1-a)(mu + sd*z) + ena_add_fio  (the rest is spilled; constant RHS per stage)
        for r in range(R):
            row([C["fio"][r], C["z"][r], C["uf"][r]], [1.0, -a_fio[r] * p["sd"][m][r], -1.0], -INF,
                float(a_fio[r] * p["mu"][m][r]))
        # VminOp: s + viol >= curve x EARmax (curva.dat; penalty per MWh below it)
        for r in range(R):
            if not np.isnan(vmin[r]):
                row([C["s"][r], C["viol"][r]], [1.0, 1.0], float(vmin[r]), INF)
        # NEWAVE's storage-dependent REE functions (ree_energy.py; all in e = stored energy at the START of the month
        # / maximum, so they are constants of each solve and the LP stays linear; their derivatives enter the cuts):
        #   water row RHS  + (FC(e) - 1) x controllable inflow - EVAP(e)        (set in solve)
        #   GHmax          g_b <= GHMAX(e) in every block
        #   minimum outflow  sum_b w_b g_b - fio + evs >= EVMIN(e)   (generation from the reservoir; evs penalised)
        #   run-of-river energy net of turbine limits: fio <= usable x (G - loss_k(G)), G = gross run-of-river
        #   inflow, loss_k = slope_k G + constant_k (convex lines; static rows, G is linear in z)
        self.r_gh = np.full((R, B), -1, dtype=int)
        self.r_ev = np.full(R, -1, dtype=int)
        if nwf is not None:
            smax = np.asarray(p["smax"], float)
            self.c_fc = np.asarray(nwf["fc"][m], float)
            self.c_gh = np.asarray(nwf["gh"][m], float).copy()
            self.c_gh[:, 0] += np.asarray(p.get("gh_add", [np.zeros(R)] * p["T"])[t], float)
            self.c_ev = np.asarray(nwf["evmin"][m], float)
            self.c_evap = np.asarray(nwf["evap"][m], float)
            for r in range(R):
                for a_k, b_k in nwf["fio_lines"][r]:
                    if a_k <= 0 and b_k >= 0:
                        continue
                    row([C["fio"][r], C["z"][r], C["uf"][r]], [1.0, -a_fio[r] * (1 - a_k) * p["sd"][m][r], -1.0],
                        -INF, float(a_fio[r] * (1 - a_k) * p["mu"][m][r] - fu[r] * b_k))
                if smax[r] > 0 and (self.c_gh[r, 1] != 0 or self.c_gh[r, 2] != 0):
                    for b in range(B):
                        self.r_gh[r, b] = row([C["g"][r, b]], [1.0], -INF, float(ghmax[r]))
                if self.c_ev[r, 0] > 0 or self.c_ev[r, 1] != 0:
                    self.r_ev[r] = row([*C["g"][r], C["fio"][r], C["evs"][r]], [*w, -1.0, 1.0], 0.0, INF)
        # demand balance per node and block
        nodes = p["nodes"]
        self.r_bal = np.zeros((K, B), dtype=int)
        load = np.asarray(p["net_load"][t], float)          # K x B
        for n_i, node in enumerate(nodes):
            for b in range(B):
                cols, coefs = [], []
                if n_i < K:
                    for r in range(R):
                        if p["ree_sub"][r] == node:
                            cols.append(C["g"][r, b]); coefs.append(1.0)
                    for j in range(J):
                        if p["th_sub"][j] == node:
                            cols.append(C["gt"][j, b]); coefs.append(1.0)
                    cols += [C["d"][n_i, b], C["e"][n_i, b], C["dc"][n_i, b], C["ch"][n_i, b]]
                    coefs += [1.0, -1.0, 1.0, -1.0]
                for f, (a, bb) in enumerate(p["flows"]):
                    if bb == node:
                        cols.append(C["f"][f, b]); coefs.append(1.0)
                    if a == node:
                        cols.append(C["f"][f, b]); coefs.append(-1.0)
                rhs = float(load[n_i, b]) if n_i < K else 0.0
                k = row(cols, coefs, rhs, rhs)
                if n_i < K:
                    self.r_bal[n_i, b] = k
        # interchange group limits per block (agrint.dat): sum coef x flow <= limit
        for _name, members, lims in p.get("groups", []):
            lim = lims[t]
            if lim is None:
                continue
            for b in range(B):
                cols, coefs = [], []
                for a, bb, coef in members:
                    if (a, bb) in p["flows"]:
                        cols.append(C["f"][p["flows"].index((a, bb)), b]); coefs.append(coef)
                if cols:
                    row(cols, coefs, -INF, float(lim[b]))
        # batteries: a representative day; hpd_b = hours of block b in a day
        hpd = 24 * w
        eff = p.get("bat_eff", 0.85)
        bat_e = np.asarray(p["bat_e"][t], float)
        for k in range(K):
            if bp[k] <= 0:
                continue
            row([*C["dc"][k], *C["ch"][k]], [*hpd, *(-eff * hpd)], -INF, 0.0)     # discharge <= eff x charge
            row([*C["dc"][k]], [*hpd], -INF, float(bat_e[k]))                        # discharge <= energy (MWh/day)
        self.nrow = len(rows_lo)
        h.addRows(self.nrow, np.array(rows_lo), np.array(rows_hi), len(idx), np.array(starts, dtype=np.int32),
                  np.array(idx, dtype=np.int32), np.array(val))
        self.h = h
        self.state_rows = np.arange(2 * R, dtype=np.int32)
        self.gh_rows = self.r_gh[self.r_gh >= 0].astype(np.int32)
        self.gh_ree = np.repeat(np.arange(R), B).reshape(R, B)[self.r_gh >= 0]
        self.ev_ree = np.where(self.r_ev >= 0)[0]
        self.ev_rows = self.r_ev[self.ev_ree].astype(np.int32)
        self.ncuts = 0
        self.retries = 0
        self.c_theta = int(C["theta"][0])

    def add_cut(self, intercept, pi_s, pi_z):
        """theta >= intercept + pi_s . s + pi_z . z   (s, z = this stage's outgoing state)."""
        C = self.col
        cols = [self.c_theta, *C["s"], *C["z"]]
        coefs = [1.0, *(-np.asarray(pi_s)), *(-np.asarray(pi_z))]
        self.h.addRow(intercept, INF, len(cols), np.array(cols, dtype=np.int32), np.array(coefs, dtype=float))
        self.ncuts += 1

    def solve(self, s_prev, z_prev, eps):
        p, m, R = self.p, self.p["month"][self.t], self.R
        phi = p["phi"][m]
        zr = phi * z_prev + eps
        # storable inflow + new PDE hydro energy - withdrawals (losses)
        wr = s_prev + self.alpha * p["mu"][m] + p["ena_add"][self.t] - p["losses"][self.t]
        d_ws, d_wz = np.ones(R), np.zeros(R)        # d(water RHS)/d(s_prev), d(water RHS)/d(zr)
        if self.nwf is not None:
            smax = np.asarray(p["smax"], float)
            inv = np.divide(1.0, smax, out=np.zeros(R), where=smax > 0)
            e = np.clip(s_prev * inv, 0.0, 1.0)

            def val(c):
                return c[:, 0] + c[:, 1] * e + c[:, 2] * e * e, (c[:, 1] + 2 * c[:, 2] * e) * inv
            fc, dfc = val(self.c_fc)
            evap, devap = val(self.c_evap)
            ec = self.alpha * (p["mu"][m] + p["sd"][m] * zr)            # controllable inflow at 65% productivity
            pos = ec > 0
            ecp = np.where(pos, ec, 0.0)
            wr = wr + (fc - 1.0) * ecp - evap
            d_ws = 1.0 + dfc * ecp - devap
            d_wz = np.where(pos, (fc - 1.0) * self.alpha * p["sd"][m], 0.0)
            self.fc_now, self.ec_now, self.evap_now = fc, ecp, evap
            if len(self.gh_rows):
                gh, self.dgh = val(self.c_gh)
                self.h.changeRowsBounds(len(self.gh_rows), self.gh_rows, np.full(len(self.gh_rows), -INF),
                                        np.maximum(gh[self.gh_ree], 0.0))
            if len(self.ev_rows):
                ev, self.dev = val(self.c_ev)
                self.h.changeRowsBounds(len(self.ev_rows), self.ev_rows, np.maximum(ev[self.ev_ree], 0.0),
                                        np.full(len(self.ev_rows), INF))
        b = np.concatenate([zr, wr])
        self.h.changeRowsBounds(2 * R, self.state_rows, b, b)
        self.h.run()
        st = self.h.getModelStatus()
        if st != highspy.HighsModelStatus.kOptimal:
            # numerical stall with many cuts: re-solve from scratch, then with presolve
            self.retries += 1
            self.h.clearSolver()
            self.h.run()
            st = self.h.getModelStatus()
            if st != highspy.HighsModelStatus.kOptimal:
                self.h.setOptionValue("presolve", "on")
                self.h.clearSolver()
                self.h.run()
                self.h.setOptionValue("presolve", "off")
                st = self.h.getModelStatus()
        if st != highspy.HighsModelStatus.kOptimal:
            raise RuntimeError(f"stage {self.t}: {self.h.modelStatusToString(st)}")
        sol = self.h.getSolution()
        x = np.array(sol.col_value)
        y = np.array(sol.row_dual)
        obj = self.h.getInfo().objective_function_value
        # cut gradients: every row whose RHS depends on the incoming state contributes dual x d(RHS)/d(state)
        ds = y[R:2 * R] * d_ws
        dz = phi * (y[:R] + y[R:2 * R] * d_wz)
        if self.nwf is not None:
            if len(self.gh_rows):
                np.add.at(ds, self.gh_ree, y[self.gh_rows] * self.dgh[self.gh_ree])
            if len(self.ev_rows):
                ds[self.ev_ree] += y[self.ev_rows] * self.dev[self.ev_ree]
        return obj, x[self.col["s"]], x[self.col["z"]], ds, dz, x, y


def risk_weights(values, lam, alpha):
    """(1 - lam) * mean + lam * CVaR_alpha of the worst outcomes, as weights on the openings."""
    n = len(values)
    w = np.full(n, (1 - lam) / n)
    order = np.argsort(-np.asarray(values))   # worst (highest cost) first
    mass = alpha * n
    for k, i in enumerate(order):
        take = min(1.0, max(0.0, mass - k))
        if take <= 0:
            break
        w[i] += lam * take / (alpha * n)
    return w


class SDDP:
    def __init__(self, p, seed=1):
        self.p = p
        self.stages = [Stage(p, t) for t in range(p["T"])]
        self.rng = np.random.default_rng(seed)
        self.log = []

    def train(self, max_iter=200, passes=8, budget_s=1800, verbose=True):
        p, T = self.p, self.p["T"]
        t0 = time.time()
        for it in range(1, max_iter + 1):
            trials, costs = [], []
            for _ in range(passes):
                s, z, tot, path = p["s0"].copy(), p["z0"].copy(), 0.0, []
                for t in range(T):
                    eps = p["eps_first"] if t == 0 else p["openings"][t][self.rng.integers(len(p["openings"][t]))]
                    obj, s, z, *_rest, x, _y = self.stages[t].solve(s, z, eps)
                    tot += obj - x[self.stages[t].c_theta]
                    path.append((s.copy(), z.copy()))
                trials.append(path)
                costs.append(tot)
            for t in range(T - 1, 0, -1):
                st = self.stages[t]
                for path in trials:
                    s_hat, z_hat = path[t - 1]
                    vals, gs, gz = [], [], []
                    for eps in p["openings"][t]:
                        obj, _s, _z, ds, dz, _x, _y = st.solve(s_hat, z_hat, eps)
                        vals.append(obj); gs.append(ds); gz.append(dz)
                    w = risk_weights(vals, p["cvar_lambda"], p["cvar_alpha"])
                    v = float(np.dot(w, vals))
                    pis = np.average(np.array(gs), axis=0, weights=w)
                    piz = np.average(np.array(gz), axis=0, weights=w)
                    self.stages[t - 1].add_cut(v - pis @ s_hat - piz @ z_hat, pis, piz)
            lb, *_ = self.stages[0].solve(p["s0"], p["z0"], p["eps_first"])
            el = time.time() - t0
            self.log.append(dict(iteration=it, lower_bound=lb, forward_mean=float(np.mean(costs)),
                                 forward_sd=float(np.std(costs)), seconds=round(el, 1)))
            if verbose:
                print(f"  iter {it:3d}  LB {lb:12.1f}  fwd mean {np.mean(costs):12.1f}  ({el:6.0f}s, "
                      f"{sum(s.ncuts for s in self.stages)} cuts)", flush=True)
            if el > budget_s:
                print(f"  time budget reached after {it} iterations", flush=True)
                break
            if it >= 10:
                prev = self.log[-6]["lower_bound"]
                if abs(lb - prev) <= 1e-4 * max(1.0, abs(lb)):
                    print(f"  lower bound stable (5 iterations within 0.01%) at iteration {it}", flush=True)
                    break
        return self.log

    def simulate(self, n=200, seed=7):
        """Forward simulation with the trained cuts. Per scenario and stage: CMO per block and submarket, monthly
        values (block-weighted) of hydro, thermal, deficit, flows, battery discharge."""
        p, T = self.p, self.p["T"]
        rng = np.random.default_rng(seed)
        R, J, K, B, F = p["n_ree"], p["n_th"], p["n_sub"], p["B"], p["n_flow"]
        w = np.asarray(p["w"])
        out = {"cmo_b": np.zeros((n, T, K, B)), "cmo": np.zeros((n, T, K)), "storage": np.zeros((n, T, R)),
               "hydro": np.zeros((n, T, R)), "spill": np.zeros((n, T, R)), "ena": np.zeros((n, T, R)), "head_loss": np.zeros((n, T, R)), "evap": np.zeros((n, T, R)), "evmin_short": np.zeros((n, T, R)), "ena_usable": np.zeros((n, T, R)),
               "thermal": np.zeros((n, T, J)), "deficit": np.zeros((n, T, K)), "flow": np.zeros((n, T, F)),
               "slack": np.zeros((n, T, R)), "viol": np.zeros((n, T, R)), "bat_dc": np.zeros((n, T, K)), "cost": np.zeros((n, T))}
        for i in range(n):
            s, z = p["s0"].copy(), p["z0"].copy()
            for t in range(T):
                st = self.stages[t]
                C = st.col
                eps = p["eps_first"] if t == 0 else p["openings"][t][rng.integers(len(p["openings"][t]))]
                m = p["month"][t]
                obj, s, z, _ds, _dz, x, y = st.solve(s, z, eps)
                cb = y[st.r_bal] / (st.cost * w[None, :])      # R$/MWh per submarket and block
                out["cmo_b"][i, t] = cb
                out["cmo"][i, t] = (cb * w[None, :]).sum(axis=1)
                out["storage"][i, t] = s
                out["hydro"][i, t] = x[C["g"]] @ w
                out["spill"][i, t] = x[C["v"]]
                out["slack"][i, t] = x[C["u"]]
                out["ena"][i, t] = p["mu"][m] + p["sd"][m] * z + p["ena_add"][t] - p["losses"][t]
                out["ena_usable"][i, t] = (st.alpha + st.a_fio) * (p["mu"][m] + p["sd"][m] * z) + p["ena_add"][t] \
                    - p["losses"][t]
                out["viol"][i, t] = x[C["viol"]]
                if st.nwf is not None:      # energy lost (+) or gained (-) against the 65% valuation of the inflow
                    out["head_loss"][i, t] = (1.0 - st.fc_now) * st.ec_now
                    out["evap"][i, t] = st.evap_now
                    out["evmin_short"][i, t] = x[C["evs"]]
                out["thermal"][i, t] = x[C["gt"]] @ w
                out["deficit"][i, t] = x[C["d"]] @ w
                out["flow"][i, t] = x[C["f"]] @ w
                out["bat_dc"][i, t] = x[C["dc"]] @ w
                out["cost"][i, t] = (obj - x[st.c_theta]) / max(st.cost, 1e-12)
        return out


def month_hours(ts):
    return ts.days_in_month * 24


def discount_factors(n, annual_rate):
    r = (1 + annual_rate) ** (1 / 12) - 1
    return [1 / (1 + r) ** t for t in range(n)]
