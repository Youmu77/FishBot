#!/usr/bin/env python3
"""扫 `meld_threshold`：V 的**绝对量级**旋钮。

    python tools/check/sweep_threshold.py            # 每组 24 场
    python tools/check/sweep_threshold.py 48

## 这个数为什么是唯一剩下的旋钮

`route_cost` 那一套只有**相对**成本——条件 logit 的尺度 s 解不出来，所以门清那格
是人为锚到 2.0 的。整体往上推还是往下压，全靠 `meld_threshold`：V 要 ≥ 它才鸣，
`0` = 正收益就鸣。往正调，鸣得越少。

## 看什么

**每局鸣牌次数**对着人类那 0.56 次/局（225,100 次鸣牌 ÷ 约 10 万局 ÷ 4 家）。
但次数只是代理指标——次数对不代表位置对，见 `sweep_meld.py` 开头那两条。

`和牌` 和 `平均得点` 一起看：门槛抬高如果只是「少鸣、和牌也少了」，那不是变好。

注意样本：24 场的标准差大概 0.05~0.08 次/局，差 0.1 以内的两组分不开。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import concurrent.futures as cf
import os
import time
from collections import Counter

from mjbot.meld import MeldConfig

MELD_TYPES = ("pon", "chi", "daiminkan", "ankan", "kakan")

#: 人类参照：单家每局鸣牌次数（`fit_meld` 那批 12,702 份半庄）。
HUMAN_PER_GAME = 0.56

#: (名字, 配置)。`None` = 老整数门槛，不接 V。
#:
#: **第一轮扫 0 ~ 3.0 时发现断口**：0.0 → 0.5 之间鸣牌从 6.54 次/场 掉到
#: 1.71 次/场，四倍。说明大量候选的 V 落在 (0, 0.5) 这个窄带里，粗扫根本
#: 找不到最优——所以第二轮把 0 ~ 0.35 切细，样本也加了一倍。
CONFIGS: list[tuple[str, MeldConfig | None]] = [
    ("老门槛", None),
    ("V 0.90", MeldConfig(enabled=True, meld_threshold_by_count=(0.90, 0.90, 0.90, 0.90))),
    ("V 1.35", MeldConfig(enabled=True, meld_threshold_by_count=(1.35, 1.35, 1.35, 1.35))),
    ("V 1.80", MeldConfig(enabled=True, meld_threshold_by_count=(1.80, 1.80, 1.80, 1.80))),
    ("V 2.40", MeldConfig(enabled=True, meld_threshold_by_count=(2.40, 2.40, 2.40, 2.40))),
    ("V 3.00", MeldConfig(enabled=True, meld_threshold_by_count=(3.00, 3.00, 3.00, 3.00))),
    ("V 3.60", MeldConfig(enabled=True, meld_threshold_by_count=(3.60, 3.60, 3.60, 3.60))),
]


def _init_worker(cfg: MeldConfig | None) -> None:
    if cfg is not None:
        from mjbot import meld
        meld.configure(cfg=cfg)


def work(seed: int) -> dict:
    from run_env import play_one
    r = play_one(seed)
    me = 0
    c = Counter()
    #: 每个「局 × 座」座位 0 最终摆了几组副露。**这才是主指标**——
    #: 「每局几次鸣牌」把局数、座数、吃碰杠的权重全混在一起了。
    #: 组数只数新增：加杠是把已有的碰换掉，不算新的一组。
    per_kyoku: list[int] = []
    cnt = 0
    started = False
    hora = 0
    for e in r["events"]:
        t = e.get("type")
        if t == "start_kyoku":
            if started:
                per_kyoku.append(cnt)
            started = True
            cnt = 0
        elif t in ("chi", "pon", "daiminkan", "ankan"):
            if e.get("actor") == me:
                c[t] += 1
                cnt += 1
        elif t == "hora" and e.get("actor") == me:
            hora += 1
    if started:
        per_kyoku.append(cnt)
    return {
        "errors": len(r["errors"]),
        "illegal": r["illegal"],
        "score_sum": sum(r["scores"]),
        "my_score": r["scores"][me],
        "rank": r["ranks"][me] if r.get("ranks") else 0,
        "hora": hora,
        "melds": dict(c),
        "per_kyoku": per_kyoku,
    }


def main() -> int:
    n_games = int(sys.argv[1]) if len(sys.argv) > 1 else 24
    seeds = [6000 + i for i in range(n_games)]
    cores = os.cpu_count() or 1
    workers = min(12, n_games, cores)
    print(f"每组 {n_games} 场（seed {seeds[0]}~{seeds[-1]}），{workers} 个进程")
    print(f"人类参照：每局 {HUMAN_PER_GAME} 次鸣牌\n")

    table = []
    for name, cfg in CONFIGS:
        t0 = time.perf_counter()
        with cf.ProcessPoolExecutor(
            max_workers=workers,
            initializer=_init_worker,
            initargs=(cfg,),
        ) as ex:
            results = list(ex.map(work, seeds))
        dur = time.perf_counter() - t0

        bad = sum(1 for r in results if r["errors"] or r["illegal"]
                  or r["score_sum"] != 100000)
        tot = Counter()
        for r in results:
            tot.update(r["melds"])
        n = len(results)
        #: 局 × 座（座位 0 每局一个）
        seats = [x for r in results for x in r["per_kyoku"]]
        dist = [0, 0, 0, 0, 0]
        for x in seats:
            dist[min(x, 4)] += 1
        nseat = max(1, len(seats))
        row = {
            "name": name, "dur": dur, "bad": bad, "nseat": nseat,
            "pon": tot["pon"], "chi": tot["chi"],
            "kan": tot["daiminkan"] + tot["ankan"] + tot["kakan"],
            "d0": dist[0] / nseat * 100,
            "d1": dist[1] / nseat * 100,
            "d2": dist[2] / nseat * 100,
            "d3": (dist[3] + dist[4]) / nseat * 100,
            "ge1": (nseat - dist[0]) / nseat * 100,
            "ge2": (nseat - dist[0] - dist[1]) / nseat * 100,
            "mean": sum(seats) / nseat,
            "hora": sum(r["hora"] for r in results) / n,
            "score": sum(r["my_score"] for r in results) / n,
            "rank": sum(r["rank"] for r in results) / n,
        }
        table.append(row)
        print(f"  {name:<8} {dur:5.2f}s  门清 {row['d0']:5.1f}%  1 组 {row['d1']:5.1f}%  "
              f"≥2 {row['ge2']:5.1f}%  平均 {row['mean']:.2f}  错 {bad}")

    print("\n| 配置 | 门清 | 1 组 | 2 组 | 3 组+ | 平均 | ≥1 组 | ≥2 组 | 和牌/场 | 平均得点 | 平均名次 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    print(f"| **人类** | 63.87% | 21.18% | 11.86% | 3.08% | **0.54** | 36.13% | 14.94% | — | — | — |")
    for r in table:
        print(f"| {r['name']} | {r['d0']:.1f}% | {r['d1']:.1f}% | {r['d2']:.1f}% | "
              f"{r['d3']:.1f}% | {r['mean']:.2f} | {r['ge1']:.1f}% | {r['ge2']:.1f}% | "
              f"{r['hora']:.2f} | {r['score']:.0f} | {r['rank']:.2f} |")
    print(f"\n每档 {n_games} 场、约 {n_games * 8} 个局座样本。人类参照来自 "
          f"`probe_meld_dist.py`（102,432 个局座）。")
    return 0 if all(r["bad"] == 0 for r in table) else 1


if __name__ == "__main__":
    sys.exit(main())
