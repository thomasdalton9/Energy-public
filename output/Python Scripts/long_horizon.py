"""
Long-horizon extension of the Brazil NEWAVE-style model: a GROWING system for months after the PDE 2035 horizon.

WHY
  The PMO deck ends Dec 2030 and the PDE 2035 decks carry the plan to Dec 2035. Without this module a run to 2050
  repeats the 2035 system (and the deck's own post-study load to 2039, then flat), so it measures nothing about the 2040s.
  With it (BRAZIL_NEWAVE_MODEL.build(extend_growth=...), on by default only when the horizon ends after Dec 2035):

  LOAD 2036-2050 by submarket = the same calendar month of 2035 x (1 + g_s)^(years since 2035). g_s = the PDE 2035
    base deck's 2030-35 compound growth of the submarket's market (sistema.d35, planning subsystems mapped to SE/CO, S, NE,
    N as in ni.PDE_SUB), held flat to 2050 = ASSUMPTION. EPE's long-term plan (PNE 2050) was NOT reachable from this
    environment (epe.gov.br answers 403 from the sandbox proxy), so no PNE number is used; type PNE rates into the CSV
    (parameter load_growth_pct) to replace it. The monthly shape and the load blocks (patamar shapes by month) are the
    model's own: the 2035 month is scaled, nothing else changes.

  CAPACITY 2036-2050: generic additions that hold each submarket's 2035 supply / load cover ratio, on an ENERGY basis.
    Supply = hydro energy (min of GHmax and the mean ENA x the usable share, DERIVED from ONS's unusable-inflow table)
    + thermal availability + non-dispatchable generation in average MW (small hydro, biomass, MMGD, wind and solar
    parks and PDE additions). cover_s = mean 2035 supply / mean 2035 load (DERIVED, per scenario). Needed supply at
    month m = the 2035 supply + applied_ratio_s x (trend load - 2035 mean load); trend load = 2035 mean x (1 + g_s)^t
    (smooth); applied_ratio = max(cover_s, 1): an importing submarket (cover < 1) adds at least its own load growth
    because transmission is held (ASSUMPTION, cover_floor in the CSV). Additions = needed - the deck-based supply
    (centered 12-month mean, so seasonal maintenance does not become capacity; deck-dated plants entering after 2035
    are therefore credited), never falling (cummax), from Jan 2036. A capacity-only measure (hydro at GHmax) was tried
    first: it let hydro capacity that the inflows can never fill count as margin and the energy slack fell from 5% to
    2% of load by 2050.
    MIX = the PDE 2035 reference scenario's 2030 -> 2035 additions by submarket, in the model's units: wind, centralised
    solar, MMGD, biomass (dashboard TWh -> MWmed, split with the PMO deck's shares, as ni.pde_renewables), gas thermal
    and demand response (reference deck's new plants by submarket, expt.d35 schedules): shares of the added energy
    supply. Batteries (dashboard GW, split by load share, 4 h) add no energy: they are added beside, at the 2031-35
    ratio of battery MW per MW of the other additions. New hydro: none generic (the dashboard's hydro growth is
    power-only and not in EPE's NEWAVE deck; the deck's own new hydro plants of 2036-38 enter by their machine dates,
    as ni.pde_hydro already does for any month in the horizon). Nuclear (Angra 3) and the 0.16 GW thermal biomass plant
    are single named projects and are not repeated.
    REPRESENTATION as the model already has it: wind / solar / MMGD / biomass = non-dispatchable generation with the
    shape of the matching source of the submarket (parks' block shapes, patamar shapes); batteries = BAT (4 h, 85%
    round trip, cycling within the day); gas and demand response = generic thermal plants, CVU = the capacity-weighted
    CVU of the reference deck's 2031-35 plants of that kind in the submarket, minimum generation = their weighted
    inflexible share.
  RETIREMENTS: the model already evaluates the decks' dated thermal schedules (expt.dat / expt.d35 end dates, manutt.dat)
    for every month, so contract ends inside the horizon are applied; the 'Retirements' list on the workbook sheet
    names the plants whose availability falls after Dec 2035 (none beyond the decks' dates; generic plants never retire).
  TRANSMISSION: interchange limits and group limits stay at their last deck values (PMO deck, held) = ASSUMPTION.

EDITABLE: south_america/newave/long_horizon_assumptions.csv (parameter, submarket, value, note). A blank value = the
  derived default; a value overrides it (status OVERRIDE on the sheet). Every effective value is listed with its status
  (SOURCED / DERIVED / ASSUMPTION / OVERRIDE) and source on the sheet 'Assumptions 2036-2050'.
"""
import os

import numpy as np
import pandas as pd

import newave_inputs as ni

HERE = os.path.dirname(os.path.abspath(__file__))
ASSUMP_CSV = os.path.join(HERE, "long_horizon_assumptions.csv")
LAST_PLAN = pd.Timestamp("2035-12-01")           # last month of the PDE 2035 horizon
RATE_FROM, RATE_TO = 2030, 2035                  # the years whose growth / additions are repeated
SUBS = {1: "SE/CO", 2: "S", 3: "NE", 4: "N"}
ITEMS_ND = ("wind", "solar", "mmgd", "biomass")  # non-dispatchable additions (average MW)
ITEMS = ITEMS_ND + ("battery", "gas", "rd")
ITEM_LABEL = {"wind": "wind (centralised)", "solar": "solar (centralised)", "mmgd": "distributed solar (MMGD)",
              "biomass": "biomass (centralised)", "battery": "batteries (power)", "gas": "gas thermal (generic)",
              "rd": "demand response (generic thermal)"}
DEFAULT_PNE_NOTE = ("EPE PNE 2050 not reachable from this environment (epe.gov.br: HTTP 403 from the sandbox proxy, "
                    "checked 3 Dec 2026), so the PDE 2035 2030-35 growth is held flat")


def _overrides():
    """{(parameter, submarket or None): float} from the editable CSV (blank values ignored)."""
    out = {}
    if not os.path.exists(ASSUMP_CSV):
        return out
    d = pd.read_csv(ASSUMP_CSV, comment="#", dtype=str).fillna("")
    for _, r in d.iterrows():
        v = r["value"].strip()
        if not v:
            continue
        sub = r["submarket"].strip()
        key = (r["parameter"].strip(), None if sub in ("", "all") else {v_: k for k, v_ in SUBS.items()}[sub])
        out[key] = float(v)
    return out


def load_growth_pde():
    """PDE 2035 base deck: compound annual growth of each submarket's market 2030 -> 2035 and the two annual means (MWmed)."""
    nw = ni._nw()
    import os as _os
    m = nw.Sistema.read(_os.path.join(ni.PDE, "deck_caso_base", "sistema.d35")).mercado_energia
    m = m[[pd.Timestamp(x).year < 2100 for x in m.data]].copy()
    m["year"] = pd.to_datetime(m.data).dt.year
    m["sub"] = m.codigo_submercado.map(ni.PDE_SUB)
    a = m.groupby(["year", "sub"]).valor.sum().unstack("sub") / 12.0     # annual mean of monthly MWmed (sum over subsystems)
    a0 = a.loc[RATE_FROM]
    a1 = a.loc[RATE_TO]
    g = (a1 / a0) ** (1.0 / (RATE_TO - RATE_FROM)) - 1.0
    return g, a0, a1, a


class LongHorizon:
    def __init__(self, start, deck_end, extend=None, cache=None, high_re=None):
        self.start, self.deck_end, self.cache = pd.Timestamp(start), pd.Timestamp(deck_end), cache
        self.active = bool(extend) if extend is not None else self.deck_end > LAST_PLAN
        self.ov = _overrides() if self.active else {}
        self.hre = high_re if (high_re is not None and high_re.on) else None      # --high-re on (newave/high_re.py)
        self.rows = []          # assumption table rows
        self.g = None
        self.ctx_out = {}

    # ------------------------------------------------------------------ helpers
    def _ov(self, name, sub=None):
        return self.ov.get((name, sub), self.ov.get((name, None)) if sub is not None else None)

    def _row(self, parameter, sub, value, unit, status, source):
        self.rows.append(dict(parameter=parameter, submarket=SUBS.get(sub, "all") if sub else "all", value=value,
                              unit=unit, status=status, source=source))

    # ------------------------------------------------------------------ load
    def extend_load(self, L):
        """L (months x submarket, MWmed): months after Dec 2035 = the same month of 2035 x (1 + g)^(years since 2035)."""
        g, a0, a1, _a = load_growth_pde()
        self.g = {}
        for k in (1, 2, 3, 4):
            ovr = self._ov("load_growth_pct", k)
            if ovr is not None:
                self.g[k] = ovr / 100.0
                st, src = "OVERRIDE", f"{ASSUMP_CSV.split('/')[-1]} (e.g. EPE PNE 2050)"
            else:
                self.g[k] = float(g[k])
                st, src = "ASSUMPTION", (f"PDE 2035 base deck sistema.d35 market, annual mean {RATE_FROM} {a0[k]:,.0f} -> "
                                         f"{RATE_TO} {a1[k]:,.0f} MWmed, CAGR held flat to 2050. " + DEFAULT_PNE_NOTE)
            self._row("load growth 2036-2050", k, round(self.g[k] * 100, 3), "% a year", st, src)
        L = L.copy()
        self.L_cols = [k for k in (1, 2, 3, 4) if k in L.columns]
        for m in L.index:
            if m > LAST_PLAN:
                ref = pd.Timestamp(2035, m.month, 1)
                if ref not in L.index:
                    raise ValueError(f"long_horizon: model start {self.start:%Y-%m} is after {ref:%Y-%m}; no 2035 base month")
                for k in self.L_cols:
                    L.at[m, k] = L.at[ref, k] * (1.0 + self.g[k]) ** (m.year - 2035)
        self.L = L
        return L

    # ------------------------------------------------------------------ capacity
    def add_capacity(self, c):
        """c: dict from build(). Returns (th, th_list, gmax_t, gmin_t, BAT, N) with the generic additions; patches net_b in place."""
        months = pd.DatetimeIndex(c["months"])
        T = len(months)
        subs = (1, 2, 3, 4)
        th, th_list = c["th"], list(c["th_list"])
        gmax_t, gmin_t = [np.array(x, float) for x in c["gmax_t"]], [np.array(x, float) for x in c["gmin_t"]]
        L, N, BAT = c["L"], c["N"].copy(), c["BAT"].copy()
        ree_sub = np.array(c["ree_sub"])
        th_sub = np.array([int(th.at[j, "submarket"]) for j in th_list])

        # ---- supply in model units, deck-based (no generic additions yet). ENERGY basis: hydro = min(GHmax, mean ENA x
        # usable share) - the energy it can deliver on average, so a growing load cannot be "covered" by hydro capacity it
        # could never fill; thermal availability; non-dispatchable average MW. Batteries move energy, they add none: they
        # are sized beside the other additions (below), not counted as supply.
        usable_ovr = self._ov("hydro_usable_share")
        try:
            ut = c["unuse_tab"]
            u_der = 1.0 - float(ut["residual"].sum().sum() / ut["ENA"].sum().sum())
            u_src = (f"1 - unusable inflow (ONS ENA less hydro generation and storage change, sheet 'Unusable inflow') / ENA over "
                     f"{len(ut)} months of ONS history")
            u_st = "DERIVED"
        except Exception:                                   # table layout unexpected: fall back to an assumption
            u_der, u_src, u_st = 0.85, "no unusable-inflow table: 0.85", "ASSUMPTION"
        usable = usable_ovr if usable_ovr is not None else u_der
        self._row("usable share of mean hydro inflow energy (ENA)", None, round(usable, 4), "of mean ENA",
                  "OVERRIDE" if usable_ovr is not None else u_st, u_src)
        ena_sub = {k: float(np.sum(np.array(c["ena_mean"])[ree_sub == k])) for k in subs}
        hyd = np.array([[c["ghmax"][t][ree_sub == k].sum() for k in subs] for t in range(T)])
        hyd_energy = np.minimum(hyd, np.array([[ena_sub[k] * usable for k in subs]] * T))
        self.hyd_energy = hyd_energy
        thm = np.array([[gmax_t[t][th_sub == k].sum() for k in subs] for t in range(T)])
        nd = N.loc[months, list(subs)].values
        supply = pd.DataFrame(hyd_energy + thm + nd, index=months, columns=list(subs))
        load = L.loc[months, list(subs)]
        y35 = months.year == 2035
        if not y35.any():
            raise ValueError("long_horizon: the horizon does not include 2035")

        # ---- cover ratio at 2035 and the trend load beyond it
        cover, lbar = {}, pd.DataFrame(index=months, columns=list(subs), dtype=float)
        for k in subs:
            s35, l35 = float(supply.loc[y35, k].mean()), float(load.loc[y35, k].mean())
            ovr = self._ov("cover_ratio", k)
            cover[k] = ovr if ovr is not None else s35 / l35
            self._row("supply / load cover ratio held (2035 mean)", k, round(cover[k], 4), "MW supply per MW load",
                      "OVERRIDE" if ovr is not None else "DERIVED",
                      f"2035 mean of hydro energy (min of GHmax and mean ENA x usable share) + thermal availability + non-dispatchable MWmed ({s35:,.0f}) "
                      f"over load ({l35:,.0f} MWmed), this scenario's 2035 system")
            yf = (months.year - 2035) + (months.month - 6.5) / 12.0
            lbar[k] = np.where(months > LAST_PLAN, l35 * (1.0 + self.g[k]) ** yf, l35)
        scale = {}
        for k in subs:
            ovr = self._ov("margin_scale", k)
            scale[k] = 1.0 if ovr is None else ovr
            self._row("margin scale on the needed additions", k, scale[k], "x", "OVERRIDE" if ovr is not None else "ASSUMPTION",
                      "1.0 = hold the 2035 cover ratio exactly; >1 adds margin")
        # transmission is held, so an importing submarket (cover < 1) must not let its imports grow with its load: its
        # additions follow at least its own load growth (applied ratio = max(cover, floor)); exporters keep their ratio
        need = {}
        for k in subs:
            ovr = self._ov("cover_floor", k)
            floor = 1.0 if ovr is None else ovr
            applied = max(cover[k], floor)
            if applied > cover[k]:
                self._row("additions per MW of load growth (applied ratio)", k, round(applied, 4), "MW per MW",
                          "OVERRIDE" if ovr is not None else "ASSUMPTION",
                          f"cover ratio {cover[k]:.3f} < floor {floor:.2f}: this submarket imports and interchange limits are held, "
                          "so its supply grows at least as fast as its load (imports stay at the 2035 level)")
            l35 = float(load.loc[y35, k].mean())
            need[k] = float(supply.loc[y35, k].mean()) + applied * scale[k] * (lbar[k] - l35)
        need = pd.DataFrame(need, index=months)
        base = supply.rolling(12, center=True, min_periods=1).mean()
        gap = (need - base).clip(lower=0.0)
        gap[months <= LAST_PLAN] = 0.0
        gap = gap.cummax()
        self.gap = gap

        # ---- mix of the PDE 2035 reference scenario's 2030 -> 2035 additions, by submarket (model units)
        add = self._derive_mix(c, months)
        mix = {}
        batt_ratio = {}
        for k in subs:
            tot = sum(add[i][k] for i in ITEMS if i != "battery")
            sh = {}
            for i in ITEMS:
                if i == "battery":
                    continue
                ovr = self._ov(f"mix_{i}", k)
                sh[i] = ovr if ovr is not None else (add[i][k] / tot if tot > 0 else 0.0)
            s_ = sum(sh.values())
            sh = {i: v / s_ for i, v in sh.items()} if s_ > 0 else sh
            ovr = self._ov("battery_per_mw_added", k)
            batt_ratio[k] = ovr if ovr is not None else (add["battery"][k] / tot if tot > 0 else 0.0)
            sh["battery"] = batt_ratio[k]
            mix[k] = sh
            for i in ITEMS:
                if i == "battery":
                    continue
                ovr = self._ov(f"mix_{i}", k)
                self._row(f"mix of additions: {ITEM_LABEL[i]}", k, round(sh[i], 4), "share of added energy supply (model units)",
                          "OVERRIDE" if ovr is not None else "DERIVED",
                          f"PDE 2035 reference scenario {RATE_FROM}->{RATE_TO} additions in this submarket: {add[i][k]:,.0f} "
                          + ("MW" if i in ("gas", "rd") else "MWmed") + "; renormalised over the six non-battery items")
            self._row("battery power added per MW of other additions", k, round(batt_ratio[k], 4), "MW per MW",
                      "OVERRIDE" if ovr is not None else "DERIVED",
                      f"PDE 2035 dashboard battery GW {RATE_FROM}->{RATE_TO} split by load share ({add['battery'][k]:,.0f} MW; 4 h, 85% round trip, the model's BAT) "
                      f"over this submarket's other additions ({tot:,.0f}); batteries add no energy so they do not count as supply")
        self.mix = mix

        # ---- higher-renewables case (--high-re on): gas share moved to wind / solar, centralised RE lifted to the PNE 2050 level
        extra_nd = {i: pd.DataFrame(0.0, index=months, columns=list(subs)) for i in ITEMS_ND}
        extra_bat = pd.DataFrame(0.0, index=months, columns=list(subs))
        if self.hre is not None:
            extra_nd, extra_bat = self._high_re(c, months, gap, mix, add, batt_ratio)
        # ---- non-dispatchable additions: net load and N
        SHP = c["SHP"]
        ext_nd = {i: pd.DataFrame(0.0, index=months, columns=list(subs)) for i in ITEMS_ND}
        net_b = c["net_b"]
        for t, m in enumerate(months):
            for i in ITEMS_ND:
                for k in subs:
                    mw = float(gap.at[m, k] * mix[k][i] + extra_nd[i].at[m, k])
                    if mw <= 0:
                        continue
                    ext_nd[i].at[m, k] = mw
                    net_b[t][k - 1] = net_b[t][k - 1] - mw * SHP[(m, k, i)]
                    N.at[m, k] = N.at[m, k] + mw
        # ---- batteries
        ext_bat = pd.DataFrame({k: gap[k] * mix[k]["battery"] for k in subs}, index=months) + extra_bat
        BAT.loc[months, list(subs)] = BAT.loc[months, list(subs)].values + ext_bat.values
        # ---- generic thermal plants (one gas, one demand-response plant per submarket)
        th_rows, ext_th = [], {}
        for kind, label in (("gas", "Generic gas"), ("rd", "Generic demand response")):
            for k in subs:
                if all(gap[k] * mix[k][kind] <= 0):
                    continue
                cvu, cvu_src = self._thermal_param(f"{kind}_cvu", k, c)
                infl, infl_src = self._thermal_param(f"{kind}_inflexible_share", k, c)
                key = f"EXT-{kind.upper()}-{SUBS[k]}"
                av = (gap[k] * mix[k][kind]).values
                th_rows.append(dict(plant=key, name=f"{label} {SUBS[k]} (2036-2050 extension)", submarket=k, status="NE",
                                    mw_installed=float(av.max()), mw_avail=float(av.max()), cvu=float(cvu),
                                    fuel="GAS" if kind == "gas" else "RD", cvu_source="long-horizon extension: " + cvu_src,
                                    start=pd.Timestamp("2036-01-01")))
                ext_th[key] = av
                self._row(f"{label.lower()} CVU", k, round(float(cvu), 2), "R$/MWh",
                          "OVERRIDE" if self._ov(f"{kind}_cvu", k) is not None else "DERIVED", cvu_src)
                self._row(f"{label.lower()} inflexible (minimum) share", k, round(float(infl), 3), "of availability",
                          "OVERRIDE" if self._ov(f"{kind}_inflexible_share", k) is not None else "DERIVED", infl_src)
                th_list.append(key)
                gmax_t = [np.append(g_, av[t]) for t, g_ in enumerate(gmax_t)]
                gmin_t = [np.append(g_, infl * av[t]) for t, g_ in enumerate(gmin_t)]
        if th_rows:
            th = pd.concat([th, pd.DataFrame(th_rows).set_index("plant")])
        self.ext_nd, self.ext_bat, self.ext_th = ext_nd, ext_bat, ext_th
        self.supply_base, self.base_roll, self.need = supply, base, need

        # ---- retirements already inside the decks' schedules (availability that falls after Dec 2035)
        late = months > LAST_PLAN
        ret = []
        if late.any():
            i35 = int(np.where(months == LAST_PLAN)[0][0]) if (months == LAST_PLAN).any() else int(np.where(~late)[0][-1])
            for j, jj in enumerate(c["th_list"]):
                a35, aend = float(gmax_t[i35][j]), float(gmax_t[-1][j])
                if aend < a35 - 1e-6:
                    first = next(m for t, m in enumerate(months) if m > LAST_PLAN and gmax_t[t][j] < a35 - 1e-6)
                    ret.append(dict(plant=jj, name=str(th.at[jj, "name"]), submarket=SUBS[int(th.at[jj, "submarket"])],
                                    fall_from=first.date().isoformat(), MW_dec2035=round(a35, 1), MW_last_month=round(aend, 1)))
        self.retire = pd.DataFrame(ret)
        self._row("thermal retirements 2036-2050", None, len(self.retire), "plants with falling availability", "SOURCED",
                  "the decks' dated schedules (expt.dat / expt.d35 end dates, manutt.dat), evaluated month by month; generic plants never retire (ASSUMPTION)")
        self._row("transmission and group limits", None, "held", "-", "ASSUMPTION",
                  "interchange and agrint group limits stay at their last deck values")
        self._row("generic hydro additions", None, 0, "MW", "ASSUMPTION",
                  "none: the dashboard's hydro growth is power-only (no energy, no plant list); the decks' own new hydro plants enter by their dates")
        self._table(c, months, th, th_list, gmax_t, hyd, nd, BAT)
        return th, th_list, gmax_t, gmin_t, BAT, N

    def _high_re(self, c, months, gap, mix, add, batt_ratio):
        """--high-re on, 2036-2050. Moves the base mix's gas share to wind and centralised solar IN PLACE (mix), then adds the extra
        centralised wind / solar / biomass (and batteries) that lift installed centralised non-hydro RE on a straight line from the
        2035 PDE capacity to the PNE 2050 level. Returns (extra_nd, extra_bat). Rows go to hre.rows (sheet 'High RE case')."""
        import high_re as hr
        hre, subs = self.hre, (1, 2, 3, 4)
        cap = hre.cap if hre.cap is not None else hr.dash_capacity_gw()
        hre.cap = cap
        cf = hr.capacity_factors(cap)
        hre.cap_cf = cf
        for it in hr.C_ITEMS + ("mmgd",):
            hre.row("2036-2050", f"capacity factor of {it} (2035 dashboard generation / capacity)", 2035, "SIN", round(cf[it], 4),
                    "MWmed per MW", "DERIVED", hr.SRC_DASH + " 'Geracao eletrica' and 'Capacidade instalada total', 2035")
        # 1. no new gas: its share goes to wind and centralised solar in proportion to their base shares
        bpg = self._ov("high_re_battery_per_gas_mw")
        bpg_v = 1.0 if bpg is None else bpg
        hre.row("2036-2050", "battery power added per MW of generic gas the base mix would have added", 2036, "all", bpg_v, "MW per MW",
                "OVERRIDE" if bpg is not None else "ASSUMPTION",
                "firm-capacity replacement of the avoided generic gas by 4 h batteries (the model's BAT); editable (long_horizon_assumptions.csv high_re_battery_per_gas_mw)")
        gas_avoided = {}
        for k in subs:
            g = mix[k]["gas"]
            gas_avoided[k] = gap[k] * g
            tw = mix[k]["wind"] + mix[k]["solar"]
            if tw > 0:
                mix[k]["wind"] += g * mix[k]["wind"] / tw
                mix[k]["solar"] += g * mix[k]["solar"] / tw
            else:
                mix[k]["solar"] += g
            mix[k]["gas"] = 0.0
            hre.row("2036-2050", "base-mix gas share moved to wind and centralised solar (new gas = 0, new coal = 0)", "2036-2050", hr.SUBS[k],
                    round(g, 4), "share of added energy supply", "DERIVED",
                    "PDE 2035 reference 2031-35 additions (see 'Assumptions 2036-2050'); the shifted shares are wind "
                    f"{mix[k]['wind']:.4f}, solar {mix[k]['solar']:.4f}; the case rule 'no new gas or coal' is the owner's")
        # 2. centralised non-hydro RE on a straight line to the PNE 2050 level
        target, base35 = hre.target_gw(months)
        gap_inst = sum(gap[k] * mix[k][i] / (cf[i] * 1000.0) for k in subs for i in hr.C_ITEMS)
        extra_gw = (target - base35 - gap_inst).clip(lower=0.0)      # total (cover additions + extra) = max(line, cover additions): never falls
        extra_gw[months <= LAST_PLAN] = 0.0
        inc = {i: float(cap.at[2035, i] - cap.at[2030, i]) for i in hr.C_ITEMS}
        tot = sum(inc.values())
        ish = {i: inc[i] / tot for i in hr.C_ITEMS}
        for i in hr.C_ITEMS:
            hre.row("2036-2050", f"split of the extra centralised RE: {i}", "2036-2050", "SIN", round(ish[i], 4), "share of installed GW", "DERIVED",
                    hr.SRC_DASH + f" 'Capacidade instalada total' 2030->2035 additions ({inc[i]:.2f} of {tot:.2f} GW)")
        extra_nd = {i: pd.DataFrame(0.0, index=months, columns=list(subs)) for i in ITEMS_ND}
        extra_bat = pd.DataFrame(0.0, index=months, columns=list(subs))
        for i in hr.C_ITEMS:
            for k in subs:
                tk = sum(add[i][kk] for kk in subs)
                sk = add[i][k] / tk if tk > 0 else 0.25
                extra_nd[i][k] = extra_gw * 1000.0 * ish[i] * sk * cf[i]
                hre.row("2036-2050", f"submarket split of the extra {i}", "2036-2050", hr.SUBS[k], round(sk, 4), "share", "DERIVED",
                        f"base mix: PDE 2035 reference {RATE_FROM}->{RATE_TO} {i} additions by submarket ({add[i][k]:,.0f} of {tk:,.0f} MWmed)")
        for k in subs:
            extra_bat[k] = sum(extra_nd[i][k] for i in hr.C_ITEMS) * batt_ratio[k] + gas_avoided[k] * bpg_v
        hre.extra_nd = extra_nd
        hre.row("2036-2050", "target: centralised non-hydro renewables (wind + solar + biomass) installed, 2050", 2050, "SIN", hr.TARGET_GW_2050,
                "GW", "SOURCED", hr.SRC_PNE)
        hre.row("2036-2050", "2035 start of the line: centralised wind + solar + biomass installed", 2035, "SIN", round(base35, 2), "GW", "SOURCED",
                hr.SRC_DASH + " 'Capacidade instalada total' 2035 (49.55 + 29.19 + 22.75)")
        for y in range(2036, 2051):
            m = pd.Timestamp(y, 12, 1)
            if m not in months:
                continue
            hre.row("2036-2050", "path of centralised non-hydro RE installed (straight line 2035 -> 2050)", y, "SIN", round(float(target[m]), 1), "GW",
                    "ASSUMPTION", "linear between the 2035 PDE capacity and the 2050 PNE level")
            hre.row("2036-2050", "of which from the cover-ratio additions (gas share moved to wind/solar)", y, "SIN", round(base35 + float(gap_inst[m]), 1), "GW",
                    "DERIVED", "2035 capacity + gap additions / capacity factor")
            hre.row("2036-2050", "extra centralised RE added to reach the line", y, "SIN", round(float(extra_gw[m]), 1), "GW", "DERIVED",
                    "max(0, line - cover-ratio additions); the total never falls because the cover-ratio additions do not")
            hre.row("2036-2050", "extra batteries (power)", y, "SIN", round(float(extra_bat.loc[m].sum()), 0), "MW", "ASSUMPTION",
                    "base battery ratio x extra RE + avoided gas MW x the ratio above")
        return extra_nd, extra_bat

    def _thermal_param(self, name, k, c):
        ovr = self._ov(name, k)
        if ovr is not None:
            return ovr, "override in long_horizon_assumptions.csv"
        return self.thermal_ref[k][name]

    # ------------------------------------------------------------------ mix from the PDE 2035 reference scenario
    def _derive_mix(self, c, months):
        two = pd.DatetimeIndex([pd.Timestamp(RATE_FROM, 12, 1), pd.Timestamp(RATE_TO, 12, 1)])
        gen = ni.pde_generation()
        out = {i: {k: 0.0 for k in (1, 2, 3, 4)} for i in ITEMS}
        keys = {"wind": "Centralizada EÓLICA", "solar": "Centralizada SOLAR", "biomass": "Centralizada BIOMASSA",
                "mmgd": "MMGD SOLAR"}
        for i, key in keys.items():
            d = float(gen[key][RATE_TO] - gen[key][RATE_FROM])
            for k in (1, 2, 3, 4):
                out[i][k] = max(0.0, d * float(c["shares"][i].get(k, 0.0)))
        b = ni.pde_batteries(two, c["load_share"])
        for k in (1, 2, 3, 4):
            out["battery"][k] = max(0.0, float(b.at[two[1], k] - b.at[two[0], k]))
        th = c["th"]
        pmo = th.loc[[j for j in c["th_list"] if not isinstance(j, str)]]
        tab, av, gm = ni.pde_thermals("deck_referencia", pmo.name, two)
        self.thermal_ref = {k: {} for k in (1, 2, 3, 4)}
        if len(tab):
            d_av = av.loc[two[1]] - av.loc[two[0]]
            d_gm = gm.loc[two[1]] - gm.loc[two[0]]
            for kind, fuels in (("gas", ("GAS",)), ("rd", ("RD",))):
                for k in (1, 2, 3, 4):
                    sel = [p_ for p_ in tab.index if tab.at[p_, "fuel"] in fuels and int(tab.at[p_, "submarket"]) == k
                           and d_av[p_] > 1.0]
                    w = np.array([d_av[p_] for p_ in sel])
                    out[kind][k] = float(w.sum())
                    if len(sel):
                        cv = float((w * tab.loc[sel, "cvu"].values).sum() / w.sum())
                        inf = float(np.clip(sum(d_gm[p_] for p_ in sel) / w.sum(), 0, 1))
                        names = ", ".join(str(tab.at[p_, "name"]).strip() for p_ in sel)
                        self.thermal_ref[k][f"{kind}_cvu"] = (cv, f"capacity-weighted CVU of the PDE 2035 reference deck's {RATE_FROM + 1}-{RATE_TO} "
                                                                  f"{kind} additions here (clast.d35: {names})")
                        self.thermal_ref[k][f"{kind}_inflexible_share"] = (inf, f"their minimum generation (expt.d35 GTMIN) / availability, same plants")
        # a submarket with no reference additions of a kind gets the national weighted values, only used if an override mix asks for it
        for kind in ("gas", "rd"):
            allv = [(out[kind][k], self.thermal_ref[k].get(f"{kind}_cvu"), self.thermal_ref[k].get(f"{kind}_inflexible_share"))
                    for k in (1, 2, 3, 4) if self.thermal_ref[k].get(f"{kind}_cvu")]
            for k in (1, 2, 3, 4):
                if not self.thermal_ref[k].get(f"{kind}_cvu") and allv:
                    w = np.array([a[0] for a in allv])
                    self.thermal_ref[k][f"{kind}_cvu"] = (float((w * [a[1][0] for a in allv]).sum() / w.sum()),
                                                          f"no {kind} in this submarket's {RATE_FROM + 1}-{RATE_TO} reference additions: national capacity-weighted CVU")
                    self.thermal_ref[k][f"{kind}_inflexible_share"] = (float((w * [a[2][0] for a in allv]).sum() / w.sum()),
                                                                       "national capacity-weighted")
        self._row("additions used for the mix", None, "see rows 'mix of additions'", "-", "SOURCED",
                  "EPE PDE 2035: dashboard 'Geracao eletrica' and 'Capacidade instalada total' (PDE2035_Painel_de_Resultados_Dados_Abertos.xlsx), "
                  "reference-scenario NEWAVE deck deck_referencia (term/expt/clast .d35); nuclear (Angra 3) and thermal biomass (0.16 GW) not repeated")
        return out

    # ------------------------------------------------------------------ report tables
    def _table(self, c, months, th, th_list, gmax_t, hyd, nd, BAT):
        subs = (1, 2, 3, 4)
        th_sub = np.array([int(th.at[j, "submarket"]) for j in th_list])
        import os as _os
        _cl = ni._nw().Clast.read(_os.path.join(ni.DECK, "clast.dat")).usinas
        _fp = _cl.groupby("codigo_usina").tipo_combustivel.first().str.strip().to_dict()     # PMO plants: deck fuel

        def _fuel(j):
            f = th.at[j, "fuel"] if "fuel" in th.columns else np.nan
            return str(f) if pd.notna(f) else _fp.get(j, "")
        fuel = np.array([_fuel(j) for j in th_list])
        isgas = np.array([("GAS" in f.upper() or "GNL" in f.upper()) for f in fuel])
        isrd = np.array([f.upper() == "RD" for f in fuel])
        isext = np.array([isinstance(j, str) and j.startswith("EXT-") for j in th_list])
        ws = c["WS_detail"]
        cols = {}
        for k in subs:
            tag = {1: "SE", 2: "S", 3: "NE", 4: "N"}[k]
            cols[(k, "load MWmed")] = c["L"].loc[months, k].values
            cols[(k, "hydro maximum generation MW (GHmax, full storage)")] = hyd[:, k - 1]
            cols[(k, "hydro deliverable energy MWmed (min of GHmax and mean ENA x usable)")] = self.hyd_energy[:, k - 1]
            g = np.array([gmax_t[t] for t in range(len(months))])
            cols[(k, "thermal gas, deck MW")] = g[:, (th_sub == k) & isgas & ~isext].sum(axis=1)
            cols[(k, "thermal gas, generic extension MW")] = g[:, (th_sub == k) & isgas & isext].sum(axis=1)
            cols[(k, "demand response (deck) MW")] = g[:, (th_sub == k) & isrd & ~isext].sum(axis=1)
            cols[(k, "demand response, generic extension MW")] = g[:, (th_sub == k) & isrd & isext].sum(axis=1)
            cols[(k, "other thermal (coal, oil, nuclear, biomass...) MW")] = g[:, (th_sub == k) & ~isgas & ~isrd].sum(axis=1)
            wcols = [x for x in ws.columns if x.split("_")[1] == tag]
            for it, pref in (("wind", "EOL"), ("solar", "UFV")):
                park = ws.loc[months, [x for x in wcols if x.startswith(pref)]].sum(axis=1).values
                pde = (c["PDE_DETAIL"].loc[months, it].values * float(c["shares"][it].get(k, 0.0))
                       if it in c["PDE_DETAIL"].columns else 0.0)
                cols[(k, f"{it} MWmed (deck parks + PDE additions)")] = park + pde
                cols[(k, f"{it} MWmed, generic extension")] = self.ext_nd[it][k].values
            pde_m = (c["PDE_DETAIL"].loc[months, "mmgd"].values * float(c["shares"]["mmgd"].get(k, 0.0))
                     if "mmgd" in c["PDE_DETAIL"].columns else 0.0)
            cols[(k, "MMGD MWmed (PDE additions to 2035; deck MMGD is inside 'all non-dispatchable')")] = pde_m
            cols[(k, "MMGD MWmed, generic extension")] = self.ext_nd["mmgd"][k].values
            cols[(k, "biomass (PDE) MWmed, generic extension")] = self.ext_nd["biomass"][k].values
            cols[(k, "all non-dispatchable MWmed (small hydro, biomass, MMGD, wind, solar)")] = nd[:, k - 1] + self.ext_nd_total(k)
            cols[(k, "battery MW")] = BAT.loc[months, k].values
        mon = pd.DataFrame(cols, index=months)
        yr = mon.groupby(mon.index.year).mean().round(0)
        yr.columns = [f"{SUBS[k]} {n}" for k, n in yr.columns]
        yr.index.name = "year (annual mean of months)"
        self.yearly = yr
        self.monthly = mon

    def ext_nd_total(self, k):
        return sum(self.ext_nd[i][k].values for i in ITEMS_ND)

    # ------------------------------------------------------------------ workbook
    def report_sheets(self):
        if not self.active:
            return {}
        a = pd.DataFrame(self.rows)
        a.insert(0, "n", range(1, len(a) + 1))
        a = a.rename(columns={"source": "source / basis"})
        sheets = {"Assumptions 2036-2050": a, "Load and capacity to 2050": self.yearly.reset_index()}
        if len(self.retire):
            sheets["Retirements 2036-2050"] = self.retire
        return sheets

    def note(self):
        if not self.active:
            return ("months after Dec 2035 (when the horizon is extended with --extend-growth off) hold the 2035 system and load "
                    "- no growth is assumed beyond the plan.")
        return ("months after Dec 2035 follow the long-horizon extension (south_america/newave/long_horizon.py): load = the same "
                "month of 2035 x the PDE 2035 2030-35 growth per submarket held flat (ASSUMPTION, EPE's PNE 2050 not reachable), "
                "generic additions holding the 2035 supply / load cover ratio with the mix of the PDE 2035 reference scenario's "
                "2031-35 additions, transmission held; every value and its status on 'Assumptions 2036-2050'.")
