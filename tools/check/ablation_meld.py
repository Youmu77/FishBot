#!/usr/bin/env python3
"""副露三维的消融：leave-one-out，每个种子坐遍四个座位。

    python tools/check/ablation_meld.py 200

## 为什么是 leave-one-out，不是「只留一维」

先试过「只留一维」，不行。三个量纲差得远——`d_speed` 是向听单位，`d_points/1000`
是千点，`d_safety` 是安全容量，本来靠权重凑到同一个量级；砍掉两维之后剩下那个
独大，三组全都明显变差（5 个种子上 t 值 4.7~5.7）。那测的是「去掉两维有多糟」，
不是「哪一维在拖」。

所以改成：**全开当基线，每次只去掉一维**。去掉之后变好，说明那一维在拖；变差，
说明它有用。老门槛（V 判据整个不参与）放在最后，只作绝对值参照，不参与配对差。

## 为什么要座位轮换

bot 以前写死坐 0 号（`play_one` 里 `pid == 0`，`BotSeat.state.me` 也是 0）。
0 号是东一局的亲，起手和摸牌顺序都偏它——「平均顺位 2.08」里有一部分是座位给的，
不是打得好。同一副牌坐四个位置各打一遍，把座位这一项平均掉。

顺带种子变成**配对样本**：同一个 seed 的五个版本打的是同一副牌，差异只来自决策，
不来自牌运。所以看的是「配对差」，不是两组均值相减。

## 成本

5 配置 × N 种子 × 4 座位 = 20N 局，每局约 2 秒。N=200 是 4000 局，
12 进程跑 11 分钟左右。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import concurrent.futures as cf
import math
import os
import statistics

from mjbot.meld import MeldConfig

#: (名字, 配置, 是否参与配对差)。第一项是全开，leave-one-out 的基线。
CONFIGS: list[tuple[str, MeldConfig, bool]] = [
    ("全开（三维）", MeldConfig(enabled=True), False),
    ("去 speed", MeldConfig(enabled=True, speed_weight=0.0), True),
    ("去 points", MeldConfig(enabled=True, points_weight=0.0), True),
    ("去 safety", MeldConfig(enabled=True, safety_weight=0.0), True),
    ("老门槛", MeldConfig(enabled=False), False),
]

#: 座位轮换：每个种子坐 0/1/2/3 各一次。
SEATS = 4


def work(task: tuple[int, int]) -> list[dict]:
    from mjbot import meld
    from run_env import play_one

    ci, seed = task
    meld.configure(cfg=CONFIGS[ci][1])
    out = []
    for seat in range(SEATS):
        r = play_one(seed, bot_seat=seat)
        out.append({
            "cfg": ci,
            "seed": seed,
            "seat": seat,
            "rank": r["ranks"][seat],
            "score": r["scores"][seat],
            "decisions": r["decisions"],
            "bad": len(r["errors"]) + r["illegal"],
        })
    return out


def main() -> int:
    n_seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 50
    seed_base = int(sys.argv[2]) if len(sys.argv) > 2 else 10500
    from run_env import SEED_STRIDE, seeds as _seeds

    seed_list = _seeds(seed_base, n_seeds)
    jobs = [(ci, seed) for ci in range(len(CONFIGS)) for seed in seed_list]
    workers = min(16, os.cpu_count() or 1)
    print(f"{len(CONFIGS)} 个版本 × {n_seeds} 个种子 × {SEATS} 个座位 = "
          f"{len(CONFIGS) * n_seeds * SEATS} 局，{workers} 个进程……")

    rows: list[dict] = []
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for part in ex.map(work, jobs):
            rows.extend(part)

    by_cfg: dict[int, list[dict]] = {}
    for r in rows:
        by_cfg.setdefault(r["cfg"], []).append(r)

    # 按 (版本, 种子) 把四个座位压成一个数——「这副牌这个版本的平均顺位」。
    # 座位轮换之后，这一项里不再混着「0 号是亲」的那份便宜。
    per_seed: dict[tuple[int, int], float] = {}
    for (ci, seed), group in _group(rows, "cfg", "seed").items():
        per_seed[(ci, seed)] = sum(g["rank"] for g in group) / len(group)

    print("\n| 版本 | 局数 | 平均顺位 | 一位 | 四位 | 平均得分 | 决策 | 出错 |")
    print("|---|---|---|---|---|---|---|---|")
    for ci, (name, _, _) in enumerate(CONFIGS):
        g = by_cfg[ci]
        n = len(g)
        rank = sum(r["rank"] for r in g) / n
        first = sum(1 for r in g if r["rank"] == 1) / n
        last = sum(1 for r in g if r["rank"] == 4) / n
        score = sum(r["score"] for r in g) / n
        dec = sum(r["decisions"] for r in g) / n
        print(f"| {name} | {n} | {rank:.3f} | {first:.1%} | {last:.1%} | "
              f"{score:,.0f} | {dec:.0f} | {sum(r['bad'] for r in g)} |")

    # 配对差：同一副牌，四个座位平均之后跟「全开」比。
    # **负数是变好**：去掉这一维之后顺位更小，说明它原来在拖。
    print("\n相对「全开」的配对差（同一副牌、四个座位平均；负 = 去掉之后变好）：")
    print("| 版本 | 顺位差 | 标准误 | t | 得分差 |")
    print("|---|---|---|---|---|")
    g0 = by_cfg[0]
    base_score = sum(r["score"] for r in g0) / len(g0)
    for ci, (name, _, paired) in enumerate(CONFIGS):
        if not paired:
            continue
        pair = [per_seed[(ci, seed)] - per_seed[(0, seed)] for seed in seed_list]
        sd = statistics.stdev(pair) if n_seeds > 1 else 0.0
        se = sd / math.sqrt(n_seeds) if n_seeds > 1 else 0.0
        t = statistics.mean(pair) / se if se else 0.0
        g1 = by_cfg[ci]
        ds = sum(r["score"] for r in g1) / len(g1) - base_score
        print(f"| {name} | {statistics.mean(pair):+.3f} | {se:.3f} | "
              f"{t:+.1f} | {ds:+,.0f} |")

    print(f"\n种子 {seed_list[0]}…{seed_list[-1]}（步长 {SEED_STRIDE}）；"
          f"|t| > 2 才算分得开，1 附近是噪声。")
    return 0


def _group(rows: list[dict], *keys: str) -> dict[tuple, list[dict]]:
    out: dict[tuple, list[dict]] = {}
    for r in rows:
        out.setdefault(tuple(r[k] for k in keys), []).append(r)
    return out


if __name__ == "__main__":
    sys.exit(main())
