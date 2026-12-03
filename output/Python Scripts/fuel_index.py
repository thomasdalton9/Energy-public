"""
Fuel-indexed (TTF-linked) thermal variable cost (CVU) for the NEWAVE-style model.

WHAT IT DOES
  For the plants listed in TTF_PLANTS (default 240 = CELBA 2 = deck 'NT BARCARENA' / ONS 'BARCARENA', North submarket)
  the model's CVU is no longer one flat value for the whole horizon but a MONTHLY path

      CVU(m) = OM + FUEL * X(m - lag) / X_ref                (R$/MWh)       [anchor mode, the default]
      CVU(m) = a  + b    * X(m - lag)                                       [explicit mode, once a and b are sourced]

  X(k) = TTF(k) [EUR/MWh] x EUR/BRL(k)            fuel index in R$ per MWh of gas, calendar month k
  X_ref = X at the reference month of the plant's published CVU (see below)
  FUEL = FUEL_SHARE x CVU_ref ; OM = (1 - FUEL_SHARE) x CVU_ref        (the non-fuel part is held flat, nominal)

  CVU_ref and its month: the plant's latest NON-ZERO ONS CVU (cvu_usitermica_se, the PMO/revision list the model already
  reads; with AS_OF only revisions published before the as-of date), else the deck's clast.dat year-1 value at the
  deck's reference month (PMO Mar 2026) - used for plants ONS lists at 0 ('not declared yet', e.g. Portocem I, 259).

WHAT IS SOURCED AND WHAT IS NOT (every item is labelled in the 'Fuel-indexed CVU inputs' sheet)
  SOURCED   the reference CVU (ONS), the TTF history and forward curve (americas/TTF_FORWARD_CURVE.py ->
            ttf_forward_curve.xlsx: Yahoo Finance front-month and NYMEX/ICE Endex Dutch TTF contracts), EUR/BRL
            (americas/FX_EUR_BRL_USD.py: Federal Reserve H.10 noon buying rates).
  ASSUMPTION the contractual formula itself. ANEEL / CCEE / auction documents could not be opened from the build
            sandbox (hosts blocked), so FUEL_SHARE (0.90), LAG_MONTHS (1) and 'OM held flat' are ASSUMPTIONS, not the
            auction's constants. Replace them with the official constants (set a and b, or FUEL_SHARE / LAG_MONTHS) or with
            a fit once ttf_forward_curve.xlsx has history (calibrate() below fits a, b, lag on the ONS values).
  ASSUMPTION beyond the last listed forward contract TTF = LONG_RUN_TTF (default: mean of the last 12 listed forward
            months, held flat; editable with --ttf-lt); EUR/BRL held at the latest rate (no forward path used).
  Plants other than 240 (e.g. 259 Portocem I) are supported but OFF by default: its indexation is NOT confirmed (a Moody's
  Local report quotes 109.2% of JKM and the dollar for Portocem), so its path is an ASSUMPTION variant.

TTF of a month k (P(k), EUR/MWh): the mean of the TTF front-month daily closes in calendar month k when k has ended in the
  archive; for the current/future months the forward contract for delivery month k+1 (the front contract during month k),
  interpolated linearly over contract months the source does not list; beyond the last listed month LONG_RUN_TTF. EUR/BRL(k)
  = mean of the daily EUR/BRL of month k when ended, else the latest rate. AS_OF (back-test): only trade dates before the
  as-of date are used, so a back-test never sees later TTF or FX data.

If the TTF or FX workbook is missing, or the anchor month is not in the archive, the plant keeps its flat CVU (the model's
previous behaviour) and the reason is printed and written to the workbook.
"""
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
DATA_DIR = os.path.join(REPO, "output", "Data and Chart Outputs")

TTF_PLANTS = (240,)                  # plant codes (deck = ONS planning code) with a TTF-indexed CVU
FUEL_SHARE = 0.90                    # ASSUMPTION: share of the reference CVU that follows TTF x EUR/BRL
LAG_MONTHS = 1                       # ASSUMPTION: CVU of month m uses the price index of month m - LAG_MONTHS
LONG_RUN_TTF = None                  # EUR/MWh; None = mean of the last 12 listed forward months (ASSUMPTION)
LONG_RUN_USD = None                  # USD/MMBtu (ASSUMPTION, owner's case); converted at the latest H.10 USD per EUR
GLIDE_TO = pd.Period("2030-01", "M")  # ASSUMPTION: linear from the last listed contract to the long-run level by this month
MWH_PER_MMBTU = 0.29307107           # 1 MMBtu = 0.29307107 MWh (exact definition)
TTF_XLSX = os.path.join(DATA_DIR, "ttf_forward_curve.xlsx")
FX_XLSX = os.path.join(DATA_DIR, "fx_eur_brl_usd_daily.xlsx")
# explicit coefficients per plant once sourced: {code: dict(a=R$/MWh, b=R$ of CVU per R$ of gas index, lag=months)}
EXPLICIT = {
    # DERIVED (not the auction's published constants): least-squares fit of ONS's monthly CVU for BARCARENA (Sep-Dec 2026,
    # 662.67 / 751.53 / 900.48 / 986.21 R$/MWh, revision 0) on the monthly mean of TTF front month x EUR/BRL two months
    # earlier (Jul-Oct 2026); residuals within +/-10 R$/MWh; lag 2 fits better than lag 1 (CVU / index 1.96-2.07 vs
    # 1.68-1.79). b = 1.82 MWh of gas per MWh, i.e. about 6.2 MMBtu/MWh if TTF is on a gross calorific basis. Refit with
    # calibrate() as months accumulate; replace with the official formula when the auction document is opened.
    240: dict(a=77.8, b=1.819, lag=2, status="DERIVED: fit on ONS CVU Sep-Dec 2026"),
}
PLANT_LABEL = {240: "CELBA 2 (NT BARCARENA / BARCARENA)", 259: "PORTOCEM I"}
DECK_REF_MONTH = pd.Timestamp("2026-03-01")      # first study month of the PMO March 2026 deck (clast.dat year 1)


def configure(plants=None, fuel_share=None, lag=None, long_run=None, ttf_xlsx=None, fx_xlsx=None, long_run_usd=None,
              glide_to=None):
    global TTF_PLANTS, FUEL_SHARE, LAG_MONTHS, LONG_RUN_TTF, TTF_XLSX, FX_XLSX, LONG_RUN_USD, GLIDE_TO
    if long_run_usd is not None:
        LONG_RUN_USD = float(long_run_usd)
    if glide_to:
        GLIDE_TO = pd.Period(glide_to, "M")
    if plants is not None:
        TTF_PLANTS = tuple(int(x) for x in plants)
    if fuel_share is not None:
        FUEL_SHARE = float(fuel_share)
    if lag is not None:
        LAG_MONTHS = int(lag)
    if long_run is not None:
        LONG_RUN_TTF = float(long_run)
    if ttf_xlsx:
        TTF_XLSX = ttf_xlsx
    if fx_xlsx:
        FX_XLSX = fx_xlsx


def parse_plants(s):
    return tuple(int(x) for x in str(s).replace(";", ",").split(",") if x.strip())


# ------------------------------------------------------------------ market data
def load_ttf(path, as_of):
    """-> (monthly mean of the front-month close, forward Series by contract month, last trade date)."""
    fm = pd.read_excel(path, sheet_name="Front month", index_col=0)
    fm.index = pd.to_datetime(fm.index)
    s = fm.iloc[:, 0].astype(float).dropna().sort_index()
    cur = pd.read_excel(path, sheet_name="Curve", index_col=0)
    cur.index = pd.to_datetime(cur.index)
    cur.columns = [str(c) for c in cur.columns]
    if as_of is not None:
        s = s[s.index < as_of]
        cur = cur[cur.index < as_of]
    if s.empty:
        raise ValueError("no TTF front-month history before the as-of date")
    last = s.index.max()
    mm = s.groupby(s.index.to_period("M")).mean()
    fwd = pd.Series(dtype=float)
    if len(cur):
        row = cur.dropna(how="all").iloc[-1].dropna()
        fwd = pd.Series(row.values.astype(float), index=pd.PeriodIndex([pd.Period(c, "M") for c in row.index]))
        fwd = fwd[fwd.index >= last.to_period("M")].sort_index()
    return mm, fwd, last


def load_fx(path, as_of):
    d = pd.read_excel(path, sheet_name="Data", index_col=0)
    d.index = pd.to_datetime(d.index)
    s = d["BRL_per_EUR"].astype(float).dropna().sort_index()
    if as_of is not None:
        s = s[s.index < as_of]
    if s.empty:
        raise ValueError("no EUR/BRL history before the as-of date")
    u = d["USD_per_EUR"].astype(float).dropna().sort_index()
    if as_of is not None:
        u = u[u.index < as_of]
    return s.groupby(s.index.to_period("M")).mean(), float(s.iloc[-1]), s.index.max(), (float(u.iloc[-1]) if len(u) else None)


class Market:
    """Monthly TTF (EUR/MWh) and EUR/BRL by calendar month with their source labels."""

    def __init__(self, ttf_path, fx_path, as_of, long_run=None):
        self.mm, self.fwd, self.ttf_last = load_ttf(ttf_path, as_of)
        self.fxm, self.fx_latest, self.fx_last, self.usd_per_eur = load_fx(fx_path, as_of)
        self.complete_to = (self.ttf_last.to_period("M") - 1) if self.ttf_last.day < 25 else self.ttf_last.to_period("M")
        lr = long_run
        self.lr_label = "ASSUMPTION: --ttf-lt"
        self.glide = False
        if lr is None and LONG_RUN_USD is not None and self.usd_per_eur:
            lr = LONG_RUN_USD / MWH_PER_MMBTU / self.usd_per_eur
            self.lr_label = ("ASSUMPTION: long-run TTF US$%.2f/MMBtu = %.2f EUR/MWh at %.4f US$/EUR (latest H.10, held)"
                             % (LONG_RUN_USD, lr, self.usd_per_eur))
        if lr is not None:
            self.glide = True                             # explicit long-run level: glide to it linearly by GLIDE_TO
        if lr is None:
            tail = self.fwd.dropna().iloc[-12:]
            lr = float(tail.mean()) if len(tail) else float(self.mm.iloc[-1])
            self.lr_label = ("ASSUMPTION: mean of the last %d listed forward months (%s to %s)" % (len(tail), tail.index.min(), tail.index.max())
                             if len(tail) else "ASSUMPTION: last monthly mean (no forward curve)")
        self.long_run = lr

    def ttf(self, k):
        k = pd.Period(k, "M")
        if k <= self.complete_to and k in self.mm.index:
            return float(self.mm[k]), "actual (front-month monthly mean)"
        f = self.fwd
        t = k + 1                                         # front contract during month k delivers in k+1
        if len(f):
            if t in f.index:
                return float(f[t]), "forward (contract %s)" % t
            if t < f.index.min():
                return float(f.iloc[0]), "ASSUMPTION: first listed contract %s held back (contract %s not in the archive)" % (f.index[0], t)
            if f.index.min() < t < f.index.max():
                x = np.array([p.ordinal for p in f.index], float)
                return float(np.interp(t.ordinal, x, f.values)), "forward (interpolated between listed contracts)"
        if self.glide and len(f) and t > f.index.max() and t < GLIDE_TO:
            t0, v0 = f.index.max(), float(f.iloc[-1])
            w = (t.ordinal - t0.ordinal) / max(GLIDE_TO.ordinal - t0.ordinal, 1)
            return v0 + w * (self.long_run - v0), ("ASSUMPTION: linear from contract %s (%.1f) to the long-run level by %s"
                                                   % (t0, v0, GLIDE_TO))
        return self.long_run, self.lr_label

    def eurbrl(self, k):
        k = pd.Period(k, "M")
        if k <= self.complete_to and k in self.fxm.index:
            return float(self.fxm[k]), "actual (monthly mean H.10 cross)"
        return self.fx_latest, "ASSUMPTION: latest rate held (%s)" % self.fx_last.date()

    def index(self, k):
        t, ts = self.ttf(k)
        f, fs = self.eurbrl(k)
        return t, ts, f, fs, t * f


# ------------------------------------------------------------------ reference CVU
def reference(code, as_of, cache_dir=None):
    """(cvu_ref, ref_month Timestamp, source text): latest non-zero ONS CVU of the plant, else deck clast year 1."""
    import newave_inputs as ni
    y = (pd.Timestamp.today().year if as_of is None else as_of.year)
    for yy in (y, y - 1):
        v = ni.ons_parquet("cvu_usitermica_se", f"CVU_USINA_TERMICA_{yy}", cache_dir)
        if v is None:
            continue
        v = v[v.cod_usinaplanejamento == code]
        if as_of is not None:
            key = v.ano_referencia * 100 + v.mes_referencia
            v = v[(key < as_of.year * 100 + as_of.month) | ((key == as_of.year * 100 + as_of.month) & (v.num_revisao == 0))]
        v = v[v.val_cvu > 0].sort_values(["ano_referencia", "mes_referencia", "num_revisao", "dat_iniciosemana"])
        if len(v):
            r = v.iloc[-1]
            return (float(r.val_cvu), pd.Timestamp(int(r.ano_referencia), int(r.mes_referencia), 1),
                    "SOURCED: ONS cvu_usitermica_se %s (revision %d)" % (r.nom_semanaoperativa, int(r.num_revisao)))
    nw = ni._nw()
    cl = nw.Clast.read(os.path.join(ni.DECK, "clast.dat")).usinas
    cl = cl[(cl.codigo_usina == code) & (cl.indice_ano_estudo == 1)]
    if len(cl):
        return (float(cl.valor.iloc[0]), DECK_REF_MONTH,
                "SOURCED: deck clast.dat year 1 (PMO Mar 2026) - ONS lists 0 / nothing for the plant")
    return None, None, "no reference CVU found"


# ------------------------------------------------------------------ the path
def path_for(code, months, market, as_of, cache_dir=None):
    """DataFrame by month for one plant (or None, reason)."""
    ref, rmonth, rsrc = reference(code, as_of, cache_dir)
    if ref is None:
        return None, rsrc, {}
    lag = EXPLICIT.get(code, {}).get("lag", LAG_MONTHS)
    kref = rmonth.to_period("M") - lag
    _, _, _, _, xref = market.index(kref)
    ttf_ref, tsrc, fx_ref, fsrc, _ = market.index(kref)
    if "actual" not in tsrc or "actual" not in fsrc:
        return None, ("anchor month %s (reference month %s less %d) is not in the TTF/FX archive yet: flat CVU kept"
                      % (kref, rmonth.date(), lag)), {}
    ex = EXPLICIT.get(code)
    if ex:
        a, b, mode = ex["a"], ex["b"], "explicit a + b x X (%s)" % ex.get("status", "SOURCED constants")
    else:
        a, b = (1 - FUEL_SHARE) * ref, FUEL_SHARE * ref / xref
        mode = "anchor: OM + FUEL x X / X_ref (FUEL_SHARE %.2f ASSUMPTION, lag %d ASSUMPTION)" % (FUEL_SHARE, lag)
    rows = []
    for m in months:
        k = m.to_period("M") - lag
        t, ts, f, fs, x = market.index(k)
        rows.append({"month": m, "CVU R$/MWh": max(0.0, a + b * x), "fuel index month": k.to_timestamp(),
                     "TTF EUR/MWh": t, "TTF source": ts, "EUR/BRL": f, "EUR/BRL source": fs,
                     "gas index R$/MWh (TTF x EUR/BRL)": x, "index / reference": x / xref})
    df = pd.DataFrame(rows).set_index("month")
    info = {"plant code": code, "plant": PLANT_LABEL.get(code, str(code)), "reference CVU R$/MWh": ref,
            "reference CVU month": str(rmonth.date()), "reference source": rsrc, "formula mode": mode,
            "a (non-fuel) R$/MWh": a, "b R$ CVU per R$ gas index": b, "fuel share": (b * xref / (a + b * xref)),
            "lag months": lag, "anchor month (reference less lag)": str(kref),
            "TTF at anchor EUR/MWh": ttf_ref, "EUR/BRL at anchor": fx_ref, "X_ref R$/MWh": xref}
    return df, "ok", info


def apply(th, months, th_list, as_of=None, cache_dir=None):
    """Hook for BRAZIL_NEWAVE_MODEL.build(). Returns (cvu_t, sheets, text):
    cvu_t = list (per stage) of arrays aligned with th_list, or None when nothing is indexed; th.cvu of an indexed plant is
    set to its first-month path value (so the 'CVU 0' rule and the Thermals sheet see a priced plant)."""
    if not TTF_PLANTS:
        return None, {}, "no TTF-indexed plants"
    try:
        market = Market(TTF_XLSX, FX_XLSX, as_of, LONG_RUN_TTF)
    except Exception as e:   # noqa: BLE001
        msg = "fuel-indexed CVU OFF (flat CVU kept): %s: %s" % (type(e).__name__, e)
        print("  " + msg, flush=True)
        return None, {"Fuel-indexed CVU inputs": pd.DataFrame({"status": [msg]})}, msg
    base = th.loc[th_list, "cvu"].values.astype(float)
    cvu_t = [base.copy() for _ in months]
    paths, infos, notes = {}, [], []
    for code in TTF_PLANTS:
        if code not in th_list:
            notes.append("plant %s not in the model's thermal list" % code)
            continue
        df, why, info = path_for(code, months, market, as_of, cache_dir)
        if df is None:
            notes.append("plant %s: %s" % (code, why))
            print("  fuel-indexed CVU, plant %s: %s" % (code, why), flush=True)
            continue
        j = list(th_list).index(code)
        for t, m in enumerate(months):
            cvu_t[t][j] = df.at[m, "CVU R$/MWh"]
        info["static CVU before this hook R$/MWh"] = float(base[j])
        th.at[code, "cvu"] = float(df["CVU R$/MWh"].iloc[0])
        th.at[code, "cvu_source"] = "TTF-indexed (fuel_index)"
        paths[code] = df
        infos.append(info)
    if not paths:
        return None, {"Fuel-indexed CVU inputs": pd.DataFrame({"status": notes or ["nothing indexed"]})}, "; ".join(notes)
    path = pd.concat({PLANT_LABEL.get(c, str(c)) + f" ({c})": d for c, d in paths.items()}, axis=1)
    path.columns = [f"{a} | {b}" for a, b in path.columns]
    inputs = pd.DataFrame(infos).set_index("plant code").T
    inputs.loc["TTF market data"] = ["last trade date %s; %s; EUR/BRL last %s; %s"
                                     % (market.ttf_last.date(), market.lr_label, market.fx_last.date(),
                                        "as-of back-test: later data not used" if as_of is not None else "live run")] * inputs.shape[1]
    inputs.loc["long-run TTF EUR/MWh (beyond the forward curve)"] = [round(market.long_run, 2)] * inputs.shape[1]
    inputs.loc["notes"] = ["; ".join(notes) or "-"] * inputs.shape[1]
    inputs.index.name = "item"
    text = ("TTF-indexed CVU for plants %s (%s)" % (", ".join(str(c) for c in paths),
                                                  "formula constants ASSUMPTION unless EXPLICIT is set"))
    sheets = {"Fuel-indexed CVU": path, "Fuel-indexed CVU inputs": inputs.reset_index()}
    return cvu_t, sheets, text


# ------------------------------------------------------------------ calibration helper (needs archive history)
def calibrate(code, as_of=None, cache_dir=None, lags=(0, 1, 2, 3)):
    """Fit ONS monthly CVU = a + b x X(m - lag) by least squares for each lag (needs >= 4 non-zero ONS months and the
    TTF/FX archive over them). Returns a DataFrame (lag, a, b, r2, max abs residual, n); label DERIVED when used."""
    import newave_inputs as ni
    market = Market(TTF_XLSX, FX_XLSX, as_of, LONG_RUN_TTF)
    frames = []
    y0 = (pd.Timestamp.today().year if as_of is None else as_of.year)
    for yy in range(y0 - 3, y0 + 1):
        v = ni.ons_parquet("cvu_usitermica_se", f"CVU_USINA_TERMICA_{yy}", cache_dir)
        if v is not None:
            frames.append(v[v.cod_usinaplanejamento == code])
    v = pd.concat(frames)
    v = v[(v.val_cvu > 0) & (v.num_revisao == 0)].sort_values(["ano_referencia", "mes_referencia"])
    y = v.val_cvu.values
    mon = [pd.Period(f"{a}-{m:02d}", "M") for a, m in zip(v.ano_referencia, v.mes_referencia)]
    out = []
    for lag in lags:
        try:
            x = np.array([market.index(k - lag)[4] for k in mon])
        except Exception:   # noqa: BLE001
            continue
        if len(y) < 4:
            continue
        A = np.column_stack([np.ones_like(x), x])
        (a, b), *_ = np.linalg.lstsq(A, y, rcond=None)
        res = y - A @ np.array([a, b])
        out.append(dict(lag=lag, a=a, b=b, r2=1 - res.var() / y.var() if y.var() else np.nan,
                        max_abs_residual=np.abs(res).max(), n=len(y)))
    return pd.DataFrame(out)
