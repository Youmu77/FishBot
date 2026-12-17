"""副露判断：默认不表态，防守时默认拒鸣，三条例外能翻案。

    python tests/test_meld.py
"""

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot import meld
from mjbot.meld import (MELD_DEFAULT, MeldConfig, MeldContext, MeldValue,
                        estimate, route_cost, should_meld,
                        safety_gain, speed_gain, tenkei_gain, yaku_points)

ok = 0
fail = 0


def check(label, got, want):
    global ok, fail
    _fb = fail
    if got == want:
        ok += 1
        print(f"  ok   {label}")
    else:
        fail += 1
        print(f"  FAIL {label}\n         得到 {got!r}\n         期望 {want!r}")
    if fail > _fb and "pytest" in sys.modules:
        raise AssertionError(label)


# ── 一、默认什么都不做 ──────────────────────────────────────────


def test_default_silent():
    print("\n【默认不表态】")
    v = MeldValue(d_speed=10, d_points=0, d_safety=-5)
    # 2026-12-08 夜起默认是**开着**的，所以「关着」要显式传
    d = should_meld(v, MeldContext(), MeldConfig(enabled=False))
    # None 不是「不鸣」，是「这里不管」——调用方该走原来的逻辑
    check("关着时不表态", d.take, None)
    check("关着时值也是 0", d.score, 0.0)
    check("默认是开着的", MELD_DEFAULT.enabled, True)
    #: **`MeldWeights` 2026-12-09 02:30 删了**——它和 `MeldConfig` 的
    #: `speed_weight` / `points_weight` / `safety_weight` 是同一个概念的两套定义，
    #: 而真正参与计算的是后者（`meld.py` 里算 V 的那三行）。前者没有任何消费者，
    #: 只有这条测试在测它的默认值。现在直接测活的那些字段。
    #: **2026-12-10 03:1x：`points_weight` 从 1.0 改 2.0**（局收支归一的区间内，
    #: 见 `开发记录.md` 0.9.101 / 0.9.100），speed / safety 不变。
    #: 2026-12-16：`points_weight` 默认 2.0 → 2.4（G1/G2 粗扫，用户拍板）。
    #: 2026-12-16 19:39：`speed_weight` 默认 1.0 → 1.6（16 档扫参 #6~#15 不显著，
    #: 取 1.6 为轴；线上每半庄 N(1.6, 0.15) 削平到 [1.3, 1.9]）。
    check("默认权重 speed=1.6 / points=2.4 / safety=1",
          (MeldConfig().speed_weight, MeldConfig().points_weight,
           MeldConfig().safety_weight),
          (1.6, 2.4, 1.0))
    #: v1.1.1 默认自 b6a9aa8 起就是 1.0；2026-12-17 用户定按牌理保留，不许回退。
    check("默认 danger 乘听牌概率（scale=1.0）",
          MeldConfig().danger_tenpai_scale, 1.0)


# ── 二、防守时默认拒鸣 ──────────────────────────────────────────


def test_defence_is_soft():
    """防守是「贵」，不是「不许」——赚得够多照样鸣。"""
    print("\n【防守是软惩罚，不是硬闸】")
    # 门槛显式设 0：这一小节锁的是**等号语义**（V 恰好等于门槛算过），
    # 不是锁默认门槛值——默认已按副露数分档（见 `MeldConfig.meld_threshold_by_count`）。
    #: 门槛显式设 0：四格都写 0（旧的标量 `meld_threshold` 2026-12-16 已删）。
    #: `speed_weight=1.0` 显式锁定：本节算的是「压线等号 / 防守扣分」的刻度，
    #: 与速度默认值无关（2026-12-16 默认已 1.0→1.6），不锁定会被 1.6 倍拉跑。
    cfg = MeldConfig(enabled=True, meld_threshold_by_count=(0.0,) * 4,
                     speed_weight=1.0)   # defend_penalty 0.55
    #: `route_cost = by_count[0] = 1.86`（门清那一格：1.83 的来历是 `2.0 × 1.35 × 0.678`，
    #: 后两个因子分别是旧的 `route_cost_han_weight` 和旧 `open_han` 项的均值折扣，
    #: 2026-12-11 都并进来了；2026-12-16 按 G1/G2 粗扫微移 1.83 → 1.86）。
    #: `lost_han` 不传就是 0，所以这里拿到的就是
    #: 1.86 的裸值——和真实对局里门清手牌副露候选的代价一致。
    ctx = MeldContext(n_melds=0, turn=0)      # route_cost = 1.86

    # 边缘的一碰：进攻时正好压线，防守时不鸣
    #: `d_speed` 取 1.86 是为了让 V 正好落在 0——**不是在怀疑这个值**，是要构造
    #: 等号来验「门槛是 ≥ 不是 >」。1.86 就是 `route_cost_by_count[0]`。
    small = MeldValue(d_speed=1.86, d_points=0, d_safety=0)   # V = 1.86 − 1.86 = 0
    check("进攻时压线也鸣（门槛是 ≥）",
          should_meld(small, ctx, cfg, level=0.0).take, True)
    check("防守时同一个碰就不鸣（0 − 0.55 < 0）",
          should_meld(small, ctx, cfg, level=1.0).take, False)

    # 但赚得够大，防守时照样鸣——这就是「软」的意义
    big = MeldValue(d_speed=3, d_points=8000, d_safety=-1)   # 3+19.2−1−1.86−0.55 = 18.79
    d = should_meld(big, ctx, cfg, level=1.0)
    check("吃 dora 提打点，防守时也鸣", d.take, True)
    check("理由里写明防守惩罚", any("防守惩罚" in r for r in d.reasons), True)

    # 惩罚随档位连续变化，不是开关
    #: `points_weight` 2026-12-10 改 2.0，2026-12-16 又改 2.4，所以现在 2000 点算 4.8 分。
    #: 门清那一格 2026-12-16 是 1.86（2026-12-11 起曾是 1.83），
    #: 所以 V = 4+4.8−1.86 = 6.94。1.86 不是整数，
    #: 三档都走 `round`（早先 2.7 时档位 0 那档能精确比，现在不行了）。
    mid = MeldValue(d_speed=4, d_points=2000, d_safety=0)     # 4+4.8−1.86 = 6.94
    check("档位 0 时 V=6.94",
          round(should_meld(mid, ctx, cfg, level=0.0).score, 6), 6.94)
    check("档位 0.5 扣 0.275 → 6.665",
          round(should_meld(mid, ctx, cfg, level=0.5).score, 6), 6.665)
    check("档位 1.0 扣 0.55 → 6.39",
          round(should_meld(mid, ctx, cfg, level=1.0).score, 6), 6.39)
    check("压完还是赚，那就鸣",
          should_meld(mid, ctx, cfg, level=1.0).take, True)

    # 惩罚和门槛都能调
    heavy = MeldConfig(enabled=True, defend_penalty=10.0, speed_weight=1.0)
    check("惩罚调大就压住了",
          should_meld(mid, ctx, heavy, level=1.0).take, False)
    gate = MeldConfig(enabled=True, meld_threshold_by_count=(7.0,) * 4,
                      speed_weight=1.0)
    check("门槛抬高就要求更多",
          should_meld(mid, ctx, gate, level=0.0).take, False)
    check("门槛 0 时同一手就鸣",
          should_meld(mid, ctx, cfg, level=0.0).take, True)


# ── 三、三条破坏对手的例外 ──────────────────────────────────────


def test_triggers():
    print("\n【三条例外能翻案】")
    # 这组只测「例外通道」，把防守惩罚关掉，免得 −3 把 3 分的例外抵掉。
    #
    # **门槛显式传 0.2，不跟默认值走。** 这里锁的是「例外通道存在」这个语义
    # ——V 为 −2、例外给 3，净 1.0 该翻正。默认门槛 2026-12-08 抬到了 1.35
    # （配重排后的 `SPEED_BY_SHANTEN`），净 1.0 在那个尺度下不够，但那是
    # **量级**的事，不是「例外还在不在」的事。混在一起测，以后每次调门槛
    # 这几条都要跟着红一次。
    cfg = MeldConfig(enabled=True,
                     meld_threshold_by_count=(0.2,) * 4,
                     defend_penalty=0.0,
                     ippatsu_break_bonus=3.0,
                     steal_last_bonus=3.0,
                     late_tenpai_bonus=3.0,
                     late_tenpai_tiles=12,
                     late_tenpai_safe_min=2)
    v = MeldValue()          # 分量全 0 → V = −route_cost = −2.0

    check("什么理由都没有 → 拒",
          should_meld(v, MeldContext(), cfg, level=1.0).take, False)

    # ① 破一发：完整一发窗口（2026-12-16）——不只是宣言牌那一张
    d = should_meld(v, MeldContext(ippatsu_window=True), cfg, level=1.0)
    check("一发巡内 → 鸣", d.take, True)
    check("理由里有「破一发」", any("破一发" in r for r in d.reasons), True)

    # ② 错海底：剩 ≤8 且（若不鸣）海底归立直家
    d = should_meld(v, MeldContext(tiles_left=8, haitei_riichi=True),
                    cfg, level=1.0)
    check("剩 8 张且海底归立直家 → 鸣", d.take, True)
    check("理由里有「海底」", any("海底" in r for r in d.reasons), True)
    check("海底不归立直家不算",
          should_meld(v, MeldContext(tiles_left=8, haitei_riichi=False),
                      cfg, level=1.0).take, False)
    check("剩 9 张不算（> steal_last_tiles 默认 8）",
          should_meld(v, MeldContext(tiles_left=9, haitei_riichi=True),
                      cfg, level=1.0).take, False)
    check("默认 steal_last_tiles=8", MeldConfig().steal_last_tiles, 8)
    # 海底归属按 `(discarder + tiles_left) % 4` 判（2026-12-16 用户口径）
    from types import SimpleNamespace
    from mjbot.act import _haitei_to_riichi
    st_h = SimpleNamespace(n_tsumo=62, riichi=[False, False, True, False])
    check("剩余 8 张：出牌者 2 打完，第 8 摸（海底）仍是座位 2 → 归立直家",
          _haitei_to_riichi(st_h, 2), True)
    check("同一局面换出牌者 1：海底归座位 1（未立直）",
          _haitei_to_riichi(st_h, 1), False)
    check("没有打牌者（自摸）不算错海底",
          _haitei_to_riichi(st_h, -1), False)

    # ③ 形听：余牌够近、鸣后听牌、安全容量 ≥ 门槛
    d = should_meld(v, MeldContext(tiles_left=10, gives_tenpai=True,
                                   n_safe_after=3.0), cfg, level=1.0)
    check("形听 → 鸣", d.take, True)
    check("安全容量不够就不给形听",
          should_meld(v, MeldContext(tiles_left=10, gives_tenpai=True,
                                     n_safe_after=1.0), cfg, level=1.0).take, False)
    check("太早不算形听",
          should_meld(v, MeldContext(tiles_left=40, gives_tenpai=True,
                                     n_safe_after=3.0), cfg, level=1.0).take, False)
    check("不听牌也不算",
          should_meld(v, MeldContext(tiles_left=10, gives_tenpai=False,
                                     n_safe_after=3.0), cfg, level=1.0).take, False)

    # 杠不吃这三条（route_free=True）：条件全满足也不加分
    check("自摸杠不吃三条例外",
          should_meld(MeldValue(),
                      MeldContext(ippatsu_window=True, tiles_left=1,
                                  haitei_riichi=True, gives_tenpai=True,
                                  n_safe_after=5.0, route_free=True),
                      cfg, level=1.0).take, False)

    # 三条都关掉 → 只剩 V(鸣)，没有额外加分
    off = MeldConfig(enabled=True, defend_penalty=0.0)
    d = should_meld(MeldValue(),
                    MeldContext(ippatsu_window=True, tiles_left=1,
                                haitei_riichi=True,
                                gives_tenpai=True, n_safe_after=5.0),
                    off, level=1.0)
    check("三条通道都没开 → 拒", d.take, False)


# ── 四、V(鸣) 是加权和 ─────────────────────────────────────────


def test_value():
    print("\n【V(鸣) 是加权和】")
    #: `speed_weight=1.0` 显式锁定：本节验的是 V 的加权和（5 − 1 − 1.86 = 2.14），
    #: 与 speed_weight 默认值无关（2026-12-16 默认已 1.0→1.6）。
    cfg = MeldConfig(enabled=True, meld_threshold_by_count=(0.0,) * 4,
                     speed_weight=1.0)   # 只验加权和，门槛归零
    ctx = MeldContext(n_melds=0, turn=0)          # route_cost = 1.86

    # V = 5 + 0 + (−1) − 1.86 = 2.14（d_points=0，points_weight 不参与）
    d = should_meld(MeldValue(d_speed=5, d_points=0, d_safety=-1), ctx, cfg, level=0.0)
    check("正收益就鸣", d.take, True)
    check("值对得上", round(d.score, 6), 2.14)

    # 同一个碰，安全权重调大就变负——设计稿 5.4 说的「一个碰三个结论」
    cfg_safe = MeldConfig(enabled=True, safety_weight=10.0, speed_weight=1.0)
    d2 = should_meld(MeldValue(d_speed=5, d_points=0, d_safety=-1), ctx, cfg_safe, level=0.0)
    check("安全权重大了就不鸣", d2.take, False)

    # 分量全 0 → V = −route_cost，恒负，也就是安全降级成「不动牌」
    d3 = should_meld(estimate(), ctx, cfg, level=0.0)
    check("分量没实现时不乱动牌", d3.take, False)
    check("这条降级是负的", d3.score < 0, True)


# ── 五、route_cost 的形状 ──────────────────────────────────────


def test_route_cost():
    print("\n【route_cost：副露越多越便宜，进度 U 形】")
    cfg = MeldConfig(enabled=True)
    costs = [route_cost(n, 0, cfg) for n in range(5)]
    #: **第一格是 1.83。** 回归给的相对成本是 4.203 / 2.198 / 1.753 / 1.239，按
    #: 门清 = 2.0 缩。但门清**实际生效**的成本是 `2.0 × 1.35 × 0.678 = 1.83`：
    #: 1.35 来自旧的 `route_cost_han_weight`，0.678 是旧 `open_han` 项的均值折扣
    #: （那个系数归零前，`open_han` 在门清候选上几乎是常数 1.93）。2026-12-11
    #: 两个因子都并进第一格、各自归零：少两个共线参数，还少一次 `yaku_parts` DFS。
    #: 第二格以后是「已经放弃期权之后再鸣」的追加价，本来就没乘那两个因子，保持原值。
    #: 2026-12-16 按 G1/G2 粗扫（16,000 半庄/档）第一格微移：1.83 → 1.86，其余四格不动。
    check("五格表（回归重标；2026-12-16 第一格 1.83 → 1.86）",
          costs, [1.86, 1.05, 0.83, 0.59, 0.59])
    check("门清最贵", max(costs), 1.86)
    # 2026-12-08 按人类牌谱拟合的结论。原始鸣率是先升后降的（11.8% → 35.6% →
    # 28.9% → 12.5%），但那是向听分布的混杂；控制向听之后副露越多越愿意鸣。
    check("副露越多越便宜（拟合结论，不是先降后升）",
          costs[0] > costs[1] > costs[2] > costs[3], True)
    check("四副露沿用两副露（样本只有 0.3%）", costs[4], costs[3])

    # 巡目：数据说晚巡**略贵**，和设计稿原意相反（β(turn) = −0.027）。
    decay = MeldConfig(enabled=True, route_decay_per_turn=1.01)
    check("第 0 巡是原价", route_cost(0, 0, decay), 1.86)
    check("第 10 巡略贵", round(route_cost(0, 10, decay), 6),
          round(1.86 * 1.01 ** 10, 6))
    check("晚巡的门清期权更贵",
          route_cost(0, 20, decay) > route_cost(0, 0, decay), True)
    # 拟合出「晚巡略贵」（β = −0.027，每巡约 0.025 V 单位），但比刻度本身的不确定度
    # 还小，当误差/风格差异处理，出厂值取 1.0——巡目这一维彻底不参与。
    check("出厂值 1.0 = 完全不随巡目变化",
          route_cost(0, 18, cfg), route_cost(0, 0, cfg))

    # 越界索引要 clamp，不能炸
    check("负副露数当 0", route_cost(-1, 0, cfg), 1.86)
    check("超过 4 当 4", route_cost(9, 0, cfg), 0.59)

    # 有役才减免宝牌：÷ (1 + 0.17×dora)，无役时一分不减。
    check("有役 · 3 张宝牌 → ÷1.51",
          round(route_cost(0, 0, cfg, dora=3), 6), round(1.86 / 1.51, 6))
    check("无役 · 宝牌不减免（还是 1.86）",
          route_cost(0, 0, cfg, dora=3, has_yaku=False), 1.86)
    check("无役 · 没宝牌时两种一样",
          route_cost(0, 0, cfg, dora=0, has_yaku=False),
          route_cost(0, 0, cfg, dora=0, has_yaku=True))

    # ── 还剩几番的减免（2026-12-09 01:25 接的并入了默认，`开发记录.md` 0.9.50）──
    #: `open_han` 是「鸣掉之后还剩几番」，和宝牌同样作用在分母上：
    #: 「副露后照样有打点 → 放弃门清不心疼」。
    oh = MeldConfig(enabled=True, open_han_weight=0.23)
    _zero = MeldConfig(enabled=True, open_han_weight=0.0)
    check("open_han_weight=0 → 这一项完全不参与（现在默认就是这一档）",
          route_cost(0, 0, _zero, open_han=3.0), 1.86)
    check("剩 0 番时和没有这一项一样",
          route_cost(0, 0, oh, open_han=0.0), 1.86)
    check("剩 3 番 → ÷1.69",
          round(route_cost(0, 0, oh, open_han=3.0), 6), round(1.86 / 1.69, 6))
    check("剩得越多越便宜",
          route_cost(0, 0, oh, open_han=2.0) > route_cost(0, 0, oh, open_han=4.0),
          True)
    #: 和宝牌是两个独立因子，都乘在分母上——同一手牌剩 3 番、有 3 张宝牌时两个都减
    check("宝牌和剩番各减各的（÷1.51 再 ÷1.69）",
          round(route_cost(0, 0, oh, dora=3, open_han=3.0), 6),
          round(1.86 / 1.51 / 1.69, 6))
    check("副露数 2 的格子也按同一比例减",
          round(route_cost(2, 0, oh, open_han=3.0), 6), round(0.83 / 1.69, 6))
    #: **出厂值是 0**（2026-12-11 23:2x 归零）。`open_han` 在门清候选上几乎恒定
    #: （中位 1.93、`> 0` 占 100%），所以那一项只是恒定打折，均值 0.678 已并进
    #: `route_cost_by_count[0]`。800 种子 `1−0` 顺位 t +0.15、鸣牌率 0.333 vs
    #: 0.334——分不开，见 `开发记录.md` 0.9.165。
    check("出厂值确实进了默认（0 = 这一项关着）", MeldConfig().open_han_weight, 0.0)

    # ── 2026-12-11 23:1x：`lost_han` 这一维归零 ──
    #: 它曾经只管「门清乘 1.35 / 已副露乘 1」——`lost_han_shape=False` 时
    #: `act._meld_lost_han` 只返回 0/1，所以它和 `by_count[0]` **完全共线**，
    #: 两个数里只有乘积可识别。乘积已经并进第一格（2.0 × 1.35 = 2.7），
    #: 系数归零后默认配置**逐位等价**。下面四条把这件事钉住：
    check("出厂值：门清那一格 1.86（2026-12-16 由 1.83 微移），其余四格不动",
          MeldConfig().route_cost_by_count, (1.86, 1.05, 0.83, 0.59, 0.59))
    #: 1.83 = 2.7 × 0.678（40 局 / 5,240 个门清候选实测的 `1/(1+0.23×O)` 均值），
    #: 取两位是 1.8306 的舍入。**所以这一轮不是逐位等价，是「统计上分不开」**：
    #: 800 种子 `1−0` 顺位 t +0.15、奖励 t −0.30、鸣牌率 0.333 vs 0.334。
    check("第一格 1.83 的来历：2.7 × 0.678 取两位",
          round(2.7 * 0.678, 2), 1.83)
    check("出厂值：丢番系数归零（和 by_count[0] 共线，摘掉）",
          MeldConfig().route_cost_han_weight, 0.0)
    check("lost_han 传 1 和传 0 结果相同（这一维不再参与）",
          route_cost(0, 0, cfg, lost_han=1.0), route_cost(0, 0, cfg, lost_han=0.0))
    #: 等价换算的前提。IEEE754 下乘 2 的幂是精确运算，所以
    #: `2.0 × fl(1.35)` 恰好落在 `fl(2.7)` 上——不是「约等于」。
    check("等价换算的前提：2.0 × 1.35 在双精度下就是 2.7", 2.0 * 1.35, 2.7)

    # 判据那条路也要吃到：无役时 route_cost 不被宝牌减免，V 就低一截
    #
    # **`tenkei_bonus=0` 显式关掉。** 定型修正 2026-12-10 从 `d_speed` 搬进了
    # `should_meld`（`meld.tenkei_gain`），会按 `ctx.shanten_before` 往 V 上加一笔
    # 偏置。这几条验的是「`route_cost` 的宝牌减免有没有进判据」，必须把定型项
    # 隔离掉，否则断言的数值里混着 1.8×1.5 那笔。
    def _v_yaku(has_yaku):
        return should_meld(
            MeldValue(d_speed=1.0),
            MeldContext(n_melds=0, turn=0, shanten_before=2,
                        dora=3, has_yaku_after=has_yaku),
            MeldConfig(enabled=True, tenkei_bonus=0.0,
                       speed_weight=1.0)).score
    check("无役时 V 更低", _v_yaku(False) < _v_yaku(True), True)
    #: 门清那一格 1.86 × 进度 0.50 = 0.93；有役再 ÷1.51 → 0.615894
    check("有役时 V = 1.0 − 1.86×0.50/1.51",
          round(_v_yaku(True), 6), round(1.0 - 1.86 * 0.50 / 1.51, 6))
    check("无役时 V = 1.0 − 0.93 = 0.07", round(_v_yaku(False), 6), 0.07)

    # ── 进度因子：门清期权价不随手牌进度变 ──
    #: **2026-12-10 改了语义。** 原来这里是 U 形（听牌 ×1.96 最贵），依据是「人类
    #: 听牌时可鸣的机会只有 2.2% 会鸣」——但那是**行为倾向**，而且当时执行器根本不
    #: 判听牌鸣牌（`meld_when_tenpai=False`），那一格从没进过 V。按局收支（0.9.101），
    #: 路线成本收的是「门清期权价」，**不随当前向听变**；听牌鸣牌真正的代价是「和率
    #: 掉」，已由 `d_speed` 的负值表达。两处都收就是双罚，所以听牌对齐两向听的 0.50。
    check("不传 shanten 就不乘（老调用方行为不变）", route_cost(0, 0, cfg), 1.86)
    check("听牌（0 向听）→ ×0.50 = 0.93（与两向听同价）",
          round(route_cost(0, 0, cfg, shanten=0), 6), 0.93)
    check("一向听 → ×0.63 = 1.1718",
          round(route_cost(0, 0, cfg, shanten=1), 6), 1.1718)
    check("两向听 → ×0.50 = 0.93（最便宜）",
          round(route_cost(0, 0, cfg, shanten=2), 6), 0.93)
    check("三向听 → ×0.51 = 0.9486",
          round(route_cost(0, 0, cfg, shanten=3), 6), 0.9486)
    check("五向听 → ×0.86 = 1.5996",
          round(route_cost(0, 0, cfg, shanten=5), 6), 1.5996)
    check("听牌不比两向听贵（期权价不随向听变）",
          route_cost(0, 0, cfg, shanten=0) <= route_cost(0, 0, cfg, shanten=2), True)
    check("U 形只剩上端：两向听比五向听便宜",
          route_cost(0, 0, cfg, shanten=2) < route_cost(0, 0, cfg, shanten=5), True)
    check("听牌比五向听便宜", 
          route_cost(0, 0, cfg, shanten=0) < route_cost(0, 0, cfg, shanten=5), True)
    check("shanten 越界当最后一格",
          route_cost(0, 0, cfg, shanten=9), route_cost(0, 0, cfg, shanten=5))
    check("shanten 负数当 0（不会炸）",
          route_cost(0, 0, cfg, shanten=-1), route_cost(0, 0, cfg, shanten=0))

    # `MeldContext` 那条路也要吃到。同样把定型修正关掉，否则 V 里混着
    # `tenkei_by_shanten[shanten] × 1.8` 那一笔（见 `test_tenkei_gain`）。
    def _v(shanten):
        return should_meld(
            MeldValue(d_speed=1.0),
            MeldContext(n_melds=0, turn=0, shanten_before=shanten),
            MeldConfig(enabled=True, tenkei_bonus=0.0,
                       speed_weight=1.0)).score
    check("听牌时 V = 1.0 − 0.93 = 0.07", round(_v(0), 6), 0.07)
    check("五向听时 V = 1.0 − 1.5996 = −0.5996", round(_v(5), 6), -0.5996)
    check("ctx 里的进度真的传下去了", _v(0) != _v(5), True)


def test_tenkei_gain():
    """定型修正：按向听移动门槛，不是独立的速度维度。

    2026-12-10 从 `act._meld_value` 搬进 `meld.tenkei_gain`。搬家的硬要求是
    **逐位等价**，所以这里既验公式，也验「进 V 的那条路和搬家前一致」。
    """
    print("\n【定型修正：向听偏置，不是速度】")
    #: **显式关掉 `tenkei_winrate`**：这一段的断言验的是「bonus × 表 × decay × hold」
    #: 那条公式本身，不该被和率修正干扰。和率那一路单独验，见下面。
    #: `speed_weight=1.0` 显式锁定：本节验 `V = d_speed + B − route_cost` 的加法
    #: 结构（d_speed 照原刻度进 V），与 speed_weight 默认值无关（2026-12-16 已 1.6）。
    cfg = MeldConfig(enabled=True, tenkei_bonus=1.8, defend_penalty=0.0,
                     tenkei_winrate=False, speed_weight=1.0)
    tbl = cfg.tenkei_by_shanten

    # ── 公式：`bonus × 表[向听] × decay^turn` ──
    check("turn=0 时 decay 不起作用", round(tenkei_gain(2, 0, cfg), 6),
          round(1.8 * tbl[2], 6))
    check("每巡乘 0.77（2026-12-16 默认 0.85 → 0.77）",
          round(tenkei_gain(2, 2, cfg), 6),
          round(1.8 * tbl[2] * 0.77 ** 2, 6))
    check("远向听比近向听大", tenkei_gain(3, 0, cfg) > tenkei_gain(1, 0, cfg), True)
    check("越界当最后一格", tenkei_gain(9, 0, cfg), tenkei_gain(5, 0, cfg))
    check("负数当 0", tenkei_gain(-1, 0, cfg), tenkei_gain(0, 0, cfg))

    # ── 三条「不加」的路 ──
    #: `None` 那条最重要：手工构造的 `MeldContext()` 和老调用方都是它，返回 0
    #: 才能保证「搬家不改老行为」。
    check("shanten=None → 0（老调用方行为不变）", tenkei_gain(None, 0, cfg), 0.0)
    check("tenkei_bonus=0 → 0",
          tenkei_gain(2, 0, MeldConfig(enabled=True, tenkei_bonus=0.0)), 0.0)

    # ── 和率修正（`tenkei_winrate`，2026-12-11 22:2x 起默认开） ──
    #: 不乘的那版在 4 向听给 3.55 个 V 单位 = 3,550 点，而 4 向听和率只有约
    #: 10%——「期望多 3,550 点」要求和了时多值 35,000 点，不可能。乘上
    #: `winrate.prob(向听, eff=0, 巡目)` 之后它才是「期望点数」。
    from mjbot import winrate as _wr

    cfg_w = MeldConfig(enabled=True, tenkei_bonus=1.8, tenkei_winrate=True)
    for sh in (0, 1, 2, 4, 5):
        check(f"{sh} 向听：乘和率后 = 旧值 × prob()",
              round(tenkei_gain(sh, 0, cfg_w), 6),
              round(tenkei_gain(sh, 0, cfg) * _wr.prob(sh, 0.0, 0), 6))
    #: **梯度反向**：`tenkei_by_shanten` 本身是递增的（4 向听 / 听牌 = 2.5），
    #: 但 `prob` 在低向听大、高向听小（0.689 / 0.135），乘完变成 0.49。
    #: 这就是「第二三副露发生的那几个向听，相对收益被抬高」的来源。
    check("乘和率把向听梯度反向（4 向听 < 听牌）",
          tenkei_gain(4, 0, cfg_w) < tenkei_gain(0, 0, cfg_w), True)
    check("关掉时逐位退回旧值",
          tenkei_gain(4, 0, cfg), round(1.8 * tbl[4], 6))

    # ── 进 V：`V = d_speed + B − route_cost` ──
    v = MeldValue(d_speed=2.0)
    for sh in (0, 1, 2, 3, 5):
        ctx = MeldContext(n_melds=0, turn=0, shanten_before=sh)
        want = 2.0 + tenkei_gain(sh, 0, cfg) - route_cost(0, 0, cfg, shanten=sh)
        check(f"{sh} 向听：B 进 V，且和 route_cost 各算各的",
              round(should_meld(v, ctx, cfg).score, 6), round(want, 6))

    # ── 偏置性质：换向听只平移，不改变候选之间的相对差 ──
    #: 这是「它是偏置不是判别」的钉子。搬家之后如果哪天有人把它乘进
    #: `d_speed` 的候选差异里，这条会红。
    cands = [MeldValue(d_speed=s) for s in (1.0, 3.0, 5.0)]

    def _diffs(sh):
        ctx = MeldContext(n_melds=0, turn=0, shanten_before=sh, route_free=True)
        vs = [should_meld(c, ctx, cfg).score for c in cands]
        return [round(x - vs[0], 9) for x in vs]

    check("换向听不改变候选之间的相对差（偏置，不是判别）",
          _diffs(1), _diffs(3))

    # ── 杠不带它 ──
    #: `_kan_decide` 也调 `should_meld`，但杠的 `d_speed` 只有岭上那一项、从来
    #: 不含定型收益（`kan_speed_gain`）。搬家时漏了这个区分，150 场的暗杠+加杠
    #: 局均从 0.022 跳到 0.036——这条钉住它。
    for k in ("ankan", "kakan", "daiminkan"):
        got = should_meld(
            MeldValue(d_speed=1.0),
            MeldContext(meld_kind=k, n_melds=0, turn=0,
                        shanten_before=3, route_free=True),
            cfg).score
        check(f"{k} 不加定型修正", round(got, 6), 1.0)
    check("换巡目也不改变相对差", _diffs(1),
          [round(should_meld(c, MeldContext(n_melds=0, turn=1,
                                            shanten_before=1,
                                            route_free=True), cfg).score
                 - should_meld(cands[0], MeldContext(n_melds=0, turn=1,
                                                     shanten_before=1,
                                                     route_free=True),
                               cfg).score, 9)
           for c in cands])

    # ── 2026-12-11：改良型乘数从标量改成**按向听的表** ──
    #: 动它的理由：`tenkei_by_shanten` 只看鸣之前的向听，`1→1` 和 `1→0` 拿到同一个
    #: 偏置，而两者的 `d_speed` 差十倍（+0.54 vs +4.88）。标量只能整体放大「改良」
    #: 这一类，改不动「哪一档向听在做改良」——实测错位正好在那（人类 2 向听占
    #: 39.8%、bot 27.7%；4 向听人类 4.0%、bot 11.6%）。表才能定位到格。
    hcfg = MeldConfig(enabled=True, tenkei_bonus=1.0, tenkei_decay=1.0,
                      tenkei_by_shanten=(1.0,) * 6,
                      tenkei_hold_bonus=(1.0, 2.0, 3.0, 4.0, 5.0, 6.0),
                      tenkei_stress=0.0, tenkei_winrate=False)
    check("推进型不吃 hold（advanced=True）",
          round(tenkei_gain(3, 0, hcfg), 6), 1.0)
    for sh in range(6):
        check(f"改良型 {sh} 向听乘第 {sh} 格",
              round(tenkei_gain(sh, 0, hcfg, advanced=False), 6), float(sh + 1))
    check("听牌→听牌是改听，也不吃 hold",
          round(tenkei_gain(0, 0, hcfg, advanced=False, before_tenpai=False), 6),
          1.0)
    check("空 tuple = 不生效（不是把 tenkei 乘成 0）",
          round(tenkei_gain(3, 0, MeldConfig(
              enabled=True, tenkei_bonus=1.0, tenkei_decay=1.0,
              tenkei_by_shanten=(1.0,) * 6, tenkei_hold_bonus=(),
              tenkei_stress=0.0, tenkei_winrate=False), advanced=False), 6), 1.0)
    #: `hold` 比 `tenkei_by_shanten` 短时夹到最后一格，不能 IndexError
    short_hold = MeldConfig(enabled=True, tenkei_bonus=1.0, tenkei_decay=1.0,
                            tenkei_by_shanten=(1.0,) * 6,
                            tenkei_hold_bonus=(7.0,), tenkei_stress=0.0,
                            tenkei_winrate=False)
    check("hold 短表夹到最后一格",
          round(tenkei_gain(5, 0, short_hold, advanced=False), 6), 7.0)
    #: 默认值 2026-12-11 由用户拍板定 1.3（形状已否，只剩幅度）；
    #: 2026-12-16 按 G1/G2 粗扫改为按鸣前向听分档：(1.6, 1.5, 1.4, 1.3, 1.3, 1.3)。
    check("默认表长度 6，按鸣前向听分档：1.6/1.5/1.4/1.3/1.3/1.3",
          MeldConfig().tenkei_hold_bonus, (1.6, 1.5, 1.4, 1.3, 1.3, 1.3))
    check("默认表对改良型 2 向听是 ×1.4（2026-12-16 前是 1.3）",
          round(tenkei_gain(2, 0, MeldConfig(enabled=True, tenkei_bonus=1.8,
                                             tenkei_decay=1.0,
                                             tenkei_stress=0.0,
                                             tenkei_winrate=False),
                            advanced=False, before_tenpai=True), 6),
          round(1.8 * MeldConfig().tenkei_by_shanten[2] * 1.4, 6))


def test_decouple():
    print("\n【解耦：tenkei 不再跟 speed_weight 走（0.9.197）】")
    check("默认 situation_gain=1", MeldConfig().situation_gain, 1.0)
    check("默认 tenkei_weight=1", MeldConfig().tenkei_weight, 1.0)

    # 构造「V 只剩 tenkei」：三分量 0、route_free、无防守扣分、门槛负到必过
    base = MeldConfig(enabled=True,
                      meld_threshold_by_count=(0.0,) * 4,
                      tenkei_bonus=1.8, tenkei_decay=1.0, tenkei_winrate=False,
                      defend_penalty=0.0)
    ctx = MeldContext(n_melds=0, turn=0, shanten_before=2, route_free=True)
    v0 = MeldValue(d_speed=0.0, d_points=0.0, d_safety=0.0)
    t = tenkei_gain(2, 0, base)

    check("默认下 score = tenkei",
          round(should_meld(v0, ctx, base).score, 6), round(t, 6))
    check("tenkei_weight=2 → 两倍",
          round(should_meld(v0, ctx, replace(base, tenkei_weight=2.0)).score, 6),
          round(2.0 * t, 6))
    check("situation_gain=0.5 → 半份",
          round(should_meld(v0, ctx, replace(base, situation_gain=0.5)).score, 6),
          round(0.5 * t, 6))
    #: **解耦的判据**：改 speed_weight 不再动 tenkei 那一项
    check("speed_weight=3 不动 tenkei",
          round(should_meld(v0, ctx, replace(base, speed_weight=3.0)).score, 6),
          round(t, 6))
    #: 但 d_speed 那一项要跟 situation_gain（tenkei 关掉，隔离出来）
    nob = replace(base, tenkei_bonus=0.0)
    v1 = MeldValue(d_speed=1.0, d_points=0.0, d_safety=0.0)
    check("d_speed 跟 situation_gain",
          round(should_meld(v1, ctx, replace(nob, speed_weight=2.0,
                                             situation_gain=0.5)).score, 6),
          1.0)


def test_speed_gain():
    print("\n【speed_gain：向听推进 + 待牌质量】")
    #: 档位表 2026-12-08 按和牌率表重排两轮。**第二轮**的依据是 1,200 份 /
    #: 109,823 个局面（`fit_points.py`），旧值是每局只记一次状态、样本薄且有偏差。
    check("2→1 = 1.90", speed_gain(2, 1), 1.90)
    check("1→0 = 4.0", speed_gain(1, 0), 4.0)
    check("4→2 = 0.81+0.44", round(speed_gain(4, 2), 6), 1.25)
    check("没降 = 0", speed_gain(2, 2), 0.0)

    # 待牌质量：听牌时 `eff_after` 是**和牌张的剩余枚数**。
    # 满分 = `TENPAI_QUALITY_MAX`，它**已经含了向听系数**（不再乘 W[0]）。
    tq = MeldConfig().tenpai_quality_max
    check("两面 8 枚 → 4.0 + 满分",
          round(speed_gain(1, 0, eff_after=8), 6), round(4.0 + tq, 6))
    check("嵌张 4 枚 → 4.0 + 一半",
          round(speed_gain(1, 0, eff_after=4), 6), round(4.0 + tq / 2, 6))
    check("单吊 3 枚 → 4.0 + 3/8",
          round(speed_gain(1, 0, eff_after=3), 6), round(4.0 + tq * 3 / 8, 6))
    check("超过 8 枚不再加分（封顶）",
          round(speed_gain(1, 0, eff_after=12), 6), round(4.0 + tq, 6))
    check("不传 eff_after → 老行为 4.0", speed_gain(1, 0), 4.0)

    # 还没听牌时不能拿待牌质量那档：`eff_after` 在那个口径下是「降向听的有效牌」，
    # 和听牌张不是一回事，套上去会白送满分。
    check("没听牌就不给待牌质量", speed_gain(2, 1, eff_after=8), 1.90)

    # ── 进张变化：只在向听没动时看，封顶，再乘向听系数 ──
    # 两边基数不同（鸣之前 13 张、鸣之后 10 张），直接减是「手牌少了两张」，
    # 不是「变好变坏」。所以只在向听相同时用它。
    # 每张的价值和向听系数都从 `meld` 取——标定它们不该重写测试。
    _c = MeldConfig()
    per = [_c.eff_to_speed * x for x in _c.eff_weight_by_shanten]
    cap = _c.eff_diff_cap
    check("两向听 · 进张 +3",
          round(speed_gain(2, 2, eff_before=20, eff_after=23), 6),
          round(3 * per[2], 6))
    check("一向听同样 +3，按各自系数",
          round(speed_gain(1, 1, eff_before=20, eff_after=23), 6),
          round(3 * per[1], 6))
    check("两向听 · 进张 −3",
          round(speed_gain(2, 2, eff_before=20, eff_after=17), 6),
          round(-3 * per[2], 6))
    check(f"差值封顶 +{cap:g}",
          round(speed_gain(2, 2, eff_before=10, eff_after=100), 6),
          round(cap * per[2], 6))
    check(f"差值封底 −{cap:g}",
          round(speed_gain(2, 2, eff_before=100, eff_after=10), 6),
          round(-cap * per[2], 6))
    # 远向听比近向听便宜，但不能便宜到「可以忽略」——斜率是数据给的。
    check("四向听 +12 张也按封顶算",
          round(speed_gain(4, 4, eff_before=10, eff_after=22), 6),
          round(cap * per[4], 6))
    check("四向听一张比听牌档便宜一半以上", per[4] < per[0] * 0.5, True)
    # 降了向听就不看进张：进张变少是「手牌少两张」的必然代价，不是损失。
    # 看的话会出现「向听降了却得负分」这种怪事。
    check("降向听时不扣进张",
          round(speed_gain(2, 1, eff_before=20, eff_after=5), 6), 1.90)
    check("向听没动但两边都没给进张 → 0",
          speed_gain(2, 2), 0.0)


def test_yaku_points():
    """役种变化的值：鸣前鸣后都是实际点数，只算多出来的那一截。"""
    print("\n【yaku_points：役种变化】")
    # 这两行用的是对手给的两个用例，见 `test_act.py` 里那条端到端
    check("1 番 1500 → 2 番 2900 = +1400", yaku_points(2900, 1500), 1400.0)
    check("7700 → 满贯 12000 = +4300", yaku_points(12000, 7700), 4300.0)
    check("两边一样 → 0", yaku_points(1500, 1500), 0.0)
    # 负的一侧是「丢了役」，归 route_cost 管；这里取正，不然重复计
    check("退步不报负数", yaku_points(3900, 7700), 0.0)
    check("没给基线就整份算（已听牌那一路由调用方保证给）",
          yaku_points(3900), 3900.0)
    check("没和成（0 点）也返回 0", yaku_points(0, 7700), 0.0)


def test_safety_gain():
    """安全容量：守的时候才谈，按连续危险度算，不是数张数。"""
    print("\n【safety_gain：危险度积分】")
    from types import SimpleNamespace

    def opp(danger, riichi=True, n_melds=0, n_discards=0):
        """假对手。`danger` 给固定值，或者给一个函数按牌算。"""
        f = danger if callable(danger) else (lambda _t, d=danger: d)
        return SimpleNamespace(riichi=riichi, n_melds=n_melds,
                               n_discards=n_discards, danger=f)

    def counts(pairs):
        c = [0] * 34
        for t, n in pairs:
            c[t] = n
        return c

    # 13 张全安全（现物）→ 10 张全安全：容量 13 → 10
    safe13 = counts([(0, 3), (1, 3), (2, 3), (3, 3), (4, 1)])
    safe10 = counts([(0, 3), (1, 3), (2, 3), (3, 1)])
    check("全危险度 1.0 → 容量本来就是 0，怎么算都是 0",
          safety_gain(safe13, safe10, [opp(1.0, riichi=False)]), 0.0)
    #: **威胁权重 = 「他此刻听牌的概率」（2026-12-09）。** 从人类牌谱 16,713 半庄
    #: 全知回放拟合，按 `(副露数, 巡目段)` 分桶，见 `meld.THREAT_P`。
    #:
    #: 早先是布尔（立直 或 三副露才算），后来是一组拍的常数权重（0.2/0.45/0.85）。
    #: 换成概率之后多出两件事：**门清不再是免疫**（14 巡后 12.8%），**巡目是变量**
    #: （门清 5 巡前只有 0.3%，差四十倍）。2026-12-15 改成未立直口径前的旧值是
    #: 39.5% / 1.0%（把已立直家混进了门清行）。
    #:
    #: 乘的位置很关键：**乘在最后，不乘进 `danger`**。乘进危险度会让方向反过来
    #: （权重小 → 牌显得安全 → 打掉它「更亏」），第一版就是这么错的。
    #: 2026-12-16 按巡细化后：n_discards=0 的门清格是 0.01%（四段表的 0.3% 是 0–5 巡
    #: 的平均，0 巡实际更低）。下面的期望值全部按每巡表重算。
    check("门清不再免疫：0 巡按 0.01% 参与",
          round(safety_gain(safe13, safe10, [opp(0.0, riichi=False)]), 4), -0.0003)
    check("副露越多威胁越大（听牌概率 × 容量差）",
          [round(safety_gain(safe13, safe10,
                             [opp(0.0, riichi=False, n_melds=n)]), 4)
           for n in range(4)],
          [-0.0003, -0.0048, -0.1185, -1.128])
    check("同一副露数，巡目越晚威胁越大",
          [round(safety_gain(safe13, safe10,
                             [opp(0.0, riichi=False, n_discards=t)]), 4)
           for t in (0, 7, 11, 15)],
          [-0.0003, -0.0807, -0.2349, -0.3678])
    check("立直 0.85：略低于满额（-2.55，不是 -3.0）",
          round(safety_gain(safe13, safe10, [opp(0.0)]), 6), -2.55)
    check("全现物：少三张就少 2.55 分",
          round(safety_gain(safe13, safe10, [opp(0.0)]), 6), -2.55)

    # 全危险（危险度 ≥ 1，clamp 之后贡献 0）：容量本来就是 0，减完还是 0
    check("全无筋牌：本来就 0 容量，不增不减",
          round(safety_gain(safe13, safe10, [opp(1.5)]), 6), 0.0)

    # 混合：10 张安全 + 3 张危险。
    #   用掉 2 张安全、打掉 1 张危险 → 8 张安全，损失 2
    #   用掉 2 张危险、打掉 1 张安全 → 9 张安全，损失 1
    # 后者更好——「打危险牌」不该被算成损失，用安全牌换才心疼。
    mixed13 = counts([(0, 1), (1, 1), (2, 1), (3, 1), (4, 1),
                      (5, 1), (6, 1), (7, 1), (8, 1), (9, 1),      # 10 张安全
                      (10, 1), (11, 1), (12, 1)])                    # 3 张危险
    after_drop_danger = counts([(2, 1), (3, 1), (4, 1), (5, 1), (6, 1),
                                (7, 1), (8, 1), (9, 1),              # 8 张安全
                                (11, 1), (12, 1)])                   # 2 张危险
    after_drop_safe = counts([(1, 1), (2, 1), (3, 1), (4, 1), (5, 1),
                              (6, 1), (7, 1), (8, 1), (9, 1),        # 9 张安全
                              (10, 1)])                              # 1 张危险
    dang = opp(lambda t: 1.5 if t >= 10 else 0.0)
    check("用安全牌换：损失 1.7", round(safety_gain(mixed13, after_drop_danger, [dang]), 6), -1.7)
    check("用危险牌换：损失 0.85（更好）",
          round(safety_gain(mixed13, after_drop_safe, [dang]), 6), -0.85)

    # 字牌 0.46 和一筋的 5（0.39）都是「不算安全但也不危险」，按连续值区分
    check("字牌不是 0 容量", round(safety_gain(safe13, safe10, [opp(0.46)]), 4),
          round(-0.85 * 3 * 0.54, 4))
    # 牌级取最危险那家：一家 0.5、另外两家现物，按 0.5 算；
    # 三家都立直 → 并集 1 − 0.15³ = 0.9966，几乎顶满
    check("三家立直并集 0.997，牌级取最危险的 0.5",
          round(safety_gain(safe13, safe10,
                            [opp(0.0), opp(0.5), opp(0.0)]), 6), -1.494938)

    #: **两个锚点都是 2026-12-09 用户给的**，只有概率并集同时满足：
    #: ① 一家立直略低于 1（0.85），两家立直 / 立直 + 三副露顶满；
    #: ② 全场门清打到终局约等于一家立直，不该更高——**② 已于 2026-12-15 作废**：
    #:    THREAT_P 门清行原来混了已立直家（0.379），改成未立直口径后只有 0.128，
    #:    三家全门清终局 0.337，不再和一家立直同级。① 不受影响。
    _one = round(safety_gain(safe13, safe10, [opp(0.5)]), 4)
    _two = round(safety_gain(safe13, safe10,
                             [opp(0.5),
                              opp(0.5, riichi=False, n_melds=3, n_discards=7)]), 4)
    check("单立直不满 / 立直+三副露顶满", [_one, _two], [-1.275, -1.4445])
    check("两家立直也顶满",
          round(safety_gain(safe13, safe10, [opp(0.5), opp(0.5)]), 5), -1.46625)
    check("单家三副露 7 巡（0.7532）仍不满",
          round(safety_gain(safe13, safe10,
                            [opp(0.5, riichi=False, n_melds=3, n_discards=7)]), 4),
          -1.1298)
    #: 三家全门清、三家都打到 15 巡：每巡表 12.26% → 并集 1 − 0.8774³ = 0.3246
    #: （四段表时是 14+ 的 12.8% → 0.337；旧表 0.760 是混入已立直家的 0.379 算的）。
    #: 求和口径仍会给 0.368，比并集大——不能用 `Σ` 的理由还在。
    check("全场门清 15 巡 0.325（未立直 12.26% ×3，不是旧的 0.760）",
          round(safety_gain(safe13, safe10,
                            [opp(0.5, riichi=False, n_discards=15)] * 3), 4),
          -0.4868)


# ── 九、安全牌计数（V 路径的 `n_safe_after`）────────────────────


def test_safe_after_count():
    print("\n【鸣完之后的安全容量（全场三家 × 威胁权重 × 危险度）】")
    from types import SimpleNamespace

    from mjbot.act import _safe_after_count
    from mjbot import meld
    from mjbot.tiles import counts_of, to_id

    def opp(danger, riichi=False, n_melds=0, n_discards=0):
        return SimpleNamespace(danger=danger, riichi=riichi,
                               n_melds=n_melds, n_discards=n_discards,
                               dora_in_melds=0)

    cfg = MeldConfig(suppress=0.0)
    c = counts_of([to_id(x) for x in ["1m", "2m", "3m", "E", "E", "5p", "2p"]])

    # 三家立直（w=0.85）：数字牌现物（d=0）贡献整张；东（字牌）危险 d=1 时
    # 每张无风险概率 = Π(1−0.85) = 0.003375。字牌不再一律当安全。
    def dg(tile):
        return 1.0 if tile >= 27 else 0.0
    ops3 = [opp(dg, riichi=True)] * 3
    check("三家立直：5 张现物 + 东 2 张 ×(0.15^3)",
          round(_safe_after_count(ops3, c, cfg), 6), 5.00675)

    # 对全场：三家风险取并集。数字牌只对第二家危险（剩 0.15），东对前两家
    # 危险（剩 0.15×0.15）→ 5×0.15 + 2×0.0225 = 0.795。
    ops_mix = [opp(dg, riichi=True), opp(lambda t: 1.0, riichi=True),
               opp(lambda t: 0.0, riichi=True)]
    check("全场三家并集：每家风险各算（0.795）",
          round(_safe_after_count(ops_mix, c, cfg), 6), 0.795)

    # 鸣完要打一张：discard 从 counts_after 里扣掉（1m 是确定的安全牌）
    check("扣掉要打出的 1m：4 张现物 + 东 2 张 ×(0.15^3)",
          round(_safe_after_count(ops3, c, cfg, discard=to_id("1m")), 6),
          4.00675)

    # 门清未立直家按 threat_p 的听牌概率参与（不是旧版没人立直就返回 0，
    # 也不是按已听牌算满）——用同一个 `_threat_of` 权重算期望。
    quiet = opp(lambda t: 1.0, riichi=False, n_melds=0, n_discards=0)
    w = meld._threat_of(quiet, cfg)
    check("全场门清也参与，按听牌概率权重",
          round(_safe_after_count([quiet] * 3, c, cfg), 9),
          round(7 * (1.0 - w) ** 3, 9))


def test_target_han():
    """本局番数要求：**硬门槛**，只在算得出番数时判。

    和 `defend_penalty` 那种扣分不是一回事——差一番是「做不到」，没有
    「划不来」的中间态。三条例外（消一发 / 抢海底 / 形听）也翻不回来。
    """
    print("\n【本局要求几番：到不了就不鸣，算不出时不判】")
    cfg = MeldConfig(enabled=True)
    v = MeldValue(d_speed=10, d_points=8000, d_safety=0)   # V 很高，什么都能过
    base = MeldContext(n_melds=0, turn=0)
    check("没要求时照鸣", should_meld(v, base, cfg).take, True)
    check("默认 han_after 就是「算不出」", MeldContext().han_after, -1)
    check("默认 target_han 是 0", MeldContext().target_han, 0)

    low = replace(base, target_han=3, han_after=2)
    d = should_meld(v, low, cfg)
    check("要求 3 番、鸣后最高 2 番 → 拒", d.take, False)
    check("理由写进 decision", any("要求 3 番" in r for r in d.reasons), True)

    check("正好够 → 放行",
          should_meld(v, replace(base, target_han=3, han_after=3), cfg).take, True)
    check("超过要求 → 放行",
          should_meld(v, replace(base, target_han=2, han_after=4), cfg).take, True)
    check("算不出（没听牌）→ 不判",
          should_meld(v, replace(base, target_han=3, han_after=-1), cfg).take, True)
    check("无役（0 番）不够 1 番要求",
          should_meld(v, replace(base, target_han=1, han_after=0), cfg).take, False)
    # 门槛在例外加分之前：破一发不能替代番数
    trig = replace(base, target_han=3, han_after=1, ippatsu_window=True)
    check("破一发的加分也翻不回来", should_meld(v, trig, cfg).take, False)


def test_d_value_weight():
    """期望点数差这一维：默认 0 = 不算；权重只按 `d_value / 1000` 线性进 V。

    `d_value` 由 `act._meld_value` 用 `value.hand_value` 算（碰前 vs 碰后），
    它是**唯一看得见「退向听换大牌」的维度**——其余两维只看番数增量和向听，
    碰前的听牌期望和碰后 2 向听的大牌期望之间的差，只有这里挂着。
    """
    print("\n【d_value / value_weight】")
    base = MeldContext(n_melds=0, turn=0)
    zero = MeldValue(d_speed=0.0, d_points=0.0, d_value=0.0, d_safety=0.0)
    cfg0 = MeldConfig(value_weight=0.0)
    cfg2 = MeldConfig(value_weight=2.0)
    check("value_weight=0 时 d_value 不进 V",
          should_meld(MeldValue(d_value=5000.0), base, cfg0).score,
          should_meld(zero, base, cfg0).score)
    check("1000 点 × 权重 2 = +2",
          should_meld(MeldValue(d_value=1000.0), base, cfg2).score
          - should_meld(zero, base, cfg2).score, 2.0)
    check("负的期望差也照算（退向听换不到东西时扣分）",
          should_meld(MeldValue(d_value=-1500.0), base, cfg2).score
          - should_meld(zero, base, cfg2).score, -3.0)
    check("MeldConfig().value_weight 默认 0", MeldConfig().value_weight, 0.0)
    check("MeldValue().d_value 默认 0", MeldValue().d_value, 0.0)


def test_mumyaku_factor():
    """无役风险折算（2026-12-16 用户口径）：听牌无役清零、未听牌按进度。"""
    print("\n【无役风险折算：速度项与定型项】")
    #: `speed_weight=1.0` 显式锁定：本节验 factor（清零 / 按进度折算）的缩放，
    #: 「d_speed 10 照加」「d_speed 项 = 6」都是 1.0 刻度；默认已 1.6，别混进来。
    cfg = MeldConfig(enabled=True, meld_threshold_by_count=(0.0,) * 4,
                     defend_penalty=0.0, speed_weight=1.0)
    z = MeldValue()
    #: 听牌（gives_tenpai=True）：只有 has_yaku_after 决定 factor（0 / 1）。
    base = MeldContext(meld_kind="pon", n_melds=0, turn=0,
                       shanten_before=1, shanten_after=0)
    no_yaku = replace(base, gives_tenpai=True, has_yaku_after=False)
    yaku = replace(base, gives_tenpai=True, has_yaku_after=True)
    big = MeldValue(d_speed=10.0)
    check("听牌无役：d_speed 10 与 0 的 score 相同（速度项清零）",
          should_meld(big, no_yaku, cfg).score,
          should_meld(z, no_yaku, cfg).score)
    check("听牌无役：tenkei 也清零（score 只剩 −route_cost）",
          round(should_meld(z, no_yaku, cfg).score, 9),
          round(-route_cost(0, 0, cfg, shanten=1, has_yaku=False), 9))
    check("听牌有役：d_speed 照加（10 分）",
          round(should_meld(big, yaku, cfg).score
                - should_meld(z, yaku, cfg).score, 9), 10.0)
    check("听牌有役：tenkei 照加（score 高于无役）",
          should_meld(z, yaku, cfg).score > should_meld(z, no_yaku, cfg).score,
          True)

    #: 未听牌（gives_tenpai=False）：factor = yaku_progress_after（= 1 − 风险）。
    nb = MeldContext(meld_kind="pon", n_melds=0, turn=0,
                     shanten_before=2, shanten_after=1)
    c1 = replace(nb, yaku_progress_after=1.0)
    c5 = replace(nb, yaku_progress_after=0.5)
    c0 = replace(nb, yaku_progress_after=0.0)
    v = MeldValue(d_speed=6.0)
    check("未听牌：手写 ctx 不填 yaku_progress_after 与 =1.0 逐位相同",
          should_meld(v, nb, cfg).score, should_meld(v, c1, cfg).score)
    check("未听牌 · =1.0：d_speed 项 = 6",
          round(should_meld(v, c1, cfg).score
                - should_meld(z, c1, cfg).score, 9), 6.0)
    check("未听牌 · =0.5：d_speed 项减半 = 3",
          round(should_meld(v, c5, cfg).score
                - should_meld(z, c5, cfg).score, 9), 3.0)
    check("未听牌 · =0.5：tenkei 项减半",
          round(should_meld(z, c5, cfg).score
                - should_meld(z, c0, cfg).score, 9),
          round(0.5 * (should_meld(z, c1, cfg).score
                       - should_meld(z, c0, cfg).score), 9))
    check("未听牌 · tenkei 项本身 > 0（对照不是空的）",
          should_meld(z, c1, cfg).score > should_meld(z, c0, cfg).score, True)
    check("未听牌 · =0.0：d_speed 项归零",
          should_meld(v, c0, cfg).score, should_meld(z, c0, cfg).score)
    check("未听牌 · =0.0：tenkei 也归零（score = −route_cost）",
          round(should_meld(z, c0, cfg).score, 9),
          round(-route_cost(0, 0, cfg, shanten=2, has_yaku=True), 9))
    #: 默认值：新字段是 MeldConfig 的 dataclass 字段、默认 3000；
    #: `yaku_risk_pts` 保持 4000（仍管未听牌罚分）；ctx 新字段默认 1.0。
    check("默认 mumyaku_tenpai_pts=3000", MeldConfig().mumyaku_tenpai_pts, 3000.0)
    check("默认 yaku_risk_pts 仍是 4000", MeldConfig().yaku_risk_pts, 4000.0)
    check("默认 yaku_progress_after=1.0", MeldContext().yaku_progress_after, 1.0)


if __name__ == "__main__":
    test_default_silent()
    test_defence_is_soft()
    test_triggers()
    test_value()
    test_route_cost()
    test_tenkei_gain()
    test_decouple()
    test_speed_gain()
    test_yaku_points()
    test_safety_gain()
    test_safe_after_count()
    test_target_han()
    test_d_value_weight()
    test_mumyaku_factor()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    sys.exit(0 if fail == 0 else 1)
