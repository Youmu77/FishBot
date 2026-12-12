#!/usr/bin/env python3
"""同时跑 8~12 个拟真对局实例：验稳定性，顺手把决策依据日志收下来。

    python tools/game/bench_instances.py            默认 8 个实例 × 2 场
    python tools/game/bench_instances.py 12 3       12 个实例 × 3 场
    python tools/game/bench_instances.py 12 3 --no-log

和 `bench_concurrent.py` 的分工：

- 那个比「串行 / 线程 / 进程」三种方式的速度，回答**怎么并行最快**；
- 这个只问一件事：**并行 N 个实例稳不稳**，外加把 `meta` 日志收下来。

「拟真对局」= `riichienv` 真引擎跑完整半庄，座位 0 是我们自己的 bot，
座位 1/2/3 是引擎自带的简化代理。所以每一局都有真实的鸣牌、立直、放铳。

## 为什么要开日志跑

调度是确定性的，同一批 seed 跑几遍结果一样——所以**日志可以当基线用**：
下一版改了权重或者范围，拿两批日志 diff，看有多少个决策点换了选择。
这比「看分数变没变」敏感得多：分数是几百个决策叠出来的，一个决策点变了
在分数上根本看不出来。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import concurrent.futures as cf
import json
import os
import time

from mjbot.paths import ARTIFACTS

from run_env import play_one

LOG_ROOT = ARTIFACTS / "meta-logs"


def _init_worker(log_dir: str | None) -> None:
    """每个子进程启动时调一次。

    必须在**子进程里**配 meta：模块在 import 那一刻就把环境变量读成了常量，
    父进程再设 `os.environ` 对已经跑起来的解释器没用。
    """
    if log_dir:
        from mjbot import meta
        meta.configure(enable=True, log_path=log_dir)


def work(seed: int) -> dict:
    r = play_one(seed)
    return {
        "seed": seed,
        "steps": r["steps"],
        "decisions": r["decisions"],
        "errors": len(r["errors"]),
        "illegal": r["illegal"],
        "score_sum": sum(r["scores"]),
        "scores": r["scores"],
        "ranks": r["ranks"],
    }


def scan_logs(log_dir: Path) -> tuple[int, int, list[str]]:
    """数日志：几个文件、几行、有多少行是坏的。

    坏行专门数——并发写同一个文件时最容易出这种事，而它不报错，
    只是让后面所有分析都少一截。
    """
    files = sorted(log_dir.glob("meta-*.jsonl"))
    lines = bad = 0
    samples: list[str] = []
    for p in files:
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            lines += 1
            try:
                json.loads(line)
            except json.JSONDecodeError as exc:
                bad += 1
                if len(samples) < 3:
                    samples.append(f"{p.name}:{i} {exc.msg}")
    return len(files), lines, samples if bad else []


def main() -> int:
    argv = sys.argv[1:]
    # 先把带值的选项摘出去。`--tag foo 12 3` 里 foo 不是位置参数，留在 argv 里
    # 会把 12 和 3 往后挤，两个位置参数就都读不到了。
    rest: list[str] = []
    use_log = True
    tag = ""
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--tag":
            if i + 1 >= len(argv):
                print("--tag 后面要跟一个名字")
                return 2
            tag = argv[i + 1]
            i += 2
            continue
        if a == "--no-log":
            use_log = False
            i += 1
            continue
        rest.append(a)
        i += 1
    n_inst = int(rest[0]) if rest and rest[0].isdigit() else 8
    per = int(rest[1]) if len(rest) > 1 and rest[1].isdigit() else 2

    total = n_inst * per
    seeds = [6000 + i for i in range(total)]
    name = f"{n_inst}x{per}" + (f"-{tag}" if tag else "")
    log_dir = LOG_ROOT / name if use_log else None
    if log_dir:
        log_dir.mkdir(parents=True, exist_ok=True)
        for old in log_dir.glob("meta-*.jsonl"):
            old.unlink()

    cores = os.cpu_count() or 1
    print(f"并发实例 {n_inst}，每个 {per} 场，共 {total} 场")
    print(f"机器 {cores} 核{'（超订，会排队但不影响正确性）' if n_inst > cores else ''}")
    print(f"日志 {'→ ' + str(log_dir) if log_dir else '关'}\n")

    t0 = time.perf_counter()
    with cf.ProcessPoolExecutor(
        max_workers=n_inst,
        initializer=_init_worker,
        initargs=(str(log_dir) if log_dir else None,),
    ) as ex:
        results = list(ex.map(work, seeds))
    elapsed = time.perf_counter() - t0

    bad = [r for r in results if r["errors"] or r["illegal"] or r["score_sum"] != 100000]
    print(f"墙钟 {elapsed:6.2f} 秒   {total / elapsed:5.2f} 场/秒   "
          f"{len(results)}/{total} 场跑完")
    print(f"错误场次 {len(bad)}   分数守恒 "
          f"{sum(1 for r in results if r['score_sum'] == 100000)}/{total}")
    dec = sum(r["decisions"] for r in results)
    print(f"总决策 {dec} 次   平均 {dec / max(total, 1):.0f} 次/场")

    ok = not bad
    if log_dir:
        nf, nl, samples = scan_logs(log_dir)
        print(f"\n日志 {nf} 个文件，{nl} 行，坏行 {len(samples)}")
        for s in samples:
            print(f"   {s}")
        if nf == 0 or nl == 0:
            ok = False
        # 只有「自己摸牌打哪张」和「鸣完打哪张」写日志，`opp_discard` 不写。
        # 实测一场半庄约 105 条，这里按 50 留余量。
        if nl < total * 50:
            print(f"   ⚠ 行数明显偏少（{nl} < {total * 50}），有进程没写日志")
            ok = False

    if bad:
        print("\n出错的场次：")
        for r in bad[:5]:
            print(f"   seed {r['seed']}: 错误 {r['errors']} 非法 {r['illegal']} "
                  f"分数和 {r['score_sum']}")
    print()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
