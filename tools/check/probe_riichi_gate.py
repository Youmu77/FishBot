"""立直判据按形状分组的**拒绝原因**——验 0.9.43 那个假设。

    python tools/check/probe_riichi_gate.py 200 --workers 10

## 要回答什么

**2026-12-11 复测：这个假设的起点数据两条都作废了，不要再引用。**

旧记录（2026-12-08 23:56，`probe_first_tenpai.py`）说：人类两面听的立即立直率
**39.0%**、嵌张 22.1%；而 bot 两面 **20.2%**、嵌张 26.5%——「方向反了」。
`probe_first_tenpai.py:137` 后来自己标了：**那个 20.2% 混了副露点**（副露后本来
不能立直，混进分母会把立直率压低），不是早期版本那么简单，是口径 bug。

2026-12-11 用同一口径各跑一遍：

| 形状 | 人类（2,000 份 / 16,569 点） | bot（200 场 / 637 点） |
|---|---|---|
| 两面 | 69.6% | 84.2% |
| 边张 | 61.1% | 72.1% |
| 双碰 | 58.0% | 73.0% |
| 嵌张 | 43.2% | 69.6% |
| 单骑 | 25.8% | 63.5% |
| **合计** | **58.1%** | **75.7%** |

两件事都变了：人类对形状的敏感度没有 39%→14.7% 那么陡（两面 69.6% → 单骑 25.8%），
而 bot 现在**已经是有序的**（两面 84.2% → 单骑 63.5%），且**每个形状都比人类高**。
旧结论「bot 对形状反向、不敏感」不成立；bot 的问题是听牌率低（门清听牌点占所有
座位·局约 10%，人类 26%），不是不敢立。

下面「假设」那段仍然值得读（`gain` 确实是番数增量），但它要验的**现象**已经不存在：
跑出来的拒绝原因分布要重新解释，别拿 0.9.43 的旧结论去套。

假设（`开发记录.md` 0.9.43 第五节）：`_worth_riichi` 的判据是

    p × gain >= (1 − p) × bar_cost

`gain` 是「暗听番数 +1 的点数增量」：1 番→2 番 gain=1000（要求 `p ≥ 0.50`），
2 番→3 番 gain=1900（只要 `p ≥ 0.34`）。**低番的两面听门槛最高。**

## 怎么测

在「**首次听牌**」那一刻（`probe_first_tenpai` 的口径：打完牌后第一次向听 0），
把 `act` 那五条硬条件 + `riichi.verdict()` 的四条判据走一遍，记下：

- 被哪一条拒（`reason`）
- `total`（加权枚数）、`eff`、`p`（和率）、`gain`（番数增量）

然后按形状分组看**拒绝原因分布**和 **`gain` 的中位数**。如果两面的 `gain`
明显低于嵌张、且「worth」那一格的拒绝率明显高，假设成立。
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from seeds import seeds as seed_list  # noqa: E402  （步长 37，别改回连续种子）
sys.path.insert(0, str(ROOT / "tools" / "game"))

from mjbot import act, riichi                              # noqa: E402
from mjbot.feat import wall_left                           # noqa: E402
from mjbot.shape import shanten, winning_tiles             # noqa: E402
from mjbot.state import GameState                          # noqa: E402
from mjbot.tiles import Z_START, counts_of, to_id          # noqa: E402
from probe_riichi import _shape                            # noqa: E402

#: `verdict()` 可能给出的 `reason`。**`skip_han` / `skip_fu` 2026-12-10 从表里
#: 删掉了**——那两道闸连同 `RiichiConfig` 的字段一起删的，现在只可能返回下面这些。
REASONS = ("ok", "b_riichi", "b_melds", "b_scores", "b_wall", "b_notile",
           "b_shanten", "b_exc", "no_waits", "worth")


def scan_bot(seed: int) -> list[dict]:
    import run_env
    r = run_env.play_one(seed)
    events = r["events"]
    seat = r["bot_seat"]

    rows: list[dict] = []
    st = GameState()
    st.me = seat
    done = False
    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            st = GameState()
            st.me = seat
            done = False
            st.apply(ev)
            continue
        info = None
        if t == "dahai" and ev.get("actor") == seat and not done:
            tile = to_id(ev["pai"])
            if st.my_counts()[tile] > 0:
                info = _judge(st, tile)
        st.apply(ev)
        if done or t != "dahai" or ev.get("actor") != seat:
            continue
        #: 「首次听牌」= 打完牌之后那 13 张第一次向听 0。
        counts = st.my_counts()
        if shanten(counts, st.need) != 0:
            continue
        waits = winning_tiles(counts, st.need)
        if not waits:
            continue
        seen = counts_of(st.all_seen())
        remain = sum(max(0, 4 - seen[w] - counts[w]) for w in waits)
        shape = _shape(counts, st.need, waits)
        honors = all(w >= Z_START for w in waits)
        row = {
            "turn": st.turn, "shape": shape, "remain": remain,
            "good": remain >= 5 or (shape == "双碰" and honors and remain >= 3),
        }
        row.update(info or {})
        rows.append(row)
        done = True
    return rows


def _judge(st, tile: int) -> dict:
    """硬条件 + 四条判据，返回被哪条拒和关键量。

    **硬条件这一层单独拆开报**（`b_riichi` / `b_melds` / `b_scores` / `b_wall` /
    `b_shanten`）：一上来全报 `blocked` 是没用的，得知道卡在哪一条。
    """
    me = st.me or 0
    #: **`riichi_pending` 要先判，而且算「立了」。** 天凤的事件顺序是
    #: 「摸牌 → reach → dahai」，所以 `_judge`（在 dahai 之前调）看到的那一刻
    #: `reach` 事件已经 apply 过了——`riichi_pending` 为 True 正是「这一巡就立直」。
    #: 把它当「已经立过、不可立」排除掉，剩下的分母就只剩「没立直的点」，
    #: 通过率永远是 0（2026-12-09 00:07 第一次跑就是这么错的）。
    if st.riichi_pending:
        return {"reason": "ok"}
    if st.riichi[me]:
        return {"reason": "b_riichi"}
    if st.melds[me]:
        return {"reason": "b_melds"}
    if st.scores[me] < 1000:
        return {"reason": "b_scores"}
    if wall_left(st) < 4:
        return {"reason": "b_wall"}
    counts = st.my_counts()
    if counts[tile] <= 0:
        return {"reason": "b_notile"}
    counts[tile] -= 1
    if shanten(counts, st.need) != 0:
        return {"reason": "b_shanten"}
    try:
        han, fu = act._open_score(st, tile)
    except Exception:                                          # noqa: BLE001
        han, fu = 0, 0
    try:
        v = riichi.verdict(st, tile, han, fu)
    except Exception:                                          # noqa: BLE001
        return {"reason": "b_exc"}
    return {"reason": v["reason"], "han": han, "fu": fu,
            "total": v["total"], "eff": v["eff"],
            "p": v["p"], "gain": v["gain"]}


def _med(vals) -> str:
    v = [x for x in vals if x is not None]
    return f"{st.median(v):.0f}" if v else "—"


def report(rows: list[dict]) -> None:
    n = len(rows)
    #: **只看「可立点」。** `b_riichi`（已经立过）和 `b_melds`（副露过）都是规则上
    #: 不能立的，混进分母会把通过率压成 0——2026-12-09 00:05 第一次跑就是这样，
    #: 71% 的点是 `b_melds`（bot 副露率 0.84 次/局，首次听牌时大多已经副露）。
    live = [r for r in rows if r.get("reason") not in ("b_riichi", "b_melds")]
    blocked = n - len(live)
    print(f"\n首次听牌点 {n:,} 个；其中规则上不可立 {blocked:,}"
          f"（已立直 / 已副露），**可立点 {len(live):,} 个**\n")
    rows = live
    n = len(rows)

    shapes = [s for s, _ in Counter(r["shape"] for r in rows).most_common()]

    print("## 一、按形状的通过率与拒绝原因\n")
    reasons_use = tuple(r for r in REASONS[1:]
                        if r not in ("b_riichi", "b_melds"))
    head = "| 形状 | 可立点 | 通过 | 通过率 | " + " | ".join(reasons_use) + " |"
    print(head)
    print("|---|---|---|" + "---|" * (len(reasons_use) + 1))
    for s in shapes:
        g = [r for r in rows if r["shape"] == s]
        ok = sum(1 for r in g if r.get("reason") == "ok")
        cells = []
        for rs in reasons_use:
            k = sum(1 for r in g if r.get("reason") == rs)
            cells.append(f"{k}" if k else "·")
        print(f"| {s} | {len(g)} | {ok} | **{ok / len(g):.1%}** | "
              + " | ".join(cells) + " |")

    print("\n## 二、关键量的中位数（按形状）\n")
    print("| 形状 | total 中位 | eff 中位 | **p 中位** | **gain 中位** |")
    print("|---|---|---|---|---|")
    for s in shapes:
        g = [r for r in rows if r["shape"] == s]
        print(f"| {s} | {_med([r.get('total') for r in g])} | "
              f"{_med([r.get('eff') for r in g])} | "
              f"{_med([r.get('p') for r in g])} | "
              f"{_med([r.get('gain') for r in g])} |")

    print("\n## 三、「worth」那条拒掉的，p 和 gain 长什么样\n")
    print("| 形状 | worth 拒 | 其中 p 中位 | 其中 gain 中位 | 要求 p ≥ bar/(bar+gain) |")
    print("|---|---|---|---|---|")
    bar = riichi.RIICHI_DEFAULT.bar_cost
    for s in shapes:
        g = [r for r in rows if r["shape"] == s and r.get("reason") == "worth"]
        if not g:
            continue
        gains = [r["gain"] for r in g if r.get("gain")]
        need = (f"{bar / (bar + st.median(gains)):.2f}" if gains else "—")
        print(f"| {s} | {len(g)} | {_med([r.get('p') for r in g])} | "
              f"{_med([r.get('gain') for r in g])} | {need} |")

    print("\n## 四、`gain` 的分布（暗听番数决定）\n")
    print("| 形状 | 0（无役必立） | 1000 | 1900 | 2000+ |")
    print("|---|---|---|---|---|")
    for s in shapes:
        g = [r for r in rows if r["shape"] == s]
        c = Counter(r.get("gain") for r in g)
        z = c.get(0, 0) + sum(1 for r in g if r.get("gain") is None)
        print(f"| {s} | {z} | {c.get(1000, 0)} | {c.get(1900, 0)} | "
              f"{sum(v for k, v in c.items() if isinstance(k, int) and k >= 2000)} |")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("n", nargs="?", type=int, default=100)
    ap.add_argument("--workers", type=int, default=10)
    args = ap.parse_args()

    rows: list[dict] = []
    with cf.ProcessPoolExecutor(max_workers=args.workers) as ex:
        for part in ex.map(scan_bot, seed_list(args.n),
                           chunksize=4):
            rows.extend(part)
    report(rows)


if __name__ == "__main__":
    main()
