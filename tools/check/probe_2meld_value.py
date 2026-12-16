#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""已有一副露时，第二鸣的估值和它后面实际发生了什么。

## 要回答的问题

`待办事项.md` 0b（第二节）：`d_points` 在**已副露**时系统性过估——
k=1 的 `1→1` 是 +244、`2→1` 是 +278，k=2 的 `1→1` 是 **+1,058**（0.9.163），
而对局实测是亏的。现存探针只到「采纳率」（`probe_meld_block.py`）或
「V 拆项」（`probe_meld_v_parts.py`），没有把「V 说的」和「局末实际发生的」对上。

## 两种模式

1. **描述（默认）**：四席同配置 `all` 自对抗，记录每个候选的 V 三维 /
   before→after 向听 / take，再按局座分三组对照结局：
   - A：这一局这一座采纳过第二鸣
   - B：有第二鸣候选、全部拒绝
   - C：没有第二鸣候选
2. **`--intervene`（配对反事实）**：同一批 seed 跑两遍——A 正常、
   B 拦掉座位 0 的第二鸣（`_meld_accept` 在 k==1 且 me==0 时直接 False）。
   只拿 A 批里「座位 0 采纳过第二鸣」的局座，比较两批同一局座的结局 / 局收支差。
   **这是探针里唯一直接回答「第二鸣值不值」的数字**，也是 `d_points` 校准的锚。
   AGENTS 判参规矩第 8 条：少于 150 场看不出方向；40 场冒烟只证明接上了。

## 口径

- 「第二鸣」= 吃 / 碰 / 大明杠（暗杠、加杠不算副露；`probe_meld_outcome.py`
  同口径）。k = 这一手之前已有的副露组数，k == 1 就是第二鸣的机会。
- 结局走 `tools/game/outcome.py` 的六类（唯一口径），按「局 × 座」记。
- 和牌点 = `−Σ(负的 deltas) − 300×本场`（`simple.py` 同款，不含立直棒）。
- 局收支 = 该局该座 `hora.deltas` 之和；流局为 0。它比「和牌点」宽——
  放铳、被自摸都算进来，是配对比较用的那个数。
- 四席都记录；**干预模式只动座位 0**（被测量者），其他三家仍是正常策略。
  代价：座位 0 的决定会经由牌河改变其他三家的后续行为，所以配对差是
  「整条对局链」的效应，不是「只换这一次鸣牌」的干净反事实——可作诊断，
  不作验收。验收要等 0d 的 `d_speed` / `d_points` 解耦后走 `quad --group 4`。

## 种子

默认走 `seeds.random_seeds`（测试日志「常用测试方法」2026-12-11 定：实验每次
随机抽一批，等步长、步长是 1,000~999,999 的随机质数），输出里打 `base+step`——
**记下来才能复现**。`--fixed` 回退固定池 9700/37（`simple.py` 逐位验收口径）。

## 用法

    python tools/check/probe_2meld_value.py 1000            # 描述，随机种子
    python tools/check/probe_2meld_value.py 1000 --intervene
    python tools/check/probe_2meld_value.py 100 --fixed      # 固定池（复现历史）
    # 单独动 k≥1 的门槛（默认 None = 全用 2.6）
    python tools/check/probe_2meld_value.py 200 --fixed --set "meld_threshold_by_count=2.6:2.2:2.2:2.2"
"""
from __future__ import annotations

import concurrent.futures as cf
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
for _sub in ("game", "tune", "check"):
    sys.path.insert(0, str(ROOT / "tools" / _sub))

from outcome import (DEAL_IN, DRAW, KINDS, LABELS, PASS, RON_WIN,  # noqa: E402
                     TSUMO_LOSS, TSUMO_WIN, seat_endings)
from seeds import random_seeds, seeds as _fixed_seeds             # noqa: E402

#: 进候选记录的最大 k。第四副露（k=3）已经很少，再往上并进同一格。
MAX_K = 4

#: worker 进程内的采样开关。`_install` 装的补丁读它，`work` 在跑之前改。
_MODE = {"intervene": False}

#: 当前对局 seed（patch 记录候选时带上，事后按场对齐）。
_CUR_SEED = 0

#: 本次 `play_lineup` 采到的候选。`work` 每场开始清空。
_REC: list[dict] = []

#: `--set` 的覆盖（`knobs.parse` 的输出），worker 初始化时填。
_OVR: dict | None = None


def _install() -> None:
    """包 `_meld_accept` / `_meld_value` / `should_meld`，把候选的三维和 take 记下来。

    **只包这三处，不改任何判据。** `_meld_value` 的返回值原样透传；补丁只读
    `v.d_speed` / `v.d_points` / `v.d_safety`，连一次浮点运算都不加。
    """
    import mjbot.act as act

    orig_accept = act._meld_accept
    orig_value = act._meld_value
    orig_should = act.should_meld
    #: 一次 `_meld_accept` 的临时槽。`_meld_value` 在它内部被调一次，
    #: `should_meld` 也是——两者把值填进来，accept 收尾时一起写进 `_REC`。
    buf: dict = {}

    def value(t, kind, win_tile, after_counts, discard, after, eff, consumed):
        v, has_yaku, yaku_prog = orig_value(t, kind, win_tile, after_counts,
                                            discard, after, eff, consumed)
        buf["ds"], buf["dp"], buf["sf"] = v.d_speed, v.d_points, v.d_safety
        buf["after"] = after
        return v, has_yaku, yaku_prog

    def should(v, ctx, cfg=None, level=0.0):
        d = orig_should(v, ctx, cfg, level)
        #: 只在 accept 的那次调用里有意义；`_kan_decide` 也调这个函数，
        #: 但那时 `buf` 没被清过，写进去也没人读（accept 收尾时读）。
        buf["score"] = d.score
        #: 判据自己说的「该不该鸣」。被拦候选要区分「本来会鸣」和「本来就不鸣」——
        #: 只看 V 会和番数门槛硬拒混在一起（V 够、但 `han_after < target_han` 也不鸣）。
        buf["take"] = d.take
        return d

    def accept(t, kind, win_tile, after_counts, banned, consumed):
        k = len(t.state.melds[t.me])
        #: **干预**：座位 0 的第二鸣一律拒。只拦 k==1——第一鸣、第三鸣照常，
        #: 这样测的是「第二鸣」这一件事，不是「少鸣几口」的混合效应。
        #:
        #: **拦之前先照常算一遍**：被拦候选的 V 分布是 0b 要看的量。直接
        #: `return False` 就只剩「拦了」这一个事实，看不到「V 说它值多少」。
        if _MODE["intervene"] and t.me == 0 and k == 1:
            buf.clear()
            buf.update(ds=0.0, dp=0.0, sf=0.0, after=None, score=None,
                       take=None)
            orig_accept(t, kind, win_tile, after_counts, banned, consumed)
            _REC.append({
                "seed": _CUR_SEED,
                "key": (t.state.bakaze, int(t.state.kyoku),
                        int(t.state.honba)),
                "me": t.me,
                "kind": kind,
                "k": k,
                "before": t.before,
                "after": buf["after"],
                "take": False,
                "blocked": True,
                "will_take": buf["take"],
                "ds": buf["ds"],
                "dp": buf["dp"],
                "sf": buf["sf"],
                "score": buf["score"],
            })
            return False, None

        buf.clear()
        buf.update(ds=0.0, dp=0.0, sf=0.0, after=None, score=None, take=None)
        ok, discard = orig_accept(t, kind, win_tile, after_counts, banned,
                                  consumed)
        if k <= MAX_K:
            _REC.append({
                "seed": _CUR_SEED,
                "key": (t.state.bakaze, int(t.state.kyoku),
                        int(t.state.honba)),
                "me": t.me,
                "kind": kind,
                "k": k,
                "before": t.before,
                "after": buf["after"],
                "take": bool(ok),
                "blocked": False,
                "will_take": buf["take"],
                "ds": buf["ds"],
                "dp": buf["dp"],
                "sf": buf["sf"],
                "score": buf["score"],
            })
        return ok, discard

    act._meld_accept = accept
    act._meld_value = value
    act.should_meld = should


def _table(events: list[dict]) -> dict:
    """`{局 key: {"endings": {座: 六类}, "delta": [4], "pts": [4]}}`。

    key 用 `(bakaze, kyoku, honba)`——**连庄时 kyoku 会重复**，只拿 kyoku
    会把不同局串在一起。`delta` 是该局该座实际点数变化（流局全 0），
    `pts` 只给和牌者记「纯和牌点」，其余是 0。
    """
    endings = seat_endings(events)
    keys: list[tuple] = []
    honba_of: dict[tuple, int] = {}
    for ev in events:
        if ev.get("type") == "start_kyoku":
            key = (ev.get("bakaze"), int(ev["kyoku"]),
                   int(ev.get("honba", 0)))
            keys.append(key)
            honba_of[key] = int(ev.get("honba", 0))

    delta: dict[tuple, list[int]] = {key: [0, 0, 0, 0] for key in keys}
    pts: dict[tuple, list[int]] = {key: [0, 0, 0, 0] for key in keys}
    cur = None
    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            cur = (ev.get("bakaze"), int(ev["kyoku"]),
                   int(ev.get("honba", 0)))
        elif t == "hora" and cur is not None:
            ds = ev.get("deltas") or [0, 0, 0, 0]
            for s in range(4):
                delta[cur][s] += int(ds[s])
            actor = int(ev["actor"])
            paid = -sum(d for d in ds if d < 0)
            pts[cur][actor] += paid - 300 * honba_of[cur]

    out = {}
    for i, key in enumerate(keys):
        e = endings[i] if i < len(endings) else {s: DRAW for s in range(4)}
        out[key] = {"endings": e, "delta": delta[key], "pts": pts[key]}
    return out


def _run(seed: int, seat_cfgs: dict, intervene: bool) -> dict:
    """跑一场四席自对抗，返回事件与本次采到的候选。"""
    global _CUR_SEED, _REC
    from run_env import play_lineup

    _MODE["intervene"] = intervene
    _CUR_SEED = seed
    _REC = []
    r = play_lineup(seed, seat_cfgs, keep_log=True)
    recs = list(_REC)
    return {
        "events": r["mjai_log"],
        "recs": recs,
        "illegal": r["illegal"],
        "errors": sum(len(v) for v in (r.get("errors") or {}).values()),
    }


def _cfg_base():
    """`duel._cfg("all")`，叠加 `--set`（按座位键归位进配置元组）。

    `duel._cfg` 返回 9 元组，顺序和 `run_env.SEAT_KEYS` 一致；`knobs.slot`
    给下标、`knobs.registry` 给类。`None` 的槽先按默认值补一个再 `replace`。
    """
    from duel import _cfg

    cfg = _cfg("all")
    if not _OVR:
        return cfg
    from dataclasses import replace

    from knobs import registry, slot

    lst = list(cfg)
    for key, kw in _OVR.items():
        i = slot(key)
        cur = lst[i] if lst[i] is not None else registry()[key]()
        lst[i] = replace(cur, **kw)
    return tuple(lst)


def _work_desc(seed: int) -> dict:
    """描述模式：一场的原始候选 + 局表，聚合留给主进程。"""
    cfg = _cfg_base()
    r = _run(seed, {s: cfg for s in range(4)}, False)
    return {
        "recs": r["recs"],
        "table": {k: v for k, v in _table(r["events"]).items()},
        "illegal": r["illegal"],
        "errors": r["errors"],
    }


def _work_pair(seed: int) -> dict:
    """配对模式：同 seed 跑「正常 / 拦第二鸣」两遍，拿 A 批采纳局座的配对差。"""
    cfg = _cfg_base()
    seat_cfgs = {s: cfg for s in range(4)}
    a = _run(seed, seat_cfgs, False)
    b = _run(seed, seat_cfgs, True)
    ta, tb = _table(a["events"]), _table(b["events"])

    #: 被拦候选（`blocked`）与 A 批里真采纳的第二鸣（`adopted`）。只留 slim 字段，
    #: 别把整条 rec 扛过进程。
    def _slim(r: dict) -> dict:
        return {k: r[k] for k in ("kind", "before", "after", "ds", "dp", "sf",
                                  "score", "will_take")}

    adopted = [_slim(r) for r in a["recs"]
               if r["me"] == 0 and r["k"] == 1 and r["take"]]
    blocked = [_slim(r) for r in b["recs"] if r.get("blocked")]

    #: A 批里座位 0 真的采纳过第二鸣的局座——只有这些局有「干预前」。
    hit = {(r["key"]) for r in a["recs"]
           if r["me"] == 0 and r["k"] == 1 and r["take"]}
    pairs = []
    for key in sorted(hit):
        if key in ta and key in tb:
            pairs.append({
                "key": key,
                "a_delta": ta[key]["delta"][0],
                "b_delta": tb[key]["delta"][0],
                "a_end": ta[key]["endings"][0],
                "b_end": tb[key]["endings"][0],
                "a_pts": ta[key]["pts"][0],
                "b_pts": tb[key]["pts"][0],
            })
    return {
        "pairs": pairs,
        "adopted": adopted,
        "blocked": blocked,
        "hit": len(hit),
        "missing": len(hit) - len(pairs),
        "illegal": a["illegal"] + b["illegal"],
        "errors": a["errors"] + b["errors"],
    }


def _init_worker(intervene: bool, parsed: dict | None = None) -> None:
    """worker 出生时装补丁。spawn 出来的进程必须自己装，主进程装了不算。"""
    global _OVR
    _OVR = parsed
    _MODE["intervene"] = intervene
    _install()


def work(seed: int) -> dict:
    return _work_pair(seed) if _MODE["intervene"] else _work_desc(seed)


# ── 汇总 ────────────────────────────────────────────────────────


def _k_label(k: int) -> str:
    return f"{k}" if k < MAX_K else f"{MAX_K}+"


def _pct(a: int, n: int) -> str:
    return f"{a / n * 100:.1f}%" if n else "—"


#: V 的重点带：[0, 3.2]。3.2 = 门槛 2.6 上浮 0.6——「判据看好但没到铁鸣」的那段，
#: 也是用户 2026-12-12 点名要看的构成。
V_ZONE_LO, V_ZONE_HI = 0.0, 3.2
#: 「铁鸣」阈值：V 到这里就当判据已明确看好，不再细看。
IRON_V = 4.0

#: 分带边界。门槛 2.6 单独切一刀，3.2 / 4.0 是「重点带」和「铁鸣」的边界。
_BANDS = (
    (float("-inf"), -3.0, "< −3"),
    (-3.0, -1.0, "−3.0 ~ −1.0"),
    (-1.0, 0.0, "−1.0 ~ +0.0"),
    (0.0, 1.0, "+0.0 ~ +1.0"),
    (1.0, 2.0, "+1.0 ~ +2.0"),
    (2.0, 2.6, "+2.0 ~ +2.6"),
    (2.6, 3.2, "+2.6 ~ +3.2"),
    (3.2, 4.0, "+3.2 ~ +4.0"),
    (4.0, 5.0, "+4.0 ~ +5.0"),
    (5.0, float("inf"), "≥ +5"),
)


def _band(v: float) -> str:
    for lo, hi, lab in _BANDS:
        if lo <= v < hi:
            return lab
    return _BANDS[0][2]


def _is_invalid(r: dict) -> bool:
    """向听倒退、且打点没涨的决策点——用户 2026-12-12 点名的「无效极值」之一。

    `after > before` 在 `_post_meld_choice` 的最优打牌下仍然成立，说明这一鸣
    让手牌退了一步；`dp <= 0` 表示没有宝牌/役种收益来抵。两者同时成立就是
    「纯无效」的候选。
    """
    return (r["after"] is not None and r["after"] > r["before"]
            and r["dp"] <= 0)


def _qstr(xs: list[float], qs=(0.1, 0.25, 0.5, 0.75, 0.9),
          fmt: str = "{:.2f}") -> str:
    """分位数（线性插值）。分布给 5 个点，别用均值把长尾盖掉。"""
    if not xs:
        return "—"
    s = sorted(xs)
    n = len(s)
    out = []
    for q in qs:
        pos = q * (n - 1)
        lo = int(pos)
        hi = min(lo + 1, n - 1)
        f = pos - lo
        out.append(s[lo] * (1 - f) + s[hi] * f)
    return " / ".join(fmt.format(x) for x in out)


def _histo(xs: list[float], edges: list[float]) -> None:
    """V 直方图。`edges` 是左闭右开的边界，最后一段取到 +∞。"""
    n = len(xs)
    print("| V 区间 | 次数 | 占比 | |")
    print("|---|---|---|---|")
    last = len(edges) - 2
    for i in range(len(edges) - 1):
        lo = edges[i]
        if i == last:
            c = sum(1 for x in xs if x >= lo)
            label = f"{lo:+.1f} ~ +∞"
        else:
            hi = edges[i + 1]
            c = sum(1 for x in xs if lo <= x < hi)
            lo_s = "-∞" if lo == float("-inf") else f"{lo:+.1f}"
            label = f"{lo_s} ~ {hi:+.1f}"
        bar = "#" * int(round(c / max(1, n) * 30))
        print(f"| {label} | {c:,} | {_pct(c, n)} | {bar} |")


def _print_v_bands(parts: list[dict]) -> None:
    """V 分带全貌 + 重点带构成 + 两类极值。用户 2026-12-12 要的视角。"""
    recs = [r for p in parts for r in p["recs"] if r["score"] is not None]
    n = len(recs)
    if not n:
        return

    bands: Counter = Counter()
    bt: Counter = Counter()
    binv: Counter = Counter()
    for r in recs:
        lab = _band(r["score"])
        bands[lab] += 1
        if r.get("will_take") is True:
            bt[lab] += 1
        if _is_invalid(r):
            binv[lab] += 1

    print(f"\n## V 分带全貌（{n:,} 个有 V 的候选，四席所有 k）\n")
    print("| V 带 | 次数 | 占比 | will_take | 无收益倒退 |")
    print("|---|---|---|---|---|")
    for _lo, _hi, lab in _BANDS:
        c = bands.get(lab, 0)
        if not c:
            continue
        print(f"| {lab} | {c:,} | {_pct(c, n)} | {bt.get(lab, 0):,} "
              f"| {binv.get(lab, 0):,} |")

    zone = [r for r in recs if V_ZONE_LO <= r["score"] <= V_ZONE_HI]
    zn = len(zone)
    zinv = [r for r in zone if _is_invalid(r)]
    zwt = [r for r in zone if r.get("will_take") is True]
    print(f"\n## V ∈ [0, 3.2] 的构成（{zn:,} 个，占全部 {_pct(zn, n)}）\n")
    print(f"- will_take（判据会鸣）：{len(zwt):,}（{_pct(len(zwt), zn)}）；"
          f"无收益倒退：{len(zinv):,}（{_pct(len(zinv), zn)}）。")
    if zn:
        print(f"- V 三维均值：Δspeed {sum(r['ds'] for r in zone) / zn:.3f} / "
              f"Δpoints {sum(r['dp'] for r in zone) / zn:.1f} 点 / "
              f"Δsafety {sum(r['sf'] for r in zone) / zn:.3f}")
        print(f"- Δpoints > 0 的占比 {_pct(sum(1 for r in zone if r['dp'] > 0), zn)}；"
              f"Δpoints 分位（p10/p50/p90）："
              f"{_qstr([r['dp'] for r in zone], fmt='{:.0f}')}")

    print("\n按鸣前已有组数（k）：\n")
    print("| k | 次数 | 占比 | will_take | 无收益倒退 |")
    print("|---|---|---|---|---|")
    by_k: Counter = Counter()
    by_k_take: Counter = Counter()
    by_k_inv: Counter = Counter()
    for r in zone:
        k = _k_label(r["k"])
        by_k[k] += 1
        if r.get("will_take") is True:
            by_k_take[k] += 1
        if _is_invalid(r):
            by_k_inv[k] += 1
    for k in [str(i) for i in range(MAX_K)] + [f"{MAX_K}+"]:
        c = by_k.get(k, 0)
        if not c:
            continue
        print(f"| {k} | {c:,} | {_pct(c, zn)} | {by_k_take.get(k, 0):,} "
              f"| {by_k_inv.get(k, 0):,} |")

    print("\n按向听（鸣前 → 鸣后）：\n")
    print("| 向听 | 次数 | 占比 | will_take |")
    print("|---|---|---|---|")
    by_pair: Counter = Counter()
    by_pair_take: Counter = Counter()
    for r in zone:
        pa = (r["before"], "—" if r["after"] is None else r["after"])
        by_pair[pa] += 1
        if r.get("will_take") is True:
            by_pair_take[pa] += 1
    for pa in sorted(by_pair, key=lambda x: (x[0], x[1] if isinstance(x[1], int)
                                             else 99)):
        c = by_pair[pa]
        print(f"| {pa[0]} → {pa[1]} | {c:,} | {_pct(c, zn)} "
              f"| {by_pair_take.get(pa, 0):,} |")

    print("\n按鸣牌种类：\n")
    print("| kind | 次数 | 占比 | will_take |")
    print("|---|---|---|---|")
    by_kind: Counter = Counter()
    by_kind_take: Counter = Counter()
    for r in zone:
        by_kind[r["kind"]] += 1
        if r.get("will_take") is True:
            by_kind_take[r["kind"]] += 1
    for kind in ("chi", "pon", "daiminkan"):
        c = by_kind.get(kind, 0)
        if c:
            print(f"| {kind} | {c:,} | {_pct(c, zn)} "
                  f"| {by_kind_take.get(kind, 0):,} |")

    inv = [r for r in recs if _is_invalid(r)]
    iron = [r for r in recs if r["score"] >= IRON_V]
    rev_gain = [r for r in recs
                if r["after"] is not None and r["after"] > r["before"]
                and r["dp"] > 0]
    print("\n## 极值\n")
    print(f"- **无收益倒退**（向听倒退且 Δpoints ≤ 0）：{len(inv):,} 个"
          f"（{_pct(len(inv), n)}）；其中 will_take "
          f"{sum(1 for r in inv if r.get('will_take') is True):,} 个"
          f"（判据真的鸣了，就是无收益倒退的错鸣）。")
    print(f"- **向听倒退但有打点收益**（after > before 且 Δpoints > 0）："
          f"{len(rev_gain):,} 个（{_pct(len(rev_gain), n)}）。")
    print(f"- **铁鸣**（V ≥ {IRON_V}）：{len(iron):,} 个"
          f"（{_pct(len(iron), n)}）；will_take "
          f"{sum(1 for r in iron if r.get('will_take') is True):,} 个。")


def _print_desc(parts: list[dict]) -> None:
    cand: Counter = Counter()
    take: Counter = Counter()
    dp_take = defaultdict(float)
    n_dp_take = Counter()
    dp_rej = defaultdict(float)
    n_dp_rej = Counter()
    ds_take = defaultdict(float)
    sf_take = defaultdict(float)
    #: k=1 的 before→after 分桶
    p2 = Counter()
    p2_take = Counter()
    p2_dp = defaultdict(float)
    p2_score = defaultdict(float)
    #: 局座分组
    g_n = Counter()
    g_end: dict[str, Counter] = defaultdict(Counter)
    g_delta = defaultdict(float)
    g_pts = defaultdict(float)
    g_hora = Counter()

    for part in parts:
        for r in part["recs"]:
            k = r["k"]
            lab = _k_label(k)
            cand[lab] += 1
            if r["take"]:
                take[lab] += 1
                ds_take[lab] += r["ds"]
                dp_take[lab] += r["dp"]
                sf_take[lab] += r["sf"]
                n_dp_take[lab] += 1
            else:
                dp_rej[lab] += r["dp"]
                n_dp_rej[lab] += 1
            if k == 1:
                pa = (r["before"], "—" if r["after"] is None else r["after"])
                p2[pa] += 1
                if r["take"]:
                    p2_take[pa] += 1
                    p2_dp[pa] += r["dp"]
                    if r["score"] is not None:
                        p2_score[pa] += r["score"]

        #: 这一场每座每局：k==1 有没有候选 / 有没有采纳
        per = defaultdict(lambda: {"cand1": False, "take1": False})
        for r in part["recs"]:
            if r["k"] != 1:
                continue
            p = per[(r["key"], r["me"])]
            p["cand1"] = True
            p["take1"] = p["take1"] or r["take"]
        for key, row in part["table"].items():
            for me in range(4):
                p = per.get((key, me))
                g = ("A" if (p and p["take1"])
                     else "B" if (p and p["cand1"]) else "C")
                g_n[g] += 1
                e = row["endings"].get(me)
                g_end[g][e] += 1
                g_delta[g] += row["delta"][me]
                if e in (TSUMO_WIN, RON_WIN):
                    g_hora[g] += 1
                    g_pts[g] += row["pts"][me]

    print(f"\n{len(parts)} 场，四席 `all` 自对抗\n")
    print("## 候选（k = 这一手之前已有几组副露）\n")
    print("| k | 候选 | 采纳 | 采纳率 | 采纳的 V 三维均值 | 拒绝的 Δpoints 均值 |")
    print("|---|---|---|---|---|---|")
    for lab in [str(i) for i in range(MAX_K)] + [f"{MAX_K}+"]:
        c = cand.get(lab, 0)
        if not c:
            continue
        t = take.get(lab, 0)
        if t:
            v3 = (f"{ds_take[lab] / t:.3f} / {dp_take[lab] / t:.1f} / "
                  f"{sf_take[lab] / t:.3f}")
        else:
            v3 = "—"
        rej = (f"{dp_rej[lab] / n_dp_rej[lab]:.1f}"
               if n_dp_rej.get(lab) else "—")
        print(f"| {lab} | {c:,} | {t:,} | {_pct(t, c)} | {v3} | {rej} |")

    print("\n## k=1（第二鸣）按鸣前 → 鸣后向听\n")
    print("| 鸣前 → 鸣后 | 候选 | 采纳 | 采纳率 | 采纳 Δpoints 均值 |")
    print("|---|---|---|---|---|")
    for pa in sorted(p2, key=lambda x: (x[0], x[1] if isinstance(x[1], int)
                                        else 99)):
        c = p2[pa]
        t = p2_take.get(pa, 0)
        d = f"{p2_dp[pa] / t:.0f}" if t else "—"
        print(f"| {pa[0]} → {pa[1]} | {c:,} | {t:,} | {_pct(t, c)} | {d} |")

    print("\n## 局 × 座 结局对照（三组）\n")
    print("| 组 | 局座 | 自摸 | 荣和 | 放铳 | 被自摸 | 横移动 | 流局 | 和了率 | 平均局收支 | 平均和牌点 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    names = {"A": "A 采纳过第二鸣", "B": "B 有候选没采纳", "C": "C 无第二鸣候选"}
    for g in ("A", "B", "C"):
        n = g_n.get(g, 0)
        if not n:
            continue
        cols = " | ".join(_pct(g_end[g].get(k, 0), n) for k in KINDS)
        hp = (f"{g_pts[g] / g_hora[g]:,.0f}" if g_hora.get(g) else "—")
        print(f"| {names[g]} | {n:,} | {cols} | {_pct(g_hora.get(g, 0), n)} "
              f"| {g_delta[g] / n:+.0f} | {hp} |")

    print("\n**读法**：A 与 B 都是「有第一副露、且 k=1 有候选」的局座，差别只在"
          "「采没采纳」。但采纳/拒绝不是随机分的——牌好的局本来就更容易过线，"
          "所以 A 组和了率高不等于第二鸣好。**这表只作诊断**；能回答「值不值」"
          "的是 `--intervene` 的配对差。")

    _print_v_bands(parts)
    il = sum(p.get("illegal", 0) for p in parts)
    er = sum(p.get("errors", 0) for p in parts)
    print(f"\n自检：引擎判非法 {il} 次，决策层异常 {er} 次")


def _print_pair(parts: list[dict]) -> None:
    pairs = [p for part in parts for p in part["pairs"]]
    n = len(pairs)
    hit = sum(p["hit"] for p in parts)
    miss = sum(p["missing"] for p in parts)
    illegal = sum(p["illegal"] for p in parts)
    errors = sum(p["errors"] for p in parts)
    print(f"\n配对局座 {n:,}（A 批座位 0 采纳过第二鸣；两批同 key 都在）")
    print(f"A 批命中 {hit:,} 局座，B 批缺同 key {miss:,} 局\n")

    if not n:
        print("没有可配对的局——先确认补丁装上了（`--intervene` 是否生效）。")
        print(f"\n自检：引擎判非法 {illegal} 次，决策层异常 {errors} 次")
        return

    a_d = [p["a_delta"] for p in pairs]
    b_d = [p["b_delta"] for p in pairs]
    ma = sum(a_d) / n
    mb = sum(b_d) / n
    try:
        from stats import t_pair
        t = t_pair(a_d, b_d)
    except Exception:                                     # noqa: BLE001
        t = 0.0

    def rate(which: str, kind: str) -> str:
        return _pct(sum(1 for p in pairs if p[which] == kind), n)

    print("| 指标 | A 正常 | B 拦第二鸣 | 差（B−A） | t |")
    print("|---|---|---|---|---|")
    print(f"| 平均局收支 | {ma:+.0f} | {mb:+.0f} | {mb - ma:+.0f} | {t:+.2f} |")
    print(f"| 和了率 | {_pct(sum(1 for p in pairs if p['a_end'] in (TSUMO_WIN, RON_WIN)), n)} "
          f"| {_pct(sum(1 for p in pairs if p['b_end'] in (TSUMO_WIN, RON_WIN)), n)} | — | — |")
    print(f"| 放铳率 | {rate('a_end', DEAL_IN)} | {rate('b_end', DEAL_IN)} | — | — |")
    print(f"| 流局率 | {rate('a_end', DRAW)} | {rate('b_end', DRAW)} | — | — |")
    print(f"| 自摸率 | {rate('a_end', TSUMO_WIN)} | {rate('b_end', TSUMO_WIN)} | — | — |")
    print(f"| 荣和率 | {rate('a_end', RON_WIN)} | {rate('b_end', RON_WIN)} | — | — |")
    print(f"| 被自摸率 | {rate('a_end', TSUMO_LOSS)} | {rate('b_end', TSUMO_LOSS)} | — | — |")
    print(f"| 横移动率 | {rate('a_end', PASS)} | {rate('b_end', PASS)} | — | — |")

    #: ── 被拦第二鸣的 V 分布 ──
    adopted = [r for part in parts for r in part.get("adopted", [])]
    blocked = [r for part in parts for r in part.get("blocked", [])]
    a_v = [r["score"] for r in adopted if r["score"] is not None]
    b_v = [r["score"] for r in blocked if r["score"] is not None]
    b_wt = [r for r in blocked if r.get("will_take") is True]
    b_nt = [r for r in blocked if r.get("will_take") is None]
    b_no_v = sum(1 for r in blocked if r["score"] is None)
    wt_v = [r["score"] for r in b_wt if r["score"] is not None]

    print("\n## 被拦掉的第二鸣：V 分布（门槛 2.6，`points_weight = 2.4`）\n")
    print(f"- **B 批实际拦掉的 k==1 候选**：{len(blocked):,} 个；有 V 的 "
          f"{len(b_v):,} 个，没算出 V 的 {b_no_v:,} 个"
          f"（形态筛 / 没走到打牌选择）。")
    print(f"- 其中**判据本来会鸣**（`will_take=True`）：{len(b_wt):,} 个"
          f"（{_pct(len(b_wt), len(blocked))}）——这些是干预真正改变决策的；"
          f"本来就不鸣：{len(blocked) - len(b_wt) - len(b_nt):,} 个。")
    if b_v:
        print(f"\nB 批被拦候选的 V 分位（p10/p25/p50/p75/p90）：{_qstr(b_v)}")
    if wt_v:
        print(f"「本来会鸣」子集的 V 分位：{_qstr(wt_v)}")
    if a_v:
        print(f"\nA 批（正常局）k=1 真采纳：{len(adopted):,} 个，"
              f"V 分位：{_qstr(a_v)}；Δpoints 分位（点）："
              f"{_qstr([r['dp'] for r in adopted], fmt='{:.0f}')}")
    if b_v:
        print("\nB 批被拦候选 V 直方图（含本来不会鸣的）：")
        _histo(b_v, [float("-inf"), -1.0, 0.0, 1.0, 2.0, 2.6, 3.0, 4.0,
                     6.0, 10.0])

    print("\n**读法**：差为负（B 更差）= 这些局里第二鸣**实际是赚的**，"
          "拦掉更差；差为正 = 第二鸣实际亏、`d_points` 过估方向对。"
          "局收支是「这一局这座拿了多少分」，含放铳和被自摸——比和牌点更完整。"
          "**这是单批配对估计，不是扫参结论**；要判「改 d_points 值不值」"
          "还得等 0d 解耦后走 `quad --group 4`。")
    print(f"\n自检：引擎判非法 {illegal} 次，决策层异常 {errors} 次")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    args = sys.argv[1:]
    intervene = "--intervene" in args
    if intervene:
        args.remove("--intervene")
    fixed = "--fixed" in args
    if fixed:
        args.remove("--fixed")
    spec = None
    if "--set" in args:
        i = args.index("--set")
        if i + 1 >= len(args):
            raise SystemExit("--set 后面要跟 k=v（多项用逗号连）")
        spec = args[i + 1]
        del args[i:i + 2]
    n = int(args[0]) if args else 100

    parsed = None
    if spec:
        from knobs import parse as _knobs_parse
        parsed = _knobs_parse(spec)[0]
        print(f"覆盖：{spec}")

    if fixed:
        seeds_ = list(_fixed_seeds(n))
        pool = "固定池 9700+37k"
    else:
        #: 测试日志「常用测试方法」：实验默认每次随机抽一批，记 `base+step`。
        seeds_, base, step = random_seeds(n)
        pool = f"随机池 base={base} step={step}（记下这两个数才能复现）"
    workers = min(12, n, os.cpu_count() or 1)
    print(f"{n} 场，{pool}，{workers} 进程，"
          f"模式：{'配对干预' if intervene else '描述'}")
    with cf.ProcessPoolExecutor(max_workers=workers,
                                initializer=_init_worker,
                                initargs=(intervene, parsed)) as ex:
        parts = list(ex.map(work, seeds_))

    if intervene:
        _print_pair(parts)
    else:
        _print_desc(parts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
