"""ONE-OFF: effect of the thermal-dispatch changes of the Brazil NEWAVE-style model on a back-test start.

Variants (same seed, same training budget; the back-test harness NEWAVE_BACKTEST.py supplies the historic system):
  baseline   deck_schedules='never', no out-of-merit  = the model before the change (term.dat base values only)
  schedules  deck_schedules='always'                   = expt.dat dated POTEF/FCMAX/TEIFT/IPTER/GTMIN + manutt.dat maintenance
             (for a start before the March 2026 deck this is a SENSITIVITY: those schedules were not published at AS_OF)
  oom        baseline + out-of-merit generation known at the start (ONS thermal dispatch by reason, 28 days before the
             start, held one month as fixed inflexible generation; NEWAVE does not model it) - shown separately
Per start and variant: first three months' CMO by submarket (mean of the simulated scenarios) against ONS's weekly CMO,
and the model's thermal generation against ONS's verified thermal generation (all plants, excluding export dispatch, and
the deck plants only).

Usage: python3 discovery_archive/south_america/NEWAVE_THERMAL_COMPARE.py --starts 2025-09,2025-12 --variants baseline,schedules,oom
Writes a CSV next to the other results (discovery_archive/results/newave/thermal_compare_<tag>.csv).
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
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import BRAZIL_NEWAVE_MODEL as M  # noqa: E402
import NEWAVE_BACKTEST as BT  # noqa: E402
import newave_inputs as ni  # noqa: E402
import sddp  # noqa: E402

SUBS = ["SE/CO", "S", "NE", "N"]
VARIANTS = {
    "baseline": dict(deck_schedules="never", out_of_merit=None),
    "schedules": dict(deck_schedules="always", out_of_merit=None),
    "oom": dict(deck_schedules="never", out_of_merit={"days": 28, "months": 1}),
    "schedules+oom": dict(deck_schedules="always", out_of_merit={"days": 28, "months": 1}),
    # same as baseline with another SDDP random seed = the run-to-run noise of this short training
    "baseline_seed2": dict(deck_schedules="never", out_of_merit=None, seed=2),
    "schedules_seed2": dict(deck_schedules="always", out_of_merit=None, seed=2),
}


def ons_thermal_month(y, m, plants):
    d = ni.ons_dispatch_month(y, m, os.environ.get("NEWAVE_CACHE"))
    if d is None:
        return {}
    cols = ["val_verifgeracao", "val_verifexportacao"]
    for c in cols:
        d[c] = pd.to_numeric(d[c].astype(str), errors="coerce").fillna(0.0)
    hrs = d.din_instante.nunique()
    g = d.groupby("cod_usinaplanejamento")[cols].sum() / hrs
    deck = g.loc[g.index.isin(plants)]
    return {"ONS thermal MW (all plants, excl. export)": float((g.val_verifgeracao - g.val_verifexportacao).sum()),
            "ONS thermal MW (deck plants, excl. export)": float((deck.val_verifgeracao - deck.val_verifexportacao).sum())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--starts", default="2025-09,2025-12")
    ap.add_argument("--variants", default="baseline,schedules,oom")
    ap.add_argument("--budget-min", type=float, default=5)
    ap.add_argument("--iterations", type=int, default=40)
    ap.add_argument("--passes", type=int, default=3)
    ap.add_argument("--sims", type=int, default=30)
    ap.add_argument("--tag", default="local")
    args = ap.parse_args()
    weekly = BT.ons_weekly()
    wk_m = weekly.groupby(weekly.index.to_period("M")).mean()
    act = BT.historic_actuals()
    rows = []
    for st in args.starts.split(","):
        S = pd.Timestamp(st + "-01")
        ni.AS_OF = S
        sc, _ = BT.system_scale(S, act)
        for v in args.variants.split(","):
            t0 = time.time()
            kw = dict(VARIANTS[v])
            seed = kw.pop("seed", 1)
            p, meta = M.build("committed", start=S, horizon_end=S + pd.DateOffset(months=35), system_scale=sc, **kw)
            model = sddp.SDDP(p, seed=seed)
            log = model.train(max_iter=args.iterations, passes=args.passes, budget_s=args.budget_min * 60, verbose=False)
            sim = model.simulate(n=args.sims)
            plants = [j for j in meta["th_list"] if not isinstance(j, str)]
            print(f"{S:%Y-%m} {v}: {len(log)} iterations, {(time.time() - t0) / 60:.1f} min, schedules={meta['sched_info']}, "
                  f"oom={meta['oom_info']}", flush=True)
            for h in range(3):
                m = p["months"][h]
                per = m.to_period("M")
                th = sim["thermal"][:, h, :].mean(axis=0)
                ons = ons_thermal_month(m.year, m.month, plants) if (m.year, m.month) <= (2026, 10) else {}
                row = {"start": S.date(), "variant": v, "lead": h, "month": m.date(), "iterations": len(log),
                       "model thermal MW (all)": round(float(th.sum()), 0),
                       "model avail MW": round(float(np.asarray(p["gmax"][h]).sum()), 0),
                       "model gmin MW": round(float(np.minimum(p["gmin"][h], p["gmax"][h]).sum()), 0),
                       "lower bound": round(log[-1]["lower_bound"], 1)}
                row.update({k: round(x, 0) for k, x in ons.items()})
                for k, s in enumerate(SUBS):
                    row[f"{s} model CMO"] = round(float(sim["cmo"][:, h, k].mean()), 1)
                    row[f"{s} ONS weekly CMO"] = round(float(wk_m.at[per, s]), 1) if per in wk_m.index else np.nan
                rows.append(row)
            ni.AS_OF = S
    ni.AS_OF = None
    df = pd.DataFrame(rows)
    out = os.path.join(REPO, "discovery_archive", "results", "newave")
    os.makedirs(out, exist_ok=True)
    df.to_csv(os.path.join(out, f"thermal_compare_{args.tag}.csv"), index=False)
    pd.set_option("display.width", 250)
    print(df.drop(columns=["iterations", "lower bound"]).to_string(index=False))


if __name__ == "__main__":
    main()
