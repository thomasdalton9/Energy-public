"""One-off probe 2 (GitHub Actions): EPE's PDE 2035 NEWAVE decks and the PDE 2035 dashboard open data.
  A. PDE2035 'Cenario de Referencia' NEWAVE zip: size, files, dger header, and with inewave: study period, REEs,
     load by submarket and year, thermal and hydro expansion (expt / exph), wind/solar parks (pee or eolica files)
  B. 'Dados abertos do painel do PDE 2035' page: files and the first rows of each sheet
  C. ANEEL RALIE retry (longer timeout)
Prints only."""
import html
import io
import os
import re
import tempfile
import zipfile

import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) energy-data-probe/1.0"}
P = "https://www.epe.gov.br/sites-pt/publicacoes-dados-abertos/publicacoes/PublicacoesArquivos/publicacao-894/topico-831/"


def get(url, timeout=600):
    try:
        return requests.get(url, headers=UA, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        print("   ERR", url[-90:], repr(e)[:160])
        return None


print("===== A. PDE 2035 NEWAVE decks")
for name in ["PDE2035_Cenário de Referência_NEWAVE.zip", "PDE2035_Caso Base_NEWAVE.zip"]:
    r = get(P + requests.utils.quote(name))
    print(f"\n-- {name}: {r.status_code if r is not None else None} {len(r.content) / 1e6 if r is not None else 0:.1f} MB")
    if r is None or not r.ok:
        continue
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    print(len(names), "entries; first 60:")
    for n in names[:60]:
        print("   ", n, z.getinfo(n).file_size)
    inner = [n for n in names if n.lower().endswith(".zip")]
    tmp = tempfile.mkdtemp()
    z.extractall(tmp)
    for iz in inner[:3]:
        print("   inner zip:", iz)
        with zipfile.ZipFile(os.path.join(tmp, iz)) as zz:
            print("     ", zz.namelist()[:40])
            zz.extractall(os.path.join(tmp, "inner"))
    # find the deck folder (where dger.dat lives)
    dirs = [d for d, _, f in os.walk(tmp) if any(x.lower() == "dger.dat" for x in f)]
    print("deck folders with dger.dat:", [d.replace(tmp, "") for d in dirs][:5])
    if not dirs:
        continue
    d = dirs[0]
    files = {f.lower(): os.path.join(d, f) for f in os.listdir(d)}
    print("files:", sorted(files)[:80])
    print(open(files["dger.dat"], encoding="latin-1").read()[:900])
    try:
        import inewave.newave as nw
        s = nw.Sistema.read(files["sistema.dat"])
        m = s.mercado_energia
        m = m[[pd.Timestamp(x).year < 2100 for x in m.data]]
        print("\nload by submarket and year (MWmed):")
        print(m.assign(y=pd.to_datetime(m.data).dt.year).pivot_table(index="y", columns="codigo_submercado",
                                                                    values="valor", aggfunc="mean").round(0).to_string())
        g = s.geracao_usinas_nao_simuladas
        print("\nnon-simulated by year and block (sum of submarkets):")
        print(g.assign(y=pd.to_datetime(g.data).dt.year).pivot_table(index="y", columns="indice_bloco", values="valor",
                                                                    aggfunc="sum").div(12).round(0).to_string())
        ex = nw.Expt.read(files["expt.dat"]).expansoes
        print("\nexpt.dat:", ex.shape, ex.columns.tolist()); print(ex.head(10).to_string())
        eh = nw.Exph.read(files["exph.dat"]).expansoes
        print("\nexph.dat:", eh.shape, eh.columns.tolist()); print(eh.head(10).to_string())
        ct = nw.Conft.read(files["conft.dat"]).usinas
        print("\nconft:", ct.shape, ct.usina_existente.value_counts().to_dict())
        ch = nw.Confhd.read(files["confhd.dat"]).usinas
        print("confhd:", ch.shape, ch.usina_existente.value_counts().to_dict())
    except Exception as e:  # noqa: BLE001
        print("inewave failed:", repr(e)[:300])
    for f in sorted(files):
        if re.search(r"pee|eolic|ufv|solar|vento|indicat|expans", f):
            txt = open(files[f], encoding="latin-1").read()
            print(f"\n{f}: {len(txt)} chars; head:\n{txt[:800]}")

print("\n===== B. PDE 2035 dashboard open data")
pg = "https://www.epe.gov.br/pt/publicacoes-dados-abertos/dados-abertos/dados-abertos-do-painel-do-pde-2035"
r = get(pg, timeout=120)
print(pg, r.status_code if r is not None else None)
if r is not None and r.ok:
    fl = sorted(set(html.unescape(m.group(1)) for m in re.finditer(r'href="([^"]+\.(?:xlsx?|csv|zip))"', r.text, re.I)))
    for f in fl:
        u = f if f.startswith("http") else "https://www.epe.gov.br" + f
        print("\n--", u[-140:])
        rr = get(u, timeout=300)
        if rr is None or not rr.ok:
            continue
        try:
            if u.lower().endswith((".xlsx", ".xls")):
                x = pd.ExcelFile(io.BytesIO(rr.content))
                for sh in x.sheet_names[:8]:
                    df = x.parse(sh, header=None, nrows=12)
                    print(f"   sheet '{sh}' cols {df.shape[1]}:"); print(df.to_string()[:1500])
            elif u.lower().endswith(".csv"):
                print(rr.content[:1500].decode("latin-1"))
            else:
                print("   zip:", zipfile.ZipFile(io.BytesIO(rr.content)).namelist()[:30])
        except Exception as e:  # noqa: BLE001
            print("   parse failed", repr(e)[:200])

print("\n===== C. ANEEL RALIE retry")
base = "https://dadosabertos.aneel.gov.br/dataset/57e4b8b5-a5db-40e6-9901-27ca629d0477/resource/"
r = get(base + "896a51b2-6d40-4b0a-b2b2-b460f6a5b7ed/download/ralie-unidade-geradora-historico.parquet", timeout=900)
print("RALIE unit history:", r.status_code if r is not None else None, len(r.content) / 1e6 if r is not None else 0, "MB")
print("\nDONE")
