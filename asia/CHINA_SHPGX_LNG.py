"""
Pull the Shanghai Petroleum and Natural Gas Exchange's daily LNG ex-terminal price index for China and keep it as a
growing archive (output/Data and Chart Outputs/china_shpgx_lng_prices_daily.xlsx).

Source: Shanghai Petroleum and Natural Gas Exchange (SHPGX, 上海石油天然气交易中心, www.shpgx.com), 'LNG ex-terminal price'
(LNG出站价格) index: the price of LNG loaded onto road tankers at the coastal receiving terminals, yuan per tonne, one
value per trading day for the country and ten coastal provinces/cities (Liaoning, Hebei, Tianjin, Shandong, Jiangsu,
Zhejiang, Fujian, Guangdong, Guangxi, Hainan). The exchange's own page reads it from /marketzhishu/zhishuList (POST,
zhishukind=10; rows newest first, 'tradeprice' = the index value). History at the source starts on 25 Sep 2024.
It is an exchange index compiled from terminal operators' quotes and trades, not a government statistic, and it is a
PRICE: no terminal send-out volume, inventory or storage figure is published by SHPGX, PipeChina or any ministry in a
form reachable from GitHub Actions (see the China master's Sources tab).

Sheets: 'Data' (date, one column per area, yuan per tonne as published), 'Series' (column, label, unit, chart, kind - read
by add_charts.china_nbs_series), 'Areas' (SHPGX area code, name). Days the exchange published nothing are absent; nothing
is filled or converted.

Incremental: the committed workbook is the history store. Each run pages the list from the newest row back until it
reaches the last stored day minus 10 days (the first run reads the whole list, about 6,000 rows, three requests).

    python3 asia/CHINA_SHPGX_LNG.py --out "output/Data and Chart Outputs/china_shpgx_lng_prices_daily.xlsx"
"""
import argparse
import json
import os
import sys
import time

import pandas as pd
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root, for xlsx_notes
import xlsx_notes  # noqa: E402

SITE = "https://www.shpgx.com"
URL = SITE + "/marketzhishu/zhishuList"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Referer": SITE + "/html/czjg.html", "X-Requested-With": "XMLHttpRequest"}
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output", "Data and Chart Outputs",
                           "china_shpgx_lng_prices_daily.xlsx")
# SHPGX area code -> (column, label, chart group)
NORTH = "LNG ex-terminal price, north and east"
SOUTH = "LNG ex-terminal price, south"
AREAS = {
    "22": ("National", "National", NORTH), "86": ("Liaoning", "Liaoning", NORTH), "43": ("Hebei", "Hebei", NORTH),
    "44": ("Tianjin", "Tianjin", NORTH), "14": ("Shandong", "Shandong", NORTH), "16": ("Jiangsu", "Jiangsu", NORTH),
    "19": ("Zhejiang", "Zhejiang", SOUTH), "12": ("Fujian", "Fujian", SOUTH), "10": ("Guangdong", "Guangdong", SOUTH),
    "38": ("Guangxi", "Guangxi", SOUTH), "27": ("Hainan", "Hainan", SOUTH),
}
PAGE = 3000
REVISION_DAYS = 10


def post(data, tries=4):
    last = None
    for i in range(tries):
        try:
            r = requests.post(URL, data=data, headers=UA, timeout=(15, 120))
            r.raise_for_status()
            return r.content
        except requests.RequestException as e:
            last = e
            time.sleep(6 * (i + 1))
    raise last


def rows_of(content):
    """[(date, area code, price)] and the list's total row count from one answer."""
    j = json.loads(content.decode("utf-8", "replace") or "{}")
    out = []
    for x in j.get("root") or []:
        try:
            out.append((pd.Timestamp(x["strdate"]), str(x["area"]), float(str(x["tradeprice"]).replace(",", ""))))
        except (KeyError, TypeError, ValueError):
            continue
    return out, int(j.get("totalProperty") or 0)


def to_frame(rows):
    if not rows:
        return pd.DataFrame()
    d = pd.DataFrame(rows, columns=["date", "area", "price"])
    d = d[d["area"].isin(AREAS)].drop_duplicates(["date", "area"], keep="first")
    w = d.pivot(index="date", columns="area", values="price").rename(columns={k: v[0] + "_yuan_per_t" for k, v in AREAS.items()})
    return w.sort_index()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--local", nargs="*", help="saved zhishuList answers to parse instead of downloading (test)")
    a = ap.parse_args()
    old = pd.DataFrame()
    if os.path.exists(a.out):
        old = pd.read_excel(a.out, sheet_name="Data", index_col=0)
        old.index = pd.to_datetime(old.index)
    stop = old.index.max() - pd.Timedelta(days=REVISION_DAYS) if len(old) else None
    rows = []
    if a.local:
        for f in a.local:
            rows += rows_of(open(f, "rb").read())[0]
    else:
        start = 0
        while True:
            got, total = rows_of(post({"zhishukind": "10", "type": "zs", "starttime": "", "endtime": "", "start": str(start),
                                       "length": str(PAGE)}))
            rows += got
            start += PAGE
            if not got or start >= total or (stop is not None and min(r[0] for r in got) < stop) or start > 40 * PAGE:
                break
            time.sleep(2)
    new = to_frame(rows)
    if new.empty and old.empty:
        print("no rows from SHPGX and no stored workbook")
        sys.exit(1)
    if new.empty:
        print("no rows from SHPGX; archive unchanged")
        return
    cols = [v[0] + "_yuan_per_t" for v in AREAS.values()]
    data = pd.concat([old[~old.index.isin(new.index)], new]).sort_index() if len(old) else new
    data = data.reindex(columns=[c for c in cols if c in data.columns])
    data.index.name = "date"
    series = pd.DataFrame([{"column": v[0] + "_yuan_per_t", "label": v[1], "unit": "yuan per tonne", "chart": v[2], "kind": "line"}
                           for v in AREAS.values()]).set_index("column")
    areas = pd.DataFrame([{"area_code": k, "area": v[1]} for k, v in AREAS.items()]).set_index("area_code")
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    xlsx_notes.write_workbook(a.out, {"Data": data, "Series": series, "Areas": areas}, NOTES, TITLES)
    print(f"wrote {a.out}: {len(data)} days {data.index.min():%Y-%m-%d} to {data.index.max():%Y-%m-%d}, "
          f"latest national {data['National_yuan_per_t'].dropna().iloc[-1]:.0f} yuan/t")


NOTES = [
    "UNITS",
    "Yuan per tonne of LNG, as published, one value per trading day and area. Not converted to US$, energy or volume.",
    "",
    "SOURCE",
    "Shanghai Petroleum and Natural Gas Exchange (SHPGX), LNG ex-terminal price index (LNG出站价格): the price of LNG "
    "loaded onto road tankers at coastal receiving terminals, national and ten coastal provinces/cities: "
    "https://www.shpgx.com/html/czjg.html . An exchange index, not a government statistic. History from 25 Sep 2024.",
    "",
    "UPDATES",
    "1st and 15th of each month; the workbook is the history store, each run re-reads the last 10 days and adds new days. "
    "Days without a published value are absent; nothing is filled.",
]
TITLES = {"UNITS", "SOURCE", "UPDATES"}

if __name__ == "__main__":
    main()
