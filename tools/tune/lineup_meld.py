#!/usr/bin/env python3
"""5 个副露配置围一桌，轮流轮空。

    python tools/tune/lineup_meld.py 200

## 为什么是 5 个人

麻将是 4 人，5 组参数就只能轮空。好处是**比较变成配对**：同一副牌，4 个配置
一起打，顺位和恒为 10，所以每个配置「相对 2.5 的偏差」直接可比——牌运被同一
局里的其他三个摊掉了，不用靠几百局去平均。

对手也不再是 `SimpleAgent`。跟不防守的东西打，任何改动都显得有提升；跟自己打，
参数差异才露得出来。

## 轮转

``off = seed % 5``。配置 ``c`` 在 ``off = c, c-1, c-2, c-3`` 时坐 0/1/2/3 号，
``off = c+1`` 时轮空。所以连续 5 个种子里，每个配置坐遍四个座位、轮空一次——
座位和轮空都不偏。

## 成本

一局 4 个 bot，状态要维护 4 份，比打 SimpleAgent 慢 3 倍左右。200 局大约 3 分钟。
``rank - 2.5`` 的标准误约 ``1.12/sqrt(160)`` ≈ 0.09，要分辨 0.1 得 500 局以上。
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
from collections import defaultdict

from mjbot.meld import MeldConfig

#: 五个配置。索引 0 是 leave-one-out 的基线（全开）。
CONFIGS: list[tuple[str, MeldConfig]] = [
    ("全开（三维）", MeldConfig(enabled=True)),
    ("去 speed", MeldConfig(enabled=True, speed_weight=0.0)),
    ("去 points", MeldConfig(enabled=True, points_weight=0.0)),
    ("去 safety", MeldConfig(enabled=True, safety_weight=0.0)),
    ("老门槛", MeldConfig(enabled=False)),
]

#: 顺位和恒为 10，所以「平均顺位 2.5」就是「和三个对手打平」。
NEUTRAL = 2.5


def lineup(off: int) -> tuple[dict, dict, int]:
    """按轮空位次 `off` 排座位。返回 ``({座位: 配置号}, {座位: 配置号}, 轮空号)``。

    **`off` 不能由种子算**：种子步长 100（见 `run_env.SEED_STRIDE`），
    `100 % 5 == 0`，五个配置会永远卡在同一个位置，轮转直接失效。
    """
    from mjbot.scope import ScopeConfig
    from mjbot.style import StyleConfig

    n = len(CONFIGS)
    seats = {i: (off + i) % n for i in range(4)}
    idle = (off + 4) % n
    # 这条线只比副露判据，范围和风格一律关着——三份配置都要给全，
    # 否则上一个座位的设置会串到这一手。
    off_scope = ScopeConfig(enabled=False)
    off_style = StyleConfig(enabled=False)
    return ({seat: (CONFIGS[ci][1], off_scope, off_style)
             for seat, ci in seats.items()}, seats, idle)


def work(task: tuple[int, int]) -> dict:
    from run_env import play_lineup

    seed, off = task
    seat_cfgs, who, idle = lineup(off)
    r = play_lineup(seed, seat_cfgs)
    return {
        "seed": seed,
        "who": who,
        "idle": idle,
        "ranks": r["ranks"],
        "scores": r["scores"],
        "decisions": {s: v["decisions"] for s, v in r["seats"].items()},
        "bad": sum(v["bad"] for v in r["seats"].values()) + r["illegal"],
    }


def main() -> int:
    n_seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 50
    seed_base = int(sys.argv[2]) if len(sys.argv) > 2 else 10600
    workers = min(16, os.cpu_count() or 1)
    print(f"{len(CONFIGS)} 个配置轮流轮空，{n_seeds} 局，{workers} 个进程……")

    from run_env import SEED_STRIDE

    jobs = [(seed_base + SEED_STRIDE * i, i % len(CONFIGS))
            for i in range(n_seeds)]
    rows: list[dict] = []
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for part in ex.map(work, jobs):
            rows.append(part)

    # 配置号 → 这一局里的「相对 2.5 的偏差」。负 = 比同桌打得好。
    dev: dict[int, list[float]] = defaultdict(list)
    score_sum: dict[int, list[int]] = defaultdict(list)
    dec_sum: dict[int, list[int]] = defaultdict(list)
    for r in rows:
        for seat, ci in r["who"].items():
            dev[ci].append(r["ranks"][seat] - NEUTRAL)
            score_sum[ci].append(r["scores"][seat])
            dec_sum[ci].append(r["decisions"][seat])

    print("\n| 配置 | 出场 | 平均顺位 | 相对 2.5 | 标准误 | t | 平均得分 | 决策 |")
    print("|---|---|---|---|---|---|---|---|")
    for ci, (name, _) in enumerate(CONFIGS):
        d = dev[ci]
        n = len(d)
        m = statistics.mean(d)
        se = statistics.stdev(d) / math.sqrt(n) if n > 1 else 0.0
        t = m / se if se else 0.0
        print(f"| {name} | {n} | {m + NEUTRAL:.3f} | {m:+.3f} | {se:.3f} | "
              f"{t:+.1f} | {statistics.mean(score_sum[ci]):,.0f} | "
              f"{statistics.mean(dec_sum[ci]):.0f} |")

    bad = sum(r["bad"] for r in rows)
    print(f"\n出错 {bad}；负的「相对 2.5」= 比同桌打得好。"
          f"|t| > 2 才算分得开。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
