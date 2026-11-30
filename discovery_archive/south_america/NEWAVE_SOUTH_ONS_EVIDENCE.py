"""ONS open-data evidence for the South spike (one-off; reads ONS parquet files from the NEWAVE_CACHE folder, which
must hold CMO_SEMANAL_<year>, EAR_DIARIO_REE_<year>, BALANCO_<year> (dataset balanco_energia_subsistema_ho,
BALANCO_ENERGIA_SUBSISTEMA_<year>) and INTERCAMBIO_NACIONAL_<year> (intercambio_nacional_ho; 2023 and earlier not
published) for 2020-2026.

Prints (1) monthly ONS weekly CMO SE and S, their gap, and the stored energy of REE SUL and IGUACU (% of EARmax) -
the South REEs sat below the deck's 30% safety curve on 10-16% of days since 2020 and the South CMO still equalled
the Southeast's (more than R$50 apart in 1.4% of weeks); (2) the SE->S hourly flow against the deck's interchange
limit x patamar p.u. for Mar-Jun 2026 (flows exceeded the March and April deck limits in 38-42% / 24% of hours)."""
import os
import sys

import numpy as np
import pandas as pd

D = os.environ["NEWAVE_CACHE"]
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(REPO, "south_america", "newave")]
import newave_inputs as ni  # noqa: E402


def rd(name, years):
    return pd.concat([pd.read_parquet(os.path.join(D, f"{name}_{y}.parquet")) for y in years])


def main():
    c = rd("CMO_SEMANAL", range(2020, 2027))
    c["w"] = pd.to_datetime(c.din_instante)
    c["c"] = pd.to_numeric(c.val_cmomediasemanal.astype(str), errors="coerce")
    c["s"] = c.id_subsistema.astype(str).str.strip()
    t = c.pivot_table(index="w", columns="s", values="c", aggfunc="mean")
    t["S-SE"] = t["S"] - t["SE"]
    a = rd("EAR_DIARIO_REE", range(2020, 2027))
    a["t"] = pd.to_datetime(a.ear_data)
    a["nom"] = a.nom_ree.astype(str).str.strip()
    a["pct"] = pd.to_numeric(a.ear_verif_ree_percentual.astype(str), errors="coerce")
    p = a.pivot_table(index="t", columns="nom", values="pct")
    t["IGUACU%"] = p["IGUACU"].reindex(t.index, method="nearest")
    t["SUL%"] = p["SUL"].reindex(t.index, method="nearest")
    print(t.resample("MS").mean().round(0)[["SE", "S", "S-SE", "IGUACU%", "SUL%"]].to_string())
    print("weeks with |S-SE| > 50:", round((t["S-SE"].abs() > 50).mean(), 3))
    for n, curve in (("SUL", 30), ("IGUACU", 30)):
        print(n, "share of days below the", curve, "% curve:", round((p[n] < curve).mean(), 3))
    # SE->S flow against the deck limit
    sec = ni._patamar_sections()
    d = rd("BALANCO", [2026])
    d = d[d.id_subsistema.str.strip() == "S"].copy()
    d["t"] = pd.to_datetime(d.din_instante)
    d["imp"] = -d.val_intercambio
    for mo, lim in ((3, 8463.0), (4, 9249.0), (5, 10627.0), (6, 10591.0)):   # sistema.dat SE->S limit, 2026
        pu = sec[("flow", 1, 2)][2026][:, mo - 1]
        x = d[d.t.dt.month == mo]
        ratio = x.imp.values / (lim * pu[x.t.dt.hour.values])
        print(f"2026-{mo:02d}: mean flow {x.imp.mean():.0f} MW, hours above the deck limit {np.mean(ratio > 1):.2f}, "
              f"p95 flow/limit {np.quantile(ratio, .95):.2f}")


if __name__ == "__main__":
    main()
