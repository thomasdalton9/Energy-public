"""Inputs for the NEWAVE-style model (BRAZIL_NEWAVE_MODEL.py).

Structure from the CC0 NEWAVE deck in deck_pmo_2026_03/ (PMO March 2026), read with the open-source `inewave`
parser; fast-moving inputs from ONS open data (S3 bucket ons-aws-prod-opendata):
  ear_ree_di             stored energy per REE (initial storage, maximum)            MWmonth
  ena_ree_di             natural energy inflow per REE, daily, 2016 on               MWmed
  cvu_usitermica_se      thermal variable cost per PMO revision (code = deck plant)  R$/MWh

Everything is aggregated to NEWAVE's 12 equivalent reservoirs (REE) in 4 submarkets plus the fictitious node 11
(Imperatriz), monthly. See the notes in BRAZIL_NEWAVE_MODEL.py for every simplification.
"""
import glob
import io
import os
from datetime import date

import numpy as np
import pandas as pd
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
DECK = os.path.join(HERE, "deck_pmo_2026_03")
S3 = "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/"
SUBMARKETS = {1: "SE/CO", 2: "S", 3: "NE", 4: "N"}
# One-off back-test switch: a pd.Timestamp = run as of that date (ONS data before it only, that month's PMO CVU,
# months before the deck take the same calendar month of its first year). None = normal run.
AS_OF = None
FICT = 11
# deck REE code -> ONS REE name
REE_ONS = {1: "SUDESTE", 6: "MADEIRA", 7: "TELES PIRES", 5: "ITAIPU", 10: "PARANA", 12: "PARANAPANEMA",
           2: "SUL", 11: "IGUACU", 3: "NORDESTE", 4: "NORTE", 8: "BELO MONTE", 9: "MANAUS-AMAPA"}


def _nw():
    import inewave.newave as nw   # noqa: WPS433 (imported here so the module loads without it)
    return nw


def _num(s):
    return pd.to_numeric(pd.Series(s).astype(str), errors="coerce").values


def ons_parquet(dataset, name, cache_dir=None):
    """One ONS parquet; cached in cache_dir if given."""
    if cache_dir:
        p = os.path.join(cache_dir, f"{name}.parquet")
        if os.path.exists(p):
            return pd.read_parquet(p)
    r = requests.get(f"{S3}{dataset}/{name}.parquet", timeout=300)
    if r.status_code in (403, 404):
        return None
    r.raise_for_status()
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)
        with open(os.path.join(cache_dir, f"{name}.parquet"), "wb") as f:
            f.write(r.content)
    return pd.read_parquet(io.BytesIO(r.content))


# ------------------------------------------------------------------ hydro
def ree_table():
    nw = _nw()
    r = nw.Ree.read(os.path.join(DECK, "ree.dat")).rees
    r = r.rename(columns={"codigo": "ree", "nome": "name", "submercado": "submarket"})[["ree", "name", "submarket"]]
    r["ons_name"] = r.ree.map(REE_ONS)
    return r.set_index("ree")


def hydro_plants():
    """confhd plants with productivity (MW per m3/s at nominal head), installed MW, availability."""
    nw = _nw()
    c = nw.Confhd.read(os.path.join(DECK, "confhd.dat")).usinas.set_index("codigo_usina")
    h = nw.Hidr.read(os.path.join(DECK, "hidr.dat")).cadastro
    rows = []
    for i in c.index:
        r = h.loc[i]
        n = int(r.numero_conjuntos_maquinas or 0)
        mw, heads = 0.0, []
        for k in range(1, 6):
            m = r[f"maquinas_conjunto_{k}"] or 0
            if k <= n and m > 0:
                mw += m * (r[f"potencia_nominal_conjunto_{k}"] or 0)
                heads.append(r[f"queda_nominal_conjunto_{k}"] or 0)
        head = float(np.mean(heads)) if heads else 0.0
        avail = (1 - (r.teif or 0) / 100) * (1 - (r.ip or 0) / 100)
        rows.append(dict(plant=i, name=c.at[i, "nome_usina"], ree=c.at[i, "ree"], posto=c.at[i, "posto"],
                         downstream=c.at[i, "codigo_usina_jusante"], status=c.at[i, "usina_existente"],
                         rho=float((r.produtibilidade_especifica or 0) * head), mw=float(mw), avail=float(avail)))
    return pd.DataFrame(rows).set_index("plant")


def rebuilt_ena(plants):
    """Monthly REE energy inflow 1931 on from the deck's natural flows (vazoes.dat): each plant's incremental
    natural flow x the productivity of that plant and the plants below it in the same REE (MWmed, uncalibrated)."""
    nw = _nw()
    v = nw.Vazoes.read(os.path.join(DECK, "vazoes.dat")).vazoes
    v.index = pd.date_range("1931-01-01", periods=len(v), freq="MS")
    v = v[v.sum(axis=1) > 0].astype(float)

    def acc(i):
        tot, j, seen, r0 = 0.0, i, set(), plants.at[i, "ree"]
        while j in plants.index and j not in seen:
            seen.add(j)
            if plants.at[j, "ree"] == r0:
                tot += plants.at[j, "rho"]
            j = plants.at[j, "downstream"]
        return tot

    up = {i: [k for k in plants.index if plants.at[k, "downstream"] == i] for i in plants.index}
    ena = pd.DataFrame(0.0, index=v.index, columns=sorted(plants.ree.unique()))
    for i in plants.index:
        p = plants.at[i, "posto"]
        if p not in v.columns:
            continue
        inc = v[p] - sum(v[plants.at[k, "posto"]] for k in up[i] if plants.at[k, "posto"] in v.columns)
        ena[plants.at[i, "ree"]] += inc * acc(i)
    return ena


def ons_ena_monthly(cache_dir=None, first_year=2016):
    frames = []
    for y in range(first_year, date.today().year + 1):
        d = ons_parquet("ena_ree_di", f"ENA_DIARIO_REE_{y}", cache_dir)
        if d is not None:
            frames.append(d)
    d = pd.concat(frames)
    d["day"] = pd.to_datetime(d.ena_data)
    d["x"] = _num(d.ena_bruta_ree_mwmed)
    daily = d.pivot_table(index="day", columns="nom_reservatorioee", values="x", aggfunc="mean")
    if AS_OF is not None:
        daily = daily[daily.index < AS_OF]
    m = daily.resample("MS").mean()
    n = daily.resample("MS").count().min(axis=1)
    full = m.index.map(lambda t: t.days_in_month)
    m = m[n.values >= full - 1]   # complete months only (one missing day allowed)
    return m, daily


def ena_history(ree, plants, cache_dir=None):
    """Calibrated monthly ENA history per REE (MWmed): rebuilt 1931-2015 x (least-squares scale vs ONS on the
    overlap), ONS's own monthly means from 2016. Returns (history, calibration table)."""
    raw = rebuilt_ena(plants)
    ons, _ = ons_ena_monthly(cache_dir)
    if AS_OF is not None:
        raw = raw[raw.index < AS_OF]
        ons = ons[ons.index < AS_OF]
    hist, cal = {}, []
    for r in ree.index:
        n = ree.at[r, "ons_name"]
        o = ons[n].dropna()
        j = pd.concat([raw[r], o], axis=1, join="inner").dropna()
        j = j[j.iloc[:, 0] != 0]
        k = float((j.iloc[:, 0] * j.iloc[:, 1]).sum() / (j.iloc[:, 0] ** 2).sum())
        fit = k * j.iloc[:, 0]
        r2 = 1 - ((j.iloc[:, 1] - fit) ** 2).sum() / ((j.iloc[:, 1] - j.iloc[:, 1].mean()) ** 2).sum()
        s = (raw[r] * k)[raw.index < o.index.min()]
        hist[r] = pd.concat([s, o])
        cal.append(dict(ree=r, ree_name=n, scale=round(k, 4), r2_overlap=round(float(r2), 3), overlap_months=len(j),
                        ons_from=o.index.min().date(), ons_to=o.index.max().date()))
    h = pd.DataFrame(hist).sort_index()
    return h, pd.DataFrame(cal).set_index("ree")


def par1(hist):
    """Periodic AR(1) per REE on standardised monthly ENA: z_t = phi_m z_{t-1} + e_t; residuals kept by year so
    the openings keep the spatial correlation between REEs. Returns mu, sd (month x ree), phi (month x ree),
    residuals (DataFrame indexed by date)."""
    h = hist.dropna()
    mu = h.groupby(h.index.month).mean()
    sd = h.groupby(h.index.month).std()
    z = (h - mu.reindex(h.index.month).values) / sd.reindex(h.index.month).values
    zl = z.shift(1)
    phi = pd.DataFrame(index=range(1, 13), columns=h.columns, dtype=float)
    for m in range(1, 13):
        idx = z.index.month == m
        for r in h.columns:
            a, b = zl.loc[idx, r], z.loc[idx, r]
            ok = a.notna() & b.notna()
            phi.at[m, r] = float((a[ok] * b[ok]).sum() / (a[ok] ** 2).sum())
    resid = z - zl * phi.reindex(z.index.month).values
    return mu, sd, phi.clip(-0.95, 0.95), resid.dropna()


def ree_state(ree, cache_dir=None):
    """EAR max and latest stored energy per REE from ONS (MWmonth)."""
    y = date.today().year if AS_OF is None else AS_OF.year
    d = ons_parquet("ear_ree_di", f"EAR_DIARIO_REE_{y}", cache_dir)
    if d is None or d.empty or (AS_OF is not None and pd.to_datetime(d.ear_data).min() >= AS_OF):
        d = ons_parquet("ear_ree_di", f"EAR_DIARIO_REE_{y - 1}", cache_dir)
    d["day"] = pd.to_datetime(d.ear_data)
    if AS_OF is not None:
        d = d[d.day < AS_OF]
    last = d[d.day == d.day.max()]
    out = pd.DataFrame(index=ree.index)
    for r in ree.index:
        row = last[last.nom_ree == ree.at[r, "ons_name"]]
        out.at[r, "ear_max"] = float(_num(row.ear_max_ree)[0])
        out.at[r, "ear_now"] = float(_num(row.ear_verif_ree_mwmes)[0])
    return out, d.day.max()


# ------------------------------------------------------------------ system
def system_tables():
    nw = _nw()
    s = nw.Sistema.read(os.path.join(DECK, "sistema.dat"))
    load = s.mercado_energia.pivot_table(index="data", columns="codigo_submercado", values="valor", aggfunc="sum")
    nonsim = s.geracao_usinas_nao_simuladas.pivot_table(index="data", columns="codigo_submercado", values="valor",
                                                        aggfunc="sum")
    lim = s.limites_intercambio.copy()
    lim["frm"] = np.where(lim.sentido == 0, lim.submercado_de, lim.submercado_para)
    lim["to"] = np.where(lim.sentido == 0, lim.submercado_para, lim.submercado_de)
    lim = lim.pivot_table(index="data", columns=["frm", "to"], values="valor", aggfunc="max")
    deficit = float(s.custo_deficit.query("patamar_deficit == 1 and custo > 0").custo.max())
    return load, nonsim, lim, deficit


def wind_solar(months):
    """Equivalent wind (EOL) and solar (UFV) parks of pee.csv (deck: GER.EOLICA = 3, deterministic generation per
    period and load block). Monthly MWmed = mean of the 24 equal-length blocks (patamar.dat: 1/24 each). Returns
    (total by submarket, detail by park name), months x submarket; months after the file hold the same calendar
    month of its last year."""
    rows, name, subm = [], {}, {}
    for line in open(os.path.join(DECK, "pee.csv"), encoding="latin-1"):
        f = [x.strip() for x in line.split(";")]
        if f[0] == "PEE-CAD":
            name[int(f[1])] = f[2]
        elif f[0] == "PEE-SUBM":
            subm[int(f[1])] = int(f[2])
        elif f[0] == "PEE-GER-PER-PAT":
            y0, m0 = map(int, f[2].split("/"))
            y1, m1 = map(int, f[3].split("/"))
            for t in pd.date_range(pd.Timestamp(y0, m0, 1), pd.Timestamp(y1, m1, 1), freq="MS"):
                rows.append((int(f[1]), t, int(f[4]), float(f[5])))
    d = pd.DataFrame(rows, columns=["park", "month", "block", "mw"])
    park = d.groupby(["month", "park"]).mw.mean().unstack()
    park = by_month(park, months)
    detail = park.rename(columns=name)
    total = park.T.groupby(park.columns.map(subm)).sum().T
    return total, detail


# Representative-day load blocks built from the deck's 24 hourly blocks (patamar.dat: block i = hour i-1, each 1/24)
BLOCKS = {"night 22-07h": [22, 23, 0, 1, 2, 3, 4, 5, 6], "solar day 07-17h": list(range(7, 17)),
          "evening peak 17-22h": [17, 18, 19, 20, 21]}


def _patamar_sections():
    """Parse patamar.dat into {('load', sub): {year: 24x12}, ('flow', a, b): ..., ('nonsim', sub, block): ...}."""
    import re
    lines = open(os.path.join(DECK, "patamar.dat"), encoding="latin-1").read().splitlines()
    out, sec, key, year, buf = {}, None, None, None, []

    def flush():
        if key is not None and year is not None and len(buf) >= 24 and all(len(r) == 12 for r in buf[:24]):
            out.setdefault(key, {})[year] = np.array(buf[:24], dtype=float)

    for ln in lines:
        u = ln.upper()
        if "CARGA(P.U" in u:
            flush(); sec, key, year, buf = "load", None, None, []; continue
        if "INTERCAMBIO(P.U" in u:
            flush(); sec, key, year, buf = "flow", None, None, []; continue
        if "USINAS NAO SIMULADAS" in u:
            flush(); sec, key, year, buf = "nonsim", None, None, []; continue
        if sec is None or not ln.strip() or ln.strip().startswith("X") or re.match(r"^\s*(SUBSISTEMA|SBM|A ->B|ANO)", u):
            continue
        toks = ln.split()
        is_hdr = (not re.fullmatch(r"\d{4}", toks[0]) and re.fullmatch(r"\d+", toks[0])
                  and not any("." in t for t in toks)
                  and (sec == "load" or (len(toks) >= 2 and re.fullmatch(r"\d+", toks[1]))))
        if is_hdr:
            flush(); year, buf = None, []
            if sec == "load":
                key = ("load", int(toks[0]))
            elif sec == "flow":
                key = ("flow", int(toks[0]), int(toks[1]))
            else:
                key = ("nonsim", int(toks[0]), int(toks[1]))
            continue
        if re.fullmatch(r"\d{4}", toks[0]):
            flush(); year, buf = int(toks[0]), [[float(x) for x in toks[1:13]]]
        elif key is not None and year is not None:
            try:
                buf.append([float(x) for x in toks[:12]])
            except ValueError:
                pass
    flush()
    return out


def block_shapes(months):
    """Per model month: block durations (fractions), and for each block the mean hourly p.u. of load per submarket,
    of interchange limits per (a, b) and of each non-simulated source block per submarket. Years after the deck repeat
    its last year; a missing series is 1.0 (flat)."""
    sec = _patamar_sections()
    names = list(BLOCKS)
    dur = np.array([len(h) / 24 for h in BLOCKS.values()])

    def shape(key, m):
        tab = sec.get(key)
        if not tab:
            return np.ones(len(names))
        y = m.year if m.year in tab else (min(tab) if m.year < min(tab) else max(tab))
        a = tab[y][:, m.month - 1]
        return np.array([a[[h for h in hrs]].mean() for hrs in BLOCKS.values()])

    keys = list(sec)
    res = {m: {k: shape(k, m) for k in keys} for m in months}
    return names, dur, res


def pee_block_shapes(months):
    """Wind and solar parks (pee.csv): MWmed per park and block (mean of the block's hours) by month."""
    rows, name, subm = [], {}, {}
    for line in open(os.path.join(DECK, "pee.csv"), encoding="latin-1"):
        f = [x.strip() for x in line.split(";")]
        if f[0] == "PEE-CAD":
            name[int(f[1])] = f[2]
        elif f[0] == "PEE-SUBM":
            subm[int(f[1])] = int(f[2])
        elif f[0] == "PEE-GER-PER-PAT":
            y0, m0 = map(int, f[2].split("/"))
            y1, m1 = map(int, f[3].split("/"))
            for t in pd.date_range(pd.Timestamp(y0, m0, 1), pd.Timestamp(y1, m1, 1), freq="MS"):
                rows.append((int(f[1]), t, int(f[4]) - 1, float(f[5])))
    d = pd.DataFrame(rows, columns=["park", "month", "hour", "mw"])
    out = {}
    for park, g in d.groupby("park"):
        piv = g.pivot_table(index="month", columns="hour", values="mw", aggfunc="mean")
        for m in months:
            same = piv[piv.index.month == m.month]
            src = piv.loc[m] if m in piv.index else (same.iloc[0] if m < same.index.min() else same.iloc[-1])
            out[(park, m)] = np.array([src[hrs].mean() for hrs in BLOCKS.values()])
    return out, name, subm


def pde_batteries(months, shares):
    """PDE 2035 dashboard 'Capacidade instalada total' battery GW (indicative expansion) by year, from January of that
    year (ASSUMPTION), split by submarket with `shares` (ASSUMPTION: share of load). Returns MW months x submarket."""
    c = pd.read_excel(os.path.join(PDE, "PDE2035_Painel_de_Resultados_Dados_Abertos.xlsx"),
                      sheet_name="Capacidade instalada total")
    c.columns = ["year", "source", "type", "gw"]
    b = c[c.source.str.strip().str.lower() == "bateria"].groupby("year").gw.sum() * 1000
    out = pd.DataFrame(0.0, index=months, columns=[1, 2, 3, 4])
    for m in months:
        mw = float(b.get(min(m.year, b.index.max()), 0.0))
        for k in out.columns:
            out.at[m, k] = mw * float(shares.get(k, 0.0))
    return out


def interchange_groups(months):
    """agrint.dat group limits (sum of coef x flow <= limit), parsed directly because the deck has 24 load blocks
    (inewave reads 3): the monthly limit = mean of the blocks' limits. Returns [(name, [(a, b, coef)], [limit per
    month: per-block limits or None])]; a period with no end runs to the end of the study."""
    import re
    txt = open(os.path.join(DECK, "agrint.dat"), encoding="latin-1").read().splitlines()
    members, limits, sec = {}, [], 0
    for line in txt:
        s = line.strip()
        if s.startswith("999"):
            sec += 1
            continue
        if not s or not re.match(r"^\d", s):
            continue
        parts = line.split()
        if sec == 0 and len(parts) >= 4:
            members.setdefault(int(parts[0]), []).append((int(parts[1]), int(parts[2]), float(parts[3])))
        elif sec == 1:
            nums = []
            for x in parts:
                if re.fullmatch(r"\d+\.?\d*", x):
                    nums.append(x)
                else:
                    break
            name = " ".join(parts[len(nums):])
            head, vals = nums[:-24], [float(x) for x in nums[-24:]]
            g, mi, ai = int(head[0]), int(head[1]), int(head[2])
            end = pd.Timestamp(int(head[4]), int(head[3]), 1) if len(head) >= 5 else pd.Timestamp(2262, 1, 1)
            # monthly mean and the mean over each representative-day block's hours (block i = hour i-1)
            blk = [float(np.mean([vals[h] for h in hrs])) for hrs in BLOCKS.values()]
            limits.append(dict(g=g, start=pd.Timestamp(ai, mi, 1), end=end, lim=float(np.mean(vals)), blk=blk,
                               name=name))
    out = []
    for g, mem in members.items():
        rows = [x for x in limits if x["g"] == g]
        series = []
        for m in months:
            hit = [x["blk"] for x in rows if x["start"] <= m <= x["end"]]
            if not hit:   # after the deck: hold the last period
                past = [x for x in rows if x["start"] <= m]
                hit = ([max(past, key=lambda x: x["start"])["blk"]] if past else
                       [min(rows, key=lambda x: x["start"])["blk"]] if rows else [None])
            series.append(hit[-1])   # list of per-block limits, or None
        name = next((x["name"] for x in rows if x["name"]), f"group {g}")
        out.append((f"{g} {name}", mem, series))
    return out


def by_month(tab, months):
    """Value for each model month: the deck's value for that month; months after the deck's last year use the same
    calendar month of the last year (held flat)."""
    tab = tab.copy()
    tab = tab[[pd.Timestamp(i).year < 2100 for i in tab.index]]   # the deck's year 9999 = post-study rows
    tab.index = pd.to_datetime(tab.index)
    tab = tab[(tab.sum(axis=1) > 0)]
    out = []
    for m in months:
        if m in tab.index:
            out.append(tab.loc[m])
        else:
            same = tab[tab.index.month == m.month]
            if len(same) and m < same.index.min():
                out.append(same.iloc[0])          # before the deck (back-test): same month of its first year
            else:
                out.append(same.iloc[-1] if len(same) else tab.iloc[-1])
    return pd.DataFrame(out, index=months)


def thermals(cache_dir=None):
    """Thermal plants: submarket, available MW, minimum MW by deck month index (1-12 first year, 13 after), CVU
    from the latest ONS PMO revision (deck clast where ONS has none)."""
    nw = _nw()
    ct = nw.Conft.read(os.path.join(DECK, "conft.dat")).usinas.set_index("codigo_usina")
    t = nw.Term.read(os.path.join(DECK, "term.dat")).usinas
    cl = nw.Clast.read(os.path.join(DECK, "clast.dat")).usinas
    cl = cl[cl.indice_ano_estudo == 1].set_index("codigo_usina").valor
    base = t.groupby("codigo_usina").first()
    gmin = t.pivot_table(index="codigo_usina", columns="mes", values="geracao_minima", aggfunc="first")
    y = date.today().year if AS_OF is None else AS_OF.year
    cvu_src, cvu_info = {}, "deck clast (PMO Mar 2026)"
    for yy in (y, y - 1):
        v = ons_parquet("cvu_usitermica_se", f"CVU_USINA_TERMICA_{yy}", cache_dir)
        if v is not None and AS_OF is not None:
            v = v[(v.ano_referencia * 100 + v.mes_referencia <= AS_OF.year * 100 + AS_OF.month)]
            v = v[(v.ano_referencia * 100 + v.mes_referencia < AS_OF.year * 100 + AS_OF.month) | (v.num_revisao == 0)]
        if v is not None and len(v):
            v = v.sort_values(["ano_referencia", "mes_referencia", "num_revisao", "dat_iniciosemana"])
            lastkey = v[["ano_referencia", "mes_referencia", "num_revisao"]].iloc[-1]
            v = v[(v.ano_referencia == lastkey.iloc[0]) & (v.mes_referencia == lastkey.iloc[1])
                  & (v.num_revisao == lastkey.iloc[2])]
            cvu_src = v.groupby("cod_usinaplanejamento").val_cvu.last().to_dict()
            cvu_info = f"ONS {v.nom_semanaoperativa.iloc[-1]} rev {int(lastkey.iloc[2])}"
            break
    rows = []
    for i in base.index:
        if i not in ct.index:
            continue
        b = base.loc[i]
        avail = b.potencia_instalada * b.fator_capacidade_maximo / 100 * (1 - b.teif / 100) * \
            (1 - b.indisponibilidade_programada / 100)
        cvu = cvu_src.get(i, cl.get(i, np.nan))
        rows.append(dict(plant=i, name=ct.at[i, "nome_usina"].strip(), submarket=int(ct.at[i, "submercado"]),
                         status=ct.at[i, "usina_existente"], mw_installed=float(b.potencia_instalada),
                         mw_avail=float(avail), cvu=float(cvu) if pd.notna(cvu) else np.nan,
                         cvu_source="ONS" if i in cvu_src else "deck",
                         **{f"gmin_{m}": float(gmin.at[i, m]) if m in gmin.columns else 0.0 for m in range(1, 14)}))
    th = pd.DataFrame(rows).set_index("plant")
    th = th[th.cvu.notna()]
    return th, cvu_info


# ------------------------------------------------------------------ PDE 2035 (EPE) expansion
PDE = os.path.join(HERE, "pde2035")
# PDE 2035 decks use 11 planning subsystems; mapped to the PMO's 4 submarkets (Madeira = AC RO, Itaipu, Parana and
# Teles Pires are in SE/CO in the PMO deck; Manaus-Amapa-Boa Vista, Belo Monte and Tapajos are in the North)
PDE_SUB = {1: 1, 5: 1, 6: 1, 9: 1, 10: 1, 2: 2, 3: 3, 4: 4, 7: 4, 8: 4, 11: 4}


def pde_thermals(deck, pmo_names, months):
    """New thermal plants (usina_existente NE) of a PDE 2035 deck that are not in the PMO deck (by name), with their
    expt.d35 schedule applied month by month: POTEF (MW), FCMAX (%), TEIFT / IPTER (%), GTMIN (MW), each valid from
    data_inicio to data_fim (open-ended when blank); before a plant's first POTEF/FCMAX date it is not available.
    Returns (table, available MW months x plant, minimum MW months x plant). deck = 'deck_caso_base' / 'deck_referencia'."""
    nw = _nw()
    d = os.path.join(PDE, deck)
    ct = nw.Conft.read(os.path.join(d, "conft.d35")).usinas.set_index("codigo_usina")
    t = nw.Term.read(os.path.join(d, "term.d35")).usinas
    base = t.groupby("codigo_usina").first()
    g13 = t[t.mes == 13].set_index("codigo_usina").geracao_minima
    cl = nw.Clast.read(os.path.join(d, "clast.d35")).usinas
    cl = cl.sort_values("indice_ano_estudo").groupby("codigo_usina").first()
    ex = nw.Expt.read(os.path.join(d, "expt.d35")).expansoes
    names = {str(n).strip().upper() for n in pmo_names}

    def sched(e, kind, default, m, before=None):
        r = e[e.tipo == kind]
        if r.empty:
            return default
        hit = r[(r.data_inicio <= m) & (r.data_fim.isna() | (r.data_fim >= m))]
        if len(hit):
            return float(hit.sort_values("data_inicio").modificacao.iloc[-1])
        if m < r.data_inicio.min():
            return default if before is None else before
        return float(r.sort_values("data_inicio").modificacao.iloc[-1])

    rows, avail, gmin = [], {}, {}
    for i in ct.index:
        if ct.at[i, "usina_existente"] != "NE" or str(ct.at[i, "nome_usina"]).strip().upper() in names or i not in base.index:
            continue
        b = base.loc[i]
        e = ex[ex.codigo_usina == i]
        key = f"PDE{deck[5:9]}-{i}"
        a_s, g_s = [], []
        for m in months:
            pot = sched(e, "POTEF", b.potencia_instalada, m, before=0.0)
            fc = sched(e, "FCMAX", b.fator_capacidade_maximo, m, before=0.0 if b.fator_capacidade_maximo == 0 else None)
            teif = sched(e, "TEIFT", b.teif, m)
            ip = sched(e, "IPTER", b.indisponibilidade_programada, m)
            av = max(0.0, pot * fc / 100 * (1 - teif / 100) * (1 - ip / 100))
            gm = sched(e, "GTMIN", float(g13.get(i, 0.0)), m, before=0.0)
            a_s.append(av)
            g_s.append(min(gm, av))
        if max(a_s) <= 0:
            continue
        avail[key], gmin[key] = a_s, g_s
        first = next(m for m, v in zip(months, a_s) if v > 0)
        rows.append(dict(plant=key, name=str(ct.at[i, "nome_usina"]).strip(),
                         submarket=PDE_SUB.get(int(ct.at[i, "submercado"]), 1), status="NE",
                         mw_installed=float(max(a_s)), mw_avail=float(max(a_s)),
                         cvu=float(cl.at[i, "valor"]) if i in cl.index else np.nan,
                         fuel=str(cl.at[i, "tipo_combustivel"]).strip() if i in cl.index else "",
                         cvu_source=f"PDE 2035 {deck.replace('deck_', '')}", start=first))
    tab = pd.DataFrame(rows).set_index("plant") if rows else pd.DataFrame()
    return tab, pd.DataFrame(avail, index=months), pd.DataFrame(gmin, index=months)


def pde_hydro(deck, pmo_names, months, ree_codes):
    """New hydro plants (usina_existente NE, not fictitious 'FIC', not in the PMO deck by name) of a PDE 2035 deck:
    machines entering per exph.d35 (date, MW); productivity (hidr.dat, MW per m3/s at nominal head) x the mean natural
    flow of the plant's gauge by calendar month (vazoes.dat), capped by the machines in service x availability, added
    as run-of-river energy (MWmed) and turbine capacity to the plant's REE (same codes as the PMO deck; Tapajos, code
    13, has no PMO REE and goes to Norte, code 4). Returns (table, ENA add months x REE, max-generation add months x REE)."""
    nw = _nw()
    d = os.path.join(PDE, deck)
    c = nw.Confhd.read(os.path.join(d, "confhd.d35")).usinas.set_index("codigo_usina")
    h = nw.Hidr.read(os.path.join(d, "hidr.dat")).cadastro
    eh = nw.Exph.read(os.path.join(d, "exph.d35")).expansoes
    # vazoes.dat: little-endian int32, one record per month of every gauge (the PDE deck has 600 gauges, the
    # inewave reader expects 320), from January 1931
    raw = np.fromfile(os.path.join(d, "vazoes.dat"), dtype="<i4")
    n_post = 600 if raw.size % 600 == 0 and (raw.size // 600) % 12 == 0 else 320
    raw = raw.reshape(-1, n_post)
    v = pd.DataFrame(raw, index=pd.date_range("1931-01-01", periods=raw.shape[0], freq="MS"),
                     columns=range(1, n_post + 1)).astype(float)
    v = v[v.sum(axis=1) > 0]
    names = {str(n).strip().upper() for n in pmo_names}
    ena = pd.DataFrame(0.0, index=months, columns=ree_codes)
    gh = pd.DataFrame(0.0, index=months, columns=ree_codes)
    rows = []
    for i in c.index:
        nm = str(c.at[i, "nome_usina"]).strip()
        if c.at[i, "usina_existente"] != "NE" or nm.upper().startswith("FIC") or nm.upper() in names:
            continue
        mach = eh[(eh.codigo_usina == i) & eh.data_entrada_operacao.notna()]
        if mach.empty:
            continue
        r = h.loc[i]
        n = int(r.numero_conjuntos_maquinas or 0)
        heads = [r[f"queda_nominal_conjunto_{k}"] for k in range(1, 6) if k <= n and (r[f"maquinas_conjunto_{k}"] or 0) > 0]
        rho = float((r.produtibilidade_especifica or 0) * (np.mean(heads) if heads else 0))
        avail = (1 - (r.teif or 0) / 100) * (1 - (r.ip or 0) / 100)
        posto = int(c.at[i, "posto"])
        qm = v[posto].groupby(v.index.month).mean() if posto in v.columns else pd.Series(0.0, index=range(1, 13))
        ree = int(c.at[i, "ree"])
        ree = ree if ree in ree_codes else 4
        cap_series, en_series = [], []
        for m in months:
            cap = float(mach[mach.data_entrada_operacao <= m].potencia_instalada.sum()) * avail
            en = min(cap, rho * float(qm.get(m.month, 0.0))) if cap > 0 else 0.0
            cap_series.append(cap)
            en_series.append(en)
        if max(cap_series) <= 0:
            continue
        ena[ree] += en_series
        gh[ree] += cap_series
        first = mach.data_entrada_operacao.min()
        rows.append(dict(plant=f"PDE{deck[5:9]}-H{i}", name=nm, ree=ree, first_machine=first.date(),
                         mw_installed=float(mach.potencia_instalada.sum()), mw_in_horizon=round(max(cap_series), 1),
                         mean_energy_MWmed=round(float(np.mean([e for e in en_series if e > 0])) if any(en_series) else 0, 1),
                         productivity=round(rho, 3), gauge=posto, source=f"PDE 2035 {deck.replace('deck_', '')}"))
    tab = pd.DataFrame(rows).set_index("plant") if rows else pd.DataFrame()
    return tab, ena, gh


def pde_generation():
    """PDE 2035 dashboard 'Geracao eletrica' (TWh per year, reference scenario) as average MW by item."""
    g = pd.read_excel(os.path.join(PDE, "PDE2035_Painel_de_Resultados_Dados_Abertos.xlsx"), sheet_name="Geração eletrica")
    g.columns = ["year", "type", "source", "twh"]
    g["key"] = g["type"].str.strip() + " " + g["source"].str.strip()
    t = g.pivot_table(index="year", columns="key", values="twh", aggfunc="sum")
    hours = pd.Series([8784 if (y % 4 == 0) else 8760 for y in t.index], index=t.index)
    return t.mul(1e6).div(hours, axis=0)          # MWmed


def pde_load_index():
    """National load of the PDE 2035 base deck (all 11 subsystems), MWmed by month."""
    nw = _nw()
    m = nw.Sistema.read(os.path.join(PDE, "deck_caso_base", "sistema.d35")).mercado_energia
    m = m[[pd.Timestamp(x).year < 2100 for x in m.data]]
    return m.groupby("data").valor.sum()


def pde_renewables(months, shares, scenario):
    """Extra MWmed by month x submarket added to the PMO-deck values, from the PDE 2035 dashboard generation:
       both scenarios: distributed solar (MMGD) growth after 2030 (the PMO deck grows it to 2030), a forecast;
       'pde' only: centralised wind and solar growth after 2027 (PMO deck wind/solar parks flat after 2027 =
       contracted only) and centralised biomass growth after 2028 (PMO deck flat after 2028).
    shares = {item: Series submarket -> share} from the PMO deck."""
    gen = pde_generation()
    items = [("MMGD SOLAR", 2030, "both", "mmgd")]
    if scenario == "pde":
        items += [("Centralizada EÓLICA", 2027, "pde", "wind"), ("Centralizada SOLAR", 2027, "pde", "solar"),
                  ("Centralizada BIOMASSA", 2028, "pde", "biomass")]
    out = pd.DataFrame(0.0, index=months, columns=[1, 2, 3, 4])
    detail = {}
    for key, base_year, _sc, short in items:
        ser = gen[key]
        add = pd.Series([max(0.0, ser.get(min(m.year, ser.index.max()), np.nan) - ser[base_year]) if m.year > base_year
                         else 0.0 for m in months], index=months)
        detail[short] = add
        for k in out.columns:
            out[k] += add * float(shares[short].get(k, 0.0))
    return out, pd.DataFrame(detail)


def model_months(start, n):
    return pd.date_range(start, periods=n, freq="MS")
