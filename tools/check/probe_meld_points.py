"""按最终副露组数分组，看人类的和牌率与和牌打点。

**要回答的问题**：三副露是不是「打点充足才走的路」。

如果成立，人类数据里应当看到——副露组数越多的座位，和牌平均打点越高。
反过来，如果三副露的打点跟门清持平、和牌率还明显低，那它就只是「鸣多了
的代价」，bot 那边 3 组+ 为 0 反倒不算错。

    python tools/check/probe_meld_points.py            # 2000 份
    python tools/check/probe_meld_points.py 8000

口径：
- 单位是「局 × 座」：每局每座位一个样本。
- 和牌那一行用**和牌那一刻**的副露组数；没和牌的座位用局末组数
  （中途多鸣的账仍然算在「这一局它鸣了几组」上）。
- 和牌点数剥掉本场（300 × honba）。**立直棒不扣**——它从供托出，不进
  `deltas` 的负项，和牌者多拿的那部分正好抵掉差额（同 `baseline.py`）。
- `deltas` 的单位是 **100 点**，所以负项之和要 ×100。
- 流局算「没和」，进分母。

副露组数：chi / pon / daiminkan / ankan 各 +1；kakan +0。
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjlog2mjai import parse                                  # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

MELD_ADD = ("chi", "pon", "daiminkan", "ankan")

#: 桶：0 / 1 / 2 / 3 / 4+
NBUCKET = 5


def scan_file(path: Path) -> tuple[list, list, list]:
    """返回 (每座副露组数, 每座是否和牌, 每座和牌点数)，三个列表等长。"""
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                        # noqa: BLE001
        return [], [], []

    counts: list[int] = []
    won: list[int] = []
    pts: list[int] = []

    cur = [0, 0, 0, 0]
    honba = kyotaku = 0
    started = False
    settled = False

    def settle(winner: int | None = None, point: int = 0) -> None:
        nonlocal started, settled
        if not started:
            return
        counts.extend(cur)
        row = [0, 0, 0, 0]
        prow = [0, 0, 0, 0]
        if winner is not None:
            row[winner] = 1
            prow[winner] = point
        won.extend(row)
        pts.extend(prow)
        started = False
        settled = True

    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            if started:                     # 上一局没和（流局）
                settle()
            started = True
            settled = False
            cur = [0, 0, 0, 0]
            honba = int(ev.get("honba") or 0)
            kyotaku = int(ev.get("kyotaku") or 0)
        elif t in MELD_ADD:
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                cur[a] += 1
        elif t == "hora" and not settled:
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                deltas = ev.get("deltas") or [0, 0, 0, 0]
                paid = -sum(d for d in deltas if d < 0)
                settle(a, paid * 100 - 300 * honba)
    if started:
        settle()
    return counts, won, pts


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    files = sorted(CORPUS.glob("*.mjlog"))[:n]
    if not files:
        print("没找到牌谱")
        return 1
    print(f"扫 {len(files)} 份人类牌谱……")

    counts: list[int] = []
    won: list[int] = []
    pts: list[int] = []
    with ProcessPoolExecutor(max_workers=8) as ex:
        for c, w, p in ex.map(scan_file, files, chunksize=32):
            counts.extend(c)
            won.extend(w)
            pts.extend(p)

    total = len(counts)
    if not total:
        print("一个座位都没抽到")
        return 1

    seats = [0] * NBUCKET
    wins = [0] * NBUCKET
    sum_pts = [0] * NBUCKET
    #: 打点直方图：[门槛, 命中数]，按组数各一份
    edges = (2000, 3900, 5200, 7700, 12000)
    hist: list[list[int]] = [[0] * (len(edges) + 1) for _ in range(NBUCKET)]

    def ebin(p: int) -> int:
        for i, e in enumerate(edges):
            if p <= e:
                return i
        return len(edges)

    for c, w, p in zip(counts, won, pts):
        b = min(c, NBUCKET - 1)
        seats[b] += 1
        if w:
            wins[b] += 1
            sum_pts[b] += p
            hist[b][ebin(p)] += 1

    print(f"\n局 × 座 {total:,} 个（{total // 4:,} 局）\n")
    print("| 副露组数 | 座位数 | 占比 | 和牌率 | 和牌平均打点 |")
    print("|---|---|---|---|---|")
    labels = ["0 组（门清）", "1 组", "2 组", "3 组", "4 组及以上"]
    for i, lab in enumerate(labels):
        if not seats[i]:
            print(f"| {lab} | 0 | — | — | — |")
            continue
        wr = wins[i] / seats[i] * 100
        avg = sum_pts[i] / wins[i] if wins[i] else 0
        print(f"| {lab} | {seats[i]:,} | {seats[i] / total * 100:.2f}% "
              f"| {wr:.1f}% | {avg:,.0f} |")

    print("\n**和牌打点分布**（占该组数所有和牌的比例）\n")
    head = "| 副露组数 | " + " | ".join(
        [f"≤{edges[0]}"] + [f"{edges[k] + 1}–{edges[k + 1]}"
                            for k in range(len(edges) - 1)]
        + [f">{edges[-1]}"]) + " |"
    print(head)
    print("|" + "---|" * (len(edges) + 2))
    for i, lab in enumerate(labels):
        if not wins[i]:
            continue
        row = " | ".join(f"{hist[i][k] / wins[i] * 100:.0f}%"
                         for k in range(len(edges) + 1))
        print(f"| {lab} | {row} |")

    for name, idxs in (("3 组及以上", [3, 4]), ("2 组及以下", [0, 1, 2])):
        s = sum(seats[i] for i in idxs)
        w = sum(wins[i] for i in idxs)
        p = sum(sum_pts[i] for i in idxs)
        if s:
            print(f"\n{name}：{s:,} 座　和牌率 {w / s * 100:.1f}%　"
                  f"和牌平均打点 {p / w if w else 0:,.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
