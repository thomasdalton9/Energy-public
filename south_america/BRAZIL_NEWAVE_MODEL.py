"""
Brazil NEWAVE-style long-term hydrothermal model (approximation of CEPEL's NEWAVE as run in the ONS/CCEE PMO).

WHAT IT IS
  A monthly stochastic dual dynamic programming (SDDP) model of the Brazilian interconnected system built on the
  structure of a real NEWAVE deck (PMO March 2026, CC0 copy in south_america/newave/deck_pmo_2026_03/, read with the
  open-source `inewave` parser) and refreshed every run from ONS open data:
    - 12 equivalent reservoirs (REEs) in 4 submarkets (SE/CO, S, NE, N) + the fictitious Imperatriz node;
    - stored energy now and its maximum per REE (ONS ear_ree_di, latest day);
    - energy inflows per REE: 1931-2017 rebuilt from the deck's natural flows (vazoes.dat) x plant productivities,
      scaled per REE to ONS's own ENA (ena_ree_di) on the overlap, ONS's monthly ENA from 2018; periodic AR(1) on
      the standardised series, 20 historical residual vectors per stage as openings (REEs stay correlated);
    - thermal plants: deck availability and minimum generation, variable cost (CVU) from ONS's latest PMO revision
      (cvu_usitermica_se, plant code = deck code);
    - load, non-simulated generation (small hydro, biomass, distributed generation), interchange limits, group
      limits (agrint.dat) and the deficit cost (R$/MWh) from the deck; centralised wind and solar from the deck's
      equivalent parks (pee.csv); months after 2030 repeat 2030;
    - NEWAVE's risk aversion: (1 - lambda) E + lambda CVaR_alpha with the deck's alpha 15%, lambda 40%; 12% a year
      discount rate.
  Output: the marginal operating cost (CMO, R$/MWh = the dual of each submarket's demand balance), storage,
  hydro/thermal generation and deficit, from a simulation of the trained policy over sampled inflow scenarios.

WHAT IT IS NOT (simplifications, all deliberate - listed on the workbook's Units sheet)
  Three representative-day load blocks (night 22-07h, solar day 07-17h, evening peak 17-22h, built from the deck's
  24 hourly blocks; NEWAVE: 3 load-level blocks, this deck 24), every month on the REE energy balance (the deck's
  hybrid NEWAVE runs individual plants to Mar 2027: optional --hybrid, newave/hybrid.py, default OFF), no hydro minimum generation (ghmin.dat), no GNL dispatch lag,
  no plant-by-plant expansion dates (all deck plants available from the start) and PAR(p) order 1. The REE balance
  carries NEWAVE's storage-dependent functions rebuilt from the deck (newave/ree_energy.py: controllable-energy
  correction, maximum hydro generation, minimum-outflow energy, evaporated energy, run-of-river losses to turbine
  limits). The first month
  uses the expected inflow (no DECOMP week-by-week detail). It is not CCEE's PLD (no floor/cap) and not ONS's CMO;
  the workbook sets its first months beside ONS's published weekly CMO for comparison.

Output: output/Data and Chart Outputs/brazil_newave_model.xlsx (native charts drawn here).
Usage: python3 south_america/BRAZIL_NEWAVE_MODEL.py [--iterations N] [--passes K] [--budget-min M] [--sims S]
"""
import argparse
import os
import sys
import time
from datetime import date

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(HERE, "newave"))

import newave_inputs as ni  # noqa: E402
import sddp  # noqa: E402
import xlsx_charts  # noqa: E402
import xlsx_notes  # noqa: E402

SCENARIO_LABEL = {"committed": "Committed (PMO Mar 2026 deck + PDE 2035 base-case additions)",
                  "pde": "PDE 2035 reference (committed + EPE's INDICATIVE expansion = plan, not committed)"}
SCENARIO_NOTE = {
    "committed": "Supply = the PMO deck's plants and its wind/solar parks (flat after 2027 = contracted), plus new thermal "
                 "plants of EPE's PDE 2035 BASE-case NEWAVE deck that the PMO deck lacks (e.g. Angra 3 from Feb 2033), "
                 "plus distributed solar (MMGD) growth after 2030 from the PDE 2035 dashboard (a forecast). No indicative "
                 "expansion: with load growing to 2035 this shows the system without EPE's planned additions.",
    "pde": "Committed scenario PLUS EPE's PDE 2035 reference-scenario expansion: the new thermal plants of the reference "
           "NEWAVE deck that the PMO deck lacks (generic gas 'GN 70%/100%' blocks, demand response, Manaus plants...) "
           "from their expt.d35 dates, and the growth of centralised wind and solar (after 2027) and biomass (after "
           "2028) generation of the PDE 2035 dashboard (TWh -> MWmed, split by submarket with the PMO deck's shares). "
           "New hydro plants of the reference deck are added from their machines' dates in exph.d35 (run-of-river energy, "
           "sheet 'PDE hydro': Telemaco Borba 118 MW from Jun 2034, Bem Querer 650 MW from Aug 2035; the deck's other "
           "new plants enter 2036-38, after the horizon). Batteries: the dashboard's battery capacity (0.6 GW 2028 to "
           "6.6 GW 2035; not in EPE's NEWAVE deck, which leaves them to its power-balance study) from January of each "
           "year, split by submarket in proportion to load (ASSUMPTION), 4 hours of storage (ASSUMPTION) and 85% round "
           "trip (ASSUMPTION), cycling within the representative day. NOT added: the rest of the dashboard's hydro "
           "capacity growth (+2.9 GW by 2035, power-only - pumped storage / repowering are not in EPE's NEWAVE deck "
           "and no plant list or location was found). This is EPE's plan, not committed projects: never sum it with "
           "the committed scenario.",
}
OUT = os.path.join(REPO, "output", "Data and Chart Outputs", "brazil_newave_model.xlsx")
CACHE = os.environ.get("NEWAVE_CACHE")          # optional local cache of ONS parquet files
HORIZON_END = "2035-12-01"                       # last reported month (PDE 2035 horizon)
SCENARIOS = {"committed": "brazil_newave_model.xlsx", "pde": "brazil_newave_model_pde2035.xlsx"}
BAT_HOURS = 4.0                                  # battery energy / power (ASSUMPTION)
BAT_EFF = 0.85                                   # round-trip efficiency (ASSUMPTION)
POST_MONTHS = 12                                # post-study months (end effect), not reported
N_OPEN = 20                                     # openings per stage, as in the deck (dger: 20 aberturas)
CVAR_ALPHA, CVAR_LAMBDA = 0.15, 0.40            # deck cvar.dat
DISCOUNT = 0.12                                 # deck dger.dat
SLACK_COST = 2 * 8291.25                        # R$/MWh for inflow slack (negative synthetic inflow), above deficit


def build(scenario="committed", start=None, horizon_end=None, system_scale=None, hybrid=False, hybrid_months=None,
          hybrid_rees=None):
    """hybrid=True (default OFF) individualises the hydro plants of the REEs in hybrid_rees (default: all) for the first
    hybrid_months stages (default: what the deck's ree.dat asks for, 12 months), see newave/hybrid.py.
    system_scale (back-test only): {"load": {sub: f}, "wind": {sub: f}, "solar": {sub: f}} scales the deck's
    sistema.dat market (not the c_adic ANDE/MMGD loads), the wind parks + EOL non-simulated and the solar parks + UFV
    non-simulated by submarket, so a past start runs on the system of its time."""
    ree = ni.ree_table()
    plants = ni.hydro_plants()
    state, ear_day = ni.ree_state(ree, CACHE)
    hist, cal = ni.ena_history(ree, plants, CACHE)
    mu, sd, phi, resid = ni.par1(hist)
    load, nonsim, lim, deficit = ni.system_tables()
    th, cvu_info = ni.thermals(CACHE)
    if start is None:
        start = (pd.Timestamp(ear_day) + pd.offsets.MonthBegin(1)).normalize()
    deck_end = pd.Timestamp(horizon_end or HORIZON_END)          # PMO deck ends Dec 2030; 2031-35 from the PDE 2035 growth
    n_report = (deck_end.year - start.year) * 12 + deck_end.month - start.month + 1
    T = n_report + POST_MONTHS
    months = ni.model_months(start, T)

    rees = list(ree.index)
    R = len(rees)
    nodes = [1, 2, 3, 4, ni.FICT]
    K = 4
    L = ni.by_month(load, months)
    # after the PMO deck (2030): the same calendar month of 2030 x PDE 2035 national load growth (base deck)
    pde_load = ni.pde_load_index()
    pmo_last = max(i for i in load.index if pd.Timestamp(i).year < 2100)
    load_factor = pd.Series(1.0, index=months)
    for m in months:
        if m > pmo_last:
            ref = pd.Timestamp(pmo_last.year, m.month, 1)
            yr = min(m.year, pd.Timestamp(pde_load.index.max()).year)
            load_factor[m] = float(pde_load[pd.Timestamp(yr, m.month, 1)] / pde_load[ref])
    L = L.mul(load_factor, axis=0)
    sc = system_scale or {}
    def fac(kind, k):
        return float(sc.get(kind, {}).get(k, 1.0))
    if sc.get("load"):
        adic = ni.by_month(ni.additional_loads(), months).reindex(columns=L.columns, fill_value=0)
        for k in L.columns:
            L[k] = adic[k] + (L[k] - adic[k]) * fac("load", k)
    N_small = ni.by_month(nonsim, months).reindex(columns=L.columns, fill_value=0)
    WS, WS_detail = ni.wind_solar(months)          # pee.csv equivalent wind and solar parks
    WS = WS.reindex(columns=L.columns, fill_value=0)
    if sc:
        for c in WS_detail.columns:
            WS_detail[c] = WS_detail[c] * fac("wind" if c.startswith("EOL") else "solar",
                                              {"SE": 1, "S": 2, "NE": 3, "N": 4}[c.split("_")[1]])
        WS = WS_detail.T.groupby(lambda c: {"SE": 1, "S": 2, "NE": 3, "N": 4}[c.split("_")[1]]).sum().T.reindex(
            columns=L.columns, fill_value=0)
    # PDE 2035 additions (MWmed) split by submarket with the PMO deck's own shares of each source
    g = __import__("inewave.newave", fromlist=["Sistema"]).Sistema.read(
        os.path.join(ni.DECK, "sistema.dat")).geracao_usinas_nao_simuladas
    g = g[pd.to_datetime(g.data).dt.year == 2026].groupby(["fonte", "codigo_submercado"]).valor.sum()
    def share(fonte):
        s_ = g.loc[fonte] if fonte in g.index.get_level_values(0) else pd.Series(dtype=float)
        return (s_ / s_.sum()) if s_.sum() else s_
    wsd = WS_detail.mean()
    def park_share(prefix):
        cols = [c for c in WS_detail.columns if c.startswith(prefix)]
        v = pd.Series({int({"SE": 1, "S": 2, "NE": 3, "N": 4}[c.split("_")[1]]): wsd[c] for c in cols})
        return v / v.sum()
    shares = {"mmgd": share("UFV MMGD"), "biomass": share("PCT"), "wind": park_share("EOL"), "solar": park_share("UFV")}
    PDE_ADD, PDE_DETAIL = ni.pde_renewables(months, shares, scenario)
    N = N_small + WS + PDE_ADD.reindex(columns=L.columns, fill_value=0)
    # thermal plants added from the PDE 2035 decks: base deck (contracted, e.g. Angra 3) in both scenarios,
    # reference deck (contracted + indicative) in the PDE scenario
    extra, x_av, x_gm = ni.pde_thermals("deck_caso_base" if scenario == "committed" else "deck_referencia", th.name,
                                        months)
    # new hydro plants of the same PDE deck (machines from exph.d35, run-of-river energy, see ni.pde_hydro)
    hyd_tab, hyd_ena, hyd_gh = ni.pde_hydro("deck_caso_base" if scenario == "committed" else "deck_referencia",
                                            plants.name, months, list(ree.index))
    th = th.assign(start=pd.Timestamp("2000-01-01"))
    if len(extra):
        extra = extra[extra.cvu.notna()]
        th = pd.concat([th, extra])
    lim_m = ni.by_month(lim, months)
    flows = [c for c in lim_m.columns if c[0] in nodes and c[1] in nodes]
    # NEWAVE's storage-dependent REE functions from the deck (ree_energy.py): FC, GHmax, EVMIN, EVAP, loss lines
    NWF = ni.ree_storage_functions(rees)
    ghmax_ree = np.array([max(NWF["gh"][mm][ri].sum() for mm in range(1, 13)) for ri in range(R)])   # at full storage

    # initial standardised inflow = the month before the start (mean of the days ONS has published)
    _, daily = ni.ons_ena_monthly(CACHE)
    prev = start - pd.offsets.MonthBegin(1)
    prev_days = daily[(daily.index >= prev) & (daily.index < start)]
    z0 = np.zeros(R)
    for i, r in enumerate(rees):
        x = prev_days[ree.at[r, "ons_name"]].mean()
        z0[i] = (x - mu.at[prev.month, r]) / sd.at[prev.month, r] if pd.notna(x) else 0.0

    # ---------- representative-day blocks (patamar.dat hourly shapes, pee.csv hourly wind/solar)
    blk_names, w, shp = ni.block_shapes(months)
    B = len(blk_names)
    pee_b, pee_name, pee_sub = ni.pee_block_shapes(months)
    nsim = __import__("inewave.newave", fromlist=["Sistema"]).Sistema.read(
        os.path.join(ni.DECK, "sistema.dat")).geracao_usinas_nao_simuladas
    nsim_t = ni.by_month(nsim.pivot_table(index="data", columns=["codigo_submercado", "indice_bloco"], values="valor",
                                          aggfunc="sum"), months).fillna(0)

    def pu(key, m):
        return shp[m].get(key, np.ones(B))

    def unit_shape(arr):
        mean = float((arr * w).sum())
        return arr / mean if mean > 0 else np.ones(B)

    net_b, flow_b = [], []
    for m in months:
        rows = []
        for k in nodes[:K]:
            ld = L.at[m, k] * pu(("load", k), m)
            gen = np.zeros(B)
            for (sub, blk) in nsim_t.columns:
                if sub == k:
                    f_ = fac("wind", k) if blk == 3 else fac("solar", k) if blk == 4 else 1.0
                    gen += nsim_t.at[m, (sub, blk)] * pu(("nonsim", k, blk), m) * f_
            for park, nm in pee_name.items():
                if pee_sub.get(park) == k:
                    gen += pee_b[(park, m)] * fac("wind" if nm.startswith("EOL") else "solar", k)
            # PDE additions with the shape of the matching source in this submarket
            eol = sum(pee_b[(pp, m)] for pp in pee_name if pee_sub.get(pp) == k and pee_name[pp].startswith("EOL"))
            ufv = sum(pee_b[(pp, m)] for pp in pee_name if pee_sub.get(pp) == k and pee_name[pp].startswith("UFV"))
            for item, shape in (("wind", unit_shape(np.asarray(eol, float)) if np.sum(eol) else np.ones(B)),
                                ("solar", unit_shape(np.asarray(ufv, float)) if np.sum(ufv) else np.ones(B)),
                                ("mmgd", unit_shape(pu(("nonsim", k, 8), m))),
                                ("biomass", unit_shape(pu(("nonsim", k, 2), m)))):
                if item in PDE_DETAIL.columns:
                    gen += PDE_DETAIL.at[m, item] * float(shares[item].get(k, 0.0)) * shape
            rows.append(ld - gen)
        net_b.append(np.array(rows))
        flow_b.append(np.array([float(lim_m.at[m, f]) * pu(("flow", f[0], f[1]), m) for f in flows]))
    # batteries (PDE scenario): dashboard GW by year, split by submarket load share (ASSUMPTION), 4 h (ASSUMPTION),
    # 85% round trip (ASSUMPTION)
    load_share = (L.loc[months[0], [1, 2, 3, 4]] / L.loc[months[0], [1, 2, 3, 4]].sum())
    BAT = ni.pde_batteries(months, load_share) if scenario == "pde" else pd.DataFrame(0.0, index=months,
                                                                                      columns=[1, 2, 3, 4])

    # ---------- hydro operating limits (deck curva.dat, dsvagua.dat; controllable share and evaporation from ree_energy)
    # controllable share of the inflow energy (deck: EC / ENA through the history, as NEWAVE; the rest is run-of-river)
    alpha_t = NWF["gamma"].reindex(index=range(1, 13), columns=rees).fillna(1.0)
    vmin_pen, vmin_pct = ni.vminop(months, rees)
    vmin_abs = vmin_pct.mul(state.loc[rees, "ear_max"].values, axis=1) / 100
    import ree_energy as re_
    P_ = re_.plant_data()
    acc65 = pd.Series({i: float(np.mean([sum(re_.productivity(P_[j], np.array([0.65]), mm)[0] for j in re_.chain(P_, i))
                                         for mm in range(1, 13)])) for i in P_})
    LOSS, LOSS_DETAIL = ni.water_losses(plants, months, acc=acc65, evaporation=False)   # withdrawals only
    LOSS = LOSS.reindex(columns=rees, fill_value=0.0)
    # inflow that never becomes generation or storage (EMPIRICAL CALIBRATION on ONS data, ni.unusable_inflow)
    UNUSE, UNUSE_TAB = ni.unusable_inflow(ree, CACHE, nwf=NWF)
    loss_m = LOSS.groupby(LOSS.index.month).mean().reindex(range(1, 13)).ffill().bfill()
    fio_u, sto_u = ni.inflow_use(UNUSE, {mm: mu.loc[mm, rees].values for mm in range(1, 13)}, alpha_t, loss_m, ree)

    rng = np.random.default_rng(20261)
    openings = []
    for t, m in enumerate(months):
        pool = resid[resid.index.month == m.month][rees].values
        pick = rng.choice(len(pool), size=min(N_OPEN, len(pool)), replace=False)
        openings.append(pool[pick])

    th_list = list(th.index)
    p = dict(
        T=T, n_report=n_report, months=months, month=[m.month for m in months], hours=[sddp.month_hours(m) for m in months],
        discount=sddp.discount_factors(T, DISCOUNT), n_ree=R, n_th=len(th_list), n_sub=K, nodes=nodes,
        n_flow=len(flows), flows=flows, ree_sub=[int(ree.at[r, "submarket"]) for r in rees],
        th_sub=[int(th.at[j, "submarket"]) for j in th_list],
        smax=state.loc[rees, "ear_max"].values, s0=np.minimum(state.loc[rees, "ear_now"].values,
                                                              state.loc[rees, "ear_max"].values),
        z0=z0, eps_first=np.zeros(R),
        ghmax=[ghmax_ree + hyd_gh.loc[m, rees].values for m in months],
        ena_add=[hyd_ena.loc[m, rees].values for m in months],
        losses=[LOSS.loc[m, rees].values for m in months],
        alpha={mm: alpha_t.loc[mm, rees].values for mm in range(1, 13)},
        fio_use=fio_u, sto_use=sto_u,
        nw=NWF, gh_add=[hyd_gh.loc[m, rees].values for m in months],
        vmin=[vmin_abs.loc[m, rees].values for m in months],
        vmin_cost=float(max(vmin_pen.values())) if vmin_pen else 0.0,
        # PMO plants: deck availability, term minimum (months 1-12 = 2026, 13 = later); PDE plants: their monthly
        # expt.d35 schedule
        gmax=[np.array([x_av.at[m, j] if j in x_av.columns else th.at[j, "mw_avail"] for j in th_list]) for m in months],
        gmin=[np.array([x_gm.at[m, j] if j in x_gm.columns else
                        th.at[j, f"gmin_{m.month}" if m.year == 2026 else "gmin_13"] for j in th_list]) for m in months],
        cvu=th.loc[th_list, "cvu"].values,
        deficit_cost=deficit, slack_cost=SLACK_COST,
        net_load=net_b, flow_max=flow_b, B=B, w=w, block_names=blk_names,
        bat_p=[BAT.loc[m, [1, 2, 3, 4]].values for m in months],
        bat_e=[BAT.loc[m, [1, 2, 3, 4]].values * BAT_HOURS for m in months], bat_eff=BAT_EFF,
        mu={mm: mu.loc[mm, rees].values for mm in range(1, 13)},
        sd={mm: sd.loc[mm, rees].values for mm in range(1, 13)},
        phi={mm: phi.loc[mm, rees].values for mm in range(1, 13)},
        openings=openings, cvar_alpha=CVAR_ALPHA, cvar_lambda=CVAR_LAMBDA,
        groups=ni.interchange_groups(months),
    )
    hyb_meta = {}
    if hybrid:
        import hybrid as hb
        import ree_energy as re2
        dset = hb.deck_settings()
        n_ind = int(hybrid_months or max(dset["n_ind"]))
        h_rees = list(hybrid_rees) if hybrid_rees else list(rees)
        raw = hb.natural_ena(re2.plant_data(), ni.AS_OF)        # whole natural flow x productivity (validation only)
        rm = mu                                                  # plant inflow = deck mean incremental flow x ENA(t) / mean ENA
        hy, hyb_meta = hb.build(re2.plant_data(), rees, h_rees, list(months[:n_ind]), mu, sd, rm,
                                state.loc[rees, "ear_max"].values, state.loc[rees, "ear_now"].values,
                                as_of=ni.AS_OF, cache=CACHE, hist_end=ni.AS_OF)
        hy["v0"], hy["v0_day"], hyb_meta["v0"] = hb.initial_volumes(hy, re2.plant_data(), rees, state.loc[rees], CACHE,
                                                                     ni.AS_OF)
        ons_m, _ = ni.ons_ena_monthly(CACHE)
        hyb_meta["ena_check"] = hb.ena_check(raw, ons_m, dict(ree["ons_name"]))
        hyb_meta["deck"] = dset
        hyb_meta["n_ind"] = n_ind
        p["hy"] = hy
    meta = dict(ree=ree, plants=plants, hyb=hyb_meta, state=state, ear_day=ear_day, cal=cal, mu=mu, sd=sd, phi=phi, th=th,
                cvu_info=cvu_info, L=L, N=N, N_small=N_small, WS=WS, WS_detail=WS_detail, lim=lim_m, scenario=scenario,
                PDE_ADD=PDE_ADD, PDE_DETAIL=PDE_DETAIL, load_factor=load_factor,
                hyd_tab=hyd_tab, BAT=BAT, blk_names=blk_names, LOSS_DETAIL=LOSS_DETAIL, alpha_t=alpha_t,
                UNUSE=UNUSE, UNUSE_TAB=UNUSE_TAB, NWF=NWF, fio_u=fio_u, sto_u=sto_u,
                vmin_pct=vmin_pct, rees=rees, th_list=th_list, deficit=deficit)
    return p, meta


def ons_cmo_weekly():
    out = []
    for y in (date.today().year - 1, date.today().year):
        d = ni.ons_parquet("cmo_se", f"CMO_SEMANAL_{y}", CACHE)
        if d is not None:
            out.append(d)
    d = pd.concat(out)
    d["week"] = pd.to_datetime(d.din_instante)
    d["cmo"] = pd.to_numeric(d.val_cmomediasemanal.astype(str), errors="coerce")
    w = d.pivot_table(index="week", columns="id_subsistema", values="cmo", aggfunc="mean")
    return w.rename(columns={"SE": "SE/CO", "S": "S", "NE": "NE", "N": "N"})


def pct(a, q):
    return np.percentile(a, q, axis=0)


HYBRID_NOTES = [
    "",
    "HYBRID NEWAVE - INDIVIDUALISED FIRST STAGES (this run; newave/hybrid.py, switch --hybrid, default OFF)",
    "WHAT THE DECK ASKS FOR (read from the PMO March 2026 deck): ree.dat gives every REE 'mes/ano fim individualizado' = 3/2027, "
    "i.e. Mar 2026 - Feb 2027 (12 months) are run plant by plant for all 12 REEs and the REE (equivalent reservoir) "
    "representation starts in Mar 2027; REMOCAO DE FICT. = 0 (fictitious plants removed, real cascade); dger.dat "
    "FUNCAO DE PROD. UHE = 0 (FPHA), REPRESENT.SUBMOT. = 2 (machine sets by plant), final simulation individualised "
    "(NOT built: the final simulation here runs the trained policy as in the REE model); tratamento-fpha.csv "
    "'reducao de cortes por angulo, padrao 1.0' (FPHA planes whose normals differ by < 1 degree are merged).",
    "WHAT IS BUILT: per reservoir (monthly-regulation plant with a useful volume, 65 plants) a state in hm3 (Benders cuts "
    "on every volume and on the inflow state), water balance with 2.63 hm3 per m3/s-month, the real cascade (outflow of "
    "the reservoirs above, same month: no travel time), withdrawals (dsvagua.dat) and evaporation (hidr coefficient x "
    "area at 65%), minimum outflow (hidr / modif VAZMIN / VAZMINT) and turbined-flow limits (modif TURBMINT / TURBMAXT, "
    "machine sets) and dated end-of-month volume limits (modif VMAXT flood-control volumes, VMINT) as soft constraints at "
    "penalid.dat's R$3,179.35/MWh (VMINT: the VminOp penalty), ghmin.dat minimum generation; 93 run-of-river plants "
    "generate fixed productivity x turbined flow up to the water that reaches them; generation of each reservoir by FPHA: "
    "planes in average volume, turbined flow and spill of the exact function productivity x q x (level(V) - tailrace(q + "
    "spill) - losses) built from hidr.dat polynomials and polinjus.csv (tailrace curve 001), tangent planes at a 7x7x4 "
    "grid raised to be upper bounds on the grid, merged below 1 degree and reduced to 4 per plant and month; because the "
    "head x flow cross term makes the function non-concave the planes overestimate, so each plant's planes are scaled by "
    "a CORRECTION FACTOR (mean exact / mean envelope over the operating region, 0.91-0.99; CALIBRATION to the physical "
    "function, never to prices; residual mean absolute error 0.3-7% per plant, sheet 'Hybrid FPHA fit').",
    "LINKS TO THE REST OF THE MODEL: the REE's block generation equals its plants' energy (hydro per block is limited by "
    "GHmax(e) of the REE as before); the REE's stored energy s = kappa . V (MWmonth per hm3, the deck's accumulated "
    "productivities integrated over the volume, plant by plant, scaled per REE so that all reservoirs full = ONS EARmax; "
    "linear = the chord of NEWAVE's slightly convex EA(x), up to 2% high at 65% volume; a fictitious twin plant that "
    "holds only the bottom part of a real reservoir - Serra da Mesa's Norte twin = bottom 55% (modif VOLMAX) - counts "
    "min(V, cap)); at the last individualised stage s is handed to the first REE stage, whose Benders cuts live on s. "
    "Initial volumes = ONS reservoir-level stored-energy % (ear_reservatorio_di, cod_resplanejamento = deck plant code) "
    "x useful volume; they reproduce ONS's REE-level stored energy within 1-3% except Norte ('Hybrid initial volumes'). "
    "INFLOWS (DERIVED, simplification): each plant's incremental natural flow (vazoes.dat, history before the run date, "
    "calendar-month mean, between the plant and the reservoirs above it) x ENA_r(t) / mean ENA_r of that month: "
    "all plants of an REE share the REE's relative inflow anomaly (NEWAVE's hybrid mode has plant-level PAR(p) series); "
    "negative sampled ENA is clipped at 0. The anomaly is a ratio because ONS's ENA is NOT on the same scope as a REE's own "
    "plants: whole natural flow x productivity of the REE's plants matches ONS ENA at scale 0.98-1.03 (R2 >= 0.999) for "
    "SUDESTE, SUL, NORDESTE, NORTE, MANAUS-AMAPA, IGUACU but 1.39 / 1.78 for PARANA / PARANAPANEMA (ONS counts the "
    "downstream Itaipu energy of their water there) and 0.37 for ITAIPU, so an ENA-based scale would inflate or deflate the "
    "plants' water ('Hybrid ENA check').",
    "NOT BUILT / DESIGN NOTE: (1) plant-level stochastic inflows (PAR(p) per gauging post with the deck's spatial "
    "correlation) would replace the REE anomaly and add one inflow state per post; (2) the first month uses the REE's "
    "expected inflow, not the DECOMP weekly detail / vazpast; (3) travel time between plants, backwater effect on the "
    "tailrace (polinjus curves 002-005), maximum outflow limits (VAZMAXT, RHQ/RHV restrictions) and the electrical "
    "restrictions written on plants (restricao-eletrica.csv) are not modelled; (4) the planes use the monthly mean "
    "turbined flow (not per block); block generation is only limited at the REE level; (5) the individualised final "
    "simulation (dger TIPO SIMUL. FINAL) and the NEWAVE conversion rule of plant volumes to REE energy at the switch "
    "are approximated by kappa; (6) all plants of a REE share its stage count - the deck's per-REE end dates are all "
    "Mar 2027, so a partial list would need one mixed stage layout per REE (the code individualises any closed set of "
    "REEs, `hybrid_rees`).",
]


def report(p, meta, log, sim, out_path, run_s):
    months = p["months"][:p["n_report"]]
    n = p["n_report"]
    subs = ["SE/CO", "S", "NE", "N"]
    rees = meta["rees"]
    ree = meta["ree"]

    cmo = sim["cmo"][:, :n, :]
    cmo_tab = pd.DataFrame(index=months)
    for k, s in enumerate(subs):
        cmo_tab[f"{s} mean"] = cmo[:, :, k].mean(axis=0).round(1)
    for k, s in enumerate(subs):
        cmo_tab[f"{s} P10"] = pct(cmo[:, :, k], 10).round(1)
        cmo_tab[f"{s} P50"] = pct(cmo[:, :, k], 50).round(1)
        cmo_tab[f"{s} P90"] = pct(cmo[:, :, k], 90).round(1)
    cmo_tab.index.name = "month"
    # CMO by representative-day block (mean of scenarios)
    cb = sim["cmo_b"][:, :n, :, :].mean(axis=0)            # month x submarket x block
    cmo_blk = pd.DataFrame(index=months)
    for k, s_ in enumerate(subs):
        for b, bn in enumerate(meta["blk_names"]):
            cmo_blk[f"{s_} {bn}"] = cb[:, k, b].round(1)
    cmo_blk.index.name = "month"

    # storage by submarket (% of max)
    st = sim["storage"][:, :n, :]
    smax = p["smax"]
    sto = pd.DataFrame(index=months)
    for k, s in enumerate(subs):
        idx = [i for i, r in enumerate(rees) if ree.at[r, "submarket"] == k + 1]
        tot = smax[idx].sum()
        v = st[:, :, idx].sum(axis=2) / tot * 100 if tot > 0 else np.zeros(st.shape[:2])
        sto[f"{s} mean %"] = v.mean(axis=0).round(1)
        sto[f"{s} P10 %"] = pct(v, 10).round(1)
        sto[f"{s} P90 %"] = pct(v, 90).round(1)
    sin = st.sum(axis=2) / smax.sum() * 100
    sto.insert(0, "SIN mean %", sin.mean(axis=0).round(1))
    sto.insert(1, "SIN P10 %", pct(sin, 10).round(1))
    sto.insert(2, "SIN P90 %", pct(sin, 90).round(1))
    sto["VminOp shortfall SIN MWmonth (mean)"] = sim["viol"][:, :n, :].sum(axis=2).mean(axis=0).round(0)
    sto["Scenarios below VminOp %"] = ((sim["viol"][:, :n, :].sum(axis=2) > 1).mean(axis=0) * 100).round(1)
    sto.index.name = "month"

    # generation (average MW, mean over scenarios)
    gen = pd.DataFrame(index=months)
    th = meta["th"]
    for k, s in enumerate(subs):
        hidx = [i for i, r in enumerate(rees) if ree.at[r, "submarket"] == k + 1]
        tidx = [i for i, j in enumerate(meta["th_list"]) if th.at[j, "submarket"] == k + 1]
        gen[f"{s} hydro MW"] = sim["hydro"][:, :n, hidx].sum(axis=2).mean(axis=0).round(0)
        gen[f"{s} thermal MW"] = sim["thermal"][:, :n, tidx].sum(axis=2).mean(axis=0).round(0)
        gen[f"{s} deficit MW"] = sim["deficit"][:, :n, k].mean(axis=0).round(1)
        gen[f"{s} wind + solar parks MW"] = [round(meta["WS"].at[m, k + 1], 0) for m in months]
        gen[f"{s} other non-simulated MW"] = [round(meta["N_small"].at[m, k + 1], 0) for m in months]
        gen[f"{s} PDE 2035 additions (wind/solar/biomass/MMGD) MW"] = [round(meta["PDE_ADD"].at[m, k + 1], 0)
                                                                       for m in months]
        gen[f"{s} load MW"] = [round(meta["L"].at[m, k + 1], 0) for m in months]
    for k, s_ in enumerate(subs):
        gen[f"{s_} battery MW"] = [round(meta["BAT"].at[m, k + 1], 0) for m in months]
        gen[f"{s_} battery discharge MW (month avg)"] = sim["bat_dc"][:, :n, k].mean(axis=0).round(1)
    gen["SIN thermal MW"] = sim["thermal"][:, :n, :].sum(axis=2).mean(axis=0).round(0)
    gen["SIN withdrawals MW"] = [round(meta["LOSS_DETAIL"].at[m, "withdrawals MW"], 0) for m in months]
    gen["SIN evaporation MW"] = sim["evap"][:, :n, :].sum(axis=2).mean(axis=0).round(0)
    gen["SIN inflow head correction MW (+ = lost vs 65% storage)"] = sim["head_loss"][:, :n, :].sum(axis=2).mean(
        axis=0).round(0)
    gen["SIN minimum-outflow energy not met MW"] = sim["evmin_short"][:, :n, :].sum(axis=2).mean(axis=0).round(1)
    gen["Deficit risk SIN % of scenarios"] = ((sim["deficit"][:, :n, :].sum(axis=2) > 1).mean(axis=0) * 100).round(1)
    gen.index.name = "month"

    thp = pd.DataFrame({
        "name": th.loc[meta["th_list"], "name"].values,
        "submarket": [subs[int(x) - 1] for x in th.loc[meta["th_list"], "submarket"]],
        "CVU R$/MWh": th.loc[meta["th_list"], "cvu"].round(2).values,
        "CVU / plant source": th.loc[meta["th_list"], "cvu_source"].values,
        "available from": [str(pd.Timestamp(x).date()) if pd.Timestamp(x).year > 2000 else "start"
                           for x in th.loc[meta["th_list"], "start"]],
        "available MW": th.loc[meta["th_list"], "mw_avail"].round(1).values,
        "mean MW first 12 months": sim["thermal"][:, :min(12, n), :].mean(axis=(0, 1)).round(1),
        "mean MW whole horizon": sim["thermal"][:, :n, :].mean(axis=(0, 1)).round(1),
    }, index=pd.Index(meta["th_list"], name="deck code")).sort_values("CVU R$/MWh")

    rtab = pd.DataFrame({
        "REE": ree.loc[rees, "name"].values, "ONS name": ree.loc[rees, "ons_name"].values,
        "submarket": [subs[int(x) - 1] for x in ree.loc[rees, "submarket"]],
        "EAR max MWmonth": meta["state"].loc[rees, "ear_max"].round(0).values,
        "EAR start MWmonth": meta["state"].loc[rees, "ear_now"].round(0).values,
        "hydro max MW": np.round(p["ghmax"][0], 0),
        "ENA mean MWmed (history)": meta["mu"][rees].mean().round(0).values,
        "rebuilt-ENA scale vs ONS": meta["cal"].loc[rees, "scale"].values,
        "R2 vs ONS (overlap)": meta["cal"].loc[rees, "r2_overlap"].values,
        "z0 (std. inflow, month before start)": np.round(p["z0"], 2),
        "controllable share of inflow (deck, mean of months)": np.round(meta["alpha_t"][rees].mean().values, 3),
        "VminOp % of EARmax (first month)": meta["vmin_pct"].iloc[0][rees].values,
        "usable run-of-river share (mean of months)": np.round(np.mean([meta["fio_u"][mm] for mm in range(1, 13)],
                                                                       axis=0), 3),
        "usable storable share (mean of months)": np.round(np.mean([meta["sto_u"][mm] for mm in range(1, 13)],
                                                                   axis=0), 3),
    }, index=pd.Index(rees, name="deck REE code"))
    ut = meta["UNUSE_TAB"]
    unuse = pd.DataFrame({
        "SIN ENA MWmed": ut["ENA"].sum(axis=1).round(0),
        "SIN hydro generation MWmed": ut["hydro generation"].sum(axis=1).round(0),
        "SIN change in storage MWmed": ut["change in storage"].sum(axis=1).round(0),
        "SIN unusable (residual) MWmed": ut["residual"].sum(axis=1).round(0),
    })
    if "modelled" in ut.columns.get_level_values(0):
        unuse["of which removed by the deck functions MWmed"] = ut["modelled"].sum(axis=1).round(0)
    unuse["share of ENA"] = (unuse["SIN unusable (residual) MWmed"] / unuse["SIN ENA MWmed"]).round(3)
    unuse["calibrated share for this calendar month (after the deck functions)"] = [round(float(meta["UNUSE"].iloc[:, 0][d.month]), 3)
                                                         for d in unuse.index]
    unuse.index.name = "month"
    # NEWAVE storage functions per REE (deck) and the run-of-river loss lines
    nwf = meta["NWF"]
    ftab = nwf["table"].copy()
    ftab.insert(0, "REE", ree.loc[rees, "name"].values)
    ftab.insert(1, "EARmax ONS (MWmonth)", meta["state"].loc[rees, "ear_max"].round(0).values)
    ftab["controllable share of inflow (mean of months)"] = np.round(meta["alpha_t"][rees].mean().values, 3)
    ftab.index.name = "deck REE code"
    ltab = nwf["lines_table"].copy()
    ltab.insert(0, "REE", ree.loc[rees, "name"].values)
    ltab.index.name = "deck REE code"

    # ONS weekly CMO beside the model's first months
    try:
        w = ons_cmo_weekly()
        wm = w.resample("MS").mean()
        cmp_ = pd.DataFrame(index=months[:6])
        for s in subs:
            cmp_[f"{s} model mean"] = cmo_tab.loc[months[:6], f"{s} mean"].values
            cmp_[f"{s} ONS weekly CMO (month mean)"] = wm.reindex(months[:6])[s].round(2).values if s in wm else np.nan
        cmp_.index.name = "month"
        weekly = w[w.index >= months[0] - pd.Timedelta(days=60)].round(2)
        weekly.index.name = "week (ONS operating week start)"
    except Exception as e:   # noqa: BLE001
        print("ONS CMO comparison skipped:", e)
        cmp_, weekly = pd.DataFrame(), pd.DataFrame()

    conv = pd.DataFrame(log).set_index("iteration")
    label = SCENARIO_LABEL[meta["scenario"]]
    summary = pd.DataFrame({"value": [
        label, str(months[0].date()), str(months[-1].date()), p["T"], len(p["openings"][0]), len(rees), p["n_th"],
        str(pd.Timestamp(meta["ear_day"]).date()), meta["cvu_info"], meta["deficit"], CVAR_ALPHA, CVAR_LAMBDA, DISCOUNT,
        len(log), round(log[-1]["lower_bound"], 1) if log else None, sim["cmo"].shape[0], round(run_s / 60, 1)]},
        index=["scenario", "first month", "last reported month", "stages incl. post-study", "openings per stage", "REEs",
               "thermal plants", "storage as of (ONS)", "thermal CVU", "deficit cost R$/MWh", "CVaR alpha",
               "CVaR lambda", "discount rate (annual)", "SDDP iterations", "lower bound (million R$, discounted)",
               "simulated scenarios", "run time (min)"])
    summary.index.name = "item"

    notes = [
        "SCENARIO",
        label + ". " + SCENARIO_NOTE[meta["scenario"]],
        "",
        "WHAT THIS IS",
        "An approximation of CEPEL's NEWAVE (the long-term model behind ONS's monthly operation programme, PMO): monthly "
        "stochastic dual dynamic programming over 12 equivalent reservoirs (REEs) in 4 submarkets, solved with an "
        "open-source SDDP written on HiGHS. Structure from a real NEWAVE deck (PMO March 2026, CC0 copy of "
        "github.com/henriquengmail/newave-horario); storage, inflows and thermal costs refreshed from ONS open data "
        "every run. It is NOT ONS's CMO nor CCEE's PLD: compare with the 'vs ONS CMO' sheet.",
        "",
        "UNITS",
        "CMO = marginal operating cost, R$/MWh (dual of each submarket's monthly demand balance, undiscounted). Storage "
        "= stored energy, % of the REE maximum (ONS EAR max). Generation, load, deficit = average MW over the month. "
        "Load = sistema.dat market + c_adic.dat additional loads (ANDE, CONS.ITAIPU, MMGD - the MMGD load offsets the "
        "MMGD in the non-simulated generation, as in NEWAVE). "
        "Costs in the convergence table = million R$, discounted at 12% a year.",
        "",
        "INPUTS AND SOURCES",
        f"Stored energy per REE: ONS ear_ree_di as of {pd.Timestamp(meta['ear_day']).date()}. Inflows (ENA) per REE: ONS "
        "ena_ree_di monthly means from 2018; 1931-2017 rebuilt from the deck's natural flows (vazoes.dat, m3/s per gauge) "
        "x each plant's incremental flow x the productivity (MW per m3/s at nominal head, hidr.dat) of the plant and the "
        "plants below it in the same REE, scaled per REE to ONS's ENA on the overlap (scale and R2 on 'REEs'). Inflow "
        "model: periodic AR(1) on the standardised series; 20 historical residual vectors per stage (fixed seed) as "
        f"openings. Thermal CVU: {meta['cvu_info']} (plant code = deck code), deck clast.dat where ONS lists none. "
        "Thermal availability = installed x max capacity factor x (1 - TEIF) x (1 - planned unavailability), minimum "
        "generation from term.dat. Load, non-simulated generation (small hydro, biomass, distributed generation and the "
        "other blocks of sistema.dat), interchange limits and deficit cost from the deck's sistema.dat; centralised wind "
        "and solar from the deck's equivalent parks (pee.csv: EOL/UFV per submarket, deterministic generation per month "
        "and block, as the deck's GER.EOLICA = 3), monthly mean of the 24 equal blocks; both are must-run injections "
        "(surplus absorbed); months after 2030 repeat 2030, except load = the same month of 2030 x the PDE 2035 base "
        "deck's national load growth (all 11 planning subsystems) and the PDE 2035 additions in 'SCENARIO'; months after "
        "Dec 2035 (when the horizon is extended) hold the 2035 system and load - no growth is assumed beyond the plan. "
        "Hydro maximum per REE = NEWAVE's GHmax function of storage ('REE functions').",
        "",
        "SIMPLIFICATIONS (vs NEWAVE)",
        "Three representative-day load blocks per month - night 22-07h (9 h), solar day 07-17h (10 h), evening peak "
        "17-22h (5 h) - built from the deck's 24 hourly blocks (patamar.dat load, interchange and non-simulated shapes; "
        "pee.csv hourly wind and solar; agrint.dat hourly group limits): mean of each block's hours (NEWAVE groups "
        "hours by load level instead); the CMO is given per block ('CMO by block') and as the duration-weighted month "
        "mean ('CMO'). HYDRO, AS NEWAVE'S EQUIVALENT RESERVOIR (functions rebuilt plant by plant from the deck, "
        "newave/ree_energy.py; sheet 'REE functions'): per plant, productivity = specific productivity x net head "
        "(volume-level polynomial or modif CMONT, mean tailrace or modif CFUGA, hydraulic losses); accumulated down the "
        "cascade (confhd, fictitious plants for other submarkets); reservoirs = monthly regulation, all at the same % "
        "of their useful volume (parallel operation). Stored energy EA = useful volume x accumulated productivity "
        "integrated over the volume / 2.63. Functions of e = EA / maximum, fitted as NEWAVE does to three points "
        "(minimum, 65% of the useful volume, maximum) and evaluated at the storage at the START of each month: "
        "(1) FC, correction of the controllable inflow energy (inflow valued at 65% storage x FC; parabola); "
        "(2) GHmax, maximum hydro generation in every load block (turbine limit q_nominal x (head / nominal "
        "head)^0.5 Francis-Pelton, ^0.2 Kaplan and - ASSUMPTION - other types, generator limit, x availability; "
        "parabola); (3) minimum-outflow energy = minimum outflow of each reservoir (hidr, modif VAZMIN / VAZMINT) x "
        "its productivity and that of the run-of-river plants down to the next reservoir: generation from the "
        "reservoir must reach it, shortfall at penalid.dat's R$3,179.35/MWh; (4) evaporated energy = hidr monthly "
        "coefficient x area(level) x accumulated productivity. (3) and (4) are STRAIGHT LINES through the three "
        "points, not NEWAVE's parabolas, because only a line keeps the cost-to-go convex (valid Benders cuts) for a "
        "requirement or a loss that grows with storage; the derivative of every function enters the cut gradient. "
        "Controllable share of each REE's inflow = least-squares slope of the deck's controllable energy on its total "
        "inflow energy over the 1931-2024 flow history, by calendar month ('REE functions'); the rest is "
        "run-of-river, used in the month or spilled, net of RUN-OF-RIVER LOSSES TO TURBINE LIMITS: per historical "
        "month and plant, productivity x inflow between the reservoirs above and the plant in excess of (turbine "
        "flow - minimum outflow of those reservoirs), fitted per REE as three convex lines of the gross run-of-river "
        "energy ('Run-of-river losses'; NEWAVE prints the same as 'retas de perdas por engolimento maximo'). "
        "DERIVED, not NEWAVE's own printout (the deck has inputs only): checked against the pmo.dat of the PMO of "
        "Feb 2021 quoted in the inewave package's test data (accumulated productivities equal to 3-4 digits; loss "
        "lines of similar slope and breakpoint) and against ONS (EARmax per REE within 3.4% for the storage REEs, "
        "deck inflow energy within 2.5% of ONS ENA for 9 of 12 REEs; plant levels, heads and MW per m3/s: "
        "discovery_archive/south_america/NEWAVE_REE_FUNCTIONS_VALIDATION.py). Consumptive withdrawals (dsvagua.dat x "
        "accumulated productivity at 65%) are subtracted ('Generation'); storage below the VminOp safety curve "
        "(curva.dat, % of EARmax per REE) costs the deck's penalty (R$3,179.35/MWh) ('Storage': VminOp shortfall). "
        "UNUSABLE INFLOW (EMPIRICAL CALIBRATION on ONS data, not a NEWAVE input): every year 7-21 GW of the SIN's ENA "
        "never became generation or storage (2021-26: ENA - hydro generation of ONS-dispatched plants - change in "
        "stored energy). The deck functions above, evaluated at the observed inflow and storage, remove 2-4 GW of it "
        "('Unusable inflow'); the rest (spill at plants below reservoirs, which the REE balance - NEWAVE's too - "
        "does not see, spill at full reservoirs, operation within the month) is taken as a share of ENA per calendar "
        "month (SIN) less the modelled withdrawals off each REE's run-of-river inflow (excess off the controllable "
        "inflow) ('REEs': usable shares). Still left out: dated volume and turbine limits (modif VMINT / VMAXT / "
        "TURBMAXT), tailrace vs outflow, minimum outflow of run-of-river plants, "
        "hydro minimum generation (ghmin.dat); no GNL dispatch lag; every deck plant available from "
        "the first month (expansion dates in expt/exph not applied); AR order 1 (NEWAVE PAR(p) up to 6); first month at "
        "the expected inflow (no DECOMP weeks); no PLD floor/cap; inflow slack (cost 2 x deficit) allowed where a "
        "sampled inflow is negative. Interchange group limits (agrint.dat: NE imports, NE exports, Imperatriz exports, "
        "N + NE + Imperatriz -> SE/CO) ARE applied, monthly limit = mean of the deck's 24 block limits; the deck's "
        "electrical constraints (restricao-eletrica.csv) are written on individual hydro plants and are NOT applied "
        "(REE model). Known gap: ONS's weekly CMO for the North (R$289/MWh through Nov-Dec 2026 while the other "
        "submarkets were near R$10) is not reproduced - no deck interchange or group limit restricts imports into the "
        "North, so the cause is a short-term (DECOMP/plant-level) restriction outside this model.",
        "",
        "METHOD",
        f"SDDP with Benders cuts on stored energy and the standardised inflow of the previous month; risk measure "
        f"(1 - {CVAR_LAMBDA}) E + {CVAR_LAMBDA} CVaR_{CVAR_ALPHA} on each stage's openings (deck cvar.dat); {POST_MONTHS} "
        "post-study months against the end effect (not reported); training stops when the lower bound is stable "
        "(5 iterations within 0.01%), at the iteration cap or the time budget. Results = simulation of the trained "
        "policy over sampled scenarios (mean and P10/P50/P90).",
    ]
    hyb = meta.get("hyb") or {}
    hyb_sheets = {}
    if hyb:
        notes += HYBRID_NOTES
        v0 = hyb["v0"].copy()
        hyb_sheets["Hybrid initial volumes"] = v0.set_index("plant")
        if "ena_check" in hyb:
            hyb_sheets["Hybrid ENA check"] = hyb["ena_check"]
        fp = hyb["fpha"]
        if len(fp):
            hyb_sheets["Hybrid FPHA fit"] = fp.groupby("plant").agg(
                planes=("n_planes", "mean"), correction=("correction", "mean"), mean_abs_err_pct=("mean_abs_err_pct", "mean"),
                max_over_pct=("max_over_pct", "max"), max_under_pct=("max_under_pct", "min")).round(3)
    sheets = {"Summary": summary, "PDE hydro": meta["hyd_tab"], **hyb_sheets, "CMO": cmo_tab, "CMO by block": cmo_blk, "vs ONS CMO": cmp_, "ONS CMO weekly": weekly, "Storage": sto,
              "Generation": gen, "Thermals": thp, "REEs": rtab, "REE functions": ftab, "Run-of-river losses": ltab,
              "Unusable inflow": unuse, "Convergence": conv}
    sheets = {k: v for k, v in sheets.items() if v is not None and not v.empty}
    xlsx_notes.write_workbook(out_path, sheets, notes,
                              {"SCENARIO", "WHAT THIS IS", "UNITS", "INPUTS AND SOURCES", "SIMPLIFICATIONS (vs NEWAVE)", "METHOD"})

    from openpyxl import load_workbook
    wb = load_workbook(out_path)
    xlsx_charts.add_chart_sheet(out_path, cmo_tab[[f"{s} mean" for s in subs]].rename(columns=lambda c: c[:-5]),
                                f"Brazil NEWAVE-style model: CMO by submarket, mean of scenarios (R$/MWh) - {label}", "R$/MWh",
                                sheet_name="Chart - CMO", wb=wb)
    xlsx_charts.add_chart_sheet(out_path, cmo_tab[["SE/CO P10", "SE/CO P50", "SE/CO mean", "SE/CO P90"]],
                                f"Brazil NEWAVE-style model: SE/CO CMO range across scenarios (R$/MWh) - {label}", "R$/MWh",
                                sheet_name="Chart - CMO SE range", wb=wb)
    xlsx_charts.add_chart_sheet(out_path, sto[["SIN P10 %", "SIN mean %", "SIN P90 %"] +
                                              [f"{s} mean %" for s in subs]],
                                f"Brazil NEWAVE-style model: stored energy, % of maximum - {label}", "% of maximum",
                                sheet_name="Chart - Storage", wb=wb)
    xlsx_charts.add_chart_sheet(out_path, gen[[f"{s} thermal MW" for s in subs]].rename(columns=lambda c: c[:-3]),
                                f"Brazil NEWAVE-style model: thermal generation by submarket, mean (average MW) - {label}",
                                "MW", kind="stacked_bar", sheet_name="Chart - Thermal", wb=wb)
    xlsx_charts.save_atomic(wb, out_path)
    return cmo_tab, sto, gen


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--iterations", type=int, default=150)
    ap.add_argument("--passes", type=int, default=8, help="forward passes per iteration")
    ap.add_argument("--budget-min", type=float, default=40)
    ap.add_argument("--sims", type=int, default=200)
    ap.add_argument("--scenario", choices=list(SCENARIOS), default="committed",
                    help="committed = PMO deck + PDE 2035 base-case additions; pde = + PDE 2035 indicative expansion")
    ap.add_argument("--horizon-end", default=None,
                    help="last reported month YYYY-MM (default HORIZON_END); months after the PDE 2035 horizon hold 2035")
    ap.add_argument("--out", default=None)
    ap.add_argument("--hybrid", action="store_true",
                    help="individualise the hydro plants of every REE for the deck's first 12 stages (default OFF)")
    args = ap.parse_args()
    t0 = time.time()
    args.out = args.out or os.path.join(os.path.dirname(OUT), SCENARIOS[args.scenario])
    p, meta = build(args.scenario, horizon_end=(args.horizon_end + "-01") if args.horizon_end else None,
                    hybrid=args.hybrid)
    print(f"Model: {p['months'][0]:%b %Y} to {p['months'][p['n_report'] - 1]:%b %Y} (+{POST_MONTHS} post-study), "
          f"{p['n_ree']} REEs, {p['n_th']} thermal plants, {p['n_flow']} interchange links; CVU {meta['cvu_info']}; "
          f"storage as of {pd.Timestamp(meta['ear_day']).date()}", flush=True)
    model = sddp.SDDP(p)
    log = model.train(max_iter=args.iterations, passes=args.passes, budget_s=args.budget_min * 60)
    print("Simulating ...", flush=True)
    sim = model.simulate(n=args.sims)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    cmo, sto, gen = report(p, meta, log, sim, args.out, time.time() - t0)
    print(f"\nSaved {args.out}")
    print("\nCMO R$/MWh, mean of scenarios (first 6 months):")
    print(cmo.iloc[:6, :4].to_string())
    print("\nStored energy SIN % (mean, P10, P90), first 6 months:")
    print(sto.iloc[:6, :3].to_string())


if __name__ == "__main__":
    main()
