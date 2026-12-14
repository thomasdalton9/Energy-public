"""Shared helper for the JKTC (Japan, Korea, Taiwan, China) gap probes: fetch a list of targets in parallel with hard time
limits, save each body under discovery_archive/results/jktc/<round>/ and write a one-block-per-target log (status, type,
size, text start, links matching a pattern). TLS verification is always on."""
import concurrent.futures as cf
import os
import re

import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "ja,ko;q=0.9,zh-CN;q=0.8,en;q=0.7"}
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LINK = re.compile(r'(?:href|src)\s*=\s*["\']([^"\'#]+)["\']', re.I)


def decode(content, ctype=""):
    m = re.search(r"charset=([\w-]+)", ctype or "", re.I) or re.search(rb'charset=["\']?([\w-]+)', content[:3000], re.I)
    encs = []
    if m:
        g = m.group(1)
        encs.append(g.decode() if isinstance(g, bytes) else g)
    encs += ["utf-8", "cp932", "cp949", "gb18030"]
    for e in encs:
        try:
            return content.decode(e)
        except (UnicodeDecodeError, LookupError):
            continue
    return content.decode("utf-8", "replace")


def text_of(html):
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t)).strip()


def fetch(t, outdir, cap=6_000_000):
    name, url = t["name"], t["url"]
    lines = [f"=== {name} {t.get('method', 'GET')} {url}"]
    try:
        h = dict(UA)
        h.update(t.get("headers") or {})
        r = requests.request(t.get("method", "GET"), url, headers=h, data=t.get("data"), json=t.get("json"),
                             timeout=(12, t.get("timeout", 60)), allow_redirects=True)
        body = r.content
        ctype = r.headers.get("Content-Type", "")
        lines.append(f"  status {r.status_code} type {ctype} bytes {len(body)} final {r.url[:200]}")
        for k in ("Last-Modified", "ETag", "Content-Disposition"):
            if r.headers.get(k):
                lines.append(f"  {k}: {r.headers[k][:200]}")
        ext = t.get("ext") or ("pdf" if body[:4] == b"%PDF" else "xlsx" if body[:2] == b"PK" else
                               "xls" if body[:4] == b"\xd0\xcf\x11\xe0" else "json" if "json" in ctype else
                               "html" if b"<html" in body[:2000].lower() or "html" in ctype else "bin")
        if len(body) <= cap:
            with open(os.path.join(outdir, f"{name}.{ext}"), "wb") as f:
                f.write(body)
        else:
            lines.append("  (body over cap, not saved)")
        if ext in ("html", "json", "bin") and body[:2] != b"PK":
            txt = decode(body, ctype)
            lines.append("  text: " + (text_of(txt) if ext == "html" else re.sub(r"\s+", " ", txt))[:t.get("show", 500)])
            pat = t.get("links")
            if pat:
                seen = []
                for m in LINK.findall(txt):
                    if re.search(pat, m, re.I) and m not in seen:
                        seen.append(m)
                lines.append(f"  links matching /{pat}/: {len(seen)}")
                lines += [f"    {m[:220]}" for m in seen[:t.get("maxlinks", 60)]]
    except Exception as e:  # noqa: BLE001
        lines.append(f"  ERROR {type(e).__name__}: {str(e)[:260]}")
    return "\n".join(lines)


def run(round_name, targets, workers=8):
    outdir = os.path.join(ROOT, "discovery_archive", "results", "jktc", round_name)
    os.makedirs(outdir, exist_ok=True)
    with cf.ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(lambda t: fetch(t, outdir), targets))
    log = "\n".join(res)
    with open(os.path.join(outdir, "log.txt"), "w", encoding="utf-8") as f:
        f.write(log + "\n")
    print(log)
    return outdir
