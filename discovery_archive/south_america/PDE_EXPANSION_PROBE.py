"""One-off probe (GitHub Actions): where are the capacity-expansion tables of Brazil's PDE (EPE, Plano Decenal de
Expansao de Energia) and the committed additions in ANEEL's RALIE, in a form the NEWAVE-style model can use?
Prints what answers; writes nothing to the repo."""
import html
import io
import re
import unicodedata

import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) energy-data-probe/1.0", "Accept-Language": "pt-BR,pt;q=0.9"}


def get(url, timeout=120, **kw):
    try:
        r = requests.get(url, headers=UA, timeout=timeout, **kw)
        return r
    except Exception as e:  # noqa: BLE001
        print("   ERR", url, repr(e)[:150])
        return None


def norm(s):
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()


def links(page, base="https://www.epe.gov.br"):
    out = []
    for m in re.finditer(r'href="([^"]+)"', page):
        h = html.unescape(m.group(1))
        out.append(h if h.startswith("http") else base + h if h.startswith("/") else h)
    return sorted(set(out))


print("===== 1. EPE PDE landing page")
root = "https://www.epe.gov.br/pt/publicacoes-dados-abertos/publicacoes/plano-decenal-de-expansao-de-energia-pde"
r = get(root)
print(root, "->", r.status_code if r is not None else None)
pde_pages = []
if r is not None and r.ok:
    for l in links(r.text):
        if re.search(r"pde|plano-decenal", l, re.I) and "publicacoes" in l:
            print("  ", l)
            pde_pages.append(l)

print("\n===== 2. Each PDE edition page: files (xlsx/xls/csv/zip/pdf) mentioning expansion / generation")
seen = set()
for pg in pde_pages[:12]:
    r = get(pg)
    if r is None or not r.ok:
        continue
    fl = [l for l in links(r.text) if re.search(r"\.(xlsx?|csv|zip|pdf)(\?|$)", l, re.I)]
    title = re.search(r"<title>([^<]+)", r.text)
    print(f"\n-- {pg} [{title.group(1).strip() if title else ''}] {len(fl)} files")
    for l in fl:
        if l in seen:
            continue
        seen.add(l)
        n = norm(l)
        flag = "  <== " if re.search(r"gera|expans|capacid|indicativ|oferta|eletric|dados", n, re.I) else ""
        print("   ", l[-160:], flag)

print("\n===== 3. EPE dashboards / open data mentioning PDE")
for u in ["https://dashboard.epe.gov.br/apps/pde/", "https://www.epe.gov.br/pt/publicacoes-dados-abertos/dados-abertos",
          "https://dadosabertos.epe.gov.br/", "https://www.epe.gov.br/pt/areas-de-atuacao/energia-eletrica/expansao-da-geracao"]:
    r = get(u)
    print(u, "->", r.status_code if r is not None else None, len(r.text) if r is not None else "")
    if r is not None and r.ok:
        for l in links(r.text, base=u.split("/pt/")[0] if "/pt/" in u else u.rstrip("/")):
            if re.search(r"pde|expans|decenal|\.xlsx|\.csv", l, re.I):
                print("    ", l[-160:])

print("\n===== 4. ANEEL RALIE latest snapshot: committed additions by source, state, year")
base = "https://dadosabertos.aneel.gov.br/dataset/57e4b8b5-a5db-40e6-9901-27ca629d0477/resource/"
r = get(base + "896a51b2-6d40-4b0a-b2b2-b460f6a5b7ed/download/ralie-unidade-geradora-historico.parquet", timeout=600)
if r is not None and r.ok:
    U = pd.read_parquet(io.BytesIO(r.content))
    print("columns:", list(U.columns))
    U["DatRalie"] = pd.to_datetime(U.DatRalie, errors="coerce")
    last = U[U.DatRalie == U.DatRalie.max()].copy()
    print("latest snapshot", last.DatRalie.max(), "rows", len(last))
    for c in [c for c in last.columns if re.search(r"UF|Estado|Sig", c)]:
        print("  state-like column", c, last[c].astype(str).value_counts().head(5).to_dict())
    last["mw"] = pd.to_numeric(last.MdaPotenciaUnitaria.astype(str).str.replace(".", "", regex=False)
                               .str.replace(",", ".", regex=False), errors="coerce") / 1000
    for c in [c for c in last.columns if c.startswith("Dat")]:
        last[c] = pd.to_datetime(last[c], errors="coerce")
    fut = last[last.DatLiberOpTesteRealizado.isna() & last.DatPrevisaoOpComercialSFG.notna()]
    fut = fut[fut.DatPrevisaoOpComercialSFG >= last.DatRalie.max()]
    fut["year"] = fut.DatPrevisaoOpComercialSFG.dt.year
    print("\nnot yet in operation, expected commercial operation by year and source (MW):")
    print(fut.pivot_table(index="DscOrigemCombustivel", columns="year", values="mw", aggfunc="sum").round(0)
          .fillna(0).to_string())
    print(fut.head(3).T.to_string()[:3000])
print("\nDONE")
