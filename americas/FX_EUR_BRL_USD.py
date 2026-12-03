"""
Pull EUR, BRL and USD exchange rates (daily) from the Federal Reserve H.10 release and keep them as a growing archive
(output/Data and Chart Outputs/fx_eur_brl_usd_daily.xlsx, sheet 'Data': date index, USD_per_EUR, BRL_per_USD, BRL_per_EUR).

Used by the Brazil NEWAVE-style model to turn TTF (EUR/MWh) into R$/MWh for TTF-indexed thermal plants
(south_america/newave/fuel_index.py).

Source: Board of Governors of the Federal Reserve System, H.10 Foreign Exchange Rates, historical pages (noon buying rates in New
York for cable transfers; the series FRED republishes as DEXUSEU and DEXBZUS), same method as asia/CHINA_FX_USD.py:
  euro            https://www.federalreserve.gov/releases/h10/hist/dat00_eu.htm   US dollars per euro
  Brazilian real  https://www.federalreserve.gov/releases/h10/hist/dat00_bz.htm   reais per US dollar
BRL_per_EUR = USD_per_EUR x BRL_per_USD, computed only on days BOTH are published (US holidays are 'ND' and have no row);
nothing is filled here - users apply 'the last rate on or before the date' (or the monthly mean on the 'Monthly' sheet).
Incremental: stored history older than a 30-day revision window is kept; each page (whole history) is read each run.
History kept from 2018-01-01.

    python3 americas/FX_EUR_BRL_USD.py --out "output/Data and Chart Outputs/fx_eur_brl_usd_daily.xlsx"
"""
import argparse
import os
import re
import sys
import time

import pandas as pd
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root, for xlsx_notes
import xlsx_notes  # noqa: E402

PAGES = {"USD_per_EUR": "https://www.federalreserve.gov/releases/h10/hist/dat00_eu.htm",
         "BRL_per_USD": "https://www.federalreserve.gov/releases/h10/hist/dat00_bz.htm"}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
START = pd.Timestamp("2018-01-01")
REVISION_DAYS = 30
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output",
                           "Data and Chart Outputs", "fx_eur_brl_usd_daily.xlsx")
ROW = re.compile(r"<th[^>]*>\s*(\d{1,2}-[A-Za-z]{3}-\d{2})\s*</th>\s*<td[^>]*>\s*([0-9.]+|ND|NA)\s*</td>", re.S)


def get(url):
    last = None
    for i in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=(10, 90))
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last = e
            print(f"  attempt {i + 1}/3 {url}: {type(e).__name__}", file=sys.stderr)
            time.sleep(5 * (i + 1))
    raise last


def parse(html, name):
    rows = {}
    for d, v in ROW.findall(html):
        if v in ("ND", "NA"):
            continue
        rows[pd.to_datetime(d, format="%d-%b-%y")] = float(v)
    s = pd.Series(rows, name=name, dtype=float).sort_index()
    if s.empty:
        raise RuntimeError(f"no rows parsed from the H.10 page for {name}")
    return s[s.index >= START]


def fed(name):
    return parse(get(PAGES[name]).text, name)


def combine(eur, brl):
    d = pd.concat([eur.rename("USD_per_EUR"), brl.rename("BRL_per_USD")], axis=1).sort_index()
    d["BRL_per_EUR"] = d.USD_per_EUR * d.BRL_per_USD          # NaN unless both are published that day
    d.index.name = "date"
    return d


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args()
    old = None
    if os.path.exists(args.out):
        try:
            old = pd.read_excel(args.out, sheet_name="Data", index_col=0)
            old.index = pd.to_datetime(old.index)
        except Exception as e:  # noqa: BLE001
            print(f"  stored workbook unreadable ({type(e).__name__}); starting again", file=sys.stderr)
    got = {}
    for name in PAGES:
        try:
            got[name] = fed(name)
        except Exception as e:  # noqa: BLE001
            if old is None or name not in old:
                raise
            print(f"  Fed H.10 {name} failed ({type(e).__name__}: {e}); keeping the stored history", file=sys.stderr)
            got[name] = old[name].dropna()
        if old is not None and name in old:
            cut = got[name].index.max() - pd.Timedelta(days=REVISION_DAYS)
            keep = old[name].dropna()
            got[name] = pd.concat([keep[keep.index < cut], got[name][got[name].index >= cut]]).sort_index()
    data = combine(got["USD_per_EUR"], got["BRL_per_USD"])
    data = data.dropna(how="all", subset=["USD_per_EUR", "BRL_per_USD"])
    monthly = data.resample("MS").mean()
    monthly["days_with_cross"] = data.BRL_per_EUR.resample("MS").count()
    monthly.index.name = "month"
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    xlsx_notes.write_workbook(args.out, {"Data": data, "Monthly": monthly}, NOTES, TITLES)
    last = data.dropna().iloc[-1]
    print(f"Saved {len(data)} rows ({data.index.min():%Y-%m-%d}..{data.index.max():%Y-%m-%d}); latest cross "
          f"{data.dropna().index.max():%Y-%m-%d}: BRL/EUR {last.BRL_per_EUR:.4f} -> {args.out}")


NOTES = [
    "UNITS",
    "USD_per_EUR: US dollars per one euro. BRL_per_USD: Brazilian reais per one US dollar. BRL_per_EUR = USD_per_EUR x "
    "BRL_per_USD (reais per euro), only on days both rates exist. 'Monthly' = mean of each column over the month's rows.",
    "",
    "SOURCE",
    "Board of Governors of the Federal Reserve System, H.10 Foreign Exchange Rates, historical rates (noon buying rates in New York "
    "for cable transfers): https://www.federalreserve.gov/releases/h10/hist/dat00_eu.htm (euro) and "
    "https://www.federalreserve.gov/releases/h10/hist/dat00_bz.htm (Brazilian real), the series FRED republishes as DEXUSEU and DEXBZUS.",
    "",
    "DATES",
    "One row per business day either page publishes; days marked ND (US holidays) have no value and nothing is filled. "
    "Users apply the last published rate on or before the date they need.",
    "",
    "UPDATES",
    "Incremental: the stored history before the last 30 days is kept; both Fed pages (whole history each) are read on every run and their last "
    "30 days replace the stored ones. Runs 1st and 15th (manual dispatch also available). Used by south_america/newave/fuel_index.py.",
]
TITLES = {"UNITS", "SOURCE", "DATES", "UPDATES"}

if __name__ == "__main__":
    main()
