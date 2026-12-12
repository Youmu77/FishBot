#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人类和牌的**打点构成**：立直 / 默听 / 副露 三档各自的平均点数。

## 为什么有这一个

2026-12-11 用户问「推进型副露不足，是不是副露番数惩罚过重」之后，接着要拿
**bot 和人类的打点构成**对一下。打点这一维此前只有「平均打点 6603」一个数
（`baseline.py`），拆不开；而「副露比立直低多少」正好是判「番数惩罚 / 打点补偿」
够不够的直接证据。

## 口径

- 用 `hora` 事件的 `points`（`mjlog2mjai` 2026-12-11 起从 `<AGARI ten=>` 里取）。
  它是**纯番符点数，不含本场棒和立直棒**——本场棒是 300/本、立直棒是 1000/根，
  都不是「打点」，混进来会让立直的和牌系统性偏高（立直者自己的 1000 必定回收）。
  对账式：`deltas[actor] × 100 == points + 300 × 本场 + 1000 × 立直棒`。
- **立直**：和牌者在本局已有 `reach_accepted`。
- **副露**：本局有吃 / 碰 / 明杠。**暗杠和加杠不算**——手牌不亮，番数照算。
- **默听**：门清、没立直。
- 三档**互斥**，优先级 立直 > 副露 > 默听（立直者不可能有过副露）。
- **自摸和荣和分开列**：自摸是三家付，`points` 是总额（＝三家付出之和），
  天然比荣和高约 1/3 的**结构**差异，混在一起会把「谁更常自摸」读成「谁打点高」。

    python tools/check/probe_hora_value.py            # 全量语料
    python tools/check/probe_hora_value.py 2000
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
MELD_KINDS = frozenset(("chi", "pon", "daiminkan"))

#: 三档 × (自摸, 荣和) 的直方图。key = (档, "tsumo"|"ron") → [次数, 点数和]
BUCKETS = ("立直", "默听", "副露")


def scan_file(path_str: str) -> dict:
    try:
        events, _warns = parse(Path(path_str).read_bytes())
    except Exception:                                     # noqa: BLE001
        return {}
    out: dict[tuple[str, str], list[int]] = {}
    riichi = [False] * 4
    melded = [0] * 4
    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            riichi = [False] * 4
            melded = [0] * 4
            continue
        if t in ("reach", "reach_accepted"):
            a = ev.get("actor")
            if a is not None:
                riichi[int(a)] = True
            continue
        if t in MELD_KINDS:
            a = ev.get("actor")
            if a is not None:
                melded[int(a)] += 1
            continue
        if t != "hora":
            continue
        pts = ev.get("points")
        if not pts:
            continue
        a = int(ev["actor"])
        if riichi[a]:
            bucket = "立直"
        elif melded[a]:
            bucket = "副露"
        else:
            bucket = "默听"
        kind = "tsumo" if int(ev.get("target", a)) == a else "ron"
        cell = out.setdefault((bucket, kind), [0, 0])
        cell[0] += 1
        cell[1] += int(pts)
    return out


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

    agg: dict[tuple[str, str], list[int]] = {}
    workers = min(16, os.cpu_count() or 1)
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for got in ex.map(scan_file, [str(p) for p in files], chunksize=16):
            for k, v in got.items():
                cell = agg.setdefault(k, [0, 0])
                cell[0] += v[0]
                cell[1] += v[1]

    tot_n = sum(v[0] for v in agg.values())
    if not tot_n:
        print("没有和牌")
        return 1
    tot_pts = sum(v[1] for v in agg.values())

    def cell(b: str, k: str) -> tuple[int, int]:
        v = agg.get((b, k), [0, 0])
        return v[0], v[1]

    def fmt(n_: int, p_: int) -> str:
        return f"{p_ / n_:,.0f}" if n_ else "—"

    print(f"\n{len(files):,} 份牌谱，和牌 **{tot_n:,}** 次"
          f"（平均 {tot_pts / tot_n:,.0f} 点）\n")
    print("点数用 `hora.points`：**纯番符点数，不含本场棒和立直棒**。\n")

    print("## 表 1　三档的构成和打点（自摸荣和合并）\n")
    print("| 档 | 和牌数 | 占比 | 平均打点 |")
    print("|---|---|---|---|")
    for b in BUCKETS:
        n_ = sum(cell(b, k)[0] for k in ("tsumo", "ron"))
        p_ = sum(cell(b, k)[1] for k in ("tsumo", "ron"))
        if not n_:
            continue
        print(f"| {b} | {n_:,} | {n_ / tot_n:.1%} | **{p_ / n_:,.0f}** |")

    print("\n## 表 2　按自摸 / 荣和拆开\n")
    print("自摸的 `points` 是**三家付出之和**，所以量级天然比荣和高约 1/3"
          "——两行不能直接相减，只能同「和法」那一行内部比档位。\n")
    print("| 档 | 自摸数 | 自摸占比 | 自摸平均 | 荣和数 | 荣和占比 | 荣和平均 |")
    print("|---|---|---|---|---|---|---|")
    for b in BUCKETS:
        nt, pt = cell(b, "tsumo")
        nr, pr = cell(b, "ron")
        n_ = nt + nr
        if not n_:
            continue
        print(f"| {b} | {nt:,} | {nt / n_:.1%} | {fmt(nt, pt)} | "
              f"{nr:,} | {nr / n_:.1%} | {fmt(nr, pr)} |")

    print("\n## 表 3　同「和法」内部，三档相对平均打的倍数\n")
    print("以副露为 1.00。**这是判「副露番数惩罚够不够」时唯一能跨口径看的数**"
          "——自摸/荣和的比例差异被消掉了。\n")
    for k, label in (("tsumo", "自摸"), ("ron", "荣和")):
        base = cell("副露", k)
        if not base[0]:
            continue
        b_avg = base[1] / base[0]
        row = []
        for b in ("立直", "默听", "副露"):
            c = cell(b, k)
            row.append(f"{b} {c[1] / c[0] / b_avg:.2f}" if c[0] else f"{b} —")
        print(f"- **{label}**：{' / '.join(row)}（副露 {b_avg:,.0f} 点）")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
