#!/usr/bin/env python3
"""Probe: run in GitHub Actions (this sandbox blocks gov.br/epe.gov.br/planalto/camara). Saves files to
discovery_archive/results/brazil_expansion/ . Never disables TLS verification. Does not parse; saves + prints
size/status and the pdf page text hits for keywords so a human/Claude can extract tables afterwards."""
import os, re, sys, subprocess, requests
from urllib.parse import urljoin
try:
    from curl_cffi import requests as creq
except Exception:
    creq = None
OUT = sys.argv[1] if len(sys.argv) > 1 else "discovery_archive/results/brazil_expansion"
os.makedirs(OUT, exist_ok=True)
URLS = {
 "lei14299.html": "https://www.planalto.gov.br/ccivil_03/_Ato2019-2022/2022/Lei/L14299.htm",
 "lei15269.html": "https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2025/Lei/L15269.htm",
 "lei15269_mme.pdf": "https://www.gov.br/mme/pt-br/acesso-a-informacao/legislacao/leis/lei-n-15-269-2025.pdf",
 "portaria_mme_923_2026_pde2035.pdf": "https://www.gov.br/mme/pt-br/acesso-a-informacao/legislacao/portarias/2026/portaria-mme-n-923-2026.pdf",
 "pne2050_cadernocenarios.pdf": "https://www.gov.br/mme/pt-br/assuntos/noticias/mme-e-epe-tracam-cenarios-do-planejamento-energetico-para-uma-transicao-energetica-justa-e-inclusiva/PNE2055_CadernoCenariosEnergeticos271224.pdf",
 "epe_baterias_camara.pdf": "https://www2.camara.leg.br/atividade-legislativa/comissoes/comissoes-permanentes/cme/apresentacoes-em-eventos/apresentacao-de-convidados-2025/insercao-de-sistemas-de-armazenamento-de-energia-nos-sistemas-eletricos-do-brasil/4%20-%20EPE.pdf",
 "cat_brazil_2026.pdf": "https://climateactiontracker.org/documents/1361/CAT_2026-01-20_WindSolarBenchmarks_Brazil.pdf",
 "irena_brazil_2025.pdf": "https://www.irena.org/-/media/Files/IRENA/Agency/Publication/2025/Nov/IRENA_COU_Energy_transition_Brazil_2025.pdf",
 "cebri_pte2.pdf": "https://www.cebri.org/media/documentos/arquivos/CEBRI_CadernoExecutivoPTE2_ENG.pdf",
 "arayara_camara.html": "https://www2.camara.leg.br/atividade-legislativa/comissoes/comissoes-permanentes/clp/apresentacoes-em-eventos/eventos-de-2025/subsidios-publicos-destinados-a-geracao-de-energia-a-partir-do-carvao-18-de-setembro/instituto-internacional-arayara-john-wurdig/view",
 # EPE pages to try (find PDE 2035 report, 'Cadernos', tables xlsx links in these HTML pages):
 "epe_pde2035_page.html": "https://www.epe.gov.br/pt/publicacoes-dados-abertos/publicacoes/plano-decenal-de-expansao-de-energia-2035",
 "epe_pne2050_page.html": "https://www.epe.gov.br/pt/publicacoes-dados-abertos/publicacoes/plano-nacional-de-energia-2050",
}
LINKS = []
KW = re.compile(r"carv[aã]o|Jorge Lacerda|Candiota|Pampa Sul|Pec[eé]m|Itaqui|bateria|MMGD|e[oó]lic|solar", re.I)
for name, url in URLS.items():
    try:
        r = requests.get(url, timeout=90, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code >= 400 and creq is not None:
            r = creq.get(url, timeout=90, impersonate="chrome")
        p = os.path.join(OUT, name)
        open(p, "wb").write(r.content)
        print(r.status_code, len(r.content), name, url)
        if name.endswith(".html"):
            for l in re.findall(r'href="([^"]+\.(?:pdf|xlsx|xls|zip))"', r.text, re.I):
                print("   LINK", l)
                if name.startswith("epe_"):
                    LINKS.append(urljoin(url, l))
    except Exception as e:
        print("FAIL", name, url, e)
# After: pdftotext -layout each pdf and grep KW; extract PDE 2035 'Capacidade instalada por fonte' tables (Cap. Geracao centralizada).

# second level: documents linked from the EPE PDE 2035 / PNE 2050 pages (capacity-by-source tables, scenario notebooks)
for i, url in enumerate(dict.fromkeys(LINKS)):
    if i >= 60:
        break
    name = "epe_link_%02d_%s" % (i, re.sub(r"[^A-Za-z0-9._-]", "_", url.rsplit("/", 1)[-1])[:80])
    try:
        r = requests.get(url, timeout=180, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code >= 400 and creq is not None:
            r = creq.get(url, timeout=180, impersonate="chrome")
        print(r.status_code, len(r.content), name, url)
        if r.status_code < 400 and len(r.content) < 60e6:
            open(os.path.join(OUT, name), "wb").write(r.content)
    except Exception as e:
        print("FAIL", name, url, e)

# text dumps of every PDF for offline reading, plus keyword hit counts
for f in sorted(os.listdir(OUT)):
    p = os.path.join(OUT, f)
    if f.lower().endswith(".pdf"):
        t = p[:-4] + ".txt"
        subprocess.run(["pdftotext", "-layout", p, t], check=False)
        if os.path.exists(t):
            txt = open(t, errors="ignore").read()
            print("TEXT", f, len(txt), "keyword hits:", len(KW.findall(txt)))
