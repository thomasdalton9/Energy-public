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

Hybrid mode (p["hy"], built by hybrid.py; default OFF): the first hy["n_ind"] stages are individualised, plant by plant,
for the REEs in hy["hree"]: state = useful volume (hm3) of every reservoir (columns hVp, fixed per solve, so the cut
gradient is the column's reduced cost) + the inflow state z; water balance per reservoir with the cascade (outflow of the
reservoirs above), FPHA planes of volume / turbined flow / spill, run-of-river plants limited by turbine and by the water
reaching them, dated volume / outflow / turbine limits; the REE's block generation is tied to its plants' energy and its
stored energy s_r = kappa . V is defined for the switch (the last individualised stage hands (s, z) to the first REE
stage, so its Benders cuts live on s). Outside the individualised REEs and stages nothing changes.
"""
import math
import time

import highspy
import numpy as np

INF = highspy.kHighsInf
MWM = 2.63                                   # hm3 per (m3/s x month), NEWAVE's month of 2.63e6 s (= ree_energy.MWMONTH)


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
        hy = p.get("hy")
        self.hy = hy if (hy is not None and t < hy["n_ind"]) else None
        self.H = hy["hree"] if self.hy is not None else np.zeros(R, bool)
        self.nv_in = hy["nr"] if self.hy is not None else 0
        self.nv_out = hy["nr"] if (self.hy is not None and t < hy["n_ind"] - 1) else 0
        if self.hy is not None:
            self._hyb_columns(add, cost, nwf)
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
                if self.H[r]:
                    continue
                for a_k, b_k in nwf["fio_lines"][r]:
                    if a_k <= 0 and b_k >= 0:
                        continue
                    row([C["fio"][r], C["z"][r], C["uf"][r]], [1.0, -a_fio[r] * (1 - a_k) * p["sd"][m][r], -1.0],
                        -INF, float(a_fio[r] * (1 - a_k) * p["mu"][m][r] - fu[r] * b_k))
                if smax[r] > 0 and (self.c_gh[r, 1] != 0 or self.c_gh[r, 2] != 0):
                    for b in range(B):
                        self.r_gh[r, b] = row([C["g"][r, b]], [1.0], -INF, float(ghmax[r]))
                if not self.H[r] and (self.c_ev[r, 0] > 0 or self.c_ev[r, 1] != 0):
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
        if self.hy is not None:
            self._hyb_rows(row)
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
        self.cut_list = []
        self.retries = 0
        self.c_theta = int(C["theta"][0])

    # ------------------------------------------------------------------ hybrid (individualised) stages
    def _hyb_columns(self, add, cost, nwf):
        hy, t = self.hy, self.t
        st = hy["stage"][t]
        nr, nq = hy["nr"], hy["nq"]
        pen = float(nwf["evmin_cost"]) if nwf is not None else float(hy.get("pen", 0.0))   # penalid.dat VAZMIN = TURBMN = GHMIN
        acc = np.asarray(hy["acc65"], float)                           # MW per m3/s, whole cascade below, 65% volume
        self.hy_pen_q = pen * cost * acc                                # R$ (discounted, million) per m3/s short
        add("hV", (nr,), 0.0, np.maximum(st["vmax"], 0.0), 0.0)
        add("hVp", (nr,), 0.0, np.asarray(hy["vutil"], float), 0.0)     # incoming volume, fixed per solve
        add("hq", (nr,), 0.0, st["qmax"], 0.0)
        add("hsp", (nr,), 0.0, INF, hy.get("spill_cost", 0.0) * cost * acc)
        add("hg", (nr,), 0.0, np.maximum(st["pcap"], 0.0), 0.0)
        add("hmq", (nr,), 0.0, INF, self.hy_pen_q)                      # minimum outflow shortfall
        add("hmt", (nr,), 0.0, INF, self.hy_pen_q)                      # minimum turbined flow shortfall
        add("hmv", (nr,), 0.0, INF, self.p["vmin_cost"] * cost * acc / MWM)   # VMINT shortfall, per hm3
        add("hw", (nr,), 0.0, INF, self.p["slack_cost"] * cost * np.maximum(acc, 1.0) / MWM)   # unmet water loss, hm3
        add("hqr", (nq,), 0.0, st["qmax_ror"], 0.0)
        add("hur", (nq,), 0.0, INF, self.p["slack_cost"] * cost * np.maximum(st["rho_ror"], 1e-3))
        add("hgs", (nr + nq,), 0.0, INF, pen * cost)                    # ghmin shortfall (MWmed)
        nf = len(hy["fcap_k"])
        add("hvf", (nf,), 0.0, hy["fcap_v"], 0.0)                       # bottom part of a reservoir held by a fictitious twin

    def _hyb_rows(self, row):
        hy, t, C = self.hy, self.t, self.col
        st = hy["stage"][t]
        nr, nq, R = hy["nr"], hy["nq"], self.R
        w = self.w
        up_res, up_ror = hy["up_res"], hy["up_ror"]
        self.hr_w = np.zeros(nr, dtype=np.int32)
        for k in range(nr):
            cols = [C["hV"][k], C["hVp"][k], C["hq"][k], C["hsp"][k], C["hw"][k]]
            co = [1.0, -1.0, MWM, MWM, -1.0]
            for u in up_res[k]:
                cols += [C["hq"][u], C["hsp"][u]]
                co += [-MWM, -MWM]
            self.hr_w[k] = row(cols, co, 0.0, 0.0)
        self.hr_q = np.zeros(nq, dtype=np.int32)
        for i in range(nq):
            cols = [C["hqr"][i], C["hur"][i]]
            co = [1.0, -1.0]
            for u in up_ror[i]:
                cols += [C["hq"][u], C["hsp"][u]]
                co += [-1.0, -1.0]
            self.hr_q[i] = row(cols, co, -INF, 0.0)
        for k in range(nr):
            for g0, gv, gq, gs in st["planes"][k]:
                row([C["hg"][k], C["hV"][k], C["hVp"][k], C["hq"][k], C["hsp"][k]],
                    [1.0, -gv / 2, -gv / 2, -gq, -gs], -INF, float(g0))
            row([C["hq"][k], C["hsp"][k], C["hmq"][k]], [1.0, 1.0, 1.0], float(st["qmin"][k]), INF)
            if st["tmin"][k] > 0:
                row([C["hq"][k], C["hmt"][k]], [1.0, 1.0], float(st["tmin"][k]), INF)
            if st["vmin"][k] > 0:
                row([C["hV"][k], C["hmv"][k]], [1.0, 1.0], float(st["vmin"][k]), INF)
            if st["ghmin_res"][k] > 0:
                row([C["hg"][k], C["hgs"][k]], [1.0, 1.0], float(st["ghmin_res"][k]), INF)
        for i in range(nq):
            if st["ghmin_ror"][i] > 0:
                row([C["hqr"][i], C["hgs"][nr + i]], [float(st["rho_ror"][i]), 1.0], float(st["ghmin_ror"][i]), INF)
        # REE energy tie and stored energy at the switch
        for r in range(R):
            if not self.H[r]:
                continue
            ks = np.where(hy["res_ree"] == r)[0]
            qs = np.where(hy["ror_ree"] == r)[0]
            row([*C["g"][r], *[C["hg"][k] for k in ks], *[C["hqr"][i] for i in qs]],
                [*w, *[-1.0] * len(ks), *[-float(st["rho_ror"][i]) for i in qs]], 0.0, 0.0)
            kk = np.where(hy["kappa"][:, r] != 0)[0]
            ff = np.where(hy["fcap_r"] == r)[0]
            row([C["s"][r], *[C["hV"][k] for k in kk], *[C["hvf"][f] for f in ff]],
                [1.0, *[-float(hy["kappa"][k, r]) for k in kk], *[-float(hy["fcap_kap"][f]) for f in ff]], 0.0, 0.0)
        for f in range(len(hy["fcap_k"])):              # hvf = min(V, cap): the LP fills it as far as V allows
            row([C["hvf"][f], C["hV"][hy["fcap_k"][f]]], [1.0, -1.0], -INF, 0.0)

    def add_cut(self, intercept, pi_s, pi_z, pi_v=None):
        """theta >= intercept + pi_s . s + pi_z . z   (s, z = this stage's outgoing state)."""
        C = self.col
        cols = [self.c_theta, *C["s"], *C["z"]]
        coefs = [1.0, *(-np.asarray(pi_s)), *(-np.asarray(pi_z))]
        if self.nv_out > 0:
            cols += list(C["hV"])
            coefs += list(-np.asarray(pi_v, float))
        self.h.addRow(intercept, INF, len(cols), np.array(cols, dtype=np.int32), np.array(coefs, dtype=float))
        self.ncuts += 1
        self.cut_list.append((float(intercept), np.asarray(pi_s, float).copy(), np.asarray(pi_z, float).copy(),
                              None if pi_v is None or self.nv_out == 0 else np.asarray(pi_v, float).copy()))

    def solve(self, s_prev, z_prev, eps, v_prev=None):
        """One stage. Individualised stages also take v_prev (useful volumes of the reservoirs at the start of the month, hm3);
        after the solve self.v_out = end volumes (empty at the stage that hands over to the REE stages) and self.dv =
        d objective / d v_prev (the reduced cost of the fixed incoming-volume columns plus the plants' effect on the REE
        capacity rows)."""
        p, m, R = self.p, self.p["month"][self.t], self.R
        phi = p["phi"][m]
        zr = phi * z_prev + eps
        hy = self.hy
        # storable inflow + new PDE hydro energy - withdrawals (losses)
        wr = s_prev + self.alpha * p["mu"][m] + p["ena_add"][self.t] - p["losses"][self.t]
        d_ws, d_wz = np.ones(R), np.zeros(R)        # d(water RHS)/d(s_prev), d(water RHS)/d(zr)
        if hy is not None:
            st_h = hy["stage"][self.t]
            vp = np.asarray(v_prev, float)
            vcap = np.minimum(vp[hy["fcap_k"]], hy["fcap_v"])
            s_eq = hy["kappa"].T @ vp                # stored energy implied by the volumes, by REE
            np.add.at(s_eq, hy["fcap_r"], hy["fcap_kap"] * vcap)
        if self.nwf is not None:
            smax = np.asarray(p["smax"], float)
            inv = np.divide(1.0, smax, out=np.zeros(R), where=smax > 0)
            s_use = np.where(self.H, s_eq, s_prev) if hy is not None else s_prev
            e = np.clip(s_use * inv, 0.0, 1.0)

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
        lo = np.concatenate([zr, wr])
        hi = lo.copy()
        if hy is not None:
            lo[R:][self.H] = -INF                    # the REE water row is replaced by the plants' own balances
            hi[R:][self.H] = INF
            C = self.col
            self.h.changeColsBounds(hy["nr"], np.asarray(C["hVp"], dtype=np.int32), vp, vp)
            ena = np.maximum(p["mu"][m] + p["sd"][m] * zr, 0.0)
            ena_pos = (p["mu"][m] + p["sd"][m] * zr) > 0
            infl_r = st_h["coef_res"] * ena[hy["res_ree"]]
            infl_q = st_h["coef_ror"] * ena[hy["ror_ree"]]
            rw = MWM * (infl_r - st_h["loss_res"])
            self.h.changeRowsBounds(hy["nr"], self.hr_w, rw, rw)
            self.h.changeRowsBounds(hy["nq"], self.hr_q, np.full(hy["nq"], -INF), infl_q - st_h["loss_ror"])
        self.h.changeRowsBounds(2 * R, self.state_rows, lo, hi)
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
        self.dv = np.zeros(0)
        self.v_out = np.zeros(0)
        if hy is not None:
            cd = np.array(sol.col_dual)
            C = self.col
            dsH = np.where(self.H, ds, 0.0)
            self.dv = cd[C["hVp"]] + hy["kappa"] @ dsH   # capacity rows act through s_eq = kappa.V (+ capped parts)
            np.add.at(self.dv, hy["fcap_k"], hy["fcap_kap"] * dsH[hy["fcap_r"]] * (vp[hy["fcap_k"]] < hy["fcap_v"]))
            ds = np.where(self.H, 0.0, ds)
            # the plants' inflows depend on zr through the RHS of their balance rows
            dzr = np.zeros(R)
            np.add.at(dzr, hy["res_ree"], y[self.hr_w] * MWM * st_h["coef_res"] * p["sd"][m][hy["res_ree"]]
                      * ena_pos[hy["res_ree"]])
            np.add.at(dzr, hy["ror_ree"], y[self.hr_q] * st_h["coef_ror"] * p["sd"][m][hy["ror_ree"]]
                      * ena_pos[hy["ror_ree"]])
            dz = dz + phi * dzr
            if self.nv_out > 0:
                self.v_out = x[C["hV"]].copy()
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
        self.v0 = np.asarray(p["hy"]["v0"], float) if p.get("hy") is not None else np.zeros(0)

    def train(self, max_iter=200, passes=8, budget_s=1800, verbose=True):
        p, T = self.p, self.p["T"]
        t0 = time.time()
        for it in range(1, max_iter + 1):
            trials, costs = [], []
            for _ in range(passes):
                s, z, tot, path = p["s0"].copy(), p["z0"].copy(), 0.0, []
                v = self.v0.copy()
                for t in range(T):
                    eps = p["eps_first"] if t == 0 else p["openings"][t][self.rng.integers(len(p["openings"][t]))]
                    st = self.stages[t]
                    obj, s, z, *_rest, x, _y = st.solve(s, z, eps, v if st.nv_in else None)
                    v = st.v_out
                    tot += obj - x[st.c_theta]
                    path.append((s.copy(), z.copy(), v.copy()))
                trials.append(path)
                costs.append(tot)
            for t in range(T - 1, 0, -1):
                st = self.stages[t]
                for path in trials:
                    s_hat, z_hat, v_hat = path[t - 1]
                    vals, gs, gz, gv = [], [], [], []
                    for eps in p["openings"][t]:
                        obj, _s, _z, ds, dz, _x, _y = st.solve(s_hat, z_hat, eps, v_hat if st.nv_in else None)
                        vals.append(obj); gs.append(ds); gz.append(dz); gv.append(st.dv)
                    w = risk_weights(vals, p["cvar_lambda"], p["cvar_alpha"])
                    v = float(np.dot(w, vals))
                    pis = np.average(np.array(gs), axis=0, weights=w)
                    piz = np.average(np.array(gz), axis=0, weights=w)
                    prv = self.stages[t - 1]
                    piv = np.average(np.array(gv), axis=0, weights=w) if prv.nv_out else None
                    icpt = v - pis @ s_hat - piz @ z_hat - (piv @ v_hat if prv.nv_out else 0.0)
                    prv.add_cut(icpt, pis, piz, piv)
            lb, *_ = self.stages[0].solve(p["s0"], p["z0"], p["eps_first"], self.v0 if self.stages[0].nv_in else None)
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
            s, z, v = p["s0"].copy(), p["z0"].copy(), self.v0.copy()
            for t in range(T):
                st = self.stages[t]
                C = st.col
                eps = p["eps_first"] if t == 0 else p["openings"][t][rng.integers(len(p["openings"][t]))]
                m = p["month"][t]
                obj, s, z, _ds, _dz, x, y = st.solve(s, z, eps, v if st.nv_in else None)
                if st.hy is not None:
                    # individualised stage: plants' spill and shortfalls (energy at the 65% accumulated productivity)
                    acc = np.asarray(st.hy["acc65"], float)
                    out.setdefault("hyb_vol", np.zeros((n, st.hy["n_ind"], st.hy["nr"])))
                    out.setdefault("hyb_q", np.zeros((n, st.hy["n_ind"], st.hy["nr"])))
                    out["hyb_vol"][i, t] = x[C["hV"]] if st.nv_out else x[C["hV"]]
                    out["hyb_q"][i, t] = x[C["hq"]] + x[C["hsp"]]
                    sp_e = np.zeros(R)
                    np.add.at(sp_e, st.hy["res_ree"], x[C["hsp"]] * acc)
                    out["spill"][i, t] = np.where(st.H, sp_e, x[C["v"]])
                    short = np.zeros(R)
                    np.add.at(short, st.hy["res_ree"], (x[C["hmq"]] + x[C["hmt"]]) * acc)
                    out["evmin_short"][i, t] = np.where(st.H, short, 0.0)
                v = st.v_out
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
                    out["head_loss"][i, t] = np.where(st.H, 0.0, (1.0 - st.fc_now) * st.ec_now)
                    out["evap"][i, t] = np.where(st.H, 0.0, st.evap_now)
                    out["evmin_short"][i, t] = np.where(st.H, out["evmin_short"][i, t], x[C["evs"]])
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
