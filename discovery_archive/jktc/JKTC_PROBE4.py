"""JKTC gap probe 4: samples for the parsers. KESIS bulletin Excel files of older issues (layout check), SHPGX paged history
endpoint (/marketzhishu/zhishuList) and three weekly E-Gas LNG posts, METI gas FY2022/FY2023 workbooks, an old e-Stat customs
year. Results: discovery_archive/results/jktc/p4/."""
import os
import re
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jktc_probe_common import UA, decode, run, text_of  # noqa: E402

SH = "https://www.shpgx.com"
G = "https://www.enecho.meti.go.jp/statistics/gas/ga001/xls/"
T = [
    dict(name="jp_gas_fy2022", url=G + "2022/r4soukatsu4-3r.xlsx"),
    dict(name="jp_gas_fy2023", url=G + "2023/r5soukatsu4-3r3.xlsx"),
    dict(name="jp_gas_m202608", url=G + "2026/261030.xlsx"),
    dict(name="cn_shpgx_js_jkaxlngdajg", url=f"{SH}/js/charts/jkaxlngdajg.js", ext="js", show=100),
    dict(name="cn_shpgx_zhjk_hist", url=f"{SH}/html/zgLNGzhjkdajgzslssj.html", show=200),
    dict(name="cn_shpgx_qgjg", url=f"{SH}/html/qgjg.html", show=200),
    *[dict(name=f"cn_shpgx_xyzx_p{n}", url=f"{SH}/html/xyzx/index_{n}.html", show=60) for n in (90, 100, 110, 130)],
    dict(name="kr_dgk_kwater", url="https://www.data.go.kr/data/15083337/fileData.do", show=200, timeout=40),
]


def note(lines, s):
    print(s, flush=True)
    lines.append(s)


def shpgx(out, lines):
    s = requests.Session()
    s.headers.update(UA)
    s.headers.update({"Referer": SH + "/html/zgjkxhLNGdajglssj.html", "X-Requested-With": "XMLHttpRequest"})
    for kind in range(1, 16):
        for extra in ({}, {"area": "22"}):
            data = {"zhishukind": str(kind), "type": "zs", "starttime": "", "endtime": "", "start": "0", "length": "5", **extra}
            try:
                r = s.post(SH + "/marketzhishu/zhishuList", data=data, timeout=(12, 60))
                note(lines, f"zhishuList kind {kind} {extra}: {r.status_code} {len(r.content)} {r.text[:420]!r}")
            except Exception as e:  # noqa: BLE001
                note(lines, f"zhishuList kind {kind} ERROR {type(e).__name__}")
            time.sleep(0.6)
    for name, data in (("k9_page", {"zhishukind": "9", "type": "zs", "starttime": "2021-01-01", "endtime": "2021-03-31", "start": "0", "length": "100"}),
                       ("k9_all", {"zhishukind": "9", "type": "zs", "starttime": "", "endtime": "", "start": "0", "length": "3000"}),
                       ("k10_gd", {"zhishukind": "10", "area": "10", "starttime": "", "endtime": "", "start": "0", "length": "3000"}),
                       ("k10_none", {"zhishukind": "10", "starttime": "", "endtime": "", "start": "0", "length": "3000"})):
        try:
            r = s.post(SH + "/marketzhishu/zhishuList", data=data, timeout=(12, 90))
            with open(os.path.join(out, f"cn_shpgx_zhishuList_{name}.json"), "wb") as f:
                f.write(r.content[:1_500_000])
            note(lines, f"zhishuList {name}: {r.status_code} {len(r.content)} bytes; head {r.text[:300]!r}; tail {r.text[-200:]!r}")
        except Exception as e:  # noqa: BLE001
            note(lines, f"zhishuList {name} ERROR {type(e).__name__}")
    # weekly posts: find first post (walk a few list pages) and save three articles
    arts = {}
    for n in (1, 30, 60, 75, 85, 95, 105):
        try:
            t = decode(s.get(f"{SH}/html/xyzx/" + ("index.html" if n == 1 else f"index_{n}.html"), timeout=(12, 60)).content)
            for href, d, ti in re.findall(r'href="([^"]*/html/xyzx/(\d{8})/\d+\.html)"[^>]*>(.*?)</a>', t, re.S):
                ti = re.sub(r"<[^>]+>|\s+", " ", ti).strip()
                if "LNG进口量" in ti:
                    arts[d] = (href, ti)
            time.sleep(0.5)
        except Exception as e:  # noqa: BLE001
            note(lines, f"xyzx page {n} ERROR {type(e).__name__}")
    note(lines, f"weekly posts seen on sampled pages: {len(arts)}; {sorted(arts)[:3]} .. {sorted(arts)[-2:]}")
    for d in sorted(arts)[:2] + sorted(arts)[len(arts) // 2:len(arts) // 2 + 1] + sorted(arts)[-1:]:
        href, ti = arts[d]
        u = href if href.startswith("http") else SH + href
        t = decode(s.get(u, timeout=(12, 60)).content)
        with open(os.path.join(out, f"cn_shpgx_weekly_{d}.html"), "w", encoding="utf-8") as f:
            f.write(t)
        x = text_of(t)
        i = x.find("我的位置")
        note(lines, f"weekly {d} {ti}: {x[i:i + 700]}")


def kesis(out, lines):
    s = requests.Session()
    s.headers.update(UA)
    base = "https://kesis.keei.re.kr"
    for tag, no, seq in (("2020_01", 382, 2), ("2022_xx", None, None), ("2024_09", 615, 1), ("2025_09", 2456, 3)):
        try:
            if no is None:
                t = s.get(base + "/board.es?mid=a10301010000&bid=0013", timeout=(12, 90)).text
                m = re.search(r'title="에너지통계월보\s*\(2022\.09\)[^"]*\.xls[xb]"[^`]*?list_no=(\d+)&seq=(\d+)', t, re.S)
                if not m:
                    note(lines, "KESIS 2022.09 Excel not found in list")
                    continue
                no, seq = m.group(1), m.group(2)
            r = s.get(f"{base}/boardDownload.es?bid=0013&list_no={no}&seq={seq}", timeout=(12, 240))
            ext = "xlsb" if b"xl/workbook.bin" in r.content else "xlsx"
            note(lines, f"KESIS {tag} list_no {no} seq {seq}: {r.status_code} {len(r.content)} bytes {r.headers.get('Content-Type')} "
                        f"{r.headers.get('Content-Disposition', '')[:120]} -> {ext}")
            if r.content[:2] == b"PK" and len(r.content) < 6_000_000:
                with open(os.path.join(out, f"kr_kesis_{tag}.{ext}"), "wb") as f:
                    f.write(r.content)
        except Exception as e:  # noqa: BLE001
            note(lines, f"KESIS {tag} ERROR {type(e).__name__}: {str(e)[:200]}")


def estat_old(out, lines):
    s = requests.Session()
    s.headers.update(UA)
    base = "https://www.e-stat.go.jp"
    try:
        u = f"{base}/stat-search/files?page=1&layout=datalist&toukei=00350300&tstat=000001013141&cycle=1&tclass1=000001013195&tclass2=000001013197&tclass3val=0"
        t = s.get(u, timeout=(12, 60)).text
        years = [y.replace("&amp;", "&") for y in dict.fromkeys(re.findall(r'href="([^"]*year=\d{5}[^"]*month=\d+[^"]*)"', t))]
        note(lines, "e-Stat years: " + " ".join(re.search(r"year=(\d{4})", y).group(1) + "/" + re.search(r"month=(\d+)", y).group(1)[-2:] for y in years))
        for y in years:
            if "year=20140" in y or "year=20250" in y:
                t2 = s.get(base + y, timeout=(12, 60)).text
                rows = re.findall(r"file-download\?statInfId=(\d+)&(?:amp;)?fileKind=(\d)", t2)
                note(lines, f"  {y[-40:]}: {rows}")
                r = s.get(f"{base}/stat-search/file-download?statInfId={rows[0][0]}&fileKind={rows[0][1]}", timeout=(12, 120))
                txt = decode(r.content)
                lng = [ln[:200] for ln in txt.splitlines() if "'3050103" in ln][:4]
                note(lines, f"    {len(r.content)} bytes; header {txt.splitlines()[0][:160]}; LNG rows {lng}")
    except Exception as e:  # noqa: BLE001
        note(lines, f"e-Stat ERROR {type(e).__name__}: {str(e)[:200]}")


if __name__ == "__main__":
    out = run("p4", T)
    extra = []
    for fn in (kesis, shpgx, estat_old):
        try:
            fn(out, extra)
        except Exception as e:  # noqa: BLE001
            note(extra, f"{fn.__name__} ERROR {type(e).__name__}: {e}")
        with open(os.path.join(out, "log2.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(extra) + "\n")
