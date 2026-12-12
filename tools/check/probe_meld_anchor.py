# -*- coding: utf-8 -*-
"""`route_cost` 按「局收支」标定要用的两个锚。

    python tools/check/probe_meld_anchor.py 200

## 要标什么

用户 2026-12-10 定：**路线 A，以局收支锚定**。也就是让 V 的 1 个单位 = 1,000
点局收支（`POINTS_PER_UNIT`）。那么 `route_cost[0]` 的语义就该是

    「放弃门清这份期权，值多少千点局收支」

这份期权的价格 = **立直的期望增益**（1 番 + 里宝 + 一发，扣掉立直棒的机会成本）。
它由 `riichi._worth_detail` 的 `gain` / `p` 直接给出，不用另建模型。

## 采三样

1. **和了的局收支**：`_seat_stats` 的 `win_pts / wins`——`win_pts` 是
   `deltas[seat]`，自摸是三家的总和、荣和是放铳那家付的，**这就是局收支口径**。
   它给 `d_speed` → 局收支的换算系数：`ΔP × E[和了收支]`。

2. **立直的 `gain` / `p`**：patch `riichi._worth_detail`。`gain` 是「立直比不立直
   多拿多少点」，`p × gain` 是这份期权的毛价，`p×gain − (1−p)×1000` 是净价。

3. **`route_cost` 的输入因子**：patch `meld.route_cost`，记 `(n_melds, shanten,
   lost_han, open_han, dora, cost)`。要看清现在**实际落表的是哪几格**——五格表如果
   九成调用都落在 `n_melds=0`，那后面几个格子的标定连样本都没有。

## 口径

只 patch 两个纯函数，不改一行行为。跑的是同一个配置（不是四档），因为锚跟
配置无关，只是它自然发生的分布。
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

from mjbot import meld, riichi                      # noqa: E402

#: `_worth_detail` 的原始引用
_orig_detail = riichi._worth_detail
#: `route_cost` 的原始引用
_orig_route = meld.route_cost

detail_rows: list[tuple[int, int, float, float, bool]] = []
route_rows: list[tuple[int, int, float, float, int, float]] = []


def patched_detail(state, han, fu, weighted, cfg, bias=1.0, dora=0):
    ok, p, gain = _orig_detail(state, han, fu, weighted, cfg, bias, dora)
    detail_rows.append((int(han), int(fu), float(p), float(gain), bool(ok)))
    return ok, p, gain


def patched_route(n_melds, turn, cfg, *, dora=0, lost_han=0.0, open_han=0.0,
                  shanten=None, has_yaku=True):
    cost = _orig_route(n_melds, turn, cfg, dora=dora, lost_han=lost_han,
                       open_han=open_han, shanten=shanten, has_yaku=has_yaku)
    route_rows.append((int(n_melds), -1 if shanten is None else int(shanten),
                       float(lost_han), float(open_han), int(dora), float(cost)))
    return cost


riichi._worth_detail = patched_detail
meld.route_cost = patched_route

from run_env import play_lineup                        # noqa: E402
from tools.tune import quad                            # noqa: E402

n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
seed0 = int(sys.argv[2]) if len(sys.argv) > 2 else 61502013
step = int(sys.argv[3]) if len(sys.argv) > 3 else 6317

cfg, _kw = quad._build("gain_kan=3.2,gain_dahai=1.4,gain_meld=0.18,"
                       "gain_riichi=1.8")

win_pts = 0
wins = 0
riichis = 0
deals_pts = 0
deals = 0
for i in range(n):
    r = play_lineup(seed0 + step * i, {s: cfg for s in range(4)})
    for s in range(4):
        st = r["seats"][s]
        win_pts += st["win_pts"]
        wins += st["wins"]
        riichis += st["riichis"]
        deals += st["deals"]

riichi._worth_detail = _orig_detail
meld.route_cost = _orig_route


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


print("\n## 一、和了的局收支（`d_speed` 的换算锚）\n")
print("| 量 | 值 |")
print("|---|---|")
print(f"| 半庄数 | {n} |")
print(f"| 和了次数 | {wins} |")
print(f"| 和了净收合计 | {win_pts:,} |")
if wins:
    print(f"| **E[和了局收支]** | **{win_pts / wins:,.0f} 点** |")
    print(f"| 每半庄和了局收支 | {win_pts / n:,.0f} 点 |")
print(f"| 立直次数 | {riichis} |")
print(f"| 放铳次数 | {deals} |")

print("\n## 二、立直的 gain / p（`route_cost[0]` 的价格锚）\n")
if detail_rows:
    gs = [r[3] for r in detail_rows if r[3] > 0]
    ps = [r[2] for r in detail_rows]
    oks = sum(1 for r in detail_rows if r[4])
    gross = [r[2] * r[3] for r in detail_rows if r[3] > 0]
    net = [r[2] * r[3] - (1.0 - r[2]) * 1000.0 for r in detail_rows if r[3] > 0]
    net_ok = [r[2] * r[3] - (1.0 - r[2]) * 1000.0
              for r in detail_rows if r[3] > 0 and r[4]]
    print("| 量 | P10 | P25 | P50 | P75 | P90 | 均值 |")
    print("|---|---|---|---|---|---|---|")
    for name, xs, fmt in (
            ("`gain`（点）", gs, "{:.0f}"),
            ("`p`（和率）", ps, "{:.3f}"),
            ("毛价 `p·gain`（点）", gross, "{:.0f}"),
            ("净价值 `p·gain−(1−p)·1000`（点）", net, "{:.0f}"),
            ("　同上·**只算通过的点**", net_ok, "{:.0f}")):
        if xs:
            print(f"| {name} | " + " | ".join(
                fmt.format(pct(xs, q)) for q in (0.1, 0.25, 0.5, 0.75, 0.9))
                + f" | {fmt.format(sum(xs)/len(xs))} |")
    print(f"\n判据调用 {len(detail_rows)} 次，通过 {oks} 次"
          f"（{100.0*oks/max(1,len(detail_rows)):.1f}%），`gain<=0` "
          f"{sum(1 for r in detail_rows if r[3] <= 0)} 次")
    by_han = defaultdict(list)
    for r in detail_rows:
        by_han[min(r[0], 6)].append(r[3])
    print("\n| `han` | 次数 | `gain` 中位 |")
    print("|---|---|---|")
    for k in sorted(by_han):
        print(f"| {k}{'+' if k == 6 else ''} | {len(by_han[k])} | "
              f"{pct(by_han[k],0.5):.0f} |")
else:
    print("（没有采集到）")

print("\n## 三、`route_cost` 实际落在哪几格\n")
if route_rows:
    by_n = Counter(r[0] for r in route_rows)
    print("| `n_melds` | 调用次数 | 占比 | 该格 `cost` 中位 |")
    print("|---|---|---|---|")
    for k in sorted(by_n):
        sub = [r[5] for r in route_rows if r[0] == k]
        print(f"| {k} | {by_n[k]} | {100.0*by_n[k]/len(route_rows):.1f}% | "
              f"{pct(sub,0.5):.2f} |")
    by_sh = Counter(r[1] for r in route_rows)
    print("\n| `shanten_before` | 调用次数 | 占比 | 该格 `cost` 中位 |")
    print("|---|---|---|---|")
    for k in sorted(by_sh):
        sub = [r[5] for r in route_rows if r[1] == k]
        print(f"| {('-1 未知' if k < 0 else k)} | {by_sh[k]} | "
              f"{100.0*by_sh[k]/len(route_rows):.1f}% | {pct(sub,0.5):.2f} |")
    lh = Counter(round(r[2], 2) for r in route_rows)
    print("\n`lost_han` 分布：" +
          ", ".join(f"{k}×{v}" for k, v in sorted(lh.items())))
    oh = [r[3] for r in route_rows if r[3] > 0]
    if oh:
        print(f"`open_han > 0` 的调用 {len(oh)} 次，中位 {pct(oh,0.5):.2f}")
    dr = [r[4] for r in route_rows]
    print(f"`dora` 分布：中位 {pct(dr,0.5):.0f}，均值 {sum(dr)/len(dr):.2f}")

    #: **实际进 V 的乘子**：`by_count × progress` 还要乘这一串才是成本。
    #: 门清（`lost_han=1`）时它是 `1.35 ÷ (1+open_han×0.23) ÷ (1+dora×0.17)`。
    print("\n### 乘在 `by_count × progress` 上的净因子\n")
    print("| 情形 | 净因子 | 来源 |")
    print("|---|---|---|")
    for name, lh, ohv, dv in (("门清·中位 `open_han`/`dora`", 1.0,
                               pct(oh, 0.5) if oh else 0.0, pct(dr, 0.5)),
                              ("已副露（`lost_han=0`，`open_han=0`）", 0.0,
                               0.0, pct(dr, 0.5))):
        f = 1.0 + lh * 0.35
        f /= 1.0 + ohv * 0.23
        f /= 1.0 + dv * 0.17
        print(f"| {name} | **{f:.3f}** | ×{1+lh*0.35:.2f} "
              f"÷{1+ohv*0.23:.2f} ÷{1+dv*0.17:.2f} |")
else:
    print("（没有采集到）")
