"""Local heads-up elimination simulator that speaks the Chipzen bot interface.

Feeds bots real chipzen.GameState objects and the same hook messages the SDK
delivers (match_start, round_start, turn_result, phase_change, round_result,
match_end), with escalating blinds and play-until-bust, like a season fixture.

Not part of the upload image (the Dockerfile copies bot.py only).
"""

from __future__ import annotations

import random
import time

from chipzen import Action, GameState
from chipzen.models import Card

RANKS = "23456789TJQKA"
SUITS = "cdhs"


def cstr(c):
    return RANKS[c >> 2] + SUITS[c & 3]


def default_schedule(sb0=50, bb0=100, levels=12, mult=1.5):
    out = []
    sb, bb = sb0, bb0
    for _ in range(levels):
        out.append((int(sb), int(bb)))
        sb *= mult
        bb *= mult
    return out


class Stats:
    def __init__(self):
        self.timings = {0: [], 1: []}
        self.illegal = {0: 0, 1: 0}
        self.errors = {0: 0, 1: 0}


def _call_hook(bot, name, msg, stats, seat):
    fn = getattr(bot, name, None)
    if fn is None:
        return
    try:
        fn(msg)
    except Exception as exc:  # pragma: no cover
        stats.errors[seat] += 1
        print("hook %s error seat %d: %r" % (name, seat, exc))


def play_match(bot0, bot1, start_stack=10000, schedule=None, hands_per_level=20,
               seed=None, max_hands=1000, verbose=False):
    rng = random.Random(seed)
    schedule = schedule or default_schedule()
    bots = [bot0, bot1]
    stats = Stats()
    stacks = [start_stack, start_stack]
    cfg = {"variant": "nlhe", "starting_stack": start_stack, "small_blind": schedule[0][0],
           "big_blind": schedule[0][1], "ante": 0, "num_players": 2}
    for s in (0, 1):
        _call_hook(bots[s], "on_match_start", {
            "type": "match_start", "seats": [
                {"seat": 0, "display_name": "A", "is_self": s == 0},
                {"seat": 1, "display_name": "B", "is_self": s == 1}],
            "game_config": cfg, "turn_timeout_ms": 5000, "your_seat": s}, stats, s)
    dealer = rng.randrange(2)
    hand = 0
    while stacks[0] > 0 and stacks[1] > 0 and hand < max_hands:
        hand += 1
        dealer = 1 - dealer
        lvl = min((hand - 1) // hands_per_level, len(schedule) - 1)
        sb_amt, bb_amt = schedule[lvl]
        play_hand(bots, stacks, dealer, sb_amt, bb_amt, hand, rng, stats, verbose)
    winner = 0 if stacks[0] > 0 and stacks[1] <= 0 else (1 if stacks[1] > 0 and stacks[0] <= 0 else
                                                         (0 if stacks[0] > stacks[1] else 1))
    for s in (0, 1):
        _call_hook(bots[s], "on_match_end", {"type": "match_end", "results": []}, stats, s)
    return winner, hand, stats


def play_hand(bots, stacks, dealer, sb_amt, bb_amt, hand_no, rng, stats, verbose=False):
    deck = list(range(52))
    rng.shuffle(deck)
    holes = [[deck[0], deck[2]], [deck[1], deck[3]]]
    board_all = deck[4:9]
    start = list(stacks)
    other = 1 - dealer
    contrib = [0, 0]   # this street
    total = [0, 0]
    history = []
    sbp = min(sb_amt, stacks[dealer])
    bbp = min(bb_amt, stacks[other])
    stacks[dealer] -= sbp
    stacks[other] -= bbp
    contrib[dealer] = sbp
    contrib[other] = bbp
    total[dealer] = sbp
    total[other] = bbp
    history.append({"seat": dealer, "action": "post_small_blind", "amount": sbp, "phase": "preflop", "is_timeout": False})
    history.append({"seat": other, "action": "post_big_blind", "amount": bbp, "phase": "preflop", "is_timeout": False})
    for s in (0, 1):
        _call_hook(bots[s], "on_round_start", {"type": "round_start", "round_id": "r%d" % hand_no, "state": {
            "hand_number": hand_no, "dealer_seat": dealer, "your_hole_cards": [cstr(c) for c in holes[s]],
            "pot": sbp + bbp, "post_blind_stacks": list(stacks), "stacks": start}}, stats, s)
    folded = None
    board = []
    phases = ["preflop", "flop", "turn", "river"]
    for pi, phase in enumerate(phases):
        if pi > 0:
            board = board_all[: 2 + pi]
            contrib = [0, 0]
            for s in (0, 1):
                _call_hook(bots[s], "on_phase_change", {"type": "phase_change", "state": {
                    "phase": phase, "board": [cstr(c) for c in board]}}, stats, s)
        if pi > 0 and (stacks[0] == 0 or stacks[1] == 0):
            continue  # someone is all-in: just run the board out
        cur_bet = max(contrib)
        last_inc = bb_amt
        actor = dealer if pi == 0 else other
        acted = [False, False]
        no_reraise = [False, False]
        while True:
            o = 1 - actor
            to_call = max(0, cur_bet - contrib[actor])
            need = stacks[actor] > 0 and (to_call > 0 or (not acted[actor] and stacks[o] > 0))
            if not need:
                o_call = max(0, cur_bet - contrib[o])
                if stacks[o] > 0 and (o_call > 0 or (not acted[o] and stacks[actor] > 0)):
                    actor = o
                    continue
                break
            opp = 1 - actor
            valid = []
            if to_call > 0:
                valid += ["fold", "call"]
            else:
                valid += ["check"]
            can_raise = stacks[actor] > to_call and stacks[opp] > 0 and not no_reraise[actor]
            if can_raise:
                valid.append("raise")
            min_raise = cur_bet + last_inc
            max_raise = contrib[actor] + stacks[actor]
            st = GameState(
                hand_number=hand_no, phase=phase,
                hole_cards=[Card.from_str(cstr(c)) for c in holes[actor]],
                board=[Card.from_str(cstr(c)) for c in board],
                pot=total[0] + total[1], your_stack=stacks[actor], opponent_stacks=[stacks[opp]],
                your_seat=actor, dealer_seat=dealer, to_call=to_call, min_raise=min_raise,
                max_raise=max_raise, valid_actions=valid, action_history=[dict(h) for h in history])
            t0 = time.perf_counter()
            try:
                a = bots[actor].decide(st)
            except Exception as exc:
                stats.errors[actor] += 1
                print("decide error seat %d: %r" % (actor, exc))
                a = Action.check() if "check" in valid else Action.fold()
            stats.timings[actor].append(time.perf_counter() - t0)
            act = a.action
            if act not in valid:
                stats.illegal[actor] += 1
                act = "check" if "check" in valid else "fold"
            amount = 0
            if act == "fold":
                folded = actor
                history.append({"seat": actor, "action": "fold", "amount": 0, "phase": phase, "is_timeout": False})
            elif act == "check":
                history.append({"seat": actor, "action": "check", "amount": 0, "phase": phase, "is_timeout": False})
            elif act == "call":
                amount = min(to_call, stacks[actor])
                stacks[actor] -= amount
                contrib[actor] += amount
                total[actor] += amount
                history.append({"seat": actor, "action": "call", "amount": amount, "phase": phase, "is_timeout": False})
            else:
                amt = int(a.amount)
                lo = min(min_raise, max_raise)
                if amt < lo or amt > max_raise:
                    stats.illegal[actor] += 1
                    amt = max(lo, min(amt, max_raise))
                add = amt - contrib[actor]
                stacks[actor] -= add
                contrib[actor] = amt
                total[actor] += add
                inc = amt - cur_bet
                if inc >= last_inc:
                    last_inc = inc
                    acted = [False, False]
                    no_reraise = [False, False]
                else:
                    no_reraise[opp] = acted[opp]  # short all-in does not reopen
                cur_bet = max(cur_bet, amt)
                amount = amt
                history.append({"seat": actor, "action": "raise", "amount": amt, "phase": phase, "is_timeout": False})
            acted[actor] = True
            for s in (0, 1):
                _call_hook(bots[s], "on_turn_result", {"type": "turn_result", "seat": actor, "details": {
                    "action": act, "amount": amount, "pot": total[0] + total[1], "stacks": list(stacks),
                    "is_timeout": False}}, stats, s)
            if folded is not None:
                break
            actor = opp
        if folded is not None:
            break
    # settle
    pot = total[0] + total[1]
    showdown = []
    if folded is not None:
        winner = [1 - folded]
        matched = min(total)
        # uncalled excess back to the bigger contributor
        big = 0 if total[0] > total[1] else 1
        refund = total[big] - matched
        stacks[big] += refund
        stacks[1 - folded] += pot - refund
        payouts = [{"seat": 1 - folded, "amount": pot - refund}]
    else:
        if len(board) < 5:
            board = board_all
        matched = min(total)
        big = 0 if total[0] > total[1] else 1
        refund = total[big] - matched
        stacks[big] += refund
        main = 2 * matched
        from bot import evaluate  # the bot's own evaluator (verified vs phevaluator)
        e0 = evaluate(holes[0] + board)
        e1 = evaluate(holes[1] + board)
        if e0 > e1:
            winner = [0]
            stacks[0] += main
            payouts = [{"seat": 0, "amount": main}]
        elif e1 > e0:
            winner = [1]
            stacks[1] += main
            payouts = [{"seat": 1, "amount": main}]
        else:
            winner = [0, 1]
            half = main // 2
            stacks[0] += half
            stacks[1] += main - half
            payouts = [{"seat": 0, "amount": half}, {"seat": 1, "amount": main - half}]
        showdown = [{"seat": s, "hole_cards": [cstr(c) for c in holes[s]], "hand_rank": "", "best_hand": []}
                    for s in (0, 1)]
    for s in (0, 1):
        _call_hook(bots[s], "on_round_result", {"type": "round_result", "result": {
            "hand_number": hand_no, "winner_seats": winner, "pot": pot, "payouts": payouts,
            "showdown": showdown, "action_history": [dict(h) for h in history], "stacks": list(stacks)}}, stats, s)
    if verbose:
        print("hand", hand_no, "stacks", stacks, "board", [cstr(c) for c in board])
