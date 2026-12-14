"""
Pull Korea Gas Corporation (KOGAS) gas supply statistics from South Korea's Public Data Portal and keep them as a
growing archive (output/Data and Chart Outputs/south_korea_gas_kogas.xlsx).

Source: KOGAS file datasets on data.go.kr (CSV in cp949, free download without login or key; KOGAS updates them
quarterly or yearly, so the newest month lags by one to five months). Each dataset is its own sheet, as published;
the datasets are on different bases and are NOT added to or netted against each other:
  15049902  supply by regional headquarters and use (power generation, city gas), tonnes per month, from Jan 2019
            -> 'Regional by use' (long) and the national sums on 'Monthly' (Power_supply_t, City_gas_supply_t)
  15049906  monthly natural gas 'production' = send-out of the LNG terminals, tonnes, from Jan 2016
            -> 'Monthly' Terminal_sendout_t
  15049904  monthly supply by regional headquarters, tonnes, from Jan 2016 -> 'Regional supply' and 'Monthly'
            Supply_all_regions_t (the sum of the regions)
  15127555  DAILY gas supplied for power generation, tonnes per day, from 1 Jan 2021 -> 'Daily power'
  15112209  monthly supply by use (residential/commercial 'minsu', industrial, power), thousand tonnes, Jan 2013 - Dec
            2022 (KOGAS has not extended it) -> 'By use 2013-22'
  15040824  annual natural gas stock: stock, minimum and maximum operating stock (tonnes) and stock ratio (%), from 1999
            -> 'Annual stock' (KOGAS publishes no monthly or weekly stock)
  3053100   Ministry of Trade, Industry and Energy: annual natural gas supply and demand (domestic production, imports,
            demand for power, district heating, city gas; thousand tonnes; imports in million US$), from 1988
            -> 'Annual balance'
  3074325   KOGAS annual sales by use (city gas: residential and business heating, general, industrial, cooling/heating,
            transport, other; power), thousand tonnes, from 2000 -> 'Annual sales by use'
All quantities are LNG-equivalent weights as published; nothing is converted to energy or volume, filled or estimated.

Sheet 'Releases': dataset id, sheet, portal file name (it carries the as-of date), attachment id, rows, read date.

Incremental: the committed workbook is the history store. Each run reads every dataset page (one small request) and
downloads a file only when its name differs from the one on 'Releases'; rows of a new file replace stored rows with the
same key and stored rows the new file no longer holds are kept.

    python3 south_korea/SOUTH_KOREA_KOGAS_GAS.py --out "output/Data and Chart Outputs/south_korea_gas_kogas.xlsx"
"""
import argparse
import io
import os
import sys
import time

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))  # repo root, for xlsx_notes
sys.path.insert(0, HERE)
import datagokr  # noqa: E402
import xlsx_notes  # noqa: E402

DEFAULT_OUT = os.path.join(os.path.dirname(HERE), "output", "Data and Chart Outputs", "south_korea_gas_kogas.xlsx")
REGIONS = {"서울": "Seoul", "인천": "Incheon", "경기": "Gyeonggi", "강원": "Gangwon", "대전.충청": "Daejeon-Chungcheong",
           "충청": "Daejeon-Chungcheong", "전북": "Jeonbuk", "광주.전남": "Gwangju-Jeonnam", "광주": "Gwangju-Jeonnam",
           "대구.경북": "Daegu-Gyeongbuk", "대구": "Daegu-Gyeongbuk", "부산.경남": "Busan-Gyeongnam",
           "부산": "Busan-Gyeongnam", "제주": "Jeju"}


def _csv(raw):
    for enc in ("cp949", "utf-8-sig"):
        try:
            return pd.read_csv(io.BytesIO(raw), encoding=enc, dtype=str)
        except UnicodeDecodeError:
            continue
    raise ValueError("file is neither cp949 nor utf-8")


def _num(s):
    return pd.to_numeric(s.astype(str).str.replace(",", "").str.strip(), errors="coerce")


def _need(d, n, what):
    if d.shape[1] != n:
        raise ValueError(f"{what}: {d.shape[1]} columns, expected {n}: {list(d.columns)[:8]}")


def p_regional_use(raw):
    d = _csv(raw)
    _need(d, 5, "regional by use")
    out = pd.DataFrame({"month": pd.to_datetime(d.iloc[:, 0].str.strip() + "-" + d.iloc[:, 1].str.strip().str.zfill(2) + "-01"),
                        "region": d.iloc[:, 2].str.strip().map(lambda x: REGIONS.get(x, x)),
                        "Power_supply_t": _num(d.iloc[:, 3]), "City_gas_supply_t": _num(d.iloc[:, 4])})
    return out.sort_values(["month", "region"]).reset_index(drop=True)


def p_sendout(raw):
    d = _csv(raw)
    _need(d, 3, "terminal send-out")
    return pd.DataFrame({"month": pd.to_datetime(d.iloc[:, 0].str.strip() + "-" + d.iloc[:, 1].str.strip().str.zfill(2) + "-01"),
                         "Terminal_sendout_t": _num(d.iloc[:, 2])}).sort_values("month").reset_index(drop=True)


def p_regional(raw):
    d = _csv(raw)
    if d.shape[1] < 5:
        raise ValueError(f"regional supply: {list(d.columns)}")
    out = pd.DataFrame({"month": pd.to_datetime(d.iloc[:, 0].str.strip()).dt.to_period("M").dt.to_timestamp()})
    for c in d.columns[1:]:
        out[REGIONS.get(c.strip(), c.strip()) + "_t"] = _num(d[c])
    return out.sort_values("month").reset_index(drop=True)


def p_daily(raw):
    d = _csv(raw)
    _need(d, 3, "daily power")
    return pd.DataFrame({"date": pd.to_datetime(d.iloc[:, 1].str.strip()),
                         "Power_gas_supply_t": _num(d.iloc[:, 2])}).sort_values("date").reset_index(drop=True)


def p_by_use(raw):
    d = _csv(raw)
    _need(d, 4, "by use 2013-22")
    return pd.DataFrame({"month": pd.to_datetime(d.iloc[:, 0].str.strip() + "-01"), "Residential_commercial_kt": _num(d.iloc[:, 1]),
                         "Industrial_kt": _num(d.iloc[:, 2]), "Power_kt": _num(d.iloc[:, 3])}).sort_values("month").reset_index(drop=True)


def _annual(cols):
    def f(raw):
        d = _csv(raw)
        _need(d, len(cols) + 1, cols[0])
        out = pd.DataFrame({"year": _num(d.iloc[:, 0]).astype(int)})
        for i, c in enumerate(cols, start=1):
            out[c] = _num(d.iloc[:, i])
        return out.sort_values("year").reset_index(drop=True)
    return f


# dataset id -> (sheet, key columns, parser)
DATASETS = {
    15049902: ("Regional by use", ["month", "region"], p_regional_use),
    15049906: ("Terminal send-out", ["month"], p_sendout),
    15049904: ("Regional supply", ["month"], p_regional),
    15127555: ("Daily power", ["date"], p_daily),
    15112209: ("By use 2013-22", ["month"], p_by_use),
    15040824: ("Annual stock", ["year"], _annual(["Min_operating_stock_t", "Max_operating_stock_t", "Stock_t", "Stock_ratio_pct"])),
    3053100: ("Annual balance", ["year"], _annual(["Domestic_production_kt", "Imports_kt", "Imports_USDm", "Demand_power_kt",
                                                   "Demand_district_heating_kt", "Demand_city_gas_kt"])),
    3074325: ("Annual sales by use", ["year"], _annual(["City_gas_residential_business_heating_kt", "City_gas_general_kt",
                                                       "City_gas_industrial_kt", "City_gas_cooling_heating_kt",
                                                       "City_gas_transport_kt", "City_gas_other_kt", "City_gas_total_kt", "Power_kt"])),
}


def monthly(store):
    parts = []
    ru = store.get("Regional by use")
    if ru is not None and len(ru):
        g = ru.groupby("month")[["Power_supply_t", "City_gas_supply_t"]].sum(min_count=1)
        n = ru.groupby("month")["region"].nunique()
        g = g[n == n.max()]                 # a month is national only when every regional headquarters reports it
        g["Power_plus_city_gas_t"] = g.sum(axis=1, min_count=2)
        parts.append(g)
    so = store.get("Terminal send-out")
    if so is not None and len(so):
        parts.append(so.set_index("month"))
    rs = store.get("Regional supply")
    if rs is not None and len(rs):
        parts.append(rs.set_index("month").sum(axis=1, min_count=1).rename("Supply_all_regions_t").to_frame())
    if not parts:
        return pd.DataFrame()
    m = pd.concat(parts, axis=1).sort_index()
    m.index.name = "month"
    return m


def load(path):
    store, rel = {}, {}
    if os.path.exists(path):
        x = pd.ExcelFile(path)
        for pk, (sheet, keys, _p) in DATASETS.items():
            if sheet in x.sheet_names:
                d = x.parse(sheet)
                d = d[[c for c in d.columns if not str(c).startswith("Unnamed")]]
                for k in keys:
                    if k in ("month", "date"):
                        d[k] = pd.to_datetime(d[k])
                store[sheet] = d
        if "Releases" in x.sheet_names:
            for _, r in x.parse("Releases").iterrows():
                rel[int(r["dataset"])] = r.to_dict()
    return store, rel


def merge(old, new, keys):
    if old is None or not len(old):
        return new
    cols = list(dict.fromkeys(list(new.columns) + list(old.columns)))
    k_new = set(map(tuple, new[keys].itertuples(index=False)))
    keep = old[[tuple(t) not in k_new for t in old[keys].itertuples(index=False)]]
    return pd.concat([keep.reindex(columns=cols), new.reindex(columns=cols)]).sort_values(keys).reset_index(drop=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--local", help="folder of saved kr_dgk_<id>.csv files to parse instead of downloading (test)")
    a = ap.parse_args()
    store, rel = load(a.out)
    changed = False
    for pk, (sheet, keys, parser) in DATASETS.items():
        try:
            if a.local:
                name, fid = f"local {pk}", "local"
                raw = open(os.path.join(a.local, f"kr_dgk_{pk}.csv"), "rb").read()
            else:
                name, uddi, sn = datagokr.file_info(pk)
                if pk in rel and str(rel[pk].get("file_name")) == name and sheet in store:
                    continue
                time.sleep(1)
                raw, fid = datagokr.download(pk, uddi, sn)
            new = parser(raw)
        except Exception as e:  # noqa: BLE001 - one dataset failing must not lose the others
            print(f"  {pk} {sheet}: FAILED {type(e).__name__}: {e}")
            continue
        if not len(new):
            print(f"  {pk} {sheet}: no rows")
            continue
        store[sheet] = merge(store.get(sheet), new, keys)
        rel[pk] = {"dataset": pk, "sheet": sheet, "file_name": name, "download_id": fid, "rows": len(new),
                   "first": str(new[keys[0]].min())[:10], "last": str(new[keys[0]].max())[:10],
                   "read": pd.Timestamp.now('UTC').strftime("%Y-%m-%d")}
        changed = True
        print(f"  {pk} {sheet}: {name} ({len(new)} rows to {str(new[keys[0]].max())[:10]})")
        time.sleep(1)
    if not store:
        print("nothing downloaded and no stored workbook")
        sys.exit(1)
    if not changed and os.path.exists(a.out):
        print("no new KOGAS file on the portal; archive unchanged")
        return
    sheets = {}
    m = monthly(store)
    if len(m):
        sheets["Monthly"] = m
    for pk, (sheet, keys, _p) in DATASETS.items():
        if sheet in store and sheet != "Terminal send-out":
            sheets[sheet] = store[sheet].set_index(keys[0])
    if "Terminal send-out" in store:
        sheets["Terminal send-out"] = store["Terminal send-out"].set_index("month")
    sheets["Releases"] = pd.DataFrame([rel[k] for k in sorted(rel)]).set_index("dataset")
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    xlsx_notes.write_workbook(a.out, sheets, NOTES, TITLES)
    print(f"wrote {a.out}: {list(sheets)}")


NOTES = [
    "UNITS",
    "Tonnes (_t) or thousand tonnes (_kt) of natural gas as LNG-equivalent weight, as published by KOGAS; per month, per "
    "day ('Daily power') or per year. Stock_ratio_pct = stock / maximum operating stock (KOGAS's own figure). Imports_USDm "
    "in million US$. Nothing is converted to energy or volume.",
    "'Monthly': Power_supply_t and City_gas_supply_t = national sums of the regional-headquarters file (a month is shown "
    "only when every regional headquarters reports it); Terminal_sendout_t = KOGAS's monthly 'production' (LNG terminal "
    "send-out); Supply_all_regions_t = sum of the monthly regional supply file. The three come from different KOGAS "
    "files and do not agree exactly (2022: 45.8, 44.3 and 44.0 Mt); they are shown side by side, never mixed or netted.",
    "'By use 2013-22' is a closed KOGAS file on its own basis (2022: 38.4 Mt) and is not spliced onto the other series.",
    "KOGAS supply only: LNG imported directly by power companies and industry is not in these figures.",
    "",
    "SOURCE",
    "Korea Gas Corporation (KOGAS) and the Ministry of Trade, Industry and Energy, file datasets on the Public Data Portal "
    "(data.go.kr), free download without login: 15049902, 15049906, 15049904, 15127555, 15112209, 15040824, 3053100, "
    "3074325 (https://www.data.go.kr/data/<id>/fileData.do).",
    "",
    "UPDATES",
    "1st and 15th of each month. A file is downloaded only when its name on the portal (it carries the as-of date) differs "
    "from the one on 'Releases'; stored rows a new file no longer holds are kept. KOGAS updates quarterly or yearly.",
]
TITLES = {"UNITS", "SOURCE", "UPDATES"}

if __name__ == "__main__":
    main()
