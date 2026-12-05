"""
Fuel groups of the thermal plants of the Brazil NEWAVE-style model, and the coal phase-out switch.

FUEL MAP (SOURCED labels, grouping = the model's own)
  Every plant of th_list is given the deck's own fuel label and a group:
    PMO deck plants (integer deck code)   clast.dat 'TIPO COMB.'  (Gas, Gas Proces, GNL, Nuclear, Carvao, Oleo, Diesel, Biomassa)
    PDE 2035 plants ('PDE<deck>-<code>')  clast.d35 tipo_combustivel of the PDE deck (adds BIOCOMB and RD)
    generic extension plants ('EXT-...')  the label the long-horizon module gives them (GAS, RD)
  Label -> group (GROUP_OF): GAS / GNL / GAS PROCES -> Gas; NUCLEAR -> Nuclear; CARVAO -> Coal; OLEO / DIESEL -> Oil;
  BIOMASSA / BIOCOMB -> Biomass/Other; RD -> Demand response (a plant that is not a fuel: kept apart so it is not hidden
  in Biomass/Other). A label outside the table is NOT guessed: the plant is grouped 'Unmapped' and listed on the map sheet.

COAL PHASE-OUT (--coal-phaseout)
  off (default)   nothing changes.
  dates           south_america/newave/coal_phaseout.csv: deck code, plant name, retirement month, status, source/basis. A plant
                  with a retirement month has gmax = gmin = 0 from that month on; a blank month = no retirement ('TO BE SOURCED').
                  Status must be SOURCED or ASSUMPTION where a month is given.
  all-YYYY[-MM]   every coal plant of the model (deck and PDE) retires at YYYY-01 (or YYYY-MM): an ASSUMPTION scenario.
"""
import os
import re

import numpy as np
import pandas as pd

import newave_inputs as ni

HERE = os.path.dirname(os.path.abspath(__file__))
COAL_CSV = os.environ.get("COAL_PHASEOUT_CSV") or os.path.join(HERE, "coal_phaseout.csv")   # env override: tests with a scratch copy
COAL_COLS = ["deck_code", "plant_name", "retirement_month", "status", "source_basis"]

GROUP_OF = {"GAS": "Gas", "GNL": "Gas", "GAS PROCES": "Gas", "NUCLEAR": "Nuclear", "CARVAO": "Coal", "OLEO": "Oil",
            "DIESEL": "Oil", "BIOMASSA": "Biomass/Other", "BIOCOMB": "Biomass/Other", "RD": "Demand response"}
GROUPS = ["Gas", "Nuclear", "Coal", "Oil", "Biomass/Other", "Demand response", "Unmapped"]


def deck_labels():
    """PMO deck: code -> clast.dat TIPO COMB. label."""
    cl = ni._nw().Clast.read(os.path.join(ni.DECK, "clast.dat")).usinas
    return cl.groupby("codigo_usina").tipo_combustivel.first().str.strip().to_dict()


def label_of(th, j, deck=None):
    deck = deck_labels() if deck is None else deck
    if isinstance(j, str):
        f = th.at[j, "fuel"] if "fuel" in th.columns else np.nan
        return str(f).strip() if pd.notna(f) else ""
    f = th.at[j, "fuel"] if "fuel" in th.columns else np.nan
    return str(f).strip() if pd.notna(f) else deck.get(j, "")


def group_of(label):
    return GROUP_OF.get(str(label).strip().upper(), "Unmapped")


def groups_for(th, th_list):
    """Array of group names aligned with th_list."""
    deck = deck_labels()
    return np.array([group_of(label_of(th, j, deck)) for j in th_list])


def plant_map(th, th_list):
    """Sheet: plant -> deck label -> group, with MW."""
    deck = deck_labels()
    rows = []
    for j in th_list:
        lab = label_of(th, j, deck)
        src = ("clast.dat (PMO deck)" if not isinstance(j, str) else
               "long-horizon generic extension" if str(j).startswith("EXT-") else "PDE 2035 deck clast.d35")
        rows.append({"deck code": j, "plant": str(th.at[j, "name"]), "submarket": int(th.at[j, "submarket"]),
                     "deck fuel label (TIPO COMB.)": lab, "fuel group": group_of(lab),
                     "installed MW": round(float(th.at[j, "mw_installed"]), 1), "available MW (max over months)": round(float(th.at[j, "mw_avail"]), 1),
                     "label source": src})
    df = pd.DataFrame(rows).sort_values(["fuel group", "plant"])
    df = df.set_index("deck code")
    un = df[df["fuel group"] == "Unmapped"]
    return df, ("Unmapped: none" if un.empty else "Unmapped: " + ", ".join(f"{i} {r['plant']} ('{r['deck fuel label (TIPO COMB.)']}')" for i, r in un.iterrows()))


# ------------------------------------------------------------------ coal phase-out
def parse_mode(mode):
    """'off' | 'dates' | 'all-YYYY[-MM]' -> (kind, Timestamp or None)."""
    m = str(mode or "off").strip().lower()
    if m in ("", "off"):
        return "off", None
    if m == "dates":
        return "dates", None
    r = re.fullmatch(r"all-(\d{4})(?:-(\d{2}))?", m)
    if r:
        return "all", pd.Timestamp(int(r.group(1)), int(r.group(2) or 1), 1)
    raise ValueError(f"--coal-phaseout {mode!r}: use off, dates or all-YYYY[-MM]")


def coal_plants(th, th_list):
    deck = deck_labels()
    return [(i, j) for i, j in enumerate(th_list) if group_of(label_of(th, j, deck)) == "Coal"]


def write_template(th, th_list, path=COAL_CSV):
    """The CSV with every coal plant of the model, retirement month blank, status TO BE SOURCED."""
    rows = [dict(deck_code=j, plant_name=str(th.at[j, "name"]), retirement_month="", status="TO BE SOURCED",
                 source_basis="", mw_installed_deck=round(float(th.at[j, "mw_installed"]), 1))
            for _, j in coal_plants(th, th_list)]
    pd.DataFrame(rows).to_csv(path, index=False)
    return pd.DataFrame(rows)


def read_dates(path=COAL_CSV):
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    miss = [c for c in COAL_COLS if c not in df.columns]
    if miss:
        raise ValueError(f"{path}: missing columns {miss}")
    return df


def apply_phaseout(mode, th, th_list, months, gmax_t, gmin_t, csv_path=COAL_CSV):
    """Zero gmax and gmin of the retiring coal plants from their retirement month on (in place on the per-stage arrays).
    Returns the table for the 'Coal phase-out' sheet."""
    kind, when = parse_mode(mode)
    if kind == "off":
        return None
    coal = coal_plants(th, th_list)
    date = {}                                           # th_list column -> (month, status, basis)
    if kind == "all":
        for i, j in coal:
            date[i] = (when, "ASSUMPTION", f"scenario all coal plants retire {when:%Y-%m} (--coal-phaseout {mode})")
    else:
        df = read_dates(csv_path)
        pos = {str(j): i for i, j in enumerate(th_list)}
        coal_i = {i for i, _ in coal}
        for _, r in df.iterrows():
            ret = r["retirement_month"].strip()
            if not ret:
                continue
            st = r["status"].strip().upper()
            if st not in ("SOURCED", "ASSUMPTION"):
                raise ValueError(f"{csv_path}: plant {r['deck_code']} has a retirement month but status {st!r} (SOURCED or ASSUMPTION)")
            if not re.fullmatch(r"\d{4}-\d{2}", ret):
                raise ValueError(f"{csv_path}: plant {r['deck_code']} retirement month {ret!r} is not YYYY-MM")
            i = pos.get(r["deck_code"].strip())
            if i is None:
                print(f"  coal phase-out: deck code {r['deck_code']} ({r['plant_name']}) is not in this scenario's thermal list - skipped", flush=True)
                continue
            if i not in coal_i:
                raise ValueError(f"{csv_path}: deck code {r['deck_code']} is not a coal plant in the model")
            date[i] = (pd.Timestamp(ret + "-01"), st, r["source_basis"].strip())
    rows = []
    for i, j in coal:
        av0 = float(max(g[i] for g in gmax_t))
        if i in date:
            d, st, basis = date[i]
            for t, m in enumerate(months):
                if m >= d:
                    gmax_t[t][i] = 0.0
                    gmin_t[t][i] = 0.0
            rows.append({"deck code": j, "plant": str(th.at[j, "name"]), "submarket": int(th.at[j, "submarket"]),
                         "max available MW before": round(av0, 1), "retires from": f"{d:%Y-%m}", "status": st, "source / basis": basis})
        else:
            rows.append({"deck code": j, "plant": str(th.at[j, "name"]), "submarket": int(th.at[j, "submarket"]),
                         "max available MW before": round(av0, 1), "retires from": "no retirement (date not given)",
                         "status": "TO BE SOURCED" if kind == "dates" else "-", "source / basis": ""})
    tab = pd.DataFrame(rows).set_index("deck code")
    n = int(sum(1 for r in rows if r["retires from"][:2] == "20"))
    print(f"  coal phase-out ({mode}): {n} of {len(rows)} coal plants retire "
          f"({sum(r['max available MW before'] for r in rows if r['retires from'][:2] == '20'):,.0f} MW of {sum(r['max available MW before'] for r in rows):,.0f} MW)", flush=True)
    return tab


# ------------------------------------------------------------------ report tables
def fuel_tables(sim_th, th, th_list, n, months, hours, subs=("SE/CO", "S", "NE", "N"), q=(10, 90)):
    """sim_th: simulated thermal generation (scenarios, stages, plants), average MW per month.
    Returns (monthly: DataFrame months x columns, groups present)."""
    grp = groups_for(th, th_list)
    sub = np.array([int(th.at[j, "submarket"]) for j in th_list])
    present = [g for g in GROUPS if (grp == g).any()]
    cols = {}
    for g in present:
        idx = np.where(grp == g)[0]
        tot = sim_th[:, :n, idx].sum(axis=2, dtype=np.float64)            # scenarios x months
        cols[f"SIN {g} MW"] = tot.mean(axis=0)
        cols[f"SIN {g} P10 MW"] = np.percentile(tot, q[0], axis=0)
        cols[f"SIN {g} P90 MW"] = np.percentile(tot, q[1], axis=0)
        for k, s in enumerate(subs):
            ik = np.where((grp == g) & (sub == k + 1))[0]
            cols[f"{s} {g} MW"] = sim_th[:, :n, ik].sum(axis=2, dtype=np.float64).mean(axis=0) if len(ik) else np.zeros(n)
    df = pd.DataFrame(cols, index=months[:n])
    return df, present
