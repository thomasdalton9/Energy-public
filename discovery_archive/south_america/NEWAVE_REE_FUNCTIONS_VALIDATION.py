"""ONE-OFF validation of the NEWAVE REE storage functions (south_america/newave/ree_energy.py) against ONS data.

Nothing here feeds the model. It compares, for 2021 on:
  A  plant by plant (ONS dados_hidrologicos_di, daily; cod_usina = deck plant code): the deck's volume-level
     polynomial against ONS's observed forebay level at the observed useful volume, the deck's gross head against the
     observed forebay - tailrace, and for large reservoir plants the observed MW per m3/s turbined (ONS generation by
     plant / turbined flow) and the highest daily output against the deck's productivity and maximum power at the
     observed volume;
  B  per REE: the controllable-energy correction computed with every reservoir at its OBSERVED volume against the
     model's parabola at the REE's observed stored energy (tests parallel operation + the three-point parabola);
  C  per subsystem: observed hydro generation (monthly mean and highest day of the month) against stored energy and
     the model's GHmax at that storage; the model's minimum-outflow energy against the lowest observed month;
  D  SIN energy: ENA - generation - change in storage (what never became energy) against what the functions remove at
     the observed inflow and storage.
Usage: NEWAVE_CACHE=<folder> python3 discovery_archive/south_america/NEWAVE_REE_FUNCTIONS_VALIDATION.py
Prints tables (and writes them to discovery_archive/results/newave_ree_functions/ when --save is given).
"""
import os
import sys
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "south_america", "newave"))
import newave_inputs as ni  # noqa: E402
import ree_energy as re_  # noqa: E402

CACHE = os.environ.get("NEWAVE_CACHE")
BYPLANT = os.path.join(REPO, "output", "Data and Chart Outputs", "brazil_power_generation_by_plant.xlsx")
YEARS = range(2021, 2027)
# ONS generation-by-plant key -> deck plant code (large reservoir plants, matched by name by hand)
GEN_KEY = {"PATU": 275, "MGUSFU": 6, "GOUSSM": 251, "BAUSB": 169, "MGTMAR": 156, "MGUSIM": 31, "MGNPON": 25,
           "SPILS": 34, "PRGBM": 74, "SPCPV": 61, "SPAGV": 18, "MGUSMR": 17, "PEULG": 172, "MGUSMM": 7}
pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 60)
pd.set_option("display.max_rows", 400)


def hydro_daily():
    fr = [ni.ons_parquet("dados_hidrologicos_di", f"DADOS_HIDROLOGICOS_RES_{y}", CACHE) for y in YEARS]
    d = pd.concat([f for f in fr if f is not None])
    d["day"] = pd.to_datetime(d.din_instante)
    for c in ("val_nivelmontante", "val_niveljusante", "val_volumeutilcon", "val_vazaoturbinada", "val_vazaovertida"):
        d[c] = pd.to_numeric(d[c].astype(str), errors="coerce")
    d["cod_usina"] = pd.to_numeric(d.cod_usina.astype(str), errors="coerce")
    return d.dropna(subset=["cod_usina"]).astype({"cod_usina": int})


def main():
    save = "--save" in sys.argv
    out = {}
    P = re_.plant_data()
    ree = ni.ree_table()
    rees = list(ree.index)
    NWF = ni.ree_storage_functions(rees)
    hd = hydro_daily()

    # ---------------- A1/A2 levels and heads, every monthly-regulation reservoir with ONS data
    rows = []
    for i, p in P.items():
        if not p["reservoir"] or p["rho_esp"] <= 0:
            continue
        g = hd[(hd.cod_usina == i) & hd.val_volumeutilcon.between(0, 100) & hd.val_nivelmontante.notna()]
        if len(g) < 200:
            continue
        x = g.val_volumeutilcon.values / 100
        lvl = re_._poly(p["vc"], p["vmin"] + x * p["vutil"])
        e = lvl - g.val_nivelmontante.values
        r = dict(plant=i, name=p["name"], ree=p["ree"], days=len(g), vol_p5=round(float(np.percentile(x, 5)) * 100, 1),
                 vol_p95=round(float(np.percentile(x, 95)) * 100, 1), level_bias_m=round(float(e.mean()), 2),
                 level_mae_m=round(float(np.abs(e).mean()), 2), level_range_m=round(float(np.ptp(g.val_nivelmontante)), 1))
        gj = g[g.val_niveljusante.notna() & (g.val_niveljusante > 0)]
        if len(gj) > 100:
            m = gj.day.dt.month.values
            deck = re_._poly(p["vc"], p["vmin"] + gj.val_volumeutilcon.values / 100 * p["vutil"]) - p["cfuga"][m - 1]
            obs = (gj.val_nivelmontante - gj.val_niveljusante).values
            r.update(gross_head_obs_m=round(float(obs.mean()), 1), gross_head_deck_m=round(float(deck.mean()), 1),
                     head_ratio=round(float(deck.mean() / obs.mean()), 4),
                     head_corr=round(float(np.corrcoef(deck, obs)[0, 1]), 3) if np.ptp(obs) > 0.5 else np.nan)
        rows.append(r)
    A = pd.DataFrame(rows).set_index("plant")
    out["A_levels_heads"] = A
    print("\nA1/A2  deck volume-level polynomial and gross head vs ONS observed (daily, 2021 on)")
    print(f"  reservoirs: {len(A)}; level error: median of plant mean-abs-errors {A.level_mae_m.median():.2f} m, "
          f"90th percentile {A.level_mae_m.quantile(0.9):.2f} m (median observed level range {A.level_range_m.median():.1f} m)")
    hr = A.head_ratio.dropna()
    print(f"  gross head deck / observed: median {hr.median():.4f}, 10-90th percentile {hr.quantile(0.1):.4f}-"
          f"{hr.quantile(0.9):.4f} ({len(hr)} plants); median correlation {A.head_corr.median():.3f}")
    print(A.sort_values("level_mae_m", ascending=False).head(8).to_string())

    # ---------------- A3 observed productivity and maximum output, large reservoir plants
    daily = pd.read_excel(BYPLANT, sheet_name="Daily", index_col=0)
    daily.index = pd.to_datetime(daily.index)
    rows = []
    for key, i in GEN_KEY.items():
        if key not in daily.columns or i not in P:
            continue
        p = P[i]
        g = hd[hd.cod_usina == i].set_index("day")
        j = pd.concat([daily[key].rename("mwh"), g[["val_volumeutilcon", "val_vazaoturbinada"]]], axis=1,
                      join="inner").dropna()
        j["mw"] = j.mwh / 24
        j["x"] = j.val_volumeutilcon / 100
        ok = j[(j.val_vazaoturbinada > 0.2 * p["qmax"]) & j.x.between(0, 1) & (j.mw > 0)]
        if len(ok) < 100:
            continue
        obs = ok.mw / ok.val_vazaoturbinada
        deck = np.array([re_.productivity(p, np.array([xx]), mm)[0] for xx, mm in zip(ok.x.values, ok.index.month)])
        lo, hi = ok.x < ok.x.quantile(0.25), ok.x > ok.x.quantile(0.75)
        r = dict(plant=i, name=p["name"], days=len(ok), vol_low_q=round(float(ok.x[lo].mean()) * 100, 0),
                 vol_high_q=round(float(ok.x[hi].mean()) * 100, 0),
                 prod_obs_low=round(float(obs[lo].median()), 4), prod_deck_low=round(float(np.median(deck[lo.values])), 4),
                 prod_obs_high=round(float(obs[hi].median()), 4), prod_deck_high=round(float(np.median(deck[hi.values])), 4))
        r["obs low/high"] = round(r["prod_obs_low"] / r["prod_obs_high"], 3)
        r["deck low/high"] = round(r["prod_deck_low"] / r["prod_deck_high"], 3)
        r["deck/obs (all days)"] = round(float(np.median(deck / obs.values)), 3)
        # highest daily output by storage tercile vs the deck's maximum power (before forced/planned outage rates)
        jj = j[j.x.between(0, 1)]
        for lab, sel in (("low", jj.x < jj.x.quantile(1 / 3)), ("high", jj.x > jj.x.quantile(2 / 3))):
            xm = float(jj.x[sel].mean())
            r[f"max day MW {lab}"] = round(float(jj.mw[sel].quantile(0.995)), 0)
            r[f"deck max MW {lab}"] = round(float(re_.max_power(p, np.array([xm]), 6)[0] / p["avail"]), 0)
        rows.append(r)
    A3 = pd.DataFrame(rows).set_index("plant")
    out["A_productivity_maxpower"] = A3
    print("\nA3  observed MW per m3/s turbined and highest daily output vs deck, lowest / highest storage quartile")
    print(A3.to_string())

    # ---------------- B  FC with every reservoir at its observed volume vs the parabola at the REE's stored energy
    inc = re_.incremental_flows(P)
    vol = hd[hd.val_volumeutilcon.between(0, 100)].pivot_table(index="day", columns="cod_usina",
                                                               values="val_volumeutilcon", aggfunc="mean") / 100
    vol_start = vol.resample("MS").first()
    fr = [ni.ons_parquet("ear_ree_di", f"EAR_DIARIO_REE_{y}", CACHE) for y in YEARS]
    e = pd.concat([f for f in fr if f is not None])
    e["day"] = pd.to_datetime(e.ear_data)
    e["frac"] = ni._num(e.ear_verif_ree_mwmes) / np.maximum(ni._num(e.ear_max_ree), 1e-9)
    efrac = e.pivot_table(index="day", columns="nom_ree", values="frac", aggfunc="mean").resample("MS").first()
    rows = []
    posto_real = {p["posto"]: i for i, p in P.items() if p["rho_esp"] > 0}       # fictitious plants -> the real one
    for t in vol_start.index:
        m = t.month
        xs = {}
        for i, p in P.items():
            src = i if i in vol_start.columns else posto_real.get(p["posto"])
            v = vol_start.at[t, src] if src in vol_start.columns else np.nan
            xs[i] = float(v) if pd.notna(v) else np.nan
        rho = {i: (float(re_.productivity(p, np.array([xs[i] if p["reservoir"] and np.isfinite(xs[i]) else 0.65]), m)[0]))
               for i, p in P.items()}
        rho65 = {i: float(re_.productivity(p, np.array([0.65]), m)[0]) for i, p in P.items()}
        for ri, r in enumerate(rees):
            num = den = 0.0
            miss = False
            for i, p in P.items():
                if p["ree"] != r or not p["reservoir"] or i not in inc.columns:
                    continue
                q = max(float(inc.loc[inc.index.month == m, i].mean()), 0.0)
                ch = re_.chain(P, i)
                miss = miss or any(P[j]["reservoir"] and not np.isfinite(xs[j]) for j in ch)
                num += q * sum(rho[j] for j in ch)
                den += q * sum(rho65[j] for j in ch)
            n = ni.REE_ONS[r]
            if den <= 0 or n not in efrac.columns or t not in efrac.index or pd.isna(efrac.at[t, n]):
                continue
            ee = float(np.clip(efrac.at[t, n], 0, 1))
            c = NWF["fc"][m][ri]
            rows.append(dict(month=t, ree=n, ear_frac=ee, fc_observed_volumes=num / den,
                             fc_model=c[0] + c[1] * ee + c[2] * ee * ee, reservoir_without_data=miss))
    B = pd.DataFrame(rows)
    B["diff"] = B.fc_model - B.fc_observed_volumes
    Bs = B.groupby("ree").agg(months=("diff", "size"), ear_min=("ear_frac", "min"), ear_max=("ear_frac", "max"),
                              fc_obs_min=("fc_observed_volumes", "min"), fc_obs_max=("fc_observed_volumes", "max"),
                              fc_model_min=("fc_model", "min"), fc_model_max=("fc_model", "max"),
                              mean_diff=("diff", "mean"), mean_abs_diff=("diff", lambda v: v.abs().mean()),
                              max_abs_diff=("diff", lambda v: v.abs().max()),
                              corr=("diff", lambda v: np.nan)).round(4)
    for n in Bs.index:
        g = B[B.ree == n]
        Bs.at[n, "corr"] = round(float(np.corrcoef(g.fc_model, g.fc_observed_volumes)[0, 1]), 3) \
            if g.fc_model.std() > 1e-6 and g.fc_observed_volumes.std() > 1e-6 else np.nan
    out["B_fc_observed_vs_model"] = Bs
    out["B_fc_monthly"] = B.set_index("month")
    print("\nB  FC with each reservoir at its observed volume (ONS, first day of month) vs model parabola at REE EAR %")
    print(Bs.to_string())

    # ---------------- C  subsystem: observed hydro generation vs stored energy and model GHmax / EVMIN
    pl = pd.read_excel(BYPLANT, sheet_name="Plants").set_index("plant_key")
    ks = [k for k in daily.columns if not str(k).startswith("NAME:") and pl.fuel.get(k) == "Hydro"]
    sub_of_key = pl.id_subsistema.reindex(ks)
    gen_d = (daily[ks] / 24).T.groupby(sub_of_key).sum(min_count=1).T
    gen_d["SIN"] = gen_d.sum(axis=1)
    sub_code = {"SE": 1, "S": 2, "NE": 3, "N": 4}
    ear_sub = {}
    for s_, k in sub_code.items():
        names = [ni.REE_ONS[r] for r in rees if int(ree.at[r, "submarket"]) == k]
        g = e[e.nom_ree.isin(names)]
        tot = g.groupby("day").apply(lambda v: ni._num(v.ear_verif_ree_mwmes).sum() / ni._num(v.ear_max_ree).sum())
        ear_sub[s_] = tot
    rows = []
    idx = pd.date_range("2021-01-01", gen_d.index.max(), freq="MS")
    for t in idx:
        days = gen_d[(gen_d.index >= t) & (gen_d.index < t + pd.offsets.MonthBegin(1))]
        if len(days) < t.days_in_month:
            continue
        m = t.month
        rec = dict(month=t)
        gh_sin = ev_sin = 0.0
        for s_, k in sub_code.items():
            gh = ev = 0.0
            for ri, r in enumerate(rees):
                if int(ree.at[r, "submarket"]) != k:
                    continue
                n = ni.REE_ONS[r]
                ee = float(np.clip(efrac.at[t, n], 0, 1)) if t in efrac.index and pd.notna(efrac.at[t, n]) else 0.65
                cg, cv = NWF["gh"][m][ri], NWF["evmin"][m][ri]
                gh += cg[0] + cg[1] * ee + cg[2] * ee * ee
                ev += cv[0] + cv[1] * ee + cv[2] * ee * ee
            rec.update({f"{s_} EAR %": round(100 * float(ear_sub[s_].get(t, np.nan)), 1),
                        f"{s_} gen mean": round(float(days[s_].mean()), 0),
                        f"{s_} gen max day": round(float(days[s_].max()), 0), f"{s_} model GHmax": round(gh, 0),
                        f"{s_} model EVMIN": round(ev, 0)})
            gh_sin += gh
            ev_sin += ev
        rec.update({"SIN gen mean": round(float(days["SIN"].mean()), 0), "SIN gen max day": round(float(days["SIN"].max()), 0),
                    "SIN model GHmax": round(gh_sin, 0), "SIN model EVMIN": round(ev_sin, 0)})
        rows.append(rec)
    Cm = pd.DataFrame(rows).set_index("month")
    out["C_subsystem_monthly"] = Cm
    rows = []
    for s_ in list(sub_code) + ["SIN"]:
        ratio = Cm[f"{s_} gen max day"] / Cm[f"{s_} model GHmax"]
        r = {"subsystem": s_, "months": len(Cm), "max of (highest day / model GHmax)": round(float(ratio.max()), 3),
             "months above model GHmax": int((ratio > 1).sum()),
             "lowest monthly generation": float(Cm[f"{s_} gen mean"].min()),
             "model EVMIN that month": float(Cm.loc[Cm[f"{s_} gen mean"].idxmin(), f"{s_} model EVMIN"]),
             "months with generation below model EVMIN": int((Cm[f"{s_} gen mean"] < Cm[f"{s_} model EVMIN"]).sum())}
        if s_ != "SIN":
            lo = Cm[f"{s_} EAR %"] < Cm[f"{s_} EAR %"].quantile(1 / 3)
            hi = Cm[f"{s_} EAR %"] > Cm[f"{s_} EAR %"].quantile(2 / 3)
            r.update({"EAR % low third": round(float(Cm.loc[lo, f"{s_} EAR %"].mean()), 1),
                      "EAR % high third": round(float(Cm.loc[hi, f"{s_} EAR %"].mean()), 1),
                      "highest day, low third": float(Cm.loc[lo, f"{s_} gen max day"].max()),
                      "highest day, high third": float(Cm.loc[hi, f"{s_} gen max day"].max()),
                      "model GHmax, low third": round(float(Cm.loc[lo, f"{s_} model GHmax"].mean()), 0),
                      "model GHmax, high third": round(float(Cm.loc[hi, f"{s_} model GHmax"].mean()), 0),
                      "corr(EAR %, highest day)": round(float(np.corrcoef(Cm[f"{s_} EAR %"], Cm[f"{s_} gen max day"])[0, 1]), 2)})
        rows.append(r)
    Cs = pd.DataFrame(rows).set_index("subsystem")
    out["C_subsystem_summary"] = Cs
    print("\nC  observed hydro generation by ONS subsystem (ONS-dispatched plants, MW) vs model GHmax / EVMIN at the "
          "observed stored energy\n   (plants are grouped by ELECTRICAL subsystem in the ONS data and by REE submarket "
          "in the model: Tocantins and upper Sao Francisco plants differ, so SIN is the clean comparison)")
    print(Cs.T.to_string())

    # ---------------- D  SIN energy not converted vs what the functions remove
    _, tab = ni.unusable_inflow(ree, CACHE, nwf=NWF)
    D = pd.DataFrame({"ENA": tab["ENA"].sum(axis=1), "generation": tab["hydro generation"].sum(axis=1),
                      "change in storage": tab["change in storage"].sum(axis=1),
                      "residual": tab["residual"].sum(axis=1), "modelled": tab["modelled"].sum(axis=1)})
    D["unexplained"] = D.residual - D.modelled
    dry = D[D.index.month.isin([6, 7, 8, 9, 10, 11])]
    Dy = pd.concat({"all months": D.groupby(D.index.year).mean(), "Jun-Nov": dry.groupby(dry.index.year).mean()},
                   axis=1).round(0)
    out["D_energy_by_year"] = Dy
    out["D_energy_monthly"] = D.round(0)
    print("\nD  SIN, MWmed: ENA - generation - change in storage (residual) vs removed by the deck functions "
          "(head correction + evaporation + run-of-river turbine limits) at observed inflow and storage")
    print(Dy.to_string())
    by_ree = tab["modelled"].mean().round(0)
    by_ree.index = [ni.REE_ONS[r] for r in by_ree.index]
    print("  modelled, mean MW by REE:", by_ree.to_dict())
    if save:
        folder = os.path.join(REPO, "discovery_archive", "results", "newave_ree_functions")
        os.makedirs(folder, exist_ok=True)
        for k, v in out.items():
            v.to_csv(os.path.join(folder, f"{k}.csv"))
        NWF["table"].to_csv(os.path.join(folder, "ree_functions_table.csv"))
        NWF["lines_table"].to_csv(os.path.join(folder, "fio_loss_lines.csv"))
        print("saved to", folder)


if __name__ == "__main__":
    main()
