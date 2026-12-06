"""Gauntlet runner: python dev/run.py [N matches per opponent] [opponent,...]"""

from __future__ import annotations

import math
import os
import sys
import time
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("POKERPROJECT_LOG", "0")

import bot as B  # noqa: E402
import opponents as O  # noqa: E402
import sim  # noqa: E402

CONFIGS = {
    # (start_stack, sb, bb, hands_per_level, mult)
    "deep": (10000, 50, 100, 20, 1.5),
    "mid": (1000, 5, 10, 10, 1.5),
    "turbo": (1500, 25, 50, 10, 2.0),
}


def one(args):
    opp_name, i, cfg_name = args
    stack, sb, bb, hpl, mult = CONFIGS[cfg_name]
    opp_cls = O.roster()[opp_name]
    me = B.MyBot()
    other = opp_cls() if opp_name != "self" else B.MyBot()
    seed = hash((opp_name, i, cfg_name)) & 0xFFFFFFFF
    if i % 2 == 0:
        w, hands, st = sim.play_match(me, other, stack, sim.default_schedule(sb, bb, 20, mult), hpl, seed=seed)
        mine = 0
    else:
        w, hands, st = sim.play_match(other, me, stack, sim.default_schedule(sb, bb, 20, mult), hpl, seed=seed)
        mine = 1
    t = st.timings[mine]
    return opp_name, w == mine, hands, max(t) if t else 0, sum(t) / max(1, len(t)), st.illegal[mine], st.errors[mine]


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    names = sys.argv[2].split(",") if len(sys.argv) > 2 else list(O.roster().keys())
    cfg = sys.argv[3] if len(sys.argv) > 3 else "deep"
    jobs = [(nm, i, cfg) for nm in names for i in range(n)]
    t0 = time.time()
    with Pool(int(os.environ.get("PROCS", "2"))) as p:
        res = p.map(one, jobs, chunksize=1)
    by = {}
    for nm, won, hands, mx, avg, ill, err in res:
        d = by.setdefault(nm, [0, 0, 0, 0.0, 0.0, 0, 0])
        d[0] += won
        d[1] += 1
        d[2] += hands
        d[3] = max(d[3], mx)
        d[4] += avg
        d[5] += ill
        d[6] += err
    print("config=%s  %d matches in %.0fs" % (cfg, len(jobs), time.time() - t0))
    for nm in names:
        w, m, h, mx, avg, ill, err = by[nm]
        p = w / m
        se = math.sqrt(max(p * (1 - p), 0.01) / m)
        print("%-12s win %5.1f%% +-%4.1f  (%d/%d)  hands/match %5.1f  avg %.0fms max %.0fms  illegal %d err %d"
              % (nm, 100 * p, 196 * se, w, m, h / m, 1000 * avg / m, 1000 * mx, ill, err))


if __name__ == "__main__":
    main()
