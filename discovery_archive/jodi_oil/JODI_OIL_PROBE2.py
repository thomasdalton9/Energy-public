"""Probe 2: OPEC MOMR PDF availability and its secondary-sources table; Oman NCSI bulletins (crude production/exports)."""
import io, os, re, traceback
import requests, pdfplumber

OUT = "discovery_archive/results/jodi_oil"
os.makedirs(OUT, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
LOG = open(f"{OUT}/probe2_log.txt", "w")


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True); LOG.write(s + "\n"); LOG.flush()


def dump(url, tag, pat):
    r = requests.get(url, headers=UA, timeout=120)
    log("GET", url, r.status_code, len(r.content))
    if r.status_code != 200 or not r.content[:4] == b"%PDF":
        return None
    with pdfplumber.open(io.BytesIO(r.content)) as pdf:
        log(tag, "pages", len(pdf.pages))
        hits = []
        for i, p in enumerate(pdf.pages):
            t = p.extract_text() or ""
            if re.search(pat, t, re.I):
                hits.append(i + 1)
                open(f"{OUT}/{tag}_p{i+1}.txt", "w").write(t)
        log(tag, "pages matching", hits)
    return True


months = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
ok = []
for y in (2026, 2025, 2024, 2023, 2022, 2021, 2020):
    for m in months:
        if y == 2026 and months.index(m) > 11:
            continue
        u = f"https://www.opec.org/assets/assetdb/momr-{m}-{y}.pdf"
        try:
            h = requests.head(u, headers=UA, timeout=30, allow_redirects=True)
            ok.append((y, m, h.status_code, h.headers.get("Content-Length")))
        except Exception as e:
            ok.append((y, m, type(e).__name__, None))
log("MOMR availability", ok)
for y, m, st, _ in ok:
    if st == 200:
        try:
            dump(f"https://www.opec.org/assets/assetdb/momr-{m}-{y}.pdf", f"momr_{y}_{m}", r"secondary sources")
        except Exception:
            log(traceback.format_exc()[-600:])
        break
for u, tag in (("https://api.ncsi.gov.om/uploads/pdfs/energy_statistics_indicators__november_2026_1794739664.pdf", "ncsi_energy"),
               ("https://api.ncsi.gov.om/uploads/pdfs/monthly_statistical_bulletin__november_2026_1796027222.pdf", "ncsi_bulletin")):
    try:
        dump(u, tag, r"crude|oil")
    except Exception:
        log(traceback.format_exc()[-600:])
