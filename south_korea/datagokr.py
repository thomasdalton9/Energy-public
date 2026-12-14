"""Shared helper for file datasets on South Korea's Public Data Portal (data.go.kr), keyless.

The dataset page https://www.data.go.kr/data/<pk>/fileData.do no longer carries the download id in its HTML (it did until
2026). The page's download button calls fn_fileDataDown('<pk>', '<uddi>', '', '<sn>', ...), whose script asks
/tcs/dss/selectFileDataDownload.do?publicDataPk=<pk>&publicDataDetailPk=<uddi>&fileDetailSn=<sn> for a JSON answer that
holds the attachment id (FILE_...), and the file itself is /cmm/cmm/fileDownload.do?atchFileId=<id>&fileDetailSn=<sn>.
The page <title> is the file name and carries the as-of date (e.g. ..._20260930), so a pull can skip a file it has.
The portal sometimes refuses connections for minutes at a time, hence the patient retries."""
import re
import sys
import time

import requests

SITE = "https://www.data.go.kr"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "ko-KR,ko;q=0.9"}


def get(url, headers=None, tries=5):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers={**UA, **(headers or {})}, timeout=(20, 120))
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last = e
            print(f"  attempt {i + 1}/{tries} {url[:80]}: {type(e).__name__}", file=sys.stderr)
            time.sleep(8 * (i + 1))
    raise last


def page_url(pk):
    return f"{SITE}/data/{pk}/fileData.do"


def file_info(pk):
    """(file name from the page title, uddi, serial) of the dataset's current file - one request."""
    t = get(page_url(pk)).text
    title = re.search(r"<title>(.*?)</title>", t, re.S)
    name = title.group(1).split("|")[0].strip() if title else ""
    m = re.search(r"fn_fileDataDown\('(\d+)',\s*'([^']+)',\s*'([^']*)',\s*'([^']*)'", t)
    if not m:
        raise RuntimeError(f"data.go.kr {pk}: no download call on the dataset page")
    return name, m.group(2), m.group(4) or "1"


def download(pk, uddi, sn="1"):
    """(file bytes, attachment id) of the dataset's current file - two requests."""
    ref = {"Referer": page_url(pk)}
    r = get(f"{SITE}/tcs/dss/selectFileDataDownload.do?publicDataPk={pk}&publicDataDetailPk={uddi}&fileDetailSn={sn}",
            headers={**ref, "X-Requested-With": "XMLHttpRequest"})
    fid = re.search(r"FILE_\d+", r.text)
    if not fid:
        raise RuntimeError(f"data.go.kr {pk}: no attachment id in the download answer")
    s = re.search(r'"fileDetailSn"\s*:\s*"?(\d+)', r.text)
    body = get(f"{SITE}/cmm/cmm/fileDownload.do?atchFileId={fid.group(0)}&fileDetailSn={s.group(1) if s else sn}",
               headers=ref).content
    return body, fid.group(0)
