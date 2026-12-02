"""Probe (one-off, run from GitHub Actions): where can forecast inflows / forecast rainfall for the first 1-2 months
of the Brazil NEWAVE model come from?  Reachability + contents only; writes results to
discovery_archive/results/newave_inflow_forecast/ (PROBE.md log + sample files).  Keyless.  TLS is always verified.

A. ONS / CCEE forecast inflows: ONS S3 dataset list (keyword scan), dados.ons.org.br CKAN, CCEE acervo and
   dadosabertos, SINtegre, ons.org.br pages; ons S3 files that could hold forecast flows (dessem_operacaohidro,
   programacao_x_previsao, grandezas_fluviometricas_di, precipitacao_estacao_di).
B. Weather: ECMWF open data S3 (ifs/aifs-ens, enfo, depth of archive), NOAA GEFS (pgrb2sp25 APCP) and GFS,
   GEFSv12 reforecast (apcp_sfc), CPTEC/INPE ftp, INMET API.  Samples one GEFS and one ECMWF total-precipitation
   field over Brazil by HTTP range request (idx -> byte range) and decodes it with eccodes (pip eccodes) if present.
Usage: python3 NEWAVE_INFLOW_FORECAST_PROBE.py [outdir]
"""
import io, json, os, re, sys, time, datetime as dt
import requests

OUT = sys.argv[1] if len(sys.argv) > 1 else "discovery_archive/results/newave_inflow_forecast"
os.makedirs(OUT, exist_ok=True)
LOG = []
S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (research probe; github actions)"
TODAY = dt.datetime.now(dt.timezone.utc).date()
KW = re.compile(r"prev|vaz|chuv|precip|ena|decomp|pmo|prevs|cenario|afluen|hidrolog", re.I)


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    LOG.append(s)


def get(url, **kw):
    kw.setdefault("timeout", 40)
    try:
        r = S.get(url, **kw)
        return r
    except Exception as e:
        log("   ERR", url, type(e).__name__, str(e)[:120])
        return None


def probe(url, show=300, **kw):
    r = get(url, **kw)
    if r is None:
        log("UNREACHABLE", url)
        return None
    log(f"HTTP {r.status_code} {len(r.content)} B  {url}  [{r.headers.get('content-type','')}]")
    if show:
        log("   ", r.text[:show].replace("\n", " ") if "text" in r.headers.get("content-type", "") or "xml" in r.headers.get("content-type", "") else "(binary)")
    return r


def s3_list(bucket_url, prefix, delimiter="/", maxkeys=1000, token=None):
    p = {"list-type": 2, "prefix": prefix, "max-keys": maxkeys}
    if delimiter:
        p["delimiter"] = delimiter
    if token:
        p["continuation-token"] = token
    r = get(bucket_url, params=p)
    if r is None or r.status_code != 200:
        log("   list failed", bucket_url, prefix, getattr(r, "status_code", None))
        return [], [], None
    t = r.text
    keys = re.findall(r"<Key>([^<]*)</Key><LastModified>([^<]*)</LastModified>.*?<Size>(\d+)</Size>", t)
    pre = re.findall(r"<Prefix>([^<]*)</Prefix>", t)
    nxt = re.search(r"<NextContinuationToken>([^<]*)<", t)
    return keys, [x for x in pre if x != prefix], (nxt.group(1) if nxt else None)


# ---------------------------------------------------------------- A. ONS / CCEE
log("=== A1. ONS open-data S3: dataset names (keyword scan) ===")
ONS = "https://ons-aws-prod-opendata.s3.amazonaws.com/"
keys, pre, _ = s3_list(ONS, "dataset/", maxkeys=1000)
names = [p.split("/")[-2] for p in pre]
log(len(names), "datasets;", "keyword hits:", [n for n in names if KW.search(n)])
for ds in ["dessem_operacaohidro", "programacao_x_previsao", "grandezas_fluviometricas_di", "precipitacao_estacao_di",
           "ena_ree_di", "cophi", "res_volumeespera"]:
    k, _, _ = s3_list(ONS, f"dataset/{ds}/", delimiter=None, maxkeys=1000)
    log(f"-- {ds}: {len(k)} files; first/last:", [x[0].split('/')[-1] + ' ' + x[1][:10] for x in (k[:2] + k[-2:])])
# root-level prefixes other than dataset/
_, rootp, _ = s3_list(ONS, "", maxkeys=100)
log("ONS bucket root prefixes:", rootp)
for ds, pat in [("precipitacao_estacao_di", r"Observada-2026\.csv"), ("grandezas_fluviometricas_di", r"2026\.csv")]:
    k, _, _ = s3_list(ONS, f"dataset/{ds}/", delimiter=None)
    f = [x for x in k if re.search(pat, x[0])]
    if f:
        r = get(ONS + f[0][0], headers={"Range": "bytes=0-3000"})
        if r is not None:
            log(f"sample {f[0][0]} (last-modified {f[0][1]}):\n" + r.text[:1200])

log("\n=== A2. ONS / CCEE portals (reachability + dataset search) ===")
for u in ["https://dados.ons.org.br/api/3/action/package_list",
          "https://dados.ons.org.br/api/3/action/package_search?q=previs&rows=50",
          "https://dados.ons.org.br/api/3/action/package_search?q=vaz&rows=50",
          "https://dados.ons.org.br/dataset",
          "https://www.ons.org.br/Paginas/resultados-da-operacao/previsoes",
          "https://www.ons.org.br/Paginas/resultados-da-operacao/historico-da-operacao/previsao_vazoes.aspx",
          "https://www.ons.org.br/paginas/energia-agora/",
          "https://sintegre.ons.org.br/",
          "https://apps05.ons.org.br/",
          "https://www.ccee.org.br/acervo-ccee",
          "https://www.ccee.org.br/web/guest/precos/painel-precos",
          "https://dadosabertos.ccee.org.br/api/3/action/package_list",
          "https://dadosabertos.ccee.org.br/api/3/action/package_search?q=decomp",
          "https://dadosabertos.ccee.org.br/api/3/action/package_search?q=vaz",
          "https://www.ccee.org.br/documents/80415/919464/"]:
    r = probe(u, show=500)
    if r is not None and r.status_code == 200 and "package_" in u:
        try:
            j = r.json()["result"]
            if isinstance(j, dict):
                for p in j.get("results", []):
                    log("   pkg:", p.get("name"), "|", p.get("title"), "|", [x.get("format") for x in p.get("resources", [])][:6])
            else:
                log("   packages:", [x for x in j if KW.search(x)])
        except Exception as e:
            log("   parse", e)
log("(SINtegre/PMO files, prevs.dat, 'Relatorio PMO' PDFs: note whether any URL above returns a login page or HTTP 200 with files)")

# ---------------------------------------------------------------- B. weather
log("\n=== B1. ECMWF open data on AWS (ecmwf-forecasts, eu-central-1) ===")
EC = "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/"
_, days, _ = s3_list(EC, "", maxkeys=1000)
log("date prefixes: n =", len(days), "first", days[:2], "last", days[-2:])
tok, alld = None, []
d0 = None
for back in range(0, 4):
    d = (TODAY - dt.timedelta(days=back)).strftime("%Y%m%d")
    _, cyc, _ = s3_list(EC, f"{d}/", maxkeys=20)
    if cyc:
        log("latest run date", d, "cycles:", cyc)
        d0 = d
        break
if d0:
    for cyc in ["00z"]:
        _, streams, _ = s3_list(EC, f"{d0}/{cyc}/")
        log("streams:", streams)
        for st in ["ifs/0p25/enfo/", "aifs-ens/0p25/enfo/", "ifs/0p25/oper/"]:
            k, _, nxt = s3_list(EC, f"{d0}/{cyc}/{st}", delimiter=None, maxkeys=1000)
            gr = [x for x in k if x[0].endswith(".grib2") or x[0].endswith(".index")]
            steps = sorted({int(m.group(1)) for x in k for m in [re.search(r"-(\d+)h-", x[0])] if m})
            log(f"  {st}: {len(k)} keys (page1), steps h: {steps[:3]}..{steps[-3:]}, e.g. {[ (x[0].split('/')[-1], x[2]) for x in k[:2]]}")
    # sample total precipitation (param tp, type pf/cf/fc) from the ENS file at step 24h via its .index
    for st, fn in [("ifs/0p25/enfo", f"{d0}00z".replace("00z", "0000") + "00-24h-enfo-ef")]:
        base = f"{EC}{d0}/00z/{st}/{d0}000000-24h-enfo-ef"
        ri = get(base + ".index")
        if ri is not None and ri.status_code == 200:
            rows = [json.loads(l) for l in ri.text.splitlines() if l.strip()]
            tp = [x for x in rows if x.get("param") == "tp"]
            log(f"  ENS 24h index: {len(rows)} records, tp records: {len(tp)} types {sorted({x.get('type') for x in tp})}")
            sel = tp[:1]  # the -ef file holds perturbed members (pf); control is in -cf
            if sel:
                x = sel[0]
                rg = f"bytes={x['_offset']}-{x['_offset'] + x['_length'] - 1}"
                rr = get(base + ".grib2", headers={"Range": rg})
                if rr is not None:
                    open(os.path.join(OUT, "ecmwf_tp_24h_pf.grib2"), "wb").write(rr.content)
                    log("  saved ecmwf_tp_24h_pf.grib2", len(rr.content), "B (global 0.25 deg, first perturbed member, tp accumulated m)")

log("\n=== B2. NOAA GEFS / GFS on AWS ===")
GEFS = "https://noaa-gefs-pds.s3.amazonaws.com/"
for back in range(0, 3):
    d = (TODAY - dt.timedelta(days=back)).strftime("%Y%m%d")
    k, _, _ = s3_list(GEFS, f"gefs.{d}/00/atmos/pgrb2sp25/", delimiter=None, maxkeys=1000)
    if k:
        fs = sorted({int(m.group(1)) for x in k for m in [re.search(r"\.f(\d{3})$", x[0])] if m})
        mem = sorted({m.group(1) for x in k for m in [re.search(r"/(ge\w+)\.t00z", x[0])] if m})
        log(f"GEFS {d} 00z pgrb2sp25: {len(k)} keys, members {mem[:4]}..{len(mem)}, lead h {fs[:2]}..{fs[-2:]}")
        base = GEFS + f"gefs.{d}/00/atmos/pgrb2sp25/geavg.t00z.pgrb2s.0p25.f024"
        ri = get(base + ".idx")
        if ri is not None and ri.status_code == 200:
            lines = ri.text.splitlines()
            ap = [i for i, l in enumerate(lines) if ":APCP:" in l]
            log("  idx APCP lines:", [lines[i] for i in ap])
            if ap:
                i = ap[0]
                a = int(lines[i].split(":")[1])
                b = int(lines[i + 1].split(":")[1]) - 1 if i + 1 < len(lines) else ""
                rr = get(base, headers={"Range": f"bytes={a}-{b}"})
                if rr is not None:
                    open(os.path.join(OUT, "gefs_geavg_apcp_f024.grib2"), "wb").write(rr.content)
                    log("  saved gefs_geavg_apcp_f024.grib2", len(rr.content), "B")
        break
GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com/"
k, p, _ = s3_list(GFS, f"gfs.{(TODAY - dt.timedelta(days=1)).strftime('%Y%m%d')}/00/atmos/", delimiter=None, maxkeys=5)
log("GFS sample keys:", [x[0] for x in k[:3]])

log("\n=== B3. GEFSv12 reforecast (back-test archive) ===")
RF = "https://noaa-gefs-retrospective.s3.amazonaws.com/"
_, yrs, _ = s3_list(RF, "GEFSv12/reforecast/")
log("years:", [y.split('/')[-2] for y in yrs][:2], "..", [y.split('/')[-2] for y in yrs][-2:], "n =", len(yrs))
_, inits, _ = s3_list(RF, "GEFSv12/reforecast/2019/")
log("2019 init dates:", len(inits), inits[:3])
k, _, _ = s3_list(RF, "GEFSv12/reforecast/2019/2019010100/c00/Days:1-10/", delimiter=None, maxkeys=1000)
log("apcp files:", [(x[0].split('/')[-1], x[2]) for x in k if "apcp" in x[0]])
_, mem, _ = s3_list(RF, "GEFSv12/reforecast/2019/2019010100/")
log("members:", [m.split('/')[-2] for m in mem])
k, _, _ = s3_list(RF, "GEFSv12/reforecast/2020/", maxkeys=3)
log("2020 present:", bool(k))

log("\n=== B4. Brazilian weather: CPTEC/INPE, INMET ===")
for u in ["https://ftp.cptec.inpe.br/modelos/tempo/", "https://ftp.cptec.inpe.br/modelos/tempo/ETA/",
          "https://dataserver.cptec.inpe.br/dataserver_modelos/", "https://www.cptec.inpe.br/",
          "https://apitempo.inmet.gov.br/estacoes/T", "https://portal.inmet.gov.br/",
          "https://prevnow.cptec.inpe.br/", "https://clima1.cptec.inpe.br/", "https://www.climatempo.com.br/",
          "https://www.ncei.noaa.gov/products/weather-climate-models/global-ensemble-forecast"]:
    probe(u, show=250)

# ---------------------------------------------------------------- decode samples
log("\n=== C. decode samples over Brazil (needs eccodes) ===")
POINTS = {"Furnas": (-20.67, -46.31), "Itaipu": (-25.41, -54.59), "Tres Marias": (-18.21, -45.26),
          "Tucurui": (-3.83, -49.65), "Foz do Areia": (-26.0, -51.67), "Sobradinho": (-9.43, -40.83)}
try:
    import eccodes as ec
    for fn in ["ecmwf_tp_24h_pf.grib2", "gefs_geavg_apcp_f024.grib2"]:
        p = os.path.join(OUT, fn)
        if not os.path.exists(p):
            continue
        with open(p, "rb") as f:
            gid = ec.codes_grib_new_from_file(f)
            ni, nj = ec.codes_get(gid, "Ni"), ec.codes_get(gid, "Nj")
            la0, la1 = ec.codes_get(gid, "latitudeOfFirstGridPointInDegrees"), ec.codes_get(gid, "latitudeOfLastGridPointInDegrees")
            lo0 = ec.codes_get(gid, "longitudeOfFirstGridPointInDegrees")
            dx, dy = ec.codes_get(gid, "iDirectionIncrementInDegrees"), ec.codes_get(gid, "jDirectionIncrementInDegrees")
            v = ec.codes_get_values(gid).reshape(nj, ni)
            log(f"{fn}: {ni}x{nj}, lat {la0}..{la1}, lon0 {lo0}, step {ec.codes_get(gid,'stepRange')}, units {ec.codes_get(gid,'units')}")
            for nm, (la, lo) in POINTS.items():
                i = int(round(((lo % 360) - lo0) / dx)) % ni
                j = int(round((la0 - la) / dy))
                log(f"   {nm:12s} lat {la} lon {lo}: value {float(v[j, i]):.4f}")
            ec.codes_release(gid)
except Exception as e:
    log("decode skipped:", type(e).__name__, e)

open(os.path.join(OUT, "PROBE.md"), "w").write("```\n" + "\n".join(LOG) + "\n```\n")
log("done; wrote", os.path.join(OUT, "PROBE.md"))
