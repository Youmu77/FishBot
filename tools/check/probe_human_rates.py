#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人类牌谱的基础率：立直、和了、副露，每局 / 每座位·每局两个口径。

## 为什么要这个

`待办事项.md` 里一直写着 bot 基线「立直 26.2%」，但**没写它是哪个口径**。
`quad.py` 算的是 `riichis / kyoku`——**该座位每局立直多少次**，也就是
「一个座位在一局里立直的概率」。这个数不能直接和「每局平均几家立直」比，
也不能和「立直率」这种团战统计比。

2026-12-11 用户质疑「人类立直率应该没有 26.2%」，一查才发现口径从来没对过。
这个脚本把两个口径**并排打出来**，以后引用基线时不再靠记忆。

## 口径

    kyoku                 一场里 `start_kyoku` 的个数
    reach / kyoku         每局立直次数（最多 4，四家合计）
    reach / (kyoku × 4)   **每座位每局立直概率** ← `quad.py` 那一列同口径
    hora  / kyoku         每局和了次数
    meld  / kyoku         每局副露次数（吃碰明杠，不含暗杠加杠）

    python tools/check/probe_human_rates.py            # 全量
    python tools/check/probe_human_rates.py 2000
"""
from __future__ import annotations

import concurrent.futures as cf
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjlog2mjai import parse                             # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"
MELD_KINDS = ("chi", "pon", "daiminkan")


def scan_file(path_str: str) -> tuple[int, int, int, int, int]:
    """(局数, 立直, 和了, 副露, 流局)。"""
    try:
        events, _warns = parse(Path(path_str).read_bytes())
    except Exception:                                     # noqa: BLE001
        return 0, 0, 0, 0, 0
    k = r = h = m = ry = 0
    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            k += 1
        elif t == "reach":
            r += 1
        elif t == "hora":
            h += 1
        elif t in MELD_KINDS:
            m += 1
        elif t == "ryukyoku":
            ry += 1
    return k, r, h, m, ry


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    n = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    files = sorted(CORPUS.glob("*.mjlog"))
    if n:
        files = files[:n]
    if not files:
        print(f"语料为空：{CORPUS}")
        return 1

    K = R = H = M = Y = 0
    workers = min(16, os.cpu_count() or 1)
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for k, r, h, m, y in ex.map(scan_file, [str(p) for p in files],
                                    chunksize=16):
            K += k
            R += r
            H += h
            M += m
            Y += y

    if not K:
        print("没有局")
        return 1

    print(f"\n{len(files):,} 份牌谱，{K:,} 局（每份 {K / len(files):.1f} 局）\n")
    print("| 量 | 每局 | 每座位·每局 |")
    print("|---|---|---|")
    print(f"| 立直 | {R / K:.4f}（{R:,} 次） | **{R / (K * 4):.4f}** |")
    print(f"| 和了 | {H / K:.4f}（{H:,} 次） | {H / (K * 4):.4f} |")
    print(f"| 副露 | {M / K:.4f}（{M:,} 次） | {M / (K * 4):.4f} |")
    print(f"| 流局 | {Y / K:.4f}（{Y:,} 次） | — |")
    print()
    print("`quad.py` 的「立直」那一列是 `riichis / kyoku`，统计的是**一个座位**"
          "每局立直多少次，所以对标的是右侧那列。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
