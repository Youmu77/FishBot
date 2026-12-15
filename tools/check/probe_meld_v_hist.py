# -*- coding: utf-8 -*-
"""吃碰候选的 V（`MeldDecision.score`）分布——`meld_threshold` 到底在挡什么。

    python tools/check/probe_meld_v_hist.py 100

## 为什么要这个

`meld.should_meld` 最后一行是 `total >= cfg.meld_threshold`（默认 **4.09**）。那是
一道**门槛不是权重**——作者自己在 `act._try_meld` 里标了「别把这个 if 当成设计」。

改成「过零线」之前得先知道 V 的分布长什么样：

* 如果 `0 ~ 门槛` 之间几乎是空的（断层），门槛就是空转，改成 0 是纯结构改进
* 如果那一段塞满了候选，改成 0 等于重新标定，行为会明显变

**2026-12-11 18:5x 实测（100 场、14,162 个候选）：不是断层。** `0 ~ 3.6` 那一段有
5,920 个候选（41.8%），门槛 4.09 实际放行 10.4%。所以这道门槛在**切真实内容**，
不是摆设；同时它也**没有山包**——每抬 0.3 放行掉 15~20%，是连续缓降，这也解释了
旧表那次扫参为什么扫出「一整片平底」。

**分布是长尾的，别线性外推门槛**：本轮实测 `V ≥ 5` 只占 0.3%，5.5 放行 3.4%、
6.0 放行 2.3%。「`d_speed` 刻度抬高 14~68% 就把门槛也抬那么多」是错的，扫 5.5 以上
只会得到「越扫越不鸣」的单调曲线。

## 三张表

1. **分桶表**：按「鸣之前已有几组副露」× V 区间计数，看形状
2. **门槛 → 放行候选（累计）**：定档位用这张。每个候选门槛放行多少、其中首鸣
   掉多少，一眼能看出来（2026-12-11 18:5x 加，为此把每个候选的 V 原值也存下来了）
3. **分量拆解**（2026-12-11 20:2x 加）：每个桶的 V 是被**哪一项**撑起来/压下去的。
   V 的分布看不出成因——要回答「第二、三副露的场况威胁惩罚有多重」，只能把
   `route_cost` / `tenkei` / `penalty` 和它们的 stress 修正拆开看。

分桶按「鸣之前已有几组副露」——0 组是门清的第一次，那一段样本最多。
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

import mjbot.act as act                                # noqa: E402
from mjbot.meld import (MELD_DEFAULT, MeldConfig,  # noqa: E402
                        configure, route_cost, tenkei_gain)

configure(cfg=MeldConfig(enabled=True, meld_threshold_by_count=(0.0, 0.0, 0.0, 0.0)))

EDGES = (-2.0, -1.0, 0.0, 1.0, 2.0, 3.0, 3.6, 5.0, 10.0, 1e9)
LABELS = ("<-2", "-2~-1", "-1~0", "0~1", "1~2", "2~3", "3~3.6", "3.6~5",
          "5~10", ">10")

#: 桶 = 鸣之前已有几组
hist: dict[int, Counter] = {}
cnt: Counter = Counter()
#: **所有候选的 V 原值，按组数分开存**（2026-12-11 18:5x 加）。光有桶看不出门槛
#: 该切在哪——`3.6~5` 一格就把整个待定区装掉了。存了原值才能算「任意门槛放行
#: 多少候选」，扫参定档位只能靠这个。
scores: dict[int, list[float]] = {}

#: 每个桶的分量累加（2026-12-11 20:2x 加）。要回答「第二、三副露的场况威胁惩罚
#: 有多重」，光看 V 的分布不行——必须知道 V 是被 `route_cost` 还是 `tenkei` 压的，
#: 以及 `stress` 在其中占多少。这里按 `should_meld` 内部同一套公式复算。
COMP = ("dspeed", "dpoints", "dsafety", "cost", "tenkei", "penalty",
        "stress", "cost_s", "tenkei_s", "chi")
acc: dict[int, dict[str, float]] = {}

_orig = act.should_meld


def patched(v, ctx, cfg=None, level=0.0):
    d = _orig(v, ctx, cfg, level)
    n = min(max(int(ctx.n_melds), 0), 3)
    cnt[n] += 1
    scores.setdefault(n, []).append(d.score)
    h = hist.setdefault(n, Counter())
    for i in range(len(EDGES) - 1):
        if EDGES[i] <= d.score < EDGES[i + 1]:
            h[i] += 1
            break

    #: 复算分量。公式照抄 `meld.should_meld`（`meld.py:2136-2176`），
    #: 唯一不算的是 `_triggers` 的 bonus——那三个开关默认全 0，所以 `total == raw`。
    c = cfg or MELD_DEFAULT
    cost = 0.0 if ctx.route_free else route_cost(
        ctx.n_melds, ctx.turn, c,
        dora=ctx.dora, lost_han=ctx.lost_han, open_han=ctx.open_han,
        shanten=ctx.shanten_before, has_yaku=ctx.has_yaku_after,
        stress=ctx.stress)
    penalty = c.defend_penalty * max(0.0, min(1.0, level))
    tenkei = 0.0
    if ctx.meld_kind in ("pon", "chi"):
        _sa = ctx.shanten_after
        tenkei = tenkei_gain(
            ctx.shanten_before, ctx.turn, c, stress=ctx.stress,
            advanced=(_sa is None or ctx.shanten_before is None
                      or _sa < ctx.shanten_before),
            before_tenpai=(ctx.shanten_before is None
                           or ctx.shanten_before > 0),
        ) * c.speed_weight

    a = acc.setdefault(n, dict.fromkeys(COMP, 0.0))
    a["dspeed"] += v.d_speed * c.speed_weight
    a["dpoints"] += v.d_points / c.points_per_unit * c.points_weight
    a["dsafety"] += v.d_safety * c.safety_weight
    a["cost"] += cost
    a["tenkei"] += tenkei
    a["penalty"] += penalty
    a["stress"] += ctx.stress
    a["cost_s"] += c.route_cost_stress * max(0.0, ctx.stress)
    a["tenkei_s"] += c.tenkei_stress * max(0.0, ctx.stress)
    a["chi"] += 1.0 if ctx.meld_kind == "chi" else 0.0
    return d


act.should_meld = patched

from run_env import play_lineup                            # noqa: E402

n_rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 100
spec = ("gain_kan=3.2,gain_dahai=1.4,gain_meld=0.18,gain_riichi=1.8")
from tools.tune import quad                                # noqa: E402
_cfg, _kw = quad._build(spec)
for i in range(n_rounds):
    play_lineup(47283915 + 7919 * i, {s: _cfg for s in range(4)})

act.should_meld = _orig

print(f"\n{n_rounds} 场，`meld_threshold = 0` 跑（只为记分布，不影响记录值）\n")
head = "| 已有组数 | 候选 | " + " | ".join(LABELS) + " |"
print(head)
print("|---|---|" + "---|" * len(LABELS))
for n in sorted(cnt):
    h = hist[n]
    print(f"| {n} | {cnt[n]} | " + " | ".join(str(h.get(i, 0))
                                               for i in range(len(LABELS))) + " |")

tot = sum(cnt.values())
below = sum(sum(h.get(i, 0) for i in range(3)) for h in hist.values())
gap = sum(sum(h.get(i, 0) for i in range(3, 7)) for h in hist.values())
above = sum(sum(h.get(i, 0) for i in range(7, len(LABELS)))
            for h in hist.values())
print(f"\n合计 {tot}：V<0 **{below}**（{100.0*below/tot:.1f}%）、"
      f"0≤V<3.6 **{gap}**（{100.0*gap/tot:.1f}%）、"
      f"V≥3.6 **{above}**（{100.0*above/tot:.1f}%）")
print("\n0≤V<3.6 那一段就是「门槛 3.6 挡掉、过零线会放行」的部分。")

#: ## 门槛 → 放行候选数（累计）
#:
#: 定档位用这张表：门槛每抬一档，放行数掉多少、其中首鸣（0 组）掉多少，
#: 一眼能看出来。**分布是长尾的**——本轮的实测里 `V≥5` 只占 0.3%，
#: 所以「刻度抬高 x% 就把门槛也抬 x%」这种线性外推在这里是错的。
print("\n## 门槛 → 放行候选（累计）\n")
print("| 门槛 | 放行 | 占比 | 0 组 | 1 组 | 2 组 | 3 组 |")
print("|---|---|---|---|---|---|---|")
_cols = sorted(scores)
for thr in (3.0, 3.3, 3.6, 3.9, 4.09, 4.4, 4.7, 5.0, 5.5, 6.0):
    row = [sum(1 for x in scores[n] if x >= thr) for n in _cols]
    while len(row) < 4:
        row.append(0)
    tot_ok = sum(row)
    print(f"| {thr} | {tot_ok} | {100.0 * tot_ok / tot:.1f}% | "
          + " | ".join(str(x) for x in row[:4]) + " |")

#: ## 分量拆解
#:
#: `V = Δspeed×w + Δpoints/1000×w + Δsafety×w − route_cost − penalty + tenkei`，
#: 吃还额外减 `chi_penalty = 0.9`。这里给每个桶的**均值**，看 V 是被什么撑起来
#: 或者压下去的。最后两列是 stress 对两个成本项的**相对修正**。
print("\n## 分量拆解（每桶均值）\n")
print("| 已有组数 | 候选 | V | Δspeed | Δpoints | Δsafety | route_cost "
      "| tenkei | penalty | chi 占比 | stress | cost 的 stress 修正 "
      "| tenkei 的 stress 修正 |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for n in sorted(cnt):
    a, k = acc[n], cnt[n]
    v_mean = sum(scores[n]) / k
    chi = a["chi"] / k
    #: 均值口径下的相对修正：`(1 + 0.2×s)` 和 `(1 − 0.2×s)` 用 mean(s) 近似，
    #: 因为 s 是 0~1 的小量，两者的差在第三位小数。
    s_mean = a["stress"] / k
    cs = a["cost_s"] / k
    ts = a["tenkei_s"] / k
    print(f"| {n} | {k} | {v_mean:+.3f} | {a['dspeed']/k:+.3f} "
          f"| {a['dpoints']/k:+.3f} | {a['dsafety']/k:+.3f} "
          f"| {a['cost']/k:.3f} | {a['tenkei']/k:+.3f} "
          f"| {a['penalty']/k:.3f} | {chi:.0%} | {s_mean:.3f} "
          f"| {cs:+.1%} | {ts:+.1%} |")
print("\n`cost 的 stress 修正` = `route_cost_stress × mean(stress)`（成本**增加**的比例）；"
      "`tenkei 的 stress 修正` = `−tenkei_stress × mean(stress)`（收益**减少**的比例）。")
