"""NEWAVE equivalent-reservoir (REE) energy functions, rebuilt plant by plant from the deck.

NEWAVE aggregates each REE's plants into one energy reservoir and makes its energy quantities depend on the stored
energy EA through second-degree parabolas fitted to THREE points: minimum storage, 65% of the useful volume and
maximum storage, all reservoirs at the same % of their useful volume (parallel operation). Its pmo.dat lists the
productivities behind them (legend: PDTMIN / PDTMED '65% DO V.U.' / PDTMAX, PDTARM for stored energy, PDCMIN / PDCMED /
PDCMAX for the controllable energy, PDVMIN / PDVMED / PDVMAX for evaporation) and the 'RETAS DE PERDAS POR ENGOLIMENTO
MAXIMO' (lines of run-of-river energy lost to turbine limits). This module computes the same quantities from
hidr.dat, confhd.dat, modif.dat and vazoes.dat:

  productivity of plant j at useful-volume fraction x   rho_j(x) = specific productivity x net head
      net head = level(x) [volume-level polynomial, or modif CMONT] - mean tailrace [hidr, or modif CFUGA by month]
                 - hydraulic losses (metres, or % of the gross head); run-of-river plants: fixed level
  accumulated productivity of reservoir i                acc_i(x) = sum of rho_j(x) over i and every plant below it
      (confhd downstream links; plants in another submarket are reached through the deck's fictitious plants)
  stored energy                                          EA(x) = sum_i Vutil_i / 2.63 x integral_0^x acc_i     [MWmonth]
  controllable-energy correction                         FC(x) = sum_i Qinc_i acc_i(x) / sum_i Qinc_i acc_i(65%)
      (Qinc_i = long-term mean natural inflow between reservoir i and the reservoirs above it, by calendar month)
  maximum hydro generation                               GHmax(x) = sum_j availability x sum over machine sets of
      n x min(P_nominal, specific productivity x net head x q_nominal x (net head / nominal head)^k),
      k = 0.5 Francis / Pelton, 0.2 Kaplan and others (turbine limit below the nominal head, generator above)
  minimum-outflow energy                                 EVMIN(x) = sum_i Qmin_i x (rho_i(x) + run-of-river plants
      between i and the next reservoir)                  (Qmin: hidr historical minimum, modif VAZMIN / VAZMINT;
      with slots also TURBMINT and ghmin.dat / productivity)
  evaporated energy                                      EVAP(x) = sum_i coefficient [mm/month] x area_i(x) x acc_i(x)
  run-of-river energy lost to turbine limits             per historical month and plant: productivity x the part of the
      inflow between the reservoirs above and the plant that exceeds (turbine flow - minimum outflow of those
      reservoirs); REE loss fitted as a convex piecewise-linear function of the REE's gross run-of-river energy
  controllable share of the inflow energy                least-squares slope through the origin of EC on ENA, history

Nothing here is calibrated. What the deck does not hold (NEWAVE reads it elsewhere or computes it differently) is
listed in NOT_REPRESENTED.
"""
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DECK = os.path.join(HERE, "deck_pmo_2026_03")
MWMONTH = 2.63                     # hm3 x MW/(m3/s) -> MWmonth (NEWAVE's fixed month of 2.63e6 s)
X = np.round(np.linspace(0.0, 1.0, 21), 2)   # useful-volume fractions (parallel operation)
I65 = int(np.where(X == 0.65)[0][0])
TURBINE_K = {1: 0.5, 3: 0.5, 2: 0.2}          # Francis, Pelton, Kaplan
TURBINE_K_OTHER = 0.2                          # ASSUMPTION for other turbine types (bulb, ...)
NOT_REPRESENTED = [
    "tailrace polynomials vs outflow (hidr, polinjus.csv): the mean tailrace level is used, as in NEWAVE's REE "
    "productivities",
    "the individual-plant stages of the hybrid NEWAVE (ree.dat: plants individualised to Mar 2027, FPHA cuts)",
    "minimum outflow of run-of-river plants (only reservoirs enter the minimum-outflow energy; the TURBMINT of a "
    "run-of-river plant - Teles Pires, Piraju - and Itaipu's ghmin.dat are not added: Itaipu's minimum generation is "
    "carried by Porto Primavera's dated VAZMINT)",
    "dated limits are applied by REE and month through ree_functions(slots) (VAZMINT, TURBMAXT, CFUGA, CMONT, "
    "TURBMINT and ghmin.dat of reservoir plants as minimum outflows, VMAXT / VMINT as stored-energy limits); the static "
    "ree_functions() still averages them by calendar month",
]

_CACHE = {}


def _poly(c, v):
    return sum(float(c[k]) * v ** k for k in range(len(c)))


def plant_data():
    """One record per existing confhd plant with the modif.dat overrides applied. Dated overrides (CFUGA, CMONT,
    VAZMINT) become 12 calendar-month values = the mean over the deck's study months (value in force each month)."""
    if "plants" in _CACHE:
        return _CACHE["plants"]
    import inewave.newave as nw
    c = nw.Confhd.read(os.path.join(DECK, "confhd.dat")).usinas.set_index("codigo_usina")
    h = nw.Hidr.read(os.path.join(DECK, "hidr.dat")).cadastro
    ree_sub = nw.Ree.read(os.path.join(DECK, "ree.dat")).rees.set_index("codigo").submercado
    months = pd.date_range("2026-03-01", "2030-12-01", freq="MS")
    mon = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]
    P = {}
    for i in c.index:
        if str(c.at[i, "usina_existente"]).strip() != "EX":
            continue
        r = h.loc[i]
        n = int(r.numero_conjuntos_maquinas or 0)
        sets = [[float(r[f"maquinas_conjunto_{k}"] or 0), float(r[f"potencia_nominal_conjunto_{k}"] or 0),
                 float(r[f"queda_nominal_conjunto_{k}"] or 0), float(r[f"vazao_nominal_conjunto_{k}"] or 0)]
                for k in range(1, 6)]
        P[i] = dict(name=str(c.at[i, "nome_usina"]).strip(), ree=int(c.at[i, "ree"]),
                    sub=int(ree_sub[int(c.at[i, "ree"])]), posto=int(c.at[i, "posto"]),
                    down=int(c.at[i, "codigo_usina_jusante"] or 0), vmin=float(r.volume_minimo or 0),
                    vmax=float(r.volume_maximo or 0), vc=[float(r[f"a{k}_volume_cota"] or 0) for k in range(5)],
                    ca=[float(r[f"a{k}_cota_area"] or 0) for k in range(5)],
                    rho_esp=float(r.produtibilidade_especifica or 0), perdas=float(r.perdas or 0),
                    tipo_perda=int(r.tipo_perda or 0), cfuga=np.full(12, float(r.canal_fuga_medio or 0)),
                    cmont=None, nsets=n, sets=sets, turbine=int(r.tipo_turbina or 0),
                    avail=(1 - float(r.teif or 0) / 100) * (1 - float(r.ip or 0) / 100),
                    qmin=np.full(12, float(r.vazao_minima_historica or 0)),
                    evap=np.array([float(r[f"evaporacao_{m}"] or 0) for m in mon]),
                    regulation=str(r.tipo_regulacao).strip(), vref=float(r.volume_referencia or 0))
    # modif.dat
    m = nw.Modif.read(os.path.join(DECK, "modif.dat"))
    cur, dated = None, {}
    for reg in m.data:
        kind, d = type(reg).__name__, reg.data
        if kind == "USINA":
            cur = int(d[0]) if int(d[0]) in P else None
            continue
        if cur is None or not d:
            continue
        p = P[cur]
        if kind == "VOLMIN":
            p["vmin_new"] = (float(d[0]), str(d[1]))
        elif kind == "VOLMAX":
            p["vmax_new"] = (float(d[0]), str(d[1]))
        elif kind == "VOLCOTA":
            p["vc"] = [float(x) for x in d[:5]]
        elif kind == "NUMCNJ":
            p["nsets"] = int(d[0])
        elif kind == "NUMMAQ":
            p["sets"][int(d[1]) - 1][0] = float(d[0])
        elif kind == "POTEFE":
            p["sets"][int(d[1]) - 1][1] = float(d[0])
        elif kind == "VAZMIN":
            p["qmin"] = np.full(12, float(d[0]))
        elif kind in ("CFUGA", "CMONT", "VAZMINT", "VMAXT", "VMINT", "TURBMINT", "TURBMAXT"):
            dated.setdefault((cur, kind), []).append((pd.Timestamp(int(d[1]), int(d[0]), 1), float(d[2])))
    for p in P.values():
        v0, v1 = p["vmin"], p["vmax"]
        for key, tgt in (("vmin_new", "vmin"), ("vmax_new", "vmax")):
            if key in p:
                val, unit = p.pop(key)
                p[tgt] = v0 + val / 100 * (v1 - v0) if "%" in unit else val
    gm = {}
    for ln in open(os.path.join(DECK, "ghmin.dat"), encoding="latin-1"):
        t = ln.split()
        if len(t) >= 5 and t[0].isdigit() and t[1].isdigit() and int(t[0]) in P and t[3] == "0":
            if t[2].isdigit():
                gm.setdefault(int(t[0]), {})[pd.Timestamp(int(t[2]), int(t[1]), 1)] = float(t[4])
            elif t[2] == "POS":                       # months after the study: the same calendar month, held
                for y in range(2031, 2046):
                    gm.setdefault(int(t[0]), {})[pd.Timestamp(y, int(t[1]), 1)] = float(t[4])
    for p in P.values():
        p["dyn"] = {}                                   # dated modif.dat entries (step functions by month)
        p["base"] = dict(cfuga=p["cfuga"].copy(), qmin=p["qmin"].copy())
    for i, rows in gm.items():
        P[i]["dyn"]["GHMIN"] = pd.Series(rows).sort_index()
    for (i, kind), rows in dated.items():
        full = pd.Series(dict(rows)).sort_index()
        P[i]["dyn"][kind] = full
        if kind in ("VMAXT", "VMINT", "TURBMINT", "TURBMAXT"):
            continue                                    # step functions used per month (plant_view), no calendar mean
        # an entry dated before the first study month (e.g. Jan 2026) stays in force: carry it forward
        s = full.reindex(full.index.union(months)).ffill().reindex(months)
        base = {"CFUGA": P[i]["cfuga"], "VAZMINT": P[i]["qmin"]}.get(kind)
        if base is not None:
            s = s.fillna(pd.Series(base[months.month - 1], index=months))
        else:
            s = s.bfill()
        cal = s.groupby(s.index.month).mean().reindex(range(1, 13)).values
        P[i][{"CFUGA": "cfuga", "CMONT": "cmont", "VAZMINT": "qmin"}[kind]] = cal
    for p in P.values():
        p["vutil"] = max(p["vmax"] - p["vmin"], 0.0)
        # NEWAVE reservoirs = monthly regulation (hidr 'M') with a useful volume; daily / weekly plants are
        # run-of-river at their reference volume (hidr volume_referencia, else the maximum)
        p["reservoir"] = p["vutil"] > 1e-6 and p["regulation"] == "M"
        if not p["reservoir"]:
            if p["vutil"] > 1e-6:
                p["vmin"] = p["vref"] if p["vmin"] <= p["vref"] <= p["vmax"] and p["vref"] > 0 else p["vmax"]
            p["vutil"] = 0.0
        p["sets"] = [s for s in p["sets"][:p["nsets"]] if s[0] > 0 and s[1] > 0]
        p["mw"] = sum(s[0] * s[1] for s in p["sets"])
        p["qmax"] = sum(s[0] * s[3] for s in p["sets"])
    _CACHE["plants"] = P
    return P


def net_head(p, x, m):
    """Net head (m) of plant p at useful-volume fractions x (array) in calendar month m (1-12)."""
    x = np.asarray(x, float)
    if p["cmont"] is not None:
        level = np.full(x.shape, float(p["cmont"][m - 1]))
    else:
        level = _poly(p["vc"], p["vmin"] + x * p["vutil"])
    gross = level - float(p["cfuga"][m - 1])
    net = gross - p["perdas"] if p["tipo_perda"] == 2 else gross * (1 - p["perdas"] / 100)
    return np.maximum(net, 0.0)


def productivity(p, x, m):
    return p["rho_esp"] * net_head(p, x, m)


def _step(series, date, default):
    """Value in force at `date` of a dated modif.dat series (last entry on or before it), else default."""
    if series is None or len(series) == 0:
        return default
    s = series[series.index <= date]
    return float(s.iloc[-1]) if len(s) else default


def plant_view(p, date, fr=1.0):
    """The plant as it stands in the deck month `date` (Timestamp): dated modif.dat entries (CFUGA, CMONT, VAZMINT,
    TURBMAXT) at their value in force that month instead of the calendar-month mean, and `fr` = fraction of the plant
    in service (0 = not built yet: the plant is dropped from the chain, the stored energy and the generation limit;
    between 0 and 1 = only part of its units, scales the availability)."""
    v = dict(p)
    d = p["dyn"]
    if "CFUGA" in d:
        v["cfuga"] = np.full(12, _step(d["CFUGA"], date, float(p["base"]["cfuga"][0])))
    if "CMONT" in d:
        v["cmont"] = np.full(12, _step(d["CMONT"], date, float(d["CMONT"].iloc[0])))
    if "VAZMINT" in d:
        v["qmin"] = np.full(12, _step(d["VAZMINT"], date, float(p["base"]["qmin"][0])))
    cap = _step(d.get("TURBMAXT"), date, None)
    v["qcap"] = None if cap is None or cap >= 99998 else cap
    v["turbmin"] = _step(d.get("TURBMINT"), date, 0.0)
    v["fr"] = float(fr)
    if fr <= 0:
        v["absent"] = True
        v["reservoir"] = False
        v["avail"] = 0.0
        v["vutil"] = 0.0
    else:
        v["absent"] = False
        v["avail"] = p["avail"] * min(float(fr), 1.0)
    return v


def max_power(p, x, m):
    """Available MW of plant p at fractions x: per machine set, the turbine limit q_nominal (h / h_nominal)^k below
    the generator limit P_nominal."""
    hn = net_head(p, x, m)
    k = TURBINE_K.get(p["turbine"], TURBINE_K_OTHER)
    out = np.zeros(np.shape(hn))
    for n, pw, h_nom, q_nom in p["sets"]:
        if h_nom > 0 and q_nom > 0 and p["rho_esp"] > 0:
            out += n * np.minimum(pw, p["rho_esp"] * hn * q_nom * (hn / h_nom) ** k)
        else:
            out += n * pw
    if p.get("qcap") is not None and p["rho_esp"] > 0:      # modif TURBMAXT: dated maximum turbined flow
        out = np.minimum(out, p["rho_esp"] * hn * p["qcap"])
    return out * p["avail"]


def chain(P, i):
    """i and every plant below it (confhd downstream links)."""
    out, j, seen = [], i, set()
    while j in P and j not in seen:
        seen.add(j)
        out.append(j)
        j = P[j]["down"]
    return out


def upstream_reservoirs(P):
    """For every plant: the nearest reservoirs above it on each branch (run-of-river plants are passed through)."""
    ups = {i: [k for k in P if P[k]["down"] == i] for i in P}

    def near(i):
        out = []
        for k in ups[i]:
            out += [k] if P[k]["reservoir"] else near(k)
        return out
    return {i: near(i) for i in P}


def natural_flows():
    """Monthly natural flow per gauging post (vazoes.dat, m3/s), complete years only."""
    if "flows" not in _CACHE:
        import inewave.newave as nw
        v = nw.Vazoes.read(os.path.join(DECK, "vazoes.dat")).vazoes
        v.index = pd.date_range("1931-01-01", periods=len(v), freq="MS")
        _CACHE["flows"] = v[v.sum(axis=1) > 0].astype(float)
    return _CACHE["flows"]


def incremental_flows(P):
    """Natural inflow between each plant and the nearest reservoirs above it (m3/s, history; DataFrame by plant)."""
    if "inc" in _CACHE:
        return _CACHE["inc"]
    v, near = natural_flows(), upstream_reservoirs(P)
    out = {}
    for i, p in P.items():
        if p["posto"] not in v.columns:
            continue
        q = v[p["posto"]].copy()
        for k in near[i]:
            if P[k]["posto"] in v.columns:
                q = q - v[P[k]["posto"]]
        out[i] = q
    _CACHE["inc"] = pd.DataFrame(out)
    return _CACHE["inc"]


def parabola(e3, f3):
    """Coefficients (c0, c1, c2) of the parabola through three points (e, f)."""
    return np.linalg.solve(np.vander(np.asarray(e3, float), 3, increasing=True), np.asarray(f3, float))


def line(e3, f3):
    """Least-squares line through the three points, as (c0, c1, 0)."""
    c1, c0 = np.polyfit(np.asarray(e3, float), np.asarray(f3, float), 1)
    return np.array([c0, c1, 0.0])


def ree_functions(ree_codes, slots=None):
    """Storage-dependent functions per REE and month, from the deck.

    slots = None: the 12 calendar months at the deck's static plant state (dated modif entries averaged by calendar
    month; every existing plant in service). slots = list of dicts {'date': deck month (Timestamp), 'm': calendar
    month, 'fr': {plant code: fraction in service}}: one state per model month (see deck_dates.slots), with the dated
    modif.dat entries at their value in force that month and plants not built yet left out.

    Returns dict:
      'grid'   {name: array [S, R, len(X)]} for EA_frac (stored energy / maximum at each X), FC, GHMAX (MW), EVMIN
               (MW), EVAP (MW)  (S = 12 calendar months or the number of slots)
      'coef'   {name: array [S, R, 3]} c0 + c1 e + c2 e^2 in e = stored energy / maximum: NEWAVE's three-point
               parabola (minimum, 65% of the useful volume, maximum) for FC, GHMAX, EVMIN, EVAP
      'earmax' array [R] maximum stored energy (MWmonth, mean of the slots)
      'e65'    array [R] stored-energy fraction at 65% of the useful volume
      'limits' {'vmax': [S, R], 'vmin': [S, R]}: stored energy allowed by the dated modif VMAXT (flood-control
               volume) and required by VMINT as a fraction of the REE's maximum stored energy (the plants' own
               volumes at their own productivities, summed); slots only
      'table'  DataFrame per REE (annual means) for the workbook / report
    """
    P0 = plant_data()
    inc = incremental_flows(P0)
    R, G = len(ree_codes), len(X)
    if slots is None:
        slots = [dict(date=None, m=mi + 1, fr={}) for mi in range(12)]
    S = len(slots)
    grid = {k: np.zeros((S, R, G)) for k in ("EA", "FC", "GHMAX", "EVMIN", "EVAP")}
    lim = {k: np.zeros((S, R)) for k in ("vmax", "vmin")}
    secs = MWMONTH * 1e6
    for mi, sl in enumerate(slots):
        m = sl["m"]
        if sl["date"] is None:
            P = P0
        else:
            P = {i: plant_view(p, sl["date"], sl["fr"].get(i, 1.0)) for i, p in P0.items()}
        rho = {i: (np.zeros(G) if p.get("absent") else productivity(p, X, m)) for i, p in P.items()}
        acc = {i: sum(rho[j] for j in chain(P, i)) for i in P}
        qinc = {i: max(float(inc.loc[inc.index.month == m, i].mean()), 0.0) if i in inc.columns else 0.0 for i in P}
        for ri, r in enumerate(ree_codes):
            num = np.zeros(G)
            full = lo_ea = hi_ea = 0.0
            for i, p in P.items():
                if p["ree"] != r or p.get("absent"):
                    continue
                grid["GHMAX"][mi, ri] += max_power(p, X, m)
                # evaporation: coefficient (mm/month) x area (km2) -> m3/s, x accumulated productivity
                if p["evap"][m - 1] != 0:
                    level = _poly(p["vc"], p["vmin"] + X * p["vutil"])
                    area = np.maximum(_poly(p["ca"], level), 0.0)
                    grid["EVAP"][mi, ri] += p["evap"][m - 1] / 1000 * area * 1e6 / secs * acc[i]
                if not p["reservoir"]:
                    continue
                # stored energy: integral of the accumulated productivity over the useful volume (trapezoid)
                seg = (acc[i][1:] + acc[i][:-1]) / 2 * np.diff(X)
                ea_i = p["vutil"] / MWMONTH * np.concatenate([[0.0], np.cumsum(seg)])
                grid["EA"][mi, ri] += ea_i
                full += ea_i[-1]
                if sl["date"] is not None:
                    d = p["dyn"]
                    hi_ea += float(np.interp(_step(d.get("VMAXT"), sl["date"], 100.0) / 100, X, ea_i))
                    lo_ea += float(np.interp(_step(d.get("VMINT"), sl["date"], 0.0) / 100, X, ea_i))
                num += qinc[i] * acc[i]
                # minimum outflow: own productivity + run-of-river plants down to the next reservoir
                fio = 0.0
                for j in chain(P, i)[1:]:
                    if P[j]["reservoir"]:
                        break
                    fio = fio + rho[j]
                qm = float(p["qmin"][m - 1])
                if sl["date"] is not None:
                    # dated minimum turbined flow (TURBMINT) and minimum generation (ghmin.dat, at the 65%
                    # productivity) of a reservoir plant are minimum outflows too
                    qm = max(qm, p.get("turbmin", 0.0))
                    gmin_mw = float(p["dyn"]["GHMIN"].get(sl["date"], 0.0)) if "GHMIN" in p["dyn"] else 0.0
                    if gmin_mw > 0 and rho[i][I65] > 0:
                        qm = max(qm, gmin_mw / float(rho[i][I65]))
                grid["EVMIN"][mi, ri] += qm * (rho[i] + fio)
            grid["FC"][mi, ri] = num / num[I65] if num[I65] > 0 else 1.0
            lim["vmax"][mi, ri] = hi_ea / full if full > 0 else 1.0
            lim["vmin"][mi, ri] = lo_ea / full if full > 0 else 0.0
    earmax = grid["EA"][:, :, -1]
    efrac = np.divide(grid["EA"], earmax[:, :, None], out=np.tile(X, (S, R, 1)).astype(float),
                      where=earmax[:, :, None] > 0)
    grid["EA_frac"] = efrac
    coef = {}
    for name in ("FC", "GHMAX", "EVMIN", "EVAP"):
        coef[name] = np.zeros((S, R, 3))
        for mi in range(S):
            for ri in range(R):
                f = grid[name][mi, ri]
                if earmax[mi, ri] <= 0 or np.ptp(f) < 1e-9 * max(1.0, abs(f).max()):
                    coef[name][mi, ri] = [f[I65], 0.0, 0.0]
                else:
                    e3 = [0.0, efrac[mi, ri, I65], 1.0]
                    coef[name][mi, ri] = parabola(e3, [f[0], f[I65], f[-1]])
    rows = []
    for ri, r in enumerate(ree_codes):
        g = {k: v[:, ri].mean(axis=0) for k, v in grid.items()}
        row = {"ree": r, "EARmax deck (MWmonth)": round(float(earmax[:, ri].mean()), 0),
               "EA fraction at 65% of useful volume": round(float(g["EA_frac"][I65]), 4)}
        for name, nd in (("FC", 4), ("GHMAX", 0), ("EVMIN", 0), ("EVAP", 0)):
            for lab, k in (("min", 0), ("65%", I65), ("max", G - 1)):
                row[f"{name} {lab}"] = round(float(g[name][k]), nd)
        rows.append(row)
    return dict(grid=grid, coef=coef, earmax=earmax.mean(axis=0), e65=efrac[:, :, I65].mean(axis=0), limits=lim,
                table=pd.DataFrame(rows).set_index("ree"))


def evaluate(c, e):
    """Parabola value and derivative: c [..., 3], e [...] -> (f, df/de)."""
    c, e = np.asarray(c, float), np.asarray(e, float)
    return c[..., 0] + c[..., 1] * e + c[..., 2] * e * e, c[..., 1] + 2 * c[..., 2] * e


def energy_history(ree_codes):
    """Historical monthly energies per REE from the deck's natural flows at 65% productivities (MWmed):
    EC (controllable: inflow between reservoirs x accumulated productivity), EFIO gross (inflow between the reservoirs
    above and each run-of-river plant x its productivity) and EFIO loss (the part above the plant's turbine flow less
    the minimum outflow of the reservoirs above it). Returns (ec, efio, loss) DataFrames date x REE."""
    if "hist" in _CACHE:
        return _CACHE["hist"]
    P = plant_data()
    inc, near = incremental_flows(P), upstream_reservoirs(P)
    idx = inc.index
    ec = pd.DataFrame(0.0, index=idx, columns=list(ree_codes))
    efio, loss = ec.copy(), ec.copy()
    x65 = np.array([0.65])
    for m in range(1, 13):
        sel = idx.month == m
        rho = {i: float(productivity(p, x65, m)[0]) for i, p in P.items()}
        for i, p in P.items():
            if i not in inc.columns or p["ree"] not in ec.columns:
                continue
            q = inc.loc[sel, i]
            if p["reservoir"]:
                ec.loc[sel, p["ree"]] += q * sum(rho[j] for j in chain(P, i))
            elif rho[i] > 0:
                room = max(p["qmax"] - sum(P[k]["qmin"][m - 1] for k in near[i]), 0.0)
                efio.loc[sel, p["ree"]] += q * rho[i]
                loss.loc[sel, p["ree"]] += (q - room).clip(lower=0) * rho[i]
    _CACHE["hist"] = (ec, efio, loss)
    return _CACHE["hist"]


def controllable_share(ree_codes):
    """NEWAVE's controllable share of the inflow energy per REE and calendar month: least-squares slope through the
    origin of EC on ENA = EC + EFIO over the history. DataFrame 1-12 x REE."""
    ec, efio, _ = energy_history(ree_codes)
    ena = ec + efio
    out = pd.DataFrame(index=range(1, 13), columns=list(ree_codes), dtype=float)
    for m in range(1, 13):
        s = ena.index.month == m
        den = (ena[s] ** 2).sum()
        out.loc[m] = ((ec[s] * ena[s]).sum() / den.where(den > 0)).fillna(1.0).clip(0, 1).values
    return out


def convex_loss_lines(gross, loss, n_lines=3):
    """Convex piecewise-linear fit loss ~ max(0, a_k x gross + b_k): least squares on a grid of breakpoints taken
    from the quantiles of the gross energy (slopes non-decreasing, 0 <= slope <= 1). Returns [(a, b), ...]."""
    g, y = np.asarray(gross, float), np.asarray(loss, float)
    if len(g) == 0 or y.max() <= 1e-6:
        return [(0.0, 0.0)] * n_lines
    qs = np.unique(np.quantile(g, np.linspace(0.0, 0.98, 25)))
    best, best_sse = None, np.inf
    from itertools import combinations
    for bp in combinations(qs, n_lines):
        # loss = sum_k d_k max(0, g - bp_k), d_k >= 0 (slope increments): convex, zero below the first breakpoint
        A = np.maximum(g[:, None] - np.asarray(bp)[None, :], 0.0)
        d = np.linalg.lstsq(A, y, rcond=None)[0]
        if (d < 0).any():
            continue
        if d.sum() > 1.0:
            d = d / d.sum()
        sse = float(((A @ d - y) ** 2).sum())
        if sse < best_sse:
            best, best_sse = (bp, d), sse
    if best is None:                       # no convex fit with three breakpoints: one line from the first loss
        b0 = float(g[y > 1e-6].min())
        A = np.maximum(g - b0, 0.0)
        best = ((b0,) * n_lines, np.array([min(1.0, float(A @ y / (A @ A)))] + [0.0] * (n_lines - 1)))
    bp, d = best
    out, a, b = [], 0.0, 0.0
    for k in range(n_lines):
        a += d[k]
        b -= d[k] * bp[k]
        out.append((float(a), float(b)))
    return out


def fio_loss_lines(ree_codes):
    """Per REE: convex piecewise-linear loss of run-of-river energy to turbine limits as a function of the gross
    run-of-river energy (the counterpart of NEWAVE's 'retas de perdas por engolimento maximo'), fitted to the
    history, all calendar months together. Returns ({ree: [(slope, constant) x 3]}, summary DataFrame)."""
    if "lines" in _CACHE:
        return _CACHE["lines"]
    ec, efio, loss = energy_history(ree_codes)
    lines, rows = {}, []
    for r in ree_codes:
        lines[r] = convex_loss_lines(efio[r].values, loss[r].values)
        fit = np.max([a * efio[r].values + b for a, b in lines[r]] + [np.zeros(len(efio))], axis=0)
        rows.append({"ree": r, "mean EC (MWmed)": round(float(ec[r].mean()), 0),
                     "mean gross EFIO (MWmed)": round(float(efio[r].mean()), 0),
                     "mean EFIO loss (MWmed)": round(float(loss[r].mean()), 0),
                     "loss % of gross EFIO": round(100 * float(loss[r].sum() / efio[r].sum()), 1) if efio[r].sum() else 0.0,
                     "fit mean abs error (MWmed)": round(float(np.abs(fit - loss[r].values).mean()), 1),
                     **{f"line {k + 1} slope": round(a, 4) for k, (a, b) in enumerate(lines[r])},
                     **{f"line {k + 1} constant": round(b, 1) for k, (a, b) in enumerate(lines[r])}})
    _CACHE["lines"] = (lines, pd.DataFrame(rows).set_index("ree"))
    return _CACHE["lines"]
