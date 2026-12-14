"""和了期望：给一副手牌一个「离和牌有多远」的数。

    value = hand_value(state, 打完之后的 13 张, need, wall)

## 为什么不是向听数

`DiscardOption.effective` 数的是「打掉之后能让向听再降的牌还剩几张」，衡量
「离听牌多近」；目标是「离和牌多近」。向听数把「两向听→一向听」「一向听→
听牌」「听牌→和了」当成等距的三段，实际每段差得很远。

实测代价（`probe_riichi.py`，200 场 453 个**立直**点）：好型率 36%，9–10 巡 41%。
形状分布：两面 40% / **嵌张 28%** / 单骑 15% / 双碰 9% / 边张 8%。

**人类参照是 58.0%，不是 65~70%。** 2026-12-08 23:50 用
`tools/check/probe_human_riichi.py 1000` 实测（1,000 份天凤半庄、5,008 个立直点，
口径和 `probe_riichi` 完全一致——都是「实际宣言立直、宣言牌打掉之后那 13 张」）：

| | 总体 | 1–4 | 5–6 | 7–8 | 9–10 | 11–12 | 13–14 | 15+ |
|---|---|---|---|---|---|---|---|---|
| 人类 | **58.0%** | 57.1% | 61.1% | 60.8% | 59.0% | 57.5% | 54.5% | 44.1% |
| bot | 36% | 35% | 32% | 34% | 41% | 35% | 42% | 28% |

形状对照（这是缺口的位置）：

| 形状 | 人类 | bot | 差 |
|---|---|---|---|
| 两面 | 62.4% | 40% | **−22pp** |
| 嵌张 | 16.8% | 28% | +11pp |
| 单骑 | 5.3% | 15% | **+10pp** |
| 双碰 | 10.9% | 9% | −2pp |
| 边张 | 4.6% | 8% | +3pp |

**旧文档那个「65~70%」没有实测来源**，是估的。真靶子是 58%，差距 22pp 而不是 35pp。

顺手排除了一个假设：把 `Weights.kind` 整张表乘 0（牌种权重完全不起作用）之后，
9–10 巡好型率 27.7% → 34%，5–6 巡 34% → 43%。那是「能立直点」口径下的老数，
但结论方向仍成立：**它在拖后腿，但只解释 6~9 个点**。而 `kind` 表本身是标定过的
（`tune_kind.py`，1,500 份，和人类选得一样 63.4% → 65.4%），所以别把它的**方向**
当错——要看的是它和 `eff` 的量级配比。

## 四层，全部返回期望点数

| 当前向听 | 用哪层 | 修什么 | 成本 |
|---|---|---|---|
| 打完听牌 | depth 0 | 换听、摸切、选听哪张 | 一次 `winning_tiles` |
| 打完一向听 | depth 1（`deep` 开关） | 拆两面搭子的代价 | 进张 × 打法 × depth 0 |
| 打完两向听 | depth 2（`deep2` 开关） | 更早的搭子选择 | 进张 × 打法 × depth 1 |
| 更远 | 返回 0，退回旧口径 | 修不到 | 0 |

**注意 `hand_value` 收的是「打完之后的手牌」**，所以当前向听 1 的手牌，打完就是
听牌形，depth 0 直接生效——那一档不需要 `deep`。

## 性能账单（2026-12-10 23:05 实测）

`rule.py` 的 `Weights.value` 那条注释原来写「开它之前先看 `value.py` 的性能账单」，
而**这一节一直不存在**。补上——`simple.py 150 all`（12 进程）四档墙钟：

| 档 | 开关 | 耗时 | 相对 |
|---|---|---|---|
| 关（默认） | — | 23.9s | 1.00× |
| **depth 0** | `MJ_VALUE=1` | 24.1s | **1.01×** |
| depth 1 | `+ MJ_VALUE_DEEP=1` | 26.6s | 1.11× |
| depth 2 | `+ MJ_VALUE_DEEP2=1` | 45.1s | 1.89× |

**只开 depth 0 是免费的**（+0.2s 在噪声内）；「贵」只对 `deep2` 成立，它展开的是
「进张 × 打法 × depth 1」，量级差得很远。所以真要试 `value`，从 depth 0 起步。

`feat.py` 里 `hand_value` 是**无条件调用**的，但 `enabled=False` 时它第一行就返回 0，
所以「关着」的代价只是一次空调用。

## 开关的配对逻辑（2026-12-10 23:2x 实测更正）

`act._plan_weights` 里有一句自动配对（`act.py:507`）：

    if value.current().enabled and not w.value:
        w = replace(w, value=3.0)

所以「两个开关都得设」这个说法**只对一半**。40 场冒烟（`simple.py 40 all`，
同一批种子 9700+37k）：

| 配置                                   | 实际 `Weights.value` | 顺位 / 终局点数   |
| -------------------------------------- | -------------------- | ----------------- |
| 都关（默认）                           | 0                    | 2.62 / 24,705     |
| **只开 `value.enabled`**               | **自动 3.0**         | 2.55 / 25,832     |
| `value.enabled` + `weights.value=0`    | **自动 3.0**         | 2.55 / 25,832（与上一行逐位相同） |
| `value.enabled` + `weights.value=0.1`  | 0.1                  | 2.62 / 24,705（与「都关」**逐位相同**） |
| `value.enabled` + `weights.value=0.3`  | 0.3                  | 2.58 / 24,915     |
| `value.enabled` + `weights.value=0.5`  | 0.5                  | 2.58 / 24,738     |
| `value.enabled` + `weights.value=0.8`  | 0.8                  | 2.58 / 24,915（与 0.3 **顺位分布相同**） |
| `value.enabled` + `weights.value=1.5`  | 1.5                  | 2.55 / 25,858（与 3.0 几乎相同） |
| 只设 `weights.value=0.1`（value 关）   | 0.1                  | 无效：`hand_value` 恒返 0 |

四条推论：

1. **只开 `value.enabled` 就够了**，它自动拿到 3.0。那是个「压过 `eff` 项」的量级：
   `3.0 × 7,000/1000 = 21 分`，而 `eff` 项只有 2~4 分、`struct` 不到 1 分。
2. **`weights.value=0` 表达不了「关」**——`not w.value` 对 0 为真，会被抬成 3.0。
   要关只能关 `value.enabled`。
3. **响应是离散台阶，不是连续曲线**：0.1 与「关」逐位相同、0.3/0.5/0.8 三者顺位
   分布一模一样、1.5 与 3.0 几乎一样。权重只在「某张牌跨过排序阈值」时才改变行为，
   中间全是平台。**所以扫这个权重必须用大跨度**，0.02 这种步长扫的是台阶内的同一格。
4. **上面那些 0.03 的顺位差是 40 场的噪声，不是方向。** 这条冒烟只证明「接上了」
   ——判据是「0.1 与关逐位相同、0 被抬成 3.0」这两条，它们不依赖样本量。

> **`Weights.value` 单独设（`value.enabled` 关着）仍然无效**——这一点没变，
> `hand_value` 第一行就返回 0，乘到的永远是 0。和 `Weights.eff` 被清零是同一类坑
> （`开发记录.md` 0.9.139）。
>
> **入口 0.9.140 已补齐**：`--set value.enabled=true` 和 `quad --group 4` 现在都能用了。

## 验收（2026-12-08 23:35–23:41 实测，200 场 / 445~457 个立直点）

好型率（听牌种类 ≥2 的比例），三档对照：

| | 总体 | 1–4 巡 | 5–6 巡 | 7–8 巡 | 9–10 巡 |
|---|---|---|---|---|---|
| 全关（基线） | 36% | 33% | 32% | 34% | 41% |
| depth 1 | 37% | 32% | 33% | **42%** | 43% |
| depth 2 | 37% | 29% | 36% | 41% | **45%** |

**三档在 200 场规模上分不出差别**（每档 445~457 点，每段 40~100 点，噪声 ±8pp）。
中巡（7–10 巡）确实各涨 4~8pp，但早巡和晚巡同时掉几个点，总体抵消。

**这否掉了「深度不够」这个假设。** 原验收写的是「好型率上不去说明公式或深度不对」，
现在深度测到 2 了、公式（和了期望）也在算，还是不动。

## 参照值已经核过了（原编号 1，2026-12-08 23:50）

**「人类 65~70%」是错的，实测 58.0%。** `probe_human_riichi.py 1000`，口径和
`probe_riichi` 逐项对齐（见上面那张对照表）。**所以别再去追 65%**——那个靶子从来
没有实测来源，而它让「差距 35pp」这个判断整个偏了。

## 留在桌上的问题（2026-12-09 00:09 已定位，且推翻过一次结论）

**打牌层不差，问题在立直层。** `probe_first_tenpai.py`（人类 14,296 点 / bot 1,267 点）
量了「每局每座首次听牌时的形状」——那一刻还没涉及立不立，纯是打牌层的结果：

| | 人类 | bot |
|---|---|---|
| 首次听牌好型率 | 45.6% | **48.1%** |
| 两面 | 50.0% | **51.7%** |

**bot 首次听牌的两面比人类还多。** 所以别再往深度或评估函数上找——瓶颈不在这儿。

立直层的问题不是「把两面筛掉了」，是**窄听没筛**。只看门清点（副露之后不能立直，
而 bot 首次听牌点里只有 32.4% 是门清的）：

| 形状 | 人类立直率 | bot 立直率 |
|---|---|---|
| 两面 | 69.0% | 71.0% |
| **嵌张** | **44.0%** | **75.5%** |
| 双碰 | 58.8% | 79.5% |
| **边张** | **57.8%** | **88.0%** |
| 单骑 | 24.3% | 30.0% |

**bot 立得比人类多（69.1% vs 58.0%），多出来的全在窄听。** 原因在
`riichi._worth_detail` 的 `if han <= 0: return True`——嵌张可立点里 93% 是无役的，
于是全被放行。详见 `开发记录.md` 0.9.44（0.9.43 的结论错在分母，那一节有修正说明）。

## 2026-12-11：概率侧和打点侧改成复用 `riichi`

这一层原来自己写了一套和率公式（`1 − (1 − 剩余/牌山)^摸牌次数`）和三档待牌权重。
查下来那是 `riichi` 在 2026-12-08 / 12-09 两轮升级**之前**的口径：

| 维度 | `riichi`（现役） | 这里（旧） |
|---|---|---|
| 待牌权重 | `TENPAI_KIND_WEIGHT` 15 档，`fit_winrate_kind.py` 按**和牌率**标定（16,713 半庄 / 617,500 个听牌时刻） | `honor_weight` 2.80 / `terminal_weight` 1.48 / `middle_weight` 1.00，按**立直率**标定 |
| 赤五未见 | `RED_FIVE_HIDDEN = 0.8686` | 无 |
| 宝牌待牌 | `DORA_WAIT_DELTA = −0.196` | 无 |
| 单骑中张 | 已删（早期手拍补丁；当时的理由是 `eff` 下限压平了分辨率） | `tanki_middle_scale = 0.11` |
| 振听 | **减法** `furiten_penalty = 4.0`（差值恒定，数据否掉乘法） | **乘法** `furiten_scale = 0.5` |
| 和率 | `winrate.prob` 拟合表 | 自创公式 |
| 无役 | `_gain_no_yaku` 分两条路算 | `_points` 直接返 0 |
| 自摸/荣和 | `tsumo_share = 0.4733`（全量 49,512 次立直和牌 / 23,435 次自摸） | 固定荣和 |
| 里宝 + 一发 | `extra_han = 0.70`（一发 28.3% + 里宝 0.42 番） | 不算 |

自创公式的实测（假 state，门清非亲，两面听 8 枚残）：8 巡给 **99.0%**、16 巡给
**100.0%**，而同口径的拟合值是 **63.1% / 23.6%**——**它几乎不随巡目变**。原因是
`turns = wall/4`、`draws/wall = (1 + 3·ron)/4 ≈ 0.51`，于是

    P ≈ 1 − e^(−0.51 · total)

`wall` 被整个约掉了：和率只由「加权剩余枚数」决定，跟还剩几巡无关。而拟合表里
巡目是主导变量。

无役那一条影响面更大：**未立直的门清听牌里，无役的那批 `value` 恒为 0**（立直那
1 番要等宣言之后 `state.riichi[me]` 才为真），边张、双碰、单骑、以及任何带幺九字牌
的两面听全在里头。现在**只对无役那批**按「将会立直」算（`+1` 番 + `extra_han`）——
不立直就荣和不了，它必须立直，那 1 番是确定能拿的。有役手牌不吃这一项：它是
「可选立直」，实际立直率只有 25% 上下，无条件加番会把打点高估约 1.7 番，实测
后果是 bot 觉得「这手够值钱」而少弃和（和率 −0.6pt、放铳率 +0.9pt）。副露无役
仍然是 0（副露之后不能立直，永远和不了）。`MJ_VALUE_ASSUME_RIICHI=0` 可退回旧行为。

**分工**：打牌层按「这手牌最终值多少」排序，立直层只管「什么时候宣言」。
两层现在共用同一套和率和打点口径（用户 2026-12-11 确认）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from functools import lru_cache

from . import riichi, winrate
from .shape import shanten, winning_tiles
from .tiles import counts_of
from .yaku import score_hand


@dataclass(frozen=True)
class ValueConfig:
    """**默认开着，depth 1**（2026-12-10 23:4x 落默认，0.9.141）。

    关着时 `hand_value()` 恒返回 0，`score_option` 那一项不生效。`MJ_VALUE=0`
    仍可整个关掉，方便 A/B。

    ## 字段为什么从 14 个减到 8 个（2026-12-11）

    删掉的六个（`honor_weight` / `terminal_weight` / `middle_weight` /
    `tanki_middle_scale` / `furiten_scale` / `ron_factor` / `ron_factor_riichi`）
    全部是「概率侧自己写一套」留下的。现在概率走 `riichi.remaining_tiles`、
    和率走 `winrate.prob`、打点走 `riichi._points_at`，那些逐项就都没有独立
    真值源了——留着只会变成第二个会漂移的副本（`riichi` 那边 0.9.108 删八个
    软闸的依据就是这个：静默跑一个失效配置比直接删字段危险得多）。

    `extra_han` / `tsumo_share` / `furiten_penalty` **不在这个类里**，运行时读
    `riichi.current()`。同一个物理量只该有一个真值源，`MJ_RIICHI_EXTRA_HAN`
    这类出口也就同时管着两层。

    ## 为什么从「默认关」翻成「默认开」

    2v2-r 1,200 半庄（`artifacts/duel_value.py`，同牌同对手两席互对）：
    depth 1 顺位配对差 **−0.071（t −3.71）**、奖励 **+8.876（t +4.29）**；
    固定对手 `simple.py 150 all` 同向同量级（顺位 2.48 → 2.41、和了
    20.4% → 22.8%、放铳 12.3% → 12.5%、点数 +1,595）。两条尺子符号一致，
    这在速度侧那批旋钮里没出现过。

    **depth 2 不落。** 它顺位 −0.055（t −2.91）也过线，但比 depth 1 弱
    （跨批 `depth2 − depth1` = +0.016，t +0.59，点估计方向还是反的），
    成本却是 1.89× 对 1.11×。代价换不到东西。
    """

    enabled: bool = True

    #: depth 1：每个进张最多试几种打法。
    max_plays: int = 3
    #: depth 1：最多展开几种进张（按剩余枚数取前几名）。
    max_feeds: int = 12

    #: 一向听那一档要不要展开（depth 1）。**默认开**（0.9.141）。
    #:
    #: 这一档是 `value` 的主战场：和了率涨的 2.2pt 全在这里，depth 0 只涨 0.2pt。
    #: 代价 1.11×（`150 all`，12 进程）。`MJ_VALUE_DEEP=0` 可单独关掉做对照。
    deep: bool = True

    #: 三向听 / 两向听那一档再展开一层（depth 2）。**默认关。**
    #:
    #: depth 1 只覆盖「打完一向听」，而**好型的搭子是在更早的回合定下来的**：
    #: 到了「打完就听牌」那一刻，能选的只有「听哪张」，形状已经定了。所以
    #: 只开 `deep` 时，好型率的提升集中在中巡（7–8 巡 34% → 42%），
    #: 后段几乎不动（9–10 巡 41% → 43%）——2026-12-08 23:35 实测。
    deep2: bool = False
    #: depth 2 每个进张最多试几种打法。
    max_plays2: int = 2
    #: depth 2 最多展开几种进张。
    max_feeds2: int = 4

    #: 门清**无役**的听牌，按「如果立直」算打点（`+1` 番 + `riichi` 的 `extra_han`）。
    #:
    #: **这是修掉「无役恒 0」的那一刀**（2026-12-11）。真实牌局里门清无役听牌
    #: 只能立直（不立直荣和不了），那一番是确定能拿的；旧口径只在
    #: `state.riichi[me]` 为真时才算立直番，于是立直之前所有无役听牌的
    #: `value` 都是 0——边张 / 双碰 / 单骑 / 带幺九字牌的两面听全在里头。
    #:
    #: **有役手牌不吃这一项。** 它是「可选立直」，实际立直率只有 25% 上下，
    #: 无条件加 `1 + extra_han` 会把打点高估约 1.7 番。实测（150 场）：
    #: 高估之后和率 −0.6pt、放铳率 +0.9pt——bot 觉得「这手够值钱」就少弃和。
    #:
    #: `MJ_VALUE_ASSUME_RIICHI=0` 关掉，退回旧行为做 A/B。
    #:
    #: 副露手牌不受这个开关影响：副露之后不能立直，无役就是永远和不了，恒 0。
    assume_riichi: bool = True


def _on_from_env() -> bool:
    """`MJ_VALUE=0` 关掉整层（**默认开**，0.9.141）。认不出就当开。"""
    v = os.environ.get("MJ_VALUE", "").strip().lower()
    if v in ("0", "off", "false", "no"):
        return False
    return True


def _deep_from_env() -> bool:
    """`MJ_VALUE_DEEP=0` 关掉一向听那一档（**默认开**）。`deep2` 仍默认关。"""
    v = os.environ.get("MJ_VALUE_DEEP", "").strip().lower()
    if v in ("0", "off", "false", "no"):
        return False
    return True


def _deep2_from_env() -> bool:
    """`MJ_VALUE_DEEP2=1` 打开 depth 2。再单独一个开关。"""
    v = os.environ.get("MJ_VALUE_DEEP2", "").strip().lower()
    return v in ("1", "on", "true", "yes")


def _assume_riichi_from_env() -> bool:
    """`MJ_VALUE_ASSUME_RIICHI=0` 关掉「按将会立直估打点」（**默认开**）。"""
    v = os.environ.get("MJ_VALUE_ASSUME_RIICHI", "").strip().lower()
    if v in ("0", "off", "false", "no"):
        return False
    return True


VALUE_DEFAULT = ValueConfig(enabled=_on_from_env(), deep=_deep_from_env(),
                            deep2=_deep2_from_env(),
                            assume_riichi=_assume_riichi_from_env())

#: 出厂值（**含 `MJ_VALUE*` 环境变量**）。`configure` 会重绑 `VALUE_DEFAULT`，
#: 所以必须另存一份：座位级切换时要能回「代码默认 + 进程级 env」，而不是
#: 「上一个座位留下的那份配置」。
#:
#: **这个变量是 2026-12-11 补的，补之前 `run_env` 写的是
#: `value.configure(cfg=value.ValueConfig())`** —— 那是 dataclass 的默认构造，
#: 不带 env，于是 `MJ_VALUE=0` / `MJ_VALUE_DEEP=0` / `MJ_VALUE_ASSUME_RIICHI=0`
#: 在所有 benchmark 路径上**全部静默失效**（0.9.141 把默认翻成 True/True 之后它们
#: 才真正变得不可见：翻之前 `ValueConfig()` 恰好等于「关」，所以没人发现）。
#: 实测症状是：加 `MJ_VALUE_ASSUME_RIICHI=0` 跑 150 场，15 个指标**逐位相同**。
_FACTORY: ValueConfig = VALUE_DEFAULT


def configure(enabled: bool | None = None, cfg: ValueConfig | None = None) -> None:
    """运行时改配置。和 `meld` / `scope` / `style` / `riichi` 一个规矩。"""
    global VALUE_DEFAULT
    if cfg is not None:
        VALUE_DEFAULT = cfg
    if enabled is not None:
        VALUE_DEFAULT = replace(VALUE_DEFAULT, enabled=enabled)


def reset() -> None:
    """当前配置回出厂值（含进程级 `MJ_VALUE*`）。和 `rule.reset()` 对称。

    座位切换时「这一席没配 value」走这里——给 `None` 时**不能跳过**，跳过会把
    上一个座位的档位串到这一手（`winrate` / `planner` / `weights` 都踩过）。
    """
    global VALUE_DEFAULT
    VALUE_DEFAULT = _FACTORY


def current() -> ValueConfig:
    return VALUE_DEFAULT


def _closed(state, me: int) -> bool:
    """门清判定：**暗杠不破门清**，只有明副露破。和 `yaku.score_hand` 同一口径。

    早先 `yaku` 里写成「有副露就不是门清」，结果带一副暗杠的手牌连门清自摸
    都判不出来。这里别重犯。
    """
    return all(not m.get("open", True) for m in state.melds[me])


def _dora_count(state, me: int, c13, win_tile: int | None = None) -> int:
    """自己这边几张宝牌：**表宝 + 赤**，含和牌张。

    2026-12-11 修了两处偏差（原来读 `state.hand`，也就是**打之前**的 14 张）：

    * 打掉的牌如果是宝牌，原来还把它算在手里 —— 高估
    * **听的牌如果是宝牌，原来完全不算** —— 低估。`score_hand` 内部会把
      `win_tile` 加进牌形，但 `dora` 是外部传进来的计数，漏了它就是漏了。

    现在按 `c13`（打完之后的 13 张）数，再单独补 `win_tile`。

    不复用 `act._dora_count`：`act` 会 import 这个模块，反过来 import 就成环。
    """
    from .tiles import dora_from

    n = state.my_red
    if not state.dora_markers:
        return n
    targets = {dora_from(ind) for ind in state.dora_markers}
    n += sum(c for i, c in enumerate(c13) if i in targets)
    if win_tile is not None and win_tile in targets:
        n += 1
    for m in state.melds[me]:
        n += sum(1 for t in m["tiles"] if t in targets)
    return n


def _left(state, c13, waits) -> dict[int, float]:
    """每种待牌加权之后还剩几张。**直接复用 `riichi.remaining_tiles`。**

    它一次乘三样：物理剩余 × `TENPAI_KIND_WEIGHT`（15 档，按和牌率标定）×
    宝牌折扣，赤五未见走单独一档。这三样以前在这里各有一份手写版本，全都
    是 `riichi` 2026-12-08/09 升级前的口径。

    **振听不在这里处理**，和 `riichi` 一致：那是「整手听牌一起不能荣和」的
    固定惩罚，要加总之后减，不能逐张乘折扣（`RiichiConfig.furiten_penalty`）。
    `tenpai_value` 里做那个减法。
    """
    return riichi.remaining_tiles(state, c13, waits)


def _meld_key(melds):
    """副露结构压成可 hash 的 key。两种写法都要能吃（`_split_fuuro` 同口径）：
    `{"tiles": [...], "open": bool}` 或裸牌组。"""
    out = []
    for g in melds:
        if isinstance(g, dict):
            out.append((tuple(g["tiles"]), bool(g.get("open", True))))
        else:
            out.append((tuple(g), True))
    return tuple(out)


def _meld_from_key(meld_key):
    return [{"tiles": list(t), "open": op} for t, op in meld_key]


@lru_cache(maxsize=1 << 16)
def _score_cached(c_key, meld_key, win, is_tsumo, is_riichi, seat_wind,
                  round_wind, is_oya, dora, ura):
    """`score_hand` 的缓存层（2026-12-13）。

    **只缓存四个标量**（han / fu / points / yakuman）——`_points` 只用这四个，
    役名列表不用缓存，否则 key 里还要塞 `flags`，得不偿失。

    `_points` 一场要问十万次以上，同一手牌在不同搜索支路里反复出现，而
    `score_hand` 单次约 60 μs（枚举拆法 + 判役 + 算符）。`_split_fuuro` 只读
    `tiles` / `open`，所以重建副露 dict 和原对象等价。
    """
    r = score_hand(list(c_key), _meld_from_key(meld_key), win,
                   is_tsumo=is_tsumo, is_riichi=is_riichi,
                   seat_wind=seat_wind, round_wind=round_wind,
                   is_oya=is_oya, dora=dora, ura=ura)
    return (r["han"], r["fu"], r["points"], r["yakuman"])


def _points(state, c13, t: int, cfg: ValueConfig | None = None) -> float:
    """和 `t` 时**期望拿到的点数**。番数可以是小数（`riichi._points_at` 插值）。

    口径（三条路，`is_tsumo=False` 先拿到荣和的番/符再往上补）：

    * **立直中**：`han` 已含立直 1 番，再加 `extra_han`（里宝 + 一发）
    * **门清无役**：`+1` 番（必须立直）+ `extra_han`；`assume_riichi=False` 时退回旧口径（0）
    * **有役 / 副露**：`han` 原样。副露无役是 0 —— 副露不能立直，无役永远和不了

    自摸/荣和按 `tsumo_share` 混合，自摸那支多 1 番（门清自摸）、符数按
    「荣和符 − 10」换（同 `_worth_detail`：门清荣和 10 符 ↔ 门清自摸 1 番）。
    """
    cfg = cfg or VALUE_DEFAULT
    me = state.me or 0
    closed = _closed(state, me)
    on = bool(state.riichi[me])
    rc = riichi.current()

    r_han, r_fu, r_pts, r_yak = _score_cached(
        tuple(c13), _meld_key(state.melds[me]), t, False, on,
        state.seat_wind(me), state.round_wind(), me == state.oya,
        _dora_count(state, me, c13, t), 0)
    if r_yak:
        #: 役满不插值：它不走番数表，`_points_at` 插的是普通番。
        return float(r_pts)

    han = float(r_han)
    fu = r_fu if r_fu else 30
    if on:
        han += rc.extra_han
    elif closed and cfg.assume_riichi and han <= 0:
        #: **只有无役手牌才按「将会立直」估**（2026-12-11 修正）。
        #: 不立直就荣和不了，所以它必须立直，那 1 番是确定能拿的。
        #: 有役手牌则是「可选立直」——实际立直率只有 25% 上下，无条件
        #: 加 `1 + extra_han` 会把打点系统性高估约 1.7 番，实测后果是
        #: bot 觉得「这手够值钱」而少弃和：和率 −0.6pt、放铳率 +0.9pt。
        han += 1.0 + rc.extra_han
    elif han <= 0:
        return 0.0

    is_oya = me == state.oya
    v_ron = riichi._points_at(han, fu, is_oya, is_tsumo=False)
    if rc.tsumo_share <= 0.0:
        return v_ron
    fu_t = 25 if fu == 25 else max(20, fu - 10)
    han_t = han + (1.0 if closed else 0.0)
    v_tsumo = riichi._points_at(han_t, fu_t, is_oya, is_tsumo=True)
    return (1.0 - rc.tsumo_share) * v_ron + rc.tsumo_share * v_tsumo


def tenpai_value(state, c13, need: int, wall: int,
                 cfg: ValueConfig | None = None) -> float:
    """听牌这副手牌的和了期望（点数）。

        P_win = winrate.prob(0, 加权剩余, 巡目)
        期望打点 = Σ(加权剩余 × 待牌点数) / Σ加权剩余
        return  P_win × 期望打点

    打点按待牌加权——**不取最高**，取最高会让「三面听里有一张高打点」虚高。

    **和率走拟合表，不是公式。** 原来那条 `1 − (1 − 剩余/牌山)^摸牌次数` 在
    `draws ≈ 0.5·wall` 时把 `wall` 约掉了，实测 8 巡 99.0% / 16 巡 100.0%，
    而拟合值是 63.1% / 23.6%——绝对值偏一倍，且完全不随巡目变化。

    `wall` 仍然收着，只用于「牌山空了」这个安全阀。真正决定和率的是
    `state.turn`（`winrate.WIN_TABLE` 的巡目档）。
    """
    cfg = cfg or VALUE_DEFAULT
    waits = winning_tiles(c13, need)
    if not waits or wall <= 0:
        return 0.0
    left = _left(state, c13, waits)
    base = sum(left.values())
    if base <= 0:
        return 0.0

    me = state.me or 0
    mine = set(state.river[me])
    rc = riichi.current()
    #: 振听是**减法**：断的是荣和那条路，自摸一分没少，所以惩罚是固定量。
    #: 乘法做不出「听 15 张的振听仍然强于听 8 张的不振听、但 8 张的振听弱于
    #: 4 张的不振听」这个形状（详见 `RiichiConfig.furiten_penalty`）。
    total_eff = base
    if any(left[t] > 0 and t in mine for t in waits):
        total_eff -= rc.furiten_penalty
    total_eff = max(riichi.EFF_FLOOR, total_eff)

    p = winrate.prob(0, total_eff, getattr(state, "turn", 0))
    pts = sum(left[t] * _points(state, c13, t, cfg)
              for t in waits if left[t] > 0)
    return p * pts / base


def _play_candidates(c14, need: int, cfg: ValueConfig) -> list[int]:
    """摸到之后，打完能听牌的那几张里，听牌最宽的 `max_plays` 个。"""
    scored = []
    for d in range(34):
        if c14[d] == 0:
            continue
        c14[d] -= 1
        width = len(winning_tiles(c14, need))
        c14[d] += 1
        if width:
            scored.append((width, d))
    scored.sort(reverse=True)
    return [d for _, d in scored[:cfg.max_plays]]


#: 牌山剩 `wall` 张时，自己大约还能摸几次牌（4 家平摊）。
ROUNDS_PER_WALL = 4


def _hit_prob(avail: float, wall: int) -> float:
    """牌山剩 `wall` 张、其中 `avail` 张是有效牌，自己**还能摸的那几巡里**
    至少摸到一张的概率。

    2026-12-14：原来两个深度层都只算「下一巡就摸到」（`avail / wall`），
    等于把「没摸到、下巡继续」的整条尾巴丢掉——向听越深丢得越多（一层一次），
    2 向听能少算一个数量级。这里按「自己剩余摸牌次数」把尾巴补回来。

    不放回抽牌的近似：每巡摊一张，4 家平摊，所以自己大约摸 `wall / 4` 次。
    """
    if wall <= 0:
        return 0.0
    p = min(1.0, avail / wall)
    n = max(1, wall // ROUNDS_PER_WALL)
    return 1.0 - (1.0 - p) ** n


def ippai_value(state, c13, need: int, wall: int,
                cfg: ValueConfig | None = None) -> float:
    """一向听（`c13` 是打完之后的 13 张）的和了期望。**贵**——`deep` 开关控制。"""
    cfg = cfg or VALUE_DEFAULT
    if wall <= 0:
        return 0.0
    seen = counts_of(state.all_seen())
    base = shanten(c13, need)
    feeds = []
    for t in range(34):
        if seen[t] + c13[t] >= 4:
            continue
        c13[t] += 1
        down = shanten(c13, need) < base
        c13[t] -= 1
        if down:
            feeds.append(t)
    if not feeds:
        return 0.0
    # 枚数多的先展开——`max_feeds` 砍掉的应该是稀薄的进张
    feeds.sort(key=lambda t: -(4 - seen[t] - c13[t]))

    num = 0.0
    den = 0.0
    for t in feeds[:cfg.max_feeds]:
        avail = max(0, 4 - seen[t] - c13[t])
        if avail <= 0:
            continue
        c13[t] += 1
        best = 0.0
        for d in _play_candidates(c13, need, cfg):
            c13[d] -= 1
            best = max(best, tenpai_value(state, c13, need, max(1, wall - 1), cfg))
            c13[d] += 1
        c13[t] -= 1
        num += avail * best
        den += avail
    if den <= 0:
        return 0.0
    return (num / den) * _hit_prob(den, wall)


def _best_plays(c14, need: int, limit: int) -> list[int]:
    """两向听用：打完之后**向听最小**的那几张里取前 `limit` 个。

    和 `_play_candidates` 不同——那个只挑「打完能听牌」的，用在两向听上会全空。
    这里也不比进张（每个候选再算一次 `effective_tiles` 是 34 倍开销），
    因为下一层 `hand_value` 自己会把进张折进期望里。
    """
    scored = []
    for d in range(34):
        if c14[d] == 0:
            continue
        c14[d] -= 1
        s = shanten(c14, need)
        c14[d] += 1
        scored.append((s, d))
    if not scored:
        return []
    best = min(s for s, _ in scored)
    return [d for s, d in scored if s == best][:limit]


def niishanten_value(state, c13, need: int, wall: int,
                     cfg: ValueConfig | None = None) -> float:
    """两向听（`c13` 是打完之后的 13 张）的和了期望。**最贵的一层。**

    和 `ippai_value` 结构相同，只是展开后不再直接调 `tenpai_value`，而是递归回
    `hand_value`——因为进张之后可能降一档（→ 一向听，走 depth 1）、也可能不降
    （还是两向听）。交给上一层判比自己重写一遍分派干净。
    """
    cfg = cfg or VALUE_DEFAULT
    if wall <= 0:
        return 0.0
    seen = counts_of(state.all_seen())
    base = shanten(c13, need)
    feeds = []
    for t in range(34):
        if seen[t] + c13[t] >= 4:
            continue
        c13[t] += 1
        down = shanten(c13, need) < base
        c13[t] -= 1
        if down:
            feeds.append(t)
    if not feeds:
        return 0.0
    feeds.sort(key=lambda t: -(4 - seen[t] - c13[t]))

    num = 0.0
    den = 0.0
    for t in feeds[:cfg.max_feeds2]:
        avail = max(0, 4 - seen[t] - c13[t])
        if avail <= 0:
            continue
        c13[t] += 1
        best = 0.0
        for d in _best_plays(c13, need, cfg.max_plays2):
            c13[d] -= 1
            best = max(best, hand_value(state, c13, need, max(1, wall - 1), cfg))
            c13[d] += 1
        c13[t] -= 1
        num += avail * best
        den += avail
    if den <= 0:
        return 0.0
    return (num / den) * _hit_prob(den, wall)


def hand_value(state, c13, need: int, wall: int,
               cfg: ValueConfig | None = None) -> float:
    """打完之后这手牌的和了期望。`c13` 是**打完宣言/摸切牌之后**的 13 张。

    `enabled=False` 时恒返回 0——`score_option` 里那一项不生效，行为和没接一样。
    """
    cfg = cfg or VALUE_DEFAULT
    if not cfg.enabled or wall <= 0:
        return 0.0
    sh = shanten(c13, need)
    if sh == 0:
        return tenpai_value(state, c13, need, wall, cfg)
    if sh == 1 and cfg.deep:
        return ippai_value(state, c13, need, wall, cfg)
    if sh == 2 and cfg.deep2:
        return niishanten_value(state, c13, need, wall, cfg)
    return 0.0
