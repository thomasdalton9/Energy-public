"""Forecast-rain regressor for the first-month inflow (phase 2 of the rain work; data pull = discovery_archive/south_america/
NEWAVE_RAIN_FORECAST_PULL.py, store in output/Data and Chart Outputs/newave_rain_store/).

rain_z(): per month start S (an initialisation on the 1st, 00z) and REE (ONS name), the STANDARDISED anomaly of the
ensemble-mean basin rain of the first RAIN_LEAD days after the init:
  rain = sum over the REE's boxes of box weight x ensemble-mean cumulative mm (rain_basins.csv / rain_ree_boxes.csv),
  z = (rain - mean) / sd of the same product's rain at inits within +/- 20 days of the same day of the year
  (the climatology is the product's own: GEFSv12 reforecast 2016-19, ECMWF IFS ensemble 2023-; it uses all inits stored,
  including later ones - a mild look-ahead in the climatology only, never in the rain itself).
ECMWF is used where it has the init, else GEFSv12; the two never overlap in time. Models are not mixed within a month.
"""
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
STORE = os.environ.get("NEWAVE_RAIN_STORE") or os.path.join(ROOT, "output", "Data and Chart Outputs", "newave_rain_store")
RAIN_LEAD = 15
CLIM_WINDOW_DAYS = 20
_CACHE = {}


def _ree_rain(path, lead, wts):
    d = pd.read_parquet(path)
    d["init"] = pd.to_datetime(d["init"])
    d = d[d.lead_day == lead]
    W = wts.pivot_table(index="box_id", columns="ons_name", values="weight", aggfunc="sum").fillna(0.0)
    bx = [b for b in W.index if b in d.columns]
    return d.groupby("init")[bx].mean().dot(W.loc[bx])      # init x ONS REE name, mm


def _anomaly(r):
    doy = r.index.dayofyear.values
    out = pd.DataFrame(index=r.index, columns=r.columns, dtype=float)
    for i, d in enumerate(doy):
        dd = np.abs(doy - d)
        sel = np.minimum(dd, 365 - dd) <= CLIM_WINDOW_DAYS
        out.iloc[i] = (r.iloc[i] - r[sel].mean()) / r[sel].std()
    return out


def rain_z(lead=RAIN_LEAD, store=STORE):
    """DataFrame: index = initialisation dates falling on the 1st of a month, columns = ONS REE names, values = z."""
    key = (lead, store)
    if key in _CACHE:
        return _CACHE[key]
    wts = pd.read_csv(os.path.join(HERE, "rain_ree_boxes.csv"))
    parts = []
    for name in ("ecmwf_ifs_enfo_boxes.parquet", "gefs_reforecast_boxes.parquet"):     # ECMWF first: it wins where both exist
        p = os.path.join(store, name)
        if os.path.exists(p):
            z = _anomaly(_ree_rain(p, lead, wts))
            parts.append(z[z.index.day == 1])
    if not parts:
        out = pd.DataFrame()
    else:
        out = pd.concat(parts)
        out = out[~out.index.duplicated(keep="first")].sort_index()
    _CACHE[key] = out
    return out
