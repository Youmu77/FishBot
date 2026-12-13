"""局级 planner：把场况塌缩成一组数。

设计稿第八节那条硬规矩：

    **场况不许进手级执行器，只能塌缩成一组数往下渗。**

    自身点数 / 剩余局数 / 各家点数
            ↓
    三维权重 + 激进度 + 目标与门槛

理由不是洁癖。同一条参数在不同场况下符号相反——这局 ``call_value_gain`` 是负的
（副露降番是纯损失），换个场况就是正的。要是每个模块自己去看点数表，同一套场况
逻辑要写五遍，参数立刻爆炸。所以点数只在这里读一次，往下走的是标量。

## 门槛（设计稿 8.1~8.3）

和牌同时改两个人的点数，自摸改三个，所以「还差多少」不是点数差，是点差：

    自摸 p（每家付 p）    我 +3p，每家 −p   → 对该家的点差 +4p
    荣和 v（放铳者付 v）  我 +v，他 −v       → 对该家 +2v，对其他家 +v

要超过某家（当前差 ``gap``），三条路径各要多少：

    need_tsumo     = gap / 4   自摸每家要付
    need_ron_pass  = gap / 2   直击他要收
    need_ron_other = gap       直击别人要收

三条都是**严格大于**，再向上取到 100 的倍数——和牌点数都是 100 的倍数，多一点就
跨过边界。

``target_han`` 把三条门槛翻成番数：枚举符数到 70 封顶，取「存在某个符数够」的
最小番。语义是「低于这个番数，三条路都到不了」——**理论上限，不是典型值**。
80 符以上不再考虑：70 符靠门清加幺九暗杠勉强能做到，再往上不是人力能及的范围，
枚举它只会把门槛算松。番数本身仍只是粗判，精确比较得用 ``need_*`` 跟实际和牌
点数比。

**最后一局算硬门槛，其他家快被飞时算提醒。** 一般场况下全场最优和单局最优基本
重合，门槛全 0——跟设计稿 8.3 那句「一般场况下三个门槛全是 0」一致。

但「最后一局」不能只按局号判：对手被打飞时牌局提前结束，那局事实上就是最后一局，
可局号还在 E3、S1。所以加一条——**别的家有点数低于 ``warn_below``（默认 8000）时
也把门槛算出来**，只是不作硬判（`Plan.hard = False`），只当提醒。8000 是一发满贯的
量：低于它，一次满贯直击就飞了。实测 30 场里 20 场是被飞结束的，没有这条的话那些
场次一路到结束都没有任何感觉。

目标顺位默认「升一个身位」（第 4 → 3、第 2 → 1）：最后一名时目标正好是避四，
第二名时正好是争一，两端对上设计稿 8.2 那两句。第 3 名时目标是升到第 2——设计稿
没讨论这一档，取的是「能升就升」。钉死用 ``rank_goal="top"`` / ``"avoid_last"``。

> 顺带说清一件容易误读的事：设计稿「争一靠自摸」说的是「我最低、可我想要一」那种
> 场况，而默认目标下最后一名只瞄第 3 名，不会出现。要它出现得手动钉 ``rank_goal``。

## 激进度怎么算

``aggr = f(自身点数) × g(剩余局数)``，但**不是字面乘法**——锚点表里落后方的放大
倍数（3×）和领先方（2×）不一样，一个乘性公式写不出来。写成「偏离量 × 放大倍数」：

    aggr = 1 + k_up × dev_up   × (1 + up_widen   × w)
             − k_down × dev_down × (1 + down_widen × w)

``dev`` 是相对基准点（25000）的比例偏离，两侧各自封顶；``w`` 是「整场打了几成」，
0 = 第一局，1 = 整场打完——半庄最后一局（南四）是 7/8，**不到 1**。

| 场合 | 激进度 | 偏离 |
|---|---|---|
| 东一 25000 | 1.0 | 0 |
| 东一 5000 | 1.5 | +0.5 |
| 东一 50000 | 0.8 | −0.2 |
| 南一 5000 | 1.54 | +0.54 |
| 南一 50000 | 0.784 | −0.216 |

**`widen` 2026-12-09 18:58 从 4.0 / 2.0 降到 0.16 / 0.16**（`开发记录.md` 0.9.76）：
语料实测「同样点差的行为跨度」从东二到南四只放大 **12%**（立直 10.0 → 11.2pt），
而原来的 `(1+4w)` 放大 200%。所以南一那两个锚点从 2.5 / 0.6 变成 1.54 / 0.784，
东一的两个不变（`w = 0` 时放大项不参与）。

剩下要表达的只有两件事：低点偏离大于高点（``k_up > k_down``）；同样点数
局数越后偏得多一点（``w`` 进来微调）。原来那句「两侧不对称靠两个 ``widen``
分开」作废了——语料分不出两向的放大差异（0.9.76 第二节）。

**形态和数值都还是初值。** 设计稿 11 节把「激进度五个锚点」列在待拟合表里，这里
只是让架构先立起来——具体曲线等自对抗。

## 开关

``PlanConfig.enabled`` 默认 **True**（2026-12-12 起，用户要求「启动全局 planner」），
``MJ_PLAN=0`` 显式关。关着的时候 ``plan()`` 恒返回 ``OPEN_PLAN``（全 1、全 0），
接线本身不改变任何行为——这是能拿它做对照的前提，和 ``meld`` / ``scope`` 一个规矩。

**默认值改过之后，「接线不变行为」那条对照要靠 `MJ_PLAN=0` 显式拿。**
「不设变量」现在等于开着（AGENTS.md 判参规矩第 9 条的反面：A/B 必须显式关）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from functools import lru_cache

from .score import ceil100, hand_points

# ── 输出 ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Plan:
    """场况塌缩出来的那几个数。**执行器只认这个，不认点数表。**

    全 1 / 全 0 就是「场况没有意见」——关掉 planner 时返回的也是它，
    所以执行器不用为「有没有 planner」写两个分支。
    """

    #: 激进度。1.0 = 基准（东一 25000 点），大于 1 = 该凶，小于 1 = 该收。
    #:
    #: 它本身不进打分公式，是给人看日志、给三维权重找位置的刻度。
    aggr: float = 1.0

    #: 三维权重，**相对各自基准的倍数**。基准是 1.0，也就是什么都不调。
    #:
    #: 为什么不直接给绝对值：速度在 `meld` 里是无量纲的向听单位，打点在那边要除
    #: `POINTS_PER_UNIT`，安全度在 `rule` 里是危险度的负数——三套量纲各不相同。
    #: planner 只负责说「往这边挪多少倍」，换算归各执行器自己。
    speed: float = 1.0
    points: float = 1.0
    safety: float = 1.0

    #: 各消费点的增益，原样从 `PlanConfig` 带下来。**执行器读这四个数**，不去读
    #: 配置——`Plan` 是执行器唯一拿到的东西（见 `planner.from_state`）。
    #:
    #: **这里的默认值刻意保持 1.0，不跟 `PlanConfig` 同步（2026-12-10 21:5x）。**
    #: `OPEN_PLAN = Plan()` 是「planner 关着」的返回值，它必须恒等——`off` 基线
    #: 逐位不变靠的就是这一条。执行器拿到的 `Plan` 永远由 `from_state` 从 cfg 带下来，
    #: 走不到这里的默认值；所以两边数值不同不是不一致，是两种用途：那边是**生产默认**，
    #: 这边是**恒等哨兵**。
    gain_riichi: float = 1.0
    gain_meld: float = 1.0
    gain_kan: float = 1.0
    gain_dahai: float = 1.0

    #: 鸣牌那一路的 `one_sided` 开关，见 `PlanConfig.gain_meld_one_sided`。
    #: **默认 True**——`OPEN_PLAN` 的恒等靠的是 `gain_meld = 1.0`（`_gain` 第一支
    #: 直接返回 `w`，这一位读不到），所以哨兵取 True 还是 False 都不动 `off` 基线。
    gain_meld_one_sided: bool = True

    #: `tier_bias` 的灵敏度，**0 = 恒等**（默认）。见 `planner.tier_bias`。
    tier_strength: float = 0.0

    #: 本局至少要几番。**0 = 没要求**，不是「要零番」。
    #:
    #: 三条点数门槛里最小的那个番数，见模块开头「门槛」那节。它是**下界**：低于它
    #: 三条路都到不了，不低于它也不代表够——精确判要用 `gap`。
    target_han: int = 0

    #: 要超过的那家差多少点。**执行器的精确判据就是它。**
    #:
    #: 三条门槛（自摸每家付 / 直击他 / 直击别人）**没进 `Plan`**：要判「这一手够
    #: 不够」得算点差——自摸是 `total + pay[chase]`、直击追的家是 `2v`、直击别人
    #: 是 `v`——而 `need_tsumo = gap/4` 那套只在「每家等额付 p」的理想情况下成立。
    #: 真实自摸庄家付双倍、`total ≠ 3p`，照 `need_*` 判会漏掉「倍满自摸追闲家」
    #: 那种（真实点差 20000 够、`pay[闲]=4000 <= gap/4=4100` 却判不够）。
    #: 2026-12-09 实测发现，于是把 `gap` 直接交给执行器，让它一次乘完。
    #: 三条门槛仍留在 `Demand` 里，`min_han` 拿它算 `target_han` 和日志。
    gap: int = 0

    #: 门槛是不是硬的。最后一局才硬——那局和牌就能定顺位，门槛该否决动作。
    #:
    #: `False` 而有门槛，就是「醒一下」：别的家有点数低于 `warn_below`，这局可能
    #: 被飞结束，值得按最后一局想一想，但不该拿它去否掉一手好牌。
    hard: bool = False

    #: 要超过的那家（座位号），-1 = 没有。**这是最近一档**，等于 `goals[0].seat`。
    chase: int = -1

    #: 每个**可达名次**各一组追分条件，从近到远（逆三 → 逆二 → 逆一）。
    #:
    #: 为什么是一组而不是一个：四位时能追第 3、第 2、第 1，手牌评估得知道「胡多大
    #: 能升到第几」才判得了值不值得做大。追谁、怎么追是它的活，planner 只负责把
    #: 每一档的要点算准。空元组 = 没有可追的名次。
    goals: tuple[Demand, ...] = ()

    #: 立直意愿，**折的是立直棒那 1000 点的机会成本**（`< 1` = 更容易立）。
    #:
    #: 为什么不复用 `points`：「想做大牌」和「现在该不该宣告立直」是两件事。
    #: 立直的代价不只是 1000 点，还有**锁死手牌**——宣言之后只能摸牌和里宝，
    #: 换不了牌型。所以它单开一条 = ``1 / 截断后的 aggr``：落后（凶）→ 0.4~1.0
    #: 更爱立，领先（收）→ 1.0~1.67 更不愿意立。
    riichi_bias: float = 1.0

    #: 保住**当前名次**值多少点（1 位 50,000 / 2 位 40,000 / 3 位 30,000 / 4 位 0）。
    #:
    #: 这不是「名次分」，而是**相邻两名的分差**（见 `_RANK_GAP`）——守位和升位的
    #: 收益在相邻档上数值相同，所以一个数就够两种用途。执行器拿它乘「和这一手
    #: 能换来的保位稳固度」，得到的点数和 `goals` 里的追分条件是同一量纲。
    hold: int = 0

    #: 我领先**下一名**多少点（正数）。一位时下一名是第 2 名，四位时是 0。
    #:
    #: 保位风险的分子：同样领先 5000 点，剩 1 局很稳、剩 4 局很不稳，所以它必须
    #: 和剩余局数一起看（见执行器的 `_hold_risk`）。**不是** `goals[0].seat` 那家
    #: ——那是要追的上一名，保位看的是身后。
    hold_gap: int = 0

    #: 还剩几局（含当前局）。保位风险的分母，也是 `aggr` 里「进度」的另一面。
    left: int = 0

    #: 给人看的，进日志。
    reason: str = ""


#: 没意见。关掉 planner 时的返回值，也是所有基准值。
OPEN_PLAN = Plan()


# ── 参数 ────────────────────────────────────────────────────────

#: ``PlanConfig.rank_goal`` 的三个取值。放这儿是因为 `PlanConfig.__post_init__`
#: 要用它校验，而那个类在本模块导入时就会实例化一次。
_GOALS = ("auto", "top", "avoid_last")


@dataclass(frozen=True)
class PlanConfig:
    """planner 的全部参数。**2026-12-12 起默认开着**，``MJ_PLAN=0`` 显式关。"""

    enabled: bool = True

    #: 一整场有几局。``"hanchan"`` = 8，``"tonpu"`` = 4。
    #:
    #: 场上没有这个信息：mjai 的 ``start_game`` 只带 ``names`` 和 ``id``，引擎也不
    #: 广播赛制。所以只能配，不能读。
    length: str = "hanchan"

    #: 基准点。东一 25000 点激进度 = 1，偏离就是相对这个数算的。
    base_score: float = 25000.0

    #: 偏离比例的封顶。定义域 [-10000, 60000] 折成比例就是 ±1.4，超出的取边界。
    #: 5000 点对应 0.8、50000 点对应 1.0，都在界内。
    dev_up_cap: float = 1.4
    dev_down_cap: float = 1.4

    #: 落后 / 领先时，每单位偏离量换多少激进度。由锚点反解：
    #: 东一 5000 → 0.8 × 0.625 = +0.5；东一 50000 → 1.0 × 0.2 = −0.2。
    k_up: float = 0.625
    k_down: float = 0.2

    #: 局数放大：``1 + widen × w``。
    #:
    #: **2026-12-09 18:58 从 `(4.0, 2.0)` 降到 `(0.16, 0.16)`**，按语料实测反解
    #: （`开发记录.md` 0.9.76，`probe_plan_sensitivity.py` 第十二节）。
    #:
    #: 原来那两个数是按「锚点」拍的：东一 5000 → +0.5、南一 50000 → 3×。但那是
    #: **绝对值**的锚点，而语料量的是**同一档点差的跨度**（落后 − 领先）随局数怎么变：
    #:
    #:     立直率跨度   played=1: 10.0pt   played=4: 9.7pt   played=7: 11.2pt
    #:
    #: **几乎恒定，从东二到南四只放大 12%。** 而 `(1+4w)` 从 1.5 放大到 4.5，
    #: 是 200% —— 过头 2.7 倍。反解：要让 `f(1/8) : f(7/8) = 1 : 1.12`，
    #: `widen` 只能是 **0.16**。
    #:
    #: 为什么 up 和 down 取同一个值：语料里分不出两向的不对称。played=1→7 说领先
    #: 侧扩得多（+68% 对 +11%），played=4→7 又说落后侧扩得多（+54% 对 −2%），
    #: 两个方向互相矛盾，是噪声。基础强度本身已经不对称了（`k_up` 是 `k_down` 的
    #: 3 倍），放大项不必再叠一层。
    #:
    #: **局数的真实作用是「整体水平平移」**：所有人立直率都随局数降 4~6pt
    #: （持平档 18.5% → 14.3%）。那是基准水平的变化，`aggr` 管不到、也不该管。
    up_widen: float = 0.16
    down_widen: float = 0.16

    #: 三维权重插值两端的**截断点**。
    #:
    #: 原来是「0.6 = 南一 50000 最收、2.5 = 南一 5000 最凶」，取的是旧锚点范围。
    #: **`widen` 降到 0.16 之后正常场况到不了这两个边界**（南四 0 点是 1.71），
    #: 但截断本身保留——配置可以被人为调大（`up_widen=40`），日志里也该有护栏。
    #:
    #: 注意截的是**权重**，不是激进度：`Plan.aggr` 本身不截断，南四 0 点的 1.71
    #: 会照实报出来（日志要能看）。只有 `_weights` 拿它插值时在两端停住。
    aggr_lo: float = 0.6
    aggr_hi: float = 2.5

    #: 三维权重在两端各是多少。``(t=0, t=1)``，中间线性。
    #:
    #: **方向（2026-12-09 用户拍定）：激进度越高越重视打点，越低越重视速度与安全。**
    #:
    #:     aggr 高（落后、该凶）   打点↑  速度↓  安全↓  立直↑  开杠↑
    #:     aggr 低（领先、该收）   速度↑  安全↑  打点↓  立直↓  开杠↓
    #:
    #: `speed_at` 早先是反的 `(0.8, 1.4)`，理由是「落后要快」。但落后真正缺的是
    #: **点数**不是巡目：快出来的小牌照样逆不了位，还要拿安全去换。所以让速度
    #: 给打点让路。数值全是占位值，等自对抗拟合。
    speed_at: tuple[float, float] = (1.4, 0.8)
    #: 打点那一项**幅度要比速度和安全的窄**：它同时喂着鸣牌的 `points_weight`
    #: 和（经 `Plan.riichi_bias` 之外的）几个软调点，拉太开会让「该凶」变成
    #: 「无脑做大」。2026-12-09 从 `(0.9, 1.15)` 放到 `(0.75, 1.4)`——原来的
    #: 0.87~1.11 太窄，落后时那点「想做大」根本传导不出去。
    points_at: tuple[float, float] = (0.75, 1.4)
    safety_at: tuple[float, float] = (1.5, 0.7)

    #: ── 各消费点的增益（2026-12-09 用户定）──────────────────────────
    #:
    #: `aggr` 保留为**总的激进度指标**，但四处决策对它的**弹性不一样**。人类语料
    #: （`开发记录.md` 0.9.73，控制局数后「落后>8千 / 领先>8千」的行为比）：
    #:
    #:     杠 3.0×   立直 1.9×   打牌（放铳率）1.3×   鸣牌 0.9×（反向）
    #:
    #: 所以每一处各给一个增益，作用在**权重离 1 的距离**上：
    #:
    #:     w' = 1 + g × (w − 1)
    #:
    #: `g = 1` 恒等（当前行为），`g = 0` 关掉该处的场况响应，`g < 0` 反向。
    #: 基准场况（`aggr = 1`）下 `w = 1`，所以 `w' = 1` 恒成立——「开和关逐位相同」
    #: 这条性质保住，`off` 基线不受影响。
    #:
    #: **鸣牌特殊**：人类那是**倒 U**（落后少鸣、领先也略少鸣），不是「领先多鸣」。
    #: 线性增益只会把两条腿张开或并拢，做不出倒 U。所以 `gain_meld` 走绝对值式、
    #: 且只收缩 `w > 1` 那一侧（见 `_gain`），等价于「领先时不许比基准更爱鸣」。
    #:
    #: **2026-12-10 21:5x 起默认值不再是全 1.0（0.9.137）**：`3.2 / 1.8 / 0.18 / 1.4`。
    #: 这套数原来只是 0.9.93~0.9.100 全部 planner 标定里**当常量**用的那组，从没和真默认
    #: 正面打过；8,000 半庄 2v2-r（恒为对家 + 随机间距种子，`artifacts/duel_gain.py`）
    #: 打出来顺位配对差 −0.015（t −2.08）、奖励 +1.997（t +2.55），两个指标同向过线。
    #:
    #: **位移几乎全在 `gain_meld`**：`speed_at[0] = 1.4`，领先侧 `w − 1` 能到 +0.4，
    #: 是四处里唯一乘在非微小量上的；另外三处 `w − 1` 只有 0.01~0.03 量级。实测行为
    #: 也印证：鸣牌局均 0.303 → 0.263、满 1 副露 23.8% → 20.9%、立直 25.1% → 26.4%，
    #: 而杠率、打牌没有可测位移。所以另外三个值目前是**跟着走、没有独立证据**的。
    gain_riichi: float = 1.8
    gain_meld: float = 0.18
    gain_kan: float = 3.2
    gain_dahai: float = 1.4

    #: 鸣牌那一路要不要走 `one_sided`（`_gain` 的第二个分支）。
    #:
    #: **True = 倒 U**（0.9.72 人类形状）：只把 `w > 1` 那一侧翻成收缩
    #: `1 − g(w−1)`，`w <= 1`（落后，`speed_at[1] = 0.8`）原样返回、`g` 完全不参与。
    #: **False = 普通线性**：两侧都按 `1 + g(w−1)`，领先侧 `speed_at[0] = 1.4`
    #: 于是真的变成「多鸣」，不再被翻。
    #:
    #: 2026-12-13 从 `act.py:2274` 的硬编码 `one_sided=True` 提出来，为了能扫
    #: 「`gain_meld` 是否反转 × `one_sided` 是否关闭」的 2×2。默认 True，行为不变。
    gain_meld_one_sided: bool = True

    #: `tier_bias` 的灵敏度：`aggr` 偏离 1 时，把立直门槛按**暗听打点**分档倾斜。
    #: `0`（默认）= 恒等，`off` / `all` 基线和接进来之前逐位相同。
    #:
    #: 用户 2026-12-10 要的形状：「aggr 更高的情况下，大牌更偏向立直，小牌更偏向
    #: 拒听找打点」。原本 `bias` 是标量，aggr 一高所有手牌一起放宽、不分大小。
    #: 见 `planner.tier_bias`。具体取多少要标定（跑 group 4 扫 0.1~0.5）。
    tier_strength: float = 0.0

    #: 目标顺位怎么定。``"auto"`` = 升一个身位，``"top"`` = 争一，
    #: ``"avoid_last"`` = 避四。见模块开头「门槛」那节。
    rank_goal: str = "auto"

    #: 别的家点数低于这个数，就认为这局可能被飞结束，把门槛算出来当提醒。
    #:
    #: 8000 是一发满贯的量——低于它，一次满贯直击就飞了。局号还没到最后，
    #: 所以只提醒不硬判（`Plan.hard` 仍是 `False`）。**0 = 关掉这条**：
    #: 局中点数不会是负数，`< 0` 永远不成立。
    warn_below: int = 8000

    #: 点数反查番数时枚举到哪个符数为止。默认 70。
    #:
    #: 这不是「这手牌是 70 符」——`min_han` 找的是「有没有可能」，符数枚举到
    #: 这个上限为止。70 符靠门清加幺九暗杠勉强能做到，80 以上不是人力能及的
    #: 范围，再往上枚举只会把门槛算松。实际能凑到多少符要看手牌，那时用
    #: `need_*` 判，不用这个。
    fu_ceiling: int = 70

    def __post_init__(self) -> None:
        """挡掉会让公式崩的配置。

        `base_score = 0` 会让 `aggressiveness` 除零；`speed_at` 给短了会让
        `_weights` 在 `[1]` 上 IndexError。和 `rule.Weights.__post_init__` 一个道理：
        宁可当场开不起来，也别算出一个「看着正常、其实没意义」的数。

        不挡范围，只挡「算不下去」——取值范围由「倍数」这个语义自己约束。
        """
        if isinstance(self.base_score, bool) or not isinstance(self.base_score, (int, float)):
            raise TypeError(f"PlanConfig.base_score 要是数字，得到 {self.base_score!r}")
        if self.base_score <= 0:
            raise ValueError(f"PlanConfig.base_score 要大于 0，得到 {self.base_score!r}")
        if self.rank_goal not in _GOALS:
            raise ValueError(f"PlanConfig.rank_goal 只能是 {_GOALS}，得到 {self.rank_goal!r}")
        for name in ("speed_at", "points_at", "safety_at"):
            v = getattr(self, name)
            if len(v) != 2:
                raise ValueError(
                    f"PlanConfig.{name} 要有两格（收到底 / 凶到头），得到 {v!r}")


def _on_from_env() -> bool:
    """``MJ_PLAN=0`` 关。**默认开**（2026-12-12 起；此前是默认关、``MJ_PLAN=1`` 打开）。

    判定和 `MJ_MELD` 用**同一套写法**（空 / 0 / off / false / no 都算关）。早先这里是
    `== "1"`，于是 `MJ_PLAN=true` 会静默失效——两个开关长得像、行为不一样，最难查。
    """
    v = os.environ.get("MJ_PLAN", "").strip().lower()
    return v not in ("0", "off", "false", "no")


#: 恒不表态。
PLANNER_DEFAULT = PlanConfig(enabled=_on_from_env())


def current() -> PlanConfig:
    return PLANNER_DEFAULT


def configure(enabled: bool | None = None,
              cfg: PlanConfig | None = None) -> None:
    """运行时改配置。

    先整份换（``cfg=``），再只改一个开关（``enabled=``）——顺序不能反，
    不然 ``cfg`` 里的 ``enabled`` 会盖掉显式传进来的那个。
    """
    global PLANNER_DEFAULT
    base = cfg if cfg is not None else PLANNER_DEFAULT
    PLANNER_DEFAULT = base if enabled is None else replace(base, enabled=enabled)


# ── 局数 ────────────────────────────────────────────────────────

#: 风牌 → 这一场已经打完了几局（东风之前是 0）。
_ROUNDS_BEFORE = {"E": 0, "S": 4, "W": 8, "N": 12}

#: 赛制 → 总局数。
_TOTAL_ROUNDS = {"tonpu": 4, "hanchan": 8}


def rounds_played(bakaze: str, kyoku: int) -> int:
    """这一场已经打完了几局（0 起）。

    **不封顶。** 封在这里的话，`reason` 里西一、西二会全显示成「8」——延长战打了几局
    看不出来。权重那边由 `progress` 统一 clamp 到 1.0，所以延长战不会越算越凶。
    """
    return _ROUNDS_BEFORE.get(bakaze, 0) + max(0, kyoku - 1)


def rounds_total(cfg: PlanConfig | None = None) -> int:
    if cfg is None:
        cfg = PLANNER_DEFAULT
    return _TOTAL_ROUNDS.get(cfg.length, 8)


# ── 计算 ────────────────────────────────────────────────────────


def _clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else (hi if x > hi else x)


def progress(played: int, total: int) -> float:
    """一整场打了几成。0 = 第一局，1 = 最后一局。

    ``total`` 是 0 或负数时返回 0——不是防御性编程，是因为东风战配错成 0 局
    会让这里除零，而那种配置错误应该在别处报，不该让 planner 崩。
    """
    if total <= 0:
        return 0.0
    return _clamp(played / total, 0.0, 1.0)


def aggressiveness(score: float, played: int, total: int,
                   cfg: PlanConfig | None = None) -> float:
    """自身点数 + 打到第几局 → 激进度。

    两侧分开算，因为锚点表里两侧的放大倍数本来就不一样（落后 3×、领先 2×）。
    见模块开头那张表。
    """
    if cfg is None:
        cfg = PLANNER_DEFAULT
    w = progress(played, total)

    dev_up = _clamp((cfg.base_score - score) / cfg.base_score, 0.0, cfg.dev_up_cap)
    dev_down = _clamp((score - cfg.base_score) / cfg.base_score, 0.0, cfg.dev_down_cap)

    up = cfg.k_up * dev_up * (1.0 + cfg.up_widen * w)
    down = cfg.k_down * dev_down * (1.0 + cfg.down_widen * w)
    return 1.0 + up - down


def _weights(aggr: float, cfg: PlanConfig) -> tuple[float, float, float]:
    """激进度 → 三维权重。**1.0 是原点**：基准场况下三个权重全是 1。

    两侧分开插值，各用各的端点（``speed_at[0]`` 是收到底，``speed_at[1]`` 是凶到头）。

    为什么不在 ``[aggr_lo, aggr_hi]`` 上整体线性：那样 ``aggr=1.0`` 会落在区间
    两成的位置，基准场况（东一 25000）也会拿到 0.93 / 1.33 这种数——一开 planner
    行为就变，「开和关」的对照立刻脏了。以 1 为原点，``aggr=1`` 精确等于
    「什么都不调」，这和 `OPEN_PLAN` 逐位相同。

    超出两端的按端点截断。那几个端点是**标定端点**（锚点表的两头），往外推没有依据；
    而且推得太远 `safety` 会转负，那等于「主动往铳上打」，比不调还糟。
    """
    if aggr >= 1.0:
        span = cfg.aggr_hi - 1.0
        t = 0.0 if span <= 0 else _clamp((aggr - 1.0) / span, 0.0, 1.0)
        return (1.0 + (cfg.speed_at[1] - 1.0) * t,
                1.0 + (cfg.points_at[1] - 1.0) * t,
                1.0 + (cfg.safety_at[1] - 1.0) * t)
    span = 1.0 - cfg.aggr_lo
    t = 0.0 if span <= 0 else _clamp((1.0 - aggr) / span, 0.0, 1.0)
    return (1.0 + (cfg.speed_at[0] - 1.0) * t,
            1.0 + (cfg.points_at[0] - 1.0) * t,
            1.0 + (cfg.safety_at[0] - 1.0) * t)


def _gain(w: float, g: float, one_sided: bool = False) -> float:
    """把增益作用在**权重离 1 的距离**上，`g = 1` 恒等。

    为什么作用在距离上、不直接乘 `w`：`w` 的基准是 1（「不调」），直接乘 `g`
    会把基准也一起挪走，`g = 1` 就不再是恒等，A/B 立刻脏。

    为什么 ``one_sided``：鸣牌那一路人类是**倒 U**（落后少鸣、领先也略少鸣），
    而 `_weights` 给的是一条直线（落后 `speed < 1`、领先 `speed > 1`）。线性增益
    只能让两条腿张开或并拢，做不出「两边都收」。``one_sided`` 把 `w > 1` 那一侧
    翻成收缩、`w <= 1` 原样保留，等于「**领先时不许比基准更爱鸣**，落后时该怎样
    还怎样」——这正是 0.9.72 量出来的形状。
    """
    if g == 1.0 or w == 1.0:
        return w
    if one_sided and w <= 1.0:
        return w
    sign = -1.0 if one_sided else 1.0
    return 1.0 + sign * g * (w - 1.0)


#: `tier_bias` 把**满贯以下**的打点归一化到 `[0, 1)`：1,000 点 → 0，8,000 点 → 1。
_TIER_LO = 1000
_TIER_HI = 8000

#: 满贯以上的档位值。用户 2026-12-10 定：**上限不封在 1**。
#:
#: 满贯 1.0 / 跳满 1.25 / 倍满 1.5 / 三倍满 2.0 / 役满 3.0。前几档差 0.25、
#: 三倍满到役满差 1.0，斜率**递增**——所以大牌在落后时被推得比满贯手更极端。
#:
#: 按 `score.hand_points` 的 `label` 取，**不能按点数**：庄家满贯 12,000 和子家
#: 跳满 12,000 是同一个数，按点数会把庄家满贯读成跳满。
_TIER_LABEL = {
    "满贯": 1.0,
    "跳满": 1.25,
    "倍满": 1.5,
    "三倍满": 2.0,
    "役满": 3.0,
    "累计役满": 3.0,
}

#: 「超越场况」的分界：**三倍满及以上**。用户 2026-12-10 原话——「跳满、倍满
#: 还在场况内，三倍满以上在我眼里是可以超越场况去做的牌」。
#:
#: 所以 `tier > 1.5` 时只允许 `tilt` 朝**更该立直**的方向（`tilt > 0`），领先时
#: 不再把它们往回劝；落后时照常更凶。
_TIER_BEYOND = 1.5

#: `bias'` 的夹子。`tier` 上限抬到 3 之后 `|tilt|` 最大到 `|aggr−1| × 5`，不夹的话
#: 「落后 + 大牌」会让 `bias'` 变成负数——判据右边为负，那手牌**无条件立直**，
#: 语义全错。下限 0.2 = 「门槛最低降到原来的两成」。
_TILT_FLOOR = 0.2
_TILT_CEIL = 4.0


def _tier_of(hp: dict) -> float:
    """打点 → 档位。满贯以上查 `_TIER_LABEL`，以下按点数在 `[0, 1)` 插值。"""
    label = hp.get("label", "")
    if label in _TIER_LABEL:
        return _TIER_LABEL[label]
    if label.endswith("役满"):
        return _TIER_LABEL["役满"]
    t = (hp.get("total", 0) - _TIER_LO) / (_TIER_HI - _TIER_LO)
    return 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)


def tier_bias(bias: float, aggr: float, han: int, fu: int,
              is_oya: bool, strength: float, dora: int = 0) -> float:
    """`aggr` 偏离 1 时，把立直门槛按**暗听打点**分档倾斜。

    用户 2026-12-10 要的形状：「aggr 更高的情况下，大牌更偏向立直，小牌更偏向
    拒听找打点」。原本 `bias` 是一个标量——aggr 一高，所有手牌一起放宽，不分大小。

    做法：`tier` 是打点档位（1,000 点 = 0、满贯 = 1、役满 = 3，见 `_TIER_LABEL`），
    `aggr > 1` 时 `tier` 大的（大牌）`bias` 变小、小的变大：

        tilt  = (aggr − 1) × (tier − 0.5) × 2 × strength
        bias' = bias × (1 − tilt)

    `aggr < 1`（领先、该收）时方向相反：大牌也收缩得更多——「收」本来就该收大的。
    **例外是三倍满以上**：它们「可以超越场况去做」（`_TIER_BEYOND`），领先时不收缩，
    只有落后时才被推得更该立。

    **`tier` 的斜率是递增的**：满贯手（`tier = 1`）的倾斜量是 `|aggr−1| × strength`，
    役满手（`tier = 3`）是它的 5 倍。所以 `strength` 按满贯手标定，大牌自然更极端
    （也会更早撞 `_TILT_FLOOR` 夹子）。

    `strength <= 0`（默认）恒等，`off` / `all` 基线不受影响。

    **这只改「立直的门槛」**，不估计「不立直之后能拿多少」——那是 `potential`
    层的活，见 `RiichiConfig.potential_gain`（2026-12-10 只做了框架）。

    `bias` 的原意见 `Plan.riichi_bias`：它折的是立直棒那 1,000 点的机会成本。

    **无役手牌也参与**（用户 2026-12-10：「`tier_bias` 要参与到这种牌」）。它们没有
    暗听打点——不立直荣和不了——所以打点取**立直后**的番数：`1`（立直）+ `dora`
    张宝牌。无役 0 宝 = 1 番（`tier = 0`，按小牌处理）、无役 5 宝 = 6 番（跳满档），
    这一档跨度正是原来 `han = 0` 一刀切时被抹平的。
    """
    if strength <= 0.0 or abs(aggr - 1.0) < 1e-9:
        return bias
    from .score import hand_points

    #: 无役：用立直后的番数当打点（`dora` 从 `act._dora_count` 来）。
    han_eff = han if han > 0 else 1 + (dora if dora > 0 else 0)
    tier = _tier_of(hand_points(int(han_eff), fu or 30, is_oya=is_oya,
                                is_tsumo=False))
    tilt = (aggr - 1.0) * (tier - 0.5) * 2.0 * strength
    #: 三倍满以上「超越场况」：场况只能把它们推得更该立，不能反过来劝它们收。
    if tier > _TIER_BEYOND and tilt < 0.0:
        tilt = 0.0
    factor = 1.0 - tilt
    if factor < _TILT_FLOOR:
        factor = _TILT_FLOOR
    elif factor > _TILT_CEIL:
        factor = _TILT_CEIL
    return bias * factor


# ── 顺位与点差（设计稿 8.1 / 8.2） ──────────────────────────────


def rank_of(scores, me: int) -> int:
    """我的顺位，1 最好。

    同点算我领先——``v > mine`` 才算在我前面。规则里同点按起家顺序排，那个顺序
    场上拿不到。两种取法对门槛的影响都是 0（同点 gap = 0），这里只是让
    `seat_at_rank` 和它同口径。
    """
    mine = scores[me]
    return 1 + sum(1 for i, v in enumerate(scores) if i != me and v > mine)


def seat_at_rank(scores, me: int, rank: int) -> int:
    """当前排在第 ``rank`` 名的那家。同点按「我在前」排，和 `rank_of` 一致。"""
    order = sorted(range(4), key=lambda i: (-scores[i], (i - me) % 4))
    return order[rank - 1]


def target_rank(rank: int, goal: str = "auto") -> int:
    """要追到第几名。

    返回值 **≥ rank** 就是「已经够了，不用追」——`demand` 拿这个短路。
    """
    if goal == "top":
        return 1
    if goal == "avoid_last":
        return 3
    return max(1, rank - 1)


#: 相邻两名之间差多少**点**。
#:
#: 奖励函数是 ``RANK_PTS[65, 15, -25, -55] + (score/1000 - 25)``，点数项系数 1/1000
#: 意味着 1 分 = 1000 点，于是顺位分差可以直接读成点数：
#: 一位↔二位 50,000、二位↔三位 40,000、三位↔四位 30,000。
#:
#: 用户 2026-12-09 定的语义就是这个：「同样点数的一位和二位，相当于差了 50000 点」。
#: 这组数让「保位」有了价钱——守住第 n 名等于拦住下一名的 30,000~50,000 点，
#: 和「见逃去做大牌升一位」的收益是同一量纲，才能放在一起比。
#:
#: 注意**不等距**：一位那档最贵。这是有意的——第一名的收益（一位 vs 二位）在
#: 实际打牌里也最值钱，等距会把「争一」和「避四」当成同一重量的事。
_RANK_GAP = (50_000, 40_000, 30_000)


def hold_value(rank: int) -> int:
    """守住第 ``rank`` 名值多少点。

    ``1`` → 50,000、``2`` → 40,000、``3`` → 30,000。
    ``4``（已经垫底）和越界值返回 ``0``：没有可守的名次。
    """
    if rank < 1 or rank > 3:
        return 0
    return _RANK_GAP[rank - 1]


@dataclass(frozen=True)
class Demand:
    """要超过某一家，三条和牌路径各要多少点。**都是「严格大于」。**"""

    #: 追到第几名：``3`` = 逆三、``2`` = 逆二、``1`` = 逆一。
    place: int
    #: 那个名次现在是谁（座位号）
    seat: int
    #: 当前差多少
    gap: int
    #: 自摸时每家要付
    tsumo: int
    #: 直击他要收
    ron_pass: int
    #: 直击别人要收
    ron_other: int
    #: 这一档至少要几番才有戏。`demands()` 只算点数，番数要看自己是亲是子，
    #: 所以由 `plan()` 用 `min_han` 补进来。
    han: int = 0


def _just_over(x: float) -> int:
    """严格大于 x 的最小 100 倍数。

    和牌点数一律是 100 的倍数，所以「> x」等价于「≥ 下一个 100」。先 +1 破掉整除
    再向上取——直接 ``ceil100(x)`` 在 x 恰好是 100 倍数时会给出一个**不满足**的值：
    差 19200 时 ``ceil100(19200/4) = 4800``，而 4800 只把点差打平，没超过。
    """
    return ceil100(int(x) + 1)


def reachable_ranks(rank: int, goal: str = "auto") -> tuple[int, ...]:
    """还能追到哪几名，从近到远。

    四位时是 ``(3, 2, 1)``、三位时 ``(2, 1)``、二位时 ``(1,)``、一位时 ``()``。

    ``avoid_last`` 只留「别垫底」那一档：四位时是 ``(3,)``，别的名次已经不垫底，
    没什么可追的。

    **2026-12-09 用户定的口径：全部传给 bot。** 早先只传最近一名，等于在 planner
    里替手牌做了「追到哪就够」的决定——而 planner 看不到手牌，看不到「做清一色
    能不能升到第二」。现在每一档的点数条件都算出来，追谁、怎么追交给手牌评估。
    """
    if rank <= 1:
        return ()
    if goal == "avoid_last":
        return (3,) if rank == 4 else ()
    return tuple(range(rank - 1, 0, -1))


def demands(scores, me: int, goal: str = "auto") -> tuple[Demand, ...]:
    """每个可达名次各要多少点，从近到远。空元组 = 没有可追的名次。

    8.1 那两条关系对每一档都成立：自摸让三家一起掉，所以对每一家的点差都是
    +4p；荣和只让放铳那家掉，对他 +2v、对别人 +v。系数 4 / 2 / 1 与档位无关，
    变的只有 ``gap``——追第 1 名要补的点数自然比追第 3 名多。
    """
    rank = rank_of(scores, me)
    out = []
    for place in reachable_ranks(rank, goal):
        seat = seat_at_rank(scores, me, place)
        gap = scores[seat] - scores[me]
        if gap <= 0:
            continue          # 同点或已经反超，这一档不用追
        out.append(Demand(place=place, seat=seat, gap=gap,
                          tsumo=_just_over(gap / 4),
                          ron_pass=_just_over(gap / 2),
                          ron_other=_just_over(gap)))
    return tuple(out)


def demand(scores, me: int, goal: str = "auto") -> Demand | None:
    """按 ``goal`` 取**一档**。``None`` = 没有要追的人（已经第一，或目标已达成）。

    - ``auto``：最近那一档（追一名就够，和旧行为一致）
    - ``top``：最远那一档（第 1 名）
    - ``avoid_last``：只有第 3 名那一档

    这是给日志和「只关心一个目标」的旧调用点留的门面；执行器看的是
    `demands()` 的全部档位。
    """
    d = demands(scores, me, goal)
    if not d:
        return None
    return d[-1] if goal == "top" else d[0]


#: 可以达到的符数档。荣和没有 20 符（平和荣和算 30），自摸有 20 符（平和自摸）。
#:
#: 25 是七对子。往上到 70 为止——70 符要靠门清加幺九暗杠凑，80 以上不在人力
#: 范围内，枚举进来只会把门槛算松。
_FU_STEPS = (20, 25, 30, 40, 50, 60, 70)


@lru_cache(maxsize=512)
def _total(han: int, fu: int, is_oya: bool, is_tsumo: bool) -> int:
    """`hand_points` 的总收入。缓存起来：`min_han` 一次要问近百次，
    而可能的 (番, 符, 亲, 自摸) 组合总共只有 13×7×2×2 = 364 种。
    """
    return hand_points(han, fu, is_oya=is_oya, is_tsumo=is_tsumo)["total"]


def min_han(each: int, is_oya: bool, is_tsumo: bool, fu_ceiling: int = 70) -> int:
    """每家要出 ``each`` 点时，至少要几番才有戏。

    自摸按 ``each × 3`` 跟总收入比——「每家付 p」的口径下总收入就是 3p。别拿亲家
    那一份（是子家的两倍）当代表，那会随谁当亲跳来跳去。

    符数枚举到 ``fu_ceiling``，取「存在某个符数够」的最小番——所以这是个**乐观
    下界**：3 番 70 符真能到满贯，只是那样的牌少见。要不要赌这样的牌，得看手上
    实际能凑多少符，那是 `need_*` 的活。

    上限 13 番：再往上只有役满，而役满不按番计，翻不出更细的值。
    """
    if each <= 0:
        return 0
    fus = [f for f in _FU_STEPS if f <= fu_ceiling]
    if not is_tsumo:
        fus = [f for f in fus if f != 20]
    need = each * 3 if is_tsumo else each
    for han in range(1, 14):
        for fu in fus:
            if _total(han, fu, is_oya, is_tsumo) >= need:
                return han
    return 13


def plan(table, cfg: PlanConfig | None = None) -> Plan:
    """从桌况算一份 Plan。

    ``table`` 用六个字段：``bakaze`` / ``kyoku`` / ``my_score`` / ``scores`` /
    ``me`` / ``oya``。`feat.TableView` 和 `GameState` 都能直接喂（鸭子类型），
    测试里造个 `SimpleNamespace` 也行。

    **一局之内点的是同一个结果**：场况（点数、局号）在一局里不变，所以逐手重算
    不会抖动，也就不必缓存——几次浮点运算而已。
    """
    if cfg is None:
        cfg = PLANNER_DEFAULT
    if not cfg.enabled:
        return OPEN_PLAN

    total = rounds_total(cfg)
    played = rounds_played(table.bakaze, table.kyoku)
    aggr = aggressiveness(table.my_score, played, total, cfg)
    speed, points, safety = _weights(aggr, cfg)
    #: 立直意愿单开一条，**不复用 `points`**（理由见 `Plan.riichi_bias`）。
    #: 截断口径和 `_weights` 一致。**`widen` 降到 0.16 后正常场况到不了 `aggr_hi`**
    #: （南四 0 点也只有 1.71，bias 0.58），所以这道截断现在只防人为配大的情况。
    riichi_bias = 1.0 / _clamp(aggr, cfg.aggr_lo, cfg.aggr_hi)

    # 最后一局算硬门槛（``played >= total - 1``）。延长战（西一之后）也算——
    # 那确实是「再多打一局」，而且在打的每一局都可能是最后一场。
    last = played >= total - 1
    # 还有一条：别的家点数低到一发满贯就能飞。那种局牌局会提前结束，事实上就是
    # 最后一局，可局号还停在 E3、S1。局号不可信，但这道线是可信的——所以门槛
    # 照算，只是不作硬判。30 场里 20 场是被飞结束的，没有这条那些场次全程没感觉。
    me = table.me
    rush = any(v < cfg.warn_below for i, v in enumerate(table.scores) if i != me)
    gs = demands(table.scores, me, cfg.rank_goal) if (last or rush) else ()

    target_han = 0
    if gs:
        # 三条门槛翻成番数取最小：低于它三条路都到不了。是下界不是可行性判据。
        # 每一档各算一份——「逆三要 3 番、逆一要 8 番」这种信息才交得出去。
        is_oya = me == table.oya
        gs = tuple(replace(g, han=min(
            min_han(g.tsumo, is_oya, True, cfg.fu_ceiling),
            min_han(g.ron_pass, is_oya, False, cfg.fu_ceiling),
            min_han(g.ron_other, is_oya, False, cfg.fu_ceiling))) for g in gs)
        #: 最容易那一档的番数（最近名次的 gap 最小）。执行器的粗判只认它。
        target_han = min(g.han for g in gs)
    #: `chase` / `gap` 是最近一档的便捷门面，老代码和日志还在用。
    d = gs[0] if gs else None

    #: **保位估值（2026-12-09）。** 守位值多少点数、领先身后那家多少、还剩几局——
    #: 三个数一起才能判「现在守得住吗」。`left` 至少给 1：延长战里 `played` 会
    #: 超过 `total`，`total - played` 会是 0 或负数，留着会让风险公式除零。
    _rank = rank_of(table.scores, me)
    hold = hold_value(_rank)
    hold_gap = 0
    if _rank <= 3:
        behind = seat_at_rank(table.scores, me, _rank + 1)
        hold_gap = int(table.my_score - table.scores[behind])
    left = max(1, total - played)

    why = [f"{table.my_score:.0f} 点／已打 {min(played, total)}/{total} 局"
           f"（{table.bakaze}{table.kyoku}）"]
    if gs:
        # 提醒和硬判的措辞要分开：同一组数，重量不一样。
        head = "最后一局" if last else f"有家低于 {cfg.warn_below} 点，这局可能结束"
        parts = [f"逆{g.place}（{g.seat} 号家）差 {g.gap} 点／{g.han} 番起"
                 f"（自摸每家 {g.tsumo}／直击他 {g.ron_pass}／"
                 f"直击别人 {g.ron_other}）" for g in gs]
        why.append(f"{head}：" + "；".join(parts))
    elif last:
        why.append("最后一局，没有要追的人")

    return Plan(
        aggr=aggr,
        speed=speed,
        points=points,
        safety=safety,
        gain_riichi=cfg.gain_riichi,
        gain_meld=cfg.gain_meld,
        gain_meld_one_sided=cfg.gain_meld_one_sided,
        gain_kan=cfg.gain_kan,
        gain_dahai=cfg.gain_dahai,
        tier_strength=cfg.tier_strength,
        target_han=target_han,
        hard=d is not None and last,
        chase=d.seat if d else -1,
        gap=d.gap if d else 0,
        goals=gs,
        riichi_bias=riichi_bias,
        hold=hold,
        hold_gap=hold_gap,
        left=left,
        reason="；".join(why),
    )


def from_state(state, cfg: PlanConfig | None = None) -> Plan:
    """从 `GameState` 直接算，给 act 层用。

    走这条而不是先 `feat.extract()`：planner 只要几个数，为它跑一遍特征层
    （算有效牌、对手危险度、候选表）是白花钱，而这条路一局要走几十次。
    """
    if cfg is None:
        cfg = PLANNER_DEFAULT
    if not cfg.enabled:
        return OPEN_PLAN
    me = state.me or 0
    return plan(_View(state.bakaze, state.kyoku, tuple(state.scores), me, state.oya), cfg)


class _View:
    """`plan()` 要的六个字段。免得为了喂它去造一个 `TableView`。"""

    __slots__ = ("bakaze", "kyoku", "my_score", "scores", "me", "oya")

    def __init__(self, bakaze: str, kyoku: int, scores, me: int, oya: int) -> None:
        self.bakaze = bakaze
        self.kyoku = kyoku
        self.scores = scores
        self.me = me
        self.oya = oya
        self.my_score = scores[me]
