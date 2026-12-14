"""Probe 3: where the Oman NCSI monthly statistical bulletins are listed (history beyond the two on the home page)."""
import os, re, json
import requests

OUT = "discovery_archive/results/jodi_oil"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
LOG = open(f"{OUT}/probe3_log.txt", "w")


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True); LOG.write(s + "\n"); LOG.flush()


r = requests.get("https://www.ncsi.gov.om/", headers=UA, timeout=60)
h = r.text
log("home", r.status_code, len(h))
log("bulletin links", sorted(set(re.findall(r"https?://[^\"' ]*monthly_statistical_bulletin[^\"' ]*", h))))
log("api hosts/paths", sorted(set(re.findall(r"https?://api\.ncsi\.gov\.om/[^\"' <]{0,80}", h)))[:40])
log("hrefs", sorted(set(l for l in re.findall(r'href="([^"]+)"', h) if re.search(r"bulletin|publication|statistic", l, re.I)))[:40])
log("scripts", sorted(set(re.findall(r'src="([^"]+\.js[^"]*)"', h)))[:20])
for u in ("https://api.ncsi.gov.om/api/publications", "https://api.ncsi.gov.om/api/v1/publications", "https://www.ncsi.gov.om/ar/Publications",
          "https://www.ncsi.gov.om/en/Publications", "https://www.ncsi.gov.om/en/NationalStatistics", "https://www.ncsi.gov.om/Pages/Publications.aspx"):
    try:
        x = requests.get(u, headers=UA, timeout=40)
        log("GET", u, x.status_code, len(x.content), x.headers.get("Content-Type"), x.text[:200].replace("\n", " "))
        log("   bulletin links", sorted(set(re.findall(r"https?://[^\"' ]*monthly_statistical_bulletin[^\"' ]*", x.text)))[:30])
    except Exception as e:
        log("GET", u, "FAILED", type(e).__name__)
try:
    c = requests.get("http://web.archive.org/cdx/search/cdx", params={"url": "api.ncsi.gov.om/uploads/pdfs/monthly_statistical_bulletin*", "matchType": "prefix",
                     "output": "json", "fl": "original,timestamp,statuscode", "collapse": "original", "limit": 300}, headers=UA, timeout=90)
    log("CDX", c.status_code, c.text[:3000])
except Exception as e:
    log("CDX FAILED", type(e).__name__, str(e)[:200])
