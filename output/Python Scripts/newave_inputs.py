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


# REEs whose first-month inflow takes the forecast-rain term (rain_inputs.rain_z): the ones where adding it lowered the
# leave-one-year-out RMSE AND held in both directions of the GEFSv12 (2016-19) <-> ECMWF (2023-26) cross-source test.
RAIN_REES = ("SUDESTE", "ITAIPU", "PARANA", "NORDESTE", "MANAUS-AMAPA")
RAIN_MIN_MONTHS = 12


def first_month_inflow(daily, start, ree, rees, mu, sd, z0, phi, window=7, min_years=2, rain=None):
    """First-month inflow forecast from what ONS had published before `start` (CALIBRATION, not ONS's own forecast).

    ONS's PMO prices the first month on its DECOMP/PMO inflow forecast (rain-runoff models driven by weather-model
    rainfall); no ONS open-data dataset holds that forecast (S3 listing of dataset/: only realised ENA, EAR, hydrology
    and load forecasts) and the deck's vazpast.dat holds only the 12 past months. The closest sourced information is the
    realised daily ENA (ena_ree_di) up to the day before the start. Per REE, a least-squares regression, fitted on
    the months ONS published before the start (from Jan 2017), of the standardised monthly mean ENA of month m on
      zp = standardised mean of the month before the start (the PAR(1) predictor) and
      a7 = mean anomaly of the last `window` days against a smoothed day-of-year climatology, in monthly sd units.
    Out-of-sample (leave-one-year-out, 2016-26) RMSE in z units, mean of the 12 REEs: PAR(1) 0.608, zp + a7 0.569.
    The regression residuals of every past month (one vector per month, so the REEs stay correlated) are the
    first-stage openings: the first month gets a spread. Returns (z_first (R,), eps_first_openings (n, R), info).

    rain (optional): DataFrame from rain_inputs.rain_z() (index = month start, columns = ONS REE names, standardised
    anomaly of the weather-model rain of the first 15 days). For the REEs in RAIN_REES a second stage is added: the
    residual of the regression above, over the months that have a rain forecast before `start` (>= RAIN_MIN_MONTHS), is
    regressed through the origin on that rain z, and the start month's forecast gets + gamma x rain z of the start.
    No rain row for the start month (or too few months) leaves the REE on the first-stage regression."""
    start = pd.Timestamp(start)
    d = daily[daily.index < start]
    names = [ree.at[r, "ons_name"] for r in rees]
    mm = d.resample("MS").mean()
    full = d.resample("MS").count().min(axis=1)
    mm = mm[full.reindex(mm.index).values >= np.array([t.days_in_month for t in mm.index]) - 1]
    # smoothed day-of-year climatology of the daily ENA (21-day centred window)
    doy = d.groupby(d.index.dayofyear).mean()
    doy = pd.concat([doy.iloc[-30:], doy, doy.iloc[:30]]).rolling(21, center=True).mean().iloc[30:-30]

    def predictors(S, c, r):
        prev = S - pd.offsets.MonthBegin(1)
        w = d[c][(d.index >= S - pd.Timedelta(days=window)) & (d.index < S)]
        if len(w) < window or prev not in mm.index or pd.isna(mm.at[prev, c]):
            return None
        a7 = float((w.values - doy.loc[w.index.dayofyear, c].values).mean()) / sd.at[S.month, r]
        zp = (mm.at[prev, c] - mu.at[prev.month, r]) / sd.at[prev.month, r]
        return float(zp), a7

    R = len(rees)
    z_first = np.array(phi.loc[start.month, rees].values * z0, float)      # fallback = PAR(1)
    resid_by = {}
    info = []
    for i, (r, c) in enumerate(zip(rees, names)):
        rows = []
        for S in mm.index:
            if S.year < 2017 or S + pd.offsets.MonthBegin(1) > start:
                continue
            pr = predictors(S, c, r)
            if pr is None:
                continue
            y = (mm.at[S, c] - mu.at[S.month, r]) / sd.at[S.month, r]
            rows.append((S, y, *pr))
        pr0 = predictors(start, c, r)
        if len(rows) < 12 * min_years or pr0 is None:
            info.append(dict(ree=r, ree_name=c, n=len(rows), used="PAR(1) only"))
            continue
        X = np.array([[a, b] for _, _, a, b in rows])
        y = np.array([t[1] for t in rows])
        coef = np.linalg.lstsq(X, y, rcond=None)[0]
        res = (y - X @ coef) * np.sqrt(len(y) / max(len(y) - 2, 1))
        z_first[i] = float(np.array(pr0) @ coef)
        g, rz0 = None, None
        if rain is not None and c in RAIN_REES and c in rain.columns and start in rain.index and pd.notna(rain.at[start, c]):
            rz = np.array([rain.at[S, c] if S in rain.index else np.nan for S, *_ in rows])
            ok = ~np.isnan(rz)
            if ok.sum() >= RAIN_MIN_MONTHS:
                raw = y - X @ coef
                g = float((raw[ok] * rz[ok]).sum() / (rz[ok] ** 2).sum())
                rz0 = float(rain.at[start, c])
                z_first[i] += g * rz0
                res = (raw - np.where(ok, g * np.nan_to_num(rz), 0.0)) * np.sqrt(len(y) / max(len(y) - 2 - (1 if g is not None else 0), 1))
        for (S, *_), e in zip(rows, res):
            resid_by.setdefault(S, np.full(R, np.nan))[i] = e
        info.append(dict(ree=r, ree_name=c, n=len(rows), b_zp=round(float(coef[0]), 3), b_a7=round(float(coef[1]), 3),
                         zp=round(pr0[0], 2), a7=round(pr0[1], 2), z_forecast=round(z_first[i], 2),
                         z_par=round(float(phi.at[start.month, r] * z0[i]), 2), resid_sd=round(float(res.std()), 3),
                         used="regression" if g is None else "regression + rain",
                         b_rain=None if g is None else round(g, 3), rain_z=None if rz0 is None else round(rz0, 2),
                         z_no_rain=round(float(np.array(pr0) @ coef), 2)))
    M = np.array([v for v in resid_by.values()]) if resid_by else np.zeros((0, R))
    # a REE without a regression (NaN) takes the PAR(1) residual scale: zero spread from this source
    M = np.where(np.isnan(M), 0.0, M)
    return z_first, M, pd.DataFrame(info).set_index("ree")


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


PARP_MAX = 12            # state depth: lags 1..12 (the annual mean spans the previous 12 months)
PARP_ZCRIT = 1.96        # 95% two-sided; PACF band = 1.96 / sqrt(N)


def par_a(hist, pmax=6, with_annual=True, reduce_order=True):
    """Periodic autoregression PAR(p)-A per REE and calendar month on the standardised monthly ENA
    (dger.dat: ORDEM MAX. PAR(P) 6, AFLUENCIA ANUAL PARP 3 = annual component, 'exact with 12 axes').

        z_t = sum_{i=1..p_m} phi_{m,i} z_{t-i} + psi_m a_t + e_t,
        a_t = (A_t - mean_m(A)) / sd_m(A),  A_t = mean of the 12 raw monthly ENA before t
            = sum_{j=1..12} c_{m,j} z_{t-j},  c_{m,j} = sd_{m-j} / (12 sd_m(A))     (exact, linear in the z lags)

    Order p_m: the largest k <= pmax whose partial autocorrelation phi_kk (OLS of z_t on z_{t-1..t-k}, month m)
    lies outside +/- 1.96 / sqrt(N) (min 1); with the annual term the highest lag is then dropped while its
    |t| < 1.96 (deck 'REDUCAO DA ORDEM = 0 considers' - DERIVED reading of that flag). The equivalent lag
    coefficients beta_{m,j} = phi_{m,j} (j <= p) + psi_m c_{m,j}, j = 1..12 are what the SDDP state needs.
    Residuals are scaled by sqrt(N / (N - k)) (degrees of freedom) and kept by date for the cross-REE correlation.
    Returns dict: mu, sd (month x ree), beta {month: ree x 12}, order, psi, nobs (month x ree frames), resid, info."""
    h = hist.dropna()
    cols = list(h.columns)
    mu = h.groupby(h.index.month).mean()
    sd = h.groupby(h.index.month).std()
    z = (h - mu.reindex(h.index.month).values) / sd.reindex(h.index.month).values
    A = h.rolling(12).mean().shift(1)                       # mean of the 12 months before t
    sdA = A.groupby(A.index.month).std()
    beta = {m: np.zeros((len(cols), PARP_MAX)) for m in range(1, 13)}
    order = pd.DataFrame(index=range(1, 13), columns=cols, dtype=int)
    psi = pd.DataFrame(0.0, index=range(1, 13), columns=cols)
    nobs = pd.DataFrame(index=range(1, 13), columns=cols, dtype=int)
    r2 = pd.DataFrame(index=range(1, 13), columns=cols, dtype=float)
    resid = pd.DataFrame(np.nan, index=z.index, columns=cols)
    for ri, r in enumerate(cols):
        zl = pd.DataFrame({k: z[r].shift(k) for k in range(1, PARP_MAX + 1)})
        for m in range(1, 13):
            sel = (z.index.month == m)
            sel &= np.arange(len(z)) >= PARP_MAX                # first year has no 12 lags
            y = z.loc[sel, r].values
            X = zl.loc[sel].values
            N = len(y)
            # annual regressor as an exact linear form in the lags
            c = np.array([sd.at[((m - 1 - j) % 12) + 1, r] for j in range(1, PARP_MAX + 1)]) / (12 * sdA.at[m, r])
            a = X @ c
            p = 1
            for k in range(1, pmax + 1):
                b = np.linalg.lstsq(X[:, :k], y, rcond=None)[0]
                if abs(b[-1]) > PARP_ZCRIT / np.sqrt(N):
                    p = k
            while True:
                D = np.column_stack([X[:, :p], a]) if with_annual else X[:, :p]
                b, *_ = np.linalg.lstsq(D, y, rcond=None)
                e = y - D @ b
                dof = N - D.shape[1]
                s2 = float(e @ e) / dof
                if not (reduce_order and with_annual and p > 1):
                    break
                cov = s2 * np.linalg.inv(D.T @ D)
                if abs(b[p - 1] / np.sqrt(cov[p - 1, p - 1])) >= PARP_ZCRIT:
                    break
                p -= 1
            bl = np.zeros(PARP_MAX)
            bl[:p] = b[:p]
            if with_annual:
                bl += b[p] * c
                psi.at[m, r] = b[p]
            beta[m][ri] = bl
            order.at[m, r] = p
            nobs.at[m, r] = N
            r2.at[m, r] = 1 - float(e @ e) / float(y @ y)
            resid.loc[z.index[sel], r] = e * np.sqrt(N / dof)
    return dict(mu=mu, sd=sd, beta=beta, order=order, psi=psi, nobs=nobs, r2=r2, resid=resid.dropna(),
                z=z, hist=h, cols=cols)


def aggregate_openings(pool, k, n_init=25, seed=20261):
    """Backward openings by aggregation, as NEWAVE builds them (dger.dat: No DE ABERTURAS 20, REP. AGREGACAO 1 =
    centroide): the residual vectors `pool` (n x R, one row per historical year of that calendar month) are grouped
    into k clusters by k-means (Euclidean distance on the standardised residuals, k-means++ starts, the best of
    n_init runs, fixed seed) and each cluster is represented by its CENTROID with probability = its share of the
    vectors. The probability-weighted mean of the openings is exactly the pool mean, and every historical vector
    is used (a random draw of k vectors has a sampling error in its mean and in its dry tail). NEWAVE clusters a
    synthetic lognormal sample; here the population is the historical residual vectors (the model has no lognormal
    fit). Returns (centroids k x R, probabilities k); with n <= k the pool itself, equiprobable."""
    X = np.asarray(pool, float)
    n = len(X)
    if n <= k:
        return X.copy(), np.full(n, 1.0 / n)
    rng = np.random.default_rng(seed)
    best = None
    for _ in range(n_init):
        c = [X[rng.integers(n)]]
        for _j in range(k - 1):                              # k-means++ seeding
            d2 = ((X[:, None, :] - np.array(c)[None]) ** 2).sum(axis=2).min(axis=1)
            c.append(X[rng.choice(n, p=d2 / d2.sum())] if d2.sum() > 0 else X[rng.integers(n)])
        c = np.array(c)
        for _j in range(200):
            lab = ((X[:, None, :] - c[None]) ** 2).sum(axis=2).argmin(axis=1)
            new = np.array([X[lab == j].mean(axis=0) if (lab == j).any() else c[j] for j in range(k)])
            if np.allclose(new, c):
                break
            c = new
        lab = ((X[:, None, :] - c[None]) ** 2).sum(axis=2).argmin(axis=1)
        cnt = np.bincount(lab, minlength=k)
        if (cnt == 0).any():
            continue
        sse = float(((X - c[lab]) ** 2).sum())
        if best is None or sse < best[0]:
            best = (sse, c, cnt)
    if best is None:
        return X.copy(), np.full(n, 1.0 / n)
    return best[1], best[2] / best[2].sum()


def par_lags(model, hist_to, start, ree_names=None):
    """Initial 12 standardised lags (R x 12, column k = month start-1-k) from monthly ENA `hist_to` (DataFrame,
    MS index, REE columns); a missing month is 0 (= its mean)."""
    mu, sd = model["mu"], model["sd"]
    z0 = np.zeros((len(model["cols"]), PARP_MAX))
    for k in range(PARP_MAX):
        d = start - pd.offsets.MonthBegin(k + 1)
        if d in hist_to.index:
            for i, r in enumerate(model["cols"]):
                x = hist_to.at[d, r]
                if pd.notna(x):
                    z0[i, k] = (x - mu.at[d.month, r]) / sd.at[d.month, r]
    return z0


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


def storable_share(cache_dir=None):
    """ONS ENA armazenavel / ENA bruta per REE and calendar month (median of the daily ratios, 2016 on): the part of
    the inflow that can be stored; the rest is run-of-river (use it in the month or spill it)."""
    frames = []
    for y in range(2016, date.today().year + 1):
        d = ons_parquet("ena_ree_di", f"ENA_DIARIO_REE_{y}", cache_dir)
        if d is not None:
            frames.append(d)
    d = pd.concat(frames)
    d["day"] = pd.to_datetime(d.ena_data)
    if AS_OF is not None:
        d = d[d.day < AS_OF]
    b, a = _num(d.ena_bruta_ree_mwmed), _num(d.ena_armazenavel_ree_mwmed)
    d["ratio"] = np.where(b > 0, np.clip(a / np.where(b > 0, b, 1), 0, 1), np.nan)
    d["m"] = d.day.dt.month
    t = d.groupby(["m", "nom_reservatorioee"]).ratio.median().unstack()
    inv = {v: k for k, v in REE_ONS.items()}
    return t.rename(columns=inv)


BYPLANT = os.path.join(os.path.dirname(os.path.dirname(HERE)), "output", "Data and Chart Outputs",
                       "brazil_power_generation_by_plant.xlsx")
PARAGUAY = os.path.join(os.path.dirname(BYPLANT), "paraguay_power_generation_daily.xlsx")


def itaipu_ande_mw(index):
    """Itaipu energy delivered to ANDE (Paraguay), MWmed per month of index. ONS's plant generation (ITAIPU 60 HZ +
    50 HZ) is only what Brazil receives, while the ENA holds Itaipu's whole inflow, so without this the Paraguayan
    share sat in the unusable residual - and the model also serves it as load (c_adic.dat ANDE): counted twice.
    Source: Itaipu monthly reports via paraguay_power_generation_daily.xlsx ('Full plants', Itaipu_to_ANDE_MWh);
    months it lacks take c_adic.dat's ANDE for the same calendar month."""
    out = pd.Series(np.nan, index=index, dtype=float)
    if os.path.exists(PARAGUAY):
        d = pd.read_excel(PARAGUAY, sheet_name="Full plants", parse_dates=["date"]).set_index("date")
        v = d["Itaipu_to_ANDE_MWh"].resample("MS").sum(min_count=1)
        v = v / (v.index.days_in_month * 24)
        out = v.reindex(index)
    if out.isna().any():
        ande = additional_loads(detail=True)["ANDE"]
        by_m = ande.groupby(ande.index.month).mean()
        out = out.fillna(pd.Series(index.month.map(by_m).values, index=index))
    return out


UNUSABLE_BASIS = "none"          # "none" (default: the share is reported, NOT applied), "dry", "all" - see unusable_inflow
UNUSABLE_NET_SPILL = True        # take the spill the model produces by itself (full REE at maximum generation) off the residual
UNUSABLE_BY = "sin"              # (only with a basis other than "none") "sin" = one SIN share for every submarket; "submarket" = each submarket's own
UNUSABLE_SKIP = ()               # with "submarket": submarkets given no share (e.g. (4,) = the North, see unusable_inflow)


def unusable_inflow(ree, cache_dir=None, first_year=2021, nwf=None, basis=None, by=None):
    """EMPIRICAL CALIBRATION (ONS data, not a NEWAVE input): the share of the inflow energy that never became hydro
    generation or stored energy, by submarket and calendar month. Per month: residual = ENA bruta (ONS ena_ree_di,
    REEs summed by submarket) - hydro generation of ONS-dispatched plants (brazil_power_generation_by_plant.xlsx,
    plants with an ONS id, by their subsystem; small-hydro aggregates left out as they are not in the ENA; plus Itaipu's
    energy to ANDE, which ONS does not report but the ENA and the model's load both contain, itaipu_ande_mw) - change
    in stored energy (ONS ear_ree_di, last day of the month vs the month before). It holds turbine-limited
    run-of-river spill (Belo Monte, Madeira, Teles Pires in the wet season), spill at full reservoirs, evaporation,
    withdrawals and the gap between ENA (65% storage productivity) and actual output. Share = sum of residuals / sum
    of ENA over the years of that calendar month (from first_year, before AS_OF), clipped to 0-0.8, for the SIN as a
    whole (a few plants sit in one subsystem electrically and in another submarket's REE - Tocantins, upper Sao
    Francisco - so submarket residuals mix up; the same SIN share is applied to every submarket and inflow_use puts
    it on the run-of-river inflow).
    nwf (dict from ree_storage_functions) = what the model already represents with NEWAVE's deck functions; it is
    evaluated month by month at the OBSERVED inflow and storage (ONS EAR at the end of the month before / EARmax) and
    taken off the residual before the share is formed, so nothing is counted twice: (1 - FC) x controllable inflow
    (inflow valued at 65% storage vs the actual head), evaporated energy, and run-of-river energy above the turbine
    limits (loss lines on the gross run-of-river inflow).
    basis (UNUSABLE_BASIS): 'none' (DEFAULT since Dec 2026) = the share is NOT applied (zeros are returned; the
    monthly table is still built for the workbook; `by` / UNUSABLE_BY then has no effect). Reasons (probes
    discovery_archive/south_america/NEWAVE_PRICE_LEVEL_PROBE.py): (1) NEWAVE has no such term - ONS's CMO comes from
    NEWAVE / DECOMP, which see the deck functions, the withdrawals and their own spill; (2) the one SIN share was put
    on every submarket's run-of-river inflow (Apr: usable share 0.54-0.66 in the Southeast), but by submarket the
    below-median-month residual left after the deck functions and the forced spill is in the NORTH's wet season (Mar /
    Apr / May 5.2 / 5.2 / 3.0 GW of 25 / 22 / 15 GW ENA: Tucurui and Belo Monte) and small or negative in the
    Southeast (Apr-Aug +0.7 to +2.5 GW, Sep-Mar -0.8 to 0); (3) over the 32 months of 2021 - Oct 2026 with SIN ENA at
    or below 85% of the long-term mean - the droughts that set a risk-averse price - deck functions + withdrawals +
    forced spill explain the observed residual within 0.2 GW on average and the share took another 2.2 GW off them;
    the unexplained part grows with wetness (ENA <= 70% of the mean -0.7 GW, 85-100% +3 GW, above the mean +10 GW): it
    is spill, not a share of every inflow; (4) the share removed 3.5 GW of the mean usable inflow (66.5 instead of
    69.9 GW), and the Sep 2025 back-test price moved from 423 (share on) to 280 R$/MWh (share off) against ONS's 312
    (same settings and seed). Left open: the North's wet-season loss, which an REE balance cannot see (Tucurui spills
    while Serra da Mesa upstream is not full) and ONS's hybrid NEWAVE does see in its first year.
    'dry' = the share is formed only over the months whose SIN ENA is at or
    below the median of that calendar month in the sample (2-3 of the years): in wetter months most of the residual
    is spill at full reservoirs, which the model produces itself with its spill variable when storage is full, so a
    share measured over all months took that spill off every scenario, droughts included (it made the PAR(p)-A
    back-test prices 2-3x ONS's). 'all' = every month (the earlier calibration, kept for comparison).
    UNUSABLE_NET_SPILL: the residual of a month also holds the spill of an REE that was full and at its maximum
    generation (South and North REEs in their wet months, also in dry years). The SDDP produces that spill by itself
    (storage bound + GHmax), so it is taken off the residual like the deck functions: per REE and month
    max(0, EAR at the end of the month before + ENA - modelled losses - EARmax - GHmax at full storage), ONS data.
    by (default UNUSABLE_BY): 'sin' = the one SIN share above for every submarket; 'submarket' = each submarket's own
    residual (less what the model represents in its own REEs) over its own ENA, 'dry' months judged on its own ENA.
    ONS's reservoir table (dados_hidrologicos_res: nom_ree, id_subsistema) puts every plant's REE in the submarket of
    its electrical subsystem, and the wet-season residual is almost all in the North (Tucurui / Belo Monte: 24-52% of
    the North's ENA in Mar-Apr 2021-26, the spill ONS measures there) against 4-7% of the Southeast's ENA outside
    the 2023 flood year - the SIN share takes 10-17% off the Southeast's inflow in Mar-May instead.
    UNUSABLE_SKIP = submarkets left at zero with 'submarket': the North's residual is a cap (its generation tops out
    near 13-17 GW whatever the inflow), which the model's own maximum generation, export limits and spill produce, so
    a share on top counts it twice in a wet North (Mar 2025 test: North hydro 10.7 GW against 14.3 GW observed).
    Returns (share DataFrame 1-12 x submarket 1-4, monthly table by submarket [+ 'modelled' by REE code])."""
    frames = []
    for y in range(first_year - 1, date.today().year + 1):
        d = ons_parquet("ena_ree_di", f"ENA_DIARIO_REE_{y}", cache_dir)
        if d is not None:
            frames.append(d)
    d = pd.concat(frames)
    d["day"] = pd.to_datetime(d.ena_data)
    d["v"] = _num(d.ena_bruta_ree_mwmed)
    sub_of = {REE_ONS[r]: int(ree.at[r, "submarket"]) for r in ree.index if r in REE_ONS}
    d["sub"] = d.nom_reservatorioee.map(sub_of)
    d["m"] = d.day.dt.to_period("M").dt.to_timestamp()
    ena = d.groupby(["m", "day", "sub"]).v.sum().groupby(["m", "sub"]).mean().unstack()
    ena_ree = d.groupby(["m", "nom_reservatorioee"]).v.mean().unstack()
    frames = []
    for y in range(first_year - 1, date.today().year + 1):
        e = ons_parquet("ear_ree_di", f"EAR_DIARIO_REE_{y}", cache_dir)
        if e is not None:
            frames.append(e)
    e = pd.concat(frames)
    e["day"] = pd.to_datetime(e.ear_data)
    e["v"] = _num(e.ear_verif_ree_mwmes)
    e["sub"] = e.nom_ree.map(sub_of)
    ear = e.groupby(["day", "sub"]).v.sum().unstack()
    e["frac"] = e.v / _num(e.ear_max_ree).clip(min=1e-9)
    efrac_end = e.pivot_table(index="day", columns="nom_ree", values="frac", aggfunc="mean").resample("MS").last()
    ear_ree_end = e.pivot_table(index="day", columns="nom_ree", values="v", aggfunc="mean").resample("MS").last()
    e["mx"] = _num(e.ear_max_ree)
    earmax_ree = e.pivot_table(index="day", columns="nom_ree", values="mx", aggfunc="mean").resample("MS").last()
    ear_end = ear.resample("MS").last()                     # stored energy on the month's last published day
    d_ear = ear_end - ear_end.shift(1)
    pl = pd.read_excel(BYPLANT, sheet_name="Plants").set_index("plant_key")
    mon = pd.read_excel(BYPLANT, sheet_name="Monthly", index_col=0)
    days = mon.pop("Days")
    ks = [k for k in mon.columns if not str(k).startswith("NAME:") and pl.fuel.get(k) == "Hydro"]
    gen = mon[ks].div(days * 24, axis=0).T.groupby(
        pl.id_subsistema.reindex(ks).map({"SE": 1, "S": 2, "NE": 3, "N": 4})).sum().T
    gen.index = pd.to_datetime(gen.index)
    full = days.reindex(gen.index) >= pd.Series(gen.index.days_in_month, index=gen.index)
    gen = gen[full.values]
    gen[1] = gen[1] + itaipu_ande_mw(gen.index)    # Paraguay's Itaipu share, absent from ONS's plant generation
    idx = ena.index.intersection(gen.index).intersection(d_ear.dropna().index)
    idx = idx[idx >= pd.Timestamp(first_year, 1, 1)]
    if AS_OF is not None:
        idx = idx[idx < AS_OF]
    resid = ena.loc[idx] - gen.loc[idx, ena.columns] - d_ear.loc[idx, ena.columns]
    tab = pd.concat({"ENA": ena.loc[idx], "hydro generation": gen.loc[idx, ena.columns],
                     "change in storage": d_ear.loc[idx, ena.columns], "residual": resid}, axis=1)
    net = resid.sum(axis=1)
    if nwf is not None:
        mod = modelled_unusable(nwf, ena_ree.reindex(idx), efrac_end.shift(1).reindex(idx).clip(0, 1))
        tab = pd.concat([tab, pd.concat({"modelled": mod}, axis=1)], axis=1)
        net = net - mod.sum(axis=1)
        if UNUSABLE_NET_SPILL:
            sp = forced_spill(nwf, ena_ree.reindex(idx), ear_ree_end.shift(1).reindex(idx), earmax_ree.reindex(idx), mod)
            tab = pd.concat([tab, pd.concat({"forced spill": sp}, axis=1)], axis=1)
            net = net - sp.sum(axis=1)
    tot = ena.loc[idx].sum(axis=1)
    basis = basis or UNUSABLE_BASIS
    by = by or UNUSABLE_BY
    if by == "submarket":
        # each submarket's own residual (less what the model already represents in its REEs) over its own ENA; 'dry'
        # = months at or below that submarket's own median ENA of the calendar month
        sub_of_ree = {r: int(ree.at[r, "submarket"]) for r in ree.index}
        mod_k = (mod.T.groupby(sub_of_ree).sum().T.reindex(columns=ena.columns, fill_value=0.0) if nwf is not None
                 else pd.DataFrame(0.0, index=idx, columns=ena.columns))
        if nwf is not None and UNUSABLE_NET_SPILL:
            mod_k = mod_k + sp.T.groupby(sub_of_ree).sum().T.reindex(columns=ena.columns, fill_value=0.0)
        out = {}
        for k in ena.columns:
            n_k, t_k = resid[k] - mod_k[k], ena.loc[idx, k]
            keep = (t_k <= t_k.groupby(idx.month).transform("median") if basis in ("dry", "none")
                    else pd.Series(True, index=idx))
            tab[("basis", f"in share {k}")] = keep
            c_k = n_k[keep].groupby(idx[keep.values].month).sum() / t_k[keep].groupby(idx[keep.values].month).sum()
            out[k] = c_k.reindex(range(1, 13)).clip(0, 0.8).fillna(0.0)
            if k in UNUSABLE_SKIP or basis == "none":
                out[k] = out[k] * 0.0
        return pd.DataFrame(out), tab
    if basis in ("dry", "none"):
        keep = tot <= tot.groupby(idx.month).transform("median")
        net, tot, idx_ = net[keep], tot[keep], idx[keep.values]
    else:
        idx_ = idx
    tab[("basis", "in share")] = pd.Series(idx.isin(idx_), index=idx)
    cal = net.groupby(idx_.month).sum() / tot.groupby(idx_.month).sum()
    cal = cal.reindex(range(1, 13)).clip(0, 0.8).fillna(0.0)
    tab[("basis", "share not applied (dry-basis share shown)")] = cal.reindex(idx.month).values if basis == "none" else np.nan
    if basis == "none":
        cal = cal * 0.0
    return pd.DataFrame({k: cal for k in ena.columns}), tab


def forced_spill(nwf, ena_ree, ear_prev, earmax, modelled):
    """MW the model spills by itself, per month (index) and REE code: the energy an REE could neither store nor
    generate at its maximum - max(0, stored energy at the start + ENA - modelled losses - EARmax - GHmax at full
    storage). ena_ree / ear_prev / earmax: months x ONS REE names (MWmed, MWmonth); modelled: modelled_unusable."""
    out = pd.DataFrame(0.0, index=ena_ree.index, columns=nwf["rees"])
    gh = nwf["grid"]["GHMAX"]
    for ri, r in enumerate(nwf["rees"]):
        n = REE_ONS[r]
        if n not in ena_ree.columns or n not in ear_prev.columns:
            continue
        for t in ena_ree.index:
            v = ear_prev.at[t, n] + ena_ree.at[t, n] - modelled.at[t, r] - earmax.at[t, n] - gh[t.month - 1, ri, -1]
            if np.isfinite(v) and v > 0:
                out.at[t, r] = v
    return out


def modelled_unusable(nwf, ena_ree, efrac):
    """MW of inflow energy the NEWAVE deck functions already remove, per month (index) and REE code, at the given
    monthly ENA (columns = ONS REE names) and start-of-month storage fraction: head correction of the controllable
    inflow + evaporation + run-of-river energy above the turbine limits."""
    out = pd.DataFrame(0.0, index=ena_ree.index, columns=nwf["rees"])
    for ri, r in enumerate(nwf["rees"]):
        n = REE_ONS[r]
        if n not in ena_ree.columns:
            continue
        for t in ena_ree.index:
            m, x = t.month, float(ena_ree.at[t, n])
            e = float(efrac.at[t, n]) if n in efrac.columns and pd.notna(efrac.at[t, n]) else 0.65
            if not np.isfinite(x):
                continue
            g = float(nwf["gamma"].at[m, r])
            cf, ce = nwf["fc"][m][ri], nwf["evap"][m][ri]
            fc = cf[0] + cf[1] * e + cf[2] * e * e
            evap = ce[0] + ce[1] * e + ce[2] * e * e
            gross = (1 - g) * x
            loss = max([0.0] + [a * gross + b for a, b in nwf["fio_lines"][ri]])
            out.at[t, r] = (1 - fc) * g * max(x, 0.0) + evap + loss
    return out


def _convex_coefficients(F, R, S):
    """Coefficients c0 + c1 e + c2 e^2 per slot and REE of FC, GHmax, EVmin, EVAP from ree_energy.ree_functions: the
    parabola where it keeps the cost-to-go convex, else the least-squares line. Returns ({key: [S arrays R x 3]},
    largest relative deviation of the line fits)."""
    import ree_energy as re_
    g, coef = F["grid"], F["coef"]
    out = {k: [] for k in ("fc", "gh", "evmin", "evap")}
    dev = {k: 0.0 for k in out}
    for mi in range(S):
        for key, name, parab in (("fc", "FC", True), ("gh", "GHMAX", True), ("evmin", "EVMIN", False),
                                 ("evap", "EVAP", False)):
            c = np.zeros((R, 3))
            for ri in range(R):
                c3 = coef[name][mi, ri]
                if c3[1] == 0 and c3[2] == 0:
                    c[ri] = c3
                elif parab and c3[2] <= 0:
                    c[ri] = c3
                else:
                    e3 = [0.0, g["EA_frac"][mi, ri, re_.I65], 1.0]
                    f3 = [g[name][mi, ri, 0], g[name][mi, ri, re_.I65], g[name][mi, ri, -1]]
                    c[ri] = re_.line(e3, f3)
                    fit = c[ri, 0] + c[ri, 1] * np.asarray(e3)
                    dev[key] = max(dev[key], float(np.abs(fit - f3).max() / max(abs(f3[1]), 1e-9)))
            out[key].append(c)
    return out, dev


def ree_storage_functions_dated(ree_codes, slots):
    """The same four functions as ree_storage_functions, one set per model month: ree_energy.ree_functions with
    `slots` (deck_dates.slots: dated modif.dat entries, plants in service). Returns lists by stage for fc / gh / evmin /
    evap (arrays R x 3), the 'limits' of ree_functions and the stored-energy maximum by slot."""
    import ree_energy as re_
    F = re_.ree_functions(ree_codes, slots)
    out, dev = _convex_coefficients(F, len(ree_codes), len(slots))
    return dict(fc_t=out["fc"], gh_t=out["gh"], evmin_t=out["evmin"], evap_t=out["evap"], limits=F["limits"],
                earmax_t=F["grid"]["EA"][:, :, -1], gh_full_t=F["grid"]["GHMAX"][:, :, -1],
                line_fit_deviation=dev)


def ree_storage_functions(ree_codes):
    """NEWAVE's storage-dependent REE functions for the SDDP, from the deck (ree_energy.py), as coefficients
    c0 + c1 e + c2 e^2 in e = stored energy / maximum, by calendar month (1-12) and REE:
      fc     correction of the controllable inflow energy (1 at 65% of the useful volume)   NEWAVE's 3-point parabola
      gh     maximum hydro generation, MW                                                    NEWAVE's 3-point parabola
      evmin  minimum-outflow energy, MW                       straight line (least squares through the three points)
      evap   evaporated energy, MW                            straight line (least squares through the three points)
    NEWAVE uses parabolas for all four. Here a parabola is kept only where it leaves the cost-to-go convex in the
    stored energy, so the Benders cuts stay valid: FC and GHmax are concave and enter as 'more water / more capacity
    with more storage'; the minimum-outflow requirement and the evaporation loss grow with storage, where only a
    straight line keeps convexity (a concave FC or GHmax parabola that came out convex would also fall back to it).
    Also: gamma (controllable share of the inflow, month x REE), fio_lines (run-of-river loss lines per REE),
    evmin_cost (penalid.dat VAZMIN, R$/MWh) and the tables for the workbook."""
    import ree_energy as re_
    F = re_.ree_functions(ree_codes)
    out, dev = _convex_coefficients(F, len(ree_codes), 12)
    out = {k: {mi + 1: v[mi] for mi in range(12)} for k, v in out.items()}
    lines, lines_tab = re_.fio_loss_lines(ree_codes)
    pen = 0.0
    for ln in open(os.path.join(DECK, "penalid.dat"), encoding="latin-1").read().splitlines():
        t = ln.split()
        if len(t) >= 2 and t[0] == "VAZMIN":
            pen = max(pen, float(t[1]))
    return dict(rees=list(ree_codes), fc=out["fc"], gh=out["gh"], evmin=out["evmin"], evap=out["evap"],
                gamma=re_.controllable_share(ree_codes), fio_lines=[lines[r] for r in ree_codes], evmin_cost=pen,
                table=F["table"], lines_table=lines_tab, line_fit_deviation=dev, earmax=F["earmax"], e65=F["e65"],
                grid=F["grid"])


def inflow_use(share, mu, alpha_t, losses_m, ree):
    """Turns the unusable share into multipliers on each REE's run-of-river (fio) and storable inflow, by calendar
    month: the submarket's unusable MW (share x mean ENA, less the withdrawals/evaporation already modelled) comes off
    the run-of-river inflow of its REEs in proportion to it; any excess comes off the storable inflow. (With the SIN
    share the total taken is the SIN residual less the modelled losses, placed submarket by submarket.)
    mu = {month: array R}, alpha_t = DataFrame 1-12 x REE, losses_m = DataFrame 1-12 x REE (mean MW).
    Returns ({month: fio multiplier array}, {month: storable multiplier array})."""
    rees = list(ree.index)
    sub = np.array([int(ree.at[r, "submarket"]) for r in rees])
    fio_u, sto_u = {}, {}
    for m in range(1, 13):
        mu_m = np.asarray(mu[m], float)
        a = alpha_t.loc[m, rees].values.astype(float)
        fu, su = np.ones(len(rees)), np.ones(len(rees))
        for k in np.unique(sub):
            j = sub == k
            want = float(share.at[m, k]) * mu_m[j].sum() - float(losses_m.loc[m, rees].values[j].sum())
            if want <= 0:
                continue
            fio = ((1 - a[j]) * mu_m[j]).sum()
            sto = (a[j] * mu_m[j]).sum()
            take = min(want, fio)
            fu[j] = 1 - (take / fio if fio > 0 else 0)
            rest = want - take
            if rest > 0 and sto > 0:
                su[j] = max(0.0, 1 - rest / sto)
        fio_u[m], sto_u[m] = fu, su
    return fio_u, sto_u


def vminop_config():
    """curva.dat first record (TIPO DE PENALIZACAO: 0-FIXA 1-MAXPEN; MES PENALIZACAO: 1 A 12; VMINOP SAZONAL NO
    PRE/POS: 0-NAO CONSIDERA 1-CONSIDERA): the three integers on the line after the 'XXX XXX XXX' header.
    Returns (tipo, mes_penalizacao, sazonal)."""
    lines = open(os.path.join(DECK, "curva.dat"), encoding="latin-1").read().splitlines()
    for i, ln in enumerate(lines):
        if ln.strip().startswith("XXX XXX XXX"):
            t = lines[i + 1].split()
            return int(t[0]), int(t[1]), int(t[2])
    raise ValueError("curva.dat: penalisation record not found")


def vminop(months, ree_codes):
    """curva.dat: VminOp safety curve (% of EARmax) per REE and month, and its penalty (R$/MWh). Months after the
    deck repeat its last year; REEs without a curve get NaN. Returns (penalty dict, DataFrame months x REE)."""
    lines = open(os.path.join(DECK, "curva.dat"), encoding="latin-1").read().splitlines()
    pen, curve, cur, sec = {}, {}, None, 0
    for ln in lines:
        s = ln.strip()
        if s.startswith("999"):
            sec = 1
            continue
        toks = s.split()
        if sec == 0 and len(toks) == 2 and toks[0].isdigit():
            try:
                pen[int(toks[0])] = float(toks[1])
            except ValueError:
                pass
        elif sec == 1 and len(toks) == 1 and toks[0].isdigit():
            cur = int(toks[0])
        elif sec == 1 and cur is not None and len(toks) == 13 and toks[0].isdigit():
            curve.setdefault(cur, {})[int(toks[0])] = [float(x) for x in toks[1:]]
    out = pd.DataFrame(np.nan, index=months, columns=ree_codes)
    for r in ree_codes:
        if r not in curve:
            continue
        ys = curve[r]
        for m in months:
            y = m.year if m.year in ys else (min(ys) if m.year < min(ys) else max(ys))
            out.at[m, r] = ys[y][m.month - 1]
    return pen, out


def _acc_productivity(plants):
    """Productivity of each plant plus the plants below it in the same REE (MW per m3/s)."""
    def acc(i):
        tot, j, seen, r0 = 0.0, i, set(), plants.at[i, "ree"]
        while j in plants.index and j not in seen:
            seen.add(j)
            if plants.at[j, "ree"] == r0:
                tot += plants.at[j, "rho"]
            j = plants.at[j, "downstream"]
        return tot
    return pd.Series({i: acc(i) for i in plants.index})


def water_losses(plants, months, acc=None, evaporation=True):
    """MW lost per REE and month: (a) dsvagua.dat withdrawals for consumptive uses (m3/s per plant, negative =
    withdrawal, years after the deck repeat its last year) and (b) reservoir evaporation (hidr.dat monthly
    coefficient, mm, x surface area at 65% of the useful volume from the volume-height and height-area polynomials),
    each x the accumulated productivity of the plant and those below it in its REE. Positive = lost.
    acc = accumulated productivity per plant to use instead (NEWAVE's: the whole cascade below the plant at 65% of
    the useful volume, ree_energy); evaporation=False leaves (b) out (then modelled as a function of storage)."""
    nw = _nw()
    acc = _acc_productivity(plants) if acc is None else acc
    out = pd.DataFrame(0.0, index=months, columns=sorted(plants.ree.unique()))
    detail = pd.DataFrame(0.0, index=months, columns=["withdrawals MW", "evaporation MW"])
    # (a) withdrawals
    rows = {}
    for ln in open(os.path.join(DECK, "dsvagua.dat"), encoding="latin-1").read().splitlines()[2:]:
        toks = ln.split()
        if len(toks) < 14 or not toks[0].isdigit():
            continue
        y, plant = int(toks[0]), int(toks[1])
        try:
            vals = [float(x) for x in toks[2:14]]
        except ValueError:
            continue
        rows.setdefault(plant, {}).setdefault(y, [0.0] * 12)
        rows[plant][y] = [a + b for a, b in zip(rows[plant][y], vals)]
    for plant, ys in rows.items():
        if plant not in plants.index:
            continue
        r, k = plants.at[plant, "ree"], acc.get(plant, 0.0)
        for m in months:
            y = m.year if m.year in ys else (min(ys) if m.year < min(ys) else max(ys))
            v = ys[y][m.month - 1]
            if y == min(ys) and v == 0.0 and m.month <= 2:     # the deck's first months before the study start
                same = [ys[yy][m.month - 1] for yy in sorted(ys) if yy > y]
                v = same[0] if same else v
            mw = -v * k
            out.at[m, r] += mw
            detail.at[m, "withdrawals MW"] += mw
    # (b) evaporation
    h = nw.Hidr.read(os.path.join(DECK, "hidr.dat")).cadastro
    mon = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]
    for i in (plants.index if evaporation else []):
        hr = h.loc[i]
        vmin, vmax = float(hr.volume_minimo or 0), float(hr.volume_maximo or 0)
        if vmax <= vmin:
            continue
        vol = vmin + 0.65 * (vmax - vmin)
        cota = sum(float(hr[f"a{k}_volume_cota"] or 0) * vol ** k for k in range(5))
        area = sum(float(hr[f"a{k}_cota_area"] or 0) * cota ** k for k in range(5))   # km2
        if not np.isfinite(area) or area <= 0:
            continue
        r, k = plants.at[i, "ree"], acc.get(i, 0.0)
        for m in months:
            mm = float(hr[f"evaporacao_{mon[m.month - 1]}"] or 0)
            q = mm / 1000 * area * 1e6 / (m.days_in_month * 86400)        # m3/s
            mw = q * k
            out.at[m, r] += mw
            detail.at[m, "evaporation MW"] += mw
    return out, detail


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
    has = load.sum(axis=1) > 0      # only months the deck has a market for (empty pre-study rows stay empty)
    load = load.add(additional_loads().reindex(index=load.index, columns=load.columns).fillna(0).mul(has, axis=0))
    return load, nonsim, lim, deficit


def additional_loads(detail=False):
    """c_adic.dat additional loads (MWmed), added to sistema.dat's market as NEWAVE does: ANDE (Paraguay's Itaipu
    share, SE), CONS.ITAIPU and the MMGD load blocks (the global-load convention: MMGD is in the load here and in the
    non-simulated generation of sistema.dat, so leaving it out double counts it as supply). Months before the deck
    start (zeros in the first year) take the same month of the next year (detail only; system_tables adds them
    only where sistema.dat has a market). Returns months x submarket (or detail)."""
    rows, cur = [], None
    for line in open(os.path.join(DECK, "c_adic.dat"), encoding="latin-1"):
        f = line.split()
        if not f or f[0] in ("XXX",) or f[0].startswith("XXX") or f[0] == "999":
            continue
        if f[0].isdigit() and len(f[0]) <= 2 and not f[0].startswith("20"):
            cur = (int(f[0]), " ".join(f[2:]))
            continue
        if cur and (f[0].isdigit() or f[0] == "POS") and len(f) == 13:
            if f[0] == "POS":
                continue
            y = int(f[0])
            for mth, v in enumerate(f[1:], 1):
                rows.append((cur[0], cur[1], pd.Timestamp(y, mth, 1), float(v)))
    df = pd.DataFrame(rows, columns=["sub", "name", "data", "valor"])
    y0 = df.data.dt.year.min()
    for (sub, nm), g in df.groupby(["sub", "name"]):
        for i, r in g[(g.data.dt.year == y0) & (g.valor == 0)].iterrows():
            nxt = g[(g.data == r.data + pd.DateOffset(years=1))].valor
            if len(nxt):
                df.at[i, "valor"] = float(nxt.iloc[0])
    if detail:
        return df.pivot_table(index="data", columns="name", values="valor", aggfunc="sum")
    return df.pivot_table(index="data", columns="sub", values="valor", aggfunc="sum")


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
        if DROP_PRESTUDY and (piv.index >= DECK_START).any():      # pre-study months are padding (see by_month)
            piv = piv[piv.index >= DECK_START]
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


DROP_PRESTUDY = True      # by_month ignores the deck rows dated before its first study month (padding)


def by_month(tab, months):
    """Value for each model month: the deck's value for that month; months after the deck's last year use the same
    calendar month of the last year (held flat)."""
    tab = tab.copy()
    tab = tab[[pd.Timestamp(i).year < 2100 for i in tab.index]]   # the deck's year 9999 = post-study rows
    tab.index = pd.to_datetime(tab.index)
    tab = tab[(tab.sum(axis=1) > 0)]
    # the deck's first calendar year also has rows for the months BEFORE the study starts (dger.dat MES INICIO DO
    # ESTUDO; Jan-Feb 2026 in the PMO March 2026 deck). They are padding - sistema.dat's non-simulated generation and
    # pee.csv's wind/solar repeat the first study month there (PCH 2898 2898 2898, PCT 1260 1260 1260) - so a
    # back-test month of January or February took March's wind, solar, small hydro and biomass (net load about
    # 3-5 GW too high). Drop them: a month before the deck then takes the same calendar month of the next year.
    if DROP_PRESTUDY and (tab.index >= DECK_START).any():
        tab = tab[tab.index >= DECK_START]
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
        from_ons = i in cvu_src
        if from_ons and ct.at[i, "usina_existente"] == "NE" and cvu_src[i] == 0 and cl.get(i, 0) > 0:
            # a plant not yet built that ONS lists at CVU 0 (e.g. Portocem I, 1.6 GW from Oct 2026, deck 707): taken as
            # 'not declared yet' (ASSUMPTION), the deck value is used so it does not enter the merit order for free
            cvu, from_ons = cl.get(i), False
        rows.append(dict(plant=i, name=ct.at[i, "nome_usina"].strip(), submarket=int(ct.at[i, "submercado"]),
                         status=ct.at[i, "usina_existente"], mw_installed=float(b.potencia_instalada),
                         mw_avail=float(avail), fcmax=float(b.fator_capacidade_maximo), teif=float(b.teif),
                         ip=float(b.indisponibilidade_programada), cvu=float(cvu) if pd.notna(cvu) else np.nan,
                         cvu_source="ONS" if from_ons else "deck",
                         **{f"gmin_{m}": float(gmin.at[i, m]) if m in gmin.columns else 0.0 for m in range(1, 14)}))
    th = pd.DataFrame(rows).set_index("plant")
    th = th[th.cvu.notna()]
    return th, cvu_info


DECK_START = pd.Timestamp("2026-03-01")       # first study month of the PMO March 2026 deck (dger.dat)

# Risk aversion of the official NEWAVE by PMO month (back-tests only): (first month NOT covered, (alpha, lambda)).
# CPAMP: CVaR (50%, 35%) until the PMO of Dec 2022, (25%, 35%) from Jan 2023, and (15%, 40%) together with the hybrid
# NEWAVE (individual plants) from Jan 2025 = the deck's cvar.dat. NOT YET CHECKED AGAINST AN OPENED DOCUMENT (gov.br is
# not reachable from the Claude sandbox; the pairs come from search summaries of the CPAMP workshop papers of 2022,
# MME's 'Item 5 CT PMO/PLD - Avaliacao do Nivel de Aversao ao Risco' and the CMSE minutes): verify with a probe in
# Actions (or the cvar.dat of a 2023 / 2024 deck) before relying on it.
CVAR_HISTORY = [(pd.Timestamp("2023-01-01"), (0.50, 0.35)), (pd.Timestamp("2025-01-01"), (0.25, 0.35))]


def cvar_params(deck_pair):
    """(alpha, lambda) of NEWAVE's CVaR: the deck's pair, or in a back-test as of a month before the deck's
    methodology (AS_OF) the pair in force in that PMO (CVAR_HISTORY). Returns (alpha, lambda, source text)."""
    if AS_OF is not None:
        for until, pair in CVAR_HISTORY:
            if AS_OF < until:
                return pair[0], pair[1], f"CPAMP pair in force in the PMO of {AS_OF:%b %Y}"
    return deck_pair[0], deck_pair[1], "deck cvar.dat"


def deck_schedules_active(mode="auto"):
    """expt.dat / manutt.dat of the deck hold dated schedules (2026-28) that were published with the March 2026 PMO.
    'auto': used unless the run is a back-test as of a date before that PMO (nothing published after AS_OF may be
    used); 'always' / 'never' force it (sensitivity runs)."""
    if mode == "always":
        return True
    if mode == "never":
        return False
    return AS_OF is None or AS_OF >= DECK_START


def _dger_int(label):
    """First integer after `label` on its line of dger.dat (None if the line is missing)."""
    import re
    for line in open(os.path.join(DECK, "dger.dat"), encoding="latin-1"):
        if label in line:
            m = re.search(r"-?\d+", line[len(label):] if line.startswith(label) else line.split(label, 1)[1])
            return int(m.group()) if m else None
    return None



# Plants whose deck GTMIN is a Jul-Dec must-run renewed each year, but whose LAST expt entry (Jul 2030) has no end date, which
# would make it bind all year from 2031. For these the open-ended entry applies Jul-Dec only and Jan-Jun keeps the term.dat
# 'D+' value, as in 2027-30 (NT BARCARENA = CELBA 2: 580.83 MW Jul-Dec, 290.42 Jan-Jun; the PDE 2035 deck renews the same
# Jul-Dec entry every year to 2039).
SEASONAL_GTMIN = {240}

def deck_thermal_schedules(th, months):
    """The deck's dated thermal data that the base term.dat row does not carry, for the PMO plants in `th`:
      expt.dat  POTEF (MW), FCMAX (%), TEIFT (%), IPTER (%) and GTMIN (MW), each valid from MI/AI to MF/AF (open end
                if blank; outside the dates the term.dat value applies, as in NEWAVE);
      manutt.dat  unit maintenance (start date, days, MW out). dger.dat 'No. ANOS MANUT.UTE'S' = 1: the first study
                year (Mar 2026 - Feb 2027) takes each listed plant's programmed unavailability from the file (month
                average MW out / available MW, REPLACING IPTER for those plants in those months - NEWAVE's rule as
                I recall it from its manual, not verified against a primary text: ASSUMPTION; ONS's own expt GTMIN values
                for the same plants fall by the same MW-days, e.g. ATLANTICO Jul-Aug 2026, which supports it).
    Returns (avail months x plant MW, gmin months x plant MW, info dict). gmin is expt GTMIN where in force, else the
    term.dat column of the month (2026) or its 'D+' column; GTMIN is clipped to availability by the solver."""
    nw = _nw()
    ex = nw.Expt.read(os.path.join(DECK, "expt.dat")).expansoes
    mt = nw.Manutt.read(os.path.join(DECK, "manutt.dat")).manutencoes
    n_years = _dger_int("ANOS MANUT") or 1
    win_end = DECK_START + pd.DateOffset(years=n_years)

    def inforce(e, kind, m):
        r = e[e.tipo == kind]
        hit = r[(r.data_inicio <= m) & (r.data_fim.isna() | (r.data_fim >= m))]
        return float(hit.sort_values("data_inicio").modificacao.iloc[-1]) if len(hit) else None

    out_mw = {}                       # (plant, month) -> maintenance MW-average
    for _, r in mt.iterrows():
        d0, d1 = r.data_inicio, r.data_inicio + pd.Timedelta(days=int(r.duracao))
        for m in pd.date_range(d0.replace(day=1), d1, freq="MS"):
            lo, hi = max(d0, m), min(d1, m + pd.offsets.MonthBegin(1))
            days = max(0.0, (hi - lo).days)
            out_mw[(int(r.codigo_usina), m)] = out_mw.get((int(r.codigo_usina), m), 0.0) + r.potencia * days / m.days_in_month
    in_file = set(mt.codigo_usina.astype(int))
    avail, gmin = {}, {}
    n_man = 0
    for j in th.index:
        i = int(j) if not isinstance(j, str) else None
        if i is None:
            continue
        b = th.loc[j]
        e = ex[ex.codigo_usina == i]
        a_s, g_s = [], []
        for m in months:
            pot = inforce(e, "POTEF", m)
            pot = b.mw_installed if pot is None else pot
            fc = inforce(e, "FCMAX", m)
            fc = b.fcmax if fc is None else fc
            teif = inforce(e, "TEIFT", m)
            teif = b.teif if teif is None else teif
            ip = inforce(e, "IPTER", m)
            ip = b.ip if ip is None else ip
            full = max(0.0, pot * fc / 100 * (1 - teif / 100))
            if i in in_file and DECK_START <= m < win_end:
                red = out_mw.get((i, m), 0.0)
                av = max(0.0, full - red * (1 - teif / 100))
                n_man += red > 0
            else:
                av = full * (1 - ip / 100)
            gm = inforce(e, "GTMIN", m)
            if gm is not None and i in SEASONAL_GTMIN and m.month <= 6:
                r = e[(e.tipo == "GTMIN") & (e.data_inicio <= m)].sort_values("data_inicio")
                if len(r) and pd.isna(r.data_fim.iloc[-1]) and r.data_inicio.iloc[-1].month == 7:
                    gm = None                 # open-ended Jul-Dec must-run entry: Jan-Jun keeps the term.dat value
            if gm is None:
                gm = float(b[f"gmin_{m.month}"]) if m.year == 2026 else float(b["gmin_13"])
            a_s.append(av)
            g_s.append(min(gm, av))
        avail[j], gmin[j] = a_s, g_s
    return (pd.DataFrame(avail, index=months), pd.DataFrame(gmin, index=months),
            dict(plants_with_maintenance=len(in_file & set(th.index)), plant_months_reduced=int(n_man),
                 maintenance_window=f"{DECK_START:%b %Y} - {(win_end - pd.DateOffset(months=1)):%b %Y}"))


def adterm_dispatch(months, plants):
    """GNL anticipated dispatch (adterm.dat), if the deck switches it on (dger.dat 'DESP. ANTEC. GNL' = 1): per plant,
    the generation (MW, mean over the file's patamares) already decided for the first `lag` study months (line k = month
    k of the study). Returns (DataFrame months x plant MW, NaN = not fixed; info). The PMO March 2026 deck has the flag
    at 0 and its two entries (Santa Cruz Nova, Porto de Sergipe I; lag 2) are all zero, so nothing is fixed here.
    The lagged DECISION for later stages (state variable with cut gradients) is not built: see the model notes."""
    flag = _dger_int("DESP. ANTEC.") or 0
    ad = _nw().Adterm.read(os.path.join(DECK, "adterm.dat")).despachos
    tab = pd.DataFrame(np.nan, index=months, columns=list(plants))
    n_fixed = 0
    if flag == 1 and ad is not None and len(ad):
        for (code, lag), g in ad.groupby(["codigo_usina", "lag"]):
            k = int(lag) - 1
            if code in tab.columns and 0 <= k < len(months):
                tab.iloc[k, tab.columns.get_loc(code)] = float(g.valor.mean())
                n_fixed += 1
    nz = float(ad.valor.abs().sum()) if ad is not None and len(ad) else 0.0
    return tab, dict(flag=flag, plants=int(ad.codigo_usina.nunique()) if ad is not None and len(ad) else 0,
                     lags=int(ad.lag.max()) if ad is not None and len(ad) else 0, sum_abs_MW=nz, fixed_plant_months=n_fixed)


# ONS 'geracao_termica_despacho_2_ho' (hourly, MWmed, per plant: generation by dispatch reason, programmed and verified)
OOM_DATASET = "geracao_termica_despacho_2_ho"
OOM_COLS = {"verifrazaoeletrica": "electrical reason", "verifgarantiaenergetica": "energy security (CMSE)",
            "verifgfom": "GFOM (fuel-shortfall compensation)", "verifreposicaoperdas": "replacement of losses",
            "verifreservapotencia": "power reserve", "verifgsub": "substitution of a plant short of fuel",
            "verifunitcommitment": "unit commitment (DESSEM ramps/min times)"}
OOM_FIXED = ["verifrazaoeletrica", "verifgarantiaenergetica", "verifgfom", "verifreposicaoperdas", "verifreservapotencia"]


def ons_dispatch_month(y, m, cache_dir=None):
    """One month of ONS thermal dispatch by reason (per plant, hourly), or None."""
    return ons_parquet(OOM_DATASET, f"GERACAO_TERMICA_DESPACHO-2_{y}_{m:02d}", cache_dir)


def out_of_merit_known(as_of, days=28, cache_dir=None, columns=None):
    """Thermal generation ONS dispatched outside the merit order for electrical / energy-security reasons, as known
    at `as_of`: per plant (deck code), the mean MW of the `days` full days BEFORE as_of (verified generation by reason,
    the hourly open data, nothing on or after as_of). Used only as an optional, labelled fixed inflexible generation:
    NEWAVE itself does not dispatch such plants, so it never sets the price. Returns (Series MW by plant, info)."""
    columns = columns or OOM_FIXED
    end = pd.Timestamp(as_of).normalize()
    start = end - pd.Timedelta(days=days)
    frames = []
    for per in sorted({(start.year, start.month), ((end - pd.Timedelta(days=1)).year, (end - pd.Timedelta(days=1)).month)}):
        d = ons_dispatch_month(per[0], per[1], cache_dir)
        if d is not None:
            frames.append(d)
    if not frames:
        return pd.Series(dtype=float), dict(days=0)
    d = pd.concat(frames)
    d = d[(pd.to_datetime(d.din_instante) >= start) & (pd.to_datetime(d.din_instante) < end)]
    if d.empty:
        return pd.Series(dtype=float), dict(days=0)
    cols = ["val_" + c for c in columns]
    for c in cols:
        d[c] = pd.to_numeric(d[c].astype(str), errors="coerce").fillna(0.0)
    hrs = d.din_instante.nunique()
    s = d.groupby("cod_usinaplanejamento")[cols].sum().sum(axis=1) / hrs
    return s[s > 0], dict(days=round(hrs / 24, 1), window=f"{start:%Y-%m-%d} to {(end - pd.Timedelta(days=1)):%Y-%m-%d}",
                          total_MW=round(float(s.sum()), 1), plants=int((s > 0).sum()))


# ------------------------------------------------------------------ PDE 2035 (EPE) expansion
PDE =os.path.join(HERE, "pde2035")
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
