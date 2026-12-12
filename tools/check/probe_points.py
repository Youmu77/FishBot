"""统计 bot（座位 0）的和牌点数分布。

    python tools/check/probe_points.py 牌谱/v2_90000 牌谱/v2_90050 ...

分桶按用户给的口径，注意边界：

    (0, 2000]     大于 0，小于等于 2000
    (2000, 5200]  大于 2000，小于等于 5200
    (5200, 7700)  大于 5200，**小于** 7700
    [7700, +∞)    大于等于 7700

**点数已剥掉本场和立直棒**，是牌点本身——和 `probe_hora.py` 同口径，能和
天凤的「平均和了打点」直接比。本场每家多付 100/300，立直棒一根 1000，
混在里面会让「一局连庄三次」的和牌看起来比实际高。
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def points_of(path: Path, seat: int = 0) -> list[int]:
    """这份牌谱里 `seat` 每一次和牌的牌点。"""
    out: list[int] = []
    honba = kyotaku = 0
    for line in open(path, encoding="utf-8"):
        if '"hora"' in line or '"start_kyoku"' in line or '"reach_accepted"' in line:
            e = json.loads(line)
            t = e["type"]
            if t == "start_kyoku":
                honba = int(e.get("honba", 0))
                kyotaku = int(e.get("kyotaku", 0))
            elif t == "reach_accepted":
                kyotaku += 1
            else:
                if int(e.get("actor", -1)) != seat:
                    continue
                tgt = int(e.get("target", seat))
                is_tsumo = bool(e.get("tsumo", tgt == seat))
                deltas = e.get("deltas") or [0, 0, 0, 0]
                # **和牌者的收入，自摸和荣和是同一条式子**：牌点 + 本场 + 场上的
                # 立直棒。早先荣和用的是 `-deltas[target]`，那是**放铳者付的钱**——
                # 他只付牌点和本场，立直棒从供托出，不经过他。拿它再减一次
                # `1000 × kyotaku`，每一把荣和都少算，几百次堆起来均值低四五百点。
                out.append(deltas[seat] - 300 * honba - 1000 * kyotaku)
    return out


BUCKETS = [
    ("(0, 2000]", lambda p: 0 < p <= 2000),
    ("(2000, 5200]", lambda p: 2000 < p <= 5200),
    ("(5200, 7700)", lambda p: 5200 < p < 7700),
    ("[7700, +∞)", lambda p: p >= 7700),
]


def report(dirs: list[Path], seat: int = 0) -> None:
    pts: list[int] = []
    files = 0
    for d in dirs:
        for f in sorted(d.glob("*.jsonl")) if d.is_dir() else [d]:
            files += 1
            pts.extend(points_of(f, seat))
    if not pts:
        print("没有和牌")
        return
    n = len(pts)
    pts.sort()
    med = pts[n // 2]

    print(f"{files} 份牌谱，座位 {seat} 和牌 {n} 次")
    print(f"均值 {sum(pts) / n:,.0f}   中位数 {med:,}   最小 {pts[0]:,}   最大 {pts[-1]:,}")
    print()
    print(f"{'区间':<14}{'次数':>7}{'占比':>9}  直方")
    for name, f in BUCKETS:
        c = sum(1 for p in pts if f(p))
        bar = "#" * round(c / n * 40)
        print(f"{name:<14}{c:>7}{c / n * 100:>8.1f}%  {bar}")
    print(f"{'合计':<14}{n:>7}{100.0:>8.1f}%")

    # 常见点数逐档，看具体堆在哪
    print("\n最常见的 12 个点数：")
    for p, c in Counter(pts).most_common(12):
        print(f"  {p:>6,} × {c:>4}  {c / n * 100:5.1f}%")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 1
    dirs = [Path(a) if Path(a).is_absolute() else ROOT / a for a in argv[1:]]
    report(dirs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
