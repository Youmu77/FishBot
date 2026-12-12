#!/usr/bin/env python3
"""陪练组 A/B/C/D 围一桌，轮流轮空，跟现役 bot 同桌。

    python tools/tune/lineup_practice.py 200

## 阵容

按「牌效 + 只碰役牌 + 不吃 + 未听牌才守」这套陪练思路搭的。A 是骨架，B/C/D
各放松一个开关，现役是现在的默认 bot。

| 谁 | 副露 | 攻守 | 打牌 |
|---|---|---|---|
| A 基准 | 牌效、不吃、只碰役牌 | 未听牌才守，守到底 | 默认 |
| B 全攻 | 同 A | 不守 | 默认 |
| C 早守 | 同 A | 牌河 58 张就守（无人立直也守） | 默认 |
| D 断幺 | 同 A | 同 A | 宝牌够就奔断幺 |
| E 混一色 | 同 A | 同 A | 某色够多就染那一色 |
| 现役 | V 判据全开 | 不守（范围模块默认关） | 默认 |

A/B/C 是「一个骨架 + 只动攻守一个开关」，D/E 是「A + 打牌偏好」。现役那一格给
绝对刻度——**桌内顺位和恒为 10**，只读次序看不出「这套 bot 整体行不行」。

## D 和 E 怎么做的

都在 `mjbot/style.py`，只在手牌满足条件时生效，不满足时和 A 一模一样：

- **D 断幺**改 `Weights.kind`：1/9 和字牌拉高、中张压低。触发要宝牌 ≥2 张、
  宝牌不是幺九、而且 `2d-3s > -4`（`d` 宝牌数、`s` 向听）——这是设计里那个
  `min(1, 0.7+0.1d-0.15s)` 概率过半之后整理出来的式子。
- **E 混一色**改 `Weights.suit`：目标色 −2×bias、另两色 +bias。`suit` 是这次新
  加的一维——`tile_kind` 只分「一~九」，不分万筒索，所以「留万打筒」在 `kind`
  里根本表达不了。

设计里的概率一律换成「概率过半就触发」：自对抗靠 seed 对齐，随机数一进来，同一局
两次跑出来的对手就不一样了，配对分析全废。

原始清单里 E 还有一条「对对和」分支，**没做**——「留对子」在 `kind` 和 `suit`
里都表达不了，它要的是形状维度。E 那一格现在纯粹是混一色。

## 轮转

``off = i % n``，`i` 是**序号**不是种子。配置 c 在 ``off = c, c-1, c-2, c-3`` 时
坐 0/1/2/3 号，``off = c+1`` 时轮空。连续 n 局里每个配置坐遍四个座位、轮空一次。

**`off` 不能拿 `seed % n` 算**：种子步长是 100（见 `run_env.SEED_STRIDE`），
`100 % 5 == 0`，五个配置时会永远卡在同一个位置，轮转直接失效。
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
from mjbot.scope import ScopeConfig
from mjbot.style import StyleConfig

#: 顺位和恒为 10，「2.5」就是和三个对手打平。
NEUTRAL = 2.5

#: A 的骨架：牌效做牌、不吃、只碰役牌。
_A_MELD = MeldConfig(enabled=False, allow_chi=False, pon_requires_yakuhai=True)
#: A 的攻守：没听牌才守，守了就守到底（`step_out=0` = 档位永不回落）。
_A_SCOPE = ScopeConfig(enabled=True, enter_shanten_above=1,
                       danger_cap_defend=0.0, step_out=0.0)
#: 打牌不提特殊要求。
_OFF_STYLE = StyleConfig(enabled=False)

CONFIGS: list[tuple[str, tuple]] = [
    ("A 基准", (_A_MELD, _A_SCOPE, _OFF_STYLE)),
    ("B 全攻", (_A_MELD, ScopeConfig(enabled=False), _OFF_STYLE)),
    ("C 早守", (_A_MELD, ScopeConfig(enabled=True, enter_shanten_above=1,
                                     enter_river_above=58,
                                     danger_cap_defend=0.0, step_out=0.0), _OFF_STYLE)),
    ("D 断幺", (_A_MELD, _A_SCOPE, StyleConfig(enabled=True, mode="tanyao"))),
    ("E 混一色", (_A_MELD, _A_SCOPE, StyleConfig(enabled=True, mode="honitsu"))),
    ("现役", (MeldConfig(enabled=True), ScopeConfig(enabled=False), _OFF_STYLE)),
    # 下面两个是「现役的调参后版本」，各按一条已有结论改一处：
    #   - 形态：leave-one-out 没测，但 A 那套形态限制是唯一显著的正面因素
    #   - 速度：leave-one-out 里去掉 `speed_weight` 顺位好 0.169（t=−4.2）
    ("现役+形态", (MeldConfig(enabled=True, allow_chi=False,
                              pon_requires_yakuhai=True),
                   ScopeConfig(enabled=False), _OFF_STYLE)),
    ("现役-速度", (MeldConfig(enabled=True, speed_weight=0.0),
                   ScopeConfig(enabled=False), _OFF_STYLE)),
    # 阈值扫描：`V >= meld_threshold` 才鸣，抬门槛是唯一能**连续**调节鸣牌量的旋钮。
    # 默认 0 等于没有刹车，实测鸣到 4.94 次/场。
    ("现役+阈值2", (MeldConfig(enabled=True, meld_threshold=2.0),
                    ScopeConfig(enabled=False), _OFF_STYLE)),
    ("现役+阈值4", (MeldConfig(enabled=True, meld_threshold=4.0),
                    ScopeConfig(enabled=False), _OFF_STYLE)),
    ("现役+阈值6", (MeldConfig(enabled=True, meld_threshold=6.0),
                    ScopeConfig(enabled=False), _OFF_STYLE)),
    # A 自己的两条规矩，各放松一条，看哪条是过头的。
    ("A 出守", (_A_MELD, ScopeConfig(enabled=True, enter_shanten_above=1,
                                     danger_cap_defend=0.0), _OFF_STYLE)),
    ("A 碰对子", (MeldConfig(enabled=False, allow_chi=False,
                             pon_requires_yakuhai=False), _A_SCOPE, _OFF_STYLE)),
]


def lineup(off: int):
    """按轮空位次 `off` 排座位。别拿种子算，见模块说明最后一段。"""
    n = len(CONFIGS)
    seats = {i: (off + i) % n for i in range(4)}
    return ({seat: CONFIGS[ci][1] for seat, ci in seats.items()}, seats)


def work(task: tuple[int, int]) -> dict:
    from run_env import play_lineup

    seed, off = task
    seat_cfgs, who = lineup(off)
    r = play_lineup(seed, seat_cfgs)
    return {
        "seed": seed,
        "who": who,
        "ranks": r["ranks"],
        "scores": r["scores"],
        "decisions": {s: v["decisions"] for s, v in r["seats"].items()},
        "melds": {s: v["melds"] for s, v in r["seats"].items()},
        "bad": sum(v["bad"] for v in r["seats"].values()) + r["illegal"],
    }


def main() -> int:
    n_seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 50
    seed_base = int(sys.argv[2]) if len(sys.argv) > 2 else 10700
    workers = min(16, os.cpu_count() or 1)
    print(f"{len(CONFIGS)} 个配置轮流轮空，{n_seeds} 局，{workers} 个进程……")

    from run_env import SEED_STRIDE

    jobs = [(seed_base + SEED_STRIDE * i, i % len(CONFIGS))
            for i in range(n_seeds)]
    rows = []
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for part in ex.map(work, jobs):
            rows.append(part)

    dev: dict[int, list[float]] = defaultdict(list)
    score_sum: dict[int, list[int]] = defaultdict(list)
    dec_sum: dict[int, list[int]] = defaultdict(list)
    meld_sum: dict[int, list[int]] = defaultdict(list)
    for r in rows:
        for seat, ci in r["who"].items():
            dev[ci].append(r["ranks"][seat] - NEUTRAL)
            score_sum[ci].append(r["scores"][seat])
            dec_sum[ci].append(r["decisions"][seat])
            meld_sum[ci].append(r["melds"][seat])

    print("\n| 配置 | 出场 | 平均顺位 | 相对 2.5 | 标准误 | t | 平均得分 | 决策 | 副露 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for ci, (name, _) in enumerate(CONFIGS):
        d = dev[ci]
        n = len(d)
        m = statistics.mean(d)
        se = statistics.stdev(d) / math.sqrt(n) if n > 1 else 0.0
        t = m / se if se else 0.0
        print(f"| {name} | {n} | {m + NEUTRAL:.3f} | {m:+.3f} | {se:.3f} | "
              f"{t:+.1f} | {statistics.mean(score_sum[ci]):,.0f} | "
              f"{statistics.mean(dec_sum[ci]):.0f} | "
              f"{statistics.mean(meld_sum[ci]):.2f} |")

    print(f"\n出错 {sum(r['bad'] for r in rows)}；"
          f"负的「相对 2.5」= 比同桌打得好。|t| > 2 才算分得开。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
