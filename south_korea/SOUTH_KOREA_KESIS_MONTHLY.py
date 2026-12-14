"""
Pull South Korea's natural gas balance, LNG imports by country, gas consumption by sector, city gas supply and use, fuel
burned for power and gas prices from the Korea Energy Economics Institute's Monthly Energy Statistics, and keep them as a
growing archive (output/Data and Chart Outputs/south_korea_kesis_monthly.xlsx).

Source: KEEI, Korea Energy Statistical Information System (KESIS), 'Monthly Energy Statistics' (에너지통계월보), the Excel
workbook attached to each monthly issue: https://kesis.keei.re.kr/board.es?mid=a10301010000&bid=0013 (the list page holds
the file list of every issue; a file is /boardDownload.es?bid=0013&list_no=<n>&seq=<k>). Issues to March 2025 are .xlsx
with the whole monthly history on each table; issues from April 2025 are .xlsb with annual rows and a 25-month monthly
window. Tables are found by their English title and columns by their English header (table numbers and column order
changed between issues):
  'Natural Gas Overview'    -> sheet 'Gas overview': production, imports, TPES, transformation, final consumption
                               (1,000 t) and Stock_kt = the month-end STOCK LEVEL printed by the .xlsx issues (to the last
                               one read) or Stock_change_kt = the 'stock changes' the .xlsb issues print instead (KEEI
                               replaced the level by the change in April 2025; the level is not rebuilt from the changes)
  'Natural Gas Imports'     -> 'Gas imports': total and by country (1,000 t), import value (million US$); source KITA
  'Natural Gas Consumption' -> 'Gas consumption': total, power and heat input (electricity-only, CHP and heat-only), gas
                               manufacturing, transformation own use, final sectors (1,000 t)
  'City Gas ...'            -> 'City gas': LNG and propane input, production, consumption by sector (TJ)
  'Fuel Consumption of Power Generation' -> 'Fuel for power': coal (1,000 t), oil (1,000 kl), LNG (1,000 t)
  'LNG Import Prices and City Gas Prices' -> 'Gas prices': LNG import value (million US$) and unit price (US$/t), city
                               gas prices by class (KRW/MJ)
Only monthly rows are stored (annual rows and the 'January to month' cumulative rows are skipped). Figures of the
current and previous year are preliminary ('p') and are revised by later issues: a newer issue's months replace stored
ones. '-' cells are blank. Nothing is converted, filled or estimated.

Sheet 'Issues': every workbook read (list_no, seq, file title, layout, first and last month taken, read date).

Incremental: the committed workbook is the history store. A run reads the list page; if the newest Excel issue is the
one on 'Issues' nothing is downloaded. Otherwise it is read and, if its 25-month window does not reach back to the
last stored month, older issues are read until it does. The first run reads the last verified full-history .xlsx issue
(BASES) first.

    python3 south_korea/SOUTH_KOREA_KESIS_MONTHLY.py --out "output/Data and Chart Outputs/south_korea_kesis_monthly.xlsx"
"""
import argparse
import io
import os
import re
import sys
import time
import warnings

import pandas as pd
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root, for xlsx_notes
import xlsx_notes  # noqa: E402

SITE = "https://kesis.keei.re.kr"
LIST_URL = SITE + "/board.es?mid=a10301010000&bid=0013"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "ko-KR,ko;q=0.9"}
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output", "Data and Chart Outputs",
                           "south_korea_kesis_monthly.xlsx")
# list_no of .xlsx issues tried in this order on the first run until one gives the whole monthly history with the stock
# level: the March 2025 issue (already a 25-month window, so not used) and the September 2024 issue (full history from
# Jan 1997 to Jun 2024; layout verified, discovery_archive/results/jktc/p4)
BASES = (640, 615)
BASE = max(BASES)
MAX_WALK = 6          # older issues read at most in one run to close a gap

# English title (lower case, start) -> (sheet, {normalised English header -> column}); a header not listed keeps its own
# cleaned name. Headers are '<group> <item>' when the table has two English header rows.
TABLES = {
    "natural gas overview": ("Gas overview", {
        "production": "Production_kt", "imports": "Imports_kt", "stock": "Stock_kt", "stock changes": "Stock_change_kt",
        "tpes": "TPES_kt", "transformation processes": "Transformation_kt", "tfc": "Final_consumption_kt"}),
    "natural gas imports": ("Gas imports", {
        "total": "Total_kt", "import value": "Import_value_USDm", "imports value": "Import_value_USDm"}),
    "natural gas consumption": ("Gas consumption", {
        "total": "Total_kt", "power and heat production input": "Power_and_heat_input_kt",
        "power generation": "Power_and_heat_input_kt",
        "electricity-only": "Electricity_only_kt", "chp & heat-only": "CHP_and_heat_only_kt",
        "gas manufacturing": "Gas_manufacturing_kt", "transformation own use": "Transformation_own_use_kt",
        "industry": "Industry_kt", "transport": "Transport_kt", "residential": "Residential_kt",
        "commercial & public": "Commercial_public_kt", "tfc": "Final_consumption_kt"}),
    "city gas": ("City gas", {
        "propane": "Propane_input_TJ", "lng": "LNG_input_TJ", "production": "Production_TJ",
        "power and heat production input": "Power_and_heat_input_TJ", "power generation": "Power_and_heat_input_TJ",
        "transformation own use": "Transformation_own_use_TJ", "tfc": "Final_consumption_TJ", "industry": "Industry_TJ",
        "transport": "Transport_TJ", "residential": "Residential_TJ", "commercial & public": "Commercial_public_TJ"}),
    "fuel consumption of power generation": ("Fuel for power", {
        "coal total": "Coal_total_kt", "coal anthracite": "Coal_anthracite_kt", "coal bituminous": "Coal_bituminous_kt",
        "oil total": "Oil_total_1000kl", "oil heavy oil": "Oil_heavy_1000kl", "oil diesel": "Oil_diesel_1000kl",
        "lng": "LNG_kt",
        # .xlsx issues: the Coal / Petroleum group headers are not separate English cells, so the two totals repeat
        "total": "Coal_total_kt", "anthracite": "Coal_anthracite_kt", "bituminous": "Coal_bituminous_kt",
        "total #2": "Oil_total_1000kl", "fuel oil": "Oil_heavy_1000kl", "diesel oil": "Oil_diesel_1000kl"}),
    "lng import prices and city gas prices": ("Gas prices", {
        "lng import value": "LNG_import_value_USDm", "lng unit price": "LNG_import_price_USD_per_t",
        "city gas residential": "City_gas_residential_KRW_per_MJ", "city gas general": "City_gas_general_KRW_per_MJ",
        "city gas industrial": "City_gas_industrial_KRW_per_MJ",
        "city gas business heating": "City_gas_business_heating_KRW_per_MJ",
        "import value": "LNG_import_value_USDm", "unit price": "LNG_import_price_USD_per_t",
        # .xlsx issues print city gas prices in KRW per Nm3 for older years and KRW per MJ later in one column: not taken
        "residential": None, "commercial": None, "industrial": None, "business": None}),
}
SUFFIX = {"Gas imports": "_kt", "Gas consumption": "_kt", "City gas": "_TJ"}
# group headers of the .xlsb issues that the .xlsx issues do not print: dropped so both layouts give the same columns
PREFIX = {"Gas imports": ("import volume ",), "City gas": ("supply ", "consumption ")}
SHEET_ORDER = [v[0] for v in TABLES.values()]


def get(url, tries=4):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=UA, timeout=(20, 180))
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last = e
            time.sleep(6 * (i + 1))
    raise last


def issues(html):
    """[(list_no, seq, title)] of the Excel attachments, newest issue first."""
    parts = re.split(r"if \((\d+) == listNo\)", html)
    out = {}
    for i in range(1, len(parts) - 1, 2):
        for title, no, seq in re.findall(r'title="([^"]+\.xls[xb])"[^`]*?boardDownload\.es\?bid=0013&(?:amp;)?list_no=(\d+)'
                                         r'&(?:amp;)?seq=(\d+)', parts[i + 1], re.S):
            out[int(no)] = (int(no), int(seq), title)
    return [out[k] for k in sorted(out, reverse=True)]


def sheets_of(content):
    """{sheet name: rows} for an .xlsx or .xlsb workbook (only sheets whose name looks like a gas, power or price table)."""
    want = re.compile(r"(^|\s)(4|6|7)\.\d")
    if content[:2] == b"PK" and b"xl/workbook.bin" in content:
        from pyxlsb import open_workbook
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".xlsb", delete=False) as f:
            f.write(content)
            tmp = f.name
        try:
            out = {}
            with open_workbook(tmp) as wb:
                for name in wb.sheets:
                    if want.search(name):
                        with wb.get_sheet(name) as sh:
                            out[name] = [[c.v for c in r] for r in sh.rows()]
            return out, "xlsb"
        finally:
            os.remove(tmp)
    import openpyxl
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    return {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets if want.search(ws.title)}, "xlsx"


def _ascii(v):
    return isinstance(v, str) and v.strip() != "" and all(ord(ch) < 128 for ch in v)


def _clean(v):
    return re.sub(r"\s+", " ", re.sub(r"(?<=[A-Za-z)])\d+$", "", str(v).replace("\n", " ").strip())).strip()


def _year(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 1980 <= v <= 2100 and float(v) == int(v):
        return int(v)
    if isinstance(v, str):
        m = re.fullmatch(r"\s*(\d{4})\s*p?\s*", v)
        if m and 1980 <= int(m.group(1)) <= 2100:
            return int(m.group(1))
    return None


def _monthnum(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) == int(v) and 1 <= v <= 12:
        return int(v)
    return None


def parse_table(rows):
    """(english title, DataFrame indexed by month) of one table sheet, or None."""
    title_i = title = None
    for i, r in enumerate(rows[:25]):
        if any(isinstance(c, str) and re.match(r"\s*\d+\.\d+\.?\s*\S", c) for c in r):
            eng = [c for c in r if _ascii(c) and not re.match(r"\s*\d", c)]
            if eng:
                title_i, title = i, _clean(eng[-1])
                break
    if title is None:
        return None
    first = ycol = None
    for i in range(title_i + 1, min(title_i + 15, len(rows))):
        for c in (0, 1):
            if c < len(rows[i]) and _year(rows[i][c]) is not None:
                first, ycol = i, c
                break
        if first is not None:
            break
    if first is None:
        return None
    # month column: the one right of the year (xlsx issues) or two right of it (xlsb issues, a 'p' flag sits between)
    counts = {c: sum(1 for r in rows[first:] if c < len(r) and _monthnum(r[c]) is not None) for c in (ycol + 1, ycol + 2)}
    mcol = max(counts, key=counts.get)
    if counts[mcol] < 12:
        return None
    hdr = rows[title_i + 1:first]
    width = max(len(r) for r in rows[title_i:first + 1])
    eng_rows = [r for r in hdr[:-1] if sum(1 for c in r[mcol + 1:] if _ascii(c) and "목차" not in str(c)) > 0]
    names = {}
    for c in range(mcol + 1, width):
        comp = []
        for k, r in enumerate(eng_rows):
            v = r[c] if c < len(r) else None
            if not _ascii(v) and k < len(eng_rows) - 1:      # group header: carried right until the next one in that row
                for b in range(c - 1, mcol, -1):
                    if b < len(r) and _ascii(r[b]):
                        below = eng_rows[-1][b] if b < len(eng_rows[-1]) else None
                        v = r[b] if _ascii(below) or b == c else None    # a group with no items spans one column only
                        break
            if _ascii(v):
                comp.append(_clean(v))
        if comp:
            n = " ".join(comp)
            k = sum(1 for v in names.values() if v == n or v.startswith(n + " #"))
            names[c] = n if k == 0 else f"{n} #{k + 1}"       # a repeated header (two 'Total' columns) keeps its order
    recs, year = {}, None
    for r in rows[first:]:
        y = _year(r[ycol]) if ycol < len(r) else None
        if y is not None:
            year = y
        m = _monthnum(r[mcol]) if mcol < len(r) else None
        if year is None or m is None:
            continue
        vals = {}
        for c, n in names.items():
            v = r[c] if c < len(r) else None
            vals[n] = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        recs[pd.Timestamp(year=year, month=m, day=1)] = vals
    if not recs:
        return None
    df = pd.DataFrame.from_dict(recs, orient="index").sort_index()
    return title, df


def parse_workbook(content):
    """({sheet: DataFrame}, layout) for the tables in TABLES."""
    tabs, layout = sheets_of(content)
    out = {}
    for rows in tabs.values():
        got = parse_table(rows)
        if got is None:
            continue
        title, df = got
        key = next((k for k in TABLES if title.lower().startswith(k)), None)
        if key is None:
            continue
        sheet, alias = TABLES[key]
        cols = {}
        for c in df.columns:
            low = c.lower()
            for pre in PREFIX.get(sheet, ()):
                if low.startswith(pre):
                    low, c2 = low[len(pre):], c[len(pre):]
                    break
            else:
                c2 = c
            if low in alias:
                if alias[low] is not None:
                    cols[c] = alias[low]
                continue
            cols[c] = re.sub(r"[^A-Za-z0-9]+", "_", c2).strip("_") + SUFFIX.get(sheet, "")
        df = df[list(cols)].rename(columns=cols)
        df = df.loc[:, ~df.columns.duplicated()].dropna(how="all").dropna(how="all", axis=1)
        if len(df):
            out[sheet] = df
    return out, layout


def load(path):
    store, iss = {}, pd.DataFrame(columns=["list_no", "seq", "title", "layout", "first_month", "last_month", "read"])
    if os.path.exists(path):
        x = pd.ExcelFile(path)
        for s in SHEET_ORDER:
            if s in x.sheet_names:
                d = x.parse(s)
                d["month"] = pd.to_datetime(d["month"])
                store[s] = d.set_index("month")
        if "Issues" in x.sheet_names:
            iss = x.parse("Issues")
            iss = iss[[c for c in iss.columns if not str(c).startswith("Unnamed")]]
    return store, iss


def merge(store, new, newer=True):
    """Months of `new` replace stored ones (newer issue) or only fill months and cells not stored (older issue)."""
    for s, df in new.items():
        if s not in store:
            store[s] = df
            continue
        old = store[s]
        cols = list(dict.fromkeys(list(old.columns) + list(df.columns)))
        old, df = old.reindex(columns=cols), df.reindex(columns=cols)
        if newer:
            # a column the newer issue no longer prints (e.g. the stock level) keeps its stored values
            both = df.combine_first(old.loc[old.index.isin(df.index)])
            store[s] = pd.concat([old[~old.index.isin(df.index)], both]).sort_index()
        else:
            store[s] = old.combine_first(df).sort_index()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--local", nargs="*", help="saved workbooks, oldest first, to parse instead of downloading (test)")
    a = ap.parse_args()
    store, iss = load(a.out)
    done = {int(r["list_no"]): r.to_dict() for _, r in iss.iterrows()}
    changed = False

    def take(content, no, seq, title, newer):
        nonlocal changed
        got, layout = parse_workbook(content)
        if "Gas overview" not in got:
            raise ValueError(f"no 'Natural Gas Overview' table found in {title!r}")
        merge(store, got, newer)
        idx = got["Gas overview"].index
        done[no] = {"list_no": no, "seq": seq, "title": title, "layout": layout, "first_month": idx.min().strftime("%Y-%m"),
                    "last_month": idx.max().strftime("%Y-%m"), "read": pd.Timestamp.now('UTC').strftime("%Y-%m-%d")}
        changed = True
        print(f"  read {title} (list_no {no}): {layout}, {idx.min():%Y-%m} to {idx.max():%Y-%m}, tables {list(got)}")
        return idx

    if a.local:
        for k, f in enumerate(a.local):
            take(open(f, "rb").read(), -(len(a.local) - k), 0, os.path.basename(f), True)
    else:
        lst = issues(get(LIST_URL).text)
        if not lst:
            print("no Excel attachments found on the KESIS list page")
            sys.exit(1)
        by_no = {x[0]: x for x in lst}
        url = SITE + "/boardDownload.es?bid=0013&list_no={}&seq={}"
        if not store:
            for b in BASES:
                if b not in by_no:
                    continue
                no, seq, title = by_no[b]
                try:
                    take(get(url.format(no, seq)).content, no, seq, title, True)
                except Exception as e:  # noqa: BLE001
                    print(f"  base issue {title} FAILED: {e}")
                time.sleep(2)
                if "Gas overview" in store and "Stock_kt" in store["Gas overview"] and \
                        store["Gas overview"].index.min().year < 2010:      # full history with the stock level
                    break
                done.pop(no, None)
                store.clear()
        newest = lst[0]
        if newest[0] not in done:
            last_stored = store["Gas overview"].index.max() if "Gas overview" in store else None
            try:
                idx = take(get(url.format(newest[0], newest[1])).content, *newest, True)
            except Exception as e:  # noqa: BLE001
                print(f"  newest issue FAILED: {e}")
                idx = None
            # close a gap between the stored history and the newest issue's window with older issues
            walked, k = 0, 1
            while idx is not None and last_stored is not None and walked < MAX_WALK and k < len(lst):
                if idx.min() <= last_stored + pd.DateOffset(months=1):
                    break
                # jump back about a year of issues at a time (each .xlsb issue holds 25 months)
                k = min(k + 11, len(lst) - 1)
                while k < len(lst) - 1 and (lst[k][0] in done or lst[k][0] <= BASE):
                    k += 1
                no, seq, title = lst[k]
                if no in done or no <= BASE:
                    break
                time.sleep(2)
                try:
                    older = take(get(url.format(no, seq)).content, no, seq, title, False)
                    idx = idx.union(older)
                except Exception as e:  # noqa: BLE001
                    print(f"  older issue {title} FAILED: {e}")
                walked += 1
    if "Gas overview" not in store:
        print("nothing parsed and no stored workbook")
        sys.exit(1)
    if not changed and os.path.exists(a.out):
        print("newest KESIS issue already stored; archive unchanged")
        return
    sheets = {}
    for s in SHEET_ORDER:
        if s in store:
            d = store[s].dropna(how="all")
            d.index.name = "month"
            sheets[s] = d
    sheets["Issues"] = pd.DataFrame(sorted(done.values(), key=lambda r: r["list_no"])).set_index("list_no")
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    xlsx_notes.write_workbook(a.out, sheets, NOTES, TITLES)
    g = sheets["Gas overview"]
    print(f"wrote {a.out}: {len(g)} months {g.index.min():%Y-%m} to {g.index.max():%Y-%m}")


NOTES = [
    "UNITS",
    "'Gas overview', 'Gas imports', 'Gas consumption': thousand tonnes of LNG-equivalent per month (_kt); "
    "Import_value_USDm million US$. Stock_kt = month-end stock LEVEL as printed by the .xlsx issues (to the last such issue "
    "read); Stock_change_kt = the monthly stock change printed by the .xlsb issues from April 2025 (sign as published: "
    "it adds to imports and production to give TPES, so positive = stock draw). The level is not rebuilt from the changes.",
    "'City gas': TJ per month. 'Fuel for power': coal and LNG thousand tonnes, oil thousand kilolitres per month. "
    "'Gas prices': LNG import value million US$, unit price US$ per tonne, city gas prices KRW per MJ.",
    "",
    "SOURCE",
    "Korea Energy Economics Institute (KEEI), Korea Energy Statistical Information System (KESIS), Monthly Energy "
    "Statistics (에너지통계월보), Excel workbook of each issue: https://kesis.keei.re.kr/board.es?mid=a10301010000&bid=0013 . "
    "Import figures in the bulletin are from the Korea International Trade Association (KITA).",
    "The current and previous year are preliminary and revised by later issues; a newer issue's months replace stored "
    "ones. KEEI changed the gas balance tables in 2024-25 (energy-balance basis); the stored series is each month as "
    "printed by the newest issue that holds it (sheet 'Issues'), so months before the newest issue's 25-month window are "
    "on the basis of the older issue they came from.",
    "",
    "UPDATES",
    "1st and 15th of each month; a workbook is downloaded only when a new issue is listed. Only monthly rows are stored; "
    "nothing is filled or estimated.",
]
TITLES = {"UNITS", "SOURCE", "UPDATES"}

if __name__ == "__main__":
    main()
