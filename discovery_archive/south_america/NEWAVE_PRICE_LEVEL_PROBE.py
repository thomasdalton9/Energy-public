"""ONE-OFF probe (Dec 2026): why the NEWAVE-style model's first-month SE/CO CMO was about 1.5x ONS's on 2025-26 starts.

No SDDP run: it prints the evidence behind three changes of Dec 2026.
  1 UNUSABLE INFLOW   the empirical 'unusable' share (ni.unusable_inflow) against ONS data: residual left after the deck
                      functions, the forced spill and the withdrawals, by submarket and calendar month and by how wet
                      the month was (SIN ENA / long-term mean of the calendar month).
  2 OPENINGS          20 random historical residual vectors (before) against 20 k-means centroids with probabilities
                      (ni.aggregate_openings; dger.dat REP. AGREGACAO 1): mean shock and CVaR-weighted shock by month.
  3 PRE-STUDY MONTHS  the deck's Jan-Feb 2026 rows repeat March (ni.by_month, DROP_PRESTUDY).
Also the inflow model check: simulated annual SIN ENA against history (the PAR(p)-A does not overstate droughts).

Usage: NEWAVE_CACHE=<dir with the ONS parquet files> python3 discovery_archive/south_america/NEWAVE_PRICE_LEVEL_PROBE.py [as-of YYYY-MM-01]
"""
import os
import sys

import numpy as np
import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [REPO, os.path.join(REPO, "south_america"), os.path.join(REPO, "south_america", "newave")]

import newave_inputs as ni  # noqa: E402
import ree_energy as re_  # noqa: E402
import sddp  # noqa: E402

pd.set_option("display.width", 250)
C = os.environ.get("NEWAVE_CACHE")
ASOF = pd.Timestamp(sys.argv[1]) if len(sys.argv) > 1 else pd.Timestamp("2026-11-01")


def unusable():
    ree = ni.ree_table()
    rees = list(ree.index)
    nwf = ni.ree_storage_functions(rees)
    plants = ni.hydro_plants()
    ni.AS_OF, ni.UNUSABLE_NET_SPILL = ASOF, True
    _, tab = ni.unusable_inflow(ree, C, nwf=nwf, basis="dry")
    hist, _cal = ni.ena_history(ree, plants, C)
    mu = hist.groupby(hist.index.month).mean().sum(axis=1)
    P = re_.plant_data()
    acc = pd.Series({i: float(np.mean([sum(re_.productivity(P[j], np.array([0.65]), mm)[0] for j in re_.chain(P, i))
                                       for mm in range(1, 13)])) for i in P})
    loss, _d = ni.water_losses(plants, list(tab.index), acc=acc, evaporation=False)
    sub = {r: int(ree.at[r, "submarket"]) for r in rees}
    net = tab["residual"] - tab["modelled"].T.groupby(sub).sum().T - tab["forced spill"].T.groupby(sub).sum().T
    ins = tab[("basis", "in share")].astype(bool)
    print(f"\n1 UNUSABLE INFLOW, ONS data 2021 - {tab.index.max():%b %Y}")
    print("residual - deck functions - forced spill, MW, by submarket (1 SE/CO, 2 S, 3 NE, 4 N), mean by calendar month, "
          "months at or below the sample median ENA ('dry' basis):")
    print(net[ins].groupby(net[ins].index.month).mean().round(0).to_string())
    t = pd.DataFrame({"ENA": tab["ENA"].sum(axis=1), "extra": net.sum(axis=1) - loss.sum(axis=1)})
    t["ratio"] = t.ENA / mu.reindex(t.index.month).values
    t["bin"] = pd.cut(t.ratio, [0, 0.7, 0.85, 1.0, 1.2, 3])
    print("\nSIN residual - deck functions - forced spill - withdrawals (what the share stood for), by SIN ENA / long-term mean:")
    print(t.groupby("bin", observed=True).agg(months=("extra", "size"), mean_MW=("extra", "mean"), sd_MW=("extra", "std")).round(0)
          .to_string())
    ni.AS_OF = None


def openings(start="2025-09-01"):
    ni.AS_OF = pd.Timestamp(start)
    ree = ni.ree_table()
    rees = list(ree.index)
    hist, _cal = ni.ena_history(ree, ni.hydro_plants(), C)
    pm = ni.par_a(hist)
    mu, sd, resid = pm["mu"], pm["sd"], pm["resid"]
    rng = np.random.default_rng(20261)
    rows = []
    for k in range(12):
        m = (pd.Timestamp(start) + pd.DateOffset(months=k)).month
        pool = resid[resid.index.month == m][rees].values
        sample = pool[rng.choice(len(pool), size=20, replace=False)]
        cen, pr = ni.aggregate_openings(pool, 20)
        s_ = sd.loc[m, rees].values

        def stats(vec, p):
            e = vec @ s_
            p = np.full(len(e), 1 / len(e)) if p is None else p
            return float(p @ e), float(sddp.risk_weights(-e, 0.40, 0.15, p) @ e)
        a, b, c = stats(pool, None), stats(sample, None), stats(cen, pr)
        rows.append(dict(month=m, mean_ENA=round(float(mu.loc[m, rees].sum())), pool_mean=a[0], sample20_mean=b[0], centroid_mean=c[0],
                         pool_cvar=a[1], sample20_cvar=b[1], centroid_cvar=c[1]))
    d = pd.DataFrame(rows).set_index("month").round(0)
    print(f"\n2 OPENINGS as of {start}: system inflow shock of a stage's openings, MW (mean, and weighted (1-0.4) E + 0.4 CVaR_15%)")
    print(d.to_string())
    print("mean over the 12 months:", d.mean().round(0).to_dict())
    # inflow model check: simulated annual SIN ENA (pool residuals, truncated at zero) against history
    par = {m: pm["beta"][m][[pm["cols"].index(r) for r in rees]] for m in range(1, 13)}
    rg = np.random.default_rng(3)
    sim = np.zeros((500, 144))
    for i in range(500):
        z = np.zeros((len(rees), ni.PARP_MAX))
        for k in range(144):
            m = k % 12 + 1
            pool = resid[resid.index.month == m][rees].values
            zn = (par[m] * z).sum(axis=1) + pool[rg.integers(len(pool))]
            sim[i, k] = np.maximum(mu.loc[m, rees].values + sd.loc[m, rees].values * zn, 0).sum()
            z = np.column_stack([zn, z[:, :-1]])
    ann = sim[:, 24:].reshape(500, -1, 12).mean(axis=2).ravel()
    h = hist[rees].dropna().sum(axis=1)
    ha = h.groupby(h.index.year).mean()
    ha = ha[(ha.index >= 1932) & (ha.index < pd.Timestamp(start).year)]
    print("\nINFLOW MODEL: annual SIN ENA MWmed, history vs PAR(p)-A simulation: mean %.0f / %.0f, sd %.0f / %.0f, 5th percentile %.0f / %.0f"
          % (ha.mean(), ann.mean(), ha.std(), ann.std(), np.percentile(ha, 5), np.percentile(ann, 5)))
    ni.AS_OF = None


def prestudy():
    months = list(pd.date_range("2026-01-01", periods=3, freq="MS")) + list(pd.date_range("2027-01-01", periods=3, freq="MS"))
    print("\n3 PRE-STUDY MONTHS: deck non-simulated generation and wind + solar parks, MWmed (SIN)")
    for flag in (False, True):
        ni.DROP_PRESTUDY = flag
        _load, nonsim, _lim, _d = ni.system_tables()
        ws, _det = ni.wind_solar(months)
        print("DROP_PRESTUDY", flag)
        print(pd.DataFrame({"non-simulated": ni.by_month(nonsim, months).sum(axis=1), "wind + solar parks": ws.sum(axis=1)}).round(0)
              .to_string())
    ni.DROP_PRESTUDY = True


if __name__ == "__main__":
    prestudy()
    openings()
    unusable()
