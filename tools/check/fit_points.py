"""从人类牌谱拟合「打点表」：给定（向听, 巡目, 副露组数）→ 和牌时能拿多少点。

**和 `fit_winrate.py` 是一对。** 那张表给「这一步让和牌率高多少」，这张给
「和出来能拿多少」——`d_points` 现在用的是 `yaku_value` 的潜力分做差，那是
**过程指标**，不是点数期望。两张表合起来才知道一个鸣牌候选真正值多少：

    EV(鸣) − EV(不鸣) = P_after × A_after − P_before × A_before

三张表都列出来，因为它们的用法不同：

- **A 表**（和牌时平均打点）：只看和了的那批，回答「这条路和出来大概多大」
- **E 表**（期望打点 = P × A）：把和牌率乘进去，回答「这个局面值多少」
- **P 表**：跟 `fit_winrate.py` 对一遍，口径不同时可以互相校验

    python tools/check/fit_points.py            # 600 份
    python tools/check/fit_points.py 2000

口径：
- 单位是「局面」：某座位打完一张之后的自摸前状态（13 张）。
- 标签是**这个座位这一局最后的和牌点数**，没和记 0（流局也算没和）。
  点数剥掉本场（300 × honba），立直棒不扣——同 `probe_meld_points.py`。
- 副露组数是**这一刻**已经鸣了几组（chi/pon/daiminkan/ankan 各 +1，kakan +0）。
- 只统计视角 0，和 `fit_winrate.py` 一致，方便直接对照。
"""
from __future__ import annotations

import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.rule import dora_set                          # noqa: E402
from mjbot.shape import shanten                          # noqa: E402
from mjbot.state import GameState                        # noqa: E402
from mjbot.tiles import counts_of                        # noqa: E402
from mjlog2mjai import parse                             # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

#: 这几类各算一组副露；kakan（加杠）不增加组数
MELD_ADD = ("chi", "pon", "daiminkan", "ankan")

#: 一个样本：(向听, 巡目, 副露组数, 宝牌数, 点数)  —— 点数 0 表示没和
Row = tuple[int, int, int, int, int]


def scan_file(path: Path) -> list[Row]:
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                    # noqa: BLE001
        return []

    out: list[Row] = []
    #: 本局攒下的样本（点数要等这一局结束才知道，所以先攒着）
    pending: list[tuple[int, int, int, int]] = []
    st = GameState()
    st.me = 0
    honba = 0
    kyotaku = 0
    #: 视角 0 这一刻已经鸣了几组。自己数事件，不碰 `st.melds` 的结构
    #: （加杠会往 melds 里再 append 一条，但组数不该 +1）
    n_meld = 0

    def flush(point: int) -> None:
        for s, turn, k, dora in pending:
            out.append((s, turn, k, dora, point))
        pending.clear()

    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            if pending:                                  # 上一局流局了
                flush(0)
            honba = int(ev.get("honba") or 0)
            kyotaku = int(ev.get("kyotaku") or 0)
            n_meld = 0
            st.apply(ev)
            continue
        if t == "hora":
            a = ev.get("actor")
            if pending:
                point = 0
                if a == 0:
                    deltas = ev.get("deltas") or [0, 0, 0, 0]
                    paid = -sum(d for d in deltas if d < 0)
                    #: `deltas` 单位是 100 点
                    point = paid * 100 - 300 * honba
                flush(point)
            st.apply(ev)
            continue
        if t == "ryukyoku":
            if pending:
                flush(0)
            st.apply(ev)
            continue

        st.apply(ev)

        if t in MELD_ADD and ev.get("actor") == 0:
            n_meld += 1
        if t != "dahai":
            continue
        a = ev.get("actor")
        if a != 0 or st.me != 0:
            continue
        #: `st.hand` 只装自己那一家，**鸣过之后手牌就少 3 张/组**，
        #: 所以不能只看 `len(hand) == 13`——那样副露过的手牌全被筛掉了
        #: （第一版就是这样，结果只剩 0 组有样本）。
        need = 4 - n_meld
        if need <= 0 or len(st.hand) != 13 - 3 * n_meld:
            continue
        counts = st.my_counts()
        if sum(counts) != 13 - 3 * n_meld:
            continue
        s = shanten(counts, need)
        targets = dora_set(st.dora_markers)
        dora = sum(counts[x] for x in targets)
        pending.append((s, st.turn, min(n_meld, 4), min(dora, 6)))

    if pending:
        flush(0)
    return out


def bucket_turn(t: int) -> int:
    if t <= 5:
        return 0
    if t <= 9:
        return 1
    if t <= 13:
        return 2
    return 3


TURN_HEADS = ["≤5 巡", "6~9 巡", "10~13 巡", "14 巡+"]


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 600
    files = sorted(CORPUS.glob("*.mjlog"))[:n]
    if not files:
        print("没找到牌谱")
        return 1
    print(f"扫 {len(files)} 份人类牌谱（只统计视角 0）……")

    rows: list[Row] = []
    with ProcessPoolExecutor(max_workers=8) as ex:
        for part in ex.map(scan_file, files, chunksize=16):
            rows.extend(part)

    if not rows:
        print("没抽到样本")
        return 1
    won = sum(1 for r in rows if r[4] > 0)
    print(f"{len(rows):,} 个局面，和牌 {won:,} 次（{won / len(rows) * 100:.1f}%）\n")

    # ── 表一：A / E / P，按向听 × 巡目段 ──
    cell: dict[tuple[int, int], list[int]] = defaultdict(lambda: [0, 0, 0])
    for s, turn, k, dora, pt in rows:
        c = cell[(min(s, 5), bucket_turn(turn))]
        c[0] += 1
        if pt > 0:
            c[1] += 1
            c[2] += pt

    for title, idx, fmt in (
        ("和牌率 P（%）", 1, "p"),
        ("和牌时平均打点 A", 2, "a"),
        ("期望打点 E = P × A", 0, "e"),
    ):
        print(f"## {title}\n")
        print("| 向听 | " + " | ".join(TURN_HEADS) + " |")
        print("|---|" + "---|" * 4)
        for s in range(6):
            cells = []
            for b in range(4):
                n_, w_, pts = cell.get((s, b), [0, 0, 0])
                if not n_:
                    cells.append("—")
                    continue
                if fmt == "p":
                    cells.append(f"{w_ / n_ * 100:.1f}%")
                elif fmt == "a":
                    cells.append(f"{pts / w_:,.0f}" if w_ else "—")
                else:
                    cells.append(f"{pts / n_:,.0f}")
            print(f"| {s if s < 5 else '5+'} | " + " | ".join(cells) + " |")
        print()

    # ── 表二：副露组数的影响（控制向听 ≤2） ──
    print("## 副露组数 × 向听（所有巡目）\n")
    cell2: dict[tuple[int, int], list[int]] = defaultdict(lambda: [0, 0, 0])
    for s, turn, k, dora, pt in rows:
        c = cell2[(min(k, 3), min(s, 4))]
        c[0] += 1
        if pt > 0:
            c[1] += 1
            c[2] += pt
    print("| 副露组数 | 向听 | 样本 | 和牌率 | 平均打点 | 期望打点 |")
    print("|---|---|---|---|---|---|")
    for k in range(4):
        for s in range(5):
            n_, w_, pts = cell2.get((k, s), [0, 0, 0])
            if n_ < 50:
                continue
            kl = f"{k} 组" if k < 3 else "3+ 组"
            print(f"| {kl} | {s} | {n_:,} | {w_ / n_ * 100:.1f}% "
                  f"| {pts / w_:,.0f} | {pts / n_:,.0f} |" if w_
                  else f"| {kl} | {s} | {n_:,} | 0.0% | — | 0 |")

    # ── 表三：宝牌对打点的影响（控制向听 ≤2） ──
    print("\n## 宝牌 × 打点（向听 ≤2）\n")
    cell3: dict[int, list[int]] = defaultdict(lambda: [0, 0, 0])
    for s, turn, k, dora, pt in rows:
        if s > 2:
            continue
        c = cell3[min(dora, 4)]
        c[0] += 1
        if pt > 0:
            c[1] += 1
            c[2] += pt
    print("| 宝牌 | 样本 | 和牌率 | 平均打点 | 期望打点 |")
    print("|---|---|---|---|---|")
    for d in range(5):
        n_, w_, pts = cell3.get(d, [0, 0, 0])
        if not n_:
            continue
        lab = f"{d}" if d < 4 else "4+"
        print(f"| {lab} | {n_:,} | {w_ / n_ * 100:.1f}% "
              f"| {pts / w_:,.0f} | {pts / n_:,.0f} |" if w_
              else f"| {lab} | {n_:,} | 0.0% | — | 0 |")

    # ── 表四：降一档值多少（用真实的巡目分布加权，不手拍权重） ──
    print("\n## 降一档向听的价值（按真实巡目分布加权）\n")
    tbl_p: dict[tuple[int, int], float] = {}
    tbl_e: dict[tuple[int, int], float] = {}
    turn_w = [0.0] * 4
    total_n = 0
    for (s, b), (n_, w_, pts) in cell.items():
        tbl_p[(s, b)] = w_ / n_ if n_ else 0.0
        tbl_e[(s, b)] = pts / n_ if n_ else 0.0
        turn_w[b] += n_
        total_n += n_
    turn_w = [x / total_n for x in turn_w]
    print("巡目段的样本占比：" + "　".join(
        f"{TURN_HEADS[i]} {turn_w[i] * 100:.1f}%" for i in range(4)) + "\n")

    def wavg(tbl: dict[tuple[int, int], float], s: int) -> float:
        return sum(tbl.get((s, b), 0.0) * turn_w[b] for b in range(4))

    print("| 降档 | P 加权 | ΔP | ΔE（点） | 档位（锚 1→听牌 = 4.0） |")
    print("|---|---|---|---|---|")
    base = wavg(tbl_e, 1) - wavg(tbl_e, 0)
    for s in (1, 2, 3, 4, 5):
        lab = "1 → 听牌" if s == 1 else f"{s} → {s - 1}"
        if s >= 5:
            print(f"| {lab} | {wavg(tbl_p, s) * 100:.1f}% | — | — | — |")
            continue
        dp = wavg(tbl_p, s) - wavg(tbl_p, s - 1)
        de = wavg(tbl_e, s) - wavg(tbl_e, s - 1)
        val = 4.0 * de / base if base else 0.0
        print(f"| {lab} | {wavg(tbl_p, s) * 100:.1f}% | {dp * 100:+.1f}pp "
              f"| {de:,.0f} | {val:.2f} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
