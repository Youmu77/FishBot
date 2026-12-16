# -*- coding: utf-8 -*-
"""探针：`yaku_value` 在鸣牌 `d_points` 里到底贡献多少。

`_meld_yaku_gain` 有两条来源：

- **鸣完听牌**（`after <= 0`）：`_yaku_after_tenpai` 枚举和牌张算准番数，**不用**
  `yaku_value`；
- **鸣完没听牌**（`after > 0`）：才算 `yaku_value` 的前后差 ÷ need，乘
  `potential_pts_per_point`。

所以「`yaku_value` 有没有贡献」等价于「`after > 0` 那一档在鸣牌决策里占多重」。
这个探针把两块分开记，并换算成 V 的单位比占比。

    python tools/check/probe_meld_yaku_points.py 6
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import mjbot.act as A                                             # noqa: E402
import mjbot.meld as M                                            # noqa: E402

STATS = {"n": 0, "tenpai": 0, "potential": 0,
         "pts_tenpai": [], "pts_potential": [],
         "d_pts": [], "d_speed": [], "v": []}

_orig_gain = A._meld_yaku_gain
_orig_value = A._meld_value
_pending = []


def _gain(t, kind, win_tile, after_counts, discard, after, consumed):
    has_yaku, pts, yaku_prog = _orig_gain(t, kind, win_tile, after_counts,
                                          discard, after, consumed)
    _pending.append((after, pts))
    return has_yaku, pts, yaku_prog


def _value(t, kind, win_tile, after_counts, discard, after, eff, consumed):
    mv, has_yaku, yaku_prog = _orig_value(t, kind, win_tile, after_counts,
                                          discard, after, eff, consumed)
    after_g, pts = _pending.pop() if _pending else (None, 0.0)
    STATS["n"] += 1
    if after is not None and after <= 0:
        STATS["tenpai"] += 1
        STATS["pts_tenpai"].append(pts)
    else:
        STATS["potential"] += 1
        STATS["pts_potential"].append(pts)
    STATS["d_pts"].append(mv.d_points)
    STATS["d_speed"].append(mv.d_speed)
    return mv, has_yaku, yaku_prog


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 6
    sys.path.insert(0, os.path.join(ROOT, "tools", "check"))
    import simple

    A._meld_yaku_gain = _gain
    A._meld_value = _value
    simple._init()
    for seed in range(9700, 9700 + n):
        simple.work(seed)

    cfg = M.current()
    pw = cfg.points_weight
    print("\n" + "=" * 66)
    print("yaku_value 在鸣牌 d_points 里的贡献")
    print("=" * 66)
    print(f"鸣牌候选点数（每次 _meld_value 一次）  {STATS['n']}")
    if not STATS["n"]:
        return 0
    tp, pp = STATS["tenpai"], STATS["potential"]
    print(f"  鸣完听牌（走番数，不用 yaku_value）  {tp}  ({tp / STATS['n'] * 100:.1f}%)")
    print(f"  鸣完没听牌（走 yaku_value 潜力分）   {pp}  ({pp / STATS['n'] * 100:.1f}%)")

    print(f"\n`potential_pts_per_point` = {cfg.potential_pts_per_point}"
          f"   `points_weight` = {pw}")
    print(f"\n{'':<26} {'均值':>10} {'中位':>10} {'>0 占比':>10}")

    def row(name, xs):
        if not xs:
            print(f"{name:<26} {'—':>10}")
            return
        s = sorted(xs)
        pos = sum(1 for x in xs if x > 0) / len(xs) * 100
        print(f"{name:<26} {_mean(xs):>10.1f} {s[len(s) // 2]:>10.1f} {pos:>9.0f}%")

    row("d_points 全部", STATS["d_pts"])
    row("  其中役种变化块", [p for p in STATS["pts_tenpai"]] +
        [p for p in STATS["pts_potential"]])
    row("  其中潜力分块", STATS["pts_potential"])
    row("  其中听牌番数块", STATS["pts_tenpai"])
    row("d_speed（向听单位）", STATS["d_speed"])

    # 换算成 V 的单位
    print(f"\n折算到 V 的单位（d_points/1000 × points_weight）：")
    pv = [p / 1000.0 * pw for p in STATS["pts_potential"]]
    tv = [p / 1000.0 * pw for p in STATS["pts_tenpai"]]
    dv = [d / 1000.0 * pw for d in STATS["d_pts"]]
    row("  d_points 全部", dv)
    row("  其中潜力分块", pv)
    row("  其中听牌番数块", tv)
    print(f"\n潜力分块占 d_points 的 |均值| 比："
          f"{abs(_mean(pv)) / max(1e-9, abs(_mean(dv))) * 100:.1f}%"
          f"    潜力的正负:"
          f" 正 {sum(1 for p in STATS['pts_potential'] if p > 0)}"
          f" / 负 {sum(1 for p in STATS['pts_potential'] if p < 0)}"
          f" / 零 {sum(1 for p in STATS['pts_potential'] if p == 0)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
