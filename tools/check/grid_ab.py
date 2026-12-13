#!/usr/bin/env python3
"""**横评网格**：一个基准配置 + 一组候选，全部和基准做种子级配对。

    python tools/check/grid_ab.py --n 200 \\
        --grid "potential_up_scale=0.0,0.2,0.6,1.0" \\
        --grid "potential_down_scale=1.0,1.2,1.5,2.0"

`--grid` 给几个就做几维笛卡尔积（上面的例子 = 16 个配置）。

## 为什么不直接用 `quad.py`

`quad.py` 一桌放 4 个配置、座位轮转，桌内可比但**桌与桌之间不可比**——16 个配置
要开 4 桌，4 桌的牌山不同，就没法横着看。而且它比的是「相对强弱」，不是「对基准
的绝对差」。

这里换个办法：**同一批种子，基准跑一遍、每个候选各跑一遍**，所有候选都对着
**同一个基准**做配对差。16 个配置全部落在同一把尺子上。

代价是场次：`(1 + 配置数) × n`。16 个配置、200 场 = 3,400 场。

## 读法

* **顺位差**为负是变好；**奖励差**为正才是变好。
* `t` 是种子级配对差除以标准误，`|t| > 2` 才算分得开。
* 基准自己（配置和默认完全一样时）那一行必然是 0 / 0——**那是自检**，不是结果。
* 16 个配置一起比要小心多重比较：`t = 2` 在 16 次里出现一两次不算证据。

## 种子

默认**每次随机抽**（`seeds.random_seeds`，见那边的说明）。显式给
`MJ_SEED_BASE` + `MJ_SEED_STEP` 才固定——那种是「要把变量控制到种子层」的场景。
"""
from __future__ import annotations

import itertools
import math
import os
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "check"))

import baseline                                                    # noqa: E402
from seeds import random_seeds                                     # noqa: E402

RANK_PTS = {1: 65, 2: 15, 3: -25, 4: -55}


def reward(row: dict) -> float:
    return RANK_PTS[row["rank"]] + (row["score"] / 1000 - 25)


def _parse_overrides(spec: str) -> dict:
    out: dict = {}
    for part in spec.split(","):
        if part.strip():
            k, v = baseline._parse_override(part)
            out[k] = v
    return out


def _run(n: int, mode: str, overrides: dict | None,
         seed_list: list[int], workers: int) -> dict[int, dict]:
    with ProcessPoolExecutor(max_workers=workers,
                             initializer=baseline._init,
                             initargs=(mode, overrides or None)) as ex:
        rows = list(ex.map(baseline.work, seed_list))
    for r in rows:
        r["reward"] = reward(r)
    return {r["seed"]: r for r in rows}


def _pair(a: dict[int, dict], b: dict[int, dict], key: str) -> tuple[float, float]:
    common = sorted(set(a) & set(b))
    if len(common) < 2:
        return float("nan"), 0.0
    d = [b[s][key] - a[s][key] for s in common]
    m = statistics.mean(d)
    sd = statistics.stdev(d)
    return m, (m / (sd / math.sqrt(len(d)))) if sd else 0.0


def _mean(rows: dict[int, dict], key: str) -> float:
    return statistics.mean(r[key] for r in rows.values())


def main() -> int:
    args = sys.argv[1:]
    n, mode, workers, grids, log = 200, "all", min(16, os.cpu_count() or 1), [], None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--n":
            n = int(args[i + 1]); i += 2
        elif a == "--mode":
            mode = args[i + 1]; i += 2
        elif a == "--workers":
            workers = int(args[i + 1]); i += 2
        elif a == "--grid":
            grids.append(args[i + 1]); i += 2
        elif a == "--log":
            log = args[i + 1]; i += 2
        else:
            raise SystemExit(f"不认识 {a!r}；用法见文件头")
    if not grids:
        raise SystemExit("至少给一个 --grid")

    keys, axes = [], []
    for g in grids:
        k, vs = g.split("=", 1)
        keys.append(k.strip())
        axes.append([baseline._parse_override(f"{k}={v}")[1]
                     for v in vs.split(",") if v.strip()])
    cfgs = [dict(zip(keys, combo)) for combo in itertools.product(*axes)]

    env_base, env_step = os.environ.get("MJ_SEED_BASE"), os.environ.get("MJ_SEED_STEP")
    if os.environ.get("MJ_SEED_SPREAD") == "1":
        #: 随机间距（`-r` 口径）：等步长是系统抽样，种子空间有结构就会系统性地
        #: 只采到某些区域。见 `seeds.spread_seeds`。
        from seeds import spread_seeds

        seed_list, _master = spread_seeds(n)
        note = (f"（随机间距，master={_master}，"
                f"`spread_seeds({n}, master={_master})` 可复现）")
    elif env_base is not None and env_step is not None:
        seed_list = [int(env_base) + int(env_step) * i for i in range(n)]
        note = "（显式指定）"
    else:
        seed_list, _base, _step = random_seeds(n)
        note = f"（本轮随机，等步长 {_base}+{_step}k）"

    print(f"网格 {len(cfgs)} 个配置 × {n} 场 + 基准 {n} 场 "
          f"= {(len(cfgs) + 1) * n} 场，种子{note}，"
          f"{workers} 个进程，档位 `{mode}`")
    print("  基准 = 当前默认（不覆盖任何字段）\n", flush=True)

    ref = _run(n, mode, None, seed_list, workers)
    print("  基准跑完", flush=True)
    ref_rank, ref_score, ref_reward = (_mean(ref, "rank"), _mean(ref, "score"),
                                       _mean(ref, "reward"))

    results = []
    for idx, cfg in enumerate(cfgs, 1):
        rows = _run(n, mode, cfg, seed_list, workers)
        d_rank, t_rank = _pair(ref, rows, "rank")
        d_score, t_score = _pair(ref, rows, "score")
        d_reward, t_reward = _pair(ref, rows, "reward")
        results.append(dict(cfg=cfg, rank=_mean(rows, "rank"),
                            score=_mean(rows, "score"),
                            reward=_mean(rows, "reward"),
                            d_rank=d_rank, t_rank=t_rank,
                            d_score=d_score, t_score=t_score,
                            d_reward=d_reward, t_reward=t_reward))
        print(f"  [{idx}/{len(cfgs)}] {cfg}  "
              f"顺位差 {d_rank:+.4f} (t {t_rank:+.2f})  "
              f"奖励差 {d_reward:+.3f} (t {t_reward:+.2f})", flush=True)

    print("\n" + "=" * 78)
    print(f"横评（全部对同一基准配对；基准自己：顺位 {ref_rank:.4f} / "
          f"点数 {ref_score:,.0f} / 奖励 {ref_reward:+.3f}）")
    print("=" * 78)
    head = f"{'配置':<34} {'顺位':>7} {'Δ顺位':>8} {'t':>6} {'Δ奖励':>8} {'t':>6}"
    print(head)
    print("-" * len(head))
    for r in sorted(results, key=lambda x: -x["d_reward"]):
        tag = " " if not (abs(r["d_reward"]) < 1e-9) else " ← 基准自己"
        print(f"{str(r['cfg']):<34} {r['rank']:>7.4f} {r['d_rank']:>+8.4f} "
              f"{r['t_rank']:>+6.2f} {r['d_reward']:>+8.3f} {r['t_reward']:>+6.2f}{tag}")

    if log:
        with open(log, "w", encoding="utf-8") as fh:
            fh.write("cfg\trank\tscore\treward\td_rank\tt_rank\td_score\tt_score\t"
                     "d_reward\tt_reward\n")
            for r in results:
                name = ",".join(f"{k}={v}" for k, v in r["cfg"].items())
                fh.write(f"{name}\t{r['rank']:.6f}\t{r['score']:.3f}\t"
                         f"{r['reward']:.6f}\t{r['d_rank']:.6f}\t{r['t_rank']:.4f}\t"
                         f"{r['d_score']:.3f}\t{r['t_score']:.4f}\t"
                         f"{r['d_reward']:.6f}\t{r['t_reward']:.4f}\n")
        print(f"\n逐配置配对差已写入 {log}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
