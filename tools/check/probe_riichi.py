"""现在这个 bot 在什么情况下会宣言立直。

    python tools/check/probe_riichi.py            # 默认 400 场
    python tools/check/probe_riichi.py 20 -w 3    # smoke test，别和别的任务抢核

## 为什么要它

`act._on_self_draw()` 里的立直分支是**能立就立**：

    if _riichi_ok(state, tile):
        return {"type": "reach", "actor": state.me}

`_riichi_ok()` 只有五条**规则**（门清、没立过、点数 ≥1000、牌山 ≥4、打完听牌），
一条**牌理**都没有。要加「值不值得立」，得先知道现在到底在立什么牌——这个探针
把每个能立的点，连同听牌、打点、场况一起抄下来，先看分布。

## 数据怎么拿：跑的时候记，不重放牌谱

**牌谱救不了这个活。** `decide()` 对外只吐一个 `{"type": "reach"}`，听几张、
几番、场上几家立直，一个字节都不在里面。要复原只能自己重算一遍
`_riichi_ok` + `_pick_discard_ex`，那等于**另写一份实现**——算出来的东西和真跑
的那份迟早分叉，而探针最怕的就是这个。

所以是把 `_on_self_draw` 包一层，和 `probe_gate.py` 包 `planner.from_state`、
`probe_riichi_wall.py` 包 `BotSeat.act` 是同一个路子：

    run_env.play_one(seed)
        └─ BotSeat.act → decide → _on_self_draw   ← 探针在这儿
                                     ↓
                            返回 reach → 抄一份现场

原函数照跑，`mjbot/` 一行不改。抄的时机在 `orig()` **之后**：那时候
`state.riichi_tile` / `riichi_tile_red` 已经写好，宣言牌不用再猜一次。

**`riichi` 那一层在探针里钉成关。** `_on_self_draw` 已经接了
`riichi.should_riichi`（默认关），这个探针要量的是 `_riichi_ok` 的覆盖面——
「规则上能立」的全部点，不是新判据砍完之后剩下的。不钉的话，环境里设了
`MJ_RIICHI=1` 样本会悄悄变成另一种东西，两组数就没法比了。

## 每个字段怎么算

| 字段 | 来源 |
|---|---|
| 巡目 | `state.turn`——**自己**这一局摸过几张，不是四家总巡目 |
| 剩余牌山 | `feat.wall_left` = 70 − 全场 `tsumo` 次数 |
| 听牌 | 丢掉宣言牌后的 13 张，`shape.winning_tiles` |
| 剩余有效牌 | `4 × 种类数 − 已见张数`，见下 |
| 打点 | `yaku.score_hand(13 张, [], 和牌张, is_tsumo=False, is_riichi=…)` |
| 暗听有没有役 | 同一个 `score_hand` 把 `is_riichi` 关掉，番数为 0 就是没役 |
| 听牌形状 | 枚举「4 面子 + 1 雀头」的拆法，看和牌张落在哪一组，见下 |
| 好型 | 剩余有效牌 ≥5 枚；字牌双碰 ≥3 枚也算，见下 |
| 场上立直家数 | `sum(state.riichi)`——自己此刻还没立，数出来的就是别家 |
| 顺位 | `planner.rank_of`（门槛解算用的同一个口径，不另写一份） |

**已见张数** = 四家牌河 + 四家副露 + 宝牌指示牌（`state.all_seen()`）+ 自己手牌。
自己手牌是 14 张、含即将打出的宣言牌，而它进牌河之后仍然可见，所以
「手牌 + all_seen」正好等于「打完之后的可见牌」，不用分两步算。宝牌指示牌在
王牌里、本来也摸不到，算进已见是对的。

**打点取高点。** 一手牌通常有两三个和牌张，番数不一定一样（和牌张会决定平和
成不成立、嵌张还是两面），所以每张各算一次，取点数最高的那张当这手牌的打点——
和 `score_hand` 内部挑拆法的口径一致。表里的「立直后 han」都是这个高点值。

## 形状和好型怎么判

**形状**看的是「和牌张补进来的是什么搭子」，判据在手牌结构里，不在枚数里。
做法是拿 `shape.decompositions` 把 14 张（13 张 + 和牌张）枚举成「4 面子 + 1 雀头」，
再看和牌张落在哪一组：

| 落点 | 形状 |
|---|---|
| 雀头（13 张里它是单张） | 单骑 |
| 顺子中间（`3_5` 等 4） | 嵌张 |
| 顺子两端且是 `12` 等 3 / `89` 等 7 | 边张 |
| 顺子两端其余（`45` 等 3/6 这种） | 两面 |
| 刻子（13 张里已经有两张） | 双碰 |

「两面」只在 `yaku.is_ryanmen` 一处定义，这里不另写一份——平和判定用的也是它，
两处各算一遍迟早分叉。

**四连形按两面算。** `3456p` 听 3p/6p，两张都只能当雀头补张（结构上是单骑），
但它有两种和牌张、6~8 枚，牌理上就是两面，真人的统计也这么算。所以只有
「孤张吊将」才记单骑。

**一手牌常有几种拆法、好几张和牌张**（`34567` 既能拆两面也能拆嵌张；听 3m 是两面、
听 7p 是单骑）。所以每个 (和牌张 × 拆法) 都算一次，**取最宽的那一类**（顺序
两面 > 嵌张 > 边张 > 双碰 > 单骑 > 其他）——立直的价值由最宽的那一面定，
不能因为枚举顺序把它盖掉。

标准型拆不出来的只有两种：七对子（13 张 = 6 对 + 1 单）记单骑，国士记「其他」
（它吊的也是单张，但那张「牌面唯一」，不硬往六类里塞）。

**好型**：剩余有效牌 ≥5 枚。唯一的例外是**字牌双碰**——两张字牌各 2 枚只有 4 枚，
但字牌别人不留、实际打得出来，按牌理算好型；条件是形状为双碰、听的全是字牌、
剩余 ≥3 枚。参照值是真人立直好型率 **58.0%**（2026-12-08 23:50 实测，见下）。

## 哪些是估的

- **里宝、一発、海底/河底、抢杠**这些「和牌那一刻才知道」的役不算，打点是**下界**。
  宝牌只算表宝和赤（立直那一刻能看见的），里宝看不到。
- **别人的立直**要等 `reach_accepted` 才写进 `state.riichi`，宣言那一瞬可能漏 1 家
  （差一两张牌的事，量不大）。
- **听牌只看结构，不看振听。** 振听会砍掉荣和那条路，这里没有折减——「剩余有效牌」
  是「还能摸到几张」，不是「几张能荣和」。
- **好型的判据是「剩余有效牌 ≥5」**，不是「两面听」。两者大多数时候同向，但
  「两面听却只剩 4 枚」会判成非好型——这是有意的：枚数才是实际和牌机会。
  反过来说，`shape` 是描述，`good` 是判据，别拿 `shape == 两面` 当好型用。
- **役满不按番算。** `score_hand` 在役满时 `han` 恒为 0、只给 `yakuman` 倍数
  （`act._can_win` 踩过同一个坑），所以表里「0 番」是役满不是无役，桶里单列一格。
- **剩余牌山按事件数算**（`feat.wall_left` = `70 − n_tsumo`，岭上摸牌也是一个 `tsumo`）。
  2026-12-16 复测 60 场 11,698 个时刻与引擎 `wall − 14` 100% 一致（含杠 2,136 个）；
  别再按杠另扣，那是重复扣（旧模型一致率只有 81.7%）。
- **样本只覆盖 bot 自己**，坐 0 号位、对手是 `run_env.SimpleAgent`（能和就和、
  能立就立）。对手立直的方式会影响「场上几家立直」这一格，但它本来就是背景量。

## seed 必须跨步取，不能 `base + i`

riichienv 的牌山等价于「按 `seed + 本场第几局` 取的」，**不是**「按 seed 取」：
同一场里东二用的那份牌山，在下一号 seed 那里正好是东一。于是 `base + i` 连开的
几场会共用大半牌山。实测（`use_bot=False`，4 场）：

| seed 步长 | 4 场里的 start_kyoku | 去重后 |
|---|---|---|
| 1 | 40 | **22** |
| 8 | 38 | 38 |
| 64 | 43 | 43 |

步长 1 有 45% 的对局是重复的——`probe_gate.py` / `probe_riichi_wall.py` 用的
正是 `base + i`，它们的样本量同样被高估了。这里默认步长 100，和
`run_env.SEED_STRIDE` 一致（连庄多的半庄能打到 25~26 局，16 不够），
`--stride` 可改。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import concurrent.futures as cf
import os
import time
from collections import Counter

from mjbot.feat import wall_left
from mjbot.planner import rank_of
from mjbot.shape import decompositions, winning_tiles
from mjbot.tiles import Z_START, dora_from, name_of
from mjbot.yaku import is_ryanmen, score_hand


# ── 现场快照 ────────────────────────────────────────────────────

def _best(rs: list[dict]) -> dict:
    """一手牌有多个和牌张时，取点数最高的那张（高点法）。

    三级比较和 `score_hand` 内部一致：先点数，再番数，最后符数。
    """
    return max(rs, key=lambda r: (r["points"], r["han"], r["fu"]))


def _score(counts, win_tile: int, state, me: int, dora: int, *,
           is_riichi: bool, is_tsumo: bool = False) -> dict:
    """算这一张和牌进来是多少。副露这里恒为空——能立直就说明门清。"""
    return score_hand(
        counts, [], win_tile,
        is_tsumo=is_tsumo,
        is_riichi=is_riichi,
        seat_wind=state.seat_wind(me),
        round_wind=state.round_wind(),
        is_oya=(me == state.oya),
        dora=dora,
    )


#: 听牌形状，**从宽到窄**。一手牌有几个和牌张时取最靠前的那个，
#: 所以这张表的顺序是有意的，不是随便排的。
_SHAPES = ("两面", "嵌张", "边张", "双碰", "单骑", "其他")
_RANK = {s: i for i, s in enumerate(_SHAPES)}


def _is_chiitoi_tenpai(counts, waits) -> bool:
    """13 张是不是「6 对 + 1 单」的七对子听牌形。"""
    sizes = [v for v in counts if v]
    return (len(sizes) == 7 and sizes.count(2) == 6 and sizes.count(1) == 1
            and len(waits) == 1)


def _shape(counts, need: int, waits) -> str:
    """听牌形状：和牌张补进来的是什么搭子。

    枚举所有「need 个面子 + 1 个雀头」的拆法，看和牌张落在哪一组——落雀头是单骑、
    落顺子中间是嵌张、落顺子两端是边张/两面、落刻子是双碰。判断依据是**手牌
    结构**，不是枚数：同样是 4 枚，两面和双碰在牌理上差很远。

    一手牌常有几种拆法、好几张和牌张（`34567` 既能拆两面也能拆嵌张；听 3m 是两面、
    听 7p 是单骑），所以每个 (和牌张 × 拆法) 都算一次，**取最宽的那一类**。

    最后一个例外是**四连形**：`3456p` 听 3p/6p，两张都只能当雀头补张，结构上是
    单骑——可它有两种和牌张、6~8 枚，牌理上就是两面（真人的统计也按两面算）。
    所以「孤张吊将」才记单骑，「两种以上、每张都走雀头」记两面。
    """
    best = _RANK["其他"]
    found = False
    only_pair: set[int] = set()     # 只通过「雀头」命中、没有别的身份的和牌张
    for w in waits:
        c = list(counts)
        c[w] += 1
        kinds: set[str] = set()
        for meld_list, pair in decompositions(c, need):
            found = True
            if pair == w:
                kinds.add("单骑")
            for m in meld_list:
                if m[0] == "kou":
                    if m[1] == w:
                        kinds.add("双碰")
                    continue
                _, suit, start = m
                base = suit * 9 + start
                if not base <= w <= base + 2:
                    continue
                # 「两面」只在 `yaku.is_ryanmen` 里定义一次，平和判定用的也是它
                if is_ryanmen(w, m):
                    kinds.add("两面")
                elif w - base == 1:
                    kinds.add("嵌张")
                else:
                    kinds.add("边张")
        if kinds == {"单骑"}:
            only_pair.add(w)
        for s in kinds:
            best = min(best, _RANK[s])
    if found:
        if len(waits) >= 2 and only_pair == set(waits):
            best = min(best, _RANK["两面"])     # 四连形，见 docstring
        return _SHAPES[best]
    # 标准型拆不出来只剩两种：七对子（形式上就是吊单张）和国士（那张牌面唯一，
    # 不硬往六类里塞，记「其他」）。
    return "单骑" if _is_chiitoi_tenpai(counts, waits) else "其他"


def _sample(state, seed: int) -> dict | None:
    """抄一份「能立直」的现场。`None` = 结构上对不上（不会发生，但要记账）。"""
    me = state.me or 0
    tile = state.riichi_tile
    if tile is None:
        return None

    # 宣言牌还没打出去，手牌还是 14 张。先把它扣掉才是「立直后的手牌」。
    counts = state.my_counts()
    counts[tile] -= 1
    waits = winning_tiles(counts, state.need)
    if not waits:
        # `_riichi_ok` 说打完听牌、这里却数不出听牌张——真出现就是 bug，别混进统计
        return None

    # 宝牌：表宝 + 赤，不含里宝（立直那一刻还看不到）。和 `act._dora_count` 同口径：
    # 一张牌既是赤又是表宝时两样都算，所以赤的张数和表宝的张数相加。
    targets = {dora_from(x) for x in state.dora_markers}
    red_after = state.my_red - (1 if state.riichi_tile_red else 0)
    dora = red_after + sum(counts[t] for t in targets)

    r_ron = [_score(counts, w, state, me, dora, is_riichi=True) for w in waits]
    d_ron = [_score(counts, w, state, me, dora, is_riichi=False) for w in waits]
    d_tsumo = [_score(counts, w, state, me, dora, is_riichi=False,
                      is_tsumo=True) for w in waits]
    best_r, best_d = _best(r_ron), _best(d_ron)

    # 已见张数：全场可见（牌河 / 副露 / 宝牌指示牌）+ 自己手牌（含宣言牌）。
    seen = Counter(state.all_seen()) + Counter(state.hand)
    n_remain = sum(max(0, 4 - seen[t]) for t in waits)

    shape = _shape(counts, state.need, waits)
    # 好型：剩余有效牌 ≥5 枚。**唯一的例外是字牌双碰**——两张字牌各 2 枚只有 4 枚，
    # 但字牌别人不留、实际打得出来，按牌理算好型（听的全是字牌才算）。
    good = (n_remain >= 5
            or (shape == "双碰" and n_remain >= 3
                and all(w >= Z_START for w in waits)))

    return {
        "seed": seed,
        "bakaze": state.bakaze,
        "kyoku": state.kyoku,
        "honba": state.honba,
        "turn": state.turn,
        "wall": wall_left(state),
        "tile": tile,
        "waits": waits,
        "n_kinds": len(waits),
        "n_remain": n_remain,
        "shape": shape,
        "good": good,
        "dora": dora,
        "han_r": best_r["han"],
        "fu_r": best_r["fu"],
        "pts_r": best_r["points"],
        # 役满不走番数——`score_hand` 那边 han 恒为 0、只给 `yakuman` 倍数
        # （和 `act._can_win` 里 `han > 0 or yakuman > 0` 是同一个坑）。
        # 单存一份，桶和排序都靠它区分「役满」和「无役」。
        "yakuman_r": best_r.get("yakuman", 0),
        "han_r_min": min(r["han"] for r in r_ron),
        "han_d": best_d["han"],
        "fu_d": best_d["fu"],
        "pts_d": best_d["points"],
        "yakuman_d": best_d.get("yakuman", 0),
        "han_d_tsumo": _best(d_tsumo)["han"],
        "has_yaku": best_d["han"] > 0 or best_d.get("yakuman", 0) > 0,
        "gain": best_r["points"] - best_d["points"],
        "others_riichi": sum(1 for v in state.riichi if v),
        "score": state.scores[me],
        "rank": rank_of(state.scores, me),
    }


# ── 一个 seed：跑一场，把探针挂上 ───────────────────────────────

def work(seed: int) -> dict:
    import mjbot.act as act_mod
    import mjbot.riichi as riichi
    import run_env

    # 这个探针量的是「`_riichi_ok` 的覆盖面」，不是新立直判据砍完之后还剩多少。
    # `act._on_self_draw` 里已经接了 `riichi.should_riichi`（默认关），这里钉成关，
    # 免得环境里设了 `MJ_RIICHI=1` 把样本悄悄改掉——两组数要能放在一起比。
    riichi.configure(enabled=False)

    rows: list[dict] = []
    bad = 0
    kinds: Counter = Counter()
    orig = act_mod._on_self_draw

    def spy(state):
        nonlocal bad
        r = orig(state)
        kinds[r.get("type")] += 1
        if r.get("type") == "reach":
            s = _sample(state, seed)
            if s is None:
                bad += 1
            else:
                rows.append(s)
        return r

    act_mod._on_self_draw = spy
    try:
        res = run_env.play_one(seed)
    finally:
        act_mod._on_self_draw = orig

    return {"seed": seed, "rows": rows, "bad": bad, "kinds": dict(kinds),
            "errors": len(res["errors"]), "steps": res["steps"]}


# ── 打印 ────────────────────────────────────────────────────────

def _q(vals, pct: float):
    """分位数。空列表返回 None——表里印成「—」，不要用 0 冒充。"""
    if not vals:
        return None
    s = sorted(vals)
    return s[min(len(s) - 1, int(len(s) * pct))]


def _pct(n: int, total: int) -> str:
    return f"{n / total:.0%}" if total else "—"


def _cell(v) -> str:
    return "—" if v is None else str(v)


def _dist(title: str, col: str, rows: list[dict], key: str, buckets) -> None:
    """一张分桶表。buckets 是 [(标签, 判据)]，互斥且覆盖全部。"""
    n = len(rows)
    print(f"\n**{title}**（样本 {n} 个）\n")
    print(f"| {col} | 样本 | 占比 |")
    print("|---|---|---|")
    for label, hit in buckets:
        c = sum(1 for r in rows if hit(r[key]))
        print(f"| {label} | {c} | {_pct(c, n)} |")


#: 分桶看样本量。少于这么多的一行，百分比只能当参考，不能下结论。
_MIN_N = 30

_TURN = (
    ("1–4 巡", lambda v: v <= 4),
    ("5–6 巡", lambda v: 5 <= v <= 6),
    ("7–8 巡", lambda v: 7 <= v <= 8),
    ("9–10 巡", lambda v: 9 <= v <= 10),
    ("11–12 巡", lambda v: 11 <= v <= 12),
    ("13–14 巡", lambda v: 13 <= v <= 14),
    ("15 巡以后", lambda v: v >= 15),
)

_KINDS = (
    ("1 种（单骑／边张／嵌张）", lambda v: v <= 1),
    ("2 种", lambda v: v == 2),
    ("3 种", lambda v: v == 3),
    ("4 种", lambda v: v == 4),
    ("5 种以上（多面听）", lambda v: v >= 5),
)

_HAN = (
    # 役满不按番算：`score_hand` 那边 han 是 0、只报 `yakuman` 倍数。立直至少
    # 1 番，所以「立直后 0 番」这一格只可能是役满，不会是「无役」。
    ("役满（不按番算）", lambda v: v <= 0),
    ("1 番", lambda v: v == 1),
    ("2 番", lambda v: v == 2),
    ("3 番", lambda v: v == 3),
    ("4 番", lambda v: v == 4),
    ("5 番（满贯）", lambda v: v == 5),
    ("6–7 番（跳满）", lambda v: 6 <= v <= 7),
    ("8 番以上（倍满～）", lambda v: v >= 8),
)

_REMAIN = (
    ("0–1 张", lambda v: v <= 1),
    ("2 张", lambda v: v == 2),
    ("3 张", lambda v: v == 3),
    ("4 张", lambda v: v == 4),
    ("5–6 张", lambda v: 5 <= v <= 6),
    ("7–9 张", lambda v: 7 <= v <= 9),
    ("10 张以上", lambda v: v >= 10),
)


def _good_rate(title: str, rows: list[dict], buckets) -> None:
    """按巡目分桶的好型率。每桶都带样本数——不带样本数的百分比没法看。

    样本 < `_MIN_N` 的桶在样本数后面标 ※：那一格是用来提醒「这行别下结论」的。
    """
    n = len(rows)
    g_all = sum(1 for r in rows if r["good"])
    print(f"\n**{title}**（样本 {n} 个，好型 {g_all} 个 = {_pct(g_all, n)}）\n")
    print("| 巡目 | 样本 | 好型 | 好型率 |")
    print("|---|---|---|---|")
    thin: list[str] = []
    for label, hit in buckets:
        grp = [r for r in rows if hit(r["turn"])]
        g = sum(1 for r in grp if r["good"])
        mark = " ※" if len(grp) < _MIN_N else ""
        if mark:
            thin.append(f"{label}（{len(grp)} 个）")
        print(f"| {label} | {len(grp)}{mark} | {g} | {_pct(g, len(grp))} |")
    if thin:
        print(f"\n※ 样本不到 {_MIN_N} 个，那一行的百分比别当结论：{'、'.join(thin)}")


def _shape_dist(title: str, rows: list[dict]) -> None:
    n = len(rows)
    print(f"\n**{title}**（样本 {n} 个）\n")
    print("| 形状 | 样本 | 占比 |")
    print("|---|---|---|")
    for s in _SHAPES:
        c = sum(1 for r in rows if r["shape"] == s)
        print(f"| {s} | {c} | {_pct(c, n)} |")


def _cross(rows: list[dict]) -> None:
    """好型里形状怎么分布，非好型里又怎么分布。两列各按自己的样本数算占比。"""
    good = [r for r in rows if r["good"]]
    bad = [r for r in rows if not r["good"]]
    print(f"\n**好型 / 非好型里的形状分布**"
          f"（好型 {len(good)} 个，非好型 {len(bad)} 个）\n")
    print("| 形状 | 好型 · 样本 | 占好型 | 非好型 · 样本 | 占非好型 |")
    print("|---|---|---|---|---|")
    for s in _SHAPES:
        a = sum(1 for r in good if r["shape"] == s)
        b = sum(1 for r in bad if r["shape"] == s)
        print(f"| {s} | {a} | {_pct(a, len(good))} | {b} | {_pct(b, len(bad))} |")


def _shape_detail(rows: list[dict]) -> None:
    """每种形状自己的分布：剩几张、几巡、暗听有没有役。

    好型率是个总量指标，看不出「窄听是怎么窄的」。这三张表拆开看：
    嵌张是「本来只能听 4 张」还是「本来能两面、被打光了」；单骑是不是集中
    在后半场；双碰有多少是碰牌没碰成。判据不同，修法也不同。
    """
    n = len(rows)

    print(f"\n**表三 · 各形状的剩余有效牌分布**（样本 {n} 个）\n")
    print("| 形状 | 样本 | 中位 | ≤2 张 | 3 张 | 4 张 | 5–6 张 | ≥7 张 |")
    print("|---|---|---|---|---|---|---|---|")
    for s in _SHAPES:
        g = [r for r in rows if r["shape"] == s]
        if not g:
            continue
        m = len(g)
        med = sorted(r["n_remain"] for r in g)[m // 2]

        def c(f, g=g):
            return sum(1 for r in g if f(r["n_remain"]))

        print(f"| {s} | {m} | {med} | {_pct(c(lambda v: v <= 2), m)} | "
              f"{_pct(c(lambda v: v == 3), m)} | {_pct(c(lambda v: v == 4), m)} | "
              f"{_pct(c(lambda v: 5 <= v <= 6), m)} | {_pct(c(lambda v: v >= 7), m)} |")

    print(f"\n**表三 · 各形状的巡目分布**（样本 {n} 个）\n")
    print("| 形状 | 样本 | 中位 | 1–6 巡 | 7–8 巡 | 9–10 巡 | 11 巡以后 |")
    print("|---|---|---|---|---|---|---|")
    for s in _SHAPES:
        g = [r for r in rows if r["shape"] == s]
        if not g:
            continue
        m = len(g)
        med = sorted(r["turn"] for r in g)[m // 2]

        def c(f, g=g):
            return sum(1 for r in g if f(r["turn"]))

        print(f"| {s} | {m} | {med} | {_pct(c(lambda v: v <= 6), m)} | "
              f"{_pct(c(lambda v: 7 <= v <= 8), m)} | "
              f"{_pct(c(lambda v: 9 <= v <= 10), m)} | "
              f"{_pct(c(lambda v: v >= 11), m)} |")

    print(f"\n**表三 · 各形状里「暗听有没有役」**（样本 {n} 个）\n")
    print("无役那一列 = 不立直就和不了，是被迫立的直。"
          "最后两列各自按本组的样本数算好型率。\n")
    print("| 形状 | 样本 | 有役（自主） | 无役（被迫） | 有役组好型率 | 无役组好型率 |")
    print("|---|---|---|---|---|---|")
    for s in _SHAPES:
        g = [r for r in rows if r["shape"] == s]
        if not g:
            continue
        yes = [r for r in g if r["has_yaku"]]
        no = [r for r in g if not r["has_yaku"]]
        print(f"| {s} | {len(g)} | {_pct(len(yes), len(g))} | {_pct(len(no), len(g))} | "
              f"{_pct(sum(1 for r in yes if r['good']), len(yes))} | "
              f"{_pct(sum(1 for r in no if r['good']), len(no))} |")


def _shape_waits(rows: list[dict]) -> None:
    """嵌张和单骑各自在等哪张牌。

    嵌张等 2 = 手里 `1_3`，等 8 = `7_9`，这两个贴着边，是全表最窄的；
    等 5（`4_6`）最值钱。单骑同理——吊 1/9 和吊 5 是两回事。
    分布偏哪边，直接说明「窄听是哪种窄」。
    """
    from collections import Counter

    want = ("嵌张", "单骑")
    cnt = {s: Counter() for s in want}
    tot = {s: 0 for s in want}
    for r in rows:
        s = r["shape"]
        if s not in want:
            continue
        for w in r["waits"]:
            cnt[s]["字牌" if w >= 27 else str(w % 9 + 1)] += 1
            tot[s] += 1

    print("\n**表四 · 嵌张和单骑在等哪张牌**"
          f"（嵌张 {tot['嵌张']} 张、单骑 {tot['单骑']} 张，"
          "一个样本可能不止一张牌）\n")
    print("| 等的牌 | 嵌张 | 单骑 |")
    print("|---|---|---|")
    for k in [str(i) for i in range(1, 10)] + ["字牌"]:
        a, b = cnt["嵌张"][k], cnt["单骑"][k]
        if a == 0 and b == 0:
            continue
        print(f"| {k} | {a} {_pct(a, tot['嵌张'])} | {b} {_pct(b, tot['单骑'])} |")


def _suspects(rows: list[dict]) -> None:
    """可疑样本：打点已经够了的、听得很窄的、加了番却不涨点的。"""
    n = len(rows)
    checks = (
        ("立直后已经 4 番以上", lambda r: r["yakuman_r"] or r["han_r"] >= 4),
        ("立直后已经 5 番以上（满贯）", lambda r: r["yakuman_r"] or r["han_r"] >= 5),
        ("听牌种类 ≤1（单骑／边张／嵌张）", lambda r: r["n_kinds"] <= 1),
        ("剩余有效牌 ≤2 张", lambda r: r["n_remain"] <= 2),
        ("剩余有效牌 ≤4 张", lambda r: r["n_remain"] <= 4),
        ("立直净增 0 点（+1 番不涨点）", lambda r: r["gain"] == 0),
        ("立直净增 ≤300 点", lambda r: r["gain"] <= 300),
        ("暗听无役（不立就只能自摸）", lambda r: not r["has_yaku"]),
        ("场上已有 1 家立直", lambda r: r["others_riichi"] == 1),
        ("场上已有 2 家立直", lambda r: r["others_riichi"] >= 2),
        ("巡目 ≥10（后半场）", lambda r: r["turn"] >= 10),
        ("剩余牌山 ≤20 张", lambda r: r["wall"] <= 20),
        ("最可疑：4 番以上 且 剩余 ≤4 张",
         lambda r: (r["yakuman_r"] or r["han_r"] >= 4) and r["n_remain"] <= 4),
    )
    print(f"\n**可疑样本**（样本 {n} 个；一行是一群样本，可重叠）\n")
    print("| 判据 | 样本 | 占比 |")
    print("|---|---|---|")
    for label, hit in checks:
        c = sum(1 for r in rows if hit(r))
        print(f"| {label} | {c} | {_pct(c, n)} |")


def _han_label(han: int, yakuman: int) -> str:
    """给人看的番数。役满单独说——它的 `han` 是 0，直接印会写成「0 番」。"""
    if yakuman:
        return "役满" if yakuman == 1 else f"{yakuman} 倍役满"
    return f"{han} 番"


def _examples(rows: list[dict], k: int = 5) -> None:
    """挑几个最可疑的排出来，好让人一眼看出「白立」长什么样。"""
    if not rows:
        return
    # 役满折成 13 番参与排序，不然它 han=0 会被排到最末尾
    order = sorted(rows, key=lambda r: (r["gain"],
                                        -(13 if r["yakuman_r"] else r["han_r"]),
                                        -r["n_remain"]))
    print(f"\n**最没赚头的 {min(k, len(order))} 个**（按「立直净增点」升序）\n")
    print("| seed | 局 | 巡目 | 听牌 | 形状 | 张数 | 好型 | 立直后 | 暗听 | 净增 | 场上立直 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in order[:k]:
        waits = " ".join(name_of(t) for t in r["waits"])
        # 连庄的局 bakaze/kyoku 都一样，带上本场才分得开
        kyoku = f"{r['bakaze']}{r['kyoku']}"
        if r["honba"]:
            kyoku += f"(本{r['honba']})"
        print(f"| {r['seed']} | {kyoku} | {r['turn']} | {waits} | {r['shape']} | "
              f"{r['n_remain']} | {'是' if r['good'] else '否'} | "
              f"{_han_label(r['han_r'], r['yakuman_r'])} {r['pts_r']} | "
              f"{_han_label(r['han_d'], r['yakuman_d'])} {r['pts_d']} | "
              f"{r['gain']:+d} | {r['others_riichi']} |")


def main() -> int:
    n, workers, seed_base, stride = _args(sys.argv[1:])
    seeds = [seed_base + i * stride for i in range(n)]
    print(f"{n} 场，{workers} 个进程，seed {seeds[0]}–{seeds[-1]}（步长 {stride}）……")

    t0 = time.perf_counter()
    rows: list[dict] = []
    kinds: Counter = Counter()
    bad = errors = 0
    bad_seeds: list[int] = []
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for part in ex.map(work, seeds):
            rows.extend(part["rows"])
            kinds.update(part["kinds"])
            bad += part["bad"]
            errors += part["errors"]
            if part["errors"]:
                bad_seeds.append(part["seed"])
    dt = time.perf_counter() - t0

    # 自摸决策分成三类：直接和了、开杠、以及真正要选一张打出去的。
    # 第三个才是「能不能立直」的分母——前两类根本走不到 `_riichi_ok`。
    n_hora = kinds.get("hora", 0)
    n_kan = sum(kinds.get(t, 0) for t in ("ankan", "kakan", "daiminkan"))
    n_draw = sum(kinds.values())
    n_discard = n_draw - n_hora - n_kan
    n_reach = len(rows) + bad

    print(f"{dt:.1f} 秒，{n_draw} 次自摸决策"
          f"（和了 {n_hora}／开杠 {n_kan}／要打牌 {n_discard}），"
          f"其中宣言立直 {n_reach} 次（占要打牌的 {_pct(n_reach, n_discard)}）")
    if bad:
        print(f"  **{bad} 次能立直却数不出听牌张**（结构异常，已排除）")
    if errors:
        print(f"  **{errors} 次桥接/决策错误**，这些场的数据可能被污染：seed {bad_seeds}")
    if not rows:
        print("\n没有样本。局数太少或者探针挂错了地方。")
        return 1

    # ── 总览：一眼看这手牌在什么位置 ──
    print(f"\n**总览**（样本 {len(rows)} 个，来自 {n} 场）\n")
    print("| 项 | 中位 | 最小 | 最大 |")
    print("|---|---|---|---|")
    for key, label in (
        ("turn", "巡目（自己第几次摸牌）"),
        ("wall", "剩余牌山"),
        ("n_kinds", "听牌种类数"),
        ("n_remain", "剩余有效牌"),
        ("dora", "宝牌张数（表宝 + 赤）"),
        ("han_r", "立直后番数（0 = 役满，不按番算）"),
        ("han_r_min", "听牌里最差那张的番数"),
        ("pts_r", "立直后点数"),
        ("han_d", "暗听番数（0 = 无役／役满）"),
        ("pts_d", "暗听点数"),
        ("han_d_tsumo", "暗听自摸番数（含门清自摸）"),
        ("gain", "立直净增点"),
        ("others_riichi", "场上立直家数"),
        ("score", "自己点数"),
        ("rank", "自己顺位"),
    ):
        vals = [r[key] for r in rows]
        print(f"| {label} | {_cell(_q(vals, .5))} | "
              f"{_cell(min(vals))} | {_cell(max(vals))} |")

    # ── 表一：能立点的分布 ──
    _dist("表一 · 按巡目", "巡目", rows, "turn", _TURN)
    _dist("表一 · 按听牌种类数", "听牌种类", rows, "n_kinds", _KINDS)
    _dist("表一 · 按立直后番数", "立直后番数", rows, "han_r", _HAN)
    _dist("表一 · 按剩余有效牌", "剩余有效牌", rows, "n_remain", _REMAIN)

    # ── 表二：好型率、形状 ──
    _good_rate("表二 · 按巡目的好型率", rows, _TURN)
    _shape_dist("表二 · 听牌形状分布", rows)
    _cross(rows)
    print("\n（真人参照（`probe_human_riichi.py 1000`，5,008 个立直点）：好型率 "
          "**58.0%**，9–10 巡 59.0%；形状 两面 62.4% / 嵌张 16.8% / 双碰 10.9% / "
          "单骑 5.3% / 边张 4.6%。**旧文档写的「9 巡 65~70%」是错的**，那是没实测过的"
          "估算值。）")

    # ── 表三：把每种形状拆开看 ──
    _shape_detail(rows)
    _shape_waits(rows)

    # ── 表四：可疑样本 ──
    _suspects(rows)
    _examples(rows)
    return 0


def _args(argv: list[str]) -> tuple[int, int, int, int]:
    """局数 / 进程数 / seed 起点 / 步长。位置参数的数字是局数，其余按开关走。

    步长不是随手的数，见模块开头那节：引擎的牌山按 `seed + 局序` 取，
    连着取号的两场共用大半牌山。
    """
    n = 400
    workers = min(8, os.cpu_count() or 1)
    seed_base = 12000
    stride = 16
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-w", "--workers") and i + 1 < len(argv):
            workers = max(1, int(argv[i + 1]))
            i += 2
            continue
        if a in ("-b", "--seed-base") and i + 1 < len(argv):
            seed_base = int(argv[i + 1])
            i += 2
            continue
        if a in ("-s", "--stride") and i + 1 < len(argv):
            stride = max(1, int(argv[i + 1]))
            i += 2
            continue
        if a.isdigit():
            n = int(a)
        i += 1
    return n, workers, seed_base, stride


if __name__ == "__main__":
    sys.exit(main())
