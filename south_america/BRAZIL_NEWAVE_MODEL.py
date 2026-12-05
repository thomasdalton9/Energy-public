"""
Brazil NEWAVE-style long-term hydrothermal model (approximation of CEPEL's NEWAVE as run in the ONS/CCEE PMO).

WHAT IT IS
  A monthly stochastic dual dynamic programming (SDDP) model of the Brazilian interconnected system built on the
  structure of a real NEWAVE deck (PMO March 2026, CC0 copy in south_america/newave/deck_pmo_2026_03/, read with the
  open-source `inewave` parser) and refreshed every run from ONS open data:
    - 12 equivalent reservoirs (REEs) in 4 submarkets (SE/CO, S, NE, N) + the fictitious Imperatriz node;
    - stored energy now and its maximum per REE (ONS ear_ree_di, latest day);
    - energy inflows per REE: 1931-2017 rebuilt from the deck's natural flows (vazoes.dat) x plant productivities,
      scaled per REE to ONS's own ENA (ena_ree_di) on the overlap, ONS's monthly ENA from 2018; periodic PAR(p)-A (order
      <= 6 by the partial-autocorrelation test, annual mean term, 12 lags in the state) on the standardised series; openings per stage = the
      month's historical residual vectors aggregated into 20 centroids with probabilities (deck: REP. AGREGACAO 1);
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
  hybrid NEWAVE runs individual plants to Mar 2027 - optional --hybrid mode), no lagged GNL dispatch decision (the
  deck's adterm.dat is read; it is switched off and all zero), and a PAR(p)-A fitted on the ENA history (not the
  deck's own PAR estimate). The REE balance
  carries NEWAVE's storage-dependent functions rebuilt from the deck (newave/ree_energy.py: controllable-energy
  correction, maximum hydro generation, minimum-outflow energy, evaporated energy, run-of-river losses to turbine
  limits). The first month
  is priced on a first-month inflow FORECAST built from ONS's realised daily ENA published before the start (see
  ni.first_month_inflow; ONS's own PMO/DECOMP forecast is not in any open dataset), with the regression residuals
  as its spread (no DECOMP week-by-week detail). It is not CCEE's PLD (no floor/cap) and not ONS's CMO;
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
import fuel_index  # noqa: E402
import fuel_groups  # noqa: E402
import plant_dispatch as pdisp  # noqa: E402
import sddp  # noqa: E402
import long_horizon  # noqa: E402
import high_re  # noqa: E402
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
RAIN_FORECAST = False                           # add the forecast-rain term to the first-month inflow (newave/rain_inputs.py; off by default)
FIRST_INFLOW = True                              # first month on the inflow forecast (False = PAR expectation)
CELBA3 = dict(mw=101.0, start="2029-08-01")   # SOURCED: owner's offtake table (101 MW contracted, from Aug 2029)
CELBA3_ON = True                              # --celba3 off removes it
CACHE = os.environ.get("NEWAVE_CACHE")          # optional local cache of ONS parquet files
HORIZON_END = "2035-12-01"                       # last reported month (PDE 2035 horizon)
SCENARIOS = {"committed": "brazil_newave_model.xlsx", "pde": "brazil_newave_model_pde2035.xlsx"}
BAT_HOURS = 4.0                                  # battery energy / power (ASSUMPTION)
BAT_EFF = 0.85                                   # round-trip efficiency (ASSUMPTION)
POST_MONTHS = 12                                # post-study months (end effect), not reported
INFLOW_MODEL = os.environ.get("NEWAVE_INFLOW", "parp")   # "parp" = PAR(p)-A (deck), "par1" = previous PAR(1)
PARP_ORDER_MAX = 6                              # dger.dat ORDEM MAX. PAR(P)
N_OPEN = 20                                     # openings per stage, as in the deck (dger: 20 aberturas)
OPENINGS = os.environ.get("NEWAVE_OPENINGS", "centroid")   # "centroid" (deck: REP. AGREGACAO 1) or "sample" (previous)
CVAR_ALPHA, CVAR_LAMBDA = 0.15, 0.40            # deck cvar.dat
DISCOUNT = 0.12                                 # deck dger.dat
DECK_DATES_OFF = set(filter(None, os.environ.get("DECK_DATES_OFF", "").split(",")))   # ablation: thermal,hydrofn,vmaxt
SLACK_COST = 2 * 8291.25                        # R$/MWh for inflow slack (negative synthetic inflow), above deficit
ZERO_CVU_MIN_ONLY = True                        # a plant at CVU 0 keeps only its minimum generation (see build)


def build(scenario="committed", start=None, horizon_end=None, system_scale=None, deck_schedules="auto",
          out_of_merit=None, vmin_month_only=False, vmin_mode=None, extend_growth=None, coal_phaseout="off", high_re_mode="off"):
    """system_scale (back-test only): {"load": {sub: f}, "wind": {sub: f}, "solar": {sub: f}} scales the deck's
    sistema.dat market (not the c_adic ANDE/MMGD loads), the wind parks + EOL non-simulated and the solar parks + UFV
    non-simulated by submarket, so a past start runs on the system of its time.
    deck_schedules: the deck's dated thermal data (expt.dat POTEF/FCMAX/TEIFT/IPTER/GTMIN, manutt.dat maintenance),
    'auto' = used unless the run is a back-test as of a date before the deck (ni.deck_schedules_active), 'always'/'never'.
    out_of_merit: None (default) or {"days": 28, "months": 1}: optional, LABELLED fixed inflexible generation = what ONS
    dispatched out of the merit order for electrical / energy-security reasons in the `days` days before the start
    (ONS open data), held for the first `months` months. NEWAVE does not model it; it never sets the price in NEWAVE.
    vmin_mode: how the VminOp curve (curva.dat) is penalised. None (default) = as the deck's curva.dat says: TIPO DE
    PENALIZACAO 1 -> 'max' (the largest shortfall below the curve since the last penalisation month, charged once in
    MES PENALIZACAO), 0 -> 'all' (every month's shortfall charged that month). 'month' (= vmin_month_only=True, kept
    as a switch) = only the shortfall of the penalisation month itself counts.
    extend_growth: months after Dec 2035 follow newave/long_horizon.py (load growth by submarket and generic capacity
    additions holding the 2035 supply / load cover). None (default) = on only when horizon_end is after Dec 2035, so a
    run to 2035 is unchanged; True / False force it.
    coal_phaseout: 'off' (default, nothing changes), 'dates' (retirement months of newave/coal_phaseout.csv) or 'all-YYYY[-MM]'
    (every coal plant retires then, an ASSUMPTION scenario): gmax and gmin of a retired plant are 0 from its month on
    (newave/fuel_groups.py). A retirement after Dec 2035 is replaced by the long-horizon generic additions (its cover-ratio rule
    counts the thermal availability of 2035 and of every later month); one before 2036 is not.
    high_re_mode: 'off' (default, nothing changes) or 'on' (newave/high_re.py): EPE's MMGD Superior trajectory to 2035 and, after
    2035, no new gas and centralised non-hydro renewables lifted to the PNE 2050 100%-renewable level; coal phase-out stays separate."""
    ree = ni.ree_table()
    plants = ni.hydro_plants()
    state, ear_day = ni.ree_state(ree, CACHE)
    hist, cal = ni.ena_history(ree, plants, CACHE)
    if INFLOW_MODEL == "par1":          # previous model, kept for comparison (PAR(1), lag 1 only)
        mu, sd, phi, resid = ni.par1(hist)
        parm = dict(order=None, psi=None, r2=None)
        beta = {mm: np.column_stack([phi.loc[mm, list(ree.index)].values, np.zeros((len(ree), ni.PARP_MAX - 1))])
                for mm in range(1, 13)}
    else:                               # NEWAVE PAR(p)-A (dger.dat: order max 6, annual term, 12 axes)
        parm = ni.par_a(hist, pmax=PARP_ORDER_MAX)
        mu, sd, resid = parm["mu"], parm["sd"], parm["resid"]
        beta = {mm: parm["beta"][mm][[parm["cols"].index(r) for r in ree.index]] for mm in range(1, 13)}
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
    hre = high_re.HighRE(high_re.parse(high_re_mode))
    lh = long_horizon.LongHorizon(start, deck_end, extend_growth, CACHE, high_re=hre)
    if lh.active:
        L = lh.extend_load(L)
    SHP = {}                                    # unit block shape of each additions source (long_horizon)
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
    if hre.on:                                  # MMGD 'Superior' (EPE Caderno MMGD p.10): extra MWmed on top of the PDE MMGD additions
        mm_extra = hre.mmgd(months, shares["mmgd"]).reindex(months).fillna(0.0)
        PDE_DETAIL = PDE_DETAIL.copy()
        PDE_DETAIL["mmgd"] = PDE_DETAIL["mmgd"] + mm_extra
        for k in PDE_ADD.columns:
            PDE_ADD[k] = PDE_ADD[k] + mm_extra * float(shares["mmgd"].get(k, 0.0))
    N = N_small + WS + PDE_ADD.reindex(columns=L.columns, fill_value=0)
    # thermal plants added from the PDE 2035 decks: base deck (contracted, e.g. Angra 3) in both scenarios,
    # reference deck (contracted + indicative) in the PDE scenario
    extra, x_av, x_gm = ni.pde_thermals("deck_caso_base" if scenario == "committed" else "deck_referencia", th.name,
                                        months)
    # new hydro plants of the same PDE deck (machines from exph.d35, run-of-river energy, see ni.pde_hydro)
    hyd_tab, hyd_ena, hyd_gh = ni.pde_hydro("deck_caso_base" if scenario == "committed" else "deck_referencia",
                                            plants.name, months, list(ree.index))
    import deck_dates as dd
    # the PMO deck's own thermal schedule by month (term.dat + expt.dat; NE plants enter at their POTEF date; for
    # back-test months before the deck, plants not yet built are out - deck_dates)
    pmo_av, pmo_gm = dd.thermal_schedule(months, list(th.index), ni.AS_OF, CACHE)
    if "thermal" not in DECK_DATES_OFF:
        x_av = pd.concat([pmo_av, x_av], axis=1)
        x_gm = pd.concat([pmo_gm, x_gm], axis=1)
    th = th.assign(start=pd.Timestamp("2000-01-01"))
    if len(extra):
        extra = extra[extra.cvu.notna()]
        th = pd.concat([th, extra])
    # Celba III (NFE, Barcarena, North): 101 MW from Aug 2029 on the LNG offtake contract (owner's table: 10 TBtu/yr, Aug 2029 -
    # Jul 2044, 105% JKM); economic dispatch, GTMIN 0 (take-or-pay is NOT must-run: unburned LNG is resold or kept); CVU path set
    # by fuel_index (JKM-indexed). ASSUMPTION: additional to the decks' thermal fleet (no deck plant for it was found).
    celba3_info = None
    if CELBA3_ON:
        c3_start = pd.Timestamp(CELBA3["start"])
        th = pd.concat([th, pd.DataFrame([dict(
            plant="CELBA3", name="CELBA III", submarket=4, status="NE", mw_installed=CELBA3["mw"], mw_avail=CELBA3["mw"],
            cvu=1000.0, fuel="GAS", cvu_source="Celba III: 1.05 x JKM (fuel_index)", start=c3_start)]).set_index("plant")])
        x_av["CELBA3"] = [CELBA3["mw"] if m >= c3_start else 0.0 for m in months]
        x_gm["CELBA3"] = 0.0
        celba3_info = f"CELBA III {CELBA3['mw']:g} MW North from {c3_start:%b %Y}, GTMIN 0 (ASSUMPTION, not in the decks)"
    # exph.dat plants of the PMO deck (ESTRELA): machines by date as run-of-river energy and maximum generation
    _hx_tab, hx_ena, hx_gh = dd.hydro_expansion(months, list(ree.index))
    hyd_ena = hyd_ena.add(hx_ena, fill_value=0.0)
    hyd_gh = hyd_gh.add(hx_gh, fill_value=0.0)
    lim_m = ni.by_month(lim, months)
    flows = [c for c in lim_m.columns if c[0] in nodes and c[1] in nodes]
    # NEWAVE's storage-dependent REE functions from the deck (ree_energy.py): FC, GHmax, EVMIN, EVAP, loss lines
    NWF = ni.ree_storage_functions(rees)
    # the same functions month by month with the deck's dated entries and plants in service (deck_dates, ree_energy)
    slots_u, slot_of = dd.slots(months, ni.AS_OF, CACHE)
    NWD = ni.ree_storage_functions_dated(rees, slots_u)
    NWF_t = dict(NWF)
    for k in ("fc", "gh", "evmin", "evap"):
        if "hydrofn" not in DECK_DATES_OFF:
            NWF_t[f"{k}_t"] = [NWD[f"{k}_t"][slot_of[t]] for t in range(T)]
    ghmax_t = [NWD["gh_full_t"][slot_of[t]] for t in range(T)]               # at full storage, in service that month
    # flood-control volume (modif VMAXT) caps the end-of-month stored energy; VMINT is a dated minimum volume
    smax_ons = state.loc[rees, "ear_max"].values
    smax_t = [smax_ons * (1.0 if "vmaxt" in DECK_DATES_OFF else NWD["limits"]["vmax"][slot_of[t]]) for t in range(T)]
    vmint_abs = [smax_ons * NWD["limits"]["vmin"][slot_of[t]] for t in range(T)]

    # initial standardised inflows: lag 1 = the month before the start (mean of the days ONS has published), lags
    # 2..12 = the monthly ENA history (the PAR(p)-A state carries 12 lags; a missing month = its mean, z = 0)
    _, daily = ni.ons_ena_monthly(CACHE)
    prev = start - pd.offsets.MonthBegin(1)
    prev_days = daily[(daily.index >= prev) & (daily.index < start)]
    z0 = np.zeros((R, ni.PARP_MAX))
    for k in range(1, ni.PARP_MAX):
        d = start - pd.offsets.MonthBegin(k + 1)
        if d in hist.index:
            for i, r in enumerate(rees):
                x = hist.at[d, r]
                if pd.notna(x):
                    z0[i, k] = (x - mu.at[d.month, r]) / sd.at[d.month, r]
    for i, r in enumerate(rees):
        x = prev_days[ree.at[r, "ons_name"]].mean()
        z0[i, 0] = (x - mu.at[prev.month, r]) / sd.at[prev.month, r] if pd.notna(x) else 0.0
    # first-month inflow: forecast from ONS's published daily ENA before the start (ni.first_month_inflow) instead of
    # the PAR expectation; its regression residuals are the first-stage openings (spread of the first-month price).
    # The regression's own predictor is the PAR(1) lag-1 term; the shock is taken against the inflow model's expectation.
    if FIRST_INFLOW:
        _mu1, _sd1, phi1, _r1 = ni.par1(hist)
        rain_z = None
        if RAIN_FORECAST:
            import rain_inputs as ri  # noqa: WPS433
            rain_z = ri.rain_z()
        z_first, res_first, FIRST_INFO = ni.first_month_inflow(daily, start, ree, rees, mu, sd, z0[:, 0], phi1, rain=rain_z)
        eps_first = z_first - (beta[start.month] * z0).sum(axis=1)
    else:
        res_first, FIRST_INFO, eps_first = np.zeros((0, R)), None, np.zeros(R)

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
                SHP[(m, k, item)] = shape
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
    # curva.dat's penalisation record (ni.vminop_config): TIPO DE PENALIZACAO 1 (MAXPEN, 'penalizacao da maxima
    # violacao') and MES PENALIZACAO 11 in the PMO Mar 2026 deck - the settings of MME Portaria 74/2020 and 91/2024
    # (the penalty there is MAXCVU x (1 + discount)^(11/12): one charge a year, up to 11 months after the shortfall).
    # NEWAVE carries the largest violation as a state (MX_VMN in its states, PIMX_VMN in its cuts) and charges it in
    # the penalisation month. vmin_mode (see the docstring): 'max' = that treatment (DEFAULT for TIPO 1), 'all' =
    # every month's shortfall charged every month (the model's behaviour up to v4; right for TIPO 0), 'month' = only
    # November's shortfall (the v3vmo experiment). The cycle's largest shortfall starts at 0 at the model start
    # (ASSUMPTION: the deck has no input for a violation before the study). The CEPEL manual itself could not be
    # opened from this environment; the window of the maximum (the months after one penalisation month up to the
    # next) is the reading of 'maxima violacao' with a yearly penalisation month.
    vmin_tipo, vmin_month, _saz = ni.vminop_config()
    if vmin_month_only:
        vmin_mode = "month"
    vmin_mode = vmin_mode or ("max" if vmin_tipo == 1 else "all")
    if vmin_mode not in ("max", "all", "month"):
        raise ValueError(f"vmin_mode {vmin_mode!r}")
    vmin_on = vmin_pct.copy()
    if vmin_mode == "month":
        vmin_on[vmin_on.index.month != vmin_month] = np.nan
    vmin_abs = vmin_on.mul(state.loc[rees, "ear_max"].values, axis=1) / 100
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

    # backward openings per stage. 'centroid' (default; dger.dat REP. AGREGACAO 1 = centroide): the calendar month's
    # historical residual vectors aggregated into N_OPEN clusters, centroids with the clusters' probabilities
    # (ni.aggregate_openings); 'sample' = the earlier N_OPEN random historical vectors, equiprobable (fixed seed)
    rng = np.random.default_rng(20261)
    openings, open_prob, agg = [], [], {}
    for t, m in enumerate(months):
        pool = resid[resid.index.month == m.month][rees].values
        if OPENINGS == "sample":
            pick = rng.choice(len(pool), size=min(N_OPEN, len(pool)), replace=False)
            openings.append(pool[pick])
            continue
        if m.month not in agg:
            agg[m.month] = ni.aggregate_openings(pool, N_OPEN)
        openings.append(agg[m.month][0])
        open_prob.append(agg[m.month][1])

    # risk aversion: the deck's CVaR pair; a back-test as of a PMO before 2025 takes the pair in force then
    cvar_alpha, cvar_lambda, cvar_src = ni.cvar_params((CVAR_ALPHA, CVAR_LAMBDA))

    th_list = list(th.index)
    # thermal availability and minimum generation by month: PMO plants from the deck (term.dat base, dated expt.dat
    # changes, manutt.dat maintenance), PDE plants from their own expt.d35 schedule
    sched_info = dict(active=False)
    if ni.deck_schedules_active(deck_schedules):
        th_pmo = th.loc[[j for j in th_list if not isinstance(j, str)]]
        d_av, d_gm, sched_info = ni.deck_thermal_schedules(th_pmo, months)
        sched_info["active"] = True
        # once the deck is published its own schedule (expt.dat dated entries + manutt.dat maintenance) replaces the
        # deck_dates schedule for PMO plants; deck_dates still decides back-test months before the deck (plants not
        # yet built are out), where deck_schedules_active is False
        x_av = x_av.drop(columns=[c for c in pmo_av.columns if c in x_av.columns and c in d_av.columns])
        x_gm = x_gm.drop(columns=[c for c in pmo_gm.columns if c in x_gm.columns and c in d_gm.columns])
    else:
        d_av = d_gm = None

    def th_av(m, j):
        if j in x_av.columns:
            return x_av.at[m, j]
        return d_av.at[m, j] if d_av is not None else th.at[j, "mw_avail"]

    def th_gm(m, j):
        if j in x_gm.columns:
            return x_gm.at[m, j]
        return d_gm.at[m, j] if d_gm is not None else th.at[j, f"gmin_{m.month}" if m.year == 2026 else "gmin_13"]
    gmax_t = [np.array([th_av(m, j) for j in th_list]) for m in months]
    gmin_t = [np.array([th_gm(m, j) for j in th_list]) for m in months]
    # fuel-indexed (TTF-linked) CVU path for the plants in fuel_index.TTF_PLANTS (default 240 CELBA 2); None = flat CVU
    cvu_t, fuel_sheets, fuel_info = fuel_index.apply(th, months, th_list, ni.AS_OF, CACHE)
    if cvu_t is not None:
        cvu_info = f"{cvu_info}; {fuel_info}"
    # CVU 0 = no CVU declared. ONS's CVU list (cvu_usitermica_se) carries 0 for plants without fuel or a contract in
    # that PMO (Sep 2024: Uruguaiana, Araucaria, Termope, Petrolina, T. Norte 2, W. Arjona, Xavantes, Daia, Potiguar,
    # none of which ONS dispatched), and the deck's clast.dat has 0 for plants it sets to FCMAX 0 in expt.dat (Norteflu
    # from Aug 2026, Uruguaiana, Petrolina, T. Norte 2 ...). With the deck's dated schedules on, those plants are already
    # out; in a back-test before the deck (schedules off) they kept their term.dat availability at zero cost - 1.6 to
    # 2.9 GW of free thermal energy in the 2023-25 starts (Sep 2024: 2.6 GW). Such a plant now keeps only its minimum
    # (inflexible) generation, e.g. the Manaus plants and Atlantico, which run inflexibly at CVU 0.
    zero_info = None
    if ZERO_CVU_MIN_ONLY:
        z_ = th.loc[th_list, "cvu"].values == 0
        cut = [float((g - np.minimum(g, gm))[z_].sum()) for g, gm in zip(gmax_t, gmin_t)]
        gmax_t = [np.where(z_, np.minimum(g, gm), g) for g, gm in zip(gmax_t, gmin_t)]
        zero_info = dict(plants=int(z_.sum()), mw_removed_first_month=round(cut[0], 1),
                         names=", ".join(str(th.at[j, "name"]) for j, zz in zip(th_list, z_) if zz))
    # GNL anticipated dispatch (adterm.dat): fixed generation of the first months, if the deck switches it on
    ad_tab, ad_info = ni.adterm_dispatch(months, th_list)
    for t_, m in enumerate(months):
        for j_, j in enumerate(th_list):
            v = ad_tab.at[m, j] if j in ad_tab.columns else np.nan
            if pd.notna(v):
                gmin_t[t_][j_] = v
                gmax_t[t_][j_] = max(gmax_t[t_][j_], v)
    # optional labelled out-of-merit fixed generation known at the start (never set by default)
    oom_info = None
    if out_of_merit:
        oom, oom_info = ni.out_of_merit_known(start, out_of_merit.get("days", 28), CACHE)
        for t_ in range(min(int(out_of_merit.get("months", 1)), T)):
            for j_, j in enumerate(th_list):
                v = float(oom.get(j, 0.0)) if not isinstance(j, str) else 0.0
                if v > 0:
                    gmax_t[t_][j_] = max(gmax_t[t_][j_], v)
                    gmin_t[t_][j_] = max(gmin_t[t_][j_], min(v, gmax_t[t_][j_]))
    coal_info = fuel_groups.apply_phaseout(coal_phaseout, th, th_list, months, gmax_t, gmin_t)
    if lh.active:                               # generic additions after Dec 2035 (newave/long_horizon.py)
        th, th_list, gmax_t, gmin_t, BAT, N = lh.add_capacity(dict(
            months=months, th=th, th_list=th_list, gmax_t=gmax_t, gmin_t=gmin_t, L=L, N=N, BAT=BAT, SHP=SHP, net_b=net_b,
            ghmax=[ghmax_t[t] + hyd_gh.loc[m, rees].values for t, m in enumerate(months)],
            ree_sub=[int(ree.at[r, "submarket"]) for r in rees], shares=shares, WS_detail=WS_detail,
            PDE_DETAIL=PDE_DETAIL, load_share=load_share, ena_mean=mu[rees].mean(axis=0).values, unuse_tab=UNUSE_TAB))
        if cvu_t is not None and len(th_list) > len(cvu_t[0]):    # generic plants added: flat CVU, appended in th_list order
            extra = th.loc[th_list[len(cvu_t[0]):], "cvu"].values.astype(float)
            cvu_t = [np.concatenate([np.asarray(c, float), extra]) for c in cvu_t]
    # non-dispatchable generation by source (average MW, by submarket) for the 'Generation by fuel' sheets: the deck's
    # non-simulated blocks (1 PCH small hydro, 2 PCT biomass, 3 EOL wind, 4 UFV solar, 5-7 the MMGD versions of 1-3, 8 UFV MMGD)
    # + equivalent parks (pee.csv) + PDE 2035 additions + long-horizon generic additions; the remainder against N is kept
    ND_SRC = {}
    zero_T = np.zeros(len(months))
    tagk = {"SE": 1, "S": 2, "NE": 3, "N": 4}
    for k in (1, 2, 3, 4):
        def ns(b, k=k):
            return nsim_t[(k, b)].reindex(months).values.astype(float) if (k, b) in nsim_t.columns else zero_T
        def park(pref, k=k):
            return sum((WS_detail[c].reindex(months).values.astype(float) for c in WS_detail.columns
                        if c.startswith(pref) and tagk[c.split("_")[1]] == k), zero_T)
        def pdeadd(item, k=k):
            return (PDE_DETAIL[item].reindex(months).values.astype(float) * float(shares[item].get(k, 0.0))
                    if item in PDE_DETAIL.columns else zero_T)
        def ext(item, k=k):
            return lh.ext_nd[item][k].reindex(months).values.astype(float) if lh.active and item in lh.ext_nd else zero_T
        d = {"Small hydro": ns(1) + ns(5), "Biomass (non-dispatchable)": ns(2) + ns(6) + pdeadd("biomass") + ext("biomass"),
             "Wind": ns(3) + ns(7) + park("EOL") + pdeadd("wind") + ext("wind"),
             "Solar (centralised)": ns(4) + park("UFV") + pdeadd("solar") + ext("solar"),
             "Solar (MMGD)": ns(8) + pdeadd("mmgd") + ext("mmgd")}
        d["Other non-dispatchable (remainder vs model total)"] = N.loc[months, k].values.astype(float) - sum(d.values())
        for nm, v in d.items():
            ND_SRC[(k, nm)] = v
    p = dict(
        T=T, n_report=n_report, months=months, month=[m.month for m in months], hours=[sddp.month_hours(m) for m in months],
        discount=sddp.discount_factors(T, DISCOUNT), n_ree=R, n_th=len(th_list), n_sub=K, nodes=nodes,
        n_flow=len(flows), flows=flows, ree_sub=[int(ree.at[r, "submarket"]) for r in rees],
        th_sub=[int(th.at[j, "submarket"]) for j in th_list],
        smax=state.loc[rees, "ear_max"].values, s0=np.minimum(state.loc[rees, "ear_now"].values,
                                                              state.loc[rees, "ear_max"].values),
        z0=z0, eps_first=eps_first, first_openings=res_first + eps_first[None, :] if len(res_first) else None,
        ghmax=[ghmax_t[t] + hyd_gh.loc[m, rees].values for t, m in enumerate(months)],
        smax_t=smax_t,
        ena_add=[hyd_ena.loc[m, rees].values for m in months],
        losses=[LOSS.loc[m, rees].values for m in months],
        alpha={mm: alpha_t.loc[mm, rees].values for mm in range(1, 13)},
        fio_use=fio_u, sto_use=sto_u,
        nw=NWF_t, gh_add=[hyd_gh.loc[m, rees].values for m in months],
        vmin=[np.fmax(vmin_abs.loc[m, rees].values, np.where(vmint_abs[t] > 0, vmint_abs[t], np.nan))
              for t, m in enumerate(months)],
        vmin_cost=float(max(vmin_pen.values())) if vmin_pen else 0.0,
        vmin_mode=vmin_mode, vmin_pen_month=int(vmin_month),
        # PMO plants: deck availability, term minimum (months 1-12 = 2026, 13 = later); PDE plants: their monthly
        # expt.d35 schedule
        gmax=gmax_t, gmin=gmin_t,
        cvu=th.loc[th_list, "cvu"].values, cvu_t=cvu_t,
        deficit_cost=deficit, slack_cost=SLACK_COST,
        net_load=net_b, flow_max=flow_b, B=B, w=w, block_names=blk_names,
        bat_p=[BAT.loc[m, [1, 2, 3, 4]].values for m in months],
        bat_e=[BAT.loc[m, [1, 2, 3, 4]].values * BAT_HOURS for m in months], bat_eff=BAT_EFF,
        mu={mm: mu.loc[mm, rees].values for mm in range(1, 13)},
        sd={mm: sd.loc[mm, rees].values for mm in range(1, 13)},
        par={mm: beta[mm] for mm in range(1, 13)},
        openings=openings, open_prob=open_prob if OPENINGS != "sample" else None, pool=[resid[resid.index.month == m.month][rees].values for m in months],
        cvar_alpha=cvar_alpha, cvar_lambda=cvar_lambda,
        groups=ni.interchange_groups(months),
    )
    meta = dict(ree=ree, plants=plants, state=state, ear_day=ear_day, cal=cal, mu=mu, sd=sd, parm=parm, th=th,
                cvu_info=cvu_info, L=L, N=N, N_small=N_small, WS=WS, WS_detail=WS_detail, lim=lim_m, scenario=scenario,
                PDE_ADD=PDE_ADD, PDE_DETAIL=PDE_DETAIL, load_factor=load_factor,
                FIRST_INFO=FIRST_INFO, hyd_tab=hyd_tab, BAT=BAT, blk_names=blk_names, LOSS_DETAIL=LOSS_DETAIL, alpha_t=alpha_t,
                UNUSE=UNUSE, UNUSE_TAB=UNUSE_TAB, NWF=NWF, fio_u=fio_u, sto_u=sto_u,
                vmin_pct=vmin_pct, vmin_mode=vmin_mode, vmin_month=int(vmin_month), rees=rees, th_list=th_list, deficit=deficit, sched_info=sched_info,
                ad_info=ad_info, oom_info=oom_info, cvar=(cvar_alpha, cvar_lambda, cvar_src), zero_cvu=zero_info,
                fuel_sheets=fuel_sheets, fuel_info=fuel_info, long_horizon=lh, coal_info=coal_info, high_re=hre,
                coal_mode=coal_phaseout, ND_SRC=pd.DataFrame(ND_SRC, index=months))
    return p, meta


def inflow_tab(meta):
    """PAR(p)-A fit per REE and month: order, annual-term coefficient, R2, N (one block per statistic)."""
    pm = meta.get("parm") or {}
    if pm.get("order") is None:
        return None
    names = dict(zip(meta["ree"].index, meta["ree"]["ons_name"]))
    out = []
    for lab, df in (("order p", pm["order"]), ("annual-term coefficient psi", pm["psi"].round(3)),
                    ("R2 in sample", pm["r2"].round(3)), ("observations N", pm["nobs"])):
        d = df.rename(columns=names).copy()
        d.insert(0, "statistic", lab)
        d.index.name = "calendar month"
        out.append(d.reset_index())
    return pd.concat(out, ignore_index=True)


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


def _fuel_chart(wb, df, title, y_title, sheet_name, kind, date_format):
    """Chart sheet like xlsx_charts.add_chart_sheet but without folding series into 'Other' (every source keeps its own
    fixed fuel colour, xlsx_charts.fuel_colour)."""
    if sheet_name in wb.sheetnames:
        del wb[sheet_name]
    ws = wb.create_sheet(sheet_name, 1 if len(wb.sheetnames) > 1 else None)
    xlsx_charts.write_table(ws, df, date_format)
    chart = xlsx_charts.build_chart(ws, df, df.shape[1], title, y_title, kind, date_format, width=28, height=13)
    ws.add_chart(chart, f"{chr(ord('A') + min(df.shape[1] + 2, 20))}2")


def fuel_report(p, meta, sim, n, months, gen):
    """'Generation by fuel' (monthly average MW), 'Generation by fuel annual' (GW, SIN), the chart frames and the fuel map."""
    subs = ["SE/CO", "S", "NE", "N"]
    th, th_list, rees, ree = meta["th"], meta["th_list"], meta["rees"], meta["ree"]
    fm, present = fuel_groups.fuel_tables(sim["thermal"], th, th_list, n, months, None, subs)
    fmap, fmap_note = fuel_groups.plant_map(th, th_list)
    nd = meta["ND_SRC"].loc[months[:n]]
    ndn = list(dict.fromkeys(c[1] for c in nd.columns))
    out = pd.DataFrame(index=months[:n])
    hyd_sub = {}
    for k, s in enumerate(subs):
        hidx = [i for i, r in enumerate(rees) if ree.at[r, "submarket"] == k + 1]
        hyd_sub[s] = sim["hydro"][:, :n, hidx].sum(axis=2, dtype=np.float64).mean(axis=0)
    out["SIN Hydro (REE model) MW"] = sum(hyd_sub.values())
    for g in present:
        out[f"SIN {g} MW"] = fm[f"SIN {g} MW"]
    th_sum = sum(fm[f"SIN {g} MW"] for g in present)
    out["SIN thermal total MW (sum of fuels)"] = th_sum
    out["check: fuels minus 'Generation' thermal MW"] = th_sum - sim["thermal"][:, :n, :].sum(axis=2, dtype=np.float64).mean(axis=0)
    for nm in ndn:
        out[f"SIN {nm} MW"] = sum(nd[(k, nm)] for k in (1, 2, 3, 4))
    out["SIN deficit MW"] = sim["deficit"][:, :n, :].sum(axis=2, dtype=np.float64).mean(axis=0)
    for k, s in enumerate(subs):
        out[f"{s} Hydro (REE model) MW"] = hyd_sub[s]
        for g in present:
            out[f"{s} {g} MW"] = fm[f"{s} {g} MW"]
        for nm in ndn:
            out[f"{s} {nm} MW"] = nd[(k + 1, nm)]
    for g in present:
        out[f"SIN {g} P10 MW"] = fm[f"SIN {g} P10 MW"]
        out[f"SIN {g} P90 MW"] = fm[f"SIN {g} P90 MW"]
    out = out.round(1)
    out.index.name = "month"
    # chart groups: fixed fuel-colour names (xlsx_charts.fuel_colour)
    c = pd.DataFrame(index=months[:n])
    c["Hydro"] = out["SIN Hydro (REE model) MW"] + out["SIN Small hydro MW"]
    for g, nm in (("Gas", "Gas"), ("Nuclear", "Nuclear"), ("Coal", "Coal"), ("Oil", "Oil")):
        if g in present:
            c[nm] = fm[f"SIN {g} MW"]
    c["Bioenergy"] = (fm["SIN Biomass/Other MW"] if "Biomass/Other" in present else 0.0) + out["SIN Biomass (non-dispatchable) MW"]
    c["Wind"] = out["SIN Wind MW"]
    c["Solar"] = out["SIN Solar (centralised) MW"]
    c["Rooftop solar"] = out["SIN Solar (MMGD) MW"]
    oth = out["SIN Other non-dispatchable (remainder vs model total) MW"].copy()
    for g in ("Demand response", "Unmapped"):
        if g in present:
            oth = oth + fm[f"SIN {g} MW"]
    c["Other"] = oth
    hrs = np.array([sddp.month_hours(m) for m in months[:n]], float)
    yrs = np.array([m.year for m in months[:n]])
    ann = pd.DataFrame({col: [float((c[col].values * hrs)[yrs == y].sum() / hrs[yrs == y].sum() / 1000.0) for y in sorted(set(yrs))]
                        for col in c.columns}, index=sorted(set(yrs)))
    ann["Thermal total (all fuels)"] = [
        float(((fm[[f"SIN {g} MW" for g in present]].sum(axis=1).values * hrs)[yrs == y]).sum() / hrs[yrs == y].sum() / 1000.0) for y in ann.index]
    ann["months covered"] = [int((yrs == y).sum()) for y in ann.index]
    ann = ann.round(3)
    ann.index.name = "year (annual average GW)"
    chart_y = ann.drop(columns=["Thermal total (all fuels)", "months covered"]).copy()
    chart_y = chart_y.loc[:, (chart_y.abs() > 1e-9).any()]
    chart_y.index = pd.to_datetime([f"{y}-01-01" for y in chart_y.index])
    chart_m = (c / 1000.0).loc[:, (c.abs() > 1e-9).any()]
    return out, ann, chart_y, chart_m, fmap, fmap_note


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

    gbf, gbf_year, gbf_chart_y, gbf_chart_m, fmap, fmap_note = fuel_report(p, meta, sim, n, months, gen)
    rtab = pd.DataFrame({
        "REE": ree.loc[rees, "name"].values, "ONS name": ree.loc[rees, "ons_name"].values,
        "submarket": [subs[int(x) - 1] for x in ree.loc[rees, "submarket"]],
        "EAR max MWmonth": meta["state"].loc[rees, "ear_max"].round(0).values,
        "EAR start MWmonth": meta["state"].loc[rees, "ear_now"].round(0).values,
        "hydro max MW": np.round(p["ghmax"][0], 0),
        "ENA mean MWmed (history)": meta["mu"][rees].mean().round(0).values,
        "rebuilt-ENA scale vs ONS": meta["cal"].loc[rees, "scale"].values,
        "R2 vs ONS (overlap)": meta["cal"].loc[rees, "r2_overlap"].values,
        "z0 (std. inflow, month before start)": np.round(p["z0"][:, 0], 2),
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
    if "forced spill" in ut.columns.get_level_values(0):
        unuse["of which spill the model makes itself (REE full, at GHmax) MWmed"] = ut["forced spill"].sum(axis=1).round(0)
    unuse["share of ENA"] = (unuse["SIN unusable (residual) MWmed"] / unuse["SIN ENA MWmed"]).round(3)
    if ("basis", "in share") in ut.columns:
        unuse["in share (month at or below its calendar-month median ENA)"] = ut[("basis", "in share")].astype(bool)
    unuse["share APPLIED for this calendar month (0 = not applied, ni.UNUSABLE_BASIS 'none')"] = [
        round(float(meta["UNUSE"].iloc[:, 0][d.month]), 3) for d in unuse.index]
    if ("basis", "share not applied (dry-basis share shown)") in ut.columns:
        unuse["dry-basis share of the calendar month (for information)"] = ut[
            ("basis", "share not applied (dry-basis share shown)")].round(3)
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
    if meta.get("coal_mode", "off") != "off":
        summary.loc["coal phase-out"] = f"--coal-phaseout {meta['coal_mode']} (sheet 'Coal phase-out')"

    if meta["high_re"].on:
        summary.loc["higher-renewables case"] = "--high-re on (sheet 'High RE case')"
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
        "model: periodic PAR(p)-A per REE and month on the standardised series (dger.dat: max order 6, annual "
        "component 3 = exact with 12 axes; order = largest lag with a significant partial autocorrelation "
        "(|phi_kk| > 1.96/sqrt(N)), then highest lags dropped while |t| < 1.96 - DERIVED reading of the deck flags; annual "
        "term = standardised mean of the 12 previous months, a linear form of the 12 lags; the SDDP state carries all 12 "
        "lags and the cuts their gradients), fitted on the ENA history here. Openings: the calendar month's historical "
        "residual vectors (degrees-of-freedom scaled, all REEs of a year together so they stay correlated) aggregated "
        "into 20 clusters by k-means, each represented by its centroid with the cluster's probability (dger.dat: 20 "
        "aberturas, REP. AGREGACAO 1 = centroide; NEWAVE clusters a synthetic lognormal sample, here the historical "
        "residuals); the CVaR takes the worst openings up to a probability of alpha. "
        f"Thermal CVU: {meta['cvu_info']} (plant code = deck code), deck clast.dat where ONS lists none. "
        "Thermal availability = installed x max capacity factor x (1 - TEIF) x (1 - planned unavailability), minimum "
        "generation from term.dat. Load, non-simulated generation (small hydro, biomass, distributed generation and the "
        "other blocks of sistema.dat), interchange limits and deficit cost from the deck's sistema.dat; centralised wind "
        "and solar from the deck's equivalent parks (pee.csv: EOL/UFV per submarket, deterministic generation per month "
        "and block, as the deck's GER.EOLICA = 3), monthly mean of the 24 equal blocks; both are must-run injections "
        "(surplus absorbed); months after 2030 repeat 2030, except load = the same month of 2030 x the PDE 2035 base "
        "deck's national load growth (all 11 planning subsystems) and the PDE 2035 additions in 'SCENARIO'; " +
        meta["long_horizon"].note() + " "
        "Hydro maximum per REE = NEWAVE's GHmax function of storage ('REE functions').",
        "",
        "SIMPLIFICATIONS (vs NEWAVE)",
        "FIRST-MONTH INFLOW (CALIBRATION, not ONS's forecast): ONS's PMO prices the first month on its own DECOMP inflow "
        "forecast (rain-runoff models with weather-model rainfall). No ONS open-data dataset holds it (S3 listing of "
        "dataset/ on 30 Nov 2026: only realised ENA/EAR/hydrology and load forecasts) and the deck's vazpast.dat only "
        "has the past 12 months. Used instead: per REE, least squares of the standardised first-month ENA on the "
        "previous month's standardised mean and the anomaly of the last 7 days before the start against a smoothed "
        "day-of-year climatology (ONS ena_ree_di, only days before the start, fitted on months 2017 to the start); "
        "out-of-sample RMSE 0.569 vs 0.608 for PAR(1) alone (in standardised units, leave-one-year-out, mean of 12 REEs); "
        "the regression residual vectors of the past months (REEs stay correlated) are the first-stage inflow "
        "openings, so the first-month price has a spread. Per-REE coefficients and forecasts: sheet 'First-month inflow'.",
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
        "(curva.dat, % of EARmax per REE) costs the deck's penalty (R$3,179.35/MWh) ('Storage': VminOp shortfall) "
        "the way the deck's curva.dat sets it (penalisation type 1 = maximum violation, penalisation month 11; MME "
        "Portaria 74/2020 and 91/2024): the LARGEST shortfall of each REE since the previous November is carried as "
        "a state and charged once, in November (build(vmin_mode='max'), the default; 'all' = every month's "
        "shortfall charged every month, the treatment up to back-test v4; 'month' = only November's shortfall). "
        "The largest shortfall starts at zero at the model start (ASSUMPTION); the CEPEL manual was not reachable, "
        "the reading rests on the deck header, the Portaria parameters and NEWAVE's MX_VMN state / PIMX_VMN cut "
        "coefficient. "
        "UNUSABLE INFLOW (reported, NOT applied since Dec 2026): every year 7-21 GW of the SIN's ENA never became "
        "generation or storage (2021-26: ENA - hydro generation of ONS-dispatched plants - change in stored energy; "
        "sheet 'Unusable inflow'). The deck functions above, evaluated at the observed inflow and storage, remove 2-4 GW "
        "of it and the model spills by itself what a full REE at maximum generation cannot use. Until Nov 2026 the rest "
        "was also taken off the inflow as a share per calendar month (an empirical calibration, not a NEWAVE input). It "
        "is no longer applied: NEWAVE has no such term (ONS's CMO sees only the deck functions), in the drought months "
        "(SIN ENA at or below 85% of the long-term mean) the deck functions, withdrawals and own spill already explain "
        "the observed loss within 0.2 GW while the share took another 2.2 GW off them, the residual sits in the North's "
        "wet season (Tucurui, Belo Monte) while the SIN share was taken off the Southeast's inflow too, and the "
        "back-test price for Sep 2025 moved from 423 to 280 R$/MWh against ONS's 312. In normal and wet months the model is therefore "
        "optimistic by the spill at plants below reservoirs that an REE balance cannot see (as NEWAVE's is). "
        "ni.UNUSABLE_BASIS = 'dry' restores the old share (ni.UNUSABLE_BY = 'submarket' then forms it per submarket). DECK DATES (newave/deck_dates.py): the functions above are rebuilt for EVERY "
        "MODEL MONTH with the deck's dated entries in force that month - modif CFUGA / CMONT (tailrace and forebay "
        "levels), VAZMINT (minimum outflow), TURBMAXT (maximum turbined flow), TURBMINT (minimum turbined flow of a "
        "reservoir plant = a minimum outflow) and ghmin.dat (minimum generation of a reservoir plant, Tucurui, taken "
        "as the minimum outflow it implies at 65% productivity; Itaipu's minimum generation is covered by Porto "
        "Primavera's 4,600 m3/s minimum outflow, a run-of-river plant has no reservoir to carry it) - and the "
        "end-of-month stored energy is capped by the flood-control volume (modif VMAXT, % of useful volume, plants "
        "at their own productivities) and pushed above the dated minimum volume VMINT (VminOp penalty). ESTRELA "
        "(exph.dat, 3 x 16.1 MW from Jan 2028) enters as run-of-river energy. Thermal plants follow term.dat + expt.dat "
        "by month (POTEF, FCMAX, TEIFT, IPTER, GTMIN; plants with status NE in conft.dat - 9 here, 4.6 GW - enter at "
        "their POTEF date, an entry ends back to the term.dat value). Back-test months before the deck (Mar 2026) take "
        "the hydro entries of the same calendar month of Mar 2027 - Feb 2028; thermal plants keep their term.dat "
        "values and rated POTEF (the 2027 FCMAX / TEIFT / IPTER / GTMIN entries are that year's schedule and are not "
        "carried back); NE plants are absent, and 22 thermal "
        "plants and 2 hydro plants that entered service after the start are absent until ONS's own unit register "
        "(capacidade-geracao) shows their units (hand-checked list in deck_dates.PLANT_ONS; the realised entry date "
        "stands in for the schedule of the time, switch FORESIGHT). Still left out: tailrace vs outflow polynomials, "
        "minimum outflow of run-of-river plants (and their TURBMINT), dated limits inside the individualised plants "
        "of the hybrid model; plants retired before Mar 2026 and absent from the deck are not added to earlier "
        "starts; a unit-register date is not used for a plant outside the hand-checked list; "
        "no GNL dispatch lag; PAR(p)-A fitted on the ENA history ('Inflow model'), not the deck's own estimate; first "
        "month from the last-week ENA regression (FIRST-MONTH INFLOW), not ONS's DECOMP forecast; no PLD floor/cap; a negative sampled inflow is TRUNCATED at zero "
        "(free water up to its negative part, the cut gradient adjusted; NEWAVE generates non-negative inflows), and a "
        "water-balance slack (cost 2 x deficit) remains only for withdrawals and losses that exceed the water there is. Interchange group limits (agrint.dat: NE imports, NE exports, Imperatriz exports, "
        "N + NE + Imperatriz -> SE/CO) ARE applied, monthly limit = mean of the deck's 24 block limits; the deck's "
        "electrical constraints (restricao-eletrica.csv) are written on individual hydro plants and are NOT applied "
        "(REE model). Known gap: ONS's weekly CMO for the North (R$289/MWh through Nov-Dec 2026 while the other "
        "submarkets were near R$10) is not reproduced - no deck interchange or group limit restricts imports into the "
        "North, so the cause is a short-term (DECOMP/plant-level) restriction outside this model.",
        "",
        "THERMAL DISPATCH DATA (deck)",
        "Plant availability = term.dat POT x FCMX x (1 - TEIF) x (1 - IP) with the deck's DATED changes from expt.dat "
        "(POTEF, FCMAX, TEIFT, IPTER, GTMIN, each valid from its start month to its end month, else the term.dat value; "
        "FCMAX 0 = the plant leaves, e.g. contract end) and the maintenance programme manutt.dat (unit MW out x days in "
        "the month / days; dger.dat 'No. ANOS MANUT.UTE'S' = 1, so Mar 2026 - Feb 2027; for the listed plants in that "
        "window it REPLACES IPTER - ASSUMPTION on NEWAVE's rule; the deck's own GTMIN values fall by the same MW-days). "
        "Minimum generation = expt.dat GTMIN where in force, else the term.dat month column (2026) or its 'D+' column; "
        "gtminpat.dat (GTMIN by patamar) is empty in this deck. In a back-test as of a date before the March 2026 PMO "
        "these dated schedules were not yet published and are NOT used (ni.deck_schedules_active); the thermal fleet "
        "is then term.dat only, as before. GNL anticipated dispatch (adterm.dat, dger.dat flag): the PMO March 2026 deck "
        "has the flag at 0 and its two entries (Santa Cruz Nova, Porto de Sergipe I, lag 2) are zero, so nothing is "
        "fixed; if a deck switches it on, the first `lag` months are fixed at the file's mean MW over its patamares. "
        "NOT built: the lagged DECISION of later stages (anticipated dispatch of months t+1, t+2 as extra state "
        "variables with cut gradients), because it is off in the deck. Thermal ONS runs outside the merit order for "
        "electrical or energy-security reasons is NOT in NEWAVE and does not set the CMO; an optional, labelled "
        "fixed-generation input exists for experiments (build(out_of_merit=...)) and is off in every published run. "
        "The nine plants the deck lists as not yet built (usina_existente NE: POT 0 in term.dat, capacity from their expt.dat "
        "POTEF date, e.g. Portocem I 1,572 MW from Oct 2026) now enter on those dates; where ONS lists such a plant at CVU 0 "
        "the deck's clast CVU is used instead (ASSUMPTION: 0 = not declared yet).",
        "",
        "GENERATION BY FUEL AND COAL PHASE-OUT",
        "'Generation by fuel' (monthly average MW, mean of the simulated scenarios, SIN and per submarket; P10 / P90 of the SIN "
        "total per thermal fuel) and 'Generation by fuel annual' (annual average GW, SIN; the first year counts only the months "
        "reported, see 'months covered') show the whole mix. Thermal plants are grouped by the deck's own fuel label "
        "(clast.dat TIPO COMB.; PDE 2035 decks' clast.d35; generic extension plants: gas or demand response): Gas = Gas, GNL, "
        "Gas Proces; Coal = Carvao; Oil = Oleo, Diesel; Nuclear; Biomass/Other = Biomassa, BIOCOMB; Demand response = RD; "
        "a label outside this table is listed as Unmapped, never guessed (sheet 'Fuel map'; " + fmap_note + "). The fuel groups "
        "add up to the thermal generation of 'Generation'. Hydro = the REE model's generation (run-of-river and reservoir plants); "
        "small hydro, non-dispatchable biomass, wind, centralised solar and distributed solar (MMGD) are the model's must-run "
        "injections (deck non-simulated blocks, equivalent parks, PDE additions, long-horizon generic additions), not simulated "
        "outputs. Batteries and the deficit are not in the chart.",
        (f"COAL PHASE-OUT (--coal-phaseout {meta['coal_mode']}): gmax and gmin of a retired coal plant are 0 from its retirement month "
         "(sheet 'Coal phase-out'; dates from south_america/newave/coal_phaseout.csv, status SOURCED / ASSUMPTION per plant, or one "
         "ASSUMPTION date for every coal plant). A retirement after Dec 2035 is replaced by the long-horizon generic additions "
         "(their cover-ratio rule counts the thermal availability of 2035 and of each later month); a retirement before 2036 is not "
         "replaced - the supply is simply lower." if meta.get("coal_mode", "off") != "off" else
         "COAL PHASE-OUT: off (every coal plant keeps its deck availability and, in the extension, never retires unless its deck "
         "schedule ends)."),
        (("HIGHER-RENEWABLES CASE (--high-re on, newave/high_re.py; no complete official case exists, built from two official pieces): "
          "to 2035 EPE's MMGD 'Superior' trajectory (97.8 GW / 15.2 GWmed in 2035 vs 78.1 GW / 12.1 GWmed base, Caderno MMGD e Baterias p.10; "
          "yearly path interpolated from 2029, ASSUMPTION) added to the PDE MMGD additions with the model's MMGD submarket shares and block shape; "
          "2036-2050 no new gas or coal (the base mix's gas share goes to wind and solar) and centralised wind + solar + biomass lifted on a straight "
          "line (ASSUMPTION) from the 2035 PDE capacity to 249 GW in 2050 (PNE 2050 report p.87-88 Fig 23, 100% renovavel, Todo Potencial de UHE), with "
          "batteries added beside; the coal phase-out is its own switch. Every input and its SOURCED / DERIVED / ASSUMPTION status is on 'High RE case'.")
         if meta["high_re"].on else
         "HIGHER-RENEWABLES CASE: off (--high-re off; EPE's MMGD base trajectory and the PDE-mix generic additions)."),
        "",
        "METHOD",
        f"SDDP with Benders cuts on stored energy and the standardised inflow of the previous month; risk measure "
        f"(1 - {CVAR_LAMBDA}) E + {CVAR_LAMBDA} CVaR_{CVAR_ALPHA} on each stage's openings (deck cvar.dat); {POST_MONTHS} "
        "post-study months against the end effect (not reported); training stops when the lower bound is stable "
        "(5 iterations within 0.01%), at the iteration cap or the time budget. Results = simulation of the trained "
        "policy over sampled scenarios (mean and P10/P50/P90).",
    ]
    sheets = {"Summary": summary, "PDE hydro": meta["hyd_tab"], "CMO": cmo_tab, "CMO by block": cmo_blk, "vs ONS CMO": cmp_, "ONS CMO weekly": weekly, "Storage": sto,
              "Generation": gen, "Generation by fuel": gbf, "Generation by fuel annual": gbf_year, "Fuel map": fmap,
              "Coal phase-out": meta.get("coal_info"), "Thermals": thp, "REEs": rtab, "REE functions": ftab, "Run-of-river losses": ltab,
              "Unusable inflow": unuse, "First-month inflow": meta.get("FIRST_INFO"), "Convergence": conv,
              "Inflow model": inflow_tab(meta)}
    if meta["high_re"].on:
        hre = meta["high_re"]
        hr_tab = pd.DataFrame(hre.rows)
        cap_tab = high_re.capacity_table(meta, p)
        hr_tab = pd.concat([hr_tab, pd.DataFrame([{"block": "Result: SIN installed capacity (GW, December)", "item": it, "year": y,
                                                   "submarket": "SIN", "value": round(float(v), 1), "unit": "GW", "status": "DERIVED",
                                                   "source": "model inputs: dashboard capacity <= 2035 + additions / 2035 capacity factor; "
                                                             "thermal = deck availability by fuel group; hydro = GHmax of the REE model"}
                                                  for it, r in cap_tab.iterrows() for y, v in r.items() if pd.notna(v)])], ignore_index=True)
        hr_tab.insert(0, "n", range(1, len(hr_tab) + 1))
        sheets["High RE case"] = hr_tab
    sheets.update(meta.get("fuel_sheets") or {})      # 'Fuel-indexed CVU' + its inputs (fuel_index.py)
    sheets.update(meta["long_horizon"].report_sheets())
    sheets = {k: v for k, v in sheets.items() if v is not None and not v.empty}
    xlsx_notes.write_workbook(out_path, sheets, notes,
                              {"SCENARIO", "WHAT THIS IS", "UNITS", "INPUTS AND SOURCES", "SIMPLIFICATIONS (vs NEWAVE)", "THERMAL DISPATCH DATA (deck)", "GENERATION BY FUEL AND COAL PHASE-OUT", "METHOD"})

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
    if gbf_chart_y is not None:
        _fuel_chart(wb, gbf_chart_y, f"Brazil NEWAVE-style model: generation by source, SIN annual average (GW) - {label}",
                    "GW (annual average)", "Chart - Generation by fuel", "stacked_bar", "%Y")
        _fuel_chart(wb, gbf_chart_m, f"Brazil NEWAVE-style model: generation by source, SIN monthly average, mean of scenarios (GW) - {label}",
                    "GW (monthly average)", "Chart - Gen by fuel monthly", "stacked_area", "%Y-%m")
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
                    help="last reported month YYYY-MM (default HORIZON_END); months after the PDE 2035 horizon follow long_horizon.py")
    ap.add_argument("--extend-growth", choices=["auto", "on", "off"], default="auto",
                    help="growing load and generic capacity after Dec 2035 (newave/long_horizon.py); auto = on only when --horizon-end is after 2035-12")
    ap.add_argument("--coal-phaseout", default="off", metavar="{off,dates,all-YYYY}",
                    help="retire coal plants: off (default); dates = retirement months of south_america/newave/coal_phaseout.csv "
                    "(blank = no retirement); all-YYYY[-MM] = every coal plant retires then (ASSUMPTION scenario)")
    ap.add_argument("--high-re", default="off", choices=["off", "on"],
                    help="higher-renewables case (newave/high_re.py): MMGD Superior to 2035 (EPE) and, after 2035, no new gas and centralised "
                    "non-hydro renewables lifted to the PNE 2050 100%%-renewable level; combine with --coal-phaseout")
    ap.add_argument("--out", default=None)
    ap.add_argument("--workers", type=int, default=1, help="parallel worker processes for the forward / backward passes")
    ap.add_argument("--forwards", type=int, default=None, help="forward scenarios per iteration (default = --passes)")
    ap.add_argument("--sel", type=int, default=0, help="cut selection: keep cuts among the k highest at a visited state (0 off)")
    ap.add_argument("--stop", type=int, default=0, choices=[0, 1], help="0 = lower bound 0.01%% over 5 iterations; 1 = NEWAVE-style")
    ap.add_argument("--min-iter", type=int, default=10)
    ap.add_argument("--consec", type=int, default=5)
    ap.add_argument("--tol", type=float, default=1e-4)
    ap.add_argument("--fwd-pool", type=int, default=0, help="forward scenarios from the whole residual pool")
    ap.add_argument("--resample", type=int, default=0, help="redraw the backward openings from the pool every iteration")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--post-months", type=int, default=None)
    ap.add_argument("--ttf-plants", default="240", help="deck codes with a TTF-indexed CVU (default 240 = CELBA 2; '' = none; "
                    "'240,259' adds Portocem I, an ASSUMPTION variant); needs ttf_forward_curve.xlsx and fx_eur_brl_usd_daily.xlsx")
    ap.add_argument("--ttf-lt", type=float, default=None, help="long-run TTF EUR/MWh after the last forward contract "
                    "(default = mean of the last 12 listed forward months, ASSUMPTION)")
    ap.add_argument("--ttf-lt-usd", type=float, default=None, help="long-run TTF in US$/MMBtu (ASSUMPTION), converted at the "
                    "latest H.10 US$ per EUR; with it or --ttf-lt the curve glides linearly from the last listed contract")
    ap.add_argument("--ttf-glide-to", default=None, help="YYYY-MM by which the long-run TTF is reached (default 2030-01)")
    ap.add_argument("--tag", default="", help="suffix for the output workbook names (e.g. ttf8)")
    ap.add_argument("--ttf-lag", type=int, default=None, help="months between the fuel index month and the CVU month (default 1, ASSUMPTION)")
    ap.add_argument("--ttf-fuel-share", type=float, default=None, help="fuel share of the reference CVU (default 0.90, ASSUMPTION)")
    ap.add_argument("--ttf-file", default=None)
    ap.add_argument("--fx-file", default=None)
    ap.add_argument("--jkm-plants", default="259,CELBA3", help="plants whose CVU follows JKM x USD/BRL (deck code or CELBA3; "
                    "default 259 PortoCem I at 1.15 x JKM and Celba III at 1.05 x JKM; 'none' = flat / TTF-only)")
    ap.add_argument("--celba-jkm", action="store_true", help="sensitivity: CELBA 2 (240) CVU = 0.90 x JKM x 7.3 x USD/BRL instead of its TTF fit")
    ap.add_argument("--jkm-lt-usd", type=float, default=None, help="long-run JKM in US$/MMBtu (ASSUMPTION; default = the TTF "
                    "long-run level in US$/MMBtu when --ttf-lt-usd / --ttf-lt is set), same glide as TTF")
    ap.add_argument("--jkm-file", default=None, help="jkm_forward_curve.xlsx path")
    ap.add_argument("--jkm-lag", type=int, default=None, help="months between the JKM index month and the CVU month (default 1, ASSUMPTION)")
    ap.add_argument("--celba3", choices=["on", "off"], default="on", help="add Celba III (101 MW, North, from Aug 2029)")
    ap.add_argument("--hh-usd", type=float, default=None, help="Henry Hub US$/MMBtu for the Alunorte price on the 'Terminal' sheets "
                    "(default: henry_hub_daily.xlsx actual months, then the last front-month close held flat)")
    pdisp.cli_args(ap)
    args = ap.parse_args()
    global CELBA3_ON
    CELBA3_ON = args.celba3 == "on"
    if not CELBA3_ON and "CELBA3" in args.plants.upper():
        args.plants = ",".join(x for x in args.plants.split(",") if "CELBA3" not in x.upper())
    fuel_index.configure(plants=fuel_index.parse_plants(args.ttf_plants), fuel_share=args.ttf_fuel_share, lag=args.ttf_lag,
                         long_run=args.ttf_lt, ttf_xlsx=args.ttf_file, fx_xlsx=args.fx_file,
                         long_run_usd=args.ttf_lt_usd, glide_to=args.ttf_glide_to,
                         jkm_plants=fuel_index.parse_jkm_plants(args.jkm_plants), celba_jkm=args.celba_jkm,
                         jkm_lt_usd=args.jkm_lt_usd, jkm_xlsx=args.jkm_file, jkm_lag=args.jkm_lag)
    pdisp.HH_USD = args.hh_usd
    sfx = ("_" + args.tag.strip()) if args.tag.strip() else ""
    global POST_MONTHS
    if args.post_months is not None:
        POST_MONTHS = args.post_months
    t0 = time.time()
    args.out = args.out or os.path.join(os.path.dirname(OUT), SCENARIOS[args.scenario].replace(".xlsx", sfx + ".xlsx"))
    p, meta = build(args.scenario, horizon_end=(args.horizon_end + "-01") if args.horizon_end else None,
                    extend_growth={"auto": None, "on": True, "off": False}[args.extend_growth], coal_phaseout=args.coal_phaseout, high_re_mode=args.high_re)
    print(f"Model: {p['months'][0]:%b %Y} to {p['months'][p['n_report'] - 1]:%b %Y} (+{POST_MONTHS} post-study), "
          f"{p['n_ree']} REEs, {p['n_th']} thermal plants, {p['n_flow']} interchange links; CVU {meta['cvu_info']}; "
          f"storage as of {pd.Timestamp(meta['ear_day']).date()}", flush=True)
    model = sddp.SDDP(p, seed=args.seed, workers=args.workers)
    log = model.train(max_iter=args.iterations, passes=args.passes, budget_s=args.budget_min * 60,
                      forwards=args.forwards, sel=args.sel, stop=args.stop, min_iter=args.min_iter, consec=args.consec,
                      tol=args.tol, fwd_pool=args.fwd_pool, resample=args.resample)
    model.close()
    print("Simulating ...", flush=True)
    plants = pdisp.resolve_plants(args.plants, p, meta) if args.plants.strip().lower() not in ("", "none") else []
    sim = model.simulate(n=args.sims, plants=[x["idx"] for x in plants] or None,
                         dtype=pdisp.sim_dtype(args.sim_dtype, args.sims, p["T"]))
    print(f"Simulation results held in memory: {pdisp.sim_memory_mb(sim):,.0f} MB ({args.sims} scenarios x {p['T']} stages)", flush=True)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    cmo, sto, gen = report(p, meta, log, sim, args.out, time.time() - t0)
    print(f"\nSaved {args.out}")
    if plants:
        pout = args.plant_out or os.path.join(os.path.dirname(os.path.abspath(args.out)),
                                              "brazil_newave_plant_dispatch" + ("_pde2035" if args.scenario == "pde" else "") + sfx + ".xlsx")
        pdisp.write_workbook(pout, p, meta, sim, plants, pdisp.parse_heat_rates(args.heat_rates, plants), args.cargo_mmbtu,
                             SCENARIO_LABEL[args.scenario], run_s=time.time() - t0)
        print(f"Saved {pout}")
    print("\nCMO R$/MWh, mean of scenarios (first 6 months):")
    print(cmo.iloc[:6, :4].to_string())
    print("\nStored energy SIN % (mean, P10, P90), first 6 months:")
    print(sto.iloc[:6, :3].to_string())


if __name__ == "__main__":
    main()
