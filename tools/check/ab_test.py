#!/usr/bin/env python3
"""A/B：同一批 seed，两种配置各跑一遍，比**对局结果**而不是日志。

    python tools/check/ab_test.py 200          200 场 × 2 组
    python tools/check/ab_test.py 200 20       200 场，20 并发
    python tools/check/ab_test.py 200 --exit-need 3   顺带把场况阈值钉成 3

## 为什么不能只看日志

日志能证明「改动生效了」，证明不了「改动是好的」。范围收紧之后 bot 会放着
26 分的牌去打 11 分的安全牌——那在日志里看着很对，但如果它其实是在**无谓地
放弃速度**，只有对局结果能揭穿。

## 怎么读结果

座位 0 是我们，1/2/3 是引擎自带的简化代理。所以看的是：

    平均得分 / 平均顺位     整体强弱
    一位率 / 四位率         激进还是保守——收紧防守通常降四位率，也可能降一位率
    得分标准差              波动

**样本量**：200 场下，平均顺位差 0.05 以内基本是噪声。想看清楚得 1000 场以上。
这个脚本的意义是给出方向，不是给出结论。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
#: `run_env` 住在 tools/game/，子进程重新 import 这个模块时也要能找到它。
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import concurrent.futures as cf
import statistics


def _init_worker(enable_scope: bool, step_out: float | None = None) -> None:
    from mjbot import scope
    if enable_scope and step_out is not None:
        scope.configure(cfg=scope.ScopeConfig(enabled=True, step_out=step_out))
    else:
        scope.configure(enabled=enable_scope)
    from run_env import play_one  # noqa: F401  把启动成本算进去


def work(seed: int) -> dict:
    from run_env import play_one
    r = play_one(seed)
    return {
        "seed": seed,
        "scores": r["scores"],
        "ranks": r["ranks"],
        "errors": len(r["errors"]),
        "illegal": r["illegal"],
    }


def summarize(rows: list[dict], label: str) -> dict:
    me = [r["scores"][0] for r in rows]
    rank = [r["ranks"][0] for r in rows]
    n = len(rows)
    distinct = [sum(1 for x in rank if x == k) / n * 100 for k in (1, 2, 3, 4)]
    bad = sum(1 for r in rows if r["errors"] or r["illegal"])
    print(f"{label}")
    print(f"  场数 {n}   错误 {bad}")
    print(f"  平均得分 {sum(me) / n:8.0f}   标准差 {statistics.pstdev(me):7.0f}")
    print(f"  平均顺位 {sum(rank) / n:6.3f}   "
          f"一位 {distinct[0]:.1f}%  二位 {distinct[1]:.1f}%  "
          f"三位 {distinct[2]:.1f}%  四位 {distinct[3]:.1f}%")
    return {"mean": sum(me) / n, "rank": sum(rank) / n,
            "first": distinct[0], "last": distinct[3], "sd": statistics.pstdev(me)}


def main() -> int:
    argv = sys.argv[1:]
    # 先摘掉带值的选项，剩下的才按位置读。否则 `--step-out 0` 里那个 0 会被
    # 当成并发数——结果还是对的，只是悄悄把 16 个进程变成 0 个。
    rest: list[str] = []
    step_out = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--step-out":
            if i + 1 >= len(argv):
                print("--step-out 后面要跟一个数")
                return 2
            step_out = float(argv[i + 1])
            i += 2
            continue
        rest.append(a)
        i += 1
    n = int(rest[0]) if rest and rest[0].isdigit() else 200
    workers = int(rest[1]) if len(rest) > 1 and rest[1].isdigit() else 16
    seeds = [9000 + i for i in range(n)]

    label_b = f"B 开范围（step_out={step_out}）" if step_out is not None else "B 开范围"
    print(f"{n} 场 × 2 组，{workers} 并发\n")

    out = {}
    for label, enable, en in (("A 基线（范围关）", False, None), (label_b, True, step_out)):
        with cf.ProcessPoolExecutor(max_workers=workers,
                                    initializer=_init_worker,
                                    initargs=(enable, en)) as ex:
            rows = list(ex.map(work, seeds))
        out[label] = summarize(rows, label)
        print()

    a, b = out["A 基线（范围关）"], out[label_b]
    print("=" * 52)
    print(f"平均得分  {a['mean']:7.0f} → {b['mean']:7.0f}   "
          f"{b['mean'] - a['mean']:+7.0f}")
    print(f"平均顺位  {a['rank']:7.3f} → {b['rank']:7.3f}   "
          f"{b['rank'] - a['rank']:+7.3f}  （越小越好）")
    print(f"一位率    {a['first']:6.1f}% → {b['first']:6.1f}%   "
          f"{b['first'] - a['first']:+6.1f}pp")
    print(f"四位率    {a['last']:6.1f}% → {b['last']:6.1f}%   "
          f"{b['last'] - a['last']:+6.1f}pp  （越小越好）")
    print()
    print(f"样本 {n} 场：平均顺位差 0.05 以内基本是噪声。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
