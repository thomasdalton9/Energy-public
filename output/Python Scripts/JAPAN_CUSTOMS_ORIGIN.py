"""
Pull Japan's monthly energy imports BY ORIGIN COUNTRY from the Ministry of Finance trade statistics and keep them as a
growing archive (output/Data and Chart Outputs/japan_energy_imports_by_origin_monthly.xlsx).

Source: Ministry of Finance / Japan Customs, 'Trade Statistics of Japan', table 'Principal commodity by country'
(概況品別国別表, imports), published as one CSV per calendar year on e-Stat (the government statistics portal, plain file
download, no key): https://www.e-stat.go.jp/stat-search/files?toukei=00350300&tstat=000001013141&cycle=1
&tclass1=000001013195&tclass2=000001013197 . Each year's file holds every principal commodity x country with quantity
and value for January..December and is replaced each month (earlier months confirmed, the newest month preliminary).
This is the customs data the query form on customs.go.jp serves (that form is JavaScript only).

Commodities kept (principal commodity code, quantity unit as published):
  3050103 liquefied natural gas (LNG)   MT = tonnes          3050101 liquefied petroleum gas (LPG)  MT
  30301   crude and partly refined oil  KL = kilolitres      301     coal (total)                    MT
  3010105 steam coal (一般炭)           MT                   3010103 coking coal                     MT
  3010101 anthracite                    MT
Values are in thousand yen (CIF), as published. LNG is a weight and is never converted to a gas volume.

Sheets: 'By origin' (long: month, commodity, country code, country, quantity, unit, value_thousand_yen; only rows with a
non-zero quantity or value), one wide sheet per commodity for the charts ('LNG t', 'Crude oil kl', 'Steam coal t',
'Coking coal t', 'LPG t': month x country, plus Total = the sum of the countries; a country with no row in a published
month is 0), 'Releases' (year, e-Stat file id, title, published date, last month held).
Country names: japan/japan_customs_country_codes.csv (Japan Customs' own English code table,
https://www.customs.go.jp/toukei/sankou/code/country_e.htm); a code missing from it is shown as 'Country <code>'.

A month is kept only up to the survey month in the file's title (later columns of the current year are zeros in the
file, not data). Nothing is filled or estimated.

Incremental: the committed workbook is the history store. Years older than the previous calendar year are read once;
the current and the previous year are read again only when their e-Stat file id or published date changes.

    python3 japan/JAPAN_CUSTOMS_ORIGIN.py --out "output/Data and Chart Outputs/japan_energy_imports_by_origin_monthly.xlsx"
"""
import argparse
import csv
import html as htmllib
import io
import os
import re
import sys
import time

import pandas as pd
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root, for xlsx_notes
import xlsx_notes  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = "https://www.e-stat.go.jp"
LIST_URL = (SITE + "/stat-search/files?page=1&layout=datalist&toukei=00350300&tstat=000001013141&cycle=1"
            "&tclass1=000001013195&tclass2=000001013197&tclass3val=0")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
START_YEAR = 2010
DEFAULT_OUT = os.path.join(os.path.dirname(HERE), "output", "Data and Chart Outputs",
                           "japan_energy_imports_by_origin_monthly.xlsx")
# code -> (name, wide sheet or None)
COMMODITIES = {
    "3050103": ("LNG", "LNG t"),
    "30301": ("Crude oil", "Crude oil kl"),
    "3010105": ("Steam coal", "Steam coal t"),
    "3010103": ("Coking coal", "Coking coal t"),
    "3050101": ("LPG", "LPG t"),
    "3010101": ("Anthracite", None),
    "301": ("Coal total", None),
}
LONG_COLS = ["month", "commodity", "country_code", "country", "quantity", "unit", "value_thousand_yen"]


def get(url, tries=4):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=UA, timeout=(15, 180))
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last = e
            time.sleep(5 * (i + 1))
    raise last


def countries():
    out = {}
    with open(os.path.join(HERE, "japan_customs_country_codes.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out[r["code"].strip()] = r["country"].strip()
    return out


def year_links():
    """{year: url of that year's page} from the e-Stat list page."""
    t = get(LIST_URL).text
    out = {}
    for href in re.findall(r'href="([^"]*year=\d{5}[^"]*month=\d+[^"]*)"', t):
        href = htmllib.unescape(href)
        y = int(re.search(r"year=(\d{4})", href).group(1))
        out.setdefault(y, SITE + href if href.startswith("/") else href)
    return out


def year_info(page_html):
    """(file id, title, published date, last month number) of the one CSV on a year page."""
    m = re.search(r"file-download\?statInfId=(\d+)&(?:amp;)?fileKind=1", page_html)
    if not m:
        return None
    sid = m.group(1)
    title = re.search(r'data-value="' + sid + r'"[^>]*>\s*([^<]+?)\s*<', page_html)
    title = title.group(1) if title else ""
    pub = re.search(r"公開（更新）日(?:&nbsp;|\s)*</span>\s*([\d-]+)", page_html)
    mm = re.search(r"(\d{4})年(\d{1,2})月分", title) or re.search(r"調査年月(?:&nbsp;|\s)*</span>\s*(\d{4})年(\d{1,2})月", page_html)
    return sid, title, pub.group(1) if pub else "", int(mm.group(2)) if mm else None


def parse_csv(content, year, last_month, names):
    """Long rows of the kept commodities from one year file. Columns by position: 0 exp/imp, 1 year, 2 commodity,
    3 country, 4 unit, 5-6 year totals, then quantity/value pairs for the 12 months."""
    text = content.decode("utf-8", "replace") if not content.startswith(b"\xef\xbb\xbf") else content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or len(rows[0]) < 31 or "Commodity" not in rows[0][2]:
        raise ValueError(f"unexpected header: {rows[0][:6] if rows else None}")
    kept, total_by_month = [], [0.0] * 12
    for r in rows[1:]:
        if len(r) < 31:
            continue
        code = r[2].strip().strip("'").strip()
        if code == "0":                       # all-commodity rows: used only to find the last published month
            for k in range(12):
                total_by_month[k] += float(r[8 + 2 * k] or 0)
            continue
        if code not in COMMODITIES or int(r[1]) != year:
            continue
        kept.append((code, r))
    published = max((k + 1 for k in range(12) if total_by_month[k] > 0), default=0)
    last = min(last_month, published) if last_month else published
    out = []
    for code, r in kept:
        cc = r[3].strip()
        for k in range(last):
            q, v = float(r[7 + 2 * k] or 0), float(r[8 + 2 * k] or 0)
            if q or v:
                out.append((pd.Timestamp(year=year, month=k + 1, day=1), COMMODITIES[code][0], cc,
                            names.get(cc, f"Country {cc}"), q, r[4].strip(), v))
    return pd.DataFrame(out, columns=LONG_COLS), last


def wide(long, commodity, months):
    d = long[long["commodity"] == commodity]
    if d.empty:
        return pd.DataFrame()
    w = d.pivot_table(index="month", columns="country", values="quantity", aggfunc="sum")
    w = w.reindex(months).fillna(0.0)            # a published month with no row for a country is zero imports
    w = w[w.sum().sort_values(ascending=False).index]
    w.insert(0, "Total", w.sum(axis=1))
    w.index.name = "month"
    return w


def load(path):
    long = pd.DataFrame(columns=LONG_COLS)
    long["month"] = pd.to_datetime(long["month"])
    rel = pd.DataFrame(columns=["year", "file_id", "title", "published", "last_month"])
    if os.path.exists(path):
        x = pd.ExcelFile(path)
        if "By origin" in x.sheet_names:
            long = x.parse("By origin", dtype={"country_code": str})[LONG_COLS]
            long["month"] = pd.to_datetime(long["month"])
        if "Releases" in x.sheet_names:
            rel = x.parse("Releases", dtype={"file_id": str})
            rel = rel[[c for c in rel.columns if not str(c).startswith("Unnamed")]]
    return long, rel


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--start-year", type=int, default=START_YEAR)
    ap.add_argument("--local", nargs="*", help="year=path pairs of saved CSVs to parse instead of downloading (test)")
    a = ap.parse_args()
    names = countries()
    long, rel = load(a.out)
    seen = {int(r["year"]): r.to_dict() for _, r in rel.iterrows()}
    changed = False
    if a.local:
        for item in a.local:
            y, p = item.split("=", 1)
            df, last = parse_csv(open(p, "rb").read(), int(y), None, names)
            long = pd.concat([long[long["month"].dt.year != int(y)], df])
            seen[int(y)] = {"year": int(y), "file_id": "local", "title": os.path.basename(p), "published": "", "last_month": last}
            changed = True
    else:
        links = year_links()
        if not links:
            print("no year links on the e-Stat list page")
            sys.exit(1)
        newest = max(links)
        for y in sorted(links):
            if y < a.start_year or (y in seen and y < newest - 1):
                continue
            try:
                time.sleep(2)
                info = year_info(get(links[y]).text)
                if info is None:
                    print(f"  {y}: no CSV link on the year page")
                    continue
                sid, title, pub, last_month = info
                old = seen.get(y)
                if old is not None and str(old.get("file_id")) == sid and str(old.get("published", "")) == pub:
                    continue
                time.sleep(2)
                df, last = parse_csv(get(f"{SITE}/stat-search/file-download?statInfId={sid}&fileKind=1").content,
                                     y, last_month, names)
            except Exception as e:  # noqa: BLE001 - one year failing must not lose the others
                print(f"  {y}: FAILED {e}")
                continue
            if df.empty:
                print(f"  {y}: no rows for the kept commodities")
                continue
            long = pd.concat([long[long["month"].dt.year != y], df])
            seen[y] = {"year": y, "file_id": sid, "title": title, "published": pub, "last_month": last}
            changed = True
            print(f"  {y}: file {sid} ({pub}), months 1-{last}, {len(df)} rows")
    if long.empty:
        print("nothing parsed and no stored workbook")
        sys.exit(1)
    if not changed and os.path.exists(a.out):
        print("no new or changed e-Stat year file; archive unchanged")
        return
    long = long.sort_values(["month", "commodity", "country_code"]).reset_index(drop=True)
    months = pd.DatetimeIndex(sorted(long["month"].unique()))
    sheets = {}
    for code, (name, sheet) in COMMODITIES.items():
        if sheet:
            w = wide(long, name, months)
            if len(w):
                sheets[sheet] = w
    sheets["By origin"] = long.set_index("month")
    sheets["Releases"] = pd.DataFrame(sorted(seen.values(), key=lambda r: r["year"])).set_index("year")
    xlsx_notes.write_workbook(a.out, sheets, NOTES, TITLES)
    print(f"wrote {a.out}: {months.min():%Y-%m} to {months.max():%Y-%m}, {len(long)} rows")


NOTES = [
    "UNITS",
    "Quantities as published by Japan Customs: LNG, LPG and coal in tonnes (MT), crude oil in kilolitres (KL), per month. "
    "Values in thousand yen (CIF). LNG is a weight and is not converted to a gas volume.",
    "Wide sheets ('LNG t', 'Crude oil kl', 'Steam coal t', 'Coking coal t', 'LPG t'): month x origin country, columns in "
    "order of total quantity; Total = sum of the countries; 0 = no imports from that country in a published month.",
    "",
    "SOURCE",
    "Ministry of Finance / Japan Customs, Trade Statistics of Japan, 'Principal commodity by country' (概況品別国別表), "
    "imports, yearly CSV files on e-Stat: https://www.e-stat.go.jp/stat-search/files?toukei=00350300&tstat=000001013141"
    "&cycle=1&tclass1=000001013195&tclass2=000001013197",
    "Principal commodity codes: 3050103 LNG, 30301 crude and partly refined oil, 3010105 steam coal, 3010103 coking coal, "
    "3050101 LPG, 3010101 anthracite, 301 coal total. Country names: Japan Customs' English country code table.",
    "The newest month of the current year is preliminary and is replaced by the confirmed figure in a later file.",
    "",
    "UPDATES",
    "1st and 15th of each month. The workbook is the history store: a year file is downloaded again only when its e-Stat "
    "file id or published date changes (sheet 'Releases'); only the current and previous year are checked. From Jan 2010.",
]
TITLES = {"UNITS", "SOURCE", "UPDATES"}

if __name__ == "__main__":
    main()
