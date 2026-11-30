"""One-off diagnosis of the South (submarket 2) first-month CMO spike in the NEWAVE-style model back-test.

For one start (AS_OF back-test build, as NEWAVE_BACKTEST.py) it trains the model briefly, then prints the first-stage
CMO per submarket for a list of experiments, each a change to the problem dict `p` before training:
  base          the model as built
  novmin        VminOp penalty off everywhere
  noSvmin       VminOp curve removed for the South REEs only (SUL 2, IGUACU 11)
  no11vmin      VminOp curve removed for IGUACU (REE 11) only
  lam0          CVaR weight 0
  limX          SE->S interchange limit x X in every block (e.g. lim1.25)
  vminMonth     VminOp penalised only in curva.dat's MES PENALIZACAO month (build(vmin_month_only=True))
Also prints the first-stage block CMO, SE->S flow against its block limits, South hydro and thermal.
Result 12 Nov 2026 start 2026-03, 40 iterations: base SE 295 / S 1188; noSvmin S 423; lim1.25 S 347 (SE 287);
see the run report. Usage: NEWAVE_CACHE=<copy of the ONS cache> python3 NEWAVE_SOUTH_SPIKE_DIAG.py 2026-03 40 base,noSvmin
"""
import copy
import os
import sys

import numpy as np
import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [REPO, os.path.join(REPO, "south_america"), os.path.join(REPO, "south_america", "newave"),
                os.path.join(REPO, "discovery_archive", "south_america")]
import BRAZIL_NEWAVE_MODEL as M  # noqa: E402
import NEWAVE_BACKTEST as BT  # noqa: E402
import newave_inputs as ni  # noqa: E402
import sddp  # noqa: E402


def main():
    start, iters, exps = sys.argv[1], int(sys.argv[2]), sys.argv[3].split(",")
    S = pd.Timestamp(start + "-01")
    ni.AS_OF = S
    sc, _info = BT.system_scale(S, BT.historic_actuals())
    kw = dict(start=S, horizon_end=S + pd.DateOffset(months=35), system_scale=sc)
    built = {}
    for e in exps:
        month_only = e == "vminMonth"
        if month_only not in built:
            built[month_only] = M.build("committed", vmin_month_only=month_only, **kw)[0]
        p = copy.deepcopy(built[month_only])
        W = np.asarray(p["w"])
        sub = np.asarray(p["ree_sub"])
        if e == "novmin":
            p["vmin_cost"] = 0.0
        if e == "lam0":
            p["cvar_lambda"] = 0.0
        if e == "noSvmin":
            for t in range(p["T"]):
                p["vmin"][t][sub == 2] = np.nan
        if e == "no11vmin":
            for t in range(p["T"]):
                p["vmin"][t][7] = np.nan           # index 7 = REE 11 (IGUACU) in the model's REE order
        if e.startswith("lim"):
            for t in range(p["T"]):
                p["flow_max"][t][0] = p["flow_max"][t][0] * float(e[3:])
        model = sddp.SDDP(p)
        model.train(max_iter=iters, passes=3, budget_s=300, verbose=False)
        stg = model.stages[0]
        C = stg.col
        _obj, _s, _z, _ds, _dz, x, y = stg.solve(p["s0"], p["z0"], p["eps_first"])
        cb = y[stg.r_bal] / (stg.cost * W[None, :])
        print(f"EXP {e}: CMO SE,S,NE,N = {(cb * W).sum(1).round(0)}; SE->S flow {(x[C['f']][0]).round(0)} vs limit "
              f"{np.asarray(p['flow_max'][0][0]).round(0)}; South hydro {(x[C['g']][sub == 2].sum(0) @ W):.0f} MW, "
              f"thermal {(x[C['gt']][np.asarray(p['th_sub']) == 2].sum(0) @ W):.0f} MW", flush=True)


if __name__ == "__main__":
    main()
