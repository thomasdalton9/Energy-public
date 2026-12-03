"""
Does weather-model rain improve the first-month ENA forecast of the NEWAVE-style model? (phase 2 test, one-off)

    python3 NEWAVE_RAIN_REGRESSION.py [--store DIR] [--lead 15]

For every REE and every month start S from 2017: y = standardised ENA of the month (ONS ena_ree_di), predictors of the
existing first_month_inflow regression (zp = previous month's z, a7 = last-7-days anomaly) plus rain_z (ensemble-mean
basin rain of the first `lead` days after the init on the 1st, standardised against the product's own seasonal
climatology; south_america/newave/rain_inputs.py). The rain term is a second stage: the residual of the (zp, a7)
regression regressed through the origin on rain_z (same structure as ni.first_month_inflow(rain=...)).

Tests (all in standardised units, RMSE per REE):
  1. leave-one-year-out (LOYO) over the months that have a rain forecast (GEFSv12 2016-19 + ECMWF 2023-), base vs base + rain;
  2. cross-source: fit the rain term on GEFSv12 months, test on the ECMWF months (and the reverse); the (zp, a7) fit
     leaves out the test years;
  3. as-of first-month forecast vs actual for starts 2023-04 on, with and without rain (what the back-test would see).
An REE keeps the rain term (ni.RAIN_REES) only if it improves in the LOYO test and in BOTH cross-source directions.
Prints the tables; nothing is written.
"""
import argparse
import os
import sys
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "..", "south_america", "newave"))
import newave_inputs as ni  # noqa: E402
import rain_inputs as ri  # noqa: E402


def ols(X, y):
    return np.linalg.lstsq(X, y, rcond=None)[0]


def month_rows(daily, mu, sd, ree, r, rz):
    c = ree.at[r, "ons_name"]
    mm = daily.resample("MS").mean()
    full = daily.resample("MS").count().min(axis=1)
    mm = mm[full.reindex(mm.index).values >= np.array([t.days_in_month for t in mm.index]) - 1]
    doy = daily.groupby(daily.index.dayofyear).mean()
    doy = pd.concat([doy.iloc[-30:], doy, doy.iloc[:30]]).rolling(21, center=True).mean().iloc[30:-30]
    out = []
    for S in mm.index:
        prev = S - pd.offsets.MonthBegin(1)
        w = daily[c][(daily.index >= S - pd.Timedelta(days=7)) & (daily.index < S)]
        if S.year < 2017 or len(w) < 7 or prev not in mm.index or pd.isna(mm.at[prev, c]):
            continue
        out.append(dict(S=S, y=(mm.at[S, c] - mu.at[S.month, r]) / sd.at[S.month, r],
                        zp=(mm.at[prev, c] - mu.at[prev.month, r]) / sd.at[prev.month, r],
                        a7=float((w.values - doy.loc[w.index.dayofyear, c].values).mean()) / sd.at[S.month, r],
                        rain=rz.at[S, c] if S in rz.index else np.nan,
                        src="" if S not in rz.index else ("E" if S >= pd.Timestamp("2023-01-01") else "G")))
    return pd.DataFrame(out).set_index("S")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default=ri.STORE)
    ap.add_argument("--lead", type=int, default=ri.RAIN_LEAD)
    ap.add_argument("--cache", default=os.environ.get("NEWAVE_CACHE"))
    a = ap.parse_args()
    ree = ni.ree_table()
    hist, _ = ni.ena_history(ree, ni.hydro_plants(), a.cache)
    mu, sd, phi, _ = ni.par1(hist)
    _, daily = ni.ons_ena_monthly(a.cache)
    rz = ri.rain_z(a.lead, a.store)
    rees = list(ree.index)
    data = {r: month_rows(daily, mu, sd, ree, r, rz) for r in rees}

    res = []
    for r, d in data.items():
        rm = d.dropna(subset=["rain"])
        o = dict(ree=ree.at[r, "ons_name"], n_months=len(d), n_rain=len(rm))
        e_all, e0, e1 = [], [], []
        for yr in sorted(set(d.index.year)):
            tr, te = d[d.index.year != yr], d[d.index.year == yr]
            b = ols(tr[["zp", "a7"]].values, tr.y.values)
            e_all += list(te.y.values - te[["zp", "a7"]].values @ b)
            trr = tr.dropna(subset=["rain"])
            ter = te.dropna(subset=["rain"])
            if len(ter) == 0 or len(trr) < ni.RAIN_MIN_MONTHS:
                continue
            g = ols(trr[["rain"]].values, trr.y.values - trr[["zp", "a7"]].values @ b)
            p0 = ter[["zp", "a7"]].values @ b
            e0 += list(ter.y.values - p0)
            e1 += list(ter.y.values - p0 - ter[["rain"]].values @ g)
        o["loyo_all_months_base"] = np.sqrt(np.mean(np.square(e_all)))
        o["loyo_rain_months_base"] = np.sqrt(np.mean(np.square(e0)))
        o["loyo_rain_months_with_rain"] = np.sqrt(np.mean(np.square(e1)))
        for trs, tes in (("G", "E"), ("E", "G")):
            te = d[d.src == tes]
            trall = d[~d.index.year.isin(set(te.index.year))]
            b = ols(trall[["zp", "a7"]].values, trall.y.values)
            trr = trall[trall.src == trs]
            g = ols(trr[["rain"]].values, trr.y.values - trr[["zp", "a7"]].values @ b)
            p0 = te[["zp", "a7"]].values @ b
            o[f"{trs}to{tes}_base"] = np.sqrt(np.mean((te.y.values - p0) ** 2))
            o[f"{trs}to{tes}_rain"] = np.sqrt(np.mean((te.y.values - p0 - te[["rain"]].values @ g) ** 2))
            o[f"gamma_{trs}"] = float(g[0])
        o["keep"] = (o["loyo_rain_months_with_rain"] < o["loyo_rain_months_base"] and o["GtoE_rain"] < o["GtoE_base"]
                     and o["EtoG_rain"] < o["EtoG_base"])
        res.append(o)
    df = pd.DataFrame(res).set_index("ree")
    pd.set_option("display.width", 250)
    print(f"RAIN TERM = ensemble-mean basin rain of days 1-{a.lead}; RMSE in standardised units\n")
    print(df.round(3).to_string())
    print("\nmean of 12 REEs:\n" + df.drop(columns="keep").mean().round(3).to_string())
    kept = df[df.keep]
    print(f"\nkeep rain term (LOYO and both cross-source directions improve): {list(kept.index)}")
    print(f"mean over kept REEs, LOYO rain months: base {kept.loyo_rain_months_base.mean():.3f} -> with rain "
          f"{kept.loyo_rain_months_with_rain.mean():.3f}; G->E {kept.GtoE_base.mean():.3f} -> {kept.GtoE_rain.mean():.3f}; "
          f"E->G {kept.EtoG_base.mean():.3f} -> {kept.EtoG_rain.mean():.3f}")
    print(f"ni.RAIN_REES now = {ni.RAIN_REES}")

    # as-of first-month forecast vs actual (SIN = sum of the 12 REEs, GW)
    names = [ree.at[r, "ons_name"] for r in rees]
    act = daily.resample("MS").mean()
    rows = []
    for st in pd.date_range("2023-04-01", daily.index.max().replace(day=1), freq="MS"):
        if st not in act.index or daily.index.max() < st + pd.offsets.MonthEnd(0) - pd.Timedelta(days=1):
            continue
        d = daily[daily.index < st]
        prev = st - pd.offsets.MonthBegin(1)
        z0 = np.array([(d[ree.at[r, "ons_name"]][d.index >= prev].mean() - mu.at[prev.month, r]) / sd.at[prev.month, r] for r in rees])
        zb, _, _ = ni.first_month_inflow(daily, st, ree, rees, mu, sd, z0, phi)
        zr, _, ir = ni.first_month_inflow(daily, st, ree, rees, mu, sd, z0, phi, rain=rz)
        m = np.array([mu.at[st.month, r] for r in rees])
        s = np.array([sd.at[st.month, r] for r in rees])
        act_v = np.array([act.at[st, n] for n in names])
        rows.append(dict(start=st.strftime("%Y-%m"), actual_GW=act_v.sum() / 1e3, no_rain_GW=(m + s * zb).sum() / 1e3,
                         rain_GW=(m + s * zr).sum() / 1e3, REEs_with_rain=int((ir.used == "regression + rain").sum()),
                         z_rmse_no_rain=np.sqrt((((zb - (act_v - m) / s)) ** 2).mean()),
                         z_rmse_rain=np.sqrt((((zr - (act_v - m) / s)) ** 2).mean())))
    t = pd.DataFrame(rows).set_index("start")
    t["err_no_rain_pct"] = 100 * (t.no_rain_GW / t.actual_GW - 1)
    t["err_rain_pct"] = 100 * (t.rain_GW / t.actual_GW - 1)
    print("\nAS-OF FIRST-MONTH ENA (SIN GW): actual vs forecast without and with the rain term\n")
    print(t.round(2).to_string())
    w = t[t.REEs_with_rain > 0]
    print(f"\nstarts with rain on >= 1 REE: {len(w)}; mean |SIN error| {w.err_no_rain_pct.abs().mean():.1f}% -> "
          f"{w.err_rain_pct.abs().mean():.1f}%; mean z-RMSE (12 REEs) {w.z_rmse_no_rain.mean():.3f} -> {w.z_rmse_rain.mean():.3f}")


if __name__ == "__main__":
    main()
