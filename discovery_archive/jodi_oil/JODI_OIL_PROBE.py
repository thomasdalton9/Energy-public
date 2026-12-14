"""Probe 1 for global_oil/JODI_OIL_SUPPLY_EXPORTS.py: structure of the JODI Oil world files and the reachable
fallbacks (EIA API v2 international, OPEC MOMR, SOMO, Oman MEM). Results -> discovery_archive/results/jodi_oil/."""
import io, os, re, sys, json, zipfile, traceback
import pandas as pd, requests

OUT = "discovery_archive/results/jodi_oil"
os.makedirs(OUT, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
LOG = open(f"{OUT}/probe1_log.txt", "w")


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    LOG.write(s + "\n")
    LOG.flush()


def jodi():
    base = "https://www.jodidata.org/_resources/files/downloads/oil-data/"
    for kind, fn in (("primary", "world_primary_csv.zip"), ("secondary", "world_secondary_csv.zip")):
        r = requests.get(base + fn, headers=UA, timeout=600)
        log(kind, r.status_code, len(r.content), r.headers.get("Last-Modified"))
        z = zipfile.ZipFile(io.BytesIO(r.content))
        log(z.namelist())
        m = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        d = pd.read_csv(z.open(m), dtype=str)
        log(kind, d.shape, list(d.columns))
        log(d.head(3).to_string())
        for c in ("ENERGY_PRODUCT", "FLOW_BREAKDOWN", "UNIT_MEASURE", "ASSESSMENT_CODE"):
            if c in d:
                log(c, d[c].value_counts(dropna=False).to_dict())
        log("REF_AREA n", d["REF_AREA"].nunique(), sorted(d["REF_AREA"].unique()))
        log("TIME range", d["TIME_PERIOD"].min(), d["TIME_PERIOD"].max())
        d["v"] = pd.to_numeric(d["OBS_VALUE"], errors="coerce")
        d["date"] = pd.to_datetime(d["TIME_PERIOD"], format="%Y-%m", errors="coerce")
        if kind == "primary":
            s = d[(d.ENERGY_PRODUCT == "CRUDEOIL") & (d.FLOW_BREAKDOWN == "INDPROD") & (d.UNIT_MEASURE == "KBD")]
            g = s[s.v > 0].groupby("REF_AREA")["date"].agg(["min", "max", "count"])
            g["maxall"] = s.groupby("REF_AREA")["date"].max()
            g.to_csv(f"{OUT}/jodi_crude_prod_by_area.csv")
            log(g.to_string())
        t = d.groupby(["ENERGY_PRODUCT", "FLOW_BREAKDOWN", "UNIT_MEASURE"]).size()
        t.to_csv(f"{OUT}/jodi_{kind}_triples.csv")
        log(t.to_string())


def get(url, **kw):
    try:
        r = requests.get(url, headers=UA, timeout=60, **kw)
        log("GET", url.split("api_key=")[0], r.status_code, len(r.content), r.headers.get("Content-Type"))
        return r
    except Exception as e:
        log("GET", url.split("api_key=")[0], "FAILED", type(e).__name__, str(e)[:150])
        return None


def eia():
    key = os.environ.get("EIA_API_KEY")
    if not key:
        log("no EIA key")
        return
    base = "https://api.eia.gov/v2/international"
    for sub in ("", "/facet/productId", "/facet/activityId", "/facet/unit", "/facet/countryRegionId"):
        r = get(f"{base}{sub}?api_key={key}")
        if r is not None and r.ok:
            j = r.json()
            log(sub or "root", json.dumps(j.get("response", j))[:6000])
    for act, prod, name in ((1, 57, "crude prod"), (4, 57, "crude exports")):
        url = (f"{base}/data/?api_key={key}&frequency=monthly&data[0]=value&facets[productId][]={prod}&facets[activityId][]={act}"
               f"&facets[countryRegionId][]=IRQ&facets[countryRegionId][]=ARE&facets[countryRegionId][]=IRN&facets[countryRegionId][]=OMN"
               f"&facets[countryRegionId][]=QAT&sort[0][column]=period&sort[0][direction]=desc&length=40")
        r = get(url)
        if r is not None:
            log(name, r.text[:2500])
    for act in (1, 4):
        url = (f"{base}/data/?api_key={key}&frequency=monthly&data[0]=value&facets[productId][]=57&facets[activityId][]={act}"
               f"&start=2025-06&sort[0][column]=period&sort[0][direction]=desc&length=5000")
        r = get(url)
        if r is not None and r.ok:
            df = pd.DataFrame(r.json()["response"]["data"])
            log("activity", act, "rows", len(df), "total", r.json()["response"].get("total"))
            if len(df):
                log(df.groupby(["countryRegionId", "countryRegionName", "unit"])["period"].max().to_string())


def opec():
    r = get("https://www.opec.org/opec_web/en/publications/338.htm")
    if r is not None and r.ok:
        links = sorted(set(re.findall(r'href="([^"]+)"', r.text)))
        log("OPEC links", [l for l in links if re.search(r"momr|MOMR|static_files|assets", l, re.I)][:80])
        open(f"{OUT}/opec_338.html", "w").write(r.text[:200000])
    for u in ("https://www.opec.org/assets/assetdb/momr-december-2025.pdf",
              "https://www.opec.org/opec_web/static_files_project/media/downloads/publications/OPEC_MOMR_Dec_2025.pdf"):
        get(u)


def national():
    for u in ("https://somooil.gov.iq/", "https://somooil.gov.iq/en", "https://oil.gov.iq/",
              "https://mem.gov.om/", "https://data.gov.om/", "https://www.ncsi.gov.om/",
              "https://www.opec.org/opec_web/en/data_graphs/40.htm",
              "https://www.opec.org/opec_web/static_files_project/media/downloads/publications/ASB2025.pdf",
              "https://asb.opec.org/", "https://www.iea.org/data-and-statistics"):
        r = get(u)
        if r is not None and r.ok and "html" in (r.headers.get("Content-Type") or ""):
            t = re.search(r"<title>(.*?)</title>", r.text, re.S)
            log("  title:", (t.group(1).strip() if t else "")[:120])
            ls = [l for l in re.findall(r'href="([^"]+)"', r.text) if re.search(r"export|product|statist|report|xls|pdf", l, re.I)]
            log("  links:", ls[:25])


for f in (jodi, eia, opec, national):
    try:
        f()
    except Exception:
        log("STEP FAILED", f.__name__, traceback.format_exc()[-1500:])
