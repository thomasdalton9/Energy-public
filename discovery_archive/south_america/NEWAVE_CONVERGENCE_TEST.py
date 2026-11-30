"""ONE-OFF convergence / stability test of the NEWAVE-style SDDP (first-month CMO spread over seeds and settings).

Builds the problem once as of a start (default 2025-09, 36 months + post-study months) and trains it several times
with different forward-sampling seeds / settings; the first-month CMO is read from stage 0 (its state is fixed, so
one solve gives it, no simulation needed).
Usage: python3 discovery_archive/south_america/NEWAVE_CONVERGENCE_TEST.py --start 2025-09 \
           --configs "name:key=val,key=val;name2:..." [--out result.csv]
Keys: iters, passes, seed, budget (minutes), post (post-study months), workers, plus the train() options (sel, stop,
forwards, min_iter, consec, tol, fwd_pool, resample, n_open; see sddp.SDDP.train).
"""
import argparse
import json
import os
import sys
import time

import numpy as np
import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for d in ("", "south_america", "south_america/newave", "discovery_archive/south_america"):
    sys.path.insert(0, os.path.join(REPO, d))
import BRAZIL_NEWAVE_MODEL as M  # noqa: E402
import newave_inputs as ni  # noqa: E402
import sddp  # noqa: E402
import NEWAVE_BACKTEST as BT  # noqa: E402

TRAIN_KEYS = ("sel", "forwards", "stop", "min_iter", "consec", "fwd_pool", "resample", "n_open")


def parse(cfg):
    name, _, kv = cfg.partition(":")
    d = {}
    for x in filter(None, kv.split(",")):
        k, v = x.split("=")
        d[k] = float(v)
    return name, d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2025-09")
    ap.add_argument("--configs", required=True)
    ap.add_argument("--months", type=int, default=36)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    S = pd.Timestamp(a.start + "-01")
    ni.AS_OF = S
    act = BT.historic_actuals()
    sc, _ = BT.system_scale(S, act)
    results, cache = [], {}
    for cfg in a.configs.split(";"):
        name, k = parse(cfg)
        post = int(k.get("post", M.POST_MONTHS))
        if post not in cache:
            M.POST_MONTHS = post
            cache[post] = M.build("committed", start=S, horizon_end=S + pd.DateOffset(months=a.months - 1),
                                  system_scale=sc)[0]
        p = cache[post]
        t0 = time.time()
        kw = {x: int(k[x]) for x in TRAIN_KEYS if x in k}
        if "tol" in k:
            kw["tol"] = k["tol"]
        model = sddp.SDDP(p, seed=int(k.get("seed", 1)), workers=int(k.get("workers", 1)))
        log = model.train(max_iter=int(k.get("iters", 80)), passes=int(k.get("passes", 6)),
                          budget_s=k.get("budget", 6) * 60, verbose=False, **kw)
        el = time.time() - t0
        st = model.stages[0]
        _o, _s, _z, _a, _b, x, y = st.solve(p["s0"], p["z0"], p["eps_first"])
        w = np.asarray(p["w"])
        cmo = ((y[st.r_bal] / (st.cost * w[None, :])) * w[None, :]).sum(axis=1)
        r = dict(name=name, **k, iterations=len(log), seconds=round(el), lb=round(log[-1]["lower_bound"], 1),
                 cmo_SE=round(float(cmo[0]), 1), cmo_S=round(float(cmo[1]), 1),
                 cmo0_trace=[round(r["cmo0"]) for r in log[::2]], zsup_last=round(log[-1]["forward_mean"], 1),
                 zsup_se=round(log[-1]["forward_se"], 1), cuts=sum(s.ncuts for s in model.stages), stop_reason=getattr(model, "stop_reason", ""))
        print(json.dumps(r), flush=True)
        results.append(r)
        model.close()
    if a.out:
        pd.DataFrame(results).to_csv(a.out, index=False)


if __name__ == "__main__":
    main()
