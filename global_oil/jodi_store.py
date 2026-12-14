"""Shared helper for the JODI Oil raw-row stores (global_oil/JODI_OIL_SUPPLY_EXPORTS.py; middle_east/GULF_JODI.py can use it).

OWNER'S RULE: the store (a csv.gz of raw JODI rows) is only ever APPENDED to, never overwritten from a new file:
  * read the stored rows;
  * from the new JODI file take only rows whose KEY is new, or whose value changed and whose month lies inside the
    revision window (the last REVISION_MONTHS months of the new file's latest month);
  * NEVER delete a stored row the new file lacks or shows blank (JODI drops history, countries stop reporting);
  * every row carries first_seen and last_updated (date the run saw it first / last changed it);
  * written atomically (temp file in the same directory, then os.replace).
Rows are kept as strings exactly as JODI gives them (OBS_VALUE included), so unchanged rows compare equal.
"""
import os

import pandas as pd

KEY = ["REF_AREA", "TIME_PERIOD", "ENERGY_PRODUCT", "FLOW_BREAKDOWN", "UNIT_MEASURE"]
REVISION_MONTHS = 12


def read_store(path):
    if not os.path.exists(path):
        return None
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def merge_store(stored, new, today, revision_months=REVISION_MONTHS):
    """-> (merged frame, stats dict). `new` has the KEY columns, OBS_VALUE (string), optionally ASSESSMENT_CODE, File."""
    today = pd.Timestamp(today).strftime("%Y-%m-%d")
    new = new.copy()
    new = new[new["OBS_VALUE"].notna() & (new["OBS_VALUE"].astype(str).str.strip() != "")]
    new["OBS_VALUE"] = new["OBS_VALUE"].astype(str).str.strip()
    new = new.drop_duplicates(KEY, keep="last")
    if stored is None or not len(stored):
        out = new.copy()
        out["first_seen"] = today
        out["last_updated"] = today
        return out.sort_values(KEY).reset_index(drop=True), {"added": len(out), "revised": 0, "kept_absent": 0}
    for c in new.columns:
        if c not in stored.columns and c not in ("first_seen", "last_updated"):
            stored[c] = ""
    for c in ("first_seen", "last_updated"):
        if c not in stored.columns:
            stored[c] = today
    cols = list(stored.columns)
    latest = pd.to_datetime(new["TIME_PERIOD"], format="%Y-%m", errors="coerce").max()
    window = latest - pd.DateOffset(months=revision_months - 1) if pd.notna(latest) else None
    s = stored.set_index(KEY)
    n = new.set_index(KEY)
    is_new = ~n.index.isin(s.index)
    both = n.index[~is_new]
    changed_idx = []
    if len(both):
        sv = s.loc[both, "OBS_VALUE"]
        nv = n.loc[both, "OBS_VALUE"]
        diff = (pd.to_numeric(sv, errors="coerce").values != pd.to_numeric(nv, errors="coerce").values) & (sv.values != nv.values)
        months = pd.to_datetime(pd.Series(both.get_level_values("TIME_PERIOD")), format="%Y-%m", errors="coerce")
        inwin = (months >= window).values if window is not None else diff
        changed_idx = list(both[diff & inwin])
    added = n[is_new].copy()
    added["first_seen"] = today
    added["last_updated"] = today
    if changed_idx:
        for c in n.columns:
            if c in s.columns:
                s.loc[changed_idx, c] = n.loc[changed_idx, c].values
        s.loc[changed_idx, "last_updated"] = today
    out = pd.concat([s, added[[c for c in s.columns if c in added.columns]]])
    out = out.reset_index()
    for c in cols:
        if c not in out:
            out[c] = ""
    out = out[cols].fillna("")
    stats = {"added": int(is_new.sum()), "revised": len(changed_idx),
             "kept_absent": int((~s.index.isin(n.index)).sum())}
    return out.sort_values(KEY).reset_index(drop=True), stats


def write_store(df, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    try:
        df.to_csv(tmp, index=False, compression="gzip")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# ------------------------------------------------------------------ whole-file download (shared with GULF_JODI)

def download_oil_files(base, files, rel_prev, ua, keep=None, areas=None, force=False, log=print, now=lambda: ""):
    """Download the JODI Oil world zips only when Last-Modified or length differ from `rel_prev`
    ({'oil primary': 'Last-Modified|Length'}). Returns (frame of NUMERIC rows or None if unchanged, release rows).
    keep = set of 'PRODUCT|FLOW|UNIT' strings (None = all); areas = set of REF_AREA codes (None = all countries).
    Non-numeric OBS_VALUE ('-', 'x', blank) rows are dropped: JODI uses them for 'no data'."""
    import io
    import zipfile

    import requests
    s = requests.Session()
    s.headers.update(ua)
    rels, changed = [], force
    for kind, fn in files.items():
        url = base + fn
        h = s.head(url, timeout=120, allow_redirects=True)
        lm, ln = h.headers.get("Last-Modified", ""), h.headers.get("Content-Length", "")
        rels.append({"Source": f"oil {kind}", "URL": url, "Last-Modified": lm, "Length": ln, "Checked": now()})
        if rel_prev.get(f"oil {kind}", "") == f"{lm}|{ln}" and not force:
            log(f"JODI oil {kind}: unchanged ({lm})")
            continue
        changed = True
    if not changed:
        return None, rels
    parts = []
    need = {"REF_AREA", "TIME_PERIOD", "ENERGY_PRODUCT", "FLOW_BREAKDOWN", "UNIT_MEASURE", "OBS_VALUE"}
    for kind, fn in files.items():
        r = s.get(base + fn, timeout=900)
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))
        member = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        log(f"JODI oil {kind}: {len(r.content) / 1e6:.1f} MB, member {member}")
        for chunk in pd.read_csv(z.open(member), dtype=str, chunksize=500_000):
            chunk.columns = [c.strip().upper() for c in chunk.columns]
            if not need <= set(chunk.columns):
                raise RuntimeError(f"JODI oil {kind}: columns {list(chunk.columns)} lack {need - set(chunk.columns)}")
            m = pd.to_numeric(chunk["OBS_VALUE"], errors="coerce").notna()
            if areas is not None:
                m &= chunk["REF_AREA"].isin(areas)
            if keep is not None:
                m &= (chunk["ENERGY_PRODUCT"] + "|" + chunk["FLOW_BREAKDOWN"] + "|" + chunk["UNIT_MEASURE"]).isin(keep)
            c = chunk.loc[m, KEY + ["OBS_VALUE"] + (["ASSESSMENT_CODE"] if "ASSESSMENT_CODE" in chunk else [])].copy()
            c["File"] = kind
            parts.append(c)
    return (pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=KEY + ["OBS_VALUE"])), rels
