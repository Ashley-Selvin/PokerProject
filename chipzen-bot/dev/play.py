"""Play heads-up against the bot in your terminal.

    cd chipzen-bot
    pip install "chipzen-bot~=0.8.0"
    python dev/play.py                # 100bb deep, blinds x1.5 every 20 hands
    python dev/play.py --stack 1500 --sb 25 --every 10 --mult 2   # turbo

Commands at your turn: f (fold), c (check/call), r <amount> (raise TO amount),
a (all-in). The bot's hole cards are shown at showdown only.
"""

from __future__ import annotations

import argparse
import os
import sys

os.environ.setdefault("POKERPROJECT_LOG", "0")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from chipzen import Action, Bot  # noqa: E402

import bot as B  # noqa: E402
import sim  # noqa: E402


class Human(Bot):
    def __init__(self):
        self.seat = None

    def on_match_start(self, info):
        self.seat = info.get("your_seat")

    def on_round_start(self, msg):
        st = msg["state"]
        role = "button/SB" if st["dealer_seat"] == self.seat else "big blind"
        print("\n=== Hand %d — you are %s — stacks %s" % (st["hand_number"], role, st["stacks"]))
        print("Your cards: %s" % " ".join(st["your_hole_cards"]))

    def on_phase_change(self, msg):
        st = msg["state"]
        print("--- %s: %s" % (st["phase"], " ".join(st["board"])))

    def on_turn_result(self, msg):
        if msg["seat"] != self.seat:
            d = msg["details"]
            amt = (" to %d" % d["amount"]) if d["action"] == "raise" else (" %d" % d["amount"] if d["amount"] else "")
            print("Bot: %s%s   (pot %d)" % (d["action"], amt, d["pot"]))

    def on_round_result(self, msg):
        r = msg["result"]
        for s in r.get("showdown", []):
            who = "You" if s["seat"] == self.seat else "Bot"
            print("%s show %s" % (who, " ".join(s["hole_cards"])))
        win = r["winner_seats"]
        print("Result: %s win(s) %d. Stacks now %s" % (
            "/".join("You" if w == self.seat else "Bot" for w in win), r["pot"], r["stacks"]))

    def decide(self, state):
        va = state.valid_actions
        print("Pot %d | to call %d | your stack %d | bot stack %d | options: %s%s" % (
            state.pot, state.to_call, state.your_stack, state.opponent_stacks[0], "/".join(va),
            (" (raise to %d..%d)" % (min(state.min_raise, state.max_raise), state.max_raise)) if "raise" in va else ""))
        while True:
            try:
                s = input("> ").strip().lower().split()
            except EOFError:
                sys.exit(0)
            if not s:
                continue
            c = s[0]
            if c == "f" and "fold" in va:
                return Action.fold()
            if c == "c":
                return Action.check() if "check" in va else Action.call()
            if c == "a" and "raise" in va:
                return Action.raise_to(state.max_raise)
            if c == "r" and "raise" in va and len(s) > 1 and s[1].isdigit():
                return Action.raise_to(int(s[1]))
            print("?  f | c | r <total> | a")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stack", type=int, default=10000)
    ap.add_argument("--sb", type=int, default=50)
    ap.add_argument("--every", type=int, default=20, help="hands per blind level")
    ap.add_argument("--mult", type=float, default=1.5)
    a = ap.parse_args()
    w, hands, _ = sim.play_match(Human(), B.MyBot(), a.stack, sim.default_schedule(a.sb, 2 * a.sb, 20, a.mult),
                                 a.every)
    print("\n%s after %d hands." % ("YOU WIN" if w == 0 else "The bot wins", hands))


if __name__ == "__main__":
    main()
