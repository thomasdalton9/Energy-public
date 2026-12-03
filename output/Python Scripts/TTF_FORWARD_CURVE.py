"""
Dutch TTF natural gas: FRONT-MONTH daily history and FORWARD CURVE (close by delivery month) as an incrementally
archived history: output/Data and Chart Outputs/ttf_forward_curve.xlsx (EUR/MWh).

Built for the Brazil NEWAVE-style model's TTF-linked thermal CVU (south_america/newave/fuel_index.py), in the style of
americas/BRENT_FORWARD_CURVE.py.

Source: Yahoo Finance chart API (unofficial, undocumented; terms restrict automated/commercial use; may change or block without
notice), read with curl_cffi browser impersonation like the Brent pull:
  * front month:  ticker TTF=F (ICE Endex Dutch TTF front-month futures, EUR/MWh), daily closes.
  * every listed contract month: one ticker per delivery month, <root><month code><yy>.<exchange>. The ticker ROOT is not documented, so
    SYMBOL_PATTERNS lists the candidates (NYMEX 'TFM' = Dutch TTF Natural Gas Calendar Month, the one suggested for this build, then
    others); the first pattern that returns data for a near contract is used for all contracts and recorded on the 'Symbols' sheet,
    and `--probe` prints what each pattern returns. THIS SCRIPT WAS WRITTEN IN A SANDBOX THAT COULD NOT REACH YAHOO: the patterns are
    UNTESTED against the live API; run `--probe` once from Actions and fix SYMBOL_PATTERNS if none returns data (the
    front-month history, which only needs TTF=F, does not depend on them).
Yahoo lists only unexpired contracts (expired ones return 404), so a past date's curve holds only contracts alive today; this archive
fills the front months going forward: each run stores every contract still listed, so complete curves exist from the first run
on (1st/15th runs read a contract 2-15 days before it expires; the 28th run is not needed for TTF, whose last trading day is
the 2nd business day before the delivery month, i.e. about the 29th of the month before).

Columns of 'Curve' are contract months YYYY-MM (delivery month). Front month on a date = first contract whose last trading day
(ICE Endex TTF: close of the second UK business day before the first calendar day of the delivery month; weekends only, exchange
holidays ignored) is on or after the date. 'By M' numbers contracts from that front month. The current day's bar is dropped
(intraday). Nothing is filled or interpolated here.

    python3 americas/TTF_FORWARD_CURVE.py [--out PATH] [--start YYYY-MM-DD] [--end YYYY-MM-DD] [--probe]
"""
import argparse
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import xlsx_notes  # noqa: E402

OUT = "output/Data and Chart Outputs/ttf_forward_curve.xlsx"
CODES = "FGHJKMNQUVXZ"
HEAD = {"Accept": "application/json, text/plain, */*"}
SEED_START = date(2018, 1, 1)
FRONT_TICKER = "TTF=F"
SYMBOL_PATTERNS = ["TFM{c}{yy}.NYM", "TTF{c}{yy}.NYM", "TFM{c}{yy}.NYMEX", "TTF{c}{yy}.NYMEX"]
YEARS_AHEAD = 5
FRONT_COL = "TTF_front_EUR_per_MWh"


def contract_months(today):
    y, m = today.year, today.month - 1
    if m < 1:
        y, m = y - 1, 12
    out = []
    while y <= today.year + YEARS_AHEAD:
        out.append((y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def last_trading_day(y, m):
    """Second business day (weekends only) before the first calendar day of the delivery month."""
    d = date(y, m, 1)
    n = 0
    while n < 2:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return d


def front_month(d):
    y, m = d.year, d.month
    for _ in range(40):
        if last_trading_day(y, m) >= d:
            return y, m
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)


def fetch(session, ticker, start, end):
    """Daily closes {trade_date: close} for [start, end) in <=1-year windows, or None if the ticker is unknown.
    Returns (rows, currency)."""
    rows, d0, known, cur = {}, start, False, None
    while d0 < end:
        d1 = min(date(d0.year + 1, d0.month, min(d0.day, 28)), end)
        p1 = int(datetime(d0.year, d0.month, d0.day, tzinfo=timezone.utc).timestamp())
        p2 = int(datetime(d1.year, d1.month, d1.day, tzinfo=timezone.utc).timestamp())
        r = None
        for host in ("query1", "query2"):
            for attempt in range(3):
                try:
                    r = session.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{ticker}?period1={p1}&period2={p2}&interval=1d",
                                    impersonate="chrome", timeout=40, headers=HEAD)
                except Exception as e:  # noqa: BLE001
                    print(f"  {ticker}: {type(e).__name__}", flush=True)
                    r = None
                    time.sleep(2)
                    continue
                if r.status_code in (200, 400, 404):
                    break
                time.sleep(3 * (attempt + 1))
            if r is not None and r.status_code in (200, 400, 404):
                break
        if r is None or r.status_code not in (200, 400, 404):
            raise RuntimeError(f"{ticker}: HTTP {getattr(r, 'status_code', None)}")
        if r.status_code == 404:
            if not known:
                return None, None
        elif r.status_code == 200:
            res = (r.json().get("chart") or {}).get("result")
            if res:
                known = True
                cur = res[0]["meta"].get("currency", cur)
                off = res[0]["meta"].get("gmtoffset", 0)
                ts = res[0].get("timestamp") or []
                cl = res[0]["indicators"]["quote"][0].get("close") or []
                for t, c in zip(ts, cl):
                    if c is not None:
                        rows[(datetime.fromtimestamp(t + off, tz=timezone.utc)).date()] = float(c)
        d0 = d1
        time.sleep(0.25)
    return rows, cur


def load_sheet(path, name):
    try:
        df = pd.read_excel(path, sheet_name=name, index_col=0)
    except (FileNotFoundError, ValueError):
        return pd.DataFrame()
    df.index = pd.to_datetime(df.index)
    df.columns = [str(c) for c in df.columns]
    return df.sort_index()


def probe(session, today):
    print("probe: front ticker", FRONT_TICKER)
    rows, cur = fetch(session, FRONT_TICKER, today - timedelta(days=30), today)
    print("  ", None if rows is None else (len(rows), cur, sorted(rows.items())[-3:]))
    y, m = today.year, today.month + 3
    y, m = (y + (m - 1) // 12, (m - 1) % 12 + 1)
    for pat in SYMBOL_PATTERNS:
        t = pat.format(c=CODES[m - 1], yy=str(y)[2:])
        rows, cur = fetch(session, t, today - timedelta(days=30), today)
        print(f"  {t}:", None if rows is None else (len(rows), cur, sorted(rows.items())[-2:]))


def pick_pattern(session, today, start, end):
    """First SYMBOL_PATTERNS entry that returns data for one of the next 6 contracts."""
    cm = [c for c in contract_months(today) if c >= (today.year, today.month)][:6]
    for pat in SYMBOL_PATTERNS:
        for y, m in cm:
            rows, cur = fetch(session, pat.format(c=CODES[m - 1], yy=str(y)[2:]), max(start, today - timedelta(days=60)), end)
            if rows:
                return pat, cur
    return None, None


NOTES = [
    "UNITS",
    "Prices: euros per megawatt-hour (EUR/MWh), daily close of Dutch TTF natural gas futures, via Yahoo Finance (see Source). Not an official settlement file.",
    "",
    "WHAT THIS COVERS",
    "{coverage}",
    "",
    "SHEETS",
    "Front month: daily close of Yahoo ticker TTF=F (ICE Endex Dutch TTF front month). History store: each run re-reads from 14 days before the last stored date.",
    "Monthly: mean of the front-month daily closes by calendar month, with the number of trading days (the CVU hook uses complete months only).",
    "Curve: rows = trade date, columns = contract (delivery) month YYYY-MM; the history store of the forward curve, each run adds the new trade dates.",
    "By M: the same prices numbered from the front month on that date (M1 = front contract). Blank = contract not in the archive.",
    "Snapshots: the curve on selected trade dates (latest, 1/3/6/12 months earlier); rows = contract month. Past columns hold only contracts still listed today.",
    "Symbols: the Yahoo ticker pattern used for the contract months and the currency Yahoo reports for it.",
    "",
    "SOURCE AND CAVEATS",
    "Yahoo Finance chart API (query1.finance.yahoo.com/v8/finance/chart/<ticker>), unofficial and undocumented; its terms restrict automated and "
    "commercial use and it can change or block without notice. Read from GitHub Actions with TLS impersonation. The contract ticker root "
    "(SYMBOL_PATTERNS in the script) was not verifiable when the script was written: run the workflow with probe=true once.",
    "Yahoo lists only unexpired contracts, so the history of a date shows the contracts alive today (front months of past dates are missing); "
    "complete curves build up from the first run on. The current day's bar is dropped (intraday).",
    "Front-month rule: ICE Endex TTF last trading day = close of the second UK business day before the first day of the delivery month "
    "(weekends only; holidays ignored).",
    "Run log: {runlog}",
]
SECTIONS = ["UNITS", "WHAT THIS COVERS", "SHEETS", "SOURCE AND CAVEATS"]


def build_sheets(curve):
    curve = curve.dropna(how="all").sort_index()
    curve = curve[sorted(curve.columns)]
    curve.index.name = "trade_date"
    rows = {}
    for d, r in curve.iterrows():
        fy, fm = front_month(d.date())
        rec = {}
        for n in range(1, 25):
            y, m = divmod(fy * 12 + fm - 1 + n - 1, 12)
            v = r.get(f"{y}-{m + 1:02d}")
            rec[f"M{n}"] = None if v is None or pd.isna(v) else v
        rows[d] = rec
    byM = pd.DataFrame.from_dict(rows, orient="index").sort_index().dropna(how="all", axis=1)
    byM.index.name = "trade_date"
    last = curve.index.max()
    targets = {"latest": last, "1 month earlier": last - pd.DateOffset(months=1), "3 months earlier": last - pd.DateOffset(months=3),
               "6 months earlier": last - pd.DateOffset(months=6), "12 months earlier": last - pd.DateOffset(months=12)}
    snap = {}
    for label, t in targets.items():
        c = curve.index[curve.index <= t]
        if len(c):
            snap[f"{label} ({c.max().strftime('%d-%b-%Y')})"] = curve.loc[c.max()]
    snaps = pd.DataFrame(snap).dropna(how="all")
    snaps.index = pd.to_datetime([f"{i}-01" for i in snaps.index])
    snaps.index.name = "contract_month"
    return curve, byM, snaps


def main(session=None, argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--start", help="backfill: earliest trade date to request (YYYY-MM-DD)")
    ap.add_argument("--end", help="latest trade date to request, exclusive (default today)")
    ap.add_argument("--probe", action="store_true", help="print what Yahoo returns for the front ticker and each symbol pattern, then stop")
    a = ap.parse_args(argv)
    if session is None:
        from curl_cffi import requests as cr
        session = cr.Session()
    today = datetime.now(timezone.utc).date()
    if a.probe:
        probe(session, today)
        return
    end = date.fromisoformat(a.end) if a.end else today
    front_old = load_sheet(a.out, "Front month")
    arch = load_sheet(a.out, "Curve")
    if a.start:
        start = date.fromisoformat(a.start)
    elif len(front_old):
        start = front_old.index.max().date() - timedelta(days=14)
    else:
        start = SEED_START
    print(f"Archive: front {len(front_old)} dates, curve {len(arch)} dates; requesting {start} to {end}", flush=True)
    rows, cur_front = fetch(session, FRONT_TICKER, start, end)
    if not rows:
        sys.exit(f"no data for {FRONT_TICKER} - source changed or blocked")
    front = pd.Series(rows, name=FRONT_COL, dtype=float)
    front.index = pd.to_datetime(front.index)
    if len(front_old):
        front = front.combine_first(front_old[FRONT_COL])
    front = front.sort_index()
    front.index.name = "trade_date"
    pat, cur_c = pick_pattern(session, today, start, end)
    got, missing = {}, []
    if pat is None:
        print("  WARNING: no contract ticker pattern returned data; the Curve sheet is not refreshed (front month only)", flush=True)
        comb = arch
    else:
        for y, m in contract_months(today):
            name = f"{y}-{m:02d}"
            r, _ = fetch(session, pat.format(c=CODES[m - 1], yy=str(y)[2:]), start, end)
            if r is None:
                missing.append(name)
                continue
            got[name] = pd.Series(r, dtype=float)
            print(f"  {name}: {len(r)} rows", flush=True)
        new = pd.DataFrame(got)
        new.index = pd.to_datetime(new.index)
        comb = new.combine_first(arch) if len(arch) else new
        if len(arch):
            comb.update(new)
    monthly = front.groupby(front.index.to_period("M")).agg(["mean", "count"])
    monthly.index = monthly.index.to_timestamp()
    monthly.columns = ["TTF_front_mean_EUR_per_MWh", "trading_days"]
    monthly.index.name = "month"
    sheets = {"Front month": front.to_frame(), "Monthly": monthly}
    cov = f"TTF front month {front.index.min():%d-%b-%Y} to {front.index.max():%d-%b-%Y}, {len(front)} trade dates (currency reported by Yahoo: {cur_front})."
    if len(comb.dropna(how="all")):
        curve, byM, snaps = build_sheets(comb)
        cnt = curve.notna().sum(axis=1)
        sheets.update({"Curve": curve, "By M": byM, "Snapshots": snaps})
        cov += (f" Forward curve {curve.index.min():%d-%b-%Y} to {curve.index.max():%d-%b-%Y}, {len(curve)} trade dates, {curve.shape[1]} contract months "
                f"({curve.columns[0]} to {curve.columns[-1]}); contracts per date: latest {int(cnt.iloc[-1])}, maximum {int(cnt.max())}.")
    sheets["Symbols"] = pd.DataFrame({"item": ["front ticker", "contract pattern used", "contract currency (Yahoo)", "contracts not listed"],
                                      "value": [FRONT_TICKER, pat or "none returned data", cur_c or "", ", ".join(missing) or "-"]})
    notes = [l.format(coverage=cov, runlog=f"{today}: requested {start}..{end}, contracts found {len(got)}, not listed {len(missing)}") for l in NOTES]
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    xlsx_notes.write_workbook(a.out, sheets, notes, SECTIONS)
    import openpyxl
    wb = openpyxl.load_workbook(a.out)
    for n in ("Front month", "Curve", "By M"):
        if n in wb.sheetnames:
            ws = wb[n]
            for (c,) in ws.iter_rows(min_row=2, max_col=1):
                c.number_format = "dd-mmm-yyyy"
            ws.column_dimensions["A"].width = 14
    if "Snapshots" in wb.sheetnames:
        for (c,) in wb["Snapshots"].iter_rows(min_row=2, max_col=1):
            c.number_format = "mmm/yy"
    wb.save(a.out)
    print(f"Saved {a.out}: front {front.index.min().date()}..{front.index.max().date()} ({len(front)}), {len(got)} contracts")
    if (today - front.index.max().date()).days > 7:
        sys.exit("STALE: latest trade date is more than 7 days old")


if __name__ == "__main__":
    main()
