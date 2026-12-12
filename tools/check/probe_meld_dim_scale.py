# -*- coding: utf-8 -*-
"""V 的三维到底各有多大——量纲诊断。

    python tools/check/probe_meld_dim_scale.py 100

## 为什么要这个

    V(鸣) = Δspeed×w_speed + Δpoints/1000×w_points + Δsafety×w_safety
            − route_cost − defend_penalty×档位

三维都是 `weight=1.0`（`MeldConfig` 默认），但**各自的自然量级差很远**。
如果 `Δspeed` 典型是 3.5 而 `Δpoints/1000` 典型是 0.11，那 `meld_threshold = 3.6`
实际上是在卡 `Δspeed`——打点和安全两维连零头都算不上，权重形同虚设。

这个探针把三维的分位数量出来，算出各维对 `|V|` 的绝对贡献占比。占比严重失衡
就说明「门槛不是权重」不是写法问题，是**量纲没归一**。

## 记什么

每个候选记 `(d_speed, d_points, d_safety, route_cost, penalty, V)`，输出
P10 / P50 / P90 和「|分项| 之和占比」。候选包含所有经过 `should_meld` 的吃碰杠。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

import mjbot.act as act                                # noqa: E402
from mjbot.meld import MeldConfig, configure, route_cost   # noqa: E402

configure(cfg=MeldConfig(enabled=True))

rows = []
_orig = act.should_meld


def patched(v, ctx, cfg=None, level=0.0):
    d = _orig(v, ctx, cfg, level)
    cost = 0.0 if ctx.route_free else route_cost(
        ctx.n_melds, ctx.turn, cfg or MeldConfig(),
        dora=ctx.dora, lost_han=ctx.lost_han, open_han=ctx.open_han,
        shanten=ctx.shanten_before, has_yaku=ctx.has_yaku_after)
    rows.append((v.d_speed, v.d_points, v.d_safety, cost, d.score))
    return d


act.should_meld = patched

from run_env import play_lineup                        # noqa: E402
from tools.tune import quad                            # noqa: E402

n = int(sys.argv[1]) if len(sys.argv) > 1 else 100
_cfg, _kw = quad._build("gain_kan=3.2,gain_dahai=1.4,gain_meld=0.18,"
                        "gain_riichi=1.8")
for i in range(n):
    play_lineup(47283915 + 7919 * i, {s: _cfg for s in range(4)})
act.should_meld = _orig


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


ds = [r[0] for r in rows]
dp = [r[1] for r in rows]
sf = [r[2] for r in rows]
rc = [r[3] for r in rows]
vs = [r[4] for r in rows]

print(f"\n{n} 场，{len(rows)} 个候选\n")
print("| 量 | P10 | P50 | P90 | 均值 |")
print("|---|---|---|---|---|")
for name, xs in (("d_speed（V 单位）", ds),
                 ("d_points（**点数**）", dp),
                 ("d_points/1000（V 单位）", [x / 1000.0 for x in dp]),
                 ("d_safety（V 单位）", sf),
                 ("route_cost（V 单位）", rc),
                 ("V（V 单位）", vs)):
    print(f"| {name} | {pct(xs,0.1):.3f} | {pct(xs,0.5):.3f} | "
          f"{pct(xs,0.9):.3f} | {sum(xs)/len(xs):.3f} |")

#: 各维在 |分项| 里占多少
absd = (sum(abs(x) for x in ds), sum(abs(x / 1000.0) for x in dp),
        sum(abs(x) for x in sf), sum(abs(x) for x in rc))
tot = sum(absd)
print("\n### 对 |分项| 的贡献占比\n")
print("| 分项 | 占比 |")
print("|---|---|")
for name, x in (("Δspeed", absd[0]), ("Δpoints/1000", absd[1]),
                ("Δsafety", absd[2]), ("route_cost", absd[3])):
    print(f"| {name} | {100.0*x/tot:.1f}% |")

#: 门槛换算：1 分 = 多少「千点」、等于多少档向听
print("\n### 门槛 3.6 换算\n")
med_dp = pct(dp, 0.5)
med_ds = pct(ds, 0.5)
if med_dp:
    print(f"- 和牌多 **{1000*3.6/1.0:.0f} 点** 才算加 3.6 分（`POINTS_PER_UNIT = 1000`）")
    print(f"- `d_points` 中位 {med_dp:.0f} 点 = **{med_dp/1000:.3f} 分**，是门槛的 "
          f"{100.0*med_dp/1000/3.6:.1f}%")
if med_ds:
    print(f"- `d_speed` 中位 {med_ds:.2f} 分，是门槛的 {100.0*med_ds/3.6:.0f}%")
