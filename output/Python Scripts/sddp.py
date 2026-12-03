"""Small stochastic dual dynamic programming (SDDP) solver for a NEWAVE-style hydrothermal model, on HiGHS (highspy).

One linear problem per month with B representative-day load blocks (durations w_b, sum 1): aggregated equivalent
reservoirs (monthly water balance, turbining per block), thermal plants, submarkets with per-block interchange and
group limits, deficit, and daily-cycling batteries per submarket (charge/discharge per block, a day's discharge <=
efficiency x its charge and <= the energy capacity). State = stored energy and the standardised inflow of the
previous 12 months (PAR(p)-A: p['par'][month] = R x 12 equivalent lag coefficients, the AR lags plus the annual-mean
term; cuts carry a gradient per lag); uncertainty = a fixed set of inflow openings per stage (residual vectors of
all REEs, so they stay correlated; optional probabilities p['open_prob'] for aggregated openings); risk measure =
(1 - lambda) E + lambda CVaR_alpha (NEWAVE's CVaR mix);
Benders cuts on the cost-to-go built in the backward pass. With p["nw"] (NEWAVE REE functions of the stored energy at
the start of the month: controllable-energy correction, GHmax, minimum-outflow energy, evaporation; run-of-river loss
lines) the functions are constants of each solve and their derivatives are added to the cut gradients.
"""
import math
import time

import highspy
import numpy as np

INF = highspy.kHighsInf
VMAX_EPS = 0.1      # R$/MWh on the running largest VminOp shortfall outside the penalisation month ('max' mode)


SOLVE_LIMIT_S = 60.0     # per simplex attempt (normal stage solves take well under 1 s)
IPM_LIMIT_S = 600.0      # last-resort interior point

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

        add("s", (R,), 0.0, np.asarray(p["smax_t"][t] if "smax_t" in p else p["smax"], float), 0.0)
        add("z", (R,), -INF, INF, 0.0)
        self.NL = p["par"][m].shape[1] if "par" in p else 1       # lags carried in the state (PAR(p)-A: 12)
        add("zl", (R, self.NL - 1), -INF, INF, 0.0)             # outgoing lags 2..NL = incoming lags 1..NL-1
        add("v", (R,), 0.0, INF, 0.0)
        add("u", (R,), 0.0, INF, p["slack_cost"] * cost)
        add("fio", (R,), 0.0, INF, 0.0)                         # run-of-river inflow used in the month
        add("uf", (R,), 0.0, INF, p["slack_cost"] * cost)       # slack: negative sampled run-of-river inflow
        # truncation of negative sampled inflow at zero (NEWAVE generates non-negative inflows): free water up to the
        # negative part of the sampled storable / run-of-river inflow, bounds set per solve (0 when the inflow >= 0)
        self.truncate = bool(p.get("truncate", True))
        add("ut", (R,), 0.0, 0.0, 0.0)
        add("uft", (R,), 0.0, 0.0, 0.0)
        vmin = np.asarray(p["vmin"][t], float)                  # VminOp (MWmonth), NaN = no curve
        # VminOp penalty (curva.dat first record). p["vmin_mode"]:
        #   "all" / "month"  viol = shortfall of the month below the curve, penalised that month (the curve is NaN in
        #                    the months it does not apply)
        #   "max"            NEWAVE's 'penalizacao da maxima violacao' (TIPO 1): viol = the LARGEST shortfall of the
        #                    cycle so far (state mx carried from month to month, as NEWAVE's MX_VMN state / PIMX_VMN
        #                    cut coefficient), penalised ONCE in the penalisation month, after which it restarts at 0
        self.vmax = p.get("vmin_mode", "all") == "max"
        self.vpen = self.vmax and m == p.get("vmin_pen_month", 11)
        if self.vmax:
            # bounded by the highest curve of the REE over the horizon (a shortfall cannot exceed the curve; an REE
            # without a curve has none). Outside the penalisation month viol is itself the outgoing state; a small
            # cost (VMAX_EPS R$/MWh, above the solver's tolerance) keeps it at the largest shortfall where no cut
            # prices it yet (after the last penalisation month of the horizon).
            vtop = np.nan_to_num(np.fmax.reduce(np.array([np.asarray(v, float) for v in p["vmin"]]), axis=0), nan=0.0)
            self.vtop = vtop
            add("viol", (R,), 0.0, vtop, (p["vmin_cost"] if self.vpen else VMAX_EPS) * cost)
        else:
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
            np.outer(np.asarray(p["cvu_t"][t] if p.get("cvu_t") is not None else p["cvu"], float), w) * cost)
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
        # rows 0..R-1: z_r = sum_j beta_j z_{t-j} + eps   (PAR(p)-A lag coefficients, bounds set per solve)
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
            row([C["s"][r], C["z"][r], *C["g"][r], C["fio"][r], C["v"][r], C["u"][r], C["ut"][r]],
                [1.0, -a[r] * p["sd"][m][r], *w, -1.0, 1.0, -1.0, -1.0], 0.0, 0.0)
        # lag shift rows (state): zl[r, k] = incoming lag k+1 (bounds set per solve); carry the older lags forward
        for r in range(R):
            for k in range(self.NL - 1):
                row([C["zl"][r, k]], [1.0], 0.0, 0.0)
        # run-of-river inflow: fio <= (1-a)(mu + sd*z) + ena_add_fio  (the rest is spilled; constant RHS per stage)
        for r in range(R):
            row([C["fio"][r], C["z"][r], C["uf"][r], C["uft"][r]], [1.0, -a_fio[r] * p["sd"][m][r], -1.0, -1.0], -INF,
                float(a_fio[r] * p["mu"][m][r]))
        # VminOp: s + viol >= curve x EARmax (curva.dat; penalty per MWh below it)
        for r in range(R):
            if not np.isnan(vmin[r]):
                row([C["s"][r], C["viol"][r]], [1.0, 1.0], float(vmin[r]), INF)
        self.mx_rows = np.zeros(0, dtype=np.int32)
        if self.vmax:
            # viol >= incoming largest shortfall (bound set per solve; its dual is the cut gradient on that state)
            self.mx_rows = np.array([row([C["viol"][r]], [1.0], 0.0, INF) for r in range(R)], dtype=np.int32)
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
            # month-by-month functions (deck dates) when given, else by calendar month
            pick = (lambda k: nwf[f"{k}_t"][t]) if "fc_t" in nwf else (lambda k: nwf[k][m])
            self.c_fc = np.asarray(pick("fc"), float)
            self.c_gh = np.asarray(pick("gh"), float).copy()
            self.c_gh[:, 0] += np.asarray(p.get("gh_add", [np.zeros(R)] * p["T"])[t], float)
            self.c_ev = np.asarray(pick("evmin"), float)
            self.c_evap = np.asarray(pick("evap"), float)
            for r in range(R):
                for a_k, b_k in nwf["fio_lines"][r]:
                    if a_k <= 0 and b_k >= 0:
                        continue
                    row([C["fio"][r], C["z"][r], C["uf"][r], C["uft"][r]],
                        [1.0, -a_fio[r] * (1 - a_k) * p["sd"][m][r], -1.0, -max(1.0 - a_k, 0.0)],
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
        self.state_rows = np.arange(2 * R + R * (self.NL - 1), dtype=np.int32)
        self.gh_rows = self.r_gh[self.r_gh >= 0].astype(np.int32)
        self.gh_ree = np.repeat(np.arange(R), B).reshape(R, B)[self.r_gh >= 0]
        self.ev_ree = np.where(self.r_ev >= 0)[0]
        self.ev_rows = self.r_ev[self.ev_ree].astype(np.int32)
        self.ncuts = 0
        self.retries = 0
        self.c_theta = int(C["theta"][0])
        self.cut_row0 = self.nrow                  # cuts are the rows after the structural rows, in insertion order
        self.cut_I, self.cut_S, self.cut_Z, self.cut_it = [], [], [], []
        h.setOptionValue("threads", 1)

    def _run(self, limit_s):
        """HiGHS run with a wall-clock cap for THIS call (HiGHS's time_limit counts the object's total run time, so it is
        reset to the clock so far + limit_s). A hung simplex solve (a 2-hour stall at iteration 29 of the Dec 2026
        2050 trial) then returns 'Time limit reached' and goes down the retry path instead of blocking the job."""
        self.h.setOptionValue("time_limit", self.h.getRunTime() + limit_s)
        self.h.run()

    def add_cut(self, intercept, pi_s, pi_z, it=0):
        """theta >= intercept + pi_s . s + sum pi_z[r, k] zlag[r, k]   (outgoing state; pi_z is R x NL, column 0 =
        this month's z, column k = z of k months earlier). Stored flattened (r-major) for cut selection."""
        C = self.col
        pz = np.asarray(pi_z, float).reshape(self.R, self.NL)
        self.cut_I.append(float(intercept)); self.cut_S.append(np.asarray(pi_s, float))
        self.cut_Z.append(pz.ravel()); self.cut_it.append(it)
        ps = np.asarray(pi_s, float)
        if self.vmax and self.vpen:        # outgoing largest shortfall is 0 after the penalisation month: no column
            cols = [self.c_theta, *C["s"], *C["z"], *C["zl"].ravel()]
            ps = ps[:self.R]
        else:                              # 'max' mode: viol is the outgoing largest shortfall
            cols = [self.c_theta, *C["s"], *(C["viol"] if self.vmax else []), *C["z"], *C["zl"].ravel()]
        coefs = [1.0, *(-ps), *(-pz[:, 0]), *(-pz[:, 1:].ravel())]
        self.h.addRow(intercept, INF, len(cols), np.array(cols, dtype=np.int32), np.array(coefs, dtype=float))
        self.ncuts += 1

    def cut_values(self, X):
        """Value of every stored cut at the states X (n x (R + R*NL), columns s then the z lags flattened r-major)."""
        R = self.R
        G = np.hstack([np.array(self.cut_S), np.array(self.cut_Z)])
        return np.array(self.cut_I)[None, :] + X @ G.T

    def keep_cuts(self, keep):
        """Delete the cuts whose mask entry is False (rows after the structural rows)."""
        keep = np.asarray(keep, bool)
        drop = np.where(~keep)[0]
        if len(drop) == 0:
            return
        self.h.deleteRows(len(drop), (self.cut_row0 + drop).astype(np.int32))
        for name in ("cut_I", "cut_S", "cut_Z", "cut_it"):
            old = getattr(self, name)
            setattr(self, name, [x for x, k in zip(old, keep) if k])
        self.ncuts = len(self.cut_I)

    def solve(self, s_prev, z_prev, eps):
        """s_prev = stored energy per REE; with vmin_mode 'max' it is followed by the largest VminOp shortfall of the
        cycle so far per REE (length 2R; a length-R vector means none yet), and so are the returned state and its
        gradient."""
        p, m, R = self.p, self.p["month"][self.t], self.R
        s_prev = np.asarray(s_prev, float)
        mx_in = s_prev[R:2 * R] if len(s_prev) >= 2 * R else np.zeros(R)
        s_prev = s_prev[:R]
        if self.vmax:
            self.h.changeRowsBounds(R, self.mx_rows, np.clip(mx_in, 0.0, self.vtop), np.full(R, INF))
        beta = p["par"][m]                                      # R x NL equivalent lag coefficients
        z_prev = np.asarray(z_prev, float).reshape(R, self.NL)
        zr = (beta * z_prev).sum(axis=1) + eps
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
        # truncation at zero: free water = negative part of the sampled inflow (storable, run-of-river)
        q = p["mu"][m] + p["sd"][m] * zr
        neg_s = np.maximum(-self.alpha * q, 0.0) if self.truncate else np.zeros(R)
        neg_f = np.maximum(-self.a_fio * q, 0.0) if self.truncate else np.zeros(R)
        tc = np.concatenate([self.col["ut"], self.col["uft"]])
        self.h.changeColsBounds(len(tc), tc, np.zeros(2 * R), np.concatenate([neg_s, neg_f]))
        b = np.concatenate([zr, wr, z_prev[:, :self.NL - 1].ravel()])
        self.h.changeRowsBounds(len(b), self.state_rows, b, b)
        self._run(SOLVE_LIMIT_S)
        st = self.h.getModelStatus()
        if st != highspy.HighsModelStatus.kOptimal:
            # numerical stall with many cuts (or a simplex solve that ran past SOLVE_LIMIT_S): re-solve from scratch,
            # then with presolve
            self.retries += 1
            self.h.clearSolver()
            self._run(SOLVE_LIMIT_S)
            st = self.h.getModelStatus()
            if st != highspy.HighsModelStatus.kOptimal:
                self.h.setOptionValue("presolve", "on")
                self.h.clearSolver()
                self._run(SOLVE_LIMIT_S)
                self.h.setOptionValue("presolve", "off")
                st = self.h.getModelStatus()
            if st != highspy.HighsModelStatus.kOptimal:     # last resort: interior point with crossover
                self.h.setOptionValue("solver", "ipm")
                self.h.clearSolver()
                self._run(IPM_LIMIT_S)
                self.h.setOptionValue("solver", "simplex")
                st = self.h.getModelStatus()
        if st != highspy.HighsModelStatus.kOptimal:
            raise RuntimeError(f"stage {self.t}: {self.h.modelStatusToString(st)}")
        sol = self.h.getSolution()
        x = np.array(sol.col_value)
        y = np.array(sol.row_dual)
        obj = self.h.getInfo().objective_function_value
        # cut gradients: every row whose RHS depends on the incoming state contributes dual x d(RHS)/d(state)
        ds = y[R:2 * R] * d_ws
        # incoming lag k feeds z through beta_k (z row and, via the controllable inflow, the water row) and, for
        # k < NL-1, the outgoing lag k+1 through the shift row
        g_zr = y[:R] + y[R:2 * R] * d_wz
        if self.truncate:       # an active truncation bound moves with z: d(ub)/dz = -share x sd where truncated
            rc = np.array(sol.col_dual)
            g_zr = g_zr - np.where(neg_s > 0, rc[self.col["ut"]] * self.alpha * p["sd"][m], 0.0) \
                - np.where(neg_f > 0, rc[self.col["uft"]] * self.a_fio * p["sd"][m], 0.0)
        dz = beta * g_zr[:, None]
        dz[:, :self.NL - 1] += y[2 * R:2 * R + R * (self.NL - 1)].reshape(R, self.NL - 1)
        if self.nwf is not None:
            if len(self.gh_rows):
                np.add.at(ds, self.gh_ree, y[self.gh_rows] * self.dgh[self.gh_ree])
            if len(self.ev_rows):
                ds[self.ev_ree] += y[self.ev_rows] * self.dev[self.ev_ree]
        zo = np.column_stack([x[self.col["z"]], x[self.col["zl"]]])
        if self.vmax:
            mx_out = np.zeros(R) if self.vpen else x[self.col["viol"]]
            return obj, np.concatenate([x[self.col["s"]], mx_out]), zo, np.concatenate([ds, y[self.mx_rows]]), dz, x, y
        return obj, x[self.col["s"]], zo, ds, dz, x, y


def first_eps(p, rng):
    """First-stage inflow shock: a random draw of the first-month forecast openings (their mean is the forecast),
    else the single expected shock p['eps_first']."""
    fo = p.get("first_openings")
    return p["eps_first"] if fo is None else fo[rng.integers(len(fo))]


def risk_weights(values, lam, alpha, prob=None):
    """(1 - lam) * mean + lam * CVaR_alpha of the worst outcomes, as weights on the openings. prob = probability of
    each opening (None = equiprobable); the CVaR takes the worst outcomes up to a probability mass alpha."""
    n = len(values)
    pr = np.full(n, 1.0 / n) if prob is None else np.asarray(prob, float)
    w = (1 - lam) * pr
    order = np.argsort(-np.asarray(values))   # worst (highest cost) first
    left = alpha
    for i in order:
        take = min(pr[i], left)
        if take <= 1e-15:
            break
        w[i] += lam * take / alpha
        left -= take
    return w


def _draw(src, prob, rng):
    """One opening of a stage: equiprobable, or with the openings' probabilities (aggregated openings)."""
    return src[rng.integers(len(src))] if prob is None else src[rng.choice(len(src), p=prob)]


def _forward_path(stages, p, eps_list, s0, z0):
    """One forward scenario with the current cuts: eps_list[t] = inflow shock of stage t. Returns (states, cost, cmo0)."""
    s, z, tot, path = s0.copy(), z0.copy(), 0.0, []
    for t, st in enumerate(stages):
        obj, s, z, *_rest, x, _y = st.solve(s, z, eps_list[t])
        tot += obj - x[st.c_theta]
        path.append((s.copy(), z.copy()))
    return path, tot


def _backward_cut(st, p, s_hat, z_hat, eps_mat, prob=None):
    """Cut of stage t at the trial state (s_hat, z_hat) of stage t-1 over the openings eps_mat (risk-weighted;
    prob = the openings' probabilities, None = equiprobable)."""
    vals, gs, gz = [], [], []
    for eps in eps_mat:
        obj, _s, _z, ds, dz, _x, _y = st.solve(s_hat, z_hat, eps)
        vals.append(obj); gs.append(ds); gz.append(dz)
    w = risk_weights(vals, p["cvar_lambda"], p["cvar_alpha"], prob)
    v = float(np.dot(w, vals))
    pis = np.average(np.array(gs), axis=0, weights=w)
    piz = np.average(np.array(gz), axis=0, weights=w)
    return v - pis @ s_hat[:len(pis)] - float((piz * z_hat).sum()), pis, piz


def _worker(conn, p):
    """Persistent worker process: own copy of every stage LP, kept in step with the master by cut / keep messages."""
    stages = [Stage(p, t) for t in range(p["T"])]
    conn.send("ready")
    while True:
        msg = conn.recv()
        op = msg[0]
        if op == "cut":
            stages[msg[1]].add_cut(*msg[2])
        elif op == "keep":
            stages[msg[1]].keep_cuts(msg[2])
        elif op == "fwd":
            conn.send([_forward_path(stages, p, e, p["s0"], p["z0"]) for e in msg[1]])
        elif op == "bwd":
            conn.send([_backward_cut(stages[msg[1]], p, s_hat, z_hat, msg[3], msg[4]) for s_hat, z_hat in msg[2]])
        elif op == "stop":
            return


class SDDP:
    """workers > 1 starts that many persistent processes (fork) that share the forward and backward work."""

    def __init__(self, p, seed=1, workers=1):
        self.p = p
        self.rng = np.random.default_rng(seed)
        self.log = []
        self.stop_reason = ""
        self.workers = []
        if workers > 1:
            import multiprocessing as mp
            ctx = mp.get_context("fork")
            for _ in range(workers):
                a, b = ctx.Pipe()
                pr = ctx.Process(target=_worker, args=(b, p), daemon=True)
                pr.start()
                self.workers.append((pr, a))
            for _pr, a in self.workers:
                a.recv()
        self.stages = [Stage(p, t) for t in range(p["T"])]

    def close(self):
        for pr, a in self.workers:
            try:
                a.send(("stop",)); pr.join(5)
            except Exception:
                pass
        self.workers = []

    def __del__(self):
        self.close()

    # ---- cut bookkeeping: every change is applied to the master's stages and mirrored on the workers
    def _add_cut(self, t, c, it):
        self.stages[t].add_cut(*c, it=it)
        for _pr, a in self.workers:
            a.send(("cut", t, (*c, it)))

    def _keep(self, t, keep):
        self.stages[t].keep_cuts(keep)
        for _pr, a in self.workers:
            a.send(("keep", t, keep))

    def _map(self, op, items, *args):
        """Split items over the workers (or run here); results come back in item order."""
        if not self.workers:
            if op == "fwd":
                return [_forward_path(self.stages, self.p, e, self.p["s0"], self.p["z0"]) for e in items]
            t, eps, prob = args
            return [_backward_cut(self.stages[t], self.p, sh, zh, eps, prob) for sh, zh in items]
        n = len(self.workers)
        chunks = [items[i::n] for i in range(n)]
        for (_pr, a), ch in zip(self.workers, chunks):
            if ch:
                a.send((op, ch) if op == "fwd" else (op, args[0], ch, args[1], args[2]))
        out = [None] * len(items)
        for i, ((_pr, a), ch) in enumerate(zip(self.workers, chunks)):
            if ch:
                for j, r in zip(range(i, len(items), n), a.recv()):
                    out[j] = r
        return out

    def _select(self, t, states, k, it):
        """Level-k dominance selection: keep a cut only if it is among the k highest at some visited state of stage t
        (k = 1: level-1 dominance); the cuts of the current iteration are always kept (NEWAVE selcor: 'considera
        cortes da propria iteracao')."""
        st = self.stages[t]
        n = st.ncuts
        if n <= 12 or len(states) < 4:
            return 0
        V = st.cut_values(np.array(states))
        kk = min(k, n)
        top = np.argpartition(-V, kk - 1, axis=1)[:, :kk]
        keep = np.zeros(n, bool)
        keep[np.unique(top)] = True
        keep |= np.array(st.cut_it) >= it
        self._keep(t, keep)
        return n - int(keep.sum())

    def train(self, max_iter=200, passes=8, budget_s=1800, verbose=True, forwards=None, sel=0, sel_start=2,
              stop=0, min_iter=10, consec=5, tol=1e-4, fwd_pool=0, resample=0, n_open=None):
        """Iterate until a stop rule fires. Options (defaults reproduce the earlier behaviour):
        forwards  forward scenarios per iteration (default = passes); each iteration's trial states feed the backward pass
        sel       0 = keep every cut; k >= 1 = level-k dominance selection from iteration sel_start
        stop      0 = lower bound within tol (1e-4) of 5 iterations earlier (from iteration 10);
                  1 = NEWAVE-style: from iteration min_iter, |dZinf|/Zinf <= tol for `consec` consecutive iterations
                  (dger: INICIO TESTE CONVERG, DELTA ZINF 0.1 %, DELTAS CONSECUT 6)
        fwd_pool  1 = forward scenarios draw from the whole residual pool p['pool'] instead of the stage's openings
        resample  1 = backward openings drawn afresh from the pool every iteration (n_open per stage)
        Also logs the risk-neutral forward mean (Zsup estimate) with its standard error."""
        p, T = self.p, self.p["T"]
        nf = forwards or passes
        t0 = time.time()
        states = [[] for _ in range(T)]
        n_open = n_open or len(p["openings"][1])
        pool = p.get("pool")
        oprob = p.get("open_prob")              # probabilities of the stage openings (None = equiprobable)
        for it in range(1, max_iter + 1):
            scen = []
            for _ in range(nf):
                e = [first_eps(p, self.rng)]
                for t in range(1, T):
                    if fwd_pool and pool is not None:
                        e.append(_draw(pool[t], None, self.rng))
                    else:
                        e.append(_draw(p["openings"][t], oprob[t] if oprob is not None else None, self.rng))
                scen.append(e)
            res = self._map("fwd", scen)
            trials, costs = [r[0] for r in res], np.array([r[1] for r in res])
            for path in trials:
                for t in range(T):
                    states[t].append(np.concatenate([np.ravel(path[t][0]), np.ravel(path[t][1])]))
            n_cut_new = 0
            for t in range(T - 1, 0, -1):
                eps, pr = p["openings"][t], (oprob[t] if oprob is not None else None)
                if resample and pool is not None:
                    eps = pool[t][self.rng.choice(len(pool[t]), size=min(n_open, len(pool[t])), replace=False)]
                    pr = None
                cuts = self._map("bwd", [(path[t - 1][0], path[t - 1][1]) for path in trials], t, eps, pr)
                for c in cuts:
                    self._add_cut(t - 1, c, it)
                n_cut_new += len(cuts)
                if sel and it >= sel_start:
                    self._select(t - 1, states[t - 1][-1500:], sel, it)
            lb, _s, _z, _ds, _dz, _x, y0 = self.stages[0].solve(p["s0"], p["z0"], p["eps_first"])
            if p.get("first_openings") is not None:   # risk-adjusted value of stage 1 over the first-month openings
                v0 = [self.stages[0].solve(p["s0"], p["z0"], e)[0] for e in p["first_openings"]]
                lb = float(np.dot(risk_weights(v0, p["cvar_lambda"], p["cvar_alpha"]), v0))
            st0 = self.stages[0]
            cmo0 = float(y0[st0.r_bal[0]].sum() / st0.cost)       # SE/CO first-month CMO (R$/MWh)
            el = time.time() - t0
            self.log.append(dict(iteration=it, lower_bound=lb, forward_mean=float(costs.mean()),
                                 forward_sd=float(costs.std()), forward_se=float(costs.std(ddof=1) / math.sqrt(nf)) if nf > 1 else 0.0,
                                 cmo0=cmo0, seconds=round(el, 1), cuts=sum(s.ncuts for s in self.stages)))
            if verbose:
                print(f"  iter {it:3d}  LB {lb:12.1f}  fwd mean {costs.mean():12.1f} +- {self.log[-1]['forward_se']:8.1f} "
                      f"cmo0 {cmo0:7.1f} ({el:6.0f}s, {self.log[-1]['cuts']} cuts)", flush=True)
            if el > budget_s:
                self.stop_reason = "time budget"
                print(f"  time budget reached after {it} iterations", flush=True)
                break
            if stop == 0 and it >= 10:
                prev = self.log[-6]["lower_bound"]
                if abs(lb - prev) <= 1e-4 * max(1.0, abs(lb)):
                    self.stop_reason = "lower bound stable (5 iterations within 0.01%)"
                    print(f"  lower bound stable (5 iterations within 0.01%) at iteration {it}", flush=True)
                    break
            if stop == 1 and it >= max(min_iter, consec + 1):
                lbs = [r["lower_bound"] for r in self.log[-(consec + 1):]]
                if all(abs(b - a) <= tol * max(1.0, abs(b)) for a, b in zip(lbs[:-1], lbs[1:])):
                    self.stop_reason = f"|dZinf| <= {tol:g} for {consec} consecutive iterations"
                    print(f"  converged: {self.stop_reason} at iteration {it}", flush=True)
                    break
        return self.log

    def simulate(self, n=200, seed=7, from_pool=False, plants=None, dtype=np.float64):
        """Forward simulation with the trained cuts. Per scenario and stage: CMO per block and submarket, monthly
        values (block-weighted) of hydro, thermal, deficit, flows, battery discharge.
        plants: optional thermal column indices (positions in p['th_list']); their block-weighted monthly generation
        is returned as out['plant_gen'] (n, T, len(plants)). dtype: storage type of the result arrays (float32 halves
        the memory of long, many-scenario runs; the LPs themselves are solved in double precision)."""
        p, T = self.p, self.p["T"]
        rng = np.random.default_rng(seed)
        R, J, K, B, F = p["n_ree"], p["n_th"], p["n_sub"], p["B"], p["n_flow"]
        w = np.asarray(p["w"])
        out = {"cmo_b": np.zeros((n, T, K, B), dtype), "cmo": np.zeros((n, T, K), dtype), "storage": np.zeros((n, T, R), dtype),
               "hydro": np.zeros((n, T, R), dtype), "spill": np.zeros((n, T, R), dtype), "ena": np.zeros((n, T, R), dtype), "head_loss": np.zeros((n, T, R), dtype), "evap": np.zeros((n, T, R), dtype), "evmin_short": np.zeros((n, T, R), dtype), "ena_usable": np.zeros((n, T, R), dtype),
               "thermal": np.zeros((n, T, J), dtype), "deficit": np.zeros((n, T, K), dtype), "flow": np.zeros((n, T, F), dtype),
               "slack": np.zeros((n, T, R), dtype), "viol": np.zeros((n, T, R), dtype), "viol_pen": np.zeros((n, T, R), dtype), "bat_dc": np.zeros((n, T, K), dtype), "cost": np.zeros((n, T), dtype)}
        pidx = None if not plants else np.asarray(plants, dtype=int)
        if pidx is not None:
            out["plant_gen"] = np.zeros((n, T, len(pidx)), np.float32)   # compact: float32 always
        t_sim = time.time()
        for i in range(n):
            if i and i % 100 == 0:
                print(f"  simulated {i}/{n} scenarios ({time.time() - t_sim:.0f}s)", flush=True)
            s, z = p["s0"].copy(), p["z0"].copy()
            for t in range(T):
                st = self.stages[t]
                C = st.col
                use_pool = from_pool and p.get("pool") is not None
                src = p["pool"][t] if use_pool else (p["openings"][t] if t else None)
                pr = None if (use_pool or p.get("open_prob") is None) else p["open_prob"][t]
                eps = first_eps(p, rng) if t == 0 else _draw(src, pr, rng)
                m = p["month"][t]
                obj, s, z, _ds, _dz, x, y = st.solve(s, z, eps)
                cb = y[st.r_bal] / (st.cost * w[None, :])      # R$/MWh per submarket and block
                out["cmo_b"][i, t] = cb
                out["cmo"][i, t] = (cb * w[None, :]).sum(axis=1)
                out["storage"][i, t] = s[:R]
                out["hydro"][i, t] = x[C["g"]] @ w
                out["spill"][i, t] = x[C["v"]]
                out["slack"][i, t] = x[C["u"]]
                out["ena"][i, t] = p["mu"][m] + p["sd"][m] * z[:, 0] + p["ena_add"][t] - p["losses"][t]
                out["ena_usable"][i, t] = (st.alpha + st.a_fio) * (p["mu"][m] + p["sd"][m] * z[:, 0]) + p["ena_add"][t] \
                    - p["losses"][t]
                vm = np.asarray(p["vmin"][t], float)      # shortfall of THIS month below the curve (all modes)
                out["viol"][i, t] = np.where(np.isnan(vm), 0.0, np.maximum(vm - s[:R], 0.0))
                out["viol_pen"][i, t] = x[C["viol"]] if (not st.vmax or st.vpen) else 0.0     # MWmonth penalised
                if st.nwf is not None:      # energy lost (+) or gained (-) against the 65% valuation of the inflow
                    out["head_loss"][i, t] = (1.0 - st.fc_now) * st.ec_now
                    out["evap"][i, t] = st.evap_now
                    out["evmin_short"][i, t] = x[C["evs"]]
                out["thermal"][i, t] = x[C["gt"]] @ w
                if pidx is not None:
                    out["plant_gen"][i, t] = (x[C["gt"]] @ w)[pidx]
                out["deficit"][i, t] = x[C["d"]] @ w
                out["flow"][i, t] = x[C["f"]] @ w
                out["bat_dc"][i, t] = x[C["dc"]] @ w
                out["cost"][i, t] = (obj - x[st.c_theta]) / max(st.cost, 1e-12)
        print(f"  simulated {n} scenarios x {T} stages in {time.time() - t_sim:.0f}s "
              f"({(time.time() - t_sim) / max(n * T, 1) * 1000:.1f} ms per stage LP)", flush=True)
        return out


def month_hours(ts):
    return ts.days_in_month * 24


def discount_factors(n, annual_rate):
    r = (1 + annual_rate) ** (1 / 12) - 1
    return [1 / (1 + r) ** t for t in range(n)]
