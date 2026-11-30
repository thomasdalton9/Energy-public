"""Small stochastic dual dynamic programming (SDDP) solver for a NEWAVE-style hydrothermal model, on HiGHS (highspy).

One linear stage problem per month (aggregated equivalent reservoirs, thermal plants, submarkets with interchange
limits and deficit), state = stored energy and the standardised inflow of the previous month (periodic AR(1)),
uncertainty = a fixed set of inflow openings per stage (historical residual vectors, so the REEs stay correlated),
risk measure = NEWAVE's CVaR mix: (1 - lambda) * expectation + lambda * CVaR_alpha (lambda 0.40, alpha 0.15 in the
PMO deck), Benders cuts on the expected-cost-to-go built in the backward pass.
"""
import math
import time

import highspy
import numpy as np

INF = highspy.kHighsInf


class Stage:
    """LP of one month. Columns: per REE s (storage out), g (turbined), v (spill), u (inflow slack), z (std. inflow),
    then thermals, deficits, excess, flows, theta."""

    def __init__(self, p, t):
        self.p, self.t = p, t
        R, J, K, F = p["n_ree"], p["n_th"], p["n_sub"], p["n_flow"]
        self.R, self.J, self.K, self.F = R, J, K, F
        m = p["month"][t]
        cost = p["discount"][t] * p["hours"][t] / 1e6          # R$/MWh x MWmed -> million R$ (discounted)
        self.cost = cost
        lb, ub, c = [], [], []
        # REE blocks
        for r in range(R):
            lb += [0.0, 0.0, 0.0, 0.0, -INF]
            ub += [p["smax"][r], p["ghmax"][t][r], INF, INF, INF]
            c += [0.0, 0.0, 0.0, p["slack_cost"] * cost, 0.0]
        self.c_th = 5 * R
        for j in range(J):
            lo = min(p["gmin"][t][j], p["gmax"][t][j])
            lb.append(lo)
            ub.append(p["gmax"][t][j])
            c.append(p["cvu"][j] * cost)
        self.c_def = self.c_th + J
        for k in range(K):
            lb.append(0.0); ub.append(INF); c.append(p["deficit_cost"] * cost)
        self.c_exc = self.c_def + K
        for k in range(K):
            lb.append(0.0); ub.append(INF); c.append(0.0)
        self.c_flow = self.c_exc + K
        for f in range(F):
            lb.append(0.0); ub.append(p["flow_max"][t][f]); c.append(0.0)
        self.c_theta = self.c_flow + F
        last = t == p["T"] - 1
        lb.append(0.0); ub.append(0.0 if last else INF); c.append(1.0)
        self.ncol = len(lb)

        h = highspy.Highs()
        h.setOptionValue("output_flag", False)
        h.setOptionValue("solver", "simplex")
        h.setOptionValue("presolve", "off")
        h.addVars(self.ncol, np.array(lb), np.array(ub))
        h.changeColsCost(self.ncol, np.arange(self.ncol, dtype=np.int32), np.array(c))
        rows_lo, rows_hi, starts, idx, val = [], [], [], [], []

        def add(cols, coefs, lo, hi):
            starts.append(len(idx)); idx.extend(cols); val.extend(coefs); rows_lo.append(lo); rows_hi.append(hi)

        # inflow rows: z_r = phi * z_prev + eps   (rows 0..R-1, bounds set per solve)
        for r in range(R):
            add([5 * r + 4], [1.0], 0.0, 0.0)
        # water rows: s - sd*z + g + v - u = s_prev + mu   (rows R..2R-1)
        for r in range(R):
            add([5 * r, 5 * r + 4, 5 * r + 1, 5 * r + 2, 5 * r + 3], [1.0, -p["sd"][m][r], 1.0, 1.0, -1.0], 0.0, 0.0)
        # demand balance per submarket (rows 2R..2R+K-1) and the fictitious node(s)
        self.r_bal = 2 * R
        nodes = p["nodes"]                       # list of node ids, first K are real submarkets
        for n_i, node in enumerate(nodes):
            cols, coefs = [], []
            if n_i < K:
                for r in range(R):
                    if p["ree_sub"][r] == node:
                        cols.append(5 * r + 1); coefs.append(1.0)
                for j in range(J):
                    if p["th_sub"][j] == node:
                        cols.append(self.c_th + j); coefs.append(1.0)
                cols += [self.c_def + n_i, self.c_exc + n_i]; coefs += [1.0, -1.0]
            for f, (a, b) in enumerate(p["flows"]):
                if b == node:
                    cols.append(self.c_flow + f); coefs.append(1.0)
                if a == node:
                    cols.append(self.c_flow + f); coefs.append(-1.0)
            rhs = p["net_load"][t][n_i] if n_i < K else 0.0
            add(cols, coefs, rhs, rhs)
        # interchange group limits (agrint.dat): sum of coef x flow <= limit
        for _name, members, lims in p.get("groups", []):
            lim = lims[t]
            if lim is None:
                continue
            cols, coefs = [], []
            for a, b, coef in members:
                if (a, b) in p["flows"]:
                    cols.append(self.c_flow + p["flows"].index((a, b))); coefs.append(coef)
            if cols:
                add(cols, coefs, -INF, float(lim))
        self.nrow = len(rows_lo)
        starts_a = np.array(starts, dtype=np.int32)
        h.addRows(self.nrow, np.array(rows_lo), np.array(rows_hi), len(idx), starts_a,
                  np.array(idx, dtype=np.int32), np.array(val))
        self.h = h
        self.state_rows = np.arange(2 * R, dtype=np.int32)
        self.ncuts = 0
        self.retries = 0

    def add_cut(self, intercept, pi_s, pi_z):
        """theta >= intercept + pi_s . s + pi_z . z   (s, z = this stage's outgoing state)."""
        R = self.R
        cols = [self.c_theta] + [5 * r for r in range(R)] + [5 * r + 4 for r in range(R)]
        coefs = [1.0] + list(-np.asarray(pi_s)) + list(-np.asarray(pi_z))
        self.h.addRow(intercept, INF, len(cols), np.array(cols, dtype=np.int32), np.array(coefs))
        self.ncuts += 1

    def solve(self, s_prev, z_prev, eps):
        p, m, R = self.p, self.p["month"][self.t], self.R
        phi = p["phi"][m]
        zr = phi * z_prev + eps
        wr = s_prev + p["mu"][m] + p["ena_add"][self.t]   # + run-of-river energy of new (PDE) hydro plants
        b = np.concatenate([zr, wr])
        self.h.changeRowsBounds(2 * R, self.state_rows, b, b)
        self.h.run()
        st = self.h.getModelStatus()
        if st != highspy.HighsModelStatus.kOptimal:
            # numerical stall with many cuts: re-solve from scratch, then with presolve and the dual simplex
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
        # d obj / d s_prev = dual of water row; d obj / d z_prev = phi * dual of inflow row
        ds = y[R:2 * R]
        dz = phi * y[:R]
        s_out = x[[5 * r for r in range(R)]]
        z_out = x[[5 * r + 4 for r in range(R)]]
        return obj, s_out, z_out, ds, dz, x, y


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
            # forward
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
            # backward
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
        """Forward simulation with the trained cuts: per scenario and stage, the outputs the workbook needs."""
        p, T = self.p, self.p["T"]
        rng = np.random.default_rng(seed)
        R, J, K = p["n_ree"], p["n_th"], p["n_sub"]
        out = {k: np.zeros((n, T, d)) for k, d in
               [("cmo", K), ("storage", R), ("hydro", R), ("spill", R), ("ena", R), ("thermal", J), ("deficit", K),
                ("flow", p["n_flow"]), ("slack", R)]}
        out["cost"] = np.zeros((n, T))
        for i in range(n):
            s, z = p["s0"].copy(), p["z0"].copy()
            for t in range(T):
                st = self.stages[t]
                eps = p["eps_first"] if t == 0 else p["openings"][t][rng.integers(len(p["openings"][t]))]
                m = p["month"][t]
                obj, s, z, _ds, _dz, x, y = st.solve(s, z, eps)
                out["cmo"][i, t] = y[st.r_bal:st.r_bal + K] / st.cost
                out["storage"][i, t] = s
                out["hydro"][i, t] = x[[5 * r + 1 for r in range(R)]]
                out["spill"][i, t] = x[[5 * r + 2 for r in range(R)]]
                out["slack"][i, t] = x[[5 * r + 3 for r in range(R)]]
                out["ena"][i, t] = p["mu"][m] + p["sd"][m] * z
                out["thermal"][i, t] = x[st.c_th:st.c_th + J]
                out["deficit"][i, t] = x[st.c_def:st.c_def + K]
                out["flow"][i, t] = x[st.c_flow:st.c_flow + p["n_flow"]]
                out["cost"][i, t] = (obj - x[st.c_theta]) / max(st.cost, 1e-12)
        return out


def month_hours(ts):
    return ts.days_in_month * 24


def discount_factors(n, annual_rate):
    r = (1 + annual_rate) ** (1 / 12) - 1
    return [1 / (1 + r) ** t for t in range(n)]


def cvar_check():
    w = risk_weights([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20], 0.4, 0.15)
    assert math.isclose(w.sum(), 1.0)
    return w
