"""ONE-OFF back-test of the NEWAVE-style model (owner's exception to the no-back-test rule, 30 Nov 2026).

For each start date, the committed scenario is rebuilt AS OF that date (newave_inputs.AS_OF): ONS stored energy of
the day before, ONS inflow history before it (inflow model refitted on it), the thermal CVU of that month's PMO
(revision 0); structure, load and expansion stay the PMO March 2026 deck (months before 2026 take the same calendar
month of the deck's first year) - so the earlier the start, the more the configuration differs from what ONS ran.
Reduced run: 3-year horizon + 12 post-study months, up to BUDGET_MIN minutes of training, 50 simulated scenarios.
Compared with ONS's weekly CMO (DECOMP, cmo_se; mean of the weeks starting in the month) and ONS's half-hourly CMO
(DESSEM; south_america_power_prices_daily.xlsx sheet 'Brazil', mean of the month's days), R$/MWh by submarket.
Output: output/Data and Chart Outputs/brazil_newave_backtest.xlsx (+ chart). CCEE's PLD is not reachable from
GitHub runners and is not compared.

Usage: python3 discovery_archive/south_america/NEWAVE_BACKTEST.py [--starts 2025-03,2025-06,...] [--budget-min 12]
"""
import argparse
import os
import sys
import time

import numpy as np
import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "south_america"))
sys.path.insert(0, os.path.join(REPO, "south_america", "newave"))

import BRAZIL_NEWAVE_MODEL as M  # noqa: E402
import newave_inputs as ni  # noqa: E402
import sddp  # noqa: E402
import xlsx_charts  # noqa: E402
import xlsx_notes  # noqa: E402

OUT = os.path.join(REPO, "output", "Data and Chart Outputs", "brazil_newave_backtest.xlsx")
PRICES = os.path.join(REPO, "output", "Data and Chart Outputs", "south_america_power_prices_daily.xlsx")
SUBS = ["SE/CO", "S", "NE", "N"]


def ons_weekly():
    out = []
    for y in range(2021, 2027):
        d = ni.ons_parquet("cmo_se", f"CMO_SEMANAL_{y}")
        if d is not None:
            out.append(d)
    d = pd.concat(out)
    d["week"] = pd.to_datetime(d.din_instante)
    d["cmo"] = pd.to_numeric(d.val_cmomediasemanal.astype(str), errors="coerce")
    w = d.pivot_table(index="week", columns="id_subsistema", values="cmo", aggfunc="mean")
    return w.rename(columns={"SE": "SE/CO"})


def ons_halfhourly_monthly():
    b = pd.read_excel(PRICES, sheet_name="Brazil", index_col=0)
    b.index = pd.to_datetime(b.index)
    cols = {f"{s} CMO (BRL/MWh)": s for s in SUBS}
    return b[list(cols)].rename(columns=cols).resample("MS").mean()


CAPACITY = os.path.join(REPO, "output", "Data and Chart Outputs", "brazil_power_capacity.xlsx")
SUBNUM = {"SE": 1, "S": 2, "NE": 3, "N": 4}
DECK_START = pd.Timestamp("2026-03-01")


def historic_actuals():
    """Monthly ONS / ANEEL actuals: load by submarket (ONS carga_energia_me CARGA_MENSAL, MWmed) and centralised wind
    and solar installed capacity (ANEEL SIGA, brazil_power_capacity.xlsx 'By source', national MW - used for every
    submarket). Capacity, not ONS generation: ONS's plant coverage for solar widened in 2023 and generation carries
    weather and curtailment."""
    c = ni.ons_parquet("carga_energia_me", "CARGA_MENSAL", os.environ.get("NEWAVE_CACHE"))
    c["v"] = pd.to_numeric(c.val_cargaenergiamwmed.astype(str), errors="coerce")
    c["m"] = pd.to_datetime(c.din_instante).dt.to_period("M").dt.to_timestamp()
    c["sub"] = c.id_subsistema.astype(str).str.strip()
    load = c[c.v > 0].pivot_table(index="m", columns="sub", values="v", aggfunc="mean")
    cap = pd.read_excel(CAPACITY, sheet_name="By source", index_col=0)
    cap.index = pd.to_datetime(cap.index)
    out = {"load": load}
    for kind, col in (("wind", "Wind (SIGA)"), ("solar", "Solar (SIGA)")):
        out[kind] = pd.DataFrame({k: cap[col] for k in SUBNUM})
    return out


def system_scale(S, act):
    """Factors that put the PMO March 2026 deck on the system of start S: mean of the 12 complete months before S
    over the mean of the 12 months before the deck (Mar 2025 - Feb 2026), by submarket. Uses nothing after S."""
    if S >= DECK_START:
        return None, {}
    win = pd.date_range(S - pd.DateOffset(months=12), periods=12, freq="MS")
    ref = pd.date_range(DECK_START - pd.DateOffset(months=12), periods=12, freq="MS")
    sc, info = {}, {}
    for kind, tab in act.items():
        a, b = tab.reindex(win).mean(), tab.reindex(ref).mean()
        sc[kind] = {SUBNUM[k]: float(a[k] / b[k]) for k in SUBNUM if k in a and b.get(k, 0) > 0 and pd.notna(a[k])}
        for k, f in sc[kind].items():
            info[f"{kind} factor {[x for x, n in SUBNUM.items() if n == k][0]}"] = round(f, 3)
    return sc, info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--starts", default="2025-03,2025-06,2025-09,2025-12,2026-03,2026-06")
    ap.add_argument("--budget-min", type=float, default=12)
    ap.add_argument("--iterations", type=int, default=80)
    ap.add_argument("--passes", type=int, default=6)
    ap.add_argument("--sims", type=int, default=50)
    ap.add_argument("--system", default="historic", choices=["historic", "deck"],
                    help="historic = scale load, wind and solar to the 12 months before each start; deck = 2026 deck")
    ap.add_argument("--workers", type=int, default=1, help="parallel worker processes")
    ap.add_argument("--forwards", type=int, default=None, help="forward scenarios per iteration (default = --passes)")
    ap.add_argument("--sel", type=int, default=0, help="cut selection (level-k dominance), 0 = off")
    ap.add_argument("--stop", type=int, default=0, choices=[0, 1])
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--post-months", type=int, default=None, help="post-study months (model default 12; deck 60)")
    ap.add_argument("--min-iter", type=int, default=10)
    ap.add_argument("--consec", type=int, default=5)
    ap.add_argument("--tol", type=float, default=1e-4)
    ap.add_argument("--tag", default="", help="suffix for the output workbook name, e.g. 2022_24")
    ap.add_argument("--rain-forecast", action="store_true",
                    help="first-month inflow also takes the weather-model rain term (newave/rain_inputs.py; default off)")
    ap.add_argument("--no-first-inflow", action="store_true", help="first month on the PAR expectation (old behaviour)")
    ap.add_argument("--inflow", default=None, choices=["parp", "par1"], help="inflow model (ablation; default parp)")
    ap.add_argument("--deck-off", default="", help="ablation: comma list of thermal,hydrofn,vmaxt deck-date features off")
    ap.add_argument("--vmin-month-only", action="store_true", help="VminOp penalised only in curva.dat's penalty month")
    ap.add_argument("--vmin-mode", default=None, choices=["max", "all", "month"],
                    help="VminOp penalty: max = largest shortfall of the cycle charged in the penalty month (deck "
                         "TIPO 1, default), all = every month (v4 and earlier), month = penalty month only")
    ap.add_argument("--unusable-basis", default="none", choices=["none", "dry", "all"],
                    help="unusable-inflow share: none = not applied (default since Dec 2026), dry / all = the old "
                         "empirical share over the below-median / all months")
    ap.add_argument("--no-truncate", action="store_true", help="negative sampled inflow at the slack cost (old)")
    ap.add_argument("--openings", default=None, choices=["centroid", "sample"],
                    help="backward openings: centroid = 20 k-means centroids with probabilities (default), sample = "
                         "20 random historical residual vectors (before Dec 2026)")
    ap.add_argument("--unusable-old", action="store_true",
                    help="with --unusable-basis dry/all: the share without the forced-spill netting (before Dec 2026)")
    ap.add_argument("--keep-prestudy", action="store_true",
                    help="use the deck's padded pre-study months (Jan-Feb 2026 = March) as before Dec 2026")
    ap.add_argument("--unusable-by", default=None, choices=["sin", "submarket", "submarket-ex-north"],
                    help="unusable-inflow share (ablation): one SIN share for every submarket (model default), each "
                         "submarket's own, or each submarket's own with none for the North (its cap is in the model)")
    ap.add_argument("--cvar", default="asof", choices=["asof", "deck"],
                    help="asof = the CVaR pair in force in each start's PMO (ni.CVAR_HISTORY); deck = the deck's pair")
    ap.add_argument("--zero-cvu-free", action="store_true",
                    help="ablation (before Dec 2026): a plant at CVU 0 (none declared) keeps its full availability, free")
    ap.add_argument("--deck-schedules", default="auto", choices=["auto", "always", "never"],
                    help="deck expt/manutt thermal schedules (ablation)")
    args = ap.parse_args()
    if args.post_months is not None:
        M.POST_MONTHS = args.post_months
    M.FIRST_INFLOW = not args.no_first_inflow
    M.RAIN_FORECAST = args.rain_forecast
    if args.inflow:
        M.INFLOW_MODEL = args.inflow
    M.DECK_DATES_OFF = set(filter(None, args.deck_off.split(",")))
    ni.UNUSABLE_BASIS = args.unusable_basis
    if args.openings:
        M.OPENINGS = args.openings
    if args.unusable_old:
        ni.UNUSABLE_NET_SPILL = False
    if args.keep_prestudy:
        ni.DROP_PRESTUDY = False
    if args.unusable_by:
        ni.UNUSABLE_BY = args.unusable_by.split("-")[0]
        ni.UNUSABLE_SKIP = (4,) if args.unusable_by.endswith("ex-north") else ()
    if args.zero_cvu_free:
        M.ZERO_CVU_MIN_ONLY = False
    if args.cvar == "deck":
        ni.CVAR_HISTORY = []
    global OUT
    if args.tag:
        OUT = OUT.replace(".xlsx", f"_{args.tag}.xlsx")
    weekly = ons_weekly()
    wk_m = weekly.groupby(weekly.index.to_period("M")).mean()
    hh = ons_halfhourly_monthly()
    rows, blk_rows, runs = [], [], []
    act = historic_actuals() if args.system == "historic" else None
    for st in args.starts.split(","):
        S = pd.Timestamp(st + "-01")
        ni.AS_OF = S
        t0 = time.time()
        sc, sc_info = system_scale(S, act) if args.system == "historic" else (None, {})
        p, meta = M.build("committed", start=S, horizon_end=S + pd.DateOffset(months=35), system_scale=sc,
                          deck_schedules=args.deck_schedules, vmin_month_only=args.vmin_month_only, vmin_mode=args.vmin_mode)
        p["truncate"] = not args.no_truncate
        print(f"\n=== start {S:%b %Y}: storage as of {pd.Timestamp(meta['ear_day']).date()}, CVU {meta['cvu_info']}, "
              f"CVaR alpha {p['cvar_alpha']:g} lambda {p['cvar_lambda']:g} ({meta['cvar'][2]})", flush=True)
        model = sddp.SDDP(p, seed=args.seed, workers=args.workers)
        log = model.train(max_iter=args.iterations, passes=args.passes, budget_s=args.budget_min * 60, verbose=False,
                          forwards=args.forwards, sel=args.sel, stop=args.stop, min_iter=args.min_iter,
                          consec=args.consec, tol=args.tol)
        model.close()
        sim = model.simulate(n=args.sims)
        runs.append(dict(start=S.date(), storage_as_of=pd.Timestamp(meta["ear_day"]).date(), cvu=meta["cvu_info"],
                         cvar=f"alpha {p['cvar_alpha']:g}, lambda {p['cvar_lambda']:g} ({meta['cvar'][2]})",
                         zero_cvu_MW_removed=(meta.get("zero_cvu") or {}).get("mw_removed_first_month"),
                         iterations=len(log), lower_bound=round(log[-1]["lower_bound"], 1),
                         minutes=round((time.time() - t0) / 60, 1), system=args.system,
                         settings=" ".join(sys.argv[1:]), stop_reason=getattr(model, "stop_reason", ""), **sc_info))
        for h in range(3):
            m = p["months"][h]
            per = m.to_period("M")
            for k, s in enumerate(SUBS):
                c = sim["cmo"][:, h, k]
                rows.append({"start": S.date(), "lead (months)": h, "month": m.date(), "submarket": s,
                             "model mean": round(float(c.mean()), 1),
                             "model P10": round(float(np.percentile(c, 10)), 1),
                             "model P90": round(float(np.percentile(c, 90)), 1),
                             "ONS weekly CMO (DECOMP)": round(float(wk_m.at[per, s]), 1) if per in wk_m.index else np.nan,
                             "ONS half-hourly CMO (DESSEM)": round(float(hh.at[m, s]), 1) if m in hh.index else np.nan})
                for b, bn in enumerate(p["block_names"]):
                    blk_rows.append({"start": S.date(), "lead (months)": h, "month": m.date(), "submarket": s,
                                     "block": bn, "model mean": round(float(sim["cmo_b"][:, h, k, b].mean()), 1)})
        print(pd.DataFrame([r for r in rows if r["start"] == S.date()]).to_string(index=False), flush=True)
    ni.AS_OF = None
    res = pd.DataFrame(rows)
    res["model - ONS weekly"] = (res["model mean"] - res["ONS weekly CMO (DECOMP)"]).round(1)
    res["inside P10-P90 (ONS weekly)"] = ((res["ONS weekly CMO (DECOMP)"] >= res["model P10"]) &
                                          (res["ONS weekly CMO (DECOMP)"] <= res["model P90"]))
    first = res[res["lead (months)"] == 0]
    summ = first.groupby("submarket").agg(
        n=("model mean", "size"),
        mean_model=("model mean", "mean"), mean_ons_weekly=("ONS weekly CMO (DECOMP)", "mean"),
        mean_abs_error=("model - ONS weekly", lambda x: x.abs().mean()),
        mean_error=("model - ONS weekly", "mean"),
        share_inside_P10_P90=("inside P10-P90 (ONS weekly)", "mean")).round(2)
    # direction: does the model's first-month CMO move the same way as ONS's between consecutive starts?
    dirs = []
    for s in SUBS:
        f = first[first.submarket == s].sort_values("start")
        dm, do = np.sign(f["model mean"].diff()), np.sign(f["ONS weekly CMO (DECOMP)"].diff())
        ok = dm.notna() & do.notna()
        dirs.append((s, int((dm[ok] == do[ok]).sum()), int(ok.sum())))
    summ["same direction as ONS (consecutive starts)"] = [f"{a} of {b}" for s, a, b in dirs]
    notes = [
        "WHAT THIS IS",
        "A ONE-OFF back-test (owner's exception, 30 Nov 2026) of south_america/BRAZIL_NEWAVE_MODEL.py, committed "
        "scenario, rebuilt as of each start date: ONS stored energy of the day before, ONS inflows before it (inflow model "
        "refitted), that month's PMO thermal CVU (revision 0). Structure, load and expansion are the PMO March 2026 deck "
        "throughout (months before 2026 use the same calendar month of 2026/27), so earlier starts run today's "
        "configuration on past hydrology - the main source of error besides the model's own simplifications.",
        "ZERO CVU: ONS's CVU list gives 0 for plants without fuel or a contract in that PMO, and the deck's clast.dat 0 "
        "for plants its expt.dat sets to FCMAX 0. Before the deck's dated schedules apply, such plants used to keep their "
        "term.dat availability at zero cost (1.6-2.9 GW of free thermal in the 2023-25 starts, 2.6 GW in Sep 2024); "
        "since Dec 2026 they keep only their minimum generation (column 'zero_cvu_MW_removed' on 'Runs'; "
        "--zero-cvu-free = the old treatment).",
        "RISK AVERSION (--cvar asof, the default): each start uses the CVaR pair (alpha, lambda) in force in its PMO "
        "(newave_inputs.CVAR_HISTORY: 50%/35% to Dec 2022, 25%/35% Jan 2023 - Dec 2024, the deck's 15%/40% from Jan 2025, "
        "when the hybrid NEWAVE started; pairs to be verified against the CPAMP/CMSE documents) - column 'cvar' on 'Runs'.",
        "HISTORIC SYSTEM (--system historic, the default for starts before the deck): the deck's sistema.dat market "
        "(not the c_adic ANDE / MMGD loads), its wind parks + EOL non-simulated and its solar parks + UFV non-simulated "
        "are scaled by submarket to ONS actuals - mean of the 12 months before the start over the 12 months before the "
        "deck (Mar 2025 - Feb 2026): load = ONS carga_energia_me by submarket; wind and solar = ANEEL SIGA centralised "
        "installed capacity (brazil_power_capacity.xlsx, national ratio applied to every submarket; ONS generation is "
        "not used because its solar plant coverage widened in 2023). Factors per start on 'Runs'. NOT scaled: hydro "
        "and thermal fleet, small hydro and biomass, MMGD (its load and generation offset each other month by month; "
        "only its within-day shape is 2026's), interchange limits (2026 values).",
        "",
        "RUN",
        f"3-year horizon + 12 post-study months, up to {args.budget_min:g} minutes / {args.iterations} SDDP iterations, "
        f"{args.passes} forward passes, {args.sims} simulated scenarios per start ('Runs'). The full model uses 2035, 150 "
        "iterations and 200 scenarios.",
        "",
        "COMPARISON",
        "ONS weekly CMO = DECOMP weekly mean CMO (ONS open data cmo_se), mean of the operating weeks starting in the "
        "month. ONS half-hourly CMO = DESSEM (cmo-semi-horario via south_america_power_prices_daily.xlsx), mean of the "
        "month. R$/MWh. 'Summary' = first month only (lead 0); 'Results' also has leads 1 and 2. CCEE's PLD (CMO "
        "bounded by ANEEL's floor and cap) is not compared - CCEE blocks GitHub runners.",
    ]
    xlsx_notes.write_workbook(OUT, {"Summary": summ, "Results": res.set_index("start"),
                                    "By block": pd.DataFrame(blk_rows).set_index("start"),
                                    "Runs": pd.DataFrame(runs).set_index("start")},
                              notes, {"WHAT THIS IS", "RUN", "COMPARISON"})
    from openpyxl import load_workbook
    wb = load_workbook(OUT)
    se = first[first.submarket == "SE/CO"].set_index(pd.to_datetime(first[first.submarket == "SE/CO"]["month"]))
    xlsx_charts.add_chart_sheet(OUT, se[["model P10", "model mean", "model P90", "ONS weekly CMO (DECOMP)",
                                         "ONS half-hourly CMO (DESSEM)"]],
                                "Back-test: SE/CO first-month CMO, model vs ONS (R$/MWh)", "R$/MWh",
                                sheet_name="Chart - SE-CO", wb=wb)
    xlsx_charts.save_atomic(wb, OUT)
    print("\nSUMMARY (first month)\n", summ.to_string())
    print("Saved", OUT)


if __name__ == "__main__":
    main()
