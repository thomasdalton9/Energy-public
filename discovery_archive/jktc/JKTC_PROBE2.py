"""JKTC gap probe 2: second pass on what probe 1 found reachable. Japan METI gas statistics workbooks, e-Stat customs CSVs
(imports by principal commodity and country), data.go.kr KOGAS file datasets (new download route), KESIS monthly bulletin,
SHPGX (Shanghai Petroleum and Natural Gas Exchange) price/weekly-LNG pages, CTG by other clients. Results:
discovery_archive/results/jktc/p2/."""
import json
import os
import re
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jktc_probe_common import ROOT, UA, decode, run, text_of  # noqa: E402

G = "https://www.enecho.meti.go.jp/statistics/gas/ga001/"
SH = "https://www.shpgx.com"
T = [
    *[dict(name="jp_gas_" + re.sub(r"\W", "_", f), url=G + "xls/" + f) for f in (
        "2026/261130.xlsx", "2026/260630.xlsx", "2025/r7fy_soukatsu04-03.xlsx", "2024/r6soukatsu4-3r5.xlsx",
        "2021/r3soukatsu4-3r2.xlsx", "2025/soukatsu_h29-r7_seigo.xlsx", "2025/jikei2504r_seigo.xlsx")],
    dict(name="jp_gas_estat", url="https://www.e-stat.go.jp/stat-search/files?page=1&toukei=00551130&tstat=000001025200",
         links=r"stat-search/files\?|file-download", maxlinks=80, show=300),
    dict(name="jp_ep002_2_1", url="https://www.enecho.meti.go.jp/statistics/electric_power/ep002/xls/2026/2-1-2026.xlsx"),
    dict(name="kr_dgk_js", url="https://www.data.go.kr/js/biz/datset/script_fileDetail.js", ext="js", show=200),
    dict(name="kr_dgk_md", url="https://www.data.go.kr/data/15112209/fileData.do?format=md", ext="md", show=2500),
    dict(name="kr_kesis_monthly", url="https://kesis.keei.re.kr/menu.es?mid=a10301010000", links=r"Download|\.pdf|\.xls|list_no|file", maxlinks=60, show=1200),
    dict(name="kr_kesis_freq", url="https://kesis.keei.re.kr/menu.es?mid=a10301040000", links=r"Download|\.pdf|\.xls|list_no|file", maxlinks=60, show=1200),
    dict(name="kr_kesis_trend", url="https://kesis.keei.re.kr/menu.es?mid=a10302010000", links=r"Download|\.pdf|\.xls|list_no|file", maxlinks=60, show=1200),
    *[dict(name="cn_shpgx_" + p.replace("/", "_").replace(".html", ""), url=f"{SH}/html/{p}", links=r"\.js|marketstock|data|html/xyzx", maxlinks=40, show=900)
      for p in ("zgLNGccjgqyzs.html", "czjg.html", "zgLNGzhjkdajgzs.html", "zgjkxhLNGdajg.html", "LNGbjsj.html", "ydjj.html", "zdjg.html",
                "xyzx/20261208/10452.html", "xyzx/", "jgjx/", "LNGjsz/20241227/7235.html", "yhtrqsj.html", "gdtrqsj.html")],
    *[dict(name="cn_shpgx_js_" + j.replace("/", "_"), url=f"{SH}/js/{j}", ext="js", show=200)
      for j in ("data.js", "index_chart.js", "main.js", "index.js", "charts/index_lngprice.js")],
    dict(name="cn_pipechina_infor", url="https://www.pipechina.com.cn/infor.html", links=r"html", maxlinks=80, show=1500),
    dict(name="cn_pipechina_etrading", url="https://e-trading.pipechina.com.cn/", links=r"\.js|html|api", maxlinks=40, show=600),
    dict(name="cn_ctgpc", url="https://www.ctgpc.com.cn/", show=300, timeout=25),
    dict(name="cn_ctg_en", url="https://www.ctg.com.cn/en/", show=300, timeout=25),
    dict(name="cn_cjh_https", url="https://www.cjh.com.cn/sqindex.html", show=300, timeout=25),
    dict(name="cn_hubei_sq", url="http://113.57.190.228:8001/web/Report/BigMSKReport", show=600, timeout=25),
    dict(name="cn_ndrc_mdyqy", url="https://www.ndrc.gov.cn/fggz/jjyxtj/mdyqy/index.html", links=r"\d{6}/t\d+", maxlinks=30, show=200),
]


def note(lines, s):
    print(s, flush=True)
    lines.append(s)


def estat(outdir, lines):
    """e-Stat customs: imports by principal commodity and country (概況品別国別表 輸入), find the CSV links and take two."""
    s = requests.Session()
    s.headers.update(UA)
    base = "https://www.e-stat.go.jp"
    for label, tc in (("gaikyo_kuni_import", "tclass1=000001013195&tclass2=000001013197"), ("hin_kuni_import", "tclass1=000001013180&tclass2=000001013182")):
        try:
            u = f"{base}/stat-search/files?page=1&layout=datalist&toukei=00350300&tstat=000001013141&cycle=1&{tc}&tclass3val=0"
            t = s.get(u, timeout=(12, 60)).text
            years = list(dict.fromkeys(re.findall(r'href="([^"]*year=\d{5}[^"]*month=\d+[^"]*)"', t)))
            note(lines, f"e-Stat {label}: list {len(t)} bytes, {len(years)} year links; first {years[:2]}")
            for yl in years[:1] + years[3:4]:
                t2 = s.get(base + yl.replace("&amp;", "&"), timeout=(12, 60)).text
                yr = re.search(r"year=(\d+)", yl).group(1)
                with open(os.path.join(outdir, f"jp_estat_{label}_{yr}.html"), "w", encoding="utf-8") as f:
                    f.write(t2)
                rows = re.findall(r'file-download\?statInfId=(\d+)&(?:amp;)?fileKind=(\d)', t2)
                txt = text_of(t2)
                mons = sorted(set(re.findall(r"(\d{1,2})月", txt)))[:14]
                note(lines, f"  {yl[-60:]}: {len(rows)} download links {rows[:6]}; months on page: {mons}")
                note(lines, "  page text: " + txt[txt.find('データセット一覧'):][:900])
                for sid, kind in rows[:2] + rows[-1:]:
                    r = s.get(f"{base}/stat-search/file-download?statInfId={sid}&fileKind={kind}", timeout=(12, 120))
                    fn = os.path.join(outdir, f"jp_estat_{label}_{sid}.csv")
                    with open(fn, "wb") as f:
                        f.write(r.content[:3_000_000])
                    note(lines, f"    statInfId {sid}: {r.status_code} {len(r.content)} bytes {r.headers.get('Content-Disposition', '')[:120]}")
                    note(lines, "    head: " + decode(r.content[:700]).replace("\r\n", " | ")[:600])
                    lng = [ln for ln in decode(r.content).splitlines() if "3050301" in ln or "'271111000'" in ln or ",271111000," in ln][:6]
                    note(lines, f"    LNG rows: {lng}")
        except Exception as e:  # noqa: BLE001
            note(lines, f"e-Stat {label} ERROR {type(e).__name__}: {e}")


def datagokr(outdir, lines):
    s = requests.Session()
    s.headers.update(UA)
    for pk in (15112209, 15127555, 15049902, 15040824, 15049906, 15049904, 15049932, 15049930, 15083337, 15088508, 15040819,
               3053100, 3074325, 15102989, 15129722):
        try:
            page = f"https://www.data.go.kr/data/{pk}/fileData.do"
            t = s.get(page, timeout=(12, 60)).text
            m = re.search(r"fn_fileDataDown\('(\d+)',\s*'([^']+)',\s*'([^']*)',\s*'([^']*)',\s*'([^']*)'\)", t)
            title = re.search(r"<title>(.*?)</title>", t, re.S).group(1).strip()[:90]
            x = text_of(t)
            desc = x[x.find("설명"):][:420]
            note(lines, f"data.go.kr {pk}: {title} | args {m.groups() if m else None}")
            note(lines, f"  {desc}")
            if not m:
                continue
            got = None
            for u in (f"https://www.data.go.kr/tcs/dss/selectFileDataDownload.do?publicDataPk={pk}&publicDataDetailPk={m.group(2)}&fileDetailSn={m.group(4)}",
                      f"https://www.data.go.kr/tcs/dss/selectFileDataDownload.do?recommendDataYn=Y&publicDataPk={pk}&publicDataDetailPk={m.group(2)}"):
                r = s.get(u, headers={"Referer": page, "X-Requested-With": "XMLHttpRequest"}, timeout=(12, 60))
                note(lines, f"  {u[36:120]} -> {r.status_code} {r.headers.get('Content-Type')} {r.text[:400]!r}")
                try:
                    j = r.json()
                except ValueError:
                    continue
                fid = re.search(r"FILE_\d+", json.dumps(j))
                if fid:
                    got = fid.group(0)
                    sn = (j.get("fileDataRegistVO") or {}).get("fileDetailSn") or re.search(r'"fileDetailSn":\s*"?(\d+)', json.dumps(j)).group(1)
                    break
            if not got:
                continue
            r = s.get(f"https://www.data.go.kr/cmm/cmm/fileDownload.do?atchFileId={got}&fileDetailSn={sn}", headers={"Referer": page}, timeout=(12, 120))
            with open(os.path.join(outdir, f"kr_dgk_{pk}.csv"), "wb") as f:
                f.write(r.content[:3_000_000])
            body = decode(r.content)
            note(lines, f"  DOWNLOAD {got} sn {sn}: {r.status_code} {len(r.content)} bytes; lines {body.count(chr(10))}")
            note(lines, "  head: " + " | ".join(body.splitlines()[:4])[:700])
            note(lines, "  tail: " + " | ".join(body.splitlines()[-2:])[:400])
        except Exception as e:  # noqa: BLE001
            note(lines, f"data.go.kr {pk} ERROR {type(e).__name__}: {e}")


def ctg(lines):
    try:
        from curl_cffi import requests as cr
        for u in ("https://www.ctg.com.cn/sxjt/sqqk/index.html", "https://www.ctg.com.cn/"):
            try:
                r = cr.get(u, impersonate="chrome", timeout=25)
                note(lines, f"CTG curl_cffi {u}: {r.status_code} {len(r.content)} {text_of(r.text)[:200]}")
            except Exception as e:  # noqa: BLE001
                note(lines, f"CTG curl_cffi {u} ERROR {type(e).__name__}: {str(e)[:200]}")
    except Exception as e:  # noqa: BLE001
        note(lines, f"curl_cffi import ERROR {e}")


if __name__ == "__main__":
    out = run("p2", T)
    extra = []
    estat(out, extra)
    datagokr(out, extra)
    ctg(extra)
    with open(os.path.join(out, "log2.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(extra) + "\n")
