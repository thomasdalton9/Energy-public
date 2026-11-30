"""One-off (GitHub Actions): store EPE's PDE 2035 NEWAVE decks (reference scenario and base case) and the PDE 2035
dashboard open-data workbook unchanged in south_america/newave/pde2035/, with a SOURCE.md naming each URL."""
import os
import zipfile
import io
import requests

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) energy-data-probe/1.0"}
OUT = "south_america/newave/pde2035"
P = "https://www.epe.gov.br/sites-pt/publicacoes-dados-abertos/publicacoes/PublicacoesArquivos/publicacao-894/topico-831/"
FILES = {
    "deck_referencia": P + "PDE2035_Cen%C3%A1rio%20de%20Refer%C3%AAncia_NEWAVE.zip",
    "deck_caso_base": P + "PDE2035_Caso%20Base_NEWAVE.zip",
    "painel": "https://www.epe.gov.br/sites-pt/publicacoes-dados-abertos/dados-abertos/Documents/PDE%202035_Painel%20de%20Resultados_Dados%20Abertos.xlsx",
}
os.makedirs(OUT, exist_ok=True)
lines = ["# EPE PDE 2035 files (copied unchanged)", "",
         "Empresa de Pesquisa Energetica (EPE), Plano Decenal de Expansao de Energia 2035, public downloads:", ""]
for key, url in FILES.items():
    r = requests.get(url, headers=UA, timeout=600)
    r.raise_for_status()
    if url.endswith(".zip"):
        z = zipfile.ZipFile(io.BytesIO(r.content))
        for n in z.namelist():
            if n.endswith("/"):
                continue
            dst = os.path.join(OUT, key, os.path.basename(n))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                f.write(z.read(n))
        print(key, len(z.namelist()), "files")
    else:
        with open(os.path.join(OUT, "PDE2035_Painel_de_Resultados_Dados_Abertos.xlsx"), "wb") as f:
            f.write(r.content)
        print(key, len(r.content), "bytes")
    lines.append(f"- {key}: {requests.utils.unquote(url)} (downloaded {len(r.content):,} bytes)")
lines += ["", "Pages: https://www.epe.gov.br/pt/publicacoes-dados-abertos/publicacoes/plano-decenal-de-expansao-de-energia-2035 and "
          "https://www.epe.gov.br/pt/publicacoes-dados-abertos/dados-abertos/dados-abertos-do-painel-do-pde-2035"]
open(os.path.join(OUT, "SOURCE.md"), "w").write("\n".join(lines) + "\n")
