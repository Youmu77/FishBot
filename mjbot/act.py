"""把「我要做什么」翻成 mjai 的动作对象。

决策点只由**这一批的最后一个事件**决定（工程文档 2.4）：

    start_game                   → none
    tsumo 且是我                 → 自摸 / 立直 / 打牌
    dahai 且不是我               → 荣和 / 鸣牌 / none
    reach_accepted               → 打出宣言牌

**一条总原则：除了规则本身，其他都是权重，不是规则。**

规则书管的东西是硬的，写成布尔——手牌张数、役的成立、立直的门清条件、
立直后不能加杠、暗杠前后听牌不能变。这些判错就是 chombo 或者非法动作，
没有商量的余地。

其余全是权重：杠值不值、鸣不鸣、打哪张、什么时候立。它们写成
「几项乘各自的系数、加起来、比零线」，而不是串联的 if。区别在于：
加权和的每一项都能被别的项抵消，改一个数就能换结论；串联的 if 改不动，
只能推倒重写。

还有两处没改过来——`_try_meld` 里「已经听牌就别鸣」和「向听要降」，
现在是布尔，属于 0.2 的权宜，等真的估值函数接进来一起收。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace

from . import (meld, meta, planner, potential, riichi, scope, style,
               value, winrate)
from .feat import discard_options, extract, opp_views, wall_left
from .meld import MeldContext, MeldValue, should_meld
from .potential import (dora_types, open_yaku_progress, yaku_parts,
                        yaku_value)
from .rule import (DEFAULT_WEIGHTS, Weights, choose_dahai, choose_option,
                   effective_tiles, current as current_weights)
from .score import hand_points, kan_fu_delta
from .shape import is_win, shanten, winning_tiles
from .tiles import (RED_NAME_BY_ID, Z_START, counts_of, dora_from, name_of,
                    ids_of, to_id)
from .yaku import score_hand

# 鸣牌和荣和都还没有役种判定兜底，混在一局里出了岔子分不清是「无役」还是
# 「代码错」。先分开验：
#     MJ_NO_MELD=1   这一轮不鸣牌，只测荣和
#     MJ_NO_RON=1    这一轮不荣和，只测鸣牌
# 等 0.3 有役种判定了，两个开关一起打开做混合测试。
_ENABLE_MELD = os.environ.get("MJ_NO_MELD") != "1"
_ENABLE_RON = os.environ.get("MJ_NO_RON") != "1"

# 这三种鸣完都要再打一张。暗杠和加杠不在里面——那是自己回合做的事，
# host 会接着发 dora 和 tsumo，等的是摸牌后的决策，不是一声闷响。
_MELD_REPLY = ("pon", "chi", "daiminkan")


# ── 混全带 / 纯全带的两个入参（口径同 `feat.discard_options` 的 2026-12-16 修） ──
def _chanta_dora_of(state):
    """开局第一张表宝的牌种（`yaku_parts` 的 `chanta_dora`）。"""
    return dora_from(state.dora_markers[0]) if state.dora_markers else None


def _hand_red_kinds_in(state, hand_counts):
    """这份手牌区（34 格 counts）里仍含赤五的种类集合。

    口径同 `feat.discard_options` 的 `_red_after`：`state.hand_red_kinds` 只记
    手牌区哪些种类含赤；某份假设手牌区里这个种类一张不剩（打掉唯一那张、或
    整组被鸣走）时，它就不在这份区域里了。
    """
    reds = getattr(state, "hand_red_kinds", None) or ()
    return {t for t in reds if hand_counts[t] > 0}


# ------------------------------------------------------------------ 动作入口：一批事件进来，看最后一个决定做什么
def decide(state, events) -> dict:
    last = events[-1]
    kind = last["type"]

    if kind == "start_game":
        return {"type": "none"}

    if kind == "tsumo" and last["actor"] == state.me:
        return _on_self_draw(state)

    if kind == "dahai" and last["actor"] != state.me:
        return _on_opponent_discard(state, last)

    # 抢杠：别人加杠的牌正好是自己的听牌张。**引擎会把这张当成「可和的牌」
    # 问一遍**（实测 `decide` 收得到 `kakan`），但 `last` 是 `kakan` 不是
    # `dahai`、`_MELD_REPLY` 里也没有它——不接就会掉到末尾那个
    # `return {"type": "none"}`：**无条件见逃**，而且**不记账**。
    #
    # 见逃本身是合法选择（`_demand_short` 会主动选择放过搏大的），真正的坑是
    # 不记账：引擎按规则把「抢杠见逃」记成**同巡振听**，bot 这边 `furiten_turn`
    # 还是 False，同一巡后面再有人打出同一张听牌张时照样报荣和，host 按振听
    # 拒收。种子 40078015996776 就是这么炸的（座 2 听 2s/5s、放过别人加杠的
    # 5s，上家再打 2s 时报了荣和）。见开发记录 0.9.118。
    if kind == "kakan" and last["actor"] != state.me:
        return _on_chan_kan(state, last)

    # 立直的第二段。宣言那一批回的是 reach，host 广播 reach_accepted 之后
    # 才轮到打那张宣言牌。这一批要是回了 none，就是「该打牌没打」，chombo。
    if kind == "reach_accepted" and last["actor"] == state.me:
        return _on_reach_accepted(state)

    # 鸣牌的第二段，和立直同构：先回 pon/chi/daiminkan，host 广播之后
    # 再回打哪张。区别是这里**要重算**——手牌已经变了。
    if kind in _MELD_REPLY and last["actor"] == state.me:
        return _on_my_meld(state)

    return {"type": "none"}


# ------------------------------------------------------------------ 自己的回合：自摸 / 鸣完打牌 / 立直宣言后的收尾
def _on_self_draw(state) -> dict:
    counts = state.my_counts()
    if is_win(counts, state.need) and state.drawn is not None:
        r = _score_win(state, state.drawn, True)
        #: **自摸也要判门槛（2026-12-09）。** 只在最后一局、且这一手连最近一档
        #: 都追不上时才放过——放过不是流局，是打掉摸到的那张继续听牌。
        #: 用户点破了它的定位：「到听牌的时候才知道这手不够大，已经来不及了」，
        #: 所以这里是**兜底**，真正该早判的地方在打牌层（见 `_GOAL_HEAVY_*`）。
        if (_can_win(r)
                and not _demand_short(planner.from_state(state), r,
                                      None, True, han=r.get("han", 0))):
            return {"type": "hora", "actor": state.me, "target": state.me}

    kan = _kan_option(state)
    if kan is not None:
        return kan

    tile, is_red, f = _pick_discard_ex(state)

    #: **立直之后只有摸切这一条路**（2026-12-09 实测确认，见
    #: `tools/check/probe_riichi_dahai.py`）。
    #:
    #: 探针跑了 40 个种子、1386 个「自己已立直且刚摸牌」的时刻，按这一批的
    #: 事件类型分组：`tsumo` 那 1058 个时刻，`legal` **全部只有摸到的那一张**；
    #: 多牌种的 129 个**全部**出现在 `reach_accepted` 那一批——那是打宣言牌，
    #: 本来就该自由选（选一张打出后听牌）。
    #:
    #: 所以「不改变和牌张就能打别的」是错的：引擎在立直后的每一巡都不给第二个
    #: 选项。不改的话，凡 `_pick_discard_ex` 选了非摸切的那一巡就会 map 失败、
    #: 被引擎代打（种子 1024945 那次就是这一类，只不过它落在宣言批上）。
    #:
    #: 放到 `_pick_discard_ex` **之后**覆盖，而不是提前返回：既有的「打哪张」
    #: 日志仍然留着，事后能看出原本想打哪张、被判成摸切的是哪张。
    if state.riichi[state.me or 0] and state.drawn is not None:
        tile, is_red = state.drawn, state.drawn_red

    # 能立就立，除了 `riichi` 那两条（跳满以上的有役听牌 / 数牌死听）。
    # 那一层默认关着；关着时 `_open_han` 一次都不算（条件表达式是惰性的），
    # 行为和没接时完全一样。
    if _riichi_ok(state, tile):
        han_open, fu_open = (_open_score(state, tile)
                             if riichi.current().enabled else (0, 0))
        # 场况也要进立直判据（2026-12-09）：「激进度越高越该立直」靠 `bias`
        # 落地，它折的是立直棒那 1000 点的机会成本。用 `Plan.riichi_bias`
        # 而不是 `plan.points`——后者是「想做大牌」，前者才是「此刻该不该立」。
        _plan = planner.from_state(state)
        _bias = planner._gain(_plan.riichi_bias, _plan.gain_riichi)
        #: **打点分档**（2026-12-10，用户要的「aggr 高时大牌更该立、小牌更该拒」）：
        #: `aggr` 偏离 1 时按暗听打点把门槛倾斜。`tier_strength = 0`（默认）恒等，
        #: 所以这一行不改变任何现行行为。见 `planner.tier_bias`。
        #:
        #: `_dora` 只对无役手牌有用：那类牌没有暗听打点，`tier_bias` 用
        #: 「立直后 1 番 + 宝牌张数」当打点（无役 0 宝 = 小牌、无役 5 宝 = 跳满）。
        _dora = (_dora_count(state, state.me or 0)
                 if riichi.current().enabled else 0)
        _bias = planner.tier_bias(_bias, _plan.aggr, han_open, fu_open,
                                  (state.me or 0) == state.oya,
                                  _plan.tier_strength, _dora)
        ok = riichi.should_riichi(state, tile, han_open, fu_open, bias=_bias,
                                  dora=_dora)
        # 门槛：最后一局、立直也翻不了盘 → 不立直，省下 1000 点立直棒。
        # **整条挂在 `riichi.current().enabled` 上**：那个开关关着时
        # `han_open` 恒为 0，拿去比 `target_han` 会永远「不够」，等于在所有
        # 不开立直判据的档位里把立直全禁了（`off` 档会当场变味）。
        if ok and riichi.current().enabled and _riichi_short(
                _plan, _ura_kinds(state, tile), han_open,
                fu_open, (state.me or 0) == state.oya):
            ok = False
        if ok:
            state.riichi_tile = tile
            # 宣言牌也要记住是不是赤，`reach_accepted` 之后要打出去
            state.riichi_tile_red = is_red
            return {"type": "reach", "actor": state.me}

    # 摸切判定要落到具体那一张：种类相同还得「赤不赤」也对上，
    # 否则手里同时有 5m 和赤 5m 时两张都会被算成摸切
    tsumogiri = (state.drawn is not None
                 and tile == state.drawn
                 and is_red == state.drawn_red)

    return meta.attach(
        {
            "type": "dahai",
            "actor": state.me,
            "pai": _pai_name(tile, is_red),
            "tsumogiri": tsumogiri,
        },
        features=f, chosen=tile,
    )


def _on_my_meld(state) -> dict:
    """鸣完之后打一张。手牌已经由 state.apply 更新过了。

    **优先用 `pending_discard`**——那是 `_try_meld` 判「值不值得鸣」的时候一并
    定下的那张，`d_speed` 和有效牌都是按它算出来的。这里再挑一次的话两处判据
    不同，估的和打的就不是同一张了。暗杠/加杠不走 `_try_meld`，没有这个值，
    退回现挑。

    **这一手要避开食替**——刚鸣的牌和打出的牌能再凑一组面子的话，引擎会直接
    判非法（`legal` 里根本不列那张）。约束只管这一手，之后打同样的牌没事。
    """
    me = state.me or 0
    banned = meld.forbidden_after(state.melds[me][-1]) if state.melds[me] else set()

    tile = state.pending_discard
    state.pending_discard = None
    if tile is not None and tile not in banned and tile in state.hand:
        # 手里有赤五就按赤打——`pending_discard` 只记种类，分不出是哪一张。
        # **必须查 `hand_red_kinds`**：`red_kinds` 含副露区，吃过赤五之后它会一直
        # 留着那个种类，于是把普通五当赤打出去（2026-12-12 线上崩在这一点，0.9.214）。
        return {"type": "dahai", "actor": state.me,
                "pai": _pai_name(tile, tile in state.hand_red_kinds),
                "tsumogiri": False}    # 没摸牌，这张一定是手里的

    tile, is_red, f = _pick_discard_ex(state, banned=banned)
    return meta.attach(
        {"type": "dahai", "actor": state.me, "pai": _pai_name(tile, is_red),
         "tsumogiri": False},          # 没摸牌，这张一定是手里的
        features=f, chosen=tile,
    )


def _on_reach_accepted(state) -> dict:
    """host 确认了立直，把宣言时定下的那张打出去。

    不重算：宣言到打牌之间跨了一批，局面可能已经变了（比如别人鸣牌），
    重算出来的牌未必还听牌。宣言那一刻定下的才算数。
    """
    tile = state.riichi_tile
    if tile is None:
        # 不该发生：没宣言过却收到 reach_accepted
        return {"type": "none"}
    # 记下打完宣言牌之后听什么。立直之后暗杠要求「听牌不变」，
    # 判那一条要拿这个当对照——晚一步算的话手牌已经被杠改了。
    counts = state.my_counts()
    counts[tile] -= 1
    state.riichi_waits = set(winning_tiles(counts, state.need))
    return {
        "type": "dahai",
        "actor": state.me,
        "pai": _pai_name(tile, state.riichi_tile_red),
        # 宣言牌是不是摸切：种类对上了还得「赤不赤」也对上
        "tsumogiri": (state.drawn is not None
                      and tile == state.drawn
                      and state.riichi_tile_red == state.drawn_red),
    }


# ------------------------------------------------------------------ 别人的回合：荣和优先，其次鸣牌
def _on_chan_kan(state, last) -> dict:
    """抢杠：别人加杠的牌正好是自己的听牌张。

    判据和 `_on_opponent_discard` 的荣和段完全同构，只有三处不同：

    1. 「和牌张」来自 `kakan` 事件的 `pai`（`consumed` 是已经碰出去的三张）；
    2. `target` 是**加杠者**，不是打牌者；
    3. 要传 `chankan=True` 进去算番，否则抢杠那 1 番漏掉。

    **见逃必须 `mark_passed()`。** 这是本函数存在的核心理由：引擎把「抢杠
    见逃」记成同巡振听，bot 不记账就会在同一巡里反过来报一个 host 必拒的荣和
    （见 `decide` 里那个分支的注释）。见逃本身是合法的——`_demand_short` 在
    「最后一局追不上」时会主动放过搏大的。
    """
    tile = to_id(last["pai"])
    target = last["actor"]
    counts = state.my_counts()
    counts[tile] += 1
    if is_win(counts, state.need):
        r = _score_win(state, tile, False, flags={"chankan": True})
        if (not _furiten(state, exclude=tile) and _can_win(r)
                and not _demand_short(planner.from_state(state), r, target,
                                      False, han=r.get("han", 0))):
            return {"type": "hora", "actor": state.me, "target": target}
        state.mark_passed()
    return {"type": "none"}


def _on_opponent_discard(state, last) -> dict:
    """别人打出一张牌，这一批要回一个五选一：荣和 / 碰 / 吃 / 大明杠 / 过。"""
    tile = to_id(last["pai"])
    if tile is None:
        return {"type": "none"}
    target = last["actor"]

    # 一、荣和。和了型成立还不够，得有役——无役报和 host 直接判非法。
    if _ENABLE_RON:
        counts = state.my_counts()
        counts[tile] += 1
        if is_win(counts, state.need):
            # 形式和牌型成立，这张就是「和牌张」。**能不能报是另一回事**：
            # 振听或者无役都得放过，而「放过」本身要记账——同巡之内剩下的
            # 和牌张也一起锁住。判据只看形式，不看 `_can_win`，见 `mark_passed`。
            #
            # 第三道是**门槛见逃**：最后一局、这一手追不上要追的人，就放过搏大的
            # （`_demand_short`）。`planner.from_state` 放在 `and` 最后，只有前两道
            # 都过了才去算它。
            #
            # **见逃之后照样可以吃碰**（2026-12-10 更正）。这里不 return，
            # 让下面那条鸣牌路径继续走——「放弃这一张再去鸣」是允许的。
            # 唯一不能鸣的是**海底牌**，那道闸在 `_meld_prepare` 里
            # （`wall_left(state) <= 0`），不该混进这里判断。
            r = _score_win(state, tile, False)
            if (not _furiten(state, exclude=tile) and _can_win(r)
                    and not _demand_short(planner.from_state(state), r,
                                          target, False, han=r.get("han", 0))):
                return {"type": "hora", "actor": state.me, "target": target}
            state.mark_passed()

    # 二、鸣牌
    if _ENABLE_MELD:
        act = _try_meld(state, tile, target)
        if act is not None:
            return act

    return {"type": "none"}


# ------------------------------------------------------------------ 打哪张
def _pai_name(tile: int, is_red: bool) -> str:
    """打出去的牌的写法。**赤五要写成 `5mr`。**

    种类 id 里赤五和普通五是同一个数，写成 `"5m"` host 不知道该打哪一张，
    只能自己猜。要打赤的就明说。
    """
    return RED_NAME_BY_ID[tile] if is_red else name_of(tile)


def _with_red(tile: int, n: int, has_red: bool) -> list[str]:
    """`n` 张同种的牌名，其中有赤的时候标出来。

    **为什么副露的 `consumed` 也必须标。** 一张五一共只有 4 张，其中 1 张是赤：
    手里攥着四张五去暗杠，`consumed` 写成 `["5m"] * 4` 就是在说「我有四张
    普通五」——而那四张里必然有一张 `5mr`。严格一点的 host 会按牌名扣牌，
    扣不出来就是非法动作；宽容的 host 会把它当普通五吞掉，赤就静默消失。
    两种情况都不该发生。

    调用点必须自己判断 **`n` 张是否真的把手里这个种类拿光了**——拿光时
    赤必然在里面；还有剩的时候不知道动的是哪张，宁可不标（手里剩下的
    普通五一定够 `n` 张，写法照样合法）。
    """
    red_name = RED_NAME_BY_ID.get(tile)
    if not has_red or not red_name or n <= 0:
        return [name_of(tile)] * max(0, n)
    return [red_name] + [name_of(tile)] * (n - 1)


#: 打牌层「和率」那一项权重的**出厂值**。真值在 `WinRateConfig.discard_w`
#: （2026-12-10 提成配置字段，见 0.9.139），这里只留给文档和测试当锚点。
#:
#: 8.0 的来历是**对齐旧口径**、不是拟合：`prob` 对 `eff` 是 0.5 次幂，1 向听
#: 12→8 枚的 ΔP ≈ 0.068，× 8 = 0.54 分；旧 `eff` 是 0.132 × 4 张 = 0.53 分。
WINRATE_DISCARD_W = 8.0


def _speed_weights(w: Weights, plan=None) -> Weights:
    """把打牌层的「速度」那一维从有效牌枚数换成和率，并**接上 planner 的速度调节**。

    `winrate.discard` 开着时：`eff` 置 0、`winrate` 给 `cfg.discard_w`。两者问的是
    同一件事（这手牌离和牌多近），叠着算等于把速度记两遍。

    ## `eff` 恒置 0（2026-12-12 23:5x）

    `_plan_weights` 里改的 `eff` 也会被这一步清零——那正是它长期不生效的原因。
    `eff` 的最终值只在本函数里定，别处不要碰。

    **为什么不让它活**：两批 group 4（各 600 种子）测过「`eff` 从 0 到 0.132」和
    「`plan.speed` 在 `eff` 上调节」。行为确实变了（立直 +1.3 点、副露 −1.6 点，
    同一配置两次独立跑一致到 0.1 点），但顺位/奖励 **|t| 全部 < 0.7**，方向还一致
    偏负。打牌层的权重只在候选打分接近时才起作用，那些位置本来收益中性——
    `discard_w`（6~12）、`value`（1.0~1.7）都是同一结论，唯一例外是
    `safety × danger`（`danger` 有外部依据）。

    ## `plan.speed` 只走 `winrate`，而这条腿很扁

    `gain = _gain(plan.speed, plan.gain_dahai)`，`winrate = discard_w × gain`。

    **它只改掉 0.18% 的打牌决策**（30 场 / 3,325 个决策点）。原因是承载物：
    `winrate × win_p` 加权后候选间极差只有 **0.327 分**，而 `safety` 是 0.857 分、
    `kind` 0.689 分。`win_p = 表值 × (eff/typ)**0.66` 对 `eff` 是次线性，而同一
    决策点内候选的向听、巡目全相同，所以这一项天然「平」。要让它有力，得从
    `PlanConfig.speed_at` 的端点跨度下手，不是 `gain_dahai`。

    顺带记一笔症状（为什么这条线一直在查）：`potential_clamp` 把立直率从 29.7%
    压到 23.0%，和了率掉 0.4 点、放铳率反而涨 0.4 点，顺位/奖励全无变化
    （三组 group 4，600 种子）。

    **默认是开着的**（`WinRateConfig.discard = True`，2026-12-12 11:3x 用户定），
    所以默认基线下这个函数**会**把 `eff` 清零、换成 `discard_w = 8.0`。
    那个开关在 00:4x 到 11:3x 之间短暂改过默认关，`WinRateConfig.discard` 的注释
    里记着两批相反的实测——**读旧数字之前先确认它是哪一段的**。

    **`Weights.eff` 被清零的唯一原因就是这里**（别处没人动 `eff`）。要让 `eff`
    生效就显式 `MJ_WINRATE_DISCARD=0`；想调「打牌层的和率权重」则调 `discard_w`。

    **没放进 `_plan_weights`**：那个函数有一份契约——planner 关着、style 也关着
    时逐位返回 `DEFAULT_WEIGHTS`，「接线本身不改变行为」是它能当对照的前提
    （`test_style` / `test_planner` 各有一条钉着）。和率这一层是**真的改了口径**，
    不是接线，所以单独一步、只在这里套。

    显式传进来的 `weights` 不走这里——A/B 和测试要能钉住一份原样的权重。
    `plan is None` 时退化成「不调」（`gain = 1.0`、`eff = 0`），和 2026-12-12
    之前逐位相同。
    """
    cfg = winrate.current()
    if not cfg.enabled or not cfg.discard or w.winrate:
        return w
    gain = 1.0
    if plan is not None and cfg.speed_from_plan:
        gain = planner._gain(plan.speed, plan.gain_dahai)
    #: **`eff` 恒置 0（2026-12-12 23:5x 退回）。** 曾经在这里按 `plan.speed` 和
    #: `_GOAL_HEAVY_EFF` 恢复一小截，两批 group 4（各 600 种子）测下来：
    #: `eff` 项从 0 变 0.132 会让立直 +1.3 点、副露 −1.6 点，但顺位/奖励
    #: **|t| 全部 < 0.7**，方向还一致偏负（4 个配对差全同向）。
    #:
    #: 原因不是承载物不够，是**打牌层的权重只在候选打分接近时才起作用**，
    #: 而那些位置本来就收益中性。同一结论在 `discard_w`（6~12）、`value`
    #: （1.0~1.7）上都出现过；唯一例外是 `safety × danger`——`danger` 有外部依据。
    #:
    #: 要重新试这条腿：把下面第三个位置改成 `w.eff * gain` 即可，其余不用动。
    return replace(w, eff=0.0, winrate=cfg.discard_w * gain)


#: 最近一档**直击那家要收多少点**，才算「小牌救不了场」。只在最后一局看。
#:
#: 用点数而不是番数：`goals` 本来就是点数条件（`ron_pass = gap/2`），拿番数说得
#: 先做一遍 `min_han` 换算，等于把一个已经算准的数再糊一层。8000 是满贯——
#: 低于它的和牌（1000~3900）只是小牌，救不了场。
_GOAL_HEAVY_PTS = 8000

#: 那种局面下打牌的调法：把宝牌和赤抬起来——它们是打点的源头。
#:
#: **`_GOAL_HEAVY_EFF`（0.7，进张压一档）2026-12-12 23:5x 删掉了。** 它在
#: `_plan_weights` 里改 `eff`，而 `_speed_weights` 无条件把 `eff` 清零——从加进来
#: 那天起就没生效过（`eff` 复位那条腿实测无收益，见 `_speed_weights`）。剩下这两项
#: 在 `_plan_weights` 里，一直是活的。
_GOAL_HEAVY_DORA = 1.5
_GOAL_HEAVY_RED = 1.5

#: 二三位往「做大」推的力度。**不是 0**：2026-12-09 用户指出「二位三位的打牌
#: 权重还是需要推的，但是力度低一些」——不推等于干等被后面挤下去，但保位本身
#: 比冲名次要紧。三位给 0.8、二位给 0.5：名次越靠后越输不起。
_GOAL_PUSH_THIRD = 0.8
_GOAL_PUSH_SECOND = 0.5


def _goal_push(plan) -> float:
    """打牌层往「做大」推多大力度。``0`` = 不推。

    四位 ``1.0``（小牌救不了场，全力做）、三位 ``0.8``、二位 ``0.5``（要推，
    但保位优先）、已经第一 / 不是最后一局 / 没有门槛 → ``0``。

    `goals[0].place` 是最近可达档：四位 3、三位 2、二位 1、一位没有 `goals`。
    """
    if not plan.hard or not plan.goals:
        return 0.0
    place = plan.goals[0].place
    if place >= 3:
        return 1.0
    if place == 2:
        return _GOAL_PUSH_THIRD
    return _GOAL_PUSH_SECOND

#: 鸣牌时「能升几个身位」每升一位给打点那一维加多少成。
#: → 已迁进 MeldConfig.goal_up_bonus（2026-12-16）。

#: 见逃时「再等一手」能白拿几番。立直 +1 番，这是最后一局里最便宜的一次加番。
_WAIT_HAN_UP = 1


#: 保位风险的「危险线」：对手一局平均能追回多少点。
#:
#: **不是满贯 8000**——那是「一局和出大牌」的量，拿它当每局速度会把中局全体判成
#: 安全。4000 大约是「一局能稳定追回」的水平（2 番 30 符 ≈ 2000、满贯 8000 各占
#: 一头，取中间）。乘上剩余局数就是对手理论上还能追回的最大量。
_HOLD_THREAT_PTS = 4000

#: 风险到这个数以上就**不再挑牌**：有和就和，保位比做大要紧。
#:
#: 0.5 = 「对手一局平均水平就能追掉现在余量的一半」。早一点停止挑牌，代价只是
#: 少做大一次；晚一步就是掉位——那要赔 `plan.hold` 那一整笔点数。
_HOLD_DANGER = 0.5


def _hold_risk(plan) -> float:
    """保住**当前名次**的风险，``0`` = 稳，``1`` = 随时被追平。

    三个数一起看：手里领先身后那家多少点（``plan.hold_gap``）、还剩几局
    （``plan.left``）、守的这个名次值多少（``plan.hold``）。对手在剩余局数里能追回
    的量按 ``_HOLD_THREAT_PTS * left`` 估——留的局数越多，同样余量越不安全。

    ``plan.hold <= 0``（四位，或 planner 关着）直接返回 0：没有可守的名次，
    下游「保位危险就不挑牌」的分支自然不生效，接线和没接一样。

    **为什么不用 `goals`**：`goals` 判的是「够不够追上上一名」，保位判的是
    「会不会被下一名追上」。两个方向、两家不同的人，用一套数会互相盖住。
    """
    if plan.hold <= 0:
        return 0.0
    need = _HOLD_THREAT_PTS * max(1, plan.left)
    return max(0.0, min(1.0, 1.0 - plan.hold_gap / need))


def _plan_weights(plan, state=None) -> Weights:
    """planner 的三维权重 + 风格补丁 → 打牌用的 `Weights`。

    **planner 在这里只动 `safety` 一项。** 速度这一维的最终值在 `_speed_weights`
    里定——本函数乘上去的 `eff` 会被那一步清零吞掉，所以不在这儿改。

    `eff` 只缩放「有效牌枚数」那一项，放大它**并不等价于**缩小 `safety`——
    `tsumogiri` / `dora` / `red` / `kind` 的相对权重会跟着一起变，那是另一套标定，
    不该让 aggr 顺手改掉。速度留给 `meld`，它有一份自己的 `speed_weight`。
    `points` 同理——打牌这一步没有「打点」这一项。

    **风格只动 `kind` / `suit`。** 那是「这一局打算做什么役」，和场况不是一个维度：
    场况会说「该凶一点」，风格会说「这一手先打幺九」。两处都只改自己那几格。

    `planner` 关着、`style` 也关着时，算出来和 `DEFAULT_WEIGHTS` 逐位相同，所以
    接线本身不改变行为（能拿它做对照的前提）。

    **别把 `safety_at` 某一端配成 0。** 在 `choose_option` 里 `Weights.safety == 0`
    是个**开关**，不是「不管安全」——它会退回「闸门硬砍池子」的老玩法，和「更凶」
    正好相反（`is_pure_eff()` 也拿它当条件）。真要「不管安全」，得给它一个很小的数。
    """
    #: 安全那一维：aggr 高（该凶）就少看危险，低就多看。
    #:
    #: **速度这一维 2026-12-09 才接上打牌。** 打牌这一步的「快」是 `eff`（打完之后
    #: 还剩多少进张），方向和鸣牌一致：aggr 高时 `plan.speed < 1`，进张让位给
    #: `kind`（宝牌、幺九那些打点源头）。早先只调 `safety`，于是「该凶」在打牌层
    #: 只等于「更不怕危险」——风险降了、收益侧没跟上，纯多放铳。
    #: **基座是 `rule.current()`，不是 `DEFAULT_WEIGHTS`。** 后者是出厂值，
    #: 座位级 `configure` 改的是前者——2v2 / 扫参就靠这一句才能一桌四个席位用
    #: 四份权重（2026-12-10 18:5x）。不传时 `current()` 就是 `DEFAULT_WEIGHTS`，
    #: 所以「接线的这一句本身不改变行为」那条契约仍然成立。
    _base = current_weights()
    #: **`eff` 不在这里改。** `_speed_weights` 会把它清零，乘上去等于白做——
    #: `plan.speed` 的乘法和下面 `_GOAL_HEAVY_EFF` 的压档都踩过这个坑。
    #: `eff` 的最终值在 `_speed_weights` 里定（清零之后按需恢复），见那里。
    w = replace(_base,
                safety=_base.safety * planner._gain(plan.safety,
                                                    plan.gain_dahai))
    #: **`goals` 的点数门槛落到打牌上（2026-12-09）。** 最后一局、最近一档
    #: 直击那家就要 `_GOAL_HEAVY_PTS` 以上时，小牌救不了场：进张再压一档，
    #: 宝牌和赤抬起来。这条和 `plan.speed` 不重复——speed 说「该凶就慢一点」，
    #: 这里说「慢下来的资源投到哪」，投的是打点源头，不是安全牌。
    #:
    #: 门槛读的是 `ron_pass`（直击那家要收多少），不是 `ron_other`：直击有 ×2
    #: 效果，是三条路里最省力的那条，「最少要做多大」看它就够。
    #:
    #: 2026-12-09 改成分级力度：四位全力、三位 0.8、二位 0.5（`_goal_push`）。
    _push = _goal_push(plan)
    if _push > 0 and plan.goals[0].ron_pass >= _GOAL_HEAVY_PTS:
        _dora_mul = 1.0 + (_GOAL_HEAVY_DORA - 1.0) * _push
        w = replace(w,
                    dora=tuple(v * _dora_mul for v in w.dora),
                    red=w.red * (1.0 + (_GOAL_HEAVY_RED - 1.0) * _push))
    # `value` 那一层开着就把打分权重也打开——两个开关是配对的：`value.enabled`
    # 决定要不要算，`Weights.value` 决定算出来的数进不进评分。只开一个等于白算。
    #
    # **权重不能太小。** `value` 折成「分」之后是 5~8（`hand_value` 的单位是点，
    # 除以 1000），而 `effective` 在两向听时是十几二十张——权重 1.0 以下的话
    # `eff` 项把 value 压死，测出来好型率只从 27.7% 动到 30%。
    #
    # **2026-12-11：3.0 → 1.4。** 概率侧换成 `riichi` 的 15 档权重 + `winrate.prob`
    # 之后，`hand_value` 的量级变成旧的 3~4 倍（听牌时 5,500~7,900 点，旧口径
    # 约 1,800），3.0 相当于把 value 项放大到 21 分以上，把 `safety`（最大约 6）
    # 和 `tsumogiri`（1.1）全压死：150 场奖励从 +5.63 掉到 −0.85。
    #
    # 1.4 的依据是配对扫参（`quad_scan --n 1600 --spread`，8 个点 1.0~1.7，
    # 每配置 800 座位场、四座位轮换）：**战绩层 8 组全部 |t| < 2，分不开**；
    # 技术指标（和率 20.0~20.4%、铳率 13.2~13.7%、立直率 26.4~27.9%、满1
    # 19.3~20.7%）**全部无趋势**。原因是这一区间 value 项（8~13 分）始终压制
    # 其他所有项，缩放它只改数值大小、不改排序——**平台**。拐点在两头：低于
    # ~0.6 时它和 `safety` 同量级，高于 ~2.0 时把 `safety` 压死（3.0 那档
    # 放铳升到 13.8%）。
    #
    # **平台内取哪个点不影响结论**：1.0~1.7 八点的顺位在 2.470~2.520、奖励在
    # −0.97~+1.57 之间来回，|t| 全部 < 2，是纯噪声。用户 2026-12-11 定 1.4
    # （`1.4` 恰好是全平台相对最差点，顺位 2.520 / 奖励 −0.97 / |t| 1.39，但仍在
    # 噪声内）。固定对手 300 场那批独立的数：1.0 +6.638 / 1.2 +6.472 / 1.5 +6.803，
    # 同样三点不可分。
    if value.current().enabled and not w.value:
        #: 2026-12-17 v1.1.2：fixed 进似然后的 E+sum 联合条件 logit 重标 1.4 → 0.6597。
        w = replace(w, value=0.6597)
    # **`MJ_KIND_SCALE` 实验开关 2026-12-11 删了。** 它把 `kind` 整张表乘一个系数，
    # 用来量「牌种权重压过速度」占多少——当时就写着「量完就删」，但一直留着。
    # 要复现那批数字：`kind` 是 `Weights` 的字段，`replace(w, kind=...)` 就能改。
    #: 留退路的权重。**只在配了 `safety_keep_defend` 时打开**——没配的话
    #: `keep_safe` 恒 0，打开权重没有意义。值可由 `MJ_KEEP_W` 覆盖，方便 A/B
    #: 量「一张安全牌值几分成」。
    if not w.keep:
        _kc = scope.current()
        if _kc.enabled and _kc.safety_keep_defend:
            w = replace(w, keep=float(os.environ.get("MJ_KEEP_W", "1.0")))
    if state is None:
        return w
    p = style.patch(state)
    if p is None:
        return w
    kind, suit, kind_n = p
    if kind is not None:
        w = replace(w, kind=kind)
    if suit is not None:
        w = replace(w, suit=suit)
    if kind_n is not None:
        w = replace(w, kind_n=kind_n)
    return w


def _keep_scope():
    """这一手要不要算「留退路」的候选字段，返回能喂给 `feat.extract` 的 Scope。

    **只读配置，不看档位**：档位要等 `scope.evaluate(f, ...)` 走一遍才有，而
    `feat.extract` 在它之前就要算 `keep_safe`。多填一手的代价只是「进攻时也数了
    一遍手牌里的安全牌」，而进攻时 `limits.safety_keep` 为空、`Weights.keep`
    会被归零（见 `_pick_discard_ex`），所以打分不受影响。

    `safety_keep_defend` 默认空 → 返回 None → `feat` 不建掩码、`keep_safe` 恒 0
    → 与接线之前逐位相同。
    """
    cfg = scope.current()
    if not cfg.enabled or not cfg.safety_keep_defend:
        return None
    return scope.Scope(safety_keep=cfg.safety_keep_defend,
                       keep_cap_by_shanten=cfg.keep_cap_by_shanten_defend,
                       keep_cap_break=cfg.keep_cap_break_defend)


def _pick_discard_ex(state, weights=None, banned=None) -> tuple[int, bool, object | None]:
    """打哪张、那一张是不是赤、外加这次用到的特征（给 meta 用）。

    **走特征层**：候选表由 `feat.extract` 一次算好，`scope` 划圈，这里只挑。
    状态机的状态挂在 `state._policy` 上（见 `mjbot/scope.py`）——
    它得跨手存在，不然「滞回」根本无从谈起。

    `choose_dahai` 那条老路（直接吃 counts/seen）留着当兜底——它和特征层
    走的是同一个 `score_option`，所以两边不会给出不同的答案，只是少一份
    危险度和场况。真走到兜底说明手牌张数不对，那是 bug，不是常态。
    """
    f = extract(state, keep=_keep_scope())
    limits, st = scope.evaluate(f, scope.load(state))
    scope.save(state, st)

    # 场况只在这里读一次，往下走的是标量（设计稿第八节）。一局之内点数和局号
    # 不变，所以逐手重算不会抖，也不必缓存——几次浮点运算。
    plan = planner.from_state(state)

    pool = f.self.options
    if banned:
        # 食替：刚鸣完那一手，有些牌打出去会被引擎判非法。全被禁的情况不存在
        # （禁的是「能和副露凑成面子」的那几张，手里不可能只有它们），但保险
        # 起见空了就退回全集——空手是 chombo，比打一张违规牌糟得多。
        pool = tuple(o for o in pool if o.tile not in banned) or f.self.options
    #: **够不够大，要在听牌之前判（2026-12-09）。** 用户的原话：「到听牌的时候
    #: 才知道这手不够大，已经来不及了」——等到听牌再拦只能见逃，那时整手牌已经
    #: 白打了。所以在这里把「打完会进一个不够大的听牌」的候选砍掉。
    #:
    #: 还没听牌的候选（`shanten > 0`）照留，它们还有发展空间；砍的只有「已经
    #: 听牌、而且这个听牌立直之后仍然到不了最近一档」的那些。门槛用
    #: `goals[0].han`，并把立直那 1 番算进去——它是最后一局里最便宜的一次加番，
    #: 不给它算等于把听牌判死一档。
    #:
    #: 砍空了就不砍（`if keep`）：那样说明这手根本做不到要求的番数，退回去按
    #: 原来的打分选，总比「没牌可打」好。
    #:
    #: **只在四位砍（`place >= 3`）。** 三位及以前，听一个小牌是在保位，不是
    #: 浪费——见 `_demand_short` 里同一条口径。
    #:
    #: 2026-12-09 改成分级：二三位也砍，但门槛放宽一番（`_slack`）——那两档
    #: 要「推」但力度低，差一番的听牌照留。
    #:
    #: **保位危险时一刀不砍（同日）。** 小牌听牌是保位的唯一出路：这时候砍掉它
    #: 等于把这局唯一的和牌机会让出去，而掉位要赔 `plan.hold`（3~5 万点）。
    #: 这是保位估值**唯一**的消费点：只收紧、不放宽。早先在 `_demand_short` 里
    #: 还加过一条「保位安全就允许见逃」，400 半庄立刻变差（奖励 +4.03 → +5.37），
    #: 已经拆掉——见那处的注释。
    _push = _goal_push(plan)
    if _hold_risk(plan) >= _HOLD_DANGER:
        _push = 0.0
    if _push > 0 and plan.goals[0].han > 0:
        _need = plan.goals[0].han
        _slack = 1 if _push < 1.0 else 0
        _keep = []
        for o in pool:
            if o.shanten > 0:
                _keep.append(o)
                continue
            _han_o, _ = _open_score(state, o.tile)
            if _han_o + 1 + _slack >= _need:
                _keep.append(o)
        if _keep:
            pool = tuple(_keep)
    if pool:
        # 显式传进来的 `weights` 优先——测试和 A/B 要能钉住一份，不能被 planner 盖掉。
        # 和率那一层（`_speed_weights`）只在不传 weights 时才套：它改的是口径，
        # 传进来的那份要原样生效。
        w = weights if weights is not None else _speed_weights(
            _plan_weights(plan, state), plan)
        #: **留退路只在守的那一档生效。** `keep_safe` 是由配置算出来的，进攻手
        #: 也会填；把这一项归零，语义才对得上「防守时才留安牌」。
        if not limits.safety_keep:
            w = replace(w, keep=0.0)
        opt = choose_option(pool, weights=w, scope=limits)
        # 日志要按**实际用的**权重复算分数，不然记下来的 score 和选出来的牌对不上。
        # `plan_*` 几列是**无条件记**的（planner 关着时是 1.0 / 0 / 空串），所以旧批
        # 日志没这几列、新批有。按字段聚合的脚本不受影响，按列比对的话要看一眼。
        #: 2026-12-09 加 `plan_hold` / `plan_gap` / `plan_risk` 三列：保位估值要能
        #: 事后复核——「这一手为什么没挑牌」得从日志里读得出风险是多少。
        meta.log_discard(f, opt.tile, weights=w, scope=limits,
                         extra={"scope_level": st.level,
                                "scope_reason": st.reason,
                                "plan_aggr": plan.aggr,
                                "plan_hold": plan.hold,
                                "plan_gap": plan.hold_gap,
                                "plan_risk": round(_hold_risk(plan), 3),
                                "plan_reason": plan.reason})
        return opt.tile, opt.is_red, f
    # 兜底那条路只看 counts/seen，看不见赤五，所以 is_red 一律 False
    return choose_dahai(state), False, None


def _pick_discard(state, weights=None) -> int:
    return _pick_discard_ex(state, weights)[0]


# ------------------------------------------------------------------ 杠：暗杠看听牌、大明杠看宝牌和岭上
def _ankan_keeps_waits(state, tile: int) -> bool:
    """立直之后暗杠：听牌张必须一字不变。**这是那两条规则里的第 2 条**，
    第 1 条（必须是这巡刚摸到的牌）在 `_riichi_ankan_ok` 里，别只判这一条就放行。

    杠完等价于「手牌减四张 + 一组杠」，也就是 need 少一个、手牌少四张，
    那 10 张（need=3 时正好 3*3+1）能听什么，得和立直那一刻一模一样。
    变了就是改变听牌，规则不允许，引擎会判非法。

    例：`3456777m 222p 678s` 立直听 3/5/6/8m，摸到第 4 张 7m 时杠掉 7777m，
    剩下 `3456m 222p 678s` 只单骑 6m——和听 3/5/6/8m 不是一回事，不能杠。
    """
    if state.riichi_waits is None:
        return True
    counts = state.my_counts()
    counts[tile] -= 4
    return set(winning_tiles(counts, state.need - 1)) == state.riichi_waits


def _riichi_ankan_ok(state, tile: int) -> bool:
    """立直中的暗杠：**标准规则有两条，缺一不可。**

    1. 杠的那 4 张里必须有**这巡刚摸到的那张**（手上已有 3 张 + 摸到第 4 张）
    2. 杠完听牌一字不变

    第 1 条的道理是**立直之后不许换牌**：杠手里早就攒着的那 4 张，杠完还要摸岭上、
    再打一张，等于把立直锁住的手牌又动了一遍，从后门绕开了那条禁令。

    `riichienv 0.4.11` 的 `state/legal_actions.rs:176-215` 就是这么判的：

    ```rust
    } else if self.players[pid_us].riichi_declared {
        if let Some(t) = self.drawn_tile {
            let t34 = t / 4;
            if counts[t34 as usize] == 4 {          // ← 第 1 条
                ... 比较 get_waits() 前后 ...        // ← 第 2 条
    ```

    另外 `riichi_stage`（宣言了、`reach_accepted` 还没到）整段不给暗杠。

    **这里原来只实现了第 2 条**（`_ankan_keeps_waits`），第 1 条漏了。于是
    2026-12-09 的 400 半庄里报了两次引擎不允许的 `[map]`：立直中、手上已攒 4 张、
    这巡摸的是别的牌，听牌没变就放行了。**是规则实现不完整，不是引擎特殊。**
    """
    if state.riichi_pending:
        return False
    if state.drawn is None or tile != state.drawn:
        return False
    return _ankan_keeps_waits(state, tile)


def _tile_kind_of(state, me: int, tile: int) -> int:
    """被杠的牌属于哪一类，下标对应 `MeldConfig.kan_break_by_kind`。

    0 幺九 / 1 二八 / 2 中张 / 3 三元 / 4 役风 / 5 客风。

    分法的依据是**暗杠之后顺子通道少了几条**：幺九只能出现在 123 / 789 一种
    顺子里，中张能出现在三种里，杠掉它毁掉的搭子最多。字牌不能组顺子，所以
    这一维和它们无关——它们在杠率上几乎不随向听衰减。

    `state.seat_wind` / `state.round_wind` 返回的**已经是绝对牌 ID**（27~30），
    不要再加 `Z_START`。
    """
    if tile < Z_START:
        r = tile % 9
        if r in (0, 8):
            return 0
        if r in (1, 7):
            return 1
        return 2
    if tile >= Z_START + 4:
        return 3
    if tile in (state.round_wind(), state.seat_wind(me)):
        return 4
    return 5


def _kan_try(state, kind: str, tile: int,
             level: float = 0.0) -> tuple[MeldValue, MeldContext]:
    """暗杠 / 加杠的三维增量。**和吃碰、大明杠走同一套 V。**

    和吃碰有一处结构差异，是这里全部的复杂度来源：**吃碰是从别人手里拿牌，
    要算「鸣完打哪张」；杠是自己手里已经有四张**。打完的那张是岭上摸来的，
    此刻还不知道——所以这里**不算「打哪张」**，只算「杠完这 10 张、外加一次
    额外摸牌」值多少。

    三个分量：

    - `d_speed` = **只有岭上那一项**（`meld.kan_speed_gain`），外加听牌档的
      待牌枚数损失。**这里不再调 `meld.speed_gain`** —— 那是吃碰口径（向听档
      累加 + 进张变化），而杠不改向听、进张项又因两边基数不同量不出东西
      （2026-12-09 拆开，理由见 `meld.kan_speed_gain` 和
      `MeldConfig.kan_honor_by_shanten`）。牌种（幺九 / 二八 / 中张 / 字牌）
      另有一份 `kan_break_by_kind`，因为岭上项在远向听只剩 0.03，做不出语料里
      那条 18 倍的跨度。
    - `d_points` = 役潜力的前后差（按 `need` 归一）+ 新宝牌按和率变号
      + 加杠的被抢风险。宝牌那项是 `满值 × (2p − 1)`，p 是**杠完之后**自己
      这一局的和牌率（`winrate.prob`，人类牌谱实测），不是常数。
    - `d_safety` = 安全容量的变化（`meld.safety_gain`）。**暗杠掉 4 张、加杠掉
      1 张，量级天然分开**——`after` 已经按 `kind` 扣好了，同一个表达式给出两种数。

    `route_cost` 在这条路上**不收门清那份钱**：暗杠之后照样能立直，门清没丢。
    所以 `route_count` 传的是「明副露组数」（暗杠不算），不是 `len(melds)`。
    """
    me = state.me or 0
    counts = state.my_counts()
    melds = list(state.melds[me])
    need_before = state.need

    after = list(counts)
    after[tile] -= 4 if kind == "ankan" else 1
    if kind == "ankan":
        melds_after = melds + [{"kind": "ankan", "tiles": [tile] * 4}]
    else:
        melds_after = []
        for m in melds:
            if m.get("kind") == "pon" and m["tiles"][0] == tile:
                #: 加杠不增加组数，只是那一组从 3 张变 4 张
                melds_after.append({"kind": "kakan",
                                    "tiles": list(m["tiles"]) + [tile]})
            else:
                melds_after.append(m)
    need_after = 4 - len(melds_after)

    #: 不杠的话，那几张里会打掉一张出去。张数正好对得上 `3*need + 1`。
    before13 = list(counts)
    before13[tile] -= 1
    s_before = shanten(before13, need_before)
    s_after = shanten(after, need_after)

    #: 进张数。**这一维以前是空的**，代价在 `44446` 这种形上最明显：
    #: 不杠留 4446，摸 5 还有发展；杠掉四张只剩一张 6，什么都没了。
    #: 但两种走法的**向听往往一样**（都是 2 向听），所以光比向听差看不见损失，
    #: `speed_gain` 那条「向听没动时才看进张」的分支就派上用场了。
    #:
    #: 口径和吃碰那一路完全相同（`_meld_prepare` 里的 `eff_before`）：
    #: 都是「摸到哪些牌能让向听降，这些牌还剩几张」。
    seen = counts_of(state.all_seen())
    eff_before = effective_tiles(before13, need_before, seen, base=s_before)
    eff_after = effective_tiles(after, need_after, seen, base=s_after)

    #: 三家的对手视角。`d_safety` 和威胁惩罚都要它，**算一次存下来**——
    #: `opp_views` 会遍历三家牌河，杠这条路上每个候选都重算一遍不值得。
    opps = opp_views(state)
    flat_before = [x for m in melds for x in m["tiles"]]
    flat_after = [x for m in melds_after for x in m["tiles"]]
    #: **不要再加 `27 +`。** `state.seat_wind` / `state.round_wind` 返回的
    #: **已经是牌 id（27~30）**（`state._EAST = 27`），而 `yaku_value` 要的也是
    #: 牌 id。2026-12-09 之前这里写的是 `27 + state.seat_wind(me)`，传进去的是
    #: 54~57，`potential._yaku_parts` 里所有 `t == seat_wind` 的比较永远不命中——
    #: **役风（自风/场风）的役在任何地方都没被算进去过**。全项目 5 处同错，
    #: 一起修了。
    sw = state.seat_wind(me)
    rw = state.round_wind()
    #: 混全带 / 纯全带的两个入参：开局第一张表宝、这份手牌区仍含赤的种类。
    #: `before13` 是「不杠、打掉一张后的 13 张」；`after` 是杠后的手牌区。
    _cd = _chanta_dora_of(state)
    v_before = yaku_value(before13, flat_before, len(melds), sw, rw,
                          melds=melds,
                          dora=dora_types(state.dora_markers),
                          turn=state.turn,
                          chanta_dora=_cd,
                          hand_red_kinds=_hand_red_kinds_in(state, before13))
    v_after = yaku_value(after, flat_after, len(melds_after), sw, rw,
                         melds=melds_after,
                         dora=dora_types(state.dora_markers),
                         turn=state.turn,
                         chanta_dora=_cd,
                         hand_red_kinds=_hand_red_kinds_in(state, after))

    cfg = meld.current()
    #: **速度这一维和吃碰彻底分开了（2026-12-09）。**
    #:
    #: 以前这里调的是 `meld.speed_gain`——那是为吃碰写的：骨架是「向听档累加 +
    #: 进张变化」，前提是鸣牌几乎总会降向听。杠两条都不满足：**杠不改向听**
    #: （3n+2→3n+1 按定义不降档），**进张项又因两边基数不同（13 张 vs 10 张）
    #: 量不出东西**（实测暗杠三向听只差 0.7 枚，加杠精确为 0）。结果是
    #: `d_speed` 整条退化成 `0.8 × 表[向听]` 一个常数项，还叠着 ±0.04 的不相干
    #: 噪声——暗杠三向听被算成 −0.012，比四向听 +0.040 还小，非单调。
    speed = meld.kan_speed_gain(kind, s_after, is_honor=(tile >= Z_START),
                                cfg=cfg)
    if s_after <= 0 and eff_before and eff_after:
        #: **待牌枚数损失，和进张分开。** 这一项不是「摸什么能降向听」，是
        #: 「杠掉的那几张里含着待牌」——本来听两面 8 枚，杠掉四张之后可能只剩
        #: 单吊 3 枚。只在**本来就听牌**时成立：向听 > 0 时 `eff` 比的是进张
        #: 种类，那是吃碰的口径，杠上量不出东西（见 `kan_speed_gain`）。
        diff = max(-cfg.eff_diff_cap,
                   min(cfg.eff_diff_cap, eff_after - eff_before))
        speed += diff * cfg.eff_to_speed * cfg.eff_weight_by_shanten[0]
    if any(cfg.kan_break_by_kind) and s_after >= 1:
        #: **杠后的牌形损失，按牌种。** 见 `MeldConfig.kan_break_by_kind`：
        #: 岭上项在远向听只剩 0.03，做不出「中张 1.7% vs 幺九 11%」这种 6.5 倍
        #: 的差别，只能单独记一笔。**不乘向听**——语料里 1/2/3 向听的三类跨度
        #: 是平的（8.1 / 10.8 / 9.3pt），而 0 向听根本没有差异（听牌时没有搭子
        #: 可毁，手牌什么样都得杠）。
        _ki = _tile_kind_of(state, me, tile)
        speed -= cfg.kan_break_by_kind[_ki]

    #: 场况危险度，两种杠都要，口径和吃碰那条路同一份（`meld.stress_of`）。
    #: **放在 `pts` 之前**：`kan_enabled` 关着时 `ctx.stress` 也要拿到真值——
    #: 它一直是默认 0，这就是「威胁度决定容许向听」在杠上没有输入的原因。
    _stress = meld.stress_of(opps, cfg)
    pts = 0.0
    if cfg.potential_pts_per_point:
        nb = max(1, need_before)
        na = max(1, need_after)
        pts += (v_after / na - v_before / nb) * cfg.potential_pts_per_point
    if cfg.kan_enabled:
        #: **杠宝牌的方向由和牌率决定，不是常数。**
        #:
        #: 杠翻一张新指示牌，四家都可能吃到；我能不能吃到、吃到了能不能兑现成
        #: 打点，全看这一局我有多大概率自己和的。和率高的时候它是我的加分项，
        #: 和率低的时候——我加的那些暗刻、翻出来的宝牌，基本是在给别人铺路。
        #:
        #: `2p − 1` 就是「我兑现的比例」减去「别人兑现的比例」（假设对手和率
        #: 加我的一共是 1，这是个粗约：流局那部分没分给谁）。p = 0.5 时这一项
        #: 正好是 0，p 越高越正。
        p_after = winrate.prob(s_after, eff_after, state.turn)
        #: 场况危险度，两种杠都要。口径和吃碰那条路同一份（`meld.stress_of`）。
        #: **威胁度只削对手那半边**（2026-12-12 用户定：「威胁 0 的时候
        #: `kan_new_dora_pts` 对玩家应该是有利的」）。原来的 `2p−1` 把「对手兑现」
        #: 按恒定的 1 份算，于是 `p < 0.5` 时不管场上多平静都是负分。但对手能不能
        #: 拿新宝牌压我，取决于他有没有威胁——`stress` 从早巡门清的 0.03 到单家
        #: 立直的 0.85。改成 `p − (1−p) × stress` 之后：`stress = 1` 退回原来的
        #: `2p−1`（旧结论仍能对照），`stress = 0` 只剩我自己那一半，恒正。
        pts += cfg.kan_new_dora_pts * (p_after - (1.0 - p_after) * _stress)
        #: **威胁惩罚（2026-12-12）。** 用户的标定是「威胁度决定能容忍多远的向听」：
        #: 威胁 0 撑三向听、0.5 撑一向听、0.85 撑听牌加杠、0.9 撑听牌暗杠。
        #: 光靠宝牌那项做不到：听牌时 `p > 0.5`，`p − (1−p) × stress` 在 stress=0.9
        #: 仍然是正的，压不住。这一项是**按威胁度抬门槛**，和 `kakan_risk_pts × level`
        #: 分工不同——那个只管加杠、满值 50，这两个两种杠都管、满值在千位。
        #:
        #: 满值按杠型分开（2026-12-12）：听牌时暗杠的 V 比加杠高 0.91，而
        #: 「加杠 @ 0.85」和「暗杠 @ 0.9」两个锚点只差 0.05 威胁度，单一
        #: 斜率分不开这两档。反解和取舍见 `MeldConfig.kan_threat_pts_*`。
        _threat_pts = (cfg.kan_threat_pts_kakan if kind == "kakan"
                       else cfg.kan_threat_pts_ankan)
        if _threat_pts:
            pts -= _threat_pts * _stress
        #: **符数增值（2026-12-12）。** 和宝牌那项的区别在乘什么：宝牌是「谁兑现」
        #: 的对赌，符数是**这手牌的固有形**——杠出来的 24 符不会因为流局而消失，
        #: 只是没兑现，所以兑现率有下限（`kan_fu_floor`）。
        #: `Δ符` 怎么来见 `score.kan_fu_delta`，`kan_fu_pts` 只负责折算成点。
        #:
        #: 这一项以前没有，理由是「没听牌算不出番符」——但 Δ符 是确定的，
        #: 只有最终番数要猜，两者不该一起搁置。吃碰那条路一直含符
        #: （`_best_tenpai_points` → `score_hand`），这里是补口径。
        if cfg.kan_fu_pts:
            pts += (kan_fu_delta(kind, tile) * cfg.kan_fu_pts
                    * max(cfg.kan_fu_floor, p_after))
        if kind == "kakan":
            #: **动态风险（2026-12-09 用户定）。** `kakan_risk_pts` 是满值
            #: （−100 点），按守备档位缩放：没人威胁时是 0，有人立直/三副露时
            #: 才是满额。语义不是「被抢杠」，而是「手牌还远就开杠、后面冒出立直家
            #: 会很被动」——所以它该随场上危险度走，见 `MeldConfig.kakan_risk_pts`。
            pts += cfg.kakan_risk_pts * max(0.0, min(1.0, level))

    #: **安全容量（2026-12-09 接上）。** 填 0 时的理由是「`OppView.danger()` 只给
    #: 单张的 0/1/2」，那条已经不成立——`danger()` 现在查表给连续浮点，
    #: `meld.safety_gain` 实现完并在副露路径上跑着（`_meld_prepare`）。杠完手牌
    #: 确实少几张，安牌容量必然小一截，而 0 等于白送一份「杠不损防守」的便宜。
    #:
    #: **暗杠和加杠在这一行里天然分开**：`after` 上面已经按 `kind` 扣成「扣 4 张」
    #: 或「扣 1 张」，所以 `safety_gain` 给的量级差 4 倍左右，不用两个分支。
    #:
    #: **岭上摸的那张不算。** 它还没到手，两边都记 0，于是这里比的是「杠掉的那几张
    #: 里有多少安牌容量」。副露路径比的是「鸣完、打完」的 13 张，差别只在「要不要
    #: 拿未知的那张去抵」——杠这一边没有 `discard` 可枚举（见 docstring 开头），
    #: 拿未知牌去估只会更虚。
    d_safety = meld.safety_gain(counts, after, opps, cfg)
    value = MeldValue(d_speed=speed, d_points=pts, d_safety=d_safety)
    ctx = MeldContext(
        meld_kind=kind,
        #: **明副露组数，不含暗杠。** 杠前后明副露组数不变（暗杠不算、加杠不增组），
        #: 所以直接用 `state.n_open_melds(me)`，和吃碰那条路同一个口径。
        #: 原先填 `len(melds_after)` 会把既有的暗杠也算成副露——虽然杠这条路
        #: `route_free=True` 且不走 `meld_threshold_by_count`，判断值不受影响，
        #: 但 ctx 是探针（`probe_case` 等）按次数分桶的输入，口径必须一致。
        n_melds=state.n_open_melds(me),
        #: 见 `MeldContext.route_free`：暗杠不放弃门清，加杠不丢新东西，
        #: 两种杠都不收「放弃门清」那份钱。
        route_free=True,
        shanten_before=s_before,
        shanten_after=s_after,
        eff_before=eff_before,
        eff_after=eff_after,
        turn=state.turn,
        tiles_left=max(0, wall_left(state)),
        gives_tenpai=(s_after == 0),
        dora=_dora_count(state, me),
        #: 杠不丢役：暗杠之后门清还在，加杠那组本来就已经明了。
        lost_han=0.0,
        has_yaku_after=True,
        #: **杠这条路的 `stress` 一直是默认 0**（2026-12-12 补）。吃碰那边
        #: `_meld_ctx` 明确传了 `stress=meld.stress_of(t.opps)`，这里漏了——
        #: 用户的标定「威胁度决定能容忍多远的向听」因此在杠上连输入都没有。
        stress=_stress,
    )
    return value, ctx


def _kan_bar(cfg, kind: str, ctx) -> float:
    """杠的判定门槛：`kan_threshold_*` 加上按「杠后向听」的增量。

    按向听分门槛是 2026-12-09 用户提的。**它和岭上系数在判决上等价**
    （`V >= bar` ⟺ `岭上 >= bar − 其他项`），所以不是自由度，而是分工：
    岭上表管「多摸一张值多少」，门槛管「远向听要多强的理由才允许杠」。
    默认增量全 0，行为逐位不变。理由见 `MeldConfig.kan_threshold_*_by_shanten`。
    """
    if kind == "kakan":
        base = cfg.kan_threshold_kakan
        tbl = cfg.kan_threshold_kakan_by_shanten
    else:
        base = cfg.kan_threshold_ankan
        tbl = cfg.kan_threshold_ankan_by_shanten
    sa = ctx.shanten_after
    if sa is None or not tbl:
        return base
    return base + tbl[min(max(sa, 0), len(tbl) - 1)]


def _kan_option(state) -> dict | None:
    """这一手能不能杠。

    **规则门槛和策略门槛分开。** 规则那几条（海底不能杠、立直后暗杠要听牌不变、
    立直后不能加杠）照旧，它们不满足时 host 会判非法；过了规则那关，走
    `meld.should_meld` 的同一套 V 判「值不值」。

    在这之前这里是「规则允许就杠」——人类暗杠 35.3%、加杠 43.8%，bot 是 100%。
    接进 V 之后杠不杠由 `kan_draw_bonus` / `kan_new_dora_pts` / `kakan_risk_pts`
    三个数决定，`kan_enabled=False` 回到老行为。
    """
    me = state.me or 0
    riichi = state.riichi[me] or state.riichi_pending
    counts = state.my_counts()

    # **海底不能杠**：杠要从岭上摸牌、还要翻新宝牌，牌山空了这两样都办不到。
    # 引擎会把 kakan/ankan 从合法动作里摘掉，我们这边要是照旧报出去，就变成
    # 「请求了一个不被允许的动作」——2026-12-08 抓到的那个 `[map]` 错误就是它。
    if wall_left(state) <= 0:
        return None

    cands: list[tuple[str, int]] = []
    # 加杠：手里有一张同种牌，和已有的碰凑成四张。立直后规则上不允许。
    if not riichi:
        for m in state.melds[me]:
            if m["kind"] == "pon" and counts[m["tiles"][0]] > 0:
                cands.append(("kakan", m["tiles"][0]))
    # 暗杠：手里四张。立直之后还要过引擎那三关，见 `_riichi_ankan_ok`。
    for t, c in enumerate(counts):
        if c != 4:
            continue
        if riichi and not _riichi_ankan_ok(state, t):
            continue
        cands.append(("ankan", t))
    if not cands:
        return None

    cfg = meld.current()
    #: 杠也要吃场况（2026-12-09）。吃碰那一路在 `_meld_prepare` 里乘了
    #: `plan.speed / points / safety`，杠这一路早先漏了——于是 aggr 高的时候
    #: 吃碰越来越看重打点，杠的评分却纹丝不动，同一个场况两套口径。
    #: 「开杠的权重随激进度上升」就是靠这里的 `points_weight` 落地。
    plan = planner.from_state(state)
    #: 杠的增益单独给（`gain_kan`）：人类杠过率对场况的弹性是四个决策里最大的
    #: （落后/领先 3.0×，`开发记录.md` 0.9.73），比立直的 1.9× 还陡。
    _s = planner._gain(plan.speed, plan.gain_kan)
    _p = planner._gain(plan.points, plan.gain_kan)
    _f = planner._gain(plan.safety, plan.gain_kan)
    if _s != 1.0 or _p != 1.0 or _f != 1.0:
        cfg = replace(cfg, situation_gain=cfg.situation_gain * _s,
                      points_weight=cfg.points_weight * _p,
                      safety_weight=cfg.safety_weight * _f)
    if not cfg.enabled or not cfg.kan_enabled:
        # 模块关着，或者杠还没接进 V——回到「规则允许就杠」的老行为。
        kind, t = cands[0]
        return _kan_action(kind, t, me, state)

    st = scope.advance(state, scope.load(state))
    best: tuple[float, str, int] | None = None
    for kind, t in cands:
        v, ctx = _kan_try(state, kind, t, st.level)
        d = should_meld(v, ctx, cfg, st.level)
        #: 门槛**按种类分开**（2026-12-09）：暗杠和加杠的量纲不同，共用一个数时
        #: 抬门槛就是两头一起压死。理由见 `MeldConfig.kan_threshold_*`。
        #: 2026-12-09 再加一层「按杠后向听」的增量，见 `_kan_bar`。
        bar = _kan_bar(cfg, kind, ctx)
        if d.score >= bar and (best is None or d.score > best[0]):
            best = (d.score, kind, t)
    if best is None:
        return None
    _score, kind, t = best
    return _kan_action(kind, t, me, state)


def _kan_action(kind: str, tile: int, me: int, state) -> dict:
    """把 `(杠的种类, 牌)` 翻成 mjai 动作。

    **赤的路子有两条，别混。** `pai` 是手里那一张（`hand_red_kinds` 说了算，
    碰的那三张早就不在里面，不会串）；`consumed` 是那一组里的牌，碰的组要
    查 `melds[*].n_red`——`tiles` 存的是种类 id，赤在那里已经被抹平了。
    """
    counts = state.my_counts()
    if kind == "kakan":
        n_red = 0
        for m in state.melds[me]:
            if m.get("kind") == "pon" and m["tiles"][0] == tile:
                n_red = m.get("n_red", 0)
                break
        return {"type": "kakan", "actor": me,
                "pai": _pai_name(tile, tile in state.hand_red_kinds),
                "consumed": _with_red(tile, 3, n_red > 0)}
    #: 暗杠四张全在手里，`counts[tile] == 4` 就是拿光——赤必在其中。
    return {"type": "ankan", "actor": me,
            "consumed": _with_red(
                tile, 4, tile in state.hand_red_kinds and counts[tile] <= 4)}


# ── 大明杠的权重 ─────────────────────────────────────────────────
# 规则之外没有门槛，只有分量。每项单位不同，所以各自一个系数；
# 这些数是拍的，将来该由数据定。要放松或收紧某一项，改这里，不改结构。
#
#   已副露     +_W_OPEN    牌形本来就不藏了，杠的代价小
#   门清       −_W_OPEN    杠一次就把门清资本全花掉
#   向听 ≤ 1   +_W_SPEED   快成牌了，提速值得
#   每远一向听 −_K_FAR × _W_SPEED
#                          离听牌越远，白送出去的那张宝牌越亏
#
# _K_FAR 取 2 是有来由的：门清和「向听 2」的扣分加起来正好到 −1，
# 和「已副露」的 +1 抵消成 0——这就是现在「门清不杠、离得远也不杠」的来历。
# 它不是一条禁令，是两组数刚好在零点碰上了。
_W_OPEN = 1.0
_W_SPEED = 1.0
_K_FAR = 2.0


def _daiminkan_value(state, tile: int) -> float:
    """大明杠的收益估计，> 0 就杠。

    现在只回答「通常该不该杠」，不回答「这手值多少」，所以给的是分数，
    不是点数。加权的三项见上面的常量。

    **这里没有一条是规则，全都能被别的项抵消。** 末盘为了抢岭上牌、
    杠宝逼和、或者手上刚好全是安全牌、杠完正好有牌打，门清硬杠或者
    慢手硬杠都可能对——那类特殊战术现在一个都没建模，但它们的位子
    在这里：往分数里加一项正的期望，任何一项都能被它推过零线。

    将来换成真的期望收益（符值 / 新宝牌值 / 安全牌余量 / 场况），
    改这一个函数和上面三个数就够，`_daiminkan_ok` 不用动。
    """
    me = state.me or 0

    score = _W_OPEN if state.melds[me] else -_W_OPEN

    counts = state.my_counts()
    counts[tile] -= 3
    d = shanten(counts, state.need - 1)
    score += _W_SPEED - _K_FAR * _W_SPEED * max(0, d - 1)

    return score


def _daiminkan_ok(state, tile: int) -> bool:
    """大明杠：只看估值。这里不设任何硬门槛，条件是软是硬由估值决定。"""
    return _daiminkan_value(state, tile) > 0


# ------------------------------------------------------------------ 立直
def _open_score(state, tile: int) -> tuple[int, int]:
    """打完宣言牌之后，这些听牌在**暗听**下点数最高那一手的 (番, 符)。

    立直判据问的是「本来就有多大」，所以不算立直那 1 番，也不算里宝（里宝
    要等 host 翻，这一刻看不到）。无役返回 (0, 0)。

    役满给 (99, 0)：役满立直还是役满，EV 判据里 `gain` 会算成 0、自然不立；
    但 `planner.tier_bias` 靠这个 99 番拿到 `tier = 3`（档位表外延到役满）。
    """
    counts = state.my_counts()
    counts[tile] -= 1
    best = (0, 0)
    for t in winning_tiles(counts, state.need):
        # `_score_win` 会改 counts（自摸时扣牌），每个听牌都得拿干净的那份
        r = _score_win(state, t, False, counts=counts.copy())
        if r["yakuman"]:
            return (99, 0)
        # 高点法：先比番，番相同才比符
        best = max(best, (r["han"], r["fu"]))
    return best


#: 见逃总开关。**实验用**：`False` 时 `_demand_short` 恒不否决，只留立直否决，
#: 用来把两条通路各自的效应拆开。正常跑必须回到 `True`。
_SEEK_BIG = True


def _demand_short(plan, r: dict, payer: int | None, is_tsumo: bool,
                  han: int = 0) -> bool:
    """这一手够不够本局的门槛。**True = 差得远，该放过（见逃）。**

    只在 `plan.hard`（最后一局）时才可能返回 True——其他场况下三条门槛都是 0，
    那是「提醒」不是「否决」（设计稿 8.3：一般场况下三个门槛全是 0）。

    **比的是点差变化，不是单张牌的点数。** 点差怎么变：

        自摸：我 +`total`（三家之和），追的那家 −`pay[chase]` → 变化 `total + pay[chase]`
        荣和直击追的那家：我 +v，他 −v                     → 变化 `2v`
        荣和直击别人：我 +v                                 → 变化 `v`

    所以要 `> gap` 才算够（严格大于，打平不算）。

    **判的是整组 `plan.goals`。** 每一档（逆三 / 逆二 / 逆一）各有自己的 `gap`
    和目标座位，从近到远；只要**任一档**追得上就不否决。最近那档的 gap 必然
    最小，所以实际等价于「最近一档追得上」——把整组都过一遍，是给「这一手能
    升到第几」留出往下接的地方（手牌评估模块看 `goals`，见 `planner.Plan`）。

    **为什么不拿 `need_tsumo` 比。** `need_tsumo = gap/4` 的推导假设「每家等额付 p」，
    那时 `total = 3p`、点差刚好 `4p`。但真实自摸庄家付双倍，`total ≠ 3p`——
    2026-12-09 实测：倍满闲家自摸追闲家（`total=16000, pay[闲]=4000`），真实点差
    20000 > 16000 明明够，而 `pay[闲] > 4100` 会判成不够。荣和那两条 `need_ron_pass`
    / `need_ron_other` 恰好是对的（实测 8 组全一致），但既然要精确，统一用 `gap`。

    **本场和场上立直棒没算进来。** `planner.demands()` 只吃 `scores`，两者都不在里面
    （`planner.py` 里 grep 不到 `honba`）。后果是门槛系统性偏高一点：满贯直击 8000 配
    1 本 1 棒，点差其实是 `8000×2 + 300×2 + 1000 = 17600`，够；而代码仍按 8000 判不够。
    注意**立直棒那块不乘 2**——它是桌上已经摆着的，和牌者全收、放铳者不额外付，只有
    本场那 300 是他跟着付的。方向是「过度见逃」，补它要改 `demand()` 的入参。
    """
    if not _SEEK_BIG or not plan.hard:
        return False

    #: **不是四位就放行（2026-12-09 用户定）。** 四位的门槛问的是「够不够追上
    #: 前面那家」——小牌和了也升不了位，所以它该是硬的。但三位及以前，和一手
    #: 小牌是在**保位**：守住名次，甚至把后面那家挤下去。拿「必须够大」去否掉它，
    #: 方向就反了。
    #:
    #: **保位估值在这一处只收紧、不放宽（2026-12-09）。** 第一版写成「保位安全就
    #: 允许见逃去做大的」，400 半庄立刻看到和率掉、四位率涨——等于新增了一条
    #: 「为了升一位把名次赌掉」的路径，和上面那句正好相反。所以这里恢复成一刀切
    #: 放行；保位估值只用在 `_pick_discard_ex` 那处「危险时别砍小牌听牌」，
    #: 方向单一：**只会让 bot 更容易和牌保位，不会多一次见逃。**
    if plan.goals and plan.goals[0].place < 3:
        return False

    goals = plan.goals
    if not goals:
        # 回落：手工构造的老 `Plan` 只有 chase / gap（测试和旧调用点还这么用）
        if plan.gap <= 0:
            return False
        goals = (planner.Demand(place=0, seat=plan.chase, gap=plan.gap,
                                tsumo=0, ron_pass=0, ron_other=0),)

    if is_tsumo:
        pay = r.get("pay") or ()

        def _meets(g) -> bool:
            return 0 <= g.seat < len(pay) and r["points"] + pay[g.seat] > g.gap
    else:
        def _meets(g) -> bool:
            mult = 2 if (payer is not None and payer == g.seat) else 1
            return r["points"] * mult > g.gap

    #: 能追到哪几档。`goals` 从近到远（逆三 → 逆二 → 逆一），所以 `hit` 的
    #: 最后一项就是这一手能升到的最好名次。
    last_ok = -1
    for i, g in enumerate(goals):
        if _meets(g):
            last_ok = i

    #: 最近那一档都追不上 → 放过。
    if last_ok < 0:
        return True
    #: 已经够到最远的档（逆一）→ 没有更高的追求，和。
    if last_ok == len(goals) - 1:
        return False

    #: **够得着更远那档，但只差一番。** 立直是最后一局里最便宜的一次加番，
    #: 多升一位是实打实的顺位，所以值得等这一手。这是 `goals` 在见逃这里的
    #: 唯一新用途：早先只会「够最近档就和」，看不到「再等一手能升更多」。
    nxt = goals[last_ok + 1]
    if han > 0 and han + _WAIT_HAN_UP >= nxt.han:
        return True
    return False


#: 一发：立直后第一巡命中的概率，只有立直时才有这条（设计稿 8.3）。
_IIPATSU_P = 0.10

#: 里宝：指示牌均匀落在 34 种上，指示牌的「下一张」才是里宝牌，所以命中率和
#: 和牌形的**牌种类数**成正比——`种类数 / 34`（设计稿 8.3）。
_URA_KINDS = 34

#: 为补那一番去赌，最低要有多大把握。差 1 番时「一发或里宝」约 0.29，差 2 番
#: 就得两项同时中、只剩约 0.02，这个门限正好把两档分开——也就是设计稿 8.3
#: 那句「**只在差一番时启用**」在代码里的样子。
_RIICHI_BET_P = 0.20


def _ura_kinds(state, tile: int) -> int:
    """立直后和牌形可能出现多少**种**牌——里宝命中概率的分子。

    和牌形 = 打完宣言牌剩下的 13 张 + 任意一张和牌张，所以听牌张里手里还没有
    的那几种也要算进来，否则多面听会被低估。
    """
    counts = state.my_counts()
    counts[tile] -= 1
    kinds = sum(1 for c in counts if c > 0)
    for t in winning_tiles(counts, state.need):
        if counts[t] == 0:
            kinds += 1
    return kinds


def _riichi_reach_p(kinds: int, need: int) -> float:
    """立直后靠「一发 / 里宝」补足 `need` 番的概率。

    两项各值一番（设计稿 8.3），所以差几番决定要中几项：

        need ≤ 0   已经够，不用赌             → 1
        need = 1   中**任意一项**就行          → 1 - (1-p一发)(1-p里宝)
        need ≥ 2   两项都得中，里宝只算一张    → p一发 × p里宝

    `need ≥ 2` 里里宝按一张算偏保守——实际可能翻出两三张，但那是小概率串。
    """
    if need <= 0:
        return 1.0
    p_ura = min(1.0, kinds / _URA_KINDS)
    if need == 1:
        return 1.0 - (1.0 - _IIPATSU_P) * (1.0 - p_ura)
    return _IIPATSU_P * p_ura


def _riichi_short(plan, kinds: int, han_open: int, fu_open: int,
                  is_oya: bool) -> bool:
    """最后一局、立直也翻不了盘 —— **别立直**。

    **不是心疼那 1000 点立直棒。** 差 16000 的时候 1000 点无关紧要。真正的理由是
    **立直把牌锁死**：一旦宣言，手牌只能靠摸牌和里宝动，再也换不了牌型。如果这个
    听牌本身到不了门槛，立直就等于把「继续做大」的可能性一并锁掉。

    反过来，不立直保持门清，才有空间去搏那几条**真能翻盘的特殊路线**：四暗刻、
    国士、门前清一色配宝牌…… 差距越大，越是只有这些牌型追得上，而它们全都需要
    自由换牌。所以门槛越高，「别立直」这个结论越对。

    **但不是拿 `han` 硬比门槛。** 立直之后还有两条几乎白送的加番：一发和里宝，
    各值一番。差几番决定要中几项（见 `_riichi_reach_p`），概率不够才否：

        差 0 番  立直后已经够          → 立
        差 1 番  一发或里宝任中一项     → 约 0.29，博
        差 2 番  两项都得出             → 约 0.02，不博

    **这里原先写死的是「2 番余量」**（`_RIICHI_SLACK_HAN = 2`），等于把差 2 番也
    一并放行。2026-12-09 用户指出设计稿 8.3 的原话是「只在**差一番**时启用这两项
    概率修正」，所以改成按概率判——差 2 番那档要两项同时命中，本来就不该赌。

    两条判据任一成立就否，粗判在前（便宜）：

    1. 补足 `need` 番的概率低于 `_RIICHI_BET_P`。
    2. 按「赌中了那一番」算的自摸点差也够不着 `gap`。自摸是三条路里收得最多的
       一条（三家付），自摸都不够，荣和更不够。算的**是点差** `total + pay[chase]`，
       不是单看 `pay[chase]`——庄家付双倍、`total ≠ 3p`，道理和 `_demand_short` 一样。

    `han_open + 1` 的两处用途要说清：`han_open` 是**暗听**的番数（`_open_score`
    不算立直那 1 番），加 1 才是立直后的番数；而 `han_open == 0` 时加 1 正好是
    「只有立直这 1 番」——无役手立直后确实就有役了。
    """
    if not plan.hard:
        return False
    #: 立直本身 +1；还差的那几番靠不靠得住，交给一发/里宝的概率判
    need = plan.target_han - (han_open + 1)
    if need > 0 and _riichi_reach_p(kinds, need) < _RIICHI_BET_P:
        return True
    #: 赌中了就按补上那 1 番算点数；差 0 番时不用赌，也就没有这 1 番
    reach = han_open + 1 + (1 if need > 0 else 0)
    if plan.gap > 0:
        #: **自摸是另一套番和符**（2026-12-09 23:5x，用户指出「10 符换 1 番」）：
        #: 自摸比荣和多 1 番（门清自摸）、少 10 符（门清荣和那 10 符换成这 1 番）。
        #: 原来把暗听的荣和符直接传给 `is_tsumo=True`、番也没加——40 符 3 番会按
        #: 「40 符 3 番自摸」算，而真实是「30 符 4 番自摸」（5200 → 7900 那类差），
        #: 点差被系统性算低。七对子固定 25，不减。
        fu_t = 25 if fu_open == 25 else max(20, fu_open - 10)
        p = hand_points(reach + 1, fu_t, is_oya, True)
        pay = p["pay"]
        seat = plan.chase
        if 0 <= seat < len(pay) and p["total"] + pay[seat] <= plan.gap:
            return True
    return False


def _waits_have_left(state, counts) -> bool:
    """这手牌的和牌张里，还有没有一张是物理上摸得到的。

    **死听不算听牌**（2026-12-09，种子 1024945）。那一次手牌是
    `6m7m8m 1s 2s2s2s2s 4s5s6s 6s7s8s`：打 1s 之后形式上单骑听 2s，可**四张 2s
    全在自己手里**，剩 0 张。引擎在 `reach_accepted` 之后给出的 `legal` 只有
    「打 2s」，因为它不认这种死听；bot 却把 1s 当宣言牌发了出去 →
    `pick_action` 映射失败 → 那一手被引擎代打。

    `counts` 是**打完那一张之后**的 13 张。剩余张数 = 4 − 自己手上 − 全场可见。
    自己手牌不算在 `all_seen` 里（见 `GameState.all_seen`），所以两项相加不会重复。
    """
    seen = state.all_seen()
    for t in winning_tiles(counts, state.need):
        if counts[t] + sum(1 for x in seen if x == t) < 4:
            return True
    return False


def _riichi_ok(state, tile: int) -> bool:
    """这一手能不能宣言立直。五条硬条件，缺一条 host 就判非法。

    门清       副露过不能立直
    没立过     已经立直的不能再立（`riichi_pending` 挡的是「宣言了还没打牌」）
    点数够     1000 点起
    牌山 ≥ 4   立直之后至少要还能摸四张。**这条漏过**：牌山见底时 host 的
               `legal_actions()` 里根本没有 `RIICHI`，而我们照样发出去。
               实测 24 场撞了 1 次（东四局第 18 巡，剩 0 张）。
    打完听牌   宣言牌打出去之后必须是听牌形——这条最容易漏，
               拿一手两向听的牌去宣言，host 会直接判「立直时未听牌」

    **2026-12-09 补第六条：剩下的和牌张得摸得到。** `shanten == 0` 只说明形式上
    听牌，`1s 2s2s2s2s` 那种打完了是「单骑 2s、而 2s 四张全在自己手上」的死听，
    引擎不接受，宣言牌会被拒。见 `_waits_have_left`。

    **阈值 4 是实测出来的**（`tools/check/probe_riichi_wall.py`，800 场）：
    剩余 4 张时引擎给了 5 次立直，剩余 3 张时 12 次全拒、2 张和 0 张也全拒，
    而 5~20 张一次都没拒过。和雀魂 / 天凤的规则一致。
    """
    me = state.me or 0
    if state.riichi[me] or state.riichi_pending:
        return False
    if state.melds[me]:
        return False
    if state.scores[me] < 1000:
        return False
    if wall_left(state) < 4:
        return False
    counts = state.my_counts()
    counts[tile] -= 1
    if shanten(counts, state.need) != 0:
        return False
    return _waits_have_left(state, counts)


# ------------------------------------------------------------------ 鸣牌判据
def _tiles_of(counts) -> list[int]:
    """34 维计数表展开成牌 id 列表（多重集）。

    `state.copy_with(hand=...)` 要的是牌列表，而 `_post_meld_choice` 手上只有
    计数表。赤五和普通五在种类 id 上本来就分不开（见 `tiles.py`），展开成一张张
    也只是种类——对「挑哪张打」够用，因为候选表也只按种类枚举。
    """
    out: list[int] = []
    for tile, n in enumerate(counts):
        out.extend([tile] * n)
    return out


def _post_meld_choice(after_counts, need_after: int, seen, banned=(),
                      points_of=None, state_after=None, weights=None,
                      value_of=None):
    """鸣完打哪张：先比向听，再比打点，最后比有效牌。

    返回 `(打哪张, 打完几向听, 打完的有效牌枚数)`；一张都不能打时返回 `None`。

    ## 两条路

    **老路（默认）**：三遍硬筛。`state_after` 不给就走这里。

    **新路**（`MeldConfig.post_meld_feat`）：`state_after` 是「假设已经鸣了」的
    那份局面（`state.copy_with`），走 `feat.discard_options` + `rule.choose_option`
    ——和平时打牌同一套候选、同一个打分函数。

    老路只看得见自己的手牌：签名里没有对手视角、场况、形态分、留安牌。而鸣牌
    恰恰是最容易让自己变危险的时刻（副露越多手牌越明确），**鸣完打的那张可能
    是危险牌，老路完全不知道**。新路顺手把这一维和打点加权一起接上。

    ## 为什么在判鸣的时候就定下来

    `after` 和「鸣完还有多少有效牌」都得按**打完之后的**手牌算。先按 11 张估一个、
    等真鸣了再另外挑一张打，两处不是同一张的话，估出来的数就没意义了——而且会
    系统性偏高（估的时候总按最优那张算，打的时候可能是另一套判据挑的）。

    ## 老路的打点层

    **打点这一层是后加的，`points_of` 不给就是老行为。** 它问的是「打这张、
    听牌之后最多能摸到多少点」。为什么不把它折进有效牌一起算：听牌张数和和出来的
    点数不是一个量纲，凑成一个分数得先标定权重，而那要自对抗。

    三条并存的例子（`24m 99m FFF` + 两张碰，碰 9m 之后）：

        打 2m → 留 FFF 听 4m 单吊，3 张，**满贯 12000**
        打 F  → 留 FF 听 3m，4 张，2 番 3900

    只比枚数会选后者，把满贯打成 2 番。这一层就是为了拦住它。

    `banned` 是食替禁的张（`meld.forbidden_after`）。挑的时候就要排除，
    否则挑中一张根本不能打的，等于白算。

    `after_counts` 是**鸣完但还没打牌**的计数表，比正确张数多一张。
    """
    if state_after is not None:
        # 新路。候选表由 `feat` 按自己和 `extract` 相同的口径造——`seen` 和
        # `opps` 都在那边重算，不从上面那几个位置参数拿，少一处走岔的机会。
        #:
        #: **`banned` 必须交给 `feat` 在向听筛之前排除。** 放到这里「筛完再减」
        #: 有两层错：食替那张会先参与决定「最优向听是多少」；它要是唯一的最优，
        #: 减完一个候选都不剩，只能判「不鸣」——而规则要的是「换一张合法的打」。
        #: 老路一直是先减再筛（`cand` 里就排除掉了），新路要对齐它。
        opts = discard_options(state_after, banned)
        if not opts:
            return None
        opt = choose_option(opts, weights=weights or current_weights())
        return opt.tile, opt.shanten, opt.effective

    cand = [t for t in range(34) if after_counts[t] and t not in banned]
    if not cand:
        return None

    # 第一遍只比向听。它是整数、能筛掉绝大多数，比算有效牌便宜得多。
    rated = []
    for t in cand:
        after_counts[t] -= 1
        rated.append((shanten(after_counts, need_after), t))
        after_counts[t] += 1
    best_sh = min(sh for sh, _ in rated)
    top = [t for sh, t in rated if sh == best_sh]

    # 第二遍：听牌时先筛打点。**只在并列最优里筛**——「打点高但慢一向听」不该赢，
    # 那一条已经在第一遍筛掉了，这里不再动它。
    if points_of is not None and best_sh == 0 and len(top) > 1:
        pts = {t: points_of(t) for t in top}
        hi = max(pts.values())
        if hi > 0:
            top = [t for t in top if pts[t] == hi]

    # 第二遍半（2026-12-14）：**期望点数**。`value_of` 给了就按它筛，位置在有效牌
    # **之前**——只看枚数会把「少几枚但期望高很多」的牌筛掉。碰发打 2s 对打北就是
    # 这个形状：有效牌 8 对 10，但打完之后的期望是 24,437 对 18,345（比不碰的
    # 9,095 分别高 15,342 / 9,250）——混一色 + 混老头 + 对对和 + 宝 3 的路线
    # 只有这一层看得见。
    if value_of is not None and len(top) > 1:
        vals = {t: value_of(t) for t in top}
        best_v = max(vals.values())
        if best_v > 0:
            top = [t for t in top if vals[t] == best_v]

    # 第三遍比有效牌，第四遍在打点和枚数都并列时挑更靠边的听口。
    # 第四层跟着 `points_of` 走——V 关着时必须保持老行为。
    rated2 = []
    for t in top:
        after_counts[t] -= 1
        eff = effective_tiles(after_counts, need_after, seen)
        edge = (_wait_edge(after_counts, need_after)
                if (points_of is not None and best_sh == 0) else 0)
        after_counts[t] += 1
        rated2.append((eff, edge, t))
    best_eff = max(r[0] for r in rated2)
    pick = [r for r in rated2 if r[0] == best_eff]
    if len(pick) > 1:
        pick.sort(key=lambda r: (-r[1], r[2]))
    return pick[0][2], best_sh, best_eff


def _edge_of(t: int) -> int:
    """这张牌有多「靠边」。字牌 3、幺九 2、二八 1、中张 0。

    「没有别的信息时，听边上的牌」是老经验：边张和字牌别人更容易打出来，中张
    常常被当成搭子留在手里。

    这里只当**并列时的打破规则**用，不是完整的「出やすさ」模型——真要做，得算
    每张牌被人握在手里的概率，那是动态读牌那一层（设计稿第十二节最后一步）。
    """
    if t >= Z_START:
        return 3
    n = t % 9                       # 0..8，两端是幺九
    return 2 - min(n, 8 - n)        # 离端点越近越大


def _wait_edge(counts, need: int) -> int:
    """这手听牌有多靠边：取所有听牌张里最靠边的那一张。

    用 `max` 不用平均：两面听 1m/4m 只要有一面是边张就算——那面真摸到了就是边张。
    """
    return max((_edge_of(t) for t in winning_tiles(counts, need)), default=0)


def _best_tenpai_points(state, hand, need: int, melds, seen) -> tuple[bool, int]:
    """这手牌听牌时，按**剩余枚数加权**算期望点数，返回 (有没有役, 期望点数)。

    **只有听牌时问得出来。** 没听牌的手牌还没定型——能不能成三色、一通、混一色，
    这时候说不准，硬算出来是编的。调用方自己保证 `hand` 已经听牌。

    ## 为什么是期望，不是最高

    两面听经常只有一面能成役。用例：

        `345567m 4588p | 吃 456s`，听 3p/6p
        和 3p → 断幺 1 番 1500
        和 6p → 断幺 + 三色 2 番 2900

    取最高等于说「一定摸到 6p」——把**「不一定有」当成「一定有」**，`d_points`
    会系统性偏高。按每张听牌的剩余枚数加权（这里两面各剩 4 张 → 期望 2200），
    才是这手牌真值多少。

    `seen` 是全场可见（`counts_of(state.all_seen())`，**不含自己手牌**），
    剩余枚数 = `4 − 手牌里的张数 − seen`，和 `rule.effective_tiles` 同一个口径。

    宝牌不传：它不算役，传进去会把无役的手牌撑出番数，正好问错了问题。宝牌进账
    由 `points_delta` 单独算，两边不重叠。
    """
    me = state.me or 0
    has = False
    best = 0
    total = 0
    weight = 0
    for wt in winning_tiles(hand, need):
        r = score_hand(hand, melds, wt, is_tsumo=False, is_riichi=False,
                       seat_wind=state.seat_wind(me),
                       round_wind=state.round_wind(),
                       is_oya=(me == state.oya))
        if r["han"] > 0 or r["yakuman"] > 0:
            has = True
            if r["points"] > best:
                best = r["points"]
            n = max(0, 4 - hand[wt] - seen[wt])
            total += r["points"] * n
            weight += n
    if weight <= 0:
        # 听牌张全露过面了（杠出来的第四张之类）。这时候加权没意义，
        # 退回「最好那一面」——`has` 才是调用方要的主要答案。
        return has, best
    return has, round(total / weight)


def _yaku_after_tenpai(state, after_counts, discard: int, need_after: int,
                       kind: str, win_tile: int, consumed,
                       seen) -> tuple[bool, int]:
    """鸣完就听牌时，听的那些张有没有役、期望值多少点。

    做法：把「打完那一张」的 10 张手牌摆出来，再把这次副露拼进去，然后交给
    `_best_tenpai_points`。
    """
    me = state.me or 0
    hand = list(after_counts)
    hand[discard] -= 1

    melds = list(state.melds[me])
    melds.append({"kind": kind, "open": True,
                  "tiles": [win_tile] + list(consumed)})
    return _best_tenpai_points(state, hand, need_after, melds, seen)


def _is_yakuhai(state, me: int, t: int) -> bool:
    """这张牌能不能当役牌：三元牌永远算，风牌要看是不是自风或场风。

    `state.seat_wind` / `round_wind` 返回 0..3，风牌的种类 id 是 27..30
    （E S W N），减 27 正好对上。
    """
    if t >= 31:                                  # 白 / 发 / 中
        return True
    if t >= 27:
        return (t - 27) in (state.seat_wind(me), state.round_wind())
    return False


@dataclass
class _MeldTry:
    """一次鸣牌判定要用的共享量。

    这些量碰、吃、大明杠三条路都要用，而且只有在 `_try_meld` 里才算得出来
    （要 `state`，还要先算好 `seen` / `opps` / `base_pts`）。装成一个对象往下传，
    比串十几个位置参数清楚——**加一个判据维度时，也知道该挂在哪一段**：

        加一条形态限制   → `_meld_shape_blocked`
        改打点估计       → `_meld_points_of`
        改役种增益       → `_meld_yaku_gain`
        加一维增量       → `_meld_value`
        改「过不过线」   → `_meld_accept` 最后几行
    """

    state: object
    me: int
    need: int
    counts: list
    seen: list
    opps: tuple
    cfg: object                 #: MeldConfig，已被 plan 的三维倍数乘过
    plan: object
    before: int                 #: 鸣之前的向听
    menzen: bool
    base_pts: int               #: 鸣之前这手牌值多少点（估算基线）
    base_han: int               #: 鸣之前的预计番数
    dora_targets: list
    #: 手上（含副露、含赤）有几张宝牌。和 `dora_targets` 不是一回事——那个是
    #: 「指示牌指着哪几种牌」，长度只跟杠的次数有关；这个是「我手里有几张」。
    n_dora: int
    eff_before: int
    level: float                #: 攻守档位
    #: 这张牌是谁打的。破一发要它——「这一张是不是那家的立直宣言牌」得对得上人。
    target: int = -1


def _haitei_to_riichi(state, discarder: int) -> bool:
    """错海底的启动条件：若不副露、按当前摸牌顺序，海底牌将由立直家摸。

    当前这一手由 `discarder` 打出；没人鸣的话下一摸是 `discarder + 1`，其后
    每摸一次沿座位前进一家。牌山还剩 `left = wall_left(state)` 张可摸
    （`70 − n_tsumo`，与 `feat.wall_left` 同口径），海底是最后一张 → 它的
    摸牌者是 `(discarder + left) % 4`。`discarder < 0`（没有打牌者，例如
    自摸杠）或牌山已空 → False。
    """
    if discarder < 0:
        return False
    left = wall_left(state)
    if left <= 0:
        return False
    return bool(state.riichi[(discarder + left) % 4])


def _safe_after_count(opps, counts_after, cfg=None,
                      discard: int | None = None) -> float:
    """鸣完并打出 `discard` 之后，手里还剩多少「安全容量」（0 ~ 手牌张数）。

    2026-12-16 用户口径（替代旧版「只对已立直家、字牌一律算安全」的整数张数）：

    - **对全场三家**：每张牌对每家查 `OppView.danger(tile)`——数字牌按
      牌种 × 筋状态 × 巡目（z 曲线）；字牌按 m = 已见 + 自己手牌、
      n = 自己手牌 查 `danger.honor_danger`（m=4 暂记 0，见待办 10）。
    - **胜率模型加权**：每家乘 `meld._threat_weights(opps, cfg)`——
      立直 `riichi_threat`（0.85），其余按 `threat_p[副露数][该家已打牌数]`
      的听牌概率 × 副露宝牌加成，门清家被激进方压制。没立直的门清家不当作
      已听牌（`danger()` 是「假设已听牌」的表）。
    - 牌级风险 = 至少一家听牌并放铳的并集 `1 − Π_o(1 − w_o × min(1, d_o))`；
      该牌容量 = 无风险概率 `rest`。`n_safe_after = Σ 张数 × rest`。
    """
    if cfg is None:
        cfg = meld.current()
    counts = list(counts_after)
    if discard is not None:
        counts[discard] -= 1
    pairs = [(w, o) for w, o in meld._threat_weights(opps, cfg) if w > 0.0]
    if not pairs:
        return 0.0
    total = 0.0
    for tile, n in enumerate(counts):
        if n <= 0:
            continue
        rest = 1.0
        for w, o in pairs:
            d = min(1.0, max(0.0, o.danger(tile)))
            rest *= 1.0 - w * d
        total += n * rest
    return total


def _meld_han_after(t: "_MeldTry", kind: str, win_tile: int, after_counts,
                    discard: int, consumed) -> int:
    """鸣完、打掉 `discard` 之后，这手牌**能成的最高番数**（含宝牌）。

    `-1` = 算不出来（没听牌）。只有听牌时手牌才定型，能枚举和牌张逐张点番；
    没听牌时「能不能成三色」这种话说不准，硬给一个数是编的——和
    `_best_tenpai_points` 同一个理由。

    **取最高不取期望**：`target_han` 问的是「能不能做到」，是存在性问题。
    两面听只要有一面能成三番，这手牌就有能力达到三番；按期望算会把
    「有一面能做三番」的手牌误判成做不到。

    宝牌怎么数：`_dora_count` 给的是**鸣之前**手上（含已有副露）的宝牌，
    它已经包含这次要消耗的 `consumed`（那几张还在 `state.hand` 里），
    所以这里只补 `win_tile` 那一张——它是别人打的，不在 `state.hand` 中。
    """
    h = list(after_counts)
    h[discard] -= 1
    need_after = t.need - 1
    if need_after < 0 or shanten(h, need_after) != 0:
        return -1
    melds_new = list(t.state.melds[t.me])
    melds_new.append({"kind": kind, "tiles": [win_tile] + list(consumed)})
    me = t.state.me or 0
    best = 0
    for wt in winning_tiles(h, need_after):
        r = score_hand(h, melds_new, wt, is_tsumo=False, is_riichi=False,
                       seat_wind=t.state.seat_wind(me),
                       round_wind=t.state.round_wind(),
                       is_oya=(me == t.state.oya))
        if r["yakuman"]:
            return 99
        best = max(best, r["han"])
    if best <= 0:
        # 听牌但无役：这手牌根本不能和，番数就是 0（不是「算不出」）。
        return 0
    targets = {dora_from(ind) for ind in (t.state.dora_markers or ())}
    n_dora = _dora_count(t.state, t.me)
    if win_tile in targets:
        n_dora += 1
    return best + n_dora


def _dora_types_of(state):
    """`state.dora_markers` 的宝牌种类集合；替身 state 没有该属性时返回 None。

    2026-12-16 v1.0.7：`_meld_lost_han` / `_meld_open_han` 要把 dora 透传给
    `potential.lost_han_if_opened` / `open_han_if_opened`（线外宝牌惩罚）。
    真实 `State` 一定有 `dora_markers`（空 tuple 也走 `dora_types`，赤五恒为
    宝牌）；只有测试里的 SimpleNamespace 替身没有它，这时返回 None = 不传 dora
    （旧行为）。
    """
    markers = getattr(state, "dora_markers", None)
    return dora_types(markers) if markers is not None else None


def _meld_lost_han(t: "_MeldTry") -> float:
    """这一鸣会丢几番。**接线层**：门清判断 + 开关 + 风位，算法在 `potential`。

    `potential.lost_han_if_opened` 是纯函数（`开发记录.md` 0.9.48），拟合脚本
    `fit_meld.py --dump` 也要按门清口径算同一件事——两边不能各写一份。

    只在门清（`t.menzen`）时非零：已经副露的手牌，平和 / 一杯口早没了，再鸣一次
    也不会再降番。`MeldConfig.lost_han_shape=False` 时回到旧行为（只算立直 1 番）。
    2026-12-16 v1.0.7：补传 `dora=dora_types(state.dora_markers)`，丢番估算也吃
    线外宝牌惩罚（`_yaku_progress` 的 dora 透传）。
    """
    if not t.menzen:
        return 0.0
    if not t.cfg.lost_han_shape:
        return 1.0                  # 旧行为：门清只算立直那一番
    return potential.lost_han_if_opened(
        t.counts,
        seat_wind=t.state.seat_wind(t.me),
        round_wind=t.state.round_wind(),
        dora=_dora_types_of(t.state))


def _meld_open_han(t: "_MeldTry") -> float:
    """鸣掉之后**还剩**几番。**接线层**：门清判断 + 开关 + 风位，算法在 `potential`。

    只在门清（`t.menzen`）时算：`potential.han_split` 那一套是门清口径
    （`_r_of` 要求 `3*need+1` 张），已副露的手牌问「还剩几番」是另一件事。

    **不受 `lost_han_shape` 控制。** 那个开关管「丢番要不要按形状折算」，
    这一项是另一半（剩番）——它在人类回归里是唯一成立的那个方向
    （β = +0.989、z = 126，`开发记录.md` 0.9.50）。

    **`open_han_weight=0` 时直接返回 0，不花这笔钱。** `yaku_parts` 是整个
    副露判据里最贵的一步（`_r_of` 的 DFS），而默认配置不看这个量——每个候选
    都算一遍会把对局拖慢一大截，测出来的基线也就不是同一个东西了。

    **2026-12-11 23:2x 起默认就是 0**，所以默认路径上这里直接返回、`yaku_parts`
    根本不进来。原因是实测 `open_han` 在门清候选上几乎恒定（中位 1.93、
    `> 0` 占 100%），那一项只是恒定打折，已经并进 `route_cost_by_count[0]`，
    见 `meld.py` 的 `open_han_weight` 注释。

    2026-12-16 v1.0.7：补传 `dora=dora_types(state.dora_markers)`（与
    `_meld_lost_han` 同口径）。
    """
    if not t.menzen or not t.cfg.open_han_weight:
        return 0.0
    return potential.open_han_if_opened(
        t.counts,
        seat_wind=t.state.seat_wind(t.me),
        round_wind=t.state.round_wind(),
        dora=_dora_types_of(t.state))


def _meld_ctx(t: "_MeldTry", kind: str, after: int, has_yaku: bool = True,
              counts_after=None, han_after: int = -1,
              eff_after: int = 0, discard: int | None = None,
              yaku_progress_after: float = 1.0) -> MeldContext:
    """把局面翻成副露判据要的那几样。

    `counts_after` 是「鸣完之后还没打牌」的计数表，`n_safe_after` 要用它；
    `discard` 是鸣完要打出的那张（从 `counts_after` 里扣掉后算安全容量）；
    不给就按 0 处理（`late_tenpai_safe_min` 默认 0，不影响判据）。

    `yaku_progress_after` 是鸣后**未听牌**时的可副露役最大进度（0~1，
    `act._meld_value` 返回的第三项）；默认 1.0 = 无风险 / 不适用。
    """
    turn = t.state.turn
    return MeldContext(
        meld_kind=kind,
        #: **明副露组数，不含暗杠**（`state.n_open_melds`）：
        #: `state.melds` 里暗杠也占一格，但 `route_cost_by_count` /
        #: `meld_threshold_by_count` 标定的是「鸣牌前已有几副露」，暗杠不算。
        #: 用 `len(...)` 的话，一次暗杠会让下一次吃 / 碰走第 1 格
        #: （成本 1.05 / 门槛 1.3），而不是门清第 0 格（1.86 / 2.6）。
        #: 暗杠 + 吃碰混合时同理：n 只数明副露组，见 `test_act` 的回归钉。
        n_melds=t.state.n_open_melds(t.me),
        #: 鸣**之前**的向听数。`route_cost` 拿它当进度因子——听牌时放弃门清
        #: 贵，5 向听时便宜。早先这里没有这一项，两种情况用同一个数。
        shanten_before=t.before,
        #: 鸣完、打完一张之后的向听数。**同样没有判据消费它**，填上是为了让
        #: 探针能按「几向听 → 几向听」分组看 `d_speed`——那个跃迁才是
        #: `SPEED_SCALE` 的锚点，也是门槛该对标的刻度。
        shanten_after=after,
        #: 鸣之前 / 之后的有效进张。`d_speed` 自己用的是 `_MeldTry` 里那份
        #: （`_meld_value` 直接读 `t.eff_before`），这里填上**只是为了让 ctx
        #: 自洽**——2026-12-11 之前这两格从不赋值，探针（`probe_case.py`）
        #: 读出来永远是 0，看起来像「七对子的进张被算成 0」的 bug，其实是没填。
        #: 没有任何判据消费它，所以填与不填行为逐位相同。
        eff_before=t.eff_before,
        eff_after=eff_after,
        turn=turn,
        #: 精确算，见 `feat.wall_left`。`steal_last_tiles`（错海底）和
        #: `late_tenpai_tiles`（形听）的触发点都吃这个数。
        tiles_left=max(0, wall_left(t.state)),
        gives_tenpai=(after == 0),
        #: 鸣后未听牌时的可副露役最大进度（0~1）；听牌时不用它（听牌无役由
        #: `has_yaku_after=False` 直接清零速度与定型）。默认 1.0。
        yaku_progress_after=yaku_progress_after,
        #: 宝牌多 → 副露后照样有打点，门清那份期权没那么金贵。
        dora=_dora_count(t.state, t.me),
        #: 门清变副露丢掉的番数。立直 1 番必失，其余按 `potential.yaku_parts`
        #: 的进度折算（见 `_meld_lost_han`）；已副露的手牌是 0。
        lost_han=_meld_lost_han(t),
        #: 鸣完之后还剩几番（门清口径）。`route_cost` 拿它做减免——
        #: 剩的番多说明这份「放弃门清」的期权本来就不金贵。`open_han_weight=0`
        #: 时这里是 0（`_meld_open_han` 直接短路），路径不变。
        open_han=_meld_open_han(t),
        #: 鸣完之后有没有役。`False` 的话宝牌不该减免路线成本——
        #: 那手牌根本不能和，宝牌再多也没用。判不出来时传 True（保守）。
        has_yaku_after=has_yaku,
        #: 本局至少要几番，0 = 没要求。只在最后一局非零（`planner.demand`）。
        #:
        #: **2026-12-09 00:35 起有消费者了**：`should_meld` 拿 `han_after`
        #: 和它比，到不了就硬拒（设计稿 8.3）。`han_after < 0`（没听牌、
        #: 算不出番数）时不判——那一层交给 `d_points` 的潜力差。
        target_han=t.plan.target_han,
        #: 破一发：当前有立直家的一发仍有效（完整窗口，见 `state.ippatsu_live`）。
        ippatsu_window=any(getattr(t.state, "ippatsu_live", ())),
        #: 错海底：若不副露、按当前摸牌顺序海底将由立直家摸。
        haitei_riichi=_haitei_to_riichi(t.state, t.target),
        #: 鸣完、打出 `discard` 后手里的安全容量（全场三家 × 威胁权重 × 危险度）。
        n_safe_after=(_safe_after_count(t.opps, counts_after, t.cfg, discard)
                      if counts_after is not None else 0.0),
        #: 鸣完打掉一张之后能成的最高番数。`-1` = 没听牌、算不出
        #: （见 `_meld_han_after`）。只在 `target_han > 0` 时算。
        han_after=han_after,
        #: 场况危险度（`meld.stress_of` 的概率并集，0~1）。`tenkei` 和
        #: `route_cost` 各拿它做一笔修正，见 `tenkei_stress` / `route_cost_stress`。
        #: `_MeldTry.opps` 来自 `feat.opp_view`，`riichi` / `n_melds` /
        #: `n_discards` / `dora_in_melds` 四个字段齐全，`_threat_weights` 直接用。
        stress=meld.stress_of(t.opps, getattr(t, "cfg", None)),
    )


def _meld_shape_blocked(t: "_MeldTry", kind: str, win_tile: int) -> bool:
    """形态限制：这门手艺要不要做。**必须放在 V 之前判。**

    跟值不值（V）不是一个层次——一套判据在「吃不吃」两种形态之间根本没有
    可比性，所以先按形态筛，再算分。
    """
    if kind == "chi" and not t.cfg.allow_chi:
        return True
    if kind == "pon" and t.cfg.pon_requires_yakuhai and not _is_yakuhai(
            t.state, t.me, win_tile):
        return True
    return False


def _meld_points_of(t: "_MeldTry", after_counts, melds_new, tile: int) -> int:
    """打掉 `tile`、听牌之后**期望**摸到多少点。

    **只在真的听牌时才放弃打点低的打法**，不听牌返回 0——那一层由向听管。
    惰性：`_post_meld_choice` 只在「并列最优且听牌」时才调它。
    """
    h = list(after_counts)
    h[tile] -= 1
    if shanten(h, t.need - 1) != 0:
        return 0
    _, pts = _best_tenpai_points(t.state, h, t.need - 1, melds_new, t.seen)
    return pts


def _meld_yaku_gain(t: "_MeldTry", kind: str, win_tile: int, after_counts,
                    discard: int, after: int, consumed) -> tuple[bool, float, float]:
    """`d_points` 里「役种变化」那一块。返回 `(鸣完有没有役, 加多少点, 鸣后进度)`。

    `yaku_prog` 是鸣后**未听牌**时的可副露役最大进度（0~1），供 `should_meld`
    把速度项与定型项按进度折算；听牌时固定 1.0（听牌无役由 `should_meld`
    按 `has_yaku=False` 直接清零）。

    两条来源：

    - **听牌了**：`_yaku_after_tenpai` 按枚数加权算准，减去 `base_pts`。
    - **没听牌**：算不出番数，改用役潜力分的**前后差值**换算成点数。补这一项是
      因为「三向听→两向听」这种又远又小的副露 `d_points` 一分不涨，全靠
      `d_speed` 推，而 `route_cost` 到远处又便宜，等于鼓励乱鸣。

    ## 潜力分要做差，必须先按 need 归一

    `yaku_value` 里的断幺那一项是 `a × t × r`，而 `r` 数的是「need 个面子 + 1 个
    雀头」的搭子总分——**块数越多分数越高**。同一手牌 need 从 4 降到 3，它就从
    3.75 掉到 2.75，每少一块掉约 1.0，跟牌好牌坏无关。

    直接做差，等于每副露一次就自动扣一笔：实测 0 组 −137 点、1 组 −197 点，
    换算成 V 是 −0.20，恰好等于门槛本身。**副露越多扣得越狠，三副露永远出不来。**

    所以两边都先除以 need，只留「每块面子的平均潜力」再做差。修完同一批样本
    从 −137 / −197 变成 +5 / +40——符号正了，而且 1 组比 0 组高，这符合牌理：
    烂块已经被前面的副露吃掉了，剩下的块平均更好。
    """
    has_yaku = True
    yaku_pts = 0.0
    yaku_prog = 1.0

    if after <= 0:
        has_yaku, best_pts = _yaku_after_tenpai(
            t.state, after_counts, discard, t.need - 1, kind, win_tile,
            consumed, t.seen)
        # 基线有三种来源，见 `_try_meld` 里 `base_pts` 那段。**已副露又没听牌
        # 时它是 0，而且这里不该判**——那种手牌估不出鸣之前的番数，硬减 0
        # 等于白送。
        if t.menzen or t.before <= 0:
            yaku_pts = meld.yaku_points(best_pts, t.base_pts)
        #: **听牌但所有和牌张都无役 → 这一手现在和不了。**（2026-12-12 19:37，0.9.215；
        #: 2026-12-16 用户口径已改）
        #:
        #: `_yaku_after_tenpai` 是精确判据：枚举每个和牌张点番，`has_yaku=False`
        #: 就是「一张都没有役」。
        #:
        #: **历史（已作废）**：旧口径在这里 `yaku_pts -= yaku_risk_pts` 满格扣 4000，
        #: 靠 d_points 把 V 压到过不了门槛（`efea5834` 东2局那手碰 5p 听 3s/6s
        #: 无役，`d_speed=4.515` 把 V 顶到 2.925 就是这么被拦住的）。
        #:
        #: **2026-12-16 用户口径**：听牌无役不再扣 `yaku_risk_pts`，改为
        #: 1. 打点项记**正的形听打点** `mumyaku_tenpai_pts / max(1.0, 剩余巡目)`，
        #:    剩余巡目 = `potential.current().yaku_turns_total − state.turn`
        #:    （默认 17.5 − 巡目，下限 clamp 到 1.0）；`mumyaku_tenpai_pts=0` 时不给；
        #: 2. `should_meld` 把速度项与定型项清零（听牌无役 = 不能和，不算收益）。
        #: 形听罚符那一半仍由 `late_tenpai_bonus` 负责，默认 0 = 不给分。
        #: 听牌有役仍走上面的 `yaku_points`，行为不变；`yaku_prog` 固定 1.0。
        if not has_yaku:
            yaku_pts += t.cfg.mumyaku_tenpai_pts / max(
                1.0, potential.current().yaku_turns_total - t.state.turn)

    if after > 0:
        melds_now = list(t.state.melds[t.me])
        flat_now = [x for m in melds_now for x in m["tiles"]]
        flat_after = flat_now + [win_tile] + list(consumed)
        b13 = list(t.counts)
        if t.state.drawn is not None and b13[t.state.drawn] > 0:
            b13[t.state.drawn] -= 1
        after_hand = list(after_counts)
        after_hand[discard] -= 1
        #: 同样**不加 `27 +`**，见 `_kan_try` 里那段说明。
        sw = t.state.seat_wind(t.me)
        rw = t.state.round_wind()
        #: 混全带 / 纯全带的两个入参（2026-12-16 修）：开局第一张表宝、这份
        #: 手牌区仍含赤的种类。`b13` 是鸣前打掉的 13 张、`after_hand` 是鸣后
        #: 打掉 discard 的手牌区——与 `yaku_parts` 拿到的 counts 同一份口径。
        _cd = _chanta_dora_of(t.state)
        #: 结构化副露要传：平铺的 `flat_now` 分不出碰和暗杠，三暗刻那一项
        #: 就指着 `kind` 字段。新鸣的这组是碰/吃/大明杠，都算明刻，所以
        #: `kind` 原样传 `pon`/`chi`/`daiminkan` 就是对的。
        melds_after = melds_now + [{"kind": kind,
                                    "tiles": [win_tile] + list(consumed)}]
        #: **无役风险（2026-12-12，0.9.210；2026-12-16 扩展）**：鸣后没听牌时，
        #: 听牌那条精确判（`_best_tenpai_points`）用不上——它自己写着「没听牌的
        #: 手牌还没定型，硬算出来是编的」。这里改用连续刻度：
        #: `1 − 可副露役最大进度`（`potential.open_yaku_progress`），进度越低
        #: 越可能无役。折成点数走 `d_points`，**不做硬闸**（理由见
        #: `MeldConfig.yaku_risk_pts`）。默认 4000（0.9.212），置 0 = 逐位不变。
        #:
        #: **必须无条件算**（只看 `after > 0`）：`potential_pts_per_point=0` 时
        #: 潜力分不参与、`yaku_risk_pts=0` 时罚分为 0，但同一份进度还要返回给
        #: `should_meld`，把速度项与定型项按 `prog` 折算（2026-12-16 用户口径）。
        yaku_prog = open_yaku_progress(
            after_hand, flat_after, len(melds_now) + 1, melds_after,
            seat_wind=sw, round_wind=rw,
            dora=dora_types(t.state.dora_markers), turn=t.state.turn,
            chanta_dora=_cd,
            hand_red_kinds=_hand_red_kinds_in(t.state, after_hand))
        if t.cfg.yaku_risk_pts:
            yaku_pts -= t.cfg.yaku_risk_pts * (1.0 - yaku_prog)
        #: 潜力分只在 `potential_pts_per_point` 非零时算（保持原行为）；
        #: 关掉时上面那份进度照样返回。
        if not t.cfg.potential_pts_per_point:
            return has_yaku, yaku_pts, yaku_prog

        v_before = yaku_value(b13, flat_now, len(melds_now), sw, rw,
                              melds=melds_now,
                              dora=dora_types(t.state.dora_markers),
                              turn=t.state.turn,
                              chanta_dora=_cd,
                              hand_red_kinds=_hand_red_kinds_in(t.state, b13))
        v_after = yaku_value(after_hand, flat_after, len(melds_now) + 1, sw, rw,
                             melds=melds_after,
                             dora=dora_types(t.state.dora_markers),
                             turn=t.state.turn,
                             chanta_dora=_cd,
                             hand_red_kinds=_hand_red_kinds_in(t.state, after_hand))
        #: 归一化用的除数：还差几个面子。最少按 1 算，避免 need=0 时除零
        #: ——四副露之后再鸣，`need` 已经是 0，那一档本来也不该进来。
        nb = max(1, 4 - len(melds_now))
        na = max(1, 4 - (len(melds_now) + 1))
        #: **只收惩罚，不送奖励**（2026-12-10 新基线，`potential_up_scale=0`）。
        #:
        #: 正的差值默认不给分：那一半实测占 75% 的候选、中位只有 34.7 点，形状是
        #: 「几乎每个鸣牌都加一点」，实质是把门槛降了约 0.1。整块关掉会连惩罚
        #: 一起丢（三项指标同向变差），而只留惩罚比全留更好——三轮 600 场 A/B
        #: 见 `MeldConfig.potential_down_scale`，合并 1,200 场顺位 t −2.33。
        #:
        #: 两个 scale 还留着，是因为 `simple.py 150 all` 在同一批 9700 种子上
        #: 从 2.52 掉到 2.59，和 A/B 结论相反。要拿 9700 池的 600 场配对把这件事
        #: 查清之后再删。为什么正负要分开的详细理由见 `potential_up_scale`。
        _diff = v_after / na - v_before / nb
        _scale = (t.cfg.potential_down_scale if _diff < 0
                  else t.cfg.potential_up_scale)
        yaku_pts += _diff * _scale * t.cfg.potential_pts_per_point

    return has_yaku, yaku_pts, yaku_prog


def _meld_value(t: "_MeldTry", kind: str, win_tile: int, after_counts,
                discard: int, after: int, eff: int,
                consumed) -> tuple[MeldValue, bool, float]:
    """造出这一手的三维增量。**加一维就加在这个构造里。**"""
    has_yaku, yaku_pts, yaku_prog = _meld_yaku_gain(
        t, kind, win_tile, after_counts, discard, after, consumed)

    after_hand = list(after_counts)
    after_hand[discard] -= 1

    #: **期望点数差**（2026-12-14）。`value.hand_value` 直接问「这手牌最后值多少
    #: 点」，所以「退向听换大牌」的路线第一次有了地方挂。前提是 `deep2` 开着：
    #: 2 向听那一档默认返回 0，不开等于这一维恒 0。
    #:
    #: 成本：只在 `value_weight > 0` 时算。`niishanten_value` 一次约 300 次
    #: `tenpai_value`（十几毫秒），一局鸣牌判定十几次，量级可接受；默认 0 时
    #: 一分不花、逐位不变。
    d_value = 0.0
    if t.cfg.value_weight:
        vcfg = replace(value.current(), deep2=True)
        wl = wall_left(t.state)
        #: **必须用「假设已经鸣了」的那份局面**：`tenpai_value` 算和牌点数走
        #: `state.melds`，拿碰前的 state 去算碰后的手牌，算出来是门清的番数，
        #: 差一整组副露（实测把 `d_value` 从 +15,342 翻成 −7,414）。
        st_after = t.state.copy_with(hand=ids_of(after_hand), drawn=None,
                                     drawn_red=False)
        st_after.melds[t.me] = list(t.state.melds[t.me]) + [
            {"kind": kind, "open": True, "tiles": [win_tile] + list(consumed)}]
        d_value = (value.hand_value(st_after, after_hand, t.need - 1, wl, vcfg)
                   - value.hand_value(t.state, t.counts, t.need, wl, vcfg))

    #: 速度增量。`turn` 一传，`speed_gain` 就改走和率差分
    #: （`winrate.speed_delta`）——这是「把 winrate 接进 d_speed」三处里的第二处。
    #: 不传 `turn` 的旧调用（测试、手工）逐位不变。
    #:
    #: **宝牌不再放大它**（2026-12-10 删掉 `dora_speed_boost`，理由和两组实测
    #: 见 `MeldConfig` 里那段记录）。宝牌属于打点那一维，借道速度是打点模块没
    #: 设计好时的权宜。删掉之后 `d_speed` 只剩纯和率改善，才能和 `d_points`
    #: 用一组权重比较量纲。
    speed = meld.speed_gain(t.before, after,
                            eff_before=t.eff_before, eff_after=eff,
                            turn=t.state.turn, cfg=t.cfg)

    #: **`dora_speed_boost` 2026-12-11 删掉了**（字段和这段逻辑一起）。0.9.106 两个
    #: 口径都判 0 更好，留一个永远为 0 的字段只会让下次 A/B 的人以为它还生效。
    #: 要复跑那段实验，见 `meld.MeldConfig` 里保留的推理历史和恢复步骤。

    #: **定型收益已经搬走了**（2026-12-10，见 `meld.tenkei_gain`）。它从来不是
    #: 「速度」：同一决策点里所有候选拿到同一个值，对「选哪个候选」零贡献，实际
    #: 作用是按 `(向听, 巡目)` 移动门槛。留在这里会让 `d_speed` 同时承载「和率
    #: 改善」和「门槛偏置」两种语义，`speed_weight` 一分就再也拆不开。
    #:
    #: 搬走是**逐位等价**的：`should_meld` 里按 `tenkei_gain(...) × speed_weight`
    #: 加回 `V`，和原来 `(A + B) × speed_weight` 完全一致。
    #:
    #: 于是下面这行出来的 `d_speed` 只剩纯和率改善——`winrate.speed_delta` 的
    #: `SPEED_SCALE × Δlogit(P)`。这才能和 `d_points` 用一组权重比较量纲
    #: （`开发记录.md` 0.9.104 待办 1）。

    v = MeldValue(
        #: 三项：向听推进 + 进张变化 + 待牌质量，见 `meld.speed_gain`。
        #: `eff` 已经是对**打完之后的** 10 张算出来的——听牌时它就是和牌张剩几张
        #: （两面 8 / 嵌张 4 / 单吊 3）；没听牌时和 `eff_before` 同口径，能直接减。
        d_speed=speed,
        #: 两块：宝牌进账（被鸣的那张是宝牌，1 番）＋役种变化（见
        #: `_meld_yaku_gain`）。都不含「破门清」——那是 `route_cost` 的账，
        #: 两边都算过一次 V 就崩了。
        d_points=(meld.points_delta(win_tile, t.dora_targets, t.menzen, t.base_han)
                  + yaku_pts),
        #: 安全容量的变化，见 `meld.safety_gain`。**没人立直 / 没人三副露时是 0**
        #: ——那时候谈退路没意义。所以守的时候它才负得明显，攻的时候压根没有。
        d_safety=meld.safety_gain(t.counts, after_hand, t.opps, t.cfg),
        d_value=d_value,
    )
    return v, has_yaku, yaku_prog


def _meld_accept(t: "_MeldTry", kind: str, win_tile: int, after_counts,
                 banned, consumed) -> tuple[bool, int | None]:
    """值不值得鸣，以及鸣完打哪张。返回 `(要不要鸣, 打哪张)`。

    **打哪张在判鸣的时候一并定下来。** `after` 和有效牌都得按**打完之后的**
    10 张算：原来先按 11 张估一个，等真鸣了再另外挑一张打，两处不是同一张时
    那个估算就不成立了——而且会系统性偏高（估的时候总按最优那张算）。

    判据交给 `meld.should_meld`：
        V = Δspeed×w + Δpoints×w + Δsafety×w − route_cost − defend_penalty×档位

    **老整数门槛已删**（`MELD_MIN_DROP_*` / `MELD_ALLOW_TENPAI`，0.9.231）：
    它只服务 `MeldConfig.enabled=False` 的对照档，而那个档位已经不是干净基线。
    """
    if _meld_shape_blocked(t, kind, win_tile):
        return False, None

    #: 这次副露拼进手牌之后的样子。`_best_tenpai_points` 和 `_post_meld_choice`
    #: 的打点那一层都要用它——少拼一组，算出来的番数就是错的。
    melds_new = list(t.state.melds[t.me])
    melds_new.append({"kind": kind, "open": True,
                      "tiles": [win_tile] + list(consumed)})

    #: **鸣完打哪张：走特征层还是走老的三遍硬筛。**
    #:
    #: `state_after` 是「假设已经鸣了」那份局面——手里 11 张、副露多一组。
    #: `need` 是 property（`4 - len(melds[me])`），所以不用另传；`seen` / `opps`
    #: 由 `feat.discard_options` 按 `extract` 的同口径自己造。
    #:
    #: **默认关**（`MeldConfig.post_meld_feat`）：`off` 档也走到这里（它关的是
    #: 分数判据，`_try_meld` 那条老整数门槛路照跑），打开就是改基线。
    state_after = None
    if t.cfg.post_meld_feat:
        state_after = t.state.copy_with(
            hand=_tiles_of(after_counts), drawn=None, drawn_red=False)
        state_after.melds[t.me] = melds_new

    #: **`d_value` 用的那份「假设鸣了」的局面**，和上面那个 `state_after` 分开。
    #: 原因：`_post_meld_choice` 一旦收到 `state_after` 就切到新路并直接 return，
    #: `value_of` 那一层根本走不到——2026-12-14 第一次接线就是这么失效的
    #: （所有档都还是打北）。这个变量只喂 `value.hand_value`，不进参数。
    value_state = state_after
    if value_state is None and t.cfg.value_weight:
        value_state = t.state.copy_with(
            hand=_tiles_of(after_counts), drawn=None, drawn_red=False)
        value_state.melds[t.me] = melds_new

    # 打点那一层。老版在 `use_v=False` 时避开它，只为保持老行为；老门槛删掉之后
    # 只剩这一条路，直接给。
    points_of = lambda tile: _meld_points_of(t, after_counts, melds_new, tile)
    #: **打哪张的期望点数**（2026-12-14）。只在 `value_weight` 开着时算——每个
    #: 候选一次 `niishanten_value`（十几毫秒），默认关着一分不花。
    value_of = None
    if t.cfg.value_weight:
        _vcfg = replace(value.current(), deep2=True)
        _wl = wall_left(t.state)

        def value_of(tile):
            h = list(after_counts)
            h[tile] -= 1
            return value.hand_value(value_state, h, t.need - 1, _wl, _vcfg)

    choice = _post_meld_choice(
        after_counts, t.need - 1, t.seen, banned, points_of=points_of,
        state_after=state_after, value_of=value_of,
        # 新路的权重和平时打牌同一份（含场况和和率层）。老路不看这个参数。
        weights=_speed_weights(_plan_weights(t.plan, t.state), t.plan))

    if choice is None:
        return False, None
    discard, after, eff = choice

    v, has_yaku, yaku_prog = _meld_value(t, kind, win_tile, after_counts,
                                         discard, after, eff, consumed)
    #: 番数门槛那一层：**只有本局真有要求时才花这笔钱**（枚举和牌张逐张点番）。
    han_after = (_meld_han_after(t, kind, win_tile, after_counts, discard, consumed)
                 if t.plan.target_han > 0 else -1)
    #: **`goals` 的跨档加成（2026-12-09）。** 鸣完的番数够到比最近档更远的档位，
    #: 说明这一鸣升的位次更多、价值更大——给打点那一维加成，让「鸣一手够逆一」
    #: 和「鸣一手只够逆三」区别开。只加 `d_points`：番数门槛还是硬拒（见
    #: `should_meld` 里的 `han_after < target_han`），这里说的是「过了门槛之后值多少」。
    if han_after > 0 and t.plan.goals:
        _near = t.plan.goals[0]
        _far = None
        for _g in t.plan.goals:
            if han_after >= _g.han:
                _far = _g
        if _far is not None and _far.place < _near.place:
            _up = _near.place - _far.place
            v = replace(v, d_points=v.d_points * (1.0 + t.cfg.goal_up_bonus * _up))
    #: 未听牌时把「可副露役最大进度」传给 ctx，让 `should_meld` 按
    #: `1 − 无役风险 = prog` 折算速度项与定型项（2026-12-16 用户口径）。
    #: 听牌时 `_meld_yaku_gain` 固定返回 1.0，且系数由 `gives_tenpai` /
    #: `has_yaku_after` 决定，不读这个值。
    ok = should_meld(v, _meld_ctx(t, kind, after, has_yaku,
                                  counts_after=after_counts,
                                  han_after=han_after,
                                  eff_after=eff, discard=discard,
                                  yaku_progress_after=yaku_prog),
                     t.cfg, t.level).take is True
    return ok, discard


def _meld_prepare(state, tile: int, counts) -> "_MeldTry | None":
    """把这次判定要用的量一次算齐。返回 `None` 表示这张不该判（听牌且不判鸣）。

    **为什么一次算齐**：`seen` / `opps` / `base_pts` / 攻守档位 / 三维倍数这几样，
    碰和吃两条路都要，而且每个候选都重算的话是白白多算几遍（三家 × 34 种牌 ×
    四个候选）。

    每一样为什么要它，都写在各条上面——**加一个判据维度就在这里加一行**。
    """
    me = state.me or 0
    need = state.need

    #: 拿当前的副露配置。`MeldConfig.enabled=False` 时 `should_meld` 直接返回
    #: 「不鸣」——这就是「把副露层整个关掉」的 A/B 手段。
    mcfg = meld.current()

    before = shanten(counts, need)
    #: **海底牌不能吃碰**（2026-12-10）。牌山摸空之后，最后那张打出来（河底）
    #: 别人**只能荣和**，没人就流局——吃碰一律不合法。引擎会把 chi / pon /
    #: daiminkan 从 `legal_actions` 里摘掉，我们照旧报出去就是「请求了不被允许
    #: 的动作」（`[map]`）。
    #:
    #: **杠那边早就有一条**（`_kan_decide` 开头的 `wall_left(state) <= 0` 早退，
    #: 2026-12-08 那个 `[map]` 就是它），吃碰一直漏着——`meld_when_tenpai`
    #: 一打开，晚巡也开始判鸣，才在 4,800 半庄里冒出 9 次，`turn` 全在 16~18。
    if wall_left(state) <= 0:
        return None
    #: **已立直的手牌不能副露。** 立直之后只能自摸 / 荣和，吃碰杠（暗杠有例外，
    #: 但那条不走这里）全都不行。这条以前没显式写——`meld_when_tenpai = False`
    #: 时听牌早退顺带把它拦住了（立直必然听牌），开关一打开就露出来：
    #: 2026-12-10 的 A/B 里 6 次 `[map]` 报错全是「已立直还想碰」，`legal` 只给
    #: 了 hora / none。
    if state.riichi[me] or state.riichi_pending:
        return None
    # 听牌之后默认不判鸣。「别拆自己的形」是 0.2 的权宜，不是规则——有些鸣牌
    # 能把听牌换成**更大的牌**：`24m 99m FFF` + 两组碰，听 3m 是 2 番 2000；
    # 碰 9m 之后变对对和 + 双役牌 4 番 7700。那种该由 V 判，不该一道闸全砍。
    #
    #: **`mcfg.enabled` 必须一起看**（2026-12-10）。`meld_when_tenpai` 本来默认
    #: `False`，所以只有一个条件也不会出事；它一改成默认 `True`，`off` 档
    #: （`meld.configure(enabled=False)`，其余字段取类默认）就会在听牌时不再早退，
    #: 走进 `_try_meld` 里那条**老判据**分支——`off` 基线当场从 27.7% 和了率掉到
    #: 21.8%，还报了一次决策层异常。这条闸属于 V 判据，模块关着时它也不该生效。
    if before <= 0 and not (mcfg.enabled and mcfg.meld_when_tenpai):
        return None

    menzen = not state.melds[me]

    #: 全场可见的牌，**34 维计数表**。`state.all_seen()` 给的是一张张牌 id 排成
    #: 的长列表（长度随牌河变化，常常不到 34），直接拿去 `seen[x]` 会 IndexError，
    #: 就算不炸也是「第几个出现过的牌」而不是「这种牌出现过几张」。`feat` 和
    #: `rule.pick_discard` 那两处都套了 `counts_of`，这里也一样。
    #:
    #: 猜听牌张的剩余枚数、挑「鸣完打哪张」都要它，所以放在这两件事之前算。
    seen = counts_of(state.all_seen())

    #: 三家的对手视角，按相对座位（下家 → 对家 → 上家）。`d_safety` 要用它算
    #: 「手里能安全打出去的容量」。
    opps = opp_views(state)

    #: 役种变化的基线：鸣之前这手牌值多少点。
    #:
    #: - **听牌**：枚举和牌张算得准。用例「`24m 99m FFF` 碰 9m」那种
    #:   「2 番变 4 番」全靠这个基线，不然差值里混着「立直那一番」的假数。
    #: - **没听牌 · 门清**：只能退回立直那一番——那是门清手牌「本来就能拿」的。
    #: - **没听牌 · 已副露**：估不出来（手里已经有一批成型面子，可拆可留），
    #:   留 0，`_meld_yaku_gain` 里也不判这一项。
    base_pts = 0
    if before <= 0:
        _, base_pts = _best_tenpai_points(state, counts, need,
                                          state.melds[me], seen)
    elif menzen:
        base_pts = hand_points(1, 30, is_oya=(me == state.oya),
                               is_tsumo=False)["total"]

    # 鸣牌要读**当下**的档位，不能读上一手打牌时存下的那份——中间隔了别人
    # 整一圈，他那一巡才立直的话读到的还是 0。`advance` 只看公开事实
    # （他家立直 / 三副露 / 牌山），够用。
    st = scope.advance(state, scope.load(state))
    scope.save(state, st)
    level = st.level

    # 场况塌缩成标量往下渗（设计稿第八节）。三维权重是**倍数**，乘在
    # `MeldConfig` 自己的权重上——planner 只说往哪边挪多少倍，量纲归这边：
    # `d_speed` 是向听单位、`d_points` 要除 `POINTS_PER_UNIT`、`d_safety` 是
    # 危险度积分，三套量纲根本不是一回事。
    plan = planner.from_state(state)
    #: 鸣牌的速度权重默认走**单侧收缩**（`one_sided`）：人类中局是倒 U——落后少鸣、
    #: 领先也略少鸣（`开发记录.md` 0.9.72）。`_weights` 给的是直线（领先 `speed>1`
    #: = 多鸣），所以单侧模式下只把 `w>1` 那一侧翻成收缩、落后侧原样保留。
    #: 关掉它（`PlanConfig.gain_meld_one_sided=False`）就是普通线性增益，两侧都按
    #: `1 + g(w−1)`——2026-12-13 提出来的扫参开关，默认 True 行为不变。
    #: `points` / `safety` **不跟** `gain_meld`：人类没测过鸣牌那两维的场况敏感度，
    #: 只动有证据的那一维。
    _s = planner._gain(plan.speed, plan.gain_meld,
                       one_sided=plan.gain_meld_one_sided)
    if _s != 1.0 or plan.points != 1.0 or plan.safety != 1.0:
        mcfg = replace(mcfg, situation_gain=mcfg.situation_gain * _s,
                       points_weight=mcfg.points_weight * plan.points,
                       safety_weight=mcfg.safety_weight * plan.safety)

    #: 宝牌目标，**带重数**——二重的意思是两张指示牌都指向同一张牌，
    #: 所以这里必须是 list 不是 set，否则二重宝牌只算得出一番。
    dora_targets = [dora_from(ind) for ind in state.dora_markers]
    #: 手上（含副露、含赤）几张宝牌。**只走打点那一维**：`base_han` 用它算番数基线，
    #: `points_delta` 用它算「被鸣的那张是宝牌」的进账。2026-12-10 之前它还被
    #: `dora_speed_boost` 乘进 `d_speed`，那条路已经删了（见 `MeldConfig` 里那段）。
    n_dora = _dora_count(state, me)
    #: 鸣之前手牌的预计番数。门清按立直算（+1），宝牌数照实计。
    #: 役种没算——这种粗估对「增量」够用，因为增量里只有宝牌和门清在变。
    base_han = (1 if menzen else 0) + n_dora

    #: 鸣**之前**的有效牌数。所有候选共用一份，算一次就够。
    #:
    #: 和 `_post_meld_choice` 返回的「打完之后的」是同一个口径——都是「摸到哪些牌
    #: 能让向听降，这些牌还剩几张」。两边相减才是「进张变化」，只有一边是绝对值。
    eff_before = effective_tiles(counts, need, seen)

    return _MeldTry(
        state=state, me=me, need=need, counts=counts, seen=seen, opps=opps,
        cfg=mcfg, plan=plan, before=before, menzen=menzen, base_pts=base_pts,
        base_han=base_han, dora_targets=dora_targets, n_dora=n_dora,
        eff_before=eff_before,
        level=level,
    )


def _try_meld(state, tile: int, target: int) -> dict | None:
    """能不能鸣这张。**这个函数只管三条路怎么走**：大明杠 / 碰 / 吃。

    判据全在下面的小函数里，要改哪一块、要加一维，看 `_MeldTry` 的 docstring 那张表。
    一句话版本：

        准备量   `_meld_prepare`
        形态筛   `_meld_shape_blocked`
        打点估计 `_meld_points_of`
        役种增益 `_meld_yaku_gain`
        三维增量 `_meld_value`
        过不过线 `_meld_accept`

    设计稿那条总原则是「除了规则都是权重」，这里还是门槛不是权重：等真的估值
    函数接进来，`_meld_accept` 最后那行换成「打得多少分、过零线没有」。
    先记在这里，别把这个 if 当成设计。
    """
    me = state.me or 0
    #: **只拦非法值，不拦「已经鸣多了」。**
    #:
    #: 原来是 `if state.need <= 1: return None`——三组副露之后一刀切掉第四组。
    #: 人类牌谱里 3 组+ 占 3.08%，bot 一直是 0.0%，差距就卡在这道闸上：不是
    #: 判据说「不值得」，是根本没让它判。
    #:
    #: 现在 0~4 全部放行，让下游的 V 自己判。真正走不通的那一档是 `need == 0`
    #: ——四组副露之后手里只剩一张单吊，碰要两张同牌、吃要两张搭子，都凑不出来，
    #: `_meld_prepare` 之后那几条分支自然进不去，不用在这里挡。
    if not 0 <= state.need <= 4:
        return None
    counts = state.my_counts()

    # 大明杠走自己那套软锁，和碰吃的「向听要降」不是一回事：杠不改向听，
    # 它买的是新宝牌和岭上牌，所以判据是「值不值得现在加速」，见 `_daiminkan_ok`。
    # 海底同样不能大明杠（岭上摸不到牌）。
    if counts[tile] == 3 and wall_left(state) > 0 and _daiminkan_ok(state, tile):
        return {"type": "daiminkan", "actor": me, "target": target,
                "pai": _pai_name(tile, state.last_dahai_red),
                "consumed": _with_red(tile, 3,
                                      tile in state.hand_red_kinds)}

    t = _meld_prepare(state, tile, counts)
    if t is None:
        return None
    t.target = target

    # 碰：手里两张以上
    if counts[tile] >= 2:
        c2 = list(counts)
        c2[tile] -= 2
        # 食替要在挑打牌之前就告诉它，否则挑中一张不能打的等于白算。
        banned = meld.forbidden_after({"kind": "pon", "tiles": [tile] * 3})
        ok, discard = _meld_accept(t, "pon", tile, c2, banned, [tile, tile])
        if ok:
            state.pending_discard = discard
            return {"type": "pon", "actor": me, "target": target,
                    "pai": _pai_name(tile, state.last_dahai_red),
                    #: `counts[tile] == 2` 才是「两张全拿光」，赤必在其中；
                    #: 手里还有第三张时不标——碰的是哪两张无从知道，而剩下的
                    #: 普通五一定够两张，写全普通五照样合法。
                    "consumed": _with_red(
                        tile, 2,
                        tile in state.hand_red_kinds and counts[tile] <= 2)}

    # 吃：只能吃上家
    if tile < Z_START and target == (me - 1) % 4:
        start = tile - tile % 9
        for lo, hi in ((tile - 2, tile - 1), (tile - 1, tile + 1),
                       (tile + 1, tile + 2)):
            if lo < start or hi >= start + 9:
                continue
            if counts[lo] and counts[hi]:
                c2 = list(counts)
                c2[lo] -= 1
                c2[hi] -= 1
                banned = meld.forbidden_after(
                    {"kind": "chi", "tiles": [tile, lo, hi]})
                ok, discard = _meld_accept(t, "chi", tile, c2, banned, [lo, hi])
                if ok:
                    state.pending_discard = discard
                    return {"type": "chi", "actor": me, "target": target,
                            "pai": _pai_name(tile, state.last_dahai_red),
                            "consumed": [
                                _pai_name(lo, lo in state.hand_red_kinds
                                          and counts[lo] <= 1),
                                _pai_name(hi, hi in state.hand_red_kinds
                                          and counts[hi] <= 1)]}
    return None




# ------------------------------------------------------------------ 通用
def _waits(state) -> set[int]:
    """现在听的牌。

    荣和、立直、振听三处要用同一个口径，所以只在这里算一次。手牌是增量维护的，
    现算比存一份更可靠——存的那份一旦漏更新，错的不是一张牌，是整局的和牌判断。
    """
    return set(winning_tiles(state.my_counts(), state.need))


def _furiten(state, exclude: int | None = None) -> bool:
    """荣和会不会撞振听。三种一起看。

    **通常振听**：自己打过的牌里有听牌张，就不能荣和。关键在「听牌张」是**整个
    听牌集合**，不是要和的这一张——听 1p/4p 而打过 1p，4p 一样不能荣。

    早先写成 `tile in state.discarded_ever`，只查正在和的这一张。100 场里还剩
    1 次 `map` 异常就是它：手牌 2m3m4m 2p3p 6p6p 6s7s8s（碰了 5m），打过的牌
    里有 1p，听 1p/4p——4p 没打过，于是放行了，引擎只给吃。

    **同巡振听 / 立直见逃**：放过一张就整手锁住，不按张算。字段由
    `state.mark_passed()` 维护，这里只读。

    判据一律是「形式上能和」，不看有没有役——无役的牌报不出来，但仍然算放过。

    **第四条：这一巡他家打过的牌里有我的听牌张。** 上面说的「放过」要 bot 被
    叫去决策才记得住，而真引擎只在它有合法动作时才叫——无役的形听点它直接不问。
    2026-12-08 的 seed 12864 就是这一条：上家打 9s（9 是幺九，断幺九不成立 →
    无役），引擎什么都没问；同巡下家再打 6s（这面有断幺九），bot 报了荣和，
    引擎按同巡振听拒掉。`state.same_turn` 记的是「自己上次打牌之后别人打过的
    每一张」，这里和当前听牌张求交。
    """
    if state.furiten_riichi or state.furiten_turn:
        return True
    waits = _waits(state)
    if waits & state.discarded_ever:
        return True
    #: `same_turn` 里**最后一个**就是正在判的这一张（`sync` 刚把这批事件 apply
    #: 完才来调决策），得先剔掉——否则「别人刚打出的这张」会被算成「自己放过
    #: 的牌」，永远报不出荣和。同种牌之前别人也打过时保留前面的，那才是真振听。
    same = list(getattr(state, "same_turn", ()))
    if exclude is not None and same and same[-1] == exclude:
        same.pop()
    return bool(waits & set(same))


def _can_win(r: dict) -> bool:
    """能不能报和：有役，或者有役满。

    役满走的是另一条路，han 是 0——只判 han 会把四暗刻、大三元这些
    当成无役拒掉，正好是最不该拒的那几手。
    """
    return r["han"] > 0 or r["yakuman"] > 0


def _dora_count(state, me: int) -> int:
    """自己手上（含副露）有几张宝牌：表宝 + 赤。

    一张牌可以既是赤又是表宝（宝牌指示牌是 4m 时，赤 5m 两样都算），
    所以赤的张数和表宝的张数要加在一起，不是取大的那个。

    里宝不在这里——它要等 host 翻牌，自己报和的那一刻还看不到。
    """
    n = state.my_red
    if not state.dora_markers:
        return n
    targets = {dora_from(ind) for ind in state.dora_markers}
    n += sum(1 for t in state.hand if t in targets)
    for m in state.melds[me]:
        n += sum(1 for t in m["tiles"] if t in targets)
    return n


def _score_win(state, win_tile: int, is_tsumo: bool, counts=None,
               flags: dict | None = None) -> dict:
    """算这一手能得多少。

    `han` 为 0 且 `yakuman` 为 0 就是无役，不能报和。
    判不出役的情况会老实返回 0 番——**后果是不和**，不会发一个 host
    判非法的 hora。

    `flags` 是牌面看不出来的局信息（一发 / 海底 / **抢杠** …），见
    `yaku.score_hand`。抢杠要传 `{"chankan": True}`，否则那 1 番算不进去。
    """
    me = state.me or 0
    if counts is None:
        counts = state.my_counts()
    if is_tsumo:
        # 摸进来的那张已经在 hand 里了，score_hand 会自己再加一次，先扣掉
        counts[win_tile] -= 1
    return score_hand(
        counts,
        state.melds[me],
        win_tile,
        is_tsumo=is_tsumo,
        is_riichi=state.riichi[me],
        seat_wind=state.seat_wind(me),
        round_wind=state.round_wind(),
        is_oya=(me == state.oya),
        flags=flags,
        # 不传 closed：让 score_hand 按副露的明暗自己判——暗杠不破门清，
        # 写死成「有副露就不是门清」会把暗杠那手牌的门清自摸吃掉。
        dora=_dora_count(state, me),
    )
