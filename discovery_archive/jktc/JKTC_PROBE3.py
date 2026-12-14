"""JKTC gap probe 3: KESIS monthly energy statistics bulletin (xlsb inside the 'all files' download), data.go.kr KOGAS file
datasets (retry; the portal answered connect timeouts in probe 2), SHPGX data endpoints and its weekly E-Gas LNG import
posts, Japan Customs code tables. Results: discovery_archive/results/jktc/p3/."""
import io
import json
import os
import re
import sys
import time
import zipfile

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jktc_probe_common import UA, decode, run, text_of  # noqa: E402

SH = "https://www.shpgx.com"
T = [
    dict(name="jp_customs_country", url="https://www.customs.go.jp/toukei/sankou/code/country.htm", show=1500),
    dict(name="jp_customs_country_e", url="https://www.customs.go.jp/toukei/sankou/code/country_e.htm", show=1500),
    dict(name="jp_customs_gaikyo", url="https://www.customs.go.jp/toukei/sankou/code/gaikyo.htm", links=r"htm|csv|xls", show=600),
    *[dict(name="cn_shpgx_js_" + j.split("/")[-1].replace(".js", ""), url=f"{SH}/js/{j}", ext="js", show=100)
      for j in ("charts/chuzhanjiage.js", "area_chart.js", "charts/lngprice.js", "charts/yhtrqsj.js", "jquery.mypagination.js")],
    dict(name="cn_shpgx_cld_hist", url=f"{SH}/html/zgjkxhLNGdajglssj.html", show=300),
    dict(name="cn_shpgx_xyzx_2", url=f"{SH}/html/xyzx/index_2.html", show=100),
    dict(name="cn_shpgx_xyzx_260", url=f"{SH}/html/xyzx/index_260.html", show=100),
    dict(name="cn_shpgx_xyzx_120", url=f"{SH}/html/xyzx/index_120.html", show=100),
    dict(name="cn_shpgx_static_lng", url=f"{SH}/static/js/LNG_staticjson.json", show=600),
]


def note(lines, s):
    print(s, flush=True)
    lines.append(s)


def shpgx(out, lines):
    s = requests.Session()
    s.headers.update(UA)
    s.headers.update({"Referer": SH + "/html/czjg.html", "X-Requested-With": "XMLHttpRequest"})
    calls = [
        ("list9", "/marketzhishu/list9", {}), ("list4", "/marketzhishu/list4", {"type": "zs"}), ("map", "/marketzhishu/map", {"strdate": ""}),
        ("map_old", "/marketzhishu/map", {"strdate": "2022-06-15"}), ("list5", "/marketzhishu/list5", {"type": "zs"}),
        ("list2", "/marketzhishu/list2", {}), ("list_3_22", "/marketzhishu/list/3/22", {}), ("zhishu_list3", "/dataprovide/zhishu/list3", {}),
        ("zhishunew_list6", "/dataprovide/zhishunew/list6", {"type": "zs"}), ("lngzhishu_list4", "/lngzhishu/list4", {}),
        ("webdata", "/lngdata/webdata.do", {}), ("token", "/createToken.jspx", {}),
        ("png_k10", "/exdata/pngexchangedata/pagelist.json", {"zhishukind": "10", "starttime": "", "start": "0", "length": "25"}),
        ("png_k10_old", "/exdata/pngexchangedata/pagelist.json", {"zhishukind": "10", "starttime": "2023-03-01", "start": "0", "length": "25"}),
        ("lngreport", "/eplatform/lngdata/report/listAll", {"start": "0", "length": "25"}),
    ]
    for name, path, data in calls:
        try:
            r = s.post(SH + path, data=data, timeout=(12, 60))
            with open(os.path.join(out, f"cn_shpgx_api_{name}.txt"), "wb") as f:
                f.write(r.content[:400_000])
            note(lines, f"SHPGX POST {path} {data}: {r.status_code} {r.headers.get('Content-Type')} {len(r.content)} bytes: {r.text[:700]!r}")
        except Exception as e:  # noqa: BLE001
            note(lines, f"SHPGX POST {path} ERROR {type(e).__name__}: {str(e)[:200]}")
        time.sleep(1)
    # weekly E-Gas posts: how far back, and how regular
    found = []
    for n in list(range(1, 9)) + [20, 40, 80, 160, 240]:
        try:
            u = f"{SH}/html/xyzx/" + ("index.html" if n == 1 else f"index_{n}.html")
            t = decode(s.get(u, timeout=(12, 60)).content)
            items = re.findall(r'href="([^"]*/html/xyzx/(\d{8})/\d+\.html)"[^>]*>(.*?)</a>', t, re.S)
            eg = [(d, re.sub(r"<[^>]+>|\s+", " ", ti).strip()[:70]) for _, d, ti in items if "E-Gas" in ti or "LNG进口量" in ti]
            note(lines, f"SHPGX xyzx page {n}: {len(items)} items, dates {items[-1][1] if items else None}..{items[0][1] if items else None}, E-Gas weekly {len(eg)}: {eg[:3]}")
            found += eg
            time.sleep(0.5)
        except Exception as e:  # noqa: BLE001
            note(lines, f"SHPGX xyzx page {n} ERROR {type(e).__name__}: {str(e)[:160]}")


def kesis(out, lines):
    s = requests.Session()
    s.headers.update(UA)
    base = "https://kesis.keei.re.kr"
    try:
        t = s.get(base + "/board.es?mid=a10301010000&bid=0013", timeout=(12, 90)).text
        nos = re.findall(r"fileDownAll\.es\?bid=0013&(?:amp;)?list_no=(\d+)", t)
        titles = re.findall(r'title="(에너지통계월보[^"]+\.xlsb)"', t)
        note(lines, f"KESIS bulletin list: {len(nos)} items {nos[:4]}; xlsb titles {titles[:3]}")
        # any direct per-file link pattern near the xlsb title
        i = t.find(".xlsb")
        note(lines, "KESIS html near first xlsb: " + re.sub(r"\s+", " ", t[max(0, i - 900):i + 300]))
        r = s.get(f"{base}/publication/fileDownAll.es?bid=0013&list_no={nos[0]}", timeout=(12, 300))
        note(lines, f"KESIS fileDownAll {nos[0]}: {r.status_code} {r.headers.get('Content-Type')} {len(r.content)} bytes {r.headers.get('Content-Disposition', '')[:160]}")
        z = zipfile.ZipFile(io.BytesIO(r.content))
        for zi in z.infolist():
            raw = zi.filename.encode("cp437", "replace")
            for enc in ("utf-8", "cp949"):
                try:
                    nm = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    nm = zi.filename
            note(lines, f"  zip member {nm} {zi.file_size} bytes")
            if zi.filename.lower().endswith(".xlsb"):
                data = z.read(zi)
                if len(data) < 12_000_000:
                    with open(os.path.join(out, "kr_kesis_bulletin_latest.xlsb"), "wb") as f:
                        f.write(data)
                from pyxlsb import open_workbook
                dump = []
                with open_workbook(io.BytesIO(data)) as wb:
                    note(lines, f"  xlsb sheets ({len(wb.sheets)}): {wb.sheets}")
                    for sh in wb.sheets:
                        with wb.get_sheet(sh) as ws:
                            rows = []
                            for k, row in enumerate(ws.rows()):
                                if k < 14 or k % 40 == 0:
                                    rows.append(" | ".join("" if c.v is None else str(c.v)[:16] for c in row[:18]))
                            dump.append(f"##### {sh} ({k + 1} rows)\n" + "\n".join(rows))
                with open(os.path.join(out, "kr_kesis_bulletin_latest_dump.txt"), "w", encoding="utf-8") as f:
                    f.write("\n".join(dump))
    except Exception as e:  # noqa: BLE001
        note(lines, f"KESIS ERROR {type(e).__name__}: {str(e)[:300]}")


def datagokr(out, lines):
    s = requests.Session()
    s.headers.update(UA)

    def get(u, **kw):
        last = None
        for i in range(3):
            try:
                return s.get(u, timeout=(20, 90), **kw)
            except requests.RequestException as e:
                last = e
                time.sleep(6)
        raise last
    try:
        js = get("https://www.data.go.kr/js/biz/datset/script_fileDetail.js").text
        with open(os.path.join(out, "kr_dgk_script_fileDetail.js"), "w", encoding="utf-8") as f:
            f.write(js)
        i = js.find("fn_fileDataDown")
        note(lines, "data.go.kr js fn_fileDataDown: " + re.sub(r"\s+", " ", js[i:i + 2500]))
    except Exception as e:  # noqa: BLE001
        note(lines, f"data.go.kr js ERROR {type(e).__name__}: {str(e)[:200]}")
        return
    for pk in (15112209, 15127555, 15049902, 15040824, 15049906, 15049904, 15049932, 15049930, 15083337, 15088508, 15040819,
               3053100, 3074325, 15102989, 15129722):
        try:
            page = f"https://www.data.go.kr/data/{pk}/fileData.do"
            t = get(page).text
            m = re.search(r"fn_fileDataDown\('(\d+)',\s*'([^']+)',\s*'([^']*)',\s*'([^']*)',\s*'([^']*)'\)", t)
            title = re.search(r"<title>(.*?)</title>", t, re.S).group(1).strip()[:90]
            x = text_of(t)
            note(lines, f"data.go.kr {pk}: {title} | args {m.groups() if m else None}")
            note(lines, "  " + x[x.find("설명"):][:520])
            if not m:
                continue
            got = sn = None
            for u in (f"https://www.data.go.kr/tcs/dss/selectFileDataDownload.do?publicDataPk={pk}&publicDataDetailPk={m.group(2)}&fileDetailSn={m.group(4)}",
                      f"https://www.data.go.kr/tcs/dss/selectFileDataDownload.do?recommendDataYn=Y&publicDataPk={pk}&publicDataDetailPk={m.group(2)}"):
                r = get(u, headers={"Referer": page, "X-Requested-With": "XMLHttpRequest"})
                note(lines, f"  {u[36:130]} -> {r.status_code} {r.headers.get('Content-Type')} {r.text[:500]!r}")
                fid = re.search(r"FILE_\d+", r.text)
                if fid:
                    got = fid.group(0)
                    sm = re.search(r'"fileDetailSn"\s*:\s*"?(\d+)', r.text)
                    sn = sm.group(1) if sm else "1"
                    break
            if not got:
                continue
            r = get(f"https://www.data.go.kr/cmm/cmm/fileDownload.do?atchFileId={got}&fileDetailSn={sn}", headers={"Referer": page})
            with open(os.path.join(out, f"kr_dgk_{pk}.csv"), "wb") as f:
                f.write(r.content[:3_000_000])
            body = decode(r.content)
            note(lines, f"  DOWNLOAD {got} sn {sn}: {r.status_code} {len(r.content)} bytes; lines {body.count(chr(10))}")
            note(lines, "  head: " + " | ".join(body.splitlines()[:4])[:700])
            note(lines, "  tail: " + " | ".join(body.splitlines()[-2:])[:400])
            time.sleep(1)
        except Exception as e:  # noqa: BLE001
            note(lines, f"data.go.kr {pk} ERROR {type(e).__name__}: {str(e)[:200]}")


if __name__ == "__main__":
    out = run("p3", T)
    extra = []
    for fn in (kesis, shpgx, datagokr):
        try:
            fn(out, extra)
        except Exception as e:  # noqa: BLE001
            note(extra, f"{fn.__name__} ERROR {type(e).__name__}: {e}")
        with open(os.path.join(out, "log2.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(extra) + "\n")
