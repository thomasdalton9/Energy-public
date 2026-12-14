"""One-off validation run (14 Dec 2026): run the new JKTC production pulls once from GitHub Actions on branch jktc-build,
add their charts, and log what each printed to discovery_archive/results/jktc/run/log.txt. The probe workflow commits the
workbooks they write (first-run history) together with the log."""
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "output", "Data and Chart Outputs")
RES = os.path.join(ROOT, "discovery_archive", "results", "jktc", "run")
JOBS = [
    ("japan/JAPAN_METI_GAS.py", "japan_meti_gas_monthly.xlsx", 900),
    ("japan/JAPAN_CUSTOMS_ORIGIN.py", "japan_energy_imports_by_origin_monthly.xlsx", 330),
    ("south_korea/SOUTH_KOREA_KOGAS_GAS.py", "south_korea_gas_kogas.xlsx", 240),
    ("south_korea/SOUTH_KOREA_KESIS_MONTHLY.py", "south_korea_kesis_monthly.xlsx", 200),
    ("south_korea/SOUTH_KOREA_LNG_IMPORTS.py", "south_korea_lng_imports_monthly.xlsx", 120),
    ("asia/CHINA_SHPGX_LNG.py", "china_shpgx_lng_prices_daily.xlsx", 90),
]


def run(cmd, limit):
    t = time.time()
    try:
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=limit)
        return p.returncode, (p.stdout + p.stderr)[-6000:], time.time() - t
    except subprocess.TimeoutExpired as e:
        return -9, f"TIMEOUT after {limit}s\n{(e.stdout or b'')[-3000:]}", time.time() - t


def main():
    os.makedirs(RES, exist_ok=True)
    # the second line of discovery_archive/jktc/RUN, if any, names the scripts to run (substring match)
    with open(os.path.join(ROOT, "discovery_archive", "jktc", "RUN"), encoding="utf-8") as f:
        only = sys.argv[1:] or f.read().split("\n")[1:2][0:1]
    only = [o.strip() for o in only if o.strip()]
    lines = []
    for script, wbname, limit in JOBS:
        if only and not any(o in script for o in only):
            continue
        path = os.path.join(OUT, wbname)
        rc, out, secs = run([sys.executable, script, "--out", path], limit)
        lines.append(f"=== {script} rc {rc} {secs:.0f}s\n{out}")
        print(lines[-1], flush=True)
        if os.path.exists(path):
            rc, out, secs = run([sys.executable, "add_charts.py", path], 120)
            lines.append(f"--- add_charts {wbname} rc {rc} {secs:.0f}s\n{out[-1500:]}")
            print(lines[-1], flush=True)
    with open(os.path.join(RES, "log.txt" if not only else "log_" + "_".join(os.path.basename(o) for o in only) + ".txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
