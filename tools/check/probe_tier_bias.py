# -*- coding: utf-8 -*-
"""`planner.tier_bias` 在实际对局里到底动没动决策。

    python tools/check/probe_tier_bias.py --n 200 --strength 1.4

## 为什么要这个探针

0.9.96 把 `tier_strength` 接进去之后跑了 group 24 四档（0.8 / 1.1 / 1.4 / 1.7），
战绩分不开。分不开有两种可能，**必须分清**：

1. 旋钮接上了，但判据边界上本来就没有可翻的决策（真的没效果）
2. 旋钮没接上 / 被前面的判据吃掉了（bug）

第 2 种尤其要查：`riichi.verdict` 的第一道是 `skip_han`——暗听 **6 番以上直接
不立直**。而 `tier_bias` 的档位表里 1.25（跳满）以上那几档全在 6 番以上，所以
**它们根本走不到 EV 判据**。这个探针把这个事实量出来。

## 统计什么

* `tier_bias` 被调用多少次（接线在不在）
* 其中返回恒等的比例（`aggr ≈ 1` 的场况占多少）
* **判据翻转率**：同一个决策用原 `bias` 和 `tier_bias` 之后的 `bias` 各判一次，
  结论不同的占比——这才是「旋钮动了没有」的直接度量
* 按 `han_open` 分桶，看翻转集中在哪一档
* `aggr` 的分布

## 口径

只 patch 两个函数（`planner.tier_bias` / `riichi.should_riichi`），别的一行不改。
单进程跑，`tier_bias` 和 `should_riichi` 在 `act.py` 里紧邻调用，按 `bias` 值配对。
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot import planner, riichi          # noqa: E402
from mjbot.score import hand_points        # noqa: E402


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200, help="半庄数")
    ap.add_argument("--seed", type=int, default=47283915)
    ap.add_argument("--step", type=int, default=7919)
    ap.add_argument("--strength", type=float, default=1.4)
    args = ap.parse_args()

    spec = ("gain_kan=3.2,gain_dahai=1.4,gain_meld=0.18,gain_riichi=1.8,"
            f"tier_strength={args.strength}")
    from tools.tune import quad
    cfg, _kw = quad._build(spec)

    pending = {"orig": None, "new": None}
    st = {
        "sr": 0, "tb": 0, "identity": 0, "moved": 0,
        "flip": 0, "to_on": 0, "to_off": 0,
        "han": Counter(), "aggr": Counter(), "tier": Counter(),
        "sr_han": Counter(), "flip_han": Counter(), "moved_han": Counter(),
        "aggr_moved": Counter(), "aggr_flip": Counter(),
    }

    _orig_tb = planner.tier_bias

    def tb(bias, aggr, han, fu, is_oya, strength):
        out = _orig_tb(bias, aggr, han, fu, is_oya, strength)
        st["tb"] += 1
        st["han"][han] += 1
        st["aggr"][round(aggr, 1)] += 1
        hp = hand_points(int(han), fu or 30, is_oya=is_oya, is_tsumo=False)
        st["tier"][round(planner._tier_of(hp), 2)] += 1
        if abs(out - bias) <= 1e-12 * max(1.0, abs(bias)):
            st["identity"] += 1
        else:
            st["moved"] += 1
            st["moved_han"][han] += 1
            st["aggr_moved"][round(aggr, 1)] += 1
        pending["orig"], pending["new"] = bias, out
        return out

    _orig_sr = riichi.should_riichi

    def sr(state, tile, han, fu=0, bias=1.0):
        ok = _orig_sr(state, tile, han, fu, bias=bias)
        st["sr"] += 1
        st["sr_han"][han] += 1
        if pending["orig"] is not None and abs(bias - pending["new"]) < 1e-12:
            bo = pending["orig"]
            ok0 = _orig_sr(state, tile, han, fu, bias=bo)
            if ok != ok0:
                st["flip"] += 1
                st["flip_han"][han] += 1
                if ok:
                    st["to_on"] += 1
                else:
                    st["to_off"] += 1
            pending["orig"] = None
            return ok
        return ok

    planner.tier_bias = tb
    riichi.should_riichi = sr

    from run_env import play_lineup
    for i in range(args.n):
        play_lineup(args.seed + args.step * i, {s: cfg for s in range(4)})

    planner.tier_bias = _orig_tb
    riichi.should_riichi = _orig_sr

    def pct(a, b):
        return f"{100.0 * a / b:.1f}%" if b else "—"

    print(f"\n{args.n} 半庄，tier_strength={args.strength}，种子 "
          f"{args.seed}+{args.step}k\n")
    print(f"should_riichi 调用   {st['sr']}")
    print(f"tier_bias 调用       {st['tb']}")
    print(f"  恒等               {st['identity']}（{pct(st['identity'], st['tb'])}）")
    print(f"  改动了 bias        {st['moved']}（{pct(st['moved'], st['tb'])}）")
    print()
    print(f"判据翻转             {st['flip']}（{pct(st['flip'], st['sr'])}）")
    print(f"  不立 → 立            {st['to_on']}")
    print(f"  立 → 不立            {st['to_off']}")

    print("\n按暗听番数：")
    print("| han | tier_bias 调用 | 改动 | 翻转 | should_riichi |")
    print("|---|---|---|---|---|")
    for h in sorted(set(st["han"]) | set(st["sr_han"])):
        print(f"| {h} | {st['han'].get(h, 0)} | {st['moved_han'].get(h, 0)} "
              f"| {st['flip_han'].get(h, 0)} | {st['sr_han'].get(h, 0)} |")

    print("\ntier 分布（改动的决策）：")
    for k in sorted(st["tier"]):
        print(f"  {k:>5}: {st['tier'][k]}")

    print("\naggr 分布（改动的决策）：")
    for k in sorted(st["aggr_moved"]):
        print(f"  {k:>5}: {st['aggr_moved'][k]}")

    print("\naggr 全部调用：")
    for k in sorted(st["aggr"]):
        print(f"  {k:>5}: {st['aggr'][k]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
