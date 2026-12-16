#!/usr/bin/env python3
"""把杠的 V 拆成四项，按「杠前向听」分档。

    python tools/check/probe_kan_v_parts.py 300

## 为什么需要它

`probe_kan_by_shanten.py` 只给杠率和总分。2026-12-09 遇到一个看不动的现象：
暗杠把 `KAN_DRAW_BY_SHANTEN[3]` 从 0.1 砍到 0.04（岭上项 0.08 → 0.032），
**杠前 3 向听的杠率反而从 18% 涨到 21%**。盲调没法继续，得先看这一档的 V
是谁在撑着。

## 三项 + 一个惩罚

杠是 `route_free=True`，所以没有 `route_cost`。V 的构成是：

    V = d_speed + d_points/1000 + d_safety − defend_penalty × level

四项各自是独立来源：`d_speed` 里含 `kan_draw_bonus × 表[杠后向听]`，
`d_points` 是点数（潜力项 + 杠宝牌 × `2p−1`），`d_safety` 是安牌容量差
（暗杠掉 4 张、加杠掉 1 张），`penalty` 是守备档位。

## 两列向听

**`杠前向听`** 是这一行分组用的；**`杠后向听`** 才是查 `kan_draw_by_shanten`
用的下标。两者可以不同（暗杠把手牌从 3n+2 变成 3n+1，向听会动），所以两个都印。
"""
from __future__ import annotations

import os
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from seeds import seeds as seed_list  # noqa: E402  （步长 37，别改回连续种子）


def _speed_parts(sb: int, sa: int, eb: int, ea: int) -> tuple[float, float]:
    """复算杠的 `d_speed` 两项，返回 `(向听档, 待牌枚数)`。

    **2026-12-09 之后杠不再走 `meld.speed_gain`**（那是吃碰口径），改走
    `meld.kan_speed_gain` + 一个只在听牌时成立的待牌枚数项。所以这里：

    - 向听档**恒 0**：杠不改向听，`SPEED_BY_SHANTEN` 在这条路上从不触发。
      留这一列是为了让「它确实是 0」这件事在表里看得见，防止以后再有人
      以为是进张项在拖。
    - 待牌枚数只在 `sa <= 0` 时存在。`sa > 0` 时**不进张也不算**——两边基数
      不同（13 张 vs 10 张），那个差在杠上是假象。

    第三项（岭上）仍由 `d_speed − 这两项` 反推。
    """
    from mjbot import meld as M

    cfg = M.current()
    if sb < 0 or sa < 0:
        return 0.0, 0.0
    a = 0.0
    for s in range(max(0, sa) + 1, max(0, sb) + 1):
        a += cfg.speed_by_shanten[min(s, len(cfg.speed_by_shanten) - 1)]
    c = 0.0
    if sa <= 0 and eb and ea:
        diff = max(-cfg.eff_diff_cap, min(cfg.eff_diff_cap, ea - eb))
        c = diff * cfg.eff_to_speed * cfg.eff_weight_by_shanten[0]
    return a, c


def _init() -> None:
    from mjbot import act

    stats: Counter = Counter()
    pend: dict = {}
    orig_try = act._kan_try
    orig_sm = act.should_meld
    orig_opt = act._kan_option

    def try_wrapper(state, kind, tile, *a, **kw):
        value, ctx = orig_try(state, kind, tile, *a, **kw)
        pend[(id(state), kind)] = (ctx.shanten_before
                                   if ctx.shanten_before is not None else -1)
        return value, ctx

    def sm_wrapper(v, ctx, cfg=None, level=0.0):
        d = orig_sm(v, ctx, cfg, level)
        #: 只统计杠。`should_meld` 也是吃碰的入口，混在一起会读出互相矛盾的数。
        if ctx.meld_kind in ("ankan", "kakan"):
            s = ctx.shanten_before if ctx.shanten_before is not None else -1
            sa = ctx.shanten_after if ctx.shanten_after is not None else -1
            k = ctx.meld_kind
            #: 全存成「乘以 1000 的整数」，`Counter` 只装得下整数，
            #: 浮点累加会漂。读的时候再除回去。
            stats[f"ds_{k}_s{s}"] += int(round(v.d_speed * 1000))
            stats[f"dp_{k}_s{s}"] += int(round(v.d_points))
            stats[f"dss_{k}_s{s}"] += int(round(v.d_safety * 1000))
            stats[f"sc_{k}_s{s}"] += int(round(d.score * 1000))
            #: V 贴近 0 的计数。**不能存最大值**——`Counter.update` 跨进程合并时
            #: 是相加，最大值会被累加成一堆无意义的数。计数才能正确合并。
            _v = d.score
            if -0.25 < _v <= 0.0:
                stats[f"near_{k}_s{s}"] += 1
            if _v > 0:
                stats[f"pos_{k}_s{s}"] += 1
            stats[f"lv_{k}_s{s}"] += int(round(level * 1000))
            stats[f"sa_{k}_s{s}"] += sa
            stats[f"n_{k}_s{s}"] += 1
            #: d_speed 拆三项：向听档 / 进张（或待牌质量）/ 岭上。
            eb = ctx.eff_before or 0
            ea = ctx.eff_after or 0
            pa, pc = _speed_parts(s, sa, eb, ea)
            stats[f"spa_{k}_s{s}"] += int(round(pa * 1000))
            stats[f"spc_{k}_s{s}"] += int(round(pc * 1000))
            stats[f"spd_{k}_s{s}"] += int(round((v.d_speed - pa - pc) * 1000))
            stats[f"eb_{k}_s{s}"] += eb
            stats[f"ea_{k}_s{s}"] += ea
        return d

    def opt_wrapper(state):
        got = orig_opt(state)

        #: 分母：规则允许的机会。和 `probe_kan.py` 同一个算法。
        me = state.me or 0
        riichi = state.riichi[me] or state.riichi_pending
        counts = state.my_counts()
        kind_opp = None
        if act.wall_left(state) > 0:
            if not riichi and any(m["kind"] == "pon" and counts[m["tiles"][0]] > 0
                                  for m in state.melds[me]):
                kind_opp = "kakan"
            elif any(c == 4 and (not riichi or act._ankan_keeps_waits(state, t))
                     for t, c in enumerate(counts)):
                kind_opp = "ankan"

        if kind_opp is not None:
            s = pend.get((id(state), kind_opp), -1)
            stats[f"{kind_opp}_opp_s{s}"] += 1
            if got is not None:
                stats[f"{kind_opp}_done_s{s}"] += 1

        pend.clear()
        act._KAN_SHANTEN_PROBE = stats
        return got

    act._kan_option = opt_wrapper
    act._kan_try = try_wrapper
    act.should_meld = sm_wrapper


def _avg(c: Counter, key: str, n: int, scale: float = 1.0) -> str:
    if not n:
        return "—"
    return f"{c.get(key, 0) / scale / n:+.3f}"


def work(seed: int) -> Counter:
    import run_env
    from mjbot import act

    act._KAN_SHANTEN_PROBE = Counter()
    run_env.play_one(seed)
    return Counter(act._KAN_SHANTEN_PROBE)


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    seeds = seed_list(n)
    workers = min(12, n, os.cpu_count() or 1)
    print(f"{n} 场，{workers} 进程\n")

    tot: Counter = Counter()
    with ProcessPoolExecutor(max_workers=workers, initializer=_init) as ex:
        for c in ex.map(work, seeds):
            tot.update(c)

    for kind, label in (("ankan", "暗杠"), ("kakan", "加杠")):
        print(f"## {label}\n")
        print("| 杠前向听 | 机会 | 真杠 | 杠率 | d_speed | d_points/1000 | "
              "d_safety | penalty | 合计 V | V>0 | −0.25<V≤0 | 杠后向听 |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for s in range(-1, 7):
            opp = tot.get(f"{kind}_opp_s{s}", 0)
            if not opp:
                continue
            done = tot.get(f"{kind}_done_s{s}", 0)
            k_ = tot.get(f"n_{kind}_s{s}", 0) or 1
            bar = f"{done / opp:.0%}" if opp else "—"
            print(f"| {s} | {opp} | {done} | {bar} | "
                  f"{_avg(tot, f'ds_{kind}_s{s}', k_, 1000)} | "
                  f"{_avg(tot, f'dp_{kind}_s{s}', k_, 1000)} | "
                  f"{_avg(tot, f'dss_{kind}_s{s}', k_, 1000)} | "
                  f"{_avg(tot, f'lv_{kind}_s{s}', k_, 1000 / 0.55)} | "
                  f"{_avg(tot, f'sc_{kind}_s{s}', k_, 1000)} | "
                  f"{tot.get(f'pos_{kind}_s{s}', 0)} | "
                  f"{tot.get(f'near_{kind}_s{s}', 0)} | "
                  f"{tot.get(f'sa_{kind}_s{s}', 0) / k_:.2f} |")
        print()
        print("| 杠前向听 | 机会 | 真杠 | 杠率 | 向听档 | 待牌枚数 | 岭上 | "
              "d_speed | eff_before | eff_after | diff |")
        print("|---|---|---|---|---|---|---|---|---|---|---|")
        for s in range(-1, 7):
            opp = tot.get(f"{kind}_opp_s{s}", 0)
            if not opp:
                continue
            done = tot.get(f"{kind}_done_s{s}", 0)
            k_ = tot.get(f"n_{kind}_s{s}", 0) or 1
            bar = f"{done / opp:.0%}" if opp else "—"
            eb = tot.get(f"eb_{kind}_s{s}", 0) / k_
            ea = tot.get(f"ea_{kind}_s{s}", 0) / k_
            print(f"| {s} | {opp} | {done} | {bar} | "
                  f"{_avg(tot, f'spa_{kind}_s{s}', k_, 1000)} | "
                  f"{_avg(tot, f'spc_{kind}_s{s}', k_, 1000)} | "
                  f"{_avg(tot, f'spd_{kind}_s{s}', k_, 1000)} | "
                  f"{_avg(tot, f'ds_{kind}_s{s}', k_, 1000)} | "
                  f"{eb:.1f} | {ea:.1f} | {ea - eb:+.1f} |")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
