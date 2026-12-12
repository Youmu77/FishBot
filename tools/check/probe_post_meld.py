# -*- coding: utf-8 -*-
"""探针：鸣完打哪张，老路 vs 新路（特征层）分歧率与方向。

在**同一个决策点**上把两条路都算一遍——不是跑两批对局看指标（噪声太大、
而且鸣牌点每局只有 0.4 次，几百场才攒出几十个样本）。

用法：
    python tools/check/probe_post_meld.py 30

一局一条：对 `act._post_meld_choice` 打补丁，开关开着跑（这样 `state_after`
会被 `_meld_accept` 构造出来），补丁里再算一遍老路做对照。

报告三件事：
1. 分歧率（新路选了别的牌）
2. 分歧时新路选中的牌**危险度更高还是更低**（这是接特征层的主要收益）
3. 分歧时新路的向听 / 有效牌是不是更差（更差说明它在拿速度换别的维度）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

import mjbot.act as A                                             # noqa: E402
from mjbot.rule import DEFAULT_WEIGHTS                            # noqa: E402

_orig = A._post_meld_choice
STATS = {"n": 0, "diff": 0, "safer": 0, "riskier": 0, "same_danger": 0,
         "sh_worse": 0, "eff_worse": 0, "eff_better": 0, "rows": []}


def _danger_of(opts, tile):
    for o in opts:
        if o.tile == tile:
            return max(o.danger) if o.danger else 0
    return None


def _patched(after_counts, need_after, seen, banned=(), points_of=None,
             state_after=None, weights=None):
    new = _orig(after_counts, need_after, seen, banned, points_of,
                state_after=state_after, weights=weights)
    if state_after is None:            # 开关没开，没有对照面
        return new
    old = _orig(after_counts, need_after, seen, banned, points_of)
    if new is None or old is None:
        return new
    STATS["n"] += 1
    if new[0] != old[0]:
        STATS["diff"] += 1
        try:
            opts = A.discard_options(state_after)
        except Exception:
            opts = ()
        d_old = _danger_of(opts, old[0])
        d_new = _danger_of(opts, new[0])
        if d_old is not None and d_new is not None:
            if d_new < d_old:
                STATS["safer"] += 1
            elif d_new > d_old:
                STATS["riskier"] += 1
            else:
                STATS["same_danger"] += 1
        if new[1] > old[1]:
            STATS["sh_worse"] += 1
        if new[2] < old[2]:
            STATS["eff_worse"] += 1
        elif new[2] > old[2]:
            STATS["eff_better"] += 1
        if len(STATS["rows"]) < 25:
            STATS["rows"].append(
                (old[0], new[0], old[1], new[1], old[2], new[2],
                 d_old, d_new))
    return new


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
    import baseline                                                   # noqa: E402

    #: **必须单进程。** `baseline.py` 的批量模式开 12 个进程，补丁只打在主进程，
    #: 子进程里 `act._post_meld_choice` 是原版——一个对照点都采不到。
    A._post_meld_choice = _patched
    baseline._init("all", {"post_meld_feat": True})
    for seed in range(9700, 9700 + n):
        baseline.work(seed)

    print("\n" + "=" * 62)
    print("鸣完打哪张：老路 vs 新路（特征层）")
    print("=" * 62)
    if not STATS["n"]:
        print("一个对照点都没采到（开关没生效，或者这批对局没鸣牌）")
        return 0
    d = STATS["diff"]
    print(f"对照点             {STATS['n']}")
    print(f"分歧               {d}  ({d / STATS['n'] * 100:.1f}%)")
    if d:
        print(f"  新路更安全       {STATS['safer']}  ({STATS['safer'] / d * 100:.0f}%)")
        print(f"  新路更危险       {STATS['riskier']}  ({STATS['riskier'] / d * 100:.0f}%)")
        print(f"  危险度相同       {STATS['same_danger']}")
        print(f"  新路向听更差     {STATS['sh_worse']}")
        print(f"  新路有效牌更少   {STATS['eff_worse']}")
        print(f"  新路有效牌更多   {STATS['eff_better']}")
        print("\n前 25 个分歧（老 → 新，向听，有效牌，危险度）：")
        print(f"{'老':>3} {'新':>3}  {'向听':>9}  {'有效牌':>9}  {'危险度':>9}")
        for o, nw, os_, ns, oe, ne, od, nd in STATS["rows"]:
            print(f"{A.name_of(o):>3} {A.name_of(nw):>3}  "
                  f"{os_}→{ns:<5}  {oe}→{ne:<5}  "
                  f"{'?' if od is None else round(od, 2)}→"
                  f"{'?' if nd is None else round(nd, 2)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
