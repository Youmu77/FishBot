"""测 riichienv 在牌山快见底时给不给立直。

    python tools/check/probe_riichi_wall.py 200

## 为什么要专门测

`_riichi_ok` 漏过一条「牌山见底不能立直」，撞了才补上。补的时候只能猜阈值
（`70 - 4×turn <= 0` 才禁），而引擎真实的分界点在哪没人知道。

## 剩余牌数怎么算出来

轮到自己摸牌的那一刻：

    在场牌 = 四家手里的 + 副露的 + 牌河里的
    副露只是把牌从手里挪到桌面上，所以「手里 + 副露」恒等于 13×4 + 1 = 53
    在场牌 = 53 + 牌河总数
    已摸   = 在场牌 − 52（配牌）
    剩余   = 70 − 已摸 = 69 − 牌河总数

杠会让「手里 + 副露」多出来（杠是 4 张，不是 3 张），这种场次单独记账，
不算进统计——宁可样本少，不要样本脏。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import concurrent.futures as cf
import os
from collections import Counter

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from riichienv import ActionType

from mjbot.shape import shanten


def work(seed: int) -> list[tuple[int, bool]]:
    """跑一场，返回所有「我摸牌后、手牌能立直」的 (剩余张数, 引擎给不给)。

    剩余张数直接用 `feat.wall_left`——**这就是在建的对局里跑的那个函数**。
    这里要验的正是它和引擎的规则对不对得上，不是另写一套公式自己验自己。
    """
    import run_env
    from mjbot.feat import wall_left

    BotSeat = run_env.BotSeat
    orig = BotSeat.act
    out: list[tuple[int, bool]] = []

    def act(self, legal, obs):
        kinds = {getattr(a, "action_type", None) for a in legal}
        if ActionType.DISCARD in kinds:      # 轮到自己打完的回合
            st = self.state
            me = st.me or 0
            counts = st.my_counts()
            # 先把「根本不可能立直」的前提排掉，否则样本里全是噪声：
            # 副露过、已经立过、点数不够，这三种引擎当然不给 RIICHI
            if (sum(counts) % 3 == 2
                    and not st.melds[me]
                    and not st.riichi[me]
                    and not st.riichi_pending
                    and st.scores[me] >= 1000):
                kann = any(len(getattr(m, "tiles", [])) == 4
                           for row in obs.melds for m in row)
                if not kann:
                    can = any(
                        shanten(_minus(counts, t), st.need) == 0
                        for t in range(34) if counts[t]
                    )
                    if can:
                        out.append((wall_left(st), ActionType.RIICHI in kinds))
        return orig(self, legal, obs)

    BotSeat.act = act
    try:
        run_env.play_one(seed)
    finally:
        BotSeat.act = orig
    return out


def _minus(counts, t):
    c = list(counts)
    c[t] -= 1
    return c


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    seeds = [7000 + i for i in range(n)]
    workers = min(16, os.cpu_count() or 1)
    print(f"{n} 场，{workers} 个进程……")

    rows: list[tuple[int, bool]] = []
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for part in ex.map(work, seeds):
            rows.extend(part)

    by_left: dict[int, Counter] = {}
    for left, ok in rows:
        by_left.setdefault(left, Counter())[ok] += 1

    print(f"\n可立直的手牌机会 {len(rows)} 次\n")
    print("| 剩余张数 | 机会 | 引擎给 RIICHI | 不给 |")
    print("|---|---|---|---|")
    for left in sorted(by_left, reverse=True):
        c = by_left[left]
        if left > 20:
            continue
        print(f"| {left} | {c[True] + c[False]} | {c[True]} | {c[False]} |")

    print("\n（只列剩余 ≤ 20 张的；更大的都在上面被略过了）")


if __name__ == "__main__":
    main()
