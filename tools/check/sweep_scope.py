#!/usr/bin/env python3
"""扫几组 `ScopeConfig`，看范围与滞回到底改了什么。

    python tools/check/sweep_scope.py            # 每组 24 场
    python tools/check/sweep_scope.py 48         # 每组 48 场

和 `meta_diff.py` 的分工：那个比**两批已有日志**，这个**现跑几组配置**再比。
`MJ_SCOPE` 环境变量只能开和关，试不了 `step_in=0.5` 这种中间值，所以要一个能
把配置传进 worker 的入口。

每组配置跑同一批 seed（6000 起），日志落到
`artifacts/meta-logs/sweep-<名字>/`，跑完马上读回来统计。

## 要看的三个数

- **守势比例**：有多少个决策发生在 `level > 0`。太少了说明进守条件太严。
- **池子空的比例**（`fell_back`）：范围一个候选都不剩、退回全集。**这个数高就
  等于范围没开**——日志里 `blocked` 有内容、选中的也不是最高分，看着像在起作用，
  实际是空的。
- **平均让出分**（`top[0]` 减选中那张）：范围让它放弃了多少牌效。太小说明拦的
  都是本来就该打的，白设一道闸。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import concurrent.futures as cf
import json
import os
import time
from collections import Counter

from mjbot.paths import ARTIFACTS
from mjbot.scope import ScopeConfig

LOG_ROOT = ARTIFACTS / "meta-logs"

#: (名字, 配置)。`None` = 完全不碰，当基线。
CONFIGS: list[tuple[str, ScopeConfig | None]] = [
    ("关", None),
    ("默认", ScopeConfig(enabled=True)),
    ("渐变0.5", ScopeConfig(enabled=True, step_in=0.5, step_out=0.5)),
    # 三家一起收死 = 12-07 之前的行为，留着当对照：它会让池子空掉
    ("三家都收", ScopeConfig(enabled=True, danger_cap_defend_other=0.0)),
    ("威胁方许筋", ScopeConfig(enabled=True, danger_cap_defend=1.0)),
]


def _init_worker(cfg: ScopeConfig | None, log_dir: str | None) -> None:
    """子进程起步时把配置灌进去。

    **必须在子进程里做**：`scope.SCOPE_DEFAULT` 是模块级常量，父进程改了
    对已经起来的解释器没用（和 `meta.configure` 同一个道理）。
    """
    if cfg is not None:
        from mjbot import scope
        scope.configure(cfg=cfg)
    if log_dir:
        from mjbot import meta
        meta.configure(enable=True, log_path=log_dir)


def work(seed: int) -> dict:
    from run_env import play_one
    r = play_one(seed)
    return {"decisions": r["decisions"], "errors": len(r["errors"]),
            "illegal": r["illegal"], "score_sum": sum(r["scores"])}


def stats(log_dir: Path) -> dict:
    """读回这一组的日志，算那几个数。"""
    rows = []
    for p in sorted(log_dir.glob("meta-*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    n = len(rows)
    if not n:
        return {"n": 0}

    levels = [round(float(r.get("scope_level") or 0), 3) for r in rows]
    in_def = sum(1 for x in levels if x > 0)
    #: 只在「范围真的在管」的行里统计池子空没空
    guarded = [r for r in rows if r.get("n_allowed") is not None]
    empty = sum(1 for r in guarded if r.get("fell_back"))
    gaps = [r["top"][0]["score"] - r["chosen_score"] for r in rows
            if r.get("top") and r.get("chosen_score") is not None]
    worst = Counter(max(r["chosen_danger"]) for r in rows if r.get("chosen_danger"))
    return {
        "n": n,
        "in_def_pct": in_def / n * 100,
        "avg_level": sum(levels) / n,
        "n_levels": len(set(levels)),
        "guarded": len(guarded),
        "empty_pct": (empty / len(guarded) * 100) if guarded else 0.0,
        "gap_avg": (sum(gaps) / len(gaps)) if gaps else 0.0,
        "gap_pct": (sum(1 for g in gaps if g > 1e-9) / len(gaps) * 100) if gaps else 0.0,
        "worst": worst,
    }


def main() -> int:
    n_games = int(sys.argv[1]) if len(sys.argv) > 1 else 24
    seeds = [6000 + i for i in range(n_games)]
    cores = os.cpu_count() or 1
    workers = min(16, n_games, cores)
    print(f"每组 {n_games} 场（seed {seeds[0]}~{seeds[-1]}），{workers} 个进程\n")

    table = []
    for name, cfg in CONFIGS:
        log_dir = LOG_ROOT / f"sweep-{name}"
        log_dir.mkdir(parents=True, exist_ok=True)
        for old in log_dir.glob("meta-*.jsonl"):
            old.unlink()

        t0 = time.perf_counter()
        with cf.ProcessPoolExecutor(
            max_workers=workers,
            initializer=_init_worker,
            initargs=(cfg, str(log_dir)),
        ) as ex:
            results = list(ex.map(work, seeds))
        dur = time.perf_counter() - t0

        bad = sum(1 for r in results if r["errors"] or r["illegal"]
                  or r["score_sum"] != 100000)
        st = stats(log_dir)
        st["name"] = name
        st["bad"] = bad
        st["dur"] = dur
        table.append(st)
        print(f"  {name:<8} {dur:5.2f}s  {st['n']:5d} 行  错 {bad}")

    print("\n| 配置 | 决策点 | 守势占比 | 平均档位 | 档位数 | 池子空 | 让出分 | 让出行 | 都没 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for st in table:
        if not st["n"]:
            continue
        w2 = st["worst"].get(2, 0) / st["n"] * 100
        print(f"| {st['name']} | {st['n']} | {st['in_def_pct']:.1f}% | "
              f"{st['avg_level']:.3f} | {st['n_levels']} | "
              f"{st['empty_pct']:.1f}% | {st['gap_avg']:.2f} | "
              f"{st['gap_pct']:.1f}% | {w2:.1f}% |")
    return 0 if all(st["bad"] == 0 for st in table) else 1


if __name__ == "__main__":
    sys.exit(main())
