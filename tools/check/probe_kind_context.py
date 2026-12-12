"""一张牌该多该打，跟它同花色的邻居有关吗——用人类语料量。

现在的 `kind` 档位是按**孤张**定的基线：一/九 2.4、二/八 1.2、三/七 0、四五六 -0.8。
同一档的牌，不管旁边站着谁，权重都一样。

用户给的两条经验，方向是相反的：

  - 手里有孤张 `4m` 时，同花色的孤张 `1m` **更该打**（4 接四门，1 只接 2）
  - 手里有顺子 `345m` 时，同花色的孤张 `1m` **不那么该打**（摸 2 能借 3 成 123，45 留两面）

静态表表达不了这个，得看周边。所以先量现象，不猜机制：

**把每张单张牌按「同花色最近那张牌的距离」分组，看人类打掉它的比例。**

距离（同一花色里 `|s - t|` 的最小值，不含自己）：

    1 → 两面 / 边张搭子的一端（12、23、78…）
    2 → 嵌张搭子的一端（13、24…）
    3~8 → 真孤张，中间隔了至少两张空位
    0 → 这门外头一张别的都没有

口径：只取「这张牌手里恰好一张」的点。被打率会被「同时候选几张」稀释，
所以同时给 lift = 该组被打率 / 全部单张的被打率。

用法：
    python tools/check/probe_kind_context.py 200
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import json
from collections import defaultdict

from mjbot.paths import CORPUS_MJAI, mjai_corpus
from mjbot.state import GameState
from mjbot.tiles import NAME_TO_ID


#: 数牌按位置分四组，权重的差异主要在这几组之间。
def _rank_group(r: int) -> str:
    if r in (1, 9):
        return "一/九"
    if r in (2, 8):
        return "二/八"
    if r in (3, 7):
        return "三/七"
    return "四五六"


def _nearest(t: int, counts: list[int]) -> tuple[int, int]:
    """(最近距离, 最近那张牌)。字牌返回 (-1, -1)；同花色没有别的牌时 (0, -1)。"""
    if t >= 27:
        return -1, -1
    base = (t // 9) * 9
    best, who = 0, -1
    for s in range(base, base + 9):
        if s == t or counts[s] <= 0:
            continue
        d = abs(s - t)
        if best == 0 or d < best:
            best, who = d, s
    return best, who


def main() -> int:
    argv = sys.argv[1:]
    n = int(argv[0]) if argv and argv[0].isdigit() else 200

    files = mjai_corpus(n)
    if not files:
        print(f"{CORPUS_MJAI} 里没有牌谱")
        return 2
    print(f"读 {len(files)} 份牌谱……")

    # gap -> [被打, 出现]
    by_gap: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    # (gap, 档位组) -> [被打, 出现]
    by_gap_group: dict[tuple[int, str], list[int]] = defaultdict(lambda: [0, 0])
    # 一/九 单张嘴：gap -> [被打, 出现]，看「有 4」和「什么都没有」的差
    by_gap_edge: dict[int, list[int]] = defaultdict(lambda: [0, 0])

    n_points = 0
    n_points_with_single = 0

    for path in files:
        events = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
        st = GameState()
        st.me = 0
        pending: list[int] | None = None

        for ev in events:
            t = ev.get("type")
            actor = ev.get("actor")

            if t == "start_game" and "id" in ev:
                st.me = int(ev["id"])

            st.apply(ev)

            if t == "tsumo" and actor == st.me:
                pending = st.my_counts()          # 14 张
            elif t == "dahai" and actor == st.me and pending is not None:
                hum = NAME_TO_ID.get(ev.get("pai"))
                counts = pending
                pending = None
                if hum is None:
                    continue

                n_points += 1
                singles = [x for x in set(range(34)) if counts[x] == 1]
                if not singles:
                    continue
                n_points_with_single += 1

                for x in singles:
                    gap, _ = _nearest(x, counts)
                    hit = 1 if x == hum else 0
                    by_gap[gap][0] += hit
                    by_gap[gap][1] += 1
                    if x < 27:
                        g = _rank_group(x % 9 + 1)
                        by_gap_group[(gap, g)][0] += hit
                        by_gap_group[(gap, g)][1] += 1
                        if x % 9 in (0, 8):
                            by_gap_edge[gap][0] += hit
                            by_gap_edge[gap][1] += 1

    if not n_points:
        print("没收到样本")
        return 1

    tot_hit = sum(v[0] for v in by_gap.values())
    tot_all = sum(v[1] for v in by_gap.values())
    base = tot_hit / tot_all if tot_all else 0.0

    print()
    print(f"决策点 {n_points:,}，其中有单张牌的 {n_points_with_single:,}")
    print(f"单张牌样本 {tot_all:,}，整体被打率 {base * 100:.1f}%")
    print()
    print("## 按同花色最近距离")
    print()
    print("| 距离 | 含义 | 样本 | 被打 | 被打率 | lift |")
    print("|---|---|---|---|---|---|")
    label = {
        -1: "字牌（不适用）",
        0: "同花色一张都没有",
        1: "紧邻（搭子/对子端）",
        2: "隔一张（嵌张端）",
        3: "隔两张",
        4: "隔三张",
        5: "隔四张",
        6: "隔五张",
        7: "隔六张",
        8: "隔七张",
    }
    for gap in sorted(by_gap):
        h, c = by_gap[gap]
        if c < 200:
            continue
        r = h / c
        print(f"| {gap} | {label.get(gap, '')} | {c:,} | {h:,} | {r * 100:.1f}% | "
              f"{r / base:.2f} |")

    print()
    print("## 距离 × 牌种组")
    print()
    groups = ["一/九", "二/八", "三/七", "四五六"]
    print("| 距离 | " + " | ".join(groups) + " |")
    print("|---|---|---|---|---|")
    for gap in sorted(by_gap):
        if by_gap[gap][1] < 200:
            continue
        cells = []
        for g in groups:
            h, c = by_gap_group[(gap, g)]
            cells.append(f"{h / c * 100:.1f}% (n={c:,})" if c >= 100 else "—")
        print(f"| {gap} | " + " | ".join(cells) + " |")

    print()
    print("## 一/九 单张：同花色最近那张是谁")
    print()
    print("| 距离 | 样本 | 被打率 |")
    print("|---|---|---|")
    for gap in sorted(by_gap_edge):
        h, c = by_gap_edge[gap]
        if c < 100:
            continue
        print(f"| {gap} | {c:,} | {h / c * 100:.1f}% |")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
