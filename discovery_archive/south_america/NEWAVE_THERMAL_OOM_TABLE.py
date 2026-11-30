"""ONE-OFF quantification: how much thermal generation ONS ran outside the merit order, by month, 2022-2026.

Source: ONS open data `geracao_termica_despacho_2_ho` (hourly, per plant, MWmed, verified generation split by dispatch
reason; monthly files from 2022-01). Monthly mean MW = sum over the month's hourly rows / hours, by reason:
  merit order (incl. the inflexibility embedded in it), pure inflexibility (declared, not in the merit dispatch),
  electrical reason, energy security (CMSE), GFOM, replacement of losses, power reserve, substitution, unit commitment,
  export. 'Out of merit for system reasons' = electrical reason + energy security + GFOM + replacement of losses + power
  reserve (ni.OOM_FIXED); substitution and unit commitment are DESSEM short-term items, export is not Brazilian load.
Also: the deck's own thermal minimum generation (term.dat GTMIN, expt.dat GTMIN) and availability for 2026 beside ONS's
verified inflexibility and ONS's declared operational availability of the non-biomass thermal fleet (disponibilidade_usina_ho).

Usage: NEWAVE_CACHE=<dir> python3 discovery_archive/south_america/NEWAVE_THERMAL_OOM_TABLE.py
Writes discovery_archive/results/newave/thermal_out_of_merit_monthly.csv and thermal_deck_vs_ons_2026.csv.
"""
import os
import sys

import numpy as np
import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "south_america", "newave"))
import newave_inputs as ni  # noqa: E402

CACHE = os.environ.get("NEWAVE_CACHE")
OUT = os.path.join(REPO, "discovery_archive", "results", "newave")
REASONS = {"verifordemmerito": "merit order (incl. embedded inflexibility)", "verifinflexpura": "pure inflexibility",
           "verifrazaoeletrica": "electrical reason", "verifgarantiaenergetica": "energy security (CMSE)",
           "verifgfom": "GFOM", "verifreposicaoperdas": "replacement of losses", "verifreservapotencia": "power reserve",
           "verifgsub": "substitution", "verifunitcommitment": "unit commitment", "verifexportacao": "export",
           "verifinflexibilidade": "inflexibility total (declared; part is inside merit order)"}


def main():
    os.makedirs(OUT, exist_ok=True)
    rows = []
    for y in range(2022, 2027):
        for m in range(1, 13):
            if (y, m) > (2026, 10):
                break
            d = ni.ons_dispatch_month(y, m, CACHE)
            if d is None:
                continue
            cols = ["val_verifgeracao"] + ["val_" + c for c in REASONS]
            for c in cols:
                d[c] = pd.to_numeric(d[c].astype(str), errors="coerce").fillna(0.0)
            hrs = d.din_instante.nunique()
            s = d[cols].sum() / hrs
            r = {"month": f"{y}-{m:02d}", "ONS verified thermal generation MW": s["val_verifgeracao"]}
            r.update({REASONS[c[4:]] + " MW": s[c] for c in cols[1:]})
            r["out of merit for system reasons MW"] = sum(s["val_" + c] for c in ni.OOM_FIXED)
            r["share of thermal generation %"] = 100 * r["out of merit for system reasons MW"] / s["val_verifgeracao"]
            r["thermal generation excl. export MW"] = s["val_verifgeracao"] - s["val_verifexportacao"]
            rows.append(r)
            print(r["month"], round(r["out of merit for system reasons MW"]), round(s["val_verifgeracao"]), flush=True)
    pd.DataFrame(rows).round(1).to_csv(os.path.join(OUT, "thermal_out_of_merit_monthly.csv"), index=False)

    # deck vs ONS, 2026
    th, _ = ni.thermals(CACHE)
    months = ni.model_months(pd.Timestamp("2026-03-01"), 8)
    av, gm, info = ni.deck_thermal_schedules(th, months)
    rows = []
    for m in months:
        d = ni.ons_parquet("disponibilidade_usina_ho", f"DISPONIBILIDADE_USINA_{m:%Y_%m}", CACHE)
        d = d[d.id_tipousina.isin(["UTE", "UTN"])]
        fuel = d.nom_tipocombustivel.str.lower()
        ex = d[~fuel.str.contains("biomassa|resíduo", regex=True)]
        nh = ex.din_instante.nunique()
        o = [r for r in rows]
        rows.append({"month": f"{m:%Y-%m}",
                     "ONS declared operational availability, non-biomass thermal MW": ex.val_dispoperacional.sum() / nh,
                     "ONS installed non-biomass thermal MW": ex.val_potenciainstalada.sum() / nh,
                     "deck plants installed MW (term.dat)": th.mw_installed.sum(),
                     "deck availability, term.dat base only MW": th.mw_avail.sum(),
                     "deck availability with expt.dat + manutt.dat MW": av.loc[m].sum(),
                     "deck GTMIN, term.dat columns MW": sum(th.at[j, f"gmin_{m.month}"] for j in th.index),
                     "deck GTMIN with expt.dat MW": gm.loc[m].sum()})
    t = pd.DataFrame(rows)
    ons = pd.read_csv(os.path.join(OUT, "thermal_out_of_merit_monthly.csv")).set_index("month")
    t["ONS verified inflexibility MW"] = [ons.at[m, "inflexibility total (declared; part is inside merit order) MW"] for m in t.month]
    t.round(0).to_csv(os.path.join(OUT, "thermal_deck_vs_ons_2026.csv"), index=False)
    print(t.round(0).to_string(index=False))


if __name__ == "__main__":
    main()
