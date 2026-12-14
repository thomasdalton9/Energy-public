"""
World oil SUPPLY and EXPORTS by country, MONTHLY from 2009, from JODI Oil -> output/Data and Chart Outputs/jodi_oil_supply_exports_monthly.xlsx

WHAT: every country in the JODI Oil World database (118 reporting areas), in thousand barrels a day (KBD; stocks in
thousand barrels, KBBL) AS REPORTED by each country to JODI (Joint Organisations Data Initiative): crude production, crude +
NGL + other production, crude exports and imports, refinery intake and output, product exports (total, gasoline, gas/diesel,
jet/kerosene, fuel oil, naphtha, LPG), product imports and demand, crude direct use, crude and product closing stocks.
Derived (DERIVED): net crude exports, net product exports, total net oil exports = exports less imports, only in months where
BOTH are reported (nothing filled).

SOURCE  https://www.jodidata.org/_resources/files/downloads/oil-data/world_primary_csv.zip and world_secondary_csv.zip
        (REF_AREA, TIME_PERIOD, ENERGY_PRODUCT, FLOW_BREAKDOWN, UNIT_MEASURE, OBS_VALUE, ASSESSMENT_CODE), the same files
        middle_east/GULF_JODI.py reads. Whole files, downloaded only when Last-Modified/length change ('Releases').

RAW STORE (owner's rule): output/Data and Chart Outputs/jodi_store/jodi_oil_world_raw.csv.gz holds the numeric KBD/KBBL rows of the series above.
        It is only APPENDED to (global_oil/jodi_store.py): a row is added when its key (REF_AREA, TIME_PERIOD, ENERGY_PRODUCT,
        FLOW_BREAKDOWN, UNIT_MEASURE) is new, or updated when its value changed within the last 12 months of the file; a stored row
        is NEVER deleted because the new file lacks it or shows it blank ('-', 'x'); first_seen / last_updated per row; atomic write.

GAP RULES (nothing is ever filled, estimated or carried forward)
  * JODI writes 0 where a country did not report. A ZERO crude production (and crude + NGL + other production) is shown BLANK.
  * For a country that has ever reported crude production above zero, its crude exports, crude imports and crude direct use are
    also blank in months its crude production is blank or zero (it was not reporting; a producing exporter cannot export 0).
    Other zeros are kept as reported and counted on 'Coverage' (months reported as 0).
  * REPORTING STOPPED: a country whose last non-zero value of a key series is more than 6 months older than JODI's latest month is
    listed on 'Reporting stopped' (known: UAE and Qatar crude after Dec 2018, Iran Jul 2018, Oman Feb 2016, Iraq Mar 2024, Russia
    Mar 2023, Angola Nov 2023 ...; the sheet is computed from the file, not typed).
  * FALLBACKS (separate sheets, labelled FALLBACK, never mixed into the JODI series): see 'Fallbacks' notes on Units.

Usage: python3 global_oil/JODI_OIL_SUPPLY_EXPORTS.py [--out <xlsx>] [--full] [--skip-fallback]
Schedule: 1st and 15th (.github/workflows/jodi_oil_supply_exports.yml). Charts: add_charts.py REGISTRY.
"""
import argparse
import os
import re
import sys
from datetime import datetime, timezone

import pandas as pd
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
sys.path.insert(0, REPO_ROOT)
sys.path.insert(0, HERE)
import jodi_store as JS  # noqa: E402
import oil_fallbacks as FB  # noqa: E402
import xlsx_notes  # noqa: E402

DEFAULT_OUT = os.path.join(REPO_ROOT, "output", "Data and Chart Outputs", "jodi_oil_supply_exports_monthly.xlsx")
STORE = os.path.join(REPO_ROOT, "output", "Data and Chart Outputs", "jodi_store", "jodi_oil_world_raw.csv.gz")
OIL_BASE = "https://www.jodidata.org/_resources/files/downloads/oil-data/"
OIL_FILES = {"primary": "world_primary_csv.zip", "secondary": "world_secondary_csv.zip"}
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
FIRST_MONTH = pd.Timestamp("2009-01-01")
STOP_MONTHS = 6          # last non-zero value more than this many months before JODI's latest month = reporting stopped

# key -> (sheet name, product, flow, unit, label)
SERIES = {
    "crude_prod": ("JODI crude production", "CRUDEOIL", "INDPROD", "KBD", "Crude production"),
    "tot_prod": ("JODI crude+NGL+other prod", "TOTCRUDE", "INDPROD", "KBD", "Crude + NGL + other production"),
    "crude_exp": ("JODI crude exports", "CRUDEOIL", "TOTEXPSB", "KBD", "Crude exports"),
    "crude_imp": ("JODI crude imports", "CRUDEOIL", "TOTIMPSB", "KBD", "Crude imports"),
    "ref_in": ("JODI refinery intake", "CRUDEOIL", "REFINOBS", "KBD", "Refinery intake (crude)"),
    "ref_out": ("JODI refinery output", "TOTPRODS", "REFGROUT", "KBD", "Refinery output (products)"),
    "prod_exp": ("JODI product exports", "TOTPRODS", "TOTEXPSB", "KBD", "Product exports, total"),
    "exp_gasoline": ("JODI exp gasoline", "GASOLINE", "TOTEXPSB", "KBD", "Product exports: gasoline"),
    "exp_gasdies": ("JODI exp gas-diesel oil", "GASDIES", "TOTEXPSB", "KBD", "Product exports: gas/diesel oil"),
    "exp_jet": ("JODI exp jet-kerosene", "JETKERO", "TOTEXPSB", "KBD", "Product exports: jet/kerosene"),
    "exp_resfuel": ("JODI exp fuel oil", "RESFUEL", "TOTEXPSB", "KBD", "Product exports: residual fuel oil"),
    "exp_naphtha": ("JODI exp naphtha", "NAPHTHA", "TOTEXPSB", "KBD", "Product exports: naphtha"),
    "exp_lpg": ("JODI exp LPG", "LPG", "TOTEXPSB", "KBD", "Product exports: LPG"),
    "prod_imp": ("JODI product imports", "TOTPRODS", "TOTIMPSB", "KBD", "Product imports, total"),
    "prod_dem": ("JODI product demand", "TOTPRODS", "TOTDEMO", "KBD", "Product demand, total"),
    "direct": ("JODI crude direct use", "CRUDEOIL", "DIRECUSE", "KBD", "Crude direct use"),
    "crude_stock": ("JODI crude stocks", "CRUDEOIL", "CLOSTLV", "KBBL", "Crude closing stocks"),
    "prod_stock": ("JODI product stocks", "TOTPRODS", "CLOSTLV", "KBBL", "Product closing stocks"),
}
DERIVED = {
    "net_crude": ("JODI net crude exports", "Net crude exports (DERIVED = crude exports - crude imports)"),
    "net_prod": ("JODI net product exports", "Net product exports (DERIVED = product exports - product imports)"),
    "net_oil": ("JODI net oil exports", "Total net oil exports (DERIVED = net crude + net product exports)"),
}
KEEP = {f"{p}|{f}|{u}" for _, p, f, u, _ in SERIES.values()}
KEY_COVERAGE = ["crude_prod", "tot_prod", "crude_exp", "crude_imp", "ref_in", "ref_out", "prod_exp", "prod_imp", "prod_dem"]
FLOW_BLANK_IF_NOT_REPORTING = ["crude_exp", "crude_imp", "direct"]

# ISO2 (JODI REF_AREA) -> (name, region)
_R = {"ME": "Middle East", "AF": "Africa", "EU": "Europe", "CIS": "Russia & Caspian", "AP": "Asia Pacific",
      "NA": "North America", "LA": "Latin America & Caribbean"}
_C = """AE|United Arab Emirates|ME;AL|Albania|EU;AM|Armenia|CIS;AO|Angola|AF;AR|Argentina|LA;AT|Austria|EU;AU|Australia|AP;AZ|Azerbaijan|CIS;
BB|Barbados|LA;BD|Bangladesh|AP;BE|Belgium|EU;BG|Bulgaria|EU;BH|Bahrain|ME;BM|Bermuda|LA;BN|Brunei|AP;BO|Bolivia|LA;BR|Brazil|LA;
BY|Belarus|CIS;BZ|Belize|LA;CA|Canada|NA;CH|Switzerland|EU;CL|Chile|LA;CN|China|AP;CO|Colombia|LA;CR|Costa Rica|LA;CU|Cuba|LA;
CY|Cyprus|EU;CZ|Czechia|EU;DE|Germany|EU;DK|Denmark|EU;DO|Dominican Republic|LA;DZ|Algeria|AF;EC|Ecuador|LA;EE|Estonia|EU;
EG|Egypt|AF;ES|Spain|EU;FI|Finland|EU;FR|France|EU;GA|Gabon|AF;GB|United Kingdom|EU;GD|Grenada|LA;GE|Georgia|CIS;GM|Gambia|AF;
GQ|Equatorial Guinea|AF;GR|Greece|EU;GT|Guatemala|LA;GY|Guyana|LA;HK|Hong Kong|AP;HN|Honduras|LA;HR|Croatia|EU;HT|Haiti|LA;
HU|Hungary|EU;ID|Indonesia|AP;IE|Ireland|EU;IN|India|AP;IQ|Iraq|ME;IR|Iran|ME;IS|Iceland|EU;IT|Italy|EU;JM|Jamaica|LA;
JP|Japan|AP;KR|South Korea|AP;KW|Kuwait|ME;KZ|Kazakhstan|CIS;LT|Lithuania|EU;LU|Luxembourg|EU;LV|Latvia|EU;LY|Libya|AF;
MA|Morocco|AF;MD|Moldova|CIS;MK|North Macedonia|EU;MM|Myanmar|AP;MT|Malta|EU;MU|Mauritius|AF;MX|Mexico|NA;MY|Malaysia|AP;
NE|Niger|AF;NG|Nigeria|AF;NI|Nicaragua|LA;NL|Netherlands|EU;NO|Norway|EU;NP|Nepal|AP;NZ|New Zealand|AP;OM|Oman|ME;PA|Panama|LA;
PE|Peru|LA;PG|Papua New Guinea|AP;PH|Philippines|AP;PL|Poland|EU;PT|Portugal|EU;PY|Paraguay|LA;QA|Qatar|ME;RO|Romania|EU;
RS|Serbia|EU;RU|Russia|CIS;SA|Saudi Arabia|ME;SD|Sudan|AF;SE|Sweden|EU;SG|Singapore|AP;SI|Slovenia|EU;SK|Slovakia|EU;
SR|Suriname|LA;SV|El Salvador|LA;SY|Syria|ME;SZ|Eswatini|AF;TH|Thailand|AP;TJ|Tajikistan|CIS;TN|Tunisia|AF;TR|Turkey|EU;
TT|Trinidad and Tobago|LA;TW|Taiwan|AP;UA|Ukraine|CIS;US|United States|NA;UY|Uruguay|LA;VE|Venezuela|LA;VN|Vietnam|AP;
YE|Yemen|ME;ZA|South Africa|AF"""
COUNTRIES = {}
for _row in re.split(r";\s*", _C.replace("\n", "")):
    _iso, _name, _reg = _row.split("|")
    COUNTRIES[_iso] = (_name, _R[_reg])
ISO3 = {  # for matching the EIA fallback (EIA country ids are ISO3)
    "AE": "ARE", "AL": "ALB", "AM": "ARM", "AO": "AGO", "AR": "ARG", "AT": "AUT", "AU": "AUS", "AZ": "AZE", "BB": "BRB", "BD": "BGD",
    "BE": "BEL", "BG": "BGR", "BH": "BHR", "BM": "BMU", "BN": "BRN", "BO": "BOL", "BR": "BRA", "BY": "BLR", "BZ": "BLZ", "CA": "CAN",
    "CH": "CHE", "CL": "CHL", "CN": "CHN", "CO": "COL", "CR": "CRI", "CU": "CUB", "CY": "CYP", "CZ": "CZE", "DE": "DEU", "DK": "DNK",
    "DO": "DOM", "DZ": "DZA", "EC": "ECU", "EE": "EST", "EG": "EGY", "ES": "ESP", "FI": "FIN", "FR": "FRA", "GA": "GAB", "GB": "GBR",
    "GD": "GRD", "GE": "GEO", "GM": "GMB", "GQ": "GNQ", "GR": "GRC", "GT": "GTM", "GY": "GUY", "HK": "HKG", "HN": "HND", "HR": "HRV",
    "HT": "HTI", "HU": "HUN", "ID": "IDN", "IE": "IRL", "IN": "IND", "IQ": "IRQ", "IR": "IRN", "IS": "ISL", "IT": "ITA", "JM": "JAM",
    "JP": "JPN", "KR": "KOR", "KW": "KWT", "KZ": "KAZ", "LT": "LTU", "LU": "LUX", "LV": "LVA", "LY": "LBY", "MA": "MAR", "MD": "MDA",
    "MK": "MKD", "MM": "MMR", "MT": "MLT", "MU": "MUS", "MX": "MEX", "MY": "MYS", "NE": "NER", "NG": "NGA", "NI": "NIC", "NL": "NLD",
    "NO": "NOR", "NP": "NPL", "NZ": "NZL", "OM": "OMN", "PA": "PAN", "PE": "PER", "PG": "PNG", "PH": "PHL", "PL": "POL", "PT": "PRT",
    "PY": "PRY", "QA": "QAT", "RO": "ROU", "RS": "SRB", "RU": "RUS", "SA": "SAU", "SD": "SDN", "SE": "SWE", "SG": "SGP", "SI": "SVN",
    "SK": "SVK", "SR": "SUR", "SV": "SLV", "SY": "SYR", "SZ": "SWZ", "TH": "THA", "TJ": "TJK", "TN": "TUN", "TR": "TUR", "TT": "TTO",
    "TW": "TWN", "UA": "UKR", "US": "USA", "UY": "URY", "VE": "VEN", "VN": "VNM", "YE": "YEM", "ZA": "ZAF"}
ISO3_TO_ISO2 = {v: k for k, v in ISO3.items()}

S_UNITS = "Units"
S_TOP = "Top exporters"
S_COV = "Coverage"
S_STOP = "Reporting stopped"
S_COVM = "Coverage by month"
S_REL = "Releases"
S_FB_EIA = "FALLBACK EIA crude prod"
S_FB_EIA_NGL = "FALLBACK EIA crude+NGL prod"
S_FB_GAP = "FALLBACK gap list"
S_FB_OPEC = "FALLBACK OPEC MOMR crude"
S_FB_OMAN = "FALLBACK Oman MEM (NCSI)"


def log(*a):
    print(*a, flush=True)


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def name(iso):
    return COUNTRIES.get(iso, (iso, "Other"))[0]


# ------------------------------------------------------------------ wide tables from the raw store

def build_wide(store):
    """-> {key: DataFrame(date x country name)} RAW (zeros as reported) from the stored numeric rows."""
    s = store.copy()
    s["v"] = pd.to_numeric(s["OBS_VALUE"], errors="coerce")
    s["date"] = pd.to_datetime(s["TIME_PERIOD"], format="%Y-%m", errors="coerce")
    s = s.dropna(subset=["v", "date"])
    s = s[s["date"] >= FIRST_MONTH]
    out = {}
    for key, (_, prod, flow, unit, _) in SERIES.items():
        g = s[(s["ENERGY_PRODUCT"] == prod) & (s["FLOW_BREAKDOWN"] == flow) & (s["UNIT_MEASURE"] == unit)]
        w = g.pivot_table(index="date", columns="REF_AREA", values="v", aggfunc="last").sort_index()
        out[key] = w
    return out


def apply_rules(raw):
    """RAW wide tables -> reported tables (zero crude production blank; non-reporting producers' crude flows blank)."""
    w = {k: v.copy() for k, v in raw.items()}
    for k in ("crude_prod", "tot_prod"):
        w[k] = w[k].where(w[k] != 0)
    prod = w["crude_prod"]
    producers = [c for c in prod.columns if prod[c].gt(0).any()]
    rep = prod.notna()
    for k in FLOW_BLANK_IF_NOT_REPORTING:
        d = w[k]
        for c in producers:
            if c in d:
                d[c] = d[c].where(rep[c].reindex(d.index, fill_value=False))
    # derived: exports less imports only where both reported
    def net(e, i):
        cols = [c for c in e.columns if c in i.columns]
        return (e[cols] - i[cols]).reindex(columns=e.columns).where(e.notna() & i.reindex(columns=e.columns).notna())
    w["net_crude"] = net(w["crude_exp"], w["crude_imp"])
    w["net_prod"] = net(w["prod_exp"], w["prod_imp"])
    both = w["net_crude"].notna() & w["net_prod"].reindex(columns=w["net_crude"].columns).notna()
    w["net_oil"] = (w["net_crude"] + w["net_prod"].reindex(columns=w["net_crude"].columns)).where(both)
    return w


def named(df):
    d = df.copy()
    d.columns = [name(c) for c in d.columns]
    d = d[sorted(d.columns)]
    d.index.name = "date"
    return d.dropna(how="all", axis=1).dropna(how="all", axis=0)


# ------------------------------------------------------------------ coverage, stopped, top exporters

def file_latest(raw):
    cp = raw["crude_prod"]
    n = cp.gt(0).sum(axis=1)
    return n[n >= min(30, 0.5 * n.max())].index.max()


def coverage_tables(raw, w):
    latest = file_latest(raw)
    rows, stopped = [], []
    for key in KEY_COVERAGE:
        label = SERIES[key][4] + f" ({SERIES[key][3]})"
        r = raw[key]
        for iso in r.columns:
            s = r[iso].dropna()
            if not len(s):
                continue
            nz = s[s != 0]
            last_nz = nz.index.max() if len(nz) else None
            lag = max(0, (latest.year - last_nz.year) * 12 + latest.month - last_nz.month) if last_nz is not None else None
            shown = w[key][iso].dropna() if iso in w[key] else pd.Series(dtype=float)
            status = "no non-zero value" if last_nz is None else ("STOPPED" if lag > STOP_MONTHS else
                                                                 ("lagging" if lag > 3 else "current"))
            row = {"Country": name(iso), "Region": COUNTRIES.get(iso, ("", "Other"))[1], "Series": label,
                   "First month reported (non-zero)": nz.index.min() if len(nz) else None,
                   "Last month reported (non-zero)": last_nz, "Months with a value": len(shown),
                   "Months reported as 0": int((s == 0).sum()), "Reporting lag, months (vs JODI latest)": lag, "Status": status}
            rows.append(row)
            if status == "STOPPED":
                stopped.append({"Country": name(iso), "Series": label, "Last non-zero month": last_nz,
                                "Months before JODI latest": lag, "JODI latest month": latest})
    cov = pd.DataFrame(rows).sort_values(["Country", "Series"])
    st = pd.DataFrame(stopped).sort_values(["Series", "Last non-zero month"], ascending=[True, False]) if stopped else pd.DataFrame()
    return cov, st, latest


def top_exporters(w):
    ce = w["crude_exp"]
    cnt = ce.notna().sum(axis=1)
    recent = cnt[cnt.index >= cnt.index.max() - pd.DateOffset(months=24)]
    end = recent[recent >= 0.8 * recent.max()].index.max()
    start = end - pd.DateOffset(months=11)
    out = {}
    for key, title in (("crude_exp", "crude exports"), ("net_oil", "total net oil exports")):
        d = w[key].loc[start:end]
        res = pd.DataFrame({"Average kb/d": d.mean(), "Months reported (of 12)": d.notna().sum()}).dropna()
        res = res[res["Months reported (of 12)"] > 0]
        res["_full"] = res["Months reported (of 12)"] >= 9     # ranked only with >= 9 of the 12 months; the rest listed unranked
        res = res.sort_values(["_full", "Average kb/d"], ascending=[False, False])
        res.insert(0, "Rank", [i + 1 if f else None for i, f in zip(range(len(res)), res["_full"])])
        res = res.drop(columns="_full")
        res.insert(1, "Country", [name(c) for c in res.index])
        res.insert(2, "Region", [COUNTRIES.get(c, ("", "Other"))[1] for c in res.index])
        out[title] = res.reset_index(drop=True)
    return out, start, end


def top_sheet(tops, start, end):
    a, b = tops["crude exports"], tops["total net oil exports"]
    a = a.add_prefix("Crude exports | ")
    b = b.add_prefix("Net oil exports | ")
    n = max(len(a), len(b))
    t = pd.concat([a.reindex(range(n)), pd.DataFrame({"": [""] * n}), b.reindex(range(n))], axis=1)
    t.insert(0, "Window", [f"{start:%b %Y} - {end:%b %Y}"] + [""] * (n - 1))
    return t


# ------------------------------------------------------------------ fallbacks

def fetch_eia(stored, product, full=False):
    """EIA API v2 international, monthly production (activity 1) for product 57 (crude incl. lease condensate) or 55 (crude, NGPL,
    other liquids), all countries (type 'c'), TBPD. Stored sheet is the history store: refetch from last stored month - 12."""
    key = os.environ.get("EIA_API_KEY")
    if not key:
        raise RuntimeError("EIA_API_KEY not set")
    start = FIRST_MONTH
    if not full and stored is not None and len(stored):
        start = max(FIRST_MONTH, stored.index.max() - pd.DateOffset(months=12))
    rows, off = [], 0
    while True:
        r = requests.get("https://api.eia.gov/v2/international/data/", timeout=120, headers=UA, params={
            "api_key": key, "frequency": "monthly", "data[0]": "value", "facets[productId][]": product, "facets[activityId][]": 1,
            "facets[unit][]": "TBPD", "start": f"{start:%Y-%m}", "sort[0][column]": "period", "sort[0][direction]": "asc",
            "offset": off, "length": 5000})
        r.raise_for_status()
        resp = r.json()["response"]
        data = resp["data"]
        rows += data
        off += len(data)
        if not data or off >= int(resp["total"]):
            break
    df = pd.DataFrame(rows)
    df = df[df["countryRegionTypeId"] == "c"]
    df["v"] = pd.to_numeric(df["value"], errors="coerce")
    df["date"] = pd.to_datetime(df["period"], format="%Y-%m")
    wide = df.pivot_table(index="date", columns="countryRegionId", values="v", aggfunc="last")
    names = df.drop_duplicates("countryRegionId").set_index("countryRegionId")["countryRegionName"]
    wide.columns = [f"{names[c]} [{c}]" for c in wide.columns]
    return wide, f"EIA API v2 international product {product}, from {start:%Y-%m}, {len(df)} rows"


def merge_wide(stored, new):
    if stored is None or not len(stored):
        return new.sort_index()
    out = stored.reindex(index=stored.index.union(new.index), columns=stored.columns.union(new.columns, sort=False))
    for c in new.columns:
        nv = new[c].dropna()
        out.loc[nv.index, c] = nv
    return out.sort_index()


def gap_list(w, raw, eia, latest):
    """Countries where JODI crude production stopped or is absent, with the EIA fallback's last month and last value."""
    cp = w["crude_prod"]
    rows = []
    iso_eia = {}
    if eia is not None:
        for c in eia.columns:
            m = re.search(r"\[(\w+)\]$", c)
            if m:
                iso_eia[m.group(1)] = c
    for iso in sorted(set(cp.columns) | set(raw["crude_prod"].columns)):
        s = cp[iso].dropna() if iso in cp else pd.Series(dtype=float)
        if not len(s):
            continue
        lag = (latest.year - s.index.max().year) * 12 + latest.month - s.index.max().month
        if lag <= 3:
            continue
        e = eia[iso_eia[ISO3[iso]]].dropna() if eia is not None and ISO3.get(iso) in iso_eia else pd.Series(dtype=float)
        rows.append({"Country": name(iso), "JODI last crude production month": s.index.max(),
                     "JODI last value (kb/d)": round(float(s.iloc[-1]), 1), "Lag, months": lag,
                     "EIA fallback last month": e.index.max() if len(e) else None,
                     "EIA fallback last value (kb/d)": round(float(e.iloc[-1]), 1) if len(e) else None,
                     "Months EIA covers after JODI stop": int((e.index > s.index.max()).sum()) if len(e) else 0})
    return pd.DataFrame(rows).sort_values("Lag, months", ascending=False) if rows else pd.DataFrame()


# ------------------------------------------------------------------ io

def read_sheet(path, sheet, index="date"):
    try:
        d = pd.read_excel(path, sheet_name=sheet)
    except (FileNotFoundError, ValueError):
        return None
    d = d.drop(columns=[c for c in d.columns if str(c).startswith("Unnamed")])
    if index and index in d:
        d[index] = pd.to_datetime(d[index], errors="coerce")
        d = d.dropna(subset=[index]).set_index(index).sort_index()
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--full", action="store_true", help="re-read the JODI files and re-fetch every fallback month")
    ap.add_argument("--skip-fallback", action="store_true")
    a = ap.parse_args()
    notes_run = []

    store = JS.read_store(STORE)
    rel_old = read_sheet(a.out, S_REL, index=None)
    rel_prev = {r["Source"]: f"{r.get('Last-Modified', '')}|{r.get('Length', '')}" for _, r in rel_old.iterrows()} \
        if rel_old is not None and "Source" in rel_old else {}
    rels = []
    try:
        got, rels = JS.download_oil_files(OIL_BASE, OIL_FILES, rel_prev, UA, keep=KEEP, force=a.full or store is None, log=log, now=now)
        if got is not None and len(got):
            store, stats = JS.merge_store(store, got, datetime.now(timezone.utc))
            JS.write_store(store, STORE)
            log(f"store: {stats}, {len(store)} rows")
            notes_run.append(f"JODI store this run: {stats['added']} rows added, {stats['revised']} revised (12-month window), "
                             f"{stats['kept_absent']} stored rows absent from the new file kept.")
        else:
            notes_run.append("JODI files unchanged since the last run (no download).")
    except Exception as e:  # noqa: BLE001
        log(f"JODI oil failed: {type(e).__name__}: {e}; stored rows kept")
        notes_run.append(f"JODI download failed this run: {type(e).__name__}: {e}")
        rels = []
    if store is None or not len(store):
        sys.exit("no JODI rows stored and none fetched")

    raw = build_wide(store)
    w = apply_rules(raw)
    cov, stopped, latest = coverage_tables(raw, w)
    tops, t0, t1 = top_exporters(w)

    eia57 = eia55 = opec = oman = None
    if not a.skip_fallback:
        for sheet, prod in ((S_FB_EIA, 57), (S_FB_EIA_NGL, 55)):
            old = read_sheet(a.out, sheet)
            try:
                new, how = fetch_eia(old, prod, a.full)
                res = merge_wide(old, new)
                notes_run.append(f"{sheet}: {how}")
            except Exception as e:  # noqa: BLE001
                log(f"{sheet} failed: {type(e).__name__}: {e}; stored kept")
                res = old
                notes_run.append(f"{sheet}: fetch failed this run ({type(e).__name__}: {e}); stored kept")
            if prod == 57:
                eia57 = res
            else:
                eia55 = res
        for sheet, fn in ((S_FB_OPEC, "momr"), (S_FB_OMAN, "oman")):
            old = read_sheet(a.out, sheet)
            try:
                if fn == "momr":
                    nd, r2, nt = FB.fetch_momr(old, rel_prev, UA, log=log, now=now)
                    res = FB.merge_wide(old, nd)
                else:
                    nd, r2, nt = FB.fetch_oman(old, rel_prev, UA, log=log, now=now)
                    if len(nd):
                        nd = pd.DataFrame({"Oman crude oil production (kb/d, MEM via NCSI)": nd["prod_kbbl"] / nd.index.days_in_month,
                                           "Oman oil exports, 'Total Exports' (kb/d, MEM via NCSI)": nd["exports_kbbl"] / nd.index.days_in_month,
                                           "Oman oil production (thousand bbl a month)": nd["prod_kbbl"],
                                           "Oman oil exports (thousand bbl a month)": nd["exports_kbbl"]})
                    res = FB.merge_wide(old, nd)
                rels += r2
                notes_run += [f"{sheet}: {x}" for x in nt[:20]]
                notes_run.append(f"{sheet}: {0 if res is None else len(res)} months stored, {len(r2)} source documents seen")
            except Exception as e:  # noqa: BLE001
                log(f"{sheet} failed: {type(e).__name__}: {e}; stored kept")
                res = old
                notes_run.append(f"{sheet}: failed this run ({type(e).__name__}: {e}); stored kept")
            if fn == "momr":
                opec = res
            else:
                oman = res
    else:
        eia57, eia55 = read_sheet(a.out, S_FB_EIA), read_sheet(a.out, S_FB_EIA_NGL)
        opec, oman = read_sheet(a.out, S_FB_OPEC), read_sheet(a.out, S_FB_OMAN)

    sheets = {}
    sheets[S_TOP] = top_sheet(tops, t0, t1)
    sheets[S_COV] = cov
    sheets[S_STOP] = stopped
    n_rep = pd.DataFrame({"Crude production": w["crude_prod"].notna().sum(axis=1), "Crude exports": w["crude_exp"].notna().sum(axis=1),
                          "Refinery intake": w["ref_in"].notna().sum(axis=1), "Product demand": w["prod_dem"].notna().sum(axis=1)})
    n_rep = n_rep[n_rep.index >= FIRST_MONTH]
    n_rep.index.name = "date"
    sheets[S_COVM] = n_rep.reset_index()
    for key, (sn, *_rest) in SERIES.items():
        sheets[sn] = named(w[key]).reset_index()
    for key, (sn, _lab) in DERIVED.items():
        sheets[sn] = named(w[key]).reset_index()
    for sn, d in ((S_FB_EIA, eia57), (S_FB_EIA_NGL, eia55), (S_FB_OPEC, opec), (S_FB_OMAN, oman)):
        if d is not None and len(d):
            d = d.copy()
            d.index.name = "date"
            sheets[sn] = d.reset_index()
    if eia57 is not None and len(eia57):
        sheets[S_FB_GAP] = gap_list(w, raw, eia57, latest)
    keep_old = [] if rel_old is None else [r for r in rel_old.to_dict("records") if r.get("Source") not in {x["Source"] for x in rels}]
    sheets[S_REL] = pd.DataFrame(keep_old + rels)

    lines = ["WORLD OIL SUPPLY AND EXPORTS BY COUNTRY, MONTHLY - JODI OIL", "",
             f"{len(w['crude_prod'].columns)} reporting areas of the JODI Oil World database, monthly from Jan 2009; JODI's latest month "
             f"(crude production) is {latest:%b %Y}.",
             "Every JODI value is the country's own monthly submission to JODI (Joint Organisations Data Initiative), as reported "
             "(not an official publication of the country). Flows in thousand barrels a day (KBD); stocks in thousand barrels (KBBL).",
             "Nothing is filled, estimated or carried forward.", "",
             "GAP RULES",
             "JODI writes 0 where a country did not report. ZERO crude production (and crude + NGL + other production) is shown BLANK.",
             "For a country that has ever reported crude production above zero, crude exports, crude imports and crude direct use are "
             "also blank in months its crude production is blank (not reporting). All other zeros are kept as reported; "
             "'Coverage' counts months reported as 0.",
             "'-' and 'x' in JODI are no data and are not stored.",
             "Reporting STOPPED = last non-zero value more than 6 months before JODI's latest month (sheet 'Reporting stopped', "
             "computed from the file).", "",
             "DERIVED SERIES (DERIVED)",
             "Net crude exports = crude exports - crude imports; net product exports = product exports - product imports; total net oil "
             "exports = net crude + net product exports. Only months where BOTH parts are reported (non-blank); a blank part gives a blank.",
             "Totals by region or world are NOT built: countries enter and leave reporting, so a sum would jump.", "",
             "SHEETS",
             f"{S_TOP}: last 12 complete reported months (the 12 months ending at the latest month in which at least 80% of the usual "
             f"crude-exporting reporters have a value: {t0:%b %Y} - {t1:%b %Y}), ranked by crude exports and by total net oil exports, "
             "average kb/d and months reported (ranked only with at least 9 of the 12 months; others follow unranked). A country that has stopped reporting is not in the window.",
             f"{S_COV}: per country and key series: first/last non-zero month, months with a value, months reported as 0, lag. "
             f"{S_STOP}: countries whose reporting stopped. {S_COVM}: number of countries with a value per month.",
             "'JODI ...' sheets: one per measure, date x country.", "",
             "FALLBACKS (separate sheets, never mixed into the JODI series)",
             f"{S_FB_EIA} / {S_FB_EIA_NGL}: US Energy Information Administration, International Energy Statistics (EIA API v2 "
             "/international, monthly production, thousand b/d: crude oil including lease condensate, and crude + NGPL + other liquids), "
             "all countries. These are EIA's own compilation/estimates from national and secondary sources - FALLBACK, not the country's "
             f"submission. {S_FB_GAP}: where JODI crude production stopped, the last month EIA covers. "
             f"{S_FB_OPEC}: OPEC Monthly Oil Market Report, table 'crude oil production based on secondary sources' (OPEC members and "
             "non-OPEC DoC countries, thousand b/d, last three months of each report from Jan 2021; a later report's value replaces an "
             "earlier one); a secondary-source average, FALLBACK. "
             f"{S_FB_OMAN}: Oman Ministry of Energy and Minerals via the National Centre for Statistics and Information, Monthly "
             "Statistical Bulletin, 'Oil & Gas Sector': oil production and TOTAL EXPORTS in thousand barrels a month (as published; "
             "kb/d = barrels / days in the month, DERIVED); history builds from the bulletins found (home page, Internet Archive).",
             "EIA's international database has NO monthly crude EXPORTS series (only production, consumption, imports), and no "
             "monthly crude-exports source was reachable for Iraq (SOMO, oil.gov.iq answer 403 from GitHub Actions), UAE, Qatar, Iran or "
             "Russia: only Oman has an exports fallback. See discovery_archive/results/jodi_oil/.", "",
             "RAW STORE", "output/Data and Chart Outputs/jodi_store/jodi_oil_world_raw.csv.gz: numeric KBD/KBBL rows of the series above, APPENDED to "
             "(never overwritten: new keys added, values changed within the last 12 months updated, stored rows never deleted), with "
             "first_seen / last_updated.", "",
             "SOURCES", f"JODI Oil World database, {OIL_BASE}{OIL_FILES['primary']} and {OIL_FILES['secondary']}.",
             "EIA API v2 international: https://api.eia.gov/v2/international (EIA_API_KEY).",
             "Script: global_oil/JODI_OIL_SUPPLY_EXPORTS.py (store helper global_oil/jodi_store.py).", "",
             "THIS RUN", f"Run {now()}."] + notes_run
    xlsx_notes.write_workbook(a.out, sheets, lines, ["WORLD OIL SUPPLY AND EXPORTS BY COUNTRY, MONTHLY - JODI OIL", "GAP RULES",
                                                    "DERIVED SERIES (DERIVED)", "SHEETS",
                                                    "FALLBACKS (separate sheets, never mixed into the JODI series)",
                                                    "RAW STORE", "SOURCES", "THIS RUN"])
    log(f"wrote {a.out}")
    for k, d in tops.items():
        log(f"TOP {k} {t0:%Y-%m}..{t1:%Y-%m}\n" + d.head(12).to_string(index=False))
    if len(stopped):
        log("STOPPED\n" + stopped.to_string(index=False))


if __name__ == "__main__":
    main()
