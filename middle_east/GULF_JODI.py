"""
Gulf gas and oil, MONTHLY, from JODI (labelled fallback): Saudi Arabia, United Arab Emirates, Qatar, Kuwait, Oman,
Bahrain, Iraq, Iran -> output/Data and Chart Outputs/gulf_jodi_gas_oil_monthly.xlsx

WHY JODI: no Gulf state publishes monthly gas or oil balances that GitHub Actions can reach as a table (owner, Dec 2026:
'one script for JODI'). JODI data are each country's own monthly submission to the Joint Organisations Data
Initiative; they are not that country's official publication, so every series, sheet and chart says 'JODI (fallback)'.
Gaps are left as gaps; nothing is estimated or filled.
REPORTING STOPS (JODI Oil file of Dec 2026, crude production): UAE and Qatar stop after Dec 2018, Iran after Jul 2018,
Oman after Feb 2016, Iraq after Mar 2024; Saudi Arabia, Kuwait and Bahrain are current. Saudi Arabia is not in JODI's
gas country list at all. 'Coverage' shows first/last month per country and series. Reported values are used as reported (unlike Egypt, LNG exports
are taken from JODI's own LNG rows: the Gulf exporters report them and there is no other balance to imply them from).

SOURCES
  GAS  JODI Gas World database, Beyond 20/20 table viewer at jodidb.org (ReportId 38673), the same viewer and code as
       middle_east/EGYPT_GAS.py (Viewer, parse_jodi): Product natural gas, every BALANCE row, unit Million Standard
       Cubic Metres (MSCM), monthly from Jan 2009. Bcf/d = MSCM x 0.0353147 / days in the month (DERIVED).
  OIL  JODI Oil World database, the 'world primary' (crude, NGL) and 'world secondary' (products) CSV zips at
       https://www.jodidata.org/_resources/files/downloads/oil-data/ (REF_AREA, TIME_PERIOD, ENERGY_PRODUCT,
       FLOW_BREAKDOWN, UNIT_MEASURE, OBS_VALUE, ASSESSMENT_CODE). Whole files: downloaded only when Last-Modified or
       length changes (recorded on 'Releases'); all Gulf rows (every product, flow and unit) are kept long in
       output/Data and Chart Outputs/jodi_store/gulf_jodi_oil_raw.csv.gz (too many rows for a sheet); the key
       series in thousand barrels a day (KBD; stocks in thousand barrels, KBBL) are on 'Oil monthly (JODI fallback)'.
       Crude 'direct use' (DIRECUSE) is crude burned without refining, mostly in power plants (Saudi Arabia, Iraq,
       Kuwait); the file date is on 'Releases' - if it is months old the oil sheets stop there.
INCREMENTAL: the committed workbook is the history store. Gas: each run re-fetches from 12 months before the last stored
month (revisions) plus any gap; a value JODI now shows as '-' does not erase a stored one. Oil: whole file, replaced
only when it changes.
Schedule: 1st and 15th (.github/workflows/gulf_jodi.yml). Charts: add_charts.py REGISTRY 'gulf_jodi_gas_oil_monthly.xlsx'.
Usage: python3 middle_east/GULF_JODI.py [--out <xlsx>] [--full] [--skip-gas] [--skip-oil]
"""
import argparse
import csv
import io
import os
import sys
import zipfile
from datetime import datetime, timezone

import pandas as pd
import requests

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)
sys.path.insert(0, os.path.join(REPO_ROOT, "middle_east"))
import xlsx_notes  # noqa: E402
import EGYPT_GAS as EG  # noqa: E402

DEFAULT_OUT = os.path.join(REPO_ROOT, "output", "Data and Chart Outputs", "gulf_jodi_gas_oil_monthly.xlsx")
FIRST_MONTH = pd.Timestamp("2009-01-01")
BCF_PER_MCM = 0.0353147
# (name used in sheet columns, JODI gas viewer label prefix, ISO2 in the oil files)
COUNTRIES = [("Saudi Arabia", "Saudi Arabia", "SA"), ("United Arab Emirates", "United Arab Emirates", "AE"),
             ("Qatar", "Qatar", "QA"), ("Kuwait", "Kuwait", "KW"), ("Oman", "Oman", "OM"),
             ("Bahrain", "Bahrain", "BH"), ("Iraq", "Iraq", "IQ"), ("Iran", "Iran", "IR")]
GAS_KEEP = [("Production", "Production"), ("Imports_LNG_reported", "LNG imports"), ("Imports_pipeline", "Pipeline imports"),
            ("Exports_LNG_reported", "LNG exports"), ("Exports_pipeline", "Pipeline exports"), ("Stock_change", "Stock change"),
            ("GID_observed", "Consumption (gross inland deliveries, observed)"),
            ("Electricity_and_heat", "Of which electricity and heat"), ("Closing_stocks", "Closing stocks")]
OIL_BASE = "https://www.jodidata.org/_resources/files/downloads/oil-data/"
OIL_FILES = {"primary": "world_primary_csv.zip", "secondary": "world_secondary_csv.zip"}
# (product, flow, unit, label) -> key series on 'Oil monthly'
OIL_KEY = [("CRUDEOIL", "INDPROD", "KBD", "Crude production"),
           ("TOTCRUDE", "INDPROD", "KBD", "Crude + NGL + other production"),
           ("CRUDEOIL", "TOTEXPSB", "KBD", "Crude exports"),
           ("CRUDEOIL", "REFINOBS", "KBD", "Crude refinery intake"),
           ("CRUDEOIL", "DIRECUSE", "KBD", "Crude direct use (burn)"),
           ("CRUDEOIL", "CLOSTLV", "KBBL", "Crude closing stocks"),
           ("TOTPRODS", "TOTDEMO", "KBD", "Product demand, total"),
           ("RESFUEL", "TOTDEMO", "KBD", "Fuel oil demand"),
           ("GASDIES", "TOTDEMO", "KBD", "Gas/diesel oil demand"),
           ("TOTPRODS", "REFGROUT", "KBD", "Refinery output, total"),
           ("TOTPRODS", "TOTEXPSB", "KBD", "Product exports, total")]

S_GAS = "Gas monthly (JODI fallback)"
S_GAS_RAW = "Gas raw mscm (JODI fallback)"
S_GAS_TOT = "Gulf gas total (JODI fallback)"
S_OIL = "Oil monthly (JODI fallback)"
OIL_STORE = os.path.join(REPO_ROOT, "output", "Data and Chart Outputs", "jodi_store", "gulf_jodi_oil_raw.csv.gz")
S_COV = "Coverage"
S_REL = "Releases"
log = EG.log


def gcol(country, stem):
    return f"{country}|{stem}"


# ------------------------------------------------------------------ gas (JODI viewer)

def gas_handles(v):
    """One listing download -> handle guess per country, each checked by label (EGYPT_GAS.country_handle as fallback)."""
    listing = v.download({"Country": None, "Product": [0], "BALANCE": [0], "Unit": [0], "TIME": [0]})
    names = [r[0] for r in csv.reader(io.StringIO(listing)) if len(r) > 2 and r[0] not in ("", "Country")]
    out = {}
    for name, label, _ in COUNTRIES:
        g = next((i for i, n in enumerate(names) if n.startswith(label)), None)
        if g is not None:
            out[name] = g
    return out, names


def fetch_gas(stored, full=False):
    v = EG.Viewer()
    handles, names = gas_handles(v)
    log(f"JODI gas: handles {handles}")
    start = FIRST_MONTH
    if not full and stored is not None and len(stored):
        have = stored.dropna(how="all")
        if len(have):
            all_m = pd.date_range(FIRST_MONTH, have.index.max(), freq="MS")
            gaps = [m for m in all_m if m not in have.index]
            start = min([have.index.max() - pd.DateOffset(months=EG.REVISION_MONTHS)] + gaps)
    h0 = (start.year - EG.JODI_T0.year) * 12 + start.month - 1
    last = (v.n_time or 0) - 1
    times = list(range(h0, last + 1)) if v.n_time else None
    frames, notes = [], []
    for name, label, _ in COUNTRIES:   # one download per country: the viewer refuses a multi-country, all-month table
        if name not in handles:
            notes.append(f"{name}: not in the JODI gas country list")
            log(f"  {name}: not in the JODI gas country list")
            continue
        try:
            body = v.download({"Country": [handles[name]], "Product": [0], "BALANCE": None, "Unit": [0], "TIME": times})
            df = EG.parse_jodi(body, label)
            if df.dropna(how="all").empty:
                raise RuntimeError(f"handle {handles[name]} gave no {label} rows")
        except Exception as e:  # noqa: BLE001  (a wrong handle guess: EGYPT_GAS.country_handle checks by label)
            log(f"  {name}: {e}; checking the handle by label")
            try:
                h, lab = v.country_handle(label)
                df = EG.parse_jodi(v.download({"Country": [h], "Product": [0], "BALANCE": None, "Unit": [0], "TIME": times}), label)
                notes.append(f"{name}: handle {h} ({lab})")
            except Exception as e2:  # noqa: BLE001
                log(f"  {name}: not available ({e2})")
                notes.append(f"{name}: not available from JODI gas ({type(e2).__name__})")
                continue
        log(f"  {name}: {df.dropna(how='all').shape[0]} months")
        df.columns = [gcol(name, c.replace("_JODI_fallback_mcm", "")) for c in df.columns]
        frames.append(df)
    new = pd.concat(frames, axis=1) if frames else pd.DataFrame()
    return new, f"JODI gas viewer ReportId {EG.JODI_REPORT}, TIME handles {h0}-{last}, from {start:%b %Y}", notes


def merge(stored, new):
    if stored is None or not len(stored):
        return new.sort_index()
    out = stored.reindex(index=stored.index.union(new.index), columns=stored.columns.union(new.columns, sort=False))
    for c in new.columns:
        nv = new[c].dropna()
        lost = stored[c].dropna().index.intersection(new.index).difference(nv.index) if c in stored else []
        if len(lost):
            log(f"  {c}: JODI now shows '-' for {len(lost)} stored month(s); stored values kept")
        out.loc[nv.index, c] = nv
    return out.sort_index()


def gas_tables(raw):
    raw = raw.copy()
    for name, _, _ in COUNTRIES:   # zero production = not reported (a producing country cannot produce nothing)
        c = gcol(name, "Production")
        if c in raw:
            raw.loc[raw[c] == 0, c] = float("nan")
    days = raw.index.days_in_month
    wide = pd.DataFrame(index=raw.index)
    for name, _, _ in COUNTRIES:
        for stem, lab in GAS_KEEP:
            c = gcol(name, stem)
            if c in raw:
                k = f"{name} | {lab}"
                if stem == "Closing_stocks":
                    wide[f"{k} (MSCM)"] = raw[c]
                else:
                    wide[f"{k} (Bcf/d)"] = (raw[c] * BCF_PER_MCM / days).round(4)
    # Gulf total: only months where EVERY country that reports the item somewhere has a value (nothing filled)
    tot = pd.DataFrame(index=raw.index)
    for stem, lab in GAS_KEEP:
        if stem in ("Closing_stocks", "Stock_change"):
            continue
        cs = [gcol(n, stem) for n, _, _ in COUNTRIES if gcol(n, stem) in raw and raw[gcol(n, stem)].notna().any()]
        if not cs:
            continue
        block = raw[cs]
        s = (block.sum(axis=1, min_count=len(cs)) * BCF_PER_MCM / days).round(4)
        tot[f"Gulf total | {lab} (Bcf/d)"] = s
        tot[f"{lab}: countries reporting"] = block.notna().sum(axis=1)
        tot[f"{lab}: countries missing"] = block.apply(lambda r: ", ".join(c.split("|")[0] for c in cs if pd.isna(r[c])), axis=1)
    return wide, tot


# ------------------------------------------------------------------ oil (JODI whole files)

def fetch_oil(rel_prev, force=False):
    """-> (long frame of Gulf rows or None if unchanged, release rows)."""
    s = requests.Session()
    s.headers.update(EG.UA)
    rels, parts, changed = [], [], force
    for kind, fn in OIL_FILES.items():
        url = OIL_BASE + fn
        h = s.head(url, timeout=120, allow_redirects=True)
        lm, ln = h.headers.get("Last-Modified", ""), h.headers.get("Content-Length", "")
        prev = rel_prev.get(f"oil {kind}", "")
        rels.append({"Source": f"oil {kind}", "URL": url, "Last-Modified": lm, "Length": ln, "Checked": now()})
        if prev == f"{lm}|{ln}" and not force:
            log(f"JODI oil {kind}: unchanged ({lm})")
            continue
        changed = True
    if not changed:
        return None, rels
    isos = {iso for _, _, iso in COUNTRIES}
    for kind, fn in OIL_FILES.items():
        r = s.get(OIL_BASE + fn, timeout=600)
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))
        member = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        log(f"JODI oil {kind}: {len(r.content) / 1e6:.1f} MB, member {member}")
        for chunk in pd.read_csv(z.open(member), dtype=str, chunksize=500_000):
            chunk.columns = [c.strip().upper() for c in chunk.columns]
            need = {"REF_AREA", "TIME_PERIOD", "ENERGY_PRODUCT", "FLOW_BREAKDOWN", "UNIT_MEASURE", "OBS_VALUE"}
            if not need <= set(chunk.columns):
                raise RuntimeError(f"JODI oil {kind}: columns {list(chunk.columns)} lack {need - set(chunk.columns)}")
            c = chunk[chunk["REF_AREA"].isin(isos) & chunk["OBS_VALUE"].notna() & (chunk["OBS_VALUE"].str.strip() != "")].copy()
            c["File"] = kind
            parts.append(c)
    long = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    long["OBS_VALUE"] = pd.to_numeric(long["OBS_VALUE"], errors="coerce")
    long["date"] = pd.to_datetime(long["TIME_PERIOD"], format="%Y-%m", errors="coerce")
    long = long.dropna(subset=["date"])
    return long, rels


def oil_wide(long):
    iso2name = {iso: n for n, _, iso in COUNTRIES}
    out = {}
    long = long.copy()
    zero_prod = (long["FLOW_BREAKDOWN"] == "INDPROD") & long["ENERGY_PRODUCT"].isin(["CRUDEOIL", "TOTCRUDE"]) & (long["OBS_VALUE"] == 0)
    long.loc[zero_prod, "OBS_VALUE"] = float("nan")   # zero crude production = not reported
    for prod, flow, unit, lab in OIL_KEY:
        sel = long[(long["ENERGY_PRODUCT"] == prod) & (long["FLOW_BREAKDOWN"] == flow) & (long["UNIT_MEASURE"] == unit)]
        for iso, g in sel.groupby("REF_AREA"):
            out[f"{iso2name[iso]} | {lab} ({unit})"] = g.groupby("date")["OBS_VALUE"].last()
    w = pd.DataFrame(out).sort_index()
    w = w[w.index >= FIRST_MONTH]
    w.index.name = "date"
    order = [f"{n} | {lab} ({u})" for n, _, _ in COUNTRIES for _, _, u, lab in OIL_KEY]
    w = w[[c for c in order if c in w.columns]]
    tot = {}
    for _, _, u, lab in OIL_KEY:
        cs = [c for c in w.columns if c.endswith(f"| {lab} ({u})")]
        if cs:
            tot[f"Gulf total | {lab} ({u})"] = w[cs].sum(axis=1, min_count=len(cs))
    return pd.concat([w, pd.DataFrame(tot)], axis=1)


OIL_STORE_KEY = ["REF_AREA", "TIME_PERIOD", "ENERGY_PRODUCT", "FLOW_BREAKDOWN", "UNIT_MEASURE"]


def merge_oil_store(stored, new):
    """Append new JODI oil rows to the stored csv rows, never dropping a stored row.

    New keys are appended (first_seen = today); a key already stored takes the new value only when its month is
    inside the revision window (last REVISION_MONTHS months of the new file), otherwise the stored value stays;
    last_updated records when a value last changed. Rows JODI no longer publishes are kept as stored."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    new = new.fillna("").astype(str).copy()
    new = new.drop_duplicates(OIL_STORE_KEY, keep="last")
    if stored is None or not len(stored):
        new["first_seen"] = today
        new["last_updated"] = today
        return new
    stored = stored.fillna("").astype(str).copy()
    for c in ("first_seen", "last_updated"):
        if c not in stored:
            stored[c] = "before " + today
    stored = stored.drop_duplicates(OIL_STORE_KEY, keep="last").set_index(OIL_STORE_KEY)
    new = new.set_index(OIL_STORE_KEY)
    periods = pd.to_datetime(new.index.get_level_values("TIME_PERIOD"), format="%Y-%m", errors="coerce")
    cutoff = periods.max() - pd.DateOffset(months=EG.REVISION_MONTHS - 1)
    in_window = pd.Series(periods >= cutoff, index=new.index)
    common = new.index.intersection(stored.index)
    upd = [k for k in common if in_window[k] and new.at[k, "OBS_VALUE"] != stored.at[k, "OBS_VALUE"]]
    for c in new.columns:
        if c not in stored:
            stored[c] = ""
    if upd:
        stored.loc[upd, new.columns] = new.loc[upd, new.columns].values
        stored.loc[upd, "last_updated"] = today
    add = new.loc[new.index.difference(stored.index)].copy()
    add["first_seen"] = today
    add["last_updated"] = today
    log(f"JODI oil store: {len(stored)} stored, {len(add)} appended, {len(upd)} revised in window")
    out = pd.concat([stored, add]).reset_index()
    return out.sort_values(OIL_STORE_KEY).reset_index(drop=True)


# ------------------------------------------------------------------ io

def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def read_sheet(path, sheet, index="date"):
    try:
        d = pd.read_excel(path, sheet_name=sheet)
    except (FileNotFoundError, ValueError):
        return None
    if index and index in d:
        d[index] = pd.to_datetime(d[index], errors="coerce")
        d = d.dropna(subset=[index]).set_index(index).sort_index()
    return d


def coverage(gas_raw, oil_w):
    rows = []
    for name, _, _ in COUNTRIES:
        for stem, lab in GAS_KEEP:
            c = gcol(name, stem)
            s = gas_raw[c].dropna() if gas_raw is not None and c in gas_raw else pd.Series(dtype=float)
            rows.append({"Country": name, "Dataset": "gas", "Series": lab, "First": s.index.min() if len(s) else None,
                         "Last": s.index.max() if len(s) else None, "Months": len(s),
                         "Months zero": int((s == 0).sum())})
        if oil_w is not None:
            for _, _, u, lab in OIL_KEY:
                c = f"{name} | {lab} ({u})"
                s = oil_w[c].dropna() if c in oil_w else pd.Series(dtype=float)
                rows.append({"Country": name, "Dataset": "oil", "Series": lab, "First": s.index.min() if len(s) else None,
                             "Last": s.index.max() if len(s) else None, "Months": len(s), "Months zero": int((s == 0).sum())})
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--full", action="store_true", help="re-fetch every gas month and re-read the oil files")
    ap.add_argument("--skip-gas", action="store_true")
    ap.add_argument("--skip-oil", action="store_true")
    a = ap.parse_args()

    gas_stored = read_sheet(a.out, S_GAS_RAW)
    oil_stored = pd.read_csv(OIL_STORE, dtype=str) if os.path.exists(OIL_STORE) else None
    rel_old = read_sheet(a.out, S_REL, index=None)
    rel_prev = {r["Source"]: f"{r.get('Last-Modified', '')}|{r.get('Length', '')}" for _, r in rel_old.iterrows()} \
        if rel_old is not None else {}
    rels, notes_run = [], []

    gas_raw = gas_stored
    if not a.skip_gas:
        try:
            new, how, notes = fetch_gas(gas_stored, a.full)
            gas_raw = merge(gas_stored, new)
            rels.append({"Source": "gas viewer", "URL": f"{EG.JODI}/TableViewer/tableView.aspx?ReportId={EG.JODI_REPORT}",
                         "Last-Modified": "", "Length": "", "Checked": now(), "Note": how})
            notes_run += notes
        except Exception as e:  # noqa: BLE001
            log(f"JODI gas failed: {type(e).__name__}: {e}; stored gas kept")
            notes_run.append(f"gas fetch failed this run: {type(e).__name__}")

    oil_long = oil_stored
    if not a.skip_oil:
        try:
            got, r = fetch_oil(rel_prev, force=a.full or oil_stored is None)
            rels += r
            if got is not None and len(got):
                oil_long = merge_oil_store(oil_stored, got.drop(columns=["date"]))
                os.makedirs(os.path.dirname(OIL_STORE), exist_ok=True)
                tmp = OIL_STORE + ".tmp"
                oil_long.to_csv(tmp, index=False, compression="gzip")
                os.replace(tmp, OIL_STORE)
        except Exception as e:  # noqa: BLE001
            log(f"JODI oil failed: {type(e).__name__}: {e}; stored oil kept")
            notes_run.append(f"oil fetch failed this run: {type(e).__name__}")
    if oil_long is not None and len(oil_long):
        ol = oil_long.copy()
        ol["OBS_VALUE"] = pd.to_numeric(ol["OBS_VALUE"], errors="coerce")
        ol["date"] = pd.to_datetime(ol["TIME_PERIOD"].astype(str), format="%Y-%m", errors="coerce")
        oil_w = oil_wide(ol.dropna(subset=["date"]))
    else:
        oil_w = None
    if gas_raw is None and oil_w is None:
        sys.exit("nothing fetched and nothing stored")

    sheets = {}
    if gas_raw is not None:
        gas_raw.index.name = "date"
        wide, tot = gas_tables(gas_raw)
        sheets[S_GAS] = wide.reset_index()
        sheets[S_GAS_TOT] = tot.reset_index()
    if oil_w is not None:
        sheets[S_OIL] = oil_w.reset_index()
    sheets[S_COV] = coverage(gas_raw, oil_w)
    if gas_raw is not None:
        sheets[S_GAS_RAW] = gas_raw.reset_index()
    keep_old = [] if rel_old is None else [r for r in rel_old.to_dict("records") if r["Source"] not in {x["Source"] for x in rels}]
    sheets[S_REL] = pd.DataFrame(keep_old + rels)

    lines = ["GULF GAS AND OIL, MONTHLY - JODI (FALLBACK)", "",
             "Countries: " + ", ".join(n for n, _, _ in COUNTRIES) + ".",
             "Every value is the country's own monthly submission to JODI (Joint Organisations Data Initiative), as "
             "reported: not an official publication of the country, hence 'JODI (fallback)' on every sheet and chart.",
             "No Gulf state publishes a monthly gas or oil balance table reachable from GitHub Actions (owner, Dec 2026).",
             "Gaps are gaps: nothing is estimated, filled or carried forward. A '-' in JODI is blank here.",
             "JODI writes 0 where a country did not report production (UAE gas 2015-17 all 0, Qatar 27 months): a ZERO gas "
             "or crude PRODUCTION value is shown blank (a producing country cannot produce nothing). Other zeros are kept "
             "as reported ('Coverage' counts them).",
             "REPORTING STOPS: UAE and Qatar crude after Dec 2018, Iran after Jul 2018 (gas too), Oman after Feb 2016 "
             "(gas May 2015), Iraq crude after Mar 2024, UAE gas after Jan 2017; Saudi Arabia is not in JODI gas. So the "
             "Gulf totals (all reporting countries only) end early and are not charted.", "",
             "UNITS", "Gas: JODI reports Million Standard Cubic Metres (MSCM); Bcf/d = MSCM x 0.0353147 / days in the "
             "month (DERIVED). Closing stocks stay in MSCM.",
             "Oil: thousand barrels a day (KBD) for flows, thousand barrels (KBBL) for stocks, as JODI reports them.", "",
             "SHEETS",
             f"{S_GAS}: production, LNG and pipeline imports/exports, stock change, consumption (gross inland deliveries "
             "observed) and the part used for electricity and heat, per country, Bcf/d.",
             f"{S_GAS_TOT}: Gulf sum, ONLY for months where every country that ever reports the item has a value; "
             "'countries missing' names the gaps.",
             f"{S_OIL}: crude production and exports, refinery intake, crude DIRECT USE (crude burned unrefined, mostly in "
             "power plants), crude stocks, product demand (total, fuel oil, gas/diesel), refinery output, product "
             "exports; per country and Gulf sum (all countries present only).",
             "Raw oil rows (every product, flow, unit): output/Data and Chart Outputs/jodi_store/gulf_jodi_oil_raw.csv.gz.",
             f"{S_COV}: first/last month and count per country and series. {S_REL}: source file dates (oil files are "
             "whole-file downloads, re-read only when Last-Modified/length change).", "",
             "SOURCES",
             f"JODI Gas World database, Beyond 20/20 viewer {EG.JODI}/TableViewer/tableView.aspx?ReportId={EG.JODI_REPORT}.",
             f"JODI Oil World database, {OIL_BASE}{OIL_FILES['primary']} and {OIL_FILES['secondary']}.",
             "Script: middle_east/GULF_JODI.py (reuses middle_east/EGYPT_GAS.py's JODI viewer code).", "",
             "THIS RUN", f"Run {now()}."] + notes_run
    xlsx_notes.write_workbook(a.out, sheets, lines, ["GULF GAS AND OIL, MONTHLY - JODI (FALLBACK)", "UNITS", "SHEETS",
                                                    "SOURCES", "THIS RUN"])
    log(f"wrote {a.out}")


if __name__ == "__main__":
    main()
