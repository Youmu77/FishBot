"""鸣牌门槛标定：bot 想鸣的位置，人类鸣了没有。

    python tune_meld.py            跑 200 份，打报告
    python tune_meld.py --text     写成 tune-meld.md

## 为什么要单独一个脚本

`tune_executor.py` 管的是「打哪张」，这个管「要不要鸣」。两件事的决策点不同：
打牌是每次自己摸牌，鸣牌是每次别人打牌。分开算，报告才读得清。

## 这个脚本的能量边界

它只能回答「**在什么局面下人类会鸣**」，不能回答「鸣了之后赢没赢」——
后者要真跑对局。所以下面给出的门槛是**行为门槛**，不是**收益门槛**。
"""

from __future__ import annotations

import sys
from pathlib import Path

#: 让 `python tools/tune/tune_meld.py` 和 `python -m tools.tune.tune_meld` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import glob
import json
import os
import sys
from collections import Counter

from mjbot.act import decide
from mjbot.mjai import normalize_reach, trigger_of
from mjbot.paths import CORPUS_MJAI, REPORTS, ensure_artifacts, mjai_corpus
from mjbot.shape import shanten
from mjbot.state import GameState
from mjbot.tiles import NAME_TO_ID, counts_of


#: 人类做的、算「鸣了」的动作
MELD = ("pon", "chi", "daiminkan")


def meld_after(state, tile: int, target: int) -> int | None:
    """如果鸣这张，鸣完之后几向听。鸣不了返回 None。

    和 `act._try_meld` 用的是同一套算法（碰优先、吃只能吃上家），
    但这里不求「值不值得」，只求「会到几向听」——因为现在的判据只问
    「降没降」，而数据要看「降到几」。
    """
    me = state.me or 0
    need = state.need
    if need <= 1:
        return None
    counts = state.my_counts()
    best = None

    if counts[tile] >= 2:
        c2 = list(counts)
        c2[tile] -= 2
        best = shanten(c2, need - 1)

    if tile < 27 and target == (me - 1) % 4:
        start = tile - tile % 9
        for lo, hi in ((tile - 2, tile - 1), (tile - 1, tile + 1),
                       (tile + 1, tile + 2)):
            if lo < start or hi >= start + 9:
                continue
            if counts[lo] and counts[hi]:
                c2 = list(counts)
                c2[lo] -= 1
                c2[hi] -= 1
                s = shanten(c2, need - 1)
                if best is None or s < best:
                    best = s
    return best


def walk(events: list[dict], me: int, s: dict) -> None:
    events = normalize_reach(events, me)
    st = GameState()
    st.me = me
    batch: list[dict] = []
    pend = None

    for ev in events:
        t = ev.get("type")
        actor = ev.get("actor")

        # ── 回填上一个「别人打牌」处人类的决定 ──
        if pend is not None:
            hum = "hora" if t == "hora" and actor == me else (
                "meld" if t in MELD and actor == me else "none")
            s["matrix"][(pend["bot"], hum)] += 1
            s["n"] += 1
            if hum == "meld":
                s["hum_meld_shanten"][pend["shanten"]] += 1
                s["hum_meld_turn"][min(pend["turn"] // 3, 5)] += 1
                s["hum_ba"][(pend["shanten"], pend["after"])] += 1
                s["hum_open"][pend["open"]] += 1
            if pend["bot"] == "meld" and hum == "none":
                s["bot_only_shanten"][pend["shanten"]] += 1
                s["bot_only_turn"][min(pend["turn"] // 3, 5)] += 1
                s["bot_only_ba"][(pend["shanten"], pend["after"])] += 1
                s["bot_only_open"][pend["open"]] += 1
            if pend["bot"] == "meld" and hum == "meld":
                s["both_open"][pend["open"]] += 1
            if pend["bot"] == "meld" and hum == "meld":
                s["both_shanten"][pend["shanten"]] += 1
            if hum == "hora":
                s["hum_hora"] += 1
            if pend["bot"] == "hora":
                s["bot_hora"] += 1
            pend = None

        if t == "start_game" and "id" in ev:
            st.me = me = int(ev["id"])
        st.apply(ev)
        batch.append(ev)

        kind = trigger_of(ev, me)
        if kind is None:
            continue
        try:
            action = decide(st, batch)
        except Exception:                                  # noqa: BLE001
            batch = []
            continue
        at = action.get("type", "none")
        if kind == "opp_discard":
            bot = "hora" if at == "hora" else ("meld" if at in MELD else "none")
            counts = st.my_counts()
            before = shanten(counts, st.need)
            tile = NAME_TO_ID.get(ev.get("pai"))
            after = meld_after(st, tile, actor) if tile is not None else None
            pend = {
                "bot": bot,
                "shanten": before,
                "after": after,
                "turn": st.turn,
                "open": bool(st.melds[st.me]),
            }
        batch = []


def main() -> int:
    argv = sys.argv[1:]
    write = "--text" in argv
    files = mjai_corpus()
    if not files:
        print(f"{CORPUS_MJAI} 里没有牌谱")
        return 2

    s = {
        "n": 0,
        "matrix": Counter(),
        "hum_hora": 0, "bot_hora": 0,
        "hum_meld_shanten": Counter(), "bot_only_shanten": Counter(),
        "both_shanten": Counter(),
        "hum_meld_turn": Counter(), "bot_only_turn": Counter(),
        "hum_ba": Counter(), "bot_only_ba": Counter(),
        "hum_open": Counter(), "bot_only_open": Counter(), "both_open": Counter(),
    }
    for path in files:
        events = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
        walk(events, 0, s)

    out: list[str] = []
    add = out.append
    n = max(s["n"], 1)
    add("# 鸣牌门槛标定")
    add("")
    add(f"「别人打了一张牌」的位置 **{s['n']}** 个（{len(files)} 份牌谱，0 号座位）。")
    add("")
    add("## 混淆矩阵")
    add("")
    add("| | 人类鸣 | 人类和 | 人类过 |")
    add("|---|---|---|---|")
    for b, name in (("meld", "bot 想鸣"), ("hora", "bot 想和"), ("none", "bot 想过")):
        add(f"| **{name}** | {s['matrix'][(b, 'meld')]} | "
            f"{s['matrix'][(b, 'hora')]} | {s['matrix'][(b, 'none')]} |")
    add("")

    bot_meld = sum(v for (b, h), v in s["matrix"].items() if b == "meld")
    hum_meld = sum(v for (b, h), v in s["matrix"].items() if h == "meld")
    add(f"bot 想鸣 **{bot_meld}** 次，人类鸣 **{hum_meld}** 次。")
    if hum_meld:
        add(f"漏报率（人类鸣了 bot 没鸣）："
            f"{s['matrix'][('none', 'meld')] / hum_meld * 100:.1f}%")
    if bot_meld:
        add(f"误报率（bot 想鸣人类没鸣）："
            f"{(bot_meld - s['matrix'][('meld', 'meld')]) / bot_meld * 100:.1f}%")
    add("")
    add(f"荣和：bot 想和 {s['bot_hora']} 次，人类和了 {s['hum_hora']} 次。")
    add("")

    add("## 人类鸣牌时，自己的向听数")
    add("")
    add("| 向听 | 人类鸣 | bot 想鸣但人类过 | 两边都想动 |")
    add("|---|---|---|---|")
    keys = sorted(set(s["hum_meld_shanten"]) | set(s["bot_only_shanten"])
                  | set(s["both_shanten"]))
    for k in keys:
        add(f"| {k} | {s['hum_meld_shanten'][k]} | {s['bot_only_shanten'][k]} | "
            f"{s['both_shanten'][k]} |")
    add("")

    add("## 按巡目分组")
    add("")
    add("| 巡目段 | 人类鸣 | bot 想鸣但人类过 |")
    add("|---|---|---|")
    for k in sorted(set(s["hum_meld_turn"]) | set(s["bot_only_turn"])):
        lo, hi = k * 3 + 1, (k + 1) * 3
        add(f"| 第 {lo}-{hi} 巡 | {s['hum_meld_turn'][k]} | {s['bot_only_turn'][k]} |")
    add("")

    add("## 鸣之前几向听 → 鸣之后几向听")
    add("")
    add("这一格是判据的核心。现在的条件是「after < before」——只问降没降，没问降到几。")
    add("")
    add("| 之前 → 之后 | 人类鸣 | bot 想鸣但人类过 | 人类在这一格的选择率 |")
    add("|---|---|---|---|")
    keys2 = sorted(set(s["hum_ba"]) | set(s["bot_only_ba"]),
                   key=lambda k: (k[0], k[1] if k[1] is not None else 99))
    for k in keys2:
        h = s["hum_ba"][k]
        b = s["bot_only_ba"][k]
        rate = h / (h + b) * 100 if (h + b) else 0
        after = "鸣不了" if k[1] is None else str(k[1])
        add(f"| {k[0]} → {after} | {h} | {b} | {rate:.0f}% |")
    add("")

    add("## 门清 vs 已副露")
    add("")
    add("设计稿第五节那条 `route_cost`：第一次鸣牌最贵（门清资本一次性花掉），之后递减。")
    add("如果数据支持，已副露时人类该更容易再鸣。")
    add("")
    add("| | 人类鸣 | bot 想鸣但人类过 | 两边都想动 | 人类选择率 |")
    add("|---|---|---|---|---|")
    for k, name in ((False, "门清"), (True, "已副露")):
        h = s["hum_open"][k]
        b = s["bot_only_open"][k]
        both = s["both_open"][k]
        rate = h / (h + b + both) * 100 if (h + b + both) else 0
        add(f"| {name} | {h} | {b} | {both} | {rate:.0f}% |")
    add("")

    text = "\n".join(out) + "\n"
    if write:
        ensure_artifacts()
        with open(REPORTS / "tune-meld.md", "w", encoding="utf-8") as f:
            f.write(text)
        print(f"written -> {REPORTS / 'tune-meld.md'}")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
