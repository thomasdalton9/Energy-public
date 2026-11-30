"""Unit tests of the hybrid (individualised) stages: water balance, cascade, FPHA envelope, deck topology, cut gradients
against finite differences and cut validity. Run:  python3 south_america/newave/test_hybrid.py   (unittest, no extras).

The stage tests use a small synthetic system (no deck, no ONS data): REE 0 individualised = reservoir A -> reservoir B ->
run-of-river C, REE 1 an ordinary equivalent reservoir, one thermal plant, one submarket, two load blocks. The deck tests
read the PMO March 2026 deck only (no network)."""
import os
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import hybrid as hb  # noqa: E402
import sddp  # noqa: E402

MWM = 2.63


def toy_plant():
    return dict(name="TOY", rho_esp=0.009, qmax=400.0, avail=1.0, vutil=1000.0, vc=[300.0, 0.05, 0, 0, 0], vmin=500.0,
                cmont=None, cfuga=np.full(12, 250.0), perdas=1.0, tipo_perda=2, mw=1000.0, turbine=1,
                sets=[[2, 500.0, 120.0, 200.0]], ca=[0] * 5, evap=np.zeros(12))


def toy_problem(T=4, n_ind=2, hybrid_ree1=False, lam=0.0, n_open=1, seed=0):
    rng = np.random.default_rng(seed)
    R, J, K, B = 2, 1, 1, 2
    w = np.array([0.5, 0.5])
    pl = {}
    # three plants: A (reservoir, upstream), B (reservoir), C (run of river)
    stage = []
    for t in range(n_ind):
        planesA = np.array([[0.0, 0.0, 0.90, -0.002], [150.0, 0.0, 0.70, -0.002]])   # g <= 0.9 q ; g <= 150 + 0.7 q
        planesB = np.array([[0.0, 0.0, 0.80, -0.002]])
        stage.append(dict(month=1 + t, pcap=np.array([300.0, 200.0]), qmax=np.array([400.0, 300.0]), qmax_ror=np.array([500.0]),
                          rho_ror=np.array([0.5]), vmax=np.array([1000.0, 400.0]), vmin=np.zeros(2),
                          qmin=np.array([20.0, 10.0]), tmin=np.zeros(2), ghmin_res=np.zeros(2), ghmin_ror=np.zeros(1),
                          coef_res=np.array([0.5, 0.2]), coef_ror=np.array([0.1]), loss_res=np.array([5.0, 2.0]),
                          loss_ror=np.array([1.0]), planes=[planesA, planesB]))
    kappa = np.array([[0.30, 0.0], [0.20, 0.0]])
    hy = dict(nr=2, nq=1, n_ind=n_ind, hree=np.array([True, False]), vutil=np.array([1000.0, 400.0]), kappa=kappa,
              fcap_k=np.zeros(0, int), fcap_r=np.zeros(0, int), fcap_v=np.zeros(0), fcap_kap=np.zeros(0),
              acc65=np.array([1.4, 0.9]), spill_cost=0.0, pen=3000.0, up_res=[[], [0]], up_ror=[[1]],
              res_ree=np.array([0, 0]), ror_ree=np.array([0]), v0=np.array([600.0, 200.0]), stage=stage)
    months = [1 + (t % 12) for t in range(T)]
    mu = {m: np.array([300.0, 100.0]) for m in range(1, 13)}
    sd = {m: np.array([90.0, 30.0]) for m in range(1, 13)}
    phi = {m: np.array([0.5, 0.4]) for m in range(1, 13)}
    p = dict(
        T=T, months=months, month=months, hours=[720] * T, discount=[1.0] * T, n_ree=R, n_th=J, n_sub=K, nodes=[1, 5],
        n_flow=0, flows=[], ree_sub=[1, 1], th_sub=[1], smax=np.array([kappa[:, 0] @ np.array([1000.0, 400.0]), 500.0]),
        s0=np.array([kappa[:, 0] @ np.array([600.0, 200.0]), 250.0]), z0=np.zeros(R), eps_first=np.zeros(R),
        ghmax=[np.array([500.0, 300.0])] * T, ena_add=[np.zeros(R)] * T, losses=[np.zeros(R)] * T,
        alpha={m: np.array([1.0, 1.0]) for m in range(1, 13)}, fio_use={}, sto_use={}, nw=None, gh_add=[np.zeros(R)] * T,
        vmin=[np.full(R, np.nan)] * T, vmin_cost=0.0, gmax=[np.array([2000.0])] * T, gmin=[np.zeros(1)] * T,
        cvu=np.array([200.0]), deficit_cost=3000.0, slack_cost=6000.0, net_load=[np.array([[600.0, 900.0]])] * T,
        flow_max=[np.zeros((0, B))] * T, B=B, w=w, bat_p=[np.zeros(K)] * T, bat_e=[np.zeros(K)] * T, bat_eff=0.85,
        mu=mu, sd=sd, phi=phi, openings=[rng.normal(size=(n_open, R)) for _ in range(T)], cvar_alpha=0.15, cvar_lambda=lam,
        groups=[], hy=hy)
    return p


class StageTests(unittest.TestCase):
    def test_water_balance_and_cascade(self):
        p = toy_problem()
        model = sddp.SDDP(p)
        st = model.stages[0]
        v0 = p["hy"]["v0"]
        z_prev, eps = np.array([0.4, -0.2]), np.array([0.3, 0.1])
        obj, s, z, ds, dz, x, y = st.solve(p["s0"], z_prev, eps, v0)
        C, hs = st.col, p["hy"]["stage"][0]
        zr = p["phi"][1] * z_prev + eps
        np.testing.assert_allclose(z, zr, atol=1e-9)
        ena = np.maximum(p["mu"][1] + p["sd"][1] * zr, 0.0)
        q, sp, V = x[C["hq"]], x[C["hsp"]], x[C["hV"]]
        inflow = hs["coef_res"] * ena[0]
        out = q + sp
        # reservoir A: no upstream; reservoir B receives A's outflow; both lose their withdrawals / evaporation
        np.testing.assert_allclose(V[0], v0[0] + MWM * (inflow[0] - hs["loss_res"][0] - out[0]) + x[C["hw"]][0], atol=1e-6)
        np.testing.assert_allclose(V[1], v0[1] + MWM * (inflow[1] + out[0] - hs["loss_res"][1] - out[1]) + x[C["hw"]][1],
                                   atol=1e-6)
        # run-of-river C: turbines no more than the water that reaches it (B's outflow + its own inflow - withdrawal)
        qr = x[C["hqr"]][0]
        self.assertLessEqual(qr, hs["coef_ror"][0] * ena[0] - hs["loss_ror"][0] + out[1] + x[C["hur"]][0] + 1e-6)
        # REE energy tie: block-weighted REE generation = plants' energy; stored energy = kappa . V
        gen = (x[C["g"]][0] * p["w"]).sum()
        np.testing.assert_allclose(gen, x[C["hg"]].sum() + hs["rho_ror"][0] * qr, atol=1e-6)
        np.testing.assert_allclose(s[0], p["hy"]["kappa"][:, 0] @ V, atol=1e-6)
        # FPHA planes hold, minimum outflow holds
        for k in range(2):
            for g0, gv, gq, gs in hs["planes"][k]:
                self.assertLessEqual(x[C["hg"]][k], g0 + gv * (V[k] + v0[k]) / 2 + gq * q[k] + gs * sp[k] + 1e-6)
        self.assertTrue(np.all(out + x[C["hmq"]] >= hs["qmin"] - 1e-9))
        self.assertTrue(np.all(V <= hs["vmax"] + 1e-9) and np.all(V >= -1e-9))

    def test_gradients_match_finite_differences(self):
        p = toy_problem(T=4, n_ind=2)
        model = sddp.SDDP(p)
        # cost-to-go pressure so the volumes and the stored energy have a price: cuts of stage 0 (on V) and stage 1 (on s)
        model.stages[0].add_cut(8000.0, np.array([0.0, -2.0]), np.array([-5.0, -3.0]), np.array([-4.0, -6.0]))
        model.stages[1].add_cut(9000.0, np.array([-1.5, -2.5]), np.array([-4.0, -2.0]))
        for t, (v_in, s_in) in enumerate(((np.array([380.0, 120.0]), np.array([60.0, 90.0])),
                                          (np.array([300.0, 110.0]), np.array([55.0, 70.0])))):
            st = model.stages[t]
            z_in, eps = np.array([-0.6, 0.2]), np.array([-0.3, 0.1])
            obj, _s, _z, ds, dz, _x, _y = st.solve(s_in, z_in, eps, v_in)
            dv = st.dv.copy()
            for k in range(2):
                d = 0.05
                up, dn = v_in.copy(), v_in.copy()
                up[k] += d
                dn[k] -= d
                fd = (st.solve(s_in, z_in, eps, up)[0] - st.solve(s_in, z_in, eps, dn)[0]) / (2 * d)
                self.assertAlmostEqual(dv[k], fd, places=5, msg=f"stage {t} dV[{k}]")
            for r in range(2):
                d = 1e-3
                up, dn = z_in.copy(), z_in.copy()
                up[r] += d
                dn[r] -= d
                fd = (st.solve(s_in, up, eps, v_in)[0] - st.solve(s_in, dn, eps, v_in)[0]) / (2 * d)
                self.assertAlmostEqual(dz[r], fd, places=4, msg=f"stage {t} dz[{r}]")
            d = 0.05                                   # REE 1 is not individualised: its stored energy is a true state
            up, dn = s_in.copy(), s_in.copy()
            up[1] += d
            dn[1] -= d
            fd = (st.solve(up, z_in, eps, v_in)[0] - st.solve(dn, z_in, eps, v_in)[0]) / (2 * d)
            self.assertAlmostEqual(ds[1], fd, places=5, msg=f"stage {t} ds[1]")
            self.assertEqual(ds[0], 0.0)               # the individualised REE has no stored-energy state before the switch

    def test_cuts_are_valid_lower_bounds(self):
        """LP stages, one opening, risk neutral: a cut from the next stage's solution never exceeds that stage's value."""
        p = toy_problem(T=4, n_ind=2, lam=0.0, n_open=1, seed=2)
        model = sddp.SDDP(p)
        rng = np.random.default_rng(5)
        model.train(max_iter=6, passes=2, budget_s=60, verbose=False)
        for t in (1, 2):                                # stage t-1 cuts are built from stage t
            prev, st = model.stages[t - 1], model.stages[t]
            eps = p["openings"][t][0]
            for _ in range(15):
                s_hat = np.array([rng.uniform(20, 140), rng.uniform(0, 500)])
                z_hat = rng.normal(size=2)
                v_hat = np.array([rng.uniform(0, 1000), rng.uniform(0, 400)])
                # value of stage t at that state (its own cuts included) versus the best cut of stage t-1 at the same state
                obj = st.solve(s_hat, z_hat, eps, v_hat if st.nv_in else None)[0]
                best = max(c0 + ps @ s_hat + pz @ z_hat + (pv @ v_hat if pv is not None else 0.0)
                           for c0, ps, pz, pv in prev.cut_list)
                self.assertLessEqual(best, obj + 1e-4 * max(1.0, abs(obj)),
                                     msg=f"stage {t - 1} cuts overestimate stage {t}: {best} > {obj}")


class FphaTests(unittest.TestCase):
    def test_envelope_error_is_small_and_unbiased(self):
        p = toy_plant()
        planes, st = hb.fpha_planes(p, 1, curve=None, use_curve=False, k_max=4)
        self.assertLessEqual(len(planes), 4)
        self.assertLess(abs(st["mean_err_pct"]), 0.5)           # correction factor removes the mean bias
        self.assertLess(st["mean_abs_err_pct"], 8.0)
        # a concave function (no volume dependence: fixed level) is represented by tangent planes without raising them
        p2 = dict(p, cmont=np.full(12, 380.0), vutil=1.0)
        planes2, st2 = hb.fpha_planes(p2, 1, curve=None, use_curve=False, k_max=6)
        self.assertLess(st2["mean_abs_err_pct"], 1.0)

    def test_tailrace_segments(self):
        curve = [[0.0, 100.0, 10.0, 0.01, 0, 0, 0], [100.0, 300.0, 11.0, 0.0, 0, 0, 0]]
        v = hb.tail_level(curve, np.array([0.0, 50.0, 100.0, 250.0, 400.0]))
        np.testing.assert_allclose(v, [10.0, 10.5, 11.0, 11.0, 11.0])


class DeckTests(unittest.TestCase):
    def test_deck_settings_and_real_topology(self):
        d = hb.deck_settings()
        self.assertEqual(d["n_ind"], [12])
        self.assertTrue(d["fict_removed"])
        self.assertEqual(d["angle_deg"], 1.0)
        import ree_energy as re_
        P = re_.plant_data()
        real, down, twin = hb.real_topology(P)
        names = {P[i]["name"]: i for i in real}
        self.assertEqual(down[names["LAJEADO"]], names["ESTREITO TOC"])         # through the fictitious Norte chain
        self.assertEqual(down[names["TRES MARIAS"]], names["SOBRADINHO"])
        self.assertEqual(down[names["IRAPE"]], names["ITAPEBI"])
        self.assertFalse(any(P[i]["name"].startswith("FICT") for i in real))
        # Serra da Mesa's fictitious twin holds the bottom 55% of its useful volume (modif VOLMAX 55 %)
        f = [k for k in twin if P[k]["name"].startswith("FICT.SERRA")][0]
        self.assertAlmostEqual(P[f]["vutil"] / P[twin[f]]["vutil"], 0.55, places=2)

    def test_capacity_planes_cover_each_reservoir(self):
        import ree_energy as re_
        P = re_.plant_data()
        curves = hb.tailrace_curves()
        i = [k for k, p in P.items() if p["name"].startswith("FURNAS")][0]
        planes, st = hb.fpha_planes(P[i], 3, curves.get(i), True, k_max=4)
        self.assertEqual(len(planes), 4)
        self.assertLess(st["mean_abs_err_pct"], 5.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
