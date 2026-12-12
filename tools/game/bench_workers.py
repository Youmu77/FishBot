#!/usr/bin/env python3
"""workers 扫一遍：多开进程到什么时候不再变快。

    python tools/game/bench_workers.py 72

## 这台机器的上限

20 个物理核、20 线程（Arrow Lake，8 P + 12 E，**没有超线程**）。所以
`workers ≤ 20` 是真并行，`> 20` 是超订——多出来的进程和别的抢核，通常
换不来时间，但 24 只超 20%，E 核慢、任务长短不齐的时候偶尔还能捞一点。

现在 `quad.py` / `duel.py` 都写死 `min(12, os.cpu_count())`，所以 12 是
默认值；要不要往上抬，取决于这张表。

## 为什么每档跑两遍、一遍正序一遍反序

`bench_layers.py` 那个教训：分块跑时同一档两次能差 40%，机器的时间漂移
比档间差还大。两遍取**较小值**——较小的那个更接近「没有别的进程来抢」。

## 确定性顺带验证

同一批种子在不同 workers 下必须逐场一致（局数、终局点数都对得上）。不一致
就是跨进程状态串扰，那并行这条路本身有问题，快多少都没意义。
"""
from __future__ import annotations

import concurrent.futures as cf
import os
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
ROOT = _HERE.parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "tune"))

import run_env                                   # noqa: E402
from duel import _cfg                            # noqa: E402

#: 模块级：Windows 上 `ProcessPoolExecutor` 走 spawn，子进程会重新 import
#: 这个模块，配置在这里建一次就够了（每场按步切给四个座位）。
CFG = _cfg("all")


def job(seed: int) -> tuple[int, tuple]:
    r = run_env.play_lineup(seed, {s: CFG for s in range(4)})
    return r["n_kyoku"], tuple(r["scores"])


def nop(_) -> int:
    return 1


def run_batch(w: int, seeds: list[int]) -> tuple[float, list]:
    t0 = time.perf_counter()
    with cf.ProcessPoolExecutor(max_workers=w) as ex:
        out = list(ex.map(job, seeds))
    return time.perf_counter() - t0, out


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    n = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 72
    workers = [int(x) for x in sys.argv[2].split(",")] if len(sys.argv) > 2 else \
        [8, 12, 16, 20, 24]
    seeds = [40000 + 100 * i for i in range(n)]
    cores = os.cpu_count() or 1

    #: 固定开销单独量：12 个空任务，每个 worker 都要 import 一遍项目。
    #: 小批量测试（几十场）时这一项能占掉一半墙钟，必须拆出来看。
    t0 = time.perf_counter()
    with cf.ProcessPoolExecutor(max_workers=12) as ex:
        list(ex.map(nop, range(12)))
    t_pool = time.perf_counter() - t0

    t0 = time.perf_counter()
    run_batch(12, seeds[:12])
    print(f"热身 {time.perf_counter() - t0:.1f} 秒（不计入）")
    print(f"机器 {cores} 核　每档 {n} 场　"
          f"进程池启动（12 worker，含各自 import）{t_pool:.1f} 秒\n")

    res: dict[int, list[float]] = {}
    prints: dict[int, list] = {}
    order = workers + list(reversed(workers))
    for pass_i, w in enumerate(order):
        dt, out = run_batch(w, seeds)
        res.setdefault(w, []).append(dt)
        prints.setdefault(w, []).append(out)
        tag = "正序" if pass_i < len(workers) else "反序"
        print(f"  workers {w:2d} {tag}  {dt:6.2f} 秒  "
              f"{n / dt:5.2f} 场/秒", flush=True)

    # 确定性：所有档的逐场结果必须一模一样
    ref_w = workers[0]
    ref = prints[ref_w][0]
    same = {w: all(o == ref for o in prints[w]) for w in workers}

    best = {w: min(v) for w, v in res.items()}
    base = best.get(12) or best[workers[0]]
    print(f"\n| workers | 墙钟 1 | 墙钟 2 | 取小 | 场/秒 | 对 12 的加速 | 逐场一致 |")
    print("|---|---|---|---|---|---|---|")
    for w in workers:
        v = res[w]
        print(f"| {w} | {v[0]:.1f} s | {v[1]:.1f} s | {best[w]:.1f} s | "
              f"{n / best[w]:.2f} | {base / best[w]:.2f}× | "
              f"{'是' if same[w] else '否！'} |")

    ideal = {w: min(w, cores) / min(12, cores) for w in workers}
    print(f"\n线性理想（按核数 {cores} 折算）："
          + "，".join(f"{w} → {ideal[w]:.2f}×" for w in workers))
    print(f"真实值相对线性理想："
          + "，".join(f"{w} → {base / best[w] / ideal[w]:.0%}" for w in workers))
    print(f"\n去掉启动开销后的纯计算加速："
          + "，".join(
              f"{w} → {(base - t_pool) / max(best[w] - t_pool, 0.01):.2f}×"
              for w in workers))
    return 0 if all(same.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
