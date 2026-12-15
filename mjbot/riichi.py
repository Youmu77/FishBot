"""立直判据：这几条命中就不立。

    if _riichi_ok(state, tile) and riichi.should_riichi(state, tile, han, fu):
        return {"type": "reach", "actor": state.me}

## 现在卡什么

1. **暗听已经 6 番以上** —— 6 番立直只涨到 7 番，跳满还是跳满。1000 点的
   棒子风险一分没少，买回来的是零。无役的手牌 `han` 是 0，落不进这一格。
2. **3 番 50 符** —— 荣和 6,400，但门清自摸本来就是 4 番 8,000，立直之后
   自摸变 5 番还是 8,000。那 1,600 只作用在荣和那一半，回本要 `p > 55%`。
3. **算期望**：`p × Δ点数 ≥ (1 − p) × 1000`，`p` 来自 `winrate.prob`
   （1,200 份人类半庄、87,109 个时刻实测）。等价于 `p ≥ 1000 / (Δ + 1000)`
   ——低番（`Δ ≈ 1,000`）要求 `p ≥ 50%`，窄听自己就过不了。

**2026-12-09 21:2x 起只有这三条。** 原来还有一条「加权有效牌 ≤ `skip_max_tiles`」
（手拍的阈值），已经删掉：第 3 条按概率算出来的拦截比它严得多，留着只是多一个
没有标定依据的常数。见 `开发记录.md` 0.9.85 / 0.9.86。

## 加权枚数现在只用来估 `eff`

`total = Σ 剩余张数 × 牌种权重 × 宝牌折扣` 仍然算，但**不再做拦截**——它只负责
给 `winrate.prob` 一个「等效枚数」。`winrate.prob` 那张表按**物理剩余枚数**标定、
不区分牌种，这套系数补的是「不同牌种、宝牌被别人打出来的难易」那一块。

**2026-12-09 22:1x 换成 15 档 + 和率口径**（`TENPAI_KIND_WEIGHT`），宝牌折扣
（`DORA_WAIT_DELTA`）也接进来了。之前那套三档（2.80 / 1.48 / 1.00）是立直决策
口径，而且改它时 `eff` 的分辨率被 `EFF_RATIO_CAP` 下限 0.45 压平（各自 ±1pt）。
现在下限降到 0.01、`eff` 也不取整，权重才真正接得上 EV 判据。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace

from . import winrate
from .rule import dora_set, tile_kind
#: **`is_tanki` 2026-12-11 停用了**（`rule.py` 里那段整块注释掉）。这行再导出
#: 原来是给 `tools/check/fit_riichi_kan.py` 的 `from mjbot.riichi import is_tanki`
#: 用的；那个脚本的 `tanki_mid_left` 列现在恒 0，也不再 import 它。要恢复判据就
#: 两边一起解开（`rule.py` 那段 + 这行）。
# from .rule import is_tanki       # noqa: F401  （再导出，2026-12-11 停用）
from .shape import winning_tiles
from .tiles import counts_of


#: `eff` 的下限：**0.01**，和 `winrate.EFF_RATIO_CAP` 的下限同一个数、同一个理由。
#:
#: `winrate.prob()` 把 `eff <= 0` 当**哨兵**——「不知道，不做修正，直接用表里
#: 听牌那一行的值」。所以喂进去的 `eff` 必须严格为正，否则最窄的听牌反而拿到
#: **未打折**的标准和率。0.01 是「几乎一文不值」的表达，同时离 0 足够远。
#:
#: **2026-12-09 21:34 的两处变化**（用户指示，和 `EFF_RATIO_CAP` 下限一起改）：
#:
#: 1. **不再 `int(round())`**。`total` 是加权等效枚数，本来连续；取整让每个整数格
#:    吃掉 1.0 宽——`0.11` / `1.00` / `1.48` 全塌成 `eff = 1`，`tile_weight` 那套
#:    权重因此失去分辨率（实测各自 ±1pt，见 `开发记录.md` 0.9.86）。
#: 2. **不再除以 `middle_weight`**（21:2x 先把它换成恒 1.0 的 `BASELINE_WEIGHT`，
#:    21:34 连那一步也取消了）。现在 `eff` 直接就是加权和，单位由 `tile_weight`
#:    的 15 档权重定义——**待牌按张数加权的平均值 = 1.00**（2026-12-09 22:1x）。
#:
#: 两处都是恒等变换（除以 1.0、取整在整数值上）。**但实测下来，就算把
#: `EFF_RATIO_CAP` 下限一起从 0.45 降到 0.01，行为也几乎不变**——`baseline 150 all`
#: 只多 1 次立直（304 → 305，噪声内），配对探针里 `honor_weight 0.5` 也只动 −1.0pt。
#:
#: **原因不是这套换算没接上，而是 EV 判据自己就把低 `eff` 那一头拦死了**：
#: `p × gain ≥ (1 − p) × 1000` 里，`eff = 1.0` 早巡的 `p` 才 0.216（听牌
#: 1~3 巡 0.689 × `(1/6)^0.66`），`gain = 1000` 时是 `216` 对 `784`——差得远；
#: 要 `gain ≥ 3600` 才过线。而听 1 枚的牌本来就低番（单骑无役 / 单骑 1 番），
#: `gain` 上不去。**窄听 × 低番双杀**，权重怎么调都翻不过这个坎。详见
#: `开发记录.md` 0.9.87。
#:
#: 所以这次改动的价值是**把人为的离散化和无来历的常数清掉**，不是提效。
EFF_FLOOR = 0.01


#: 待牌牌种权重：一张这种待牌算几张「基线牌」，用来估 `eff`。
#:
#: **2026-12-09 22:1x 重标**（`tools/check/fit_winrate_kind.py`）：16,713 份天凤
#: 半庄、四家视角全算、617,500 个听牌时刻、和了 241,963 次（39.2%）。下标是
#: `rule.tile_kind` 那一档（1~15，10 是空位）。
#:
#: 标的是**和牌率**，不是立直率。旧的三档（2.80 / 1.48 / 1.00）是立直决策的条件
#: logit 标的，口径不对。和率 logit 下按待牌张数加权：字牌 **2.667**（旧 2.800，
#: 差 5%——两条独立路径互相印证）、幺九 **2.089**（旧 1.480）、二八 **1.484**
#: （旧版和三~七混在一档）。
#:
#: **已归一化。** 原始 `exp(β)` 以「五」为锚（= 1.000），按待牌张数加权平均是
#: **1.3629**；全部除以它，让加权平均 = 1.000。这一条不能省：`TYPICAL_EFF` 和
#: `WIN_TABLE` 是吃「未加权物理枚数」标定的，`eff` 一旦整体放大 1.36 倍，
#: `prob` 会系统性高估约 23% 的和率。
#:
#: **五这一档是「普通五 / 赤已见的五」**。赤还没露面时要用 `RED_FIVE_HIDDEN`，
#: 见下面那个常量。
#:
#: 三个内部一致性旁证：① 数牌完全对称（一/九 2.13/2.05、二/八 1.48/1.49、
#: 三/七 1.22/1.19、四/六 1.22/1.15）；② 字牌排序「客风 2.98 > 自风 2.80 >
#: 三元 2.65 > 场风 2.29 > 连风 1.94」对得上牌理，连风是双重役牌、四家都抢，
#: 最难和；③ 似然比 5,374（17 个参数，χ²(17) 的 99% 分位约 32）。
TENPAI_KIND_WEIGHT: tuple[float, ...] = (
    0.0000,  #  0 未分类（`tile_kind` 不返回它，留 0 防静默越界）
    1.5656,  #  1 一
    1.0829,  #  2 二
    0.8934,  #  3 三
    0.8919,  #  4 四
    0.7337,  #  5 五（赤已见，或赤在自己手里）
    0.8437,  #  6 六
    0.8722,  #  7 七
    1.0942,  #  8 八
    1.5006,  #  9 九
    1.0000,  # 10 空位（不会用到）
    2.1882,  # 11 客风
    2.0564,  # 12 自风
    1.6769,  # 13 场风
    1.4227,  # 14 连风
    1.9438,  # 15 三元
)

#: 「五·赤未见」的权重：这张五的**赤牌既没露过面、也不在自己手里**时值几张基线牌。
#:
#: **2026-12-09 22:3x 标定**（`fit_winrate_kind.py` 把五拆成两档）：全量 **1.184 倍**
#: 普通五（归一化后 0.8686 对 0.7337），对应 311,137 张待牌。四折 **1.059 ~ 1.241**，
#: 波动 17%——**不稳**，但四下都 > 1，方向一致。接的时候要知道这是个弱信号。
#:
#: **为什么它长在权重上、而不是一个独立的和率项。** 原来有个 `ρ = +0.123` 是直接加到
#: logit 上的（整手听牌平加），用户 22:32 指出那更可能是**选择效应**：赤还没露面时，
#: 玩家更倾向于去听这种花色的 5（那张赤还是可能的和牌张），所以样本本身就偏「更想
#: 听五」。那就该建模成「这种五的待牌价值更高」——走构成项、按五的占比缩放，而不是
#: 给整手平加一个常数。拆开之后 `ρ` 已经删了。
#:
#: **判据**：`t in (4, 13, 22)` 且 `t not in state.red_seen` 且
#: `t not in state.hand_red_kinds`。前一个是「全桌露过面的赤」（只认 `pai` 字段），
#: 后一个是「自己手里的赤」——起手手牌不产生 `pai` 事件，不单列这一条会把「自己拿
#: 赤五在听五」误算成「赤还在外面」，那一格占听五样本的 28%。
RED_FIVE_HIDDEN = 0.8686

#: 五的牌 id（5m / 5p / 5s），用来查 `RED_FIVE_HIDDEN`。
RED_FIVES = (4, 13, 22)

#: 宝牌待牌的和率折扣。
#:
#: `fit_winrate_kind.py` 估出 **δ = −0.196**（`log1p(宝牌待牌张数)` 形式，odds
#: ×0.822 每翻一倍），**四折一致为负**（−0.177 ~ −0.215）——宝牌在别人手里会被
#: 留着，立直之后更不敢打。方向和牌理一致。
#:
#: **折进 `eff` 时要把指数换算回来。** 数据模型里这一项是 `δ·log1p(D)`，而
#: `prob` 只给 `eff` 乘一次 `EFF_EXPONENT`（0.66）。要让 `prob` 端复现同一个
#: odds，`eff` 的乘数得是 `(1+D)^(δ/0.66)`——对 D=1 是 **0.814**、D=2 是 0.727。
#: 所以折扣依赖「这张听牌一共有几张宝牌待牌」，不是每张独立打折，按 `D` 算一次。
DORA_WAIT_DELTA = -0.196


@dataclass(frozen=True)
class RiichiConfig:
    """**默认开着。** 关掉时 `should_riichi()` 恒返回 True，行为和没接一样。"""

    enabled: bool = True

    #: ## 已删的六道软闸（2026-12-09 ~ 12-10）
    #:
    #: 立直判据历史上长过六道「手拍阈值」，EV 闸
    #: `p x gain >= (1-p) x bar_cost x bias` 接管之后全部删掉：
    #:
    #: | 原字段 | 原判据 | 为什么能删 |
    #: |---|---|---|
    #: | `skip_han = 6` | 暗听 6 番以上不立 | `gain` 按点数差算，6→7 番在跳满区间两端都是 12,000，`gain = 0` → 6 番自己就被拒 |
    #: | `skip_fu = 50` / `skip_fu_han = 3` | 3 番 50 符不立 | `extra_han = 0.70` 上线后自摸也涨 2,800，`gain = 2,168`、`p* = 31.6%`，大部分听牌该立 |
    #: | `skip_max_tiles = 0.0` | 加权有效牌 ≤ N 不立 | EV 闸等价于 `p >= bar_cost/(gain+bar_cost)`，低番要求 `p >= 50%`，窄听自己过不了 |
    #: | `honor_weight` / `terminal_weight` / `middle_weight` | 待牌三档权重（2.80 / 1.48 / 1.00） | 换成和率口径的 `TENPAI_KIND_WEIGHT`（15 档），见 `tile_weight` |
    #: | `tanki_middle_scale = 0.11` | 单骑中张折扣 | `eff` 下限 1 + `EFF_RATIO_CAP` 下限 0.45 → 任何 `eff <= 1.78` 都拿同一个倍数，这个折扣没有分辨率 |
    #:
    #: **删的依据**：`tools/check/probe_dead_params.py` 量出 `mjbot/` 里这些字段
    #: 一次都不被读——判据早就绕开它们，字段只剩「外部脚本还在传」的身份。
    #:
    #: **留着比删掉更危险**，这是实测过的：`tools/game/lineup_2v2.py` 里
    #: `"no_han": RiichiConfig(enabled=True, skip_han=99)` 跑出来和默认**逐位相同**，
    #: 却叫「不卡番数」——那是**假实验**。同样失效的还有 `no_fu` / `no_tiles` /
    #: `no_tanki` / `w13`，以及 `tools/tune/cross.py` 里那一串 `现役+立直番` /
    #: `现役+立直听3` 之类。删字段之后这些地方会直接 `TypeError`，逼人处理；
    #: 静默跑一个失效配置才是真正的坑。
    #:
    #: 要调立直行为，改 `tile_weight`（`TENPAI_KIND_WEIGHT`）或第 4 道那几个系数。

    #: 振听时**从加权枚数里减掉多少**（单位同样是「一张基线牌」）。默认 4.0。
    #:
    #: **是减数，不是折扣。** 旧版是 `furiten_scale = 0.5`（整个加权和打五折），
    #: 那个形状被数据否掉了：按待牌张数分桶看「振听 vs 非振听」的立直率，
    #: **差值**在 3~9 张之间基本恒定（−0.31 ~ −0.32），而**比值**从 0.10 一路升到
    #: 0.95。比例恒定才是乘法，差值恒定就是减法。
    #:
    #: 这也才对得上牌理：振听断的是荣和，自摸那条路一分没少，所以惩罚是个
    #: **固定量**——听 15 张的振听照样比听 8 张的不振听强，但 8 张的振听比
    #: 4 张的不振听差。按比例折做不出这个：要 15s > 8 就得 s > 0.53，要 8s < 4
    #: 就得 s < 0.5，不能同时成立。
    #:
    #: 4.0 的来历：单变量 Logistic 估出 3.7，多变量（控制番数、点数、亲家）估出
    #: 2.6。取 4.0 是为了让「8 张振听 < 4 张非振听」严格成立（8 − 4 = 4）。
    #: 振听只占 1.38% 的决策点，这个数偏狠一点也不至于带歪整体。
    #:
    #: **2026-12-09 21:2x 实测它在 EV 闸下已经很弱**：配对 200 场（四座位同配置、
    #: 2,261 局），`4.0 → 0.0` 立直率 **+0.7pt**、`4.0 → 2.6`（拟合的多变量值）
    #: **+0.2pt**，都在单组 SE 1.0pt 以内。原因和 `tanki_middle_scale` 一样：
    #: 振听后 `total` 常被压成负数，而 `eff` 有下限 1——极窄听牌本来就在「1 枚」
    #: 那一格的底上，扣 4.0 还是扣 2.6 没有区别。**仍然保留 4.0**：牌理上振听要罚，
    #: 而且对「本来够宽的振听」这一格它照样有效。
    furiten_penalty: float = 4.0

    #: **第 3 道判据：算期望。**
    #:
    #: 期望用的是 `winrate.prob`（1,200 份人类半庄、87,109 个时刻实测）：
    #:
    #:     p × (立直后点数 − 暗听点数)  >  (1 − p) × 1000
    #:
    #: 左边是「立直买回的点数 × 和得了的概率」，右边是「没和就白扔一根立直棒」。
    #: 等价于 `p ≥ bar_cost / (gain + bar_cost)`：低番（`gain ≈ 1,000`）要求
    #: `p ≥ 50%`，窄听自己就过不了；`gain = 0`（6 番以上）则恒拒。
    #:
    #: **2026-12-09 21:2x 起它是唯一的「窄听闸」**——手拍的 `skip_max_tiles` 已经
    #: 删掉。它比那个阈值严得多：配对 200 场里把阈值从 1.0 松到 0，`simple.py`
    #: 口径的立直率只涨 0.6pt。回退用 `MJ_WINRATE_RIICHI=0`，但那时**没有任何窄听
    #: 拦截**（第 1、2 道只管番数和符数），立直率会回到 90% 以上。
    use_winrate: bool = True
    #: 立直棒的期望成本（点）。和了拿回那 1000，没和就白扔；按「没和的概率 ×
    #: `bar_cost`」算，见 `_worth_riichi`。
    bar_cost: float = 1000.0
    #: 「拒听找打点」的期权权重。**2026-12-11 默认 0.9 = 已接线**。
    #:
    #: 判据右边加 `potential_gain × _potential_value(...)`：把「不立直、继续摸」
    #: 的期权价值算进来，小牌就不那么该立了。这是用户 2026-12-10 要的
    #: 「aggr 高时小牌更偏向拒听找打点」的完整版——`planner.tier_bias` 只改
    #: **门槛**（分档倾斜），这块补的是**收益**。
    #:
    #: **2026-12-11 表已接上**：`_potential_value` 不再恒返回 0，改查
    #: `POTENTIAL_DELTA`（全量人类语料的「不立 − 立直」局收支差，7 番数档 ×
    #: 7 巡目档）。
    #:
    #: **0.9 是怎么定的（不是扫出来的最优，是平原内的直觉值）**：
    #:
    #: 1. `quad --group 4` 扫 0 / 0.2 / 0.4 / 0.6 → 0.6 最好（对 0 顺位 −0.0322
    #:    t −2.52、奖励 +2.047 t +3.03），**接线的方向确认**；
    #: 2. 同一口径再扫 0.6~2.0 八档 → 全饱和，立直率只 31.7% → 32.9%，奖励全在
    #:    噪声内（唯一 |t|>2 的 0.8 档还更差）——**再往上加没有收益**；
    #: 3. 4×4 网格（本参数 0.6~1.5 × `threat_cost` 0~1500，16 组 × 400 场座位）
    #:    把地形铺开看：**实测极差 0.090，而同口径白噪声的期望极差是 0.091**。
    #:    整片是平原，格子间的高低差跟「16 个一模一样的配置」抽 16 次一样大；
    #:    没有脊、没有山包（`pg` 两行的 tc 走向还符号相反，纯噪声特征）。
    #:
    #: 所以不挑"最优点"（那只是在噪声里挑），在平原内取直觉值 **0.9**：比 0.6
    #: 略高、仍在实测范围内、不是边界值。用户 2026-12-11 05:3x 拍板。
    #:
    #: 表值 300~3,400 而 `right` 只有 600~800，0.9 这档会把门槛压成负数
    #: （单看它几乎不再拦立直）——实际压制靠 `threat_cost` 拉回一部分，两个
    #: 是同一条判据上的两个方向，一起接线才平衡。
    potential_gain: float = 0.9
    #: 期权项**只取正值**（`POTENTIAL_DELTA > 0`，即「拒听更好」那一侧）。
    #: **2026-12-12 21:5x 起默认 True = 0.9.217**；设 False 复现 0.9.216 的行为。
    #:
    #: ## 为什么必须钳
    #:
    #: `POTENTIAL_DELTA` 是「不立 − 立直」的**全局结局差**，量级 1,000~3,500 点
    #: （见 `_potential_value`）。而它加进去的 `right` 里，`(1−p) × bar_cost`
    #: 只有 500~650 点。把全局结论当局部修正项用，比例就失控了：
    #:
    #:     番档      人类立直率    right < 0 占比（不含 threat_cost）
    #:     无役        67.6%         100.0%
    #:     1 番        58.4%          89.6%
    #:     2 番        62.0%          91.4%
    #:     3~5 番      56.0%          63.5%
    #:     6 番+       29.2%           4.2%
    #:
    #: `right < 0` 意味着 `p × gain ≥ right` 对任何 p 都成立——判据**完全不拦**。
    #: 实测（`probe_human_riichi_gate.py`，人类门清可立点）：判据放行 89.0%、
    #: 人类实际立直 59.7%，假阳 966 对假阴 110（8.8 倍）。线上现象是立直率
    #: **29.9%**，而人类同口径（每座位·每局，`probe_human_rates.py` 2,000 份
    #: 16,756 局）只有 **16.73%**。
    #:
    #: ## 为什么钳在 0 而不是调小 `potential_gain`
    #:
    #: 表的方向本身是对的：早巡低番该立直（0 番 9~10 巡差 +3,401）、晚巡高番
    #: 该默听（4 番 13~14 巡差 −2,250）——那和牌理一致。所以不该整项丢掉。
    #: 但**负值那一侧的信息判据自己已经用 `p` 表达过了**（`p` 里含待牌宽度），
    #: 再叠一遍就是双算。钳成非负之后，这一项只做一件事：**在高番晚巡把门槛
    #: 抬高**（6 番+ 15+ 巡 `PD = +3,401`）。
    #:
    #: 代价：`potential_gain = 0.9` 这个值的标定是在旧（含负值）口径下做的
    #: （0.9.207 那批 4×4 网格，整片平原），钳掉负值之后它的有效作用范围小了
    #: 很多。要不要重标看 0.9.217 的 group 4 结果。
    potential_clamp: bool = True
    #: 「对手威胁」的成本权重。**2026-12-11 默认 850 = 已接线**。
    #:
    #: 判据右边加 `threat_cost × 场况危险度`。危险度取 `meld` 那套 0.9.67 的口径
    #: （单家威胁 = 他此刻听牌的概率，立直固定 0.85；概率并集 `1 − Π(1 − w)`），
    #: 见 `_stress`。**不是** `bar_cost`——那 1000 是规则里的立直棒，不是放铳风险。
    #:
    #: **为什么需要它**（2026-12-11，全量人类语料 14,439 个「首次可立直」点）：
    #: 人类在无人立直时立直率 **62%**、一家立直时 **52%**；按场况危险度分，
    #: `<0.2` 是 **68%**、`≥0.8` 是 **51%**——掉 17 个点。而立直的优势同时缩水：
    #: 「立直 − 不立」的局收支差从 **+1,685** 收到 **+491~910**。现在的判据里
    #: 威胁完全不影响门槛，这一项补的就是它。
    #:
    #: **850 是怎么定的**：八档扫参（0 / 800 / … / 2000，基线 `potential_gain=0.6`）
    #: 显示它**确实起作用**（立直率 31.5% → 20.9% 单调降），但奖励单调变差、
    #: 铳率 13.1% → 13.3~13.5% 不降反升——压掉的是好立直。4×4 网格复核：
    #: 地形是平原（实测极差 0.090 ≈ 白噪声 0.091），且 `tc=1000` 那几格放铳率
    #: 是降的（12.4%/12.6%/13.3% vs `tc=0` 的 13.5~13.9%），只是收益没传导到
    #: 顺位。所以在平原内取 **850**（`potential_gain=0.9` 的配套值，见那一项）。
    #:
    #: 注意它只调**立直门槛**，不调「不立之后怎么打」——铳率降得有限就是这里来的。
    #: 真要压放铳，得把威胁信息接到打牌/弃和那一层，那是另一件事（见待办）。
    threat_cost: float = 850.0
    #: 立直**除了那 +1 番之外**还能拿到的期望番数：**里宝 + 一发**。
    #:
    #: 实测（2026-12-09 23:1x，`牌谱/human_new` 等步长抽 600 份、1,695 次立直和牌）：
    #:
    #: * **一发率 28.3%**（立直后自己摸 ≤1 次、且期间**没有任何人鸣牌**）
    #: * 里宝平均 **1.06 张指示牌**，按「1 张指示牌 ≈ 0.4 张里宝」≈ **0.42 番**
    #:
    #: 合计 **0.70 番**。原来的 `gain` 只算
    #: `hand_points(han+1) − hand_points(han)`，那一项只是确定能拿的立直番，
    #: 里宝和一发完全没进去——低番窄听被系统性拒掉（0.9.87 那个「窄听 × 低番双杀」）。
    #:
    #: **2026-12-09 23:36 起默认 0.70**（用户拍板，落地为新基线）。A/B 时
    #: `MJ_RIICHI_EXTRA_HAN=0` 可以退回旧行为。
    extra_han: float = 0.70
    #: 立直和牌里**自摸的比例**，`gain` 按它把自摸那支加权进来。
    #: **默认 0.4733 = 全量实测值**（2026-12-10 00:0x 定，用户拍板）。
    #:
    #: 语料：`牌谱/human_new` 16,713 份全量（`probe_riichi_tsumo_share.py`），
    #: 立直和牌 49,512 次、其中自摸 23,435 次 → **47.33%**。按状态拆开看，立直
    #: 47.33% 明显高于默听 33.22% 和副露 32.15%——立直锁手牌、对手防守压缩荣和，
    #: 自摸比例自然抬高，所以这个数不是异常。
    #:
    #: 两支的 Δ 不是同一个数，两个原因：
    #:
    #: 1. **门清自摸那 1 番**：默听自摸是 `han+1` 番、立直自摸是 `han+2`，
    #:    差值仍是 +1 番 + `extra_han`，但基准被推高一档，而点数表不是线性的。
    #: 2. **符数不同**：`fu_open` 是**荣和口径**（含门清荣和 10 符），自摸按
    #:    「10 符换 1 番」减 10（30 → 20、40 → 30）；七对子固定 25 不减。
    #:
    #: 结果：低番段自摸的 Δ 是荣和的 **1.2~1.9 倍**，临界满贯档（3/40、2/50）
    #: 反而更小甚至为 0（满贯截断）。两轮 group 4（2,400 半庄）量过：0.44~0.53
    #: 区间对战绩**没有可测影响**，所以这个值的作用是「用真值」而不是「提效」。
    #:
    #: A/B 用：`MJ_RIICHI_TSUMO_SHARE=0` 退回「只算荣和」。
    tsumo_share: float = 0.4733

    #: **无役手牌不立直时，自摸率是立直后和率的几成。**
    #:
    #: 用户 2026-12-10：「不立直的情况下自摸机会要按照 35% 去估（没有压制，场上威胁
    #: 上升）」。无役荣和不了，不立直就只剩自摸；没有立直那根棒子的压制，别人不
    #: 弃和，你摸到有效牌的机会反而低，所以按 0.35 × 立直后和率估。
    #:
    #: 只在 `_gain_no_yaku` 里用（`han <= 0` 那一路）。有役手牌的「不立直」是默听，
    #: 和率口径走 `tsumo_share`，不吃这个数。
    no_riichi_tsumo: float = 0.35


def is_furiten(state, waits) -> bool:
    """待牌里有任意一张在自己打过的牌里 —— 整手听牌都不能荣和。

    日麻的振听按**整个听牌形**判，不逐张：听 3m/6m 而打过 3m，6m 也荣不了。
    所以这里只要有一张命中就返回 True。

    口径和 `act._furiten` 一致（用 `discarded_ever`，含被鸣走的那张），
    但那边还多看同巡振听和立直见逃——那两个是「放过一张之后才有的状态」，
    立直这一刻还不存在，所以这里不看。
    """
    mine = set(getattr(state, "discarded_ever", ()) or ())
    return any(t in mine for t in waits)


def _on_from_env() -> bool:
    """**默认开**，`MJ_RIICHI=0` 才关。

    12-08 夜把默认翻过来了，和 `meld` 同一个理由：那层「接上线但先关着」的
    保险已经不需要。立直判据做过消融（四组各关一条 × 1600 场），现行这套是
    其中最好的那一组。A/B 时要显式关，别指望「不设变量」等于关。
    """
    v = os.environ.get("MJ_RIICHI", "").strip().lower()
    return v not in ("0", "off", "false", "no")


def _extra_han_from_env() -> float:
    """`MJ_RIICHI_EXTRA_HAN`：立直除 +1 番外的期望番（里宝 + 一发）。

    **默认 0.70**（2026-12-09 23:36 用户拍板落地为新基线）；设 `=0` 退回旧行为。

    A/B 用：`MJ_RIICHI_EXTRA_HAN=0.74 python tools/check/simple.py 200 all`。
    `simple.py` 的 worker 是全新解释器，env 会继承；它只 `replace(enabled=...)`，
    不会把这个字段冲掉。
    """
    v = os.environ.get("MJ_RIICHI_EXTRA_HAN", "").strip()
    if not v:
        return 0.70
    try:
        return max(0.0, float(v))
    except ValueError:
        return 0.70


def _tsumo_share_from_env() -> float:
    """`MJ_RIICHI_TSUMO_SHARE`：立直和牌里自摸的比例，**默认 0.4733 = 全量实测**。

    A/B 用：`MJ_RIICHI_TSUMO_SHARE=0` 退回「只算荣和」。
    """
    v = os.environ.get("MJ_RIICHI_TSUMO_SHARE", "").strip()
    if not v:
        return 0.4733
    try:
        return min(1.0, max(0.0, float(v)))
    except ValueError:
        return 0.4733


RIICHI_DEFAULT = RiichiConfig(enabled=_on_from_env(),
                              extra_han=_extra_han_from_env(),
                              tsumo_share=_tsumo_share_from_env())


def configure(enabled: bool | None = None, cfg: RiichiConfig | None = None) -> None:
    """运行时改配置。和 `meld` / `scope` / `style` 一个规矩：先整份换，再只改开关。"""
    global RIICHI_DEFAULT
    if cfg is not None:
        RIICHI_DEFAULT = cfg
    if enabled is not None:
        RIICHI_DEFAULT = replace(RIICHI_DEFAULT, enabled=enabled)


def current() -> RiichiConfig:
    return RIICHI_DEFAULT


def tile_weight(t: int, cfg: RiichiConfig | None = None,
                seat_wind: int | None = None,
                round_wind: int | None = None) -> float:
    """这张待牌本身值几张基线牌（不含振听修正、不含宝牌折扣）。

    **2026-12-09 22:1x 从三档改成 15 档**（`TENPAI_KIND_WEIGHT`）。两件事一起换：
    标定口径从「人类立不立直」换成「人类和没和」，牌种细到 `rule.tile_kind` 那
    一档。旧的三档压在 `honor_weight` / `terminal_weight` / `middle_weight` 里，
    现在那三个字段只剩「兼容旧探针」的身份，这里不读。

    `seat_wind` / `round_wind` 是**牌 id**（27~30），传 `state.seat_wind(me)` 和
    `state.round_wind()`。不传的话风牌一律算客风（11）——只有 `pick_discard` 的
    兜底路径会这样，正常路径必须传，否则自风 / 场风 / 连风全塌成客风。

    `cfg` 只为向后兼容留着（旧的 `tile_weight(t, cfg)` 调用点），不参与计算。
    """
    kind = tile_kind(t, seat_wind, round_wind)
    if 0 <= kind < len(TENPAI_KIND_WEIGHT):
        return TENPAI_KIND_WEIGHT[kind]
    return 1.0


def remaining_tiles(state, counts13, waits, cfg: RiichiConfig | None = None):
    """每种待牌**加权之后**还剩几张。

    `counts13` 是**打完宣言牌之后**的手牌。`state.all_seen()` 不含自己手牌，
    所以物理剩余 = 4 − 全场可见 − 自己手里。

    `all_seen()` 里已经含四家副露——**暗杠是 4 张都在**（mjai 的 `ankan`
    事件 `consumed` 给的就是四张），不用另外补。

    **这里不处理振听。** 振听是整手听牌一起不能荣和，惩罚是固定量而不是
    逐张折扣，所以由 `should_riichi` 在加总之后减 `furiten_penalty`——
    在这里乘一个系数就把「按张数打折」的形状写死了，而那个形状是错的。

    乘了三样东西：物理剩余张数 × 牌种权重（`TENPAI_KIND_WEIGHT`）× 宝牌折扣。
    宝牌折扣依赖「这张听牌一共有几张宝牌待牌」，按 `D` 算一次再摊到每张——
    理由见 `DORA_WAIT_DELTA`。
    """
    cfg = cfg or RIICHI_DEFAULT
    seen = counts_of(state.all_seen())
    me = getattr(state, "me", None) or 0
    #: 风牌归属要 `seat_wind` / `round_wind`。**假 state 兜底**（几个 `probe_*` 和
    #: 测试桩是 `SimpleNamespace`）：拿不到就传 `None`，`tile_kind` 会把风牌算客风，
    #: 结果偏保守但不会崩。真路径（`verdict` / `fit_riichi_kan`）都是完整 `GameState`。
    _sw = getattr(state, "seat_wind", None)
    _rw = getattr(state, "round_wind", None)
    seat = _sw(me) if _sw else None
    rnd = _rw() if _rw else None
    targets = dora_set(getattr(state, "dora_markers", []))
    #: 「五·赤未见」要两样：**全桌露过面的赤** 和 **自己手里的赤**。
    #: 假 state 兜底成空集合，等价于「没看见任何赤」——对 `probe_*` 那种不走
    #: `GameState` 的路径够用，它们本来也不该指望这一档精确。
    red_seen = getattr(state, "red_seen", None) or set()
    hand_red = getattr(state, "hand_red_kinds", None) or set()

    lefts: dict[int, int] = {}
    dora_left = 0
    for t in waits:
        left = max(0, 4 - seen[t] - counts13[t])
        lefts[t] = left
        if left and t in targets:
            dora_left += left

    #: 宝牌待牌一共 `dora_left` 张时，这部分 `eff` 要乘的系数。
    dora_scale = ((1.0 + dora_left) ** (DORA_WAIT_DELTA / winrate.EFF_EXPONENT)
                  if dora_left else 1.0)

    out: dict[int, float] = {}
    for t in waits:
        left = lefts[t]
        if not left:
            out[t] = 0.0
            continue
        #: 「五·赤未见」走单独一个数：赤既没露过面、也不在自己手里。
        #: 判据的两半缺一不可——`red_seen` 只认 `pai` 字段（起手不在里面），
        #: 起手的赤由 `hand_red_kinds` 兜。见 `RED_FIVE_HIDDEN`。
        if (t in RED_FIVES and t not in red_seen and t not in hand_red):
            w = RED_FIVE_HIDDEN
        else:
            w = tile_weight(t, cfg, seat, rnd)
        if t in targets:
            w *= dora_scale
        out[t] = left * w
    return out


def _points_at(han: float, fu: int, is_oya: bool,
               is_tsumo: bool = False) -> float:
    """番数**可以是小数**（期望番）：在 `floor(han)` 与 `floor+1` 之间线性插值。

    `hand_points` 只吃整数番，而「立直 +1 番 + 里宝 + 一发」是 `1 + extra_han`
    这种非整数。不插值就只能取整——取整会让 `extra_han` 在 0.5 附近跳一档点数的
    几千点，等于又在判据里塞了个阈值。插值让期望番数是连续可调的。

    `is_tsumo` 在自摸分支必须传 True：荣和/自摸的支付是两张不同的表
    （`hand_points` 里自摸是三家分摊、荣和是一家付），插值必须落在自己那张上。
    """
    from .score import hand_points

    lo = int(han)
    frac = han - lo
    base = (hand_points(lo, fu, is_oya=is_oya, is_tsumo=is_tsumo)["total"]
            if lo > 0 else 0.0)
    if frac <= 0.0:
        return float(base)
    nxt = hand_points(lo + 1, fu, is_oya=is_oya, is_tsumo=is_tsumo)["total"]
    return base + frac * (nxt - base)


#: 拒听期权表：`[番数档][巡目档] → 点`，值是**不立 − 立直**的局收支差。
#:
#: 数据：`tools/check/probe_potential.py`，全量 16,713 份人类半庄 / 128,319 个
#: 「首次可立直」点。不立组只收**真不立**（默听 + 拆听），已剔除「该点之后又立直」
#: 的那批——那只是晚点立，混进来会把差缩小、把无役拒听美化。
#:
#: 每格 = 不立组局收支 − 立直组局收支。**负数 = 拒听更差**（该立直），正数 =
#: 拒听更好（6 番+ 晚巡：打点充足，默听的和率优势压过立直那一番）。
#:
#: 两处平滑：6 番+ 的 1~3 巡只有 7 个点，抄 4~6 的值；4 番 13~14 原值 −719
#: （与左右两侧 −120 / −180 反向，样本 480 / 795），取相邻中位 −150。
#:
#: 用法：`right += potential_gain × 该值`。表值 300~3,400，而
#: `right = (1−p) × bar_cost × bias` 约 600~800，所以这是个大权重项：默认
#: 0.9 会让门槛变成负数（单看它几乎不再拦立直），靠 `threat_cost` 拉回一部分。
POTENTIAL_DELTA: tuple[tuple[float, ...], ...] = (
    (-2466, -2577, -2431, -2312, -1907, -1649, -1130),   # 0 番
    (-1538, -1737, -1693, -1418,  -940, -1140,  -899),   # 1 番
    (-3152, -2639, -2379, -2127, -1475, -1027,  -650),   # 2 番
    (-2282, -1761, -1869, -2151, -1474,  -846,  -438),   # 3 番
    (-1959,  -954,  -860,  -296,  -120,  -150,  -180),   # 4 番
    (-3299, -1248, -1549,  -291, -1080, -1895,  -453),   # 5 番
    (-1636, -1636,  1917,  1737,   611,  1888,  3401),   # 6 番+
)

#: `POTENTIAL_DELTA` 的巡目档边界，和 `probe_potential._turn_bucket` 一致：
#: `1~3 / 4~6 / 7~8 / 9~10 / 11~12 / 13~14 / 15+`。`turn <= 3` 落第 0 档。
_TURN_EDGES = (3, 6, 8, 10, 12, 14)


def _potential_value(state, han: int, fu: int, turn: int) -> float:
    """拒听期权：同一批「可立直点」上，不立组的局收支比立直组差多少（点）。

    **2026-12-11 从占位改成查表**（`POTENTIAL_DELTA`）。原来恒返回 0，因为
    「未来打点 − 当前打点」没有数据源；现在用全量人类语料的「局收支」直接量：

    * 立直组 = 人类在该点宣告立直的局，该局净点数变化（下一局 `scores` − 本局
      `scores`，含立直棒、供托、本场）；
    * 不立组 = 人类没立、且**之后本局内也没再立**（默听 / 拆听）的局，同一口径；
    * 表值 = 不立 − 立直。负 = 拒听更差，正 = 拒听更好。

    返回值直接加到 `right`（不立直的成本）上：负值让门槛变低、更该立直。
    `potential_gain` 默认 0.9（2026-12-11 接线），所以这张表现在是生效的。
    """
    h = 6 if han >= 6 else max(0, int(han))
    t = sum(1 for e in _TURN_EDGES if turn > e)
    return POTENTIAL_DELTA[h][t]


def _stress(state) -> float:
    """此刻的**场况危险度**（0~1）：对手威胁的概率并集。

    **复用 `meld` 那套 0.9.67 的定义，不另造一套。** 单家威胁 = 他此刻听牌的
    概率（立直固定 0.85、非立直查 `THREAT_P[副露数][巡目段]`，那是 16,713 份
    人类半庄实测的条件概率）× 副露宝牌加成；再按「激进方压制门清家」折一遍；
    最后取概率并集 `1 − Π(1 − w)`。

    锚点（`meld._RIICHI_THREAT` 那几条）：单家立直 **0.850**、两家立直 0.978、
    立直 + 三副露 0.967、三家全门清打到终局 0.337（2026-12-15 未立直重标）。

    **只读 `GameState` 的公开字段**（`riichi` / `melds` / `river` /
    `dora_markers`），不需要 `Features`——所以立直判据能在 `act.choose()`
    最前面直接调用，不用等 `scope.evaluate` 先跑一遍。`meld` 在函数内 import，
    避开顶层循环依赖；`threat_cost = 0` 时这个函数根本不会被调用（默认 850，
    会调用——每次立直判定多三次 `SimpleNamespace` 构造，可忽略）。
    """
    from .meld import opps_from_state, stress_of

    return stress_of(opps_from_state(state))


def _gain_no_yaku(fu: int, fu_t: int, cfg: RiichiConfig, dora: int,
                  is_oya: bool) -> int:
    """无役手牌的 `gain`：**立直和不立直这两条路的期望差**。

    用户 2026-12-10 删掉了原来那句硬编码的 `if han <= 0: return True`（「无役铁立」），
    要求交给期望决策。

    ## 两条路

    * **立直**：和率 `p`（`winrate.prob` 的口径就是立直后和率）。和牌打点 =
      立直 1 番 + `dora` 张宝牌；自摸再加门清自摸 1 番。
    * **不立直**：无役**荣和不了**，只剩自摸（门清自摸 1 番 + `dora`），和率还要
      打折——`cfg.no_riichi_tsumo = 0.35`（用户：「没有压制，场上威胁上升」）。

    两条路的和率都含 `p`，约掉之后就剩

        p × (V_riichi − 0.35 × V_plain) ≥ (1 − p) × bar_cost × bias

    所以 `gain = V_riichi − 0.35 × V_plain`，形式和 `_worth_detail` 那一支一样。

    `V_plain` **不加 `extra_han`**——里宝要立直才能翻。

    实测（子家、30 符、`extra_han = 0.70`、`tsumo_share = 0.4733`）：无役 0 宝
    `gain ≈ 1,808`（平场 `p* ≈ 35.6%`，窄听会被拦下）、无役 3 宝 `gain ≈ 7,454`
    （`p* ≈ 11.8%`，几乎无条件立直）。原来那一刀切把这两头抹平了。
    """
    d = dora if dora > 0 else 0
    #: 立直后荣和：1 番（立直）+ d 张宝牌，再加 `extra_han` 的里宝 / 一发期望。
    v_ron = _points_at(1.0 + d + cfg.extra_han, fu, is_oya)
    #: 立直后自摸：比荣和多 1 番（门清自摸）。
    v_tsumo = _points_at(2.0 + d + cfg.extra_han, fu_t, is_oya, is_tsumo=True)
    if cfg.tsumo_share > 0.0:
        v_riichi = (1.0 - cfg.tsumo_share) * v_ron + cfg.tsumo_share * v_tsumo
    else:
        v_riichi = v_ron
    #: 不立直只能自摸：1 番（门清自摸）+ d 张宝牌，**没有里宝**。
    v_plain = _points_at(1.0 + d, fu_t, is_oya, is_tsumo=True)
    return int(round(v_riichi - cfg.no_riichi_tsumo * v_plain))


def _worth_detail(state, han: int, fu: int, weighted: float,
                  cfg: RiichiConfig, bias: float = 1.0,
                  dora: int = 0) -> tuple[bool, float, int]:
    """`_worth_riichi` 的展开版：**多返回 `p` 和 `gain`**，给探针看。

    判据本身一个字没改——`_worth_riichi` 就是拿它的第一个元素。拆出来是因为
    「为什么两面听的立直率比张嵌张还低」（`开发记录.md` 0.9.43）这个问题，光看
    「过了/没过」答不了，得看 `p` 和 `gain` 各是多少。`gain` 由暗听番数决定，
    低番的两面听要求 `p` 更高——那个假设要靠这两个数验。

    `bias` 折的是立直棒那 1000 点的机会成本：`bias < 1` 等于「这 1000 点没那么
    心疼」，判据更容易过。场况用它表达「激进度越高越该立直」（`act` 传
    ``1 / plan.points``）；默认 1.0 就是原来的判据，一字不动。

    **`han <= 0`（无役）不再是无条件立直**（2026-12-10，用户要求删掉硬编码的
    「无役铁立」）。无役不立直就荣和不了，只剩自摸（门清自摸 1 番），而那条
    和率还要打折——用户定的 `cfg.no_riichi_tsumo = 0.35`（「没有压制，场上威胁
    上升」）。所以这里比的是**立直 / 不立直两条路各自的期望**，`dora` 是手里的
    宝牌张数（无役手牌的打点全靠它）。
    """
    me = getattr(state, "me", 0) or 0
    is_oya = me == getattr(state, "oya", -1)
    fu = fu if fu and fu > 0 else 30
    #: 自摸符 ≈ 荣和符 − 10：靠的是**「门清荣和 10 符 ↔ 门清自摸 1 番」**这条等价
    #: （用户 2026-12-09 23:5x 指出）——荣和那 10 符在自摸时不存在，换成的是 1 番。
    #: 30 → 20（平和自摸本来就是 20）、40 → 30；七对子固定 25，不参与这个换算。
    #: 精确值要从「其他符」反推（40 符可能来自 F=8 也可能 F=10，前者自摸 30、
    #: 后者 40），而 `fu_open` 已经切上过、推不回去，所以取 −10 的近似：F 是
    #: 2/4/6/8 时都对，只有 F 正好是 10 的倍数时偏小。
    fu_t = 25 if fu == 25 else max(20, fu - 10)

    if han <= 0:
        gain = _gain_no_yaku(fu, fu_t, cfg, dora, is_oya)
    else:
        #: `+1` 是立直番，`extra_han` 是里宝 + 一发（口径见 `RiichiConfig.extra_han`）。
        gain_ron = int(round(_points_at(han + 1.0 + cfg.extra_han, fu, is_oya)
                             - _points_at(han, fu, is_oya)))
        if cfg.tsumo_share > 0.0:
            #: 自摸那支两边都比荣和高 1 番（门清自摸），差值仍是 +1 番 + `extra_han`，
            #: 但基准被推高一档，而点数表不是线性的。
            gain_tsumo = int(round(
                _points_at(han + 2.0 + cfg.extra_han, fu_t, is_oya, is_tsumo=True)
                - _points_at(han + 1.0, fu_t, is_oya, is_tsumo=True)))
            gain = int(round((1.0 - cfg.tsumo_share) * gain_ron
                             + cfg.tsumo_share * gain_tsumo))
        else:
            gain = gain_ron
    if gain <= 0:
        return False, 0.0, gain
    #: **2026-12-09 21:34 起 `eff` 就是加权和本身**，不取整、不除 `middle_weight`。
    #: 下限 `EFF_FLOOR = 0.01` 只为一件事：避开 `winrate.prob()` 的 `eff <= 0`
    #: 哨兵（0 表示「不知道，不修正」，会让最窄的听牌拿到未打折的标准和率）。
    #:
    #: 21:06 那次 `max(1, int(round(...)))` 已经撤掉。取整把 `0.11` / `1.00` /
    #: `1.48` 三档全塌成 `eff = 1`，而 `EFF_RATIO_CAP` 下限 0.45 又把它们夹成
    #: 同一个倍数——两处叠起来，`tile_weight` 那套权重完全没有分辨率。现在都放开了。
    eff = max(EFF_FLOOR, weighted)
    p = winrate.prob(0, eff, getattr(state, "turn", 0))
    right = (1.0 - p) * cfg.bar_cost * bias
    if cfg.potential_gain > 0.0:
        #: 「拒听找打点」的期权：`_potential_value` 返回「不立 − 立直」的局收支差
        #: （负 = 拒听更差）。加到 `right` 上：负值让门槛变低、更该立直。
        #:
        #: **2026-12-12 21:5x `potential_clamp` 转默认 True（0.9.217）**：只取正值。
        #: 见 `RiichiConfig.potential_clamp` —— 这张表是**全局结局差**（量级
        #: 1,000~3,500 点），而它要修正的 `(1−p) × bar_cost` 只有 500~650 点，
        #: 负值直接把 `right` 压成负数：无役点 100%、1 番 89.6%、2 番 91.4%
        #: 无条件放行，判据等于不存在（bot 立直率 29.9% 对人类的 16.7%）。
        _pd = _potential_value(state, han, fu, getattr(state, "turn", 0))
        if not cfg.potential_clamp or _pd > 0.0:
            right += cfg.potential_gain * _pd
    if cfg.threat_cost > 0.0:
        #: **对手威胁成本（2026-12-11 接线）**：场况危险度越高，立直门槛越高。
        #: 危险度那 0~1 的刻度见 `_stress`（单家立直 0.85）。全量语料实测
        #: 「立直 − 不立」的局收支差随威胁从 +1,298 收到 +766，约 450；
        #: 危险度 0.85 时 `threat_cost = 530` 正好补上这个量；默认取 850
        #: （定值过程见 `threat_cost` 字段的注释）。
        right += cfg.threat_cost * _stress(state)
    return p * gain >= right, p, gain


def _worth_riichi(state, han: int, fu: int, weighted: float,
                  cfg: RiichiConfig, bias: float = 1.0,
                  dora: int = 0) -> bool:
    """立直这根棒子值不值：`p × Δ点数 ≥ (1 − p) × 1000`。

    `weighted` 是加权枚数（已扣振听），**直接**当「等效中张枚数」喂给
    `winrate.prob`——那张表的有效牌是物理剩余枚数，加权和用来近似「等效张数」。
    2026-12-09 21:34 起不取整、也不除任何分母（取整会把 0.11 / 1.00 / 1.48
    三档塌成同一个 1）。

    **无役不再无条件立**（2026-12-10）：`han <= 0` 走 `_gain_no_yaku`，比的是
    「立直」和「不立直只能自摸」两条路的期望，`dora` 是手里的宝牌张数。

    `gain <= 0` 早退：`p × 0 >= right` 恒假，不立。`extra_han = 0` 时 6 番起落
    这一档（跳满 +1 番不涨点）；**`extra_han = 0.70` 之后 6 番手也有 `gain`**
    （`_points_at(7.7 番)` 从满贯・跳满的边界插到 14,800），于是不再自动拒。
    2026-12-10 删掉 `skip_han` / `skip_fu` 之后，6 番手和 3 番 50 符手都真的
    按 EV 判：平场临界分别是 `p* = 22.9%` 和 `31.6%`。

    **2026-12-09 21:2x 起这是唯一的窄听闸**（`skip_max_tiles` 已删）。
    """
    return _worth_detail(state, han, fu, weighted, cfg, bias, dora)[0]


def verdict(state, tile: int, han_open: int, fu_open: int = 0,
            bias: float = 1.0, dora: int = 0) -> dict:
    """`should_riichi` 的**结构化版本**：判据走一遍，返回被哪一条拒、以及关键量。

    返回 `{ok, reason, han, fu, total, eff, p, gain}`，`reason` 取值：

        ok              通过
        disabled        这一层关着
        no_waits        算不出待牌（兜底：原逻辑这里直接放行）
        worth           最后一条：`p × gain < (1−p) × bar_cost`

    原来还有 `skip_han`（暗听 6 番以上）和 `skip_fu`（3 番 50 符）两支，**2026-12-10
    都删了**：EV 判据的 `gain` 按点数差算，那两种手牌自己就会被拒（或该被放行），
    不需要独立的番数 / 符数阈值。理由见 `RiichiConfig.skip_han` / `skip_fu`。

    **判据一个字没改**——`should_riichi` 现在就是 `verdict(...)["ok"]`。
    之所以要有这个函数：光看「立没立」分不出「两面听为什么立得比嵌张还少」，
    得看 `p`（和率）和 `gain`（+1 番的增量）各是多少。探针
    `tools/check/probe_riichi_gate.py` 靠它按形状统计拒绝原因。
    """
    cfg = RIICHI_DEFAULT
    out = {"ok": True, "reason": "ok", "han": han_open, "fu": fu_open,
           "total": None, "eff": None, "p": None, "gain": None}
    if not cfg.enabled:
        out.update(ok=True, reason="disabled")
        return out

    # 一、（已删）暗听 6 番以上不立。2026-12-10 由 EV 判据接管：6→7 番在跳满
    # 区间内 `gain` 恒 0，第 4 道自己就拒；7 番以上本该立，原来被一刀切拦掉了。

    # 二、（已删）3 番 50 符不立。2026-12-10 由 EV 判据接管——见
    # `RiichiConfig.skip_fu`：`extra_han = 0.70` 之后自摸那条也涨了。

    # 三、量加权有效牌——**只用来估 `eff`，不再做拦截**（2026-12-09 21:2x 废弃
    # `skip_max_tiles`）。窄听该不该立交给第 4 道按概率算。
    counts = state.my_counts()
    counts[tile] -= 1
    waits = winning_tiles(counts, state.need)
    if not waits:
        out.update(reason="no_waits")
        return out
    total = sum(remaining_tiles(state, counts, waits, cfg).values())
    # 振听：固定扣分，不按张数折。理由见 `RiichiConfig.furiten_penalty`。
    if is_furiten(state, waits):
        total -= cfg.furiten_penalty
    out["total"] = total
    #: 和 `_worth_detail` 里那个数保持一致（`max(EFF_FLOOR, ...)`、不取整）——
    #: 诊断值要报判据实际用到的那个 `eff`，不然探针分桶会和真实判据错位。
    out["eff"] = max(EFF_FLOOR, total)

    # 四、够宽了，再问「立了赚不赚」——这一道是 winrate 接进来的。
    _wcfg = winrate.current()
    if cfg.use_winrate and _wcfg.enabled and _wcfg.riichi_ev:
        ok, p, gain = _worth_detail(state, han_open, fu_open, total, cfg, bias,
                                    dora)
        out.update(p=p, gain=gain)
        if not ok:
            out.update(ok=False, reason="worth")
    return out


def should_riichi(state, tile: int, han_open: int, fu_open: int = 0,
                  bias: float = 1.0, dora: int = 0) -> bool:
    """这一手该不该宣言立直。

    `han_open` / `fu_open` 是**暗听**下这些听牌里点数最高那一手的番和符
    （由 `act` 算好传进来——这里不能自己 import `act`，会循环）。无役传 0。

    `dora` 是手里（含暗杠）的宝牌张数。只在 `han_open <= 0`（无役）时用得上——
    无役能不能和全看宝牌，`act` 从 `_dora_count` 算好了传进来。

    `enabled=False` 时直接返回 True：和没接这一层完全一样。

    `bias < 1` 表示「立直棒那 1000 点没那么心疼」，判据更容易过——场况用它
    表达「激进度越高越爱立直」。默认 1.0 = 原判据。

    **判据本体在 `verdict()` 里**，这里只取结论——想知道「被哪一条拒」用那个。
    """
    return verdict(state, tile, han_open, fu_open, bias, dora)["ok"]
