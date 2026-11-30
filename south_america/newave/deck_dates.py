"""Dates of the PMO deck: commissioning, retirement and dated limits, month by month.

The model used every plant of the deck from its first month. This module gives the deck's own schedule per model
month, and for back-test starts before the deck what existed then:

  thermal plants (thermal_schedule)  term.dat base (POT, FCMAX, TEIF, IP, GTMIN) with the expt.dat changes valid in
      the month (POTEF, FCMAX, TEIFT, IPTER, GTMIN, each from its start month to its end month, blank = open; after
      an entry ends the term.dat value is back), so plants with status NE in conft.dat (POT 0 in term.dat) enter at
      their POTEF date and the few POTEF windows end as the deck says.
  hydro (slots)  the dated modif.dat entries (CFUGA, CMONT, VAZMINT, TURBMINT, TURBMAXT, VMAXT, VMINT) at their value
      in force in each month, ghmin.dat, the machines of exph.dat (ESTRELA, hydro_expansion) and the units of plants
      that entered service after a back-test start.
  back-test months before the deck (Mar 2026)  months take the same calendar month of the deck's SECOND study year
      (Mar 2027 - Feb 2028; the first year holds start-up one-offs such as the Mar-Apr 2026 turbine restrictions)
      for the hydro entries; thermal plants keep their term.dat values (FCMAX, TEIF, IP, GTMIN) and the rated POTEF -
      the 2027 FCMAX / TEIFT / IPTER / GTMIN entries are a schedule of that year (switch PRE_DECK_EXPT; carrying them
      back took 5 GW of availability out of Sep 2024 and moved the model's SE/CO price from 88 to 959 R$/MWh),
      months after the deck (2031-35) the same month of 2030. Plants with status NE in the deck do not exist before
      their deck date. Plants that entered service between the start and Mar 2026 are dated from ONS's own unit
      register (capacidade-geracao: dat_entradaoperacao, dat_desativacao, val_potenciaefetiva per unit) for the plants
      in PLANT_ONS below only (names and MW checked by hand against the deck: a plant not listed is treated as
      existing, because the register's dates are re-registration dates for older plants, e.g. Cuiaba 2024-11).
      A plant is in service in a month when its units' entry date is on or before the 15th; the fraction in service
      = MW of units in service / MW of all its listed units (units retired by then are out).
  FORESIGHT  an entry date AFTER the back-test start is, strictly, not known at the start. With FORESIGHT = True (the
      default) the realised ONS date stands in for the schedule the PMO of that time would have carried (timing
      only); with False such a plant is treated as in service from the deck's own start (Mar 2026).
"""
import os
import re
import unicodedata

import numpy as np
import pandas as pd

import newave_inputs as ni

DECK_START = pd.Timestamp("2026-03-01")
DECK_END = pd.Timestamp("2030-12-01")
PRE_YEAR_START = pd.Timestamp("2027-03-01")        # pre-deck months take the same month of Mar 2027 - Feb 2028
FORESIGHT = True
PRE_DECK_EXPT = False      # True: carry the deck's 2027 expt.dat FCMAX/TEIFT/IPTER/GTMIN back to months before the deck
ENTRIES_ONLY = bool(os.environ.get("DECK_DATES_ENTRIES_ONLY"))   # ablation: only plant entry/NE gating, no expt.dat values
# deck plant code -> name in ONS's unit register (capacidade-geracao); hand-checked by name and MW (deck POTEF vs the
# register's units), all with a single commissioning event after 2021-06
PLANT_ONS = {
    "thermal": {137: "GNA I", 238: "GNA II", 236: "MARLIM AZUL", 239: "PARNAÍBA V", 245: "KARKEY 013",
                246: "KARKEY 019", 249: "PORSUD I", 250: "PORSUD II", 334: "WILLIAM ARJONA",
                235: "CAMAÇARI MURICY II", 162: "PECÉM II", 326: "JAGUATIRICA II", 253: "VIANA 1",
                241: "PROSPERIDADE II", 223: "PROSPERIDADE III", 323: "BONFIM", 324: "CANTÁ", 329: "PAU RAINHA",
                330: "SANTA LUZ", 229: "ONÇA PINTADA", 251: "POVOAÇÃO 1", 240: "NOVO TEMPO BARCARENA"},
    "hydro": {88: "SÃO ROQUE", 309: "JURUENA"},
}
_CACHE = {}


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]", "", s)


def deck_month(m):
    """Deck month whose entries stand for model month m (see module docstring)."""
    m = pd.Timestamp(m)
    if m < DECK_START:
        y = 2027 if m.month >= 3 else 2028
        return pd.Timestamp(y, m.month, 1)
    if m > DECK_END:
        return pd.Timestamp(2030, m.month, 1)
    return m


def ons_units(cache_dir=None):
    """ONS register of generating units (one row per unit): normalised plant name, MW, entry and retirement dates."""
    if "units" not in _CACHE:
        d = ni.ons_parquet("capacidade-geracao", "CAPACIDADE_GERACAO", cache_dir)
        d = d[["nom_usina", "dat_entradaoperacao", "dat_desativacao", "val_potenciaefetiva"]].copy()
        d["key"] = d.nom_usina.map(_norm)
        d["entry"] = pd.to_datetime(d.dat_entradaoperacao, errors="coerce")
        d["retire"] = pd.to_datetime(d.dat_desativacao, errors="coerce")
        d["mw"] = pd.to_numeric(d.val_potenciaefetiva, errors="coerce").fillna(0.0)
        _CACHE["units"] = d[["key", "entry", "retire", "mw"]]
    return _CACHE["units"]


def in_service(kind, code, months, as_of=None, cache_dir=None):
    """Fraction of plant `code` (PLANT_ONS[kind]) in service in each month (Series, 0-1); 1.0 for a plant not in the
    table. See the module docstring for the rules."""
    months = pd.DatetimeIndex(months)
    name = PLANT_ONS[kind].get(code)
    if name is None:
        return pd.Series(1.0, index=months)
    u = ons_units(cache_dir)
    u = u[u.key == _norm(name)]
    if u.empty:
        return pd.Series(1.0, index=months)
    entry = u.entry.copy()
    retire = u.retire.copy()
    if as_of is not None and not FORESIGHT:
        late = entry >= as_of
        entry[late] = DECK_START                      # not known at the start: in service by the deck's own start
        retire[retire >= as_of] = pd.NaT
    ref = float(u.mw[retire.isna() | (retire > DECK_START)].sum())
    out = []
    for m in months:
        cut = m + pd.Timedelta(days=14)
        on = (entry <= cut) & (retire.isna() | (retire > cut))
        out.append(min(float(u.mw[on].sum()) / ref, 1.0) if ref > 0 else 1.0)
    return pd.Series(out, index=months)


def slots(months, as_of=None, cache_dir=None):
    """One state per distinct (deck month, hydro plants in service) among the model months, for
    ree_energy.ree_functions. Returns (unique slots, index of the slot of each model month)."""
    months = pd.DatetimeIndex(months)
    fr = {c: in_service("hydro", c, months, as_of, cache_dir) for c in PLANT_ONS["hydro"]}
    keys, idx, uniq = {}, [], []
    for k, m in enumerate(months):
        dm = deck_month(m)
        f = {c: round(float(fr[c].iloc[k]), 4) for c in fr}
        key = (dm, tuple(sorted(f.items())))
        if key not in keys:
            keys[key] = len(uniq)
            uniq.append(dict(date=dm, m=m.month, fr=f))
        idx.append(keys[key])
    return uniq, idx


def thermal_schedule(months, codes, as_of=None, cache_dir=None):
    """Available MW and minimum generation MW of the PMO deck's thermal plants by model month (DataFrames months x
    plant code): term.dat base with the expt.dat entries in force, times the fraction in service for back-test months
    before the deck. NE plants do not exist before their deck date."""
    import inewave.newave as nw
    months = pd.DatetimeIndex(months)
    t = nw.Term.read(os.path.join(ni.DECK, "term.dat")).usinas
    ct = nw.Conft.read(os.path.join(ni.DECK, "conft.dat")).usinas.set_index("codigo_usina")
    ex = nw.Expt.read(os.path.join(ni.DECK, "expt.dat")).expansoes
    base = t.groupby("codigo_usina").first()
    gmin = t.pivot_table(index="codigo_usina", columns="mes", values="geracao_minima", aggfunc="first")
    av, gm = {}, {}
    for i in codes:
        if i not in base.index:
            continue
        b, e = base.loc[i], ex[ex.codigo_usina == i]
        fr = in_service("thermal", i, months, as_of, cache_dir)
        ne = ct.at[i, "usina_existente"] == "NE"
        a_s, g_s = [], []
        for k, m in enumerate(months):
            dm = deck_month(m)

            def val(kind, default):
                # months before the deck: the 2027 FCMAX / TEIFT / IPTER / GTMIN entries (fuel supply, maintenance and
                # contract schedules of that year) are NOT carried back, only the rated power; the term.dat values stand
                if (ENTRIES_ONLY or (m < DECK_START and not PRE_DECK_EXPT)) and kind != "POTEF":
                    return default
                r = e[e.tipo == kind]
                hit = r[(r.data_inicio <= dm) & (r.data_fim.isna() | (r.data_fim >= dm))]
                return float(hit.sort_values("data_inicio").modificacao.iloc[-1]) if len(hit) else default
            pot = val("POTEF", float(b.potencia_instalada))
            fc = val("FCMAX", float(b.fator_capacidade_maximo))
            teif = val("TEIFT", float(b.teif))
            ip = val("IPTER", float(b.indisponibilidade_programada))
            base_gm = float(gmin.at[i, dm.month]) if dm.year == 2026 and dm.month in gmin.columns else \
                float(gmin.at[i, 13]) if 13 in gmin.columns else 0.0
            g = val("GTMIN", base_gm)
            a = max(0.0, pot * fc / 100 * (1 - teif / 100) * (1 - ip / 100))
            if m < DECK_START and ne:
                a = 0.0                                         # not built yet
            f = float(fr.iloc[k])
            a_s.append(a * f)
            g_s.append(min(g, a) * f)
        av[i], gm[i] = a_s, g_s
    return pd.DataFrame(av, index=months), pd.DataFrame(gm, index=months)


def hydro_expansion(months, ree_codes):
    """exph.dat plants (usina_existente NE in confhd.dat; ESTRELA in this deck): the machines entered by each month
    (their MW from exph.dat) as run-of-river energy (productivity x mean natural flow of the plant's gauge, capped by
    the machines x availability) and maximum generation, per REE. Returns (table, ENA add months x REE, max
    generation add months x REE), the same shape as newave_inputs.pde_hydro."""
    import inewave.newave as nw
    months = pd.DatetimeIndex(months)
    c = nw.Confhd.read(os.path.join(ni.DECK, "confhd.dat")).usinas.set_index("codigo_usina")
    h = nw.Hidr.read(os.path.join(ni.DECK, "hidr.dat")).cadastro
    eh = nw.Exph.read(os.path.join(ni.DECK, "exph.dat")).expansoes
    import ree_energy as re_
    v = re_.natural_flows()
    ena = pd.DataFrame(0.0, index=months, columns=list(ree_codes))
    gh_add = ena.copy()
    rows = []
    for i in c.index:
        if str(c.at[i, "usina_existente"]).strip() == "EX":
            continue
        mach = eh[(eh.codigo_usina == i) & eh.data_entrada_operacao.notna()]
        if mach.empty:
            continue
        r = h.loc[i]
        nsets = int(r.numero_conjuntos_maquinas or 0)
        heads = [r[f"queda_nominal_conjunto_{k}"] for k in range(1, 6) if k <= nsets and (r[f"maquinas_conjunto_{k}"] or 0) > 0]
        rho = float((r.produtibilidade_especifica or 0) * (np.mean(heads) if heads else 0))
        avail = (1 - (r.teif or 0) / 100) * (1 - (r.ip or 0) / 100)
        posto = int(c.at[i, "posto"])
        qm = v[posto].groupby(v.index.month).mean() if posto in v.columns else pd.Series(0.0, index=range(1, 13))
        ree = int(c.at[i, "ree"])
        for m in months:
            dm = deck_month(m) if m < DECK_START else min(m, DECK_END)
            cap = float(mach[mach.data_entrada_operacao <= dm].potencia_instalada.sum()) * avail
            if m > DECK_END:
                cap = float(mach.potencia_instalada.sum()) * avail
            en = min(cap, rho * float(qm.get(m.month, 0.0))) if cap > 0 else 0.0
            if m < DECK_START:
                cap = en = 0.0                                   # not built
            if ree in ena.columns:
                ena.at[m, ree] += en
                gh_add.at[m, ree] += cap
        rows.append(dict(plant=i, name=str(c.at[i, "nome_usina"]).strip(), ree=ree,
                         first_machine=mach.data_entrada_operacao.min().date(),
                         mw_installed=float(mach.potencia_instalada.sum()), productivity=round(rho, 4), gauge=posto))
    return (pd.DataFrame(rows).set_index("plant") if rows else pd.DataFrame()), ena, gh_add
