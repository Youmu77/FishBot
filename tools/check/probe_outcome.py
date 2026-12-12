#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一局对一个座位的**六种结局**，人类和 bot 同一套口径。

## 为什么有这一个

`baseline.py` 那一栏只给 0 号位对三个 SimpleAgent 的数字，`quad.py` 只给顺位。
两处都说不了「一局里到底发生了什么」——而 2026-12-11 那个虚高 30 个点的流局率，
就是没人把结局摊开看过。

六类互斥且穷尽，合计恒等于局数：

    自摸 / 荣和 / 放铳 / 被自摸 / 横移动 / 流局

## 口径

- 四席**合计**（分母是「局数 × 4」），所以可以和人类直接比——人类那边也是四家。
- `baseline.py` 的口径是「0 号位 vs 3 个 SimpleAgent」，**两份不能混着引**：
  那边的「被自摸」「横移动」天然偏高，因为对手是不防守的 SimpleAgent。
- 实现在 `tools/game/outcome.py`，`baseline.py` / `probe_meld_outcome.py`
  用的是同一个函数。

    python tools/check/probe_outcome.py            # 人类全量
    python tools/check/probe_outcome.py 3000       # 人类前 3000 份
    python tools/check/probe_outcome.py --bot 200  # bot 自对抗（四席同配置 `all`）
"""
from __future__ import annotations

import concurrent.futures as cf
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
for _sub in ("corpus", "game", "tune", "check"):
    sys.path.insert(0, str(ROOT / "tools" / _sub))

from mjlog2mjai import parse                                     # noqa: E402
from outcome import (DEAL_IN, DRAW, KINDS, LABELS, PASS, RON_WIN,  # noqa: E402
                     TSUMO_LOSS, TSUMO_WIN, count_endings)

CORPUS = ROOT / "牌谱" / "human_new"


def scan_human(path_str: str) -> Counter:
    try:
        events, _warns = parse(Path(path_str).read_bytes())
    except Exception:                                     # noqa: BLE001
        return Counter()
    return count_endings(events)


def scan_bot(seed: int) -> Counter:
    from duel import _cfg
    from run_env import play_lineup

    cfg = _cfg("all")
    #: `keep_log=True` 才把全量 mjai 事件带回来（字段名是 `mjai_log`，
    #: `events` 那是 `play_one` 那边的）。日志在本进程里用完就丢。
    r = play_lineup(seed, {s: cfg for s in range(4)}, keep_log=True)
    return count_endings(r["mjai_log"])


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    args = sys.argv[1:]
    bot = "--bot" in args
    if bot:
        args.remove("--bot")
    n = int(args[0]) if args else (200 if bot else 0)
    workers = min(16, os.cpu_count() or 1)

    if bot:
        from seeds import seeds as _seeds
        seeds_ = list(_seeds(n))
        with cf.ProcessPoolExecutor(max_workers=workers) as ex:
            parts = list(ex.map(scan_bot, seeds_, chunksize=2))
        src = f"bot {n} 场（四席同配置 `all`，种子 9700+37k）"
    else:
        files = sorted(CORPUS.glob("*.mjlog"))
        if n:
            files = files[:n]
        if not files:
            print(f"语料为空：{CORPUS}")
            return 1
        with cf.ProcessPoolExecutor(max_workers=workers) as ex:
            parts = list(ex.map(scan_human, [str(p) for p in files], chunksize=16))
        src = f"人类 {len(files):,} 份牌谱"

    agg: Counter = Counter()
    for p in parts:
        agg.update(p)

    total = agg.total()
    if not total:
        print("没有数到任何一局")
        return 1
    kyoku = total / 4
    print(f"\n{src}\n")
    print("## 一局对一个座位的六种结局（四席合计）\n")
    print("| 结局 | 占比 | 说明 |")
    print("|---|---|---|")
    _note = {
        TSUMO_WIN: "自己自摸和牌",
        RON_WIN: "自己荣和",
        DEAL_IN: "别人荣和，点炮的是他",
        TSUMO_LOSS: "别人自摸，他付点",
        PASS: "别人荣和，他既没和也没放铳（**不是流局**）",
        DRAW: "这一局真的流了",
    }
    for k in KINDS:
        print(f"| {LABELS[k]} | {agg[k] / total:.1%} | {_note[k]} |")
    print(f"| **合计** | **{sum(agg[k] for k in KINDS) / total:.1%}** | "
          f"{kyoku:,.0f} 局 × 4 座 |")

    print()
    print(f"- 和了率（每座·局）：{(agg[TSUMO_WIN] + agg[RON_WIN]) / total:.2%}"
          f"（自摸 {agg[TSUMO_WIN] / total:.2%} / 荣和 {agg[RON_WIN] / total:.2%}）")
    print(f"- 流局率（每局）：{agg[DRAW] / total:.2%}")
    print(f"- 和了里的自摸占比："
          f"{agg[TSUMO_WIN] / (agg[TSUMO_WIN] + agg[RON_WIN]):.1%}")
    print(f"- 放铳 / 被自摸：{agg[DEAL_IN] / agg[TSUMO_LOSS]:.2f}"
          f"（四家对称时「被自摸」约是「自摸」的 3 倍）")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
