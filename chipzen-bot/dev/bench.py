"""Latency + sanity benchmark, meant to run INSIDE the built image with the
platform's CPU limit, e.g.

    docker run --rm --cpus=0.25 --memory=512m -v "$PWD/chipzen-bot/dev:/tmp/dev:ro" \
        --entrypoint python pokerproject-bot /tmp/dev/bench.py 6

It plays a few local matches against sparring bots using the compiled bot
module from the image and reports decide() latency percentiles. Fails (exit 1)
if any decision gets near the 5 s clock, or if the bot errors / acts illegally.
"""

from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("POKERPROJECT_LOG", "0")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.append(os.getcwd())  # /bot inside the image (compiled module)
sys.path.append("/bot")

import bot  # noqa: E402  (compiled .so inside the image)
import opponents as O  # noqa: E402
import sim  # noqa: E402


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 6
    names = ["tag", "lag", "station", "random", "maniac", "nit"]
    lat = []
    wins = 0
    bad = 0
    t0 = time.time()
    for i in range(n):
        opp = O.roster()[names[i % len(names)]]()
        me = bot.MyBot()
        w, hands, st = sim.play_match(me, opp, 10000, sim.default_schedule(50, 100, 20, 1.5), 20, seed=1000 + i)
        wins += w == 0
        lat.extend(st.timings[0])
        bad += st.errors[0] + st.illegal[0]
        print("match %d vs %-8s won=%s hands=%d" % (i, names[i % len(names)], w == 0, hands), flush=True)
    lat.sort()
    if not lat:
        print("no decisions recorded")
        sys.exit(1)

    def pct(p):
        return lat[min(len(lat) - 1, int(p * len(lat)))] * 1000

    print("bot module: %s" % bot.__file__)
    print("decisions=%d  p50=%.0fms  p90=%.0fms  p99=%.0fms  max=%.0fms  wins=%d/%d  errors+illegal=%d  (%.0fs)"
          % (len(lat), pct(0.5), pct(0.9), pct(0.99), lat[-1] * 1000, wins, n, bad, time.time() - t0))
    if lat[-1] > 3.5 or bad:
        print("FAIL: too slow or errors")
        sys.exit(1)


if __name__ == "__main__":
    main()
