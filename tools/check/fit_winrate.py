"""从人类牌谱拟合「和牌率表」：给定（向听数, 巡目, 有效牌数）→ 实际和牌概率。

**为什么需要这张表**：V 里的 `d_speed` 现在是「向听降几档」——那是**过程指标**，
不是和牌率。同样降一档，剩 50 张和剩 15 张，对和牌率的贡献差一截；一手 5 向听
降到 4 向听，和牌率几乎没动。

有了这张表，`d_speed` 可以换成 `logit(P_after) - logit(P_before)`，
那才是「这一步让和牌率高了多少」。

    python tools/check/fit_winrate.py            # 300 份
    python tools/check/fit_winrate.py 800

口径：
- 单位是「局面」：某座位打完一张之后的自摸前状态（13 张）。
- 标签是「这个座位这一局最后和牌了没有」，流局算没和。
- 特征只取三样，都便宜：向听数、巡目、有效牌数（剩余张数）。
  再加一张宝牌表和是否亲家，看有没有额外解释力。
"""
from __future__ import annotations

import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.rule import effective_tiles                  # noqa: E402
from mjbot.shape import shanten                          # noqa: E402
from mjbot.state import GameState                        # noqa: E402
from mjbot.tiles import counts_of, to_id                 # noqa: E402
from mjlog2mjai import parse                             # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"


def scan_file(path: Path) -> list[tuple[int, int, int, int, int]]:
    """返回 [(向听, 巡目, 有效牌, 宝牌数, 和了没)]。"""
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                   # noqa: BLE001
        return []

    out: list[tuple[int, int, int, int, int]] = []
    #: 本局到目前为止的每个时刻：`(座位, 向听, 巡目, 有效牌, 宝牌)`。
    #:
    #: **以前这里是「每座位只留最后一个时刻」**（`last[p] = ...` 覆盖），
    #: 于是每局每座位只出一个样本——400 份牌谱才 2,274 行，格子空一半。
    #: 而且口径变成了「打到最后一刻还在听牌的人」，不是「每个时刻的和牌前景」。
    #: 改成逐时刻累积：每个 `dahai` 之后都是一个样本，标签是「从这一刻起
    #: 这个座位最终和没和」。
    cur: list[tuple[int, int, int, int, int]] = []
    won = [0] * 4
    st = GameState()
    st.me = 0
    n_tsumo = [0, 0, 0, 0]

    def flush() -> None:
        for p, s, turn, eff, dora in cur:
            out.append((s, turn, eff, dora, won[p]))
        cur.clear()

    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            flush()
            won = [0] * 4
            n_tsumo = [0, 0, 0, 0]
            st.apply(ev)
            continue
        if t == "hora":
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                won[a] = 1
            #: 先 flush 再清空：和牌之前的每个时刻都算「后来和了」，
            #: 和牌之后的时刻没有意义，不能算进去。
            flush()
            st.apply(ev)
            continue
        if t == "ryukyoku":
            flush()
            st.apply(ev)
            continue

        st.apply(ev)

        # 只在「某家打完牌之后」记一次，记那家自己的状态
        if t != "dahai":
            continue
        a = ev.get("actor")
        if not isinstance(a, int) or not 0 <= a < 4:
            continue
        if len(st.hand) < 13:
            continue
        # `st.hand` 是视角 0 的；换个办法：直接用事件里的手牌重建太贵，
        # 这里只统计视角 0，样本够用。
        if a != 0:
            continue
        me = 0
        if st.me != me:
            continue
        counts = st.my_counts()
        need = st.need
        if sum(counts) != 13 or need <= 0:
            continue
        s = shanten(counts, need)
        seen = counts_of(st.all_seen())
        eff = effective_tiles(counts, need, seen, base=s)
        turn = st.turn
        from mjbot.rule import dora_set
        targets = dora_set(st.dora_markers)
        dora = sum(counts[t] for t in targets)
        cur.append((me, s, turn, min(eff, 40), min(dora, 6)))

    flush()
    return out


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    files = sorted(CORPUS.glob("*.mjlog"))[:n]
    if not files:
        print("没找到牌谱")
        return 1
    print(f"扫 {len(files)} 份人类牌谱（只统计视角 0）……")

    rows: list[tuple[int, int, int, int, int]] = []
    with ProcessPoolExecutor(max_workers=8) as ex:
        for part in ex.map(scan_file, files, chunksize=16):
            rows.extend(part)

    if not rows:
        print("没抽到样本")
        return 1
    print(f"\n{len(rows):,} 个局面，和牌 {sum(r[4] for r in rows):,} 次"
          f"（{sum(r[4] for r in rows) / len(rows) * 100:.1f}%）\n")

    #: 巡目分段边界：**与 `riichi._TURN_EDGES` 一致**（2026-12-11 从 4 档扩到 7 档）。
    #: 这里故意写一份而不是读 `winrate.TURN_EDGES`——重标时要先改这里、生成新表，
    #: 再回填 `winrate.TURN_EDGES`；直接读模块常量会把自己锁在旧分档上。
    EDGES = (3, 6, 8, 10, 12, 14)

    def bucket_turn(t: int) -> int:
        for i, e in enumerate(EDGES):
            if t <= e:
                return i
        return len(EDGES)

    cell: dict[tuple[int, int], list[int]] = defaultdict(lambda: [0, 0])
    for s, turn, eff, dora, w in rows:
        key = (min(s, 5), bucket_turn(turn))
        cell[key][0] += 1
        cell[key][1] += w

    print("## 和牌率：向听 × 巡目段\n")
    heads = ["1~3 巡", "4~6 巡", "7~8 巡", "9~10 巡",
             "11~12 巡", "13~14 巡", "15+ 巡"]
    print("| 向听 | " + " | ".join(heads) + " |")
    print("|---|" + "---|" * len(heads))
    for s in range(6):
        cells = []
        for b in range(len(heads)):
            n_, w_ = cell.get((s, b), [0, 0])
            cells.append(f"{w_ / n_ * 100:.1f}%（{n_:,}）" if n_ else "—")
        print(f"| {s if s < 5 else '5+'} | " + " | ".join(cells) + " |")

    #: 有效牌那张。**只看 4~12 巡**——原 4 档表的「6~13 巡」在新 7 档里就是
    #: 第 1~4 段（4~6 / 7~8 / 9~10 / 11~12），这样和旧表的取样窗口等价。
    print("\n## 和牌率：向听 × 有效牌（只看 4~12 巡）\n")
    cell2: dict[tuple[int, int], list[int]] = defaultdict(lambda: [0, 0])
    for s, turn, eff, dora, w in rows:
        if not 1 <= bucket_turn(turn) <= 4:
            continue
        eb = 0 if eff <= 4 else 1 if eff <= 8 else 2 if eff <= 16 else 3
        cell2[(min(s, 5), eb)][0] += 1
        cell2[(min(s, 5), eb)][1] += w
    print("| 向听 | ≤4 张 | 5~8 | 9~16 | 17+ |")
    print("|---|" + "---|" * 4)
    for s in range(6):
        cells = []
        for b in range(4):
            n_, w_ = cell2.get((s, b), [0, 0])
            cells.append(f"{w_ / n_ * 100:.1f}%({n_:,})" if n_ else "—")
        print(f"| {s if s < 5 else '5+'} | " + " | ".join(cells) + " |")

    #: 宝牌
    print("\n## 宝牌张数的影响（控制向听 ≤2、4~12 巡）\n")
    cell3: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for s, turn, eff, dora, w in rows:
        if s > 2 or not 1 <= bucket_turn(turn) <= 4:
            continue
        cell3[min(dora, 4)][0] += 1
        cell3[min(dora, 4)][1] += w
    print("| 宝牌 | 和牌率 | 样本 |")
    print("|---|---|---|")
    for d in range(5):
        n_, w_ = cell3.get(d, [0, 0])
        if n_:
            print(f"| {d if d < 4 else '4+'} | {w_ / n_ * 100:.1f}% | {n_:,} |")

    #: 拟合 `winrate.EFF_EXPONENT`。模型是 `P = 表值 × (eff / TYPICAL_EFF[s]) ** exp`，
    #: 所以对 `log P` 做「向听固定效应 + log 倍数」的回归，斜率就是那个指数。
    #: **2026-12-08 23:15 用它把 0.5 改成 0.66。**
    import math

    import numpy as np

    from mjbot.winrate import TYPICAL_EFF

    center = (2.5, 6.5, 12.5, 21.0)
    pts: list[tuple[int, float, float]] = []
    for (s, b), (n_, w_) in cell2.items():
        if n_ < 150 or not 0 < w_ < n_:
            continue
        typ = TYPICAL_EFF[min(s, len(TYPICAL_EFF) - 1)]
        pts.append((s, math.log(center[b] / typ), math.log(w_ / n_)))
    if len(pts) >= 5:
        ss = np.array([p[0] for p in pts])
        xs = np.array([p[1] for p in pts])
        ys = np.array([p[2] for p in pts])
        D = np.zeros((len(ss), 6))
        for i, s in enumerate(ss):
            D[i, s] = 1.0
        coef, *_ = np.linalg.lstsq(np.hstack([D, xs[:, None]]), ys, rcond=None)
        print(f"\n**有效牌倍数的全局指数 = {coef[-1]:.2f}**"
              f"（现行 `EFF_EXPONENT`，2026-12-08 23:15 起是 0.66）")
        iso = []
        for s in range(6):
            sub = [(x, y) for s2, x, y in pts if s2 == s]
            if len(sub) < 2:
                continue
            a = np.array([x for x, _ in sub])
            b2 = np.array([y for _, y in sub])
            if a.std() > 1e-9:
                iso.append(f"{s}:{np.cov(a, b2)[0, 1] / np.var(a):+.2f}")
        print(f"  按向听单独拟合：{' / '.join(iso)}"
              "（**跨度大 = 幂律形式本身不完美**，2 向听以上那几档低样本、P=0 的格子"
              "会把斜率顶上去）")
    #: 可直接回填 `winrate.WIN_TABLE` 的代码段。**兜底规则**：样本 < 200 的格取
    #: 相邻两档的中位数；邻居也没样本的先填 0 并打出来，回填时人工判断（多半
    #: 该沿用旧 4 档表的值）。每次兜底都打明细，不静默填。
    print("\n## `winrate.WIN_TABLE` 候选（6 行 × 7 档，可直接粘贴）\n")
    print("```python")
    print("WIN_TABLE = (")
    fills: list[str] = []
    for s in range(6):
        vals = []
        for b in range(len(heads)):
            n_, w_ = cell.get((s, b), [0, 0])
            if n_ >= 200 and 0 < w_ < n_:
                vals.append(w_ / n_)
                continue
            near = sorted(
                w2 / n2 for b2 in (b - 1, b + 1)
                for n2, w2 in [cell.get((s, b2), [0, 0])]
                if n2 > 0 and 0 < w2 < n2)
            if near:
                vals.append(near[len(near) // 2])
                fills.append(f"  · 向听 {s} · {heads[b]}（n={n_:,}）← 相邻中位")
            else:
                vals.append(0.0)
                fills.append(f"  · 向听 {s} · {heads[b]}（n={n_:,}）"
                             f" ← **无邻居，填了 0，回填时人工处理**")
        tag = "听牌" if s == 0 else (f"{s} 向听" if s < 5 else "5 向听以上")
        print(f"    ({', '.join(f'{v:.3f}' for v in vals)}),  # {tag}")
    print(")")
    print("```")
    if fills:
        print("\n兜底明细（样本 < 200 的格）：")
        print("\n".join(fills))
    return 0


if __name__ == "__main__":
    sys.exit(main())
