# cython: language_level=3str
"""PokerProject -- heads-up no-limit hold'em bot for the Chipzen arena.

Strategy in one paragraph: every decision is a risk-adjusted expected-value
comparison between the legal actions. Equity comes from a precomputed 169x169 preflop
all-in table and, after the flop, from a range-weighted Monte Carlo (exact
enumeration on the river). The opponent's range is narrowed after each of
their actions using an opponent model built during the match: how often they
fold / call / raise in each spot, how their fold rate changes with bet size,
and -- learned from showdowns -- how strongly their actions actually track
hand strength (a random bot gets a wide range, a disciplined bot a narrow
one). Unknown opponents start from sensible priors, so the bot plays a solid
default until the data says otherwise, then leans into whatever leak shows.

Everything lives in this single file because the starter Dockerfile compiles
only bot.py with Cython. Deliberately NO type annotations anywhere: under
Cython 3 an annotation is a type declaration, not a hint.
"""

from __future__ import annotations

import asyncio
import base64
import bisect
import math
import os
import random
import struct
import sys
import time

from chipzen import Action, Bot
from chipzen.client import run_bot

# ---------------------------------------------------------------------------
# Cards and hand evaluation
# ---------------------------------------------------------------------------

RANKS = "23456789TJQKA"
SUIT_IDX = {"c": 0, "d": 1, "h": 2, "s": 3}

POP = [bin(m).count("1") for m in range(8192)]
HIGHBIT = [m.bit_length() - 1 for m in range(8192)]


def _kick(m, k):
    v = 0
    for _ in range(k):
        if not m:
            v <<= 4
            continue
        h = m.bit_length() - 1
        v = (v << 4) | h
        m &= ~(1 << h)
    return v


def _straight(m):
    for top in range(12, 3, -1):
        need = 0b11111 << (top - 4)
        if m & need == need:
            return top
    if m & 0b1000000001111 == 0b1000000001111:
        return 3
    return -1


KICK1 = [_kick(m, 1) for m in range(8192)]
KICK2 = [_kick(m, 2) for m in range(8192)]
KICK3 = [_kick(m, 3) for m in range(8192)]
KICK5 = [_kick(m, 5) for m in range(8192)]
STRAIGHT = [_straight(m) for m in range(8192)]
RBIT = [1 << (c >> 2) for c in range(52)]


def evaluate(cards):
    """Score 5-7 cards (ints 0..51, rank*4+suit). Higher is better."""
    s1 = s2 = s3 = s4 = 0
    f0 = f1 = f2 = f3 = 0
    for c in cards:
        b = RBIT[c]
        if s1 & b:
            if s2 & b:
                if s3 & b:
                    s4 |= b
                else:
                    s3 |= b
            else:
                s2 |= b
        else:
            s1 |= b
        s = c & 3
        if s == 0:
            f0 |= b
        elif s == 1:
            f1 |= b
        elif s == 2:
            f2 |= b
        else:
            f3 |= b
    fm = 0
    if POP[f0] >= 5:
        fm = f0
    elif POP[f1] >= 5:
        fm = f1
    elif POP[f2] >= 5:
        fm = f2
    elif POP[f3] >= 5:
        fm = f3
    if fm:
        st = STRAIGHT[fm]
        if st >= 0:
            return (8 << 20) | st
    if s4:
        q = HIGHBIT[s4]
        return (7 << 20) | (q << 4) | HIGHBIT[s1 & ~(1 << q)]
    if s3:
        t = HIGHBIT[s3]
        rest = s2 & ~(1 << t)
        if rest:
            return (6 << 20) | (t << 4) | HIGHBIT[rest]
    if fm:
        return (5 << 20) | KICK5[fm]
    st = STRAIGHT[s1]
    if st >= 0:
        return (4 << 20) | st
    if s3:
        t = HIGHBIT[s3]
        return (3 << 20) | (t << 8) | KICK2[s1 & ~(1 << t)]
    if s2:
        p1 = HIGHBIT[s2]
        rest = s2 & ~(1 << p1)
        if rest:
            p2 = HIGHBIT[rest]
            return (2 << 20) | (p1 << 8) | (p2 << 4) | KICK1[s1 & ~((1 << p1) | (1 << p2))]
        return (1 << 20) | (p1 << 12) | KICK3[s1 & ~(1 << p1)]
    return KICK5[s1]


# Shift of the primary rank digit inside the score, by category.
_KEYSHIFT = (16, 12, 8, 8, 0, 16, 4, 4, 0)


def strength_key(score):
    """Map an evaluate() score to a float: category + rank within category."""
    cat = score >> 20
    sh = _KEYSHIFT[cat]
    d1 = (score >> sh) & 15
    d2 = (score >> (sh - 4)) & 15 if sh >= 4 else 0
    return cat + (d1 + d2 / 13.0) / 13.5


def to_int(card):
    """chipzen Card (or 'Ah' string) -> 0..51."""
    s = str(card)
    return RANKS.index(s[0].upper()) * 4 + SUIT_IDX[s[1].lower()]


def class_of(c1, c2):
    """169-class grid index: pairs on the diagonal, suited hi*13+lo, offsuit lo*13+hi."""
    r1 = c1 >> 2
    r2 = c2 >> 2
    hi = r1 if r1 > r2 else r2
    lo = r2 if r1 > r2 else r1
    if hi == lo:
        return hi * 13 + hi
    if (c1 & 3) == (c2 & 3):
        return hi * 13 + lo
    return lo * 13 + hi


COMBOS = []
COMBO_CLASS = []
COMBO_INDEX = {}
for _a in range(52):
    for _b in range(_a + 1, 52):
        COMBO_INDEX[(_a, _b)] = len(COMBOS)
        COMBOS.append((_a, _b))
        COMBO_CLASS.append(class_of(_a, _b))
CLASS_COMBOS = [[] for _ in range(169)]
for _i in range(len(COMBOS)):
    CLASS_COMBOS[COMBO_CLASS[_i]].append(_i)
CLASS_N = [len(x) for x in CLASS_COMBOS]


def combo_index(c1, c2):
    if c1 > c2:
        c1, c2 = c2, c1
    return COMBO_INDEX[(c1, c2)]


# ---------------------------------------------------------------------------
# Preflop all-in equity table (169 x 169), precomputed offline by Monte Carlo
# (4000 runouts per class pair). Stored as the upper triangle, uint16 / 65535.
# ---------------------------------------------------------------------------

_EQ_B64 = (
    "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"
    "xFgGOZVLKVBUS0ogQ1ObPNlWclQpVNFWTlIzUyM3yEpwTaZPg1ArH4lBAEAQQNc/YqhDU8CO3ZBLk5eSM5u6mWh5gV2LXNdb"
    "LV43rb6HKVC6jXSPk5CAlUWa6XZWXgRayl3zVU+p7YTngxZRFo0vjeWQQ5c5cKxYgV31XNNdeqwgjN+HDIZeTjGMYI3Wj75j"
    "Ylw9XghcHmGTsGaKqYmDhIuANUpuhgSOl1ogWJNcR1mqXUWuto/MjHSL84VugsBGU4uVU8BW7VgvXTtbwrGVjwyOBI7MiKeC"
    "BIYCR+FKL1UgWNFaJ11eenhx0HJ6bHtghVO2S2ZGxRDXOzU6VDt3Oq4/VlaTWFpU2VakVGJQl05sOx0e40nKTRJP2z09WuNV"
    "vFRUU5NYKVSfUuk6L0njHUNP9VAtPpVXvldWVhRa91cGWZdW0TqoSuVIeR1QUcY7LVbMWElUn1L3VxpXaFUEOqZPYkz1TLId"
    "tER5QWI8zqufTriSNZafkleVGJgvmdKViXXvWyJb9VgkrraHL01JjN2UTZKNl4mZ85kMdkNbo1wUXnaqS4ehhTdRM4+wiraP"
    "jZPSmRJvvFxcX4FZyK4/jd+HnYfjSWaKxIhakP2QHGZgWXRbPV60sAqPT4Wpgd2EVEc9iomNNZJiXBxag1yLXOu1TZIQjIWH"
    "xIiBgfxFBIqrjL5TdFtBWDtb67F6kHiR+YqjjA6F0H7jReuNh0qZVYFZk1wMsmSPcpClj42Lq4h4hX6G80WyQUtTIldBWN14"
    "bnJebjdpSWAKV/VMM0ceQS0OkTk/PRg4WD2kVFpYsFJeVpVXl1bGU1BNjTdGHulOZE9SPLpVMVTIVidZuFY/WQZR/lDxNpVH"
    "QRyLUEw7FlVOUsxUCluHVttV/FWVU40330tkS/Yc7z9HQe2sqFJJkO2QkZEgmHKYgJkImCaZ9XhiXJ9a3awqi8xMPY7Wj4+S"
    "YpTjmd2UUZSseENfYlh2ruWIOYTpSkGMi4wekZGVyJY3laNwFl2wVtqxO4u2h1GAyknQirKNTZJPlfeXo2R4XS1e/bDzjcSI"
    "XoYvgelGtoudjy+R55PpWtVc3WDrsXyPVYqphe+DCITjSe2IdIvzjVpYzlvEXBKv+5FijAqPHIrAhhyCPUq0jD2OtktSWCdZ"
    "N7WAkWiNHJL1jIWHnYNmhp1DeozVRBhUN1X1tKeSfo6dj+eP+40Ch9+DP4E3RXlBk1gQWOt5vHCscMRoqmH8VbxMEEiuQ8Y/"
    "Fg03PWA55Tz+WBRWUlglWrRYTVoSUz1OjU/INnEde1BOOmBZ1VAtVlZWWFUSVxhUAlOTVNk2+EsGHek6qa31UCiQro+Vk4eW"
    "wpWlk8iWupl0l1F4f1ZLqwqHk0yFi/mSuI5JmO+XvpMDmg6ZlXflWBSuoYnIhqpJXorGj0eRQ5MElnCVCJhkbwBcyq0kiiqD"
    "zoMtSuuJ34/AjnyTIJgqlz1mtlvSsYeGm4g9hr6HP0kYjGaOWpDGj4CVLV5BXB61gI0kjgaJ44XAgitHaoidi9SQgpTlVItY"
    "VbJsj5WLbo5qhIeCn4I9RtmKZI9ykHJMrFylt5mN9YhXkduJ5YiPhgqD80Uah4eOakQeVSS2pY+rjDGMuI5DjwiM/4OLgGBF"
    "JJKLRIFVo7R0j9aTQZCLjP2Q24mRiV6GUYhUQ+c/51c9empw6XKPaudf2VoEUpVH5USuP1Y+Mw/tOIU7rlOXWp9SMVhJWBhY"
    "KVjEUA5Vm1R7OOsZVbJiUIuUyJaTlEmYLJpemh6ZkZl0m2CdLXp4sVOLsE5HkWCV2JbAmh6dtJQBnxqbgpz1dA61UYwgiMpN"
    "TY7KjSCUVZbrmR6Zi5hFmg5xurHEjDmI6Yb8SbKJV5HGjzOPdJfnl+WUf2p6tFyPo4yfhpWDqk0YjIuUU492khaZ+5XfXwO2"
    "DpGPjs6LGodihC9NBIrfj86PLJbfl59WdLcWjdmOlY/tiCiEoYXpSn6KbI+JkZeSBlGxtdKR4Y7ZksKJWIn3g9uB20kKi8qN"
    "2ZJ0S7q1fpLnj5uQDI7EjO2IZoZyhBRKgI1HlXtEuLYMkjeNUZC0jO2M441giVqIBonlSDWSHkFkt2iVTZbMkM6Pn4pmjt+L"
    "O4f9iKmNi0jtQCB46XIgcGZq1WTOW+1U0U6wRs9Dn0LLPSUSriesfPtt5WSmX4FZ11cWVbhOalAGUedHnXends0oZmrCabRk"
    "rmOPZhRiqmUWYfdjLV7VaJVnR2l1K/FmxGR4YQZlBGIrX31jSVyVW01i4WLtZC1iDi3vXwRetmM1YjFkgWHKYTtjUF2ZWRJf"
    "hVv6Wp4vdFsAZDFgpl8YYJ1fuGLIVhpXo1xuXpdaFFYaL5dexFzRXoFdymHMYB5V8VJ7XI1ffVtiWINYEDCwXlhduF4vYW5i"
    "e1SFT1pcCltLWzNbwllNWtkuCl9WXghgFmWTTFJQl1p/WudbO1vlWBJXo1gcLoNgj17OX8BOO0tSXH1bdlp2XqhWFFq0VLhW"
    "ui1kWyJfg1CXSmxb11d7XGRfjVsAXHhZulkaWwoztGDRStlGsFZBXN1cRVpYXe9bFlkIXOFapluqLVOnMaQDqlmstquvrgOu"
    "gqjErCisjasaq2qcXjJ6hJGFHIbbiWaOxoeRjYCJ/4svjcKtMaDdgDMvCITOg+WEBolPicKJuomXjhCIoal+nh6B24E5LDeB"
    "ZoLthBKDZIteilOLaojAqiigaoSwgo96Iy/bfVN/coTChc6HZorliJWngKWBgVN/Gn+TeEwvh3pggXyDiYU3heuJh6apocyE"
    "l4JBgEd9k3jZMl5+g4QCh++HBomhpduhJoFoged/9Xy+e+93mTGZfdd/doIviQ6lQaQghAqDEICBfVF853tgdXswIIBsgzWG"
    "Q6eJoSaF0oXxful+832+f7p5XnpcMx6FdobEpKGlIICNg36Cl4LEgIGBCHxRfFGAITCPiiCoR6HtgJ2DsIZqgAyCtn8Ofel+"
    "sn0OfTEsEmdSYJVbXlY5UFBRi0xOSghM0UbzgaF5QSDOY+VcAFhYUWpQtk+TTLhKwknTRel6m2Q5XFAhRWKuXytftlvfW0FY"
    "WFn8WZtYAndBXGZaM1s1Jr5bzltLWxZdWF3hXiVag1yRbZNUS1PbVZNYbCeqWS1aLV7IWkFcIlduWjFwoVEWUSlYtFhkU0wr"
    "f1adVwJblVvtXEddvGhgTW5O41UKV5VTCFSkKAZZl1Y1Wp1bClvCaaRM/kzVWPpWnVfxVvNViS0tWlRbK1sCW99nFEoaR5VX"
    "n1Y1VvpWclQOVQYp91uhWedbqGZqSG5GZFeTVCBYnVeZWbxUtFReKlpYqmE1an1HYkQcWklYLVpgVbRYCleqWQJXDCpcV7pl"
    "g0SoPnZSBFY9WvdXrlcGVXZWGlfjVRAocmDnWxRaalRLTyJTEEwlTrxEsok9kqhOM3cMZvdn/mQAaA5lEmeNY9djzmOnfut5"
    "621sH9FaRVayUS9N50seTQRKJUYSQwZ15VzOZxxWjyJsW9tZP10zW1pclVt/Wvpa43FqWARe4VKXVo0ndFfZWvVYFl3AXhpX"
    "yFoMbvpSSWAUTjtXUlTrLddb71sAWHZeh15aYBBoK08WZZNM3VS+V8JVXCsOWRJfg1yNW2JcEmtaTApfP0luVlhVNVK2UwAo"
    "YFnbWUFYOVwxaC1KNV6ySYNU0Va6VbJVmVFUK3BdiV0xXN9n00kWXetJ/liDWARWP1liVG5W9Cn8XVhZ1WhFSgZdxkf6VqNY"
    "2VpkV4dW21k5VBQqVlqDaKREZFsEQuFWR1nlWLxYXFNmVm5W2Vr6JmhV0VItTspJn0rdSJtInUeNj8yY7Uxkg/10nWNkZzFk"
    "rmO6YdthfV8aYzOLspmVe2hNemzZYgReCl9mYoFZ52OFX1BdIoP7eUNzJ2nCGcpRBk3hSu1ITkY1RmRHyEI3cfpSTV6dV2pM"
    "EiPEVABYPVYYWCdVYlQrVxRq800QYElcdEd9T7QkclSTWKxYOVi8XEtXWGW6ST9hj1rNSFhRWFG2JzFY5VRkV25a61VUZ3ZK"
    "9VxBXAJHDlGBUapNMSiVU/5U51e6VXZmnUdsXzNbzUQCT99P90/bUVIonVcxWOVYvmdgReFadl4eRRBUwFa8UO9T61HrJcxc"
    "vFhWZmhFul2ZWS1CP1UIWMhSplMSU2hV1ydYWSlkh0KjXJ1X1z/dVMhSuFbXU2xTk1RgVaAmoVG8TFBJKUiTRO1EAkPrjXyb"
    "k0x8iw6JJnXXX91gLV7CYaNc2WLnWyiQtp8/gaxMBoXlbPFaCl+6YcBeS1scXnBZL5XGnxKD+31kSy9lRVpLW+dbP109XkVe"
    "h179gMh6eHGhZU9hmhUeRSBIkUWbRMA+OUDGP8ZnkU1iYPFai1SwQvIiQ08WVQxSDFYlVtFSkWXARnJcRVY1VsBCwk19I5lN"
    "h1bIVkdZblYnZeNFl1qXWuVU00ESS/xNbCNyUDFQNVbXU4tod0btWINYoVnPP51Pn1IYTHklUlQvVVpUGGQjQylYj173V7o9"
    "f1LMVAxSdEtWIrZX6VYaY+1EWFlWWmhZEEBoUc9Prk8gVBBUvCT8WVpg8UK0WPNZNVoOPVhNBFKHUlZSfU8UUlwjtEgxSO9D"
    "AESkRMY/spGnnhpPU4tYjTWSM3e6XQxaL11sWydhh1rvj4mdgYWoRjOLi4y0bINYnVsAXN9bMVgQWJOUn6IIhOGCM0fQigRi"
    "J1lSWM5bVFsGWe1c95fEpLSE34PUhEFIaljZUnZaoV0WXeFaN1kQgCR6GHA/ZbJd7VT4D2BBQUBOPrg+gT0nPbZfIUTdWNtV"
    "KVAQUCM/4x3vS4FRz0/CUZlRDF5mQjFYYFVyVJ9S3UA3TWAhXk6LTGBNl1IGYaZDaFkcVt9X21WPPlZKukmDHHtQxFBqVLxk"
    "YEH1VDdZ11fTVc08K0sCS/FKzSDrUVJUJ2UnPfxVBFLVVDtTWjwaT8BO309mSh0e7VQxYAI/lVPKVVZaR1VmOqpRg0waT+FO"
    "Q0+VH9dDe0RORs8/wD7UlPGmJUqjkNSQfo4xlCh4MVwzXxhcJF5/WtCWm6A7h9FOEoubjJuQDG6qXYVb71uPXt1cZpYepX6G"
    "54PdTI2L242TZIlZsF6RXd9btFyZmRapeohghV6C70t6hJ1btleVW85beF2PWi6dO68miTuH0IKPglhF4VJ4VdFW01mjXCBc"
    "ZoItev5wtGjKXQBYHE66EQZBN0G2P98/eT28ZCdBf1q4WilUUFHKUUw7PR5/SsxQQVBSUKFhAkOhWSdZS1twVY1TtDzrSfgf"
    "61HnT3JQPWLlQEdVR1WBVS1WMVi4PudLbkr4H1BRxFDAYsQ8wlliXJ9WwFqwWpM8S0/1TCdNth9FUktfmT3tVDFUN1UnWXJY"
    "5TjlTBRODE62U+Ee1z8CP3BBfz66lSKnS08YkJmNwI7llDeZbHd4XaNgwF6TWNCSS6fGh3lNJI6XjhCQP5UIcKxcql1cX6xc"
    "rZe+p42HOYhmTlqM+YoSk+Fif15gXcZbyF75lmSr0Ip4iVODEks1htaPKVwtWsJZxFyyXX6WVa5PjTOLsIb7hR5JuIovUUdZ"
    "XFtWXhRawpnMrASS/4tiiJmFLYKNS2hNfVd9V59aHl26gdt5unH1aPletlPGTwZJzRDzPfY8ITy8PLZfQz+wVgZZOVjPVwZV"
    "iVGLPHcebkovTapRAmPLPXhZj1Z/WrJZWFVyVEM7DEYrH7BOwlWFY4tAAFyBXbhW/lRFVi1WQzuDTDFIHSL1VLBeFD4vWcJV"
    "hVeZWTlYL109On9OHk3+TEUiakBJRKRAzpcIqNdPxIx6lA6RlZMWnQOeUXhSWCtfsFZck/engYUMTqeOn46JkeeT/ZiTcIde"
    "yFonWa2b4apyiMSIKUynjniNnY9ck8Bml16fXmpcuJpVrqeK8YbCgYdKPYpujkWSEl8vXW5enVuhmZ2voY3EiAKH24XxRmCJ"
    "TY4AVGRbm1zTXb6bobE1kiSOzIgChxKDakzrkfNJVFdSWNtdxpt+sp+SSZDziQyKBIZcg0FIEkfdUGpY5VSpgTd5vnMIbMhi"
    "sFqqUd1IpkMAEAI7bj4pPH1fjTvGV8xYRVaXVlBV6Vb8URo7iyDvT8hSm2ACP5lVg1g5VENXj1Y1VqxQHDoSS3ce6VJHYWo8"
    "YlRuVvFWyFqDWEdZdFMONedP5UxcH9E+YD0ilzWqWlAgkPmOsJZalMKZcpytl513pluRWYmVU6sghHJMBI5akFeVwJJgmauY"
    "WnQ5XJVXwJZTq8KJsIZwTbCOAY9sjw6VUZhJaH9eBl3Ol7Ss74tRiOWEVE8EipmRvpPrlZNgh1rMXCKXYLH7jV6KwoUohNdH"
    "+Yq0kKeS/lAGYTNbjZuGsmyPfo4oiOmGroObSD+JZo7fS3BVWFkomBKzfo4okGCNkYnEhD+FSUi2i2pIXlYgWLaX/7N+khKP"
    "o5A5jImFT4k3ha5HyEJSWJ9WaoBmeiRuR2mNXxJbnU9YSfpC7UD4D5U7sj0YZCU+bFcEVl5amVmfWs9XRU5SVEw7gR0YVD9h"
    "7Tz+VJ9SwlknVZtUZlaRVZ9WDDYETo8eLz2rlNiquE5wkWKQfJNalF6Wm5idlxCY8XblWPuRravAhnRLlYt4jZeO+5Vkm6WX"
    "aJXnb1pYj5YorFiJvIQeTTOPNY5gkciSupnSmX9miV14mQGvAos9hrSEsEo3iUWODpEIlNaT91tJYAyW77M5jICJO4elg1pI"
    "54sYkKWTGpcQVJdaBJaPsl6OWojSicKF74NSSFiJ/4t8k2hJVl75lrSwxJAQkLqN1IjShY+CMUQqi8aPdkq2V1GYQ7Nsj3CN"
    "TZLAikWKUYR0f1xHl44nRVxXn5pFtr6Pp5YKj3iNgInhiuuFCIioRus911eufyZ5qnHnaz9hUFk9UulKg0Q9PuE++A+FO2Jc"
    "xDwgUBJTMVQ9VklYK1sOVbZT2VJ7OFQbQZhusn9KVY7zkZ2TrZdDm3Cdn5pRnBadunmnmrqxsIoeTZuQSZTZkqGZgpiynQqb"
    "k5zZcpmZT63/i8qF61HjkQ6N65FilP2YIpdanDNryJp4tR6NDomBhapRCIjnj/WQM5OHmpWbWmAxmLy00JIUiiaFIIQKTz+N"
    "xIxDk8iSO5f+WDWeW7NakPuRo4yVh9mChU+DjEeRP5UIlLxQ5Zg/tXCRvpN8i9CGJIo/hWZK54uXjhCUDkn1nK+yupVVkiSO"
    "Io8titmG7YD1SMCOapT4R5WbAbcUkp2PvIwqj+OR8Yrfh92IkUlakMJF35sWtXqY9ZRLj8yMCJDUjOGK34vtjElIYkT3f596"
    "KXQ5aKhmzFifUn1LZEftRDNDlUOgEqV30SY5bMxkLV7TWYtUZFP3U6RMyE4ITJVrEm+HZkgpImO0ZMJhS19YYfVgCGDbYfNd"
    "NWLlbFZiXF/tLARiBGK8YN1gg2QGYX1jl168XI1nJ1l9W1Rb7SxkX2hhsmF6ZL5famDxYiddS2fhVgBcgVkAWD8xHF62X+li"
    "Il9eYqNk+lJ/Yq5TiVlBXM9XVFcUMhxeVl7RYo1jm2SkVIllElMMXoFZSVwaW51XXC8gXB5dzlstYtNR9WQjTzlcMVhaXKxY"
    "gVnzVTkwQ1/1YGpk50/tZJdKvls5XFZaFln6WvxVo1iBMQpjS1/GS+1gdEvfVylcMVzCXVhdf1paXCJbfy4MZi1KoV0gSMha"
    "kV0IXOtdN1kgXHBduFqdW/YoQy8tbsJlAl+DWC9ZdFdWVnJUKVA1Tu9/YGkEZmosWGlHZfVk4WZYZUtnumXTZSlgIntiZINk"
    "AGQ/LahmImMzZ+djuGa6ZYtkBmVoeQJf9WBsY01esC7KYdNhSWgOZQBoYmQOZYNwhVuNV6phtl/fX+cz919cX/5gaGH3Z1Rj"
    "K2/+WOtZAl/IXjlgaFWPMoNguF4aY51jqGIvcUFYuFLGX+9f+V7AWnZeTjLAYgBkFGaBZd9vQ1NyVLZf91tkX39e71s9Xok1"
    "/mC6Zcxo+22+T9dP31/5XtFe8VqoWspduFr+NB5haGWZbbRQO08iX/dfn16PXhJbk2DMXD9dzzcWZf5s9UzjSZtY3WB7YFRb"
    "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"
    "T4kChyBMJI5+jrJZLVpHXdlenVvnlxiYXqoIjJGJoYUWSbCKh1IcVidd7WAcYkWWapjOr8aP1IjdhMaDNULtTNVU91doWWJg"
    "44Hjgap5R235XhhY6VKkSEYSOz8/PXI8nTv1ZPVg4z2hWUNXN1nAVnJQZj4AIO9PrFBuUlxjmWH2QO1Yrls7Wz9ZvFSFP7ZL"
    "LyG6UUNX32OlY4FB0VasVJlV1VyFV+M5Fk2XTpkhalQSY9NhAj+FV9tZUFVoXbRYOTwnTZ9OMVCDIIU/vECuP5+WTZLCpchO"
    "QYyFj4uUS5P5lsByvlu0XFpcMZjfk2Snj4o7SxyOGo+hkf+XO2fCXd9bo1xinJ2XKq+hiaGJ30s/jaWLQ49wXRpbHl2VWzub"
    "tpd8r1GIj4aJhVhJh4pVinJUvFztXJFd4ZrxlnixRYotim6CPYJ9R3SHVk4AWBhccF3jmb6berTWj7yM3YhVhiCEnUdwRRxS"
    "9Vg7W92AT4E3eXRrGGTbVVJQrke4QqQQkT3IPo866WJ6ZGQ//lgYWH9abFdoVVhRXDt3HqhOLVISY9Vg2T5gWRhYdFefWitT"
    "dlIxPNtNVh5QVb5b5VyTPDNXQ1u0WA5VBFq6Vek6OUwETqYffz4/PT+VGo8sppdK1o/fk3STupX5mpuYEHC6XXBZlZerkEmo"
    "eIW2T3aSl47lkJeWn5YKZwhc5VwOnRiYXq7EjJOIzFCDjOePEJBkl1xfBFr8XQaZkZncsLiOp4p2isxM44m6jYmRz1dQXb5b"
    "vpflmCKzL41yiLSIFoVBSCCI+Y7ZTtVcMVylmxKbhK9LjxKL4Y5sh1ODqkUYjJdGNVrlWGidmZn7sZOQiZEKjxKLn4bEhPhH"
    "HkVqWPxV+4GRgf14LWozY6ZXfU9SSGxH/kBeEsg6EDxmYk9h3ztsV5VTO1cGWaFVk1QtVpk5rCCZUZldnV/dPFJUUlhaVFBZ"
    "OVhUV2ZSzTx7THsgiT2plWSTbqY5TCSOiZHCkS+VCJgUmg6ZEm/hWmCZUZRbq0+JZEtLiySSYpBold2cJpmHanJcCJyRlQyq"
    "wolPhYFJuI4cjl6SsJY7lyJbJ1m4mlOXgK3hivmKeoQMSnaKlY9mjkWWFlXnW/GWEpcutWSL+4l0h6WDCEi6jdmOGJQKS0Va"
    "NZq4lge0g5AGjduJ34Pvg9FGEo94jZVHXFsvmd2YAbOXjtuNHo0ii76HdIN9RxqT0UaqWWSbtpcFtRKTn5LSjbKNiYV2hp+K"
    "OUTdRHtcBIKdf8R4MWw3YdlW7VB0R1JEfUO4PggQRT73X0dhTjrCVfNZe1S8VH1XVFciU+9T5TxmHu+XEpfzraxQsI4/lWCZ"
    "/5f3m+OZBpnAngJvO5vYlqOogI3jTYCRXo5Tk/mS7ZiRmcCah2p8m/mW0K7UjHiJAFDjjcKNNZKAldia35eRYdiamZ3lsDOP"
    "ZoYSg5NMg4yHjsaTM5u0mEtbdpommTu3R5Glh92IWIW+Sy2KYJEqj7aTdlKJnbabQbSuk/+L7Yz7icSI2Uq8jG6O2ZKfSsSc"
    "m6Cds4KUro+AjT+JdIedg7RQcoy0kKRI75+NmyS2wpHdjMaPYowtipuEJIoITDmU3UQknume87UmlSSOIo/Oj1qMYI0QjEOL"
    "1Uw5RGSDT4EMevlqVmZQXfdTQ09/RntEO0OqQUoUsHYIdFIo/mCXWqFddlL1UGRTUFGmTzFI6WJUbwhs4V6wLjNjamSDXMhe"
    "f17ZXgpj8WIMYhRq/mRqWDVeDi01YlxfJ2GTZFxj6WI/YedX42mhZVJUfV+8WN0wiWHxYpNgVF9WZoVjvFjEZCJnSVArW8RY"
    "YFkQMONdO2O0ZPdfEmNLU8xkYGGbUHZe91c7W8xYFDIgYCJfyF6qYW5S4WIeZQBQ1VwpWJVbNVqLWM8vXF8rY09hj04QYOtl"
    "pEzpWiBcZFs/WfNZjVtkLytf/F0cTqhiN2UGURpfzGBYXU1esFqRWUddhzL5YvNJdmKNY2xHvFwMWjVadFvXW7pZvls5XJMs"
    "jXdMLwRmVmJcV+FaHlkiV3ZWAlNFTuF+xGAaa+Fi5yuHYn9i32e4ZidlvGjOZ75jn3brYSBo+V4/XT0yaGFaZKNk82WbZDVm"
    "uGLQcqZbcGkaV+NdblpkMz1iSWSlY+VkJGYEZi1uS1uhab5XbF9LX5NgNTb3X+dnrmOhZbBm32/EWDtn7VRDX3ZekV0tXjc1"
    "ql0EZpFluGbbcX1PQ2MUUmpg010tXsBavFw9MgBkKWQ5bINwylHrZd9PT2G8YGZi6VrrYfxdXjYSZxZpK28eVQhklU9WXu1g"
    "eGHGX5NcTV68XIc2rmelb1BNaGUITDFgDGIGYd1cN13jYXRful3XM+cv2WbZYlhhm1hSXKNcm1RoWaxU33vIegBk62HvL8xo"
    "K2eFZ/lqiW1FaqhqhWvCeap502EMXu1kbjJSZHBlM2d4adNpFGpka6N0N3UeXe9beGFyYP40MWQEZt1o52ebaHJoInMKcwZZ"
    "l1ZNXjddGFzvN85jVmbrZQhovGiHcm5yvFjxVo9iK2MWYUlcFDrjZdliK2flZItwIHTlWB5VBmWRXbhiqmG6Xbw4BGYaawpr"
    "XHNwdTtXL1WdY59iTWb+YAJb32OTOOFqLWoIcGRzkVWBURRiQ2ORYdliiWEMYs5f6Tb5ao9yvm+yUSVOl2L+YAhkiWEOYcRk"
    "eGFYZSk4i6QDps6r1Kytq52v/bCVr1WqGLC6rXKovpsCL+OJEIipiRiIgI2PktaPZo7nq7arHqlVmsKFFDLvhzOHm4g9ip2L"
    "74skjnKo+apTqyigxn94fYUzboI9hnqI0IrGh8SQ+6mCqGyrcKECgyKDKHwvMcKB44EvhRyKVYrnp4KocqR2orKFKIDlfF56"
    "9jBDfxyCnYckiouoKqccpkOj0Ir7gQSCJH7EeBozU4PQhrCKOagSq+OpMaTMiMqFL4Vcf757h34fMUWGJo3rqaus36scpgaJ"
    "n4KriJ2DuIIzf6OAZjI/iTOrtKgOqR6hVYoqgwqHN4X1hGqE4YKJheEyeFlDU9dT4VIQVG5SP00nTcKN44lFhnh5ySL1VNtR"
    "41HjTUFMwk0MSuNJbnJodTFsXFMxUJsoZlquV9VcSVzbXRJf02Eab7Rw928vUYVPwlV1J+VcWFkQYJdiOWAAYOVsbG/3a51P"
    "ZkqLWDtXiyx9V7pdalzCXeth9WyXan1nUlDtSGhZi1ihVekuUlQxXAxen2LpaghsQWj4S/hLxFgOXUdVqFYrL5FdPV7zYUtr"
    "cG1eajVOaE0CW4VbKVyTWONVYC3IYhZhEGyua+tpvksvSYNc6VoYXARaPVqwWqQwQWBPbWBpumkpTJtMulmhXdVcIFhmWpVb"
    "QVhBMNVQ3097UHlNbkrXS3JI3ZxFlsyQS5/RTqxki2CbZKNgqmmDZBhkh2Yzi0uLuokcerhi+h6oTqxMlUc7S2ZK2UZoSTVu"
    "i3C8bAROZFubTLYjvle8WLBaoV0iWy1ecnBmarZrQUwAXAZNIFSFJ/dXXFfCWXZe7Vx0bydpWmiRTX9epkdJVBpT7yuqVWBZ"
    "rFjtWLhqSWhkaxxKo2AGRS9ZFlUIVAgs6VrzXbRcamiua15myEaNX1xHuFZYVVZWcFUWKV5aGl8Ubulq6WqRSaZfpEj6WshW"
    "aFXTVX1b3SyfXmhpK2dsZ81EKWAvQUFYM1efVpVbn1bfWwAoAk+oTplJVEclRtVER5nzmZWTGqNaTNmS5WRcW41fPWJeYq5f"
    "NWLhmqGZ0JaPpqOEhUsiWzddkV0aX0tfHGLTZZOMtIi4ivN5lWPIVgYdRUrVRIFJvkd7SItApWfZai9pKUwvXapZg0jpIplR"
    "sFadV99bPVrXZ8JlBGrjReFatFgKQ7xQEid5URBY6VbxVgRmDGYMZmxHsl2uW/VE11PbUQ4lg1SdW75X+WqyaUFoUkRgXZtg"
    "UkT1VEVSwFIIKJVXVlqfZsRouGZLR7Berl81Rv5UFlESVzFU0SbEWElkl2bOY6REBmGDXBBACFQMUvVU31fxVgwmHEYCR/hH"
    "60UhRD+Zl5aClHqkHk1Dj+ORlWc/XdFeEl9sX+dfWpw7myaVQahoiVhNsI7vX0tbKWBWXutd8V4Kl6md9ZgUqpGJhYMtRu1Q"
    "f1onWUlc42FYXXiJN4mlhzd5xGCdV6hSvhffP5FFakQlQu1AHmkcZmxje0Q9VrxYYlSHPqYfDk09UolVHlWBZTlkSWTRQiVa"
    "FFo3VStD003lJHtUAlcCV6Nk5WClZwZFGFxQXd9b/EGPThxS9CUEVkdZtGQiY75jeUG0XDdZTVolQg5R4VL3T0wjCFgxYAJj"
    "GGQpQBhgYlhmWp8+yFJFUhpPFFauI15CSUC6QRhACJjSlc6PO6PXT2qUnZMikytncF3jXWxbcF3pmmqY25UmpaWHFkkxjI2P"
    "3VzpXh5dN10iV9CaN50il9KpCIzxgvNFcI2dU51X71tiYAReIpeFmxyaSay8jOOJM4OVRxpP/lS2WwBcqmEMhtCGNYZmegpf"
    "qFpiUNVIaBF3Pvo+EDztPDNjxGDXX6o97VjrVTFUUlQxPFgdCk9uUpdSkWE5YN9fk0DhWu1YZlYWVUc5mUnnH1hRN1XzYdVg"
    "gWUYQGBZXlqyWaFVKz9DSzVODiGsVBZhrGAUXtc/YlimV0NXtFhqPHBNS090T2Ig7UQCQwQ+yJq+lxKT+6XVTCKTS5MelbyU"
    "OWiBXaxc3WB4nTGYRZqEp4mJYkyRjWyPm5A3XUFcL10cXlqcsp1cm/Ot7YhiiN9Lh47Oi1RTuF7ZXvNdKpvMnMiaEq/3j1yL"
    "RYbnTy+NiVEEWjVeM1ubmCya4ZoMrmaOUYyhiVaCNUrhRklUvFSNV5mFo4ihhWp4O19mWqFRLU71RH8SFkHpPhg4CmPlZDFg"
    "g0CLWGpYAlfXUxxSqD53HjtT+lKqZX1j7WC8QElYi1jVWD9ZrFSdO8hOxx/1VHZei2CDYP48dFefWhZVN1n1WEM70U59T54f"
    "9kBUPyqXoZVskx6lxEzUkCaRqZUsmtabcGXnX75bYJ2hmZWTWahYhRpLDpH9kAySfJdyXJFdIFwUmiCcYpTMqICJFolLUzeN"
    "7Yxcl39SFmFWWqmdnZsBm5Wv1IzZiraH50uXhliN2UpHXdlegJl8l6OYk7TUjC2OcIlNhidJL41WRspVuln5mhaZbJtusn6S"
    "FJKrjK6LPYLESKJFGFyLXC+FNYYQhDd5+WI5WIdSL0laRFZCLRIEQsg+cmD+ZDNjwj2hWTNXDlmDWHRTKVR3Pt8fcFWdX25e"
    "RWIrO4FZnVfxWoFZmVX3V3075VBSIBg8CpeNl6WTHqkGTe2Mm5TdlMCWZpoQmKVnvFwgnP+TYpRXqeeH50vrjU+R85GylRKb"
    "xlu0XJuYR5njmT+tmYnShQZNso39kDmUp5a2V7RcDJosmjuXGq8OiSiIT4VQSQyKWowzk9VMh15RnFqYvJgDshSOQ4vzhSKD"
    "DErKjXSLPUZHWY2b+5mnmha185HxiiaJvofOg+dHzo8vSUlYiZlHnZea/7POj8qRRY62i8iCFolFRgZBxlceiciGDoloeahi"
    "zFgvVUVKakRkQ/pC9hDnO4VfNWL3W6w8+lY1VlJYgVk7U0VW/lQrOyEgdprWl5WTBakST8aP+5U5kCSWtJjImuebqG4GncKd"
    "O5eZqUOHUlDxkqOUoZkUlo2bNZopYOuZXJuNm/utcoidh1RPl5IQkHqUeJWHmulWCJi2m7afgrThiueHoYWySZWLYJGAlZmV"
    "ElPYnv2cRZp8s/uJFIpehmKEN00kilyPXpa0TMSc7ZwcmrazPZK0kBaNP40OhSVKNZKFlwxGMaA7m2KgUbQOjduRpYvOi4+G"
    "GIi8THSTmUnCnS6d85louTeRq5BwkWqQqYluimqMUkzKRVqI0onCiVh5lWdeXrBWIFB2SgBI5UQIQN0UdHdydBhwDiFYVS9V"
    "rFBUU9dLUE01SkNLclwnZX9iAl/AUocqWF1wXQxe11tsX/Fezl/6VtBm02FWXp9SBlX6KkdZalyLXNtdvFxqXFpUg2TdZMph"
    "RU7VVIdSFC7lXDdhUF1eYn1jz08zYztfS2MQTFZazFiPVq4r613TXd9fdl6HSitjIGAzW1RLVFesWPpWhVP+LGBdYFmDYIlR"
    "O2NkXwpjZkpFVgpXHlmPVvpWmyyVX/FiM0tgYU9hSWBHSd9Xn1pLVx5ZQVhNWikwcGUtTpVfVF/GX1ZGrlf+WC1azFj3W+1c"
    "Q1eVL8R432/RJl5a0VL3V1pQZlKTUJVPyk12cn9aKWh9Y/NZkywCW5deWmDTYe1gR2EvYf5wIlftZA5hrFAlWj0yYlzxXjNj"
    "f2K8YHhhVm4vVcRkZGP1UFJYWlRmLhJb318vXdNhNWZgbXhVBml2YilQZlqLWFpY1TCjXPdflV9wYf5siVGHYm5iO08EXrJZ"
    "Xlq2V9cvS18UXqZfcHF0Tztj9WTfS1pc811aXK5bFFb8MUdl5WSJbfFOEmPCYd9L0VrjXTNb61k1WqFZLTLAZoNs/lDpYr5f"
    "tku6WY9aJF5DW5NcVlqoWsYvK3P0KYVb31s1VlZaUlhoURBUdFMxdFF0tls5ZDdZvi/pYp9i02FsY9VkP2W0aE91P3XTWb5n"
    "qFoxXFgxO18/YcBi9WQgaCtnwHLzbYVb12MAVJFZ01nfM8ZfQWB/YvFmJGaJcRJve1jnZ49W51tUW3Za3TRJYN9j02UiY4Ft"
    "eG1HUVpkM0+HYqNci1xmVv40LWZcZ85n4XIibydVR2k/VeVgEGDnX25e0VqqNXpobmZPcSRu/lQWZcZPAGD5YspdR2GPXq5b"
    "TjY7azdtum2HUgpjKUyqXSBg5WBiYOVgyl20YFg1xi89Xitb5VifWrRcwFopWL5XInseeS91BF7RWgAw32N4ZWZmIGj+aMZr"
    "zGSlc7R0ynHlXENbfV+ZMTFkImfdaNlucmy8bIF1O3MkdtlWtFSJXXtgxjcYZDVmxmu2Z4tsqnXOawZx+lbPU6xg52MMWmo4"
    "CGCZaahmXGfMdP5wCHSLWG5aumGjYLJhi2D+OKxoBmU9Zkdx23EYdL5X/FX5ZmpksF5UX0FguDpNakdtS3cvdZVvCFRHVahi"
    "/GVmXpVjvGQvYRg4ZGsCc2Bxwm1QVbxUCGSTZItkN2UkYgxi52O6OS6loamPqnqs1q90r8iura8msfutRarGq3aely6VhwiI"
    "q4hehkGQk5A9kryska1mpiCo75vKgWQvT4mwhjmI94u2j5GNNao9rkmsHKrbnUODj4LxLhKDEofriYCNSYz5qlmsjaunqtuh"
    "R4EvgWB9TC8YhBSGzIh+iiqr1KwSqxqn/6MIhLB+pX/SeUEw7YDQhgKL3airqDepuKpwpaOIGoNigEN7BH5cL4+Kbo6tp42n"
    "+aanqm6m+YqbiFOHKIAxgLKBEDDzjbanJKpRqEmoA6p8iy2KyIaNg2iFmYVJhFYy01H6ToVPcFEYUHJQWlB+liiUbpKHjqF5"
    "WiSJTS1OYlDbTcxMSUz6Tt10HG6JcVpsl1I1Si0mWFkgXMRc11/GXxxi128SbwRueG2LTOFKR1U1JmpYXFuBXX9if17KcTVu"
    "+21/ao1LsEoOVW5SQyvbWb5b4V4aX2psVmoMagJnjUs5SMJV7Vz3U2gtRVrbYeNdsm0IcHJs+2kYTDlM/F3jWT9ZnVPnL51f"
    "SWAUctNt5Wx4bfxJ50eHXtNdj1rXW75XbjI7Y6ptXm5WasZjHkktSlJcwl1UWxBYsFpaXCcx5UifSiNPI09uSuFKl6I/nfOV"
    "75cao5VPRV4tYhZhsGJ9Y+liEGgQlMiSEJTWj8p5ullDH1JIhUtBSDtL30fTSfttP220aEVmXkquV7JFeSVoUVJYZFdgXRRe"
    "IGxwbX1r62XXRxpbGkcvUawoJ1X6WnJcylk3aeluxGgQaIFNdF9MQ8hSClMSK7RYHF5uXqxstGxHbVRnwEpJYABIFFYnVTlY"
    "Di35XrBeMWiDbIFpDGYcShBc30ewWtFSBlmFV7AqYF3VbC1uxmdSaP5IeGGLRGxbyFrMWHZaTVrrKTNHdEsOSW5Kg0jKnf2c"
    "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"
    "BmEcTqxYEi/OW6xgyGLtYMBiqm3tbJ9SBGY1YiBQblonWeMxSWCuX/xdPWIpcPlq5VDpYgBoclCjXF5aHFpKMCJjkWUAZJNo"
    "vm9gTV5ivGTfTxxeWFloWZNcgzBoYUViiXFwbX9O42WPYvpOKVy8XN1c51u4XhozKWTTbY9uqk3IYi9hoU2HWqxciVnKXRBg"
    "CFxyMNBqqilUVwRaplOsVJNYplPCUcZzDHbpcptYQWQ1UhAwR12uY6VjJ2WVZ8Roo3ASc9dzclh2YilUdFugMhhgSWQzY3Bl"
    "TWa4ckVyxmtyWFxnYFHdXLZb7TSNX/liiWV2ZghwDG41csZXj2p7UA5dCGDCWRo3wmUxaH1jfG8WbRRu21VPZdFSBF47X4ld"
    "g1xWNtVkAme2bwJvWHV2Uo1nL1WfYpFhGlvAYvNhpjewZp1zWnD1bARSm2SuT7pd2V6qXVRfDmFBYDc1ZC97WMpZwlUcVvxV"
    "WFU5WDV6EHwAeFxzPVZmVq4rhWOfYj9pEGx6aGhlcnjvc+1w328MVo1TmV05NDVismXAZqVnf2pFdtV023XGc0dZxlN/XiJb"
    "9DX3Y+VkXGeoZlxzxnOFc7ZveFnATuleO19eXtE6amRsa0dpMXgrc6x0ym0tVudXCGSBYcRgn1oSNwJnaGkWdYN49XA1clRX"
    "mVUtYlxj42FqYI9eMzt4afNxp3JuchxyKVQ5VNthEmMpYB5hOWQxZIs4tqPOp+Wok6xosUG00rEIrOevtqtqrKOsepyoLraL"
    "RYYQjKGN95N+jtSw/ay6rRqr0q0unfGCQy8OheGKIIiJjSySm6wcql6qeK1iqOOhn4Z0f/gvxoPlhNKNZo6RqaeqQazMqN2s"
    "OaTKhXx/33v2LLSIaoiXjoSrpauLqCCsdKvrpViF5YDOeyZ9cDEMinqMna9HrfupCquLrGip54vShS2CM4Mtgo8ytovhpgOq"
    "m6h2qqWrUaSdi1qMSYQCh7iGHolQMZVLCktHTfxRg1DvS1edmZnSmRiYi5jjeYsgpEweSR5JiUkATN1M0nGobtly3Wi4ZrZH"
    "70fRIsRY71uhXd1grGCHbolxRW5WagprIEhHSfVQ+CeHWitb211cX9dztm8ab3hpLWqHSmJIj1bnU3cqS1/3X6pdm2yFa7Bq"
    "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"
    "bGsCX7Ame1C4Tq5Tm1AOUaFRcnCscN1wrFR0Y9tdAk/jLapdL12TYKxgtGTMcONt4W4iUwBklWO2T41TqjGZXeNhImNgYWJw"
    "KXDZagJTtmMSY2BRh1bKVesxIGDOY6NkFHK0bGps3VAeYSRmCku8WE1WDl3pMhRio2Qrbx5xWG0zT+thJGItTnhdn1pNWsxc"
    "XDNYZfFqDm0gbJdKJ2WDaEFMO1t9Wwhcvl8WXV4yHmFcJ+tVrlM5VEdVuFaNU5V3dG/5ct1w11MvYQhQ5TC+X+VcAmeRZT9p"
    "AnPMdL5vf26sVPVkSVDxVl4yn2LAYl5m+2nCcbx0YG2JcXBVmWXhTt1caFn8NQpjvmNgaedzFnGobuFujVOyZa5TR122W/Fe"
    "ajQMZpNoIHRcc75vM3NSVOtlrFCDXFxfxl8SX2g1g2hycHxvrm8xbL5TRWbtUH9em1zEYABgGGSqNZEtWlSuVwRWAlPhWrpV"
    "End4dRxyanQ3cWRTL011L7JhHmkOZQBoi2zAdoF1InO4bnBxXFOLVMBaCDT3X/lmsGoQbN107XQzc4dy/XTVVKpRFFqVW9M1"
    "HGLCZWhpzncWdUt3BHJUbz9VBFJsX4tgwF7RNn9iJ2kOdWB1YHFocd9vhVO8VGhlk2QUXsRcOTj1aJN0sHYOcYVzvHCqVXhV"
    "smFSYBZlzGQiYwQ6V6HtqGqs/awKsxqzl65br+evuKqNq/+rk5xcK1GMoYmTjLiOS5PIqsSsS6sgrPGqoamJoWSDNS7QjkeF"
    "64lHjQisN7GrrByqCq/CqSKjnYesgP4wMYyFh1GQLq2Vr0mssa0Sr2qsq6TziUWGDII7M3iJP40WrQ6tLKqlq4usMKxRqLqF"
    "JII7fyiENS68jPWsqa03pVurIq+2r9iq2Yq4hmyHL4XCiWYyk0g3SedL1UxuTsKl1qO8pK2jBaUeoS953SA/Sa5H3UztRGBN"
    "LWqXbrZvnW/CaaNoKUgjQ+cj51dqXIdaWF2wcpVvTXJUa7Bu22mmR1pIvk9uKtVck1xFYnht6W5gbQhsM2vVbCdJKUQ/Vc9X"
    "Iyv6WhhcCGwUcn9qwmkAaPdn/kwISKpVFFocWoss7Vjnaxxqn2pybABsBGr4S31H2VrbXZ1bGls1LtFGqklyTEVKJJ50o4Kg"
    "0J5FnraXpavvS4dOtlvpYntgVGdso42jmaGln9uhn6ImeT1K4RoORXdCxkMlRmJso2jfayJrk2i0ZBxC61UxQLoh21XRVsZb"
    "bG9DbwhsyGqPZjdpukUSW8ZDk1AlJv5Ym1xPaaxsNWoaZ8plP2WySbpdsEKmVw5VgSmLXPdrFG4WaUNn1WjQZkNHOWD1RJ1T"
    "i1TTWYEtckTdSJNECJwMomyfP5n7mQaVqanVSCiYK0vhWtthk2Ronamd1JwBn3yboZnUrPmK7UiNR8pZPV6ZXYmlUaTno8qh"
    "XKckotJ5ckhYRUgZuD5kP25G92fMaNNlqmUrZzFkHkF4WZ1TAkO8JHZWUFloaW5meGUnaZ1nFGawRlZajVcrP4tQ7STlWFxn"
    "aGkCZwBol2bXYylA/lwzWwZF31OwVn8m3USmQyye1Jzvm5WXUZgEkrKpEkuZlVeRwk2XWptgqZ0unfWc35eXmhKTuq2biPxF"
    "WpDxRtladlpBmGyf9ZhFmjubAZu+s4eOsIKRScJF11cnXSCkfqKboIChFKKNn6p5yEq8RH9CVBOuO5NAsmUQZC9lHmFgYWxj"
    "bj5WVspVkVWkOOEiUlj+ZA5lT2H+ZMxgFmUUQrpdg1jjWSc9bE+NIy0+U5f5mo2XIpfKlbyQKKidRyqPpZN6lM9LgV1+mtCa"
    "1pOAmQiY/ZA3qZmJiUUMjpuUEESdV92YBpm+l8iW95svlbyseojEhPNBspEYRLRY0pl2mniZAZdcmzWeYLEkivOFyIZOSvxB"
    "lVvxonqg5aA5oByi8Z52entIl0JQQTU+FBLvO9Ndn2IQYOthf178Zao5TVYcUmBVSVTPN7YfAZupnYCZ+5XUlJGR4aa0SPmO"
    "kZUakyiYyk0/nRiYIJjjnd+TO5fQqkeFbkY1jkWSZpKXRtKZoZnvm3aaCpuRlSyutosQiCBIAY8IlA5F35dNmt2YdJeHmnyX"
    "6bJwjWqI6YZYScCSUEU1nkOfupmhmQqXoZkstv+PlYuwiqmJhUvVQEeh95/QnoucN6EKn1h51UyuR/NF00EtPkEQiXXhdt1w"
    "k2grX+VYJx31SFZK/EWFR7BGrktDX1pgP12TXNFaQVhJSOcnVlb1VO9XtlcnTS1i5VzKXele51svXWpIcFH+KHJYuFp4XdVI"
    "nVtPYd1cAl8YYEddh0YaU59WQSjAXsRcQ0tuYlZiN2EkXgBgn159RydVsFZDV3kpjVt9RwBcIGBNXt9j2VoiWwxG41U5WNdT"
    "vlO6KfF6MXB9ZwJfPVaHHrpNlUu+S1RLg0iTbI1LMWB2XuFaKVxmVpFJoinxVjdVxlvAWuVom0i6XfxdTV4WXS1WbEuPTvwp"
    "61WNW7pdS2fVTE1iO181XvxdAl9qSDtPKVTJKvpa8V7KaS1KUF0nXWZeWmBYYc9HYlQlWh5VKyu2X/lmFklBYLBen14eYVxf"
    "xES+V2RTvFThVgorDHLtaN1gkVlUHzdNdEvbSQ5JKUg3ac5n4Ur1YFBdVla2VwZNySpJVLZbK1uTXLJpymnXSyRerGAvXapZ"
    "g0hiUFYq6VrzWbBagWntaGhJ91+4Xklg8V6LSL5ToVUWKTlYFF6sbDlo10sgYMpdh2KyYV5Gm1QWVSVWACwnXSloGGQMRi9h"
    "vGD1YMpd6UaZVW5W91ftWOUoDGp0Z51bDiWXSvpO1UxiUBhMqGocaoNs/FEMYlxfbFsxSFAtm1S+W1RfxGC2axRqjW/jTSlk"
    "mV1oYS1O81VML8ha9WDEYPVslWtYbSdRJGIIZBxiR03MVMpVGi8nYahipW8ObT1u2Uq4Yjdh9WCoRgZZ+lpYWWIwbmJPaXBp"
    "VmbETIllKWSFX5NMWlQnXYlZ4VoWLa5fuFrLKVhNxktaVHZSJVKqbZ9ucHGPanJQXF9YXVxPrCzbYTtf52NgYVZu33NUb09t"
    "pk8eYTViBk12VrYviV1LY/xltmtDb8xsIGwzUxJnUF0tTi9ZJVY9MoNk8WIGcUtvqnH5bqRMBGZiaDtPAFzzXVpcgTGfZkVu"
    "PWr+bC9pYlA7Y1pkz0sYXMhe4WIOXSMvTVqBKfVQ3VQpUFBVzFRycHpwfG8EcitrAk/RYpdOMSzAXmpguGJ2ajFw/nCycZdu"
    "3XBiUKhiyE50V3cy51+6YX1nn3JwcZVzqm2Fbz9VJGbtUO1cgVmDNJtkK2cSc2R3FnGTcAZxXFOjaIdSrluoXuNd/jS4Ylxz"
    "/nAQcINsZm7fU0VmkVHvXyBcImNwYcs1My85UMpRMVSPUudXNXpqdOV4L3Xnb0FsUlD+TL4vS2MpZOliKWi8dPV0vHTSdft1"
    "zm+BUUFMf1p/MtlmFGaLbEtzVnYKcyZ1n3IUcq5TeFUGYUVeJzkrZ9VopXNPdYN0HnVocZduJ1GNT99fxluNX1g552OVcwp3"
    "i3RNcqNwRXLXU4VTXmJUX2Bh6119N3ilT6VRrDm047XMsEuvla+JsXCt7aybrJOcBjGrjEWKdo5BkLqx+7GAra2vIq9Tq8Sw"
    "RZ7Xg38uQ4vjjS2O/68YrFuveK18r5+uyq1VpvWE+YLrLTGMgI3rrdyw1KwYsCKraqwBr1WmWIUYhIGF4TLfj52r5ahkqxyq"
    "Eq/Gqz+tJqmFh3iJ14OXhq4vQUidRw5JCEzEqHyrj6r1qL6n6aa8pKp5KSCfQvVIN0kcRplxi2zrcVpsFmkvab5jVEMYRMsl"
    "O1fnX7ZbS28MbnBxh24iax5tL2UQSABEKVCsKJ9aj15ubp9uKWxDb3BpWG2Baa5LQUTnV7Bafy4SXzdtR21Db3htKWxBbOFu"
    "JUrtRGpYl1qLWEMvpkfPQzlMn541ooChMaBDn4ucU5disINIzUgpXF5agWHzqUGs1qdVqiionaeyqf14skVgHQBEN0XIRrpt"
    "hW/5at9rFG5La39iR0FBWIlB9CV/VtdbnWtFaj9pvmtYaSlo+WZBRH1bLUZcUzkoOVyla0trImvEaEVqYmidZ6xI719wQQhY"
    "J1VcK6pB0UbAov+bcqBBoKGZsJrOl/WsXkp0l2JELVrrXdSgLJ4IoBKbtKCdm3SXn679jO1IaEVwWdVgcKlZqJGpP6nIpsqp"
    "R6m8eOFC40EpGM1Ai0BYacxo82knZftp2WrfZw4941V4VTNDSiQOWaVnNWb8Za5jSWhuZkNfCEThVvFa4TrlVP4kbkKdmyad"
    "N5nlmGaaOZhikCKruknAkiqTFEZ2WtudnZsqm3CZkZ0al1qYi6zfh1hJBJbVSP5cZJ+yncKZU5fhmjed45litIeKoYkMRrBC"
    "Cltmqquo5aTxpkunGKheqpl5R0WJPXk92RLzPYVnMWSuZ+NloWU9YoVj4T6XVt1UvFRaOKAij5r5lledYJkKl26Wl5J6qLJJ"
    "q5AWkZGV1UjbmZmZlZfQlmCZGpdgkY+ucIVWRpuQxpfdSBaZS5fCmZGZS5c5mBaZ6624hryIP0Wuk7RAA5ozm0Wa9ZhJmOOd"
    "XJv7sZuIR412jgZJokGypdSgxKADosimP6X1pPV4FkXPQ24++D9cD4N4ZnqPbn1rhV/jVRJTPx20SE5G80k3SZFJnV/GXwZh"
    "2V4eYdla/FW2R7woWFV2Wr5bokkEXgBgn1qFX0tbTV7pWmZCmU3lKApb8VoWSVZeql0GYXBhR2HVZOFavEQWUe1UyykGXVhJ"
    "Xl7hWvVg91/jXcRgAGAcRmBRylXRUrolWHkSb7JpnV89VlZSaB2DSK5H30uRRbBqKUhqYApbbGPVXMBeGFwCR98nylUMWgpb"
    "o2j+SMhi119oYSJjaF2uWwRGaE1iLCReGFwcaplNN2GJYVxjWmCZXbBei0SuUxJTgyyJWSRqaEkUXhBcLWLGX+thtGCVR+FS"
    "AFRgVRoruHKla1Rj91vGT/oekU2qTQBIWkhYaflmqkkkYr5jIl+0XBhcBklOKs9XYlzGW1ZuumlsR0Njo2DlYARebFtLR3BR"
    "MyvbYbJdwmlPaWxL3WCVX6NgkWEkXlpIj1KDVIMsrls3aSRmAEznWyJjHGIWYWxf4UbIUmJY81lOKoNoKWBcV2BROSB/SpdK"
    "0UrRSnRrl2opaO1MAl/GW8Jde1jvR7AqFlmBWStbwGr5asxkh0qwXlpg31vfW3JITlKXKntcWlx6aGxrg2gATNdftl9NYp9a"
    "0UYCV2hVgywnXdtprGgvZTVKj2I9Xn1fcF0pRIdWL1WVVwQusmEnWRxW4SLtTGZO+EscTkVqQWx/blZqrk8nYfleVFuySTUu"
    "BFq+W1BdN2nZalhpaG2qTd1gjWM/YWZK0VZzLDFgMWCyaY9qvmscbuFKWmAQZJ1ffUu0VDNXXi7xXlFsOWwgbCBs401iZItg"
    "lWNuShJbeFloWZssVlrGU+0oxExSUEdRwlE7bwpzRW4tbqxswE62XwBch0rlLINch16PYs5vsG7Ga8ptK2uhUTdhj14OTWhZ"
    "1TQkYvNhi3CbcPNtqG6qbTdRemQCY05KgVXvV5cyVmK4coVvsm2LbLBusk0UZlpkxExuWuNdvFzfM1JUISgCT5VP3UzxUsR0"
    "unUGcT91/nDQbpNQzl/4SwwuNV5DY65jWnQ3db5rJHKVb15uJVKuYyVObloxMO1goWWZcUlwAnOLdMZzoW1/Uk1im0wEXvVc"
    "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"
    "L024Hg5NVEvbSRIj0UqZTTMf50t9H2og"
)

EQ = None
EQR = None
PF_ORDER = None
PF_PCT = None  # strength percentile of each class among all 1326 combos, 1 = best


def _load_tables():
    global EQ, EQR, PF_ORDER, PF_PCT
    if EQ is not None:
        return
    raw = base64.b64decode(_EQ_B64)
    n = len(raw) // 2
    vals = struct.unpack("<%dH" % n, raw)
    eq = [[0.5] * 169 for _ in range(169)]
    k = 0
    for i in range(169):
        row = eq[i]
        for j in range(i + 1, 169):
            v = vals[k] / 65535.0
            k += 1
            row[j] = v
            eq[j][i] = 1.0 - v
    total = float(sum(CLASS_N))
    eqr = []
    for i in range(169):
        row = eq[i]
        s = 0.0
        for j in range(169):
            s += CLASS_N[j] * row[j]
        eqr.append(s / total)
    order = sorted(range(169), key=lambda c: -eqr[c])
    pct = [0.0] * 169
    cum = 0.0
    for c in order:
        n_c = CLASS_N[c]
        pct[c] = 1.0 - (cum + n_c / 2.0) / total
        cum += n_c
    EQ = eq
    EQR = eqr
    PF_ORDER = order
    PF_PCT = pct


# ---------------------------------------------------------------------------
# Small math helpers
# ---------------------------------------------------------------------------


def clamp(x, lo, hi):
    return lo if x < lo else (hi if x > hi else x)


def sig(x):
    if x > 30:
        return 1.0
    if x < -30:
        return 0.0
    return 1.0 / (1.0 + math.exp(-x))


def logit(p):
    p = clamp(p, 1e-4, 1 - 1e-4)
    return math.log(p / (1 - p))


def band_weight(p, lo, hi, w):
    """Soft indicator of lo <= p <= hi on the strength-percentile scale."""
    v = 1.0
    if lo > 0.0:
        v *= sig((p - lo) / w)
    if hi < 1.0:
        v *= sig((hi - p) / w)
    return v


def weighted_percentiles(items):
    """items: list of (key, id, weight). Returns {id: percentile}, 1 = strongest."""
    items.sort(key=lambda t: t[0])
    total = 0.0
    for t in items:
        total += t[2]
    out = {}
    if total <= 0:
        for t in items:
            out[t[1]] = 0.5
        return out
    cum = 0.0
    i = 0
    n = len(items)
    while i < n:
        # equal keys share a percentile (ties)
        j = i
        grp = 0.0
        while j < n and items[j][0] == items[i][0]:
            grp += items[j][2]
            j += 1
        p = (cum + grp / 2.0) / total
        for k in range(i, j):
            out[items[k][1]] = p
        cum += grp
        i = j
    return out


def lottery(parts):
    """(probability, value) pairs -> (mean, variance)."""
    tp = 0.0
    m1 = 0.0
    m2 = 0.0
    for p, v in parts:
        if p <= 0:
            continue
        tp += p
        m1 += p * v
        m2 += p * v * v
    if tp <= 0:
        return 0.0, 0.0
    m1 /= tp
    m2 /= tp
    return m1, max(0.0, m2 - m1 * m1)


def range_width(cw, avail):
    """Fraction of all (unblocked) combos the weighted range represents."""
    tot = 0.0
    w = 0.0
    for c in range(169):
        a = avail[c]
        tot += a
        w += cw[c] * a
    return clamp(w / tot if tot > 0 else 1.0, 0.01, 1.0)


# ---------------------------------------------------------------------------
# Opponent model (one per match)
# ---------------------------------------------------------------------------

PRIORS = {
    "pf0_sb": {"fold": 0.20, "call": 0.15, "raise": 0.58, "allin": 0.07},
    "pf0_bb": {"check": 0.60, "raise": 0.33, "allin": 0.07},
    "pf1_bb": {"fold": 0.35, "call": 0.45, "raise": 0.14, "allin": 0.06},
    "pf1_sb": {"fold": 0.40, "call": 0.40, "raise": 0.14, "allin": 0.06},
    "pf2": {"fold": 0.45, "call": 0.33, "raise": 0.10, "allin": 0.12},
    "b": {"check": 0.55, "bet": 0.45},
    "f": {"fold": 0.40, "call": 0.48, "raise": 0.12},
    "r": {"fold": 0.28, "call": 0.58, "raise": 0.14},
}
# Weakest -> strongest. 'allin' is merged into the aggressive band.
ORDER = {
    "pf0_sb": ("fold", "call", "raise"),
    "pf0_bb": ("check", "raise"),
    "pf1_bb": ("fold", "call", "raise"),
    "pf1_sb": ("fold", "call", "raise"),
    "pf2": ("fold", "call", "raise"),
    "pfai": ("fold", "call"),
    "b": ("check", "bet"),
    "f": ("fold", "call", "raise"),
    "r": ("fold", "call", "raise"),
}
K_PRIOR = 5.0
RHO_GRID = [i / 20.0 for i in range(20)]


def base_fold(s):
    """Prior fold probability facing a bet of s x pot."""
    return 0.06 + 0.88 * s / (1.0 + s)


def allin_call_prior(eff_bb, width):
    """Share of their CURRENT range that calls an all-in.

    Prior: they call with roughly the top q_abs of all hands (near the
    equilibrium calling range for this depth). If their range is already
    narrowed to `width` of all hands, most of it is inside that set.
    """
    q_abs = 0.30 + 0.6 * math.exp(-eff_bb / 12.0)
    return clamp(q_abs / max(width, 0.02), 0.05, 0.97)


class OppModel:
    def __init__(self):
        self.counts = {}
        self.fold_obs = []  # (s, folded) facing our postflop bets
        self.ai_obs = []  # (prior call prob, called) facing our preflop all-ins
        # (hit, random_hit_rate) per action kind: pf, post_bet, post_raise, post_call, post_check
        self.rho_obs = {"pf": [], "post_bet": [], "post_raise": [], "post_call": [], "post_check": []}
        self.hands = 0
        self.showdowns = 0
        self._rho_cache = {}

    # --- counting -----------------------------------------------------------
    def add(self, node, choice):
        d = self.counts.get(node)
        if d is None:
            d = {}
            self.counts[node] = d
        d[choice] = d.get(choice, 0) + 1

    def n(self, node):
        d = self.counts.get(node)
        return sum(d.values()) if d else 0

    def freqs(self, node):
        """Smoothed action frequencies for a node (postflop pooled over streets)."""
        base = node[0] if node[0] in "bfr" and len(node) == 2 else node
        prior = PRIORS.get(base)
        if prior is None:
            prior = {"fold": 0.5, "call": 0.5}
        if base != node:
            pooled = {}
            for st in "123":
                d = self.counts.get(base + st)
                if d:
                    for k, v in d.items():
                        pooled[k] = pooled.get(k, 0) + v
            prior = self._smooth(pooled, prior, K_PRIOR)
        if "fold" in prior and base in ("pf1_bb", "pf1_sb", "pf2", "f", "r"):
            g = self.global_fold_delta()
            if g:
                pf = prior["fold"]
                pf2 = sig(logit(pf) + g)
                scale = (1.0 - pf2) / max(1e-6, 1.0 - pf)
                prior = {a: (pf2 if a == "fold" else p * scale) for a, p in prior.items()}
        return self._smooth(self.counts.get(node) or {}, prior, K_PRIOR)

    @staticmethod
    def _smooth(counts, prior, k):
        tot = float(sum(counts.values()))
        out = {}
        for a, p in prior.items():
            out[a] = (counts.get(a, 0) + k * p) / (tot + k)
        return out

    def band_freqs(self, node):
        """Frequencies in the order used for range bands (allin merged into raise)."""
        f = self.freqs(node)
        if "allin" in f:
            f = dict(f)
            f["raise"] = f.get("raise", 0.0) + f.pop("allin")
        return f

    def global_fold_delta(self):
        """Logit shift of this opponent's fold rate vs priors, over every spot
        where they faced a bet or raise. Lets a station (never folds) or a
        nit (always folds) be read before each specific spot has data."""
        key = ("gfd", self.hands, len(self.fold_obs), len(self.ai_obs))
        v = self._rho_cache.get(key)
        if v is not None:
            return v
        n = 0.0
        f = 0.0
        e = 0.0
        for node, d in self.counts.items():
            base = node[0] if node[0] in "fr" and len(node) == 2 else node
            if base not in ("pf1_bb", "pf1_sb", "pf2", "f", "r"):
                continue
            pf = PRIORS[base]["fold"]
            for ch, c in d.items():
                n += c
                e += c * pf
                if ch == "fold":
                    f += c
        for qp, called in self.ai_obs:
            n += 1
            e += 1.0 - qp
            f += 0.0 if called else 1.0
        if n <= 0:
            v = 0.0
        else:
            mb = e / n
            v = clamp(logit((f + 2.0 * mb) / (n + 2.0)) - logit(mb), -3.0, 3.0)
        self._rho_cache[key] = v
        return v

    def allin_call(self, eff_bb, width):
        q0 = allin_call_prior(eff_bb, width)
        g = -self.global_fold_delta()  # folds less -> calls more
        n = len(self.ai_obs)
        if n == 0:
            return clamp(sig(logit(q0) + g), 0.02, 0.99)
        exp = 0.0
        hit = 0.0
        for qp, called in self.ai_obs:
            exp += qp
            hit += 1.0 if called else 0.0
        mb = exp / n
        obs = (hit + 3.0 * mb) / (n + 3.0)
        d_ai = clamp(logit(obs) - logit(mb), -3.5, 3.5)
        delta = (n * d_ai + 4.0 * g) / (n + 4.0)
        return clamp(sig(logit(q0) + delta), 0.02, 0.99)

    def fold_prob(self, s, street):
        """P(opponent folds to a bet of s x pot) on a given street."""
        obs = self.fold_obs
        if not obs:
            return clamp(sig(logit(base_fold(s)) + self.global_fold_delta()), 0.01, 0.985)
        tot_b = 0.0
        tot_f = 0.0
        st_b = 0.0
        st_f = 0.0
        st_n = 0
        for st, sz, folded in obs:
            b = base_fold(sz)
            tot_b += b
            tot_f += folded
            if st == street:
                st_b += b
                st_f += folded
                st_n += 1
        n = len(obs)
        mb = tot_b / n
        d_all = logit((tot_f + 3.0 * mb) / (n + 3.0)) - logit(mb)
        if st_n:
            mbs = st_b / st_n
            d_st = logit((st_f + 3.0 * mbs) / (st_n + 3.0)) - logit(mbs)
            delta = (st_n * d_st + 6.0 * d_all) / (st_n + 6.0)
        else:
            delta = d_all
        g = self.global_fold_delta()
        delta = (n * delta + 4.0 * g) / (n + 4.0)
        delta = clamp(delta, -4.0, 4.0)
        return clamp(sig(logit(base_fold(s)) + delta), 0.01, 0.985)

    def rho(self, kind):
        """How strongly the opponent's actions track hand strength (0 = random).

        Estimated per action kind (a bot can bluff its bets but never its
        raises), with the other postflop kinds pooled in at reduced weight.
        """
        if kind not in self.rho_obs:
            kind = "post_bet"
        weighted = [(hit, rr, 1.0) for hit, rr in self.rho_obs[kind]]
        if kind != "pf":
            for k, obs in self.rho_obs.items():
                if k != kind and k != "pf":
                    weighted.extend((hit, rr, 0.3) for hit, rr in obs)
        key = (kind, len(weighted))
        v = self._rho_cache.get(key)
        if v is not None:
            return v
        lls = []
        for r in RHO_GRID:
            # Prior ~ Beta(4, 1.6): expect most bots to play their cards.
            ll = 3.0 * math.log(r + 0.02) + 0.6 * math.log(1.02 - r)
            for hit, rr, wt in weighted:
                ph = r + (1.0 - r) * rr
                ll += wt * (math.log(ph) if hit else math.log(max(1e-6, 1.0 - ph)))
            lls.append(ll)
        top = max(lls)
        tot_w = 0.0
        acc = 0.0
        for r, ll in zip(RHO_GRID, lls):
            w = math.exp(ll - top)
            tot_w += w
            acc += w * r
        v = clamp(acc / tot_w if tot_w > 0 else 0.75, 0.05, 0.93)
        if len(self._rho_cache) > 64:
            self._rho_cache = {}
        self._rho_cache[key] = v
        return v


# ---------------------------------------------------------------------------
# Hand walker: turns action_history into classified opponent decisions
# ---------------------------------------------------------------------------

STREET_NUM = {"preflop": 0, "flop": 1, "turn": 2, "river": 3}


def walk_hand(history, me, opp, dealer, start_stacks):
    """Yield one dict per player action with derived context.

    start_stacks: {seat: chips before blinds}.
    """
    contrib = {me: 0, opp: 0}  # this street
    total = {me: 0, opp: 0}
    street = "preflop"
    cur_bet = 0
    pf_raises = 0
    street_bets = 0
    out = []
    for e in history:
        seat = e.get("seat")
        act = e.get("action")
        amt = int(e.get("amount", 0) or 0)
        ph = e.get("phase", street)
        if seat not in contrib:
            continue
        if act in ("post_small_blind", "post_big_blind", "post_ante"):
            if act != "post_ante":
                contrib[seat] += amt
                cur_bet = max(cur_bet, contrib[seat])
            total[seat] += amt
            continue
        if ph != street:
            street = ph
            contrib = {me: 0, opp: 0}
            cur_bet = 0
            street_bets = 0
        other = opp if seat == me else me
        stack_before = start_stacks.get(seat, 0) - total[seat]
        other_stack = start_stacks.get(other, 0) - total[other]
        to_call = max(0, cur_bet - contrib[seat])
        pot_before = total[me] + total[opp]
        add = 0
        if act == "call":
            add = min(amt, stack_before) if amt > 0 else min(to_call, stack_before)
        elif act == "raise":
            add = max(0, amt - contrib[seat])
        ev = {
            "seat": seat,
            "who": "me" if seat == me else "opp",
            "street": street,
            "act": act,
            "add": add,
            "to_call": to_call,
            "pot_before": pot_before,
            "stack_before": stack_before,
            "other_allin": other_stack <= 0,
            "pf_raises": pf_raises,
            "street_bets": street_bets,
            "is_dealer": seat == dealer,
        }
        contrib[seat] += add
        total[seat] += add
        ev["allin"] = (start_stacks.get(seat, 0) - total[seat]) <= 0 and add > 0
        if act == "raise":
            cur_bet = max(cur_bet, contrib[seat])
            if street == "preflop":
                pf_raises += 1
            street_bets += 1
        ev["node"], ev["choice"] = classify(ev)
        out.append(ev)
    return out


def classify(ev):
    act = ev["act"]
    if ev["street"] == "preflop":
        if ev["other_allin"] and ev["to_call"] > 0:
            return "pfai", ("call" if act in ("call", "raise") else "fold")
        agg = "allin" if ev.get("allin") else "raise"
        r = ev["pf_raises"]
        if r == 0:
            if ev["is_dealer"]:
                node = "pf0_sb"
                ch = {"fold": "fold", "call": "call", "check": "call"}.get(act, agg)
            else:
                node = "pf0_bb"
                ch = "check" if act in ("check", "call", "fold") else agg
            return node, ch
        if r == 1:
            node = "pf1_sb" if ev["is_dealer"] else "pf1_bb"
        else:
            node = "pf2"
        ch = {"fold": "fold", "call": "call", "check": "call"}.get(act, agg)
        return node, ch
    s = str(STREET_NUM.get(ev["street"], 1))
    if ev["to_call"] == 0:
        return "b" + s, ("check" if act in ("check", "fold", "call") else "bet")
    node = ("f" if ev["street_bets"] <= 1 else "r") + s
    ch = {"fold": "fold", "call": "call", "check": "call"}.get(act, "raise")
    return node, ch


# ---------------------------------------------------------------------------
# Per-hand opponent range tracker
# ---------------------------------------------------------------------------


def combo_strength_keys(live, board):
    """{combo: strength key} for every live combo on this board (draws included)."""
    keys = {}
    nb = len(board)
    if nb == 0:
        return keys
    bmask = 0
    bsuit = [0, 0, 0, 0]
    for c in board:
        bmask |= RBIT[c]
        bsuit[c & 3] += 1
    draws = nb < 5
    for ci in live:
        a, b = COMBOS[ci]
        sc = evaluate([a, b] + board)
        k = strength_key(sc)
        if draws and sc < (4 << 20):
            fd = False
            sa = a & 3
            sb = b & 3
            if bsuit[sa] + 1 + (1 if sb == sa else 0) == 4:
                fd = True
            elif sb != sa and bsuit[sb] + 1 == 4:
                fd = True
            m = bmask | RBIT[a] | RBIT[b]
            outs = 0
            if STRAIGHT[m] < 0:
                for r in range(13):
                    bit = 1 << r
                    if not (m & bit) and STRAIGHT[m | bit] >= 0 and STRAIGHT[bmask | bit] < 0:
                        outs += 1
            if fd and outs >= 2:
                k = max(k, 2.3) + 0.2
            elif fd:
                k = (k + 0.3) if k >= 1.0 else max(k, 1.45)
            elif outs >= 2:
                k = (k + 0.25) if k >= 1.0 else max(k, 1.35)
            elif outs == 1:
                k = k + 0.12 if k >= 1.0 else max(k, 0.85)
        keys[ci] = k
    return keys


class RangeTracker:
    """Opponent's range for the current hand, updated action by action."""

    def __init__(self, hero, me, opp, dealer, start_stacks, bb):
        self.hero = hero
        self.me = me
        self.opp = opp
        self.dealer = dealer
        self.start = start_stacks
        self.bb = bb
        self.n_done = 0
        # class weights (preflop) then combo weights (postflop)
        self.cw = [1.0] * 169
        self.w = None
        self.board_len = 0
        self.keys = None  # strength keys on current board
        self.pct_cache = None
        self.records = []  # (kind, node, choice, lo, hi, pct_map)

    # ---- preflop ------------------------------------------------------------
    def class_avail(self):
        """Combos per class not blocked by hero cards."""
        h1, h2 = self.hero
        out = [0] * 169
        for ci in range(len(COMBOS)):
            a, b = COMBOS[ci]
            if a == h1 or a == h2 or b == h1 or b == h2:
                continue
            out[COMBO_CLASS[ci]] += 1
        return out

    def pf_pct(self, avail):
        items = []
        for c in range(169):
            wt = self.cw[c] * avail[c]
            if wt > 0:
                items.append((EQR[c], c, wt))
        return weighted_percentiles(items)

    # ---- postflop -----------------------------------------------------------
    def _to_combos(self, board):
        h1, h2 = self.hero
        dead = set(board)
        dead.add(h1)
        dead.add(h2)
        w = {}
        for ci in range(len(COMBOS)):
            a, b = COMBOS[ci]
            if a in dead or b in dead:
                continue
            x = self.cw[COMBO_CLASS[ci]]
            if x > 1e-6:
                w[ci] = x
        self.w = w

    def _sync_board(self, board):
        if len(board) == self.board_len:
            return
        if self.w is None:
            self._to_combos(board)
        else:
            dead = set(board)
            for ci in list(self.w.keys()):
                a, b = COMBOS[ci]
                if a in dead or b in dead:
                    del self.w[ci]
        self.board_len = len(board)
        self.keys = combo_strength_keys(list(self.w.keys()), board)
        self.pct_cache = None

    def post_pct(self):
        if self.pct_cache is None:
            items = []
            for ci, wt in self.w.items():
                items.append((self.keys[ci], ci, wt))
            self.pct_cache = weighted_percentiles(items)
        return self.pct_cache

    # ---- update -------------------------------------------------------------
    def process(self, events, board_full, model, eff_bb_fn):
        """Apply every not-yet-processed opponent action to the range."""
        avail = None
        while self.n_done < len(events):
            ev = events[self.n_done]
            self.n_done += 1
            if ev["who"] != "opp":
                continue
            node = ev["node"]
            choice = ev["choice"]
            if choice == "fold":
                continue
            st = STREET_NUM.get(ev["street"], 0)
            if st == 0:
                if avail is None:
                    avail = self.class_avail()
                rho = model.rho("pf")
                if node == "pfai":
                    q = model.allin_call(eff_bb_fn(), range_width(self.cw, avail))
                    lo, hi = 1.0 - q, 1.0
                else:
                    lo, hi = self._band(model, node, choice)
                pct = self.pf_pct(avail)
                self.records.append(("pf", node, choice, lo, hi, pct))
                # Likelihood of this action given the hand: with prob rho the
                # bot acts "in band"; otherwise it picks the action at random
                # with its overall frequency (hi - lo).
                fa = max(0.02, hi - lo)
                for c in range(169):
                    if self.cw[c] > 0:
                        p = pct.get(c, 0.5)
                        m = rho * band_weight(p, lo, hi, 0.035) + (1.0 - rho) * fa
                        self.cw[c] *= max(m, 0.002)
            else:
                nb = {1: 3, 2: 4, 3: 5}[st]
                board = board_full[:nb]
                if len(board) < nb:
                    continue
                self._sync_board(board)
                kind = "post_" + (choice if choice in ("bet", "raise", "call", "check") else "bet")
                rho = model.rho(kind)
                lo, hi = self._band(model, node, choice)
                if choice == "check":
                    rho *= 0.65  # strong hands sometimes check
                pct = self.post_pct()
                self.records.append((kind, node, choice, lo, hi, pct))
                w = self.w
                fa = max(0.02, hi - lo)
                for ci in w:
                    p = pct.get(ci, 0.5)
                    m = rho * band_weight(p, lo, hi, 0.05) + (1.0 - rho) * fa
                    w[ci] *= max(m, 0.002)
                self.pct_cache = None

    @staticmethod
    def _band(model, node, choice):
        base = node[0] if node[0] in "bfr" and len(node) == 2 else node
        order = ORDER.get(base, ("fold", "call", "raise"))
        f = model.band_freqs(node)
        tot = sum(f.get(a, 0.0) for a in order)
        if tot <= 0:
            return 0.0, 1.0
        lo = 0.0
        for a in order:
            fa = f.get(a, 0.0) / tot
            if a == choice or (choice == "allin" and a == "raise"):
                return lo, min(1.0, lo + fa)
            lo += fa
        return 0.0, 1.0


# ---------------------------------------------------------------------------
# Equity summaries
# ---------------------------------------------------------------------------


class EquityProfile:
    """Hero equity against slices of the opponent's range (by percentile)."""

    def __init__(self, samples):
        # samples: (pct, result, weight); sort strongest-first
        samples.sort(key=lambda t: -t[0])
        self.s = samples
        tw = 0.0
        for t in samples:
            tw += t[2]
        self.tw = tw if tw > 0 else 1.0
        self.cache = {}

    def band(self, lo, hi):
        """Equity vs opponent hands with strength percentile in [lo, hi]."""
        key = (round(lo, 3), round(hi, 3))
        v = self.cache.get(key)
        if v is not None:
            return v
        acc = 0.0
        w = 0.0
        for p, r, wt in self.s:
            if p < lo:
                break
            if p <= hi:
                acc += r * wt
                w += wt
        if w < 0.02 * self.tw or w <= 0:
            # too little mass in the slice: widen it symmetrically
            mid = (lo + hi) / 2.0
            acc = 0.0
            w = 0.0
            for p, r, wt in self.s:
                d = abs(p - mid)
                k = math.exp(-d * d / 0.01)
                acc += r * wt * k
                w += wt * k
        v = acc / w if w > 0 else 0.5
        self.cache[key] = v
        return v

    def top(self, x):
        if x <= 0.0:
            x = 0.01
        return self.band(1.0 - x, 1.0)

    def all(self):
        return self.band(0.0, 1.0)


def preflop_profile(hero_class, cw, avail):
    samples = []
    items = []
    for c in range(169):
        wt = cw[c] * avail[c]
        if wt > 1e-9:
            items.append((EQR[c], c, wt))
    pct = weighted_percentiles(list(items))
    row = EQ[hero_class]
    for k, c, wt in items:
        samples.append((pct[c], row[c], wt))
    return EquityProfile(samples)


def postflop_profile(hero, board, tracker, deadline, rng):
    w = tracker.w
    pct = tracker.post_pct()
    if not w:
        return EquityProfile([(0.5, 0.5, 1.0)])
    if len(board) == 5:
        hs = evaluate([hero[0], hero[1]] + board)
        samples = []
        for ci, wt in w.items():
            a, b = COMBOS[ci]
            os_ = evaluate([a, b] + board)
            r = 1.0 if hs > os_ else (0.5 if hs == os_ else 0.0)
            samples.append((pct.get(ci, 0.5), r, wt))
        return EquityProfile(samples)
    ids = []
    cum = []
    acc = 0.0
    for ci, wt in w.items():
        if wt > 1e-7:
            acc += wt
            ids.append(ci)
            cum.append(acc)
    if not ids:
        return EquityProfile([(0.5, 0.5, 1.0)])
    dead0 = set(board)
    dead0.add(hero[0])
    dead0.add(hero[1])
    deck = [c for c in range(52) if c not in dead0]
    need = 5 - len(board)
    h0, h1 = hero
    samples = []
    rnd = rng.random
    n = 0
    max_n = 20000
    while n < max_n:
        n += 1
        if (n & 63) == 0 and time.perf_counter() > deadline:
            break
        ci = ids[bisect.bisect_left(cum, rnd() * acc)]
        a, b = COMBOS[ci]
        run = []
        while len(run) < need:
            c = deck[int(rnd() * len(deck))]
            if c != a and c != b and c not in run:
                run.append(c)
        full = board + run
        hs = evaluate([h0, h1] + full)
        os_ = evaluate([a, b] + full)
        r = 1.0 if hs > os_ else (0.5 if hs == os_ else 0.0)
        samples.append((pct.get(ci, 0.5), r, 1.0))
    return EquityProfile(samples)


# ---------------------------------------------------------------------------
# The bot
# ---------------------------------------------------------------------------

LOG = os.environ.get("POKERPROJECT_LOG", "1") == "1"
RISK_GAMMA = float(os.environ.get("POKERPROJECT_RISK", "0.8"))
RISK_LO = float(os.environ.get("POKERPROJECT_RISK_LO", "6"))
RISK_SPAN = float(os.environ.get("POKERPROJECT_RISK_SPAN", "25"))
RISK_EDGE = float(os.environ.get("POKERPROJECT_RISK_EDGE", "1.5"))


class MyBot(Bot):
    def __init__(self):
        self.rng = random.Random()
        self._reset_match()

    # ---- lifecycle ----------------------------------------------------------
    def _reset_match(self):
        self.model = OppModel()
        self.my_seat = None
        self.num_players = 2
        self.hand_no = 0
        self.dealer = 0
        self.start_stacks = {}
        self.board = []
        self.hole = None
        self.tracker = None
        self.tracker_key = None
        self.timings = []
        self.starting_bb = 0
        self._eff_bb = 50.0
        self._g = 0.0
        self._last_eq = 0.0

    def on_match_start(self, match_info):
        self._reset_match()
        try:
            _load_tables()
        except Exception as exc:  # never die at match start
            print("table load failed: %r" % (exc,), file=sys.stderr)
        try:
            self.my_seat = match_info.get("your_seat")
            if self.my_seat is None:
                for s in match_info.get("seats", []) or []:
                    if s.get("is_self"):
                        self.my_seat = s.get("seat")
            cfg = match_info.get("game_config", {}) or {}
            self.num_players = int(cfg.get("num_players", 2) or 2)
            self.starting_bb = int(cfg.get("big_blind", 0) or 0)
        except Exception:
            pass

    def on_reconnected(self, message):
        try:
            _load_tables()
            if self.my_seat is None:
                self.my_seat = message.get("your_seat")
                for s in message.get("seats", []) or []:
                    if s.get("is_self"):
                        self.my_seat = s.get("seat")
        except Exception:
            pass

    def on_round_start(self, message):
        try:
            st = message.get("state", {}) or {}
            self.hand_no = int(st.get("hand_number", 0) or 0)
            self.dealer = int(st.get("dealer_seat", 0) or 0)
            stacks = st.get("stacks") or []
            self.start_stacks = {i: int(v) for i, v in enumerate(stacks)}
            self.board = []
            hc = st.get("your_hole_cards") or []
            self.hole = [to_int(c) for c in hc] if len(hc) == 2 else None
            self.tracker = None
            self.tracker_key = None
        except Exception:
            pass

    def on_phase_change(self, message):
        try:
            st = message.get("state", {}) or {}
            b = st.get("board") or []
            self.board = [to_int(c) for c in b]
        except Exception:
            pass

    def on_round_result(self, message):
        try:
            self._learn((message.get("result") or {}))
        except Exception as exc:
            print("learn error: %r" % (exc,), file=sys.stderr)

    def on_match_end(self, results):
        if LOG and self.timings:
            ts = sorted(self.timings)
            print(
                "match end: hands=%d decisions=%d p50=%.0fms p99=%.0fms max=%.0fms"
                % (
                    self.hand_no,
                    len(ts),
                    ts[len(ts) // 2] * 1000,
                    ts[min(len(ts) - 1, int(len(ts) * 0.99))] * 1000,
                    ts[-1] * 1000,
                ),
                file=sys.stderr,
            )

    # ---- helpers --------------------------------------------------------------
    def _opp_seat(self, state):
        """The (main) opponent: the live seat that acted most recently."""
        me = state.your_seat if self.my_seat is None else self.my_seat
        n = len(state.opponent_stacks) + 1
        folded = set()
        last = None
        for e in state.action_history:
            s = e.get("seat")
            if s is None or s == me:
                continue
            if e.get("action") == "fold":
                folded.add(s)
            elif s not in folded:
                last = s
        if last is not None and last not in folded:
            return last
        for e in state.action_history:
            s = e.get("seat")
            if s is not None and s != me and s not in folded:
                return s
        for s in range(n):
            if s != me:
                return s
        return 1 - me if me in (0, 1) else 0

    @staticmethod
    def _blinds(history):
        sb = bb = 0
        for e in history:
            a = e.get("action")
            if a == "post_small_blind":
                sb = int(e.get("amount", 0) or 0)
            elif a == "post_big_blind":
                bb = int(e.get("amount", 0) or 0)
            elif a not in ("post_ante",):
                break
        return sb, bb

    def _learn(self, result):
        hist = result.get("action_history") or []
        if not hist or self.my_seat is None:
            return
        me = self.my_seat
        opp = None
        for e in hist:
            s = e.get("seat")
            if s is not None and s != me:
                opp = s
                break
        if opp is None or not self.start_stacks:
            return
        m = self.model
        m.hands += 1
        events = walk_hand(hist, me, opp, self.dealer, self.start_stacks)
        sb, bb = self._blinds(hist)
        bb = bb or 1
        eff_bb = min(self.start_stacks.get(me, 0), self.start_stacks.get(opp, 0)) / float(bb)
        narrowed = False
        for ev in events:
            if ev["who"] == "opp":
                m.add(ev["node"], ev["choice"])
                if ev["node"] == "pfai":
                    m.ai_obs.append((allin_call_prior(eff_bb, 0.35 if narrowed else 1.0), ev["choice"] == "call"))
                elif ev["node"][0] in "f" and ev["street"] != "preflop":
                    base = max(1, ev["pot_before"] - ev["to_call"])
                    s = ev["to_call"] / float(base)
                    st = STREET_NUM.get(ev["street"], 1)
                    m.fold_obs.append((st, s, 1.0 if ev["choice"] == "fold" else 0.0))
                if ev["act"] == "raise" and ev["street"] == "preflop":
                    narrowed = True
        # Showdown: how well did their actions track their real hand?
        sd = result.get("showdown") or []
        opp_cards = None
        for s in sd:
            if s.get("seat") == opp and len(s.get("hole_cards") or []) == 2:
                opp_cards = [to_int(c) for c in s["hole_cards"]]
        if opp_cards is None or self.hole is None:
            return
        m.showdowns += 1
        board = self.board
        tr = self._get_tracker(me, opp, bb, hist)
        try:
            tr.process(events, board, m, lambda: eff_bb)
        except Exception:
            pass
        cls = class_of(opp_cards[0], opp_cards[1])
        ci = combo_index(opp_cards[0], opp_cards[1])
        first_pf = True
        for kind, node, choice, lo, hi, pct in tr.records:
            if kind == "pf":
                if not first_pf:
                    continue
                first_pf = False
                p = pct.get(cls)
            else:
                p = pct.get(ci)
            if p is None:
                continue
            width = hi - lo
            if width >= 0.97 or width <= 0.0:
                continue
            slack = 0.06
            hit = (lo - slack) <= p <= (hi + slack)
            rr = min(1.0, width + 2 * slack)
            m.rho_obs[kind].append((hit, rr))

    def _get_tracker(self, me, opp, bb, history):
        key = (self.hand_no, me, opp)
        if self.tracker is None or self.tracker_key != key:
            self.tracker = RangeTracker(self.hole, me, opp, self.dealer, self.start_stacks, bb)
            self.tracker_key = key
        return self.tracker

    # ---- decide ---------------------------------------------------------------
    def decide(self, state):
        t0 = time.perf_counter()
        try:
            act = self._decide(state, t0)
        except Exception as exc:
            print("decide error: %r" % (exc,), file=sys.stderr)
            act = self._safe(state)
        act = self._legalize(state, act)
        dt = time.perf_counter() - t0
        if len(self.timings) < 5000:
            self.timings.append(dt)
        return act

    def _safe(self, state):
        va = state.valid_actions or []
        if "check" in va:
            return Action.check()
        if "call" in va and state.to_call <= max(1, state.your_stack) * 0.1:
            return Action.call()
        if "fold" in va:
            return Action.fold()
        if "call" in va:
            return Action.call()
        return Action.fold()

    def _legalize(self, state, act):
        va = state.valid_actions or []
        a = act.action
        if a in ("all_in",):
            a = "raise"
            act = Action.raise_to(state.max_raise)
        if a == "raise":
            if "raise" not in va:
                return Action.call() if "call" in va else (Action.check() if "check" in va else self._safe(state))
            lo = min(state.min_raise, state.max_raise)
            amt = int(clamp(int(act.amount), lo, state.max_raise))
            return Action.raise_to(amt)
        if a == "fold" and "check" in va:
            return Action.check()
        if a in va:
            return act
        if a == "call" and "check" in va:
            return Action.check()
        if a == "check" and "call" in va and state.to_call <= 0:
            return Action.call()
        return self._safe(state)

    def _decide(self, state, t0):
        va = state.valid_actions or []
        if not va:
            return Action.fold()
        if self.my_seat is None:
            self.my_seat = state.your_seat
        if EQ is None:
            _load_tables()
        hole = [to_int(c) for c in state.hole_cards]
        if len(hole) != 2:
            return self._safe(state)
        if self.hole is None or set(self.hole) != set(hole):
            self.hole = hole
            self.tracker = None
        board = [to_int(c) for c in state.board]
        self.board = board
        if len(state.opponent_stacks) > 1:
            in_hand = set()
            folded = set()
            for e in state.action_history:
                s = e.get("seat")
                in_hand.add(s)
                if e.get("action") == "fold":
                    folded.add(s)
            live_opps = in_hand - folded - {state.your_seat}
            if len(live_opps) > 1:
                return self._multiway(state, hole, board)
        me = self.my_seat
        opp = self._opp_seat(state)
        if not self.start_stacks or me not in self.start_stacks or opp not in self.start_stacks:
            self._rebuild_start(state, me, opp)
        sb, bb = self._blinds(state.action_history)
        if bb <= 0:
            bb = self.starting_bb or max(1, state.min_raise // 2)
        events = walk_hand(state.action_history, me, opp, state.dealer_seat, self.start_stacks)
        eff = min(self.start_stacks.get(me, 0), self.start_stacks.get(opp, 0))
        eff_bb = eff / float(bb)
        self._eff_bb = eff_bb
        total = float(max(1, state.your_stack + sum(state.opponent_stacks) + state.pot))
        # The bigger our edge over this opponent, the less we want to flip
        # for the match: a clearly exploitable opponent (never folds, always
        # folds, or acts at random) raises our risk aversion.
        m = self.model
        edge = clamp(abs(m.global_fold_delta()) / 1.5, 0.0, 1.0)
        if m.showdowns >= 3:
            edge = max(edge, clamp((0.6 - m.rho("post_bet")) / 0.4, 0.0, 1.0))
        # ...unless they force the variance on us by shoving constantly:
        # then waiting only bleeds blinds.
        n_pf = 0
        n_ai = 0
        for node in ("pf0_sb", "pf0_bb", "pf1_bb", "pf1_sb", "pf2"):
            d = m.counts.get(node)
            if d:
                n_pf += sum(d.values())
                n_ai += d.get("allin", 0)
        shove_rate = (n_ai + 0.5) / (n_pf + 5.0)
        edge *= 1.0 - clamp((shove_rate - 0.2) / 0.4, 0.0, 1.0)
        gamma = RISK_GAMMA * (1.0 + RISK_EDGE * edge)
        self._g = gamma * clamp((eff_bb - RISK_LO) / RISK_SPAN, 0.0, 1.0) / total
        tr = self._get_tracker(me, opp, bb, state.action_history)
        tr.hero = hole
        tr.process(events, board, self.model, lambda: eff_bb)
        ctx = self._context(state, events, me, opp, bb)
        if state.phase == "preflop" or not board:
            choice = self._preflop(state, hole, tr, ctx, eff_bb, bb)
        else:
            choice = self._postflop(state, hole, board, tr, ctx, bb, t0)
        return choice

    def _rebuild_start(self, state, me, opp):
        # Fallback when round_start was missed (e.g. reconnect): rebuild from history.
        spent = {}
        for e in state.action_history:
            s = e.get("seat")
            spent[s] = spent.get(s, 0) + int(e.get("amount", 0) or 0)
        self.start_stacks = {me: state.your_stack + spent.get(me, 0)}
        others = [s for s in range(len(state.opponent_stacks) + 1) if s != me]
        for s, st in zip(others, state.opponent_stacks):
            self.start_stacks[s] = st + spent.get(s, 0)

    def _context(self, state, events, me, opp, bb):
        """Chips each side has in this street, stacks, and the raise count."""
        street = state.phase
        my_st = 0
        opp_st = 0
        pf_raises = 0
        for ev in events:
            if ev["act"] == "raise" and ev["street"] == "preflop":
                pf_raises += 1
        # current street contributions, including blinds preflop
        contrib = {me: 0, opp: 0}
        cur = "preflop"
        for e in state.action_history:
            s = e.get("seat")
            if s not in contrib:
                continue
            ph = e.get("phase", cur)
            if ph != cur:
                cur = ph
                contrib = {me: 0, opp: 0}
            a = e.get("action")
            amt = int(e.get("amount", 0) or 0)
            if a in ("post_small_blind", "post_big_blind"):
                contrib[s] += amt
            elif a == "call":
                contrib[s] += amt
            elif a == "raise":
                contrib[s] = amt
        if cur == street:
            my_st = contrib[me]
            opp_st = contrib[opp]
        opp_stack = self.start_stacks.get(opp, 0)
        opp_raised = False
        for ev in events:
            if ev["who"] == "opp" and ev["act"] == "raise" and ev["street"] == "preflop":
                opp_raised = True
        others = [s for s in range(len(state.opponent_stacks) + 1) if s != me]
        for s, st in zip(others, state.opponent_stacks):
            if s == opp:
                opp_stack = st
        return {
            "my_st": my_st,
            "opp_st": opp_st,
            "opp_stack": opp_stack,
            "pf_raises": pf_raises,
            "opp_raised": opp_raised,
            "ip": state.dealer_seat == me,
        }

    # ---- preflop ----------------------------------------------------------------
    def _preflop(self, state, hole, tr, ctx, eff_bb, bb):
        m = self.model
        g = self._g
        P = state.pot
        C = state.to_call
        my_st = ctx["my_st"]
        opp_st = ctx["opp_st"]
        my_stack = state.your_stack
        opp_stack = ctx["opp_stack"]
        is_sb = ctx["ip"]
        n_r = ctx["pf_raises"]
        avail = tr.class_avail()
        hc = class_of(hole[0], hole[1])
        prof = preflop_profile(hc, tr.cw, avail)
        eq_all = prof.all()
        self._last_eq = eq_all
        width = range_width(tr.cw, avail)
        E_me = my_stack + my_st
        E_opp = opp_stack + opp_st
        E = min(E_me, E_opp)
        R = 0.95 if is_sb else 0.80
        if eff_bb > 30:
            R += (eq_all - 0.5) * 0.25
        opp_allin = opp_stack <= 0
        cands = []

        def allin_branch(eq_x, add_from_now):
            # we call an all-in for add_from_now more; pot becomes 2E
            ev, var = lottery([(eq_x, 2 * E - add_from_now), (1 - eq_x, -add_from_now)])
            return ev - g * var

        # When we get re-raised deep, the hand only sometimes ends all-in;
        # otherwise we play a bigger pot with position/realisation as usual.
        p_ai = clamp((40.0 - eff_bb) / 30.0, 0.3, 1.0)

        def reraised_branch(eq_x, bet_to, sunk):
            """Value (relative to folding now) if they re-raise our bet_to."""
            rr_to = min(E, 3.0 * bet_to)
            v_pot = eq_x * R * (2 * rr_to) - (rr_to - sunk)
            v = p_ai * allin_branch(eq_x, E - sunk) + (1.0 - p_ai) * v_pot
            return v

        if C > 0:
            cands.append((0.0, "fold", 0, "fold", 0.0))
            call_amt = min(C, my_stack)
            excess = C - call_amt
            pot_after = P - excess + call_amt
            allin_call = call_amt >= my_stack or opp_allin
            if allin_call:
                ev, var = lottery([(eq_all, pot_after - call_amt), (1 - eq_all, -call_amt)])
            elif n_r == 0:
                # SB limp: BB may raise behind (treated as all-in pressure)
                fr = m.band_freqs("pf0_bb")
                p_raise = fr.get("raise", 0.0)
                eq_chk = clamp(prof.band(0.0, 1.0 - p_raise) * R, 0.0, 1.0)
                eq_r = prof.top(max(p_raise, 0.02))
                v_raised = max(-call_amt, reraised_branch(eq_r, opp_st + 3 * bb, my_st))
                ev, var = lottery([
                    ((1 - p_raise) * eq_chk, pot_after - call_amt),
                    ((1 - p_raise) * (1 - eq_chk), -call_amt),
                    (p_raise, v_raised),
                ])
            else:
                eqR = clamp(eq_all * R, 0.0, 1.0)
                ev, var = lottery([(eqR, pot_after - call_amt), (1 - eqR, -call_amt)])
            cands.append((ev, "call", 0, "call", var))
        else:
            eqR = clamp(eq_all * R, 0.0, 1.0)
            ev, var = lottery([(eqR, P), (1 - eqR, 0.0)])
            cands.append((ev, "check", 0, "check", var))

        can_raise = "raise" in (state.valid_actions or []) and not opp_allin
        if not can_raise:
            return self._pick(cands, P, state)
        sizes = []
        cur_bet = max(my_st, opp_st)
        if n_r == 0 and is_sb:
            if eff_bb > 25:
                sizes = [2.5 * bb]
            elif eff_bb > 14:
                sizes = [2.1 * bb]
            elif eff_bb > 9:
                sizes = [2.0 * bb]
        elif n_r == 0:  # BB vs limp
            if eff_bb > 16:
                sizes = [4.0 * bb]
        elif n_r == 1:
            if eff_bb > 28:
                sizes = [cur_bet * (3.0 if is_sb else 3.5)]
        elif n_r == 2:
            if eff_bb > 60:
                sizes = [cur_bet * 2.3]
        sizes = [s for s in sizes if s < 0.42 * E_me]
        node = self._pf_response_node(n_r, is_sb)
        for X in sizes:
            X = int(X)
            if X < state.min_raise:
                X = state.min_raise
            if X >= state.max_raise:
                continue
            add = X - my_st
            f = m.band_freqs(node)
            pf_ = f.get("fold", 0.3)
            pr_ = f.get("raise", 0.1)
            pc_ = max(0.0, 1.0 - pf_ - pr_)
            eq_c = prof.band(pf_, 1.0 - pr_) if pc_ > 0.01 else eq_all
            eq_rr = prof.top(max(pr_, 0.02))
            opp_add = X - opp_st
            pot_c = P + add + opp_add
            eqR = clamp(eq_c * (R + 0.03), 0.0, 1.0)
            v_r = max(-add, reraised_branch(eq_rr, X, my_st))
            ev, var = lottery([
                (pf_, P),
                (pc_ * eqR, pot_c - add),
                (pc_ * (1 - eqR), -add),
                (pr_, v_r),
            ])
            cands.append((ev, "raise", X, "raise%.1fbb" % (X / float(bb)), var))
        # all-in
        X = state.max_raise
        add = X - my_st
        q = m.allin_call(eff_bb, width)
        eq_c = prof.top(max(q, 0.01))
        opp_add = min(E_opp, X) - opp_st
        refund = max(0, X - E_opp)
        pot_c = P + add + opp_add - refund
        net_add = add - refund
        ev, var = lottery([
            (1 - q, P),
            (q * eq_c, pot_c - net_add),
            (q * (1 - eq_c), -net_add),
        ])
        cands.append((ev, "raise", X, "shove", var))
        return self._pick(cands, P, state)

    @staticmethod
    def _pf_response_node(n_r, is_sb):
        if n_r == 0:
            return "pf1_bb" if is_sb else "pf1_sb"
        return "pf2"

    # ---- postflop ---------------------------------------------------------------
    def _postflop(self, state, hole, board, tr, ctx, bb, t0):
        m = self.model
        g = self._g
        tr._sync_board(board)
        street = STREET_NUM.get(state.phase, 1)
        budget = 0.9 if street < 3 else 0.0
        deadline = t0 + budget
        prof = postflop_profile(hole, board, tr, deadline, self.rng)
        eq_all = prof.all()
        self._last_eq = eq_all
        P = state.pot
        C = state.to_call
        my_st = ctx["my_st"]
        opp_st = ctx["opp_st"]
        my_stack = state.your_stack
        opp_stack = ctx["opp_stack"]
        ip = ctx["ip"]
        if street == 3:
            R = 1.0
        elif street == 2:
            R = 1.0 if ip else 0.94
        else:
            R = 0.98 if ip else 0.9
        if street < 3:
            R += (eq_all - 0.5) * 0.15
        cands = []
        opp_allin = opp_stack <= 0
        can_raise = "raise" in (state.valid_actions or []) and not opp_allin
        st_key = str(street)
        Eb = min(my_stack + my_st, opp_stack + opp_st)  # chips each can still put in this street
        dead = P - my_st - opp_st  # pot from earlier streets

        def allin_branch(eq_x, add_from_now):
            ev, var = lottery([(eq_x, dead + 2 * Eb - add_from_now), (1 - eq_x, -add_from_now)])
            return ev - g * var

        if C > 0:
            cands.append((0.0, "fold", 0, "fold", 0.0))
            call_amt = min(C, my_stack)
            excess = C - call_amt
            pot_after = P - excess + call_amt
            allin_call = call_amt >= my_stack or opp_allin
            eqR = clamp(eq_all * (1.0 if allin_call else R), 0.0, 1.0)
            ev, var = lottery([(eqR, pot_after - call_amt), (1 - eqR, -call_amt)])
            cands.append((ev, "call", 0, "call", var))
            if can_raise:
                cur_bet = opp_st
                base_pot = P + (cur_bet - my_st)
                sizes = [cur_bet + 0.8 * base_pot, cur_bet + 1.2 * base_pot, state.max_raise]
                f = m.band_freqs("r" + st_key)
                for X in sizes:
                    X = int(X)
                    allin = X >= state.max_raise
                    if allin:
                        X = state.max_raise
                    elif X < state.min_raise:
                        X = state.min_raise
                    if X >= 0.7 * (my_stack + my_st) and not allin:
                        continue
                    add = X - my_st
                    opp_need = min(X, opp_stack + opp_st) - opp_st
                    shut = allin or opp_need >= opp_stack
                    pf_ = f.get("fold", 0.3)
                    pr_ = 0.0 if shut else f.get("raise", 0.1)
                    pc_ = max(0.0, 1.0 - pf_ - pr_)
                    eq_c = prof.band(pf_, 1.0 - pr_) if pc_ > 0.01 else eq_all
                    eq_rr = prof.top(max(pr_, 0.02))
                    refund = max(0, X - (opp_stack + opp_st))
                    net_add = add - refund
                    pot_c = P + add + opp_need - refund
                    eqR = clamp(eq_c * (1.0 if shut else R), 0.0, 1.0)
                    v_r = max(-add, allin_branch(eq_rr, Eb - my_st))
                    ev, var = lottery([
                        (pf_, P),
                        (pc_ * eqR, pot_c - net_add),
                        (pc_ * (1 - eqR), -net_add),
                        (pr_, v_r),
                    ])
                    cands.append((ev, "raise", X, "raise" if not allin else "jam", var))
        else:
            eqR = clamp(eq_all * R, 0.0, 1.0)
            ev, var = lottery([(eqR, P), (1 - eqR, 0.0)])
            cands.append((ev, "check", 0, "check", var))
            if can_raise:
                eff_stack = min(my_stack, opp_stack)
                sizes = [int(P * fr) for fr in (0.33, 0.55, 0.8, 1.15)]
                sizes.append(eff_stack)
                fr_node = m.band_freqs("f" + st_key)
                seen = set()
                for b in sizes:
                    if b <= 0:
                        continue
                    allin = b >= 0.6 * eff_stack
                    if allin:
                        b = eff_stack
                    X = my_st + b
                    if X < state.min_raise and not allin:
                        X = state.min_raise
                        b = X - my_st
                    if allin:
                        X = state.max_raise if my_stack <= opp_stack else my_st + opp_stack
                        b = min(my_stack, opp_stack)
                    if X in seen:
                        continue
                    seen.add(X)
                    s = b / float(max(1, P))
                    pf_ = m.fold_prob(s, street)
                    if allin:
                        pr_ = 0.0
                    else:
                        pr_ = min(fr_node.get("raise", 0.1), 0.6) * (1.0 - pf_) / max(0.05, 1.0 - fr_node.get("fold", 0.4))
                        pr_ = clamp(pr_, 0.0, max(0.0, 1.0 - pf_))
                    pc_ = max(0.0, 1.0 - pf_ - pr_)
                    eq_c = prof.band(pf_, 1.0 - pr_) if pc_ > 0.01 else eq_all
                    eq_rr = prof.top(max(pr_, 0.02))
                    eqR = clamp(eq_c * (1.0 if allin else R + 0.03), 0.0, 1.0)
                    v_r = max(-b, allin_branch(eq_rr, Eb - my_st))
                    ev, var = lottery([
                        (pf_, P),
                        (pc_ * eqR, P + b),
                        (pc_ * (1 - eqR), -b),
                        (pr_, v_r),
                    ])
                    cands.append((ev, "raise", X, ("bet%.2f" % s) if not allin else "jam", var))
        return self._pick(cands, P, state)

    # ---- choice -----------------------------------------------------------------
    def _pick(self, cands, P, state):
        # Risk adjustment: in a winner-take-all match against weaker bots we
        # would rather keep a steady edge than flip for big pots, so each
        # option pays a penalty proportional to its outcome variance relative
        # to the chips in play (quadratic utility).
        g = self._g
        cands = [(c[0] - g * c[4], c[1], c[2], c[3], c[4], c[0]) for c in cands]
        cands.sort(key=lambda t: -t[0])
        best = cands[0]
        # Mix between near-equal options so we are harder to read.
        if len(cands) > 1:
            second = cands[1]
            gap = best[0] - second[0]
            if gap < 0.03 * max(P, 1) and second[1] != "fold" and best[1] != "fold":
                if self.rng.random() < 0.3:
                    best = second
        if LOG:
            try:
                print(
                    "DECIDE h%d %s %s|%s eq=%.2f pot=%d call=%d -> %s (%s)"
                    % (
                        self.hand_no,
                        state.phase,
                        "".join(str(c) for c in state.hole_cards),
                        "".join(str(c) for c in state.board),
                        self._last_eq,
                        state.pot,
                        state.to_call,
                        best[3],
                        " ".join("%s:%.0f" % (c[3], c[0]) for c in cands[:4]),
                    ),
                    file=sys.stderr,
                )
            except Exception:
                pass
        kind = best[1]
        if kind == "fold":
            return Action.fold()
        if kind == "check":
            return Action.check()
        if kind == "call":
            return Action.call()
        return Action.raise_to(int(best[2]))

    # ---- multiway fallback (seasons are heads-up; this only keeps 6-max sane) ----
    def _multiway(self, state, hole, board):
        n_opp = max(1, sum(1 for s in state.opponent_stacks if s > 0))
        deadline = time.perf_counter() + 0.4
        dead = set(hole) | set(board)
        deck = [c for c in range(52) if c not in dead]
        wins = 0.0
        n = 0
        rng = self.rng
        while n < 3000 and time.perf_counter() < deadline:
            n += 1
            d = rng.sample(deck, 2 * n_opp + 5 - len(board))
            full = board + d[2 * n_opp:]
            hs = evaluate(hole + full)
            best_o = max(evaluate(d[2 * i:2 * i + 2] + full) for i in range(n_opp))
            wins += 1.0 if hs > best_o else (0.5 if hs == best_o else 0.0)
        eq = wins / max(1, n)
        P = state.pot
        if not board:
            top = 1.0 - PF_PCT[class_of(hole[0], hole[1])]
            va0 = state.valid_actions or []
            if top <= 0.04 and "raise" in va0:
                return Action.raise_to(max(state.min_raise, state.to_call * 3 + P))
            if top <= 0.15 and "call" in va0 and state.to_call <= 0.08 * max(1, state.your_stack):
                return Action.call()
        C = state.to_call
        va = state.valid_actions or []
        if "raise" in va and eq > 0.6 + 0.05 * n_opp:
            return Action.raise_to(state.min_raise + int(0.6 * P))
        if C == 0:
            return Action.check()
        if eq * (P + C) > C * 1.1:
            return Action.call()
        return Action.fold()


def main():
    url = os.environ.get("CHIPZEN_WS_URL") or (sys.argv[1] if len(sys.argv) > 1 else None)
    if not url:
        print("error: CHIPZEN_WS_URL not set and no URL passed on the command line", file=sys.stderr)
        sys.exit(1)
    _load_tables()
    asyncio.run(
        run_bot(
            url,
            MyBot(),
            token=os.environ.get("CHIPZEN_TOKEN"),
            ticket=os.environ.get("CHIPZEN_TICKET"),
        )
    )


if __name__ == "__main__":
    main()
