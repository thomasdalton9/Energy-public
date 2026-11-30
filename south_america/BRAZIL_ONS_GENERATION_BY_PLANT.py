"""
Brazil daily power generation BY PLANT (asset) from ONS open data.

Same source as BRAZIL_ONS_GENERATION_DAILY.py (which sums it to fuels): ONS "Geracao por usina em base
horaria" (dataset geracao_usina_2_ho) - every plant's hourly generation in MWmed (average MW over the hour =
MWh in that hour), tagged with plant name, ONS id, ANEEL CEG, plant type, fuel, operating modality,
subsystem and state. Yearly parquet for 2021, monthly files from 2022:
  https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/geracao_usina_2_ho/GERACAO_USINA-2_{YYYY}_{MM}.parquet
  https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/geracao_usina_2_ho/GERACAO_USINA-2_{YYYY}.parquet

Output brazil_power_generation_by_plant.xlsx:
  Units       notes
  Plants      one row per plant key: name, ONS id, CEG, type, ONS fuel, standard fuel, modality, subsystem,
              state, first/last day with data, GWh and average MW over the last 12 complete months (fewer while history is short), rank
  Daily       MWh per day, one column per plant key (blank = the plant has no row that day; never filled)
  Monthly     MWh per calendar month per plant (complete days only, summed; months with missing days are
              still the sum of the days present - see the 'Days' column)
  Chart sheets (native Excel charts, drawn by this script): top 20 plants over the last 12 months (average
              MW), the monthly average MW of the top 8 plants, and the daily and monthly prices by subsystem
  Prices      daily price by subsystem (SE/CO, S, NE, N): ONS CMO in R$/MWh and US$/MWh with the PTAX rate,
              COPIED from south_america_power_prices_daily.xlsx (SA_POWER_PRICES_DAILY.py; nothing downloaded here)
  Prices monthly  mean of the daily prices per month, with the number of priced days

Plant key = ONS id (id_ons) where ONS gives one, else 'NAME:<nom_usina>' (ONS's small-plant aggregates such as
'PQU SPSP MMGD' have no id). A 'plant' is what ONS reports as one unit of dispatch: single plants (Tipo I/II),
wind/solar clusters ('Conjunto de Usinas') and per-state small-plant aggregates ('Pequenas Usinas').

Incremental: the committed workbook is the history store. Each run reads its Daily sheet back and downloads
only months with missing days plus the latest REFRESH_MONTHS months (ONS re-publishes recent months);
fetched days replace the stored ones. --full rebuilds from START. --months YYYY-MM[,YYYY-MM] fetches only
those months (for a test run; stored days of other months are kept).

Usage: python3 south_america/BRAZIL_ONS_GENERATION_BY_PLANT.py [--out PATH] [--full] [--months 2026-10]
"""

import argparse
import io
import os
import sys
from datetime import date, timedelta

import pandas as pd
import requests
from openpyxl import load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.marker import DataPoint
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)  # for xlsx_notes / xlsx_charts

import xlsx_charts  # noqa: E402
import xlsx_notes  # noqa: E402

START = date(2021, 1, 1)
REFRESH_MONTHS = 2
BASE = "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/geracao_usina_2_ho/"
MONTH_FILE = BASE + "GERACAO_USINA-2_{y}_{m:02d}.parquet"
YEAR_FILE = BASE + "GERACAO_USINA-2_{y}.parquet"
DEFAULT_OUT = os.path.join(REPO, "output", "Data and Chart Outputs", "brazil_power_generation_by_plant.xlsx")
PRICES_WB = os.path.join(REPO, "output", "Data and Chart Outputs", "south_america_power_prices_daily.xlsx")
REGIONS = ["SE/CO", "S", "NE", "N"]   # ONS subsystems, as in the prices workbook and id_subsistema
READ_COLS = ["din_instante", "nom_subsistema", "id_subsistema", "nom_estado", "id_estado", "cod_modalidadeoperacao",
             "nom_tipousina", "nom_tipocombustivel", "nom_usina", "id_ons", "ceg", "val_geracao"]
ATTRS = ["nom_usina", "id_ons", "ceg", "nom_tipousina", "nom_tipocombustivel", "fuel", "cod_modalidadeoperacao",
         "id_subsistema", "nom_subsistema", "id_estado", "nom_estado"]

# ONS fuel label -> standard fuel (same mapping as BRAZIL_ONS_GENERATION_DAILY.py)
FUEL_MAP = {
    "Hidráulica": "Hydro",
    "Gás": "Gas", "Multi-Combustível Gás/Diesel": "Gas",
    "Eólica": "Wind",
    "Fotovoltaica": "Solar",
    "Carvão": "Coal",
    "Nuclear": "Nuclear",
    "Óleo Combustível": "Oil", "Óleo Diesel": "Oil", "Multi-Combustível Diesel/Óleo": "Oil",
    "Biomassa": "Bioenergy", "Outras Multi-Combustível": "Bioenergy",
    "Resíduos Industriais": "Other",
}

NOTES = [
    "UNITS",
    "Daily: MWh per day per plant (sum of the plant's 24 hourly values; ONS gives MWmed per hour = MWh). "
    "Monthly: MWh per month per plant. Plants sheet: GWh and average MW over the last 12 complete months "
    "(fewer while the history is shorter; the GWh column header names the months).",
    "",
    "TABS",
    "'Plants': one row per plant key with ONS's attributes (latest seen) and its standard fuel. "
    "'Daily': date x plant key. 'Monthly': month x plant key, plus 'Days' = complete days in the month. "
    "'Chart - Top plants' and 'Chart - Top 8 monthly': native charts.",
    "",
    "PLANT KEY",
    "ONS id (id_ons) where given, else 'NAME:<nom_usina>' (ONS's per-state small-plant aggregates, e.g. "
    "'PQU SPSP MMGD' = estimated distributed solar in Sao Paulo, have no id or CEG). A plant is ONS's unit of "
    "dispatch: single plants (modality TIPO I / II-A/B/C / III), wind and solar clusters ('Conjunto de Usinas') "
    "and small-plant aggregates per state ('Pequenas Usinas (Tipo III)', 'Pequenas Usinas (MMGD)'). Itaipu is "
    "split by ONS into its 50 Hz (Paraguay side) and 60 Hz (Brazil side) halves.",
    "",
    "STANDARD FUEL (column 'fuel')",
    "Hydro = Hidráulica; Gas = Gás (+ Multi-Combustível Gás/Diesel); Wind = Eólica; Solar = Fotovoltaica; "
    "Coal = Carvão; Nuclear = Nuclear; Oil = Óleo Combustível, Óleo Diesel, Multi-Combustível Diesel/Óleo; "
    "Bioenergy = Biomassa + Outras Multi-Combustível; Other = Resíduos Industriais and any new label.",
    "",
    "COMPLETENESS",
    "A day is kept only when ONS has all 24 hours for it; the newest days are dropped while ONS still fills them "
    "in (fewer plant rows than usual). A plant with no row on a day is left blank, never filled. Summing every "
    "plant gives the national totals of brazil_power_generation_daily.xlsx.",
    "",
    "PRICES (sheets 'Prices', 'Prices monthly')",
    "Daily price by ONS subsystem (region): SE/CO = Sudeste/Centro-Oeste, S = Sul, NE = Nordeste, N = Norte - the "
    "same regions as the plants' id_subsistema. CMO = custo marginal de operacao from ONS's DESSEM day-ahead model, "
    "the daily mean of its half-hourly values, R$/MWh, and in US$/MWh at the BCB PTAX rate of the day. It is ONS's "
    "marginal cost, not CCEE's PLD settlement price (PLD = CMO bounded by ANEEL's floor and cap; every CCEE host "
    "blocks GitHub's runners). Copied unchanged from south_america_power_prices_daily.xlsx (SA_POWER_PRICES_DAILY.py, "
    "daily in Actions; source https://dados.ons.org.br/dataset/cmo-semi-horario) - days that workbook lacks are "
    "blank here too. 'Prices monthly' = mean of the priced days in the month ('Days priced').",
    "",
    "SOURCE",
    "ONS open data, dataset geracao_usina_2_ho (Geracao por usina em base horaria): "
    "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/geracao_usina_2_ho/GERACAO_USINA-2_YYYY_MM.parquet "
    "(monthly from 2022; GERACAO_USINA-2_YYYY.parquet for 2021). History from 2021-01-01.",
]
NOTE_TITLES = {"UNITS", "TABS", "PLANT KEY", "STANDARD FUEL (column 'fuel')", "COMPLETENESS",
               "PRICES (sheets 'Prices', 'Prices monthly')", "SOURCE"}


def load_prices(path=PRICES_WB):
    """Daily CMO by subsystem (R$ and US$/MWh) from the SA prices workbook, or None if it is missing."""
    try:
        b = pd.read_excel(path, sheet_name="Brazil", index_col=0)
    except (FileNotFoundError, ValueError) as e:
        print(f"Prices: {os.path.basename(path)} not readable ({type(e).__name__}) - no price sheets this run")
        return None, None
    b.index = pd.to_datetime(b.index)
    b = b[b.index >= pd.Timestamp(START)].sort_index()
    cols = [f"{r} CMO (BRL/MWh)" for r in REGIONS] + [f"{r} CMO (USD/MWh)" for r in REGIONS] + ["BRL per USD (PTAX)"]
    daily = b[[c for c in cols if c in b.columns]].apply(pd.to_numeric, errors="coerce")
    daily = daily.dropna(how="all", subset=[c for c in daily.columns if "CMO" in c])
    daily.index.name = "date"
    monthly = daily.drop(columns=["BRL per USD (PTAX)"], errors="ignore").resample("MS").mean().round(2)
    monthly.insert(0, "Days priced", daily.iloc[:, 0].resample("MS").count())
    monthly = monthly[monthly["Days priced"] > 0]
    monthly.index.name = "month"
    return daily, monthly


def fetch(url):
    """Parquet at url as a DataFrame, or None when ONS hasn't published it."""
    r = requests.get(url, timeout=600)
    if r.status_code in (403, 404):
        return None
    r.raise_for_status()
    raw = pd.read_parquet(io.BytesIO(r.content))
    return raw[[c for c in READ_COLS if c in raw.columns]]


def plant_key(raw):
    ids = raw["id_ons"].astype("string").str.strip()
    name = raw["nom_usina"].astype(str).str.strip()
    return ids.where(ids.notna() & (ids != "") & (ids != "-"), "NAME:" + name)


def daily_by_plant(raw):
    """Hourly plant rows -> (MWh per day per plant for complete days, plant attributes)."""
    df = raw.copy()
    df["time"] = pd.to_datetime(df["din_instante"])
    df["key"] = plant_key(df)
    df["mw"] = pd.to_numeric(df["val_geracao"].astype(str), errors="coerce")
    df["day"] = df["time"].dt.normalize()
    hours = df.groupby("day")["time"].nunique()
    rows = df.groupby("day").size()
    complete = hours >= 24
    # newest days can have every hour but not every plant yet (same rule as the by-fuel pull)
    full = rows[complete].tail(30).median() if complete.any() else 0
    recent = pd.Timestamp(date.today() - timedelta(days=14))
    for d in reversed(list(rows.index)):
        if d < recent or (complete.get(d, False) and rows.get(d, 0) >= 0.9 * full):
            break
        complete[d] = False
    dropped = [d for d in rows.index if not complete.get(d, False)]
    if dropped:
        print(f"    dropped incomplete day(s): {', '.join(f'{d:%Y-%m-%d}' for d in dropped)}")
    keep = set(complete[complete].index)
    df = df[df["day"].isin(keep)]
    out = df.pivot_table(index="day", columns="key", values="mw", aggfunc="sum")
    out.index = out.index.date

    df["fuel"] = df["nom_tipocombustivel"].astype(str).str.strip().map(FUEL_MAP).fillna("Other")
    df["last_seen"] = df["time"]
    attrs = (df.sort_values("time").groupby("key")[[c for c in ATTRS if c in df.columns] + ["last_seen"]].last())
    return out, attrs


def months_to_fetch(have_dates, today, full):
    last = date(today.year, today.month, 1)
    months = pd.period_range(START, last, freq="M")
    if full or not have_dates:
        return list(months)
    have = set(have_dates)
    recent = set(pd.period_range(pd.Period(last, "M") - (REFRESH_MONTHS - 1), last, freq="M"))
    need = []
    for p in months:
        days = pd.date_range(p.start_time, min(p.end_time, pd.Timestamp(today - timedelta(days=1))), freq="D").date
        if p in recent or any(d not in have for d in days):
            need.append(p)
    return need


def load_existing(path):
    try:
        daily = pd.read_excel(path, sheet_name="Daily", index_col=0)
        plants = pd.read_excel(path, sheet_name="Plants", index_col=0)
    except (FileNotFoundError, ValueError) as e:
        print(f"No existing workbook to extend ({type(e).__name__}) - full history")
        return pd.DataFrame(), pd.DataFrame()
    daily.index = pd.to_datetime(daily.index).date
    daily.columns = daily.columns.astype(str)
    plants.index = plants.index.astype(str)
    return daily, plants


def summarise(daily, plants):
    """Monthly table and the Plants sheet with first/last day, last-12-month GWh / average MW and rank."""
    d = daily.copy()
    d.index = pd.to_datetime(d.index)
    monthly = d.resample("MS").sum(min_count=1)
    days = d.index.to_series().resample("MS").count()
    monthly.insert(0, "Days", days)
    monthly = monthly[monthly["Days"] > 0]   # no rows for months the workbook holds no days of
    # last 12 complete calendar months
    last_full = d.index.max().to_period("M")
    if d.index.max() != last_full.end_time.normalize():
        last_full -= 1
    p0 = max(last_full - 11, d.index.min().to_period("M"))   # up to 12 months; fewer while history is short
    window = d[(d.index >= p0.start_time) & (d.index <= last_full.end_time)]
    hours = len(window.index.unique()) * 24
    pl = plants.copy()
    pl["first_day"] = d.apply(lambda s: s.first_valid_index()).reindex(pl.index)
    pl["last_day"] = d.apply(lambda s: s.last_valid_index()).reindex(pl.index)
    gwh = (window.sum(min_count=1) / 1000).reindex(pl.index)
    pl[f"GWh_{p0}_to_{last_full}"] = gwh.round(1)
    pl["avg_MW_window"] = (gwh * 1000 / hours).round(1) if hours else None
    pl["rank_window"] = pl["avg_MW_window"].rank(ascending=False, method="first")
    pl = pl.sort_values(["rank_window", "nom_usina"], na_position="last")
    pl.index.name = "plant_key"
    monthly.index.name = "month"
    return monthly, pl, (p0, last_full)


def label(pl, key):
    n = str(pl.at[key, "nom_usina"]).strip()
    return f"{n} ({pl.at[key, 'id_subsistema']})"


def add_charts(path, daily, monthly, pl, window, prices=None, prices_m=None):
    wb = load_workbook(path)
    # 1) top 20 plants, last 12 months average MW, bars coloured by fuel
    top = pl.dropna(subset=["avg_MW_window"]).head(20)
    name = "Chart - Top plants"
    if name in wb.sheetnames:
        del wb[name]
    ws = wb.create_sheet(name, 1)
    ws.cell(row=1, column=1, value="Plant (subsystem)")
    ws.cell(row=1, column=2, value="Average MW")
    ws.cell(row=1, column=3, value="Fuel")
    for i, k in enumerate(top.index, start=2):
        ws.cell(row=i, column=1, value=label(pl, k))
        ws.cell(row=i, column=2, value=float(top.at[k, "avg_MW_window"]))
        ws.cell(row=i, column=3, value=str(top.at[k, "fuel"]))
    ws.column_dimensions["A"].width = 34
    ch = BarChart()
    ch.type = "bar"
    ch.gapWidth = 40
    n = len(top) + 1
    ch.add_data(Reference(ws, min_col=2, min_row=1, max_row=n), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=2, max_row=n))
    s = ch.series[0]
    s.graphicalProperties = GraphicalProperties(solidFill="5E5E5E", ln=LineProperties(noFill=True))
    for i, k in enumerate(top.index):
        s.dPt.append(DataPoint(idx=i, invertIfNegative=False,
                               spPr=GraphicalProperties(solidFill=xlsx_charts.fuel_colour(top.at[k, "fuel"], i),
                                                        ln=LineProperties(noFill=True))))
    p0, p1 = window
    span = p1.strftime('%b/%y') if p0 == p1 else f"{p0.strftime('%b/%y')}-{p1.strftime('%b/%y')}"
    ch.title = (f"Brazil top 20 plants by generation, {span} "
                f"(average MW; colour = fuel; ONS)")
    ch.x_axis.scaling.orientation = "maxMin"   # largest at the top
    ch.x_axis.tickLblSkip = 1   # every plant name
    ch.y_axis.title = "Average MW"
    ch.y_axis.number_format = "#,##0"
    ch.x_axis.delete = False
    ch.y_axis.delete = False
    ch.legend = None
    ch.graphical_properties = GraphicalProperties(ln=LineProperties(noFill=True))
    ch.plot_area.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))
    ch.width, ch.height = 28, 15
    xlsx_charts.tidy_layout(ch)
    ws.add_chart(ch, "E2")

    # 2) monthly average MW of the top 8 plants (the chart palette holds 8 series) (complete months only)
    t10 = list(top.index[:8])
    m = monthly[monthly["Days"] == monthly.index.days_in_month][t10]
    hrs = m.index.days_in_month * 24
    avg = m.div(hrs, axis=0)
    avg.columns = [label(pl, k) for k in t10]
    xlsx_charts.add_chart_sheet(path, avg, "Brazil top 8 plants: monthly generation (average MW; ONS)",
                                "Average MW", kind="line", sheet_name="Chart - Top 8 monthly", wb=wb)

    # 3) prices by subsystem: daily R$/MWh and monthly mean US$/MWh
    if prices is not None and not prices.empty:
        d = prices[[f"{r} CMO (BRL/MWh)" for r in REGIONS if f"{r} CMO (BRL/MWh)" in prices.columns]]
        d.columns = [c.split(" CMO")[0] for c in d.columns]
        xlsx_charts.add_chart_sheet(path, d, "Brazil daily power price by region: ONS CMO (R$/MWh)",
                                    "R$/MWh", kind="line", sheet_name="Chart - Prices daily", wb=wb)
        m = prices_m[[f"{r} CMO (USD/MWh)" for r in REGIONS if f"{r} CMO (USD/MWh)" in prices_m.columns]]
        m.columns = [c.split(" CMO")[0] for c in m.columns]
        xlsx_charts.add_chart_sheet(path, m, "Brazil monthly average power price by region: ONS CMO (US$/MWh)",
                                    "US$/MWh", kind="line", sheet_name="Chart - Prices monthly", wb=wb)
    xlsx_charts.save_atomic(wb, path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=DEFAULT_OUT, help="workbook to write (and extend)")
    ap.add_argument("--full", action="store_true", help="ignore the existing workbook and rebuild from 2021")
    ap.add_argument("--months", help="comma-separated YYYY-MM months to fetch (test run)")
    args = ap.parse_args()

    existing, plants = (pd.DataFrame(), pd.DataFrame()) if args.full else load_existing(args.out)
    today = date.today()
    if args.months:
        need = [pd.Period(x.strip(), "M") for x in args.months.split(",")]
    else:
        need = months_to_fetch(list(existing.index), today, args.full)
    print(f"Existing days: {len(existing):,}, plants: {existing.shape[1]:,}; "
          f"months to fetch: {[str(p) for p in need]}", flush=True)

    fresh, attrs_list, years_done = [], [], set()
    for p in need:
        y, m = p.year, p.month
        if y in years_done:
            continue
        print(f"  {p}: ", end="", flush=True)
        raw = fetch(MONTH_FILE.format(y=y, m=m))
        if raw is None:
            print("no monthly file - trying the yearly file", flush=True)
            raw = fetch(YEAR_FILE.format(y=y))
            if raw is None:
                print(f"    {y}: not published (yet)")
                continue
            years_done.add(y)
        print(f"{len(raw):,} rows", flush=True)
        d, a = daily_by_plant(raw)
        fresh.append(d)
        attrs_list.append(a)

    if fresh:
        new = pd.concat(fresh)
        new = new[~new.index.duplicated(keep="last")]
        new = new[[d >= START for d in new.index]]
        daily = pd.concat([existing.drop(index=new.index, errors="ignore"), new]) if not existing.empty else new
        # attributes as of each plant's latest hour (ONS renames plants over time; the newest name wins,
        # whatever order the files were read in)
        base = plants[[c for c in ATTRS + ["last_seen"] if c in plants.columns]] if not plants.empty else None
        allattrs = pd.concat([a for a in [base] + attrs_list if a is not None])
        allattrs["last_seen"] = pd.to_datetime(allattrs["last_seen"])
        allattrs.index = allattrs.index.astype(str).rename("key")
        plants = allattrs.reset_index().sort_values("last_seen").groupby("key").last()
    else:
        daily = existing
    if daily.empty:
        sys.exit("No ONS data")
    daily = daily.sort_index()
    daily.index = pd.to_datetime(daily.index)
    daily.index.name = "date"
    daily = daily.dropna(axis=1, how="all").round(1)
    plants = plants[[c for c in ATTRS + ["last_seen"] if c in plants.columns]].reindex(daily.columns)

    monthly, pl, window = summarise(daily, plants)
    daily = daily[[k for k in pl.index if k in daily.columns]]   # columns in rank order
    monthly = monthly[["Days"] + list(daily.columns)].round(1)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    prices, prices_m = load_prices()
    sheets = {"Plants": pl, "Daily": daily, "Monthly": monthly}
    if prices is not None:
        sheets.update({"Prices": prices, "Prices monthly": prices_m})
    xlsx_notes.write_workbook(args.out, sheets, NOTES, NOTE_TITLES)
    add_charts(args.out, daily, monthly, pl, window, prices, prices_m)
    if prices is not None:
        print(f"Prices: {len(prices):,} days {prices.index.min():%Y-%m-%d} to {prices.index.max():%Y-%m-%d}")

    gaps = pd.date_range(daily.index.min(), daily.index.max()).difference(daily.index)
    print(f"\nSaved {args.out}: {len(daily):,} days x {daily.shape[1]:,} plants, "
          f"{daily.index.min():%Y-%m-%d} to {daily.index.max():%Y-%m-%d}; {len(gaps)} missing day(s)"
          f"{': ' + ', '.join(f'{d:%Y-%m-%d}' for d in gaps[:20]) if len(gaps) else ''}")
    print("\nTop 10 plants (average MW over the last 12 complete months in the workbook):")
    print(pl.head(10)[["nom_usina", "fuel", "id_subsistema", "avg_MW_window"]].to_string())
    print("\nCheck: all plants summed, latest months (GWh):")
    print((monthly.drop(columns="Days").sum(axis=1) / 1000).round(0).tail(3).to_string())


if __name__ == "__main__":
    main()
