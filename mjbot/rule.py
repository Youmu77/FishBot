"""执行器：从「这手牌打哪张」到「这套权重值多少」。

分两层：

**纯牌效基线**（`BASELINE_WEIGHTS`）——向听最小 → 有效牌最多 → 摸切优先 → id 小。
不看场况、不看危险度、不看打点。它是**退化基准**：设计稿要求「先复现原 bot 的样子」，
有了它，后面每加一层才知道改的是好是坏。214 项测试和既有决策表基线都钉在这一层。

**可调权重**（`Weights`）——同样几个量，改成加权打分。默认值
（`DEFAULT_WEIGHTS`）是拿 200 份真牌谱里人类的选择标定出来的初值，
依据见 `tune-report.md`。调参只改这一个地方。

单位统一成**有效牌枚数**：某个权重等于 1.0，意思就是「和一张有效牌等价」。
所以 dora 表某档 −3.0 读作「宁可少三张有效牌也不打这张该档普通宝牌」，不是某个抽象分数。
`red` 和 `dora` 分开是同一个道理的另一面——赤五永远值一番，普通宝要看指示牌，
两种价值会分开调。`kind` 那张 16 格表用的也是这个单位，一档一个数：`+3.5`（客风）
读作「宁可少扔三点五张有效牌，也要先把客风打掉」。

性能注记：一次决策会调 `shanten` 上百次。非纯 eff 权重时不能早停
（早停给出的是下界，不能拿来排除候选），所以比基线慢一些。实测见 README。
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, replace

from .potential import (current as potential_current,
                        dora_types, standard_beats_chiitoi,
                        yaku_parts, yaku_value)
from .shape import shanten, shanten_split, standard_shanten, winning_tiles
from .struct import meld_equiv_for, structure_terms
from .tiles import Z_START, counts_of, dora_from


# ── 宝牌 ────────────────────────────────────────────────────────


def next_tile(t: int) -> int:
    """指示牌 t 对应的宝牌。数牌按圈内循环，风牌四张一循环，三元三张一循环。"""
    if t < 27:
        base, off = divmod(t, 9)
        return base * 9 + (off + 1) % 9
    if t < 31:
        return 27 + (t - 27 + 1) % 4
    return 31 + (t - 31 + 1) % 3


def dora_set(markers: list[int] | None) -> frozenset[int]:
    """宝牌指示牌 → 真正的宝牌种类集合。"""
    return frozenset(next_tile(m) for m in (markers or ()))


def is_terminal_or_honor(t: int) -> bool:
    """幺九牌或字牌。"""
    return t >= 27 or t % 9 in (0, 8)


# ── 牌种分档 ────────────────────────────────────────────────────
#
# 打分要回答「这张牌有多该先扔」。幺九 / 字牌那个二分装不下实战里的差别：
# 客风永远成不了役，场风什么时候都可能成役，两者该扔的程度差得远；数牌里
# 1 和 3 也不是一回事。所以把 34 种牌压成 15 档，每档一个权重。
#
# 取值（`DiscardOption.tile_kind`，同时也是 `Weights.kind` 的下标）：
#
#     1 ~ 9     数牌一 ~ 九
#     10        空着，没有牌落在这里
#     11        客风（既不是自风也不是场风）
#     12        自风
#     13        场风
#     14        连风（自风 == 场风）
#     15        三元牌（白发中）
#
# `0` 表示「没分类」，权重恒为 0，不加分。
#
# **赤五不单独占一档。** 它和普通五是同一个种类 id（`4` / `13` / `22`），
# 「是不是赤」由 `DiscardOption.is_red` 单独表达、单独加权。牌种这一维管的是
# 「这张牌好不好扔」，赤五管的是「这张牌值不值钱」——两件事挤进一个下标，
# 就再也拆不开了。

#: 档数。下标 0~15，实际用到 1~9、11~15。
N_KINDS = 16

#: 档名，日志和报错用。
KIND_NAMES = {
    1: "一", 2: "二", 3: "三", 4: "四", 5: "五",
    6: "六", 7: "七", 8: "八", 9: "九",
    11: "客风", 12: "自风", 13: "场风", 14: "连风", 15: "三元",
}

#: `kind_n` 那张表：下标是「同花色最近距离」（0 对子 / 1~8 / 9 一门空）。
#:
#: 正数 = 更想打出去。读法：0~2（有对子或搭子）全是负的，牌该留；
#: 3~8（真孤张）转正；9（这门一张别的都没有）最大，最该打。
#:
#: n=8 是个例外，比 n=7 低——那就是「1 和 9 同门都在手里」，两张反而都更该留。
#: 这一格样本少，留着待查。
DEFAULT_KIND_N_WEIGHTS: tuple[float, ...] = (
    -0.824,  # 0 对子
    -0.974,  # 1 紧邻
    -0.505,  # 2 隔一张
    0.281,   # 3 隔两张
    0.272,   # 4 隔三张
    0.455,   # 5 隔四张
    0.388,   # 6 隔五张
    0.669,   # 7 隔六张
    0.286,   # 8 隔七张（1 和 9 同门）
    0.781,   # 9 一门空
)

#: 出厂权重表。**这一版是标定过的**，不是手拍的。
#:
#: 标定方法：条件 logit，1500 份天凤牌谱（`tools/tune/tune_kind.py`），
#: 每个决策点的候选集按向听筛到最优那批，特征和线上完全一致；训练 750 份、
#: 验证 750 份，比的是验证集。7 万个验证决策点里，「和人类选得一样」的比例
#: 从 63.4%（只有这一张表）提到 65.4%（再加 `kind_n`）。
#:
#: 和上一版手拍的表相比，量级普遍小了一半以上——一/九 2.4 → 0.65，二/八
#: 1.2 → 0.1，客风 3.5 → 0.74。中张（四五六）从 −0.8 抬到 −0.1 左右。
#: 连风是负的（−0.83）：它有役，且四喜 / 混一色的潜力大。
DEFAULT_KIND_WEIGHTS: tuple[float, ...] = (
    0.0,    #  0 未分类
    0.653,  #  1 一
    0.086,  #  2 二
    -0.116, #  3 三
    -0.088, #  4 四
    -0.214, #  5 五
    -0.064, #  6 六
    -0.153, #  7 七
    0.104,  #  8 八
    0.621,  #  9 九
    0.0,    # 10 空
    0.738,  # 11 客风
    -0.407, # 12 自风
    -0.046, # 13 场风
    -0.825, # 14 连风
    -0.290, # 15 三元
)

#: 普通宝牌权重表，下标同 `kind`：1~9 数牌、11~15 字牌五类（0/10 留空）。
#: 2026-12-17 v1.1.2：从单一标量改为按 `tile_kind` 的 14 档；拟合时把
#: tile_kind / kind_n / shanten 等固定项作为 offset 放进条件 logit（sum danger、
#: is_drawn=0）。每个数值是「该类型普通宝每重」的分数（负数 = 惜宝）。
DEFAULT_DORA_WEIGHTS: tuple[float, ...] = (
    0.0,      #  0 未分类
    -1.7576,  #  1 一
    -1.7127,  #  2 二
    -1.4376,  #  3 三
    -1.6725,  #  4 四
    -1.7915,  #  5 五
    -1.5392,  #  6 六
    -1.5463,  #  7 七
    -1.5419,  #  8 八
    -1.6556,  #  9 九
    0.0,      # 10 空
    -1.8210,  # 11 客风
    -1.4729,  # 12 自风
    -1.5347,  # 13 场风
    -0.8460,  # 14 连风
    -1.0573,  # 15 三元
)



def tile_kind(tile: int, seat_wind: int | None = None,
              round_wind: int | None = None) -> int:
    """这张牌属于哪一档（1~15），见上面那张表。

    `seat_wind` / `round_wind` 是**牌 id**（27~30），传 `state.seat_wind(me)` 和
    `state.round_wind()`。两个都可以不给——不给的时候风牌一律算客风（11）。
    那只发生在 `pick_discard` 的兜底路径上（它不碰 state），那条路本来就算不准，
    已经写在它的 docstring 里。**正常路径必须传**，否则自风和场风会被低估。
    """
    if tile < 27:
        return tile % 9 + 1
    if tile < 31:
        is_seat = seat_wind is not None and tile == seat_wind
        is_round = round_wind is not None and tile == round_wind
        if is_seat and is_round:
            return 14
        if is_seat:
            return 12
        if is_round:
            return 13
        return 11
    return 15


def kind_n(tile: int, counts: list[int]) -> int:
    """这张牌同花色的**最近距离**。字牌 -1，其余 0~9：

        0   手里有两张以上（对子 / 刻子）
        1   紧邻（`12` 双面端、`13` 嵌张端都算 1 以外的那种搭子端）
        2   隔一张（`13`、`24` 这种嵌张端）
        3~8 真孤张，中间隔了至少两张空位
        9   这门花色一张别的都没有

    为什么要有这个：`kind` 那张表是按**孤张**定的基线，可同是「一」，
    在 `12` 里被打率 7%、光杆时 59%（人类语料，n≈5.9 万），差了 8 倍。
    静态表表达不了，得让打分时看一眼邻居——`Weights.kind_n` 就是这张表。

    标定用的是条件 logit（`tools/tune/tune_kind.py`），1500 份人类牌谱、
    7 万个验证决策点。加这一维让「和人类选得一样」的比例从 63.4% 提到 65.4%。
    """
    if tile >= 27:
        return -1
    if counts[tile] >= 2:
        return 0
    base = tile // 9 * 9
    best = 0
    for s in range(base, base + 9):
        if s == tile or counts[s] <= 0:
            continue
        d = abs(s - tile)
        if best == 0 or d < best:
            best = d
    return best if best else 9


#: `kind_n` 的格数（0~9）。
N_GAPS = 10


#: ── `is_tanki` 已停用（2026-12-11，用户定）────────────────────────
#:
#: 它判「摸到 `t` 之后这个 `t` 只能当雀头」（也就是 `t` 在自己手里是孤张），
#: 唯一的历史用途是给 `riichi.remaining_tiles` 打「单骑中张折扣」
#: （`tanki_middle_scale = 0.11`）。那个折扣是**早期估值不完善时打的硬编码补丁**，
#: 用户 2026-12-11 定性为「删掉即可」（`开发记录.md` 0.9.86 / 0.9.144），判据和函数
#: 一起停用。
#:
#: **为什么注释掉而不是删掉**：项目不是 git 仓库，删了拿不回来；而且
#: `tools/check/fit_riichi_kan.py` 的 `LIICHI_COLS` 第 4 列 `tanki_mid_left`
#: 还挂着旧 npz 的列序，那一列现在恒 0（脚本里也标了）。
#:
#: **要恢复的话**：解开下面整段，再把 `riichi.py` 里那行再导出一起解开。
#:
#: 原判据：手里恰好 `counts13[t] == 1`，且同花色没有和它距离 ≤2 的牌
#: （距离 ≤2 就是搭子，那摸到的牌可以拆进顺子）；字牌没有邻居，天然算孤张。
#: 用 `kind_n` 判距离而不是另写一遍——那一维已经定义过一次了（`2` 是嵌张端、
#: `>= 3` 是孤张）。
#:
#:     def is_tanki(counts13, t: int) -> bool:
#:         if counts13[t] != 1:
#:             return False
#:         if t >= 27:
#:             return True
#:         return kind_n(t, counts13) >= 3


# ── 权重 ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Weights:
    """执行器打分用的权重。**全部可以手动调**，改 `DEFAULT_WEIGHTS` 或者传自己的进来。

    打分：`score = eff*有效牌枚数 + tsumogiri*是不是刚摸的 + dora*普通宝重数
              + red*是不是赤五 + kind[牌种档位]`，分高的那张打出去。

    单位是「有效牌枚数」，见模块开头。
    """

    #: 打完之后剩下手牌的有效牌枚数，每枚值多少分。
    #:
    #: **0.132 是标定值，不是 1.0。** 直觉上「1 张进张 = 1 分」很自然，但条件
    #: logit 估出来只有 0.13——因为候选集在打分前已经按向听筛过一遍，剩下的
    #: 全是同向听，进张数的**取值范围本来就窄**（大多只差 1~4 张）。在这种窄
    #: 区间里，它的边际区分力远小于牌种和形状。
    #:
    #: 线上原来是 1.0，相当于让「多 1 张进张」压过整个 `kind` 表的跨度（约 1.5），
    #: 这是 bot 过度执着进张、好型率上不去的一个直接来源。
    #:
    #: **`act._speed_weights` 会把它清零**（`WinRateConfig.discard` 开着时）：
    #: 那个开关把这一维换成 `winrate.prob`，两者问的是同一件事，叠着算是速度记两遍。
    #:
    #: **这个开关 2026-12-12 改过两次默认值，别凭印象判断现在走哪条。**
    #: 00:4x 改成默认关（1,200 种子配对：关掉它顺位 −0.084、t −3.10），
    #: 同一天 11:3x 用户又定回**默认开**。所以默认基线下这一维**是失效的**，
    #: `eff` 项由 `_speed_weights` 置 0；要让 0.132 生效必须显式
    #: `MJ_WINRATE_DISCARD=0`。
    eff: float = 0.132

    #: 「和了期望」那一项的权重，见 `mjbot/value.py`。
    #:
    #: `o.value` 的单位是**点数**（几千），这里除 1000 折成「分」再乘权重，
    #: 好和 `eff`（一张进张 = 1 分）在同一量纲上比。1.0 时 7,000 点 = 7 分，
    #: 压得过 `kind` 最大那 3.5。
    #:
    #: **默认 0 = 不生效。** 开它之前先看 `value.py` 的「性能账单」那节
    #: （2026-12-10 23:05 补的实测：depth 0 只贵 1%，depth 2 贵 89%）。
    #:
    #: **`act._plan_weights` 会替你填 1.4。** 它有一句
    #: `if value.current().enabled and not w.value: replace(w, value=1.4)`
    #: ——所以「只开 `value.enabled`」是生效的（实测 40 场：2.62 → 2.55），
    #: 而这个字段**填 0 表达不了「关」**（`not 0` 为真，照样被抬成 1.4）。
    #: 要关只能关 `value.enabled`。
    #:
    #: **自动值 2026-12-11 从 3.0 降到 1.4。** `hand_value` 换成 `riichi` 的
    #: 15 档权重 + `winrate.prob` 之后量级涨到 3~4 倍（听牌 5,500~7,900 点），
    #: 3.0 会把 value 项推到 21 分以上、压死 `safety`(≈6) 和 `tsumogiri`(1.1)。
    #: 依据见 `act._plan_weights` 那段注释（配对扫参 1.0~1.7 是平台，取 1.4）。
    #:
    #: **进程级出口 `MJBOT_VALUE` 是 2026-12-11 才补的。** 之前它是 `Weights` 里
    #: 唯一一个既没有 env、又没有专属开关的标量权重——设 `$env:MJBOT_VALUE` 不报错
    #: 也不生效。现在两个出口都通：env 改进的是 `DEFAULT_WEIGHTS`（出厂值），
    #: `--set` / `quad` 改的是 `_CURRENT_WEIGHTS`（当前值），`reset()` 只回滚后者。
    #:
    #: 反过来，`ValueConfig.enabled` 关着时这里填多少都无效——`hand_value` 恒返回 0。
    #: 那是「算不算」和「算出来进不进评分」两个开关，见 `value.py` 的配对逻辑一节。
    value: float = 0.0

    #: 「打完之后这手牌的**和牌率**」那一项的权重，见 `mjbot/winrate.py`。
    #:
    #: `o.win_p` 是 0~1 的概率（不是点数），和 `value` 不是一回事：
    #: `value` 是「和了能拿多少点 × 和率」，这一项只是「和率」。
    #:
    #: **不是新加一维，是替掉 `eff` 那一维。** `act._plan_weights` 打开它时会把
    #: `eff` 置 0：两者问的是同一个问题（这手牌离和牌多近），一个是张数、
    #: 一个是概率，叠着算等于把速度记两遍。
    #:
    #: 权重 8 的来历：让「1 向听、12 枚 vs 8 枚」的差值和旧口径对齐——
    #: `prob` 对 eff 是 0.5 次幂，ΔP ≈ 0.068，×8 = 0.54 分；旧 `eff` 是
    #: 0.132 × 4 张 = 0.53 分。听牌档会略强（旧 0.132×4=0.53 vs 新 8×0.19=1.5），
    #: 那是这一轮想验的东西：**好型率上不去，说明该更看重待牌宽度**。
    #:
    #: **要调这一维请改 `WinRateConfig.discard_w`，不是这个字段。** 这里的 0 是
    #: 「没填」的哨兵：`act._speed_weights` 见它 falsy 就把 `eff` 置 0、把它填成
    #: `discard_w`（默认 8.0）。所以它**故意没有 `MJBOT_WINRATE`**——留个 env 出口
    #: 等于开一个绕过 `discard_w` 的影子旋钮，而 `discard_w` 正是 0.9.139 为了「能扫参」
    #: 才从模块常量提成配置字段的。
    #:
    #: **`discard` 默认开着（2026-12-12 11:3x 起），所以默认基线走的就是这条链**——
    #: `_speed_weights` 把 `eff` 置 0、把这里填成 `discard_w`（默认 8.0），
    #: `o.win_p` 也由 `feat` 那边一起算。00:4x 到 11:3x 之间它短暂默认关过，
    #: 两批相反的实测都记在 `WinRateConfig.discard` 里。
    #: `discard_w = 8.0` 从没被标定过，它只是「让新口径在 1 向听一个点上和 `eff`
    #: 数值相同」。
    winrate: float = 0.0
    #: 打完之后剩下手牌的**形态分**（`struct.structure_score`），单位「分」。
    #:
    #: 补的是 `eff` 和 `kind` 都够不着的那一维：`eff` 只看进张有几张、不看
    #: 进张是什么形状；`kind` 只看这张牌自己、不看它旁边有没有牌。
    #:
    #: **2026-12-12（0.9.189，0h）0.356 → 0.7122。** 旧 0.3328 在**旧候选池**上估；
    #: P 层剪掉 13% 跨向听候选后，新池重估 **0.7122**（与 `menzu` 同一模型联立；
    #: 无 menzu 列时 0.4764）。`group 4` 四档 0.356 / 0.4764 / **0.7122** / 0.9143
    #: （600 种子、tsumogiri=0）：0.7122 顺位最好 2.458（其余 2.506~2.529），
    #: 对 0.4764 顺位 −0.071（t −2.65）、对 0.356 奖励 +2.71（t +2.03）。
    #: 2026-12-17 v1.1.2：把 tile_kind / kind_n / shanten 等固定项放进似然后，
    #: E+sum 联合条件 logit 重标 0.7122 → **0.7018**（漏 fixed 的 2.1020 已作废）。
    struct: float = 0.7018
    #: 打完之后**成型面子数**（`struct._dfs` 拆出来的面子数，0~4）的权重。
    #:
    #: **「面子 0 分」的修正**（2026-12-12，待办 0h）：`structure_score` 只把
    #: 面子数用于「先比面子、再比搭子分」，本身不给分；但人的条件 logit 里，
    #: 控制 `shape` 之后成型面子数仍有 **+1.68 ~ +1.83** 的独立正效应（约
    #: `shape` 本身的两倍多）——「面子 0 分」在向听固定时不成立。
    #:
    #: 标定（`tools/check/fit_discard.py --menzu 1`，2026-12-12，0.9.189）：
    #: 新池 `shape` 0.7122 / `menzu` **1.8285**；旧池 0.6827 / 1.6775。
    #:
    #: **2026-12-12 10:3x：1.8285 → 2.7（0.9.205）。** 0.9.189 之后这一项在线上
    #: 从未生效（`feat.py` 填的是 14 张恒等常数，见 0.9.203 第 16 条）；接通后
    #: `quad --group 4` 配对扫参：600 半庄下 2.7 显著优于 0（顺位 −0.095 / t −2.36）、
    #: 显著优于 1.8（顺位 −0.062 / t −2.24）；3.6 和 4.5 都变差（4.5 − 2.7
    #: 顺位 +0.090 / t +3.02）。**2.7 是 1.8 / 2.7 / 3.6 / 4.5 四档的顶点。**
    #: **2026-12-17 用户按 group4 9600 半庄判读改默认：2.7 → 2.3**（同批两面 2.0→1.5、
    #: 对子 0.8→1.1）：对子维持 1.1 时，面子、两面权重略微下调；旧 2.7 标定见上。
    #: 2026-12-17 v1.1.2：fixed 进似然后的 E+sum 联合条件 logit 重标 2.3 → 1.1880
    #: （漏 fixed 的 5.0878 已作废）。
    menzu: float = 1.1880
    #: 打完之后这手牌的**役种潜力分**（`potential.yaku_value`），单位「分」。
    #:
    #: **2026-12-08 重标：0.515 → 0.158。** `yaku_value` 从三项扩到八项
    #: （加了清一色、对对和、三色、一通、混全带），同一批手牌的分值中位涨
    #: 1.74 倍、90 分位涨 2.77 倍（`probe_yaku_scale.py`）。权重不跟着落，
    #: 这一项会比原来重一倍多。
    #:
    #: 重标数据：`牌谱/human_new/` 抽 400 份、3 倍采样，条件 logit。
    #: **留出验证**（训练/验证各一半，不重叠）：
    #:
    #:     现役（0.515，配新特征）      验证集 64.58%
    #:     只改这一项（0.158）          验证集 65.15%   ← 涨 0.57 个点
    #:     其余项全按拟合值换            验证集 65.27%
    #:
    #: 所以**只动这一项**——其余十项拟合值和现役重合得很近，动它们只是引入噪声。
    #: 这和 12-08 上午那次标定（0.101 → 0.515）是同一套流程，只是特征又换宽了。
    #: 工具：`fit_discard.py`（提取+拟合）、`fit_discard_cv.py`（留出验证）。
    #:
    #: **2026-12-08 夜：0.158 → 0.136。** 役种判据又加了七项（平和 / 混老头 /
    #: 三色同刻 / 三暗刻 / 四暗刻 / 国士 / 大三元），`yaku_value` 的中位在同一
    #: 口径下涨到 1.16 倍。这一项是**直接乘原始分**的，不跟着落就等于偷偷把这
    #: 一维加重 16%——那不是这一轮想动的东西。
    #:
    #: 0.158 / 1.163 = 0.136。**这次没重跑条件 logit**：目标只是量级守恒，不是
    #: 重新找最优点。真要重标，得先确认新增那七项在人类弃牌决策里有没有独立的
    #: 信息量——如果只是换个说法描述同一手牌，拟合出来的权重不会比 0.136 更好。
    #:
    #: **2026-12-10 19:2x：0.136 → 0.148（用户定）。** 来源不是新扫参，是 0.9.122 的
    #: 归一化系数：0.9.123 把役种表扩到二十四项、判据形状换成 `yaku_grad`，`yaku_value`
    #: 总量掉 8.0%（5.775 → 5.315），当时只在 2v2 用 `PotentialConfig.scale = 1.0865`
    #: 对齐，`Weights.yaku` 没跟。0.136 × 1.0865 = 0.1478 → **0.148**，把这 8% 按
    #: 「原始分乘的系数」补回来，恢复 0.9.123 之前的绝对量级。
    #:
    #: **不是 0.9.127 扫参的结果**：那一轮扫 0.140 → 0.162（12 点 / 4,800 半庄）全平，
    #: 12 点极差 0.0393 顺位正好等于纯噪声的期望极差 0.0385——它说明这个区间**测不出**
    #: 差异，既不支持也不反对 0.148。取 0.148 是因为**它有一个独立的、可推导的来源**
    #: （归一化系数），比「扫参挑最大」干净。等各役分值重标之后要重新扫一遍。
    #:
    #: **2026-12-10 20:2x：0.148 → 0.160（用户定「暂定」，0.9.131）。** 依据是
    #: `group 4` 配对口径（同牌山、四席轮转、600 种子），不是扫参：
    #:
    #:     1 − 0（0.16 − 0.14）  顺位 −0.0583（**t +2.48**）、奖励 +2.812（**t −2.29**）
    #:     0.16 / 0.18 / 0.20 三者两两 |t| ≤ 0.99，**完全分不开**
    #:
    #: 所以可靠的信息只有两条：**0.14 显著差**，**0.16~0.20 是一段平台**。
    #: 取平台里最低的 0.16（改动最小），不是因为它最优。
    #:
    #: 同一轮 group 4 还证伪了 0.9.130 扫参的两个极值：扫参说 0.164 最差（t +2.18）、
    #: 0.194 最好（t −2.36），配对口径说 0.14 最差、0.16 最好，**符号正好反过来**
    #: ——「12 选 1 挑极值」在互不承认。以后定权重优先用 `group 4` / 2v2 的配对口径。
    #: 2026-12-17 v1.1.2：fixed 进似然后的 E+sum 联合条件 logit 重标 0.160 → 0.0197
    #: （漏 fixed 的 0.0349 已作废）。
    yaku: float = 0.0197
    #: 刚摸进来的那张，打它额外加多少分。**2026-12-12（0.9.189）1.100 → 0**。
    #: 人类比纯牌效更不爱摸切（条件 logit 1.10 是**人的行为**），但 `group 4`
    #: （4,000 半庄、1,000 种子、同牌四席）里 `tsumogiri=0` 在 struct 两档下都更好：
    #: 顺位 −0.053（t −1.69）/ −0.072（t −2.41）、奖励 +2.67 / +3.63（t 1.56 / 2.25），
    #: 合并 t ≈ 2.5~2.9。**模仿人类 ≠ 更强**——去掉摸切偏好 bot 更纯牌效。
    tsumogiri: float = 0.0
    #: 打出去的这张是普通宝牌时，**按 `tile_kind` 查表**，每重加多少分
    #: （负数 = 惜宝）。下标同 `kind`：1~9 数牌、11~15 字牌五类，0/10 留空。
    #:
    #: 2026-12-17 v1.1.2：从全局标量 −1.2601 改为 14 档表；上一版标量是
    #: 漏传 `fixed` 的拟合值，已作废。当前表来自 fixed-offset E+sum 联合 logit。
    dora: tuple[float, ...] = DEFAULT_DORA_WEIGHTS
    #: 打出去的这张是**赤五**，加多少分。和 `dora` 分开：赤五永远值一番，
    #: 普通宝要看指示牌，两种价值不一样，权重也就该能分开调。
    #:
    #: **2026-12-08 重标：−4.857 → −1.5。** 旧值是手拍年代的数，从没被数据支持过，
    #: 量级是 `dora` 的三倍——那等于说「一张赤五顶三张宝牌」，而两者都是一番。
    #:
    #: 拟合值 −1.439，现在取 −1.5：和 `dora`（−1.645）同一量级，比它略微靠 0。
    #: **靠 0 一点是有理由的，不是取整的偶然**：赤五只有 5m / 5p / 5s 三种、每种
    #: 一张，手上最多三种各一张，攒不成对子、也做不成本门面子；普通宝牌没有这个
    #: 天花板。所以「为了惜赤而牺牲牌效」的机会成本，比宝牌要轻。
    #: 2026-12-17 v1.1.2：fixed 进似然后的 E+sum 联合条件 logit 重标 -1.5 → -1.7569
    #: （漏 fixed 的 -1.9914 已作废）。
    red: float = -1.7569
    #: 牌种权重表，**下标是 `tile_kind`**（1~15，见 `DEFAULT_KIND_WEIGHTS`）。
    #: 一档一格，而不是一个「是不是幺九」的标量——理由在模块开头的「牌种分档」。
    kind: tuple[float, ...] = DEFAULT_KIND_WEIGHTS

    #: 「这张牌同花色最近隔多远」的权重表，下标是 `kind_n`（0~9）。
    #:
    #: 补的是 `kind` 够不着的那一维：`kind` 只看这张牌自己是几，不看它旁边
    #: 有没有牌。同是「一」，在 `12` 里被打率 7%、光杆时 59%，差了 8 倍。
    #:
    #: **是加项不是系数**（所以是一张独立的表，不是乘在 `kind` 上）：
    #: 乘系数对负数会反号，四五六的 `kind` 是负的，乘一个小数反而「不那么该留」。
    #:
    #: 标定同 `DEFAULT_KIND_WEIGHTS`，加这一维把验证集一致率从 63.4% 提到 65.4%。
    kind_n: tuple[float, ...] = DEFAULT_KIND_N_WEIGHTS
    #: 花色权重，**下标 0/1/2 = 万/筒/索**，字牌不参与（它没有花色）。
    #:
    #: 和 `kind` 分开是因为**两者正交**：`tile_kind` 只分「一~九」，不分万筒索
    #: ——同样是「三」，万筒索都是一档。所以 `kind` 表达不了「留万打筒」，
    #: 想染手就得有这一维。正数 = 更想打出去，和 `kind` 同号。
    suit: tuple[float, float, float] = (0.0, 0.0, 0.0)
    #: 危险度权重。`danger` 越高越危险，`score_option` 里是**减**，所以这里写正数。
    #:
    #: 0 = 不参与，回到老行为：危险度只当闸门用（`scope.allows` 砍池子）。
    #: 大于 0 时**闸门让位给评分**——池子不再被砍，永远不会出现「没现物就退回全集」。
    #:
    #: **2026-12-17 v1.1.2：1.773 → 3.7360。** fixed 进似然后的 E+sum 联合条件
    #: logit 重标（漏 fixed 的 3.6984 已作废）；同一批把 `score_option` 的
    #: 多对手 danger 聚合从 `max` 改成 `sum`（旧 `max` 系统性低估多对手/晚巡的
    #: 实际放铳，sum 把期望命中校准到实际 2.87%）。
    safety: float = 3.7360

    #: 「打完这张之后还剩几张安全牌」的权重，`DiscardOption.keep_safe` 每张值多少分。
    #:
    #: **和 `safety` 是两件事**：`safety` 罚「这张牌现在打出去危险」，这一项奖
    #: 「打完以后手机上还有退路」。前者防的是这一手，后者防的是下一手。
    #:
    #: **默认 0 = 不生效**（和 `value` / `winrate` 同一个约定）。打开它需要两件事
    #: 同时成立：`feat.extract(..., keep=scope)` 传进来的 Scope 里 `safety_keep`
    #: 非空，且这一项 > 0。任一为空，`keep_safe` 恒 0、打分逐位回到旧口径。
    keep: float = 0.0

    #: ── 向听：从「硬筛」改成「打分项」 ──────────────────────────────
    #:
    #: **2026-12-13：候选池不再按向听做字典序筛选。** 之前 `pick_discard` 和
    #: `feat._discard_options` 都是先 `best = min(s)`、再 `pool = [s == best]`，
    #: 于是「为染手 / 全带主动退一向听」在结构上不存在——`yaku` 再大也只在同
    #: 向听的候选之间比。实测后果就是那七个役系统性偏低（相对人类和了里的
    #: 占比）：平和 0.89x、混一色 0.56x、对对和 0.55x、三色 0.66x、
    #: 清一色 0.37x、混全 0.43x、纯全 0.13x。梯度恰好是「离牌效自然到达有多远」。
    #:
    #: 现在向听进 `score_option`，是**可交易的分数**：
    #:
    #:     score -= shanten      * 打完之后合并向听
    #:     score -= shanten_std  * 打完之后面子手向听
    #:
    #: `pool_k` 只管候选池半径（性能），不管语义。**要复现旧行为**给
    #: `pool_k=0` + 一个压过其他所有项的大 `shanten`：其他项总分上限约 70
    #: （`value` 28 + `menzu` 10.8 + `winrate` 8 + `struct` 7 + `eff` 5.3 …），
    #: 所以 1000 足够；`shanten_std=100` 同理。
    #:
    #: **原 `std_layer` 的语义现在是 `shanten_std > 0`。** 那个 bool 是
    #: 2026-12-12 为「七对子进张折价后两条路一致」加的：`shape.shanten()` 是
    #: `min(标准型, 七对子, 国士)`，而 `structure_score()` 只分解面子手，两条
    #: 路线并存时形态分和向听会打架（实测 34.7% 手牌有分叉）。副露时
    #: （`need < 4`）两条口径恒等，这一项自动不生效。
    shanten: float = 2.0
    shanten_std: float = 0.3
    #: 候选池半径：只保留「打完之后合并向听 <= 最优 + pool_k」的候选。
    #:
    #: 0 = 旧行为（只留最优）；99 = 字面意义的全放开。实战里一次退两步极其
    #: 罕见，所以 2 够用。**调大它会线性拖慢决策**：每个候选都要算
    #: `effective_tiles`（内含 34 次 `shanten`）+ `yaku_parts` + `structure_score`。
    pool_k: int = 2

    #: 多个对手 `o.danger` 的聚合口径（2026-12-17 v1.1.2 旋钮，用于 2×2 A/B）：
    #:   `"max"` = `max(v)`（旧口径）；`"sum"` = `sum(v)`（默认，现行口径）；
    #:   `"union"` = `1 − Π(1 − clamp(v, 0, 1))`（各家放铳事件取并集）。
    #: 只在 `score_option` 的 safety 分支里用；默认 `"sum"` 行为不变。
    danger_agg: str = "sum"

    def __post_init__(self) -> None:
        """挡掉 nan / inf / 表长不对。

        实测过：`Weights(eff=nan)` 不会抛异常，一路算到 `-nan < -inf` 的比较上，
        结果是 False 还是 True 取决于候选的先后顺序——**排出来的顺序不可预测，
        而且不报错**。`inf` 同理。

        这里只挡「不是有限数」，**不挡取值范围**——范围由「单位是几张有效牌」
        这件事本身约束，硬编码一条上下限只会挡住将来合理的试验。
        合理区间写在 README「执行器的参数」那节。
        """
        for name in ("eff", "tsumogiri", "red", "safety", "struct", "yaku",
                     "menzu", "winrate", "shanten", "shanten_std"):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise TypeError(f"Weights.{name} 要是数字，得到 {v!r}")
            if not math.isfinite(v):
                raise ValueError(f"Weights.{name} 必须是有限数，得到 {v!r}")
        #: `pool_k` 是半径，必须是**非负整数**。给负数等于把最优解自己筛掉，
        #: 池子可能空——空池在 `_discard_options` 里会一路退到「打第一张」，
        #: 那是合法但静默的行为，比当场炸掉糟。
        if isinstance(self.pool_k, bool) or not isinstance(self.pool_k, int):
            raise TypeError(f"Weights.pool_k 要是整数，得到 {self.pool_k!r}")
        if self.pool_k < 0:
            raise ValueError(f"Weights.pool_k 不能为负，得到 {self.pool_k}")
        #: `danger_agg`（2026-12-17 v1.1.2）：三档枚举，写错要当场炸。
        if self.danger_agg not in ("max", "sum", "union"):
            raise ValueError(
                "Weights.danger_agg 只能是 max / sum / union，"
                f"得到 {self.danger_agg!r}")
        # 表长短了会在 `score_option` 里悄悄跳过一格，长了没人发现——两头都得挡
        if len(self.kind) != N_KINDS:
            raise ValueError(
                f"Weights.kind 要有 {N_KINDS} 格（下标 0~15），得到 {len(self.kind)} 格")
        for i, v in enumerate(self.kind):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise TypeError(f"Weights.kind[{i}] 要是数字，得到 {v!r}")
            if not math.isfinite(v):
                raise ValueError(f"Weights.kind[{i}] 必须是有限数，得到 {v!r}")
        if len(self.dora) != N_KINDS:
            raise ValueError(
                f"Weights.dora 要有 {N_KINDS} 格（下标 0~15），得到 {len(self.dora)} 格")
        for i, v in enumerate(self.dora):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise TypeError(f"Weights.dora[{i}] 要是数字，得到 {v!r}")
            if not math.isfinite(v):
                raise ValueError(f"Weights.dora[{i}] 必须是有限数，得到 {v!r}")
        if len(self.suit) != 3:
            raise ValueError(f"Weights.suit 要有 3 格（万/筒/索），得到 {len(self.suit)} 格")
        for i, v in enumerate(self.suit):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise TypeError(f"Weights.suit[{i}] 要是数字，得到 {v!r}")
            if not math.isfinite(v):
                raise ValueError(f"Weights.suit[{i}] 必须是有限数，得到 {v!r}")

        if len(self.kind_n) != N_GAPS:
            raise ValueError(
                f"Weights.kind_n 要有 {N_GAPS} 格（下标 0~9），"
                f"得到 {len(self.kind_n)} 格")
        for i, v in enumerate(self.kind_n):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise TypeError(f"Weights.kind_n[{i}] 要是数字，得到 {v!r}")
            if not math.isfinite(v):
                raise ValueError(f"Weights.kind_n[{i}] 必须是有限数，得到 {v!r}")

    def is_pure_eff(self) -> bool:
        """只按有效牌排——这时才能用早停优化。

        **每一项都要看。** 早停给的是下界，只要分数还依赖别的量，下界就排除不了
        候选：少算的那几枚有效牌只值 1 分/枚，而一张赤五可能一张就值 3 分。

        **`menzu` / `value` / `keep` 是 2026-12-12 补的（0.9.203 第 1 条）。**
        原来只查到 `winrate`，这三项漏在外面：前两项是 `score_option` 里的加项，
        `keep` 也是加项，任一非 0 时排序就不再由 `eff` 单独决定，早停会漏候选。
        默认被 `struct=0.7122` 掩盖（先撞 struct 就返回 False），只要扫参把
        `struct` 归零就发作。

        **`shanten` / `shanten_std` 是 2026-12-13 补的**（同一类错误）：向听
        从硬筛改成打分项之后，它们也是 `score_option` 里的加项。`pool_k` 不用查
        ——它只决定候选池大小，不影响池内的排序口径。
        """
        return (self.tsumogiri == 0 and not any(self.dora) and self.red == 0
                and self.safety == 0 and self.struct == 0 and self.yaku == 0
                and self.menzu == 0 and self.value == 0 and self.keep == 0
                and self.winrate == 0
                and self.shanten == 0 and self.shanten_std == 0
                and not any(self.kind) and not any(self.kind_n)
                and not any(self.suit))


#: 纯牌效基线：复现 12-05 那一版的行为，测试和回归基线钉在这里。
#: `tsumogiri=100` 大到压过任何 eff 差异，等效于原来那个「摸切优先」的字典序第二键。
#:
#: **`menzu=0` 是 2026-12-12 补的（0.9.203 第 2 条）。** 这一项 0.9.189 才加，默认
#: 1.8285；不显式清零的话「纯牌效基线」会带着 1.8285 的面子项——12-05 那一版没有它。
#: 其余字段（`winrate` / `keep` / `value` / `suit`）默认就是 0 / 全 0，不用写。
#:
#: **`shanten` / `shanten_std` / `pool_k` 是 2026-12-13 补的。** 向听从硬筛改成
#: 打分项之后，不显式清零的话这个「纯牌效」基线会带着 `shanten=2.0`——而且
#: `is_pure_eff()` 会当场返回 False，早停失效。`pool_k=0` 才是 12-05 那版的口径
#: （只留向听最优的候选）。
BASELINE_WEIGHTS = Weights(eff=1.0, tsumogiri=100.0, dora=(0.0,) * N_KINDS, red=0.0,
                           safety=0.0, struct=0.0, yaku=0.0, menzu=0.0,
                           shanten=0.0, shanten_std=0.0, pool_k=0,
                           kind=(0.0,) * N_KINDS,
                           kind_n=(0.0,) * N_GAPS)

def _env_f(name: str, default: float) -> float:
    """环境变量覆盖一个权重。没设、或者设的不是数字，就用默认值。

    **不报错是有意的**：跑 A/B 的时候环境变量是在 PowerShell 里手敲的，
    敲错一个字母就整批跑不成，比悄悄用默认值糟得多。用默认值至少还能跑完，
    而且跑完看汇总的第一行就知道用的是哪套数。
    """
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        v = float(raw)
    except ValueError:
        return default
    return v if math.isfinite(v) else default


#: 标定后的初值，执行器默认用这个。
#:
#: **数字只写在 `Weights` 的字段默认值里，这里从 `Weights()` 派生。** 以前这里
#: 手抄了一遍，2026-12-08 把 `Weights.yaku` 从 0.101 改成 0.515 的时候漏了同步，
#: 于是实际生效的一直是 0.101，而测试全绿——因为测试用的是 `Weights()`，不是这里。
#: 两份来源必然漂，现在只留一份。
#:
#: `MJBOT_*` 环境变量可以在不改代码的情况下覆盖**标量权重**——A/B 的时候在 PowerShell
#: 里设一下，跑完关掉窗口就干净了。要改**默认值**就改 `Weights` 里的数字。
#:
#: **不在名单里的字段各有理由，别再当成漏补**：`kind` / `kind_n` / `suit` / `dora`
#: 是四张表（`_env_f` 只解析 float），`keep` 走专属的 `MJ_KEEP_W`（`act._plan_weights`），
#: `winrate` 是派生值、正主是 `WinRateConfig.discard_w`（见该字段的注释）。
_BASE_WEIGHTS = Weights()

DEFAULT_WEIGHTS = replace(
    _BASE_WEIGHTS,
    eff=_env_f("MJBOT_EFF", _BASE_WEIGHTS.eff),
    value=_env_f("MJBOT_VALUE", _BASE_WEIGHTS.value),
    struct=_env_f("MJBOT_STRUCT", _BASE_WEIGHTS.struct),
    yaku=_env_f("MJBOT_YAKU", _BASE_WEIGHTS.yaku),
    tsumogiri=_env_f("MJBOT_TSUMOGIRI", _BASE_WEIGHTS.tsumogiri),
    red=_env_f("MJBOT_RED", _BASE_WEIGHTS.red),
    safety=_env_f("MJBOT_SAFETY", _BASE_WEIGHTS.safety),
)


# ── 当前生效的权重（座位级可换，2026-12-10 18:5x）─────────────────
#
# **和 `DEFAULT_WEIGHTS` 是两份东西，别合并。**
#
# `DEFAULT_WEIGHTS` 是**出厂值**：进程启动时从 `_BASE_WEIGHTS` + `MJBOT_*` 环境变量
# 派生，之后不再变。`_CURRENT_WEIGHTS` 是**当前生效值**，座位级配置改的是它，
# `reset()` 把它设回出厂值。
#
# 为什么要拆：`MJBOT_YAKU` 那套是**进程级**的，而 2v2 / 扫参要**座位级**——扫
# `Weights.yaku` 的 12 个点得在同一批种子里各坐一次，进程级变量做不到。拆开之后
# 「这一席没配 weights」还能还原，串不了味（`winrate` / `planner` 那两个座位级
# 开关踩过同一个坑，见 `run_env.apply_seat_cfg`）。
#
# 也正因为分成两份，`test_weights.py` 那条「`DEFAULT_WEIGHTS` 与 `Weights()` 一致」
# 仍然成立——它验的是出厂值。
_CURRENT_WEIGHTS: Weights = DEFAULT_WEIGHTS


def configure(cfg: Weights | None = None, **kwargs) -> None:
    """运行时改**当前生效的**权重。和 `potential` / `meld` / `riichi` 一个规矩：
    先整份换（`cfg=`），再按字段名改单条（`**kwargs`）。

        rule.configure(yaku=0.148)          # 单条（扫参入口）
        rule.configure(cfg=Weights(...))    # 整份换
        rule.reset()                        # 回出厂值

    字段名拼错会抛 `TypeError`（`replace` 的语义）——这里**不静默忽略**，
    因为它是给扫参用的：`yaku=0.138` 这种拼写错了必须当场炸，不能跑完 4800 场
    才发现 12 个配置其实是同一个。
    """
    global _CURRENT_WEIGHTS
    if cfg is not None:
        _CURRENT_WEIGHTS = cfg
    if kwargs:
        _CURRENT_WEIGHTS = replace(_CURRENT_WEIGHTS, **kwargs)


def reset() -> None:
    """当前权重回出厂值。座位切换时「这一席没配 weights」走这里。"""
    global _CURRENT_WEIGHTS
    _CURRENT_WEIGHTS = DEFAULT_WEIGHTS


def current() -> Weights:
    return _CURRENT_WEIGHTS


# ── 候选牌：特征层和执行器之间的接口 ────────────────────────────


@dataclass(frozen=True)
class DiscardOption:
    """打掉某一张之后的样子。**执行器就是在这批里挑一个。**

    这些数由特征层（`feat.extract`）一次算好，执行器不再碰 `counts` / `seen`。
    分开的好处是：执行器从「算法」变成「打分表」，加一项偏好只要加一个字段
    和一个权重，不用去改模拟打牌的循环。

    这也让危险度第一次有了地方挂——`danger` 是三家各自的值（`feat` 按
    `danger.py` 的曲线算出来的连续量），进评分时由 `Weights.safety` 扣掉。
    """

    tile: int
    #: 打掉之后几向听
    shanten: int
    #: 打掉之后，能让向听再降的牌还剩几张。
    #:
    #: **2026-12-12 起是浮点数**：七对子那条路线独有的进张按
    #: `chiitoi_decay` 折价之后不再是整数（见 `effective_tiles`）。门清、
    #: 还在一向听或更远、且七对子确实有独有进张时才会出现小数；其余情况
    #: 逐位等于原来的整数（Python 里 `12.0 == 12`，下游比较不受影响）。
    effective: float

    is_drawn: bool          #: 是不是刚摸进来的那张

    #: 打掉之后这手牌的和了期望（点数）。`mjbot/value.py` 算，**默认 0**。
    #:
    #: 注意它在听牌时和 `effective` 有部分重叠：`effective_tiles` 里有一句
    #: `if base == 0: return max(0, 4 - 手里 - 已见) 的和`，所以听牌时
    #: `effective` 本来就是「和牌张数的物理剩余」。这一项多出来的是**打点**、
    #: 非线性概率，以及两向听时「这一拆会不会毁掉好形」。
    value: float = 0.0

    #: 打掉这张之后，这手牌从此刻起的**和牌率**（0~1），`mjbot/winrate.py` 查表。
    #:
    #: 和 `effective` 的区别只在口径：那一项数「能让向听再降的牌还剩几张」，
    #: 这一项直接问「这手牌最后和得了的概率」。`Weights.winrate` 打开时顶替
    #: `effective` 那一项。默认 0 = 不生效（兜底路径拿不到它，就是 0）。
    win_p: float = 0.0

    #: 这张牌自己是**几重普通宝牌**。0 = 不是。
    #:
    #: 杠之后会有多张宝牌指示牌，同一张牌可能被两张指示牌同时指着，**那就是双宝**。
    #: 所以要按指示牌逐张**数**，不能先塞进 `set` 去重（`dora_set` 是去重过的）。
    #:
    #: 和 `is_red` 分开是有意的：实际打牌里两者的权重会分开调——赤五**永远**值一番，
    #: 普通宝要看有几个指示牌。合成一个「总番数」就把这两种价值绑死了，调不动。
    n_dora: int = 0
    #: 是不是赤五。赤五永远是宝牌，不看指示牌。
    #: 也决定打哪一张——同是 `4` 的两张牌，一张赤一张不赤。
    is_red: bool = False

    #: 这张牌属于哪一档（1~15），见模块开头的「牌种分档」。
    #:
    #: 由 `tile_kind(tile, state.seat_wind(me), state.round_wind())` 算出来，
    #: 打分时查 `Weights.kind` 取权重。`0` 表示没分类（不加分）——`pick_discard`
    #: 那条兜底路径不碰 state，风牌只能算客风，会传一个偏小的档。
    tile_kind: int = 0

    #: 这张牌同花色的**最近距离**（`kind_n` 函数）：字牌 −1，其余 0~9。
    #:
    #: 打分时查 `Weights.kind_n` 另加一项。和 `tile_kind` 正交——一个说「这是几」，
    #: 一个说「它旁边有没有牌」，两件事合起来才够描述一张牌该不该打。
    kind_n: int = -1

    #: 打完这张之后，手上还剩几张**符合 `Scope.safety_keep` 的安全牌**（已按配额封顶）。
    #:
    #: **这是「留退路」的执行口径**（`开发记录.md` 0.9.46）。`Scope.keep_quota()`
    #: 算出这一手该留几张，这个字段数的是「打完这张后真能留几张」——两者一比就知道
    #: 这张牌会不会把退路用光。`feat` 按每条 `KeepRule` 的交集算（一张牌要同时
    #: 对规则认的几家都安全），再 `min(实际张数, quota)` 封顶，所以它不会奖励
    #: 「多留超出配额」的牌。
    #:
    #: 默认 0 = 不启用。只有 `feat.extract(state, keep=scope)` 传了带
    #: `safety_keep` 的 Scope 才会填。
    keep_safe: int = 0

    #: 对三家的**期望**危险度，**按相对座位排：下家 → 对家 → 上家**。
    #:
    #: = `OppView.danger(tile)`（`fit_danger` 在 `shanten == 0` 上拟合的
    #: 条件危险度）× `meld.tenpai_probability`（立直 1.0，未立直查
    #: `threat_p[副露数][该家已打牌数]`）。见 `feat._discard_options`。
    #:
    #: 这个顺序不是随意的：`Scope.cap_tuple()` 和 `KeepRule.seats` 都用相对座位，
    #: 三边要能直接 `zip` 起来逐家比。`Features.opps` 也是这个顺序（见 `feat.extract`）。
    #:
    #: 现在是三档：0.0 现物 / 1.0 筋 / 2.0 都没（见 `OppView.danger()`）。
    #: **类型是 float 而不是 int**，为的是将来能往中间插值——「两筋一现物」
    #: 「壁」这些情况会落在 0.5 附近，那时候改 `OppView.danger()` 就行，
    #: 用它的 `Scope.danger_cap` 不用动。
    danger: tuple[float, ...] = ()

    #: 打完之后那 13 张的**形态分**（`struct.structure_score`），越高越好。
    #:
    #: 补 `eff` 和 `kind` 都够不着的那一维：两面搭子和边张搭子的进张数可能
    #: 完全一样，听牌形状却差很远。
    shape: float = 0.0
    #: 打完之后那 13 张的**等效成型面子数**（统一价值贪心选中的面子数；
    #: 第 6 组是面子时 ×0.6、缺组递进时整体缩放，所以可以是小数，通常 0~4）。
    #:
    #: `shape` 的正交补充：「面子 0 分」在向听固定时不成立（人的条件 logit 里，
    #: 控制 shape 后成型面子仍有独立正效应，见 `Weights.menzu`）。0 = 没填。
    menzu: float = 0.0
    #: 打完之后这手牌的**役种潜力分**（`potential.yaku_value`），越高越好。
    #:
    #: 目前只算断幺九：打完这张之后手里还有没有幺九字牌。1 番 ≈ 1.5 分，
    #: 标定见 `potential.py`。
    yaku: float = 0.0

    #: `yaku` 的 **24 个分项**，顺序同 `potential.YAKU_KEYS`。
    #:
    #: 0.9.129 起填。只给条件 logit 拆项标定用（`artifacts/fit_yaku_split.py`）：
    #: 打分的 `score_option` 仍然只读 `yaku` 总和，**不看这个字段**，所以它是
    #: 纯旁路——不填就是空元组，一行行为都不改。
    #:
    #: 存的是**现役配置下**的分项值（不是单位进度）。标定时按
    #: `分项 / 该役现役分值` 反推出单位进度——这个比值在 23 项上是精确常量
    #: （见 `artifacts/probe_yaku_unit.py`），只有役牌例外（三个字段被混合）。
    yaku_split: tuple[float, ...] = ()

    #: 打掉之后**面子手**几向听（`shape.standard_shanten`），`Weights.shanten_std`
    #: 打开时进打分。**-1 = 没填**（手工构造的候选、或调用方没算），不生效。
    #:
    #: 补的是「两条路线并存」那一维：`shanten` 是 `min(标准型, 七对子, 国士)`
    #: 的合并口径，而 `structure_score()` 只分解面子手——两条路线并存时，形态分
    #: 会拿「面子手 2 向听」去压「面子手 1 向听」，两者打架（实测 34.7% 手牌
    #: 有这种分叉）。这是原来 `Weights.std_layer` 那个硬筛的线性化版本。
    #:
    #: **只能放最后**：前四个字段没有默认值，这个有。
    shanten_std: int = -1


def _agg_danger(danger, agg: str) -> float:
    """多对手危险度聚合（`Weights.danger_agg`）：

    * `"max"`：`max(v)`（旧口径）；
    * `"sum"`：`sum(v)`（默认，现行口径）；
    * `"union"`：`1 − Π(1 − clamp(v, 0, 1))`（各自独立放铳事件的并集）。
    """
    if not danger:
        return 0.0
    if agg == "max":
        return max(danger)
    if agg == "union":
        rest = 1.0
        for v in danger:
            rest *= 1.0 - min(1.0, max(0.0, v))
        return 1.0 - rest
    if agg == "sum":
        return sum(danger)
    raise ValueError(f"未知 danger_agg: {agg!r}")


def score_option(o: DiscardOption, weights: Weights | None = None) -> float:
    """一张候选值多少分。分高的打出去。

    这个函数是**唯一的打分处**——`pick_discard`（底层，不知道对手）和
    `choose_from_options`（特征层口径）都走它，两边的行为不会漂。

    **`weights=None` 时现取 `current()`，不是拿定义时的快照。** 原来默认值是
    `DEFAULT_WEIGHTS`，而 Python 的函数默认参数**在定义时就求值**——座位级
    `configure` 改了当前值之后，这里还会用那份旧的，等于配置静默失效。
    这条和 `_yaku_progress` 吞 `cfg` 是同一类错误（0.9.125 第三节）。
    """
    if weights is None:
        weights = current()
    score = weights.eff * o.effective
    #: 向听项。**2026-12-13：这是原来那道硬筛的线性化。** 候选池不再按
    #: 「打完不升向听」过滤（`feat._discard_options` / `pick_discard` 只按
    #: `pool_k` 取半径），改由这两项罚分——向听终于是**可交易的分数**，
    #: 染手 / 全带那些「主动退一向听」的路线才存在。
    #:
    #: 合并向听（含七对子 / 国士）和面子手向听分开罚：后者是原 `std_layer`
    #: 的职责，`structure_score` 只分解面子手，两者并存时会打架。
    #: `-1` 是「没填」的哨兵（手工构造的候选没有这一项）。
    if weights.shanten:
        score -= weights.shanten * getattr(o, "shanten", 0)
    if weights.shanten_std:
        _ss = getattr(o, "shanten_std", -1)
        if _ss >= 0:
            score -= weights.shanten_std * _ss
    # 形态和役种排在进张之后、摸切和牌种之前。顺序有含义：进张是硬指标
    # （少 4 张就少 4 分，翻不了盘），这两项负责的是「进张一样多的时候选哪个」，
    # 而摸切和牌种是更弱的偏好，不该压过结构。
    # `getattr` 是给手工构造的候选留的活口：测试和外部调用方常用
    # `SimpleNamespace` 拼一个只有几项的对象来测单项，硬要 `o.shape` 会炸。
    # 真候选（`DiscardOption`）这两个字段总是有的。
    if weights.struct and getattr(o, "shape", 0.0):
        score += weights.struct * o.shape
    if weights.menzu and getattr(o, "menzu", 0):
        score += weights.menzu * o.menzu
    if weights.yaku and getattr(o, "yaku", 0.0):
        score += weights.yaku * o.yaku
    if weights.value and o.value:
        # 点数折成「分」：7,000 点 → 7 分，和一张进张（1 分）同量纲
        score += weights.value * (o.value / 1000.0)
    if weights.winrate:
        # 和率项。**打开时 `eff` 由调用方置 0**（见 `Weights.winrate` 和
        # `act._plan_weights`），不然就是速度记两遍。`getattr` 给手工构造的候选留活口。
        score += weights.winrate * getattr(o, "win_p", 0.0)
    if o.is_drawn:
        score += weights.tsumogiri
    if o.n_dora and 0 < o.tile_kind < len(weights.dora):
        # 按 tile_kind 查表（0 未分类 / 10 空，权重为 0）；乘重数，杠后双宝加倍。
        score += weights.dora[o.tile_kind] * o.n_dora
    if o.is_red:
        # 和普通宝分开算，两个权重可以各自调
        score += weights.red
    if o.tile_kind and o.tile_kind < len(weights.kind):
        # 查表。0 是「没分类」，直接跳过；越界也跳过而不是抛——表长在
        # `__post_init__` 里已经卡过，走到这儿说明是别人现造的对象。
        score += weights.kind[o.tile_kind]
    gap = getattr(o, "kind_n", -1)
    if 0 <= gap < len(weights.kind_n):
        # 同一档的牌，旁边有牌和没牌该不该打，差着好几倍。和上面那张表**相加**，
        # 不是相乘——`kind` 有正有负，乘一个小系数会把负数推向 0，方向反掉。
        score += weights.kind_n[gap]
    if weights.suit and o.tile < 27:
        # 花色那一维。字牌（27~33）没有花色，不吃这一项——染手的目标本来就是
        # 「字牌留不留」由 `kind` 管，两维别打架。
        score += weights.suit[o.tile // 9]
    if weights.safety and o.danger:
        # 2026-12-17 v1.1.2：期望危险默认按三家**求和**（`Weights.danger_agg`）。
        # 旧 `max` 把多对手同时的放铳机会吞掉了；在 180,912 个真实决策集上，
        # sum 的期望命中 2.88% / 实际 2.87%，max 只有 2.15%
        # （p_sum≥2.1 档 16.0% vs 8.6%）。A/B 可切 max / union。
        score -= weights.safety * _agg_danger(o.danger, weights.danger_agg)
    if weights.keep and getattr(o, "keep_safe", 0):
        # 留退路：每剩一张安全牌加 `keep` 分。已经按配额封顶（见 `keep_safe`），
        # 所以这里只管加分，不需要再和 `Scope.keep_quota()` 比。
        score += weights.keep * o.keep_safe
    return score


def choose_option(options, weights: Weights | None = None,
                  scope=None) -> DiscardOption:
    """从特征层给的候选里挑一张，**返回整个候选**。

    `scope` 是巡级状态机划的圈（`mjbot/scope.py` 的 `Scope`）。**这里不 import
    它**——用的是鸭子类型：只要对象有 `unlimited` 和 `allows(o)` 就行。
    这样执行器这一层不知道自己被谁管着，第 5 步以后换状态机的实现不用动这里。

    **圈收紧到一个候选都不剩的时候，退回全集。** 绝不能空手——空手就是
    chombo，宁可打一张超出范围的牌。这条比「守住范围」重要：范围是策略，
    打出去是规则。

    返回对象而不是 tile 的原因：赤五和普通五是**同一个 `tile`**，光有 id
    分不出打哪张（见 `DiscardOption.is_red`）。

    `weights=None` 时现取 `current()`；原因同 `score_option`。
    """
    if weights is None:
        weights = current()
    # **`weights.safety > 0` 且候选带危险度时，闸门让位给评分。** 危险度已经进
    # `score_option`，再砍一遍池子就会在「没现物」的时候退回全集——那等于完全
    # 不设防，是这个 bot 原来最大的问题。两条路只该走一条。
    #
    # 但候选没带 `danger`（手工构造、或者底层 `pick_discard` 那条不知道对手的
    # 路）时不能让位：那会变成既没闸门也没评分，两头落空。
    has_danger = bool(options and options[0].danger)
    if (scope is not None and not scope.unlimited
            and not (weights.safety and has_danger)):
        pool = [o for o in options if scope.allows(o)]
        if pool:
            options = pool

    if not options:
        raise ValueError("没有候选牌可打")
    best_key = None
    best = None
    for o in options:
        # 平手时：先按 tile 排序（老行为），tile 也相同时**先打普通的**
        # ——那就是「同有普通五和赤五时切普通五」，不用额外规则，排序键自己带出来。
        key = (-score_option(o, weights), o.tile, o.is_red)
        if best_key is None or key < best_key:
            best_key = key
            best = o
    assert best is not None
    return best


def choose_from_options(options, weights: Weights | None = None,
                        scope=None) -> int:
    """同 `choose_option`，但只返回 `tile`。

    要区分「打赤五还是打普通五」的调用方直接用 `choose_option`。
    """
    return choose_option(options, weights, scope).tile


def chiitoi_decay(eff_chi: int, half: float | None = None) -> float:
    """七对子路线**独有进张**的折价系数，`0 <= 返回 <= 1`。

    `eff_chi` 是「摸到能降七对子向听、但面子手和国士都没动」的那些牌的
    剩余枚数（由 `effective_tiles(..., chiitoi_damp=True)` 数出来）。

        decay(x) = half / (half + x)

    `half` 默认取 `PotentialConfig.chiitoi_eff_half`（12.0）。语义是
    「这条路线在等效速度上最多贡献 `half` 张」——`x × decay(x)` 单调递增、
    上界为 `half`。为什么用这个形式、12 是怎么来的，见该字段的注释。

    边界：

        x <= 0        1.0（没有可折的进张，恒等）
        half <= 0     0.0（七对子进张完全不参与速度）
        half -> 无穷  1.0（关掉折价，回到并集口径）

    2026-12-12 新增。替换原来按向听分 1/2/3 档给 0.6/0.4/0.3 的做法：
    那三档和向听强绑、在档位边界跳变，而且用的是理论进张而不是实际剩余。
    """
    if eff_chi <= 0:
        return 1.0
    if half is None:
        half = potential_current().chiitoi_eff_half
    if half <= 0:
        return 0.0
    return half / (half + eff_chi)


def effective_tiles(counts: list[int], need: int, seen: list[int],
                    base: int | None = None, cutoff: int | None = None,
                    *, chiitoi_damp: bool = False) -> float:
    """摸到哪些牌能让向听数下降，把这些牌的剩余枚数加起来。

    counts 是**手里**的牌（调用方负责把候选那张先扣掉）。

    两个可选的省算参数：

    `base`    调用方已经算过的向听数。`pick_discard` 第一遍刚好算过，传进来省一次。
    `cutoff`  早停阈值。剩下的牌种全算作有效也追不上它，就没有再算的必要了。
              这里用的是**上界**判定（`total + headroom <= cutoff`），不是
              「超过当前最优就停」——后者会返回一个偏小的值，那会改变排序结果。
              赢了的候选必须是真赢，输了的可以只给个下界。

    ## `chiitoi_damp`：七对子那一路进张的折价

    `shanten()` / 本函数都是 `min(面子手, 七对子)` 的**合并口径**，七对子的
    进张和面子手的进张是**并集**相加的。但七对子最终型（2 番、单骑听）兑现率
    更低，所以那一部分在「速度」这一维上被高估。

    打开这个开关之后：

        1. 逐张判「降的是哪条路线」：`shanten_split` 说面子手和国士都没动、
           只有七对子降了 → 计入 `chi_total`；其余照旧全价计入 `total`
        2. 最后把 `chi_total` 按 `chiitoi_damp(chi_total)` 折价，从 `total` 里
           换掉那一块

    **只看实际进张张数，不看向听。** 同一个 2 向听，牌河把七对子进张吃掉一半
    时折价会自己变大，不需要再补一条「按向听查表」的规则。

    折价只影响**返回值**，不影响早停的安全性：衰减后的值恒 ≤ 未衰减值，
    所以「未衰减都追不上 `cutoff`」仍然是有效的早停理由（那时返回的是下界，
    和原来的语义一样）。

    默认 `False` = 并集口径，和 2026-12-12 之前逐位相同。`tools/check/` 下那批
    标定脚本（`fit_winrate` / `fit_meld` / `probe_eff_dist`）走的就是这条路，
    所以它们的口径没有被这次改动带偏。
    """
    if base is None:
        base = shanten(counts, need)
    # 已经听牌的情况最常见，也最贵——直接查听牌张，不用把 34 种摸一遍。
    # 听牌不走向听下降，也就没有「七对子独有进张」可言，折价不适用。
    if base == 0:
        return sum(max(0, 4 - counts[t] - seen[t]) for t in winning_tiles(counts, need))

    # 只有门清、且还在一向听或更远时，七对子那条路线才可能被单独折价。
    # 基准三条线的向听各算一次，循环里每张进张再和它们比。
    if chiitoi_damp and need == 4 and base >= 1:
        std0, chi0, kok0 = shanten_split(counts, need)
    else:
        std0 = chi0 = kok0 = None

    headroom = sum(max(0, 4 - counts[t] - seen[t]) for t in range(34))
    total = 0
    chi_total = 0
    for t in range(34):
        cap_t = max(0, 4 - counts[t] - seen[t])
        headroom -= cap_t
        if cap_t == 0:
            continue
        counts[t] += 1
        if shanten(counts, need) < base:
            total += cap_t
            if std0 is not None:
                # 只有「面子手和国士都没降、仅七对子降了」才算那条路线的独有进张。
                # 两边都降的牌价值由面子手那条路承担，全价计入，不折。
                std1, chi1, kok1 = shanten_split(counts, need)
                if std1 >= std0 and kok1 >= kok0 and chi1 < chi0:
                    chi_total += cap_t
        counts[t] -= 1
        if cutoff is not None and total + headroom <= cutoff:
            # 早停。七对子那一段按「完全不贡献」算——没数完的 `chi_total`
            # 不能拿来求 `decay`（系数会偏大，结果就不是下界了）。
            return total - chi_total
    if chi_total:
        # 用整段折价系数乘一次，而不是逐张累乘——`decay` 的自变量是总张数。
        total = total - chi_total + chi_total * chiitoi_decay(chi_total)
    return total


def pick_discard(counts: list[int], drawn: int | None, seen: list[int],
                 need: int, candidates=None, *,
                 weights: Weights | None = None,
                 dora: frozenset[int] = frozenset(),
                 yaku_dora: frozenset[int] | None = None,
                 turn: int = 0,
                 seat_wind: int | None = None,
                 round_wind: int | None = None,
                 meld_tiles=(),
                 melds=None,
                 chanta_dora=None,
                 hand_red_kinds=None) -> int:
    """在 hand 的计数表里挑一张打。返回牌的种类 id。

    这是纯函数，不碰 state——因为有两处要共用它：

        bot.py      mjai 的 stdin/stdout 那条路（没有合法动作表，自己算）
        run_env.py  riichienv 那条路（host 给了 legal_actions，只在这里面挑）

    分两遍筛，因为一遍全算太贵：

        第一遍  每张候选只看向听数
        第二遍  只对「打完向听最小」的那几张算有效牌，再按权重打分
        兜底    只有一张最优候选时，连有效牌都不用算

    第二遍的排序键：

        1. 加权分数（越高越愿意打），见 `Weights`
        2. 牌的 id 小的优先，纯粹让答案稳定

    **向听是可交易的分数，不是门槛**（2026-12-13）。早先它是字典序第一键，
    候选池先按 `s == best` 筛一遍——于是「为染手 / 全带主动退一向听」在结构上
    不存在。标定数据显示人类只有 12.4% 的分歧愿意差一向听，所以硬拦着曾经是
    合理的近似；但那 12.4% 恰好就是这些役的全部来源，代价是七个役相对人类
    系统性偏低（混一色 0.56x、清一色 0.37x、纯全 0.13x）。现在由
    `Weights.shanten` / `shanten_std` 罚分，`pool_k` 只限半径。

    **这条路看不见两样东西**，都是因为它不碰 state：赤五（`is_red` 恒 False，
    `n_dora` 只会是 0/1），以及风向（`seat_wind` / `round_wind` 不传时风牌
    一律算客风）。精确算要走特征层。它只在手牌张数不对时兜底——那种情况本身
    已经是 bug，兜底的职责是「打出一张合法的牌」，不是「打对」。
    """
    if weights is None:
        weights = current()
    if candidates is None:
        candidates = [t for t in range(34) if counts[t] > 0]

    # 第一遍：看每张候选打完之后的向听（**不筛，只按半径取池**）
    #: **2026-12-13：从「字典序硬筛」改成「按半径取池 + 向听进打分」。**
    #: 原来这里是 `cands = [t for s, _, t in scored if s == best_s]`，向听一旦
    #: 不是最优就当场出局——`Weights.yaku` 再大也只能在同向听的候选之间比，
    #: 染手 / 全带那些「主动退一向听」的路线在结构上不存在（实测那七个役相对
    #: 人类全部系统性偏低）。现在只按 `pool_k` 取半径，两个向听都交给
    #: `score_option` 罚分（`Weights.shanten` / `shanten_std`）。
    #:
    #: `shanten_std` 为 0 时不算面子手向听——省一次 DFS，`DiscardOption` 用
    #: −1 表示「没填」。
    pool_k = weights.pool_k
    scored: list[tuple[int, int, int]] = []
    for tile in sorted(candidates):
        counts[tile] -= 1
        s = shanten(counts, need)
        ss = standard_shanten(counts, need) if weights.shanten_std else -1
        counts[tile] += 1
        scored.append((s, ss, tile))
    if not scored:
        raise ValueError("没有候选牌可打")
    best_s = min(s for s, _, _ in scored)
    scored = [x for x in scored if x[0] <= best_s + pool_k]
    if len(scored) == 1:
        return scored[0][2]

    # 第二遍：对池内的算有效牌并打分
    #: 纯 eff 早停只在**池子也是单一向听**时才安全：`cutoff` 拿 `best_eff` 当
    #: 下界，而不同向听的 `effective` 不可比（池里 2 向听的 15 枚「看起来」
    #: 比 1 向听的 8 枚多）。所以 `pool_k > 0` 时一律关早停。
    pure = weights.is_pure_eff() and not pool_k
    _pot = potential_current()
    _struct_kw = dict(
        ryanmen=_pot.struct_ryanmen, pair=_pot.struct_pair,
        kanchan=_pot.struct_kanchan, penchan=_pot.struct_penchan,
        sixth_scale=_pot.struct_sixth_scale,
        meld_equiv=meld_equiv_for(weights.struct, weights.menzu),
        no_pair_penalty=_pot.struct_no_pair_penalty,
        few_groups_penalty=_pot.struct_few_groups_penalty,
    )
    best_key = None
    best_tile = None
    best_eff = None
    for s0, ss0, tile in scored:
        # `kind_n` 要看**打之前**的 14 张（对子要算进去），所以得在 `-= 1` 之前。
        gap = kind_n(tile, counts)
        counts[tile] -= 1
        #: 和 `feat._discard_options` 同口径的副露组数 / 混全带两入参
        #: （2026-12-16：兜底路原来只按 `meld_tiles//3` 推、也不传下面两个，
        #: 加杠时组数会多算、混全带路线分不同，会让两路的路线门控分叉）。
        _n_melds = len(melds) if melds is not None else len(meld_tiles) // 3
        _red_after = hand_red_kinds
        if (_red_after is not None and counts[tile] == 0
                and tile in _red_after):
            _red_after = _red_after - {tile}
        # `base` 必须传**这张牌自己的**向听（`s0`），不能传 `best_s`：
        # `effective_tiles` 数的是「摸到能降到 base 以下的牌还剩几张」，池里各
        # 候选向听不同，共用同一个 base 会让「比最优差一向听」的候选数出一批
        # 根本降不下来的牌，eff 虚高。
        # `chiitoi_damp=True` 和 `feat` 那条路同口径——两处各算一套会让
        # `test_feat` 的「两条路一致」直接漂掉。
        eff = effective_tiles(counts, need, seen, base=s0,
                              cutoff=best_eff if pure else None,
                              chiitoi_damp=True)
        # 形态和役种必须在 `counts` 还是 13 张的时候算——`+= 1` 之后就变回
        # 14 张，`structure_terms` 张数对不上会直接返回 `(0, 0)`，白算。
        # 2026-12-17：`shape` 与 `menzu` 来自同一套统一价值贪心（和 `feat`
        # 主路径同一个 `structure_terms`、同一份 `_struct_kw`；`menzu` 可以是
        # 小数：第 6 组是面子或叠加缺组递进系数时）。
        if weights.struct or weights.menzu:
            shp, menzu_a = structure_terms(
                counts, need, chiitoi_pair=_pot.chiitoi_shape, **_struct_kw)
        else:
            shp, menzu_a = 0.0, 0.0
        # 役种潜力要**牌 id**（27~30）的风位，不是 0~3——`yaku_value` 里是拿
        # `t in range(27, 34)` 去比的。`n_melds` 也从副露张数推：每组 3 或 4 张。
        #: **`dora` 与 `yaku_dora` 是两个语义，别合并。**
        #:
        #: `dora` 是去重的表宝，只用来给 `n_dora` 打 0/1（赤五由 `is_red`
        #: 单独记，混进 `dora` 就是重复计）。`yaku_dora` 是 `yaku_parts`
        #: 要的那一套——表宝 **加三种赤五**（`potential.dora_types`）。
        #:
        #: **2026-12-11 `yaku_pph` 转默认时暴露的分叉**：这条兜底路原来只传
        #: 表宝，特征层传的是 `dora_types`。赤五影响混一色的线外宝牌惩罚，
        #: 所以两边的混一色分值本来就不同，只是老公式下差异被淹没；走 P 曲线
        #: 之后在陡峭段被放大，141 个决策点里有 3 个翻转（`test_feat` 那条
        #: 「两条路必须一致」抓到的）。
        yak = (yaku_value(counts, meld_tiles,
                           n_melds=_n_melds,
                           seat_wind=Z_START + seat_wind if seat_wind is not None else Z_START,
                           round_wind=Z_START + round_wind if round_wind is not None else Z_START,
                           melds=melds,
                           dora=yaku_dora if yaku_dora is not None else dora,
                           turn=turn, chanta_dora=chanta_dora,
                           hand_red_kinds=_red_after)
               if weights.yaku else 0.0)
        #: 2026-12-16 多余对子惩罚（和 `feat._discard_options` 主路径同口径）：
        #: 一般型之和 > 七对子时才罚；兜底路只在这个系数非 0 时多算一次分项，
        #: 默认 0 = 不多花这笔钱、行为逐位不变。
        if weights.struct and _pot.excess_pair_penalty:
            _yp = yaku_parts(
                counts, meld_tiles, n_melds=_n_melds,
                seat_wind=(Z_START + seat_wind if seat_wind is not None else Z_START),
                round_wind=(Z_START + round_wind if round_wind is not None else Z_START),
                melds=melds,
                dora=yaku_dora if yaku_dora is not None else dora,
                turn=turn, chanta_dora=chanta_dora,
                hand_red_kinds=_red_after)
            if standard_beats_chiitoi(_yp):
                shp, menzu_a = structure_terms(
                    counts, need, chiitoi_pair=_pot.chiitoi_shape,
                    excess_pair_penalty=_pot.excess_pair_penalty, **_struct_kw)
        counts[tile] += 1

        # 打分走 `score_option`，和特征层那条路是同一份逻辑——两处各写一遍，
        # 迟早会漂（今晚已经栽过三次同类）。
        #
        # 这条路只有 `dora` 集合（去重过的），也看不见赤五——它是兜底，不是常态。
        # 所以 `n_dora` 只能给 0/1，`is_red` 一律 False。要精确区分赤五走特征层。
        # 同理，不传 `seat_wind` / `round_wind` 时风牌只能算客风（见 `tile_kind`）。
        o = DiscardOption(tile=tile, shanten=s0, shanten_std=ss0, effective=eff,
                          is_drawn=tile == drawn,
                          n_dora=1 if tile in dora else 0,
                          tile_kind=tile_kind(tile, seat_wind, round_wind),
                          kind_n=gap,
                          shape=shp, menzu=menzu_a, yaku=yak)
        key = (-score_option(o, weights), tile)
        if best_key is None or key < best_key:
            best_key = key
            best_tile = tile
            best_eff = eff
    assert best_tile is not None, "有候选却一个都没选中"
    return best_tile


def choose_dahai(state, weights: Weights | None = None) -> int:
    """mjai 那条路的入口：从 GameState 里挑一张打。"""
    me = state.me or 0
    return pick_discard(
        state.my_counts(),
        state.drawn,
        counts_of(state.all_seen()),
        state.need,
        [t for t in set(state.hand)],
        weights=weights,
        dora=dora_set(state.dora_markers),
        #: `yaku_parts` 要的那一份：表宝 + 三种赤五，和特征层同一个口径
        #: （`feat.py` 也调 `dora_types`）。见 `pick_discard` 里那段说明。
        yaku_dora=dora_types(state.dora_markers),
        # 巡目：混一色 / 清一色要算「还剩多少巡够不够补齐」，同 `dora` 一样
        # 由这里喂进去——`pick_discard` 是纯函数，不碰 state。
        turn=getattr(state, "turn", 0),
        # 风向从状态层拿——`pick_discard` 不碰 state，得由这里喂进去，
        # 否则自风 / 场风会被当成客风，该留的牌被推着打出去。
        seat_wind=state.seat_wind(me),
        round_wind=state.round_wind(),
        # 副露的牌也要喂进去：役种潜力（断幺）得知道副露里有没有幺九，
        # 不然这条兜底路和特征层那会算出差一截的分，两条路就分叉了。
        meld_tiles=[t for m in state.melds[me] for t in m["tiles"]],
        # 结构版同一批副露，只给三暗刻 / 四暗刻——那两个要 `kind`。
        melds=list(state.melds[me]),
        #: 2026-12-16 补：和 `feat._discard_options` 同口径的混全带两入参。
        chanta_dora=(dora_from(state.dora_markers[0])
                     if state.dora_markers else None),
        hand_red_kinds=set(state.hand_red_kinds),
    )
