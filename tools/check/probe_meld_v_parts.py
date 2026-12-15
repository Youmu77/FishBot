#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第 k 次副露时，V 的六个分项各是多少。

## 要回答的问题

`speed_weight` 上调之后，「满1」（这一局至少鸣过一次的局座占比）能压到
38~40%，人类是 36.1%；但「满2」只有 12~13%，人类 15.0%。把
`route_cost_by_count` 第 2、3 格往下调几乎推不动——每降 0.1 只换来 +0.3 个点。

于是有两种可能，处置完全不同：

- **收益端**：`Δspeed` 在已有副露时本来就小（向听已经低了，再推进的边际
  和率改善有限），那不是成本表能修的；
- **成本端**：`route_cost` / `defend_penalty×档位` 在第二次鸣时反而更重。

`should_meld` 里只有 `V` 一个数，看不出是哪一边。这个探针把 V 拆开：

    V = sw·Δspeed + pw·Δpoints/1000 + fw·Δsafety
        − route_cost − defend_penalty×档位 + tenkei
        − chi_penalty（吃才有）
        + 例外加分（消一发 / 抢海底 / 形听，很少触发）

## 怎么做的

包一层 `act.should_meld`——吃碰杠的每个候选都从这里过，进去之前 V 已经造好。
记下 `v` / `ctx` / `cfg` / `level`，再用**同一份 cfg** 重算 `route_cost` /
`defend_penalty` / `tenkei`，就能和 `should_meld` 里那个 `raw` 逐项对上。

不传 `cfg` 时用 `meld.current()`——`_meld_accept` 一定会传 `t.cfg`
（已经被场况三维倍数乘过），所以这个兜底只在手工调用时走。

## 用法

    python tools/check/probe_meld_v_parts.py                # 200 场，sw=1.2
    python tools/check/probe_meld_v_parts.py 400 "speed_weight=1.0"
    python tools/check/probe_meld_v_parts.py 200 "speed_weight=1.2,route_cost_by_count=2.2:0.95:0.75:0.59:0.59"

种子取 `artifacts/seeds_speed200.txt`（`speed_weight` 那两轮扫参用的同一批），
结果同时写 `artifacts/meld_v_parts.md`。
"""
from __future__ import annotations

import concurrent.futures as cf
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "tune"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

SEED_FILE = ROOT / "artifacts" / "seeds_speed200.txt"
OUT_FILE = ROOT / "artifacts" / "meld_v_parts.md"

#: 每个 worker 进程各一份，`_install` 之后由 `work` 装满。
REC: list[dict] = []
_SEAT_CFG = None


def _install(spec: str):
    """包一层 `act.should_meld`，返回这一轮的座位配置元组。"""
    import mjbot.act as act
    from mjbot import meld
    from quad import _build

    cfg, _kw = _build(spec)
    orig = act.should_meld

    def patched(v, ctx, cfg_=None, level=0.0):
        d = orig(v, ctx, cfg_, level)
        c = cfg_ if cfg_ is not None else meld.current()
        cost = 0.0 if ctx.route_free else meld.route_cost(
            ctx.n_melds, ctx.turn, c,
            dora=ctx.dora, lost_han=ctx.lost_han, open_han=ctx.open_han,
            shanten=ctx.shanten_before, has_yaku=ctx.has_yaku_after,
            stress=ctx.stress)
        REC.append({
            "n": ctx.n_melds,
            "kind": ctx.meld_kind,
            "turn": ctx.turn,
            "sh": ctx.shanten_before,
            "sha": ctx.shanten_after,
            "lv": level,
            "ds": v.d_speed,
            "dp": v.d_points,
            "sf": v.d_safety,
            "sw": c.speed_weight,
            "pw": c.points_weight,
            "fw": c.safety_weight,
            "cost": cost,
            "pen": c.defend_penalty * max(0.0, min(1.0, level)),
            "ten": (meld.tenkei_gain(
                        ctx.shanten_before, ctx.turn, c,
                        stress=ctx.stress,
                        advanced=(ctx.shanten_after is None
                                  or ctx.shanten_before is None
                                  or ctx.shanten_after < ctx.shanten_before),
                        before_tenpai=(ctx.shanten_before is None
                                       or ctx.shanten_before > 0))
                    * c.speed_weight
                    if ctx.meld_kind in ("pon", "chi") else 0.0),
            "chi": c.chi_penalty if ctx.meld_kind == "chi" else 0.0,
            "bar": c.meld_threshold_by_count[min(max(0, ctx.n_melds), len(c.meld_threshold_by_count) - 1)],
            "total": d.score,
            "take": bool(d.take),
        })
        return d

    act.should_meld = patched
    return cfg


def _init(spec: str) -> None:
    global _SEAT_CFG
    _SEAT_CFG = _install(spec)


def work(seed: int) -> list[dict]:
    from run_env import play_lineup

    REC.clear()
    play_lineup(seed, {s: _SEAT_CFG for s in range(4)})
    return list(REC)


def pct(xs, q: float) -> float:
    xs = sorted(xs)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def _terms(r: dict) -> tuple[float, float, float, float, float, float, float]:
    """`(sw·Δspeed, pw·Δpoints, fw·Δsafety, −cost, −penalty, +tenkei, −chi)`。"""
    return (r["sw"] * r["ds"],
            r["pw"] * r["dp"] / 1000.0,
            r["fw"] * r["sf"],
            -r["cost"],
            -r["pen"],
            r["ten"],
            -r["chi"])


_NAMES = ("sw·Δspeed", "pw·Δpts", "fw·Δsaf", "−cost", "−penalty", "+tenkei", "−chi")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    spec = sys.argv[2] if len(sys.argv) > 2 else "speed_weight=1.2"
    seeds = [int(x) for x in SEED_FILE.read_text().split()][:n]
    if len(seeds) < n:
        n = len(seeds)

    workers = min(16, os.cpu_count() or 1)
    out: list[str] = []

    def say(s: str = "") -> None:
        print(s, file=sys.stderr)
        out.append(s)

    say(f"### 探针：副露 V 分项（{n} 场，四席同配置）")
    say()
    say(f"配置：`{spec}`；种子：`artifacts/seeds_speed200.txt` 前 {n} 个")
    say()

    recs: list[dict] = []
    with cf.ProcessPoolExecutor(max_workers=workers, initializer=_init,
                                initargs=(spec,)) as ex:
        for got in ex.map(work, seeds):
            recs.extend(got)

    if not recs:
        say("没有采到候选")
        return 1

    #: 标签必须是字符串——下面 `rs = [r for r in recs if r["nb"] == lab]`
    #: 里 `lab` 是 `"0"`/`"1"`/`"2"`/`"3+"`。
    for r in recs:
        r["nb"] = str(r["n"]) if r["n"] <= 2 else "3+"

    say(f"候选合计 **{len(recs):,}** 个（吃碰杠全含，四家都算）")
    say()

    # ---- 表 1：按已有副露组数分层 ----
    say("## 表 1　按「手里已有几组副露」分层")
    say()
    say("| 已有组数 | 候选 | 过线率 | V 均值 | V P10 | V P50 | V P90 | V−bar P50 |")
    say("|---|---|---|---|---|---|---|---|")
    for lab in ("0", "1", "2", "3+"):
        rs = [r for r in recs if r["nb"] == lab]
        if not rs:
            say(f"| {lab} | 0 | — | — | — | — | — | — |")
            continue
        vs = [r["total"] for r in rs]
        gaps = [r["total"] - r["bar"] for r in rs]
        hit = sum(r["take"] for r in rs)
        say(f"| {lab} | {len(rs):,} | {hit / len(rs):.1%} | "
            f"{sum(vs) / len(vs):+.2f} | {pct(vs, 0.1):+.2f} | "
            f"{pct(vs, 0.5):+.2f} | {pct(vs, 0.9):+.2f} | "
            f"{pct(gaps, 0.5):+.2f} |")
    say()

    # ---- 表 2：分项均值 ----
    say("## 表 2　V 的六项分解（各行是该层所有候选的均值）")
    say()
    say("| 已有组数 | " + " | ".join(_NAMES) + " | 合计 | 例外加分 | 实际 V |")
    say("|---" * (len(_NAMES) + 4) + "|")
    for lab in ("0", "1", "2", "3+"):
        rs = [r for r in recs if r["nb"] == lab]
        if not rs:
            continue
        ts = [_terms(r) for r in rs]
        means = [sum(t[i] for t in ts) / len(ts) for i in range(len(_NAMES))]
        s = sum(means)
        v = sum(r["total"] for r in rs) / len(rs)
        say(f"| {lab} | " + " | ".join(f"{m:+.2f}" for m in means)
            + f" | {s:+.2f} | {v - s:+.2f} | {v:+.2f} |")
    say()
    say("「合计」是六项之和，「例外加分」= 实际 V − 合计（`_triggers` 那三条，"
        "消一发 / 抢海底 / 形听）。")
    say()

    # ---- 表 3：按 |分项| 的贡献占比，只比较 n=0 和 n=1 ----
    say("## 表 3　各分项对 |分项| 的贡献占比（0 组 vs 1 组）")
    say()
    say("| 已有组数 | " + " | ".join(_NAMES) + " |")
    say("|---" * (len(_NAMES) + 1) + "|")
    for lab in ("0", "1"):
        rs = [r for r in recs if r["nb"] == lab]
        if not rs:
            continue
        absd = [sum(abs(t[i]) for t in (_terms(r) for r in rs))
                for i in range(len(_NAMES))]
        tot = sum(absd) or 1.0
        say(f"| {lab} | " + " | ".join(f"{100.0 * a / tot:.1f}%"
                                       for a in absd) + " |")
    say()

    # ---- 表 4：按 (已有组数, 鸣之前向听) 交叉 ----
    say("## 表 4　过线率 × 鸣之前向听（括号里是候选数）")
    say()
    shs = sorted({r["sh"] for r in recs if r["sh"] is not None})
    say("| 已有组数 | " + " | ".join(f"{s} 向听" for s in shs) + " |")
    say("|---" * (len(shs) + 1) + "|")
    for lab in ("0", "1", "2", "3+"):
        cells = []
        for s in shs:
            rs = [r for r in recs if r["nb"] == lab and r["sh"] == s]
            cells.append("—" if not rs
                         else f"{sum(r['take'] for r in rs) / len(rs):.0%}"
                              f"（{len(rs):,}）")
        say(f"| {lab} | " + " | ".join(cells) + " |")
    say()

    # ---- 表 5：只看吃碰，且只看「差一点」的候选 ----
    say("## 表 5　吃碰候选里「差一点过线」的那些（V 在 bar−1 ~ bar）")
    say()
    say("这批人是**最该被成本表放行**的：只要第 2 格降一点就该轮到它们过线。")
    say("如果 1 组这一层的这批人比 0 组少，说明瓶颈不在成本表。")
    say()
    say("| 已有组数 | 差一点的人数 | 占该层 | 该层总过线 |")
    say("|---|---|---|---|")
    for lab in ("0", "1", "2", "3+"):
        rs = [r for r in recs if r["nb"] == lab and r["kind"] in ("pon", "chi")]
        if not rs:
            continue
        near = [r for r in rs if -1.0 <= r["total"] - r["bar"] < 0.0]
        say(f"| {lab} | {len(near):,} | {len(near) / len(rs):.1%} | "
            f"{sum(r['take'] for r in rs) / len(rs):.1%} |")
    say()

    # ---- 表 6：把门槛当横轴，看过线率 ----
    say("## 表 6　门槛当横轴：各层「V ≥ 门槛」的候选占比")
    say()
    say("这是**候选**口径，不是局座口径——一个局座可能有好几个候选，所以不能直接"
        "读成满1/满2。要满1/满2 得真跑对局（`quad.py --group 4`）。")
    say()
    grid = [4.09, 3.5, 3.0, 2.5, 2.0, 1.5, 1.0, 0.5, 0.0]
    say("| 门槛 | 0 组 | 1 组 | 2 组 | 3+ 组 | 1 组 / 0 组 |")
    say("|---|---|---|---|---|---|")
    for x in grid:
        cells = []
        rates = {}
        for lab in ("0", "1", "2", "3+"):
            rs = [r for r in recs if r["nb"] == lab]
            if not rs:
                cells.append("—")
                continue
            p = sum(r["total"] >= x for r in rs) / len(rs)
            rates[lab] = p
            cells.append(f"{p:.1%}")
        ratio = ("—" if not rates.get("0") else
                 f"{rates.get('1', 0.0) / rates['0']:.2f}")
        mark = " ←当前" if abs(x - recs[0]["bar"]) < 1e-9 else ""
        say(f"| {x:.2f}{mark} | " + " | ".join(cells) + f" | {ratio} |")
    say()
    say("最后一列是「1 组过线率 ÷ 0 组过线率」。**这个比值随门槛下降怎么走，"
        "决定了降门槛能不能专门补满2**：比值 < 1 说明降门槛只帮到第一次鸣。")
    say()

    # ---- 表 7：按向听跃迁分组（`d_speed` 的真实刻度）----
    say("## 表 7　按「几向听 → 几向听」分组")
    say()
    say("`SPEED_SCALE = 3.6` 的锚点是「1 向听 → 听牌 = **4.0**」（旧 4 档表的加权"
        "平均）。门槛 `meld_threshold` 该和这张表里的数比——它其实是「降几档向听"
        "才够本」的另一种说法。")
    say()
    say("| 跃迁 | 候选 | `Δspeed` 均值 | 乘 sw 后 | V 均值 | 过线率 |")
    say("|---|---|---|---|---|---|")
    from collections import Counter

    pairs: Counter = Counter()
    for r in recs:
        if r["sh"] is not None and r["sha"] is not None:
            pairs[(r["sh"], r["sha"])] += 1
    for (b, a), _cnt in sorted(pairs.items(), key=lambda kv: (-kv[1], kv[0]))[:14]:
        rs = [r for r in recs if r["sh"] == b and r["sha"] == a]
        ds = [r["ds"] for r in rs]
        swds = [r["sw"] * r["ds"] for r in rs]
        vs = [r["total"] for r in rs]
        say(f"| {b} → {a} | {len(rs):,} | {sum(ds) / len(ds):+.2f} | "
            f"{sum(swds) / len(swds):+.2f} | {sum(vs) / len(vs):+.2f} | "
            f"{sum(r['take'] for r in rs) / len(rs):.1%} |")
    say()
    say("降档（`a < b`）是速度收益的大头；**`a == b` 那些行**才是「一向听变"
        "一向听」这类牌能拿到的全部速度分。")
    say()

    # ---- 表 8：每个向听里「改良型」占多少 ----
    #: 人类侧实测（`probe_meld_improve.py`，307,070 次实际副露）：1/2/3/4/5 向听的
    #: 改良占比是 18.2% / 20.9% / 18.4% / 18.4% / 10.0%——**几乎平坦**。
    #: 所以这一列的对照不是「远向听该低」，而是「哪一格明显偏离平坦」。
    say("## 表 8　每个向听的「改良型」占多少（对照人类 18~21%）")
    say()
    say("分母 = 该档「推进 + 改良」的**过线候选数**（候选数 × 过线率）。")
    say("**人类在 1~4 向听都是 18~21%，很平**（`probe_meld_improve.py`，307,070 次）。")
    say("bot 哪一档明显偏离，就是 `tenkei_hold_bonus` 那一格该动的方向——"
        "占比高于人类 → 那一格降，低于 → 升。")
    say()
    say("| 鸣前向听 | 人类 | 推进候选 | 推进过线 | 改良候选 | 改良过线 "
        "| **bot 改良占比** | 差 |")
    say("|---|---|---|---|---|---|---|---|")
    _human_share = {1: 0.182, 2: 0.209, 3: 0.184, 4: 0.184, 5: 0.100}
    for sh in range(1, 6):
        adv = [r for r in recs
               if r["sh"] == sh and r["sha"] is not None and r["sha"] < sh
               and r["kind"] in ("pon", "chi")]
        imp = [r for r in recs
               if r["sh"] == sh and r["sha"] == sh and sh > 0
               and r["kind"] in ("pon", "chi")]
        if not adv and not imp:
            continue
        a_hit = sum(r["take"] for r in adv)
        i_hit = sum(r["take"] for r in imp)
        tot_hit = a_hit + i_hit
        if not tot_hit:
            say(f"| {sh} | {_human_share[sh]:.1%} | {len(adv):,} | 0 | "
                f"{len(imp):,} | 0 | — | — |")
            continue
        share = i_hit / tot_hit
        diff = (share - _human_share[sh]) * 100
        say(f"| {sh} | {_human_share[sh]:.1%} | {len(adv):,} | {a_hit:,} | "
            f"{len(imp):,} | {i_hit:,} | **{share:.1%}** | {diff:+.1f}pt |")
    say()
    say("（人类 0 向听只有 2 次样本，不列。这里的「过线候选数」会**高估**实际"
        "鸣牌数——同一决策点可能多个候选同时过线——但分子分母同向，比例近似可用。）")
    say()

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"\n写出 {OUT_FILE}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
