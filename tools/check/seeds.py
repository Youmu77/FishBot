"""共用的牌谱种子。

## 步长必须大于 25

连续取 `base + i`（i = 0,1,2…）时相邻种子的牌山高度相关，样本不独立。
实测症状：同一档 `off` 策略、同一批连续种子，**前 150 场顺位 2.33、
后 150 场 2.01**——两半样本差 0.32，比任何一层模块的效果都大。
2026-12-09 之前所有用连续种子做的 150 场对比，结论都不可信。

**为什么是 25**：`riichienv` 的牌山等价于 `wall_from(seed + 第几个 start_kyoku)`
——`seed=k` 的第 i 局和 `seed=k+i` 的第 0 局**是同一份牌山**。一个半庄最多约
25 局，所以步长 > 25 才能保证两个种子的牌山区间不重叠。反过来，`base + i` 连开
几场时，`seed k` 的东一~南四和 `seed k` 自身后面几局会互相重排，样本高度相关。

取 37：大于 25，是质数，不会和座位数 4、局数之类的周期撞上。

## 种子池是 u64 全宽（2026-12-11 复测）

`RiichiEnv(seed=…)` 的有效范围是 **0 ~ 2^64-1**：`+2^8 … +2^53` 的牌山全部不同
（高位真实参与，没有被截断成 u32），`2^63` 有效，`2^64-1` 也有效，`2^64` 抛
`OverflowError: int too big to convert`。

**`seed=0` 是有效种子，不是「没给种子」**：两次 `RiichiEnv(seed=0)` 的起手牌完全
一致，而 `seed=None` 两次不同（走系统熵）。所以 0 不需要在代码里被特殊对待，也
不用避开它。

## 等步长的步长必须是质数（2026-12-11 用户定）

等步长的默认步长在 **1,000 ~ 999,999 之间随机取一个质数**（`random_seeds`）。三条
理由：

* **不与周期撞**：座位数 4、`--group` 的 4 / 24、半庄局数 ~25——质数步长与它们
  全部互质，`base + step×i` 不会周期性地落在同一组座位上；
* **够大**：下界 1,000 远大于「牌山区间不重叠」的硬下限 26（`SEED_STRIDE`），
  相邻种子的牌山不可能重叠；
* **随机**：每次实验换一批（上一节），步长本身也换，等步长抽样的系统性风险
  比固定步长小一层。

`-r`（`spread_seeds`）**没有**质数要求：它的间距本身随机，只保证 ≥26。

牌山空间比种子池大得多（136 张牌不可区分排列 `136!/(4!)^34 ≈ 10^185.6`，约去
手牌/王牌内部顺序后 10^135.5），所以 2^64 个种子只覆盖其中一片——对测试没有影响：
100 万场撞牌山的概率 2.7e-8，10 亿场才 2.7%。

## 不同实验组要换种子池（2026-12-10，用户）

同一个 `base` 做完所有 A/B，等于在**同一份验证集上反复调参**：所有结论共享同一批
牌山的特性，分不清「这个改法真的好」和「这批牌山偏好这个改法」。

所以**每次实验前重新随机挑一批**，不要手工编号、也不要沿用上一次的。随机的方式
是「足够大的种子序号 + 足够大的步长」：`random_seeds()` 在大范围内抽 `base` 和
`step`，两者都记进输出，事后能原样复现。

**影响的边界**：同一轮 A/B 内部（base vs test）是同批种子配对的，换池不影响那一轮
的结论；受影响的是**跨轮比较**——换池之后不能拿「顺位 2.47」和上一轮的「2.47」
当同一个数看。

**例外**：`simple.py 150` 只在人工参考时固定 9700/37，不适用本规则。同理，任何
**需要把变量控制到种子层**的实验（跨轮逐场配对）也走固定池，那种实验两边要的是
同一批牌山。

**但「固定种子 = 逐位可复现」从 0.9.219 起不成立**：线上每半庄随机 `speed_weight`
1.35~1.80，同一批种子、同一配置跑两遍数字也不同。再叠上 `Weights.shanten=2.0`——
它是打牌层权重、六个模块关不掉，0.9.223 从硬筛改成可交易分数后 off 档流局率
16.8%→55.3%（0.9.228 实测）。**日常验收只看 `run_tests.py` + 四档 40 半庄冒烟，
不比数字**（0.9.229）。

历史实验用的池记在 `开发记录.md` 里（原 `测试日志.md` 已删；工具输出都打了
「种子 xxxxx+yyk」这种标记）。`post_meld_feat`、`potential_pts_per_point`、
`potential_up_scale` 三轮 600 场 A/B 用的都是 9700/37 —— 那正是这条规则要避免的，
换池从下一轮开始。

## 两种抽法：等步长（默认）和随机间距（`-r`）

**等步长** `base + step×i` 是**系统抽样**：所有样本共享同一个周期。它的风险是
——如果种子空间有任何结构（生成器内部取模、PRNG 低比特模式），固定步长会
系统性地只采到某些区域，而且**偏差不会随样本量增大而稀释**。

**随机间距**（`spread_seeds`）每两个种子之间的距离本身也是随机的，只保证
≥ 26（牌山区间不重叠的硬下限）。它不是系统抽样，没有那个风险。

两种都必须保留：

* 等步长复现成本低（记 `base` + `step` 两个数字），历史实验全是它；
* 随机间距没有那个隐患，新实验优先用它。

**命名约定**：实验标签加后缀 `-r` 表示随机间距，不加就是等步长。例如
`quad2x2-1000-group4-r`。两边不可直接比——种子池不同。

## 用法

    from seeds import seeds, random_seeds, spread_seeds

    for seed in seeds(300):              # 固定池：9700, 9737, 9774, …
        ...

    seeds_, base, step = random_seeds(600)   # 等步长，每次实验换一批
    print(f"种子 {base}+{step}k")            # 记下来，否则不能复现

    seeds_, master = spread_seeds(1000)      # 随机间距
    print(f"种子 master={master}")           # 同样必须记
"""
from __future__ import annotations

import random

SEED_BASE = 9700
SEED_STEP = 37

#: `random_seeds` 的取值范围。**base 下界要大到和固定池、历史实验都错开**；
#: step 下界远大于 26（牌山区间不重叠的下限），上界 999,999 是用户 2026-12-11
#: 定的范围——`8000 × step` 也只有 8e9，加 base 1e15 离 2^64 还很远。
#: 种子池是 u64 全宽（0 ~ 2^64-1），`RiichiEnv` 只在 `2^64` 抛 `OverflowError`。
RANDOM_BASE_LO = 10 ** 9
RANDOM_BASE_HI = 10 ** 15
RANDOM_STEP_LO = 1_000
RANDOM_STEP_HI = 999_999


def _is_prime(x: int) -> bool:
    """试除到平方根。`RANDOM_STEP_HI` 只有 1e6，最多除 168 个质数，够快。"""
    if x < 2:
        return False
    if x % 2 == 0:
        return x == 2
    d = 3
    while d * d <= x:
        if x % d == 0:
            return False
        d += 2
    return True


def _rand_prime(r: random.Random, lo: int, hi: int) -> int:
    """在 `[lo, hi]` 里随机取一个质数。密度约 1/ln(1e6) ≈ 1/14，平均试 14 次。"""
    lo, hi = max(3, int(lo)), int(hi)
    if lo > hi:
        raise ValueError(f"质数区间是空的：{lo} > {hi}")
    while True:
        x = r.randrange(lo, hi + 1)
        if _is_prime(x):
            return x

#: `spread_seeds` 的间距范围。下界是 26 —— 25 是「牌山区间不重叠」的硬下限
#: （一个半庄最多约 25 局），多给 1 是留余量；低于它样本就相关了。
#: 上界给出「有时密、有时疏」的自由度，不是必须这么大。
SPREAD_GAP_LO = 26
SPREAD_GAP_HI = 200_000


def seeds(n: int, base: int = SEED_BASE, step: int = SEED_STEP) -> list[int]:
    """`n` 个互相独立的种子。`step` 必须大于 25，别传更小的。"""
    return [base + step * i for i in range(n)]


def random_seeds(n: int, *, rng: random.Random | None = None
                 ) -> tuple[list[int], int, int]:
    """每次实验前重新随机挑一批种子。返回 `(种子, base, step)`。

    **`base` / `step` 必须一起打出来记下**——它们是复现的唯一依据，丢了就再也
    拿不到同一批牌山。

    `step` 是 **1,000~999,999 之间的随机质数**（用户 2026-12-11 定，理由见上一节），
    不是任意整数；`base` 在 `RANDOM_BASE_LO~HI` 之间，避开固定池和历史实验。

    `rng` 可以传一个固定种子的 `Random` 做测试；不传就用系统熵。
    """
    r = rng or random.Random()
    base = r.randrange(RANDOM_BASE_LO, RANDOM_BASE_HI)
    step = _rand_prime(r, RANDOM_STEP_LO, RANDOM_STEP_HI)
    return seeds(n, base=base, step=step), base, step


def spread_seeds(n: int, *, master: int | None = None,
                 rng: random.Random | None = None,
                 gap_lo: int = SPREAD_GAP_LO,
                 gap_hi: int = SPREAD_GAP_HI) -> tuple[list[int], int]:
    """随机间距的一批种子。返回 `(种子, master)`。

    和 `random_seeds` 的区别：那个是**等步长**（系统抽样，所有样本共享一个
    周期），这个**每两个种子之间的距离本身也是随机的**，只保证 ≥ `gap_lo`。

    为什么要它：等步长抽样如果碰上种子空间的结构（生成器内部取模、PRNG 低比特
    模式），会系统性地只采到某些区域，而且偏差**不会随样本量增大而稀释**——
    换池能缓解，但换池用的还是等步长。随机间距从根上避开这件事。

    `master` 是内部 RNG 的种子，**传回来就能原样复现整批**：

        s1, m = spread_seeds(1000)
        s2, _ = spread_seeds(1000, master=m)      # s2 == s1

    这是随机模式在可复现性上对应「等步长记 base+step」的东西，日志里必须打。

    `gap_lo` 传小于 26 会被夹到 26——25 是「牌山区间不重叠」的硬下限
    （`wall_from(seed + 局号)`，一个半庄最多约 25 局），再小样本就相关了。
    """
    if master is None:
        master = (rng or random.Random()).randrange(2 ** 63)
    rr = random.Random(master)
    lo = max(26, int(gap_lo))
    hi = max(lo + 1, int(gap_hi))
    cur = rr.randrange(RANDOM_BASE_LO, RANDOM_BASE_HI)
    out = [cur]
    for _ in range(n - 1):
        cur += rr.randrange(lo, hi)
        out.append(cur)
    return out, master
