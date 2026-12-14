#!/usr/bin/env python3
"""单步决策耗时分布：p50 / p75 / p90 / p99 / p99.5 / max。

    python tools/game/bench_step.py 200                    # 单座位（play_one）
    python tools/game/bench_step.py 100 --lineup           # 四席全 bot（play_lineup）
    python tools/game/bench_step.py 100 --lineup --workers 12 --deep2

## 量的是哪一段

`BotSeat.act` 里 `decide()` 那一段，一个决策点一次。**不含**引擎推进，也不含
`mjai` 回执映射——那两段和 bot 的思考无关，混进来只会把分位拉平。

## 两种口径

* 默认 `play_one`：只有 0 号座位是我们的 bot，其余三家是 SimpleAgent，
  每场决策数只有四席口径的四分之一。
* `--lineup`：四席全是我们自己的 bot（`quad.py` / `duel.py` 实际跑的形态）。
  **要回答「跑 600 半庄要等多久」必须用这个口径**，单座位口径只量到四分之一
  的决策量。

## 并发与 deep2

`--workers N` 开 `ProcessPoolExecutor`：一场一个任务，结果按场回收。**这时候的
分位不能当单步成本看**——N 个进程抢同一批核，每个 `decide()` 都被拖慢，这个
口径的有效数字是「场/秒」和「决策/秒」（真实扫参吞吐）。

`--deep2` 把 `ValueConfig.deep2` 打开（打完两向听也展开），历史记录约 2×。只配
`--lineup` 用。

## 为什么看分位不看平均

平均值会被长尾吃掉，而这套 bot 的成本几乎全在长尾：大部分决策就是给十几张
候选打个分，快得很；少数决策要枚举听牌、算三家危险度、跑副露判据，慢一个
数量级。**p99 才是「会不会卡」的那个数**，p50 只说明「平时多快」。

## 单进程才量得准单步

单进程跑时才是真实单步成本，`--workers 1` 是默认。多进程那一档是给吞吐用的，
不是给分位用的。
"""

from __future__ import annotations

import concurrent.futures as cf
import dataclasses
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "tools" / "tune"))       # duel._cfg

from run_env import SEED_STRIDE, play_lineup, play_one  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


#: `initializer` 建好的四席配置。`None` = 还没建（单座位口径不用）。
_SEATS: dict | None = None


def _init_cfg(kind: str, pool_k: int = -1) -> None:
    """每个 worker 进程启动时建一次四席配置（`play_lineup` 按步切换全局）。

    `kind`：`all` = 出厂 `all`；`deep2` = 再把 `ValueConfig.deep2` 打开
    （`value.py:663` 那一档，打完两向听也展开两向听之后的搭子）。

    `pool_k` 给 ≥0 时覆盖 `Weights.pool_k`（候选池半径，默认 2）。**这会改行为**，
    只用来量「候选数」这一项在总耗时里占多少；判定棋力要走 2v2 / group 4。
    """
    global _SEATS
    from duel import _cfg
    from mjbot import rule

    cfg = _cfg("all")
    if kind == "deep2":
        cfg = cfg[:8] + (dataclasses.replace(cfg[8], deep2=True),) + cfg[9:]
    if pool_k >= 0:
        #: `_cfg("all")` 的第 8 格（index 7）是 `None`（= `rule.reset()` 回出厂值），
        #: 不是实例，所以要自己造一份：出厂值 + 只换 `pool_k`。
        cfg = cfg[:7] + (dataclasses.replace(rule.DEFAULT_WEIGHTS,
                                              pool_k=pool_k),) + cfg[8:]
    _SEATS = {s: cfg for s in range(4)}


def _play(seed: int) -> dict:
    """跑一场四席，只把要汇总的东西带回去。"""
    assert _SEATS is not None
    r = play_lineup(seed, _SEATS)
    out_times: list[float] = []
    decisions = 0
    for st in r["seats"].values():
        out_times.extend(st["step_times"])
        decisions += st["decisions"]
    return {"times": out_times, "decisions": decisions, "kyoku": r["n_kyoku"]}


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
    argv = sys.argv[1:]
    lineup = "--lineup" in argv
    deep2 = "--deep2" in argv
    workers = 1
    pool_k = -1
    if "--workers" in argv:
        j = argv.index("--workers")
        if j + 1 >= len(argv):
            raise SystemExit("--workers 后面要跟进程数")
        workers = int(argv[j + 1])
        del argv[j:j + 2]
    if "--pool-k" in argv:
        j = argv.index("--pool-k")
        if j + 1 >= len(argv):
            raise SystemExit("--pool-k 后面要跟半径")
        pool_k = int(argv[j + 1])
        del argv[j:j + 2]
    argv = [a for a in argv if a not in ("--lineup", "--deep2")]
    n = int(argv[0]) if argv else 200
    base = int(argv[1]) if len(argv) > 1 else 30000

    if (deep2 or workers > 1) and not lineup:
        raise SystemExit("--deep2 / --workers 只配 --lineup（四席口径）用")

    kind = ("deep2" if deep2 else "all") if lineup else ""
    tag = f"四席全 bot（{kind}）" if lineup else "单座位（其余三家 SimpleAgent）"
    if pool_k >= 0:
        tag += f"，pool_k={pool_k}（覆盖）"

    print(f"{n} 场，{tag}，{workers} 进程，seed {base} 起步长 {SEED_STRIDE}……"
          f"（{time.strftime('%Y-%m-%d %H:%M')} 开始）", flush=True)

    times: list[float] = []
    decisions = 0
    kyoku = 0
    seeds = [base + SEED_STRIDE * i for i in range(n)]

    def take(part: dict) -> None:
        nonlocal decisions, kyoku
        times.extend(part["times"])
        decisions += part["decisions"]
        kyoku += part["kyoku"]

    def tick(i: int) -> None:
        if i % 10 == 0 or i == n:
            print(f"  …{i}/{n} 场，已收 {len(times):,} 个决策，"
                  f"{time.perf_counter() - wall0:.0f} 秒", flush=True)

    wall0 = time.perf_counter()
    if workers > 1:
        with cf.ProcessPoolExecutor(max_workers=workers, initializer=_init_cfg,
                                    initargs=(kind, pool_k)) as ex:
            for i, part in enumerate(ex.map(_play, seeds), 1):
                take(part)
                tick(i)
    elif lineup:
        _init_cfg(kind, pool_k)
        for i, seed in enumerate(seeds, 1):
            take(_play(seed))
            tick(i)
    else:
        for i, seed in enumerate(seeds, 1):
            r = play_one(seed)
            times.extend(r["step_times"])
            decisions += r["decisions"]
            tick(i)

    wall = time.perf_counter() - wall0
    if not times:
        print("一个决策都没收到，检查 play_one 的 bot_seat")
        return 1

    if workers > 1:
        print(f"\n并发 {workers} 进程：分位受抢核影响、比单进程偏高，"
              f"「场/秒」才是这个口径的有效数字")
    print("\n| 指标 | 毫秒 |")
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
    if kyoku:
        print(f"局数 {kyoku:,}　{wall / n:.2f} 秒/场　"
              f"{wall / kyoku * 1000:.0f} 毫秒/局")
    return 0


if __name__ == "__main__":
    sys.exit(main())
