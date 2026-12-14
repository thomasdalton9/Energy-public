"""Fallback monthly oil series for countries JODI lacks (used by JODI_OIL_SUPPLY_EXPORTS.py; always separate FALLBACK sheets).

1. OPEC Monthly Oil Market Report (MOMR) 'crude oil production based on secondary sources' tables (OPEC members and non-OPEC
   DoC countries, thousand b/d, the last three months of each report): https://www.opec.org/assets/assetdb/momr-<month>-<year>.pdf
   Each report is read once (length recorded on 'Releases'); a later report's value for a month replaces an earlier one (revisions).
2. Oman, Ministry of Energy and Minerals via the National Centre for Statistics and Information (NCSI) Monthly Statistical Bulletin,
   section 'Oil & Gas Sector': oil production and TOTAL EXPORTS in thousand barrels per month (last three months in each bulletin),
   converted to thousand b/d by the month's days (DERIVED).
"""
import io
import re
from datetime import datetime

import pandas as pd
import requests

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
NUM = r"-?[\d,]+(?:\.\d+)?|-|–|—"
MON_TOKEN = re.compile(r"^[A-Z][a-z]{2} \d{2}$")
HEAD_TOKEN = re.compile(r"\d{4}|\dQ\d{2}|[A-Z][a-z]{2} \d{2}|[A-Z][a-z]{2}/[A-Z][a-z]{2}")


def pdf_pages(content, needle=None):
    """Text of the pages (pdfplumber layout: one table row per line). With `needle`, PyMuPDF (fast) first picks the pages whose
    text contains it, and only those are re-extracted with pdfplumber."""
    import pdfplumber
    idx = None
    if needle:
        try:
            import fitz  # PyMuPDF
            doc = fitz.open(stream=content, filetype="pdf")
            idx = [i for i, p in enumerate(doc) if needle.lower() in " ".join(p.get_text().split()).lower()]
        except ImportError:
            idx = None
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        for i, p in enumerate(pdf.pages):
            if idx is None or i in idx:
                yield p.extract_text() or ""


def parse_momr(content):
    """-> {(country, month Timestamp): tb/d} from every 'based on secondary sources' table in the report."""
    out = {}
    for text in pdf_pages(content, "based on secondary sources"):
        if "secondary sources" not in text.lower() or "based on secondary sources" not in text.replace("\n", " "):
            continue
        lines = [l.strip() for l in text.split("\n")]
        for i, l in enumerate(lines):
            toks = HEAD_TOKEN.findall(l)
            if sum(bool(MON_TOKEN.match(t)) for t in toks) < 3:
                continue
            for r in lines[i + 1:i + 40]:
                if r.lower().startswith(("notes", "source", "note:")):
                    break
                m = re.match(rf"^(.+?)\s+((?:{NUM})(?:\s+(?:{NUM}))*)$", r)
                if not m:
                    continue
                vals = m.group(2).split()
                if len(vals) != len(toks):
                    continue
                for t, v in zip(toks, vals):
                    if MON_TOKEN.match(t) and re.fullmatch(r"-?[\d,]+(?:\.\d+)?", v):
                        out[(m.group(1).strip(), pd.Timestamp(datetime.strptime(t, "%b %y")))] = float(v.replace(",", ""))
    return out


def fetch_momr(stored, rel_prev, ua, first_year=2021, log=print, now=lambda: ""):
    """-> (wide frame date x country (stored merged with new), release rows, notes). Reports are read once per length."""
    s = requests.Session()
    s.headers.update(ua)
    today = pd.Timestamp.today()
    found, rels, notes = {}, [], []
    for y in range(first_year, today.year + 1):
        for mi, m in enumerate(MONTHS):
            if pd.Timestamp(year=y, month=mi + 1, day=1) > today:
                continue
            src = f"momr {y}-{m}"
            url = f"https://www.opec.org/assets/assetdb/momr-{m}-{y}.pdf"
            try:
                h = s.head(url, timeout=60, allow_redirects=True)
            except requests.RequestException as e:
                notes.append(f"{src}: {type(e).__name__}")
                continue
            if h.status_code != 200:
                continue
            ln = h.headers.get("Content-Length", "")
            lm = h.headers.get("Last-Modified", "")
            rels.append({"Source": src, "URL": url, "Last-Modified": lm, "Length": ln, "Checked": now()})
            if rel_prev.get(src, "") == f"{lm}|{ln}" and stored is not None:
                continue
            try:
                r = s.get(url, timeout=300)
                r.raise_for_status()
                vals = parse_momr(r.content)
                log(f"MOMR {y}-{m}: {len(vals)} country-months")
                if not vals:
                    notes.append(f"{src}: no secondary-sources table parsed")
                found[(y, mi)] = vals
            except Exception as e:  # noqa: BLE001
                notes.append(f"{src}: {type(e).__name__}: {e}")
                rels.pop()
    new = {}
    for key in sorted(found):          # chronological: the later report wins
        for (c, mth), v in found[key].items():
            new.setdefault(c, {})[mth] = v
    nd = pd.DataFrame({c: pd.Series(v) for c, v in new.items()}) if new else pd.DataFrame()
    return nd, rels, notes


def merge_wide(stored, new):
    if stored is None or not len(stored):
        return new.sort_index() if len(new) else new
    if not len(new):
        return stored
    out = stored.reindex(index=stored.index.union(new.index), columns=stored.columns.union(new.columns, sort=False))
    for c in new.columns:
        nv = new[c].dropna()
        out.loc[nv.index, c] = nv
    return out.sort_index()


# ------------------------------------------------------------------ Oman NCSI

def parse_ncsi(content, file_month, file_year):
    """-> {month Timestamp: {'prod_kbbl':..., 'exports_kbbl':...}} (thousand barrels per month) from one bulletin."""
    for text in pdf_pages(content, "Daily Average Production"):
        if "Oil & Gas Sector" not in text or "Oil Production" not in text:
            continue
        hm = re.search(r"Jan\s*-\s*(\w{3})\s+(\w{3})\s+(\w{3})\s+(\w{3})", text)
        if not hm:
            continue
        months = []
        for t in hm.groups()[1:]:
            mi = [x[:3] for x in MONTHS].index(t.lower())
            y = file_year if mi + 1 <= file_month else file_year - 1
            months.append(pd.Timestamp(year=y, month=mi + 1, day=1))
        res = {}
        for lab, key in (("Oil Production", "prod_kbbl"), ("Total Exports", "exports_kbbl")):
            m = re.search(rf"^{lab}\s+((?:-?[\d,]+(?:\.\d+)?\s+){{6}}-?[\d,]+(?:\.\d+)?)", text, re.M)
            if m:
                nums = [float(x.replace(",", "")) for x in m.group(1).split()]
                for mo, v in zip(months, nums[3:6]):
                    res.setdefault(mo, {})[key] = v
        if res:
            return res
    return {}


def ncsi_bulletin_urls(ua, log=print):
    """Bulletin PDF links found on the NCSI home page, plus Internet Archive captures of the same path (history)."""
    urls = {}
    try:
        h = requests.get("https://www.ncsi.gov.om/", headers=ua, timeout=90).text
        for u in set(re.findall(r"https?://[^\"' <]*monthly_statistical_bulletin[^\"' <]*\.pdf", h)):
            urls[u] = u
    except requests.RequestException as e:
        log(f"NCSI home: {type(e).__name__}")
    try:
        c = requests.get("http://web.archive.org/cdx/search/cdx", headers=ua, timeout=90, params={
            "url": "api.ncsi.gov.om/uploads/pdfs/monthly_statistical_bulletin*", "matchType": "prefix", "output": "json",
            "fl": "original,timestamp,statuscode", "collapse": "original", "limit": 500})
        for row in c.json()[1:]:
            if row[2] == "200" and row[0].endswith(".pdf"):
                urls.setdefault(row[0], f"http://web.archive.org/web/{row[1]}id_/{row[0]}")
    except Exception as e:  # noqa: BLE001
        log(f"NCSI archive list: {type(e).__name__}")
    return urls


def fetch_oman(stored, rel_prev, ua, log=print, now=lambda: ""):
    new, rels, notes = {}, [], []
    urls = ncsi_bulletin_urls(ua, log)
    for orig, fetch_url in sorted(urls.items()):
        m = re.search(r"monthly_statistical_bulletin_+([a-z]+)_?(\d{4})", orig)
        if not m or m.group(1) not in MONTHS or "_ar_" in orig:   # the Arabic edition repeats the same tables
            continue
        src = f"ncsi bulletin {m.group(2)}-{m.group(1)}"
        if rel_prev.get(src) == "done|" and stored is not None:
            continue
        try:
            r = requests.get(fetch_url, headers=ua, timeout=180)
            r.raise_for_status()
            res = parse_ncsi(r.content, MONTHS.index(m.group(1)) + 1, int(m.group(2)))
            log(f"{src}: {len(res)} months")
            if res:
                for mo, d in res.items():
                    new.setdefault(mo, {}).update(d)
                rels.append({"Source": src, "URL": orig, "Last-Modified": "done", "Length": "", "Checked": now()})
            else:
                notes.append(f"{src}: Oil & Gas table not parsed")
        except Exception as e:  # noqa: BLE001
            notes.append(f"{src}: {type(e).__name__}: {e}")
    nd = pd.DataFrame(new).T.sort_index() if new else pd.DataFrame()
    return nd, rels, notes
