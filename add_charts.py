"""
Add native Excel charts to a pulled workbook (see CLAUDE.md: every xlsx
we pull carries charts of its data). Run by each scheduled workflow
right after its pull:

    python3 add_charts.py "output/Data and Chart Outputs/colombia_gas_demand_by_sector.xlsx"

A registry keyed by file name says what to chart. Each entry returns a
list of chart specs; each spec becomes its own sheet ("Chart", "Chart -
<name>") holding the plotted table and a native Excel chart, rebuilt on
every run. Storage/level series use the AGSI-style water-year chart.
Files not in the registry get a generic line chart of their first data
sheet's numeric columns, so nothing is left without a chart.
"""
import os
import re
import sys
import warnings

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import water_year_chart  # noqa: E402
import xlsx_charts  # noqa: E402

warnings.filterwarnings("ignore")


def read(path, sheet):
    df = pd.read_excel(path, sheet_name=sheet)
    return df.drop(columns=[c for c in df.columns if str(c).startswith("Unnamed")])


def by_date(df, col):
    df = df.copy()
    df[col] = pd.to_datetime(df[col].astype(str), errors="coerce")
    return df.dropna(subset=[col]).set_index(col).sort_index()


def cols(df, *names):
    return [c for c in names if c in df.columns]


def spec(name, df, title, units, kind="line", date_format="%Y-%m", line_cols=()):
    return {"name": name, "df": df, "title": title, "units": units, "kind": kind, "date_format": date_format,
            "line_cols": line_cols}


def daily(df, start=None):
    """Daily series charted from `start` (keeps native charts responsive)."""
    return df[df.index >= start] if start else df


def monthly_mean(df, start=None):
    """Long daily series -> monthly averages (daily stacks over years are unreadable)."""
    d = daily(df, start)
    return d.resample("MS").mean().dropna(how="all")


def weekly_mean(df, start=None):
    d = daily(df, start)
    return d.resample("W-MON", label="left", closed="left").mean().dropna(how="all")


UNIT_SUFFIX = re.compile(r"_(Mt|Bcm|GWh|MWh|MW|TWh|10k_units|10k_kW|kt)$")


def label_and_unit(col):
    m = UNIT_SUFFIX.search(str(col))
    unit = {"10k_units": "10,000 units", "10k_kW": "10,000 kW"}.get(m.group(1), m.group(1)) if m else ""
    label = UNIT_SUFFIX.sub("", str(col)).replace("_", " ")
    return label, unit


# ------------------------------------------------------------------ registry

def per_day(df):
    """Monthly totals (million m3 per month) -> monthly averages in million m3/day."""
    return df.div(df.index.days_in_month, axis=0)


AR_DOMESTIC = "Net domestic supply (injected into pipelines + direct)"
AR_WITH_IMPORTS = "Net domestic supply + imports (LNG, Bolivia, Chile)"


def argentina(p):
    """Argentina gas (ARGENTINA_GAS.py), all charts in mcm/d (monthly averages): demand + exports vs measured net
    supply and imports; gross production vs net injection; imports; exports by destination; daily supply."""
    sheets = pd.ExcelFile(p).sheet_names
    d = by_date(read(p, "National"), "date")
    d = d[cols(d, "produccion_gas_natural", "centrales_electricas", "industria", "residencial", "comercial",
               "entes_oficiales", "gnc")].apply(pd.to_numeric, errors="coerce")
    out = pd.DataFrame({"Power": d.get("centrales_electricas"), "Industry": d.get("industria"),
                        "Residential": d.get("residencial"),
                        "Commercial & public": d.get("comercial") + d.get("entes_oficiales"),
                        "Vehicle CNG": d.get("gnc")}, index=d.index).dropna(how="all")
    exports = by_date(read(p, "Exports by destination"), "date") if "Exports by destination" in sheets else None
    net = by_date(read(p, "Supply net"), "date") if "Supply net" in sheets else None
    check = by_date(read(p, "Balance check"), "date") if "Balance check" in sheets else None
    deliv = by_date(read(p, "Deliveries (ENARGAS)"), "date") if "Deliveries (ENARGAS)" in sheets else None
    if deliv is not None and "Tra | RTP" in deliv:
        # ENARGAS deliveries the sector series leaves out: small local utilities (end users, mostly homes and small
        # business) and TGS's Cerri processing plant (NGL extraction + fuel, i.e. system use, not end demand)
        sub = deliv[cols(deliv, "Dis | Subdistribuidor", "Tra | Subdistribuidor")].sum(axis=1, min_count=1)
        out["Sub-distributors (local utilities)"] = sub.reindex(out.index)
        out["Cerri processing plant (system use)"] = deliv["Tra | RTP"].reindex(out.index)
    elif check is not None and "Other_deliveries_subdistributors_Cerri" in check:
        out["Sub-distributors & Cerri plant"] = check["Other_deliveries_subdistributors_Cerri"].reindex(out.index)
    if exports is not None and "Total_exports" in exports:
        out["Exports"] = exports["Total_exports"].reindex(out.index)
    lines = ()
    if net is not None and "Net_domestic_supply" in net:
        # supply lines stacked: domestic, then domestic + imports, so the top line compares with the bars
        out[AR_DOMESTIC] = net["Net_domestic_supply"].reindex(out.index)
        out[AR_WITH_IMPORTS] = net["Total_net_supply"].reindex(out.index)
        lines = (AR_DOMESTIC, AR_WITH_IMPORTS)
        out = out.dropna(subset=[AR_WITH_IMPORTS])      # months with both sides measured
        title = "Argentina gas demand + exports vs net supply and imports"
    else:
        title = "Argentina gas demand by sector + exports"
    specs = [spec("Demand", per_day(out), title, "million m3/day (monthly average)", "stacked_bar", line_cols=lines)]
    if net is not None and "produccion_gas_natural" in d:
        g = pd.DataFrame({"Gross production (wellhead)": d["produccion_gas_natural"],
                          "Net domestic supply (pipelines + direct)": net.get("Net_domestic_supply"),
                          "Injected into pipelines (domestic basins)": net.get("Domestic_injection")})
        g = g.dropna(subset=["Gross production (wellhead)", "Injected into pipelines (domestic basins)"])
        specs.append(spec("Production", per_day(g), "Argentina gross gas production vs net injection",
                          "million m3/day (monthly average)", "line"))
    if net is not None:
        imp = net[cols(net, "LNG_Escobar", "LNG_BahiaBlanca", "Imports_Bolivia", "Imports_Chile")].rename(
            columns={"LNG_Escobar": "LNG Escobar", "LNG_BahiaBlanca": "LNG Bahia Blanca",
                     "Imports_Bolivia": "Bolivia (pipeline)", "Imports_Chile": "Chile (pipeline)"})
        imp = imp.dropna(how="all")
        imp = imp.loc[:, imp.fillna(0).ne(0).any()]
        if not imp.empty:
            specs.append(spec("Imports", per_day(imp), "Argentina gas imports (LNG and pipeline)",
                              "million m3/day (monthly average)", "stacked_bar"))
    if exports is not None:
        dest = exports.drop(columns=[c for c in exports.columns if c in ("Total_exports", "country")])
        dest = dest.loc[:, dest.fillna(0).ne(0).any()]   # destinations with any flow since the start date
        if not dest.empty:
            specs.append(spec("Exports", per_day(dest.rename(columns=lambda c: str(c).replace("_", " "))),
                              "Argentina gas exports by destination", "million m3/day (monthly average)",
                              "stacked_bar"))
    if "Supply daily" in sheets:
        s = by_date(read(p, "Supply daily"), "date")
        if "Domestic_injection_mcmd" in s:
            start = pd.Timestamp(year=s.index.max().year - (1 if s.index.max().month >= 5 else 2), month=5, day=1)
            day = pd.DataFrame({"Domestic injection": s["Domestic_injection_mcmd"],
                                "LNG (Escobar, Bahia Blanca)": s[cols(s, "LNG_Escobar_mcmd",
                                                                      "LNG_BahiaBlanca_mcmd")].sum(axis=1, min_count=1),
                                "Pipeline imports (Bolivia, Chile)": s[cols(s, "Imports_Bolivia_mcmd",
                                                                            "Imports_Chile_mcmd")].sum(axis=1, min_count=1)})
            day = daily(day.dropna(subset=["Domestic injection"]), start)
            if len(day) > 30:
                specs.append(spec("Supply daily", day, "Argentina daily gas supply: domestic injection + imports",
                                  "million m3/day", "stacked_area", date_format="%Y-%m-%d"))
    return specs


def brazil(p):
    d = by_date(read(p, "Demand by segment"), "date")
    out = [spec("Demand", d[cols(d, "Power_Generation", "Industrial", "Residential", "Commercial", "Automotive",
                                 "Cogeneration", "Other_incl_CNG")].rename(
                    columns={"Power_Generation": "Power generation", "Automotive": "Vehicle CNG",
                             "Other_incl_CNG": "Other"}),
                "Brazil gas demand by segment (MME, nothing newer published)", "million m3/day", "stacked_bar")]
    sheets = pd.ExcelFile(p).sheet_names
    if "Grid demand (ANP)" in sheets:   # pipeline-grid deliveries by consumer type, current (ANP)
        g = by_date(read(p, "Grid demand (ANP)"), "date")
        g = g[cols(g, "Power_Generation", "Distributors", "Refineries", "Fertiliser", "Other")].copy()
        part = g.drop(columns="Other").isna().any(axis=1)
        g.loc[part] = float("nan")              # months ANP reported only in part: an empty bar, not a partial stack
        g["Other"] = g["Other"].fillna(0.0)     # (keeps those rows, so the gap shows on the time axis)
        out.append(spec("Grid demand", g
                        .rename(columns={"Power_Generation": "Power generation", "Distributors": "Distributors (city gates)"}),
                        "Brazil gas delivered from the transport pipelines, by consumer (ANP)", "million m3/day",
                        "stacked_bar"))
    if "Supply (ANP)" in sheets:
        s = by_date(read(p, "Supply (ANP)"), "date")
        s = s[cols(s, "Domestic_Available", "Bolivia_Pipeline", "Argentina_Pipeline", "LNG_Implied")].dropna(how="any")
        out.append(spec("Supply", s.rename(columns={"Domestic_Available": "Domestic (available)",
                                                    "Bolivia_Pipeline": "Bolivia (pipeline)",
                                                    "Argentina_Pipeline": "Argentina (pipeline)",
                                                    "LNG_Implied": "LNG (imports less pipeline)"}),
                        "Brazil gas supply by source (ANP)", "million m3/day", "stacked_bar"))
    return out


def bolivia(p):
    d = by_date(read(p, "Demand by sector"), "Month")
    c = [x for x in d.columns if x.endswith("_mcm_per_day") and not x.startswith("Total")]
    specs = [spec("Demand", d[c].rename(columns=lambda x: x.replace("_mcm_per_day", "").replace("_", " ")),
                  "Bolivia gas demand by sector", "million m3/day", "stacked_bar")]
    try:
        pe = by_date(read(p, "Production and exports"), "Month")
    except ValueError:   # older workbook without the production / exports sheet
        return specs
    names = {"Exports_Brazil_mcm_per_day": "Exports to Brazil", "Exports_Argentina_mcm_per_day": "Exports to Argentina",
             "Exports_other_mcm_per_day": "Exports, other", "Domestic_market_mcm_per_day": "Domestic market",
             "Production_mcm_per_day": "Production"}
    bal = pe[cols(pe, *names)].rename(columns=names)
    # months where production and every use are published (INE's production / domestic tables lag the customs data)
    bal = bal[bal.notna().all(axis=1)]
    specs.append(spec("Production", bal, "Bolivia gas production vs exports + domestic demand", "million m3/day",
                      "stacked_bar", line_cols=("Production",)))
    exp = pe[cols(pe, "Exports_Brazil_mcm_per_day", "Exports_Argentina_mcm_per_day", "Exports_other_mcm_per_day")]
    specs.append(spec("Exports", exp.rename(columns=names).dropna(how="all"),
                      "Bolivia gas exports by destination (INE customs)", "million m3/day", "stacked_bar"))
    return specs


def peru(p):
    d = by_date(read(p, "Demand by sector"), "Month")
    names = {"Power": "Power", "Industrial": "Industrial", "Vehicle_CNG": "Vehicle CNG",
             "Residential_commercial": "Residential & commercial"}
    out = [spec("Demand", d[cols(d, *[f"{k}_mcm_per_day" for k in names])].rename(
        columns=lambda x: names[x.replace("_mcm_per_day", "")]), "Peru gas demand by sector", "million m3/day",
        "stacked_bar")]
    sheets = pd.ExcelFile(p).sheet_names
    if "Production by lot" in sheets:
        s = by_date(read(p, "Production by lot"), "Month")
        lots = {"Lot_88": "Camisea Lot 88", "Lot_56": "Camisea Lot 56", "Lot_57": "Lot 57 (Repsol)",
                "Aguaytia_31C": "Aguaytia 31C", "Northwest": "Northwest", "Other": "Other lots"}
        g = s[cols(s, *[f"{k}_mcm_per_day" for k in lots])].rename(columns=lambda x: lots[x.replace("_mcm_per_day", "")])
        g = g.loc[:, g.abs().sum() > 0]
        # demand lines stacked: domestic, then domestic + LNG exports, so the top line compares with production
        g["Domestic demand"] = d.get("Total_mcm_per_day")
        lines = ("Domestic demand",)
        if "LNG exports" in sheets:
            lng = by_date(read(p, "LNG exports"), "Month").get("LNG_exports_mcm_per_day")
            if lng is not None:
                g["Domestic demand + LNG exports"] = g["Domestic demand"] + lng.reindex(g.index).fillna(0)
                lines += ("Domestic demand + LNG exports",)
        out.append(spec("Supply", g.dropna(subset=[g.columns[0]]),
                        "Peru gas supply vs demand + LNG", "million m3/day",
                        "stacked_bar", line_cols=lines))
    return out


def uruguay(p):
    d = by_date(read(p, "Demand by sector"), "Month")
    c = [f"{x}_mcm_per_day" for x in ("Residential", "Commercial", "Industrial", "Power", "Energy_own_use")]
    return [spec("Demand", d[cols(d, *c)].rename(columns=lambda x: x.replace("_mcm_per_day", "").replace("_", " ")),
                 "Uruguay gas demand by sector", "million m3/day", "stacked_bar")]


def chile_imports(p):
    """Chile gas (CHILE_GAS_IMPORTS.py): imports by use / terminal region (CNE import workbook), with the monthly
    report's total for months after the workbook ends; domestic production (ENAP + CEOP)."""
    sheets = pd.ExcelFile(p).sheet_names
    d = by_date(read(p, "Gas imports"), "Month")
    total = d["Imports_mcm_per_day_approx"]
    if "Imports by use" in sheets:
        u = by_date(read(p, "Imports by use"), "Month")
        names = {"LNG_V_region_Quintero_mcm_per_day": "LNG - Quintero (central)",
                 "LNG_II_region_Mejillones_mcm_per_day": "LNG - Mejillones (north)",
                 "Pipeline_energy_RM_V_region_mcm_per_day": "Argentina pipeline - central (energy use)",
                 "Pipeline_energy_II_region_mcm_per_day": "Argentina pipeline - north (energy use)",
                 "Pipeline_energy_VIII_region_mcm_per_day": "Argentina pipeline - Biobio (energy use)",
                 "Pipeline_petrochemical_Magallanes_mcm_per_day": "Argentina pipeline - Magallanes (methanol)"}
        imp = u[cols(u, *names)].rename(columns=names).reindex(d.index)
        no_split = imp.isna().all(axis=1)
        imp["Total, monthly report (no split)"] = total.where(no_split)
        title = "Chile natural gas imports by use and entry region"
    else:
        imp = total.to_frame("Gas imports")
        title = "Chile natural gas imports (LNG + Argentina)"
    specs = [spec("Imports", imp, title, "million m3/day (monthly average)", "stacked_bar")]
    if "Domestic production" in sheets:
        q = by_date(read(p, "Domestic production"), "Month")
        q = q[["ENAP_mcm_per_day", "CEOP_mcm_per_day"]].rename(
            columns={"ENAP_mcm_per_day": "ENAP", "CEOP_mcm_per_day": "CEOP (private operators)"})
        specs.append(spec("Production", q, "Chile domestic gas production (Magallanes)", "million m3/day",
                          "stacked_bar"))
    return specs


def power_mix(d):
    """Ember generation-by-type sheet (GWh columns) -> chart frame with a fixed fuel order."""
    g = pd.DataFrame({"Hydro": d.get("Hydro_GWh"), "Gas": d.get("Gas_GWh"), "Wind": d.get("Wind_GWh"),
                      "Solar": d.get("Solar_GWh"), "Coal": d.get("Coal_GWh"), "Nuclear": d.get("Nuclear_GWh"),
                      "Other": d[cols(d, "Bioenergy_GWh", "Other Fossil_GWh", "Other Renewables_GWh")].sum(axis=1)})
    # every chart carries the full fuel list (zeros where a country has none) so each fuel keeps its colour
    return g.fillna(0)


# Standard layout for raw grid-operator generation workbooks (one per country):
#   sheet "Daily": date, Hydro_MWh, Gas_MWh, Wind_MWh, Solar_MWh, Coal_MWh, Nuclear_MWh, Oil_MWh,
#                  Bioenergy_MWh, Other_MWh, Total_MWh   (MWh per day; absent fuels may be omitted)
# Charted as monthly GWh with the same fuel order/colours as power_mix.
def complete_months(d, m, min_share=0.8):
    """Monthly totals m (resampled from d) restricted to months d actually covers: for a daily feed, months with at
    least min_share of their days present (a missing month or a 6-day stub is left out, not drawn as a zero / short
    bar); for a feed with monthly or annual rows, the months it has rows for."""
    rows = d.dropna(how="all")
    if rows.empty:
        return m.iloc[0:0]
    if len(rows) > 2 and rows.index.to_series().diff().median().days > 20:
        have = rows.index.to_period("M").to_timestamp()
        return m[m.index.isin(have)]
    n = rows.resample("MS").size()
    ok = n[n >= min_share * n.index.days_in_month].index
    return m[m.index.isin(ok)]


def power_daily(title, drop_partial=False):
    """drop_partial: leave out the month in progress (Europe's daily feeds run to yesterday, so the current month is
    always a short bar)."""
    def f(p):
        d = by_date(read(p, "Daily"), "date")
        d = d[[c for c in d.columns if str(c).endswith("_MWh") and c != "Total_MWh"]]
        m = complete_months(d, d.resample("MS").sum(min_count=1) / 1000)
        if drop_partial:
            last = d.dropna(how="all").index.max()
            if last < last + pd.offsets.MonthEnd(0):
                m = m[m.index < last.to_period("M").to_timestamp()]
        m = m[m.index >= "2021-01-01"].rename(columns=lambda c: c.replace("_MWh", "_GWh"))
        m = m.rename(columns={"Oil_GWh": "Other Fossil_GWh", "Other_GWh": "Other Renewables_GWh"})
        return [spec("Generation", power_mix(m), title, "GWh per month", "stacked_bar")]
    return f


CAPACITY_FUELS = ["Hydro", "Gas", "Wind", "Solar", "Coal", "Nuclear", "Oil", "Bioenergy", "Other"]


CAPACITY_GROUPS = ["Hydro", "Gas", "Wind", "Solar", "Oil", "Bioenergy", "Coal", "Nuclear & other"]


def capacity_groups(mw):
    """CAPACITY_FUELS columns -> the 8 fixed chart groups (same order and colours on every capacity chart, zero
    groups kept so colours never shift)."""
    mw = mw.apply(pd.to_numeric, errors="coerce").fillna(0)
    g = pd.DataFrame({k: mw[k] if k in mw else 0.0 for k in CAPACITY_GROUPS[:-1]}, index=mw.index)
    g["Nuclear & other"] = (mw["Nuclear"] if "Nuclear" in mw else 0.0) + (mw["Other"] if "Other" in mw else 0.0)
    return g


def power_capacity(title):
    """Standard capacity workbook: sheet "Monthly" with date (1st of month) and <Fuel>_MW columns for
    CAPACITY_FUELS plus Total_MW. Annual-only sources use one row per year dated 1 January."""
    def f(p):
        d = by_date(read(p, "Monthly"), "date")
        d = d[d.index >= "2021-01-01"]
        g = capacity_groups(pd.DataFrame({fuel: d.get(f"{fuel}_MW") for fuel in CAPACITY_FUELS}, index=d.index))
        g = g / 1000.0   # MW -> GW
        annual = len(d) > 1 and d.index.to_series().diff().median().days > 300
        return [spec("Capacity", g, title, "GW installed", "stacked_bar", "%Y" if annual else "%Y-%m")]
    return f


def _storage_sum(d):
    return d.get("Storage_MW", 0).fillna(0) + d.get("PumpedStorage_MW", 0).fillna(0)


def dk_capacity(p):
    """Denmark (europe/capacity/NORDIC_CAPACITY_MONTHLY.py): Energinet / Danish Energy Agency monthly capacity. Wind and solar by
    fuel; thermal plant is not split by fuel at source."""
    d = by_date(read(p, "Monthly"), "date")
    d = d[d.index >= "2021-01-01"]
    g = pd.DataFrame({"Wind": d.get("Wind_MW"), "Solar": d.get("Solar_MW"),
                      "Thermal (all fuels, not split at source)": d.get("Thermal_unsplit_MW")}) / 1000.0
    full = by_date(read(p, "Monthly"), "date")
    adds = pd.DataFrame({"Solar": full["Solar_MW"].diff(), "Wind": full["Wind_MW"].diff()})
    return [spec("Capacity", g, "Denmark installed capacity, start of month (Energinet)",
                 "GW installed", "stacked_bar"),
            spec("Net additions", adds[adds.index >= "2021-02-01"], "Denmark net capacity additions per month (Energinet)",
                 "MW per month", "stacked_bar")]


def no_capacity(p):
    """Norway (europe/capacity/NORDIC_CAPACITY_MONTHLY.py): NVE register rebuild, hydro / pumped storage / wind only."""
    d = by_date(read(p, "Monthly"), "date")
    full = d
    d = d[d.index >= "2021-01-01"]
    g = pd.DataFrame({"Hydro": d.get("Hydro_MW"), "Wind": d.get("Wind_MW"),
                      "Pumped storage": d.get("PumpedStorage_MW")}) / 1000.0
    adds = pd.DataFrame({"Hydro": full["Hydro_MW"].diff(), "Wind": full["Wind_MW"].diff()})
    return [spec("Capacity", g, "Norway installed capacity, start of month (NVE, rebuilt)",
                 "GW installed", "stacked_bar"),
            spec("Net additions", adds[adds.index >= "2021-02-01"], "Norway net capacity additions per month (NVE, rebuilt)",
                 "MW per month", "stacked_bar")]


def cee_capacity(title, quarterly=False, note=""):
    """Hungary / Czechia / Switzerland month-end capacity and Poland quarterly renewables (europe/capacity/CEE_CAPACITY_MONTHLY.py):
    stacked capacity by fuel (GW) plus net additions of solar and wind (MW per month, or per release for the quarterly Poland file)."""
    names = [("Nuclear", "Nuclear_MW"), ("Coal", "Coal_MW"), ("Oil", "Oil_MW"), ("Gas", "Gas_MW"), ("Hydro", "Hydro_MW"),
             ("Pumped storage", "PumpedStorage_MW"), ("Wind", "Wind_MW"), ("Solar", "Solar_MW"), ("Bioenergy", "Bioenergy_MW"),
             ("Storage", "Storage_MW"), ("Other", "Other_MW")]

    def f(p):
        full = by_date(read(p, "Quarterly" if quarterly else "Monthly"), "date")
        d = full[full.index >= "2021-01-01"]
        g = pd.DataFrame({n: d[c] for n, c in names if c in d and d[c].notna().any() and d[c].fillna(0).abs().sum() > 0}) / 1000.0
        adds = pd.DataFrame({"Solar": full["Solar_MW"].diff(), "Wind": full["Wind_MW"].diff()})
        if "solar_series_break" in full:   # Czech coverage break: not new build
            adds.loc[full["solar_series_break"].astype(str).str.lower().isin(["true", "1"]), "Solar"] = float("nan")
        unit = "per release (quarter)" if quarterly else "per month"
        return [spec("Capacity", g, title, "GW installed", "stacked_bar"),
                spec("Net additions", adds[adds.index >= "2021-02-01"].dropna(how="all"),
                     title.split(",")[0] + " net additions of solar and wind " + unit, "MW " + unit, "stacked_bar")]
    return f



def tr_capacity(p):
    """Turkey (europe/capacity/TURKEY_CAPACITY_MONTHLY.py): EPDK monthly sector reports, month-end capacity by source (licensed + unlicensed)."""
    full = by_date(read(p, "Monthly"), "date")
    d = full[full.index >= "2021-01-01"]
    coal = d.get("Coal_MW", 0).fillna(0) + d.get("Lignite_MW", 0).fillna(0)
    g = pd.DataFrame({"Hydro": d.get("Hydro_MW"), "Gas": d.get("Gas_MW"), "Wind": d.get("Wind_MW"), "Solar": d.get("Solar_MW"),
                      "Coal (imported, hard, lignite)": coal, "Oil": d.get("Oil_MW"), "Bioenergy": d.get("Bioenergy_MW"),
                      "Geothermal": d.get("Geothermal_MW")}) / 1000.0
    fc = full.copy()
    adds = pd.DataFrame({"Solar": fc["Solar_MW"].diff(), "Wind": fc["Wind_MW"].diff()})
    if "source_lag_months" in fc:   # a month taken from a revised (next-year) report next to one from its first release: not new build
        brk = fc["source_lag_months"] != fc["source_lag_months"].shift()
        adds[brk] = float("nan")
    return [spec("Capacity", g, "Turkey installed capacity, month-end (EPDK sector reports)", "GW installed", "stacked_bar"),
            spec("Net additions", adds[adds.index >= "2021-02-01"], "Turkey net capacity additions per month: solar and wind (EPDK; revision breaks left blank)",
                 "MW per month", "stacked_bar")]


def pt_capacity(p):
    """Portugal (europe/capacity/SWEIT_CAPACITY_MONTHLY.py): DGEG renewables fleet only (no thermal) - 31 December rows to 2023, monthly
    from January 2024; stacked capacity by renewable fuel and net additions of solar and wind for the monthly rows."""
    full = by_date(read(p, "Monthly"), "date")
    d = full[full.index >= "2021-01-01"]
    names = [("Hydro", "Hydro_MW"), ("Pumped storage", "PumpedStorage_MW"), ("Wind", "Wind_MW"), ("Solar", "Solar_MW"),
             ("Bioenergy", "Bioenergy_MW"), ("Other (geothermal)", "Other_MW")]
    g = pd.DataFrame({n: d[c] for n, c in names if c in d and d[c].notna().any()}) / 1000.0
    m = full[full.index >= "2024-01-01"]
    adds = pd.DataFrame({"Solar": m["Solar_MW"].diff(), "Wind": m["Wind_MW"].diff()}).dropna(how="all")
    out = [spec("Capacity", g, "Portugal renewable installed capacity (DGEG; 31 Dec to 2023, month-end from 2024; no thermal)",
                "GW installed", "stacked_bar")]
    if len(adds):
        out.append(spec("Net additions", adds, "Portugal net additions of solar and wind per month (DGEG)", "MW per month", "stacked_bar"))
    return out


def gb_capacity(p):
    """United Kingdom (europe/capacity/GB_IE_CAPACITY_MONTHLY.py): month-end capacity (solar = DESNZ ET 6.3, wind / bioenergy /
    storage = REPD rebuild), net additions, official quarterly renewables (ET 6.1) and DUKES 5.12 on 1 January (all fuels)."""
    out = []
    d = by_date(read(p, "Monthly"), "date")
    d = d[(d.index >= "2021-01-01") & d["Wind_MW"].notna()]   # months after the REPD cutoff have solar only
    g = pd.DataFrame({"Wind": d.get("Wind_MW"), "Solar": d.get("Solar_MW"), "Bioenergy": d.get("Bioenergy_MW"),
                      "Storage (batteries + pumped)": _storage_sum(d).where(d.get("Storage_MW").notna())}) / 1000.0
    out.append(spec("Capacity", g, "UK installed capacity, month-end: solar (DESNZ ET 6.3), others (REPD rebuild)",
                    "GW installed", "stacked_bar"))
    full = by_date(read(p, "Monthly"), "date")
    adds = pd.DataFrame({"Solar": full["Solar_MW"].diff(), "Wind": full["Wind_MW"].diff()})
    out.append(spec("Net additions", adds[adds.index >= "2021-02-01"], "UK net capacity additions per month: solar (DESNZ ET 6.3), wind (REPD)",
                    "MW per month", "stacked_bar"))
    try:
        q = by_date(read(p, "Quarterly_ET61"), "date")
        q = q[q.index >= "2015-01-01"]
        out.append(spec("Quarterly", pd.DataFrame({"Hydro": q.get("Hydro_MW"), "Wind": q.get("Wind_MW"), "Solar": q.get("Solar_MW"),
                                                    "Bioenergy": q.get("Bioenergy_MW")}) / 1000.0,
                        "UK renewable capacity at quarter end (DESNZ Energy Trends 6.1, quarterly)", "GW installed", "stacked_bar"))
    except Exception:  # noqa: BLE001
        pass
    try:
        a = by_date(read(p, "Annual_DUKES"), "date_1_Jan")
        a = a[a.index >= "2012-01-01"]
        ga = pd.DataFrame({"Gas": a.get("Gas_MW"), "Coal": a.get("Coal_MW"), "Nuclear": a.get("Nuclear_MW"), "Oil": a.get("Oil_MW"),
                           "Hydro": a.get("Hydro_MW"), "Wind": a.get("Wind_MW"), "Solar": a.get("Solar_MW"),
                           "Bioenergy": a.get("Bioenergy_MW"), "Storage (batteries + pumped)": _storage_sum(a),
                           "Other": a.get("Other_MW")}) / 1000.0
        out.append(spec("Annual", ga, "UK installed capacity on 1 January by fuel (DUKES 5.12 / 5.16)", "GW installed", "stacked_bar", "%Y"))
    except Exception:  # noqa: BLE001
        pass
    return out


def ie_capacity(p):
    """Ireland (europe/capacity/GB_IE_CAPACITY_MONTHLY.py): EirGrid monthly wind plus register rebuilds, net additions."""
    d = by_date(read(p, "Monthly"), "date")
    full = d
    d = d[(d.index >= "2021-01-01") & d["Wind_MW"].notna()]   # EirGrid posts the DSO wind part later than the TSO part
    g = pd.DataFrame({"Wind": d.get("Wind_MW"), "Solar": d.get("Solar_MW"), "Hydro": d.get("Hydro_MW"),
                      "Bioenergy": d.get("Bioenergy_MW"), "Storage (batteries + pumped)": _storage_sum(d)}) / 1000.0
    adds = pd.DataFrame({"Solar": full["Solar_MW"].diff(), "Wind": full["Wind_MW"].diff(), "Storage (batteries)": full["Storage_MW"].diff()})
    return [spec("Capacity", g, "Ireland installed capacity, month-end: wind (EirGrid), others (registers)",
                 "GW installed", "stacked_bar"),
            spec("Net additions", adds[adds.index >= "2021-02-01"], "Ireland net additions per month: wind (EirGrid), solar, batteries (registers)",
                 "MW per month", "stacked_bar")]


def honduras_power(p):
    """ODS daily mix (from 2026-06) plus ODS's monthly history by technology (thermal not split by fuel)."""
    out = power_daily("Honduras power generation by type (ODS)")(p)
    try:
        raw = pd.read_excel(p, sheet_name="Monthly_GWh")
        m = by_date(raw, raw.columns[0])   # month column (header may be blank)
    except Exception:  # noqa: BLE001
        return out
    g = pd.DataFrame({"Hydro": m.get("Hydro_GWh"), "Thermal (oil + coal)": m.get("Thermal_GWh"),
                      "Wind": m.get("Wind_GWh"), "Solar": m.get("Solar_GWh"), "Bioenergy": m.get("Bioenergy_GWh"),
                      "Geothermal": m.get("Other_GWh")}).fillna(0)
    out.append(spec("History", g[g.index >= "2021-01-01"], "Honduras monthly production by technology (ODS reports)",
                    "GWh per month", "stacked_bar"))
    return out


def nigeria_power(p):
    """NERC quarterly grid generation (hydro vs thermal/gas) in average GW; dates are quarter starts (mmm/yy)."""
    d = by_date(read(p, "Quarterly"), "date")
    g = pd.DataFrame({"Hydro": d.get("Hydro_GW"), "Gas": d.get("Gas_GW")}).dropna(how="all")
    g = g.reindex(pd.date_range(g.index.min(), g.index.max(), freq="QS"))   # a quarter with no report stays a blank gap
    return [spec("Generation", g, "Nigeria grid generation by source (NERC, quarterly average)", "GW (quarterly average)",
                 "stacked_bar", "%b/%y")]


def chile_power(p):
    d = by_date(read(p, "Generation by type"), "Month")
    return [spec("Generation", power_mix(d), "Chile power generation by type", "GWh per month", "stacked_bar")]


def sa_power(p):
    """One chart per country sheet of the Ember South America workbook."""
    out = []
    for sheet in pd.ExcelFile(p).sheet_names:
        if sheet.lower() in ("units", "notes") or sheet.startswith("Chart"):
            continue
        d = by_date(read(p, sheet), "Month")
        out.append(spec(sheet, power_mix(d), f"{sheet} power generation by type", "GWh per month", "stacked_bar"))
    return out


def ember_europe(p):
    """Ember fallback sheets for Europe (Ireland, Albania): generation by fuel per month (demand and net imports stay in the
    data columns for the master's balance)."""
    out = []
    for sheet in pd.ExcelFile(p).sheet_names:
        if sheet.lower() in ("units", "notes") or sheet.startswith("Chart"):
            continue
        d = by_date(read(p, sheet), "Month")
        d = d[[c for c in d.columns if c.endswith("_GWh") and c not in ("Total_GWh", "Demand_GWh", "NetImports_GWh")]]
        out.append(spec(sheet, power_mix(d), f"{sheet} power generation by type (Ember)", "GWh per month", "stacked_bar"))
    return out


def sa_power_annual(p):
    """EMBER_POWER_BY_TYPE.py --yearly: one chart per country sheet, GWh per year (countries Ember has no
    monthly data for)."""
    out = []
    for sheet in pd.ExcelFile(p).sheet_names:
        if sheet.lower() in ("units", "notes") or sheet.startswith("Chart"):
            continue
        d = read(p, sheet)
        d = d.set_index(pd.to_datetime(d["Year"].astype(int).astype(str) + "-01-01")).drop(columns="Year")
        out.append(spec(sheet, power_mix(d), f"{sheet} power generation by type (annual)", "GWh per year",
                        "stacked_bar", "%Y"))
    return out


def daily_demand(title):
    """'Demand' sheet (date + Demand_avg_MW / Demand_peak_MW): monthly average of the daily values."""
    def f(p):
        d = _sheet(p, "Demand", "date")
        if d.empty:
            return []
        c = cols(d, "Demand_avg_MW", "Demand_peak_MW")
        return [spec("Demand", monthly_mean(d[c], "2021-01-01").rename(
            columns={"Demand_avg_MW": "Average demand", "Demand_peak_MW": "Daily peak"}), title,
            "MW (monthly average of daily values)")]
    return f


def power_and_demand(gen_title, demand_title):
    """Standard Daily generation chart plus the Demand sheet chart."""
    return lambda p: power_daily(gen_title)(p) + daily_demand(demand_title)(p)


def singapore_usep(p):
    """EMC/NEMS Uniform Singapore Energy Price: monthly average of the daily average and daily max half-hour."""
    d = _sheet(p, "Daily", "date")
    c = cols(d, "USEP_avg_SGD_per_MWh", "USEP_max_SGD_per_MWh")
    return [spec("Prices", monthly_mean(d[c]).rename(columns={"USEP_avg_SGD_per_MWh": "Daily average",
                                                              "USEP_max_SGD_per_MWh": "Daily max half-hour"}),
                 "Singapore wholesale electricity price - USEP (EMC, monthly average)", "SGD/MWh")]


def india_iex(p):
    d = _sheet(p, "Daily", "date")
    c = cols(d, "MCP_avg_Rs_per_MWh", "MCP_max_Rs_per_MWh", "MCP_min_Rs_per_MWh")
    m = monthly_mean(d[c], "2021-01-01").rename(columns={"MCP_avg_Rs_per_MWh": "Daily average",
                                                         "MCP_max_Rs_per_MWh": "Daily max hour",
                                                         "MCP_min_Rs_per_MWh": "Daily min hour"})
    return [spec("Prices", m, "India IEX day-ahead market clearing price (monthly average)", "Rs/MWh")]


def cambodia_power(p):
    """CAMBODIA_EAC.py: annual generation by type, supply = domestic + imports by country, capacity (EAC)."""
    out = power_annual("Cambodia power generation by type (EAC, annual)")(p)
    d = by_date(read(p, "Daily"), "date")
    d = d[d.index >= "2010-01-01"]
    s = pd.DataFrame({"Domestic generation": d.get("Total_MWh"),
                      "Imports from Vietnam": d.get("Imports_Vietnam_MWh"),
                      "Imports from Thailand": d.get("Imports_Thailand_MWh"),
                      "Imports from Laos": d.get("Imports_Laos_MWh")}) / 1000
    out.append(spec("Supply", s, "Cambodia electricity supply: domestic generation and imports by country (EAC)",
                    "GWh per year", "stacked_bar", "%Y"))
    return out + power_capacity("Cambodia installed capacity by type (EAC, end of year)")(p)


def sri_lanka_reservoirs(p):
    d = _sheet(p, "Daily", "date")
    x = d["Total_storage_GWh"].dropna()
    med = x.rolling(15, center=True, min_periods=5).median()
    x = x[(x / med - 1).abs() <= 0.15]   # one-day keying errors in the PUCSL feed
    return [{"name": "Storage", "water_year": x.resample("D").interpolate(limit=31, limit_area="inside"),
             "title": "Sri Lanka major hydro reservoir storage (PUCSL / CEB, six reservoirs)", "units": "GWh",
             "y_decimals": 0}]


def pakistan_reservoirs(p):
    d = _sheet(p, "Daily", "date")
    out = []
    for dam, river in (("Tarbela", "Indus"), ("Mangla", "Jhelum")):
        col = f"{dam}_level_ft"
        if col in d and d[col].notna().sum() >= 2:   # limit=31: a long gap stays blank rather than a straight line
            out.append({"name": dam, "water_year": d[col].dropna().resample("D").interpolate(limit=31, limit_area="inside"),
                        "title": f"{dam} reservoir water level ({river}; WAPDA / IRSA)", "units": "ft above sea level",
                        "y_decimals": 0, "sheet": f"Water year - {dam}"})
    return out


def thailand_reservoirs(p):
    d = _sheet(p, "Daily", "date")
    x = d["Pct_full"].dropna()
    x = x[(x - x.rolling(7, center=True, min_periods=3).median()).abs() <= 3]   # one-dam volume typos in RID's feed
    return [{"name": "Storage", "water_year": x.resample("D").interpolate(), "y_decimals": 0,
             "title": "Thailand large-reservoir storage (RID, 35 dams)", "units": "% of normal storage"}]


def philippines_dams(p):
    """PAGASA 08:00 water levels (daily snapshot): water-year charts for the main hydro / water-supply dams."""
    d = _sheet(p, "Daily", "date")
    out = []
    for dam, what in (("Angat", "Metro Manila water supply and hydro"), ("San_Roque", "hydro, Agno river"),
                      ("Magat", "irrigation and hydro"), ("Pantabangan", "irrigation and hydro")):
        col = f"{dam}_m"
        if col in d and d[col].notna().sum() >= 2:
            out.append({"name": dam.replace("_", " "), "water_year": d[col].dropna().resample("D").interpolate(),
                        "title": f"{dam.replace('_', ' ')} dam water level ({what}; PAGASA)", "units": "m above sea level",
                        "y_decimals": 0, "sheet": f"Water year - {dam.replace('_', ' ')}"})
    return out


def thailand_power(p):
    out = power_daily("Thailand power generation by fuel (EPPO, whole system)")(p)
    k = _sheet(p, "Peak", "date")
    if not k.empty and "Peak_MW" in k:
        out.append(spec("Peak", k.loc[k.index >= "2015-01-01", ["Peak_MW"]].rename(columns={"Peak_MW": "Peak demand"}),
                        "Thailand monthly peak demand (EGAT system, EPPO)", "MW"))
    return out


def philippines_market(p):
    out = []
    d = _sheet(p, "Daily demand", "date")
    c = [f"{r}_demand_avg_MW" for r in ("Luzon", "Visayas", "Mindanao") if f"{r}_demand_avg_MW" in d]
    if c:
        out.append(spec("Demand", d[c].rename(columns=lambda x: x.split("_")[0]),
                        "Philippines WESM demand by grid (IEMOP, daily average)", "MW", "stacked_area", "%Y-%m-%d"))
    q = _sheet(p, "Daily prices", "date")
    if "Price_source" in q:   # final (settlement) prices only: IEMOP's provisional ones can be several times higher
        q = q[q["Price_source"].astype(str).str.lower() == "final"]
    c = [f"{r}_SMP_PHP_per_MWh" for r in ("Luzon", "Visayas", "Mindanao") if f"{r}_SMP_PHP_per_MWh" in q]
    if c:
        out.append(spec("Prices", q[c].apply(pd.to_numeric, errors="coerce").rename(columns=lambda x: x.split("_")[0]),
                        "Philippines WESM system marginal price by grid (IEMOP final prices, daily average)",
                        "PHP/MWh", "line", "%Y-%m-%d"))
    return out


def india_gas(p):
    """PPAC: monthly MMSCM -> mcm/d. Sector groups: Power, Fertiliser, CGD, Refinery & petrochemical, Other."""
    out = []
    d = _sheet(p, "Sectoral", "month")
    if not d.empty:
        d = d[d.index >= "2019-04-01"].apply(pd.to_numeric, errors="coerce")
        pick = lambda *k: d[[c for c in d.columns if any(x in str(c).lower() for x in k)  # noqa: E731
                             and "total" not in str(c).lower()]].sum(axis=1, min_count=1)
        g = pd.DataFrame({"Power": pick("power"), "Fertiliser": pick("fertili"), "City gas (CGD)": pick("cgd"),
                          "Refinery & petrochemical": pick("refiner", "petrochem")})
        known = [c for c in d.columns if any(x in str(c).lower() for x in ("power", "fertili", "cgd", "refiner",
                                                                          "petrochem", "total"))]
        g["Other"] = d[[c for c in d.columns if c not in known]].sum(axis=1, min_count=1)
        out.append(spec("Demand", _per_day(g), "India gas consumption by sector (PPAC)", "mcm/d, monthly average",
                        "stacked_bar"))
    b = _sheet(p, "Balance", "month")
    if not b.empty:
        b = b[b.index >= "2019-04-01"][cols(b, "Net_production", "LNG_imports")]
        out.append(spec("Supply", _per_day(b).rename(columns={"Net_production": "Domestic production (net)",
                                                              "LNG_imports": "LNG imports"}),
                        "India gas supply: domestic production and LNG imports (PPAC)", "mcm/d, monthly average",
                        "stacked_bar"))
    return out


MCM_PER_MMSCF = 0.0283168


def thailand_gas(p):
    """EPPO tables 3.1-1 / 3.2-2: monthly MMSCFD -> mcm/d. Supply by source, demand by sector."""
    out = []
    s = _sheet(p, "Supply", "date")
    if not s.empty:
        s = s[s.index >= "2015-01-01"].apply(pd.to_numeric, errors="coerce")
        g = pd.DataFrame({"Domestic (Gulf of Thailand, JDA)": s.get("Domestic_total"),
                          "Myanmar pipeline": s.get("Myanmar_pipeline"), "LNG": s.get("LNG")})
        out.append(spec("Supply", (g * MCM_PER_MMSCF).round(1), "Thailand gas supply: domestic, Myanmar pipeline and LNG "
                        "(EPPO / PTT)", "mcm/d, monthly average", "stacked_bar"))
    if not s.empty:
        # domestic production by field: the big fields on their own, the rest as 'Other fields'
        fields = [c for c in s.columns if c not in ("Domestic_total", "Yadana", "Yetagun", "Zawtika", "LNG",
                                                    "Imports_total", "Total", "Myanmar_pipeline")]
        big = ["Erawan", "Bongkot", "Bongkot_Tai", "Arthit", "Pailin", "JDA"]
        f = pd.DataFrame({c.replace("_", " "): s[c] for c in big if c in s})
        f["Other fields"] = s[[c for c in fields if c not in big]].sum(axis=1, min_count=1)
        out.append(spec("Production by field", (f * MCM_PER_MMSCF).round(1),
                        "Thailand gas production by field (EPPO / PTT)", "mcm/d, monthly average", "stacked_bar"))
    d = _sheet(p, "Demand", "date")
    if not d.empty:
        d = d[d.index >= "2015-01-01"].apply(pd.to_numeric, errors="coerce")
        g = pd.DataFrame({"Power": d.get("Power_total"), "Industry": d.get("Industry"),
                          "Gas separation plants": d.get("GSP"), "NGV": d.get("NGV")})
        out.append(spec("Demand", (g * MCM_PER_MMSCF).round(1), "Thailand gas consumption by sector (EPPO / PTT)",
                        "mcm/d, monthly average", "stacked_bar"))
    return out


def bangladesh_gas(p):
    """Petrobangla daily report: MMCFD -> mcm/d, monthly averages. Supply by source, distribution by sector."""
    out = []
    d = _sheet(p, "Daily", "date")
    if d.empty:
        return out
    d = d.apply(pd.to_numeric, errors="coerce") * MCM_PER_MMSCF
    out.append(spec("Supply", monthly_mean(pd.DataFrame({"Domestic - state companies": d.get("Prod_state"),
                                                          "Domestic - IOCs (Chevron, Tullow)": d.get("Prod_IOC"),
                                                          "Regasified LNG": d.get("RLNG")}), "2021-01-01").round(1),
                    "Bangladesh gas supply: domestic production and LNG (Petrobangla)", "mcm/d, monthly average",
                    "stacked_bar"))
    out.append(spec("Demand", monthly_mean(pd.DataFrame({"Power": d.get("Power_supply"),
                                                          "Fertiliser": d.get("Fertiliser_supply"),
                                                          "Industry, CNG, households and other": d.get("Others_supply")}),
                                           "2021-01-01").round(1),
                    "Bangladesh gas supplied by sector (Petrobangla)", "mcm/d, monthly average", "stacked_bar"))
    out.append(spec("Power gas", monthly_mean(pd.DataFrame({"Demanded by power plants": d.get("Power_demand"),
                                                             "Supplied to power plants": d.get("Power_supply")}),
                                              "2021-01-01").round(1),
                    "Bangladesh gas for power: demand vs supply (Petrobangla)", "mcm/d, monthly average"))
    return out


def india_npp_generation(p):
    d = _sheet(p, "Daily", "date")
    c = [x for x in ("Coal_MWh", "Gas_MWh", "Oil_MWh", "Nuclear_MWh", "Hydro_MWh") if x in d]
    m = d[c].resample("MS").sum(min_count=1) / 1000
    return [spec("Generation", m[m.index >= "2021-01-01"].rename(columns=lambda x: x.replace("_MWh", "")),
                 "India conventional generation by type (CEA daily report; excludes wind/solar)", "GWh per month",
                 "stacked_bar")]


def india_reservoirs(p):
    d = _sheet(p, "Daily", "date")
    x = d["Pct_of_FRL"].dropna()
    x = x[(x - x.rolling(7, center=True, min_periods=3).median()).abs() <= 5]   # one-day reporting glitches
    return [{"name": "Storage", "water_year": x.resample("D").interpolate(), "y_decimals": 0,
             "title": "India hydro reservoirs, energy content (CEA)", "units": "% of energy at full reservoir level"}]


def india_coal(p):
    """Days of coal at India's power plants (stock / 7-day average burn) against CEA's normative level in days,
    then the stock itself in million tonnes."""
    d = _sheet(p, "Daily", "date").apply(pd.to_numeric, errors="coerce")
    con = d["Consumption_kt"]
    con = con.mask(con > 1.6 * con.rolling(15, center=True, min_periods=5).median())   # a day reported twice (2 Oct 2025)
    burn = con.rolling(7, min_periods=1).mean()
    days = pd.DataFrame({"Days of coal (actual stock / 7-day average burn)": (d["Actual_stock_kt"] / burn).round(1),
                         "Normative stock, in days": (d["Normative_stock_kt"] / burn).round(1)})
    c = cols(d, "Actual_stock_kt", "Normative_stock_kt")
    return [spec("Days of coal", days, "India: days of coal at power plants (CEA daily coal stock report)", "days",
                 "line", "%Y-%m-%d"),
            spec("Coal stock", d[c].rename(columns={"Actual_stock_kt": "Actual stock", "Normative_stock_kt":
                                                    "Normative stock"}) / 1000,
                 "India coal stock at power plants (CEA)", "million tonnes", "line", "%Y-%m-%d")]


def malaysia_smp(p):
    d = _sheet(p, "Daily", "date")
    c = cols(d, "SMP_avg_RM_per_MWh", "SMP_max_RM_per_MWh")
    return [spec("Prices", monthly_mean(d[c]).rename(columns={"SMP_avg_RM_per_MWh": "Daily average",
                                                              "SMP_max_RM_per_MWh": "Daily max half-hour"}),
                 "Malaysia (Peninsular) system marginal price (Single Buyer, monthly average)", "RM/MWh")]


def colombia(p):
    d = by_date(read(p, "Demand by sector"), "Month")
    z = lambda *c: d[cols(d, *c)].sum(axis=1, min_count=1)  # noqa: E731
    g = pd.DataFrame({"Power": z("Power"), "Industrial (incl. oil sector)": z("Industrial", "Oil_sector"),
                      "Residential & commercial": z("Residential", "Commercial"),
                      "Refinery & petrochemical": z("Refinery", "Petrochemical"),
                      "Vehicle CNG & compressors": z("Vehicle_CNG", "Compressors")})
    mcm = 0.0283   # GBTU -> million m3 at 1,000 Btu/cf (same factor as the Supply sheet's mcm columns)
    out = [spec("Demand", g * mcm, "Colombia gas demand by sector", "mcm/d (1,000 Btu/cf)", "stacked_bar")]
    if "Supply by source" in pd.ExcelFile(p).sheet_names:
        s = by_date(read(p, "Supply by source"), "Month")
        sup = pd.DataFrame({"Cusiana/Cupiagua (Piedemonte)": s["Piedemonte_Cusiana_Cupiagua"],
                            "Guajira (Chuchupa/Ballena)": s["Guajira_Chuchupa_Ballena"],
                            "Canacol (VIM-5, VIM-21, Esperanza)": s["Canacol_VIM5_VIM21_Esperanza"],
                            "Other domestic fields": s["Other_fields"],
                            "LNG imports (SPEC Cartagena)": s["LNG_imports_SPEC"]})
        if s["Venezuela_imports"].notna().any():
            sup["Imports from Venezuela"] = s["Venezuela_imports"]
        sup["Total demand"] = d["Reported_total"].reindex(sup.index)
        out.append(spec("Supply", sup * mcm, "Colombia gas supply by source vs demand", "mcm/d (1,000 Btu/cf)",
                        "stacked_bar", line_cols=("Total demand",)))
    return out


MMBTU_PER_MCM = 36374.0   # MMBtu per million m3 at 1,030 Btu/cf (gross); used to show gas in mcm/d


def panama_gas(p):
    d = by_date(read(p, "Gas use"), "Month")
    g = pd.DataFrame({"Gas use, estimate (CND gas-fired MWh x 7.0 MMBtu/MWh)": d.get("Gas_use_MMBtu_per_day_est")})
    return [spec("Use", g / MMBTU_PER_MCM, "Panama LNG use for power (estimate from CND gas generation)",
                 "mcm/d (1,030 Btu/cf)", "stacked_bar")]


def ecuador(p):
    d = by_date(read(p, "Gas by use"), "Month")
    g = pd.DataFrame({"Power (Machala)": d.get("Power_MMBtu_per_day"),
                      "Industry (Bajo Alto LNG)": d.get("Industrial_LNG_MMBtu_per_day")})
    out = [spec("Use", g / MMBTU_PER_MCM, "Ecuador domestic gas (Amistad) by use", "mcm/d (1,030 Btu/cf)",
                "stacked_bar")]
    try:
        t = by_date(read(p, "Total demand"), "Month")
    except ValueError:  # workbook from before the total-demand sheet
        return out
    td = pd.DataFrame({"Domestic - power (Machala)": t.get("Domestic_power_MMBtu_per_day"),
                       "Domestic - industry (Bajo Alto LNG)": t.get("Domestic_industry_MMBtu_per_day"),
                       "Imports - power": t.get("Imports_power_MMBtu_per_day"),
                       "Imports - industry (LNG, customs)": t.get("Imports_industry_MMBtu_per_day")})
    td = td.loc[:, td.fillna(0).ne(0).any()]  # no imports for power so far: leave out an all-zero series
    out.append(spec("Total demand", td / MMBTU_PER_MCM, "Ecuador gas demand: domestic + imports",
                    "mcm/d (1,030 Btu/cf)", "stacked_bar"))
    return out


def el_salvador_gas(p):
    d = by_date(read(p, "Gas use"), "Month")
    g = pd.DataFrame({"Power (Energia del Pacifico, estimate)": d.get("Gas_use_MMBtu_per_day")})
    return [spec("Use", g / MMBTU_PER_MCM, "El Salvador gas use for power (estimate)", "mcm/d (1,030 Btu/cf)",
                 "stacked_bar")]


def trinidad(p):
    out = []
    u = read(p, "Utilization by sector")
    u = u[u["sector"].astype(str).str.upper() != "TOTAL"]
    w = u.pivot_table(index=pd.to_datetime(u["date"]), columns="sector", values="mmscfd", aggfunc="sum")
    pick = lambda pat: w[[c for c in w.columns if re.search(pat, c, re.I)]].sum(axis=1, min_count=1)  # noqa: E731
    g = pd.DataFrame({"LNG": pick(r"^LNG"), "Methanol": pick("methanol"), "Ammonia & derivatives": pick("ammonia|urea"),
                      "Power": pick("power")})
    g["Other"] = w.sum(axis=1) - g.sum(axis=1)
    out.append(spec("Use", g, "Trinidad & Tobago gas use by sector", "MMscf/d", "stacked_bar"))
    pr = read(p, "Production by company")
    pr = pr[pr["company"].astype(str).str.upper() != "TOTAL"].copy()
    pr["company"] = pr["company"].astype(str).str.strip().str.upper().replace(
        {"BHP": "PERENCO (ex-BHP/Woodside)", "WOODSIDE": "PERENCO (ex-BHP/Woodside)", "PEREN": "PERENCO (ex-BHP/Woodside)",
         "PERENCO": "PERENCO (ex-BHP/Woodside)"})
    pw = pr.pivot_table(index=pd.to_datetime(pr["date"]), columns="company", values="mmscfd", aggfunc="sum")
    out.append(spec("Production", pw, "Trinidad & Tobago gas production by company", "MMscf/d", "stacked_bar"))
    return out


def nigeria_nnpc(p):
    d = by_date(read(p, "Monthly"), "date")
    g = pd.DataFrame({"Gas production": d["gas_production_mmscfd"] / 1000, "Gas sales": d["gas_sales_mmscfd"] / 1000})
    out = [spec("Gas", g, "Nigeria gas production and sales (NNPC Ltd)", "Bcf/d", "line")]
    o = d[["crude_mmbopd", "condensate_mmbopd"]].dropna(how="all")
    if not o.empty:
        o = o.rename(columns={"crude_mmbopd": "Crude", "condensate_mmbopd": "Condensate"})
        out.append(spec("Oil", o, "Nigeria crude oil and condensate production (NNPC Ltd)", "mmb/d", "stacked_bar"))
    return out


def power_annual(title):
    """Standard 'Daily' layout holding one row per YEAR (Jamaica): annual GWh bars labelled by year."""
    def f(p):
        d = by_date(read(p, "Daily"), "date")
        y = d[[c for c in d.columns if str(c).endswith("_MWh") and c != "Total_MWh"]] / 1000
        y = y[y.index >= "2021-01-01"].rename(columns=lambda c: c.replace("_MWh", "_GWh"))
        y = y.rename(columns={"Oil_GWh": "Other Fossil_GWh", "Other_GWh": "Other Renewables_GWh"})
        return [spec("Generation", power_mix(y), title, "GWh per year", "stacked_bar", "%Y")]
    return f


def sarawak_energy(p):
    """SARAWAK_ENERGY_ASR.py: Sarawak Energy main-grid net generation by fuel, annual (company annual reports)."""
    d = by_date(read(p, "Annual by fuel"), "date")
    y = pd.DataFrame({"Hydro_GWh": d["Hydro (GWh)"], "Gas_GWh": d["Natural gas (GWh)"], "Coal_GWh": d["Coal (GWh)"],
                      "Other Fossil_GWh": d["Diesel (GWh)"].clip(lower=0)})
    return [spec("Generation", power_mix(y), "Sarawak Energy main-grid net generation by fuel (annual, Sarawak Energy reports)",
                 "GWh per year", "stacked_bar", "%Y")]


def paraguay_power(p):
    """PARAGUAY_POWER.py: Paraguay's 50% share of Itaipu + Yacyreta by month (standard 'Daily' layout, monthly
    rows), then where that energy went: Paraguay's own use vs the shares ceded to Brazil and Argentina."""
    out = power_daily("Paraguay power generation by type (ANDE / Itaipu / Yacyreta)")(p)
    try:
        e = by_date(read(p, "Exports"), "date")
    except Exception:  # noqa: BLE001
        return out
    e = e[e.index >= "2021-01-01"]
    g = pd.DataFrame({"Paraguay's own use (ANDE)": e.get("Paraguay_consumption_GWh"),
                      "Itaipu ceded to Brazil": e.get("Itaipu_to_Brazil_GWh"),
                      "Yacyreta ceded to Argentina": e.get("Yacyreta_to_Argentina_GWh"),
                      "Paraguay's 50% share of generation": e.get("Total_generation_share_GWh")})
    out.append(spec("Domestic vs exports", g, "Paraguay hydro: domestic use vs exports", "GWh per month",
                    "stacked_bar", line_cols=("Paraguay's 50% share of generation",)))
    return out


def jamaica_gas(p):
    d = by_date(read(p, "Gas use"), "Month")
    return [spec("Use", d[["Total_mcm_per_day"]].rename(columns={"Total_mcm_per_day": "Natural gas, all uses"}),
                 "Jamaica gas use (annual)", "million m3/day, annual average", "stacked_bar", "%Y")]


def gas_use(title, skip=r"^(Total|.*_terminal)_"):
    """Caribbean 'Gas use' sheets (Month + *_mcm_per_day columns): stack the parts, not the totals/groupings."""
    def f(p):
        d = by_date(read(p, "Gas use"), "Month")
        c = [x for x in d.columns if str(x).endswith("_mcm_per_day") and not re.match(skip, str(x))]
        return [spec("Use", d[c].rename(columns=lambda x: x.replace("_mcm_per_day", "").replace("_", " ")),
                     title, "million m3/day", "stacked_bar")]
    return f


def ireland_demand(p):
    d = by_date(read(p, "Data"), "date")
    s = d[cols(d, "PowerGen_GWh", "LDM_ex_PowerGen_GWh", "DM_GWh", "NDM_GWh")]
    names = {"PowerGen": "Power", "LDM_ex_PowerGen": "Large industry (ex power)", "DM": "Daily metered",
             "NDM": "Non-daily metered (homes, small business)"}
    return [spec("Demand", monthly_mean(s, "2021-01-01").rename(columns=lambda c: names.get(c.replace("_GWh", ""), c)),
                 "Ireland gas demand by sector (monthly average)", "GWh/day", "stacked_bar"),
            {"name": "Seasonal", "water_year": d["Total_ROI_GWh"], "title": "Ireland total gas demand", "units": "GWh/day"}]


def ireland_combined(p):
    names = {"PowerGen": "Power", "LDM_ex_PowerGen": "Large industry (ex power)", "DM": "Daily metered",
             "NDM": "Non-daily metered (homes, small business)"}
    d = by_date(read(p, "Demand"), "date")
    dem = d[cols(d, "PowerGen_GWh", "LDM_ex_PowerGen_GWh", "DM_GWh", "NDM_GWh")]
    s = by_date(read(p, "Supply"), "date")
    sup = s[cols(s, "Corrib_Production_GWh", "Inch_Production_GWh", "Moffat_Imports_GWh")]
    return [spec("Demand", monthly_mean(dem, "2021-01-01").rename(columns=lambda c: names.get(c.replace("_GWh", ""), c)),
                 "Ireland gas demand by sector (monthly average)", "GWh/day", "stacked_bar"),
            spec("Supply", monthly_mean(sup, "2021-01-01").rename(
                     columns={"Corrib_Production_GWh": "Corrib", "Inch_Production_GWh": "Inch",
                              "Moffat_Imports_GWh": "Moffat imports (UK)"}),
                 "Ireland gas supply by source (monthly average)", "GWh/day", "stacked_bar"),
            {"name": "Seasonal", "water_year": d["Total_ROI_GWh"], "title": "Ireland total gas demand", "units": "GWh/day"}]


def ireland_supply(p):
    d = by_date(read(p, "Data"), "date")
    s = d[cols(d, "Corrib_Production_GWh", "Inch_Production_GWh", "Moffat_Imports_GWh")]
    return [spec("Supply", monthly_mean(s, "2021-01-01").rename(columns=lambda c: c.replace("_GWh", "").replace("_", " ")),
                 "Ireland gas supply by source (monthly average)", "GWh/day", "stacked_bar")]


def ireland_gni(p):
    e = by_date(read(p, "Entry flows"), "date")
    c = by_date(read(p, "Consumption by sector"), "date")
    tidy = lambda c: c.replace("_GWh", "").replace("ROI_Power_Gen", "Power").replace("_", " ")  # noqa: E731
    return [spec("Entry flows", e[cols(e, "Bellanaboy_GWh", "Gormanston_GWh", "Moffat_GWh")].rename(columns=tidy),
                 "Ireland gas entry flows (GNI)", "GWh/day", "stacked_area", "%Y-%m-%d"),
            spec("Consumption", c[cols(c, "ROI_Power_Gen_GWh", "DM_GWh", "NDM_GWh")].rename(columns=tidy),
                 "Ireland gas consumption by market sector (GNI)", "GWh/day", "stacked_area", "%Y-%m-%d")]


def ireland_smartgrid(p):
    d = by_date(read(p, "Data"), "datetime")
    dd = weekly_mean(d, "2021-01-01")
    return [spec("Demand and wind", dd[cols(dd, "Demand_Actual_MW", "Wind_Actual_MW")].rename(
                     columns={"Demand_Actual_MW": "Demand", "Wind_Actual_MW": "Wind generation"}),
                 "Ireland electricity demand and wind (weekly average)", "MW", "line", "%Y-%m-%d"),
            spec("CO2 intensity", dd[cols(dd, "CO2_Intensity_gCO2_per_kWh")].rename(
                     columns={"CO2_Intensity_gCO2_per_kWh": "CO2 intensity"}),
                 "Ireland grid CO2 intensity (weekly average)", "gCO2/kWh", "line", "%Y-%m-%d")]


def mexico(p):
    d = by_date(read(p, "Data"), "date")
    w = weekly_mean(d[["Total_MWh"]]).rename(columns={"Total_MWh": "National demand"})
    return [spec("Demand", w, "Mexico national electricity demand (weekly average)", "MWh/day", "line", "%Y-%m-%d")]


def fuel_mix(title, units, drop=("Total", "Imports", "Renewables_Share", "share", "unknown")):
    def f(p):
        d = by_date(read(p, "Data"), "date")
        c = [x for x in d.columns if not any(k.lower() in str(x).lower() for k in drop) and pd.api.types.is_numeric_dtype(d[x])]
        m = d[c].rename(columns=lambda x: str(x).replace("_MW", "").replace("_", " "))
        if (m.index.max() - m.index.min()).days > 400:
            return [spec("Mix", monthly_mean(m), f"{title} (monthly average)", units, "stacked_bar")]
        return [spec("Mix", m, title, units, "stacked_area", "%Y-%m-%d")]
    return f


def puertorico(p):
    d = by_date(read(p, "By fuel type"), "period")
    names = {"NG": "Natural gas", "RFO": "Residual fuel oil", "DFO": "Distillate oil", "COL": "Coal", "SUN": "Solar",
             "HYC": "Hydro", "WND": "Wind", "LFG": "Landfill gas", "BIO": "Biomass"}
    c = [x for x in d.columns if pd.api.types.is_numeric_dtype(d[x]) and not re.search(r"total|all", str(x), re.I)]
    return [spec("By fuel", d[c].rename(columns=lambda x: names.get(x, x)), "Puerto Rico generation by fuel",
                 "GWh per month", "stacked_bar")]


def china_nbs(p):
    d = read(p, "Data")
    dc = next(c for c in d.columns if "month" in str(c).lower() or "date" in str(c).lower())
    d = by_date(d, dc)
    gen = [c for c in d.columns if str(c).endswith("_Generation_GWh") and not str(c).startswith("Total")]
    out = []
    if gen:
        out.append(spec("Generation", d[gen].rename(columns=lambda c: c.replace("_Generation_GWh", "")),
                        "China power generation by source (NBS)", "GWh per month", "stacked_bar"))
    for c in [c for c in d.columns if c not in gen and pd.api.types.is_numeric_dtype(d[c])]:
        label, unit = label_and_unit(c)
        out.append(spec(label, d[[c]].rename(columns={c: label}), f"China {label.lower()} (NBS)",
                        f"{unit} per month" if unit else "per month", "line"))
    return out


def china_nbs_series(p, who="NBS"):
    """China NBS workbooks: the pull writes a 'Series' sheet (column, label, unit, chart, kind); one chart per group.
    who: publisher shown in the chart title (NBS; NDRC for the gas bulletin workbook)."""
    d = read(p, "Data")
    d = by_date(d, d.columns[0])
    s = pd.read_excel(p, sheet_name="Series", index_col=0)
    out, used = [], set()
    for group in dict.fromkeys(s["chart"].dropna()):
        rows = s[s["chart"] == group]
        c = [x for x in rows.index if x in d.columns and d[x].notna().any()]
        if str(group).strip() and c:
            name = re.sub(r"[\\/*?:\[\]]", "-", str(group))[:23]   # sheet = "Chart - " + name, max 31 chars
            name = name if name not in used else f"{name[:20]} {len(used)}"
            used.add(name)
            out.append(spec(name, d[c].rename(columns=rows["label"].to_dict()),
                            f"China {group} ({who})", rows["unit"].iloc[0], rows["kind"].iloc[0]))
    return out


def china_fx_usd(p):
    """Yuan per US dollar (Fed H.10 noon buying rates, asia/CHINA_FX_USD.py), daily since 2021."""
    d = by_date(read(p, "Data"), "date")
    return [spec("Daily", daily(d[["CNY_per_USD"]].rename(columns={"CNY_per_USD": "Yuan per US$ (Fed H.10)"}).dropna(), "2021-01-01"),
                 "China yuan per US dollar (Federal Reserve H.10, daily)", "CNY per US$", "line", "%b/%y")]


def giignl(p):
    d = read(p, "Data")
    d = d.set_index(pd.to_datetime(d["report_year"].astype(int).astype(str) + "-01-01"))
    exporters = [c for c in d.columns if c.endswith("_Total_MT") and "Basin" not in c and "Middle East" not in c]
    top = d[exporters].mean().sort_values(ascending=False).index[:7]
    t = d[top].rename(columns=lambda c: c.replace("_Total_MT", ""))
    return [spec("Exports", t, "LNG exports by country (GIIGNL)", "million tonnes per year", "stacked_bar", "%Y")]


def south_africa(p):
    return fuel_mix("South Africa generation mix (Eskom)", "MW (daily mean)")(p)


def brent_wti(p):
    """Brent and WTI spot (americas/BRENT_WTI_DAILY.py): daily since 2015, Brent monthly mean full history, Brent-WTI spread."""
    d = by_date(read(p, "Data"), "date")
    d = d[["Brent_USD_per_bbl", "WTI_USD_per_bbl", "Brent_less_WTI"]].apply(pd.to_numeric, errors="coerce")
    px = d[["Brent_USD_per_bbl", "WTI_USD_per_bbl"]].rename(columns={"Brent_USD_per_bbl": "Brent", "WTI_USD_per_bbl": "WTI"})
    return [spec("Daily", daily(px, "2015-01-01"), "Brent and WTI crude oil spot prices (daily)", "USD/bbl"),
            spec("Brent monthly", monthly_mean(px[["Brent"]].dropna()), "Brent crude oil spot price (monthly average, since 1987)", "USD/bbl"),
            spec("Spread", daily(d[["Brent_less_WTI"]].rename(columns={"Brent_less_WTI": "Brent less WTI"}).dropna(), "2015-01-01"),
                 "Brent-WTI spread (daily)", "USD/bbl")]


def brent_forward_curve(p):
    """Brent forward curve (americas/BRENT_FORWARD_CURVE.py): latest curve vs earlier dates, Dec-contract history, calendar spreads."""
    snap = by_date(read(p, "Snapshots"), "contract_month").apply(pd.to_numeric, errors="coerce")
    cur = by_date(read(p, "Curve"), "trade_date").apply(pd.to_numeric, errors="coerce")
    sp = by_date(read(p, "Spreads"), "trade_date").apply(pd.to_numeric, errors="coerce")
    out = [spec("Curve now vs earlier", snap[snap.index <= "2033-12-31"].dropna(how="all"),
                "Brent forward curve by contract month: latest vs 1, 3, 6, 12 months earlier (contracts listed today)", "USD/bbl")]
    m1 = cur[cur.index >= cur.index.max() - pd.DateOffset(months=12)]
    firsts = m1.groupby(m1.index.to_period("M")).head(1)
    hist = pd.concat([firsts, cur.tail(1)]).T
    hist.columns = [d.strftime("%d-%b-%y") for d in pd.concat([firsts, cur.tail(1)]).index]
    hist.index = pd.to_datetime([f"{c}-01" for c in hist.index])
    hist = hist[hist.index <= "2027-12-31"]
    out.append(spec("Monthly curves", hist, "Brent forward curve: first trade date of each month, last 12 months, and latest (bold = latest)", "USD/bbl"))
    decs = cur[[c for c in cur.columns if str(c).endswith("-12")]].dropna(how="all")
    decs.columns = [pd.Timestamp(f"{c}-01").strftime("Dec %Y") for c in decs.columns]
    out.append(spec("Dec contracts", decs, "Brent December futures by contract year (daily close, BZ)", "USD/bbl"))
    sp = sp.dropna(how="all", axis=1)
    if len(sp):
        out.append(spec("Spreads", sp, "Brent calendar spreads (positive = backwardation)", "USD/bbl"))
    return out


def ttf_forward_curve(p):
    """Dutch TTF (americas/TTF_FORWARD_CURVE.py): front-month monthly mean since 2021, forward curve now vs earlier, daily front month."""
    fm = by_date(read(p, "Front month"), "trade_date")
    out = [spec("Front month monthly", monthly_mean(fm[[FRONT]].rename(columns={FRONT: "TTF front month (monthly average)"}), "2021-01-01"),
                "Dutch TTF natural gas, front-month futures (monthly average)", "EUR/MWh", "line", "%b/%y"),
           spec("Front month daily", daily(fm[[FRONT]].rename(columns={FRONT: "TTF front month"}), "2025-01-01"),
                "Dutch TTF natural gas, front-month futures (daily)", "EUR/MWh", "line", "%b/%y")]
    try:
        snap = by_date(read(p, "Snapshots"), "contract_month").apply(pd.to_numeric, errors="coerce")
        if len(snap.dropna(how="all")):
            out.append(spec("Curve now vs earlier", snap.dropna(how="all"),
                            "Dutch TTF forward curve by contract month: latest vs 1, 3, 6, 12 months earlier", "EUR/MWh", "line", "%b/%y"))
    except Exception:   # noqa: BLE001
        pass
    return out


FRONT = "TTF_front_EUR_per_MWh"


def jkm_forward_curve(p):
    """JKM LNG (americas/JKM_FORWARD_CURVE.py): front-month monthly mean since 2021, forward curve now vs earlier, daily front month."""
    col = "JKM_front_USD_per_MMBtu"
    fm = by_date(read(p, "Front month"), "trade_date")
    out = [spec("Front month monthly", monthly_mean(fm[[col]].rename(columns={col: "JKM front month (monthly average)"}), "2021-01-01"),
                "JKM LNG, front-month futures (monthly average)", "USD/MMBtu", "line", "%b/%y"),
           spec("Front month daily", daily(fm[[col]].rename(columns={col: "JKM front month"}), "2025-01-01"),
                "JKM LNG, front-month futures (daily)", "USD/MMBtu", "line", "%b/%y")]
    try:
        snap = by_date(read(p, "Snapshots"), "contract_month").apply(pd.to_numeric, errors="coerce")
        if len(snap.dropna(how="all")):
            out.append(spec("Curve now vs earlier", snap.dropna(how="all"),
                            "JKM LNG forward curve by contract month: latest vs 1, 3, 6, 12 months earlier", "USD/MMBtu", "line", "%b/%y"))
    except Exception:   # noqa: BLE001
        pass
    return out


def fx_eur_brl_usd(p):
    """EUR, BRL and USD exchange rates (Fed H.10, americas/FX_EUR_BRL_USD.py)."""
    d = by_date(read(p, "Data"), "date")
    return [spec("Reais per euro", daily(d[["BRL_per_EUR"]].rename(columns={"BRL_per_EUR": "BRL per EUR (H.10 cross)"}).dropna(), "2021-01-01"),
                 "Brazilian reais per euro (Federal Reserve H.10 cross, daily)", "BRL per EUR", "line", "%b/%y"),
            spec("Reais per dollar", daily(d[["BRL_per_USD"]].rename(columns={"BRL_per_USD": "BRL per USD (H.10)"}).dropna(), "2021-01-01"),
                 "Brazilian reais per US dollar (Federal Reserve H.10, daily)", "BRL per USD", "line", "%b/%y")]


def henry_hub(p):
    raw = by_date(read(p, "Data"), "date")
    cols = [c for c in ("Henry_Hub_USD_per_MMBtu", "Henry_Hub_front_month_USD_per_MMBtu") if c in raw.columns]
    d = raw[cols].rename(columns={"Henry_Hub_USD_per_MMBtu": "Henry Hub spot",
                                  "Henry_Hub_front_month_USD_per_MMBtu": "Front-month futures (NG=F)"})
    return [spec("Daily", daily(d, "2021-01-01"), "Henry Hub natural gas spot price and front-month futures (daily)", "USD/MMBtu"),
            spec("Monthly", monthly_mean(d), "Henry Hub natural gas spot price and front-month futures (monthly average)", "USD/MMBtu")]


def gas_burn(label, basis):
    """Spec builder for <label> gas burn for power (Bcf/d): daily 7-day average since 2025, monthly average, heat rate."""
    def build(p):
        d = by_date(read(p, "Daily"), "date")
        m = by_date(read(p, "Monthly"), "month")
        d7 = d[["Gas_burn_Bcf_per_day_7d_avg"]].rename(columns={"Gas_burn_Bcf_per_day_7d_avg": f"{label} gas burn, 7-day average"})
        mm = m[["Gas_burn_Bcf_per_day", "Gas_burn_Bcf_per_day_prior_year"]].rename(
            columns={"Gas_burn_Bcf_per_day": "Bcf/d", "Gas_burn_Bcf_per_day_prior_year": "Prior year"}).dropna(subset=["Bcf/d"])
        hr = m[["Heat_rate_used_MMBtu_per_MWh"]].rename(columns={"Heat_rate_used_MMBtu_per_MWh": "Heat rate (EIA-923 calibrated, else prior year)"})
        return [spec(f"{label} gas burn", mm, f"{label} gas burn for power (monthly average, estimated from {basis} and an EIA-923 heat rate)",
                     "Bcf/d", "line", "%b/%y"),
                spec("Daily", daily(d7, "2025-01-01").dropna(how="all"), f"{label} gas burn for power (daily, 7-day average)", "Bcf/d",
                     "line", "%b/%y"),
                spec("Heat rate", hr.dropna(), f"{label} gas-fired heat rate (MMBtu of gas per MWh reported by {label})", "MMBtu/MWh",
                     "line", "%b/%y")]
    return build


miso_gas_burn = gas_burn("MISO", "MISO gas MWh")
ercot_gas_burn = gas_burn("ERCOT", "ERCOT gas MWh (EIA-930)")


def miso_ercot_gas_burn(p, start="2023-01-01"):
    """Combined chart for the North America 'Dashboard - Power': monthly gas burn for power (Bcf/d), MISO and ERCOT.
    p is either workbook (the other is looked up next to it)."""
    import os
    folder = os.path.dirname(p)
    cols_ = {}
    for label, fname in (("MISO", "miso_gas_burn_daily.xlsx"), ("ERCOT", "ercot_gas_burn_daily.xlsx")):
        f = os.path.join(folder, fname)
        if os.path.exists(f):
            m = by_date(read(f, "Monthly"), "month")["Gas_burn_Bcf_per_day"].dropna()
            cols_[label] = m[m.index >= start]
    df = pd.DataFrame(cols_)
    return [spec("MISO and ERCOT gas burn", df, "MISO and ERCOT gas burn for power (monthly average, estimated from grid gas MWh x EIA-923 heat rate)",
                 "Bcf/d", "line", "%b/%y")]


def _sheet(p, name, date_col):
    try:
        return by_date(read(p, name), date_col)
    except ValueError:   # sheet not in this workbook
        return pd.DataFrame()


def _full_years(d):
    return d[d["Coverage"].astype(str).eq("Full year")] if "Coverage" in d else d


def singapore_power(p):
    out = []
    d = _sheet(p, "Daily demand", "Date")
    if not d.empty:
        dm = monthly_mean(d[cols(d, "System_Demand_Avg_MW", "System_Demand_Peak_MW")], "2021-01-01")
        out.append(spec("Demand", dm.rename(columns={"System_Demand_Avg_MW": "Average system demand",
                                                     "System_Demand_Peak_MW": "Daily peak"}),
                        "Singapore electricity system demand (monthly average of daily values)", "MW"))
    g = _sheet(p, "Daily generation by type", "Date")
    if not g.empty:
        gc = [c for c in g.columns if str(c).endswith("_GWh") and not str(c).startswith("Total")]
        out.append(spec("Generation", monthly_mean(g[gc].clip(lower=0), "2021-01-01").rename(
                            columns=lambda c: c.replace("_GWh", "").replace("_", " ")),
                        "Singapore metered generation by plant type (monthly average)", "GWh/day", "stacked_bar"))
    m = _sheet(p, "Monthly generation", "Month")
    if not m.empty:
        out.append(spec("Monthly generation", m.loc[m.index >= "2015-01-01", ["Electricity_Generation_GWh"]].rename(
                            columns={"Electricity_Generation_GWh": "Electricity generation"}),
                        "Singapore electricity generation (SingStat/EMA)", "GWh per month"))
    c = _full_years(_sheet(p, "Annual consumption", "Year"))
    if not c.empty:
        cc = [x for x in c.columns if str(x).endswith("_GWh") and not str(x).startswith("Total")]
        out.append(spec("Consumption", c[cc].rename(columns=lambda x: x.replace("_GWh", "").replace("_", " ")),
                        "Singapore electricity consumption by sector", "GWh per year", "stacked_bar", "%Y"))
    f = _full_years(_sheet(p, "Annual fuel mix", "Year"))
    if not f.empty:
        fc = [x for x in f.columns if str(x).endswith("_pct")]
        out.append(spec("Fuel mix", f[fc].rename(columns=lambda x: x.replace("_pct", "").replace("_", " ")),
                        "Singapore fuel mix for electricity generation", "% of generation", "stacked_bar", "%Y"))
    return out


def singapore_gas(p):
    out = []
    d = _full_years(_sheet(p, "Annual demand by sector", "Year"))
    if not d.empty:
        dc = cols(d, "Power_generation_TJ", "Industrial_TJ", "Commerce_Services_TJ", "Households_TJ", "Transport_TJ",
                  "Others_TJ")
        out.append(spec("Demand", (d[dc] / 1000).rename(columns=lambda x: x.replace("_TJ", "").replace("_", " ")),
                        "Singapore natural gas demand by sector", "PJ per year", "stacked_bar", "%Y"))
    i = _sheet(p, "Annual imports", "Year")
    if not i.empty:
        out.append(spec("Imports", (i[cols(i, "Pipeline_TJ", "LNG_TJ")] / 1000).rename(
                            columns={"Pipeline_TJ": "Pipeline gas", "LNG_TJ": "LNG"}),
                        "Singapore natural gas imports, pipeline vs LNG", "PJ per year", "stacked_bar", "%Y"))
    e = _sheet(p, "Power burn monthly (est)", "Month")
    if not e.empty:
        out.append(spec("Power burn", e[["Gas_for_power_mcm_per_day_est"]].rename(
                            columns={"Gas_for_power_mcm_per_day_est": "Gas for power (estimate)"}),
                        "Singapore gas burn for power, estimated from metered CCGT generation",
                        "mcm/day (approx)"))
    dd = _sheet(p, "Power burn daily (est)", "date")
    if not dd.empty:
        x = dd["Gas_for_power_mcm_per_day_est"]
        out.append(spec("Power burn daily", pd.DataFrame({"Daily (estimate)": x,
                                                           "7-day average": x.rolling(7, min_periods=4).mean().round(2)}),
                        "Singapore gas burn for power, daily, estimated from metered CCGT generation",
                        "mcm/day (approx)"))
    t = _sheet(p, "Town gas quarterly", "Quarter_start")
    if not t.empty:
        out.append(spec("Town gas", t.loc[t.index >= "2015-01-01", cols(t, "Domestic_GWh", "Non_domestic_GWh")].rename(
                            columns={"Domestic_GWh": "Domestic", "Non_domestic_GWh": "Non-domestic"}),
                        "Singapore town gas sales", "GWh per quarter", "stacked_bar"))
    return out


def brazil_hydro(p):
    d = by_date(read(p, "Daily"), "date")
    areas = [("SIN", "Brazil reservoirs, SIN (national)"),
             ("SE_CO", "Brazil reservoirs, SE/CO"),
             ("S", "Brazil reservoirs, South"),
             ("NE", "Brazil reservoirs, Northeast"),
             ("N", "Brazil reservoirs, North")]
    return [{"name": a, "water_year": d[f"{a}_pct"], "title": t, "units": "% full",
             "sheet": f"Water year - {a.replace('_', '-')}"} for a, t in areas if f"{a}_pct" in d]


def _cum_since_oct(x):
    """Daily rain (mm) -> cumulative mm since 1 October of each water year. A water year's cumulative stops at its first
    missing day (a gap would understate it); days after the last published day are simply absent."""
    last = x.last_valid_index()
    if last is None:
        return x.iloc[0:0]
    x = x.loc[:last]
    full = x.reindex(pd.date_range(x.index.min(), last, freq="D"))
    wy = pd.Series([d.year if d.month >= 10 else d.year - 1 for d in full.index], index=full.index)
    out = full.groupby(wy).cumsum()
    gap = full.isna().groupby(wy).cummax()
    return out.where(~gap).dropna()


def south_america_rainfall(p):
    """NASA POWER daily rain at one point per hydro catchment (south_america/RAINFALL_NASA_POWER.py): one AGSI-style
    Oct-Sep water-year chart per point of CUMULATIVE rainfall since 1 October (5-year band, 5-year average, previous and
    current water year)."""
    d = by_date(read(p, "Daily"), "date")
    pts = read(p, "Points").set_index("column")
    specs = []
    for k in d.columns:
        if k not in pts.index or not d[k].notna().any():
            continue
        specs.append({"name": k, "water_year": _cum_since_oct(d[k]),
                      "title": f"Rainfall since 1 Oct: {pts.loc[k, 'country']} {pts.loc[k, 'catchment']} vs 5-year (NASA POWER)",
                      "units": "mm, cumulative since 1 Oct", "y_decimals": 0, "sheet": f"Rain WY - {k}"})
    return specs


def colombia_hydro(p):
    d = by_date(read(p, "Daily"), "date")
    return [{"name": "Storage", "water_year": d["Storage_pct"], "title": "Colombia reservoirs (national)",
             "units": "% full"}]


def _join_short_gaps(s, max_gap=8):
    """Daily series with gaps of up to max_gap days filled by straight lines (longer gaps stay empty)."""
    full = s.dropna().resample("D").mean()
    gap = full.isna().groupby(full.notna().cumsum()).transform("sum")
    return full.interpolate(limit_area="inside").where(full.notna() | (gap <= max_gap)).dropna()


def argentina_hydro(p):
    """Lake levels (before 2023 one CAMMESA weekly-programme value per week, joined up across gaps of up to 15 days) and the
    Parana / Uruguay flows at the run-of-river binational plants. El Chocon first: no volume-based Comahue %."""
    d = by_date(read(p, "Daily"), "date")
    charts = [("ChoconLevel_m", "Chocon", "Argentina, El Chocón reservoir level (Comahue)", "m above sea level"),
              ("PiedraAguilaLevel_m", "PiedraAguila", "Argentina, Piedra del Águila reservoir level (Comahue)", "m above sea level"),
              ("AlicuraLevel_m", "Alicura", "Argentina, Alicurá reservoir level (Comahue)", "m above sea level"),
              ("CerrosColoradosLevel_m", "CerrosColorados", "Argentina, Cerros Colorados (Los Barreales) level (Comahue)",
               "m above sea level"),
              ("PichiPicunLevel_m", "PichiPicun", "Argentina, Pichi Picún Leufú reservoir level (Comahue)", "m above sea level"),
              ("FutaleufuLevel_m", "Futaleufu", "Argentina, Futaleufú reservoir level", "m above sea level"),
              ("Parana_Yacyreta_m3s", "Yacyreta", "Paraná river flow into Yacyretá", "m3/s (daily mean)"),
              ("Uruguay_SaltoGrande_m3s", "SaltoGrande", "Uruguay river flow at Salto Grande", "m3/s (daily mean)")]
    return [{"name": n, "water_year": _join_short_gaps(d[c], 15), "title": t, "units": u, "sheet": f"Water year - {n}"}
            for c, n, t, u in charts if c in d and d[c].notna().any()]


def chile_hydro(p):
    """DGA reservoir volumes: daily from mid-2024, month-end points before that (joined up for the chart).
    The six-reservoir total as % of capacity first, then the big generation reservoirs in Mm3."""
    d = by_date(read(p, "Daily"), "date")
    charts = [("Total_pct", "Total", "Chile hydro reservoirs, total of 6 generation reservoirs (DGA)", "% full"),
              ("Colbun_Mm3", "Colbun", "Chile, Colbún reservoir volume (DGA)", "million m3"),
              ("LagoLaja_Mm3", "LagoLaja", "Chile, Lago Laja volume (DGA)", "million m3"),
              ("Ralco_Mm3", "Ralco", "Chile, Ralco reservoir volume (DGA)", "million m3"),
              ("LagunaMaule_Mm3", "LagunaMaule", "Chile, Laguna del Maule volume (DGA)", "million m3"),
              ("Rapel_Mm3", "Rapel", "Chile, Rapel reservoir volume (DGA)", "million m3")]
    return [{"name": n, "water_year": _join_short_gaps(d[c], max_gap=35), "title": t, "units": u,
             "sheet": f"Water year - {n}"} for c, n, t, u in charts if c in d and d[c].notna().any()]


IGU_SECTORS = ["LNG liquefaction", "Ammonia/urea", "Methanol", "Steel DRI", "Alumina", "Cement", "Glass", "Ceramics",
               "Other"]


def _category_stacked_bar(path, sheet, t, title, y_title):
    """Native stacked column chart over a category (non-date) axis: rows of t are the categories, columns the series."""
    from openpyxl import load_workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.drawing.line import LineProperties
    wb = load_workbook(path)
    if sheet in wb.sheetnames:
        del wb[sheet]
    ws = wb.create_sheet(sheet, 1)
    ws.cell(row=1, column=1, value="Country")
    for j, c in enumerate(t.columns, start=2):
        ws.cell(row=1, column=j, value=str(c))
    for i, (k, r) in enumerate(t.iterrows(), start=2):
        ws.cell(row=i, column=1, value=str(k))
        for j, v in enumerate(r.values, start=2):
            ws.cell(row=i, column=j, value=None if pd.isna(v) else round(float(v), 3))
    ws.column_dimensions["A"].width = 20
    n = len(t) + 1
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap, ch.gapWidth = "col", "stacked", 100, 50
    ch.add_data(Reference(ws, min_col=2, max_col=1 + t.shape[1], min_row=1, max_row=n), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=2, max_row=n))
    for i, s in enumerate(ch.series):
        s.graphicalProperties = GraphicalProperties(solidFill=xlsx_charts.fuel_colour(t.columns[i], i),
                                                    ln=LineProperties(noFill=True))
    ch.title = title
    ch.y_axis.title = y_title
    ch.x_axis.delete = False
    ch.y_axis.delete = False
    ch.legend.position = "b"
    ch.graphical_properties = GraphicalProperties(ln=LineProperties(noFill=True))     # no borders
    ch.plot_area.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))
    ch.width, ch.height = 28, 13
    xlsx_charts.tidy_layout(ch)
    ws.add_chart(ch, f"{chr(ord('A') + min(t.shape[1] + 2, 20))}2")
    xlsx_charts.save_atomic(wb, path)


def industrial_gas_users(p):
    """Plant register (south_america/INDUSTRIAL_GAS_USERS.py): static data, so a stacked bar over countries of the
    number of OPERATING plants, by sector (Petrochemical folds into 'Other': 8 palette slots)."""
    d = read(p, "Plants")
    op = d[d["counted_as"] == "Operating"].copy()
    op["sector"] = op["sector"].where(op["sector"] != "Petrochemical", "Other")
    t = op.pivot_table(index="country", columns="sector", values="plant", aggfunc="count").fillna(0)
    t = t[[s for s in IGU_SECTORS if s in t.columns]]
    t = t.loc[t.sum(axis=1).sort_values(ascending=False).index]
    t.index = [str(c).replace("Trinidad and Tobago", "Trinidad & Tobago") for c in t.index]
    t = t.rename(columns={"Other": "Other (petrochemical)"})
    return [{"name": "Plants by country", "custom": lambda path, sheet: _category_stacked_bar(
        path, sheet, t, "Large industrial gas users: operating plants by country and sector (source: plant register - "
        "USGS, Trinidad MEEI, GEM, company reports)", "number of operating plants")}]


CO_COAL_DEPTS = ["La_Guajira", "Cesar", "Boyaca", "Cundinamarca", "Norte_de_Santander", "Cordoba"]


def sa_coal(p):
    """South America coal (SOUTH_AMERICA_COAL.py): Colombia quarterly production by department (ANM, stacked bars)
    with DANE coal exports as a line; annual production by country (stacked bars, Mt/yr)."""
    out = []
    q = _sheet(p, "Colombia", "Quarter")
    if not q.empty:
        q = q.apply(pd.to_numeric, errors="coerce")
        dep = [f"{d}_Mt" for d in CO_COAL_DEPTS if f"{d}_Mt" in q]
        rest = [c for c in q.columns if c.endswith("_Mt") and c not in dep + ["Total_production_Mt", "Exports_DANE_Mt"]]
        df = q[dep].rename(columns=lambda c: c[:-3].replace("_", " ").replace("Boyaca", "Boyacá")
                           .replace("Cordoba", "Córdoba"))
        df["Other departments"] = q[rest].sum(axis=1, min_count=1)
        lines = ()
        if "Exports_DANE_Mt" in q and q["Exports_DANE_Mt"].notna().any():
            df["Exports (DANE)"] = q["Exports_DANE_Mt"]
            lines = ("Exports (DANE)",)
        out.append(spec("Colombia", df, "Colombia coal production by department (ANM) and exports (DANE)",
                        "Mt per quarter", "stacked_bar", line_cols=lines))
    a = _sheet(p, "Annual by country", "Year")
    if not a.empty:
        mt = [c for c in a.columns if str(c).endswith("_Mt") and c != "Total_Mt"]
        out.append(spec("Annual", a[mt].apply(pd.to_numeric, errors="coerce").rename(columns=lambda c: c[:-3]),
                        "South America coal production by country (Venezuela: EI estimate)", "Mt per year",
                        "stacked_bar", "%Y"))
    return out


# South America daily wholesale power prices (south_america/SA_POWER_PRICES_DAILY.py) - a separate workbook,
# not part of the South & Central America master.
PRICE_CHARTS = [  # sheet, title (with source)
    ("Brazil", "Brazil CMO by subsystem (ONS, daily average)"),
    ("Colombia", "Colombia Precio de Bolsa and Precio de Escasez (XM, daily average)"),
    ("Peru", "Peru marginal cost, Santa Rosa 220 kV (COES, daily average)"),
    ("Argentina", "Argentina CMO and sanctioned spot price (CAMMESA, daily average)"),
    ("Uruguay", "Uruguay spot sancionado (ADME, daily average)"),
    ("Bolivia", "Bolivia marginal cost (CNDC, daily)"),
]


def sa_power_prices(p):
    """Everything in US$/MWh: all markets as monthly averages of 'USD daily' (Chile's monthly PMM is on every day
    of its month there; CNDC's monthly Bolivian energy price is added since the daily series is short), then one
    chart per country (daily; Chile monthly). Local-currency prices stay in the country sheets only."""
    sheets = pd.ExcelFile(p).sheet_names
    u = by_date(read(p, "USD daily"), "date")
    m = monthly_mean(u, "2021-01-01")
    if "Bolivia monthly" in sheets:
        b = read(p, "Bolivia monthly")
        b = by_date(b, b.columns[0])
        if "Precio de energia (USD/MWh)" in b:
            m = m.join(b[["Precio de energia (USD/MWh)"]].rename(
                columns={"Precio de energia (USD/MWh)": "Bolivia (CNDC energy price, monthly)"}), how="outer")
    m = m.drop(columns=[c for c in m if c.startswith("Bolivia (CNDC marginal")], errors="ignore")
    # one price per market: averaging is fine, but a fold into "Other" would ADD prices, so the extra Brazil
    # subsystems and Argentina's capped spot price stay in their country charts
    m = m.drop(columns=[c for c in m if c.startswith(("Brazil S ", "Brazil NE", "Brazil N ", "Argentina (spot"))],
               errors="ignore")
    out = [spec("USD monthly", m[m.index >= "2021-01-01"],
                "South America wholesale power prices (monthly average)", "US$/MWh")]
    for sheet, title in PRICE_CHARTS:
        if sheet not in sheets:
            continue
        d = by_date(read(p, sheet), "date")
        usd = [c for c in d.columns if "(USD/MWh)" in str(c)]
        if usd:
            g = d[usd].rename(columns=lambda c: re.sub(r"\s*\([^)]*\)$", "", str(c)))
            g = daily(g, "2021-01-01").dropna(how="all")
            if len(g) and (g.index.max() - g.index.min()).days > 400:   # years of days: weekly averages read better
                g, title = weekly_mean(g), title.replace("daily average", "weekly average of daily prices")
            out.append(spec(sheet, g, title, "US$/MWh"))
    if "Chile" in sheets:
        c = read(p, "Chile")
        c = by_date(c, c.columns[0])
        if "PMM SEN (USD/MWh)" in c:
            out.append(spec("Chile", c[["PMM SEN (USD/MWh)"]].rename(columns={"PMM SEN (USD/MWh)": "PMM SEN"}),
                            "Chile Precio Medio de Mercado, SEN (CNE, monthly; FX dolar observado)", "US$/MWh"))
    return out


def peru_hydro(p):
    """COES weekly table: two readings a week (start and end of each COES week), joined up for the chart.
    The national useful-storage % first, then the main seasonal systems in hm3."""
    d = by_date(read(p, "Daily"), "date")
    charts = [("Total_pct", "Total", "Peru reservoirs and lagoons, total useful volume (COES)", "% of useful capacity"),
              ("Junin_hm3", "Junin", "Peru, Lake Junín useful volume (COES)", "million m3 (useful)"),
              ("Mantaro_lagoons_hm3", "Mantaro", "Peru, Mantaro-basin lagoons useful volume (COES)", "million m3 (useful)"),
              ("Rimac_hm3", "Rimac", "Peru, Rímac system useful volume (COES)", "million m3 (useful)"),
              ("Chili_hm3", "Chili", "Peru, Chili system (Arequipa) useful volume (COES)", "million m3 (useful)"),
              ("Aricota_hm3", "Aricota", "Peru, Aricota useful volume (COES)", "million m3 (useful)"),
              ("Sibinacocha_hm3", "Sibinacocha", "Peru, Sibinacocha useful volume (COES)", "million m3 (useful)")]
    return [{"name": n, "water_year": _join_short_gaps(d[c], max_gap=8), "title": t, "units": u,
             "sheet": f"Water year - {n}"} for c, n, t, u in charts if c in d and d[c].notna().any()]


def ecuador_hydro(p):
    """CELEC SUR daily levels: Mazar (the seasonal store behind the 2023-24 blackouts) first, then Amaluza."""
    d = by_date(read(p, "Daily"), "date")
    charts = [("MazarLevel_m", "Mazar", "Ecuador, Mazar reservoir level (CELEC SUR)", "m above sea level"),
              ("AmaluzaLevel_m", "Amaluza", "Ecuador, Amaluza (Paute) reservoir level (CELEC SUR)", "m above sea level")]
    return [{"name": n, "water_year": _join_short_gaps(d[c], max_gap=8), "title": t, "units": u,
             "sheet": f"Water year - {n}"} for c, n, t, u in charts if c in d and d[c].notna().any()]


def uruguay_hydro(p):
    """Rincón del Bonete (Uruguay's storage lake) first, then Salto Grande and the two lower Río Negro lakes."""
    d = by_date(read(p, "Daily"), "date")
    charts = [("BoneteLevel_m", "Bonete", "Uruguay, Rincón del Bonete lake level (ADME)", "m above sea level"),
              ("SaltoGrandeLevel_m", "SaltoGrande", "Uruguay/Argentina, Salto Grande lake level (INA)", "m"),
              ("PalmarLevel_m", "Palmar", "Uruguay, Palmar lake level (ADME)", "m above sea level"),
              ("BaygorriaLevel_m", "Baygorria", "Uruguay, Baygorria lake level (ADME)", "m above sea level")]
    return [{"name": n, "water_year": _join_short_gaps(d[c], max_gap=8), "title": t, "units": u,
             "sheet": f"Water year - {n}"} for c, n, t, u in charts if c in d and d[c].notna().any()]


def complete_through(d, active_months=12):
    """Rows up to the last month every 'active' column (one with data in the final active_months) has a value, so a
    stacked total does not drop because one country publishes later than the others."""
    d = d.dropna(how="all")
    if d.empty:
        return d
    last = d.index.max()
    active = [c for c in d.columns if d[c].last_valid_index() is not None
              and d[c].last_valid_index() >= last - pd.DateOffset(months=active_months)]
    end = min(d[c].last_valid_index() for c in active) if active else last
    return d[d.index <= end]


def sa_gas_balance(p):
    """SA_GAS_BALANCE.py: production, imports and exports by country (million m3/day), stacked."""
    out = []
    for sheet, title in [("Production", "South America gas production by country"),
                         ("Imports", "South America gas imports by country (pipeline + LNG)"),
                         ("Exports", "South America gas exports by country (pipeline + LNG)")]:
        d = by_date(read(p, sheet), "date")
        out.append(spec(sheet, complete_through(d), title, "million m3/day", "stacked_bar"))
    return out


def sa_gas_burn_power(p):
    """SA_GAS_BURN_POWER.py: power-sector gas burn by country (published, then estimated from gas-fired output) stacked
    with the estimated part as a line; published vs estimate per calibrated country; effective heat rates."""
    d = by_date(read(p, "Monthly (Bcf per day)"), "date")
    out = [spec("Burn", d.drop(columns=cols(d, "Total")),
                "Gas burn for power by country, South & Central America + Caribbean (latest months estimated)",
                "Bcf/d", "stacked_bar", line_cols=("Of which estimated",))]
    bt = _sheet(p, "Back-test series", "date")
    for country in dict.fromkeys(str(c).split(" | ")[0] for c in bt.columns):
        b = bt[[c for c in bt.columns if str(c).startswith(f"{country} | ")]].rename(columns=lambda c: c.split(" | ")[1])
        out.append(spec(country, b, f"{country} gas burn for power: published vs estimate from gas-fired output",
                        "Bcf/d", "line"))
    hr = _sheet(p, "Heat rates", "date")
    if not hr.empty:
        out.append(spec("Heat rates", hr.dropna(axis=1, how="all"),
                        "Effective heat rate of gas-fired power by country (published gas / gas-fired MWh)",
                        "MMBtu per MWh", "line"))
    return out


# North America (americas/US_GAS_EIA.py, americas/CANADA_STATCAN.py) - gas in Bcf/d, the North American convention
BCF_TO_MCM = 28.3168   # 1 Bcf = 28.3168 million m3


def us_gas(p):
    """EIA: demand by sector, dry production, trade (exports stacked, Canadian pipeline imports as a line), then a
    water-year chart of Lower 48 working gas and one per storage region."""
    out = []
    d = _sheet(p, "Demand by sector", "Month")
    if not d.empty:
        z = lambda *c: d[[f"{x}_Bcf_per_day" for x in c if f"{x}_Bcf_per_day" in d]].sum(axis=1, min_count=1)  # noqa: E731
        g = pd.DataFrame({"Power": z("Electric_power"), "Industrial": z("Industrial"), "Residential": z("Residential"),
                          "Commercial": z("Commercial"), "Lease & plant fuel": z("Lease_and_plant_fuel", "Lease_fuel", "Plant_fuel"),
                          "Pipeline, distribution & vehicle": z("Pipeline_and_distribution", "Vehicle_fuel")})
        out.append(spec("Demand", g[g.index >= "2021-01-01"], "US natural gas consumption by sector (EIA)",
                        "Bcf/d", "stacked_bar"))
    t = _sheet(p, "Supply and trade", "Month")
    if not t.empty:
        t = t[t.index >= "2021-01-01"]
        if "Dry_production_Bcf_per_day" in t:
            out.append(spec("Production", t[["Dry_production_Bcf_per_day"]].rename(
                columns={"Dry_production_Bcf_per_day": "Dry gas production"}), "US dry natural gas production (EIA)",
                "Bcf/d"))
        names = {"LNG_exports_Bcf_per_day": "LNG exports", "Pipeline_exports_to_Mexico_Bcf_per_day": "Pipeline exports to Mexico",
                 "Pipeline_exports_to_Canada_Bcf_per_day": "Pipeline exports to Canada",
                 "Pipeline_imports_from_Canada_Bcf_per_day": "Pipeline imports from Canada"}
        tr = t[cols(t, *names)].rename(columns=names)
        if not tr.empty:
            out.append(spec("Trade", tr, "US natural gas exports and imports from Canada (EIA)", "Bcf/d", "stacked_bar",
                            line_cols=tuple(c for c in ("Pipeline imports from Canada",) if c in tr)))
    w = _sheet(p, "Storage weekly", "date")
    regions = [("Lower_48", "US Lower 48"), ("East", "US East"), ("Midwest", "US Midwest"), ("Mountain", "US Mountain"),
               ("Pacific", "US Pacific"), ("South_Central", "US South Central")]
    for col, label in regions:
        if f"{col}_Bcf" in w and w[f"{col}_Bcf"].notna().any():
            daily_s = w[f"{col}_Bcf"].dropna().resample("D").interpolate()   # weekly -> daily so the lines join up
            out.append({"name": "Storage" if col == "Lower_48" else f"Storage {label[3:]}", "water_year": daily_s,
                        "title": f"{label} working gas in storage (EIA)", "units": "Bcf",
                        "sheet": "Water year" if col == "Lower_48" else f"Water year - {col.replace('_', ' ')}"[:31],
                        "y_decimals": 0})
    return out


def texas_demand_regression(p):
    """Texas demand regressions (americas/TEXAS_DEMAND_REGRESSION.py): actual vs fitted/forecast per sector with +/-1 SE band,
    regression 'other sectors' vs the existing damped-trend forecast, ERCOT load vs weather+population baseline and the unexplained growth."""
    f = _sheet(p, "Forecast", "Month")
    if f.empty:
        return []
    f = f[f.index >= "2018-01-01"]
    ff = f.index[f["Type"].eq("Forecast")].min()
    out = []

    def line(name, title, cmap, units="Bcf/d", start="2018-01-01"):
        d = pd.DataFrame({k: f[v] for k, v in cmap.items() if v in f.columns})
        d = d[d.index >= start].dropna(how="all")
        s_ = spec(name, d, title, units, "line", "%b/%y")
        s_["forecast_from"] = ff
        out.append(s_)

    for sec in ("Electric power", "Residential", "Commercial", "Industrial"):
        line(sec, f"Texas {sec.lower()} gas demand: actual, regression fit and forecast to 2033 (normal weather, +/-1 std)",
             {"Actual": f"{sec} actual", "Fitted (actual weather) / forecast (normal weather)": f"{sec} fitted (actual weather) / forecast (normal weather)",
              "Lower (-1 std)": f"{sec} lower", "Upper (+1 std)": f"{sec} upper"})
    oc = "Other sectors fitted / forecast (sum of four)"
    line("Other sectors", "Texas gas demand, four published sectors: regression vs existing damped-trend forecast (Bcf/d)",
         {"Actual": "Other sectors actual (sum of four)", "Regression fit / forecast (normal weather)": oc,
          "Regression lower (-1 std)": "Other sectors lower (band in quadrature, sectors independent)",
          "Regression upper (+1 std)": "Other sectors upper (band in quadrature, sectors independent)",
          "Existing damped-trend forecast (to Dec 2028)": "Existing damped-trend forecast, four sectors (texas_gas_monthly, to Dec 2028)"})
    eb = "ERCOT baseline (weather + population, fit on window; actual weather, normal weather in forecast months)"
    line("ERCOT load", "ERCOT load (GW): actual vs weather + population baseline fitted to the pre-step-up window, forecast to 2033",
         {"Actual (EIA-930 net generation)": "ERCOT load actual (GW, EIA-930 net generation)", "Baseline: weather + population": eb,
          "Baseline lower (-1 std)": "ERCOT baseline lower", "Baseline upper (+1 std)": "ERCOT baseline upper",
          "Baseline + unexplained held flat (reference)": "ERCOT baseline + unexplained held at last-12-month level (reference)"}, "GW")
    line("ERCOT unexplained", "ERCOT unexplained load growth (GW): actual minus weather + population baseline",
         {"Monthly": "ERCOT unexplained load growth (GW) = actual - baseline", "12-month average": "ERCOT unexplained, 12-month average (GW)"}, "GW")
    out[-1]["forecast_from"] = None
    bv = _sheet(p, "Load breakout values", "Month")
    if not bv.empty:
        # ERCOT unexplained load: SOURCED ERCOT-observed large loads + not-attributed remainder (no judgement shares), live formulas on 'Load breakout'
        import importlib.util
        sp_ = importlib.util.spec_from_file_location("TEXAS_DEMAND_REGRESSION", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                                           "americas", "TEXAS_DEMAND_REGRESSION.py"))
        tr = importlib.util.module_from_spec(sp_)
        sp_.loader.exec_module(tr)
        bv = bv[bv.index >= tr.CHART_FROM]
        d = bv[tr.SPEC_NAMES].dropna(how="all")
        sb = spec("Load breakout", d, "ERCOT unexplained load, GW: SOURCED large loads (ERCOT) vs NOT ATTRIBUTED; no judgement shares", "GW", "stacked_bar", "%b/%y",
                  line_cols=tuple(tr.SPEC_NAMES[2:]))
        rows = {ts: int(r) for ts, r in bv["Row on 'Load breakout'"].items()}
        sb["live"] = {"sheet": tr.BO, "rows": rows, "cols": dict(zip(tr.SPEC_NAMES, tr.COL_TR))}
        out.append(sb)
    qb = _sheet(p, "Queue by type values", "Snapshot")
    if not qb.empty:
        # ERCOT large-load QUEUE by type (requests under study, NOT load, NOT observed): separate chart, never stacked with the observed series
        qb = qb.dropna(how="all")
        out.append(spec("Queue by type", qb, "ERCOT large-load QUEUE by type, GW (requests, NOT load; Mar incl. ~140 GW new submissions)",
                        "GW", "stacked_bar", "%b/%y"))
    ob = _sheet(p, "Observed split values", "Snapshot")
    if not ob.empty:
        # the only OBSERVED splits ERCOT publishes: by load zone and by connection type (same loads, two views); peak of each load, summed
        ob = ob.dropna(how="all")
        out.append(spec("Observed by zone", ob[["LZ_WEST (West Texas)", "All other load zones"]], "ERCOT-OBSERVED large loads by load zone, GW (sum of each load's peak; TAC decks)",
                        "GW", "stacked_bar", "%b/%y"))
        out.append(spec("Observed by connection", ob[["Co-located with generation", "Standalone"]], "ERCOT-OBSERVED large loads by connection type, GW (sum of each load's peak; TAC decks)",
                        "GW", "stacked_bar", "%b/%y"))
    return out


def texas_production_forecast(p):
    """Texas production forecast (americas/TEXAS_PRODUCTION_FORECAST.py): history + base/delayed forecast, implied net
    interstate outflow, Permian cap vs STEO. Bcf/d, mmm/yy."""
    f = _sheet(p, "Forecast", "Month")
    if f.empty:
        return []
    f = f[f.index >= "2022-01-01"]
    hcol = "Texas marketed production (history)"
    last = f[hcol].dropna().index[-1]
    prod = pd.DataFrame({"History": f[hcol]})
    for sc in ("base", "delayed"):
        prod[f"Forecast - {sc}" if sc == "base" else "Forecast - takeaway delayed 6 months"] = f[f"Texas production forecast, {sc}"]
        prod.loc[last, prod.columns[-1]] = f.loc[last, hcol]       # join the forecast line to the history
    out = [spec("Production", prod.dropna(how="all"), "Texas marketed gas production: history and forecast (EIA STEO regions, Permian takeaway cap)",
                "Bcf/d", "line", "%b/%y")]
    sdm = _sheet(p, "Supply and demand", "Month")
    DRY = "6D4C41"       # supply lines (dry production, dry production + storage withdrawal) in brown, apart from the black demand totals
    if not sdm.empty:
        # one combined supply-and-demand chart: stacked demand (sectors, LNG feedgas, Mexico, storage injection), supply lines (dry
        # production; dry production + storage withdrawal), forecast lighter
        SEC5 = ["Electric power", "Industrial", "Residential", "Commercial", "Vehicle fuel"]
        has_st = "Storage injection (demand)" in sdm
        st = sdm[SEC5 + ["LNG feedgas (base)", "Pipeline exports to Mexico"]].rename(columns={"LNG feedgas (base)": "LNG feedgas (base case)"})
        last_act = sdm.index[sdm["Type"].eq("Actual")].max()
        pl = sdm["Dry production, base"].copy()
        pd_ = sdm["Dry production, takeaway delayed"].where(sdm["Type"].eq("Forecast"))
        pd_.loc[last_act] = sdm.loc[last_act, "Dry production, base"]       # join the delayed line to history
        if has_st:
            st["Storage injection (demand)"] = sdm["Storage injection (demand)"]
            sw = sdm["Dry production + storage withdrawal, base"]
            swd = sdm["Dry production + storage withdrawal, takeaway delayed"].where(sdm["Type"].eq("Forecast"))
            swd.loc[last_act] = sdm.loc[last_act, "Dry production + storage withdrawal, base"]
            st["Dry production (base)"] = pl
            st["Dry prod. + storage withdrawal (base)"] = sw
            st["Dry prod. + storage withdrawal (takeaway delayed)"] = swd
            lines = ("Dry production (base)", "Dry prod. + storage withdrawal (base)", "Dry prod. + storage withdrawal (takeaway delayed)")
            sty = {lines[0]: (DRY, "dash"), lines[1]: (DRY, "solid"), lines[2]: ("252525", "dash")}
            ttl = "Texas gas supply and demand incl. storage; gap = implied net outflow\nSupply = dry production + storage withdrawal; demand = sectors, LNG feedgas, Mexico + storage injection"
        else:
            st["Dry production, base"], st["Dry production, takeaway delayed"] = pl, pd_
            lines, sty = ("Dry production, base", "Dry production, takeaway delayed"), None
            ttl = "Texas gas supply and demand: dry production vs demand incl. LNG; gap = net outflow"
        s1 = spec("Supply and demand", st, ttl, "Bcf/d", "stacked_bar", "%b/%y", line_cols=lines)
        s1["forecast_from"] = sdm.index[sdm["Type"].eq("Forecast")].min()
        if sty:
            s1["line_styles"] = sty
        out.insert(0, s1)
        ob = pd.DataFrame({"Base (base production, base LNG)": sdm["Implied net outflow, base"],
                           "Delayed (takeaway delayed 6 months, LNG delayed 6 months)":
                           sdm["Implied net outflow, delayed (production and LNG both delayed)"]})
        if has_st:
            ob["Base before storage (memo: old definition)"] = sdm["Implied net outflow before storage, base"]
    else:
        ob = pd.DataFrame({"Base": f["Implied net interstate outflow, base"], "Takeaway delayed 6 months": f["Implied net interstate outflow, delayed"]})
    out.append(spec("Net outflow", ob, "Implied net outflow incl. storage, base and LNG-delayed scenarios\n(dry production + storage withdrawal - demand incl. LNG - storage injection; includes withheld fuel)",
                    "Bcf/d", "line", "%b/%y"))
    v33 = _sheet(p, "Demand to 2033", "Month")
    if not v33.empty:
        # americas/TEXAS_DATACENTRE.py: demand to Dec 2033 incl. data centres and storage injection (BASE stacked, LOW/HIGH totals dashed),
        # supply lines (dry production; + storage withdrawal) and the implied outflow
        has_st = "Storage injection (demand)" in v33
        last_a = v33.index[v33["Type"].eq("Actual")].max()
        dcl = f"Data centres (BASE, gas burn added after {last_a:%b/%y})"
        st = pd.DataFrame({"Electric power": v33["Electric power"], "Industrial": v33["Industrial"],
                           "Res., comm., vehicle": v33[["Residential", "Commercial", "Vehicle fuel"]].sum(axis=1, min_count=1),
                           "LNG feedgas (base case)": v33["LNG feedgas (base case)"], "Pipeline exports to Mexico": v33["Pipeline exports to Mexico"]})
        st[dcl] = v33["Data centres added gas burn, BASE"]
        inj = v33["Storage injection (demand)"] if has_st else 0.0
        if has_st:
            st["Storage injection (demand)"] = inj
        tl = "Total demand, BASE (top of stack)"
        st[tl] = v33["Total demand incl. data centres, BASE"] + inj
        st["Total, LOW data centres"] = v33["Total demand incl. data centres, LOW"] + inj
        st["Total, HIGH data centres"] = v33["Total demand incl. data centres, HIGH"] + inj
        lc = [tl, "Total, LOW data centres", "Total, HIGH data centres"]
        sty = {tl: ("252525", "solid"), lc[1]: ("252525", "dash"), lc[2]: ("252525", "sysDot")}
        if has_st:
            st["Dry production (base)"] = v33["Dry production, base"]
            st["Dry prod. + storage withdrawal (base)"] = v33["Dry production + storage withdrawal, base"]
            lc += ["Dry production (base)", "Dry prod. + storage withdrawal (base)"]
            sty.update({lc[3]: (DRY, "dash"), lc[4]: (DRY, "solid")})
        fc0 = v33.index[v33["Type"].ne("Actual")].min()
        sc0 = v33.index[v33["Type"].eq("Scenario")].min()
        dci = str(v33["Data-centre inputs"].dropna().iloc[0]) if "Data-centre inputs" in v33 and v33["Data-centre inputs"].notna().any() else "input status: see the 'Assump - Data centres' tab"
        s3 = spec("Demand to 2033", st, f"Texas gas supply and demand to 2033, incl. data centres and storage (scenario after Dec/28)\nSupply line = dry production + storage withdrawal; demand stack includes storage injection\nData-centre inputs: {dci}", "Bcf/d",
                  "stacked_bar", "%b/%y", line_cols=tuple(lc))
        s3.update({"forecast_from": fc0, "scenario_from": sc0, "line_styles": sty})
        out.insert(1, s3)
        og = pd.DataFrame({"LOW data-centre case": v33["Implied net outflow, LOW"], "BASE data-centre case": v33["Implied net outflow, BASE"],
                           "HIGH data-centre case": v33["Implied net outflow, HIGH"]})
        if "Implied net outflow before storage, BASE" in v33:
            og["BASE before storage (memo: old definition)"] = v33["Implied net outflow before storage, BASE"]
        o3 = spec("Outflow to 2033", og, f"Implied net outflow to other states incl. storage, to 2033 (scenario after Dec/28)\nData-centre inputs: {dci}",
                  "Bcf/d", "line", "%b/%y")
        o3.update({"forecast_from": fc0, "scenario_from": sc0})
        out.insert(2, o3)
    sto = _sheet(p, "Storage", "Month")
    if not sto.empty and "Storage injection (Bcf/d)" in sto:
        sto = sto[sto.index >= "2021-01-01"]
        sg = pd.DataFrame({"Injection (demand side)": sto["Storage injection (Bcf/d)"], "Withdrawal (supply side, shown negative)": -sto["Storage withdrawal (Bcf/d)"],
                           "Net injection (+) / withdrawal (-)": sto["Net injection (+) (Bcf/d)"]})
        s5 = spec("Storage", sg, "Texas underground gas storage: gross injections and withdrawals\n(EIA to the latest month; later months = seasonal pattern of the last 3 years)",
                  "Bcf/d", "stacked_bar", "%b/%y", line_cols=("Net injection (+) / withdrawal (-)",))
        fl = sto["Flow basis"].astype(str)
        s5["forecast_from"] = sto.index[~fl.eq("EIA")].min() if (~fl.eq("EIA")).any() else None
        out.append(s5)
    cap = pd.DataFrame({"STEO Permian marketed": f["STEO Permian marketed (Bcf/d)"],
                        "Takeaway + local demand, base": f["Permian takeaway + local demand, base (Bcf/d)"],
                        "Takeaway + local demand, delayed": f["Permian takeaway + local demand, delayed (Bcf/d)"]}).dropna(how="all")
    cap = cap[cap.index >= "2025-01-01"]
    out.append(spec("Permian cap", cap, "Permian: STEO marketed production against takeaway capacity plus local demand (takeaway table unverified)",
                    "Bcf/d", "line", "%b/%y"))
    return out


def haynesville_cost_curve(p):
    """Haynesville cost curve (americas/HAYNESVILLE_COST_CURVE.py): native XY step chart (cumulative Bcf/d vs breakeven $/MMBtu, two horizons + Henry Hub)
    and marginal breakeven by Key-question date; both read formulas on 'Chart data', so editing 'Inputs' redraws them. PNGs: png_charts."""
    import importlib.util
    sp_ = importlib.util.spec_from_file_location("HAYNESVILLE_COST_CURVE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "americas", "HAYNESVILLE_COST_CURVE.py"))
    hc = importlib.util.module_from_spec(sp_)
    sp_.loader.exec_module(hc)
    lay = hc.chart_layout()

    def native(path, sheet):
        from openpyxl import load_workbook
        from openpyxl.chart import BarChart, LineChart, Reference, ScatterChart, Series
        from openpyxl.chart.series import SeriesLabel
        from openpyxl.chart.data_source import StrRef
        from openpyxl.chart.shapes import GraphicalProperties
        from openpyxl.drawing.line import LineProperties
        wb = load_workbook(path)
        for n in ("Chart", "Chart - Marginal price"):
            if n in wb.sheetnames:
                del wb[n]
        cd = wb["Chart data"]
        ws1 = wb.create_sheet("Chart", 1)
        ws2 = wb.create_sheet("Chart - Marginal price", 2)
        ws1["A1"] = lay["banner"] + ". Cost curve only: NOT constrained by rigs, crews or takeaway. Step chart data and the editable horizons are on 'Chart data'."
        ws2["A1"] = lay["banner"] + ". Marginal tier = STEO Haynesville growth + extra supply (Gulf 'Key question'), see 'Mapping'."
        a, b = lay["step_first"], lay["step_last"]
        sc = ScatterChart()
        sc.style = 2
        sc.scatterStyle = "lineMarker"
        for k, (xc, yc, tcol, colour, dash) in enumerate(((4, 5, "D", xlsx_charts.PALETTE[0], "solid"), (6, 7, "F", xlsx_charts.PALETTE[1], "solid"), (8, 9, "H", "252525", "dash"))):
            last = b if k < 2 else a + 1
            ser = Series(Reference(cd, min_col=yc, min_row=a, max_row=last), Reference(cd, min_col=xc, min_row=a, max_row=last))
            ser.tx = SeriesLabel(strRef=StrRef(f"'Chart data'!${tcol}$6"))
            ser.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=colour, w=28575, prstDash=dash))
            ser.marker.symbol = "none"
            ser.smooth = False
            sc.series.append(ser)
        sc.title = "Haynesville supply cost curve: breakeven vs cumulative capacity (APPROXIMATE, from company disclosures)"
        sc.x_axis.title = "Cumulative capacity, Bcf/d (cost only; not rig or takeaway constrained)"
        sc.y_axis.title = "Breakeven, $/MMBtu Henry Hub (pre-tax, 10% discount)"
        sc.x_axis.number_format = "0"
        sc.y_axis.number_format = "0.0"
        sc.x_axis.scaling.min = 0
        sc.y_axis.scaling.min = 0
        sc.x_axis.delete = False
        sc.y_axis.delete = False
        sc.legend.position = "b"
        sc.graphical_properties = GraphicalProperties(ln=LineProperties(noFill=True))
        sc.plot_area.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))
        sc.width, sc.height = 28, 14
        xlsx_charts.tidy_layout(sc)
        sc.x_axis.axPos = "b"
        ws1.add_chart(sc, "A3")
        m0 = lay["m0"]
        bc = BarChart()
        bc.type, bc.grouping, bc.gapWidth = "col", "clustered", 60
        bc.add_data(Reference(cd, min_col=2, max_col=3, min_row=m0, max_row=m0 + 4), titles_from_data=True)
        bc.set_categories(Reference(cd, min_col=1, min_row=m0 + 1, max_row=m0 + 4))
        for i, s_ in enumerate(bc.series):
            s_.graphicalProperties = GraphicalProperties(solidFill=xlsx_charts.PALETTE[i], ln=LineProperties(noFill=True))
        ln = LineChart()
        ln.add_data(Reference(cd, min_col=4, min_row=m0, max_row=m0 + 4), titles_from_data=True)
        ln.series[0].graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill="252525", w=28575, prstDash="dash"))
        ln.series[0].marker.symbol = "none"
        ln.series[0].smooth = False
        bc += ln
        bc.title = "Marginal breakeven of the Gulf 'Key question' Haynesville growth (STEO + extra), $/MMBtu Henry Hub - APPROXIMATE"
        bc.y_axis.title = "$/MMBtu Henry Hub"
        bc.y_axis.number_format = "0.0"
        bc.x_axis.delete = False
        bc.y_axis.delete = False
        bc.legend.position = "b"
        bc.graphical_properties = GraphicalProperties(ln=LineProperties(noFill=True))
        bc.plot_area.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))
        bc.width, bc.height = 24, 13
        xlsx_charts.tidy_layout(bc)
        ws2.add_chart(bc, "A3")
        xlsx_charts.save_atomic(wb, path)

    return [{"name": "Cost curve", "custom": native, "png": "haynesville_curve"},
            {"name": "Marginal price", "custom": lambda path, sheet: None, "png": "haynesville_marginal"}]


def oil_cost_curve(p):
    """US shale oil cost curve (americas/OIL_COST_CURVE.py): native XY step chart (cumulative Mb/d vs breakeven USD/bbl WTI, Dallas Fed Q1 2026 and Q1 2025,
    with WTI spot, 12-month mean and Brent M12 as WTI) and the 12-month supply ladder; both read formulas on 'Chart data'. PNGs: png_charts."""
    import importlib.util
    sp_ = importlib.util.spec_from_file_location("OIL_COST_CURVE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "americas", "OIL_COST_CURVE.py"))
    oc = importlib.util.module_from_spec(sp_)
    sp_.loader.exec_module(oc)
    lay = oc.chart_layout()

    def native(path, sheet):
        from openpyxl import load_workbook
        from openpyxl.chart import Reference, ScatterChart, Series
        from openpyxl.chart.series import SeriesLabel
        from openpyxl.chart.data_source import StrRef
        from openpyxl.chart.shapes import GraphicalProperties
        from openpyxl.drawing.line import LineProperties
        wb = load_workbook(path)
        for n in ("Chart", "Chart - Supply ladder"):
            if n in wb.sheetnames:
                del wb[n]
        cd = wb["Chart data"]
        ws1 = wb.create_sheet("Chart", 1)
        ws2 = wb.create_sheet("Chart - Supply ladder", 2)
        ws1["A1"] = lay["banner"] + ". Maintenance-only 12-month view; breakevens are Dallas Fed survey averages. Data and editable inputs: 'Chart data', 'Inputs'."
        ws2["A1"] = lay["banner"] + ". Output supported at each WTI price (all tiers with breakeven at or below the price)."
        a, b = lay["step_first"], lay["step_last"]

        def style(sc, title, xt, yt):
            sc.title = title
            sc.x_axis.title = xt
            sc.y_axis.title = yt
            sc.x_axis.number_format = "0"
            sc.y_axis.number_format = "0"
            sc.x_axis.scaling.min = 0
            sc.y_axis.scaling.min = 0
            sc.x_axis.delete = False
            sc.y_axis.delete = False
            sc.legend.position = "b"
            sc.graphical_properties = GraphicalProperties(ln=LineProperties(noFill=True))
            sc.plot_area.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))
            sc.width, sc.height = 28, 14
            xlsx_charts.tidy_layout(sc)
            sc.x_axis.axPos = "b"

        sc = ScatterChart()
        sc.style = 2
        sc.scatterStyle = "lineMarker"
        for (xc, yc, tcell, colour, dash, hi) in ((4, 5, "E6", xlsx_charts.PALETTE[0], "solid", b), (6, 7, "G6", xlsx_charts.PALETTE[1], "dash", b),
                                                  (8, 9, "I6", "252525", "dash", a + 1), (8, 10, "J6", xlsx_charts.PALETTE[2], "dash", a + 1), (8, 11, "K6", xlsx_charts.PALETTE[3], "dash", a + 1)):
            ser = Series(Reference(cd, min_col=yc, min_row=a, max_row=hi), Reference(cd, min_col=xc, min_row=a, max_row=hi))
            ser.tx = SeriesLabel(strRef=StrRef(f"'Chart data'!${tcell[0]}${tcell[1:]}"))
            ser.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=colour, w=28575, prstDash=dash))
            ser.marker.symbol = "none"
            ser.smooth = False
            sc.series.append(ser)
        style(sc, "US shale oil supply cost curve: breakeven vs cumulative volume (APPROXIMATE, Dallas Fed survey + EIA STEO)",
              "Cumulative volume, Mb/d (maintenance-only, 12-month view)", "WTI breakeven, USD/bbl")
        ws1.add_chart(sc, "A3")
        lo, hi = lay["lad_hdr"], lay["lad_last"]
        s2 = ScatterChart()
        s2.style = 2
        s2.scatterStyle = "lineMarker"
        ser = Series(Reference(cd, min_col=2, min_row=lo + 1, max_row=hi), Reference(cd, min_col=1, min_row=lo + 1, max_row=hi), title="Supported volume (Mb/d)")
        ser.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=xlsx_charts.PALETTE[0], w=28575))
        ser.marker.symbol = "circle"
        ser.smooth = False
        s2.series.append(ser)
        style(s2, "US shale oil volume supported by WTI price (APPROXIMATE, maintenance-only)", "WTI, USD/bbl", "Mb/d")
        s2.x_axis.scaling.min = None
        s2.y_axis.number_format = "0.0"
        ws2.add_chart(s2, "A3")
        xlsx_charts.save_atomic(wb, path)

    return [{"name": "Cost curve", "custom": native, "png": "oil_curve"},
            {"name": "Supply ladder", "custom": lambda path, sheet: None, "png": "oil_ladder"}]


def gulf_coast_balance(p):
    """Gulf Coast gas balance (americas/GULF_COAST_BALANCE.py): Texas, Louisiana and combined supply vs demand incl. LNG, and the
    key-question chart (basin supply growth vs incremental Gulf LNG demand). Bcf/d, mmm/yy; forecast lighter, 2029-30 lightest."""
    out = []
    try:
        t = read(p, "Assump - LA LNG")
        dated = t[pd.to_datetime(t["First-LNG month"], errors="coerce").notna()]
        n_tr, n_src = len(dated), int(dated["Date status"].astype(str).str.upper().str.startswith("SOURCED").sum())
        flag = f"Louisiana LNG start dates: {n_src} of {n_tr} trains sourced (EIA 2026 Q2, month assumed); {len(t) - n_tr} pre-FID projects not forecast"
    except Exception:  # noqa: BLE001
        flag = "Louisiana LNG start dates: see 'Assump - LA LNG'"
    ext = "STEO to Dec/27, extension to Dec/28, 2029-33 scenario (lightest)"

    def put(name, st, title, lines, d):
        s_ = spec(name, st, title, "Bcf/d", "stacked_bar", "%b/%y", line_cols=tuple(lines))
        s_["forecast_from"] = d.index[d["Type"].ne("Actual")].min()
        s_["scenario_from"] = d.index[d["Type"].eq("Scenario")].min() if d["Type"].eq("Scenario").any() else None
        out.append(s_)

    cb = _sheet(p, "Combined", "Month")
    DRY = "6D4C41"       # supply lines in brown, apart from the black demand lines
    if not cb.empty:
        has_st = "Storage injection (demand)" in cb
        st = cb[["Electric power", "Industrial", "Residential, commercial, vehicle fuel", "Pipeline exports to Mexico (Texas)",
                 "Data centres (Texas, BASE added burn)", "LNG feedgas, Texas (base)", "LNG feedgas, Louisiana (base)"]].copy()
        st.columns = ["Electric power", "Industrial", "Res., comm., vehicle", "Mexico pipeline (Texas)", "Data centres (Texas)", "LNG, Texas", "LNG, Louisiana"]
        la_ = cb.index[cb["Type"].eq("Actual")].max()
        inj = cb["Storage injection (demand)"] if has_st else 0.0
        if has_st:
            st["Storage injection"] = inj
            st["Dry production"] = cb["Dry production, base"]
            st["Dry prod. + storage withdrawal"] = cb["Dry production + storage withdrawal, base"]
            st["Dry prod. + withdrawal, takeaway delayed"] = cb["Dry production + storage withdrawal, takeaway delayed"].where(cb["Type"].ne("Actual"))
            st.loc[la_, "Dry prod. + withdrawal, takeaway delayed"] = cb.loc[la_, "Dry production + storage withdrawal, base"]
            lines = ("Dry production", "Dry prod. + storage withdrawal", "Dry prod. + withdrawal, takeaway delayed", "Demand, LNG delayed")
            sty = {lines[0]: (DRY, "dash"), lines[1]: (DRY, "solid"), lines[2]: ("7F7F7F", "dash"), lines[3]: ("252525", "sysDot")}
        else:
            st["Dry production"] = cb["Dry production, base"]
            st["Dry prod., takeaway delayed"] = cb["Dry production, takeaway delayed"].where(cb["Type"].ne("Actual"))
            st.loc[la_, "Dry prod., takeaway delayed"] = cb.loc[la_, "Dry production, base"]
            lines, sty = ("Dry production", "Dry prod., takeaway delayed", "Demand, LNG delayed"), None
        st["Demand, LNG delayed"] = (cb["Demand incl. LNG, LNG delayed"] + inj).where(cb["Type"].ne("Actual"))
        st.loc[la_, "Demand, LNG delayed"] = cb.loc[la_, "Demand incl. LNG, base"] + (inj.loc[la_] if has_st else 0.0)
        put("Combined Gulf", st, f"Gulf Coast (Texas + Louisiana) gas supply vs demand incl. LNG and storage; gap = implied net outflow\n{ext}\n{flag}",
            lines, cb)
        if sty:
            out[-1]["line_styles"] = sty
        lay = [c for c in cb.columns if str(c).startswith("Sensitivity layer: ") and cb[c].abs().sum() > 0]
        if lay and has_st:
            sv = cb[cb.index >= "2028-01-01"]
            ss = pd.DataFrame({"Gulf demand incl. LNG and storage injection, base case": sv["Demand incl. LNG, base"] + sv["Storage injection (demand)"]})
            for c in lay:
                ss[str(c).replace("Sensitivity layer: ", "")] = sv[c]
            ss["Dry prod. + storage withdrawal (base)"] = sv["Dry production + storage withdrawal, base"]
            ss["Total demand incl. all layers"] = ss.iloc[:, : 1 + len(lay)].sum(axis=1)
            first_l = sv.index[sv[lay].sum(axis=1) > 0].min()
            s_ = spec("Louisiana sensitivity", ss, "Gulf demand with ILLUSTRATIVE Louisiana LNG projects stacked on top (not forecasts)\n"
                      "Layer = nameplate x 1.09 x ramp from an assumed first-LNG month; supply beyond 2028 = damped STEO extension",
                      "Bcf/d", "stacked_bar", "%b/%y", line_cols=("Dry prod. + storage withdrawal (base)", "Total demand incl. all layers"))
            s_["forecast_from"] = sv.index[sv["Type"].ne("Actual")].min()
            s_["scenario_from"] = first_l
            s_["line_styles"] = {"Dry prod. + storage withdrawal (base)": (DRY, "solid"), "Total demand incl. all layers": ("252525", "dash")}
            out.append(s_)
            zz = pd.DataFrame({str(c).replace("Sensitivity layer: ", ""): sv[c] for c in lay})
            zz["Implied net outflow, base"] = sv["Implied net outflow, base"]
            zz["Implied net outflow with all layers"] = sv["Implied net outflow, base, with all sensitivity layers"]
            zz = zz[zz.index >= "2029-01-01"]
            z_ = spec("Louisiana sensitivity - outflow", zz, "Louisiana sensitivity layers (bars, incremental feedgas) and the Gulf implied net outflow before / after them (lines)\n"
                      "Below zero = Gulf demand exceeds Gulf supply incl. storage; first-LNG months are ASSUMPTIONS, not forecasts",
                      "Bcf/d", "stacked_bar", "%b/%y", line_cols=("Implied net outflow, base", "Implied net outflow with all layers"))
            z_["scenario_from"] = first_l
            z_["forecast_from"] = zz.index[zz.index >= pd.Timestamp("2029-01-01")].min()
            z_["line_styles"] = {"Implied net outflow, base": ("252525", "solid"), "Implied net outflow with all layers": ("252525", "dash")}
            out.append(z_)
    tx = _sheet(p, "Texas", "Month")
    if not tx.empty:
        has_st = "Storage injection (demand)" in tx
        st = tx[["Electric power", "Industrial", "Residential, commercial, vehicle fuel", "Pipeline exports to Mexico", "Data centres (BASE added gas burn)",
                 "LNG feedgas (base)"]].copy()
        st.columns = ["Electric power", "Industrial", "Res., comm., vehicle", "Mexico pipeline", "Data centres", "LNG feedgas"]
        la_ = tx.index[tx["Type"].eq("Actual")].max()
        if has_st:
            st["Storage injection"] = tx["Storage injection (demand)"]
            st["Dry production"] = tx["Dry production, base"]
            st["Dry prod. + storage withdrawal"] = tx["Dry production + storage withdrawal, base"]
            st["Dry prod. + withdrawal, takeaway delayed"] = tx["Dry production + storage withdrawal, takeaway delayed"].where(tx["Type"].ne("Actual"))
            st.loc[la_, "Dry prod. + withdrawal, takeaway delayed"] = tx.loc[la_, "Dry production + storage withdrawal, base"]
            lines = ("Dry production", "Dry prod. + storage withdrawal", "Dry prod. + withdrawal, takeaway delayed")
            sty = {lines[0]: (DRY, "dash"), lines[1]: (DRY, "solid"), lines[2]: ("7F7F7F", "dash")}
        else:
            st["Dry production"] = tx["Dry production, base"]
            st["Dry prod., takeaway delayed"] = tx["Dry production, takeaway delayed"].where(tx["Type"].ne("Actual"))
            st.loc[la_, "Dry prod., takeaway delayed"] = tx.loc[la_, "Dry production, base"]
            lines, sty = ("Dry production", "Dry prod., takeaway delayed"), None
        put("Texas", st, f"Texas gas supply vs demand incl. LNG and storage (Texas workbooks, read only)\n{ext}", lines, tx)
        if sty:
            out[-1]["line_styles"] = sty
    la = _sheet(p, "Louisiana", "Month")
    if not la.empty:
        has_st = "Storage injection (demand)" in la
        st = la[["Electric power", "Industrial", "Residential, commercial, vehicle fuel", "LNG feedgas (base)"]].copy()
        st.columns = ["Electric power", "Industrial", "Res., comm., vehicle", "LNG feedgas"]
        la_ = la.index[la["Type"].eq("Actual")].max()
        inj = la["Storage injection (demand)"] if has_st else 0.0
        if has_st:
            st["Storage injection"] = inj
            st["Dry production"] = la["Dry production"]
            st["Dry prod. + storage withdrawal"] = la["Dry production + storage withdrawal"]
            lines = ("Dry production", "Dry prod. + storage withdrawal", "Demand, LNG delayed")
            sty = {lines[0]: (DRY, "dash"), lines[1]: (DRY, "solid"), lines[2]: ("252525", "sysDot")}
        else:
            st["Dry production"] = la["Dry production"]
            lines, sty = ("Dry production", "Demand, LNG delayed"), None
        st["Demand, LNG delayed"] = (la["Demand incl. LNG, LNG delayed"] + inj).where(la["Type"].ne("Actual"))
        st.loc[la_, "Demand, LNG delayed"] = la.loc[la_, "Demand incl. LNG, base"] + (inj.loc[la_] if has_st else 0.0)
        put("Louisiana", st, f"Louisiana gas supply vs demand incl. LNG and storage (EIA; production = STEO Haynesville share)\n{ext}\n{flag}",
            lines, la)
        if sty:
            out[-1]["line_styles"] = sty
    kc = _sheet(p, "Key chart data", "Year")
    if not kc.empty:
        s_ = spec("Supply growth vs LNG demand", kc, "Supply growth by basin vs growth in Gulf demand since Dec 2025 (base, Dec of each year)\n"
                  "Stack = basin supply growth + extra supply needed to hold the outflow; 2028+ basin supply is a STEO extension\n" + flag,
                  "Bcf/d", "stacked_bar", "%Y", line_cols=("Incremental Gulf LNG", "Incremental Gulf demand"))
        out.append(s_)
    return out


def texas_gas(p):
    """Texas gas (americas/TEXAS_GAS.py, EIA): consumption by sector (stacked), exports by route (stacked), Mexico
    pipeline exports by border crossing (stacked) and the balance (lines), all Bcf/d."""
    out = []
    d = _sheet(p, "Consumption by sector", "Month")
    sec = d[[c for c in ("Electric power", "Industrial", "Residential", "Commercial", "Vehicle fuel") if c in d]]
    sec = sec[sec.index >= "2021-01-01"].dropna(how="all")
    if not sec.empty:
        out.append(spec("Consumption", sec, "Texas natural gas consumption by sector (EIA; lease/plant and pipeline fuel withheld by EIA)",
                        "Bcf/d", "stacked_bar", "%b/%y"))
    e = _sheet(p, "Exports", "Month")
    if not e.empty:
        e = e[e.index >= "2021-01-01"]
        routes = e[[c for c in e if c.startswith("LNG - ")]].rename(columns=lambda c: c[6:] + " LNG")
        routes.insert(0, "Pipeline to Mexico", e["Pipeline exports to Mexico (Texas crossings)"])
        out.append(spec("Exports", routes.dropna(how="all"), "Texas natural gas exports by route: pipeline to Mexico and LNG (EIA)",
                        "Bcf/d", "stacked_bar", "%b/%y"))
    m = _sheet(p, "Mexico by crossing", "Month")
    if not m.empty:
        m = m[m.index >= "2021-01-01"].dropna(axis=1, how="all")
        m = m[m.mean().sort_values(ascending=False).index]
        out.append(spec("Mexico crossings", m, "Texas pipeline exports to Mexico by border crossing (EIA)", "Bcf/d",
                        "stacked_bar", "%b/%y"))
    b = _sheet(p, "Balance", "Month")
    if not b.empty:
        b = b[b.index >= "2021-01-01"]
        bb = pd.DataFrame({"Dry production": b["Dry production"], "Consumption": b["Consumption (published sectors)"],
                           "Exports (Mexico pipeline + LNG)": b["Pipeline exports to Mexico"] + b["LNG exports"],
                           "Residual (net interstate outflow + withheld fuel)": b["Residual: net interstate outflow + withheld fuel uses"]})
        out.append(spec("Balance", bb, "Texas gas balance: dry production against consumption, exports and the residual (EIA)",
                        "Bcf/d", "line", "%b/%y"))
    fv = _sheet(p, "Forecast values", "Month")
    if not fv.empty:
        import importlib.util
        spec_ = importlib.util.spec_from_file_location("TEXAS_GAS_FORECAST", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                                         "americas", "TEXAS_GAS_FORECAST.py"))
        tf = importlib.util.module_from_spec(spec_)
        spec_.loader.exec_module(tf)
        fv = fv[fv.index >= "2021-01-01"]
        first_fc = fv.index[fv["Actual / forecast"].eq("Forecast")].min()
        last_act = fv.index[fv["Actual / forecast"].eq("Actual")].max()
        rows = {ts: tf.FIRST_ROW + i for i, ts in enumerate(pd.date_range(tf.FIRST, tf.LAST, freq="MS"))}
        N = tf.NAME
        lng = "LNG feedgas (exports x 1.09)"
        SEC5 = ["Electric power", "Industrial", "Residential", "Commercial", "Vehicle fuel"]
        stack = fv[SEC5].copy()
        stack[lng] = fv[N["lng_b"]]
        stack["Total incl. LNG, LNG delayed 6 months"] = fv[N["dem_d"]]
        stack["Pipeline exports to Mexico (not in stack)"] = fv[N["mex"]]
        cols = {c: tf.COL[k] for c, k in zip(SEC5, ("elec", "ind", "res", "com", "veh"))}
        cols.update({lng: tf.COL["lng_b"], "Total incl. LNG, LNG delayed 6 months": tf.COL["dem_d"],
                     "Pipeline exports to Mexico (not in stack)": tf.COL["mex"]})
        s1 = spec("Demand incl LNG", stack.dropna(subset=SEC5, how="all"),
                  "Texas gas demand including LNG feedgas: consumption by sector plus LNG (EIA history, forecast to Dec/28)", "Bcf/d",
                  "stacked_bar", "%b/%y", line_cols=("Total incl. LNG, LNG delayed 6 months", "Pipeline exports to Mexico (not in stack)"))
        s1.update({"forecast_from": first_fc, "live": {"sheet": "Forecast", "rows": rows, "cols": cols}})
        s1["sheet"] = "Texas gas demand incl LNG"
        out.insert(0, s1)
        h = fv[N["lng_b"]].where(fv.index <= last_act)
        lg = pd.DataFrame({"History (EIA exports x 1.09)": h,
                           "Base forecast": fv[N["lng_b"]].where(fv.index >= last_act),
                           "Delayed forecast (+6 months)": fv[N["lng_d"]].where(fv.index >= last_act)})
        s2 = spec("LNG forecast", lg, "Texas LNG feedgas: history and forecast, base and 6-month delay", "Bcf/d", "line", "%b/%y")
        s2["forecast_from"] = first_fc
        s2["live"] = {"sheet": "Forecast", "rows": rows, "cols": {"History (EIA exports x 1.09)": tf.COL["lng_b"],
                                                                  "Base forecast": tf.COL["lng_b"],
                                                                  "Delayed forecast (+6 months)": tf.COL["lng_d"]}}
        out.insert(1, s2)
    return out


def mexico_gas(p):
    """Pipeline imports only: EIA's LNG-to-Mexico series (N9133MX2) has implausible months of 2-3.5 Bcf/d among
    months of ~0.1 (as published by EIA, one row per month), so it stays in the sheet but is not charted."""
    d = _sheet(p, "Imports from US", "Month")
    names = {"Pipeline_imports_from_US_Bcf_per_day": "Pipeline from the US"}
    return [spec("Imports", d[cols(d, *names)].rename(columns=names)[lambda x: x.index >= "2021-01-01"],
                 "Mexico pipeline gas imports from the US (EIA, US export data)", "Bcf/d", "stacked_bar")]


def us_mexico_pipeline_capacity(p):
    """Export capacity by line (stacked, Bcf/d, annual) and monthly US pipeline exports to Mexico against total capacity."""
    out = []
    d = _sheet(p, "Export capacity by line", "Year")
    if d.empty:
        return out
    d = d.apply(pd.to_numeric, errors="coerce") / 1000.0
    lines = d.drop(columns=["Total"], errors="ignore")
    out.append(spec("Pipeline capacity", lines[lines.index >= "2010-01-01"], "US to Mexico gas pipeline capacity by line (EIA)",
                    "Bcf/d", "stacked_bar", "%Y"))
    mx = os.path.join(os.path.dirname(p), "mexico_gas.xlsx")
    if os.path.exists(mx) and "Total" in d:
        e = by_date(read(mx, "Imports from US"), "Month")
        e = e[["Pipeline_imports_from_US_Bcf_per_day"]].rename(
            columns={"Pipeline_imports_from_US_Bcf_per_day": "US pipeline exports to Mexico"})
        e = e[e.index >= "2015-01-01"].copy()
        cap = d["Total"].reindex(pd.date_range(d.index.min(), e.index.max(), freq="MS")).ffill()
        e["Pipeline capacity (annual, EIA)"] = cap.reindex(e.index)
        out.append(spec("Exports vs capacity", e, "US pipeline exports to Mexico vs pipeline capacity (EIA)", "Bcf/d"))
    return out


def canada_gas(p):
    """StatCan supply and disposition: consumption by sector (stacked), production and trade (lines), in Bcf/d;
    then closing inventory (storage) as a water-year chart in Bcf. Items are matched by name; StatCan's
    ', supply' / ', disposition' / ', storage' tags are dropped from the labels."""
    d = _sheet(p, "Supply and disposition", "Month").apply(pd.to_numeric, errors="coerce") / BCF_TO_MCM
    label = lambda c: re.sub(r",\s*(supply|disposition|storage)$", "", re.sub(r"\s*\((mcm/d|mcm)\)$", "",  # noqa: E731
                                                                              re.sub(r"\s+", " ", str(c))))
    flow = {label(c): c for c in d.columns if str(c).endswith("(mcm/d)")}
    pick = lambda pat: {k: v for k, v in flow.items() if re.search(pat, k, re.I)}  # noqa: E731
    out = []
    recent = d[d.index >= "2021-01-01"]
    use = pick(r"^(residential|commercial|industrial) consumption$|^pipeline fuel$|^deliveries to natural gas processing")
    if use:
        out.append(spec("Demand", recent[list(use.values())].rename(columns={v: k for k, v in use.items()}),
                        "Canada natural gas consumption by sector (StatCan)", "Bcf/d", "stacked_bar"))
    flows = pick(r"^marketable production$|^total imports$|^total exports$|^exports to the united states$")
    if flows:
        out.append(spec("Supply", recent[list(flows.values())].rename(columns={v: k for k, v in flows.items()}),
                        "Canada natural gas production and trade (StatCan)", "Bcf/d"))
    inv = next((c for c in d.columns if re.match(r"closing\s+inventory", str(c), re.I)), None)
    if inv is not None and d[inv].notna().any():
        st = d[inv].dropna()
        st.index = st.index + pd.offsets.MonthEnd(0)   # closing inventory = end of the month
        out.append({"name": "Storage", "water_year": st.resample("D").interpolate(), "y_decimals": 0,
                    "title": "Canada natural gas in storage, closing inventory (StatCan)", "units": "Bcf"})
    return out or generic(p)


def canada_power(p):
    """StatCan monthly generation: non-combustible plants by type, fuel-burning plants as fossil and biomass."""
    d = by_date(read(p, "Daily"), "date")
    d = d[d.index >= "2021-01-01"]
    names = {"Hydro_MWh": "Hydro", "Nuclear_MWh": "Nuclear", "Wind_MWh": "Wind", "Solar_MWh": "Solar",
             "Fossil_MWh": "Fossil fuels (coal, gas, oil)", "Bioenergy_MWh": "Bioenergy", "Other_MWh": "Other"}
    out = [spec("Generation", d[cols(d, *names)].rename(columns=names) / 1000,
                "Canada power generation by source (StatCan)", "GWh per month", "stacked_bar")]
    pv = _sheet(p, "Provinces", "date")
    if not pv.empty:
        pv = pv[pv.index >= "2021-01-01"].rename(columns=lambda c: str(c).replace("_MWh", "")) / 1000
        top = list(pv.sum().sort_values(ascending=False).index[:6])
        g = pv[top].copy()
        g["Other provinces & territories"] = pv.drop(columns=top).sum(axis=1)
        out.append(spec("Provinces", g, "Canada power generation by province (StatCan)", "GWh per month",
                        "stacked_bar"))
    return out


def _monthly_gwh(d, cols_map, start="2019-01-01", gw=False):
    """Daily MWh columns -> complete months, columns renamed by cols_map {source column: label}. GWh per month, or with
    gw=True the month's average power in GW (energy / hours in the month)."""
    d = d[cols(d, *cols_map)].apply(pd.to_numeric, errors="coerce")
    m = complete_months(d, d.resample("MS").sum(min_count=1) / 1000)
    m = m[m.index >= start].rename(columns=cols_map).dropna(how="all")
    return m.div(m.index.days_in_month * 24.0, axis=0) if gw else m


def canada_provinces(p):
    """Provincial grid-operator pulls (canada_provinces_power.py): Quebec generation by source and demand (Hydro-Quebec),
    Alberta net generation by group (AESO) with pool price and demand, BC Hydro control-area load, NB Power load and net
    exports, Quebec reservoir levels (daily line until a year of history exists, then the Oct-Sep water-year chart)."""
    out = []
    q = _sheet(p, "Quebec", "date")
    if not q.empty:
        names = {"Hydro_MWh": "Hydro", "Wind_MWh": "Wind", "Solar_MWh": "Solar", "Thermal_MWh": "Thermal",
                 "Other_MWh": "Other", "Demand_MWh": "Demand"}
        g = _monthly_gwh(q, names, gw=True)
        if not g.empty:
            out.append(spec("Quebec generation", g, "Quebec power generation by source and demand (Hydro-Quebec)",
                            "GW (monthly average)", "stacked_bar", line_cols=("Demand",) if "Demand" in g else ()))
    a = _sheet(p, "Alberta", "date")
    snaps = _sheet(p, "Alberta snapshots", "utc")
    hourly = _sheet(p, "Alberta hourly", "hour_ending")
    names = {"Gas_MW": "Gas (cogeneration, combined cycle, steam, simple cycle)", "Hydro_MW": "Hydro",
             "Wind_MW": "Wind", "Solar_MW": "Solar", "Other_MW": "Other"}
    if not a.empty and "Coal_MW" in a:
        names["Coal_MW"] = "Coal"
    dd = a[cols(a, *names)].apply(pd.to_numeric, errors="coerce").rename(columns=names) / 1000 if not a.empty else pd.DataFrame()
    dd = dd.dropna(how="all").tail(120)
    if len(dd) >= 2:   # one AESO snapshot a day (instantaneous MW), not a daily mean
        out.append(spec("Alberta generation", dd,
                        "Alberta net generation by group, one AESO snapshot a day (not a daily mean)", "GW",
                        "stacked_bar", date_format="%Y-%m-%d"))
    if len(hourly) >= 2:
        h = hourly.apply(pd.to_numeric, errors="coerce").tail(168)
        ail = (h[["AIL_MW"]] / 1000).rename(columns={"AIL_MW": "Demand (AIL), GW"})
        out.append(spec("Alberta demand", ail, "Alberta internal load, hourly (AESO)", "GW", "line",
                        date_format="%Y-%m-%d %H:%M"))
        pr = h[["Pool price (CAD per MWh)"]].rename(columns={"Pool price (CAD per MWh)": "Pool price"})
        out.append(spec("Alberta price", pr, "Alberta pool price, hourly (AESO)", "CAD per MWh", "line",
                        date_format="%Y-%m-%d %H:%M"))
    lv = _sheet(p, "Quebec reservoirs", "date")
    if not lv.empty:
        lvn = lv.apply(pd.to_numeric, errors="coerce")
        deep = [c for c in lvn.columns if lvn[c].dropna().size >= 365]
        for c in deep:   # a year of days: Oct-Sep water-year chart
            label = str(c).replace(" level_m", "")
            out.append({"name": f"Quebec {label}", "water_year": lvn[c].dropna().resample("D").interpolate(),
                        "y_decimals": 1, "title": f"Quebec, {label} reservoir level (Hydro-Quebec)",
                        "units": "m above sea level", "sheet": f"Water year - {label}"[:31]})
        rest = lvn.drop(columns=deep).dropna(how="all", axis=1)
        if len(rest.dropna(how="all")) >= 2:
            out.append(spec("Quebec reservoirs", rest.rename(columns=lambda c: str(c).replace(" level_m", "")),
                            "Quebec reservoir levels, daily mean (Hydro-Quebec; water-year charts start with a year of history)",
                            "m above sea level", "line", date_format="%Y-%m-%d"))
    b = _sheet(p, "British Columbia", "date")
    if not b.empty:
        m = _monthly_gwh(b, {"Load_MWh": "BC Hydro control-area load"}, "2021-01-01", gw=True)
        if not m.empty:
            out.append(spec("BC load", m, "British Columbia electricity load (BC Hydro balancing authority)",
                            "GW (monthly average)", "line"))
    n = _sheet(p, "New Brunswick", "date")
    if not n.empty:
        m = _monthly_gwh(n, {"NB load_MWh": "NB load"}, "2021-01-01", gw=True)
        xp = n[cols(n, "ISO-NE_MWh", "Northern Maine_MWh", "Quebec_MWh", "Nova Scotia_MWh", "PEI_MWh")]
        if not xp.empty:
            net = _monthly_gwh(xp.assign(net=xp.sum(axis=1, min_count=1)), {"net": "Net exports (+) / imports (-)"},
                               "2021-01-01", gw=True)
            m = m.join(net, how="left")
        if not m.empty:
            out.append(spec("NB load", m, "New Brunswick electricity load and net exports (NB Power)",
                            "GW (monthly average)", "line"))
    return out


def canada_ieso(p):
    """IESO (Ontario) daily mean MW by fuel: monthly means once there are three months of days, else the daily series."""
    d = by_date(read(p, "Data"), "date")
    c = [x for x in d.columns if str(x).endswith("_MW") and x != "Total_MW"]
    d = d[c].apply(pd.to_numeric, errors="coerce").rename(columns=lambda x: str(x).replace("_MW", "").title())
    if d.empty:
        return []
    if d.index.max() - d.index.min() >= pd.Timedelta(days=90):
        m = complete_months(d, d.resample("MS").mean())
        return [spec("Ontario generation", m, "Ontario power generation by source (IESO)", "MW (monthly average)",
                     "stacked_bar")]
    return [spec("Ontario generation", d.tail(120), "Ontario power generation by source (IESO, daily mean)",
                 "MW (daily mean)", "stacked_bar", date_format="%Y-%m-%d")] if len(d) >= 2 else []


def canada_cer_gas(p):
    """CER monthly natural gas trade: exports by CER region (stacked) and total exports / imports."""
    d = by_date(read(p, "Gas trade monthly"), "Month")
    d = d[d.index >= "2019-01-01"].rename(columns=lambda c: str(c).replace(" (mcm/d)", ""))
    ex = d[[c for c in d.columns if c.startswith("Exports - ") and not c.endswith("Total")]].dropna(how="all")
    out = []
    if not ex.empty:
        out.append(spec("Exports by region", ex.rename(columns=lambda c: c.replace("Exports - ", "")),
                        "Canada natural gas exports to the US by region (CER)", "mcm/d", "stacked_bar"))
    tot = d[cols(d, "Exports - Total", "Imports - Total")].dropna(how="all")
    if not tot.empty:
        out.append(spec("Exports and imports", tot.rename(columns=lambda c: c.replace(" - Total", "")),
                        "Canada natural gas exports and imports (CER)", "mcm/d"))
    return out


def canada_cer_power(p):
    """CER monthly electricity exports and imports (Canada total, GWh per month)."""
    d = by_date(read(p, "Electricity trade monthly"), "Month")
    d = d[d.index >= "2019-01-01"]
    t = d[cols(d, "Exports - Canada_GWh", "Imports - Canada_GWh")].rename(
        columns={"Exports - Canada_GWh": "Exports", "Imports - Canada_GWh": "Imports"}).dropna(how="all")
    out = [spec("Electricity trade", t, "Canada electricity exports and imports (CER)", "GWh per month")] if not t.empty else []
    ex = d[[c for c in d.columns if c.startswith("Exports - ") and not c.endswith(("Total_GWh", "Canada_GWh"))]]
    ex = ex.loc[:, ex.sum() > 0].rename(columns=lambda c: c.replace("Exports - ", "").replace("_GWh", ""))
    if not ex.empty:
        top = list(ex.sum().sort_values(ascending=False).index[:6])
        g = ex[top].copy()
        g["Other provinces"] = ex.drop(columns=top).sum(axis=1)
        out.append(spec("Exports by province", g.dropna(how="all"), "Canada electricity exports by province (CER)",
                        "GWh per month", "stacked_bar"))
    return out


def us_capacity(p):
    """EIA-860M monthly capacity in the standard groups, plus battery storage (kept out of the fuel columns)."""
    out = power_capacity("US installed generating capacity (EIA-860M, net summer)")(p)
    d = by_date(read(p, "Monthly"), "date")
    d = d[d.index >= "2021-01-01"]
    for col, label in (("Battery_storage_MW", "Battery storage"), ("Pumped_storage_MW", "Pumped storage")):
        if col in d:
            out[0]["df"][label] = pd.to_numeric(d[col], errors="coerce").fillna(0) / 1000.0
    # per-EIA-930-region capacity (balancing authority sheets) and the gas-fleet capacity factor
    for reg in ("US_Total", "ERCOT", "PJM", "MISO", "SPP", "CAISO", "NYISO", "ISONE", "Southern", "TVA"):
        r = _sheet(p, reg, "date")
        if r.empty:
            continue
        r = r[r.index >= "2021-01-01"]
        g = capacity_groups(pd.DataFrame({fuel: r.get(f"{fuel}_MW") for fuel in CAPACITY_FUELS}, index=r.index)) / 1000.0
        for col, label in (("Battery_storage_MW", "Battery storage"), ("Pumped_storage_MW", "Pumped storage")):
            if col in r:
                g[label] = pd.to_numeric(r[col], errors="coerce").fillna(0) / 1000.0
        nm = "Lower 48" if reg == "US_Total" else reg
        out.append(spec(f"Cap {reg}", g, f"{nm} installed generating capacity (EIA-860M by balancing authority, net summer)",
                        "GW installed", "stacked_bar"))
    cf = _sheet(p, "Gas capacity factor", "date")
    if not cf.empty:
        c = cf[[x for x in cf.columns if str(x).endswith("_gas_CF_pct")]]
        c.columns = [str(x).replace("_gas_CF_pct", "").replace("US_Total", "Lower 48") for x in c.columns]
        out.append(spec("Gas CF", c.dropna(how="all"), "Gas-fired fleet capacity factor (EIA-930 gas generation / EIA-860M gas capacity)",
                        "% of net summer capacity", "line"))
        for reg in ("MISO", "ERCOT"):
            if reg in c:
                out.append(spec(f"Gas CF {reg}", c[[reg]].dropna(how="all"),
                                f"{reg} gas-fired fleet capacity factor (EIA-930 / EIA-860M)", "% of net summer capacity", "line"))
    return out



def capacity_with_storage(title):
    """Standard capacity chart plus battery / pumped storage columns (kept out of the fuel groups)."""
    def f(p):
        out = power_capacity(title)(p)
        d = by_date(read(p, "Monthly"), "date")
        d = d[d.index >= "2021-01-01"]
        for col, label in (("Battery_storage_MW", "Battery storage"), ("Pumped_storage_MW", "Pumped storage")):
            if col in d:
                out[0]["df"][label] = pd.to_numeric(d[col], errors="coerce").fillna(0) / 1000.0
        return out
    return f


def au_nem_power(p):
    """NEM generation by fuel (monthly GWh) and by state."""
    out = power_daily("Australia NEM power generation by source (AEMO unit SCADA)")(p)
    st = _sheet(p, "States", "date")
    if not st.empty:
        st = st[st.index >= "2021-01-01"].resample("MS").sum(min_count=1) / 1000
        out.append(spec("States", st.rename(columns=lambda c: str(c).replace("_MWh", "")),
                        "Australia NEM power generation by state (AEMO)", "GWh per month", "stacked_bar"))
    d = by_date(read(p, "Daily"), "date")
    if "Battery_charge_MWh" in d:
        last = d.dropna(how="all").index.max()
        m = d[d.index >= "2021-01-01"].resample("MS").sum(min_count=1) / 1000
        if last < last + pd.offsets.MonthEnd(0):
            m = m[m.index < last.to_period("M").to_timestamp()]
        bt = pd.DataFrame({"Battery discharge": m.get("Battery_discharge_MWh"),
                           "Battery charging (-)": -m["Battery_charge_MWh"]})
        out.append(spec("Batteries", bt, "Australia NEM grid batteries: charging vs discharging (AEMO)",
                        "GWh per month", "stacked_bar"))
    out += nem_state_balance(p)
    return out


def au_nem_prices(p):
    """NEM wholesale prices: monthly average by state (A$/MWh) and hours of negative prices per month."""
    out = []
    a = _sheet(p, "Daily average", "date")
    if not a.empty:
        out.append(spec("Prices", monthly_mean(a, "2021-01-01"), "Australia NEM wholesale power price by state (AEMO)",
                        "A$/MWh, monthly average"))
    n = _sheet(p, "Negative hours", "date")
    if not n.empty:
        last = n.dropna(how="all").index.max()
        m = n[n.index >= "2021-01-01"].resample("MS").sum(min_count=1)
        if last < last + pd.offsets.MonthEnd(0):
            m = m[m.index < last.to_period("M").to_timestamp()]
        out.append(spec("Negative prices", m, "Australia NEM hours with negative power prices by state (AEMO)",
                        "hours per month"))
    return out


NEM_STATE_NAMES = {"NSW": "New South Wales", "QLD": "Queensland", "VIC": "Victoria", "SA": "South Australia",
                   "TAS": "Tasmania"}


def nem_state_balance(p):
    """One chart per NEM state: monthly GWh of generation by fuel, rooftop solar, storage output and net
    interconnector imports (negative = net exports) as stacked bars, storage charging below zero, demand
    (operational + rooftop) as a line."""
    b = _sheet(p, "State balance", "date")
    if b.empty:
        return []
    b = b[b.index >= "2021-01-01"].apply(pd.to_numeric, errors="coerce")
    last = b.dropna(how="all").index.max()
    m = b.resample("MS").sum(min_count=1) / 1000.0
    if last < last + pd.offsets.MonthEnd(0):   # drop the month in progress
        m = m[m.index < last.to_period("M").to_timestamp()]
    out = []
    for st, name in NEM_STATE_NAMES.items():
        z = lambda *items: m[[f"{st}_{i}_MWh" for i in items if f"{st}_{i}_MWh" in m]].sum(axis=1, min_count=1)  # noqa: E731
        if not any(c.startswith(f"{st}_") for c in m.columns):
            continue
        g = pd.DataFrame({"Hydro": z("Hydro"), "Gas": z("Gas"), "Wind": z("Wind"), "Solar (utility)": z("Solar"),
                          "Rooftop solar": z("Rooftop_solar"), "Coal": z("Coal"), "Other": z("Oil", "Bioenergy", "Other"),
                          "Storage (battery, pumped hydro)": z("Battery_discharge", "Pumped_hydro"),
                          "Net imports (- = exports)": z("Net_imports"),
                          "Storage charging (-)": -z("Battery_charge", "Pumped_hydro_pumping")})
        g["Demand (incl. rooftop solar)"] = z("Operational_demand") + g["Rooftop solar"].fillna(0)
        g = g.dropna(axis=1, how="all")
        g = g.loc[:, (g.fillna(0) != 0).any()]
        out.append(spec(f"Balance {st}", g, f"{name} power balance (AEMO)", "GWh per month", "stacked_bar",
                        line_cols=tuple(c for c in ("Demand (incl. rooftop solar)",) if c in g)))
    return out


# Energy -> volume for the ANZ gas charts (sources publish TJ / PJ): 1 TJ = 1e12 J / (1,037 Btu/cf x 1,055.06 J/Btu)
# = 0.914 MMcf, EIA's average US heat content - the same basis as the US workbooks
MMCF_PER_TJ = 1e12 / (1037 * 1055.06) / 1e6
MMCFD = "MMcf/d (1 TJ = 0.914 MMcf)"


def _per_day(df, months=1):
    """Volume per month (or quarter) dated at its start/end -> per day over that period."""
    days = df.index.to_period("Q" if months == 3 else "M").days_in_month if months == 1 else \
        (df.index.to_period("Q").end_time - df.index.to_period("Q").start_time).days + 1
    return df.div(pd.Index(days, dtype=float).values, axis=0)


def au_gas(p):
    """GBB: east coast demand by sector and production by state (monthly average MMcf/d), storage (water year, Bcf),
    LNG cargoes (MMcf/d averaged over the month). Sheets hold AEMO's TJ / PJ; charts convert at MMCF_PER_TJ."""
    out = []
    d = _sheet(p, "Demand by sector", "date")
    if not d.empty:
        names = {"Gas_power_generation": "Power generation", "Large_industrial": "Large industrial",
                 "LNG_export_plants": "LNG export plants"}
        out.append(spec("Demand", monthly_mean(d[cols(d, *names)].rename(columns=names)) * MMCF_PER_TJ,
                        "Australia east coast gas demand: power, large industry, LNG (AEMO GBB)",
                        f"{MMCFD}, monthly average", "stacked_bar"))
    q = _sheet(p, "Production", "date")
    if not q.empty:
        q = q.drop(columns=["Total"], errors="ignore")
        out.append(spec("Production", monthly_mean(q, "2021-01-01") * MMCF_PER_TJ,
                        "Australia east coast gas production by state (AEMO GBB)", f"{MMCFD}, monthly average",
                        "stacked_bar"))
    st = _sheet(p, "Storage", "date")
    if "Total" in st and st["Total"].notna().any():
        tot = st["Total"].dropna() * MMCF_PER_TJ / 1000.0   # TJ -> Bcf
        med = tot.rolling(15, center=True, min_periods=5).median()
        tot = tot[(tot - med).abs() <= 0.15 * med]   # one-day reporting glitches (a facility missing or doubled)
        out.append({"name": "Storage", "water_year": _join_short_gaps(tot), "y_decimals": 1,
                    "title": "Australia east coast gas in storage (AEMO GBB)", "units": "Bcf (1 PJ = 0.914 Bcf)"})
    s = _sheet(p, "LNG shipments", "Month")
    if not s.empty:
        s = s.drop(columns=["Total", "Cargoes"], errors="ignore")
        s = _per_day(s[s.index >= "2021-01-01"] * 1000 * MMCF_PER_TJ)   # PJ per month -> MMcf/d
        out.append(spec("LNG", s, "Australia east coast LNG exports by plant (AEMO GBB cargoes)",
                        f"{MMCFD}, monthly average", "stacked_bar"))
    return out


def au_gas_prices(p):
    d = _sheet(p, "Daily", "date")
    return [spec("Prices", d, "Australia east coast gas hub prices, STTM ex-ante (AEMO)", "A$/GJ")]


def au_gas_hub_prices(p):
    d = _sheet(p, "Daily", "date")
    names = {"DWGM_BOD": "Victoria DWGM (beginning of day)", "Wallumbilla_benchmark": "Wallumbilla (QLD)"}
    return [spec("Hub prices", d[cols(d, *names)].rename(columns=names),
                 "Australia gas hub prices: Victoria DWGM and Wallumbilla (AEMO)", "A$/GJ")]


def au_wa_gas(p):
    """WA GBB: production by facility (top 6 + other) and consumption by user type, monthly average MMcf/d."""
    out = []
    pr = _sheet(p, "Production", "date")
    if not pr.empty:
        pr = pr.drop(columns=["Total"], errors="ignore")
        top = list(pr.sum().sort_values(ascending=False).index[:6])
        g = pr[top].copy()
        g["Other facilities"] = pr.drop(columns=top).sum(axis=1, min_count=1)
        out.append(spec("Production", monthly_mean(g, "2021-01-01") * MMCF_PER_TJ,
                        "Western Australia domestic gas production by facility (AEMO WA GBB)",
                        f"{MMCFD}, monthly average", "stacked_bar"))
    c = _sheet(p, "Consumption", "date")
    if not c.empty:
        c = c.drop(columns=["Total"], errors="ignore")
        out.append(spec("Demand", monthly_mean(c, "2021-01-01") * MMCF_PER_TJ,
                        "Western Australia gas consumption by user type (AEMO WA GBB)",
                        f"{MMCFD}, monthly average", "stacked_bar"))
    return out


def au_rooftop_solar(p):
    """CER small-scale solar: MW installed per month by state, and home battery installs."""
    out = []
    c = _sheet(p, "Solar capacity", "Month")
    if not c.empty:
        out.append(spec("Rooftop solar", c[c.index >= "2021-01-01"].drop(columns=["Total"], errors="ignore"),
                        "Australia rooftop solar installed per month by state (Clean Energy Regulator)",
                        "MW per month (latest 12 months still rising)", "stacked_bar"))
    b = _sheet(p, "Battery installs", "Month")
    if not b.empty:
        out.append(spec("Home batteries", b.drop(columns=["Total"], errors="ignore"),
                        "Australia home batteries installed per month by state (Clean Energy Regulator)",
                        "installations per month", "stacked_bar"))
    return out


def future_workbook(p):
    """One-off 'future' workbooks (future/*.py): year-indexed pipeline sheets as stacked bars (MW by fuel), the EIA
    STEO outlook as one line chart per series, other time-indexed outlook sheets as lines. Status / region / list
    sheets stay as tables."""
    region = {"north_america_future.xlsx": "North America", "south_america_future.xlsx": "South America",
              "australia_nz_future.xlsx": "Australia + NZ"}.get(os.path.basename(p), "")
    out = []
    for sh in pd.ExcelFile(p).sheet_names:
        if sh.lower() in ("units", "notes") or sh.startswith("Chart"):
            continue
        d = read(p, sh)
        first = d.columns[0]
        idx = pd.to_datetime(d[first], errors="coerce") if str(first) in ("Year", "Month", "date") else None
        if idx is None or idx.isna().all():
            continue
        d = d.set_index(idx).drop(columns=[first]).apply(pd.to_numeric, errors="coerce").dropna(how="all", axis=1)
        if d.empty:
            continue
        if str(first) == "Year":
            if sh == "NEM capacity outlook":
                out.append(spec(sh, d / 1000.0, "Australia NEM capacity outlook: in service + committed/anticipated "
                                "projects - announced closures (AEMO Generation Information)", "GW", "stacked_bar", "%Y"))
                continue
            unit = "GWh" if "generation" in sh.lower() else "MW"
            d = d.drop(columns=[c for c in d.columns if str(c).lower() == "total"])
            out.append(spec(sh, d, f"{region}: {sh}", unit, "stacked_bar", "%Y"))
        elif sh == "US STEO outlook":
            for c in d.columns:
                out.append(spec(f"STEO {c}"[:28], d[[c]], f"US Short-Term Energy Outlook: {c} (EIA)", c))
        else:
            out.append(spec(sh, d, f"{region}: {sh}", "as published"))
    return out


def au_hydro_storage(p):
    d = _sheet(p, "Weekly", "date")
    return [{"name": "Storage", "water_year": d["Total_GWh"].dropna().resample("D").interpolate(), "y_decimals": 0,
             "title": "Tasmania hydro energy in storage (Hydro Tasmania)", "units": "GWh"}]


def nz_gas(p):
    """MBIE: monthly gross/net production and stock change, quarterly consumption by sector - sheets in PJ as
    published, charts in MMcf/d (average over the month / quarter)."""
    out = []
    d = _sheet(p, "Monthly", "date")
    if not d.empty:
        d = _per_day(d[d.index >= "2021-01-01"].apply(pd.to_numeric, errors="coerce") * 1000 * MMCF_PER_TJ)
        prod = [c for c in d.columns if re.match(r"(gross|net) production", c, re.I)]
        if prod:
            out.append(spec("Production", d[prod], "New Zealand gas production (MBIE)", f"{MMCFD}, monthly average"))
        stock = [c for c in d.columns if re.match(r"stock change", c, re.I)]
        if stock:
            out.append(spec("Storage", d[stock], "New Zealand gas stock change, Ahuroa storage (MBIE)",
                            f"{MMCFD}, monthly average", "stacked_bar"))
    q = _sheet(p, "Quarterly consumption", "date")
    if not q.empty:
        q = q[q.index >= "2021-01-01"].apply(pd.to_numeric, errors="coerce")
        z = lambda *c: q[cols(q, *c)].sum(axis=1, min_count=1)  # noqa: E731
        g = pd.DataFrame({"Power (incl. cogeneration)": z("Electricity Generation", "Cogeneration"),
                          "Petrochemicals (non-energy: methanol, urea)": z("Non-Energy Use"),
                          "Industry": z("Agriculture/ Forestry/ Fishing", "Food Processing",
                                        "Wood, Pulp, Paper, and Printing", "Chemicals", "Basic Metals", "Other"),
                          "Commercial & residential": z("Commercial", "Residential"),
                          "Transport & other transformation": z("Transport", "Other Transformation")})
        g = _per_day(g.dropna(how="all") * 1000 * MMCF_PER_TJ, months=3)
        out.append(spec("Demand", g, "New Zealand gas consumption by sector (MBIE, quarterly)",
                        f"{MMCFD}, quarterly average", "stacked_bar"))
    return out


def generic(p):
    xl = pd.ExcelFile(p)
    for s in xl.sheet_names:
        if s.lower() in ("units", "notes") or s.lower().startswith("chart") or s == water_year_chart.SHEET:
            continue
        d = read(p, s)
        dc = next((c for c in d.columns if re.search(r"date|month|period|day|time", str(c), re.I)), None)
        if dc is None:
            continue
        d = by_date(d, dc)
        num = [c for c in d.columns if pd.api.types.is_numeric_dtype(d[c])][:8]
        if num and len(d) > 1:
            return [spec(s, d[num], f"{os.path.splitext(os.path.basename(p))[0]} - {s}", "", "line")]
    return []


# ---- Europe (ENTSO-E / GIE pulls in europe/) ----
EU_NAMES = {"AT": "Austria", "BE": "Belgium", "BG": "Bulgaria", "HR": "Croatia", "CZ": "Czechia", "DK": "Denmark",
            "FR": "France", "DE": "Germany", "HU": "Hungary", "IE": "Ireland", "IT": "Italy", "LV": "Latvia",
            "NL": "Netherlands", "PL": "Poland", "PT": "Portugal", "RO": "Romania", "SK": "Slovakia", "ES": "Spain",
            "SE": "Sweden", "GB": "United Kingdom", "UA": "Ukraine", "GR": "Greece", "LT": "Lithuania",
            "FI": "Finland", "EE": "Estonia", "EU": "EU"}
EU_STORAGE_CHARTS = ["DE", "IT", "FR", "NL", "ES", "AT", "PL", "HU"]   # country water-year charts (% full)


def europe_prices(p):
    """Day-ahead prices (ENTSO-E): monthly averages for two country groups."""
    d = by_date(read(p, "Daily"), "date")
    groups = [("Prices", ["Germany", "France", "Spain", "Italy (IT-North)", "Netherlands", "Poland", "Sweden (SE3)",
                          "Norway (NO2)"], "Europe day-ahead electricity prices: Western and Northern Europe (ENTSO-E)"),
              ("Prices SEE", ["Hungary", "Romania", "Bulgaria", "Greece", "Serbia", "Croatia"],
               "Europe day-ahead electricity prices: South-East Europe (ENTSO-E)")]
    return [spec(name, monthly_mean(d[[c for c in cols if c in d]], "2021-01-01"), title, "EUR/MWh, monthly average")
            for name, cols, title in groups if any(c in d for c in cols)]


def eu_gas_storage(p):
    """AGSI+ storage: EU stock (TWh) and country % full, all AGSI-style water-year charts."""
    d = by_date(read(p, "Daily"), "date")
    out = []
    if "EU_TWh" in d:
        out.append({"name": "Storage EU", "water_year": d["EU_TWh"].dropna().resample("D").interpolate(),
                    "y_decimals": 0, "title": "EU gas storage (GIE AGSI+)", "units": "TWh", "sheet": "Water year EU"})
    if "EU_full_pct" in d and d["EU_full_pct"].notna().any():   # same EU stock as a share of working capacity
        out.append({"name": "Storage EU pct", "water_year": d["EU_full_pct"].dropna().resample("D").interpolate(),
                    "y_decimals": 0, "title": "EU Gas Storage Fullness", "units": "% full",
                    "sheet": "Water year EU pct"})
    for cc in EU_STORAGE_CHARTS:
        if f"{cc}_full_pct" in d and d[f"{cc}_full_pct"].notna().any():
            out.append({"name": f"Storage {cc}", "water_year": d[f"{cc}_full_pct"].dropna().resample("D").interpolate(),
                        "y_decimals": 0, "title": f"{EU_NAMES[cc]} gas storage, % full (GIE AGSI+)", "units": "% full",
                        "sheet": f"Water year {cc}"})
    return out + eu_storage_flows(p)


def eu_storage_flows(p):
    """Net movement of EU storage by month: withdrawals (+, supply to the market) and injections (-)."""
    d = by_date(read(p, "Daily"), "date")
    if "EU_injection_GWhd" not in d or "EU_withdrawal_GWhd" not in d:
        return []
    last = d.dropna(how="all").index.max()
    m = pd.DataFrame({"Withdrawals": d["EU_withdrawal_GWhd"], "Injections": -d["EU_injection_GWhd"]}).resample("MS").sum(min_count=1)
    if last < last + pd.offsets.MonthEnd(0):
        m = m[m.index < last.to_period("M").to_timestamp()]
    m = m[m.index >= "2021-01-01"]
    return [spec("Storage flows", m, "EU gas storage: withdrawals (+) and injections (-) (GIE AGSI+)", "GWh per month", "stacked_bar")]


def europe_net_imports(p):
    """Net electricity imports (+) / exports (-) by country, monthly (ENTSO-E physical flows): the ten largest
    by absolute volume, the rest folded into Other."""
    d = by_date(read(p, "Net imports"), "date")
    last = d.dropna(how="all").index.max()
    m = d.resample("MS").sum(min_count=1)
    if last < last + pd.offsets.MonthEnd(0):
        m = m[m.index < last.to_period("M").to_timestamp()]
    m = m[m.index >= "2021-01-01"]
    top = m.abs().mean().sort_values(ascending=False).index[:7]
    t = m[top].copy()
    t["Other"] = m.drop(columns=top).sum(axis=1, min_count=1)
    return [spec("Net imports", t, "Europe net electricity imports (+) and exports (-) by country (ENTSO-E)", "GWh per month", "stacked_bar")]


def europe_gas_flows(p):
    """ENTSOG: pipeline gas entering the EU27 from outside the EU by origin country, TWh per month."""
    d = _sheet(p, "Imports by origin", "date")
    if d.empty:
        return []
    last = d.dropna(how="all").index.max()
    m = d.resample("MS").sum(min_count=1) / 1000.0
    if last < last + pd.offsets.MonthEnd(0):
        m = m[m.index < last.to_period("M").to_timestamp()]
    top = m.sum().sort_values(ascending=False).index[:7]
    t = m[top].copy()
    t["Other"] = m.drop(columns=top).sum(axis=1, min_count=1)
    names = {"NO": "Norway", "RU": "Russia", "DZ": "Algeria", "AZ": "Azerbaijan", "LY": "Libya", "TR": "Turkey",
             "UA": "Ukraine", "BY": "Belarus", "MA": "Morocco", "CH": "Switzerland", "RS": "Serbia", "MK": "North Macedonia",
             "BA": "Bosnia and Herzegovina", "MD": "Moldova", "AL": "Albania", "UK": "United Kingdom"}
    t = t.rename(columns=lambda c: names.get(c, c))
    return [spec("Imports by origin", t, "Pipeline gas imported into the EU from outside the EU, by origin (ENTSOG)",
                 "TWh per month", "stacked_bar")]


def eu_lng(p):
    """ALSI: send-out by country per month, and the EU tank inventory (water year)."""
    d = by_date(read(p, "Daily"), "date")
    cols = [c for c in d.columns if str(c).endswith("_sendout_GWhd") and not str(c).startswith("EU_")]
    out = []
    if cols:
        last = d.dropna(how="all").index.max()
        m = d[cols].resample("MS").sum(min_count=1)
        if last < last + pd.offsets.MonthEnd(0):   # drop the month in progress
            m = m[m.index < last.to_period("M").to_timestamp()]
        m = m[m.index >= "2019-01-01"]
        m = m[m.sum().sort_values(ascending=False).index]
        m = m.rename(columns=lambda c: EU_NAMES.get(c.split("_")[0], c.split("_")[0]))
        out.append(spec("Send-out", m, "EU LNG terminal send-out by country (GIE ALSI)", "GWh per month", "stacked_bar"))
    if "EU_inventory_GWh" in d and d["EU_inventory_GWh"].notna().any():
        out.append({"name": "LNG inventory", "water_year": d["EU_inventory_GWh"].dropna().resample("D").interpolate(),
                    "y_decimals": 0, "title": "EU LNG terminal inventory (GIE ALSI)", "units": "GWh",
                    "sheet": "Water year LNG"})
    return out


def netherlands_cbs_gas(p):
    """Netherlands gas balance (CBS 86103NED): monthly TWh, supply items and consumption."""
    d = by_date(read(p, "Monthly"), "month") / 1000.0
    names = {"Production_GWh": "Production", "Imports_pipeline_GWh": "Pipeline imports", "Imports_LNG_GWh": "LNG imports",
             "Exports_pipeline_GWh": "Pipeline exports", "Consumption_GWh": "Consumption"}
    m = d[[c for c in names if c in d]].rename(columns=names).dropna(how="all")
    return [spec("Balance", m, "Netherlands natural gas balance (CBS)", "TWh per month", "line")] if not m.empty else []


def europe_biomethane(p):
    """Biomethane injected into the grids (operator data): monthly TWh, one line per country (France ODRE and Denmark Energinet
    summed from daily, Netherlands CBS monthly)."""
    d = by_date(read(p, "Daily"), "date")
    last = d.dropna(how="all").index.max()
    m = d.resample("MS").sum(min_count=1) / 1000.0
    if pd.notna(last) and last < last + pd.offsets.MonthEnd(0):   # drop the month in progress
        m = m[m.index < last.to_period("M").to_timestamp()]
    try:
        nl = by_date(read(p, "Monthly"), "month") / 1000.0
        m = m.join(nl, how="outer")
    except Exception:  # noqa: BLE001
        pass
    names = {"FR_biomethane": "France (ODRE)", "DK_biomethane": "Denmark (Energinet)", "NL_biomethane": "Netherlands (CBS, green gas)"}
    m = m[[c for c in names if c in m]].dropna(how="all").rename(columns=names)
    return [spec("Total", m, "Biomethane injected into the gas grids (operator / statistical data)", "TWh per month", "line")] if not m.empty else []


def tso_gas_demand_cee(p):
    """Austria (AGGM), Czechia (NET4GAS balance) and Lithuania (Amber Grid) gas consumption: monthly TWh, one line per country."""
    d = by_date(read(p, "Daily"), "date")
    last = d.dropna(how="all").index.max()
    m = d[[c for c in ("AT_total", "CZ_total", "LT_total") if c in d]].resample("MS").sum(min_count=1) / 1000.0
    if last < last + pd.offsets.MonthEnd(0):   # drop the month in progress
        m = m[m.index < last.to_period("M").to_timestamp()]
    m = m.dropna(how="all").rename(columns={"AT_total": "Austria (AGGM)", "CZ_total": "Czechia (NET4GAS balance)", "LT_total": "Lithuania (Amber Grid)"})
    return [spec("Total", m, "Gas consumption: Austria, Czechia, Lithuania (operator data)", "TWh per month", "line")] if not m.empty else []


def tso_gas_demand(p):
    """TSO gas consumption (Germany THE, France ODRE, Spain Enagas): monthly TWh, one line per country, plus Germany and France
    split by sector."""
    d = by_date(read(p, "Daily"), "date")
    last = d.dropna(how="all").index.max()

    def monthly(cols, names):
        m = d[[c for c in cols if c in d]].resample("MS").sum(min_count=1) / 1000.0
        if last < last + pd.offsets.MonthEnd(0):   # drop the month in progress
            m = m[m.index < last.to_period("M").to_timestamp()]
        return m.dropna(how="all").rename(columns=names)
    tot = monthly(["DE_total", "FR_total", "ES_total", "PT_total", "DK_total"],
                  {"DE_total": "Germany", "FR_total": "France", "ES_total": "Spain", "PT_total": "Portugal", "DK_total": "Denmark"})
    de = monthly(["DE_distribution", "DE_industry_power"], {"DE_distribution": "Distribution (SLP)", "DE_industry_power": "Industry & power (RLM)"})
    fr = monthly(["FR_industrial", "FR_distribution"], {"FR_industrial": "Industrial (incl. gas-fired power plants)",
                                                         "FR_distribution": "Public distribution"})
    out = []
    if not tot.empty:
        out.append(spec("Total", tot, "Gas consumption: Germany, France, Spain, Portugal, Denmark (TSO data)", "TWh per month", "line"))
    if not de.empty:
        out.append(spec("Germany", de, "Germany gas consumption by class (Trading Hub Europe)", "TWh per month", "stacked_bar"))
    if not fr.empty:
        out.append(spec("France", fr, "France gas consumption by sector (ODRE)", "TWh per month", "stacked_bar"))
    return out


def tso_gas_demand_extra(p):
    """Further TSO gas consumption (Poland Gaz-System, Romania Transgaz, Finland Gasgrid, Spain Enagas bulletin): monthly TWh, one line
    per country, from the Daily sheet (Spain from the Monthly sheet)."""
    d = by_date(read(p, "Daily"), "date")
    names = {"PL_total": "Poland", "RO_total": "Romania", "FI_total": "Finland", "HR_total": "Croatia"}
    d = d[[c for c in names if c in d]]
    m = pd.DataFrame()
    if not d.empty:
        last = d.dropna(how="all").index.max()
        m = d.resample("MS").sum(min_count=1) / 1000.0
        if last < last + pd.offsets.MonthEnd(0):   # drop the month in progress
            m = m[m.index < last.to_period("M").to_timestamp()]
        m = m.dropna(how="all").rename(columns=names)
    try:
        es = by_date(read(p, "Monthly"), "month")
        if "ES_national" in es:
            m = m.join((es["ES_national"] / 1000.0).rename("Spain (Enagas bulletin)"), how="outer")
    except Exception:  # noqa: BLE001
        pass
    return [spec("Total", m, "Gas consumption: Poland, Romania, Finland, Spain (operator data)", "TWh per month", "line")] if len(m) else []


def ireland_eirgrid(p):
    """EirGrid quarter-hourly system data (Republic of Ireland): monthly GWh by wind, solar, hydro and thermal/other, from the
    Daily sheet."""
    d = by_date(read(p, "Daily"), "date")
    cols = {"IE_Thermal_other": "Thermal & other (gas, oil, peat/coal)", "IE_Wind": "Wind", "IE_Solar": "Solar", "IE_Hydro": "Hydro"}
    d = d[[c for c in cols if c in d]]
    last = d.dropna(how="all").index.max()
    m = d.resample("MS").sum(min_count=1)
    if last < last + pd.offsets.MonthEnd(0):   # drop the month in progress
        m = m[m.index < last.to_period("M").to_timestamp()]
    m = m.dropna(how="all").rename(columns=cols)
    return [spec("Generation", m, "Ireland (Republic) generation by source (EirGrid)", "GWh per month", "stacked_bar")] if len(m) else []


def gb_gas_nts(p):
    """GB NTS gas: demand by sector and supply by entry point, monthly TWh (National Gas Transmission)."""
    d = by_date(read(p, "Daily"), "date")
    last = d.dropna(how="all").index.max()

    def monthly(cols, names):
        m = d[[c for c in cols if c in d]].resample("MS").sum(min_count=1) / 1000.0   # GWh/d -> TWh per month
        if last < last + pd.offsets.MonthEnd(0):   # drop the month in progress
            m = m[m.index < last.to_period("M").to_timestamp()]
        return m.dropna(how="all").rename(columns=names)
    dem = monthly(["ldz_offtake", "powerstations", "industrial_offtake", "interconnector_exports", "storage_injection"],
                  {"ldz_offtake": "LDZ (homes & small business)", "powerstations": "Power stations",
                   "industrial_offtake": "Industrial", "interconnector_exports": "Interconnector exports",
                   "storage_injection": "Storage injection"})
    sup = monthly(["bacton_ukcs", "barrow", "easington", "st_fergus", "teesside", "storage_withdrawal", "interconnector_iuk",
                   "interconnector_bbl"],
                  {"bacton_ukcs": "Bacton UKCS", "barrow": "Barrow", "easington": "Easington (UKCS + Langeled)",
                   "st_fergus": "St Fergus (UKCS + Norway)", "teesside": "Teesside", "storage_withdrawal": "Storage withdrawal",
                   "interconnector_iuk": "IUK imports (Belgium)", "interconnector_bbl": "BBL imports (Netherlands)"})
    out = []
    if not dem.empty:
        out.append(spec("Demand", dem, "GB gas demand by sector (National Gas NTS)", "TWh per month", "stacked_bar"))
    if not sup.empty:
        out.append(spec("Supply", sup, "GB gas supply by entry point (National Gas NTS)", "TWh per month", "stacked_bar"))
    return out


def gb_storage_sites(p):
    """GB gas storage by site (National Gas): month-end stock stacked by site, and monthly net withdrawal (outflow - inflow), TWh."""
    d = by_date(read(p, "Daily"), "date")
    sites = sorted({c[:-6] for c in d.columns if c.endswith("_stock") and not c.startswith(("total", "portal"))})
    stock = d[[f"{s}_stock" for s in sites]].resample("MS").last() / 1000.0
    stock = stock.dropna(how="all").rename(columns={f"{s}_stock": s for s in sites})
    out = []
    if not stock.empty:
        out.append(spec("Stock", stock, "GB gas storage stock by site, month end (National Gas)", "TWh", "stacked_bar"))
    net = pd.DataFrame({s: (d[f"{s}_outflow"] - d[f"{s}_inflow"]) for s in sites if f"{s}_outflow" in d and f"{s}_inflow" in d})
    last = d.dropna(how="all").index.max()
    m = net.resample("MS").sum(min_count=1) / 1000.0
    m = m[m.index < last.to_period("M").to_timestamp()].dropna(how="all")
    if not m.empty:
        out.append(spec("Net withdrawal", m, "GB gas storage net withdrawal by site (National Gas)", "TWh per month", "stacked_bar"))
    return out


def europe_biomethane_stats(p):
    """Biomethane injected into gas grids: monthly national series (GB DESNZ, AT AGGM) as TWh lines, and an annual stacked bar by
    country (Eurostat nrg_bal_c biogases blended into natural gas; United Kingdom after 2019 from the DESNZ monthly sums)."""
    out = []
    try:
        m = by_date(read(p, "Monthly"), "month")
    except Exception:  # noqa: BLE001
        m = pd.DataFrame()
    names = {"GB_biomethane_GWh": "Great Britain (DESNZ)", "AT_biomethane_GWh": "Austria (AGGM)"}
    mm = m[[c for c in names if c in m]] / 1000.0
    if not mm.empty:
        mm = mm.rename(columns=names).dropna(how="all")
        mm = mm[mm.index >= "2019-01-01"]
        out.append(spec("Monthly", mm, "Biomethane injected into the gas grid, monthly (national sources)", "TWh per month", "line"))
    try:
        a = read(p, "Annual")
        a["year"] = pd.to_numeric(a["year"], errors="coerce")
        a = a.dropna(subset=["year"]).set_index("year")
    except Exception:  # noqa: BLE001
        return out
    cn = {"FR": "France", "DE": "Germany", "DK": "Denmark", "IT": "Italy", "NL": "Netherlands", "UK": "United Kingdom", "ES": "Spain",
          "SE": "Sweden", "AT": "Austria", "BE": "Belgium"}
    cols = {c: a[f"{c}_biomethane_TWh"] for c in cn if f"{c}_biomethane_TWh" in a}
    if "UK" in cols and "GB_biomethane_GWh" in m:
        g = m["GB_biomethane_GWh"].dropna()
        gb_y = g.groupby(g.index.year).agg(["sum", "count"])
        gb_y = gb_y[gb_y["count"] == 12]["sum"] / 1000.0
        uk = cols["UK"].copy()
        last = uk.dropna().index.max() if uk.notna().any() else 0
        for y, v in gb_y.items():
            if y > last:
                uk.loc[y] = v
        cols["UK"] = uk.sort_index()
    ann = pd.DataFrame({cn[c]: v for c, v in cols.items()})
    if "EU27_biomethane_TWh" in a:
        rest = a["EU27_biomethane_TWh"] - ann.drop(columns=["United Kingdom"], errors="ignore").sum(axis=1)
        ann["Other EU27"] = rest.clip(lower=0)
    ann = ann[ann.index >= 2012].dropna(how="all")
    ann.index = pd.to_datetime(ann.index.astype(int).astype(str), format="%Y")
    ann = ann[ann.sum().sort_values(ascending=False).index]
    if not ann.empty:
        out.append(spec("Annual", ann, "Biomethane blended into / injected in the gas grid, annual by country (Eurostat; UK after 2019 DESNZ)",
                        "TWh per year", "stacked_bar", date_format="%Y"))
    return out


def norway_gassco(p):
    """Norwegian gas exports by destination (Gassco), monthly TWh stacked."""
    d = by_date(read(p, "Daily"), "date")
    last = d.dropna(how="all").index.max()
    m = d[[c for c in ("NO_to_GB", "NO_to_DE", "NO_to_FR", "NO_to_BE", "NO_other") if c in d]].resample("MS").sum(min_count=1) / 1000.0
    if last < last + pd.offsets.MonthEnd(0):   # drop the month in progress
        m = m[m.index < last.to_period("M").to_timestamp()]
    m = m.dropna(how="all").rename(columns={"NO_to_GB": "Great Britain", "NO_to_DE": "Germany", "NO_to_FR": "France",
                                            "NO_to_BE": "Belgium", "NO_other": "Other (NL, DK, ...)"})
    return [spec("Exports", m, "Norwegian gas exports by destination (Gassco)", "TWh per month", "stacked_bar")] if len(m) else []


def eurostat_gas(p):
    """Eurostat monthly inland gas consumption, TWh per month for the largest consumers, plus the sector split of the total."""
    d = by_date(read(p, "Monthly"), "month")
    ic = d[[c for c in d if c.endswith("_IC")]].dropna(how="all")
    ic.columns = [c[:-3] for c in ic.columns]
    out = []
    big = ic.iloc[-12:].sum().sort_values(ascending=False).index[:8]
    if len(big):
        out.append(spec("Consumption", ic[big] / 1000.0, "Gas consumption, largest EU countries (Eurostat)", "TWh per month", "line"))
    return out


def elering_gas(p):
    """Estonia's Elering gas flows: monthly TWh of Balticconnector and Karksi net flows (+ into Estonia) and consumption."""
    d = by_date(read(p, "Daily"), "date")
    last = d.dropna(how="all").index.max()
    m = d.resample("MS").sum(min_count=1) / 1000.0
    m = m[m.index < last.to_period("M").to_timestamp()].dropna(how="all")
    flows = m[[c for c in ("EE_balticconnector", "EE_karksi") if c in m]].rename(
        columns={"EE_balticconnector": "Balticconnector (+ from Finland)", "EE_karksi": "Karksi (+ from Latvia)"})
    out = []
    if not flows.empty:
        out.append(spec("Border flows", flows, "Estonia net gas flows at Balticconnector and Karksi (Elering)", "TWh per month", "line"))
    if "EE_consumption" in m:
        out.append(spec("Consumption", m[["EE_consumption"]].rename(columns={"EE_consumption": "Estonian gas consumption"}),
                        "Estonia gas consumption (Elering)", "TWh per month", "line"))
    return out


def denmark_gasflow(p):
    """Denmark's Energinet gas balance: monthly TWh of North Sea entries, biogas and German imports (supply) against deliveries to
    Danish consumers, exports to Poland, Sweden and Germany."""
    d = by_date(read(p, "Daily"), "date")
    last = d.dropna(how="all").index.max()

    def monthly(cols, names, sign=1):
        m = (d[[c for c in cols if c in d]].resample("MS").sum(min_count=1) / 1000.0) * sign
        if last < last + pd.offsets.MonthEnd(0):   # drop the month in progress
            m = m[m.index < last.to_period("M").to_timestamp()]
        return m.dropna(how="all").rename(columns=names)
    sup = monthly(["DK_from_north_sea", "DK_from_tyra", "DK_biogas"],
                  {"DK_from_north_sea": "North Sea entry (mainly Norwegian gas for Baltic Pipe)", "DK_from_tyra": "Tyra (Danish fields)", "DK_biogas": "Biomethane"})
    use = monthly(["DK_to_denmark", "DK_to_poland", "DK_to_sweden"],
                  {"DK_to_denmark": "Danish consumers", "DK_to_poland": "Poland (Baltic Pipe)", "DK_to_sweden": "Sweden"}, -1)
    out = []
    if not sup.empty:
        out.append(spec("Supply", sup, "Denmark gas supply by entry (Energinet)", "TWh per month", "stacked_bar"))
    if not use.empty:
        out.append(spec("Deliveries", use, "Denmark gas deliveries and exports (Energinet)", "TWh per month", "stacked_bar"))
    return out


def entsog_norway_entries(p):
    """ENTSOG entry points on the Norwegian border: monthly TWh per point."""
    d = by_date(read(p, "Daily"), "date")
    last = d.dropna(how="all").index.max()
    m = d.resample("MS").sum(min_count=1) / 1000.0
    if last < last + pd.offsets.MonthEnd(0):   # drop the month in progress
        m = m[m.index < last.to_period("M").to_timestamp()]
    m = m.dropna(how="all")
    return [spec("Entries", m, "Norwegian-border entry points in ENTSOG (Emden not reported)", "TWh per month", "stacked_bar")] if len(m) else []


def entsog_point_fixes(p):
    """ENTSOG points dropped by the country-balance classification: monthly TWh per point."""
    d = by_date(read(p, "Daily"), "date")
    last = d.dropna(how="all").index.max()
    m = d.resample("MS").sum(min_count=1) / 1000.0
    if last < last + pd.offsets.MonthEnd(0):   # drop the month in progress
        m = m[m.index < last.to_period("M").to_timestamp()]
    m = m.dropna(how="all")
    return [spec("Points", m, "ENTSOG points outside the country balance (TAP into Greece, Hungary blending exit, Moffat)", "TWh per month", "line")] if len(m) else []


def poland_gazsystem_points(p):
    """Gaz-System entry points: monthly TWh (Belarus Yamal entries, Germany, Ukraine, Czechia, LNG, production)."""
    d = by_date(read(p, "Daily"), "date")
    last = d.dropna(how="all").index.max()
    m = d.resample("MS").sum(min_count=1) / 1000.0
    m = m[m.index < last.to_period("M").to_timestamp()].dropna(how="all")
    cols = [c for c in ("BY_wysokoje", "BY_tietierowka", "DE_pwp", "DE_ontras", "UA_gcp", "CZ_cieszyn", "LNG", "PROD") if c in m]
    return [spec("Entries", m[cols], "Poland gas entry points (Gaz-System)", "TWh per month", "line")] if len(m) and cols else []


def vietnam_gas(p):
    d = _sheet(p, "Production", "date")
    if d.empty or "Natural_gas_mcm_per_day" not in d:
        return []
    d = d[d.index >= "2015-01-01"]
    return [spec("Production", d[["Natural_gas_mcm_per_day"]].apply(pd.to_numeric, errors="coerce")
                 .rename(columns={"Natural_gas_mcm_per_day": "Natural gas"}),
                 "Vietnam natural gas production (NSO)", "mcm/d, monthly average", "line")]


def indonesia_gas(p):
    out = []
    d = _sheet(p, "Production", "date")
    if not d.empty and "Total" in d:
        d = d.drop(columns=[c for c in ("Total_is_sum",) if c in d]).apply(pd.to_numeric, errors="coerce")
        kk = d.drop(columns="Total")
        top = kk.tail(12).mean().nlargest(6).index
        g = kk[top].copy()
        g["Other contractors"] = (d["Total"] - kk[top].sum(axis=1, min_count=1)).clip(lower=0)
        out.append(spec("Production", (g * MCM_PER_MMSCF).round(1),
                        "Indonesia gas production by contractor (Ditjen Migas)", "mcm/d, monthly average",
                        "stacked_bar"))
    try:
        u = read(p, "Utilisation")
    except ValueError:
        u = pd.DataFrame()
    if not u.empty:
        u = u.set_index(u.columns[0])
        u.index = pd.to_datetime(u.index.astype(str).str[:4], format="%Y", errors="coerce")
        u = u[u.index.notna()].sort_index().apply(pd.to_numeric, errors="coerce")
        z = pd.Series(0.0, index=u.index)
        get = lambda c: u[c] if c in u else z   # noqa: E731
        g = pd.DataFrame({"Electricity": get("Electricity"), "Fertiliser": get("Fertiliser"),
                          "Industry": get("Industry"),
                          "Domestic LNG/LPG": get("Domestic_LNG").fillna(0) + get("Domestic_LPG").fillna(0),
                          "Other domestic": get("City_gas").fillna(0) + get("Gas_fuel_BBG").fillna(0)
                          + get("Lifting_own_use").fillna(0),
                          "Pipeline export": get("Pipeline_export"), "LNG export": get("LNG_export")})
        out.append(spec("Utilisation", g, "Indonesia gas utilisation by sector (Ditjen Migas)",
                        "BBTUD, annual average", "stacked_bar", "%Y"))
    return out


def pakistan_gas(p):
    out = []
    d = _sheet(p, "Production", "date")
    if not d.empty:
        g = d[cols(d, "Sindh", "Balochistan", "KPK", "Punjab")].apply(pd.to_numeric, errors="coerce")
        out.append(spec("Production", (g * MCM_PER_MMSCF).round(1),
                        "Pakistan gas production by province (PBS / DGPC)", "mcm/d, monthly average",
                        "stacked_bar"))
    lng = _sheet(p, "LNG imports", "date")
    if not lng.empty and "LNG_USD_thousand" in lng:
        out.append(spec("LNG imports", (pd.to_numeric(lng["LNG_USD_thousand"], errors="coerce") / 1000).round(1)
                        .to_frame("LNG imports"), "Pakistan LNG imports by value (PBS)", "US$ million per month",
                        "stacked_bar"))
    return out

def long_term_energy(p):
    """LONG_TERM_ENERGY.py: long annual history (Ember power, Energy Institute fuels), long format sheets."""
    out = []

    def wide(sheet, iso, variables, start):
        d = read(p, sheet)
        d = d[(d["iso3"].isin([iso] if isinstance(iso, str) else iso)) & d["variable"].isin(variables)]
        if d.empty:
            return pd.DataFrame()
        key = "variable" if isinstance(iso, str) else "iso3"
        w = d.pivot_table(index="year", columns=key, values="value", aggfunc="sum")
        w = w[w.index >= start]
        w.index = pd.to_datetime(w.index.astype(int).astype(str) + "-01-01")
        return w

    fuels_src = "Energy Institute Statistical Review"
    try:
        units = " ".join(str(x) for x in pd.read_excel(p, sheet_name=0).iloc[:, 0].dropna())
        if "Fuels source: Our World in Data" in units:
            fuels_src = "Our World in Data / Energy Institute"
    except Exception:
        pass
    gen = {"Gen_Coal_TWh": "Coal", "Gen_Gas_TWh": "Gas", "Gen_Oil_TWh": "Oil & other fossil",
           "Gen_Nuclear_TWh": "Nuclear", "Gen_Hydro_TWh": "Hydro", "Gen_Wind_TWh": "Wind", "Gen_Solar_TWh": "Solar",
           "Gen_Bio_TWh": "Bioenergy & other renewables"}
    w = wide("Power", "WLD", list(gen), 2000)
    if not w.empty:
        w = w[[c for c in gen if c in w]].rename(columns=gen)
        out.append(spec("World generation", w.round(0), "World electricity generation by fuel (Ember)", "TWh per year",
                        "stacked_bar", date_format="%Y"))
    g = wide("Fuels", "WLD", ["Gas_Production_bcm", "Gas_Consumption_bcm"], 1970)
    if not g.empty:
        g = g.rename(columns={"Gas_Production_bcm": "Production", "Gas_Consumption_bcm": "Consumption"})
        out.append(spec("World gas", g.round(1), f"World natural gas production vs consumption ({fuels_src})",
                        "bcm per year", "line", date_format="%Y"))
    names = {"CHN": "China", "IND": "India", "JPN": "Japan", "KOR": "South Korea", "USA": "United States",
             "DEU": "Germany"}
    c = wide("Fuels", list(names), ["Gas_Consumption_bcm"], 1990)
    if not c.empty:
        c = c[[k for k in names if k in c]].rename(columns=names)
        out.append(spec("Gas consumption", c.round(1), f"Gas consumption: major consumers ({fuels_src})",
                        "bcm per year", "line", date_format="%Y"))
    return out


def macro_drivers(p):
    """MACRO_DRIVERS.py: IMF GDP growth (incl. WEO forecasts) and annual degree days (base 18 C)."""
    out = []

    def annual(sheet, codes, start):
        try:
            d = read(p, sheet)
        except ValueError:
            return pd.DataFrame()
        d = d.set_index("year").apply(pd.to_numeric, errors="coerce")
        d = d[d.index >= start]
        d = d[[c for c in codes if c in d.columns]]
        d.index = pd.to_datetime(d.index.astype(int).astype(str), format="%Y")
        return d

    names = {"WLD": "World", "USA": "United States", "CHN": "China", "IND": "India", "DEU": "Germany",
             "BRA": "Brazil", "IDN": "Indonesia", "THA": "Thailand", "VNM": "Vietnam", "FRA": "France", "POL": "Poland"}
    g = annual("GDP_growth_IMF_pct", ["WLD", "USA", "CHN", "IND", "DEU", "BRA"], 2000)
    if not g.empty:
        out.append(spec("GDP growth", g.rename(columns=names), "Real GDP growth incl. WEO forecasts (IMF DataMapper)",
                        "% y/y", "line", date_format="%Y"))
    c = annual("CDD_18", ["IND", "THA", "VNM", "IDN"], 1991).rename(columns=lambda x: f"{names.get(x, x)} CDD")
    h = annual("HDD_18", ["DEU", "FRA", "POL"], 1991).rename(columns=lambda x: f"{names.get(x, x)} HDD")
    dd = pd.concat([c, h], axis=1)
    if not dd.empty:
        out.append(spec("Degree days", dd, "Cooling degree days (Asia) vs heating degree days (Europe), base 18 C, "
                        "population-weighted cities (NASA POWER)", "degree-C days per year", "line", date_format="%Y"))
    return out


def cameroon_arsel(p):
    """Cameroon ARSEL / SONATREL-ENEO monthly energy balance (rest_of_world/cameroon_arsel_energy_balance.py)."""
    inj = by_date(read(p, "Plant injections"), "month")
    plants = inj.drop(columns=[c for c in ["Total plant injections"] if c in inj.columns]) / 1000
    off = by_date(read(p, "Substation off-take"), "month")
    cust = by_date(read(p, "HT customers"), "month")
    cust = cust.drop(columns=[c for c in ["HT customers total"] if c in cust.columns]) / 1000
    bal = pd.DataFrame({"Plant injections": inj["Total plant injections"] / 1000,
                        "Substation off-take": off["Off-take total"] / 1000})
    return [spec("Plant injections", plants, "Cameroon grid injections by plant (ARSEL / SONATREL-ENEO)", "GWh per month", "stacked_bar"),
            spec("Injections vs off-take", bal, "Cameroon transmission balance: plant injections and substation off-take (ARSEL)", "GWh per month", "line"),
            spec("HT customers", cust, "Cameroon direct HT customer off-take (ARSEL / SONATREL-ENEO)", "GWh per month", "stacked_bar")]


REGISTRY = {
    "cameroon_arsel_energy_balance.xlsx": cameroon_arsel,
    "europe_future_power_capacity.xlsx": None,   # additions / retirements charts drawn by europe/future/EUROPE_POWER_PIPELINE.py itself
    "europe_future_gas_infrastructure.xlsx": None,   # native charts drawn by EUROPE_GAS_INFRA.py itself
    "global_lng_liquefaction_capacity.xlsx": None,   # stacked nameplate-by-month and additions-by-year charts drawn by GLOBAL_LIQUEFACTION.py itself
    "future_capacity_master.xlsx": None,   # master future capacity: native charts drawn by future/FUTURE_CAPACITY_MASTER.py itself
    "us_petroleum_stocks_weekly.xlsx": None,   # week-1-to-52 and water-year charts drawn by EIA_BIG_FOUR_STORAGE.py itself
    "sarawak_energy_annual.xlsx": sarawak_energy,
    "argentina_gas_monthly.xlsx": argentina,
    "gb_gas_nts_daily.xlsx": gb_gas_nts,
    "gb_storage_sites_daily.xlsx": gb_storage_sites,
    "norway_gassco_gas_flows_daily.xlsx": norway_gassco,
    "europe_tso_gas_demand_daily.xlsx": tso_gas_demand,
    "europe_biomethane_operators.xlsx": europe_biomethane,
    "netherlands_cbs_gas_monthly.xlsx": netherlands_cbs_gas,
    "europe_biomethane_statistics.xlsx": europe_biomethane_stats,
    "europe_tso_gas_demand_extra_daily.xlsx": tso_gas_demand_extra,
    "europe_tso_gas_demand_cee_daily.xlsx": tso_gas_demand_cee,
    "eurostat_gas_monthly.xlsx": eurostat_gas,
    "denmark_energinet_gasflow_daily.xlsx": denmark_gasflow,
    "elering_gas_daily.xlsx": elering_gas,
    "entsog_norway_entries_daily.xlsx": entsog_norway_entries,
    "entsog_point_fixes_daily.xlsx": entsog_point_fixes,
    "poland_gazsystem_points_daily.xlsx": poland_gazsystem_points,
    "ember_europe_power_monthly.xlsx": ember_europe,
    "ireland_eirgrid_system_data.xlsx": ireland_eirgrid,
    "brazil_gas_monthly.xlsx": brazil,
    "bolivia_gas_demand_by_sector.xlsx": bolivia,
    "uruguay_gas_demand_by_sector.xlsx": uruguay,
    "peru_gas_demand_by_sector.xlsx": peru,
    "chile_gas_imports.xlsx": chile_imports,
    "chile_power_by_type.xlsx": chile_power,
    "brazil_power_generation_daily.xlsx": power_daily("Brazil power generation by type (ONS)"),
    "brazil_power_generation_by_plant.xlsx": None,   # top-plant charts drawn by BRAZIL_ONS_GENERATION_BY_PLANT.py itself
    "colombia_power_generation_daily.xlsx": power_daily("Colombia power generation by type (XM)"),
    "panama_power_generation_daily.xlsx": power_daily("Panama power generation by type (CND)"),
    "costa_rica_power_generation_daily.xlsx": power_daily("Costa Rica power generation by type (CENCE)"),
    "nicaragua_power_generation_daily.xlsx": power_daily("Nicaragua power generation by type (CNDC)"),
    "south_america_power_by_type.xlsx": sa_power,
    "argentina_power_generation_daily.xlsx": power_daily("Argentina power generation by type (CAMMESA)"),
    "uruguay_power_generation_daily.xlsx": power_daily("Uruguay power generation by type (ADME)"),
    "bolivia_power_generation_daily.xlsx": power_daily("Bolivia power generation by type (CNDC)"),
    "ecuador_power_generation_daily.xlsx": power_daily("Ecuador power generation by type (CENACE)"),
    "peru_power_generation_daily.xlsx": power_daily("Peru power generation by type (COES)"),
    "chile_power_generation_daily.xlsx": power_daily("Chile power generation by type (CEN)"),
    "central_america_power_by_type.xlsx": sa_power,
    "guatemala_power_generation_daily.xlsx": power_daily("Guatemala power generation by type (AMM)"),
    "honduras_power_generation_daily.xlsx": honduras_power,
    "nigeria_power_generation_quarterly.xlsx": nigeria_power,
    "el_salvador_power_generation_daily.xlsx": power_daily("El Salvador power generation by type (SIGET, monthly net)"),
    # Caribbean
    "puerto_rico_power_generation_daily.xlsx": power_daily("Puerto Rico power generation by type (EIA-923)"),
    "dominican_republic_power_generation_daily.xlsx": power_daily("Dominican Republic power generation by type (OC-SENI)"),
    "puerto_rico_gas.xlsx": gas_use("Puerto Rico gas use"),
    "jamaica_power_generation_daily.xlsx": power_annual("Jamaica power generation by type (MSET / JPS, annual)"),
    # Paraguay: monthly rows (first of month); second chart = own use vs energy ceded to Brazil / Argentina
    "paraguay_power_generation_daily.xlsx": paraguay_power,
    "jamaica_gas.xlsx": jamaica_gas,
    "dominican_republic_gas.xlsx": gas_use("Dominican Republic gas use (gas burned for power, SIE)"),
    "colombia_gas_demand_by_sector.xlsx": colombia,
    "ecuador_gas.xlsx": ecuador,
    "panama_gas.xlsx": panama_gas,
    "trinidad_gas.xlsx": trinidad,
    "nigeria_nnpc_gas_monthly.xlsx": nigeria_nnpc,
    "el_salvador_gas.xlsx": el_salvador_gas,
    "ireland_gas_demand_daily.xlsx": ireland_demand,
    "ireland_gas_supply_daily.xlsx": ireland_supply,
    "ireland_gas_combined_daily.xlsx": ireland_combined,
    "ireland_gni_transparency_daily.xlsx": ireland_gni,
    "ireland_smartgrid_15min.xlsx": ireland_smartgrid,
    "mexico_demanda_nacional_daily.xlsx": mexico,
    "miso_fuel_mix_daily.xlsx": fuel_mix("MISO fuel mix", "MW (daily mean)"),
    "miso_gas_burn_daily.xlsx": miso_gas_burn,
    "ercot_gas_burn_daily.xlsx": ercot_gas_burn,
    "turkey_generation_mix_dashboard_daily.xlsx": fuel_mix("Turkey generation mix", "MW"),
    "south_africa_generation_mix_daily.xlsx": south_africa,
    "puertorico_generation_monthly.xlsx": puertorico,
    "china_nbs_clean_energy_products_monthly.xlsx": china_nbs_series,
    "china_nbs_energy_production_monthly.xlsx": china_nbs_series,
    "china_nbs_industrial_output_monthly.xlsx": china_nbs_series,
    "china_nbs_market_prices_10day.xlsx": china_nbs_series,
    "china_nbs_capacity_utilization_quarterly.xlsx": china_nbs_series,
    "china_nbs_ppi_monthly.xlsx": china_nbs_series,
    "china_nbs_cpi_monthly.xlsx": china_nbs_series,
    "china_nbs_industrial_profits_monthly.xlsx": china_nbs_series,
    "china_nbs_fixed_asset_investment_monthly.xlsx": china_nbs_series,
    "china_nbs_retail_sales_monthly.xlsx": china_nbs_series,
    "china_fx_usd_daily.xlsx": china_fx_usd,
    "china_ndrc_gas_monthly.xlsx": lambda p: china_nbs_series(p, "NDRC"),
    "china_shpgx_lng_prices_daily.xlsx": lambda p: china_nbs_series(p, "Shanghai Petroleum and Natural Gas Exchange"),
    "china_nea_capacity_monthly.xlsx": lambda p: china_nbs_series(p, "NEA"),
    "china_nea_consumption_monthly.xlsx": lambda p: china_nbs_series(p, "NEA"),
    "china_gacc_energy_imports_monthly.xlsx": lambda p: china_nbs_series(p, "GACC customs"),
    "giignl_contracted_vs_spot_annual.xlsx": giignl,
    "singapore_power.xlsx": singapore_power,
    # South & Southeast Asia (Ember fallback until each country's raw feed is in)
    "south_southeast_asia_power_by_type.xlsx": sa_power,
    "south_southeast_asia_power_by_type_annual.xlsx": sa_power_annual,
    "west_africa_power_by_type.xlsx": sa_power,
    "west_africa_power_by_type_annual.xlsx": sa_power_annual,
    "malaysia_power_generation_daily.xlsx": power_and_demand("Malaysia (Peninsular) power generation by fuel (GSO)",
                                                             "Malaysia (Peninsular) system demand (GSO)"),
    "pakistan_power_generation_daily.xlsx": power_daily("Pakistan power generation by fuel, national grid + K-Electric "
                                                        "where filed (CPPA-G / NEPRA FCA filings; KE from NEPRA KE "
                                                        "decisions)"),
    "pakistan_power_hourly.xlsx": power_daily("Pakistan power generation by fuel, CPPA-G hourly plant data "
                                              "(Dec 2025 - May 2026 snapshot)"),
    "india_power_generation_daily.xlsx": power_and_demand("India power generation by source (CEA daily report + NITI "
                                                          "Aayog ICED renewables)",
                                                          "India peak demand met and average demand (Grid-India via "
                                                          "NITI Aayog ICED)"),
    "nepal_power_generation_daily.xlsx": power_and_demand("Nepal power generation (NEA Load Dispatch Centre, hydro)",
                                                          "Nepal peak demand (NEA LDC)"),
    "philippines_power_generation_daily.xlsx": power_and_demand("Philippines power generation by fuel (IEMOP WESM "
                                                                "schedules; geothermal in Other)",
                                                                "Philippines WESM demand (IEMOP)"),
    "vietnam_power_generation_daily.xlsx": power_and_demand("Vietnam power generation by source (EVN / NSMO daily; "
                                                            "rooftop solar estimated)",
                                                            "Vietnam peak demand (EVN / NSMO)"),
    "sri_lanka_power_generation_daily.xlsx": power_and_demand("Sri Lanka power generation by source (PUCSL / CEB)",
                                                              "Sri Lanka total dispatch (PUCSL / CEB)"),
    "singapore_power_generation_daily.xlsx": power_and_demand("Singapore power generation by type (EMC / NEMS metered)",
                                                              "Singapore system demand (EMA)"),
    "bhutan_power_generation_daily.xlsx": power_and_demand("Bhutan power generation (BPSO, hydro)",
                                                           "Bhutan peak demand (BPSO)"),
    "india_power_prices.xlsx": india_iex,
    "india_gas.xlsx": india_gas,
    "thailand_gas.xlsx": thailand_gas,
    "vietnam_gas.xlsx": vietnam_gas,
    "indonesia_gas.xlsx": indonesia_gas,
    "pakistan_gas.xlsx": pakistan_gas,
    "bangladesh_gas.xlsx": bangladesh_gas,
    "india_npp_generation_daily.xlsx": india_npp_generation,
    "india_hydro_reservoirs.xlsx": india_reservoirs,
    "india_coal_stocks.xlsx": india_coal,
    "bangladesh_power_generation_daily.xlsx": power_and_demand("Bangladesh power generation by fuel (PGCB)",
                                                               "Bangladesh served demand (PGCB)"),
    "thailand_hydro_reservoirs.xlsx": thailand_reservoirs,
    "thailand_power_generation_daily.xlsx": thailand_power,
    "philippines_dam_levels.xlsx": philippines_dams,
    "philippines_power_market.xlsx": philippines_market,
    "malaysia_power_prices.xlsx": malaysia_smp,
    "indonesia_renewable_capacity.xlsx": power_capacity("Indonesia renewable installed capacity (ESDM EBTKE; renewables only)"),
    "singapore_power_prices.xlsx": singapore_usep,
    "sri_lanka_hydro_reservoirs.xlsx": sri_lanka_reservoirs,
    "cambodia_power_generation.xlsx": cambodia_power,
    "pakistan_hydro_reservoirs.xlsx": pakistan_reservoirs,
    "india_power_capacity.xlsx": power_capacity("India installed capacity (CEA)"),
    "bangladesh_power_capacity.xlsx": power_capacity("Bangladesh installed capacity (BPDB)"),
    "sri_lanka_power_capacity.xlsx": power_capacity("Sri Lanka installed capacity (PUCSL plant list)"),
    "philippines_power_capacity.xlsx": power_capacity("Philippines installed capacity (DOE, year end; on- and off-grid)"),
    "malaysia_power_capacity.xlsx": power_capacity("Malaysia (Peninsular) installed capacity (GSO plant list)"),
    "singapore_gas.xlsx": singapore_gas,
    "henry_hub_daily.xlsx": henry_hub,
    "brent_wti_daily.xlsx": brent_wti,
    "brent_forward_curve.xlsx": brent_forward_curve,
    "ttf_forward_curve.xlsx": ttf_forward_curve,
    "jkm_forward_curve.xlsx": jkm_forward_curve,
    "fx_eur_brl_usd_daily.xlsx": fx_eur_brl_usd,
    "us_gas.xlsx": us_gas,
    "texas_gas_monthly.xlsx": texas_gas,
    "texas_production_forecast.xlsx": texas_production_forecast,
    "texas_demand_regression.xlsx": texas_demand_regression,
    "gulf_coast_gas_balance.xlsx": gulf_coast_balance,
    "haynesville_cost_curve.xlsx": haynesville_cost_curve,
    "oil_cost_curve.xlsx": oil_cost_curve,
    "mexico_gas.xlsx": mexico_gas,
    "us_mexico_pipeline_capacity.xlsx": us_mexico_pipeline_capacity,
    "canada_gas.xlsx": canada_gas,
    "canada_power_generation_daily.xlsx": canada_power,
    "canada_ieso_generation_daily.xlsx": canada_ieso,
    "canada_provincial_power_daily.xlsx": canada_provinces,
    "canada_cer_gas.xlsx": canada_cer_gas,
    "canada_cer_power.xlsx": canada_cer_power,
    # Australia and New Zealand
    "nz_power_generation_daily.xlsx": power_daily("New Zealand power generation by source (Electricity Authority EMI)"),
    "au_nem_power_generation_daily.xlsx": au_nem_power,
    "au_nem_prices.xlsx": au_nem_prices,
    "au_wem_power_generation_daily.xlsx": power_daily("Western Australia (WEM) power generation by source (AEMO)"),
    "au_power_capacity.xlsx": capacity_with_storage("Australia registered generating capacity (AEMO, NEM + WEM)"),
    "nz_power_capacity.xlsx": capacity_with_storage("New Zealand installed generating capacity (MBIE)"),
    "au_gas.xlsx": au_gas,
    "au_gas_prices.xlsx": au_gas_prices,
    # one-off future workbooks (future/*.py)
    "north_america_future.xlsx": future_workbook,
    "south_america_future.xlsx": future_workbook,
    "australia_nz_future.xlsx": future_workbook,
    "au_gas_hub_prices.xlsx": au_gas_hub_prices,
    "au_wa_gas.xlsx": au_wa_gas,
    "au_rooftop_solar.xlsx": au_rooftop_solar,
    "au_hydro_storage.xlsx": au_hydro_storage,
    "nz_gas.xlsx": nz_gas,
    "north_america_power_by_type.xlsx": sa_power,
    "us_power_capacity.xlsx": us_capacity,
    "united_kingdom_power_capacity_monthly.xlsx": gb_capacity,
    "ireland_power_capacity_monthly.xlsx": ie_capacity,
    "denmark_power_capacity_monthly.xlsx": dk_capacity,
    "norway_power_capacity_monthly.xlsx": no_capacity,
    "turkey_power_capacity_monthly.xlsx": tr_capacity,
    "hungary_power_capacity_monthly.xlsx": cee_capacity("Hungary installed capacity, month-end (MAVIR, gross incl. rooftop PV)"),
    "czechia_power_capacity_monthly.xlsx": cee_capacity("Czechia installed capacity, month-end (ERU; coal = all steam plant)"),
    "switzerland_power_capacity_monthly.xlsx": cee_capacity("Switzerland installed capacity, month-end (BFE / Pronovo register, rebuilt)"),
    "poland_power_capacity_quarterly.xlsx": cee_capacity("Poland renewable capacity at quarter end (URE register, partial)", quarterly=True),
    "france_power_capacity_monthly.xlsx": cee_capacity("France installed capacity, month-end (ODRE register, rebuilt)"),
    "spain_power_capacity_monthly.xlsx": cee_capacity("Spain installed capacity, month-end (Red Electrica REData)"),
    "portugal_power_capacity_monthly.xlsx": pt_capacity,
    "canada_power_capacity.xlsx": power_capacity("Canada installed generating capacity (StatCan, annual)"),
    "mexico_power_capacity.xlsx": power_capacity("Mexico installed generating capacity (Ember - no raw feed, annual)"),   # Ember fallback for Canada and Mexico (same layout)
    "latin_america_industrial_gas_users.xlsx": industrial_gas_users,   # static plant register, category axis
    "south_america_power_prices_daily.xlsx": sa_power_prices,
    "south_america_gas_balance.xlsx": sa_gas_balance,
    "south_america_gas_burn_power.xlsx": sa_gas_burn_power,
    "south_america_prices_vs_hydro.xlsx": None,   # two-panel charts drawn by SA_PRICES_VS_HYDRO.py itself
    "brazil_hydro_reservoirs.xlsx": brazil_hydro,
    "colombia_hydro_reservoirs.xlsx": colombia_hydro,
    "argentina_hydro_reservoirs.xlsx": argentina_hydro,
    "chile_hydro_reservoirs.xlsx": chile_hydro,
    "south_america_coal_production.xlsx": sa_coal,
    "peru_hydro_reservoirs.xlsx": peru_hydro,
    "ecuador_hydro_reservoirs.xlsx": ecuador_hydro,
    "uruguay_hydro_reservoirs.xlsx": uruguay_hydro,
    "south_america_rainfall_daily.xlsx": south_america_rainfall,
    # installed generation capacity by technology (standard sheet "Monthly")
    "brazil_power_capacity.xlsx": power_capacity("Brazil installed generation capacity (ANEEL)"),
    "argentina_power_capacity.xlsx": power_capacity("Argentina installed generation capacity (CAMMESA)"),
    "chile_power_capacity.xlsx": power_capacity("Chile installed generation capacity (CNE)"),
    "colombia_power_capacity.xlsx": power_capacity("Colombia installed generation capacity (XM)"),
    "uruguay_power_capacity.xlsx": power_capacity("Uruguay installed generation capacity (MIEM / DNE)"),
    "bolivia_power_capacity.xlsx": power_capacity("Bolivia installed generation capacity (CNDC)"),
    "ecuador_power_capacity.xlsx": power_capacity("Ecuador installed generation capacity (ARCONEL)"),
    "peru_power_capacity.xlsx": power_capacity("Peru installed generation capacity (COES)"),
    "paraguay_power_capacity.xlsx": power_capacity("Paraguay installed generation capacity (ANDE)"),
    # Europe: ENTSO-E prices and GIE storage / LNG (per-country ENTSO-E workbooks are registered below the dict)
    "europe_power_prices_daily.xlsx": europe_prices,
    "eu_gas_storage_daily.xlsx": eu_gas_storage,
    "eu_lng_terminals_daily.xlsx": eu_lng,
    "europe_cross_border_flows_daily.xlsx": europe_net_imports,
    "europe_gas_flows_daily.xlsx": europe_gas_flows,
    "long_term_energy.xlsx": long_term_energy,
    # these build their own charts in their pull scripts:
    "rhine_kaub_level_daily.xlsx": None,
    "gatun_lake_level.xlsx": None,
    "eia930_fuel_mix_daily.xlsx": None,
    "lng_feedgas_daily.xlsx": None,
    "macro_drivers.xlsx": macro_drivers,
}


# ---- South Korea (KPX EPSIS pulls, south_korea/SOUTH_KOREA_EPSIS.py) ----
def south_korea_generation(p):
    d = by_date(read(p, "Data"), "month")
    d = d[d.index >= "2015-01-01"]
    d = d[d["Total_GWh"].notna()]
    g = pd.DataFrame({"Hydro": d["Hydro_GWh"], "Gas": d["Gas_GWh"], "Wind": d["Wind_GWh"], "Solar": d["Solar_GWh"],
                      "Coal": d["Coal_GWh"], "Nuclear": d["Nuclear_GWh"],
                      "Bioenergy": d["Bioenergy_GWh"] + d["Waste_GWh"],
                      "Other (oil, fuel cells, pumped storage, other)": d[["Oil_GWh", "Fuel_Cell_GWh", "IGCC_GWh", "Ocean_GWh",
                                                                           "Pumped_Storage_GWh", "Other_GWh"]].sum(axis=1)}).fillna(0)
    return [spec("Generation", g, "South Korea power generation by fuel (KPX EPSIS, KPX power market)", "GWh per month",
                 "stacked_bar")]


def south_korea_smp(p):
    m = by_date(read(p, "Monthly"), "month")
    out = [spec("SMP", m[["SMP_Land_KRW_per_kWh", "SMP_Jeju_KRW_per_kWh"]].rename(
        columns={"SMP_Land_KRW_per_kWh": "Mainland", "SMP_Jeju_KRW_per_kWh": "Jeju"}).dropna(how="all"),
        "South Korea system marginal price, monthly (KPX EPSIS)", "KRW per kWh")]
    h = by_date(read(p, "Marginal fuel"), "month")
    mf = pd.DataFrame({"Gas": h["LNG_hours"], "Oil": h["Oil_hours"], "Coal": h["Anthracite_hours"] + h["Bituminous_hours"],
                       "Nuclear": h["Nuclear_hours"], "Other / none": h["None_hours"]}).fillna(0)
    out.append(spec("Marginal fuel", mf, "South Korea: hours each fuel set the mainland SMP (KPX EPSIS)", "hours per month",
                    "stacked_bar"))
    d = by_date(read(p, "Daily"), "date")
    out.append(spec("Daily", d[["Weighted_avg"]].rename(columns={"Weighted_avg": "Mainland SMP, daily weighted average"}).dropna(),
                    "South Korea mainland SMP, daily weighted average (KPX EPSIS)", "KRW per kWh", "line", "%b/%y"))
    return out


def south_korea_demand(p):
    d = by_date(read(p, "Daily"), "date")
    m = pd.DataFrame({"Peak demand": d["Peak_Demand_MW"].resample("MS").max() / 1000,
                      "Minimum demand": d["Min_Demand_MW"].resample("MS").min() / 1000,
                      "Supply capability": d["Supply_Capability_MW"].resample("MS").mean() / 1000})
    m = complete_months(d, m)
    return [spec("Demand", m[m.index >= "2018-01-01"].dropna(how="all"),
                 "South Korea monthly peak and minimum demand and supply capability (KPX EPSIS)", "GW", "line")]


def south_korea_gas(p):
    d = by_date(read(p, "Annual"), "year")
    g = d[["Gas_kt"]].rename(columns={"Gas_kt": "LNG burned by power generators"}).dropna()
    return [spec("Gas for power", g[g.index >= "2000-01-01"], "South Korea LNG used for power generation (KPX EPSIS)",
                 "1,000 tonnes per year", "stacked_bar", "%Y")]


def south_korea_lng(p):
    d = by_date(read(p, "Data"), "month")
    d = d[d.index >= "2015-01-01"]
    names = {"Oceania": "Oceania", "North_America": "North America", "Latin_America": "Latin America",
             "Middle_East": "Middle East", "Asia": "Asia", "Africa": "Africa", "Europe": "Europe", "Russia": "Russia",
             "Other": "Other"}
    mt = pd.DataFrame({v: d[f"{k}_Weight_t"] / 1e6 for k, v in names.items()}).dropna(how="all")
    px = d[["Total_Price_USD_per_t"]].rename(columns={"Total_Price_USD_per_t": "Import unit price (value / weight)"}).dropna()
    return [spec("LNG imports", mt, "South Korea LNG imports by origin region (KOGAS)", "million tonnes per month", "stacked_bar"),
            spec("LNG price", px, "South Korea LNG import unit price (KOGAS, value / weight)", "US$ per tonne", "line")]


def south_korea_kogas(p):
    """KOGAS supply files (data.go.kr): each file on its own basis, shown side by side, never netted."""
    out = []
    m = by_date(read(p, "Monthly"), "month")
    use = {"Power_supply_t": "Power generation", "City_gas_supply_t": "City gas"}
    cols = {k: v for k, v in use.items() if k in m and m[k].notna().any()}
    if cols:
        out.append(spec("Supply by use", (m[list(cols)] / 1e6).rename(columns=cols).dropna(how="all"),
                        "South Korea KOGAS gas supply by use (KOGAS regional-headquarters file)", "Mt per month",
                        "stacked_bar"))
    so = {"Terminal_sendout_t": "LNG terminal send-out", "Supply_all_regions_t": "Supply, all regional headquarters"}
    cols = {k: v for k, v in so.items() if k in m and m[k].notna().any()}
    if cols:
        out.append(spec("Terminal send-out", (m[list(cols)] / 1e6).rename(columns=cols).dropna(how="all"),
                        "South Korea KOGAS LNG terminal send-out and regional supply", "Mt per month", "line"))
    try:
        d = by_date(read(p, "Daily power"), "date")
        out.append(spec("Daily gas for power", daily((d[["Power_gas_supply_t"]] / 1000.0).rename(
            columns={"Power_gas_supply_t": "Gas supplied for power generation"}).dropna(), "2021-01-01"),
            "South Korea KOGAS gas supplied for power generation (daily)", "kt per day", "line", "%b/%y"))
    except Exception:  # noqa: BLE001 - sheet not yet stored
        pass
    try:
        a = by_date(read(p, "Annual stock"), "year")
        st = {"Stock_t": "Stock", "Max_operating_stock_t": "Maximum operating stock", "Min_operating_stock_t": "Minimum operating stock"}
        out.append(spec("Annual stock", (a[[c for c in st if c in a]] / 1e6).rename(columns=st).dropna(how="all"),
                        "South Korea KOGAS natural gas stock and operating stock limits (annual)", "Mt", "line", "%Y"))
    except Exception:  # noqa: BLE001
        pass
    try:
        a = by_date(read(p, "Annual sales by use"), "year")
        nm = {"City_gas_residential_business_heating_kt": "City gas: residential and business heating",
              "City_gas_general_kt": "City gas: general", "City_gas_industrial_kt": "City gas: industrial",
              "City_gas_cooling_heating_kt": "City gas: cooling/heating", "City_gas_transport_kt": "City gas: transport",
              "City_gas_other_kt": "City gas: other", "Power_kt": "Power generation"}
        out.append(spec("Annual sales by use", (a[[c for c in nm if c in a]] / 1000.0).rename(columns=nm).dropna(how="all"),
                        "South Korea KOGAS gas sales by use (annual)", "Mt per year", "stacked_bar", "%Y"))
    except Exception:  # noqa: BLE001
        pass
    return out


def south_korea_kesis(p, start="2018-01-01"):
    """KEEI Monthly Energy Statistics: gas use by sector, LNG imports by country, LNG stock, city gas use, LNG for power."""
    out = []
    c = by_date(read(p, "Gas consumption"), "month")
    c = c[c.index >= start]
    nm = {"Electricity_only_kt": "Power (electricity-only)", "CHP_and_heat_only_kt": "CHP and heat plants",
          "Gas_manufacturing_kt": "City gas manufacturing", "Transformation_own_use_kt": "Transformation own use",
          "Industry_kt": "Industry (direct)"}
    cols = {k: v for k, v in nm.items() if k in c and c[k].notna().any()}
    if cols:
        out.append(spec("Gas use by sector", (c[list(cols)] / 1000.0).rename(columns=cols).dropna(how="all"),
                        "South Korea natural gas consumption by sector (KEEI Monthly Energy Statistics)", "Mt per month",
                        "stacked_bar"))
    g = by_date(read(p, "Gas imports"), "month")
    g = g[g.index >= start]
    ctry = [x for x in g.columns if x.endswith("_kt") and x != "Total_kt"]
    if ctry and "Total_kt" in g:
        w = g[ctry].rename(columns=lambda x: x[:-3].replace("_", " "))
        w = w[w.sum().sort_values(ascending=False).index]
        w["Other"] = (g["Total_kt"] - g[ctry].sum(axis=1)).clip(lower=0)
        out.append(spec("LNG imports by country", (w / 1000.0).dropna(how="all"),
                        "South Korea LNG imports by country (KEEI Monthly Energy Statistics, KITA data)", "Mt per month",
                        "stacked_bar"))
    o = by_date(read(p, "Gas overview"), "month")
    if "Stock_kt" in o and o["Stock_kt"].notna().sum() > 24:
        lvl = o["Stock_kt"].dropna()
        last = lvl.index.max()
        title = "South Korea LNG stock, month-end (KEEI)"
        if "Stock_change_kt" in o:
            # KEEI printed the stock level to its last .xlsx issue and prints the monthly stock change since (positive = draw):
            # DERIVED level = last published level less the cumulative published changes (checked over Jul 2023 - Jun 2024,
            # where both exist: within 15 kt of the published level)
            ch = o["Stock_change_kt"][o.index > last].dropna()
            if len(ch) and ch.index.min() == last + pd.DateOffset(months=1) and \
                    len(ch) == (ch.index.max().to_period("M") - last.to_period("M")).n:
                lvl = pd.concat([lvl, lvl.iloc[-1] - ch.cumsum()])
                title = (f"South Korea LNG stock, month-end (KEEI; published to {last:%b %Y}, then DERIVED from KEEI's "
                         "monthly stock changes)")
        lvl.index = lvl.index + pd.offsets.MonthEnd(0)
        out.append({"name": "LNG stock", "sheet": "Water year - LNG stock",
                    "water_year": lvl.resample("D").interpolate(limit=31, limit_area="inside"), "title": title,
                    "units": "kt", "y_decimals": 0})
    try:
        cg = by_date(read(p, "City gas"), "month")
        cg = cg[cg.index >= start]
        nm = {"Residential_TJ": "Residential", "Commercial_public_TJ": "Commercial and public", "Industry_TJ": "Industry",
              "Transport_TJ": "Transport", "Power_and_heat_input_TJ": "Power and heat plants"}
        cols = {k: v for k, v in nm.items() if k in cg and cg[k].notna().any()}
        if cols:
            out.append(spec("City gas use", (cg[list(cols)] / 1000.0).rename(columns=cols).dropna(how="all"),
                            "South Korea city gas consumption by sector (KEEI Monthly Energy Statistics)", "PJ per month",
                            "stacked_bar"))
    except Exception:  # noqa: BLE001
        pass
    try:
        f = by_date(read(p, "Fuel for power"), "month")
        f = f[f.index >= start]
        if "LNG_kt" in f:
            out.append(spec("LNG for power", f[["LNG_kt"]].rename(columns={"LNG_kt": "LNG burned for power generation"}).dropna(),
                            "South Korea LNG burned for power generation (KEEI Monthly Energy Statistics)", "kt per month",
                            "line"))
    except Exception:  # noqa: BLE001
        pass
    return out


REGISTRY.update({
    "south_korea_lng_imports_monthly.xlsx": south_korea_lng,
    "south_korea_gas_kogas.xlsx": south_korea_kogas,
    "south_korea_kesis_monthly.xlsx": south_korea_kesis,
    "south_korea_power_generation_monthly.xlsx": south_korea_generation,
    "south_korea_power_capacity.xlsx": power_capacity("South Korea installed capacity by fuel (KPX EPSIS)"),
    "south_korea_smp.xlsx": south_korea_smp,
    "south_korea_demand_daily.xlsx": south_korea_demand,
    "south_korea_gas_power_use.xlsx": south_korea_gas,
    "south_korea_fx_usd_daily.xlsx": lambda p: [spec("Daily", daily(by_date(read(p, "Data"), "date")[["KRW_per_USD"]].rename(
        columns={"KRW_per_USD": "Won per US$ (Fed H.10)"}).dropna(), "2021-01-01"),
        "South Korea won per US dollar (Federal Reserve H.10, daily)", "KRW per US$", "line", "%b/%y")],
})


# Europe: one generation and one capacity workbook per ENTSO-E country (country list in europe/europe_countries.py)
try:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "europe"))
    from europe_countries import COUNTRIES as _EU_COUNTRIES  # noqa: E402
    for _name, _slug, _zones in _EU_COUNTRIES.values():
        REGISTRY[f"{_slug}_power_generation_daily.xlsx"] = power_daily(f"{_name} power generation by type (ENTSO-E)", drop_partial=True)
        REGISTRY[f"{_slug}_power_capacity.xlsx"] = power_capacity(f"{_name} installed generating capacity (ENTSO-E, annual)")
    REGISTRY["switzerland_swissgrid_power_daily.xlsx"] = power_daily(
        "Switzerland power generation by type (Swissgrid / BFE)", drop_partial=True)
    def _dk_energinet(p):
        d = by_date(read(p, "Daily"), "date")
        m = complete_months(d, d.resample("MS").sum(min_count=1) / 1000)
        m = m[m.index >= "2021-01-01"]
        m = m[[c for c in ("Load_MWh", "Production_MWh", "NetImports_MWh", "PowerToHeat_MWh") if c in m]].rename(columns=lambda c: c.replace("_MWh", "_GWh"))
        return [spec("Load and supply", m, "Denmark consumption, production and net imports (Energinet settlement)", "GWh per month", "line")]
    REGISTRY["denmark_energinet_load_daily.xlsx"] = _dk_energinet
    def _es_ree(p):
        d = by_date(read(p, "Daily"), "date")
        m = complete_months(d, d.resample("MS").sum(min_count=1) / 1000)
        m = m[m.index >= "2021-01-01"]
        m = m[[c for c in ("Morocco_MWh", "Andorra_MWh") if c in m]].rename(columns=lambda c: c.replace("_MWh", "_GWh"))
        return [spec("Exchanges", m, "Spain net imports from Morocco and Andorra (REE, negative = export)", "GWh per month", "line")]
    REGISTRY["spain_ree_exchanges_daily.xlsx"] = _es_ree
    def _si_pump(p):
        d = by_date(read(p, "Daily"), "date")
        m = complete_months(d, d.resample("MS").sum(min_count=1) / 1000)
        m = m[m.index >= "2021-01-01"]
        m = m[["PumpedStorageConsumption_MWh"]].rename(columns=lambda c: c.replace("_MWh", "_GWh"))
        return [spec("Pumping", m, "Slovenia electricity used for pumped storage (SiStat annual statistic, daily shape from ENTSO-E)", "GWh per month", "line")]
    REGISTRY["slovenia_sistat_pumping_daily.xlsx"] = _si_pump
    REGISTRY["netherlands_cbs_power_daily.xlsx"] = power_daily(
        "Netherlands power generation by type (CBS)", drop_partial=True)
    REGISTRY["germany_eurostat_power_daily.xlsx"] = power_daily(
        "Germany power generation by type (Eurostat/Destatis, ENTSO-E after the latest month)", drop_partial=True)
    for _n, _f in (("Italy", "italy"), ("Poland", "poland"), ("Bulgaria", "bulgaria"), ("Romania", "romania")):
        REGISTRY[f"{_f}_eurostat_power_daily.xlsx"] = power_daily(
            f"{_n} power generation by type (Eurostat, ENTSO-E after the latest month)", drop_partial=True)
    REGISTRY["great_britain_power_generation_daily.xlsx"] = power_daily(
        "Great Britain power generation by type (Elexon BMRS + NESO)", drop_partial=True)
except ImportError:   # europe/ not alongside this file (e.g. the copy in output/Python Scripts)
    pass


def _drop_old_chart_sheets(path):
    """Charts are rebuilt from scratch each run; remove last run's chart sheets so renamed/retired ones don't linger."""
    from openpyxl import load_workbook
    wb = load_workbook(path)
    old = [n for n in wb.sheetnames if n == "Chart" or n.startswith("Chart - ")]
    if old:
        for n in old:
            del wb[n]
        root, ext = os.path.splitext(path)
        tmp = f"{root}.tmp{os.getpid()}{ext}"
        try:
            wb.save(tmp)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)


def _order_chart_sheets(path, names):
    """Chart sheets straight after the Units tab, in registry order (each add inserts at position 1)."""
    from openpyxl import load_workbook
    wb = load_workbook(path)
    present = [n for n in names if n in wb.sheetnames]
    if len(present) < 2:
        return
    sheets = {ws.title: ws for ws in wb._sheets}
    rest = [ws for ws in wb._sheets if ws.title not in present]
    head = rest[:1] if rest and rest[0].title.lower() in ("units", "notes") else []
    wb._sheets = head + [sheets[n] for n in present] + [ws for ws in rest if ws not in head]
    root, ext = os.path.splitext(path)
    tmp = f"{root}.tmp{os.getpid()}{ext}"
    try:
        wb.save(tmp)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _link_live(ws, df, s):
    """Chart-sheet cells -> formulas on a live sheet, so editing the assumptions redraws the native chart.
    s['live'] = {'sheet': name, 'rows': {month: row}, 'cols': {series name: column letter}}; cells the script left
    blank (e.g. a history-only or forecast-only series) stay blank."""
    live = s["live"]
    d, _ = xlsx_charts.prepare(df, s.get("line_cols", ()))
    for k, ts in enumerate(d.index):
        row = live["rows"].get(ts)
        for j, c in enumerate(d.columns):
            if row and c in live["cols"] and pd.notna(d.iloc[k, j]):
                ws.cell(row=2 + k, column=2 + j).value = f"='{live['sheet']}'!{live['cols'][c]}{row}"


def _add_in_one_pass(path, specs):
    """All chart sheets in one load/save. openpyxl drops the formatting of charts it reads back in (axis
    min/max and step - e.g. the 0-100% scale of storage charts - axis titles, date formats), so adding charts
    one save at a time left every chart but the last unformatted in multi-chart workbooks."""
    from openpyxl import load_workbook
    wb = load_workbook(path)
    for n in [n for n in wb.sheetnames if n == "Chart" or n.startswith("Chart - ")]:
        del wb[n]
    names = []
    for i, s in enumerate(specs):
        sheet = "Chart" if i == 0 else f"Chart - {s['name']}"[:31]
        if "water_year" in s:
            sheet = s.get("sheet", water_year_chart.SHEET)
            water_year_chart.add_water_year_chart(path, s["water_year"], s["title"], s["units"], sheet_name=sheet,
                                                  y_decimals=s.get("y_decimals"), wb=wb)
        else:
            df = s["df"].dropna(how="all")
            if df.empty:
                continue
            xlsx_charts.add_chart_sheet(path, df, s["title"], s["units"], kind=s["kind"], sheet_name=sheet,
                                        date_format=s["date_format"], line_cols=s.get("line_cols", ()), wb=wb,
                                        forecast_from=s.get("forecast_from"), scenario_from=s.get("scenario_from"),
                                        line_styles=s.get("line_styles"))
            if s.get("live"):
                _link_live(wb[sheet], df, s)
        names.append(sheet)
    # chart sheets straight after the Units tab, in registry order
    present = [n for n in names if n in wb.sheetnames]
    sheets = {ws.title: ws for ws in wb._sheets}
    rest = [ws for ws in wb._sheets if ws.title not in present]
    head = rest[:1] if rest and rest[0].title.lower() in ("units", "notes") else []
    wb._sheets = head + [sheets[n] for n in present] + [ws for ws in rest if ws not in head]
    xlsx_charts.save_atomic(wb, path)


def add_charts(path):
    name = os.path.basename(path)
    fn = REGISTRY.get(name, generic)
    if fn is None:
        print(f"{name}: charts are built by its own pull script")
        return 0
    specs = fn(path)
    if not any("custom" in s for s in specs):
        _add_in_one_pass(path, specs)
        print(f"{name}: {len(specs)} chart(s)")
        return len(specs)
    _drop_old_chart_sheets(path)
    for i, s in enumerate(specs):
        sheet = "Chart" if i == 0 else f"Chart - {s['name']}"[:31]
        if "custom" in s:   # chart that is not a date-indexed series (e.g. categories on the x-axis)
            s["custom"](path, sheet)
            continue
        if "water_year" in s:
            water_year_chart.add_water_year_chart(path, s["water_year"], s["title"], s["units"],
                                                  sheet_name=s.get("sheet", water_year_chart.SHEET),
                                                  y_decimals=s.get("y_decimals"))
            continue
        df = s["df"].dropna(how="all")
        if df.empty:
            continue
        xlsx_charts.add_chart_sheet(path, df, s["title"], s["units"], kind=s["kind"], sheet_name=sheet,
                                    date_format=s["date_format"], line_cols=s.get("line_cols", ()))
    # one name per spec, in registry order; an optional "sheet" key names a water-year sheet
    # (several water-year charts in one workbook)
    _order_chart_sheets(path, [sp.get("sheet", water_year_chart.SHEET) if "water_year" in sp
                               else ("Chart" if i == 0 else f"Chart - {sp['name']}"[:31])
                               for i, sp in enumerate(specs)])
    print(f"{name}: {len(specs)} chart(s)")
    return len(specs)


# ---- Japan (japan/) ----
def _japan(fn):
    def f(p):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "japan"))
        import japan_charts
        return getattr(japan_charts, fn)(p)
    return f


REGISTRY.update({
    "japan_power_generation_daily.xlsx": _japan("power"),
    "japan_jepx_spot_prices.xlsx": _japan("jepx"),
    "japan_fx_usd_daily.xlsx": _japan("fx"),
    "japan_mof_energy_imports_monthly.xlsx": _japan("mof_imports"),
    "japan_lng_stock_weekly.xlsx": _japan("lng_stock_weekly"),
    "japan_meti_electric_power_stats.xlsx": _japan("meti_stats"),
    "japan_meti_gas_monthly.xlsx": _japan("meti_gas"),
    "japan_energy_imports_by_origin_monthly.xlsx": _japan("customs_origin"),
})



# ---- Europe complete monthly capacity (europe/capacity/EUROPE_CAPACITY_COMPLETE.py) ----
def _europe_capacity_complete(p):
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("EUROPE_CAPACITY_COMPLETE", os.path.join(here, "europe", "capacity", "EUROPE_CAPACITY_COMPLETE.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.chart_specs(p)


REGISTRY["europe_capacity_monthly_complete.xlsx"] = _europe_capacity_complete

# ---- East Med and Africa complete monthly capacity (middle_east/capacity/EAST_MED_AFRICA_CAPACITY_COMPLETE.py) ----
def _ema_capacity_complete(p):
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("EAST_MED_AFRICA_CAPACITY_COMPLETE",
                                                  os.path.join(here, "middle_east", "capacity", "EAST_MED_AFRICA_CAPACITY_COMPLETE.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.chart_specs(p)


# ---- Americas complete monthly capacity (americas/capacity/AMERICAS_CAPACITY_COMPLETE.py) ----
def _americas_capacity_complete(p):
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("AMERICAS_CAPACITY_COMPLETE", os.path.join(here, "americas", "capacity", "AMERICAS_CAPACITY_COMPLETE.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.chart_specs(p)


REGISTRY["east_med_capacity_monthly_complete.xlsx"] = _ema_capacity_complete
REGISTRY["africa_capacity_monthly_complete.xlsx"] = _ema_capacity_complete
REGISTRY["ghana_capacity_annual.xlsx"] = power_capacity("Ghana installed capacity at year end (Energy Commission, grid-connected; thermal shown as Gas, solar and waste as Solar)")
REGISTRY["morocco_capacity_annual.xlsx"] = power_capacity("Morocco installed capacity at year end (ONEE, via HCP yearbook; gas turbines under Other)")
REGISTRY["south_central_america_capacity_monthly_complete.xlsx"] = _americas_capacity_complete
REGISTRY["north_america_capacity_monthly_complete.xlsx"] = _americas_capacity_complete

# ---- Taiwan (taiwan/taiwan_charts.py) ----
def _taiwan(fn):
    def f(p):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "taiwan"))
        import taiwan_charts
        return getattr(taiwan_charts, fn)(sys.modules[__name__])(p)
    return f


REGISTRY.update({
    "taiwan_esist_monthly.xlsx": _taiwan("esist_specs"),
    "taiwan_taipower.xlsx": _taiwan("taipower_specs"),
    "taiwan_reservoirs_daily.xlsx": _taiwan("reservoir_specs"),
    "taiwan_generation_rollup.xlsx": _taiwan("rollup_specs"),
    "taiwan_live_daily.xlsx": _taiwan("live_specs"),
})


# ---- Ghana (africa/ghana_charts.py) ----
def _ghana(fn):
    def f(p):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "africa"))
        import ghana_charts
        return getattr(ghana_charts, fn)(sys.modules[__name__])(p)
    return f


def mexico_generation(p):
    """CENACE settled generation (MEXICO_CENACE_GENERATION.py): the standard fuel groups, then the thermal fleet by
    CENACE technology (combined cycle and gas turbines apart from conventional steam units, which burn fuel oil and
    gas), monthly GWh from 2021."""
    out = power_daily("Mexico power generation by type (CENACE)")(p)
    d = by_date(read(p, "Daily by technology"), "date")
    names = {"Ciclo Combinado_MWh": "Combined cycle (gas)", "Turbo Gas_MWh": "Gas turbines",
             "Termica Convencional_MWh": "Conventional steam (fuel oil / gas)",
             "Combustion Interna_MWh": "Internal combustion engines", "Carboelectrica_MWh": "Coal"}
    t = d[cols(d, *names)].apply(pd.to_numeric, errors="coerce")
    m = complete_months(t, t.resample("MS").sum(min_count=1) / 1000)
    m = m[m.index >= "2021-01-01"].rename(columns=names)
    out.append(spec("Thermal by technology", m, "Mexico thermal generation by CENACE technology", "GWh per month",
                    "stacked_bar"))
    return out


def egypt_grid_load(p):
    """MOEE home-page Grid Loads panel (EGYPT_MOEE_GRID_LOAD.py): daily peak and minimum load and the expected peak."""
    d = by_date(read(p, "Daily"), "date")
    names = {"Peak_Load_MW": "Peak load", "Min_Load_MW": "Minimum load", "Expected_Peak_MW": "Expected peak (same morning)"}
    g = d[cols(d, *names)].apply(pd.to_numeric, errors="coerce").rename(columns=names)
    return [spec("Grid load", g, "Egypt daily peak and minimum grid load (Ministry of Electricity)", "MW", "line",
                 "%Y-%m-%d")]


def israel_gas_fields(p):
    """Israel gas sales by field from company reports (middle_east/ISRAEL_GAS_FIELDS.py), quarterly, Bcf/d."""
    d = by_date(read(p, "Quarterly"), "date").apply(pd.to_numeric, errors="coerce")
    days = (d.index + pd.offsets.QuarterBegin(startingMonth=1) - d.index).days.values
    bcfd = lambda cols_map: (d[cols(d, *cols_map)].mul(35.3147).div(days, axis=0)).rename(columns=cols_map)
    fields = bcfd({"Leviathan_bcm": "Leviathan", "Tamar_bcm": "Tamar", "Karish_bcm": "Karish"})
    lev = bcfd({"Leviathan_Israel_bcm": "Israel", "Leviathan_Jordan_bcm": "Jordan", "Leviathan_Egypt_bcm": "Egypt"})
    exp = bcfd({"Leviathan_Egypt_bcm": "Leviathan to Egypt", "Leviathan_Jordan_bcm": "Leviathan to Jordan",
                "Tamar_Export_bcm": "Tamar exports (Egypt + Jordan)"})
    exp = exp[exp.notna().all(axis=1)]
    bal = bcfd({"Domestic_bcm": "Domestic use", "Leviathan_Egypt_bcm": "Exports to Egypt (Leviathan)",
                "Leviathan_Jordan_bcm": "Exports to Jordan (Leviathan)", "Tamar_Export_bcm": "Tamar exports (Egypt + Jordan)"})
    bal = bal[bal.notna().all(axis=1)]
    fields = fields[fields.notna().all(axis=1)]   # only quarters all three fields report
    return [spec("By field", fields, "Israel gas sales by field (company reports, 100% of field)",
                 "Bcf/d (quarterly average)", "stacked_bar"),
            spec("Leviathan by destination", lev.dropna(how="all"), "Leviathan gas sales by destination (NewMed)",
                 "Bcf/d (quarterly average)", "stacked_bar"),
            spec("Exports", exp, "Israel gas exports: Leviathan by country and Tamar (company reports)",
                 "Bcf/d (quarterly average)", "stacked_bar"),
            spec("Balance", bal, "Israel gas balance: domestic use and exports (company reports)",
                 "Bcf/d (quarterly average)", "stacked_bar")]


def israel_gas_annual(p):
    """Israel annual gas balance from the Natural Gas Authority reviews (middle_east/ISRAEL_NGA_ANNUAL.py), BCM/year.
    Stacks show the review's published parts; where the review prints no label for a segment, the total less the
    labelled parts is drawn as 'Not labelled in the review' (chart only, not stored)."""
    d = by_date(read(p, "Annual"), "date").apply(pd.to_numeric, errors="coerce")

    def stack(names, total, start=None):
        t = d[cols(d, *names)].rename(columns=names)
        if total in d.columns:
            rest = (d[total] - t.sum(axis=1, min_count=1)).round(3)
            rest = rest.where(rest > 0.105, 0.0)   # rounding of 0.1-BCM labels is not drawn
            if rest.sum() > 0:
                t["Not labelled in the review"] = rest
        t = t[t.drop(columns=["Not labelled in the review"], errors="ignore").notna().any(axis=1)]
        return t[t.index >= start] if start else t

    supply = stack({"Supply_Tamar_bcm": "Tamar", "Supply_Leviathan_bcm": "Leviathan", "Supply_Karish_bcm": "Karish",
                    "Supply_Yam_Tethys_bcm": "Yam Tethys", "Supply_EMG_import_bcm": "EMG imports (Egypt)",
                    "Supply_LNG_buoy_bcm": "LNG buoy"}, "Supply_total_bcm")
    sectors = stack({"Domestic_Power_bcm": "Power", "Domestic_Cogeneration_bcm": "Cogeneration",
                     "Domestic_Industry_bcm": "Industry (incl. distribution, CNG)"}, "Domestic_total_bcm")
    exports = stack({"Export_Egypt_bcm": "Egypt", "Export_Jordan_bcm": "Jordan"}, "Export_total_bcm", "2017-01-01")
    power = stack({"Power_IEC_bcm": "Israel Electric Corp.", "Power_private_bcm": "Private producers"},
                  "Domestic_Power_bcm")
    src = "Natural Gas Authority annual review"
    return [spec("Supply by source", supply, f"Israel natural gas supply by source ({src})", "BCM per year",
                 "stacked_bar", "%Y"),
            spec("Domestic use by sector", sectors, f"Israel domestic gas use by sector ({src}; cogeneration "
                 "separate)", "BCM per year", "stacked_bar", "%Y"),
            spec("Exports by country", exports, f"Israel gas exports by destination ({src})", "BCM per year",
                 "stacked_bar", "%Y"),
            spec("Power by producer", power, f"Israel gas for power: IEC vs private producers ({src})",
                 "BCM per year", "stacked_bar", "%Y")]


def egypt_gas(p):
    """Egypt gas balance (middle_east/EGYPT_GAS.py): JODI (fallback) monthly in Bcf/d with LNG IMPLIED from the balance
    (owner's decision: JODI's reported LNG rows are not charted), plus the official annual layer (CAPMAS, MOEE)."""
    d = by_date(read(p, "Monthly JODI (fallback)"), "date").apply(pd.to_numeric, errors="coerce")
    j = lambda stem: f"{stem}_JODI_fallback_Bcf_d"
    imp = "Implied net LNG (+ imports / - exports)"
    bal = d[cols(d, j("Production"), j("Pipeline_imports"), "Implied_net_LNG_imports_Bcf_d",
                 j("Consumption_plus_pipeline_exports"))].rename(columns={
        j("Production"): "Production (JODI fallback)", j("Pipeline_imports"): "Pipeline imports (JODI fallback)",
        "Implied_net_LNG_imports_Bcf_d": imp,
        j("Consumption_plus_pipeline_exports"): "Consumption + pipeline exports (JODI fallback)"})
    bal = bal.dropna(how="any")
    prod = d[cols(d, j("Production"))].rename(columns={j("Production"): "Production (JODI fallback)"}).dropna()
    pw = d[cols(d, j("Consumption_GID_observed"), j("Power_electricity_and_heat"))].rename(columns={
        j("Consumption_GID_observed"): "Total consumption, gross inland deliveries (JODI fallback)",
        j("Power_electricity_and_heat"): "Of which electricity and heat generation (JODI fallback)"}).dropna(how="all")
    lng = d["Implied_net_LNG_imports_Bcf_d"].dropna() if "Implied_net_LNG_imports_Bcf_d" in d else pd.Series(dtype=float)
    lng = pd.DataFrame({"Implied net LNG imports": lng.clip(lower=0), "Implied net LNG exports": lng.clip(upper=0)})
    out = [spec("Balance", bal, "Egypt gas balance (JODI fallback; LNG implied from the balance)", "Bcf/d (monthly average)", "stacked_bar",
                line_cols=("Consumption + pipeline exports (JODI fallback)",)),
           spec("Production", prod, "Egypt gas production (JODI fallback)", "Bcf/d (monthly average)", "line"),
           spec("Power vs consumption", pw, "Egypt gas for power vs total gas consumption (JODI fallback)",
                "Bcf/d (monthly average)", "line"),
           spec("Implied net LNG", lng, "Egypt implied net LNG imports (+) / exports (-) (JODI fallback balance)", "Bcf/d (monthly average)", "stacked_bar")]
    try:
        a = read(p, "Annual official")
    except ValueError:
        a = pd.DataFrame()
    if len(a) and {"Source", "Indicator_id", "Year", "Value", "Unit_as_stated"} <= set(a.columns):
        a["Value"] = pd.to_numeric(a["Value"], errors="coerce")
        cap = a[(a["Source"] == "CAPMAS") & (a["Unit_as_stated"] == "Million cubic meter")]
        names = {3112: "Primary production", 3102: "Gross domestic consumption", 3108: "Final consumption",
                 3121: "Imports", 3124: "Exports"}
        cap = cap[cap["Indicator_id"].isin(list(names))]
        if len(cap):
            t = cap.pivot_table(index="Year", columns="Indicator_id", values="Value", aggfunc="sum")
            t = t.rename(columns=names)[[n for n in names.values() if n in t.rename(columns=names).columns]]
            t.index = pd.to_datetime(t.index.astype(int).astype(str) + "-01-01")
            out.append(spec("CAPMAS energy balance", t, "Egypt natural gas, CAPMAS energy balance (official, annual; "
                            "year basis not stated by CAPMAS)", "million m3 per year", "line", "%Y"))
    try:
        f = by_date(read(p, "Checks FY"), "date")
        f = f[cols(f, "MOEE_gas_for_power_million_m3", "JODI_power_electricity_and_heat_mcm")].apply(
            pd.to_numeric, errors="coerce").rename(columns={
                "MOEE_gas_for_power_million_m3": "MOEE gas used in power stations (official)",
                "JODI_power_electricity_and_heat_mcm": "JODI (fallback) electricity and heat, Jul-Jun sum"}).dropna(how="all")
        if len(f):
            out.append(spec("Gas for power FY", f, "Egypt gas for power by fiscal year ending June: MOEE vs JODI "
                            "(fallback)", "million m3 per year", "line", "%Y"))
    except ValueError:
        pass
    return out


def cyprus_generation(p):
    """TSOC daily mean MW by source (europe/cyprus_generation_mix.py): monthly average MW, stacked."""
    d = by_date(read(p, "Cyprus"), "date").apply(pd.to_numeric, errors="coerce")
    g = d[cols(d, "oil", "wind", "solar", "biomass")].rename(
        columns={"oil": "Oil", "wind": "Wind", "solar": "Solar", "biomass": "Bioenergy"})
    m = complete_months(g, g.resample("MS").mean())
    return [spec("Generation", m, "Cyprus power generation by source (TSOC; solar = distributed generation estimate)",
                 "MW (monthly average)", "stacked_bar")]


def jordan_peak_load(p):
    """NEPCO Max Load Archive (middle_east/JORDAN_NEPCO_PEAK_LOAD.py): daily peak MW as posted (flagged figures blank,
    unposted days are gaps) and the monthly maximum of the daily peaks for months with >= 20 posted days (the
    'Charted' column of the 'Monthly' sheet)."""
    d = by_date(read(p, "Daily"), "date")
    g = pd.to_numeric(d["Peak_Load_MW"], errors="coerce").rename("Daily peak load").to_frame()
    m = by_date(read(p, "Monthly"), "month")
    m = m[m["Charted"].astype(str) == "yes"]
    mx = pd.to_numeric(m["Max_Peak_MW"], errors="coerce").rename("Monthly maximum of daily peaks").to_frame()
    # bars, so months left out (fewer than 20 days posted) show as gaps instead of being bridged by a line
    return [spec("Daily peak", g, "Jordan daily peak load, days posted by NEPCO (Max Load Archive)", "MW", "line"),
            spec("Monthly maximum", mx, "Jordan monthly maximum load, months with 20+ days posted (NEPCO)", "MW",
                 "stacked_bar")]


def jordan_power_annual(p):
    """NEPCO / MEMR annual reports (middle_east/JORDAN_NEPCO_ANNUAL.py): energy purchased by fuel as average GW
    (GWh / hours in the year), the older national-production basis separately, fuel burned (ktoe), MEMR gas for power
    (Bcf/d), imports and exports by counterparty, peak and minimum load."""
    d = by_date(read(p, "Annual"), "date")
    d = d.apply(lambda c: pd.to_numeric(c, errors="coerce") if not str(c.name).endswith(("_date", "_prose", "_source"))
                else c)
    hours = pd.Series([(366 if y % 4 == 0 and (y % 100 or y % 400 == 0) else 365) * 24.0 for y in d.index.year],
                      index=d.index)
    gw = lambda cols_: d[cols(d, *cols_)].sum(axis=1, min_count=1) / hours
    shale, oil = "Thermal: oil shale (Attarat)", "Oil (heavy fuel oil, diesel)"
    purch = pd.DataFrame({"Gas": gw(["Purch_Gas_GWh"]), shale: gw(["Purch_Oil_shale_GWh"]),
                          oil: gw(["Purch_Heavy_fuel_GWh", "Purch_Diesel_GWh"]), "Wind": gw(["Purch_Wind_GWh"]),
                          "Solar": gw(["Purch_Solar_GWh"]), "Hydro": gw(["Purch_Hydro_GWh"]),
                          "Imports (Egypt)": gw(["Purch_Imports_GWh"]), "Other": gw(["Purch_Other_GWh"])})
    purch = purch[d.get("Purch_Total_GWh", pd.Series(dtype=float)).reindex(d.index).notna()]
    prod = pd.DataFrame({"Gas": gw(["Prod_Gas_GWh"]), oil: gw(["Prod_Heavy_fuel_GWh", "Prod_Diesel_GWh"]),
                         "Wind, solar, hydro and biogas": gw(["Prod_Renewables_GWh"]), "Other": gw(["Prod_Other_GWh"])})
    prod = prod[d.get("Prod_Total_GWh", pd.Series(dtype=float)).reindex(d.index).notna()]
    fuel = d[cols(d, "Fuel_Gas_ktoe", "Fuel_Oil_shale_ktoe")].rename(
        columns={"Fuel_Gas_ktoe": "Gas", "Fuel_Oil_shale_ktoe": shale})
    fuel[oil] = d[cols(d, "Fuel_Heavy_fuel_ktoe", "Fuel_Diesel_ktoe")].sum(axis=1, min_count=1)
    fuel = fuel[d.get("Fuel_Total_ktoe", pd.Series(dtype=float)).reindex(d.index).notna()]
    gas = d[cols(d, "MEMR_Gas_power_Bcf_d")].rename(columns={"MEMR_Gas_power_Bcf_d": "Gas consumed for power (MEMR)"})
    gas = gas.dropna(how="all")   # MEMR's Risha figures (only some years) stay on the data sheet
    imp = d[cols(d, "Import_Egypt_GWh", "Import_Syria_GWh", "Import_Other_GWh")].rename(
        columns={"Import_Egypt_GWh": "Egypt", "Import_Syria_GWh": "Syria", "Import_Other_GWh": "Other"})
    imp = imp[imp.sum(axis=1) > 0].loc[:, lambda x: x.sum() > 0]
    exp = d[cols(d, "Export_Egypt_GWh", "Export_Syria_GWh", "Export_Palestine_Jericho_GWh", "Export_Iraq_Trabeel_GWh",
                 "Export_Iraq_transmission_GWh", "Export_Other_GWh")].rename(columns={
        "Export_Egypt_GWh": "Egypt", "Export_Syria_GWh": "Syria",
        "Export_Palestine_Jericho_GWh": "Palestine (Jerusalem District Electricity, Jericho)",
        "Export_Iraq_Trabeel_GWh": "Iraq (Trabeel border)",
        "Export_Iraq_transmission_GWh": "Iraq (General Company for Electricity Transmission)",
        "Export_Other_GWh": "Other"})
    exp = exp[exp.sum(axis=1) > 0].loc[:, lambda x: x.sum() > 0]
    exp = exp[exp.index >= "2005-01-01"]
    pk = d[cols(d, "Peak_MW", "Min_MW")].rename(columns={"Peak_MW": "Peak load", "Min_MW": "Minimum load"})
    src = "NEPCO annual reports"
    return [spec("Purchases by fuel", purch, f"Jordan electricity purchased by NEPCO by fuel ({src}; 2025 Arabic report)",
                 "GW (annual average)", "stacked_bar", "%Y"),
            spec("Production by fuel", prod, f"Jordan electricity production by fuel, older national basis ({src} "
                 "2008-2017)", "GW (annual average)", "stacked_bar", "%Y"),
            spec("Gas for power", gas, "Jordan natural gas consumed for power (MEMR annual reports; 2016 = LNG only)",
                 "Bcf/d (annual average)", "stacked_bar", "%Y"),
            spec("Fuel for power", fuel, f"Jordan fuel burned for power generation ({src})", "thousand toe per year",
                 "stacked_bar", "%Y"),
            spec("Imports", imp, f"Jordan electricity imports by counterparty ({src})", "GWh per year",
                 "stacked_bar", "%Y"),
            spec("Exports", exp, f"Jordan electricity exports by counterparty ({src})", "GWh per year",
                 "stacked_bar", "%Y"),
            spec("Peak load", pk, f"Jordan interconnected-system peak and minimum load ({src})", "MW", "line", "%Y")]


REGISTRY.update({
    "mexico_power_generation_daily.xlsx": mexico_generation,
    "cyprus_generation_mix_daily.xlsx": cyprus_generation,
    "israel_gas_fields_quarterly.xlsx": israel_gas_fields,
    "israel_gas_annual_nga.xlsx": israel_gas_annual,
    "egypt_grid_load_daily.xlsx": egypt_grid_load,
    "jordan_peak_load_daily.xlsx": jordan_peak_load,
    "jordan_power_annual.xlsx": jordan_power_annual,
    "egypt_gas_monthly.xlsx": egypt_gas,
    "ghana_wem_weekly_generation_daily.xlsx": _ghana("wem_specs"),
    "ghana_energy_commission_power.xlsx": _ghana("annual_specs"),
})


# ---- Gulf gas and oil, JODI fallback (middle_east/GULF_JODI.py) ----
def _gaps(s):
    """Months a country did not report stay as blank rows, so lines break there instead of bridging the gap."""
    d = s["df"]
    s["df"] = d.reindex(pd.date_range(d.index.min(), d.index.max(), freq="MS"))
    s["df"].index.name = d.index.name
    s["show_gaps"] = True
    return s


def gulf_jodi(p):
    """Per-country gas (Bcf/d) and oil (kb/d) lines plus Gulf totals; every series is JODI (fallback), as reported."""
    out = []
    try:
        g = by_date(read(p, "Gas monthly (JODI fallback)"), "date").apply(pd.to_numeric, errors="coerce")
    except ValueError:
        g = pd.DataFrame()
    try:
        t = by_date(read(p, "Gulf gas total (JODI fallback)"), "date")
    except ValueError:
        t = pd.DataFrame()
    try:
        o = by_date(read(p, "Oil monthly (JODI fallback)"), "date").apply(pd.to_numeric, errors="coerce")
    except ValueError:
        o = pd.DataFrame()
    start = pd.Timestamp("2012-01-01")
    # no Gulf gas or oil total chart: UAE, Qatar, Iran, Oman and Iraq stopped reporting crude to JODI (2016-2024), so a sum
    # over all eight ends there and a sum over whoever reports would jump; per-country charts only.
    countries = ["Saudi Arabia", "United Arab Emirates", "Qatar", "Kuwait", "Oman", "Bahrain", "Iraq", "Iran"]
    for n in countries:
        gc = [c for c in g.columns if c.startswith(n + " |") and c.endswith("(Bcf/d)") and "Stock change" not in c]
        if gc:
            d = g.loc[g.index >= start, gc].dropna(how="all")
            d = d[[c for c in d.columns if d[c].abs().sum() > 0]]
            d.columns = [c.replace(n + " | ", "").replace(" (Bcf/d)", "") for c in d.columns]
            if len(d) and len(d.columns):
                out.append(_gaps(spec(f"{n} gas"[:31], d, f"{n} gas balance (JODI fallback)", "Bcf/d (monthly average)", "line")))
        oc = [c for c in o.columns if c.startswith(n + " |") and c.endswith("(KBD)") and any(
            k in c for k in ("Crude production", "Crude exports", "Crude refinery intake", "Crude direct use", "Fuel oil demand"))]
        if oc:
            d = o.loc[o.index >= start, oc].dropna(how="all")
            d = d[[c for c in d.columns if d[c].abs().sum() > 0]]
            d.columns = [c.replace(n + " | ", "").replace(" (KBD)", "") for c in d.columns]
            if len(d) and len(d.columns):
                out.append(_gaps(spec(f"{n} oil"[:31], d, f"{n} crude and fuel oil (JODI fallback)", "thousand b/d", "line")))
    return out


REGISTRY["gulf_jodi_gas_oil_monthly.xlsx"] = gulf_jodi


# ---- World oil supply and exports, JODI (global_oil/JODI_OIL_SUPPLY_EXPORTS.py) ----
def jodi_oil_world(p):
    """Top 15 crude exporters, top 12 total net oil exporters (kb/d, as reported to JODI) and the number of reporting countries.
    Countries ranked by their average over the last 12 months with data; a country that stopped reporting has no recent months
    and so is not in the top lists (see 'Reporting stopped')."""
    out = []
    start = pd.Timestamp("2015-01-01")

    def top(sheet, n, title, name, units):
        try:
            d = by_date(read(p, sheet), "date").apply(pd.to_numeric, errors="coerce")
        except ValueError:
            return
        d = d[d.index >= start]
        if d.empty:
            return
        end = d.dropna(how="all").index.max()
        recent = d.loc[end - pd.DateOffset(months=11):end].mean().dropna().sort_values(ascending=False)
        cols = list(recent.index[:n])
        if cols:
            out.append(spec(name, d[cols].dropna(how="all"), title, units, "line"))

    top("JODI crude exports", 15, "Top 15 crude oil exporters (JODI, as reported)", "Top 15 crude exporters", "thousand b/d")
    top("JODI net oil exports", 12, "Top 12 total net oil exporters, crude + products (JODI, DERIVED)", "Top net oil exporters", "thousand b/d")
    try:
        c = by_date(read(p, "Coverage by month"), "date").apply(pd.to_numeric, errors="coerce")
        c = c[c.index >= pd.Timestamp("2009-01-01")]
        out.append(spec("Reporting countries", c, "Countries reporting to JODI Oil (non-blank values per month)", "number of countries", "line"))
    except ValueError:
        pass
    return out


REGISTRY["jodi_oil_supply_exports_monthly.xlsx"] = jodi_oil_world


# ---- Morocco (africa/morocco_charts.py) ----
def _morocco(p):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "africa"))
    import morocco_charts
    return morocco_charts.specs(sys.modules[__name__])(p)


REGISTRY["morocco_gas_daily.xlsx"] = _morocco


# ---- Germany / Belgium / Netherlands / Luxembourg monthly-annual capacity (europe/capacity/de_nl_be_lu_capacity_charts.py) ----
try:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "europe", "capacity"))
    import de_nl_be_lu_capacity_charts as _bnl
    for _f, _t, _a in (("germany_power_capacity_monthly.xlsx", "Germany installed generating capacity, month end (MaStR, Bundesnetzagentur)", False),
                       ("belgium_power_capacity_monthly.xlsx", "Belgium installed capacity, month end (Elia; gas, storage, other = contracted units only)", False),
                       ("netherlands_power_capacity_annual.xlsx", "Netherlands installed generating capacity, year end (CBS, annual only)", True),
                       ("luxembourg_power_capacity_annual.xlsx", "Luxembourg installed generating capacity, year end (ILR, annual only)", True)):
        REGISTRY[_f] = _bnl.specs(sys.modules[__name__], _t, _a)
except Exception as _e:  # noqa: BLE001
    print("de_nl_be_lu capacity charts not registered:", _e)



# ---- Weather: population-weighted degree days per region (weather/degree_days.py, weather/weather_charts.py) ----
def _weather(p):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "weather"))
    import weather_charts
    return weather_charts.specs(p)


try:
    import json
    for _r in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "weather", "regions.json"))):
        REGISTRY[f"{_r}_degree_days.xlsx"] = _weather
except Exception:  # noqa: BLE001
    pass


if __name__ == "__main__":
    for p in sys.argv[1:]:
        if os.path.exists(p):
            add_charts(p)
        else:
            print(f"{p}: not found, skipped")

