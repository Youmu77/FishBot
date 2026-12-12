#!/usr/bin/env python3
"""bot 自己退不退向听，以及「同一向听内选差了」有多少。

    python tools/check/probe_bot_retreat.py 牌谱/bot20000
    python tools/check/probe_bot_retreat.py 牌谱/bot20000 -w 8

## 为什么要它

人类那边（`probe_retreat.py`）已经量出来了：**进攻场景**（巡 <10 且没人立直）
在 before ≤2 时，人类在有退向听选项的决策点里只退了 **1.9%**。退向听基本等于
防守（77% 打的是立直家的现物）。

所以「bot 好型率只有 27.7%、人类 65~70%」这件事，很可能**不是退向听退出来的**：
拆掉一个两面搭子通常向听数不变（8 张进张变 4 张，还是同一向听）。要抓的是
「同一向听内，选了一张进张更少的牌」。

这份脚本量两件事：

1. **退向听率** —— 口径、分档、自检全部直接复用 `probe_retreat`，一个数都不改，
   好让两边的表能并排看。
2. **进张损失** —— 每个决策点，把「不退向听的候选」各自算一遍进张数，
   取最大的当 `best`，bot 实际打的那张当 `cur`，`loss = best - cur`。
   这是「选差了」的度量。

## 进张数的口径

    某张打完剩 13 张，摸到什么能降向听，那些牌还剩几张

剩余数按 `state.all_seen()`（全场牌河 + 副露 + 宝牌指示牌）扣，**不含自己手牌**，
所以 `4 - seen[t] - c13[t]` 是对的。不听牌时也这么算——向听 0 的 `c+t` 会返回
-1（和了），同样算「降了」，口径连续。

**退向听的候选不参与比 best。** 那已经是另一个决策（而且上表单独统计了），
混进来会把「拆两面」和「整手牌放慢」搅在一起。

## 只对座位 0 算进张损失

`run_env.py` 里只有座位 0 坐的是我们的 bot，其余三家是 riichienv 自带的机器人。
它们的进张损失跟我们无关，算了只是白烧 CPU（每个决策点要枚举 34 种摸牌）。
退向听表四个座位都出，当作对照基线。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import concurrent.futures as cf
import json

import probe_retreat as pr
from mjbot.shape import shanten
from mjbot.state import GameState
from mjbot.tiles import counts_of, to_id


#: 进张损失的分档。0 是「打对了」，往上每档是「少了几张进张」。
_LOSS = (("0", 0, 0), ("1–2", 1, 2), ("3–5", 3, 5), ("6–9", 6, 9), ("10+", 10, 10**6))


def _bucket(before: int) -> str:
    return pr._bucket_before(before)


def _new_loss() -> dict:
    return {"n": {}, "sum": {}, "bucket": {}, "zero": {}, "worst": []}


def _add(d: dict, key: tuple, v: int) -> None:
    d[key] = d.get(key, 0) + v


def _ukeire(c13: list[int], need: int, seen: list[int], base: int) -> int:
    """这 13 张的进张数：摸到能让向听降下去的牌，还剩几张。"""
    n = 0
    for t in range(34):
        if c13[t] >= 4:
            continue
        c = list(c13)
        c[t] += 1
        if shanten(c, need) < base:
            n += max(0, 4 - seen[t] - c13[t])
    return n


def _measure_loss(st: GameState, ev: dict, seat: int, loss: dict) -> None:
    """一个决策点的进张损失。`st` 还没 apply 这条 dahai。"""
    if st.drawn is None or st.riichi[seat]:
        return
    melds = st.melds[seat]
    need = 4 - len(melds)
    hand = st.hand
    if len(hand) != 3 * need + 2:
        return
    tile = to_id(ev["pai"])
    if tile is None or tile not in hand or st.drawn not in hand:
        return

    counts14 = counts_of(hand)
    seen = counts_of(st.all_seen())
    c13 = list(counts14)
    c13[st.drawn] -= 1
    before = shanten(c13, need)

    # **基准用 14 张的向听**，不是摸牌前的 13 张。摸到一张好牌再打掉一张浮牌，
    # 向听会从 `before` 掉到 `before-1`——那是正常的好棋，拿 `before` 当基准会
    # 把它误判成「退向听」排掉。`shanten(c14)` 已经是所有打法里的最小值，
    # 所以 `a > base` 就真的是「宁可放慢」，`a < base` 不可能出现。
    base = shanten(counts14, need)

    turn = st.turn
    scene = "进攻" if (turn < 10 and not any(st.riichi)) else "防守"
    key = (scene, _bucket(before))

    best = -1
    cur = -1
    best_tile = -1
    for k in range(34):
        if counts14[k] == 0:
            continue
        if k == st.drawn:
            c = c13
        else:
            c = list(counts14)
            c[k] -= 1
        a = shanten(c, need)
        if a > base:             # 退向听是另一个决策，上表已经单独统计
            continue
        u = _ukeire(c, need, seen, a)
        if k == tile:
            cur = u
        if u > best:
            best, best_tile = u, k

    if cur < 0:
        _add(loss["n"], key + ("退向听",), 1)
        return

    d = max(0, best - cur)
    _add(loss["n"], key, 1)
    _add(loss["sum"], key, d)
    if d == 0:
        _add(loss["zero"], key, 1)
    for label, lo, hi in _LOSS:
        if lo <= d <= hi:
            _add(loss["bucket"], key + (label,), 1)
            break
    if d >= 6 and len(loss["worst"]) < 12:
        loss["worst"].append((st.turn, before, tile, best_tile, cur, best, d))


def _merge_loss(dst: dict, src: dict) -> None:
    for k in ("n", "sum", "bucket", "zero"):
        for kk, vv in src[k].items():
            dst[k][kk] = dst[k].get(kk, 0) + vv
    if len(dst["worst"]) < 12:
        dst["worst"].extend(src["worst"][: 12 - len(dst["worst"])])


def work(path: str) -> tuple[list[dict], dict]:
    aggs = [pr._new_agg() for _ in range(4)]
    for a in aggs:
        a["name"] = Path(path).name
    loss = _new_loss()
    try:
        text = Path(path).read_text(encoding="utf-8")
        events = [json.loads(x) for x in text.splitlines() if x.strip()]
    except Exception as exc:                     # noqa: BLE001
        for a in aggs:
            a["fatal"] = f"{type(exc).__name__}: {exc}"
        return aggs, loss

    for a in aggs:
        a["n_events"] = len(events)
        a["n_kyoku"] = sum(1 for ev in events if ev.get("type") == "start_kyoku")

    for seat in range(4):
        st = GameState()
        st.me = seat
        agg = aggs[seat]
        for ev in events:
            if ev.get("type") == "dahai" and ev.get("actor") == seat:
                pr._measure(st, ev, seat, agg)
                if seat == 0:
                    _measure_loss(st, ev, seat, loss)
            try:
                st.apply(ev)
            except Exception:                    # noqa: BLE001
                agg["skip"]["重放异常（该座位中断）"] += 1
                break
    return aggs, loss


def _pct(n: int, total: int) -> str:
    return f"{n / total:.1%}" if total else "—"


def _table_loss(loss: dict) -> None:
    print("\n**表三 · 进张损失**（只算座位 0；分母 = 打出去不退向听的决策点）\n")
    print("| 场景 | before | 决策点 | 平均损失 | 一张没丢 | 丢 1–2 | 丢 3–5 | 丢 6–9 | 丢 10+ |")
    print("|---|---|---|---|---|---|---|---|---|")

    def row(label: str, keys: list[tuple]) -> None:
        n = sum(loss["n"].get(k, 0) for k in keys if isinstance(k, tuple))
        s = sum(loss["sum"].get(k, 0) for k in keys if isinstance(k, tuple))
        cells = [str(n), f"**{s / n:.2f}**" if n else "—",
                 _pct(loss["zero"].get(keys[0][:2], 0) if len(keys) == 1 else
                      sum(loss["zero"].get(k, 0) for k in keys), n)]
        for lbl, _, _ in _LOSS[1:]:
            cells.append(_pct(sum(loss["bucket"].get(k + (lbl,), 0) for k in keys), n))
        print(f"| {label} | " + " | ".join(cells) + " |")

    for scene in ("进攻", "防守"):
        for b in pr._BEFORE:
            k = (scene, b)
            if loss["n"].get(k, 0):
                row(f"{scene} | {b}", [k])
        keys = [(scene, b) for b in pr._BEFORE]
        row(f"**{scene} 合计** |", keys)


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("-") and not a.isdigit()]
    root = Path(args[0]) if args else ROOT / "牌谱" / "bot20000"
    if not root.is_absolute():
        root = ROOT / root
    files = sorted(root.glob("*.jsonl"))
    if not files:
        print(f"没有牌谱：{root}")
        return 1

    workers = 1
    argv = sys.argv[1:]
    for i, a in enumerate(argv):
        if a == "-w" and i + 1 < len(argv):
            workers = max(1, int(argv[i + 1]))
    workers = min(workers, len(files))

    print(f"读 {len(files)} 份 bot 牌谱：{root}（{workers} 进程）")

    totals = [pr._new_agg() for _ in range(4)]
    for t in totals:
        t.update({"files_warn": 0, "files_fatal": 0, "events": [], "kyoku": [],
                  "fatal_sample": [], "warn_sample": []})
    loss_total = _new_loss()

    if workers == 1:
        outs = (work(str(p)) for p in files)
        for aggs, loss in outs:
            for i in range(4):
                pr._merge(totals[i], aggs[i])
            _merge_loss(loss_total, loss)
    else:
        with cf.ProcessPoolExecutor(max_workers=workers) as ex:
            for aggs, loss in ex.map(work, [str(p) for p in files]):
                for i in range(4):
                    pr._merge(totals[i], aggs[i])
                _merge_loss(loss_total, loss)

    for seat in range(4):
        tag = "座位 0 · 我们的 bot" if seat == 0 else f"座位 {seat} · 引擎自带 bot（对照）"
        print(f"\n\n# {tag}\n")
        pr._table_before(totals[seat])

    _table_loss(loss_total)

    print("\n**自检**")
    print(f"- 四座位退向听打摸切张数（应为 0）：{sum(t['tail_bad'] for t in totals)}")
    print(f"- 四座位「退了却数不出选项」（应为 0）：{sum(t['opt_bad'] for t in totals)}")
    print(f"- 重放中断：{sum(t['skip'].get('重放异常（该座位中断）', 0) for t in totals)}")
    print(f"- 失败文件：{sum(t['files_fatal'] for t in totals)}"
          f"，带警告：{sum(t['files_warn'] for t in totals)}")
    if loss_total["worst"]:
        print("\n**损失最大的几个点**（巡目 / 前向听 / 打的 / 该打的 / 打后进张 / 最好进张 / 差）")
        for w in loss_total["worst"][:8]:
            print(f"- {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
