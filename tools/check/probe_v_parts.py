"""V 的分项诊断：人类鸣牌时，哪一项在说「别鸣」。

**要回答的问题**：人类鸣牌的 V 中位是 −0.50（门清时），说明 bot 的账本认为
这些牌「不划算」，人类却鸣了。那是哪一项扣的？

    V = Δspeed·w + Δpoints/w_pts + Δsafety·w − route_cost − defend_penalty·档位

逐项摊开，分「人类鸣了」「人类没鸣」两组对比，再看「鸣了但 V<0」那批。
如果某一项在鸣了的这批上也是负的/极小，那就是它漏了东西。

    python tools/check/probe_v_parts.py            # 200 份

复用 `probe_v_human` 的重放逻辑（四视角、开 V、patch should_meld），只是记的
东西多一点。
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

#: (V, d_speed, d_points, d_safety, route_cost, penalty, n_melds, shanten_before,
#:  turn, dora, tiles_left, is_chi, shanten_after)
_parts: list[tuple] = []
#: `_post_meld_choice` 返回的「鸣完并打掉一张之后的向听」。**必须在那一层拿**——
#: 第一版在外面用 `after_counts` 重算，那是「还没打牌」的 11 张，`shanten()`
#: 拿到的张数不对，算出来的「向听没降」是假的（所以 V≥0 那批 100% 没降、
#: 却又有 3.78 的 Δspeed，自相矛盾）。
_after: list[int] = []
_orig_should = meld.should_meld
_orig_choice = act._post_meld_choice


def _patched_choice(after_counts, need, seen, banned, points_of=None):
    got = _orig_choice(after_counts, need, seen, banned, points_of=points_of)
    _after.append(got[1] if got is not None else -1)
    return got


def _patched(v, ctx, cfg=None, level=0.0):
    d = _orig_should(v, ctx, cfg, level)
    c = cfg if cfg is not None else meld.MELD_DEFAULT
    cost = meld.route_cost(ctx.n_melds, ctx.turn, c,
                           dora=ctx.dora, lost_han=ctx.lost_han,
                           shanten=ctx.shanten_before,
                           has_yaku=ctx.has_yaku_after)
    sa = _after[-1] if _after else ctx.shanten_before
    _parts.append((
        d.score, v.d_speed, v.d_points / c.points_per_unit, v.d_safety,
        cost, c.defend_penalty * max(0.0, min(1.0, level)),
        ctx.n_melds, ctx.shanten_before, ctx.turn, ctx.dora, ctx.tiles_left,
        ctx.meld_kind == "chi", sa,
    ))
    return d


meld.should_meld = _patched
act.should_meld = _patched
act._post_meld_choice = _patched_choice
meld.configure(cfg=meld.MeldConfig(enabled=True, meld_threshold_by_count=(0.20, 0.20, 0.20, 0.20)))


def scan_seat(events, p: int):
    rows: list[tuple] = []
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
            continue
        if st.riichi[p]:
            stats["自己立直中"] += 1
            continue

        tile = to_id(ev["pai"])
        nxt = events[i + 1] if i + 1 < len(events) else None
        did = (nxt is not None and nxt.get("type") in MELD_CALL
               and nxt.get("actor") == p)

        counts = st.my_counts()
        n_have = counts[tile]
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
        if not (n_have >= 2 or can_chi):
            continue

        _parts.clear()
        _after.clear()
        try:
            got = act._try_meld(st, tile, actor)
        except Exception as exc:            # noqa: BLE001
            stats[f"异常:{type(exc).__name__}"] += 1
            _parts.clear()
            _after.clear()
            st.pending_discard = None
            continue
        st.pending_discard = None

        if _parts:
            rows.append(_parts[-1] + (bool(did),))
        elif got is not None:
            stats["没走V(快路)"] += 1
        else:
            stats["挡在V前"] += 1
        _parts.clear()
        _after.clear()
    return rows, stats


def scan_file(path: Path):
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                   # noqa: BLE001
        return [], Counter()
    rows: list[tuple] = []
    tot: Counter = Counter()
    for p in range(4):
        r, s = scan_seat(events, p)
        rows.extend(r)
        tot.update(s)
    return rows, tot


def mean(xs) -> float:
    xs = list(xs)
    return sum(xs) / len(xs) if xs else float("nan")


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    files = sorted(CORPUS.glob("*.mjlog"))[:n]
    if not files:
        print("没找到牌谱")
        return 1
    print(f"扫 {len(files)} 份 × 4 视角……")

    rows: list[tuple] = []
    agg: Counter = Counter()
    with ProcessPoolExecutor(max_workers=8) as ex:
        for part, stats in ex.map(scan_file, files, chunksize=8):
            rows.extend(part)
            agg.update(stats)
    print(f"挡在 V 之前：{dict(agg)}")
    if not rows:
        print("没拿到样本")
        return 1

    COL = ("V   ", "Δspeed", "Δpoints", "Δsafety", "route", "penalty")
    print(f"\n{len(rows):,} 个决策点\n")

    print("# 两组对比：各分项的均值\n")
    print("| 组别 | 点数 | " + " | ".join(COL) + " | 组数 | 向听 | 巡目 | 宝牌 | 剩牌 |")
    print("|---|---|" + "---|" * (len(COL) + 5))
    for label, cond in (("人类鸣了", True), ("人类没鸣", False)):
        sel = [r for r in rows if r[13] is cond]
        if not sel:
            continue
        vals = [mean(r[i] for r in sel) for i in range(6)]
        tail = [mean(r[i] for r in sel) for i in (6, 7, 8, 9, 10)]
        print(f"| {label} | {len(sel):,} | "
              + " | ".join(f"{v:+.3f}" for v in vals) + " | "
              + " | ".join(f"{v:.2f}" for v in tail) + " |")

    print("\n# 按组数拆：人类鸣了的均值\n")
    by_k: dict[int, list[tuple]] = defaultdict(list)
    for r in rows:
        by_k[r[6]].append(r)
    print("| 组数 | 点数 | " + " | ".join(COL) + " | 向听 | 巡目 | 剩牌 | 吃占 |")
    print("|---|---|" + "---|" * (len(COL) + 4))
    for k in sorted(by_k):
        yes = [r for r in by_k[k] if r[13]]
        if len(yes) < 30:
            continue
        vals = [mean(r[i] for r in yes) for i in range(6)]
        print(f"| {k} | {len(yes):,} | "
              + " | ".join(f"{v:+.3f}" for v in vals) + " | "
              f"{mean(r[7] for r in yes):.2f} | {mean(r[8] for r in yes):.1f} | "
              f"{mean(r[10] for r in yes):.0f} | "
              f"{sum(1 for r in yes if r[11]) / len(yes) * 100:.0f}% |")

    print("\n# 只看「人类鸣了、但 V < 0」那批（门清）\n")
    bad = [r for r in rows if r[13] and r[0] < 0 and r[6] == 0]
    good = [r for r in rows if r[13] and r[0] >= 0 and r[6] == 0]
    if bad:
        print(f"共 {len(bad):,} 个（门清鸣牌里 {len(bad) / max(1, len(bad) + len(good)) * 100:.0f}%）\n")
        print("| | 点数 | " + " | ".join(COL) + " | 向听 前→后 | 巡目 | 剩牌 |")
        print("|---|" + "---|" * (len(COL) + 3))
        for label, sel in (("V<0", bad), ("V≥0", good)):
            if not sel:
                continue
            vals = [mean(r[i] for r in sel) for i in range(6)]
            print(f"| {label} | {len(sel):,} | "
                  + " | ".join(f"{v:+.3f}" for v in vals) + " | "
                  f"{mean(r[7] for r in sel):.2f} → {mean(r[12] for r in sel):.2f} "
                  f"| {mean(r[8] for r in sel):.1f} | "
                  f"{mean(r[10] for r in sel):.0f} |")

        # 向听是否降了，两组各占多少
        print("\n**向听降没降**\n")
        print("| 组别 | 降了 | 没降 | 退向听 |")
        print("|---|---|---|---|")
        for label, sel in (("人类鸣了(V<0)", bad), ("人类鸣了(V≥0)", good),
                           ("人类没鸣", [r for r in rows
                                       if not r[13] and r[6] == 0])):
            if not sel:
                continue
            d0 = sum(1 for r in sel if r[12] < r[7])
            d1 = sum(1 for r in sel if r[12] == r[7])
            d2 = sum(1 for r in sel if r[12] > r[7])
            n = len(sel)
            print(f"| {label} | {d0 / n * 100:.0f}% | {d1 / n * 100:.0f}% "
                  f"| {d2 / n * 100:.0f}% |")

        # 逆推：每一档「向听没降」该补多少分才能翻正
        print("\n**反事实：给「向听没降」补分，能翻正多少**\n")
        print("| 补分 | V<0 那批翻正 | 全体门清鸣牌翻正 | 全体门清没鸣也翻正(误) |")
        print("|---|---|---|---|")
        all0 = [r for r in rows if r[13] and r[6] == 0]
        no0 = [r for r in rows if not r[13] and r[6] == 0]
        for add in (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0):
            fix = sum(1 for r in bad if r[0] + (add if r[12] == r[7] else 0) >= 0)
            allfix = sum(1 for r in all0
                         if r[0] + (add if r[12] == r[7] else 0) >= 0)
            misfix = sum(1 for r in no0
                         if r[0] + (add if r[12] == r[7] else 0) >= 0)
            print(f"| +{add:.1f} | {fix / len(bad) * 100:.0f}% "
                  f"| {allfix / len(all0) * 100:.0f}% "
                  f"| {misfix / max(1, len(no0)) * 100:.0f}% |")

        # route_cost 那条反事实留着做对照
        print("\n**对照：如果 route_cost 打几折**\n")
        print("| route_cost 系数 | V<0 那批翻正 | 全体门清鸣牌翻正 |")
        print("|---|---|---|")
        for f in (1.0, 0.6, 0.4, 0.0):
            fixed = sum(1 for r in bad if r[0] + r[4] * (1 - f) >= 0)
            allfix = sum(1 for r in all0 if r[0] + r[4] * (1 - f) >= 0)
            print(f"| ×{f:.2f} | {fixed / len(bad) * 100:.0f}% "
                  f"| {allfix / len(all0) * 100:.0f}% |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
