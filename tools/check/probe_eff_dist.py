"""各向听 `eff` 的完整分布：中位数 vs **幂平均**，以及幂律到底成不成立。

**为什么需要它。** `winrate.TYPICAL_EFF` 是 `prob()` 的归一化基准，之前的三档
（28/34/38）是手推的——`fit_winrate.py` 的四档桶把 3/4/5 全塞进 `17+`，读不出来。
更关键的是**取法本身错了**：`WIN_TABLE` 存的是「该格平均和率」，而 `prob()` 是
`表值 × (eff/typ)^0.66`，要让它自洽必须 `E[(eff/typ)^0.66] = 1`，解出来是**幂平均**

    typ = (E[eff ** 0.66]) ** (1 / 0.66)

不是中位数——中位数只在分布对称时才等于它。

## 和 `fit_winrate.py` 的关系

`scan_file` 复制自 `fit_winrate.py:39-118`，**唯一改动是把 `min(eff, 40)` 换成 `eff`**。
那个截断让 3/4/5 向听的 P75/P95 全部撞顶 40，真实分布被藏了三个星期
（见 `开发记录.md` 0.9.170 §二）。`fit_winrate.py` 那边**没动**——它的四档桶
（`≤4/5~8/9~16/17+`）不需要精确值，而 `EFF_EXPONENT` 的拟合用的是桶代表值。

    python tools/check/probe_eff_dist.py 300     # 3 分钟量级
    python tools/check/probe_eff_dist.py 1200    # 87,109 个时刻，和 0.9.163/0.9.170 同源

产出三块：分布表（含幂平均）、`E[(eff/typ)^0.66]` 的归一化检验、按「相对幂平均的倍数」
分桶的和率（用来判断幂律在哪些向听成立）。

**幂律的结论**（1,200 份实测）：0/1 向听几乎完美（37.1% → 75.3%，预测 2.14 倍），
**2 向听开始饱和**（0.75 倍到 1.75 倍只涨 2.8pp），3 向听以上是噪声。所以不该为它
换三维表——换表的收益集中在本来就不准的远向听。
"""
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.rule import dora_set, effective_tiles
from mjbot.shape import shanten
from mjbot.state import GameState
from mjbot.tiles import counts_of, to_id
from mjlog2mjai import parse

CORPUS = ROOT / "牌谱" / "human_new"
E = 0.66


def scan_file(path: Path):
    """同 `fit_winrate.scan_file`，**唯一区别是没有 `min(eff, 40)`**。"""
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                    # noqa: BLE001
        return []
    out = []
    cur = []
    won = [0] * 4

    def flush():
        for s, turn, eff, dora in cur:
            out.append((s, turn, eff, dora, won[0]))
        cur.clear()

    st = GameState()
    st.me = 0
    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            flush()
            won = [0] * 4
            st.apply(ev)
            continue
        if t == "hora":
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                won[a] = 1
            #: 先 flush 再清空：和牌之前的时刻都算「后来和了」，之后的没意义。
            flush()
            st.apply(ev)
            continue
        if t == "ryukyoku":
            flush()
            st.apply(ev)
            continue
        st.apply(ev)
        if t != "dahai":
            continue
        a = ev.get("actor")
        if not isinstance(a, int) or not 0 <= a < 4:
            continue
        #: 只统计视角 0（和 `fit_winrate` 一致，样本少四分之三但口径可比）。
        if a != 0 or st.me != 0:
            continue
        counts = st.my_counts()
        need = st.need
        if sum(counts) != 13 or need <= 0:
            continue
        s = shanten(counts, need)
        seen = counts_of(st.all_seen())
        eff = effective_tiles(counts, need, seen, base=s)   # ← 不截断
        dora = sum(counts[x] for x in dora_set(st.dora_markers))
        cur.append((s, st.turn, eff, min(dora, 6)))
    flush()
    return out


def pct(xs, q):
    return xs[min(len(xs) - 1, max(0, int(round(q * (len(xs) - 1)))))]


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    files = sorted(CORPUS.glob("*.mjlog"))[:n]
    rows = []
    for i, p in enumerate(files, 1):
        rows.extend(scan_file(p))
        if i % 100 == 0:
            print(f"  {i}/{len(files)}", file=sys.stderr)
    print(f"{n} 份牌谱，{len(rows):,} 个时刻\n")

    bys = defaultdict(list)
    for s, _t, eff, _d, _w in rows:
        if eff > 0:
            bys[max(0, min(5, s))].append(float(eff))

    print("| 向听 | n | P5 | P25 | 中位 | P75 | P95 | max | 均值 | 幂平均 | 中位/幂平均 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    info = {}
    for s in range(6):
        xs = sorted(bys.get(s, []))
        if len(xs) < 30:
            print(f"| {s} | {len(xs)} | — 样本太少 | | | | | | | |")
            continue
        med = pct(xs, 0.5)
        pw = (sum(x ** E for x in xs) / len(xs)) ** (1.0 / E)
        info[s] = (xs, med, pw)
        print(f"| {s} | {len(xs):,} | {pct(xs,.05):.0f} | {pct(xs,.25):.0f} | "
              f"**{med:.0f}** | {pct(xs,.75):.0f} | {pct(xs,.95):.0f} | "
              f"{xs[-1]:.0f} | {sum(xs)/len(xs):.1f} | **{pw:.1f}** | {med/pw:.3f} |")

    print("\n## 归一化检验 `E[(eff/typ)^0.66]`（=1 才是对的）\n")
    print("| 向听 | 用中位数 | 用幂平均 |")
    print("|---|---|---|")
    for s, (xs, med, pw) in info.items():
        m1 = sum((x / med) ** E for x in xs) / len(xs)
        m2 = sum((x / pw) ** E for x in xs) / len(xs)
        print(f"| {s} | **{m1:.3f}** | {m2:.3f} |")

    print("\n## 幂律检验：相对倍数 → 和率（4~12 巡）\n")
    BINS = (0.0, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 9.0)
    LAB = ("<.5", ".5-.75", ".75-1", "1-1.25", "1.25-1.5", "1.5-1.75", ">1.75")
    cell = defaultdict(lambda: [0, 0])
    for s, turn, eff, _d, w in rows:
        s = max(0, min(5, s))
        if s not in info or not (4 <= turn <= 12) or eff <= 0:
            continue
        ratio = eff / info[s][2]
        for i in range(len(BINS) - 1):
            if BINS[i] <= ratio < BINS[i + 1]:
                cell[(s, i)][0] += 1
                cell[(s, i)][1] += w
                break
    print("| 向听 | " + " | ".join(LAB) + " |")
    print("|---|" + "---|" * len(LAB))
    for s in sorted(info):
        cells = []
        for i in range(len(LAB)):
            n_, w_ = cell.get((s, i), [0, 0])
            cells.append(f"{w_/n_*100:.1f}%({n_})" if n_ >= 30 else "—")
        print(f"| {s} | " + " | ".join(cells) + " |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
