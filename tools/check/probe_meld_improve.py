#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人类副露里，有多少是「不推进向听」的？它们在什么场况下出现？

## 要回答的假设

> `tenkei` 和 `route_cost_by_count` 都该受场上危险度影响；**越早、以改良为目的
> （不推进向听）的副露，权重越高。**

如果成立，那么在人类牌谱里应当看到：**早巡 + 低危险度时，「鸣完向听不掉」的副露
占比更高**；危险度一上来，人类就只肯为「真推进」的副露付钱了。

## 口径

- 只统计**实际被采用**的副露（`pon` / `chi` / `daiminkan`）。分母是「鸣了这一次」，
  不是「有鸣的机会」——`fit_meld.py` 那个候选口径会把没鸣的也算进去。
- `dsh = 鸣之前向听 − 鸣完打一张之后向听`。`dsh > 0` = 推进，`dsh == 0` = 原地
  （改良型），`dsh < 0` = 拆坏。
- 向听走 `shanten(hand, 4 − n_melds)`，和 `fit_meld.py` / `act._meld_prepare`
  同一口径。
- `threat` = 除自己外**立直或三副露**的家数，和 `fit_meld.py` 一致。

## 看什么

主表按 `turn 段 × threat 档` 交叉。**同一列上下比较**（威胁固定时看巡目），
**同一行左右比较**（巡目固定时看威胁）——只有左右那一半才是「危险度」的净效应。
上下那半会混进「手牌本来就没成型」的时间效应。

    python tools/check/probe_meld_improve.py            # 全量语料
    python tools/check/probe_meld_improve.py 2000
"""
from __future__ import annotations

import concurrent.futures as cf
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.shape import shanten                          # noqa: E402
from mjbot.tiles import counts_of, to_id                 # noqa: E402
from mjlog2mjai import parse                             # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

TURN_EDGES = ((1, 4), (5, 6), (7, 8), (9, 10), (11, 12), (13, 99))

#: 每种副露从手里拿走几张（被鸣的那张来自别人，不算）。
CONSUME = {"pon": 2, "chi": 2, "daiminkan": 3}


def turn_bucket(t: int) -> str:
    for lo, hi in TURN_EDGES:
        if lo <= t <= hi:
            return f"{lo}+" if hi == 99 else f"{lo}-{hi}"
    return "1-4"


def threat_bucket(n: int) -> str:
    return "0" if n == 0 else ("1" if n == 1 else "2+")


def scan_file(path: Path) -> tuple[Counter, Counter, Counter, Counter, Counter, Counter]:
    """返回 (每格的副露数, 其中「改良型」数, 其中「改听」数, 鸣前向听 × turn 段,
    按鸣前向听的改良数, 按鸣前向听的推进数)。

    **`dsh == 0` 要拆成两类**：
    - 改良型：`before > 0` 且 `after == before`——手牌还没听牌，鸣一口只换形状/进张；
    - 改听：`before == 0` 且 `after == 0`——已经听牌了，鸣一口换听牌张。
    后者不是「改良」，是定型之后的换法，和前者混在一起会把早巡的改良占比抬虚。

    第四个返回值是**人类实际鸣牌时处在几向听**——这张表和 bot 的
    `probe_meld_v_parts.py` 表 4 对照，才看得出「越远越爱鸣」到底偏了多少。

    第五、六个是**按向听拆开的改良/推进数**（`tenkei_hold_bonus` 定型的数据源）：
    同一个向听里，「改良占多少」才是那个表该匹配的量。`dsh > 0` 算推进，
    `dsh < 0`（拆坏）两头都不进。
    """
    cells: Counter = Counter()
    impro: Counter = Counter()
    retune: Counter = Counter()
    bysh: Counter = Counter()
    imp_sh: Counter = Counter()
    adv_sh: Counter = Counter()
    try:
        events, _warns = parse(path.read_bytes())
    except Exception:                                     # noqa: BLE001
        return cells, impro, retune, bysh, imp_sh, adv_sh

    hands: list = [None] * 4
    n_melds = [0] * 4
    riichi = [False] * 4
    turn = [0] * 4
    pend: dict | None = None

    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            th = ev.get("tehais") or []
            hands = ([counts_of([to_id(x) for x in h]) for h in th]
                     if len(th) == 4 else [None] * 4)
            n_melds = [0] * 4
            riichi = [False] * 4
            turn = [0] * 4
            pend = None
            continue
        if hands[0] is None:
            continue

        if t == "tsumo":
            a = int(ev["actor"])
            hands[a][to_id(ev["pai"])] += 1
            turn[a] += 1
        elif t == "reach":
            riichi[int(ev["actor"])] = True
        elif t in CONSUME:
            a = int(ev["actor"])
            if n_melds[a] >= 4:
                continue
            threats = sum(1 for s in range(4)
                          if s != a and (riichi[s] or n_melds[s] >= 3))
            before = shanten(hands[a], 4 - n_melds[a])
            for x in (ev.get("consumed") or []):
                hands[a][to_id(x)] -= 1
            n_melds[a] += 1
            pend = {"actor": a, "before": before, "turn": turn[a],
                    "threat": threats, "kind": t}
        elif t == "dahai":
            a = int(ev["actor"])
            hands[a][to_id(ev["pai"])] -= 1
            if pend is not None and pend["actor"] == a:
                after = shanten(hands[a], 4 - n_melds[a])
                key = (turn_bucket(pend["turn"]), threat_bucket(pend["threat"]))
                cells[key] += 1
                bysh[(turn_bucket(pend["turn"]), pend["before"])] += 1
                if after == pend["before"]:
                    if pend["before"] > 0:
                        impro[key] += 1
                        imp_sh[pend["before"]] += 1
                    else:
                        retune[key] += 1
                elif after < pend["before"]:
                    adv_sh[pend["before"]] += 1
                pend = None
    return cells, impro, retune, bysh, imp_sh, adv_sh


def _worker(path_str: str):
    return scan_file(Path(path_str))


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

    cells: Counter = Counter()
    impro: Counter = Counter()
    retune: Counter = Counter()
    bysh: Counter = Counter()
    imp_sh: Counter = Counter()
    adv_sh: Counter = Counter()
    workers = min(12, os.cpu_count() or 1)
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for c, i, r, b, im, ad in ex.map(_worker, [str(p) for p in files],
                                          chunksize=8):
            cells.update(c)
            impro.update(i)
            retune.update(r)
            bysh.update(b)
            imp_sh.update(im)
            adv_sh.update(ad)

    tot = sum(cells.values())
    print(f"\n{len(files):,} 份牌谱，实际副露 {tot:,} 次\n")
    if not tot:
        return 0

    tbs = [turn_bucket(t) for t in (1, 5, 7, 9, 11, 13)]
    ths = ["0", "1", "2+"]

    print("## 改良型占比（`before > 0` 且向听不掉）\n")
    print("| turn 段 | " + " | ".join(f"威胁 {x}" for x in ths) + " |")
    print("|---" * (len(ths) + 1) + "|")
    for tb in tbs:
        row = []
        for th in ths:
            k = (tb, th)
            c = cells.get(k, 0)
            row.append("—" if not c else f"{impro[k] / c:.1%}（{c:,}）")
        print(f"| {tb} | " + " | ".join(row) + " |")

    print("\n## 改听占比（`before == 0` 且仍是 0）\n")
    print("| turn 段 | " + " | ".join(f"威胁 {x}" for x in ths) + " |")
    print("|---" * (len(ths) + 1) + "|")
    for tb in tbs:
        row = []
        for th in ths:
            k = (tb, th)
            c = cells.get(k, 0)
            row.append("—" if not c else f"{retune[k] / c:.1%}（{retune[k]:,}）")
        print(f"| {tb} | " + " | ".join(row) + " |")

    print("\n### 同一巡目下，威胁 0 vs 威胁≥1 的**改良型**占比之差\n")
    print("| turn 段 | 威胁 0 | 威胁 ≥1 | 差（0 − ≥1） |")
    print("|---|---|---|---|")
    for tb in tbs:
        c0, i0 = cells.get((tb, "0"), 0), impro.get((tb, "0"), 0)
        c1 = cells.get((tb, "1"), 0) + cells.get((tb, "2+"), 0)
        i1 = impro.get((tb, "1"), 0) + impro.get((tb, "2+"), 0)
        if not c0 or not c1:
            print(f"| {tb} | — | — | — |")
            continue
        r0, r1 = i0 / c0, i1 / c1
        print(f"| {tb} | {r0:.1%}（{c0:,}） | {r1:.1%}（{c1:,}） | "
              f"**{(r0 - r1) * 100:+.1f}pt** |")

    print("\n## 人类实际鸣牌时处在几向听（行内归一，%）\n")
    print("和 `probe_meld_v_parts.py` 表 4 那张「bot 过线率 × 鸣前向听」对照看。")
    print("**bot 是越远越爱鸣（4 向听 45%），人类是越远越不鸣**——如果这张表也"
          "呈现「早巡 4 向听偏多、晚巡 1 向听偏多」，说明那是时间效应不是方向错。\n")
    shs = [0, 1, 2, 3, 4, 5]
    print("| turn 段 | " + " | ".join(f"{s} 向听" for s in shs) + " | 合计 |")
    print("|---" * (len(shs) + 2) + "|")
    for tb in tbs:
        tot_tb = sum(bysh.get((tb, s), 0) for s in shs)
        if not tot_tb:
            continue
        row = []
        for s in shs:
            n = bysh.get((tb, s), 0)
            row.append(f"{n / tot_tb:.1%}")
        print(f"| {tb} | " + " | ".join(row) + f" | {tot_tb:,} |")
    tot_all = sum(bysh.values())
    if tot_all:
        #: 全量合计那一行：分母是所有 turn 段
        row = [f"{sum(bysh.get((tb0, s), 0) for tb0 in tbs) / tot_all:.1%}"
               for s in shs]
        print(f"| **全部** | " + " | ".join(row) + f" | {tot_all:,} |")

    print("\n## 每个向听里「改良型」占多少（`tenkei_hold_bonus` 定形状的依据）\n")
    print("分母 = 该档「推进（`dsh>0`）+ 改良（`dsh==0` 且 `before>0`）」；"
          "拆坏（`dsh<0`）和听牌改听都不进。\n")
    print("和 `probe_meld_v_parts.py` 表 7 的 bot 侧同一列比——**bot 占比更高的那档，"
          "就是 `hold` 该往下压的格**。\n")
    print("| 鸣前向听 | 推进 | 改良 | 改良占比 |")
    print("|---|---|---|---|")
    for s in shs:
        adv, imp = adv_sh.get(s, 0), imp_sh.get(s, 0)
        tot = adv + imp
        if not tot:
            continue
        print(f"| {s} | {adv:,} | {imp:,} | **{imp / tot:.1%}** |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
