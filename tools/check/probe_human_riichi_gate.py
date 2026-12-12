"""人类在**无役 × 各形状**上的立直率，以及把 `riichi.verdict()` 套到人类身上。

    python tools/check/probe_human_riichi_gate.py 1000 --workers 8

## 要回答什么

上一轮（`probe_riichi_gate.py`，2026-12-09 00:05）量出 bot 的立直率比人类**高**
11 个百分点，多出来的全在窄听（嵌张 +31.5pp / 边张 +30.2pp / 双碰 +20.7pp），
两面的差可以忽略（+2.0pp）。当时给的解释是：

> `_worth_detail` 第一条 `if han <= 0: return True`（不立直就只能自摸，必立）
> 在「两面无役」时是对的，在「嵌张无役」时就太粗。

**这个解释要验。** 它预言两件事：

1. 人类的立直率在「无役」和「有役」两档上应该差得**多**——无役必立，有役要比
   点数，所以人类的嵌张立直率应该主要由「无役嵌张」贡献。
2. 把 `verdict()` 套到人类的可立点上，「人类立了但判据拒」的假阴应该集中在
   **有役的窄听**上；而「人类没立但判据放行」的假阳应该集中在**无役的窄听**上
   （因为 `han <= 0` 无条件放行）。

## 口径：和 `probe_first_tenpai.py` 的「首次听牌点」逐个对齐

| | 那边 | 这里 |
|---|---|---|
| 时刻 | `dahai` **之后** 13 张第一次向听 0 | `dahai` **之前** 14 张，扣掉宣言牌后向听 0 |
| 样本 | 每局每座第一个听牌点 | 同（`done` 标志） |
| 立没立 | `pending`（天凤顺序 reach → dahai） | 同 |

**必须是 `dahai` 之前**：`verdict()` 要 14 张的手牌 + 宣言牌，它自己扣那张。
两边扣出来的 13 张是同一份，所以样本能逐格对上上一轮的表。

**只看门清点**：副露之后不能立直（规则），上一轮的教训是混进分母会系统性稀释。
`han` 是**暗听**番数（`act._open_score`，不含立直那 1 番）。
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from mjbot import act, riichi                            # noqa: E402
from mjbot.shape import shanten, winning_tiles          # noqa: E402
from mjbot.state import GameState                       # noqa: E402
from mjbot.tiles import Z_START, counts_of, to_id       # noqa: E402
from mjlog2mjai import parse                            # noqa: E402
from probe_riichi import _shape                         # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"
SHAPES = ("两面", "嵌张", "双碰", "单骑", "边张", "其他")


def scan_file(path: Path) -> list[dict]:
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                      # noqa: BLE001
        return []
    rows: list[dict] = []
    for seat in range(4):
        rows.extend(_scan_seat(events, seat))
    return rows


def _scan_seat(events, seat: int) -> list[dict]:
    rows: list[dict] = []
    st = GameState()
    st.me = seat
    done = False
    pending = False
    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            st = GameState()
            st.me = seat
            done = False
            pending = False
            st.apply(ev)
            continue
        if t == "reach" and ev.get("actor") == seat:
            pending = True
        elif t == "dahai" and ev.get("actor") == seat and not done:
            #: **`apply` 之前**：手牌 14 张、宣言牌还没打——正是 `verdict()` 要的。
            #: `done` 在 `apply` 之后才置位，所以这里看到的是「每局第一听」。
            tile = to_id(ev["pai"])
            counts = st.my_counts()
            if counts[tile] > 0:
                counts[tile] -= 1
                if shanten(counts, st.need) == 0:
                    waits = winning_tiles(counts, st.need)
                    if waits:
                        rows.append(_row(st, seat, tile, counts, waits, pending))
                        done = True
        st.apply(ev)
        if t == "dahai" and ev.get("actor") == seat:
            pending = False
    return rows


def _row(st, seat, tile: int, counts, waits, pending: bool) -> dict:
    """一个「可立点」的全部量。

    **门清点之外一律标 `menzen=False`**，报告里先剔掉——副露之后不能立直，
    分母里混进它们会把立直率压下去，而人类和 bot 的副露率差两倍多。
    """
    seen = counts_of(st.all_seen())
    remain = sum(max(0, 4 - seen[w] - counts[w]) for w in waits)
    shape = _shape(counts, st.need, waits)
    honors = all(w >= Z_START for w in waits)
    menzen = not st.melds[seat]
    row = {
        "turn": st.turn, "shape": shape, "remain": remain,
        "menzen": menzen,
        "good": remain >= 5 or (shape == "双碰" and honors and remain >= 3),
        #: 人类这一巡就立了吗。`pending` 是 reach 事件设的，`dahai` 之后清。
        "human": bool(pending),
        "han": None, "reason": None,
        "total": None, "eff": None, "p": None, "gain": None,
    }
    if not menzen:
        return row
    try:
        han, fu = act._open_score(st, tile)
    except Exception:                                      # noqa: BLE001
        return row
    row["han"] = han
    try:
        v = riichi.verdict(st, tile, han, fu)
    except Exception:                                      # noqa: BLE001
        row["reason"] = "b_exc"
        return row
    row.update(reason=v["reason"], total=v["total"], eff=v["eff"],
               p=v["p"], gain=v["gain"])
    return row


def _pct(a: int, b: int) -> str:
    return f"{a / b:.1%}" if b else "—"


def _med(vals) -> str:
    v = sorted(x for x in vals if x is not None)
    return f"{v[len(v) // 2]:.0f}" if v else "—"


def _med2(vals) -> str:
    """概率用两位小数——`_med` 的 `:.0f` 会把 0.41 显示成 0。"""
    v = sorted(x for x in vals if x is not None)
    return f"{v[len(v) // 2]:.3f}" if v else "—"


def _han_bucket(h) -> str:
    if h is None:
        return "?"
    if h <= 0:
        return "无役"
    if h == 1:
        return "1 番"
    if h == 2:
        return "2 番"
    return "3 番+"


def report(rows: list[dict], n_files: int) -> None:
    n = len(rows)
    mz = [r for r in rows if r["menzen"]]
    print(f"\n{n_files:,} 份牌谱 → 首次听牌点 {n:,} 个，其中**门清 {len(mz):,}"
          f"（{_pct(len(mz), n)}）**，下面只看门清点\n")

    live = [r for r in mz if r["reason"] not in
            ("b_riichi", "b_melds", "b_scores", "b_wall", None)]
    print(f"可立点（硬条件全过）**{len(live):,}**；"
          f"其中人类实际立直 {sum(1 for r in live if r['human']):,}"
          f" = **{_pct(sum(1 for r in live if r['human']), len(live))}**\n")

    # ── 一、人类立直率：无役 vs 有役，按形状 ─────────────────────
    print("## 一、人类的立即立直率（无役 / 有役 × 形状）\n")
    print("| 形状 | 无役点 | 无役立直率 | 有役点 | 有役立直率 | 合计 | 合计立直率 |")
    print("|---|---|---|---|---|---|---|")
    for s in SHAPES:
        g = [r for r in live if r["shape"] == s]
        if not g:
            continue
        z = [r for r in g if (r["han"] or 0) <= 0]
        y = [r for r in g if (r["han"] or 0) > 0]
        zi = sum(1 for r in z if r["human"])
        yi = sum(1 for r in y if r["human"])
        ai = zi + yi
        print(f"| {s} | {len(z):,} | **{_pct(zi, len(z))}** | {len(y):,} | "
              f"{_pct(yi, len(y))} | {len(g):,} | {_pct(ai, len(g))} |")
    z = [r for r in live if (r["han"] or 0) <= 0]
    y = [r for r in live if (r["han"] or 0) > 0]
    zi = sum(1 for r in z if r["human"])
    yi = sum(1 for r in y if r["human"])
    print(f"| **合计** | {len(z):,} | **{_pct(zi, len(z))}** | {len(y):,} | "
          f"**{_pct(yi, len(y))}** | {len(live):,} | "
          f"**{_pct(zi + yi, len(live))}** |")

    # ── 二、混淆矩阵：判据 vs 人类 ──────────────────────────────
    print("\n## 二、`verdict()` 套到人类可立点上的混淆矩阵\n")
    ok = [r for r in live if r["reason"] == "ok"]
    no = [r for r in live if r["reason"] != "ok"]
    print("| | 人类立了 | 人类没立 |")
    print("|---|---|---|")
    print(f"| **判据放行** | {sum(1 for r in ok if r['human']):,}（一致） | "
          f"{sum(1 for r in ok if not r['human']):,}（**假阳**） |")
    print(f"| **判据拒绝** | {sum(1 for r in no if r['human']):,}（**假阴**） | "
          f"{sum(1 for r in no if not r['human']):,}（一致） |")
    tp = sum(1 for r in ok if r["human"])
    fp = sum(1 for r in ok if not r["human"])
    fn = sum(1 for r in no if r["human"])
    tn = sum(1 for r in no if not r["human"])
    print(f"\n一致率 **{_pct(tp + tn, len(live))}**；"
          f"在人类立直的点上判据也立的比例（**召回**）**{_pct(tp, tp + fn)}**；"
          f"判据放行的点里人类真立的比例（**精确率**）**{_pct(tp, tp + fp)}**\n")

    # ── 三、假阴：人类立了而判据拒 ─────────────────────────────
    print("## 三、假阴（人类立了、判据拒）——按形状和拒绝原因\n")
    fs = [r for r in no if r["human"]]
    if fs:
        print("| 形状 | 假阴 | 占该形状人类立直 | " +
              " | ".join(sorted({r["reason"] for r in fs})) + " |")
        print("|---|---|---|" + "---|" * len({r["reason"] for r in fs}))
        rs = sorted({r["reason"] for r in fs})
        for s in SHAPES:
            g = [r for r in fs if r["shape"] == s]
            if not g:
                continue
            base = sum(1 for r in live if r["shape"] == s and r["human"])
            c = Counter(r["reason"] for r in g)
            print(f"| {s} | {len(g):,} | {_pct(len(g), base)} | " +
                  " | ".join(str(c.get(x, 0)) if c.get(x) else "·"
                             for x in rs) + " |")
        print("\n假阴的 `p` 中位 / `gain` 中位：" +
              f"**{_med2([r['p'] for r in fs])}** / "
              f"**{_med([r['gain'] for r in fs])}**（要求 "
              f"p ≥ {riichi.RIICHI_DEFAULT.bar_cost / (riichi.RIICHI_DEFAULT.bar_cost + 1):.2f}"
              " 以上，gain 越小要求越高）")
    else:
        print("没有。")

    # ── 四、假阳：人类没立而判据放行 ───────────────────────────
    print("\n## 四、假阳（人类没立、判据放行）——按形状和番数\n")
    fp_rows = [r for r in ok if not r["human"]]
    print("| 形状 | 假阳 | 占该形状人类没立 | 其中无役 | 其中 1 番 | 2 番+ |")
    print("|---|---|---|---|---|---|")
    for s in SHAPES:
        g = [r for r in fp_rows if r["shape"] == s]
        if not g:
            continue
        base = sum(1 for r in live if r["shape"] == s and not r["human"])
        h = Counter(_han_bucket(r["han"]) for r in g)
        print(f"| {s} | {len(g):,} | {_pct(len(g), base)} | "
              f"{h.get('无役', 0):,} | {h.get('1 番', 0):,} | "
              f"{h.get('2 番', 0) + h.get('3 番+', 0):,} |")

    # ── 五、判据三档：无役必立那条单独看 ───────────────────────
    print("\n## 五、`han <= 0` 那条「无役必立」的实际效果\n")
    print("| 形状 | 无役可立点 | 判据放行 | 人类立了 | 判据放行·人类没立 |")
    print("|---|---|---|---|---|")
    for s in SHAPES:
        g = [r for r in z if r["shape"] == s]
        if not g:
            continue
        o = sum(1 for r in g if r["reason"] == "ok")
        hu = sum(1 for r in g if r["human"])
        print(f"| {s} | {len(g):,} | {_pct(o, len(g))} | {_pct(hu, len(g))} | "
              f"{(o - hu) if o > hu else 0:,} |")


def report_threshold(rows: list[dict]) -> None:
    """**找门槛的依据**：人类立了 / 没立的两批，`total` 和 `turn` 差在哪。

    第五节的结论是「`han <= 0` 那条在窄听上放行过宽」（嵌张假阳 57/82）。
    但「放行过宽」只是个方向，**要改判据得知道拒哪一批**。如果人类立的
    那批 `total` 明显高、没立的那批明显低，那加一条枚数门槛就有依据；
    如果两批的分布几乎重合，那这条判据就分不出来，动它只是换个错法。
    """
    live = [r for r in rows if r["menzen"]
            and r["reason"] not in ("b_riichi", "b_melds", "b_scores",
                                    "b_wall", None)]
    z = [r for r in live if (r["han"] or 0) <= 0]
    y = [r for r in live if (r["han"] or 0) > 0]
    for title, grp in (("无役", z), ("有役", y)):
        print(f"\n## 六（{title}）、人类立 / 没立的 `total`、`turn`、`remain`\n")
        print("| 形状 | 立了 n | 立了 total | 立了 turn | 没立 n | "
              "没立 total | 没立 turn | total 差 |")
        print("|---|---|---|---|---|---|---|---|")
        for s in SHAPES:
            g = [r for r in grp if r["shape"] == s]
            h = [r for r in g if r["human"]]
            m = [r for r in g if not r["human"]]
            if not h or not m:
                continue
            th = _num_med([r["total"] for r in h])
            tm = _num_med([r["total"] for r in m])
            d = (f"{th - tm:+.1f}" if th is not None and tm is not None
                 else "—")
            print(f"| {s} | {len(h):,} | {_fmt1(th)} | {_med([r['turn'] for r in h])} | "
                  f"{len(m):,} | {_fmt1(tm)} | {_med([r['turn'] for r in m])} | "
                  f"**{d}** |")

    #: **第七节（单骑被 `skip_max_tiles` 拒）2026-12-10 删掉了。** 那道闸早就由
    #: EV 判据接管、`verdict()` 也不再返回那个 `reason`，所以这一节从 2026-12-09
    #: 21:24 起恒为空；`RiichiConfig.skip_max_tiles` 字段本身也在 2026-12-10 删了。
    #: 「人类立了而 bot 被判窄」这个问题改成看 `worth`（EV 拒）那一格，见第六节。


def _num_med(vals) -> float | None:
    v = sorted(x for x in vals if x is not None)
    return float(v[len(v) // 2]) if v else None


def _fmt1(x) -> str:
    return "—" if x is None else f"{x:.1f}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("n", nargs="?", type=int, default=500)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    files = sorted(CORPUS.glob("*.mjlog"))[:args.n]
    print(f"{len(files):,} 份，{args.workers} 进程……")
    rows: list[dict] = []
    with cf.ProcessPoolExecutor(max_workers=args.workers) as ex:
        for part in ex.map(scan_file, files, chunksize=8):
            rows.extend(part)
    report(rows, len(files))
    report_threshold(rows)


if __name__ == "__main__":
    main()
