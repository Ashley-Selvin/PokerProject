"""Edge-case tests: every returned action must be legal. Run: python dev/test_bot.py"""
import os, sys
os.environ.setdefault("POKERPROJECT_LOG", "0")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from chipzen import GameState
from chipzen.models import Card
import bot as B

def C(*xs): return [Card.from_str(x) for x in xs]
def blinds(sb_seat, bb_seat, sb=50, bb=100):
    return [{"seat": sb_seat, "action": "post_small_blind", "amount": sb, "phase": "preflop", "is_timeout": False},
            {"seat": bb_seat, "action": "post_big_blind", "amount": bb, "phase": "preflop", "is_timeout": False}]

def check(name, st, bot=None, start=None):
    b = bot or B.MyBot()
    b.on_match_start({"your_seat": st.your_seat, "game_config": {"num_players": len(st.opponent_stacks) + 1, "big_blind": 100}})
    if start is not False:
        stacks = start or [st.your_stack + 100] + [s + 100 for s in st.opponent_stacks]
        b.on_round_start({"state": {"hand_number": 1, "dealer_seat": st.dealer_seat, "stacks": stacks,
                                    "your_hole_cards": [str(c) for c in st.hole_cards]}})
    a = b.decide(st)
    ok = a.action in st.valid_actions
    if a.action == "raise":
        lo = min(st.min_raise, st.max_raise)
        ok = ok and lo <= a.amount <= st.max_raise
    print("%-40s -> %-6s %-6s %s" % (name, a.action, a.amount if a.action == "raise" else "", "OK" if ok else "FAIL"))
    assert ok, name

hist = blinds(0, 1)
check("SB first action AA", GameState(phase="preflop", hole_cards=C("As","Ad"), pot=150, your_stack=9950, opponent_stacks=[9900], your_seat=0, dealer_seat=0, to_call=50, min_raise=200, max_raise=10000, valid_actions=["fold","call","raise"], action_history=hist))
check("SB first action 72o", GameState(phase="preflop", hole_cards=C("7s","2d"), pot=150, your_stack=9950, opponent_stacks=[9900], your_seat=0, dealer_seat=0, to_call=50, min_raise=200, max_raise=10000, valid_actions=["fold","call","raise"], action_history=hist))
check("BB free check (no raise offered)", GameState(phase="preflop", hole_cards=C("9s","8d"), pot=200, your_stack=9900, opponent_stacks=[9900], your_seat=1, dealer_seat=0, to_call=0, min_raise=200, max_raise=10000, valid_actions=["check"], action_history=hist+[{"seat":0,"action":"call","amount":50,"phase":"preflop","is_timeout":False}]))
h2 = hist + [{"seat":0,"action":"raise","amount":10000,"phase":"preflop","is_timeout":False}]
check("BB facing all-in (fold/call only) KK", GameState(phase="preflop", hole_cards=C("Ks","Kd"), pot=10100, your_stack=9900, opponent_stacks=[0], your_seat=1, dealer_seat=0, to_call=9900, min_raise=19900, max_raise=10000, valid_actions=["fold","call"], action_history=h2))
check("BB facing all-in 72o", GameState(phase="preflop", hole_cards=C("7s","2d"), pot=10100, your_stack=9900, opponent_stacks=[0], your_seat=1, dealer_seat=0, to_call=9900, min_raise=19900, max_raise=10000, valid_actions=["fold","call"], action_history=h2))
h3 = blinds(0,1,500,1000)
check("short stack: all-in-only raise", GameState(phase="preflop", hole_cards=C("Ah","Qh"), pot=1500, your_stack=700, opponent_stacks=[20000], your_seat=0, dealer_seat=0, to_call=500, min_raise=2000, max_raise=1200, valid_actions=["fold","call","raise"], action_history=h3), start=[1200, 21000])
hf = hist + [{"seat":0,"action":"call","amount":50,"phase":"preflop","is_timeout":False},{"seat":1,"action":"check","amount":0,"phase":"preflop","is_timeout":False}]
check("flop, BB first, check offered", GameState(phase="flop", hole_cards=C("Ah","Kd"), board=C("As","7c","2d"), pot=200, your_stack=9900, opponent_stacks=[9900], your_seat=1, dealer_seat=0, to_call=0, min_raise=100, max_raise=9900, valid_actions=["check","raise"], action_history=hf))
hb = hf + [{"seat":1,"action":"check","amount":0,"phase":"flop","is_timeout":False},{"seat":0,"action":"raise","amount":150,"phase":"flop","is_timeout":False}]
check("flop facing bet, weak hand", GameState(phase="flop", hole_cards=C("4h","3d"), board=C("As","Kc","Qd"), pot=350, your_stack=9900, opponent_stacks=[9750], your_seat=1, dealer_seat=0, to_call=150, min_raise=300, max_raise=9900, valid_actions=["fold","call","raise"], action_history=hb))
check("river nuts facing bet", GameState(phase="river", hole_cards=C("Ah","Kh"), board=C("Qh","Jh","Th","2c","3d"), pot=1000, your_stack=9000, opponent_stacks=[8500], your_seat=1, dealer_seat=0, to_call=500, min_raise=1000, max_raise=9000, valid_actions=["fold","call","raise"], action_history=hf+[{"seat":0,"action":"raise","amount":500,"phase":"river","is_timeout":False}]))
check("only fold offered", GameState(phase="preflop", hole_cards=C("Ah","Kh"), pot=150, your_stack=9950, opponent_stacks=[9900], your_seat=0, dealer_seat=0, to_call=50, min_raise=200, max_raise=10000, valid_actions=["fold"], action_history=hist))
check("no round_start seen (reconnect)", GameState(phase="turn", hole_cards=C("9h","9d"), board=C("2s","5c","Jd","Qh"), pot=600, your_stack=9700, opponent_stacks=[9700], your_seat=1, dealer_seat=0, to_call=0, min_raise=100, max_raise=9700, valid_actions=["check","raise"], action_history=hist+[{"seat":0,"action":"raise","amount":300,"phase":"preflop","is_timeout":False},{"seat":1,"action":"call","amount":200,"phase":"preflop","is_timeout":False}]), start=False)
h6 = [{"seat":1,"action":"post_small_blind","amount":50,"phase":"preflop","is_timeout":False},{"seat":2,"action":"post_big_blind","amount":100,"phase":"preflop","is_timeout":False},{"seat":3,"action":"call","amount":100,"phase":"preflop","is_timeout":False},{"seat":4,"action":"call","amount":100,"phase":"preflop","is_timeout":False}]
check("6-max multiway preflop", GameState(phase="preflop", hole_cards=C("Ah","Ad"), pot=350, your_stack=10000, opponent_stacks=[10000,9950,9900,9900,9900], your_seat=0, dealer_seat=0, to_call=100, min_raise=200, max_raise=10000, valid_actions=["fold","call","raise"], action_history=h6))
check("6-max multiway flop weak", GameState(phase="flop", hole_cards=C("7h","2d"), board=C("As","Kc","Qd"), pot=500, your_stack=9900, opponent_stacks=[9900,9900,9900,9900,9900], your_seat=0, dealer_seat=0, to_call=0, min_raise=100, max_raise=9900, valid_actions=["check","raise"], action_history=h6+[{"seat":0,"action":"call","amount":100,"phase":"preflop","is_timeout":False}]))
check("6-max down to heads-up", GameState(phase="preflop", hole_cards=C("Qh","Jh"), pot=150, your_stack=29950, opponent_stacks=[0,0,29900,0,0], your_seat=0, dealer_seat=0, to_call=50, min_raise=200, max_raise=30000, valid_actions=["fold","call","raise"], action_history=[{"seat":0,"action":"post_small_blind","amount":50,"phase":"preflop","is_timeout":False},{"seat":3,"action":"post_big_blind","amount":100,"phase":"preflop","is_timeout":False}]), start=[30000,0,0,30000,0,0])
print("all edge cases OK")
