"""扫暗杠 / 加杠两个门槛，把杠率往人类靠。

    python tools/check/sweep_kan_threshold.py 60

**2026-12-09 拆开 `kan_threshold` 之后的第一轮标定。** 拆开的理由是两者互相
牵制：加杠二向听需要压（或者像现在这样需要放），暗杠一向听不该跟着动。

## 和 `sweep_kan.py` 的关系

那份已标注过时——它扫的是「门槛一动就全开或全关」的年代，那时 V 里三个分量
几乎都是常数。现在 `kan_draw_bonus` 按向听衰减、新宝牌项随和率变号，门槛只是
粗调。这一份沿用它的统计口径（规则允许的机会做分母），但一次扫两个门槛。

## 人类参照

`fit_riichi_kan.py`（13,622 个暗杠点 / 10,343 个加杠点）：**暗杠 35.3%、
加杠 43.8%**。分层参照：暗杠 1 向听 37.2%、加杠 2 向听 28%、3 向听 24%。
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

#: 人类合计杠率，脚本最后拿它算偏差。
_HUMAN = {"ankan": 35.3, "kakan": 43.8}


def _init(cfg) -> None:
    """按 `(ankan门槛, kakan门槛)` 配好，再把 `_kan_option` 包一层计数。"""
    from mjbot import act, meld

    a_thr, k_thr = cfg
    meld.configure(kan_threshold_ankan=a_thr, kan_threshold_kakan=k_thr)

    orig = act._kan_option
    stats = Counter()

    def wrapper(state):
        got = orig(state)
        me = state.me or 0
        riichi = state.riichi[me] or state.riichi_pending
        counts = state.my_counts()
        if act.wall_left(state) > 0:
            #: 机会口径和 `probe_kan_by_shanten` 一致：规则允许就算一次机会。
            #: **两个都要独立累加**——`sweep_kan.py` 那版用 `elif` 让它们互斥，
            #: 一手同时能暗杠又能加杠时只记了一个，分母偏小。
            if not riichi and any(m["kind"] == "pon" and counts[m["tiles"][0]] > 0
                                  for m in state.melds[me]):
                stats["kakan_opp"] += 1
            if any(c == 4 and (not riichi or act._ankan_keeps_waits(state, t))
                   for t, c in enumerate(counts)):
                stats["ankan_opp"] += 1
        if got is not None:
            stats[got["type"]] += 1
        act._KAN_PROBE = stats
        return got

    act._kan_option = wrapper


def _work(seed: int) -> Counter:
    import run_env

    from mjbot import act

    act._KAN_PROBE = Counter()
    run_env.play_one(seed)
    return Counter(act._KAN_PROBE)


def _run(cfg, seeds, workers) -> Counter:
    tot: Counter = Counter()
    with ProcessPoolExecutor(max_workers=workers, initializer=_init,
                             initargs=(cfg,)) as ex:
        for c in ex.map(_work, seeds):
            tot.update(c)
    return tot


def _rate(tot: Counter, kind: str) -> tuple[int, int, float]:
    opp = tot.get(f"{kind}_opp", 0)
    done = tot.get(kind, 0)
    return done, opp, (done / opp * 100) if opp else 0.0


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    seeds = seed_list(n)
    workers = min(12, n, os.cpu_count() or 1)
    print(f"每组 {n} 场，{workers} 进程，seed {seeds[0]}~{seeds[-1]}\n")

    #: 第一轮：暗杠门槛钉在 0（＝现役），只扫加杠。加杠 2/3 向听现在是 0%，
    #: 人类 28% / 24%，所以要往**负**扫——门槛是「V 至少多少」，V 本身为负时
    #: 只有负门槛能放行。
    #:
    #: **粒度取 0.05**：`probe_kan_by_shanten` 给的分层平均分是「2 向听 −0.13、
    #: 3 向听 −0.34」，两个值很近，粗扫（0.2 一格）会直接跳过匹配区。
    #:
    #: **机会数会随门槛变**，这不是 bug：杠改变了牌局走向，分母自然变。所以
    #: 两列的 `机会` 只作参考，跨行比的是**率**，而且样本要给够——20 场时
    #: 门槛 −0.2 就冲到 94.7%，120 场才稳得住。
    print("## 第一轮：只扫加杠（暗杠钉在 0.0）\n")
    print("| kan_threshold_kakan | 加杠 | 加杠率 | 偏差 |")
    print("|---|---|---|---|")
    best_k, best_k_gap = 0.0, 1e9
    for k in (0.0, -0.05, -0.10, -0.15, -0.20, -0.30):
        tot = _run((0.0, k), seeds, workers)
        done, opp, rate = _rate(tot, "kakan")
        gap = abs(rate - _HUMAN["kakan"])
        print(f"| {k:+.2f} | {done}/{opp} | **{rate:.1f}%** | {rate - _HUMAN['kakan']:+.1f} |")
        if opp and gap < best_k_gap:
            best_k, best_k_gap = k, gap
    print(f"\n最接近人类 {_HUMAN['kakan']}% 的是 **{best_k:+.2f}**\n")

    #: 第二轮：加杠取上一轮最优，扫暗杠。暗杠现在 29.3%（人类 35.3%），也偏低。
    #: 一向听的平均分是 −2.01、二向听 −1.02，所以匹配区比加杠更负，粒度放宽到 0.1。
    print(f"## 第二轮：只扫暗杠（加杠钉在 {best_k:+.2f}）\n")
    print("| kan_threshold_ankan | 暗杠 | 暗杠率 | 偏差 |")
    print("|---|---|---|---|")
    best_a, best_a_gap = 0.0, 1e9
    for a in (0.0, -0.10, -0.20, -0.30, -0.50):
        tot = _run((a, best_k), seeds, workers)
        done, opp, rate = _rate(tot, "ankan")
        gap = abs(rate - _HUMAN["ankan"])
        print(f"| {a:+.2f} | {done}/{opp} | **{rate:.1f}%** | {rate - _HUMAN['ankan']:+.1f} |")
        if opp and gap < best_a_gap:
            best_a, best_a_gap = a, gap
    print(f"\n最接近人类 {_HUMAN['ankan']}% 的是 **{best_a:+.2f}**\n")

    #: 两个门槛都写出来，直接能粘进 `MeldConfig` 或 `meld.configure`。
    print(f"一轮扫完：`kan_threshold_ankan={best_a:+.2f}`、"
          f"`kan_threshold_kakan={best_k:+.2f}`")
    print("（分层是否合理要看 `probe_kan_by_shanten.py`，门槛只保证合计对得上）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
