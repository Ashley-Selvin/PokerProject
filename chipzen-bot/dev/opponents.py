"""Sparring bots covering the archetypes a hobby arena field tends to contain."""

from __future__ import annotations

import importlib.util
import os
import random
import sys

from chipzen import Action, Bot

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bot as B  # noqa: E402

B._load_tables()


def _ints(cards):
    return [B.to_int(c) for c in cards]


def _raise(state, amt):
    if "raise" not in state.valid_actions:
        return Action.call() if "call" in state.valid_actions else Action.check()
    lo = min(state.min_raise, state.max_raise)
    return Action.raise_to(int(max(lo, min(int(amt), state.max_raise))))


def _check_or(state, act):
    if "check" in state.valid_actions:
        return Action.check()
    return act


def eq_vs_random(hole, board, n, rng):
    dead = set(hole) | set(board)
    deck = [c for c in range(52) if c not in dead]
    w = 0.0
    for _ in range(n):
        d = rng.sample(deck, 2 + 5 - len(board))
        full = board + d[2:]
        a = B.evaluate(hole + full)
        b = B.evaluate(d[:2] + full)
        w += 1.0 if a > b else (0.5 if a == b else 0.0)
    return w / n


def pf_pct_top(hole):
    """Fraction of hands at least as strong (0 = best)."""
    c = B.class_of(hole[0], hole[1])
    return 1.0 - B.PF_PCT[c]


class CallStation(Bot):
    name = "station"

    def decide(self, state):
        return _check_or(state, Action.call())


class CheckFold(Bot):
    name = "checkfold"

    def decide(self, state):
        return _check_or(state, Action.fold())


class Shover(Bot):
    name = "shover"

    def decide(self, state):
        if "raise" in state.valid_actions:
            return Action.raise_to(state.max_raise)
        return _check_or(state, Action.call())


class Maniac(Bot):
    """Raises pot most of the time, never folds."""
    name = "maniac"

    def __init__(self):
        self.rng = random.Random()

    def decide(self, state):
        if "raise" in state.valid_actions and self.rng.random() < 0.7:
            return _raise(state, state.pot + 2 * state.to_call + state.min_raise // 2)
        return _check_or(state, Action.call())


class RandomBot(Bot):
    name = "random"

    def __init__(self):
        self.rng = random.Random()

    def decide(self, state):
        a = self.rng.choice(state.valid_actions)
        if a == "raise":
            lo = min(state.min_raise, state.max_raise)
            return Action.raise_to(self.rng.randint(lo, state.max_raise))
        return Action(action=a)


class Nit(Bot):
    """Only plays the top 12%; bets made hands, folds to aggression otherwise."""
    name = "nit"

    def __init__(self):
        self.rng = random.Random()

    def decide(self, state):
        hole = _ints(state.hole_cards)
        board = _ints(state.board)
        if not board:
            top = pf_pct_top(hole)
            if top < 0.05:
                return _raise(state, max(state.min_raise, 3 * state.to_call + state.pot))
            if top < 0.12:
                return Action.call() if state.to_call > 0 else _raise(state, state.min_raise)
            return _check_or(state, Action.fold())
        eq = eq_vs_random(hole, board, 150, self.rng)
        if eq > 0.8:
            return _raise(state, state.min_raise + state.pot)
        if eq > 0.6:
            return _check_or(state, Action.call() if state.to_call < 0.5 * state.pot else Action.fold())
        return _check_or(state, Action.fold())


class TAG(Bot):
    """Solid-ish equity bot: ranges by hand strength, pot-odds calls, value bets, some bluffs."""
    name = "tag"

    def __init__(self, bluff=0.12, loose=0.0):
        self.rng = random.Random()
        self.bluff = bluff
        self.loose = loose

    def decide(self, state):
        hole = _ints(state.hole_cards)
        board = _ints(state.board)
        bb = 0
        for e in state.action_history:
            if e.get("action") == "post_big_blind":
                bb = e.get("amount", 0)
        bb = max(bb, 1)
        eff = min(state.your_stack, state.opponent_stacks[0]) / bb
        if not board:
            top = pf_pct_top(hole)
            if eff < 12:
                if state.to_call <= bb / 2 + 1 and top < 0.55 + self.loose:
                    return Action.raise_to(state.max_raise) if "raise" in state.valid_actions else Action.call()
                if top < 0.3 + self.loose:
                    return Action.call() if state.to_call else _raise(state, state.max_raise)
                return _check_or(state, Action.fold())
            facing = state.to_call / bb
            if facing <= 0.5:  # SB open
                if top < 0.6 + self.loose:
                    return _raise(state, 2.5 * bb)
                return Action.fold()
            if facing < 4:
                if top < 0.12:
                    return _raise(state, 3 * (state.to_call + bb))
                if top < 0.5 + self.loose:
                    return Action.call()
                return _check_or(state, Action.fold())
            if top < 0.06:
                return _raise(state, state.max_raise)
            if top < 0.2 + self.loose / 2:
                return Action.call()
            return _check_or(state, Action.fold())
        eq = eq_vs_random(hole, board, 200, self.rng)
        pot = state.pot
        if state.to_call == 0:
            if eq > 0.72 or self.rng.random() < self.bluff:
                return _raise(state, max(state.min_raise, int(0.66 * pot)))
            return Action.check()
        odds = state.to_call / float(pot + state.to_call)
        if eq > 0.85:
            return _raise(state, state.min_raise + pot)
        if eq > odds + 0.08:
            return Action.call()
        return Action.fold()


class LAG(TAG):
    name = "lag"

    def __init__(self):
        super().__init__(bluff=0.35, loose=0.25)


class PushFold(Bot):
    """Shove-or-fold at every depth with a fixed top-40% range, call shoves with top 25%."""
    name = "pushfold"

    def decide(self, state):
        hole = _ints(state.hole_cards)
        top = pf_pct_top(hole)
        if not state.board:
            if state.to_call > 0 and "raise" not in state.valid_actions:
                return Action.call() if top < 0.25 else Action.fold()
            facing_shove = state.to_call >= state.your_stack * 0.5
            if facing_shove:
                return Action.call() if top < 0.25 else Action.fold()
            if top < 0.4:
                return _raise(state, state.max_raise)
            return _check_or(state, Action.fold())
        return _check_or(state, Action.call())


def load_reference():
    path = os.path.join(os.environ.get("CHIPZEN_SDK_DIR", "../chipzen-sdk"), "examples/reference-bot/bot.py")
    spec = importlib.util.spec_from_file_location("refbot", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.ReferenceBot


def load_sdk_examples():
    from chipzen.examples.call_bot import CallBot
    from chipzen.examples.random_bot import RandomBot as SdkRandom
    from chipzen.examples.tight_aggressive import TightAggressiveBot
    return {"sdk_call": CallBot, "sdk_random": SdkRandom, "sdk_tag": TightAggressiveBot}


class SelfPlay(B.MyBot):
    name = "self"


def roster():
    r = {
        "self": SelfPlay,
        "station": CallStation, "checkfold": CheckFold, "shover": Shover, "maniac": Maniac,
        "random": RandomBot, "nit": Nit, "tag": TAG, "lag": LAG, "pushfold": PushFold,
    }
    try:
        r["reference"] = load_reference()
    except Exception:
        pass  # set CHIPZEN_SDK_DIR to a clone of chipzen-sdk to include it
    try:
        r.update(load_sdk_examples())
    except Exception as exc:
        print("sdk examples unavailable:", exc)
    return r
