"""One-off validation of the PAR(p)-A inflow model against the previous PAR(1) (Brazil NEWAVE-style model).

(1) Multi-year droughts: both fitted models (full history) generate 2,000 synthetic 95-year monthly ENA series per
    REE by drawing the historical same-month residual vector (all REEs together); the minimum rolling 12/24/36/60-month
    mean SIN ENA (sum of the REEs, as % of the long-term mean) per series is compared with the same minimum in the
    recorded history (1931 on; rebuilt from vazoes.dat to 2017, ONS ENA after). Also lag-1 and lag-12 autocorrelation
    of the annual SIN ENA.
(2) Conditional mean: models refitted on history before each start (nothing on/after it), initial state = the 12
    months before, residual set to zero: the expected SIN ENA path of the next 12 months against what ONS recorded.

Usage: NEWAVE_CACHE=<copy of the data cache> python3 discovery_archive/south_america/NEWAVE_PARP_VALIDATION.py
"""
import os
import sys
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [REPO, os.path.join(REPO, "south_america"), os.path.join(REPO, "south_america", "newave")]
import newave_inputs as ni  # noqa: E402

CACHE = os.environ.get("NEWAVE_CACHE")
NY = 95
NSEQ = 2000


def lag_coefs_par1(phi, cols):
    return {m: np.column_stack([phi.loc[m, cols].values, np.zeros((len(cols), ni.PARP_MAX - 1))]) for m in range(1, 13)}


def simulate(beta, mu, sd, resid, cols, z_init, first_month, n_months, rng, nseq):
    """z_init: R x 12 (col k = lag k+1). Returns nseq x n_months x R raw ENA."""
    R = len(cols)
    pools = {m: resid[resid.index.month == m][cols].values for m in range(1, 13)}
    z = np.repeat(z_init[None], nseq, axis=0)                  # nseq x R x 12
    out = np.zeros((nseq, n_months, R))
    for t in range(n_months):
        m = (first_month - 1 + t) % 12 + 1
        pool = pools[m]
        eps = pool[rng.integers(len(pool), size=nseq)]
        zt = (beta[m][None] * z).sum(axis=2) + eps
        out[:, t] = mu.loc[m, cols].values + sd.loc[m, cols].values * zt
        z = np.concatenate([zt[:, :, None], z[:, :, :-1]], axis=2)
    return out


def rolling_min(sin, k):
    c = np.cumsum(np.concatenate([np.zeros(sin.shape[:-1] + (1,)), sin], axis=-1), axis=-1)
    r = (c[..., k:] - c[..., :-k]) / k
    return r.min(axis=-1)


def main():
    ree = ni.ree_table()
    plants = ni.hydro_plants()
    hist, _ = ni.ena_history(ree, plants, CACHE)
    cols = list(hist.columns)
    rng = np.random.default_rng(11)
    lines = []

    # ---- (1) droughts
    h = hist.dropna()
    h = h[h.index < "2025-10-01"]                                  # whole water years 1931-32 ... 2024-25
    h = h.iloc[3:]                                                 # start Oct 1931? keep simple: from Apr 1931
    mu1, sd1, phi1, res1 = ni.par1(h)
    pa = ni.par_a(h, pmax=6)
    models = {"PAR(1)": (lag_coefs_par1(phi1, cols), mu1, sd1, res1),
              "PAR(p)-A": (pa["beta"], pa["mu"], pa["sd"], pa["resid"])}
    # PAR(p)-A beta is in pa["cols"] order == cols
    sin_h = h.sum(axis=1).values
    ltm = sin_h.mean()
    rec = {k: float(rolling_min(sin_h[None], k)[0] / ltm) for k in (12, 24, 36, 60)}
    n_months = NY * 12
    rows = [{"model": "history 1931-2025 (record)", **{f"min {k}m mean SIN ENA, % of LTM": round(100 * v, 1) for k, v in rec.items()}}]
    ac = {}
    for name, (beta, mu, sd, res) in models.items():
        z_init = np.zeros((len(cols), ni.PARP_MAX))
        sim = simulate(beta, mu, sd, res, cols, z_init, 1, n_months + 60, rng, NSEQ)[:, 60:]
        sin = np.clip(sim, 0, None).sum(axis=2)
        ltm_s = sin.mean()
        for k in (12, 24, 36, 60):
            v = rolling_min(sin, k) / ltm_s
            rows.append({"model": name, "stat": f"min {k}m", "P5": round(100 * np.percentile(v, 5), 1),
                         "P25": round(100 * np.percentile(v, 25), 1), "median": round(100 * np.median(v), 1),
                         "P75": round(100 * np.percentile(v, 75), 1), "P95": round(100 * np.percentile(v, 95), 1),
                         "history record": round(100 * rec[k], 1),
                         "share of series with a deeper minimum than history": round(float((v < rec[k]).mean()), 3)})
        ann = sin.reshape(NSEQ, NY, 12).mean(axis=2)
        ac[name] = (float(np.mean([np.corrcoef(a[:-1], a[1:])[0, 1] for a in ann])),
                    float(np.mean([np.corrcoef(a[:-2], a[2:])[0, 1] for a in ann])), float(ann.std(axis=1).mean() / ann.mean()))
    ann_h = pd.Series(sin_h, index=h.index).groupby(h.index.year).mean()
    ann_h = ann_h[(ann_h.index > 1931) & (ann_h.index < 2025)].values
    print("annual SIN ENA lag-1 / lag-2 autocorrelation, CV (history):",
          round(np.corrcoef(ann_h[:-1], ann_h[1:])[0, 1], 3), round(np.corrcoef(ann_h[:-2], ann_h[2:])[0, 1], 3),
          round(ann_h.std() / ann_h.mean(), 3))
    for k, v in ac.items():
        print("annual SIN ENA lag-1 / lag-2 autocorrelation, CV", k, [round(x, 3) for x in v])
    print(pd.DataFrame(rows).to_string())
    print("order chosen (mean over REE x month):", pa["order"].values.mean().round(2),
          " share order 1:", round(float((pa["order"].values == 1).mean()), 2),
          " mean psi:", round(float(pa["psi"].values.mean()), 3), " mean R2:", round(float(pa["r2"].values.mean()), 3))

    # ---- (2) conditional means
    for st in ("2025-03-01", "2025-09-01"):
        S = pd.Timestamp(st)
        hh = hist.dropna()
        hh = hh[hh.index < S]
        m1, s1, p1, r1 = ni.par1(hh)
        pp = ni.par_a(hh, pmax=6)
        out = {}
        for name, (beta, mu, sd, res) in {"PAR(1)": (lag_coefs_par1(p1, cols), m1, s1, r1),
                                          "PAR(p)-A": (pp["beta"], pp["mu"], pp["sd"], pp["resid"])}.items():
            z0 = ni.par_lags({"mu": mu, "sd": sd, "cols": cols}, hist[hist.index < S], S)
            z = z0.copy()
            path = []
            for t in range(12):
                m = (S.month - 1 + t) % 12 + 1
                zt = (beta[m] * z).sum(axis=1)
                path.append(float((mu.loc[m, cols].values + sd.loc[m, cols].values * zt).sum()))
                z = np.column_stack([zt, z[:, :-1]])
            out[name] = path
        idx = pd.date_range(S, periods=12, freq="MS")
        act = hist.reindex(idx).sum(axis=1, min_count=12) if hist.reindex(idx).notna().all().all() else hist.reindex(idx).sum(axis=1)
        ltm_m = pd.Series([hh[hh.index.month == m].sum(axis=1).mean() for m in idx.month], index=idx)
        t = pd.DataFrame({"actual SIN ENA": act.values, "PAR(1) cond. mean": out["PAR(1)"],
                          "PAR(p)-A cond. mean": out["PAR(p)-A"], "monthly mean (history)": ltm_m.values}, index=idx).round(0)
        print(f"\nconditional mean from {S.date()} (fit on data before it), SIN ENA MWmed:")
        print(t.to_string())
        n = t.dropna()
        for c in ("PAR(1) cond. mean", "PAR(p)-A cond. mean", "monthly mean (history)"):
            print(f"  12-month mean {c}: {t[c].mean():.0f}; actual {t['actual SIN ENA'].mean():.0f}; "
                  f"MAE {np.abs(n[c] - n['actual SIN ENA']).mean():.0f}")


if __name__ == "__main__":
    main()
