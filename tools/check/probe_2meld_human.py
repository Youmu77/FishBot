"""人类牌谱里，两副露之后还有多少是「没听牌」的。

**这是 `probe_2meld_tenpai.py` 的对照。** bot 那边两副露后只有 17.4% 的局面
未听牌（82.6% 已经听牌了）。如果人类也是这个形状，那 bot 的 3 组+ 为 0
就不是判据的问题——牌早就成型了，再鸣没意义。

    python tools/check/probe_2meld_human.py            # 200 份 × 4 视角
    python tools/check/probe_2meld_human.py 800

口径和 bot 侧完全对齐：
- 单位是「局 × 座」，但这里**四家都算**（人类牌谱没有「我」这一家）。
- 「有两组副露的局座」：这一局里该座位的副露组数达到过 2。
- 「两副露后未听牌」：组数 == 2 期间，每次打完牌后算向听，> 0 记一次。
- `GameState.hand` 只装 `me` 那一家，所以每个座位都要重放一遍（4 倍开销）。
- 加杠不算新的一组。
"""
from __future__ import annotations

import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.shape import shanten                          # noqa: E402
from mjbot.state import GameState                        # noqa: E402
from mjlog2mjai import parse                             # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

MELD_ADD = ("chi", "pon", "daiminkan", "ankan")


def scan_seat(events, seat: int) -> dict:
    """重放一遍，只统计 `seat` 这一个座位。"""
    st = GameState()
    st.me = seat
    n_meld = 0
    hit2 = unhit2 = False
    snaps2 = un2 = 0
    dist: Counter = Counter()
    started = False
    out = {"seats2": 0, "untenpai": 0, "snaps2": 0, "un2": 0}

    def flush() -> None:
        if hit2:
            out["seats2"] += 1
            if unhit2:
                out["untenpai"] += 1

    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            if started:
                flush()
            started = True
            n_meld = 0
            hit2 = unhit2 = False
            st.apply(ev)
            continue
        if t in ("hora", "ryukyoku"):
            st.apply(ev)
            continue
        st.apply(ev)
        if t in MELD_ADD and ev.get("actor") == seat:
            n_meld += 1
        if t != "dahai" or ev.get("actor") != seat or n_meld != 2:
            continue
        if len(st.hand) != 13 - 3 * n_meld:
            continue
        s = shanten(st.my_counts(), 4 - n_meld)
        hit2 = True
        snaps2 += 1
        dist[min(s, 4)] += 1
        if s > 0:
            un2 += 1
            unhit2 = True

    if started:
        flush()
    out["snaps2"] = snaps2
    out["un2"] = un2
    out["dist"] = dict(dist)
    return out


def scan_file(path: Path) -> dict:
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                    # noqa: BLE001
        return {}
    agg: dict = {"seats2": 0, "untenpai": 0, "snaps2": 0, "un2": 0}
    dist: Counter = Counter()
    for seat in range(4):
        r = scan_seat(events, seat)
        for k in agg:
            agg[k] += r[k]
        dist.update(r["dist"])
    agg["dist"] = dict(dist)
    return agg


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    files = sorted(CORPUS.glob("*.mjlog"))[:n]
    if not files:
        print("没找到牌谱")
        return 1
    print(f"扫 {len(files)} 份人类牌谱 × 4 视角……")

    agg = {"seats2": 0, "untenpai": 0, "snaps2": 0, "un2": 0}
    dist: Counter = Counter()
    with ProcessPoolExecutor(max_workers=8) as ex:
        for r in ex.map(scan_file, files, chunksize=8):
            if not r:
                continue
            for k in agg:
                agg[k] += r[k]
            dist.update(r["dist"])

    s2, su = agg["seats2"], agg["untenpai"]
    p2, pu = agg["snaps2"], agg["un2"]
    print("\n## 局 × 座口径（四家都算）\n")
    print(f"有 2 组副露的局座　　{s2:,}")
    print(f"其中曾「2 组 + 未听牌」{su:,}"
          + (f"　　{su / s2 * 100:.1f}%" if s2 else ""))

    print("\n## 局面口径（组数 == 2，每次打完牌算一次）\n")
    print(f"局面数　　　　　　　　{p2:,}")
    print(f"未听牌的局面　　　　　{pu:,}"
          + (f"　　{pu / p2 * 100:.1f}%" if p2 else ""))
    if p2:
        print("\n| 向听（两组副露时） | 局面 | 占比 |")
        print("|---|---|---|")
        for k in sorted(dist):
            print(f"| {k if k < 4 else '4+'} | {dist[k]:,} | {dist[k] / p2 * 100:.1f}% |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
