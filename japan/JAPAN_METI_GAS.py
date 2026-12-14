"""
Pull Japan's monthly city-gas statistics (gas business production and sales, LNG at the gas utilities) from METI/ANRE
and keep them as a growing archive (output/Data and Chart Outputs/japan_meti_gas_monthly.xlsx).

Source: Agency for Natural Resources and Energy (METI), 'Gas Business Production Dynamics Statistics' (ガス事業生産動態統計),
results page https://www.enecho.meti.go.jp/statistics/gas/ga001/results.html. Two kinds of workbook are read:
  - the fiscal-year 'summary and time-series' workbooks (総括表・時系列表, one per fiscal year from FY2021; each holds the
    months January of the fiscal year's first calendar year to March of the next), and
  - the two newest monthly workbooks of the current fiscal year (each holds the last 15 months, so they bridge from the
    last fiscal-year workbook to the latest month).
The value-of-sales (金額) quarterly workbooks and the errata (正誤表) files are not read; an erratum is already in the
next revision of the fiscal-year workbook. Gas utilities only (gas business licence holders): gas used by power
companies and industry that buy LNG directly is NOT in these figures.

Time-series sheets read (matched by header text, not by column position):
  '４生産・購入等' -> sheet 'Gas': production, purchases, own use, wholesale supply, sales by use (residential,
       commercial, industrial, other, total), customer counts and month-end gas stock. Unit as published 1,000 MJ, which is
       1 GJ: columns are named _GJ and hold the published number unchanged.
  '５原料'         -> sheet 'Feedstock': LNG in tonnes (receipts from overseas and domestic, own production, consumption for
       gasification / heating / other, liquid sales, month-end stock), natural gas in m3 and LPG in tonnes.
  '３購入量内訳'   -> sheet 'Production by gas': production and purchases by gas type (vaporised LNG, natural gas,
       petroleum gases, other), GJ.
Cells the source prints as '-' , 'x' or '***' (nil / confidential) are blank. Nothing is converted, filled or estimated.

Sheet 'Releases': every workbook read (url, kind, Last-Modified, length, months held, read date).

Incremental: the committed workbook is the history store. A source workbook is read once (a revision is posted under a
new file name); only the newest fiscal-year workbook and the two newest monthly ones are checked again and re-read
when their Last-Modified or length differs from the one on 'Releases'. A newer workbook's months replace stored ones
(order: fiscal-year workbooks oldest first, then the monthly workbooks oldest first). The site answers HTTP 202 (no
file) to quick request bursts, so requests are spaced 6 seconds apart and retried.

    python3 japan/JAPAN_METI_GAS.py --out "output/Data and Chart Outputs/japan_meti_gas_monthly.xlsx"
"""
import argparse
import io
import os
import re
import sys
import time
import warnings

import openpyxl
import pandas as pd
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root, for xlsx_notes
import xlsx_notes  # noqa: E402

PAGE = "https://www.enecho.meti.go.jp/statistics/gas/ga001/results.html"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output",
                           "Data and Chart Outputs", "japan_meti_gas_monthly.xlsx")

# header text (rows joined by '|', first token of each cell) -> output column
GAS = {
    "生産量|1,000MJ": "Production_GJ",
    "購入量|ガス事業者から|1,000MJ": "Purchases_from_gas_utilities_GJ",
    "購入量|ガス事業者以外から|1,000MJ": "Purchases_from_others_GJ",
    "購入量|合計|1,000MJ": "Purchases_total_GJ",
    "加熱用|1,000MJ": "Heating_use_GJ",
    "自家消費|1,000MJ": "Own_use_GJ",
    "卸供給|1,000MJ": "Wholesale_supply_GJ",
    "家庭用|販売量|1,000MJ": "Sales_residential_GJ",
    "家庭用|調定数|個": "Customers_residential",
    "商業用|販売量|1,000MJ": "Sales_commercial_GJ",
    "商業用|調定数|個": "Customers_commercial",
    "工業用|販売量|1,000MJ": "Sales_industrial_GJ",
    "工業用|調定数|個": "Customers_industrial",
    "その他用|販売量|1,000MJ": "Sales_other_GJ",
    "その他用|調定数|個": "Customers_other",
    "合計|販売量|1,000MJ": "Sales_total_GJ",
    "合計|取付数（個）|個": "Meters_installed",
    "合計|調定数|個": "Customers_total",
    "月末在庫|1,000MJ": "Gas_stock_month_end_GJ",
}
_FEED_ITEMS = {"受入|海外": "receipts_overseas", "受入|国内": "receipts_domestic", "自家生産量": "own_production",
               "消費量|ガス化用": "consumption_gasification", "消費量|加熱用": "consumption_heating",
               "消費量|その他用": "consumption_other", "消費量|合計": "consumption_total",
               "液売り量|ガス事業者向け": "liquid_sales_to_gas_utilities", "液売り量|その他": "liquid_sales_other",
               "液売り量|合計": "liquid_sales_total", "月末在庫": "stock_month_end"}
FEED = {}
for _jp, _en, _unit, _u in (("液化天然ガス", "LNG", "トン", "t"), ("天然ガス", "Natural_gas", "立方メートル", "m3"),
                            ("液化石油ガス", "LPG", "トン", "t")):
    for _k, _v in _FEED_ITEMS.items():
        FEED[f"{_jp}|{_k}|{_unit}"] = f"{_en}_{_v}_{_u}"
_GASES = {"気化後液化天然ガス": "Vaporised_LNG", "天然ガス": "Natural_gas", "石油系ガス|気化後液化石油ガス": "Vaporised_LPG",
          "石油系ガス|その他石油系ガス": "Other_petroleum_gas", "石油系ガス|合計": "Petroleum_gas_total", "その他ガス": "Other_gas"}
_PP = {"生産量": "production", "購入量|ガス事業者から": "purchases_from_gas_utilities",
       "購入量|ガス事業者以外から": "purchases_from_others", "購入量|合計": "purchases_total"}
BYGAS = {f"{g}|{k}|1,000MJ": f"{ge}_{v}_GJ" for g, ge in _GASES.items() for k, v in _PP.items()}
SHEETS = (("生産・購入", "Gas", GAS), ("原料", "Feedstock", FEED), ("購入量内訳", "Production by gas", BYGAS))


PAUSE = 6      # seconds between requests: the METI site answers HTTP 202 (no file) to quick request bursts


def get(url, method="GET", tries=4):
    last = None
    for i in range(tries):
        try:
            r = requests.request(method, url, headers=UA, timeout=(15, 120))
            if r.status_code == 202:
                raise requests.RequestException("HTTP 202")
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last = e
            if i < tries - 1:
                time.sleep(20 * (i + 1))
    raise last


def listing():
    """[(url, kind, label)] in reading order: fiscal-year workbooks oldest first, then monthly workbooks oldest first."""
    html = get(PAGE).content.decode("utf-8", "replace")
    fy, mon = [], []
    for href, text in re.findall(r'<a[^>]+href="([^"]+\.xlsx)"[^>]*>(.*?)</a>', html, re.S):
        name = href.rsplit("/", 1)[-1]
        label = re.sub(r"<[^>]+>|\s+", "", text)
        if "kingaku" in name or "seigo" in name:
            continue
        url = requests.compat.urljoin(PAGE, href)
        if re.fullmatch(r"\d{6}\.xlsx", name):
            mon.append((url, "monthly", label))
        elif "soukatsu" in name:
            fy.append((url, "fiscal year", label))
    fy.sort(key=lambda x: x[0])        # .../xls/<FY>/...
    mon.sort(key=lambda x: x[0])
    return fy + mon


def _tok(v):
    return re.split(r"\s", str(v).strip())[0] if v is not None else ""


def _month(code):
    """Time code YYYYffMMMM: a month when the flag is 00 and both month fields are equal."""
    try:
        c = int(code)
    except (TypeError, ValueError):
        return None
    y, flag, m1, m2 = c // 1000000, (c // 10000) % 100, (c % 10000) // 100, c % 100
    if flag == 0 and m1 == m2 and 1 <= m1 <= 12 and 2000 <= y <= 2100:
        return pd.Timestamp(year=y, month=m1, day=1)
    return None


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if v is None:
        return None
    s = str(v).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def parse(content):
    """{output sheet: DataFrame indexed by month} from one METI workbook."""
    out = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    for ws in wb.worksheets:
        hit = [(s, m) for key, s, m in SHEETS if key in ws.title]
        if not hit or "修正前" in ws.title:
            continue
        sheet, mapping = hit[0]
        rows = list(ws.iter_rows(values_only=True))
        hdr = next((i for i, r in enumerate(rows[:15]) if r and r[0] is not None and "時間軸" in str(r[0])), None)
        first = next((i for i, r in enumerate(rows) if r and isinstance(r[0], (int, float))), None)
        if hdr is None or first is None:
            continue
        width = max(len(r) for r in rows[hdr:first])
        cols = {}
        for c in range(1, width):
            key = "|".join(t for t in (_tok(rows[i][c]) if c < len(rows[i]) else "" for i in range(hdr, first)) if t)
            if key in mapping:
                cols[c] = mapping[key]
        if len(cols) < 0.8 * len(mapping):
            raise ValueError(f"sheet {ws.title!r}: only {len(cols)} of {len(mapping)} expected headers found")
        recs = {}
        for r in rows[first:]:
            m = _month(r[0]) if r else None
            if m is not None:
                recs[m] = {name: _num(r[c]) if c < len(r) else None for c, name in cols.items()}
        if recs:
            df = pd.DataFrame.from_dict(recs, orient="index").sort_index()
            out[sheet] = df[[v for v in mapping.values() if v in df.columns]]
    return out


def load(path):
    store, rel = {}, pd.DataFrame(columns=["url", "kind", "label", "last_modified", "length", "first_month", "last_month", "read"])
    if os.path.exists(path):
        x = pd.ExcelFile(path)
        for _, s, _m in SHEETS:
            if s in x.sheet_names:
                d = x.parse(s)
                d["month"] = pd.to_datetime(d["month"])
                store[s] = d.set_index("month")
        if "Releases" in x.sheet_names:
            rel = x.parse("Releases")
            rel = rel[[c for c in rel.columns if not str(c).startswith("Unnamed")]]
    return store, rel


def merge(store, new):
    for s, df in new.items():
        if s in store:
            old = store[s]
            cols = list(dict.fromkeys(list(old.columns) + list(df.columns)))
            old = old.reindex(columns=cols)
            df = df.reindex(columns=cols)
            store[s] = pd.concat([old[~old.index.isin(df.index)], df]).sort_index()
        else:
            store[s] = df


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--local", nargs="*", help="parse these saved workbooks instead of downloading (test)")
    a = ap.parse_args()
    store, rel = load(a.out)
    seen = {r["url"]: r.to_dict() for _, r in rel.iterrows()} if "url" in rel else {}
    changed = False
    if a.local:
        for f in a.local:
            merge(store, parse(open(f, "rb").read()))
        changed = True
    else:
        files = listing()
        # each monthly workbook holds 15 months, so the two newest bridge from the last fiscal-year workbook (which ends in
        # March) to the latest month; the older monthly ones add nothing and each request risks the site's HTTP 202
        files = [x for x in files if x[1] == "fiscal year"] + [x for x in files if x[1] == "monthly"][-2:]
        # a workbook already on 'Releases' is not requested again (a revision gets a new file name), except the newest
        # fiscal-year workbook and the two newest monthly ones, whose Last-Modified / length are checked
        recheck = {u for u, k, _ in [x for x in files if x[1] == "fiscal year"][-1:] + [x for x in files if x[1] == "monthly"][-2:]}
        for url, kind, label in files:
            old = seen.get(url)
            if old is not None and url not in recheck:
                continue
            lm = ln = ""
            try:
                time.sleep(PAUSE)
                if old is not None:
                    h = get(url, "HEAD").headers
                    lm, ln = h.get("Last-Modified", ""), str(h.get("Content-Length", ""))
                    if str(old.get("last_modified", "")) == lm and str(old.get("length", "")) == ln and lm:
                        continue
                    time.sleep(PAUSE)
                r = get(url)
                lm, ln = r.headers.get("Last-Modified", ""), str(r.headers.get("Content-Length") or len(r.content))
                got = parse(r.content)
            except Exception as e:  # noqa: BLE001 - one unreadable workbook must not stop the others
                print(f"  FAILED {url}: {e}")
                continue
            if not got:
                print(f"  no time-series sheets in {url}")
                continue
            merge(store, got)
            idx = next(iter(got.values())).index
            seen[url] = {"url": url, "kind": kind, "label": label, "last_modified": lm, "length": ln,
                         "first_month": idx.min().strftime("%Y-%m"), "last_month": idx.max().strftime("%Y-%m"),
                         "read": pd.Timestamp.now('UTC').strftime("%Y-%m-%d")}
            changed = True
            print(f"  read {url}: {idx.min():%Y-%m} to {idx.max():%Y-%m}", flush=True)
    if not store:
        print("nothing parsed and no stored workbook")
        sys.exit(1)
    if not changed and os.path.exists(a.out):
        print("no new or changed METI gas workbook; archive unchanged")
        return
    sheets = {}
    for _, s, _m in SHEETS:
        if s in store:
            d = store[s].dropna(how="all")
            d.index.name = "month"
            sheets[s] = d
    sheets["Releases"] = pd.DataFrame(list(seen.values())).set_index("url") if seen else pd.DataFrame()
    xlsx_notes.write_workbook(a.out, sheets, NOTES, TITLES)
    g = sheets.get("Gas")
    if g is not None and len(g):
        print(f"wrote {a.out}: {len(g)} months {g.index.min():%Y-%m} to {g.index.max():%Y-%m}")


NOTES = [
    "UNITS",
    "Sheet 'Gas': gas volumes in GJ per month (the source unit is 1,000 MJ = 1 GJ; the published number is unchanged); "
    "Customers_* and Meters_installed are counts; Gas_stock_month_end_GJ is a month-end stock.",
    "Sheet 'Feedstock': LNG and LPG in tonnes, natural gas in cubic metres, per month; *_stock_month_end_* are month-end "
    "stocks. LNG is a weight and is not converted to a gas volume.",
    "Sheet 'Production by gas': production and purchases by gas type, GJ per month.",
    "",
    "SOURCE",
    "Agency for Natural Resources and Energy (METI), Gas Business Production Dynamics Statistics (ガス事業生産動態統計): "
    "https://www.enecho.meti.go.jp/statistics/gas/ga001/results.html - fiscal-year summary/time-series workbooks and the "
    "monthly workbooks of the current fiscal year (time-series sheets 3, 4 and 5).",
    "Coverage: gas utilities (gas business licence holders) only. LNG bought directly by power companies and industry is "
    "not in it (power-station LNG is in japan_meti_electric_power_stats.xlsx).",
    "Cells the source prints as '-', 'x' or '***' are blank. Nothing is filled or estimated.",
    "",
    "UPDATES",
    "1st and 15th of each month. The workbook is the history store: a source workbook is read once, the newest ones again "
    "when their Last-Modified or length changes (sheet 'Releases'); a newer workbook's months replace stored ones. "
    "From Jan 2021.",
]
TITLES = {"UNITS", "SOURCE", "UPDATES"}

if __name__ == "__main__":
    main()
