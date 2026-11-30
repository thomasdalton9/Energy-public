"""Hybrid NEWAVE: individualised hydro plants in the first stages (optional, default OFF).

WHAT THE DECK ASKS FOR (read from the PMO March 2026 deck files, not assumed)
  ree.dat   every REE carries 'mes_fim_individualizado / ano_fim_individualizado' = 3 / 2027, the first month of the
            equivalent-reservoir (REE) representation: with the study starting in March 2026 the first 12 months
            (Mar 2026 - Feb 2027) are run plant by plant, all 12 REEs, and REMOCAO DE FICT. = 0 (the fictitious plants
            that the REE representation uses to pass energy between REEs are REMOVED: the real cascade is used).
  dger.dat  FUNCAO DE PROD. UHE = 0 (FPHA, the piecewise-linear hydro production function of volume, turbined flow
            and spill), REPRESENT.SUBMOT. = 2 (machine sets per plant), TIPO SIMUL. FINAL 'individualizada' (the final
            simulation is also run plant by plant; not built here), RESTRICAO TURBINA = 1 (maximum and minimum turbined
            flow), PERDAS / EVAPORACAO from hidr.dat, OUTROS USOS DA AGUA = 1 (dsvagua.dat withdrawals).
  tratamento-fpha.csv  'METODO-REDUCAO-CORTES-ANGULO-PADRAO 1.0': the FPHA planes are reduced by angle (planes whose
            normals differ by less than 1 degree are merged).
  hidr.dat / modif.dat / polinjus.csv / confhd.dat  per plant: volume-level and area polynomials, tailrace curve
            (polinjus.csv, curve 001), machine sets, losses, evaporation, dated VMAXT / VMINT (flood-control and minimum
            operating volumes), VAZMINT (minimum outflow), TURBMINT / TURBMAXT (turbine limits), CFUGA / CMONT.

WHAT THIS MODULE BUILDS (data for sddp.Stage; see the design note in the workbook notes)
  - plant structure for the REEs in `hyb_rees`: reservoirs (monthly-regulation plants with a useful volume, state =
    stored useful volume in hm3) and run-of-river plants; the REAL downstream links (fictitious plants removed, the
    link of a plant that ends at a fictitious chain is followed to the first real plant);
  - inflows: each plant's incremental natural flow between it and the nearest reservoirs above it (vazoes.dat, calendar
    month mean of the history before AS_OF) x ENA_r(t) / mean ENA_r of the same month (the model's own REE inflow state):
    ALL plants of an REE share the REE's relative inflow anomaly (DERIVED; NEWAVE hybrid uses plant-level PAR(p) series).
    The anomaly is a RATIO, so ONS's ENA scope (whole natural flow x productivity of the REE's plants; for the Parana
    REEs also the energy at Itaipu) does not scale the water: the plants' water is the deck's natural flow;
  - FPHA planes per reservoir and calendar month (concave envelope, see fpha_planes), linear productivity for
    run-of-river plants (ree_energy.productivity);
  - dated limits: VMAXT / VMINT (end-of-month volume), VAZMINT (outflow), TURBMINT / TURBMAXT (turbined flow), ghmin.dat;
  - conversion of the plant volumes to REE stored energy at the switch stage (kappa, MWmonth per hm3);
  - initial volumes from ONS reservoir-level stored energy (ear_reservatorio_di, cod_resplanejamento = deck plant code).
"""
import os

import numpy as np
import pandas as pd

import ree_energy as re_

HERE = os.path.dirname(os.path.abspath(__file__))
DECK = re_.DECK
MW = re_.MWMONTH                        # hm3 per (m3/s x month): NEWAVE's 2.63e6 s month
DECK_START = pd.Timestamp("2026-03-01")


# ------------------------------------------------------------------ deck settings
def deck_settings():
    """What ree.dat / dger.dat / tratamento-fpha.csv ask for."""
    import inewave.newave as nw
    r = nw.Ree.read(os.path.join(DECK, "ree.dat")).rees
    d = nw.Dger.read(os.path.join(DECK, "dger.dat"))
    start = int(d.ano_inicio_estudo) * 12 + int(d.mes_inicio_estudo)
    ends = (r.ano_fim_individualizado * 12 + r.mes_fim_individualizado).astype(int)
    n = sorted(set(int(e) - start for e in ends))
    with open(os.path.join(DECK, "ree.dat"), encoding="latin-1") as fh:
        txt = fh.read()
    fict_removed = False
    for ln in txt.splitlines():
        if ln.upper().startswith("REMOCAO DE FICT"):
            fict_removed = ln.split()[3] == "0"
    with open(os.path.join(DECK, "tratamento-fpha.csv"), encoding="latin-1") as fh:
        angle = float(fh.read().split(";")[-1])
    return dict(n_ind=n, fpha_function=int(d.funcao_producao_uhe[0]) if hasattr(d.funcao_producao_uhe, "__len__")
                else int(d.funcao_producao_uhe), fict_removed=fict_removed, angle_deg=angle,
                end_date={int(c): (int(a), int(m)) for c, a, m in zip(r.codigo, r.ano_fim_individualizado,
                                                                      r.mes_fim_individualizado)})


# ------------------------------------------------------------------ topology
def is_fict(p):
    return p["name"].upper().startswith("FICT")


def real_topology(P):
    """(real plant codes, real downstream map, fictitious -> real twin). A real plant whose confhd downstream link is 0
    because its water continues through a fictitious chain (same gauging post) is linked to the first real plant
    after that chain (Lajeado -> Estreito, Tres Marias / Queimado -> Sobradinho, Irape -> Itapebi, Maua -> Capivara)."""
    fict = {i for i, p in P.items() if is_fict(p)}
    real = {i for i in P if i not in fict}
    twin = {}
    for f in fict:
        c = [i for i in real if P[i]["posto"] == P[f]["posto"]]
        if len(c) == 1:
            twin[f] = c[0]
    inv = {j: f for f, j in twin.items()}

    def down(i):
        d = P[i]["down"]
        if d == 0 and i in inv:
            d = P[inv[i]]["down"]
        seen = set()
        while d in fict and d not in seen:
            seen.add(d)
            d = P[d]["down"]
        return d if d in real else 0
    return real, {i: down(i) for i in real}, twin


def nearest_upstream(real, down, is_res):
    """For every real plant: (nearest upstream reservoirs, run-of-river plants passed through on the way)."""
    ups = {i: [k for k in real if down[k] == i] for i in real}
    out = {}

    def near(i):
        res, ror = [], []
        for k in ups[i]:
            if is_res(k):
                res.append(k)
            else:
                a, b = near(k)
                res += a
                ror += [k] + b
        return res, ror
    for i in real:
        out[i] = near(i)
    return out


# ------------------------------------------------------------------ tailrace curve and FPHA
def tailrace_curves():
    """polinjus.csv curve 001: {plant: [(lo, hi, a0..a4), ...]} (tailrace level m as a polynomial of the TOTAL outflow
    m3/s per segment; curves 002-005 depend on the level of the reservoir downstream and are not used)."""
    out = {}
    with open(os.path.join(DECK, "polinjus.csv"), encoding="latin-1") as fh:
        lines = fh.read().splitlines()
    for ln in lines:
        f = [x.strip() for x in ln.split(";")]
        if not f[0].endswith("SEGMENTO") or f[2] != "001":
            continue
        out.setdefault(int(f[1]), []).append([float(x) for x in f[4:11]])
    for v in out.values():
        v.sort()
    return out


def tail_level(curve, O):
    """Tailrace level (m) at outflow O (array): the segment holding O (the last one extended beyond its end)."""
    O = np.asarray(O, float)
    out = np.zeros(O.shape)
    done = np.zeros(O.shape, bool)
    for lo, hi, *a in curve:
        sel = (O >= lo) & (O < hi) & ~done
        out[sel] = sum(a[k] * O[sel] ** k for k in range(5))
        done |= sel
    if (~done).any():
        lo, hi, *a = curve[-1]
        out[~done] = sum(a[k] * O[~done] ** k for k in range(5))
    return out


def head_fn(p, m, curve=None, use_curve=True):
    """Net-head function of (volume above the dead volume hm3, outflow m3/s), calendar month m. Returns f(V, O) -> m."""
    cfuga = float(p["cfuga"][m - 1])

    def f(V, O):
        V, O = np.asarray(V, float), np.asarray(O, float)
        level = np.full(np.broadcast(V, O).shape, float(p["cmont"][m - 1])) if p["cmont"] is not None else \
            re_._poly(p["vc"], p["vmin"] + V) + 0 * O
        tail = tail_level(curve, np.broadcast_to(O, level.shape)) if (curve is not None and use_curve) else cfuga
        gross = level - tail
        net = gross - p["perdas"] if p["tipo_perda"] == 2 else gross * (1 - p["perdas"] / 100)
        return np.maximum(net, 0.0)
    return f


def fpha_planes(p, m, curve=None, use_curve=True, k_max=4, angle_deg=1.0, ngrid=(7, 7, 4)):
    """Piecewise-linear concave envelope of the plant's generation (MW):  g = rho x q x net head(V, q + sp)
    as  g <= g0 + gV V + gq q + gs sp  for the average volume V (hm3 above the dead volume), turbined flow q and spill sp
    (m3/s). Method (the counterpart of NEWAVE's FPHA, built from the same hidr.dat data): sample the function on a grid
    (volume 0-100% of the useful volume, q 0-qmax, spill 0-1.5 qmax), take the tangent plane at every grid point, raise
    each plane by the largest amount it falls below the function on the grid (so every plane is an upper bound on the
    grid; the function is not concave in (V, q) jointly), drop planes that are never the lowest, then remove planes one at
    a time (the removal that least raises the mean over-estimate) down to k_max, merging first planes whose normals
    differ by less than angle_deg (the deck's tratamento-fpha.csv). Returns (planes (K, 4), stats dict)."""
    rho = p["rho_esp"]
    qmax = p["qmax"] * p["avail"]
    vu = p["vutil"]
    hf = head_fn(p, m, curve, use_curve)

    def fun(V, q, sp):
        return rho * q * hf(V, q + sp)
    xs = np.linspace(0, 1, ngrid[0]) * vu
    qs = np.linspace(0, 1, ngrid[1]) * qmax
    ss = np.array([0.0, 0.5, 1.5, 3.0][:ngrid[2]]) * qmax
    Vg, Qg, Sg = [a.ravel() for a in np.meshgrid(xs, qs, ss, indexing="ij")]
    f = fun(Vg, Qg, Sg)
    # tangent planes by central differences (scaled steps)
    hv, hq = max(vu * 0.02, 1e-6), max(qmax * 0.02, 1e-6)
    gv = (fun(Vg + hv, Qg, Sg) - fun(np.maximum(Vg - hv, 0), Qg, Sg)) / (Vg + hv - np.maximum(Vg - hv, 0)) \
        if vu > 0 else np.zeros_like(f)
    gq = (fun(Vg, Qg + hq, Sg) - fun(Vg, np.maximum(Qg - hq, 0), Sg)) / (Qg + hq - np.maximum(Qg - hq, 0))
    gs = (fun(Vg, Qg, Sg + hq) - fun(Vg, Qg, np.maximum(Sg - hq, 0))) / (Sg + hq - np.maximum(Sg - hq, 0))
    g0 = f - gv * Vg - gq * Qg - gs * Sg
    M = g0[:, None] + gv[:, None] * Vg[None, :] + gq[:, None] * Qg[None, :] + gs[:, None] * Sg[None, :]
    shift = np.maximum((f[None, :] - M).max(axis=1), 0.0)
    g0 = g0 + shift
    M = M + shift[:, None]
    # unique planes, drop those never lowest
    key = np.round(np.c_[g0, gv, gq, gs], 6)
    _, ui = np.unique(key, axis=0, return_index=True)
    ui = np.sort(ui)
    g0, gv, gq, gs, M = g0[ui], gv[ui], gq[ui], gs[ui], M[ui]
    low = M.min(axis=0)
    keep = (M <= low[None, :] + 1e-9).any(axis=1)
    g0, gv, gq, gs, M = g0[keep], gv[keep], gq[keep], gs[keep], M[keep]
    # angle reduction: normals (gv x scale, gq x scale, gs x scale, -1)
    def normals():
        n = np.c_[gv * vu if vu > 0 else gv * 0, gq * qmax, gs * qmax, -np.ones(len(g0)) * 1.0]
        return n / np.linalg.norm(n, axis=1, keepdims=True)
    changed = True
    while changed and len(g0) > 1:
        changed = False
        n = normals()
        ang = np.degrees(np.arccos(np.clip(n @ n.T, -1, 1)))
        np.fill_diagonal(ang, 99)
        i, j = np.unravel_index(np.argmin(ang), ang.shape)
        if ang[i, j] < angle_deg:
            # keep the plane that is lower on average (tighter); drop the other
            drop = i if M[i].mean() > M[j].mean() else j
            sel = np.arange(len(g0)) != drop
            g0, gv, gq, gs, M = g0[sel], gv[sel], gq[sel], gs[sel], M[sel]
            changed = True
    pos = f > 0.05 * max(f.max(), 1e-9)
    while len(g0) > k_max:
        best, bi = None, None
        for i in range(len(g0)):
            sel = np.arange(len(g0)) != i
            e = (M[sel].min(axis=0) - f)[pos].mean()
            if best is None or e < best:
                best, bi = e, i
        sel = np.arange(len(g0)) != bi
        g0, gv, gq, gs, M = g0[sel], gv[sel], gq[sel], gs[sel], M[sel]
    planes = np.c_[g0, gv, gq, gs]
    # the upper envelope of a non-concave function over-estimates it (the head x flow cross term): CORRECTION FACTOR c
    # (< 1) = mean of the exact function / mean of the envelope over the operating region (spill 0, flow 20-100% of the
    # maximum, volume 10-100%), both capped at the plant's available power; planes x c. Calibrated to the physical
    # function only (never to prices); the residual error is reported.
    pcap = float(re_.max_power(p, np.array([0.65]), m)[0])
    vs = np.linspace(0.1, 1, 19) * vu
    qq = np.linspace(0.2, 1, 17) * qmax
    V, Q = np.meshgrid(vs, qq, indexing="ij")
    fe = np.minimum(fun(V, Q, 0.0), pcap)
    ev = np.minimum((planes[:, 0, None, None] + planes[:, 1, None, None] * V + planes[:, 2, None, None] * Q).min(axis=0),
                    pcap)
    c = float(fe.sum() / ev.sum()) if ev.sum() > 0 else 1.0
    planes = planes * c
    ev = ev * c
    e = (np.minimum(ev, pcap) - fe)
    st = dict(n_planes=len(g0), correction=c, mean_err_pct=float(100 * e.mean() / max(fe.mean(), 1e-9)),
              max_over_pct=float(100 * e.max() / max(fe.mean(), 1e-9)),
              max_under_pct=float(100 * e.min() / max(fe.mean(), 1e-9)),
              mean_abs_err_pct=float(100 * np.abs(e).mean() / max(fe.mean(), 1e-9)))
    return planes, st


# ------------------------------------------------------------------ deck limits and flows
def dated_limits(P):
    """modif.dat dated entries {(plant, kind): [(Timestamp, value, unit)]} for VMAXT VMINT VAZMINT TURBMAXT TURBMINT."""
    import inewave.newave as nw
    m = nw.Modif.read(os.path.join(DECK, "modif.dat"))
    cur, out = None, {}
    for reg in m.data:
        kind, d = type(reg).__name__, reg.data
        if kind == "USINA":
            cur = int(d[0])
            continue
        if cur is None or kind not in ("VMAXT", "VMINT", "VAZMINT", "TURBMAXT", "TURBMINT") or not d:
            continue
        unit = str(d[3]).strip("'") if len(d) > 3 else ""
        out.setdefault((cur, kind), []).append((pd.Timestamp(int(d[1]), int(d[0]), 1), float(d[2]), unit))
    for v in out.values():
        v.sort(key=lambda x: x[0])
    return out


def deck_month(m):
    """A stage month before the deck starts takes the same calendar month of the deck's first year (as ni.by_month)."""
    m = pd.Timestamp(m)
    while m < DECK_START:
        m = m + pd.DateOffset(years=1)
    while m >= DECK_START + pd.DateOffset(years=1) and False:
        m = m - pd.DateOffset(years=1)
    return m


def limit_at(rows, month):
    """Value in force in `month` (last entry dated on or before it), or None."""
    if not rows:
        return None
    last = None
    for d, v, u in rows:
        if d <= month:
            last = (v, u)
    return last


def ghmin_table():
    """ghmin.dat minimum generation {(plant, Timestamp month): MWmed}."""
    out = {}
    with open(os.path.join(DECK, "ghmin.dat"), encoding="latin-1") as fh:
        lines = fh.read().splitlines()[2:]
    for ln in lines:
        t = ln.split()
        if len(t) >= 5 and t[0].isdigit() and t[1].isdigit():
            try:
                out[(int(t[0]), pd.Timestamp(int(t[2]), int(t[1]), 1))] = float(t[4])
            except ValueError:
                pass
    return out


def withdrawals(P):
    """dsvagua.dat per plant and calendar month (12) in m3/s, POSITIVE = water taken out (years after the deck repeat
    its last year; the deck's first months before the study start take the next year's value, as ni.water_losses)."""
    rows = {}
    with open(os.path.join(DECK, "dsvagua.dat"), encoding="latin-1") as fh:
        lines = fh.read().splitlines()[2:]
    for ln in lines:
        t = ln.split()
        if len(t) < 14 or not t[0].isdigit():
            continue
        try:
            vals = [float(x) for x in t[2:14]]
        except ValueError:
            continue
        y, pl = int(t[0]), int(t[1])
        cur = rows.setdefault(pl, {}).setdefault(y, [0.0] * 12)
        rows[pl][y] = [a + b for a, b in zip(cur, vals)]
    out = {}
    for pl, ys in rows.items():
        yr = sorted(ys)
        # calendar-month value for the first study year (2026): months Jan-Feb 2026 are zero in the deck -> next year's
        v = np.array(ys.get(2027, ys[yr[-1]]), float)
        out[pl] = -v
    return out


# ------------------------------------------------------------------ natural energy inflow (ONS ENA definition)
def natural_ena(P, hist_end=None):
    """Monthly natural energy inflow per REE, MWmed: sum over the real plants j of the REE of productivity(j, 65% of the
    useful volume, calendar month) x natural flow at the plant's gauging post (vazoes.dat, whole natural flow, not the
    incremental part). This is the definition behind ONS's 'ENA bruta' by REE (checked against the ONS series in
    ena_check()): the plants of a REE take the energy of ALL the water that reaches them, upstream REEs included.
    Returns a DataFrame date x REE code (1931 - last complete year of the deck's flows)."""
    real, _, _ = real_topology(P)
    nat = re_.natural_flows()
    if hist_end is not None:
        nat = nat[nat.index < hist_end]
    out = {}
    for i in real:
        p = P[i]
        if p["posto"] not in nat.columns or p["mw"] <= 0:
            continue
        rho = np.array([float(re_.productivity(p, np.array([0.65]), m)[0]) for m in range(1, 13)])
        e = nat[p["posto"]] * rho[nat.index.month - 1]
        out[p["ree"]] = out.get(p["ree"], 0) + e
    return pd.DataFrame(out).sort_index(axis=1)


def ena_check(nat_ena, ons_monthly, ons_names):
    """Fit of natural_ena against ONS's monthly ENA bruta by REE on the overlap: scale (least squares through 0) and R2."""
    rows = []
    for r in nat_ena.columns:
        o = ons_monthly[ons_names[r]].dropna()
        j = pd.concat([nat_ena[r], o], axis=1, join="inner").dropna()
        j = j[j.iloc[:, 0] != 0]
        if len(j) < 12:
            continue
        k = float((j.iloc[:, 0] * j.iloc[:, 1]).sum() / (j.iloc[:, 0] ** 2).sum())
        fit = k * j.iloc[:, 0]
        r2 = 1 - ((j.iloc[:, 1] - fit) ** 2).sum() / ((j.iloc[:, 1] - j.iloc[:, 1].mean()) ** 2).sum()
        rows.append(dict(ree=r, scale=round(k, 3), r2=round(float(r2), 3), months=len(j)))
    return pd.DataFrame(rows).set_index("ree")


# ------------------------------------------------------------------ build
def build(P, rees, hyb_rees, months, mu, sd, rm, smax, ear_now, as_of=None, cache=None, k_max=4, hist_end=None,
          ons_reservoir=True):
    """Assemble the hybrid data for the stages `months` (list of Timestamp; stage t = 0..N-1).

    P = ree_energy.plant_data(); rees = REE codes in model order; hyb_rees = codes individualised; mu, sd = per calendar
    month (1-12) arrays over `rees` (the model's ENA mean and standard deviation); rm = DataFrame month x REE code of the
    mean ENA of the REE's inflow model (the ratio ENA(t) / mean is the anomaly applied to the plants' mean flows); smax / ear_now = REE stored energy maximum / now (MWmonth, ONS).
    Returns the dict `hy` used by sddp.Stage and a dict of report tables."""
    set_h = set(hyb_rees)
    real, down, twin = real_topology(P)
    nat = re_.natural_flows()
    if hist_end is not None:
        nat = nat[nat.index < hist_end]
    ridx = {c: i for i, c in enumerate(rees)}
    plants_h = [i for i in sorted(real) if P[i]["ree"] in set_h]
    in_h = set(plants_h)

    def is_res(i):
        return P[i]["reservoir"]
    near = nearest_upstream(real, down, is_res)
    # closure: upstream plants of the individualised set and the real twins of fictitious plants of its REEs
    for i in plants_h:
        for u in real:
            if down[u] == i and u not in in_h:
                raise ValueError(f"hybrid REE set not closed: plant {P[u]['name']} (REE {P[u]['ree']}) feeds {P[i]['name']}")
    for f, j in twin.items():
        if P[f]["ree"] in set_h and j not in in_h:
            raise ValueError(f"hybrid REE set not closed: {P[j]['name']} feeds fictitious plant of REE {P[f]['ree']}")
    res = [i for i in plants_h if is_res(i)]
    ror = [i for i in plants_h if not is_res(i) and P[i]["mw"] > 0 and P[i]["qmax"] > 0]
    node_idx = {i: k for k, i in enumerate(res)}
    ror_idx = {i: k for k, i in enumerate(ror)}
    nr, nq = len(res), len(ror)
    # incremental natural flows by calendar month (mean m3/s), between the plant and the nearest reservoirs above it
    inc = {}
    clipped = []
    for i in res + ror:
        ps = P[i]["posto"]
        if ps not in nat.columns:
            inc[i] = np.zeros(12)
            continue
        q = nat[ps].copy()
        for k in near[i][0]:
            if P[k]["posto"] in nat.columns:
                q = q - nat[P[k]["posto"]]
        mm = q.groupby(q.index.month).mean().reindex(range(1, 13)).values
        if (mm < 0).any():
            clipped.append((P[i]["name"], float(mm.min())))
        inc[i] = np.maximum(mm, 0.0)
    wd = withdrawals(P)
    # losses at the node: own withdrawals + those of run-of-river plants passed through on the way down from the
    # nearest reservoirs + evaporation (reservoirs, 65% of the useful volume)
    mon = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]
    loss = {}
    evap_tab = {}
    for i in res + ror:
        l = np.array(wd.get(i, np.zeros(12)), float).copy()
        for k in near[i][1]:
            l = l + np.array(wd.get(k, np.zeros(12)), float)
        if is_res(i):
            p = P[i]
            level = re_._poly(p["vc"], p["vmin"] + 0.65 * p["vutil"])
            area = max(re_._poly(p["ca"], level), 0.0)
            ev = p["evap"] / 1000 * area * 1e6 / (MW * 1e6)         # m3/s
            l = l + ev
            evap_tab[i] = ev
        loss[i] = l
    # kappa: MWmonth per hm3 of useful volume, from the deck's accumulated productivities (ree_energy), chord form
    EAfull = _ea_full(P)
    kappa = np.zeros((nr, len(rees)))
    capped = []                      # fictitious twins that hold only the BOTTOM part of the real reservoir (modif VOLMAX)
    for j in res:
        kappa[node_idx[j], ridx[P[j]["ree"]]] += EAfull[j] / P[j]["vutil"]
    for f, j in twin.items():
        if j in node_idx and P[f]["ree"] in set_h and P[f]["reservoir"]:
            kap = EAfull[f] / P[f]["vutil"]
            if P[f]["vutil"] >= P[j]["vutil"] - 1e-6:
                kappa[node_idx[j], ridx[P[f]["ree"]]] += kap * P[f]["vutil"] / P[j]["vutil"]
            else:
                capped.append((node_idx[j], ridx[P[f]["ree"]], float(P[f]["vutil"]), float(kap)))
    vut = np.array([P[i]["vutil"] for i in res])
    ea_deck = kappa.T @ vut
    for k, r, vc, kap in capped:
        ea_deck[r] += kap * vc
    scale = np.divide(np.asarray(smax, float), ea_deck, out=np.zeros(len(rees)), where=ea_deck > 0)
    scale_used = np.where(np.isin(np.asarray(rees), list(set_h)) & (ea_deck > 0), scale, 1.0)
    kappa = kappa * scale_used[None, :]
    capped = [(k, r, vc, kap * scale_used[r]) for k, r, vc, kap in capped]
    hidr_canal = _hidr_canal()
    curves = tailrace_curves()
    inflow_coef = {}
    for i in res + ror:
        r = ridx[P[i]["ree"]]
        inflow_coef[i] = np.array([inc[i][m - 1] / rm.at[m, P[i]["ree"]] if rm.at[m, P[i]["ree"]] > 0 else 0.0
                                   for m in range(1, 13)])
    # static plant arrays
    acc65 = np.array([np.mean([sum(float(re_.productivity(P[j], np.array([0.65]), mm)[0]) for j in re_.chain(P, i))
                               for mm in range(1, 13)]) for i in res])
    hy = dict(
        acc65=acc65, spill_cost=0.0,
        reservoirs=[dict(code=i, name=P[i]["name"], ree=ridx[P[i]["ree"]], vutil=P[i]["vutil"], mw=P[i]["mw"]) for i in res],
        ror=[dict(code=i, name=P[i]["name"], ree=ridx[P[i]["ree"]], mw=P[i]["mw"]) for i in ror],
        nr=nr, nq=nq, n_ind=len(months), hree=np.array([c in set_h for c in rees]),
        vutil=vut, kappa=kappa, kappa_scale=scale_used, k_max=k_max,
        fcap_k=np.array([c[0] for c in capped], int), fcap_r=np.array([c[1] for c in capped], int),
        fcap_v=np.array([c[2] for c in capped], float), fcap_kap=np.array([c[3] for c in capped], float),
        up_res=[[node_idx[k] for k in near[i][0]] for i in res], up_ror=[[node_idx[k] for k in near[i][0]] for i in ror],
        res_ree=np.array([ridx[P[i]["ree"]] for i in res], int), ror_ree=np.array([ridx[P[i]["ree"]] for i in ror], int),
        stage=[],
    )
    lim = dated_limits(P)
    ghm = ghmin_table()
    planes_cache, stat_rows = {}, []
    for t, mth in enumerate(months):
        m = mth.month
        dm = deck_month(mth)
        st = dict(month=m)
        st["pcap"] = np.array([float(re_.max_power(P[i], np.array([0.65]), m)[0]) for i in res])
        st["qmax"] = np.array([P[i]["qmax"] * P[i]["avail"] for i in res])
        st["qmax_ror"] = np.array([P[i]["qmax"] * P[i]["avail"] for i in ror])
        st["rho_ror"] = np.array([float(re_.productivity(P[i], np.array([0.0]), m)[0]) * 1.0 for i in ror])
        vmax = np.array([P[i]["vutil"] for i in res], float)
        vmin = np.zeros(nr)
        qmin = np.zeros(nr)
        tmin = np.zeros(nr)
        for k, i in enumerate(res):
            p = P[i]
            v = limit_at(lim.get((i, "VMAXT")), dm)
            if v is not None:
                vmax[k] = min(vmax[k], (v[0] / 100 * p["vutil"]) if v[1] == "%" else max(v[0] - p["vmin"], 0.0))
            v = limit_at(lim.get((i, "VMINT")), dm)
            if v is not None:
                vmin[k] = (v[0] / 100 * p["vutil"]) if v[1] == "%" else max(v[0] - p["vmin"], 0.0)
            v = limit_at(lim.get((i, "VAZMINT")), dm)
            qmin[k] = v[0] if v is not None else float(p["qmin"][m - 1])
            v = limit_at(lim.get((i, "TURBMAXT")), dm)
            if v is not None and v[0] > 0:
                st["qmax"][k] = min(st["qmax"][k], v[0])
            v = limit_at(lim.get((i, "TURBMINT")), dm)
            if v is not None:
                tmin[k] = v[0]
        st["vmax"], st["vmin"] = np.maximum(vmax, vmin), vmin
        st["qmin"], st["tmin"] = qmin, np.minimum(tmin, st["qmax"])
        # ghmin: (plant) -> MWmed
        st["ghmin_res"] = np.array([ghm.get((i, dm), ghm.get((i, pd.Timestamp(dm.year, dm.month, 1)), 0.0)) for i in res])
        st["ghmin_ror"] = np.array([ghm.get((i, dm), 0.0) for i in ror])
        st["coef_res"] = np.array([inflow_coef[i][m - 1] for i in res])
        st["coef_ror"] = np.array([inflow_coef[i][m - 1] for i in ror])
        st["loss_res"] = np.array([loss[i][m - 1] for i in res])
        st["loss_ror"] = np.array([loss[i][m - 1] for i in ror])
        pl = []
        for k, i in enumerate(res):
            key = (i, m)
            if key not in planes_cache:
                p = P[i]
                if p["mw"] <= 0 or p["rho_esp"] <= 0 or p["qmax"] <= 0:
                    planes_cache[key] = (np.zeros((0, 4)), {})
                else:
                    use_curve = i in curves and np.allclose(p["cfuga"], hidr_canal.get(i, p["cfuga"][0]))
                    planes_cache[key] = fpha_planes(p, m, curves.get(i), use_curve, k_max=k_max)
                    stat_rows.append(dict(plant=p["name"], month=m, **planes_cache[key][1]))
            pl.append(planes_cache[key][0])
        st["planes"] = pl
        hy["stage"].append(st)
    return hy, dict(capped=[(res[k], rees[r], vc, kap) for k, r, vc, kap in capped], clipped=clipped, fpha=pd.DataFrame(stat_rows), kappa_scale=pd.Series(scale_used, index=rees),
                    ea_deck=pd.Series(ea_deck, index=rees), mu=mu, sd=sd)


def _hidr_canal():
    import inewave.newave as nw
    h = nw.Hidr.read(os.path.join(DECK, "hidr.dat")).cadastro
    return {int(i): float(h.at[i, "canal_fuga_medio"] or 0) for i in h.index}


def _ea_full(P):
    """Stored energy (MWmonth) of each reservoir plant (real or fictitious) at full volume, mean over the 12 months:
    useful volume / 2.63 x integral of the accumulated productivity over 0-100% (ree_energy.ree_functions' EA)."""
    if "ea_full" in re_._CACHE:
        return re_._CACHE["ea_full"]
    out = {}
    X = re_.X
    for i, p in P.items():
        if not p["reservoir"]:
            continue
        tot = 0.0
        for m in range(1, 13):
            acc = sum(re_.productivity(P[j], X, m) for j in re_.chain(P, i))
            tot += p["vutil"] / MW * float(np.sum((acc[1:] + acc[:-1]) / 2 * np.diff(X)))
        out[i] = tot / 12
    re_._CACHE["ea_full"] = out
    return out


def initial_volumes(hy, P, rees, state, cache=None, as_of=None):
    """Initial useful volumes (hm3) per reservoir: ONS reservoir-level stored energy fraction
    (ear_reservatorio_di 'ear_reservatorio_percentual', the last day before as_of), else the REE's own fraction."""
    import newave_inputs as ni
    ons = {}
    day = None
    y = (as_of.year if as_of is not None else pd.Timestamp.today().year)
    frames = []
    for yy in (y - 1, y):
        d = ni.ons_parquet("ear_reservatorio_di", f"EAR_DIARIO_RESERVATORIOS_{yy}", cache)
        if d is not None:
            frames.append(d)
    d = pd.concat(frames)
    d["day"] = pd.to_datetime(d.ear_data)
    if as_of is not None:
        d = d[d.day < as_of]
    d = d[d.day == d.day.max()]
    day = d.day.max()
    pct = pd.to_numeric(d.ear_reservatorio_percentual.astype(str), errors="coerce")
    ok = d.cod_resplanejamento.notna()
    ons = dict(zip(d.cod_resplanejamento[ok].astype(int), pct[ok]))
    v0, rows = np.zeros(hy["nr"]), []
    for k, r in enumerate(hy["reservoirs"]):
        ree_i = r["ree"]
        frac_ree = float(state["ear_now"].iloc[ree_i] / state["ear_max"].iloc[ree_i]) if state["ear_max"].iloc[ree_i] > 0 else 0.0
        x = ons.get(r["code"])
        src = "ONS reservoir"
        if x is None or not np.isfinite(x):
            x, src = 100 * frac_ree, "REE fraction"
        v0[k] = r["vutil"] * min(max(x / 100, 0.0), 1.0)
        rows.append(dict(plant=r["name"], code=r["code"], ree=rees[ree_i], pct=round(float(x), 1), source=src,
                         vutil_hm3=round(r["vutil"]), v0_hm3=round(float(v0[k]))))
    return v0, day, pd.DataFrame(rows)
