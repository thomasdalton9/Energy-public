"""
Basin-mean forecast and observed rainfall for the 12 NEWAVE REEs - phase 1 of "rain in the first-month inflow forecast".

    python3 NEWAVE_RAIN_FORECAST_PULL.py [--sources nasa,gefs,ecmwf] [--budget-min 300] [--out-dir DIR]

WHY. The first-month ENA of the NEWAVE-style model (south_america/newave/newave_inputs.py first_month_inflow) is a
regression on past ENA only. ONS's own DECOMP/PMO inflow forecast (rain-runoff models driven by weather-model rain) is not
public, so this pull collects the public weather-model rain over each REE's catchment, to be tested as a regressor in
phase 2. Nothing here is a flow forecast: it is rainfall (mm) averaged over rectangles.

CATCHMENTS. south_america/newave/rain_basins.csv (38 lat/lon rectangles, each with the dams/rivers it is drawn around and a
note that it is approximate) and rain_ree_boxes.csv (which boxes make up each REE and their weights = ASSUMPTION). The store
keeps the mean per BOX, so phase 2 can refit the weights; REE totals are formed only in the summary workbook.

SOURCES (all keyless, all reachable from GitHub Actions; verified 2 Dec 2026)
  gefs   NOAA GEFSv12 reforecast, s3://noaa-gefs-retrospective/GEFSv12/reforecast/<yyyy>/<yyyymmdd>00/<member>/Days:1-10 and
         Days:10-16 /apcp_sfc_*.grib2 (+ .idx): daily 00z initialisations 2000-2019, members c00 p01 p02 p03 p04 (the
         reforecast keeps 5 members daily; 11 only on Wednesdays). Native 0.25 deg to day 10, the Days:10-16 file coarser.
         Each init: 6-hourly APCP records read by .idx byte range, summed to cumulative mm at the end of lead day 1..16.
         Default inits 2016-01-01 .. 2019-12-31: the 1st of every month (the model's start dates) and every 7th day from
         2016-01-01 (a bigger sample for a 'rain in the next 7/10/15 days' regressor).
  ecmwf  ECMWF open data IFS ensemble (ecmwf-forecasts, eu-central-1): <date>/00z/ifs/0p25/enfo/<date>000000-<step>h-enfo-ef
         .grib2 + .index (JSON lines); tp (total precipitation, m, accumulated from step 0) of the control and 50 members at
         the steps for lead days 3, 7, 10, 15 (72, 168, 240, 360 h). From 2023-01-18 (until 2024-02 the files sit under
         0p4-beta/, a 0.4 deg grid; the pull tries ifs/0p25, 0p25 and 0p4-beta in turn). Same init dates rule (1st of month +
         every 7th day from 2023-01-18).
  nasa   NASA POWER daily PRECTOTCORR at a lattice of points per box (<= 1.5 deg apart, <= 3 x 3), 2015-01-01 on:
         the 'observed' rain used to calibrate the forecasts. It is a MERRA-2/IMERG reanalysis-satellite value on a
         0.5 x 0.625 deg grid, NOT gauge data; a few days of lag. Same caveat as south_america/RAINFALL_NASA_POWER.py.
ONS's rain gauges (precipitacao_estacao_di) hold 5 files only and CPTEC / INMET / CCEE are blocked, so they are not used.

STORE (output/Data and Chart Outputs/newave_rain_store/, the committed files ARE the history store)
  gefs_reforecast_boxes.parquet, ecmwf_ifs_enfo_boxes.parquet: one row per (init, member, lead_day), columns = box ids,
        value = cumulative mm over days 1..lead_day after the init (day 1 = the init day, 00-24 UTC), mean over the grid
        cells whose centre lies in the box. ECMWF member 0 = control, 1-50 = perturbed (no control from May 2026: open data dropped it).
  nasa_power_daily_points.parquet: date x point (mm/day), blank = NASA has not published it; nothing is filled.
  state.json: inits the source does not hold (HTTP 404) and failure counts, so they are not retried forever.
  Resume: an init is skipped when its rows are in the parquet. Progress is saved every 10 inits and when the time budget
  (--budget-min, shared out between the sources still to run) ends; a stopped run continues next time.

SUMMARY WORKBOOK output/Data and Chart Outputs/brazil_rain_forecast_basins.xlsx (Units, Boxes, REE boxes, NASA points,
Coverage, 'REE 1st-of-month d1-15' = rain in the first 15 days after the 1st: observed vs GEFS vs ECMWF ensemble mean per
REE, Skill = correlation / bias / RMSE of the ensemble mean against NASA POWER over all inits, one native line chart per REE).
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import json
import math
import os
import re
import sys
import threading
import time

import numpy as np
import pandas as pd
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
import xlsx_notes  # noqa: E402

OUT_DIR = os.path.join(ROOT, "output", "Data and Chart Outputs")
STORE_NAME = "newave_rain_store"
BASINS_CSV = os.path.join(ROOT, "south_america", "newave", "rain_basins.csv")
REE_BOXES_CSV = os.path.join(ROOT, "south_america", "newave", "rain_ree_boxes.csv")

GEFS_URL = "https://noaa-gefs-retrospective.s3.amazonaws.com/GEFSv12/reforecast"
GEFS_MEMBERS = ["c00", "p01", "p02", "p03", "p04"]
GEFS_LEADS = list(range(1, 17))           # cumulative mm at the end of lead day 1..16
ECMWF_URL = "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com"
ECMWF_DIRS = ["{d}/00z/ifs/0p25/enfo", "{d}/00z/0p25/enfo", "{d}/00z/0p4-beta/enfo"]
ECMWF_LEAD_DAYS = [3, 7, 10, 15]
ECMWF_MEMBERS = 51
NASA_URL = "https://power.larc.nasa.gov/api/temporal/daily/point"
NASA_REVISION_DAYS = 10
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}

# rough record sizes for the volume estimate (measured on 2019-01-01 GEFS and 2026-01-01 ECMWF, Dec 2026)
GEFS_MB_PER_MEMBER = 13.5      # 40 six-hour records of days 1-10 at ~0.27 MB + the Days:10-16 file 2.5 MB
ECMWF_MB_PER_RECORD = 0.8      # 0.25 deg global tp record (0.4 deg beta files are smaller)
ASSUMED_MB_PER_S = 25.0

_tls = threading.local()


def log(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------------------------------------- catchments
def load_boxes():
    b = pd.read_csv(BASINS_CSV).set_index("box_id")
    w = pd.read_csv(REE_BOXES_CSV)
    return b, w


def nasa_lattice(row, spacing=1.5, cap=3):
    """Sub-rectangle centres of the box: ceil(span / spacing) per axis, at most `cap`."""
    ny = max(1, min(cap, math.ceil((row.lat_max - row.lat_min) / spacing)))
    nx = max(1, min(cap, math.ceil((row.lon_max - row.lon_min) / spacing)))
    pts = []
    for i in range(ny):
        for j in range(nx):
            la = row.lat_min + (i + 0.5) * (row.lat_max - row.lat_min) / ny
            lo = row.lon_min + (j + 0.5) * (row.lon_max - row.lon_min) / nx
            pts.append((round(la, 2), round(lo, 2)))
    return pts


def all_points(boxes):
    rows = []
    for bid, r in boxes.iterrows():
        for k, (la, lo) in enumerate(nasa_lattice(r)):
            rows.append(dict(point=f"{bid}_{k + 1}", box_id=bid, lat=la, lon=lo))
    return pd.DataFrame(rows).set_index("point")


# ---------------------------------------------------------------------------------------------- http
def session():
    s = getattr(_tls, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update(UA)
        ad = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=4)
        s.mount("https://", ad)
        _tls.s = s
    return s


class Missing(Exception):
    """HTTP 404/403: the object does not exist (permanent)."""


def http_get(url, rng=None, tries=5, timeout=(15, 120), text=False):
    h = {"Range": f"bytes={rng[0]}-{rng[1] if rng[1] is not None else ''}"} if rng else {}
    last = None
    for i in range(tries):
        try:
            r = session().get(url, headers=h, timeout=timeout)
            if r.status_code in (403, 404):
                raise Missing(f"{r.status_code} {url}")
            if r.status_code in (429, 500, 502, 503, 504):
                raise RuntimeError(f"HTTP {r.status_code}")
            r.raise_for_status()
            if rng and rng[1] is not None and len(r.content) != rng[1] - rng[0] + 1:
                raise RuntimeError(f"short range read {len(r.content)} of {rng[1] - rng[0] + 1}")
            return r.text if text else r.content
        except Missing:
            raise
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(min(2 ** i, 20))
    raise RuntimeError(f"{url}: {last}")


# ---------------------------------------------------------------------------------------------- grib reduction
_BOXES = None
_GRIDS = {}


def _init_worker(boxes):
    global _BOXES
    _BOXES = boxes


def reduce_bytes(data, scale):
    """One GRIB2 message -> mean over the cells inside each box (array in box order), times `scale`."""
    import eccodes
    h = eccodes.codes_new_from_message(data)
    try:
        sig = tuple(eccodes.codes_get(h, k) for k in ("numberOfPoints", "latitudeOfFirstGridPointInDegrees",
                                                      "longitudeOfFirstGridPointInDegrees",
                                                      "latitudeOfLastGridPointInDegrees",
                                                      "longitudeOfLastGridPointInDegrees"))
        if sig not in _GRIDS:
            lat = eccodes.codes_get_array(h, "latitudes")
            lon = ((eccodes.codes_get_array(h, "longitudes") + 180.0) % 360.0) - 180.0
            idx = []
            for _, la0, la1, lo0, lo1 in _BOXES:
                ix = np.where((lat >= la0) & (lat <= la1) & (lon >= lo0) & (lon <= lo1))[0]
                if len(ix) == 0:     # box smaller than the grid: nearest cell to its centre
                    ix = np.array([int(np.argmin((lat - (la0 + la1) / 2) ** 2 + (lon - (lo0 + lo1) / 2) ** 2))])
                idx.append(ix)
            _GRIDS[sig] = idx
        v = eccodes.codes_get_values(h).astype("float64")
        v[np.abs(v) > 1e15] = np.nan
        return np.array([np.nanmean(v[ix]) for ix in _GRIDS[sig]]) * scale
    finally:
        eccodes.codes_release(h)


def check_grib(b):
    if b[:4] != b"GRIB" or b[-4:] != b"7777":
        raise RuntimeError("not a complete GRIB message")
    return b


# ---------------------------------------------------------------------------------------------- stores
def read_store(path):
    if not os.path.exists(path):
        return pd.DataFrame()
    try:
        return pd.read_parquet(path)
    except Exception as exc:  # noqa: BLE001
        log(f"  store {path} unreadable ({exc}); starting it again")
        return pd.DataFrame()


def write_store(path, df):
    tmp = path + f".tmp{os.getpid()}"
    df.to_parquet(tmp, engine="pyarrow", compression="zstd", index=not isinstance(df.index, pd.RangeIndex))
    os.replace(tmp, path)


def load_state(path):
    if os.path.exists(path):
        try:
            return json.load(open(path))
        except Exception:  # noqa: BLE001
            pass
    return {"gefs": {}, "ecmwf": {}}


def save_state(path, st):
    tmp = path + f".tmp{os.getpid()}"
    json.dump(st, open(tmp, "w"), indent=1, sort_keys=True)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------------------------- init dates
def init_dates(first, last, weekly_step):
    """1st of every month plus every `weekly_step` days from `first`, within [first, last]; monthly 1sts first
    (they are the model's start dates), then the weekly ones, so a time budget cuts the least useful."""
    d1 = [d.date() for d in pd.date_range(first, last, freq="MS")]
    d2 = [first + dt.timedelta(days=k) for k in range(0, (last - first).days + 1, weekly_step)]
    seen = set(d1)
    return d1 + [d for d in d2 if d not in seen]


# ---------------------------------------------------------------------------------------------- GEFSv12 reforecast
def parse_gefs_idx(text):
    """-> [(offset, start_h, end_h)] of the APCP records, with the next record's offset as the end of each."""
    rec = []
    for ln in text.strip().splitlines():
        p = ln.split(":")
        m = re.search(r"APCP:surface:(\d+)-(\d+) hour acc", ln)
        if m:
            rec.append((int(p[1]), int(m.group(1)), int(m.group(2))))
    return rec


def gefs_init(init, tpool, ppool, nbox):
    """All 5 members of one init -> DataFrame rows (member, lead_day, box values)."""
    ymd = init.strftime("%Y%m%d")
    jobs = []     # (member, end_h, future)
    for mem in GEFS_MEMBERS:
        for days, hmax in (("Days:1-10", 240), ("Days:10-16", 384)):
            url = f"{GEFS_URL}/{init.year}/{ymd}00/{mem}/{days}/apcp_sfc_{ymd}00_{mem}.grib2"
            rec = parse_gefs_idx(http_get(url + ".idx", text=True))
            six = [(i, r) for i, r in enumerate(rec) if r[2] - r[1] == 6 and r[1] % 6 == 0 and r[2] <= hmax]
            if len(six) != (40 if hmax == 240 else 24):
                raise RuntimeError(f"{url}.idx: {len(six)} six-hour records")

            def span(i):
                return rec[i + 1][0] - 1 if i + 1 < len(rec) else None

            if days == "Days:10-16":      # small file: one request for the lot
                lo, hi = rec[six[0][0]][0], span(six[-1][0])
                jobs.append((mem, None, (url, (lo, hi), six, rec)))
            else:
                for i, r in six:
                    jobs.append((mem, r[2], (url, (r[0], span(i)), None, None)))
    res = {}

    def run(job):
        mem, end_h, (url, rng, six, rec) = job
        blob = http_get(url, rng)
        if six is None:
            return mem, [(end_h, ppool.submit(reduce_bytes, check_grib(blob), 1.0).result())]
        lo = rng[0]
        got = []
        for i, r in six:
            a = r[0] - lo
            b = (rec[i + 1][0] - lo) if i + 1 < len(rec) else len(blob)
            got.append((r[2], ppool.submit(reduce_bytes, check_grib(blob[a:b]), 1.0).result()))
        return mem, got

    for fut in [tpool.submit(run, j) for j in jobs]:
        mem, got = fut.result()
        for end_h, v in got:
            res.setdefault(mem, {})[end_h] = v
    rows = []
    for mem in GEFS_MEMBERS:
        ends = res[mem]
        daily = []
        for d in GEFS_LEADS:
            hs = [h for h in ends if 24 * (d - 1) < h <= 24 * d]
            if len(hs) != 4:
                raise RuntimeError(f"{init} {mem}: lead day {d} has {len(hs)} six-hour records")
            daily.append(np.sum([ends[h] for h in hs], axis=0))
        cum = np.cumsum(daily, axis=0)
        for d, v in zip(GEFS_LEADS, cum):
            rows.append((pd.Timestamp(init), mem, d, v))
    return rows


# ---------------------------------------------------------------------------------------------- ECMWF open data
def ecmwf_resolve(d, step_h):
    """First of the directory layouts that has the index for this date -> (base url dir, index text).
    S3 answers an absent key in the wrong layout with 404 or, intermittently through some proxies, 503: a layout that
    errors is skipped, but if no layout answers 'absent' for all of them the error is a retryable failure, not 'missing'."""
    ymd = d.strftime("%Y%m%d")
    errors = []
    for pat in ECMWF_DIRS:
        base = f"{ECMWF_URL}/{pat.format(d=ymd)}/{ymd}000000-{step_h}h-enfo-ef"
        try:
            return base, http_get(base + ".index", text=True, tries=3)
        except Missing:
            continue
        except RuntimeError as exc:
            errors.append(str(exc))
    if errors:
        raise RuntimeError(f"no ECMWF layout answered for {ymd} step {step_h}: {errors[0]}")
    raise Missing(f"no ECMWF enfo index for {ymd} step {step_h}")


def ecmwf_tp_records(index_text):
    """{member: (offset, length)} for total precipitation (control = 0, perturbed = number)."""
    out = {}
    for ln in index_text.splitlines():
        if '"tp"' not in ln:
            continue
        j = json.loads(ln)
        if j.get("param") != "tp" or j.get("levtype", "sfc") != "sfc":
            continue
        m = 0 if j["type"] == "cf" else int(j["number"])
        out[m] = (int(j["_offset"]), int(j["_length"]))
    return out


def ecmwf_init(init, tpool, ppool):
    jobs = []
    layout = None
    for d in ECMWF_LEAD_DAYS:
        base, idx = ecmwf_resolve(init, 24 * d)
        if layout is None:
            layout = base
        rec = {m: (base + ".grib2", v) for m, v in ecmwf_tp_records(idx).items()}
        if 0 not in rec:
            # from about May 2026 the control forecast is in its own '-cf' file next to the '-ef' (perturbed) one
            cbase = base[:-3] + "-cf"
            try:
                crec = ecmwf_tp_records(http_get(cbase + ".index", text=True, tries=3))
                if 0 in crec:
                    rec[0] = (cbase + ".grib2", crec[0])
            except Missing:
                pass
        # from May 2026 the open-data ensemble file carries only the 50 perturbed members (no control on S3): accepted
        if len(rec) < ECMWF_MEMBERS - 1:
            raise RuntimeError(f"{base}.index: {len(rec)} tp members")
        for m, (url, (off, ln)) in rec.items():
            jobs.append((m, d, url, (off, off + ln - 1)))

    def run(job):
        m, d, url, rng = job
        return m, d, ppool.submit(reduce_bytes, check_grib(http_get(url, rng)), 1000.0).result()

    rows = []
    for fut in [tpool.submit(run, j) for j in jobs]:
        m, d, v = fut.result()
        rows.append((pd.Timestamp(init), m, d, v))
    return rows


# ---------------------------------------------------------------------------------------------- forecast sources driver
def to_frame(rows, box_ids, old):
    new = pd.DataFrame([[i, m, d, *np.round(v, 2).astype("float32")] for i, m, d, v in rows],
                       columns=["init", "member", "lead_day"] + list(box_ids))
    new["member"] = new["member"].astype(object) if isinstance(new["member"].iloc[0], str) else new["member"].astype("int16")
    new["lead_day"] = new["lead_day"].astype("int16")
    if len(old):
        new = pd.concat([old, new], ignore_index=True)
    return new.drop_duplicates(["init", "member", "lead_day"], keep="last").sort_values(["init", "member", "lead_day"]) \
              .reset_index(drop=True)


def run_forecast(kind, dates, store_path, state, state_path, box_ids, tpool, ppool, deadline, retry_failed, max_inits):
    old = read_store(store_path)
    have = set(pd.to_datetime(old["init"]).dt.date) if len(old) else set()
    st = state[kind]
    todo = [d for d in dates if d not in have and st.get(d.isoformat()) != "missing"
            and (retry_failed or not str(st.get(d.isoformat(), "")).startswith("fail:3"))]
    if max_inits:
        todo = todo[:max_inits]
    log(f"[{kind}] {len(have)} inits stored, {len(todo)} to fetch")
    new_rows, n_ok, n_done = [], 0, 0

    def flush():
        nonlocal old, new_rows
        if new_rows:
            old = to_frame(new_rows, box_ids, old)
            write_store(store_path, old)
            new_rows = []
        save_state(state_path, state)

    for k, d in enumerate(todo):
        if time.time() > deadline:
            log(f"[{kind}] time budget used up after {n_ok} inits; the next run continues")
            break
        t0 = time.time()
        try:
            rows = gefs_init(d, tpool, ppool, len(box_ids)) if kind == "gefs" else ecmwf_init(d, tpool, ppool)
        except Missing as exc:
            st[d.isoformat()] = "missing"
            log(f"[{kind}] {d} not available ({exc})")
            continue
        except Exception as exc:  # noqa: BLE001
            n = int(str(st.get(d.isoformat(), "fail:0")).split(":")[1]) + 1 if str(st.get(d.isoformat(), "")).startswith("fail:") else 1
            st[d.isoformat()] = f"fail:{n}"
            log(f"[{kind}] {d} FAILED (attempt {n}): {exc}")
            continue
        new_rows += rows
        st.pop(d.isoformat(), None)
        n_ok += 1
        log(f"[{kind}] {d} ok in {time.time() - t0:.0f}s ({k + 1}/{len(todo)})")
        if n_ok % 10 == 0:
            flush()
    flush()
    return old


# ---------------------------------------------------------------------------------------------- NASA POWER
def fetch_nasa(lat, lon, start, end, tries=4):
    params = {"parameters": "PRECTOTCORR", "community": "AG", "latitude": lat, "longitude": lon,
              "start": start.strftime("%Y%m%d"), "end": end.strftime("%Y%m%d"), "format": "JSON"}
    last = None
    for i in range(tries):
        try:
            r = requests.get(NASA_URL, params=params, headers=UA, timeout=(15, 120))
            if r.status_code == 429:
                time.sleep(30 * (i + 1))
                continue
            r.raise_for_status()
            p = r.json()["properties"]["parameter"]["PRECTOTCORR"]
            s = pd.Series({pd.Timestamp(k): float(v) for k, v in p.items()})
            return s.where(s > -998)
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"{lat},{lon}: {last}")


def run_nasa(points, path, first, deadline, max_points):
    daily = read_store(path)
    if len(daily):
        daily.index = pd.to_datetime(daily.index)
    today = dt.date.today()
    done = 0
    for pid, r in points.iterrows():
        if max_points and done >= max_points:
            break
        if time.time() > deadline:
            log("[nasa] time budget used up; the next run continues")
            break
        have = daily[pid].dropna() if pid in daily else pd.Series(dtype=float)
        start = max(first, have.index.max().date() - dt.timedelta(days=NASA_REVISION_DAYS)) if len(have) else first
        try:
            s = fetch_nasa(r.lat, r.lon, start, today).dropna()
        except Exception as exc:  # noqa: BLE001
            log(f"[nasa] {pid} FAILED {exc}")
            continue
        if pid not in daily:
            daily[pid] = np.nan
        daily = daily.reindex(daily.index.union(s.index))
        daily.loc[s.index, pid] = s.values
        done += 1
        if done % 10 == 0:
            write_store(path, daily.sort_index().rename_axis("date"))
            log(f"[nasa] {done} points fetched")
        time.sleep(0.5)
    daily = daily.sort_index().rename_axis("date")
    if len(daily):
        write_store(path, daily)
    log(f"[nasa] {daily.shape[1]} points stored, {len(points)} defined, last day "
        f"{daily.dropna(how='all').index.max().date() if len(daily) else 'none'}")
    return daily


# ---------------------------------------------------------------------------------------------- summary workbook
def ree_matrix(boxes, wts):
    """box x REE weight matrix (columns REE names)."""
    m = wts.pivot_table(index="box_id", columns="ons_name", values="weight", aggfunc="sum").reindex(boxes.index).fillna(0.0)
    return m


def ens_mean_ree(df, W):
    if not len(df):
        return pd.DataFrame()
    bx = [c for c in W.index if c in df.columns]
    g = df.groupby(["init", "lead_day"])[bx].mean()
    return g.dot(W.loc[bx])


def build_workbook(path, boxes, wts, points, daily, gefs, ecmwf, state, store_dir):
    W = ree_matrix(boxes, wts)
    rees = list(W.columns)
    box_obs = pd.DataFrame(index=daily.index)
    for bid in boxes.index:
        cols = [p for p in points.index[points.box_id == bid] if p in daily]
        if cols:
            box_obs[bid] = daily[cols].mean(axis=1, skipna=True)
    box_obs = box_obs[box_obs.notna().all(axis=1)] if len(box_obs.columns) else box_obs   # a day counts only if every box has it
    ree_obs = box_obs.dot(W.loc[box_obs.columns]) if len(box_obs.columns) else pd.DataFrame()

    fc = {"GEFS": ens_mean_ree(gefs, W), "ECMWF": ens_mean_ree(ecmwf, W)}

    def obs_cum(inits, lead):
        out = {}
        for i in inits:
            w = ree_obs[(ree_obs.index >= i) & (ree_obs.index < i + pd.Timedelta(days=lead))] if len(ree_obs) else ree_obs.iloc[0:0]
            out[i] = w.sum() if len(w) == lead else pd.Series(np.nan, index=rees)
        return pd.DataFrame(out).T

    # 1st-of-month table, days 1-15
    first_inits = pd.date_range("2016-01-01", dt.date.today().replace(day=1), freq="MS")
    mon = pd.DataFrame(index=first_inits)
    o15 = obs_cum(first_inits, 15)
    for r in rees:
        mon[f"{r} observed (NASA POWER)"] = o15[r]
        for src in ("GEFS", "ECMWF"):
            f = fc[src]
            if len(f) and 15 in f.index.get_level_values("lead_day"):
                s = f.xs(15, level="lead_day")[r]
                mon[f"{r} {src} ensemble mean"] = s.reindex(first_inits)
            else:
                mon[f"{r} {src} ensemble mean"] = np.nan
    mon.index.name = "init (1st of month)"

    # skill: ensemble mean vs NASA POWER over every stored init
    sk = []
    for src, f in fc.items():
        if not len(f):
            continue
        for lead in (7, 10, 15):
            if lead not in f.index.get_level_values("lead_day"):
                continue
            fl = f.xs(lead, level="lead_day")
            ob = obs_cum(fl.index, lead)
            for r in rees:
                j = pd.concat([ob[r], fl[r]], axis=1, keys=["o", "f"]).dropna()
                if len(j) < 5:
                    continue
                sk.append(dict(source=src, ree=r, lead_days=lead, n_inits=len(j), mean_obs_mm=round(j.o.mean(), 1),
                               mean_fc_mm=round(j.f.mean(), 1), bias_mm=round((j.f - j.o).mean(), 1),
                               rmse_mm=round(float(np.sqrt(((j.f - j.o) ** 2).mean())), 1),
                               corr=round(float(j.o.corr(j.f)), 3)))
    skill = pd.DataFrame(sk)

    cov = []
    for name, df, mems in (("GEFSv12 reforecast", gefs, "c00,p01-p04"), ("ECMWF IFS ensemble", ecmwf, "control + 50")):
        key = "gefs" if name.startswith("GEFS") else "ecmwf"
        if len(df):
            ii = pd.to_datetime(df["init"]).drop_duplicates()
            cov.append(dict(source=name, inits_stored=len(ii), first_init=ii.min().date(), last_init=ii.max().date(),
                            members=mems, lead_days=",".join(map(str, sorted(df.lead_day.unique()))),
                            not_available=sum(v == "missing" for v in state[key].values()),
                            failing=sum(str(v).startswith("fail") for v in state[key].values())))
        else:
            cov.append(dict(source=name, inits_stored=0, members=mems))
    if len(daily):
        d = daily.dropna(how="all")
        cov.append(dict(source="NASA POWER PRECTOTCORR", inits_stored=daily.shape[1], first_init=d.index.min().date(),
                        last_init=d.index.max().date(), members="points, not inits"))
    cov = pd.DataFrame(cov).set_index("source")

    notes = [
        "UNITS",
        "All rain in mm. Boxes: mean over the grid cells (forecast) or over the lattice points (NASA POWER) inside a lat/lon rectangle.",
        "Forecast rain: cumulative mm over days 1..L after the initialisation (day 1 = the init day, 00-24 UTC). Observed: the same days of NASA POWER.",
        "'REE 1st-of-month d1-15': mm over the first 15 days after the 1st, REE value = sum of box value x weight (rain_ree_boxes.csv); forecast = mean of the ensemble members.",
        "",
        "READ THIS BEFORE USING",
        "Rainfall only - not inflow. Rain-to-flow lags, soil moisture, snow-free but regulated rivers and reservoir operation sit between this and the ENA the model forecasts; phase 2 tests whether it adds skill to the first-month regression.",
        "Boxes are APPROXIMATE rectangles drawn around the approximate coordinates of the REE's dams (rounded to 0.1 degree) and general river geography - not catchment polygons. Box weights inside an REE are an ASSUMPTION (not energy-weighted).",
        "NASA POWER is a MERRA-2/IMERG reanalysis-satellite product on a 0.5 x 0.625 degree grid, NOT rain-gauge data: 'observed' here means 'NASA's estimate', and the forecast-vs-observed gap includes the reanalysis error.",
        "GEFSv12 reforecast is a hindcast (a frozen 2019 model re-run on past dates, 5 members); ECMWF open data is the operational IFS ensemble of the day (model changes over 2023-26, 0.4 degree files before Feb 2024). Bias in either is for phase 2 to calibrate, not corrected here.",
        "Not available / not used: ONS's own rain-runoff forecast inflows (not public), CCEE (HTTP 403), CPTEC/INMET (blocked from GitHub Actions), ONS station rain (5 yearly files only).",
        "",
        "SOURCES",
        "NOAA GEFSv12 reforecast: https://registry.opendata.aws/noaa-gefs-reforecast/ (s3://noaa-gefs-retrospective, anonymous) - Hamill et al. 2022, MWR 150.",
        "ECMWF open data: https://www.ecmwf.int/en/forecasts/datasets/open-data (s3 ecmwf-forecasts, CC-BY-4.0).",
        "NASA POWER daily point API: https://power.larc.nasa.gov/api/temporal/daily/point (PRECTOTCORR).",
        "Script: discovery_archive/south_america/NEWAVE_RAIN_FORECAST_PULL.py; stores under output/Data and Chart Outputs/newave_rain_store/.",
    ]
    titles = {"UNITS", "READ THIS BEFORE USING", "SOURCES"}
    sheets = {"Coverage": cov, "Boxes": boxes.drop(columns=["notes"]), "REE boxes": wts.set_index(["ree_code", "ons_name", "box_id"]),
              "NASA points": points, "REE 1st-of-month d1-15": mon.round(1)}
    if len(skill):
        sheets["Skill"] = skill.set_index(["source", "ree", "lead_days"])
    xlsx_notes.write_workbook(path, sheets, notes, titles)

    import xlsx_charts
    from openpyxl import load_workbook
    wb = load_workbook(path)
    for r in rees:
        cols = [c for c in mon.columns if c.startswith(r + " ")]
        d = mon[cols].copy()
        d.columns = [c[len(r) + 1:] for c in cols]
        d = d.loc[:, d.notna().any()]
        if d.shape[1] < 2:
            continue
        xlsx_charts.add_chart_sheet(
            path, d.round(1), f"{r}: rain in the first 15 days after the 1st, observed vs forecast (mm)", "mm in 15 days",
            sheet_name=f"Chart {r}"[:31], wb=wb)
    xlsx_charts.save_atomic(wb, path)
    log(f"wrote {path}")


# ---------------------------------------------------------------------------------------------- main
def estimate(args, n_gefs, n_ecmwf, n_nasa_pts):
    g_mb = n_gefs * len(GEFS_MEMBERS) * GEFS_MB_PER_MEMBER
    e_mb = n_ecmwf * ECMWF_MEMBERS * len(ECMWF_LEAD_DAYS) * ECMWF_MB_PER_RECORD
    g_req = n_gefs * len(GEFS_MEMBERS) * (2 + 40 + 1)
    e_req = n_ecmwf * (ECMWF_MEMBERS * len(ECMWF_LEAD_DAYS) + len(ECMWF_LEAD_DAYS))
    dec = n_gefs * len(GEFS_MEMBERS) * 64 + n_ecmwf * ECMWF_MEMBERS * len(ECMWF_LEAD_DAYS)
    log("DOWNLOAD / RUNTIME ESTIMATE for what is still to fetch")
    log(f"  GEFSv12 : {n_gefs} inits x 5 members: ~{g_mb / 1024:.1f} GB, ~{g_req:,} requests")
    log(f"  ECMWF   : {n_ecmwf} inits x {ECMWF_MEMBERS} members x leads {ECMWF_LEAD_DAYS}: ~{e_mb / 1024:.1f} GB, ~{e_req:,} requests")
    log(f"  NASA    : {n_nasa_pts} points (one request each; first run ~12 years of days each, ~150 KB)")
    log(f"  GRIB decodes (0.25 deg global field, ~25 ms each): ~{dec:,} -> ~{dec * 0.025 / 60 / max(args.procs, 1):.0f} min on {args.procs} processes")
    log(f"  at ~{ASSUMED_MB_PER_S:.0f} MB/s: ~{(g_mb + e_mb) / ASSUMED_MB_PER_S / 60:.0f} min of transfer; budget {args.budget_min:.0f} min "
        f"(a run that stops early continues next time)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", default="nasa,gefs,ecmwf")
    ap.add_argument("--budget-min", type=float, default=300)
    ap.add_argument("--out-dir", default=OUT_DIR)
    ap.add_argument("--gefs-from", type=dt.date.fromisoformat, default=dt.date(2016, 1, 1))
    ap.add_argument("--gefs-to", type=dt.date.fromisoformat, default=dt.date(2019, 12, 31))
    ap.add_argument("--ecmwf-from", type=dt.date.fromisoformat, default=dt.date(2023, 1, 18))
    ap.add_argument("--ecmwf-to", type=dt.date.fromisoformat, default=None, help="default: yesterday")
    ap.add_argument("--nasa-from", type=dt.date.fromisoformat, default=dt.date(2015, 1, 1))
    ap.add_argument("--weekly-step", type=int, default=7)
    ap.add_argument("--threads", type=int, default=16)
    ap.add_argument("--procs", type=int, default=min(4, os.cpu_count() or 2))
    ap.add_argument("--max-inits", type=int, default=0, help="testing: fetch at most this many inits per forecast source")
    ap.add_argument("--max-points", type=int, default=0, help="testing: fetch at most this many NASA points")
    ap.add_argument("--retry-failed", action="store_true")
    ap.add_argument("--no-workbook", action="store_true")
    args = ap.parse_args()
    srcs = [s.strip() for s in args.sources.split(",") if s.strip()]
    t_start = time.time()

    boxes, wts = load_boxes()
    points = all_points(boxes)
    store_dir = os.path.join(args.out_dir, STORE_NAME)
    os.makedirs(store_dir, exist_ok=True)
    p_gefs = os.path.join(store_dir, "gefs_reforecast_boxes.parquet")
    p_ecmwf = os.path.join(store_dir, "ecmwf_ifs_enfo_boxes.parquet")
    p_nasa = os.path.join(store_dir, "nasa_power_daily_points.parquet")
    p_state = os.path.join(store_dir, "state.json")
    state = load_state(p_state)
    for k in ("gefs", "ecmwf"):
        state.setdefault(k, {})

    ecmwf_to = args.ecmwf_to or (dt.date.today() - dt.timedelta(days=1))
    d_gefs = init_dates(args.gefs_from, args.gefs_to, args.weekly_step)
    d_ecmwf = init_dates(args.ecmwf_from, ecmwf_to, args.weekly_step)
    gefs_old, ecmwf_old = read_store(p_gefs), read_store(p_ecmwf)
    hg = set(pd.to_datetime(gefs_old["init"]).dt.date) if len(gefs_old) else set()
    he = set(pd.to_datetime(ecmwf_old["init"]).dt.date) if len(ecmwf_old) else set()
    n_g = len([d for d in d_gefs if d not in hg and state["gefs"].get(d.isoformat()) != "missing"]) if "gefs" in srcs else 0
    n_e = len([d for d in d_ecmwf if d not in he and state["ecmwf"].get(d.isoformat()) != "missing"]) if "ecmwf" in srcs else 0
    if args.max_inits:
        n_g, n_e = min(n_g, args.max_inits), min(n_e, args.max_inits)
    log(f"{len(boxes)} boxes, {len(wts.ons_name.unique())} REEs, {len(points)} NASA points")
    estimate(args, n_g, n_e, len(points) if "nasa" in srcs else 0)

    box_list = [(bid, r.lat_min, r.lat_max, r.lon_min, r.lon_max) for bid, r in boxes.iterrows()]
    box_ids = list(boxes.index)
    deadline_all = t_start + args.budget_min * 60 - 120      # keep two minutes to write the workbook

    def deadline_for(i):
        left = deadline_all - time.time()
        return time.time() + left / max(len(srcs) - i, 1)

    daily = read_store(p_nasa)
    if len(daily):
        daily.index = pd.to_datetime(daily.index)
    gefs, ecmwf = gefs_old, ecmwf_old
    needs_grib = any(s in srcs for s in ("gefs", "ecmwf"))
    ppool = cf.ProcessPoolExecutor(max_workers=args.procs, initializer=_init_worker, initargs=(box_list,)) if needs_grib else None
    tpool = cf.ThreadPoolExecutor(max_workers=args.threads) if needs_grib else None
    try:
        for i, s in enumerate(srcs):
            dl = deadline_for(i)
            if s == "nasa":
                daily = run_nasa(points, p_nasa, args.nasa_from, dl, args.max_points)
            elif s == "gefs":
                gefs = run_forecast("gefs", d_gefs, p_gefs, state, p_state, box_ids, tpool, ppool, dl, args.retry_failed, args.max_inits)
            elif s == "ecmwf":
                ecmwf = run_forecast("ecmwf", d_ecmwf, p_ecmwf, state, p_state, box_ids, tpool, ppool, dl, args.retry_failed, args.max_inits)
            else:
                log(f"unknown source {s}")
    finally:
        if tpool:
            tpool.shutdown(wait=False, cancel_futures=True)
        if ppool:
            ppool.shutdown(wait=False, cancel_futures=True)
    if not args.no_workbook:
        build_workbook(os.path.join(args.out_dir, "brazil_rain_forecast_basins.xlsx"), boxes, wts, points,
                       daily if len(daily) else pd.DataFrame(), gefs, ecmwf, state, store_dir)
    log(f"done in {(time.time() - t_start) / 60:.1f} min")


if __name__ == "__main__":
    main()
