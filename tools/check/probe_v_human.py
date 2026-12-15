"""把人类牌谱的每个鸣牌决策点反向代入 V，看 V 分桶和人类实际行为对不对得上。

**为什么这个比看 bot 的输出分布有用**：bot 的分布只告诉你「结果差多少」，
这个告诉你「V 本身认不认得人类的选择」。如果人类在高 V 桶里也大量不鸣，
问题在 V；如果人类在高 V 桶里鸣而 bot 不鸣，问题在门槛。

    python tools/check/probe_v_human.py            # 300 份
    python tools/check/probe_v_human.py 1000

## 为什么要跑四遍

`GameState.hand` 只装**当前视角那一家**的手牌（`start_kyoku` 里 `me = self.me or 0`），
所以切 `state.me` 不会换手牌——第一版就是这么错的，一个决策点都拿不到。
正确做法是每个座位各重放一遍：4 遍 × 每遍在自己的每个 `dahai` 处问一次。

## 两边的口径

**人类**：某个 `dahai` 之后，下一个事件是 `chi`/`pon`/`daiminkan` 且 actor 是我
→ 鸣了；是 `tsumo` → 没鸣。

**V**：调 `act._try_meld`，patch `meld.should_meld` 把 `decision.score`（即 V）记
下来。**不复制任何计算逻辑**——早先有个探针自己抄了一遍，主实现改了它不知道。

按「鸣之前已有几组副露」分桶，每桶按 V 排名分档，看每档人类的实际鸣牌率。
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

import mjbot.act as act                                 # noqa: E402
import mjbot.meld as meld                               # noqa: E402
from mjbot.state import GameState                       # noqa: E402
from mjbot.tiles import to_id                            # noqa: E402
from mjlog2mjai import parse                             # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

MELD_CALL = ("chi", "pon", "daiminkan")

_trace: list[tuple[float, int]] = []
_orig_should = meld.should_meld


def _patched(v, ctx, cfg=None, level=0.0):
    d = _orig_should(v, ctx, cfg, level)
    _trace.append((d.score, ctx.n_melds))
    return d


meld.should_meld = _patched
#: `act.py` 第 32 行是 `from .meld import ... should_meld`，绑成了模块级名字，
#: 光换 `meld.should_meld` 不够。
act.should_meld = _patched

#: **必须显式开 V。** `MeldConfig.enabled` 默认是 False，那时代码走的是老整数
#: 门槛（`t.before - after >= need_drop`），一次都不会调 `should_meld`——
#: 第一版没开，扫了 20 份牌谱一个决策点都没拿到。
meld.configure(cfg=meld.MeldConfig(enabled=True, meld_threshold_by_count=(0.20, 0.20, 0.20, 0.20)))


def scan_seat(events, p: int) -> tuple[list[tuple[int, float, bool]], Counter]:
    """站在座位 `p` 的角度重放一遍，收集所有决策点。"""
    out: list[tuple[int, float, bool]] = []
    stats: Counter = Counter()
    st = GameState()
    st.me = p

    for i, ev in enumerate(events):
        t = ev.get("type")
        if t != "dahai":
            st.apply(ev)
            continue

        st.apply(ev)
        actor = ev.get("actor")
        if not isinstance(actor, int) or actor == p:
            continue                      # 自己打的不算「鸣别人的牌」
        if st.riichi[p]:
            stats["自己立直中"] += 1
            continue

        tile = to_id(ev["pai"])
        nxt = events[i + 1] if i + 1 < len(events) else None
        did = (nxt is not None and nxt.get("type") in MELD_CALL
               and nxt.get("actor") == p)

        #: **先筛「有没有鸣牌机会」**。不能直接拿每一次 `dahai` 去问——
        #: 一局有六七十次打牌，而真正轮得到这一家鸣的位置只有个位数。
        #: 手里有这张（能碰/杠），或者上家打的、能凑顺子（能吃），才算决策点。
        counts = st.my_counts()
        n_have = counts[tile]
        can_pon = n_have >= 2
        can_kan = n_have >= 3
        can_chi = False
        if tile < 27 and actor == (p - 1) % 4:
            lo0 = tile - tile % 9
            for lo, hi in ((tile - 2, tile - 1), (tile - 1, tile + 1),
                           (tile + 1, tile + 2)):
                if lo < lo0 or hi >= lo0 + 9:
                    continue
                if counts[lo] and counts[hi]:
                    can_chi = True
                    break
        if not (can_pon or can_kan or can_chi):
            continue
        stats["有鸣牌机会"] += 1

        _trace.clear()
        try:
            got = act._try_meld(st, tile, actor)
        except Exception as exc:            # noqa: BLE001
            stats[f"异常:{type(exc).__name__}"] += 1
            _trace.clear()
            st.pending_discard = None
            continue
        st.pending_discard = None

        if _trace:
            v, k = _trace[-1]
            out.append((k, float(v), bool(did)))
        elif got is not None:
            # 没走 V 就决定了（大明杠走 `_daiminkan_ok` 那条路）
            stats["没走V(快路)"] += 1
        else:
            stats["有牌但被挡在V前"] += 1
        _trace.clear()
    return out, stats


def scan_file(path: Path) -> tuple[list[tuple[int, float, bool]], Counter]:
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                   # noqa: BLE001
        return [], Counter()
    rows: list[tuple[int, float, bool]] = []
    tot: Counter = Counter()
    for p in range(4):
        r, s = scan_seat(events, p)
        rows.extend(r)
        tot.update(s)
    return rows, tot


def pct(xs: list[float], q: float) -> float:
    if not xs:
        return float("nan")
    s = sorted(xs)
    i = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[i]


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    files = sorted(CORPUS.glob("*.mjlog"))[:n]
    if not files:
        print("没找到牌谱")
        return 1
    print(f"扫 {len(files)} 份人类牌谱 × 4 个视角……")

    rows: list[tuple[int, float, bool]] = []
    agg: Counter = Counter()
    with ProcessPoolExecutor(max_workers=8) as ex:
        for part, stats in ex.map(scan_file, files, chunksize=8):
            rows.extend(part)
            agg.update(stats)

    print(f"\n挡在 V 之前：{dict(agg)}")
    if not rows:
        print("没抽到决策点")
        return 1
    n_call = sum(1 for r in rows if r[2])
    print(f"\n{len(rows):,} 个进了 V 的决策点，人类鸣了 {n_call:,} 次"
          f"（{n_call / len(rows) * 100:.1f}%）")

    # ── 主表：人类「鸣了」那些点的 V 分布 ──────────────────────────
    print("\n# 人类鸣牌时的 V 分布（这是门槛该对齐的东西）\n")
    print("| 组数 | 鸣牌数 | 10% | 25% | 中位 | 75% | 90% | 均值 |")
    print("|---|---|---|---|---|---|---|---|")
    by_k: dict[int, list[tuple[float, bool]]] = defaultdict(list)
    for k, v, did in rows:
        by_k[k].append((v, did))

    all_yes: list[float] = []
    for k in sorted(by_k):
        yes = [v for v, d in by_k[k] if d]
        all_yes.extend(yes)
        if len(yes) < 30:
            continue
        print(f"| {k} | {len(yes):,} | {pct(yes, .1):.2f} | {pct(yes, .25):.2f} "
              f"| **{pct(yes, .5):.2f}** | {pct(yes, .75):.2f} "
              f"| {pct(yes, .9):.2f} | {sum(yes) / len(yes):.2f} |")
    if all_yes:
        print(f"| **全部** | {len(all_yes):,} | {pct(all_yes, .1):.2f} "
              f"| {pct(all_yes, .25):.2f} | **{pct(all_yes, .5):.2f}** "
              f"| {pct(all_yes, .75):.2f} | {pct(all_yes, .9):.2f} "
              f"| {sum(all_yes) / len(all_yes):.2f} |")

    # ── 对照：没鸣的那些点 ────────────────────────────────────────
    print("\n# 对照：人类没鸣的点\n")
    print("| 组数 | 没鸣数 | 25% | 中位 | 75% | 均值 |")
    print("|---|---|---|---|---|---|")
    for k in sorted(by_k):
        no = [v for v, d in by_k[k] if not d]
        if len(no) < 30:
            continue
        print(f"| {k} | {len(no):,} | {pct(no, .25):.2f} | {pct(no, .5):.2f} "
              f"| {pct(no, .75):.2f} | {sum(no) / len(no):.2f} |")

    # ── 门槛该定在哪：让「鸣」的召回和「不鸣」的误伤平衡 ──────────
    print("\n# 门槛扫描（当前 V 尺度）\n")
    print("门槛 = V 要 ≥ 它才鸣。看两件事：能捞回多少人类的鸣牌、")
    print("会误鸣多少人类没鸣的牌。\n")
    print("| 门槛 | 捞回人类鸣牌 | 误鸣人类没鸣 | 总鸣牌量 |")
    print("|---|---|---|---|")
    for thr in (-1.0, -0.5, -0.2, 0.0, 0.2, 0.5, 0.8, 1.2, 1.6, 2.0, 3.0):
        hit = sum(1 for _, v, d in rows if d and v >= thr)
        miss = sum(1 for _, v, d in rows if not d and v >= thr)
        print(f"| {thr:+.1f} | {hit:,} / {n_call:,}"
              f"（{hit / n_call * 100:.0f}%） "
              f"| {miss:,} / {len(rows) - n_call:,}"
              f"（{miss / max(1, len(rows) - n_call) * 100:.0f}%） "
              f"| {hit + miss:,} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
