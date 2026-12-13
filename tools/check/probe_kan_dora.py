# -*- coding: utf-8 -*-
"""杠的 V 里有没有「这张牌是宝牌 / 是赤」的一席之地。

做法：只改「宝牌指示牌」和「赤五标记」，其余全不动，比较 `_kan_try` 的
三个分量。三个分量逐位相同，就说明判断层对宝牌完全无感。

**为什么无感是对的**：杠不改变宝牌张数。四张宝的暗杠和了还是数 4 张宝，
赤五杠进去仍是赤，所以打点这一侧没有可损失的、也没有可拿到的东西。
这个结论只说明「不是漏做」，不说明「不该做」——后者的依据在
`probe_kan_shanten3.py` 的宝牌分桶里（那里样本不够，见开发记录 0.9.69）。

    python tools/check/probe_kan_dora.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot import act                                          # noqa: E402
from mjbot.state import GameState                              # noqa: E402


def mk(hand, melds=None, dora=None, my_red=0, red_kinds=()):
    s = GameState()
    s.me = 0
    s.hand = list(hand)
    s.melds[0] = [dict(m) for m in (melds or [])]
    s.dora_markers = list(dora or [])
    s.my_red = my_red
    s.red_kinds = set(red_kinds)
    s.hand_red_kinds = set(red_kinds)
    s.turn = 6
    return s


def v(s, kind, tile):
    val, ctx = act._kan_try(s, kind, tile, 0.0)
    return (round(val.d_speed, 6), round(val.d_points, 6),
            round(val.d_safety, 6), ctx.dora)


#: 暗杠：手里四张 5m。**四张五里必有一张是赤**，所以这是一手真实存在的牌。
ANKAN = [4, 4, 4, 4, 0, 1, 2, 10, 11, 19, 20, 27, 27]

print("== 暗杠 5m：改宝牌指示牌 ==")
ref = None
for label, dora in [("无指示牌", []),
                    ("指 3m→宝 4m（5m 是宝）", [3]),
                    ("指 4m→宝 5m（6m 是宝）", [4]),
                    ("指 4m 重复（双宝的是 6m）", [4, 4]),
                    ("指 1z→宝 2z", [31])]:
    got = v(mk(ANKAN, dora=dora), "ankan", 4)
    if ref is None:
        ref = got
    print(f"  {label:<26} {got}  {'同' if got == ref else '**不同**'}")

print("\n== 暗杠 5m：改赤五标记 ==")
ref = None
for label, kw in [("my_red=0 red_kinds={}", {}),
                  ("my_red=1 red_kinds={4}", {"my_red": 1, "red_kinds": {4}}),
                  ("my_red=1 red_kinds={13}", {"my_red": 1, "red_kinds": {13}})]:
    got = v(mk(ANKAN, **kw), "ankan", 4)
    if ref is None:
        ref = got
    print(f"  {label:<26} {got}  {'同' if got == ref else '**不同**'}")

#: 加杠：碰了 5m，手里一张 5m
MELD = [{"kind": "pon", "tiles": [4, 4, 4], "open": True}]
KAKAN = [4, 0, 1, 2, 10, 11, 19, 20, 27, 27]

print("\n== 加杠 5m：改宝牌指示牌 ==")
ref = None
for label, dora in [("无", []), ("5m 是宝", [3]), ("双宝", [3, 3])]:
    got = v(mk(KAKAN, melds=MELD, dora=dora), "kakan", 4)
    if ref is None:
        ref = got
    print(f"  {label:<26} {got}  {'同' if got == ref else '**不同**'}")

print("\n== 加杠 5m：改赤五标记 ==")
ref = None
for label, kw in [("全 0", {}),
                  ("手里是赤", {"my_red": 1, "red_kinds": {4}})]:
    got = v(mk(KAKAN, melds=MELD, **kw), "kakan", 4)
    if ref is None:
        ref = got
    print(f"  {label:<26} {got}  {'同' if got == ref else '**不同**'}")

#: ── 动作层：发出去的牌名 ─────────────────────────────────────
print("\n== 动作层：手里四张 5m 含赤，暗杠 / 加杠发出去的是什么 ==")
_s = mk(ANKAN, my_red=1, red_kinds={4})
print("  ankan ->", act._kan_action("ankan", 4, 0, _s))
print("  kakan ->", act._kan_action("kakan", 4, 0, _s))
print("  dahai 对照 ->", {"type": "dahai", "actor": 0,
                          "pai": act._pai_name(4, True)})
