#!/usr/bin/env python3
"""按「杠后向听 × 被杠牌种」量 bot 的杠率，对照人类语料。

    python tools/check/probe_kan_honor.py 300
    python tools/check/probe_kan_honor.py 300 --honor 1.5,0.9,0.5,0.23,0.15

## 为什么单开一个

`probe_kan_v_parts.py` 只按向听分档——那正是问题的形状：`kan_draw_by_shanten`
一张表，**牌种这条信息从来没进过模型**。

人类语料里（`probe_kan_shanten3.py`，16,713 份半庄）这是一条非常干净的交互：

    杠后向听      0      1      2      3      4
    数牌        69.2%  34.5%  12.6%   4.9%   2.5%
    字牌        59.0%  45.7%  29.8%  26.6%  23.3%
    字/数        0.9×   1.3×   2.4×   5.4×   9.3×

数牌随向听暴跌 28 倍、字牌只掉一半。机制是搭子：手牌越远搭子越多，杠掉一张
数牌能一起毁掉的东西越多；字牌不能组顺子，杠掉它不破坏任何东西。

`--honor` 直接写 `kan_honor_by_shanten`（加杠那张一起设成同一组值），所以可以
一趟趟扫，看 bot 的两条曲线能不能压到语料那个形状附近。

## 口径

**手级**，和语料一致：一次「规则允许的杠候选」算一个点。一手有多个候选时
（同时有两种牌能暗杠）跳过——那是极少数，而且分子分母都属于「手」，混着算
会让杠率偏低。分子是 `should_meld` 的 `d.score >= 0`（门槛就是 0）。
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

#: 人类语料那两条曲线（`probe_kan_shanten3.py`，16,713 份）。
#: 键是 `(杠的种类, 牌种下标, 杠后向听)`，牌种下标见 `act._tile_kind_of`。
HUMAN = {
    ("ankan", 0, 0): 67.6, ("ankan", 1, 0): 69.0, ("ankan", 2, 0): 69.9,
    ("ankan", 3, 0): 58.7, ("ankan", 4, 0): 58.0, ("ankan", 5, 0): 62.7,
    ("ankan", 0, 1): 39.1, ("ankan", 1, 1): 37.7, ("ankan", 2, 1): 31.0,
    ("ankan", 3, 1): 45.0, ("ankan", 4, 1): 47.4, ("ankan", 5, 1): 44.1,
    ("ankan", 0, 2): 19.6, ("ankan", 1, 2): 14.5, ("ankan", 2, 2): 8.8,
    ("ankan", 3, 2): 29.9, ("ankan", 4, 2): 31.8, ("ankan", 5, 2): 25.2,
    ("ankan", 0, 3): 11.0, ("ankan", 1, 3): 6.9, ("ankan", 2, 3): 1.7,
    ("ankan", 3, 3): 26.1, ("ankan", 4, 3): 31.8, ("ankan", 5, 3): 19.9,
    ("ankan", 0, 4): 5.9, ("ankan", 1, 4): 1.4, ("ankan", 2, 4): 1.8,
    ("ankan", 3, 4): 23.1, ("ankan", 4, 4): 25.0, ("ankan", 5, 4): 22.2,
}

#: 牌种名字，和 `act._tile_kind_of` 的下标对齐。
KIND_NAMES = ("幺九", "二八", "中张", "三元", "役风", "客风")

#: 二分口径的目标：把上面 6 类按样本量加权合并（`probe_kan_shanten3.py`）。
#: **现在标定只做这一层** —— 数牌内部的顺序在 bot 的 V 里是反的（中张基础 V
#: 比幺九高，人类却最不愿杠中张），硬掰要靠「幺九加分 / 中张重扣」的补偿参数，
#: 语义会从「牌形损失」变成「补模型偏差」，容易在别的场况上失控。用户 2026-12-09
#: 定：先只做二分。
HUMAN_SIDE = {
    ("ankan", "n", 0): 69.7, ("ankan", "h", 0): 59.0,
    ("ankan", "n", 1): 34.5, ("ankan", "h", 1): 45.7,
    ("ankan", "n", 2): 12.6, ("ankan", "h", 2): 29.8,
    ("ankan", "n", 3): 5.0,  ("ankan", "h", 3): 26.6,
    ("ankan", "n", 4): 2.5,  ("ankan", "h", 4): 23.3,
    #: 加杠（`【kakan】` 那张）。字牌和暗杠几乎一样（57.0/41.6/29.0/25.5），
    #: 数牌在远向听高一截（2 向 21.9% 对暗杠的 12.6%）。
    ("kakan", "n", 0): 55.2, ("kakan", "h", 0): 57.0,
    ("kakan", "n", 1): 34.6, ("kakan", "h", 1): 41.6,
    ("kakan", "n", 2): 21.9, ("kakan", "h", 2): 29.0,
    ("kakan", "n", 3): 9.1,  ("kakan", "h", 3): 25.5,
    ("kakan", "n", 4): 0.0,  ("kakan", "h", 4): 15.8,
}

_HONOR = ()


def _init(honor: tuple, brk: tuple, base: tuple, khonor: tuple,
          kthr: tuple = (), kdraw: tuple = ()) -> None:
    from mjbot import act, meld

    if base:
        meld.configure(kan_draw_by_shanten=base)
    if kdraw:
        meld.configure(kakan_draw_by_shanten=kdraw)
    if honor:
        meld.configure(kan_honor_by_shanten=honor)
    if khonor:
        meld.configure(kakan_honor_by_shanten=khonor)
    if kthr:
        meld.configure(kan_threshold_kakan_by_shanten=kthr)
    if brk:
        meld.configure(kan_break_by_kind=brk)

    stats: Counter = Counter()
    pend: list[tuple] = []
    cur: list[tuple] = []
    orig_try = act._kan_try
    orig_sm = act.should_meld
    orig_opt = act._kan_option

    def try_wrapper(state, kind, tile, *a, **kw):
        value, ctx = orig_try(state, kind, tile, *a, **kw)
        sa = ctx.shanten_after if ctx.shanten_after is not None else -1
        pend.append((kind, tile, sa))
        return value, ctx

    def sm_wrapper(v, ctx, cfg=None, level=0.0):
        d = orig_sm(v, ctx, cfg, level)
        if ctx.meld_kind in ("ankan", "kakan") and pend:
            kind, tile, sa = pend.pop()
            cur.append((kind, tile, sa, d.score))
        return d

    def opt_wrapper(state):
        pend.clear()
        cur.clear()
        got = orig_opt(state)
        #: 只在「单候选」的手上计数，口径见模块 docstring。
        if len(cur) == 1:
            kind, tile, sa, score = cur[0]
            tk = act._tile_kind_of(state, state.me or 0, tile)
            tag = f"{kind}_{tk}_{sa}"
            stats[f"opp_{tag}"] += 1
            if score >= 0:
                stats[f"win_{tag}"] += 1
            stats[f"v_{tag}"] += int(round(score * 1000))
        cur.clear()
        act._KAN_HONOR_PROBE = stats
        return got

    act._kan_try = try_wrapper
    act.should_meld = sm_wrapper
    act._kan_option = opt_wrapper


def _avg(c: Counter, key: str) -> str:
    n = sum(v for k, v in c.items() if k.startswith(f"opp_{key}"))
    if not n:
        return "—"
    return f"{c.get(f'v_{key}', 0) / 1000 / n:+.3f}"


def work(seed: int) -> Counter:
    import run_env
    from mjbot import act

    act._KAN_HONOR_PROBE = Counter()
    run_env.play_one(seed)
    return Counter(act._KAN_HONOR_PROBE)


def _row(tot: Counter, kind: str, tk: int, s: int) -> str:
    tag = f"{kind}_{tk}_{s}"
    opp = tot.get(f"opp_{tag}", 0)
    if not opp:
        return "—"
    win = tot.get(f"win_{tag}", 0)
    human = HUMAN.get((kind, tk, s))
    hs = f"{human:.1f}%" if human is not None else "—"
    return (f"{opp} | {win} | {win / opp * 100:.1f}% | {hs} | "
            f"{_avg(tot, tag)}")


def _side_row(tot: Counter, kind: str, side: str, s: int) -> str:
    """把 6 类合成「数牌 / 字牌」两行。"""
    kinds = range(3) if side == "n" else range(3, 6)
    opp = sum(tot.get(f"opp_{kind}_{t}_{s}", 0) for t in kinds)
    if not opp:
        return "—"
    win = sum(tot.get(f"win_{kind}_{t}_{s}", 0) for t in kinds)
    v = sum(tot.get(f"v_{kind}_{t}_{s}", 0) for t in kinds) / 1000 / opp
    human = HUMAN_SIDE.get((kind, side, s))
    hs = f"{human:.1f}%" if human is not None else "—"
    return f"{opp} | {win} | {win / opp * 100:.1f}% | {hs} | {v:+.3f}"


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    honor: tuple = ()
    brk: tuple = ()
    base: tuple = ()
    khonor: tuple = ()
    kthr: tuple = ()
    kdraw: tuple = ()
    if "--honor" in sys.argv:
        raw = sys.argv[sys.argv.index("--honor") + 1]
        honor = tuple(float(x) for x in raw.split(",") if x)
    if "--kakan-honor" in sys.argv:
        raw = sys.argv[sys.argv.index("--kakan-honor") + 1]
        khonor = tuple(float(x) for x in raw.split(",") if x)
    if "--break" in sys.argv:
        raw = sys.argv[sys.argv.index("--break") + 1]
        brk = tuple(float(x) for x in raw.split(",") if x)
    if "--base" in sys.argv:
        raw = sys.argv[sys.argv.index("--base") + 1]
        base = tuple(float(x) for x in raw.split(",") if x)
    if "--kakan-thr" in sys.argv:
        raw = sys.argv[sys.argv.index("--kakan-thr") + 1]
        kthr = tuple(float(x) for x in raw.split(",") if x)
    if "--kakan-draw" in sys.argv:
        raw = sys.argv[sys.argv.index("--kakan-draw") + 1]
        kdraw = tuple(float(x) for x in raw.split(",") if x)

    seeds = seed_list(n)
    workers = min(12, n, os.cpu_count() or 1)
    print(f"{n} 场，{workers} 进程"
          + (f"，数牌基准 {base}" if base else "")
          + (f"，加杠数牌 {kdraw}" if kdraw else "")
          + (f"，暗杠字牌 {honor}" if honor else "")
          + (f"，加杠字牌 {khonor}" if khonor else "")
          + (f"，加杠门槛 {kthr}" if kthr else "")
          + (f"，牌形损失 {brk}" if brk else ""))

    tot: Counter = Counter()
    with ProcessPoolExecutor(max_workers=workers, initializer=_init,
                             initargs=(honor, brk, base, khonor, kthr,
                                       kdraw)) as ex:
        for c in ex.map(work, seeds):
            tot.update(c)

    for kind, label in (("ankan", "暗杠"), ("kakan", "加杠")):
        print(f"\n## {label}\n")
        print("| 向听 | 牌种 | 机会 | 杠 | 杠率 | 语料 | bot V |")
        print("|---|---|---|---|---|---|---|")
        for tk, kname in enumerate(KIND_NAMES):
            for s in range(0, 5):
                got = _row(tot, kind, tk, s)
                if got == "—":
                    continue
                print(f"| {s} | {kname} | {got} |")
        print()
        print(f"### {label} · 二分汇总（**标定看这张**）\n")
        print("| 向听 | 牌种 | 机会 | 杠 | 杠率 | 语料 | bot V |")
        print("|---|---|---|---|---|---|---|")
        for side, sname in (("n", "数牌"), ("h", "字牌")):
            for s in range(0, 5):
                got = _side_row(tot, kind, side, s)
                if got == "—":
                    continue
                print(f"| {s} | {sname} | {got} |")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
