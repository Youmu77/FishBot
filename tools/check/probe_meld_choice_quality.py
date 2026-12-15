# -*- coding: utf-8 -*-
"""`n_melds >= 1` 的决策点上，V 判据选得对不对。

    python tools/check/probe_meld_choice_quality.py 100

## 为什么换口径

`by_count` 后段（`n_melds >= 1`）怎么改，整局顺位都分不开——0.9.103 的 2x2 里
`1-0`（同门槛 4.0、只比 `by_count`）顺位 t 只有 **+0.34**。原因不是判据对，是
**喂不进去**：`n_melds >= 1` 的候选只占判据调用的 12.6%，`>= 2` 只占 1.1%，
这一格的成本绝对值又只有 0.45 千点。信号埋在整局顺位里，信噪比太低。

用户 2026-12-10：「只看 `n_melds >= 1` 那些决策点上的选择质量是个好选择」。

## 量什么

在 `_meld_accept` 的判据入口截住**每一个候选**（patch `act._meld_ctx` +
`act.should_meld`，不改一行行为），记 `V` 与三个分量、`n_melds`、
`shanten_before`、局号、以及**决策当时的四家点数**；跑完一局再用下一局
`start_kyoku.scores` 回填「决策之后这一局的点数收支」。

三层口径：

- **候选级**：一次 `should_meld` 调用一条。同一个巡、同一张牌可能有好几个
  （碰一下 + 三种吃），每个都有自己的 V。
- **机会级**：同一家、同一巡、被同一张牌触发的一组候选 = 一次「面临鸣牌」
  的决策点。**这一层才是决策单位**——`_meld_offer` 里碰先吃后，返回第一个
  `take=True` 的候选，所以「鸣不鸣」是一次选择，不是几次。
- **结果变量**：决策之后该局的点数变化（`下一局开始分数 − 决策时分数`），
  单位点。`V` 的单位是千点（`POINTS_PER_UNIT`），两者直接可比——这就是
  「1 个 V 单位值不值 1,000 点局收支」的外部检验。

## 读法

门槛 4.0 附近的「鸣 / 不鸣」若在结果上没有跳变，说明 V 的刻度自洽；若明显
跳变（鸣了的那侧突然好或坏很多），说明门槛位置错了。V 更大的分桶结果应该
更好，且斜率应该接近 1（V 的 1 点 = 1,000 点局收支）。

**注意这是观测数据，不是反事实。** 「鸣了」和「没鸣」的局本来就不一样，
所以整条分桶曲线会被选择偏差抬高/压低；可信的是**门槛附近的局部跳变**，
那一段两组在 V 上连续可比。分桶表照原样给，判断时按这个读。
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

import mjbot.act as act_mod                        # noqa: E402
from mjbot import meld                             # noqa: E402

#: `_meld_ctx` → `should_meld` 是一对一的，但**杠那条路径不经过 `_meld_ctx`**
#: （`_kan_decide` 直接调 `should_meld`）。用 `armed` 把两者分开，否则杠的
#: 调用会读到上一张打牌的现场，把它的 V 记到错的人头上。
_orig_ctx = act_mod._meld_ctx
_orig_should = act_mod.should_meld

_pend: dict = {"armed": False, "t": None}
_state: dict = {"seed": 0}
rows: list[dict] = []
n_all = 0          #: 全部候选（含 `n_melds == 0`），用来给占比


def patched_ctx(t, kind, after, has_yaku=True, counts_after=None, han_after=-1):
    ctx = _orig_ctx(t, kind, after, has_yaku, counts_after=counts_after,
                    han_after=han_after)
    _pend["armed"] = True
    _pend["t"] = t
    return ctx


def patched_should(v, ctx, cfg=None, level=0.0):
    global n_all
    d = _orig_should(v, ctx, cfg, level)
    armed = _pend["armed"]
    _pend["armed"] = False
    if not armed:
        #: 杠（`_kan_decide`）或别的入口——不在这次口径里。
        return d
    n_all += 1
    if ctx.n_melds < 1:
        return d
    c = cfg if cfg is not None else meld.MELD_DEFAULT
    if not c.enabled:
        return d

    t = _pend["t"]
    st = t.state
    cost = 0.0 if ctx.route_free else meld.route_cost(
        ctx.n_melds, ctx.turn, c, dora=ctx.dora, lost_han=ctx.lost_han,
        open_han=ctx.open_han, shanten=ctx.shanten_before,
        has_yaku=ctx.has_yaku_after)
    penalty = c.defend_penalty * max(0.0, min(1.0, level))
    chi = c.chi_penalty if ctx.meld_kind == "chi" else 0.0

    #: `d_speed` 现在只有一项：`winrate.speed_delta` 的纯和率改善。定型修正
    #: 2026-12-10 搬进了 `meld.tenkei_gain`（在 `V` 里单独加），宝牌放大同一天
    #: 整个删掉了（两组实测，见 `MeldConfig` 里那段），所以 `v.d_speed` 就是 `A`。
    tenkei = meld.tenkei_gain(ctx.shanten_before, ctx.turn, c)
    speed_a = v.d_speed
    nd = ctx.dora
    #: 和 `should_meld` 的 `raw` 同口径（含 `tenkei × speed_weight`）——不加的话
    #: 下面 `d.score - raw` 算出来的「例外加分」会把定型修正混进去。
    raw = (v.d_speed * c.speed_weight
           + v.d_points / c.points_per_unit * c.points_weight
           + v.d_safety * c.safety_weight
           - cost - penalty - chi
           + tenkei * c.speed_weight)
    rows.append({
        "seed": _state["seed"],
        "me": st.me,
        #: 局号：`_meld_ctx` 没有把它放进 `MeldContext`，直接从 state 拿。
        "key": (st.bakaze, st.kyoku, st.honba),
        "turn": ctx.turn,
        "target": t.target,
        "kind": ctx.meld_kind,
        "n": ctx.n_melds,
        "sh": ctx.shanten_before,
        "left": ctx.tiles_left,
        "ds": v.d_speed,
        #: `d_speed` 的两个可分离来源，见上面那段。
        "A": speed_a,
        "B": tenkei,
        "nd": nd,
        "dp": v.d_points,
        "df": v.d_safety,
        "cost": cost,
        "pen": penalty,
        "chi": chi,
        "bonus": d.score - raw,
        "V": d.score,
        "take": d.take,
        "scores": list(st.scores),
    })
    return d


act_mod._meld_ctx = patched_ctx
act_mod.should_meld = patched_should

from run_env import play_lineup                     # noqa: E402
from tools.tune import quad                         # noqa: E402

n_games = int(sys.argv[1]) if len(sys.argv) > 1 else 100
seed0 = int(sys.argv[2]) if len(sys.argv) > 2 else 20261210
step = int(sys.argv[3]) if len(sys.argv) > 3 else 7919

#: 当前基线：门槛 4.0 + `by_count` V 形 + `points_weight = 2.0`。
#:
#: `tenkei_by_shanten[1]` 用 **1.6**——四档（0.8/1.2/1.6/2.0，4,800 半庄、
#: 种子 `2079346181+9013k`）跑出来 1.6 是拐点：顺位 2.4827、奖励 +0.831 都
#: 最好，而 1.6→2.0 的配对差 |t| 2.6 显著变差。探针要采的就是「判据实际
#: 在做决定的那套参数」下的决策点。
#: **这一行和出厂值不同步，是故意的**：探针要一个固定参照，参数一漂它就得跟着
#: 重跑。`route_cost_by_count` **第一格 2026-12-11 起是 2.7**——旧口径写的是 2.0，
#: 那 0.7 由 `route_cost_han_weight=0.35` 隐式乘上（2.0 × 1.35），系数归零后
#: 必须显式写 2.7，否则这一行会**静默**把门清成本降回 2.0。
cfg, _kw = quad._build(
    "route_cost_by_count=2.7:1.05:0.83:0.59:0.59,meld_threshold_by_count=4.0:4.0:4.0:4.0,"
    "tenkei_by_shanten=1.0:1.6:1.5:2.2:2.5:2.5,points_weight=2.0")

all_rows: list[dict] = []
n_fill_fail = 0
for i in range(n_games):
    seed = seed0 + step * i
    _state["seed"] = seed
    rows.clear()
    out = play_lineup(seed, {s: cfg for s in range(4)}, keep_log=True)

    #: 局 key → 下一局的开局分数。决策点的「决策后收益」要的是「这一局剩下
    #: 的部分」，所以不能用整半庄的终局分数，也不能用本局的 `deltas`（那里面
    #: 还带着决策**之前**已经发生的变化）。
    starts = [(e.get("bakaze"), e.get("kyoku"), e.get("honba", 0),
               list(e.get("scores", [0, 0, 0, 0])))
              for e in out.get("mjai_log") or []
              if e.get("type") == "start_kyoku"]
    after: dict = {}
    for j, (bk, ky, hb, _sc) in enumerate(starts):
        nxt = starts[j + 1][3] if j + 1 < len(starts) else list(out["scores"])
        after[(bk, ky, hb)] = nxt

    #: 局 key → 这一局的 `hora`（头跳只取第一个）。`post` 是净收支，把「和牌
    #: 进账」和「放铳损失」混在一起——而 `A` 只含和率、`d_safety` 只管放铳，
    #: 用净收支检验前者等于让后者的方差去污染它。所以拆成两个结果变量。
    hora: dict = {}
    cur = None
    for e in out.get("mjai_log") or []:
        t = e.get("type")
        if t == "start_kyoku":
            cur = (e.get("bakaze"), e.get("kyoku"), e.get("honba", 0))
        elif t == "hora" and cur is not None and cur not in hora:
            hora[cur] = (e.get("actor"), bool(e.get("tsumo")),
                         list(e.get("deltas") or [0, 0, 0, 0]))

    for r in rows:
        nxt = after.get(r["key"])
        if nxt is None:
            n_fill_fail += 1
            continue
        r = dict(r)
        me = r["me"]
        r["post"] = nxt[me] - r["scores"][me]
        hit = hora.get(r["key"])
        win = deal = 0
        if hit is not None:
            actor, tsumo, dl = hit
            if actor == me and dl[me] > 0:
                win = dl[me]
            elif actor != me and not tsumo and dl[me] < 0:
                deal = dl[me]
        r["win"] = win
        r["deal"] = deal
        all_rows.append(r)

act_mod._meld_ctx = _orig_ctx
act_mod.should_meld = _orig_should


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


# ---------------------------------------------------------------- 聚合
#: 机会级：`(seed, me, 局, turn, target)` 一组 = 一次「面临鸣牌」。
groups: dict[tuple, list[dict]] = defaultdict(list)
for r in all_rows:
    groups[(r["seed"], r["me"], r["key"], r["turn"], r["target"])].append(r)

opps = []
for k, rs in groups.items():
    best = max(rs, key=lambda x: x["V"])
    opps.append({
        "n": best["n"],
        "sh": best["sh"],
        "V": best["V"],
        "raw": best["V"] - best["bonus"],
        "bonus": best["bonus"],
        "cost": best["cost"],
        "ds": best["ds"],
        "A": best["A"],
        "B": best["B"],
        "nd": best["nd"],
        "dp": best["dp"],
        "taken": any(x["take"] for x in rs),
        "post": best["post"],
        #: 净收支的分解：进攻收益 / 放铳损失。
        "win": best["win"],
        "deal": best["deal"],
        "kinds": tuple(sorted({x["kind"] for x in rs})),
        "ncand": len(rs),
    })

print("\n## 一、样本概览\n")
print("| 量 | 值 |")
print("|---|---|")
print(f"| 半庄数 | {n_games} |")
print(f"| 判据调用（全部候选） | {n_all:,} |")
print(f"| `n_melds >= 1` 候选 | {len(all_rows):,}"
      f"（{100.0 * len(all_rows) / max(1, n_all):.1f}%） |")
print(f"| 机会级决策点 | {len(opps):,} |")
print(f"| 回填失败（局号对不上） | {n_fill_fail} |")

if not opps:
    raise SystemExit("没采到样本")

print("\n| `n_melds` | 候选 | 机会 | 占比 | `V` 中位 | 鸣牌率 |")
print("|---|---|---|---|---|---|")
for n in sorted({o["n"] for o in opps}):
    sub = [o for o in opps if o["n"] == n]
    print(f"| {n} | {sum(o['ncand'] for o in sub)} | {len(sub)} | "
          f"{100.0 * len(sub) / len(opps):.1f}% | "
          f"{pct([o['V'] for o in sub], 0.5):+.2f} | "
          f"{100.0 * sum(o['taken'] for o in sub) / len(sub):.1f}% |")

print("\n| `shanten_before` | 机会 | 占比 | 鸣牌率 |")
print("|---|---|---|---|")
for s in sorted({o["sh"] for o in opps}):
    sub = [o for o in opps if o["sh"] == s]
    print(f"| {s} | {len(sub)} | {100.0 * len(sub) / len(opps):.1f}% | "
          f"{100.0 * sum(o['taken'] for o in sub) / len(sub):.1f}% |")

# ---------------------------------------------------------------- 校准曲线
def buckets(vals, edges):
    out = defaultdict(list)
    for o in vals:
        for lo, hi in zip(edges, edges[1:]):
            if lo <= o["V"] < hi:
                out[(lo, hi)].append(o)
                break
    return out


def table(table_name, sub, edges):
    print(f"\n{table_name}\n")
    print("| `V` 区间 | 机会 | 鸣牌率 | 决策后局收支 均值 | 中位 | 「占优」率 |")
    print("|---|---|---|---|---|---|")
    for (lo, hi), os_ in sorted(buckets(sub, edges).items()):
        if not os_:
            continue
        posts = [o["post"] for o in os_]
        #: 「占优」= 决策后点数为正。比均值稳（不吃单局大牌）。
        win = sum(1 for p in posts if p > 0) / len(posts)
        print(f"| [{lo:+.1f}, {hi:+.1f}) | {len(os_)} | "
              f"{100.0 * sum(o['taken'] for o in os_) / len(os_):.0f}% | "
              f"{mean(posts):+,.0f} | {pct(posts, 0.5):+,.0f} | "
              f"{100.0 * win:.1f}% |")


edges = (-1e9, 0.0, 2.0, 3.0, 3.5, 4.0, 4.5, 5.0, 6.0, 8.0, 1e9)
table("## 二、`V` 分桶 → 决策后局收支（门槛 4.0 在 [4.0, 4.5) 的左沿）",
      opps, edges)

#: 门槛附近的细看：这是全篇最可信的一段（V 连续可比）。
near = [o for o in opps if 3.0 <= o["V"] < 5.0]
if near:
    print("\n## 三、门槛附近的局部跳变（`V ∈ [3.0, 5.0)`，0.25 一格）\n")
    fine = [-1e9]
    x = 3.0
    while x < 5.0:
        fine.append(x)
        x += 0.25
    fine.append(1e9)
    print("| `V` 区间 | 机会 | 鸣牌率 | 决策后局收支 均值 | 中位 |")
    print("|---|---|---|---|---|")
    for (lo, hi), os_ in sorted(buckets(near, fine).items()):
        if not os_:
            continue
        posts = [o["post"] for o in os_]
        print(f"| [{lo:+.2f}, {hi:+.2f}) | {len(os_)} | "
              f"{100.0 * sum(o['taken'] for o in os_) / len(os_):0f}% | "
              f"{mean(posts):+,.0f} | {pct(posts, 0.5):+,.0f} |")

    tk = [o for o in near if o["taken"]]
    nt = [o for o in near if not o["taken"]]
    print("\n| 组 | 机会 | 决策后局收支 均值 | 中位 | 占优率 |")
    print("|---|---|---|---|---|")
    for name, sub2 in (("门槛附近·鸣了", tk), ("门槛附近·没鸣", nt)):
        if not sub2:
            continue
        posts = [o["post"] for o in sub2]
        print(f"| {name} | {len(sub2)} | {mean(posts):+,.0f} | "
              f"{pct(posts, 0.5):+,.0f} | "
              f"{100.0 * sum(1 for p in posts if p > 0) / len(posts):.1f}% |")

# ---------------------------------------------------------------- 分量
print("\n## 四、三个分量在「鸣了」与「没鸣」上的差别（机会级）\n")
print("| 量 | 鸣了 中位 | 没鸣 中位 | 鸣了 均值 | 没鸣 均值 |")
print("|---|---|---|---|---|")
for name, k in (("`d_speed`", "ds"), ("`d_points`（点）", "dp"),
                ("`route_cost`（千点）", "cost"), ("例外加分", "bonus"),
                ("`V`", "V")):
    a = [o[k] for o in opps if o["taken"]]
    b = [o[k] for o in opps if not o["taken"]]
    if not a or not b:
        continue
    print(f"| {name} | {pct(a, 0.5):+.3f} | {pct(b, 0.5):+.3f} | "
          f"{mean(a):+.3f} | {mean(b):+.3f} |")

print("\n## 五、`n_melds` 分层看 `V` 与结果\n")
print("| `n` | 机会 | 鸣牌率 | 鸣了 决策后均收支 | 没鸣 决策后均收支 | 差 |")
print("|---|---|---|---|---|---|")
for n in sorted({o["n"] for o in opps}):
    sub = [o for o in opps if o["n"] == n]
    a = [o["post"] for o in sub if o["taken"]]
    b = [o["post"] for o in sub if not o["taken"]]
    print(f"| {n} | {len(sub)} | "
          f"{100.0 * sum(o['taken'] for o in sub) / len(sub):.0f}% | "
          f"{mean(a):+,.0f} | {mean(b):+,.0f} | "
          f"{(mean(a) - mean(b) if a and b else 0.0):+,.0f} |")

# ---------------------------------------------------------------- d_speed 拆分
print("\n## 六、`d_speed`（纯和率项 `A`）与定型修正 `B`\n")
print("`v.d_speed` 现在只有纯和率改善 `A`；`B = tenkei_gain(...)` 在 `V` 里"
      "单独加，不在 `d_speed` 里。\n")
print("| 量 | P10 | P50 | P90 | 均值 |")
print("|---|---|---|---|---|")
for name, k in (("`A`（纯和率）", "A"), ("`B`（定型）", "B"),
                ("`d_speed` 合计", "ds")):
    xs = [o[k] for o in opps]
    if not xs:
        continue
    print(f"| {name} | {pct(xs, 0.1):+.3f} | {pct(xs, 0.5):+.3f} | "
          f"{pct(xs, 0.9):+.3f} | {mean(xs):+.3f} |")

neg_a = sum(1 for o in opps if o["A"] < 0)
print(f"\n整体 `A < 0` 的决策点：{100.0 * neg_a / len(opps):.1f}%")

#: **必须按「鸣没鸣」拆开看。** 全体里 83% 是没鸣的，它们的 `d_speed` 本来就
#: 接近 0，把「B 占比」和「A<0 比例」都稀释掉了——真正要判断的只有鸣了的那批。
print("\n| 组 | 机会 | `A` 中位 | `B` 中位 | `d_speed` 中位 "
      "| `A<0` 占比 | `B/d_speed` 中位 |")
print("|---|---|---|---|---|---|---|")
for name, sub in (("**鸣了**", [o for o in opps if o["taken"]]),
                  ("没鸣", [o for o in opps if not o["taken"]])):
    if not sub:
        continue
    ratio = [o["B"] / o["ds"] for o in sub if abs(o["ds"]) > 1e-9]
    print(f"| {name} | {len(sub)} | {pct([o['A'] for o in sub], 0.5):+.3f} | "
          f"{pct([o['B'] for o in sub], 0.5):+.3f} | "
          f"{pct([o['ds'] for o in sub], 0.5):+.3f} | "
          f"{100.0 * sum(1 for o in sub if o['A'] < 0) / len(sub):.1f}% | "
          f"{(100.0 * pct(ratio, 0.5) if ratio else 0.0):.1f}% |")


def quint_cuts(sub, key):
    xs = sorted(o[key] for o in sub)
    if len(xs) < 20:
        return None
    return [xs[min(int(len(xs) * q), len(xs) - 1)] for q in (0.2, 0.4, 0.6, 0.8)]


def quint_table(title, sub, key):
    cuts = quint_cuts(sub, key)
    if cuts is None:
        return
    print(f"\n{title}\n")
    print(f"| `{key}` 五分位 | 机会 | 决策后局收支 均值 | 占优率 |")
    print("|---|---|---|---|")
    edges = [(-1e18, cuts[0]), (cuts[0], cuts[1]), (cuts[1], cuts[2]),
             (cuts[2], cuts[3]), (cuts[3], 1e18)]
    for lo, hi in edges:
        os_ = [o for o in sub if lo <= o[key] < hi]
        if not os_:
            continue
        posts = [o["post"] for o in os_]
        print(f"| [{lo:+.2f}, {hi:+.2f}) | {len(os_)} | "
              f"{mean(posts):+,.0f} | "
              f"{100.0 * sum(1 for p in posts if p > 0) / len(posts):.1f}% |")


quint_table("### `A` 的分位 → 决策后局收支（纯和率项值不值 `3.6` 这个刻度）",
            opps, "A")
quint_table("### `B` 的分位 → 决策后局收支（定型收益到底是不是噪声）",
            opps, "B")
#: 全体口径里 83% 是没鸣的，它们 `A≈B≈0`，会把两个分位表都压平。鸣了的那批
#: 才是「这个判据真的做了选择」的样本。
quint_table("### 只看鸣了：`A` 的分位 → 决策后局收支",
            [o for o in opps if o["taken"]], "A")
quint_table("### 只看鸣了：`B` 的分位 → 决策后局收支",
            [o for o in opps if o["taken"]], "B")

#: 宝牌分组。`dora_speed_boost` 2026-12-10 已经删掉了（两组实测判死：两组 `A`
#: 的斜率没差别，2x2 里删掉它顺位 t −3.19）。这里留着这个分组是因为另一个问题
#: 还没答完——「宝牌手牌的打点效率是否真的更高」。如果高，说明这一维真实存在、
#: 只是该由 `d_points` 表达（见第七节）。
print("\n### 宝牌分组：`A` 与决策后收益\n")
print("| 组 | 机会 | 鸣牌率 | `A` 中位 | 决策后局收支 均值 | 占优率 |")
print("|---|---|---|---|---|---|")
for name, sub in (("`n_dora = 0`", [o for o in opps if o["nd"] == 0]),
                  ("`n_dora ≥ 1`", [o for o in opps if o["nd"] >= 1])):
    if not sub:
        continue
    posts = [o["post"] for o in sub]
    print(f"| {name} | {len(sub)} | "
          f"{100.0 * sum(o['taken'] for o in sub) / len(sub):.0f}% | "
          f"{pct([o['A'] for o in sub], 0.5):+.3f} | {mean(posts):+,.0f} | "
          f"{100.0 * sum(1 for p in posts if p > 0) / len(posts):.1f}% |")

quint_table("### 只看 `n_dora = 0`：`A` 的分位 → 决策后局收支",
            [o for o in opps if o["nd"] == 0], "A")
quint_table("### 只看 `n_dora ≥ 1`：`A` 的分位 → 决策后局收支",
            [o for o in opps if o["nd"] >= 1], "A")

# ---------------------------------------------------------------- 打点效率
#: 用户 2026-12-10：「检验 `A` 要看『打点效率』（和率 × 平均打点）会不会好一些」。
#:
#: 会。`A` 只含和率，而净收支里混着放铳——那一项和 `A` 无关，是纯噪声。改成
#: 「和率 × 平均打点」就等于把结果变量换成 `ΔP × E[点]`，那才是 `d_speed` 在
#: 局收支口径下的真实价值。
#:
#: **代价是它忽略了进攻的代价**，所以第一、六节那两张净收支的表要一起看：
#: 如果 `E[win]` 涨而 `post` 不涨，说明鸣牌在拿放铳换和率。
print("\n## 七、打点效率（和率 × 平均打点）\n")
print("`E[win]` 是决策后该局 bot 的和牌进账均值（没和记 0），"
      "也就是「和率 × 平均打点」。\n")


def eff_table(title, sub, key):
    cuts = quint_cuts(sub, key)
    if cuts is None:
        return
    print(f"\n{title}\n")
    print(f"| `{key}` 五分位 | 机会 | 打点效率 `E[win]` | 和牌率 | 平均打点 |")
    print("|---|---|---|---|---|")
    edges = [(-1e18, cuts[0]), (cuts[0], cuts[1]), (cuts[1], cuts[2]),
             (cuts[2], cuts[3]), (cuts[3], 1e18)]
    for lo, hi in edges:
        os_ = [o for o in sub if lo <= o[key] < hi]
        if not os_:
            continue
        wins = [o["win"] for o in os_]
        won = [w for w in wins if w > 0]
        print(f"| [{lo:+.2f}, {hi:+.2f}) | {len(os_)} | "
              f"{mean(wins):+,.0f} | {100.0 * len(won) / len(os_):.1f}% | "
              f"{(mean(won) if won else 0):,.0f} |")


eff_table("### 全体 `A` 五分位 → 打点效率", opps, "A")
eff_table("### 全体 `B` 五分位 → 打点效率", opps, "B")
eff_table("### 只看鸣了：`A` 五分位 → 打点效率",
          [o for o in opps if o["taken"]], "A")
eff_table("### 只看鸣了：`B` 五分位 → 打点效率",
          [o for o in opps if o["taken"]], "B")

#: 宝牌这一维如果真实存在，该由 `d_points` 表达，而不是像 `dora_speed_boost`
#: 那样借道速度（已删）。检验它：`n_dora ≥ 1` 组的打点效率和平均打点应该明显
#: 高于 `n_dora = 0`。
print("\n### 宝牌分组看打点效率（这一维该不该进 `d_points`）\n")
print("| 组 | 机会 | 鸣牌率 | 打点效率 `E[win]` | 和牌率 | 平均打点 | 赔率 |")
print("|---|---|---|---|---|---|---|")
for name, sub in (("`n_dora = 0`", [o for o in opps if o["nd"] == 0]),
                  ("`n_dora ≥ 1`", [o for o in opps if o["nd"] >= 1])):
    if not sub:
        continue
    wins = [o["win"] for o in sub]
    won = [w for w in wins if w > 0]
    rate = len(won) / len(sub)
    print(f"| {name} | {len(sub)} | "
          f"{100.0 * sum(o['taken'] for o in sub) / len(sub):.0f}% | "
          f"{mean(wins):+,.0f} | {100.0 * rate:.1f}% | "
          f"{(mean(won) if won else 0):,.0f} | "
          f"{(mean(won) if won else 0) / max(1e-9, rate):,.0f} |")

eff_table("### 只看 `n_dora = 0`：`A` 五分位 → 打点效率",
          [o for o in opps if o["nd"] == 0], "A")
eff_table("### 只看 `n_dora ≥ 1`：`A` 五分位 → 打点效率",
          [o for o in opps if o["nd"] >= 1], "A")
