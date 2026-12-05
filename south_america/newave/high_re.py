"""
HIGHER-RENEWABLES CASE of the Brazil NEWAVE-style model (--high-re on). Default off = nothing changes.

NO complete official high-RE expansion exists (PDE 2035 has one expansion run). The case is BUILT from two official pieces, every
input carrying a status (SOURCED / DERIVED / ASSUMPTION) on the sheet 'High RE case':

  1. TO 2035 - MMGD (distributed solar) 'Superior' trajectory instead of the base (EPE, Caderno MMGD e Baterias, p.10):
       capacity 97.8 GW vs 78.1 GW base in 2035, average generation 15.2 vs 12.1 GWmed (SOURCED). The yearly path is only in a
       chart that could not be extracted, so the gap is interpolated: zero up to 2028, linear to the 2035 value (ASSUMPTION;
       the scenarios differ by the compensation rule that starts in 2029, p.9). Extra MWmed = (15.2 - 12.1) x ramp, added to the
       model's PDE MMGD additions (PDE_DETAIL['mmgd'], the dashboard 'MMGD SOLAR' series) with the model's own MMGD submarket
       shares (deck UFV MMGD, DERIVED) and block shape (deck MMGD block 8), so it enters the net load like any MMGD addition.
       Held flat after 2035 (the dashboard series is also held flat).
  2. 2036-2050 - generic additions (newave/long_horizon.py) shifted away from gas: the base mix's gas share is moved to wind and
       centralised solar in proportion to their base shares (no new gas or coal; demand response and MMGD shares unchanged), AND the
       centralised non-hydro renewables (wind + centralised solar + biomass) are lifted on a straight line from the 2035 PDE capacity
       (dashboard 'Capacidade instalada total': 49.55 + 29.19 + 22.75 = 101.5 GW) to 249 GW in 2050, the PNE 2050 '100% renovavel'
       case, 'Todo Potencial de UHE' (EPE, PNE 2050 report p.87-88, Fig 23; REN NH = biomass, wind, PV of the CENTRALISED system -
       the text says 'sistema centralizado'; MMGD is a separate item of the PNE, Tabela 10, so it is not in the 249 GW).
       Where the cover-ratio additions are below the line, the shortfall is added as extra wind / solar / biomass (installed-GW shares
       of the PDE 2030-35 additions, submarket shares of the base mix; MWmed = GW x the 2035 capacity factor of the dashboard,
       DERIVED); it never reduces the cover-ratio additions. Batteries (the model's BAT, 4 h) are added with the extra RE at the base
       battery ratio, and 1 MW per MW of generic gas the base mix would have added (ASSUMPTION; firm-capacity replacement).
  The coal phase-out stays a separate switch.
"""
import numpy as np
import pandas as pd

import newave_inputs as ni

TARGET_GW_2050 = 249.0                 # PNE 2050 Fig 23, REN NH, 100% renewable, Todo Potencial de UHE
MMGD_SUP_GWMED, MMGD_BASE_GWMED = 15.2, 12.1
MMGD_SUP_GW, MMGD_BASE_GW = 97.8, 78.1
MMGD_DIVERGE_YEAR = 2029               # ramp starts: compensation rule from 2029 (Caderno MMGD p.9)
MMGD_END_YEAR = 2035
CAP_SHEET = "Capacidade instalada total"
CAP_KEYS = {"wind": ("Eólica", "Centralizada"), "solar": ("Solar centralizada", "Centralizada"),
            "biomass": ("Biomassa", "Centralizada"), "mmgd": ("Renováveis (APE+GD)", "MMGD")}
GEN_KEYS = {"wind": "Centralizada EÓLICA", "solar": "Centralizada SOLAR", "biomass": "Centralizada BIOMASSA", "mmgd": "MMGD SOLAR"}
C_ITEMS = ("wind", "solar", "biomass")
SRC_MMGD = "EPE, Caderno MMGD e Baterias (PDE 2035), p.10 (scenario table, Fig projection of installed MMGD capacity)"
SRC_PNE = "EPE PNE 2050 final report, p.87-88 (PDF page 88, printed 75), Fig 23, 100% renovavel, Todo Potencial de UHE (non-hydro renewables = biomass, wind, PV; centralised system)"
SUBS = {1: "SE/CO", 2: "S", 3: "NE", 4: "N"}
SRC_DASH = "EPE PDE 2035 dashboard (PDE2035_Painel_de_Resultados_Dados_Abertos.xlsx)"


def parse(mode):
    m = str(mode or "off").strip().lower()
    if m not in ("off", "on"):
        raise ValueError(f"--high-re {mode!r}: use off or on")
    return m == "on"


def dash_capacity_gw():
    """Dashboard installed capacity (GW) by year for wind, solar (centralised), biomass (centralised), MMGD."""
    import os
    c = pd.read_excel(os.path.join(ni.PDE, "PDE2035_Painel_de_Resultados_Dados_Abertos.xlsx"), sheet_name=CAP_SHEET)
    c.columns = ["y", "t", "s", "v"]
    out = {}
    for it, (t, s) in CAP_KEYS.items():
        out[it] = c[(c.t == t) & (c.s == s)].set_index("y").v.astype(float)
    return pd.DataFrame(out)


def capacity_factors(cap=None):
    """2035 capacity factor of each item = dashboard generation (MWmed) / dashboard capacity (MW). DERIVED."""
    cap = dash_capacity_gw() if cap is None else cap
    gen = ni.pde_generation()
    return {it: float(gen[GEN_KEYS[it]][2035] / (cap.at[2035, it] * 1000.0)) for it in CAP_KEYS}


def mmgd_ramp(year):
    return float(np.clip((year - (MMGD_DIVERGE_YEAR - 1)) / (MMGD_END_YEAR - (MMGD_DIVERGE_YEAR - 1)), 0.0, 1.0))


class HighRE:
    """State of the case: the inputs table rows and the extra series; shared by build() and LongHorizon."""

    def __init__(self, on):
        self.on = bool(on)
        self.rows = []
        self.mmgd_extra = None            # MWmed by month (total)
        self.extra_nd = None              # month x submarket extra RE additions after 2035, by item
        self.cap_cf = None
        self.cap = None
        self.capacity = None

    def row(self, block, item, year, sub, value, unit, status, source):
        self.rows.append({"block": block, "item": item, "year": year, "submarket": sub, "value": value, "unit": unit,
                          "status": status, "source": source})

    # ---------------------------------------------------------------- 1. MMGD Superior to 2035
    def mmgd(self, months, shares_mmgd):
        """Extra MWmed by month (all submarkets) from the Superior trajectory; also logs the inputs."""
        cap = dash_capacity_gw()
        self.cap = cap
        extra_med = (MMGD_SUP_GWMED - MMGD_BASE_GWMED) * 1000.0
        s = pd.Series([extra_med * mmgd_ramp(m.year) for m in months], index=months)
        self.mmgd_extra = s
        self.row("MMGD", "Superior MMGD installed capacity 2035", 2035, "SIN", MMGD_SUP_GW, "GW", "SOURCED", SRC_MMGD)
        self.row("MMGD", "Base (Reference) MMGD installed capacity 2035", 2035, "SIN", MMGD_BASE_GW, "GW", "SOURCED",
                 SRC_MMGD + f"; equals dashboard MMGD {cap.at[2035, 'mmgd']:.1f} GW")
        self.row("MMGD", "Superior MMGD average generation 2035", 2035, "SIN", MMGD_SUP_GWMED, "GWmed", "SOURCED", SRC_MMGD)
        self.row("MMGD", "Base MMGD average generation 2035", 2035, "SIN", MMGD_BASE_GWMED, "GWmed", "SOURCED", SRC_MMGD)
        for y in range(MMGD_DIVERGE_YEAR - 1, MMGD_END_YEAR + 1):
            f = mmgd_ramp(y)
            self.row("MMGD", "ramp of the Superior-minus-Base gap (0 = base, 1 = 2035 gap)", y, "SIN", round(f, 4), "fraction", "ASSUMPTION",
                     f"yearly path only in a chart (not extracted): zero to {MMGD_DIVERGE_YEAR - 1}, linear to 2035 (Superior differs by the "
                     f"compensation rule from {MMGD_DIVERGE_YEAR}, Caderno MMGD p.9); " + SRC_MMGD)
            self.row("MMGD", "extra MMGD installed capacity vs base", y, "SIN", round((MMGD_SUP_GW - MMGD_BASE_GW) * f, 2), "GW", "ASSUMPTION",
                     "(97.8 - 78.1) GW x ramp")
            self.row("MMGD", "extra MMGD average generation vs base (added to the model's PDE MMGD additions)", y, "SIN",
                     round(extra_med * f, 0), "MWmed", "ASSUMPTION", "(15.2 - 12.1) GWmed x ramp; SOURCED end point")
            for k, nm in SUBS.items():
                sh = float(shares_mmgd.get(k, 0.0))
                self.row("MMGD", "extra MMGD average generation by submarket", y, nm, round(extra_med * f * sh, 0), "MWmed", "DERIVED",
                         f"extra x model's MMGD share of the submarket ({sh:.3f}, PMO deck sistema.dat UFV MMGD 2026); monthly profile = deck MMGD block 8")
        return s

    # ---------------------------------------------------------------- 2. 2036-2050 shift
    def target_gw(self, months):
        """Straight line 2035 -> 2050 of centralised non-hydro RE installed GW (index = months)."""
        cap = self.cap if self.cap is not None else dash_capacity_gw()
        b = float(sum(cap.at[2035, i] for i in C_ITEMS))
        f = np.clip(np.array([((m.year - 2035) * 12 + m.month - 12) / 180.0 for m in months]), 0.0, 1.0)
        return pd.Series(b + (TARGET_GW_2050 - b) * f, index=months), b



def capacity_table(meta, p, years=(2030, 2035, 2040, 2045, 2050)):
    """SIN installed capacity by fuel (GW, December of each year): wind, centralised solar, MMGD, biomass from the dashboard (<= 2035)
    plus the model's additions / capacity factor; thermal by fuel group from the model's availability; batteries; hydro = GHmax."""
    import fuel_groups
    cap = dash_capacity_gw()
    cf = capacity_factors(cap)
    months = pd.DatetimeIndex(p["months"])
    lh = meta["long_horizon"]
    grp = fuel_groups.groups_for(meta["th"], meta["th_list"])
    rows = {}
    for y in years:
        m = pd.Timestamp(y, 12, 1)
        if m not in months:
            continue
        t = int(np.where(months == m)[0][0])
        r = {}
        hre = meta.get("high_re")
        for it, nm in (("wind", "Wind (centralised)"), ("solar", "Solar (centralised)"), ("biomass", "Biomass (centralised)"),
                       ("mmgd", "Solar MMGD")):
            c35 = float(cap.at[min(y, 2035), it])
            ext = float(lh.ext_nd[it].loc[m].sum()) if lh.active and it in lh.ext_nd else 0.0
            v = c35 + ext / (cf[it] * 1000.0)
            if it == "mmgd" and hre is not None and hre.mmgd_extra is not None:
                v += (MMGD_SUP_GW - MMGD_BASE_GW) * mmgd_ramp(min(y, MMGD_END_YEAR))      # SOURCED 2035 gap x ramp (capacity basis)
            r[nm] = v
        g = np.asarray(p["ghmax"][t], float)
        r["Hydro (GHmax of the REE model; small hydro not included)"] = float(g.sum()) / 1000.0
        gmax = np.asarray(p["gmax"][t], float)
        for gname in fuel_groups.GROUPS:
            if (grp == gname).any():
                r[f"Thermal {gname}"] = float(gmax[grp == gname].sum()) / 1000.0
        bt = meta["BAT"].loc[m].sum() / 1000.0 if m in meta["BAT"].index else 0.0
        r["Batteries (power)"] = float(bt)
        rows[y] = r
    return pd.DataFrame(rows)
