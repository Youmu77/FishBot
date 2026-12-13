#!/usr/bin/env python3
"""`mjbot/value.py` 的测试。**2026-12-09 01:48 新建——这个模块之前一个测试都没有。**

打牌层（`value` + `style`）是目标 ④ 的主体，而它 16 KB 代码、零测试，是整条
链路里最大的裸奔区。这一版先钉住**纯函数和刚改的那几处**，不假装覆盖全部。

`value` 依赖 `state`，大部分入口要一个真局面。这里用一个最小假 state
（只有 `all_seen` / `river` / `me`）——`_left` 只读这三样，够用而且跑得快。

**2026-12-11 重写概率侧和打点侧**（复用 `riichi` 的结构）之后，这个文件跟着
换了三块：`_weight` 整个删掉（改由 `riichi.tile_weight` 提供 15 档权重）、
`_left` 变成 `riichi.remaining_tiles` 的薄包装、`_points` 的番数不再是整数。
测精确点数的几条改成测**相对关系**，因为期望番数带 `extra_han` 插值，写死
会随标定值漂。

    python tests/test_value.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot import riichi, winrate                        # noqa: E402
from mjbot.shape import winning_tiles                    # noqa: E402
from mjbot.tiles import counts_of, to_id                 # noqa: E402
from mjbot.value import (ValueConfig, _left, _points,    # noqa: E402
                         hand_value, ippai_value, niishanten_value,
                         tenpai_value)

ok = 0
fail = 0


def check(label, got, want):
    global ok, fail
    _fb = fail
    if got == want or (isinstance(got, float) and isinstance(want, float)
                       and abs(got - want) < 1e-9):
        ok += 1
        print(f"  ok   {label}")
    else:
        fail += 1
        print(f"  FAIL {label}\n         得到 {got!r}\n         期望 {want!r}")
    if fail > _fb and "pytest" in sys.modules:
        raise AssertionError(label)


def H(spec: str) -> list[int]:
    return counts_of([to_id(x) for x in spec.split()])


class FakeState:
    """`_left` 只读 `all_seen` / `river` / `me`（经 `riichi.remaining_tiles`）。

    **`all_seen()` 必须把 `river` 算进去**（2026-12-09 02:02 修）：原来它返回
    空列表，于是「牌河里见了几张」对手牌期望**完全没有影响**，两条测试因此
    以错误的理由通过过——第二次写「待牌全见光应归零」时才发现。真实 state 的
    `all_seen()` 还包含副露和宝牌指示牌，这里只给河，够测 `_left` 的算术。
    """

    me = 0
    river = [[], [], [], []]

    def all_seen(self):
        return [t for r in self.river for t in r]


class FakeGame(FakeState):
    """四个主入口要的那几样。给一个**干净局面**：门清、没立直、非亲、无宝牌。

    这样 `_points` 落到的 `score_hand` 只由手牌和和牌张决定，测试可复现。
    """

    melds = [[], [], [], []]
    riichi = [False, False, False, False]
    oya = 3                     # 自己是座位 0，所以非亲
    my_red = 0
    dora_markers = []
    hand = []
    #: 巡目。2026-12-11 起和率走 `winrate.WIN_TABLE`，**巡目是主导变量**，
    #: 所以假 state 必须给得出它——原来没有这个属性时 `getattr` 兜成 0。
    turn = 0

    def seat_wind(self, me):
        return 27               # 东风（牌 id，不是 0~3）

    def round_wind(self):
        return 27               # 东风（`_points` 只要一个合法的风位）


def main() -> int:
    # ── _left：直接是 riichi.remaining_tiles ──
    print("\n【_left = riichi.remaining_tiles（15 档权重 + 赤五 + 宝牌折扣）】")
    st = FakeState()
    #: 孤张 5p，全场没露过。`riichi` 的 15 档表里「五」是 0.7337，而**赤还没
    #: 露面**时走 `RED_FIVE_HIDDEN`（0.8686）——3 张 × 0.8686。
    one = H("2m 3m 4m 5m 6m 7m 2s 3s 4s 5s 6s 7s 5p")
    lf = _left(st, one, [to_id("5p")])
    check("中张单骑 5p：3 张 × RED_FIVE_HIDDEN",
          lf[to_id("5p")], 3 * riichi.RED_FIVE_HIDDEN)
    #: 字牌单骑：3 张 × 客风那档（2.1882）。**不再有单骑中张折扣**——`riichi`
    #: 2026-12-09 21:24 删掉了它（`eff` 下限之后那一格没有分辨率）。
    #: `FakeState` 没有 `seat_wind`，`remaining_tiles` 的假 state 兜底把风牌
    #: 算客风——正好拿来钉「不传风位就是客风」这条。
    honor = H("2m 3m 4m 5m 6m 7m 2s 3s 4s 5s 6s 7s E")
    w_honor = riichi.tile_weight(to_id("E"), None, None, None)
    check("字牌单骑 E：3 张 × 客风权重",
          _left(st, honor, [to_id("E")])[to_id("E")], 3 * w_honor)
    #: 幺九和字牌不再是同一个数：15 档里「一」= 1.5656、客风 = 2.1882。
    check("客风权重 > 幺九权重（15 档；旧三档是 2.80 vs 1.48）",
          w_honor > riichi.tile_weight(to_id("1p"), None, None, None), True)

    #: **振听不在这里处理**——和 `riichi` 一致，惩罚是整手听牌的固定减数，
    #: 由 `tenpai_value` 在加总之后减。所以 `_left` 对振听牌返回原值。
    class Furiten(FakeState):
        river = [[to_id("E")], [], [], []]

    check("振听牌在 `_left` 里不打折（惩罚在 tenpai_value 做）",
          _left(Furiten(), honor, [to_id("E")])[to_id("E")], 2 * w_honor)

    # ── 四个主入口：分派、安全阀、边界 ──
    print("\n【hand_value 的分派与安全阀】")
    g = FakeGame()
    #: 向听 0，听 5p(13) / 8p(16) 两面。
    tenpai = H("2m 3m 4m 5m 6m 7m 2s 3s 4s 5s 5s 6p 7p")
    #: 向听 1（9m 是孤张，进张后能听）。
    iishan = H("2m 3m 4m 5m 6m 7m 2s 3s 4s 5s 6p 7p 9m")
    #: 向听 2。
    niishan = H("2m 3m 4m 5m 6m 7m 2s 3s 9m 9p 1p 6p 7p")

    off = ValueConfig(enabled=False)
    check("关掉时听牌也恒 0", hand_value(g, tenpai, 4, 40, off), 0.0)
    check("关掉时一向听恒 0", hand_value(g, iishan, 4, 40, off), 0.0)

    #: **`deep=False` 必须显式写。** 2026-12-10 23:4x 起 `ValueConfig` 默认就是
    #: `deep=True`（0.9.141 落 depth 1），`ValueConfig(enabled=True)` 已经是 depth 1
    #: 了，下面那条「`deep` 关 → 0」会直接失败。
    on = ValueConfig(enabled=True, deep=False)
    check("听牌 → 走 tenpai_value",
          hand_value(g, tenpai, 4, 40, on), tenpai_value(g, tenpai, 4, 40, on))
    check("一向听 + `deep` 关 → 0", hand_value(g, iishan, 4, 40, on), 0.0)
    check("两向听 + `deep2` 关 → 0", hand_value(g, niishan, 4, 40, on), 0.0)

    deep = ValueConfig(enabled=True, deep=True)
    check("一向听 + `deep` 开 → 走 ippai_value",
          hand_value(g, iishan, 4, 40, deep), ippai_value(g, iishan, 4, 40, deep))
    check("  两向听仍然 0（`deep2` 没开）",
          hand_value(g, niishan, 4, 40, deep), 0.0)

    #: `deep2` 是**独立的**开关，不隐含 `deep`——两个都要：走两向听那一层，
    #: 它递归回 `hand_value` 时得能降到一向听。
    deep2 = ValueConfig(enabled=True, deep=True, deep2=True)
    check("两向听 + `deep2` 开 → 走 niishanten_value",
          hand_value(g, niishan, 4, 40, deep2),
          niishanten_value(g, niishan, 4, 40, deep2))

    # ── tenpai_value 的边界 ──
    print("\n【tenpai_value：边界、巡目、和率口径】")
    check("牌山 0 → 0", tenpai_value(g, tenpai, 4, 0, on), 0.0)
    check("没听牌就没有待牌 → 0", tenpai_value(g, iishan, 4, 40, on), 0.0)
    v0 = tenpai_value(g, tenpai, 4, 40, on)
    check("听牌时是正数", v0 > 0, True)

    #: **2026-12-11 起「牌山越薄、期望越小」成立了。** 旧公式
    #: `P = 1 − (1 − total/wall)^draws` 里 `draws ≈ 0.5·wall`，两个因子反向
    #: 抵消（旧注释专门写了这一点）；现在和率走 `winrate.WIN_TABLE`，**巡目**
    #: 才是主导变量，而巡目不在 `wall` 里——它在 `state.turn`。
    g12 = FakeGame()
    g12.turn = 12
    check("巡目推进 → 期望变小（拟合表和率随巡目掉）",
          tenpai_value(g12, tenpai, 4, 22, on) < v0, True)
    g16 = FakeGame()
    g16.turn = 16
    check("  终盘掉得更多", tenpai_value(g16, tenpai, 4, 6, on)
          < tenpai_value(g12, tenpai, 4, 22, on), True)

    #: 和率真的走 `winrate.prob`：手算一遍，必须逐个相同。
    left_t = _left(g, tenpai, winning_tiles(tenpai, 4))
    p_ref = winrate.prob(0, max(riichi.EFF_FLOOR, sum(left_t.values())), 0)
    pts_ref = sum(left_t[t] * _points(g, tenpai, t)
                  for t in winning_tiles(tenpai, 4) if left_t[t] > 0)
    check("tenpai_value = winrate.prob × 加权打点 / 总枚数",
          tenpai_value(g, tenpai, 4, 40, on),
          p_ref * pts_ref / sum(left_t.values()))

    class Seen5p(FakeGame):
        river = [[13, 13], [], [], []]          # 牌河里见了两张 5p

    check("待牌在牌河里见了两张 → 期望变小",
          tenpai_value(Seen5p(), tenpai, 4, 40, on) < v0, True)

    class SeenAll(FakeGame):
        river = [[13, 13, 13, 13, 16, 16, 16, 16], [], [], []]

    check("待牌全见光 → 0", tenpai_value(SeenAll(), tenpai, 4, 40, on), 0.0)

    # ── 振听是减法，不是乘法 ──
    print("\n【振听：固定减数（riichi.furiten_penalty），不是打折】")

    class Furiten5p(FakeGame):
        river = [[13], [], [], []]              # 自己河里打过 5p

    v_ft = tenpai_value(Furiten5p(), tenpai, 4, 40, on)
    check("振听 → 期望变小", v_ft < v0, True)
    #: 减的是固定量：`total − penalty` 之后喂 `winrate.prob`。手算一遍。
    #: 注意振听后 `left` 本身也变了（河里那张不再算可用），所以打点要重算，
    #: 不能复用无振听时的 `pts_ref`。
    left_f = _left(Furiten5p(), tenpai, winning_tiles(tenpai, 4))
    base_f = sum(left_f.values())
    p_sub = winrate.prob(0, max(riichi.EFF_FLOOR,
                                base_f - riichi.current().furiten_penalty), 0)
    pts_f = sum(left_f[t] * _points(g, tenpai, t)
                for t in winning_tiles(tenpai, 4) if left_f[t] > 0)
    check("振听走的是减法（不是 ×0.5）", v_ft, p_sub * pts_f / base_f)
    #: 两条路的 `p` 确实不同——否则这条测试钉不住「形状换了」这件事。
    p_mul = winrate.prob(0, max(riichi.EFF_FLOOR, base_f * 0.5), 0)
    check("  减法和乘法给出不同的和率", abs(p_sub - p_mul) > 1e-6, True)

    # ── 打点是加权平均，不是取最高 ──
    print("\n【_points：无役、立直番、假设立直】")
    #: p 有 `2p3p` 听 1p / 4p，和 4p 凑出 234 三色（m、s 都有 234）。
    san = H("2m 3m 4m 2s 3s 4s 7m 8m 9m 5p 5p 2p 3p")
    p1, p4 = _points(g, san, 9), _points(g, san, 12)        # 1p / 4p
    check("和 4p（三色）打点明显高于和 1p（无役）", p4 > p1 * 2, True)

    #: **无役不再恒 0**（2026-12-11）。门清未立直的听牌按「将会立直」算：
    #: `+1` 番 + `extra_han`。这是修掉「立直之前一半以上听牌 value=0」的那一刀。
    edge = H("1m 2m 3m 4m 5m 6m 2s 3s 4s 5s 5s 8p 9p")     # 边张 7p，门清无役
    check("门清无役听牌的打点 > 0（按将会立直算）",
          _points(g, edge, to_id("7p")) > 0, True)
    check("  关掉 assume_riichi 就退回 0",
          _points(g, edge, to_id("7p"), ValueConfig(assume_riichi=False)), 0.0)

    #: **副露无役仍然 0**：副露之后不能立直，无役就是永远和不了。
    class Melded(FakeGame):
        melds = [[{"tiles": [to_id("2m"), to_id("3m"), to_id("4m")],
                   "open": True}], [], [], []]

    m13 = H("5m 6m 7m 2s 3s 4s 5s 5s 8p 9p")               # 副露后 10 张
    mw = winning_tiles(m13, 4)
    check("副露无役 → 0", [_points(Melded(), m13, t) for t in mw],
          [0.0] * len(mw))
    #: 暗杠不破门清：同样的 10 张手牌 + 一副暗杠，仍可按「将会立直」算。
    class Ankan(FakeGame):
        melds = [[{"tiles": [to_id("2m"), to_id("3m"), to_id("4m")],
                   "open": False}], [], [], []]

    check("暗杠不破门清 → 仍有打点",
          [_points(Ankan(), m13, t) > 0 for t in mw], [True] * len(mw))

    #: 已经立直时 `han` 里已含立直那 1 番，再加 `extra_han`。
    g_on = FakeGame()
    g_on.riichi = [True, False, False, False]
    check("立直中打点高于未立直的暗听口径",
          _points(g_on, san, 12) > _points(g, san, 12,
                                            ValueConfig(assume_riichi=False)),
          True)

    #: 有了「两张打点不同」这个前提，才真测得出「加权平均」和「取最高」的差别：
    #: 代码若写成 `max(...)`，第二条会挂；写成加权和，第三条才成立。
    left_s = _left(g, san, winning_tiles(san, 4))
    tot_s = sum(left_s.values())
    p_s = winrate.prob(0, max(riichi.EFF_FLOOR, tot_s), 0)
    check("tenpai_value 严格低于「取最高打点」那条路",
          tenpai_value(g, san, 4, 40, on) < p_s * max(p1, p4), True)
    check("  等于两张待牌的加权和那条路",
          tenpai_value(g, san, 4, 40, on),
          p_s * (left_s[9] * p1 + left_s[12] * p4) / tot_s)

    # ── 两个深层的入口：不崩、非负 ──
    print("\n【ippai_value / niishanten_value 的边界】")
    check("ippai：牌山 0 → 0", ippai_value(g, iishan, 4, 0, deep), 0.0)
    check("ippai：一向听是正数", ippai_value(g, iishan, 4, 40, deep) > 0, True)
    check("niishanten：牌山 0 → 0", niishanten_value(g, niishan, 4, 0, deep2), 0.0)
    check("niishanten：两向听是正数", niishanten_value(g, niishan, 4, 40, deep2) > 0, True)
    #: 和了期望该随向听单调下降——两向听 < 一向听 < 听牌。
    check("两向听 < 一向听 < 听牌",
          niishanten_value(g, niishan, 4, 40, deep2)
          < ippai_value(g, iishan, 4, 40, deep) < v0, True)

    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
