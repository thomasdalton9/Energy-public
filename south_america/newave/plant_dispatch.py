"""Per-plant dispatch distributions of the Brazil NEWAVE-style model, and a Barcarena LNG terminal view.

Kept out of BRAZIL_NEWAVE_MODEL.py so the model script only carries three small hooks: `resolve_plants` (which
thermal columns to record), `sddp.SDDP.simulate(plants=...)` (records their block-weighted monthly generation as a
float32 array), and `write_workbook` (this module, -> brazil_newave_plant_dispatch.xlsx).

Per plant, month and scenario the simulation gives the average generation (MW) of the plant's LP column; with the
CMO of the plant's submarket (block-weighted, already in the simulation) this module builds

  * monthly and annual P10/P50/P90/mean generation (average MW and GWh), capacity factor, probability of dispatch
    above the must-run minimum, probability of any generation, share of months at full output;
  * a dispatch-duration table (distribution of the annual capacity factor across scenarios);
  * gas burn (MMBtu) = MWh x heat rate and LNG cargoes = MMBtu / cargo size, monthly and annual P10/P50/P90.

Every input is labelled SOURCED / DERIVED / ASSUMPTION on the 'Input status' sheet. Must-run: the deck's GTMIN is the
lower bound of the plant's generation in every load block (a hard LP bound, sddp.Stage: add('gt', lo = gmin)); the
plant runs between that floor and its availability (POT x FCMAX x (1 - TEIF) x (1 - IP)) in merit order of its CVU
against the submarket's CMO. There is no unit commitment, start-up cost, take-or-pay gas or LNG-supply limit.
"""
import os
import re

import numpy as np
import pandas as pd

import xlsx_charts
import xlsx_notes

DEFAULT_PLANTS = "NT BARCARENA,PORTOCEM I,CELBA3"
HH_USD = None                     # --hh-usd: flat Henry Hub for the Alunorte price on the Terminal sheets (None = workbook)
TOL_MW = 1.0                      # a month "above the minimum" / "any generation" / "full output" is judged within 1 MW
CARGO_MMBTU = 3.4e6               # ASSUMPTION: one standard ~170,000 m3 LNG cargo = 3.4 TBtu
# HHV heat rates, MMBtu per MWh sent out. 240 and 259: DERIVED from the offtake table (NFE LNG contracts, owner, Dec 2026) as
# contract TBtu / (MW x 8,760 h): PortoCem 100e6 / (1,571.89 x 8,760) = 7.26, Celba II 40e6 / (624 x 8,760) = 7.32 -> 7.3 for both.
# CELBA3: ASSUMPTION at the same level (its 10 TBtu/yr over 101 MW would be 11.3, more than the 101 MW contracted can burn).
# Edit with --heat-rates or on the workbook's 'Plants' sheet ('LNG live').
DEFAULT_HEAT_RATE = {240: 7.3, 259: 7.3, "CELBA3": 7.3}
HR_LABEL = {240: "DERIVED (offtake table: 40 TBtu / (624 MW x 8,760 h) = 7.32)",
            259: "DERIVED (offtake table: 100 TBtu / (1,571.89 MW x 8,760 h) = 7.26)",
            "CELBA3": "ASSUMPTION (Celba II / PortoCem level; 10 TBtu / (101 MW x 8,760 h) would be 11.3)"}
FALLBACK_HEAT_RATE = 8.0
EXC_STEPS = list(range(0, 101, 5))


# ---------------------------------------------------------------------------------------------------------------
# which plants
# ---------------------------------------------------------------------------------------------------------------
def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def resolve_plants(spec, p, meta):
    """spec 'NT BARCARENA,PORTOCEM I' or '240,259' (deck name or number) -> list of dicts with the thermal column index."""
    th, th_list = meta["th"], meta["th_list"]
    names = {j: str(th.at[j, "name"]) for j in th_list}
    out = []
    for tok in [x.strip() for x in str(spec).split(",") if x.strip()]:
        hit = None
        for j in th_list:
            if (not isinstance(j, str) and tok.isdigit() and int(tok) == int(j)) or _norm(names[j]) == _norm(tok) \
                    or (isinstance(j, str) and _norm(j) == _norm(tok)):
                hit = j
                break
        if hit is None:
            close = [f"{j} {names[j]}" for j in th_list if _norm(tok) in _norm(names[j])][:6]
            raise SystemExit(f"--plants: no thermal plant '{tok}' in the model (matches by deck name or number); "
                             f"similar: {close or 'none'}")
        if hit in [o["code"] for o in out]:
            continue
        i = th_list.index(hit)
        node = int(p["th_sub"][i])
        out.append(dict(idx=i, code=hit, name=names[hit], sub_node=node, sub_k=list(p["nodes"]).index(node),
                        sub_name={1: "SE/CO", 2: "S", 3: "NE", 4: "N"}.get(node, str(node))))
    return out


def parse_heat_rates(spec, plants):
    """'NT BARCARENA=7.0,PORTOCEM I=9.0' (name or number) -> {code: HR}; defaults for the two named plants."""
    hr = {}
    for pl in plants:
        hr[pl["code"]] = (DEFAULT_HEAT_RATE.get(pl["code"], FALLBACK_HEAT_RATE),
                          HR_LABEL.get(pl["code"], "ASSUMPTION (generic default, set --heat-rates)"))
    for tok in [x for x in str(spec or "").split(",") if x.strip()]:
        k, _, v = tok.rpartition("=")
        for pl in plants:
            if _norm(k) == _norm(pl["name"]) or (k.strip().isdigit() and not isinstance(pl["code"], str)
                                                 and int(k) == int(pl["code"])):
                hr[pl["code"]] = (float(v), "ASSUMPTION (set with --heat-rates)")
    return hr


def _deck_text(name):
    import newave_inputs as ni
    try:
        with open(os.path.join(ni.DECK, name), errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def _nameplate(pl, th, p):
    """Nameplate MW: the deck's last POTEF (expt.dat) for the plant, else term.dat POT, else the highest availability."""
    code = pl["code"]
    if not isinstance(code, str):
        v = None
        for ln in _deck_text("expt.dat").splitlines():
            m = re.match(rf"\s*{int(code)}\s+POTEF\s+([\d.]+)", ln)
            if m:
                v = float(m.group(1))
        if v:
            return v, "SOURCED: expt.dat POTEF (PMO deck)"
        if float(th.at[code, "mw_installed"]) > 0:
            return float(th.at[code, "mw_installed"]), "SOURCED: term.dat POT (PMO deck)"
    return float(max(np.asarray(p["gmax"], float)[:, pl["idx"]])), "DERIVED: highest monthly availability in the model"


def _clast(code):
    if isinstance(code, str):
        return None
    for ln in _deck_text("clast.dat").splitlines():
        m = re.match(rf"\s*{int(code)}\s+\S.*?\s+(Gas|Diesel|Oleo|Carvao|Nuclear|Bagaco|Biomassa|\S+)\s+([\d.]+)\s+([\d.]+)"
                     r"\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*$", ln)
        if m:
            return [float(m.group(i)) for i in range(2, 7)]
    return None


# ---------------------------------------------------------------------------------------------------------------
# statistics
# ---------------------------------------------------------------------------------------------------------------
def _q(a, qs=(10, 50, 90)):
    return np.percentile(a, qs, axis=0)


def _stats(a, label, unit="", mean=True):
    """a: (S, ...) -> DataFrame columns '<label> P10 <unit>' ..."""
    p10, p50, p90 = _q(a)
    d = {f"{label} P10{unit}": p10, f"{label} P50{unit}": p50, f"{label} P90{unit}": p90}
    if mean:
        d[f"{label} mean{unit}"] = a.mean(axis=0)
    return pd.DataFrame(d)


def compute(sim, p, plants, hr, cargo, nameplates):
    """All per-plant results. Returns dict per plant code with 'monthly', 'annual', 'duration', plus 'lng' (all plants)."""
    n = p["n_report"]
    months = pd.DatetimeIndex(p["months"][:n])
    hours = np.array(p["hours"][:n], float)
    gen_all = np.asarray(sim["plant_gen"][:, :n, :], np.float32)
    S = gen_all.shape[0]
    years = sorted(set(months.year))
    res = {}
    mwh_all = {}
    for k, pl in enumerate(plants):
        j = pl["idx"]
        g = gen_all[:, :, k].astype(np.float64)                    # (S, n) average MW
        gmax = np.array([float(p["gmax"][t][j]) for t in range(n)])
        gmin = np.array([float(p["gmin"][t][j]) for t in range(n)])
        served = np.maximum.accumulate(gmax > TOL_MW)               # in service from the first month with availability
        cap = nameplates[pl["code"]][0]
        cmo = np.asarray(sim["cmo"][:, :n, pl["sub_k"]], np.float64)
        above = g > gmin[None, :] + TOL_MW
        anyg = g > TOL_MW
        full = (g >= gmax[None, :] - TOL_MW) & (gmax[None, :] > TOL_MW)
        gwh = g * hours[None, :] / 1000.0
        cf = np.where(served[None, :], g / cap, np.nan)
        cvu = float(p["cvu"][j])
        mon = pd.DataFrame(index=months)
        mon.index.name = "month"
        mon["in service (1 = yes)"] = served.astype(int)
        mon["must-run minimum MW (deck GTMIN)"] = gmin
        mon["available MW (deck)"] = gmax
        mon = mon.join(_stats(g, "generation MW", "").set_index(months))
        mon = mon.join(_stats(gwh, "generation GWh", "").set_index(months))
        mon = mon.join(_stats(cf, "capacity factor", "").set_index(months)) if served.any() else mon
        pa = np.where(served, above.mean(axis=0) * 100, np.nan)
        pn = np.where(served, anyg.mean(axis=0) * 100, np.nan)
        pf = np.where(served, full.mean(axis=0) * 100, np.nan)
        mon["P(generation above must-run minimum) %"] = pa
        mon["P(any generation) %"] = pn
        mon["P(full output) %"] = pf
        mon = mon.join(_stats(cmo, f"CMO {pl['sub_name']} R$/MWh", "").set_index(months))
        mon["plant CVU R$/MWh (LP)"] = cvu
        # annual
        rows = []
        dur = {}
        for y in years:
            mk = months.year == y
            h = hours[mk]
            mwh = (g[:, mk] * h[None, :]).sum(axis=1)
            avg = mwh / h.sum()
            sv = served[mk]
            hs = h[sv].sum()
            cfa = mwh / (cap * hs) if hs > 0 else np.full(S, np.nan)
            cmo_y = (cmo[:, mk] * h[None, :]).sum(axis=1) / h.sum()
            r = {"year": y, "months in model": int(mk.sum()), "months in service": int(sv.sum())}
            for lab, a, u in (("generation MW", avg, ""), ("generation GWh", mwh / 1000.0, "")):
                a10, a50, a90 = _q(a)
                r.update({f"{lab} P10": a10, f"{lab} P50": a50, f"{lab} P90": a90, f"{lab} mean": a.mean()})
            if hs > 0:
                c10, c50, c90 = _q(cfa)
                r.update({"capacity factor P10": c10, "capacity factor P50": c50, "capacity factor P90": c90,
                          "capacity factor mean": cfa.mean()})
                sel = mk & served
                r["P(generation above must-run minimum) % (share of scenario-months)"] = above[:, sel].mean() * 100
                r["P(any generation) % (share of scenario-months)"] = anyg[:, sel].mean() * 100
                r["share of months at full output % (scenario-months)"] = full[:, sel].mean() * 100
                r["P(year above must-run minimum in every month) %"] = above[:, sel].all(axis=1).mean() * 100
                if sv.sum() == mk.sum():                              # complete in-service year: duration curve
                    dur[y] = np.percentile(cfa, [100 - e for e in EXC_STEPS])
            c10, c50, c90 = _q(cmo_y)
            r.update({f"CMO {pl['sub_name']} R$/MWh P10": c10, f"CMO {pl['sub_name']} R$/MWh P50": c50,
                      f"CMO {pl['sub_name']} R$/MWh P90": c90, f"CMO {pl['sub_name']} R$/MWh mean": cmo_y.mean()})
            rows.append(r)
        ann = pd.DataFrame(rows).set_index("year").round(3)
        # pooled monthly capacity factor over all in-service scenario-months
        pooled = cf[:, served].ravel()
        if pooled.size:
            dur["all in-service months"] = np.percentile(pooled, [100 - e for e in EXC_STEPS])
        dtab = pd.DataFrame(dur, index=pd.Index(EXC_STEPS, name="exceedance probability %")).round(4)
        mon = mon.round(3)
        res[pl["code"]] = dict(monthly=mon, annual=ann, duration=dtab, cap=cap, served=served, gmin=gmin, gmax=gmax)
        mwh_all[pl["code"]] = g * hours[None, :]                         # (S, n) MWh
    # LNG
    lng = {}
    tot_mmbtu = np.zeros((S, n))
    for pl in plants:
        mm = mwh_all[pl["code"]] * hr[pl["code"]][0]
        lng[pl["code"]] = mm
        tot_mmbtu += mm
    lng["total"] = tot_mmbtu
    out = {"plants": res, "lng_mmbtu": lng, "months": months, "hours": hours, "years": years}
    out["lng_tables"] = _lng_tables(out, plants, cargo)
    return out


def _lng_tables(out, plants, cargo):
    months, years = out["months"], out["years"]
    mon = pd.DataFrame(index=months)
    mon.index.name = "month"
    ann = pd.DataFrame(index=pd.Index(years, name="year"))
    keys = [(pl["code"], pl["name"]) for pl in plants] + ([("total", "Both plants" if len(plants) == 2 else "All plants")]
                                                         if len(plants) > 1 else [])
    for code, nm in keys:
        a = out["lng_mmbtu"][code]
        cg = a / cargo
        for lab, arr in (("cargoes", cg),):
            m10, m50, m90 = _q(arr)
            mon[f"{nm} {lab} P10"], mon[f"{nm} {lab} P50"] = m10, m50
            mon[f"{nm} {lab} P90"], mon[f"{nm} {lab} mean"] = m90, arr.mean(axis=0)
        mon[f"{nm} gas burn TBtu mean"] = a.mean(axis=0) / 1e6
        ay = np.stack([a[:, out["months"].year == y].sum(axis=1) for y in years], axis=1)      # (S, years) MMBtu
        cy = ay / cargo
        a10, a50, a90 = _q(cy)
        ann[f"{nm} cargoes P10"], ann[f"{nm} cargoes P50"] = a10, a50
        ann[f"{nm} cargoes P90"], ann[f"{nm} cargoes mean"] = a90, cy.mean(axis=0)
        t10, t50, t90 = _q(ay / 1e6)
        ann[f"{nm} gas burn TBtu P10"], ann[f"{nm} gas burn TBtu P50"] = t10, t50
        ann[f"{nm} gas burn TBtu P90"], ann[f"{nm} gas burn TBtu mean"] = t90, (ay / 1e6).mean(axis=0)
    return dict(monthly=mon.round(3), annual=ann.round(3), keys=keys)


# ---------------------------------------------------------------------------------------------------------------
# charts
# ---------------------------------------------------------------------------------------------------------------
def _style_line(s, colour, width=22225, dash=None):
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.drawing.line import LineProperties
    kw = dict(solidFill=colour, w=width)
    if dash:
        kw["prstDash"] = dash
    s.graphicalProperties = GraphicalProperties(ln=LineProperties(**kw))
    s.smooth = False
    s.marker.symbol = "none"


def _finish(chart, title, y_title, excel_fmt, nrows, width=28, height=13):
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.drawing.line import LineProperties
    chart.title = title
    chart.y_axis.title = y_title
    chart.x_axis.number_format = excel_fmt
    chart.x_axis.tickLblPos = "low"
    xlsx_charts.rotated_labels(chart.x_axis)
    step = max(1, nrows // 12)
    chart.x_axis.tickLblSkip = step
    chart.x_axis.tickMarkSkip = step
    chart.x_axis.delete = False
    chart.y_axis.delete = False
    chart.legend.position = "b"
    chart.graphical_properties = GraphicalProperties(ln=LineProperties(noFill=True))      # no chart-area border
    chart.plot_area.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))   # no plot-area border
    chart.width, chart.height = width, height
    return xlsx_charts.tidy_layout(chart)                                                 # 12 pt bold title, no overlay


def fan_chart_sheet(wb, sheet, df, title, y_title, colour, annual=False, y_fmt=None):
    """df index = dates, columns P10, P50, P90, mean. Band = stacked area (P10 invisible base + P90-P10), P50 and mean lines."""
    from openpyxl.chart import AreaChart, LineChart, Reference
    from openpyxl.chart.legend import LegendEntry
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.drawing.line import LineProperties
    if sheet in wb.sheetnames:
        del wb[sheet]
    ws = wb.create_sheet(sheet)
    t = pd.DataFrame({"P10 (base of band)": df["P10"], "P10 to P90 range": df["P90"] - df["P10"], "P50": df["P50"],
                      "Mean": df["mean"], "P90": df["P90"]}, index=df.index)
    xlsx_charts.write_table(ws, t, "%Y" if annual else "%Y-%m")
    n = len(t) + 1
    cats = Reference(ws, min_col=1, min_row=2, max_row=n)
    area = AreaChart()
    area.grouping = "stacked"
    area.add_data(Reference(ws, min_col=2, max_col=3, min_row=1, max_row=n), titles_from_data=True)
    area.set_categories(cats)
    area.series[0].graphicalProperties = GraphicalProperties(noFill=True, ln=LineProperties(noFill=True))
    area.series[1].graphicalProperties = GraphicalProperties(solidFill=xlsx_charts._lighten(colour, 0.6),
                                                             ln=LineProperties(noFill=True))
    line = LineChart()
    line.add_data(Reference(ws, min_col=4, max_col=5, min_row=1, max_row=n), titles_from_data=True)
    line.set_categories(cats)
    _style_line(line.series[0], colour, 28575)
    _style_line(line.series[1], "252525", 22225, "dash")
    area += line
    _finish(area, title, y_title, "yyyy" if annual else "mmm/yy", len(t))
    area.legend.legendEntry = [LegendEntry(idx=0, delete=True)]          # hide the invisible base series
    if y_fmt:
        area.y_axis.number_format = y_fmt
        area.y_axis.numFmt.sourceLinked = False
    ws.add_chart(area, "H2")
    return ws


def line_chart_sheet(wb, sheet, df, title, y_title, annual=False, colours=None, y_max=None):
    from openpyxl.chart import LineChart, Reference
    if sheet in wb.sheetnames:
        del wb[sheet]
    ws = wb.create_sheet(sheet)
    xlsx_charts.write_table(ws, df, "%Y" if annual else "%Y-%m")
    n = len(df) + 1
    ch = LineChart()
    ch.add_data(Reference(ws, min_col=2, max_col=1 + df.shape[1], min_row=1, max_row=n), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=2, max_row=n))
    for i, s in enumerate(ch.series):
        _style_line(s, (colours or {}).get(df.columns[i]) or xlsx_charts.PALETTE[i % 8])
    if y_max is not None:
        ch.y_axis.scaling.min, ch.y_axis.scaling.max = 0, y_max
    _finish(ch, title, y_title, "yyyy" if annual else "mmm/yy", len(df))
    ws.add_chart(ch, f"{chr(ord('A') + min(df.shape[1] + 2, 20))}2")
    return ws


def duration_chart_sheet(wb, sheet, dtab, title):
    from openpyxl.chart import LineChart, Reference
    if sheet in wb.sheetnames:
        del wb[sheet]
    ws = wb.create_sheet(sheet)
    ws.cell(row=1, column=1, value="Exceedance probability %")
    cols = list(dtab.columns)
    # at most six curves: the pooled all-months curve plus evenly spread years
    yrs = [c for c in cols if not isinstance(c, str)]
    pick = yrs if len(yrs) <= 5 else [yrs[int(round(x))] for x in np.linspace(0, len(yrs) - 1, 5)]
    show = pick + [c for c in cols if isinstance(c, str)]
    for j, c in enumerate(cols):
        ws.cell(row=1, column=2 + j, value=str(c))
    for i, (e, row) in enumerate(dtab.iterrows(), start=2):
        ws.cell(row=i, column=1, value=int(e))
        for j, v in enumerate(row.values):
            ws.cell(row=i, column=2 + j, value=None if pd.isna(v) else float(v))
    ch = LineChart()
    n = len(dtab) + 1
    for k, c in enumerate(show):
        col = 2 + cols.index(c)
        ch.add_data(Reference(ws, min_col=col, max_col=col, min_row=1, max_row=n), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=2, max_row=n))
    for i, s in enumerate(ch.series):
        _style_line(s, "252525" if isinstance(show[i], str) else xlsx_charts.PALETTE[i % 8], 22225,
                    "dash" if isinstance(show[i], str) else None)
    ch.x_axis.title = "Probability that the capacity factor is at least this value (%)"
    _finish(ch, title, "Capacity factor (of nameplate)", "0", 0)
    ch.x_axis.number_format = "0"
    ch.y_axis.number_format = "0%"
    ch.y_axis.numFmt.sourceLinked = False
    ws.add_chart(ch, f"{chr(ord('A') + min(len(cols) + 3, 20))}2")
    return ws


def cargo_chart_sheet(wb, sheet, ann, keys, title):
    from openpyxl.chart import BarChart, LineChart, Reference
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.drawing.line import LineProperties
    if sheet in wb.sheetnames:
        del wb[sheet]
    ws = wb.create_sheet(sheet)
    plants_k = [k for k in keys if k[0] != "total"]
    tk = [k for k in keys if k[0] == "total"]
    t = pd.DataFrame(index=pd.DatetimeIndex([pd.Timestamp(int(y), 1, 1) for y in ann.index]))
    for _, nm in plants_k:
        t[f"{nm} mean"] = ann[f"{nm} cargoes mean"].values
    top = tk[0][1] if tk else plants_k[0][1]
    for q in ("P10", "P50", "P90"):
        t[f"{top} {q}"] = ann[f"{top} cargoes {q}"].values
    xlsx_charts.write_table(ws, t, "%Y")
    n = len(t) + 1
    cats = Reference(ws, min_col=1, min_row=2, max_row=n)
    bar = BarChart()
    bar.type, bar.grouping, bar.overlap, bar.gapWidth = "col", "stacked", 100, 40
    bar.add_data(Reference(ws, min_col=2, max_col=1 + len(plants_k), min_row=1, max_row=n), titles_from_data=True)
    bar.set_categories(cats)
    for i, s in enumerate(bar.series):
        base = xlsx_charts.fuel_colour("Gas", i)
        s.graphicalProperties = GraphicalProperties(solidFill=base if i == 0 else xlsx_charts._lighten(base, 0.5),
                                                    ln=LineProperties(noFill=True))
    ln = LineChart()
    ln.add_data(Reference(ws, min_col=2 + len(plants_k), max_col=1 + t.shape[1], min_row=1, max_row=n), titles_from_data=True)
    ln.set_categories(cats)
    for s, (c, d) in zip(ln.series, (("6B6B6B", "sysDot"), ("252525", None), ("6B6B6B", "sysDot"))):
        _style_line(s, c, 22225, d)
    ln.y_axis.delete = True
    bar += ln
    _finish(bar, title, "LNG cargoes per year", "yyyy", len(t))
    ws.add_chart(bar, f"{chr(ord('A') + min(t.shape[1] + 2, 20))}2")
    return ws


# ---------------------------------------------------------------------------------------------------------------
# workbook
# ---------------------------------------------------------------------------------------------------------------
# ---------------------------------------------------------------------------------------------------------------
# Barcarena terminal: take-or-pay offtake contracts (owner's table, Dec 2026)
# ---------------------------------------------------------------------------------------------------------------
TERMINAL_FROM, TERMINAL_TO = 2027, 2050
HH_DEFAULT = 5.4                  # ASSUMPTION, used only if henry_hub_daily.xlsx is absent (the owner's slide implies about 5.4)
# key, deck plant (None = industrial), TBtu per year, first month, last month (inclusive), price formula, start status
CONTRACTS = [
    dict(key="Alunorte", plant=None, tbtu=24.0, start="2027-01", end="2050-06", kind="HH", a=1.15, b=6.04,
         start_status="ASSUMPTION (Jan 2027)", formula="115% Henry Hub + US$6.04/MMBtu"),
    dict(key="Celba II", plant=240, tbtu=40.0, start="2027-01", end="2050-06", kind="JKM", a=0.90, b=0.0,
         start_status="ASSUMPTION (Jan 2027; plant already operating)", formula="90% JKM"),
    dict(key="PortoCem", plant=259, tbtu=100.0, start="2027-01", end="2041-07", kind="JKM", a=1.15, b=0.0,
         start_status="ASSUMPTION (Jan 2027)", formula="115% JKM"),
    dict(key="Celba III", plant="CELBA3", tbtu=10.0, start="2029-08", end="2044-07", kind="JKM", a=1.05, b=0.0,
         start_status="SOURCED (Aug 2029)", formula="105% JKM"),
]
NFE_COST_SHARE = 0.90             # NFE's LNG cost = 90% JKM (DERIVED: the table's Celba II spread is 0)


def _hh_series(months):
    """Henry Hub US$/MMBtu by month -> (Series, label). Workbook actual months, then the last front-month close held flat."""
    if HH_USD is not None:
        return pd.Series(float(HH_USD), index=months), "ASSUMPTION: --hh-usd flat %.2f US$/MMBtu" % HH_USD
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "output", "Data and Chart Outputs", "henry_hub_daily.xlsx")
    try:
        d = pd.read_excel(path, sheet_name="Data", index_col=0)
        d.index = pd.to_datetime(d.index)
        spot = d["Henry_Hub_USD_per_MMBtu"].dropna()
        fut = d["Henry_Hub_front_month_USD_per_MMBtu"].dropna()
        sm = spot.groupby(spot.index.to_period("M")).mean()
        last_c = float(fut.iloc[-1])
        last_d = fut.index[-1].date()
        cm = spot.index.max().to_period("M") - 1
        vals = []
        for m in months:
            k = m.to_period("M")
            vals.append(float(sm[k]) if (k <= cm and k in sm.index) else last_c)
        return pd.Series(vals, index=months), ("henry_hub_daily.xlsx: EIA spot monthly mean for complete past months (SOURCED), after that the last "
                                               "front-month close %.2f (%s) held flat (ASSUMPTION; no Henry Hub forward in the repo)" % (last_c, last_d))
    except Exception as e:   # noqa: BLE001
        return pd.Series(HH_DEFAULT, index=months), "ASSUMPTION: flat %.1f US$/MMBtu (henry_hub_daily.xlsx unreadable: %s)" % (HH_DEFAULT, type(e).__name__)


def terminal_tables(R, plants, hr):
    """Contract volume, burn, unburned volume and NFE margin by offtaker, monthly and annual, 2027-2050."""
    import fuel_index
    months, hours = R["months"], R["hours"]
    sel = (months.year >= TERMINAL_FROM) & (months.year <= TERMINAL_TO)
    if not sel.any():
        return None
    mm = months[sel]
    jkm = fuel_index.STATE.get("jkm")
    if jkm is None:
        try:
            jkm = fuel_index.JKMSeries(fuel_index.JKM_XLSX, fuel_index.JKM_CSV, None, None, "", False)
        except Exception as e:   # noqa: BLE001
            print("  Terminal sheets skipped: no JKM series (%s)" % e, flush=True)
            return None
    lag = fuel_index.JKM_LAG
    jk = [jkm.price(m.to_period("M") - lag) for m in mm]
    jkm_v = np.array([x[0] for x in jk])
    hh, hh_label = _hh_series(mm)
    nfe_cost = NFE_COST_SHARE * jkm_v
    codes = {pl["code"] for pl in plants}
    S = next(iter(R["lng_mmbtu"].values())).shape[0]
    mon = pd.DataFrame(index=mm)
    mon.index.name = "month"
    mon["JKM US$/MMBtu (index month = month less lag)"] = jkm_v
    mon["Henry Hub US$/MMBtu"] = hh.values
    mon["NFE LNG cost US$/MMBtu (0.90 x JKM)"] = nfe_cost
    store, total_margin = {}, np.zeros(len(mm))
    for c in CONTRACTS:
        k = c["key"]
        a, b = pd.Period(c["start"], "M"), pd.Period(c["end"], "M")
        act = np.array([a <= m.to_period("M") <= b for m in mm])
        vol = np.where(act, c["tbtu"] / 12.0, 0.0)                          # flat monthly profile (ASSUMPTION)
        price = c["a"] * (jkm_v if c["kind"] == "JKM" else hh.values) + c["b"]
        margin = vol * (price - nfe_cost)                                    # TBtu x US$/MMBtu = US$ million
        total_margin += margin
        mon[f"{k} contract TBtu"] = vol
        burn = None
        if c["plant"] in codes:
            burn = R["lng_mmbtu"][c["plant"]][:, sel] / 1e6                  # (S, n) TBtu
            for lab, q in (("mean", None), ("P10", 10), ("P90", 90)):
                mon[f"{k} burn TBtu {lab}"] = burn.mean(axis=0) if q is None else np.percentile(burn, q, axis=0)
            un = np.where(act[None, :], vol[None, :] - burn, np.nan)
            for lab, q in (("mean", None), ("P10", 10), ("P90", 90)):
                mon[f"{k} unburned TBtu {lab}"] = np.nanmean(un, axis=0) if q is None else np.nanpercentile(un, q, axis=0) if act.any() else np.nan
        mon[f"{k} contract price US$/MMBtu"] = np.where(act, price, np.nan)
        mon[f"{k} NFE margin US$m"] = margin
        store[k] = dict(vol=vol, burn=burn, act=act, margin=margin)
    mon["Total NFE margin US$m"] = total_margin
    # annual
    yrs = sorted(set(mm.year))
    ann = pd.DataFrame(index=pd.Index(yrs, name="year"))
    for c in CONTRACTS:
        k, st = c["key"], store[c["key"]]
        ann[f"{k} contract TBtu"] = [st["vol"][mm.year == y].sum() for y in yrs]
        if st["burn"] is not None:
            by = np.stack([st["burn"][:, mm.year == y].sum(axis=1) for y in yrs], axis=1)
            uy = np.stack([np.where(st["act"][mm.year == y][None, :], st["vol"][mm.year == y][None, :] - st["burn"][:, mm.year == y],
                                    0.0).sum(axis=1) for y in yrs], axis=1)
            for lab, q in (("mean", None), ("P10", 10), ("P90", 90)):
                ann[f"{k} burn TBtu {lab}"] = by.mean(axis=0) if q is None else np.percentile(by, q, axis=0)
            for lab, q in (("mean", None), ("P10", 10), ("P90", 90)):
                ann[f"{k} unburned TBtu {lab}"] = uy.mean(axis=0) if q is None else np.percentile(uy, q, axis=0)
        ann[f"{k} NFE margin US$m"] = [st["margin"][mm.year == y].sum() for y in yrs]
    ann["Total NFE margin US$m"] = [total_margin[mm.year == y].sum() for y in yrs]
    ann.insert(0, "JKM US$/MMBtu (mean)", [jkm_v[mm.year == y].mean() for y in yrs])
    ann.insert(1, "Henry Hub US$/MMBtu (mean)", [hh.values[mm.year == y].mean() for y in yrs])
    inp = pd.DataFrame([{
        "offtaker": c["key"], "deck plant": ("industrial (no plant)" if c["plant"] is None else str(c["plant"])),
        "contract TBtu per year": c["tbtu"], "first month": c["start"], "start status": c["start_status"], "last month (inclusive)": c["end"],
        "price formula": c["formula"], "take-or-pay": "yes (owner's table)",
        "heat rate MMBtu/MWh": (hr[c["plant"]][0] if c["plant"] in hr else None),
        "heat rate status": (hr[c["plant"]][1] if c["plant"] in hr else "n/a"),
        "implied utilisation at contract volume = TBtu / (MW x heat rate x 8,760 h)": None} for c in CONTRACTS]).set_index("offtaker")
    inp.loc["(index)"] = [None] * inp.shape[1]
    inp = inp.drop("(index)")
    extra = pd.DataFrame({"item": ["NFE LNG cost", "Henry Hub", "JKM", "JKM index month", "monthly volume profile", "end months",
                                   "margin definition", "unburned definition"],
                          "value / basis": ["0.90 x JKM US$/MMBtu: DERIVED (the table gives Celba II at 90% JKM with spread 0)",
                                            hh_label, "; ".join(jkm.src) + "; long-run: " + jkm.lr_label,
                                            "JKM of month m - %d (ASSUMPTION, same lag as the CVU)" % lag,
                                            "annual TBtu / 12 per month (ASSUMPTION; no seasonal profile in the table)",
                                            "contract active from its first month to its last month inclusive (ASSUMPTION on reading 'until')",
                                            "contract volume x (contract price - NFE LNG cost), US$ million; take-or-pay so paid on the full volume, "
                                            "regardless of burn; deterministic (no scenario spread)",
                                            "contract TBtu - burn TBtu in the months the contract is active; negative = burn above the contract "
                                            "volume (bought elsewhere); unburned LNG is resold or kept (no resale margin modelled)"]})
    return dict(monthly=mon.round(4), annual=ann.round(4), inputs=inp, extra=extra, hh_label=hh_label, jkm=jkm)


def _terminal_charts(wb, T, label):
    from openpyxl.chart import BarChart, LineChart, Reference
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.drawing.line import LineProperties
    ann = T["annual"]
    idx = pd.DatetimeIndex([pd.Timestamp(int(y), 1, 1) for y in ann.index])
    keys = [c["key"] for c in CONTRACTS]
    # 1. volume vs burn by offtaker
    sheet = "Chart Terminal volume"
    if sheet in wb.sheetnames:
        del wb[sheet]
    ws = wb.create_sheet(sheet)
    t = pd.DataFrame(index=idx)
    for k in keys:
        t[f"{k} contract TBtu"] = ann[f"{k} contract TBtu"].values
    burn_keys = [k for k in keys if f"{k} burn TBtu mean" in ann.columns]
    for k in burn_keys:
        t[f"{k} burn TBtu (mean)"] = ann[f"{k} burn TBtu mean"].values
    xlsx_charts.write_table(ws, t, "%Y")
    n = len(t) + 1
    cats = Reference(ws, min_col=1, min_row=2, max_row=n)
    bar = BarChart()
    bar.type, bar.grouping, bar.overlap, bar.gapWidth = "col", "stacked", 100, 40
    bar.add_data(Reference(ws, min_col=2, max_col=1 + len(keys), min_row=1, max_row=n), titles_from_data=True)
    bar.set_categories(cats)
    pal = ["8C8C8C", xlsx_charts.fuel_colour("Gas", 0), xlsx_charts._lighten(xlsx_charts.fuel_colour("Gas", 0), 0.45), "C9A66B"]
    for s_, c_ in zip(bar.series, pal):
        s_.graphicalProperties = GraphicalProperties(solidFill=c_, ln=LineProperties(noFill=True))
    ln = LineChart()
    ln.add_data(Reference(ws, min_col=2 + len(keys), max_col=1 + t.shape[1], min_row=1, max_row=n), titles_from_data=True)
    ln.set_categories(cats)
    for s_, (c_, d_) in zip(ln.series, (("252525", None), ("6B6B6B", "dash"), ("A83232", "sysDot"))):
        _style_line(s_, c_, 22225, d_)
    bar += ln
    _finish(bar, f"Barcarena terminal: take-or-pay contract volume (bars) vs simulated gas burn (lines), TBtu per year - {label}",
            "TBtu per year", "yyyy", len(t))
    ws.add_chart(bar, f"{chr(ord('A') + min(t.shape[1] + 2, 20))}2")
    # 2. margin by offtaker
    sheet = "Chart Terminal margin"
    if sheet in wb.sheetnames:
        del wb[sheet]
    ws = wb.create_sheet(sheet)
    m = pd.DataFrame(index=idx)
    for k in keys:
        m[f"{k} NFE margin US$m"] = ann[f"{k} NFE margin US$m"].values
    m["Total"] = ann["Total NFE margin US$m"].values
    xlsx_charts.write_table(ws, m, "%Y")
    n = len(m) + 1
    cats = Reference(ws, min_col=1, min_row=2, max_row=n)
    bar = BarChart()
    bar.type, bar.grouping, bar.overlap, bar.gapWidth = "col", "stacked", 100, 40
    bar.add_data(Reference(ws, min_col=2, max_col=1 + len(keys), min_row=1, max_row=n), titles_from_data=True)
    bar.set_categories(cats)
    for s_, c_ in zip(bar.series, pal):
        s_.graphicalProperties = GraphicalProperties(solidFill=c_, ln=LineProperties(noFill=True))
    ln = LineChart()
    ln.add_data(Reference(ws, min_col=2 + len(keys), max_col=2 + len(keys), min_row=1, max_row=n), titles_from_data=True)
    ln.set_categories(cats)
    _style_line(ln.series[0], "252525", 22225)
    bar += ln
    _finish(bar, f"Barcarena terminal: NFE margin by offtaker = volume x (contract price - 0.90 x JKM), US$ million per year - {label}",
            "US$ million per year", "yyyy", len(m))
    ws.add_chart(bar, f"{chr(ord('A') + min(m.shape[1] + 2, 20))}2")


def _tag(name):
    return re.sub(r"[^A-Za-z0-9 ]", "", name).strip().title()[:12]


def write_workbook(out_path, p, meta, sim, plants, hr, cargo, label, run_s=None, sims=None):
    th = meta["th"]
    long_label, label = label, label.split(" (")[0]
    nameplates = {pl["code"]: _nameplate(pl, th, p) for pl in plants}
    R = compute(sim, p, plants, hr, cargo, nameplates)
    months, n = R["months"], len(R["months"])
    S = sim["plant_gen"].shape[0]
    sheets, notes_sheets = {}, []
    # --- Plants / inputs
    rows = []
    for pl in plants:
        code = pl["code"]
        j = pl["idx"]
        cl = _clast(code)
        gm = R["plants"][code]["gmin"]
        rows.append({
            "deck number": code, "deck name": pl["name"], "submarket": pl["sub_name"],
            "nameplate MW": nameplates[code][0], "nameplate basis": nameplates[code][1],
            "in service from": str(months[R["plants"][code]["served"].argmax()].date()) if R["plants"][code]["served"].any() else "not in horizon",
            "CVU in the LP R$/MWh (ONS where published, else deck clast.dat; first study year)": float(p["cvu"][j]),
            "deck clast.dat CVU by study year 1-5 R$/MWh": ", ".join(f"{v:g}" for v in cl) if cl else "n/a",
            "must-run minimum MW, months with a floor": ", ".join(sorted({f"{v:g}" for v in gm if v > 0})) or "none",
            "heat rate MMBtu/MWh (HHV)": hr[code][0], "heat rate status": hr[code][1],
            "implied fuel cost R$/MMBtu = LP CVU / heat rate (upper bound: CVU also holds variable O&M)": round(float(p["cvu"][j]) / hr[code][0], 2)})
    plants_df = pd.DataFrame(rows).set_index("deck number")
    sheets["Plants"] = plants_df
    sheets["LNG inputs"] = pd.DataFrame({"value": [cargo], "status": ["ASSUMPTION"],
                                         "note": ["standard ~170,000 m3 carrier, about 3.4 TBtu; edit here and in 'LNG live'"]},
                                        index=["LNG cargo size MMBtu"])
    # --- Input status
    st = [("Plant names, numbers, submarket", "PMO March 2026 deck conft.dat / term.dat", "SOURCED"),
          ("Nameplate MW", "deck expt.dat POTEF (last entry)", "SOURCED"),
          ("Availability MW and must-run minimum MW by month", "deck term.dat + dated expt.dat (POTEF, FCMAX, TEIFT, IPTER, GTMIN) + manutt.dat, as built by the model", "SOURCED"),
          ("CVU R$/MWh", "ONS PMO CVU list where published (clast.dat of the deck otherwise); constant in the LP over the horizon", "SOURCED"),
          ("Heat rate MMBtu/MWh", "240 and 259: contract TBtu / (MW x 8,760 h) from the owner's offtake table; CELBA3: ASSUMPTION (see 'Plants'); none in the deck (clasgas.dat empty)", "DERIVED / ASSUMPTION"),
          ("LNG cargo size", f"{cargo:,.0f} MMBtu", "ASSUMPTION"),
          ("Generation, CMO, probabilities, capacity factor", "simulation of the trained SDDP policy", "DERIVED"),
          ("Gas burn MMBtu / cargoes", "generation MWh x heat rate; MMBtu / cargo size", "DERIVED (from the ASSUMPTIONs above)")]
    sheets["Input status"] = pd.DataFrame(st, columns=["input", "source / basis", "status"]).set_index("input")
    # --- per plant
    charts = []   # (sheetname, builder, args)
    for pl in plants:
        code, nm = pl["code"], pl["name"]
        tg = _tag(nm)
        r = R["plants"][code]
        sheets[f"{tg} monthly"] = r["monthly"]
        sheets[f"{tg} annual"] = r["annual"]
        sheets[f"{tg} duration"] = r["duration"]
        charts.append(("mon", pl, tg, r))
    sheets["LNG monthly"] = R["lng_tables"]["monthly"]
    sheets["LNG annual"] = R["lng_tables"]["annual"]
    # --- Barcarena terminal take-or-pay (owner's offtake table)
    T = terminal_tables(R, plants, hr)
    if T is not None:
        sheets["Terminal annual"] = T["annual"]
        sheets["Terminal monthly"] = T["monthly"]
        sheets["Terminal inputs"] = T["inputs"]
        sheets["Terminal basis"] = T["extra"].set_index("item")
        st.append(("Terminal contracts (volume, price formula, end dates)", "owner's NFE offtake table (take-or-pay): Alunorte 24 TBtu/yr to Jun 2050; Celba II 40 to Jun 2050; PortoCem 100 to Jul 2041; Celba III 10 from Aug 2029 to Jul 2044", "SOURCED"))
        st.append(("Terminal start months (Alunorte, PortoCem, Celba II)", "Jan 2027", "ASSUMPTION"))
        st.append(("NFE LNG cost", "0.90 x JKM (Celba II price, spread 0)", "DERIVED"))
        st.append(("Henry Hub for Alunorte", T["hh_label"], "SOURCED / ASSUMPTION"))
        sheets["Input status"] = pd.DataFrame(st, columns=["input", "source / basis", "status"]).set_index("input")
    # --- LNG live (formulas on the per-plant annual GWh percentiles, heat rates and cargo size)
    live = []
    for pl in plants:
        a = R["plants"][pl["code"]]["annual"]
        for y in a.index:
            live.append({"plant": pl["name"], "year": int(y),
                         "GWh P10": a.at[y, "generation GWh P10"], "GWh P50": a.at[y, "generation GWh P50"],
                         "GWh P90": a.at[y, "generation GWh P90"], "GWh mean": a.at[y, "generation GWh mean"]})
    live = pd.DataFrame(live)
    # --- notes
    runtxt = f"{S} simulated scenarios" + (f", run {run_s / 60:.0f} min" if run_s else "")
    notes = [
        "PER-PLANT DISPATCH DISTRIBUTIONS (Brazil NEWAVE-style model)",
        f"Scenario: {long_label}. {runtxt}. Months {months[0]:%b/%y} to {months[-1]:%b/%y}.",
        "",
        "WHAT THIS IS",
        "Distribution across the model's simulated inflow scenarios of the monthly dispatch of selected thermal plants "
        "(default: NT BARCARENA = CELBA 2 and PORTOCEM I, both gas, North submarket), the CMO of their submarket, and the "
        "LNG a Barcarena terminal would have to supply to burn it. Same simulation as brazil_newave_model.xlsx; not a forecast "
        "of the plants' actual dispatch.",
        "",
        "UNITS",
        "Generation = average MW over the month (block-weighted: the sum over the load blocks of block duration x MW); GWh = MW x hours in the month / 1000. "
        "Annual MW = hours-weighted mean of the months of the calendar year that are in the model (the first year starts in the study's first month; "
        "a plant not yet in service counts at 0 MW in the annual MW and GWh). Capacity factor = generation / nameplate MW, only over months in service "
        "(from the first month with availability above 1 MW); a full-year column marks a complete in-service year. CMO = block-weighted R$/MWh of the plant's submarket. "
        "P10/P50/P90 = percentiles of the scenarios (annual figures are percentiles of the scenario's annual value, never sums of monthly percentiles).",
        "",
        "PROBABILITIES",
        f"P(generation above must-run minimum) = share of scenarios whose monthly generation exceeds the deck minimum (GTMIN) by more than {TOL_MW:g} MW "
        f"(a plant with no minimum: the same as any generation). P(any generation) = generation above {TOL_MW:g} MW. P(full output) = generation within {TOL_MW:g} MW "
        "of the month's availability. Annual versions are shares of scenario-months of the year; 'P(year above must-run minimum in every month)' is per scenario-year.",
        "",
        "MUST-RUN IN THE MODEL",
        "The deck's GTMIN (expt.dat, term.dat) is the lower bound of the plant's generation in EVERY load block (hard LP bound, no penalty), so a must-run month shows "
        "P(any generation) = 100% and generation at or above the minimum in every scenario; above it the plant dispatches in merit order (CVU against the submarket CMO). "
        "Read the 'must-run minimum MW' column on each monthly sheet for the schedule actually applied: for Barcarena the deck's expt.dat GTMIN (580.83 MW) is dated Jul-Dec of 2026, 2027, 2028 and 2029 and is "
        "OPEN-ENDED from Jul 2030, so the model applies 580.83 MW to every month from Jul 2030 on; in the months outside those dated windows the deck's term.dat 'D+' minimum applies (290.42 MW, the "
        "annual-average value), which is what shows for Jan-Jun 2027-2030. No unit commitment, start-up cost, "
        "take-or-pay gas, LNG supply limit or transmission constraint inside the submarket is modelled; availability = POT x FCMAX x (1 - TEIF) x (1 - IP) with the deck's dated changes.",
        "",
        "DISPATCH-DURATION SHEETS",
        "Rows = probability (exceedance, %) that the annual capacity factor is at least the value; columns = complete in-service years, and 'all in-service months' = every scenario-month pooled "
        "(monthly capacity factor). A flat curve = the same capacity factor in every scenario (must-run or always out of merit).",
        "",
        "LNG VIEW",
        f"Gas burn MMBtu = generation MWh x heat rate (MMBtu/MWh, HHV); cargoes = MMBtu / {cargo:,.0f} MMBtu. HEAT RATES ARE AN ASSUMPTION ('Plants' sheet): no heat rate or fuel price is in the deck "
        "(clasgas.dat is empty; term.dat and clast.dat carry only availability and CVU), and none was found in an opened ANEEL, EPE or CCEE document. The implied fuel cost "
        "(LP CVU / heat rate) is shown beside them as a plausibility check only. The cargo size is also an ASSUMPTION. 'Both plants' percentiles come from the scenario-by-scenario sum "
        "(percentiles do not add). Terminal send-out capacity, boil-off, storage and other gas customers are not included. 'LNG live' recomputes per-plant P10/P50/P90/mean cargoes "
        "from the GWh percentiles with Excel formulas that read the heat rates on 'Plants' and the cargo size on 'LNG inputs': edit those cells to see other values (the 'Both plants' columns on "
        "'LNG monthly'/'LNG annual' and the charts use the values at run time; change them with --heat-rates and --cargo-mmbtu).",
        "",
        "TERMINAL TAKE-OR-PAY (sheets 'Terminal annual', 'Terminal monthly', 'Terminal inputs', 'Terminal basis', charts)",
        "NFE's offtake contracts for the Barcarena terminal (owner's table, take-or-pay): Alunorte 24 TBtu/yr to Jun 2050 at 115% Henry Hub + US$6.04; Celba II 40 TBtu/yr to Jun 2050 at 90% JKM; "
        "PortoCem 100 TBtu/yr to Jul 2041 at 115% JKM; Celba III 10 TBtu/yr from Aug 2029 to Jul 2044 at 105% JKM. Burn = simulated MWh x heat rate (mean, P10, P90 across scenarios); "
        "unburned = contract - burn while the contract is active; NFE margin = contract volume x (contract price - 0.90 x JKM) in US$ million (take-or-pay: paid on the full volume, so the margin does "
        "not depend on dispatch). Dispatch itself stays economic (CVU against CMO): the contracts are not modelled as must-run, the unburned LNG is resold or kept (no resale margin). "
        "Start months for Alunorte, PortoCem and Celba II are an ASSUMPTION (Jan 2027). Details and labels on 'Terminal basis'.",
        "",
        "INPUT STATUS",
        "See the 'Input status' sheet (SOURCED / DERIVED / ASSUMPTION for every input).",
    ]
    titles = {"WHAT THIS IS", "UNITS", "PROBABILITIES", "MUST-RUN IN THE MODEL", "DISPATCH-DURATION SHEETS", "LNG VIEW", "INPUT STATUS",
              notes[[i for i, l in enumerate(notes) if l.startswith("TERMINAL TAKE-OR-PAY")][0]]}
    sheets["LNG live"] = live.set_index("plant")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    xlsx_notes.write_workbook(out_path, sheets, notes, titles)
    from openpyxl import load_workbook
    wb = load_workbook(out_path)
    # formulas on 'LNG live': columns A plant, B year, C-F GWh, G.. formulas
    ws = wb["LNG live"]
    hdr = ["MMBtu mean (live)", "cargoes P10 (live)", "cargoes P50 (live)", "cargoes P90 (live)", "cargoes mean (live)"]
    for j, h in enumerate(hdr):
        ws.cell(row=1, column=7 + j, value=h)
    hr_col = list(plants_df.columns).index("heat rate MMBtu/MWh (HHV)") + 2
    hr_letter = ws.cell(row=1, column=hr_col).column_letter
    # sheet columns: A plant, B year, C-F GWh P10/P50/P90/mean
    for i in range(len(live)):
        rr = i + 2
        prow = [k for k, pl in enumerate(plants) if pl["name"] == live.at[i, "plant"]][0] + 2
        hrc = f"Plants!${hr_letter}${prow}"
        cg = "'LNG inputs'!$B$2"
        ws.cell(row=rr, column=7, value=f"=F{rr}*1000*{hrc}")
        ws.cell(row=rr, column=8, value=f"=C{rr}*1000*{hrc}/{cg}")
        ws.cell(row=rr, column=9, value=f"=D{rr}*1000*{hrc}/{cg}")
        ws.cell(row=rr, column=10, value=f"=E{rr}*1000*{hrc}/{cg}")
        ws.cell(row=rr, column=11, value=f"=F{rr}*1000*{hrc}/{cg}")
    # charts
    gas = xlsx_charts.fuel_colour("Gas")
    for _, pl, tg, r in charts:
        nm = pl["name"]
        mon, ann = r["monthly"], r["annual"]
        fan_chart_sheet(wb, f"Chart {tg} monthly",
                        mon[["generation MW P10", "generation MW P50", "generation MW P90", "generation MW mean"]].set_axis(
                            ["P10", "P50", "P90", "mean"], axis=1),
                        f"{nm}: monthly generation across scenarios, average MW (P10-P90 band, P50, mean) - {label}",
                        "MW (monthly average)", gas)
        a2 = ann[["generation MW P10", "generation MW P50", "generation MW P90", "generation MW mean"]].set_axis(
            ["P10", "P50", "P90", "mean"], axis=1)
        a2.index = pd.DatetimeIndex([pd.Timestamp(int(y), 1, 1) for y in a2.index])
        fan_chart_sheet(wb, f"Chart {tg} annual", a2,
                        f"{nm}: annual generation across scenarios, average MW (P10-P90 band, P50, mean) - {label}",
                        "MW (annual average)", gas, annual=True)
        pr = mon[["P(generation above must-run minimum) %", "P(any generation) %", "P(full output) %"]].copy()
        pr.columns = ["P(above must-run minimum)", "P(any generation)", "P(full output)"]
        pr = pr[r["served"]]
        if len(pr):
            line_chart_sheet(wb, f"Chart {tg} prob", pr, f"{nm}: probability of dispatch by month, % of scenarios - {label}",
                             "% of scenarios", colours={"P(above must-run minimum)": gas, "P(any generation)": "6B6B6B",
                                                        "P(full output)": "252525"}, y_max=100)
        if r["duration"].shape[1]:
            duration_chart_sheet(wb, f"Chart {tg} duration", r["duration"],
                                 f"{nm}: dispatch duration, annual capacity factor across scenarios - {label}")
    lt = R["lng_tables"]
    top = lt["keys"][-1][1]
    mm = lt["monthly"]
    fan_chart_sheet(wb, "Chart LNG monthly",
                    mm[[f"{top} cargoes P10", f"{top} cargoes P50", f"{top} cargoes P90", f"{top} cargoes mean"]].set_axis(
                        ["P10", "P50", "P90", "mean"], axis=1),
                    f"{top}: LNG cargoes per month across scenarios (P10-P90 band, P50, mean) - {label}", "cargoes per month", gas)
    cargo_chart_sheet(wb, "Chart LNG cargoes", lt["annual"], lt["keys"],
                      f"LNG cargoes per year for {top.lower()} (mean by plant, bars; P10 / P50 / P90 of the total, lines) - {label}")
    if T is not None:
        _terminal_charts(wb, T, label)
    xlsx_charts.save_atomic(wb, out_path)
    return R


def cli_args(ap):
    """Arguments added to the model script's parser."""
    ap.add_argument("--plants", default=DEFAULT_PLANTS, help="thermal plants whose monthly dispatch is recorded and written to "
                    "brazil_newave_plant_dispatch.xlsx: deck names or numbers, comma separated ('none' = no plant output)")
    ap.add_argument("--heat-rates", default="", help="MMBtu/MWh (HHV) per plant as 'NT BARCARENA=7.0,PORTOCEM I=9.0' (ASSUMPTION defaults)")
    ap.add_argument("--cargo-mmbtu", type=float, default=CARGO_MMBTU, help="LNG cargo size in MMBtu (ASSUMPTION default 3.4e6)")
    ap.add_argument("--sim-dtype", choices=["auto", "float32", "float64"], default="auto",
                    help="storage type of the simulation result arrays (auto = float32 above 100,000 scenario-stages)")
    ap.add_argument("--plant-out", default=None, help="plant workbook path (default beside the model workbook)")


def sim_dtype(choice, sims, stages):
    if choice == "float32" or (choice == "auto" and sims * stages > 100000):
        return np.float32
    return np.float64


def sim_memory_mb(sim):
    return sum(v.nbytes for v in sim.values() if hasattr(v, "nbytes")) / 1e6
