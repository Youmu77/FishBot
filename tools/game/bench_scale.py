#!/usr/bin/env python3
"""进程池能开到多大：内存和吞吐两条线一起量。

    python tools/game/bench_scale.py 16 20 24 32

和 `bench_instances.py` 的分工：

- 那个验「12 个实例稳不稳」；
- 这个往上顶，回答**这台机器最多能同时开多少个**，以及瓶颈是核还是内存。

## 为什么内存要进程自己报

父进程去看子进程的 RSS 得靠 psutil 或者 WMI，两者都要额外依赖或者对不上时机
（子进程可能已经结束）。让 worker 在跑完之后自己读一次 WorkingSetSize，
数最准，而且不用装任何东西——`ctypes` 调 `GetProcessMemoryInfo` 就行。

读的是 **WorkingSetSize**（工作集），不是虚拟内存。虚拟地址空间在 64 位下
每个进程几个 GB 但没有实际占用，拿它算并发上限会得出荒谬的结论。

## 结论怎么读

- 核数才是吞吐的瓶颈：超过物理核之后，吞吐不升，单场耗时上升
- 内存是**能不能开**的门槛：每进程约 N MB × 并发数，超了就换页，那时候不是慢，
  是慢几十倍
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import concurrent.futures as cf
import ctypes
import os
import time
import ctypes.wintypes as wt


class _PMC(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("PageFaultCount", wt.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


_psapi = ctypes.WinDLL("psapi", use_last_error=True)
_psapi.GetProcessMemoryInfo.argtypes = [
    wt.HANDLE, ctypes.POINTER(_PMC), wt.DWORD]
_psapi.GetProcessMemoryInfo.restype = wt.BOOL
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.GetCurrentProcess.restype = wt.HANDLE


def rss_mb() -> float:
    """当前进程的工作集，MB。

    **必须显式设 `argtypes`。** ctypes 默认按 int 传参，64 位下指针会被截断，
    调用返回 0 但 `GetLastError` 也是 0——看起来「成功」，读出来全是 0。
    第一版就是这么静默失败的。
    """
    pmc = _PMC()
    pmc.cb = ctypes.sizeof(_PMC)
    if not _psapi.GetProcessMemoryInfo(
            _k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return pmc.WorkingSetSize / 1e6


def _init_worker(_=None) -> None:
    """把 `play_one` 的 import 成本算进内存里——它才是真实占用。"""
    import run_env  # noqa: F401


def work(seed: int) -> dict:
    from run_env import play_one
    t0 = time.perf_counter()
    r = play_one(seed)
    return {
        "seed": seed,
        "sec": time.perf_counter() - t0,
        "decisions": r["decisions"],
        "errors": len(r["errors"]),
        "illegal": r["illegal"],
        "score_sum": sum(r["scores"]),
        "rss_mb": rss_mb(),
    }


def run_round(n_inst: int, per: int, seeds: list[int]) -> dict:
    total = n_inst * per
    t0 = time.perf_counter()
    with cf.ProcessPoolExecutor(max_workers=n_inst, initializer=_init_worker) as ex:
        rows = list(ex.map(work, seeds))
    elapsed = time.perf_counter() - t0
    bad = [r for r in rows if r["errors"] or r["illegal"] or r["score_sum"] != 100000]
    # 同一进程跑多场时 RSS 报的是最后一场的值，取最大即可——它只会涨不会跌
    peak = max((r["rss_mb"] for r in rows), default=0)
    return {
        "n": n_inst, "total": total, "elapsed": elapsed,
        "throughput": total / elapsed,
        "per_game": elapsed / total,
        "peak_rss": peak,
        "est_total_gb": peak * n_inst / 1024,
        "bad": len(bad),
        "decisions": sum(r["decisions"] for r in rows),
    }


def main() -> int:
    args = [int(a) for a in sys.argv[1:] if a.isdigit()]
    rounds = args or [8, 12, 16, 20, 24, 32]
    per = 2

    cores = os.cpu_count() or 1
    print(f"机器 {cores} 逻辑核  单个 worker 跑 {per} 场\n")
    print(f"{'实例':>4} {'场数':>4} {'墙钟':>7} {'场/秒':>7} {'秒/场':>6} "
          f"{'单进程':>8} {'估算总量':>9} {'错误':>4}")
    print("-" * 66)

    out = []
    for n in rounds:
        seeds = [8000 + i for i in range(n * per)]
        r = run_round(n, per, seeds)
        out.append(r)
        print(f"{r['n']:4d} {r['total']:4d} {r['elapsed']:6.2f}s "
              f"{r['throughput']:7.2f} {r['per_game']:6.3f} "
              f"{r['peak_rss']:7.0f}M {r['est_total_gb']:8.2f}G {r['bad']:4d}")

    # 结论
    print()
    base = out[0]
    print(f"以 {base['n']} 实例为基准：")
    for r in out[1:]:
        print(f"  {r['n']:2d} 实例：吞吐 {r['throughput'] / base['throughput']:4.2f}×，"
              f"秒/场 {r['per_game']:.3f}（基准 {base['per_game']:.3f}）")
    peak_n = max(out, key=lambda r: r["throughput"])
    print(f"\n吞吐最高在 {peak_n['n']} 实例（{peak_n['throughput']:.2f} 场/秒）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
