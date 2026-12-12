#!/usr/bin/env python3
"""单步决策耗时分布：p50 / p75 / p90 / p99 / p99.5 / max。

    python tools/game/bench_step.py 200

## 量的是哪一段

`BotSeat.act` 里 `decide()` 那一段，一个决策点一次。**不含**引擎推进，也不含
`mjai` 回执映射——那两段和 bot 的思考无关，混进来只会把分位拉平。

## 为什么看分位不看平均

平均值会被长尾吃掉，而这套 bot 的成本几乎全在长尾：大部分决策就是给十几张
候选打个分，快得很；少数决策要枚举听牌、算三家危险度、跑副露判据，慢一个
数量级。**p99 才是「会不会卡」的那个数**，p50 只说明「平时多快」。

## 单进程跑

不用进程池。多进程会抢 CPU，测出来的是「四个进程分一颗核」之后的样子，
既不是真实吞吐也不是单步成本，两头不靠。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parents[1]))

from run_env import SEED_STRIDE, play_one

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def pct(xs: list[float], q: float) -> float:
    """线性插值分位（和 numpy 默认口径一致）。"""
    if not xs:
        return 0.0
    xs = sorted(xs)
    k = (len(xs) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return (xs[lo] + (xs[hi] - xs[lo]) * (k - lo)) * 1000


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    base = int(sys.argv[2]) if len(sys.argv) > 2 else 30000

    print(f"{n} 场，单进程，seed {base} 起步长 {SEED_STRIDE}……"
          f"（{time.strftime('%Y-%m-%d %H:%M')} 开始，会跑几分钟）")

    times: list[float] = []
    decisions = 0
    wall0 = time.perf_counter()
    for i in range(n):
        r = play_one(base + SEED_STRIDE * i)
        times.extend(r["step_times"])
        decisions += r["decisions"]
        if (i + 1) % 25 == 0:
            print(f"  …{i + 1}/{n} 场，已收 {len(times)} 个决策")

    wall = time.perf_counter() - wall0
    if not times:
        print("一个决策都没收到，检查 play_one 的 bot_seat")
        return 1

    print(f"\n| 指标 | 毫秒 |")
    print("|---|---|")
    for label, q in (("p50", 0.50), ("p75", 0.75), ("p90", 0.90),
                     ("p99", 0.99), ("p99.5", 0.995)):
        print(f"| {label} | {pct(times, q):.3f} |")
    print(f"| max | {max(times) * 1000:.3f} |")
    print(f"| 平均 | {sum(times) / len(times) * 1000:.3f} |")

    print(f"\n样本 {len(times):,} 个决策（{decisions:,} 次 decide）"
          f"　墙钟 {wall:.1f} 秒")
    print(f"单步吞吐 {1 / (sum(times) / len(times)):,.0f} 决策/秒")
    print(f"整场吞吐 {n / wall:.2f} 场/秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
