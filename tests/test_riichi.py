"""立直判据：三条软规则 + 加权枚数，默认关着。

    python tests/test_riichi.py

两条东西最容易写错，各有一条测试盯着：

1. **默认必须是关的**。开着的判据会让 bot 少立直，顺位照样有数，从结果上
   看不出接线那一天行为已经变了。
2. **权重的方向**。字牌 > 幺九 > 中张，振听减分——反过来的话「死听」会变成
   「字牌死听也不拦」，而那正是这条规则唯一想拦的东西之一。
3. **振听是减数不是折扣**。按待牌张数分桶看人类立直率，振听与非振听的**差值**
   在 3~9 张之间恒定（−0.31 ~ −0.32），而**比值**从 0.10 升到 0.95——差值恒定
   才是减法。所以振听扣一个固定量：听 15 张的振听照样可能比听 8 张的不振听强。
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot import riichi
from mjbot.riichi import RiichiConfig
from mjbot.tiles import counts_of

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


def _state(hand, seen=(), need=4, river=(), dora=(), red_seen=(), hand_red=()):
    return SimpleNamespace(
        me=0,
        hand=list(hand),
        need=need,
        # 只有自己的牌河会被读到
        river=[list(river), [], [], []],
        #: 振听判据（`riichi.is_furiten`）读的是「自己打过的所有牌」，含被鸣走的。
        #: 测试里拿 `river` 一起喂就够了。
        discarded_ever=list(river),
        all_seen=lambda: list(seen),
        my_counts=lambda: counts_of(hand),
        #: `remaining_tiles` 要拿自风 / 场风去判字牌的 `tile_kind`。测试里坐东、
        #: 场风也是东，于是东 = 连风（14）、南西北 = 客风（11）、白发中 = 三元（15）。
        seat_wind=lambda p: 27,
        round_wind=lambda: 27,
        #: 宝牌**指示牌**（不是宝牌本身）。默认无宝牌，要测 `DORA_WAIT_DELTA`
        #: 的折扣就在具体用例里传。
        dora_markers=list(dora),
        #: 「五·赤未见」的两半判据——`red_seen` 是全桌露过面的赤，`hand_red_kinds`
        #: 是自己手里的赤。两个都空时，听五会走 `RED_FIVE_HIDDEN`。
        red_seen=set(red_seen),
        hand_red_kinds=set(hand_red),
    )


def _left(state, tile, waits=None):
    """打完 `tile` 之后，加权剩余。"""
    counts = counts_of(state.hand)
    counts[tile] -= 1
    from mjbot.shape import winning_tiles
    waits = waits or winning_tiles(counts, state.need)
    return {t: round(v, 3) for t, v in riichi.remaining_tiles(state, counts, waits).items()}


#: 1m2m3m 4m5m6m 7m8m9m 1p1p 2s3s + 东（东是宣言牌）。
#: 打掉东之后听 1s / 4s。
_TWO_SIDED = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 19, 20, 27]

#: 1m2m3m 4m5m6m 7m8m9m 1p1p1p 2s + 东。打东之后听 2s 单骑，数牌。
_NUM_TANKI = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 9, 19, 27]

#: 1m2m3m 4m5m6m 7m8m9m 1p1p1p 东 + 2s。打 2s 之后听东单骑，字牌。
_HONOR_TANKI = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 9, 27, 19]


def main() -> int:
    print("默认关着：一条都不拦")
    riichi.configure(enabled=False)
    check("6 番也放行", riichi.should_riichi(_state(_TWO_SIDED), 27, 6), True)
    check("役满也放行", riichi.should_riichi(_state(_TWO_SIDED), 27, 99), True)
    check("数牌死听也放行",
          riichi.should_riichi(_state(_NUM_TANKI, seen=[19, 19, 19]), 27, 2),
          True)

    print("\n开着：6 番以上不再一刀切（`skip_han` 2026-12-10 删了）")
    riichi.configure(cfg=RiichiConfig(enabled=True))
    check("5 番放行", riichi.should_riichi(_state(_TWO_SIDED), 27, 5), True)
    #: 6 番 30 符：荣和 12,000 → `_points_at(7.7)` 14,800（从跳满插到倍满），
    #: 加权 `gain = 3,368`、平场 `p* = 22.9%`；这手 p = 0.947，立。
    check("6 番宽听：EV 判据给立",
          riichi.should_riichi(_state(_TWO_SIDED), 27, 6), True)
    #: 7 番 30 符：荣和真涨 4,000（12,000 → 16,000），自摸那条在倍满内不涨；
    #: 加权 `gain = 2,107`、`p* = 32.2%`。原来被 `skip_han=6` 一刀切拦掉是错的。
    check("7 番宽听：EV 判据给立",
          riichi.should_riichi(_state(_TWO_SIDED), 27, 7), True)
    #: 役满：`gain = 0`（立直还是役满），落 `_worth_detail` 的 `gain <= 0` 早退。
    check("役满拦下（gain = 0）",
          riichi.should_riichi(_state(_TWO_SIDED), 27, 99), False)
    check("无役放行（不是有役听牌）",
          riichi.should_riichi(_state(_TWO_SIDED), 27, 0), True)

    print("\n开着：3 番 50 符不再一刀切（`skip_fu` 2026-12-10 删了）")
    #: `extra_han = 0.70` 让自摸那条从满贯插到 `_points_at(5.7, 40 符)` = 10,800，
    #: 加权 `gain = 2,168`、平场 `p* = 31.6%`。原来「自摸一分不涨」只在
    #: `extra_han = 0` 时成立。
    check("3 番 50 符宽听：EV 判据给立",
          riichi.should_riichi(_state(_TWO_SIDED), 27, 3, 50), True)
    check("3 番 60 符宽听：EV 判据给立",
          riichi.should_riichi(_state(_TWO_SIDED), 27, 3, 60), True)
    check("3 番 40 符放行",
          riichi.should_riichi(_state(_TWO_SIDED), 27, 3, 40), True)
    check("2 番 50 符放行（2→3 番涨 3,200，该立）",
          riichi.should_riichi(_state(_TWO_SIDED), 27, 2, 50), True)
    #: **2026-12-09 23:36 起 `extra_han` 默认 0.70**：4 番 50 符不再是「满贯立直还是
    #: 满贯、不涨点」——一发 + 里宝的期望番让它有跳出满贯的机会，EV 转正。
    #: 旧口径（`extra_han=0`）下仍然拦，单独钉一条，别让这条知识丢了。
    check("4 番 50 符放行（extra_han=0.70 给了跳出满贯的期望）",
          riichi.should_riichi(_state(_TWO_SIDED), 27, 4, 50), True)
    _bak_cfg = riichi.current()
    try:
        riichi.configure(cfg=riichi.RiichiConfig(extra_han=0.0,
                                                 tsumo_share=0.0))
        check("  旧口径（extra_han=0）仍拦下",
              riichi.should_riichi(_state(_TWO_SIDED), 27, 4, 50), False)
    finally:
        riichi.configure(cfg=_bak_cfg)
    check("4 番 30 符放行（7,700 起跳）",
          riichi.should_riichi(_state(_TWO_SIDED), 27, 4, 30), True)

    print("\n加权枚数：只用来估 `eff`，不再拦截")
    #: **2026-12-09 21:2x 起这一节测的东西变了。** 原来 `skip_max_tiles` 是一道
    #: 拦截闸（「加权枚数不够就不立」），现在删掉了——`total` 只负责给
    #: `winrate.prob` 一个「等效枚数」。所以这里不再断言「拦 / 放」，改断言
    #: `total` 和 `eff` 算得对，外加一条「确实没有枚数闸了」。
    #:
    #: 仍然**关掉第 3 道 EV 判据**：不关的话「放行」那几条会被
    #: `p × Δ点数 ≥ (1−p) × 1000` 拦掉，那是另一件事，EV 判据在上一段单独测。
    riichi.configure(cfg=RiichiConfig(enabled=True, use_winrate=False))
    check("两面 8 张放行", riichi.should_riichi(_state(_TWO_SIDED), 27, 3), True)
    #: 2s 是「二」，`TENPAI_KIND_WEIGHT[2] = 1.0829`。剩 2 张 → 2.1658。
    v = riichi.verdict(_state(_NUM_TANKI, seen=[19]), 27, 2)
    check("数牌单骑剩 2 张 total = 2.166", round(v["total"], 3), 2.166)
    check("  eff = 2.1658（不取整）", v["eff"], 2.1658)
    # 2s 只剩 1 张 → 1.0829。**也放行**——枚数闸已经删了。
    v = riichi.verdict(_state(_NUM_TANKI, seen=[19, 19]), 27, 2)
    check("数牌单骑剩 1 张 total = 1.083", round(v["total"], 3), 1.083)
    check("  eff = 1.0829", v["eff"], 1.0829)
    check("  而且不再被枚数拦下（`skip_max_tiles` 闸已删）",
          riichi.should_riichi(_state(_NUM_TANKI, seen=[19, 19]), 27, 2), True)
    #: 东在测试里既是自风又是场风 → 「连风」，`TENPAI_KIND_WEIGHT[14] = 1.4227`。
    #: 剩 2 张 → 2.8454。
    v = riichi.verdict(_state(_HONOR_TANKI, seen=[27]), 19, 2)
    check("字牌单骑剩 2 张 total = 2.845", round(v["total"], 3), 2.845)
    check("  eff = 2.8454（不取整）", v["eff"], 2.8454)
    # 东只剩 1 张 → 1.4227。
    v = riichi.verdict(_state(_HONOR_TANKI, seen=[27, 27]), 19, 2)
    check("字牌单骑剩 1 张 total = 1.423", round(v["total"], 3), 1.423)
    check("  eff = 1.4227", v["eff"], 1.4227)

    print("\n权重算得对")
    st = _state(_TWO_SIDED, seen=[18, 18, 21])
    left = _left(st, 27)
    check("1s（一）2 张 × 1.601", left[18], 3.131)
    check("4s（四）3 张 × 0.913", left[21], 2.676)
    check("合计 5.807", round(sum(left.values()), 3), 5.807)
    check("东（连风）3 张 × 1.4227", _left(_state(_HONOR_TANKI), 19)[27],
          round(3 * 1.4227, 3))

    #: **七张字牌各按自己的 `tile_kind` 取权重，没有一个落进数牌那 9 档。**
    #:
    #: 这条钉子来自一个真 bug：`tile_weight` 曾经只判 `2 <= t % 9 <= 6`，而字牌的
    #: `t % 9` 照样算得出值——西(29)→2、北(30)→3、白(31)→4、发(32)→5、中(33)→6，
    #: **五张全落进 3~7 区间**，被打了单骑折扣。东(27 % 9 == 0)、南(=1) 恰好逃过。
    #:
    #: 现在换成 15 档表，钉子的形状也变了：不再是「一律同一个数」，而是**每张字牌
    #: 都拿到字牌那五档之一**。哪天有人在 `tile_kind` 里写错风牌归属，东会从
    #: 1.4227 掉到 2.200（客风）或 1.958（三元），这几条会红。
    print("\n七张字牌各按自己的 kind 取权重")
    for _t, _name in zip(range(27, 34), "东南西北白发中"):
        _hand = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 9, _t, 19]
        _kind = riichi.tile_kind(_t, 27, 27)
        _w = riichi.TENPAI_KIND_WEIGHT[_kind]
        check(f"{_name}单骑 kind={_kind} × {_w:.3f}",
              _left(_state(_hand), 19)[_t], round(3 * _w, 3))
    #: 单骑吊西风（客风 2.200）：西已在牌河 1 张、自己手里 1 张 → 剩 2 张 × 2.200。
    _v = riichi.verdict(_state([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 9, 29, 19],
                               seen=[29]), 19, 2)
    check("  单骑吊西风 total = 4.376（修 bug 前 0.62）", round(_v["total"], 3), 4.376)

    print("\n五·赤未见：赤没露面时，这种五的权重更高")
    #: 1m2m3m 4m5m6m 7m8m9m 1p1p1p 5p + 东，打东之后听 5p 单骑（剩 3 张）。
    #: **单骑的牌不能和前面的顺子撞**——`456m` 里已经有一张 5m 了。
    #: `RED_FIVE_HIDDEN = 0.8686` 对它、`TENPAI_KIND_WEIGHT[5] = 0.7337` 对普通五。
    #: 两者之比 1.184，就是标定出来的「五·赤未见」倍数（四折 1.059~1.241）。
    _FIVE_TANKI = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 9, 13, 27]
    _v = riichi.verdict(_state(_FIVE_TANKI), 27, 2)
    check("赤未见 total = 3 × 0.8686", round(_v["total"], 3), round(3 * 0.8686, 3))
    #: 赤已露面 → 走普通五那档（0.7337）。
    _v = riichi.verdict(_state(_FIVE_TANKI, red_seen=[13]), 27, 2)
    check("赤已见 total = 3 × 0.7337", round(_v["total"], 3), round(3 * 0.7337, 3))
    #: 赤在自己手里 → 也算已见。起手手牌不产生 `pai` 事件，这条不单列就会把
    #: 「自己拿赤五在听五」误算成「赤还在外面」（占听五样本 28%）。
    _v = riichi.verdict(_state(_FIVE_TANKI, hand_red=[13]), 27, 2)
    check("赤在自己手里 total = 3 × 0.7337", round(_v["total"], 3),
          round(3 * 0.7337, 3))

    print("\n宝牌待牌打折")
    #: 指示牌是北(30) → 宝牌是东(27)。东单骑剩 3 张，**这 3 张全是宝牌待牌**：
    #: `dora_scale = (1+3)^(−0.196/0.66) = 4^−0.297 ≈ 0.6625`。
    #: 指数换算的理由见 `riichi.DORA_WAIT_DELTA`——数据模型给的是 `log1p` 形式，
    #: 而 `prob` 只给 `eff` 乘一次 0.66。
    _scale = 4 ** (riichi.DORA_WAIT_DELTA / 0.66)
    _v = riichi.verdict(_state(_HONOR_TANKI, dora=[30]), 19, 2)
    check("东是宝牌：total = 3 × 1.4227 × 0.6625",
          round(_v["total"], 3), round(3 * 1.4227 * _scale, 3))
    #: 对照：同一手不把东当宝牌。
    _v = riichi.verdict(_state(_HONOR_TANKI), 19, 2)
    check("  不是宝牌时 total = 4.268", round(_v["total"], 3), 4.268)

    print("\n振听是减分，不是打折")
    st = _state(_TWO_SIDED, seen=[18, 18, 21], river=[18])
    left = _left(st, 27)
    # `remaining_tiles` 已经不看振听了——逐张折扣那个形状被数据否掉了
    check("待牌权重不受振听影响", left[18], 3.131)
    check("合计仍是 5.807", round(sum(left.values()), 3), 5.807)
    # 5.807 − 4.0 = 1.807。**不再被拦**（枚数闸已删），扣分只反映在 eff 上。
    _v = riichi.verdict(st, 27, 2)
    check("振听之后 total = 1.807", round(_v["total"], 3), 1.807)
    check("  eff = 1.807（不取整）", round(_v["eff"], 3), 1.807)
    # 东剩 3 张（一张没见、自己手里 1 张）：3 × 1.4227 = 4.268，减 4.0 = 0.314。
    # **这一条就是「强听牌的振听仍然成立」**——固定扣分才做得出这个形状。
    _v = riichi.verdict(_state(_HONOR_TANKI, seen=[], river=[27]), 19, 2)
    check("字牌剩 3 张即使振听 total = 0.268", round(_v["total"], 3), 0.268)
    _v = riichi.verdict(_state(_HONOR_TANKI, seen=[]), 19, 2)
    check("同一手不振听 total = 4.268", round(_v["total"], 3), 4.268)

    print("\n参数可调")
    #: **已删的六道软闸不再有「传了没反应」这种钉子。** `skip_han` / `skip_fu` /
    #: `skip_fu_han` / `skip_max_tiles` / `honor_weight` / `terminal_weight` /
    #: `middle_weight` / `tanki_middle_scale` 这八个字段 2026-12-10 从
    #: `RiichiConfig` 删掉了，传进去会直接 `TypeError`——比「静默传了不生效」更早
    #: 暴露，所以不需要钉子。这里只钉还剩的那条真的活着的换算。
    riichi.configure(cfg=RiichiConfig(enabled=True, use_winrate=False))
    _v = riichi.verdict(_state(_HONOR_TANKI, seen=[27]), 19, 2)
    check("默认权重：字牌单骑剩 2 张 total = 2.845", round(_v["total"], 3), 2.845)

    print("\n`eff` 下限 0.01：负数和 0 都不会撞上「不知道」那个哨兵")
    #: **2026-12-09 21:34 定稿。** `winrate.prob()` 把 `eff <= 0` 当「不知道，
    #: 不做修正」的哨兵（不是「一张牌都没有」），所以任何落到 0 以下的 `total`
    #: 都必须先抬到一个极小的正数——否则最窄的听牌反而拿到未打折的标准和率。
    #:
    #: 下限取 **0.01**，和 `EFF_RATIO_CAP` 的下限同一个数。`eff = 0.01` 的
    #: `ratio` 是 `(0.01/6)^0.66 = 0.0147`，本身就不触底，所以那一头现在实际
    #: 不参与计算——它只是个「别撞 0」的保底。
    riichi.configure(cfg=RiichiConfig(enabled=True, use_winrate=False))
    #: 东 1 枚残（1.4227）− 振听 4.0 = −2.562。
    _v = riichi.verdict(_state(_HONOR_TANKI, seen=[27, 27], river=[27]), 19, 2)
    check("字牌 1 枚残 + 振听 total = −2.577", round(_v["total"], 3), -2.577)
    check("  eff 抬到 0.01（不是 -2.577，也不是 0）", _v["eff"], 0.01)

    print("\n`extra_han`：立直除 +1 番外还能拿里宝 + 一发")
    #: **2026-12-09 23:1x。** 实测（600 份 human_new、1,695 次立直和牌）：一发率
    #: **28.3%**（已排除中途鸣牌）、里宝平均 1.06 张指示牌（≈0.42 番），合计 **0.70 番**。
    #: 原来 `gain` 只算 `hand_points(han+1) − hand_points(han)`，那 0.70 番一分没进，
    #: 低番窄听的 `gain` 只有真值的 59%——这就是「窄听 × 低番双杀」的算术来源。
    from mjbot.score import hand_points as _hp

    for _h in (1, 2, 3):
        _a = riichi._points_at(_h, 30, False)
        _b = _hp(_h, 30, is_oya=False, is_tsumo=False)["total"]
        check(f"整数番 {_h} 的插值 = hand_points", _a, _b)
    _lo = _hp(2, 30, is_oya=False, is_tsumo=False)["total"]
    _hi = _hp(3, 30, is_oya=False, is_tsumo=False)["total"]
    _mid = riichi._points_at(2.5, 30, False)
    check("2.5 番落在 2、3 番之间", _lo < _mid < _hi, True)
    #: **台阶上不涨点的档位不能凭空造增益**：`nxt − base = 0` 时插值原样返回
    #: floor 的点数。50 符、子家荣和：4 番 = 5 番 = 满贯 8,000；6 番 = 7 番 =
    #: 跳满 12,000。`extra_han` 进 5.7 番时 8,000 + 0.7 × 4,000 = 10,800（真涨），
    #: 进 4.7 / 6.7 番时一分不加。
    check("4.7 番不涨点（满贯 → 满贯）", riichi._points_at(4.7, 50, False), 8000)
    check("5.7 番跨台阶有收益（满贯 → 跳满）",
          riichi._points_at(5.7, 50, False), 10800)
    check("6.7 番不涨点（跳满 → 跳满）", riichi._points_at(6.7, 50, False), 12000)

    _s = _state(_TWO_SIDED)
    _g0 = riichi._worth_detail(
        _s, 1, 30, 8.0, RiichiConfig(extra_han=0.0, tsumo_share=0.0))[2]
    _g1 = riichi._worth_detail(
        _s, 1, 30, 8.0, RiichiConfig(extra_han=0.70, tsumo_share=0.0))[2]
    check("extra_han=0：1 番 30 符的 gain = 1000", _g0, 1000)
    #: `_points_at(2.70) = 2000 + 0.70 × 1900 = 3330`，减掉 1 番的 1000 得 2330。
    check("extra_han=0.70：同一手 gain 涨到 2330", _g1, 2330)
    _p0 = riichi._worth_detail(
        _s, 1, 30, 8.0, RiichiConfig(extra_han=0.0, tsumo_share=0.0))[1]
    _p1 = riichi._worth_detail(
        _s, 1, 30, 8.0, RiichiConfig(extra_han=0.70, tsumo_share=0.0))[1]
    check("extra_han 不动 p（只动 gain）", _p0, _p1)

    print("\n`MJ_RIICHI_EXTRA_HAN`：env 读入（默认 0.70）")
    import os
    _old = os.environ.get("MJ_RIICHI_EXTRA_HAN")
    try:
        os.environ["MJ_RIICHI_EXTRA_HAN"] = "0.7"
        check("0.7", riichi._extra_han_from_env(), 0.7)
        os.environ["MJ_RIICHI_EXTRA_HAN"] = "0"
        check("显式 0 能退回旧行为", riichi._extra_han_from_env(), 0.0)
        os.environ["MJ_RIICHI_EXTRA_HAN"] = "abc"
        check("非法值回默认 0.70", riichi._extra_han_from_env(), 0.70)
        del os.environ["MJ_RIICHI_EXTRA_HAN"]
        check("未设回默认 0.70", riichi._extra_han_from_env(), 0.70)
    finally:
        if _old is None:
            os.environ.pop("MJ_RIICHI_EXTRA_HAN", None)
        else:
            os.environ["MJ_RIICHI_EXTRA_HAN"] = _old

    print("\n`tsumo_share`：立直和牌里有 49.1% 是自摸")
    #: **2026-12-09 23:36。** 默认 0 = 只算荣和。1 番 30 符是暗听平和：
    #: 荣和 Δ 1,000、自摸 Δ 1,200（立直后 30 符必是平和形 → 自摸 20 符），
    #: 0.491 加权 = 0.509×1000 + 0.491×1200 = **1,098**。
    _st = _state(_TWO_SIDED)
    _g_ron = riichi._worth_detail(_st, 1, 30, 8.0,
                                  RiichiConfig(extra_han=0.0,
                                               tsumo_share=0.0))[2]
    _g_mix = riichi._worth_detail(
        _st, 1, 30, 8.0, RiichiConfig(extra_han=0.0, tsumo_share=0.491))[2]
    check("share=0 时与原来逐位相同", _g_ron, 1000)
    check("share=0.491：1000 → 1098", _g_mix, 1098)
    #: 叠加 extra_han=0.70：荣和 2,330、自摸 2,950 → **2,634**。
    _g_both = riichi._worth_detail(
        _st, 1, 30, 8.0,
        RiichiConfig(extra_han=0.70, tsumo_share=0.491))[2]
    check("extra_han=0.70 + share：2634", _g_both, 2634)
    _p_a = riichi._worth_detail(_st, 1, 30, 8.0,
                                RiichiConfig(tsumo_share=0.0))[1]
    _p_b = riichi._worth_detail(
        _st, 1, 30, 8.0, RiichiConfig(tsumo_share=0.491))[1]
    check("tsumo_share 不动 p", _p_a, _p_b)
    #: **「10 符换 1 番」**（用户 2026-12-09 23:5x）：暗听 40 符 2 番的发 dora1，
    #: 立直荣和 40 符 3 番 = 5,200，立直自摸 **30 符 4 番 = 7,900**（不是 40 符
    #: 4 番的 8,000）；暗听自摸本身是 30 符 3 番 = 4,000（庄家那份 2,000）。
    #: 加权：0.509 × 2,600 + 0.491 × 3,900 = **3,238**。
    _g40 = riichi._worth_detail(
        _st, 2, 40, 8.0, RiichiConfig(extra_han=0.0, tsumo_share=0.491))[2]
    check("40 符按 30 符自摸：3238", _g40, 3238)

    print("\n`potential_gain`：拒听期权（2026-12-11 从占位改成查表）")
    #: 表值 = 「不立 − 立直」的局收支差（全量语料，剔除晚点立）。负 = 拒听更差。
    check("表 7 番 × 7 巡", (len(riichi.POTENTIAL_DELTA),
                            len(riichi.POTENTIAL_DELTA[0])), (7, 7))
    check("0 番 1~3 巡", riichi._potential_value(_st, 0, 30, 1), -2466)
    check("0 番 15+ 巡", riichi._potential_value(_st, 0, 30, 15), -1130)
    check("1 番 4~6 巡", riichi._potential_value(_st, 1, 30, 5), -1737)
    check("3 番 9~10 巡", riichi._potential_value(_st, 3, 30, 9), -2151)
    check("6 番+ 7~8 巡转正", riichi._potential_value(_st, 7, 30, 8), 1917)
    check("han 20 归 6 番+", riichi._potential_value(_st, 20, 30, 20), 3401)
    check("han 负数夹到 0 档", riichi._potential_value(_st, -1, 30, 1), -2466)
    #: **2026-12-11 05:3x 起两项都接线**（4×4 网格确认是噪声平原，取直觉值）。
    check("默认已接线", (RiichiConfig().potential_gain,
                       RiichiConfig().threat_cost), (0.9, 850.0))
    #: 接线之前这里的断言是「默认 0 → 判据逐位不变」。现在默认不为 0，
    #: 改成验「置 0 是干净的关断」：这一项完全不进 `right`。
    _off = RiichiConfig(potential_gain=0.0, threat_cost=0.0)
    _ok0 = riichi._worth_detail(_st, 1, 30, 8.0, _off)[0]
    #: 表值是负的（拒听更差）→ `right` 被减小 → 判据转向立直。
    #: 负权重不生效（`if cfg.potential_gain > 0.0`），等于这一项置 0。
    _okp = riichi._worth_detail(_st, 1, 30, 8.0,
                                RiichiConfig(potential_gain=1.0,
                                             threat_cost=0.0))[0]
    _okn = riichi._worth_detail(_st, 1, 30, 8.0,
                                RiichiConfig(potential_gain=-1.0,
                                             threat_cost=0.0))[0]
    check("负表值让判据转向立直", _okp, True)
    check("负权重被忽略（等于只关这一项）", _okn, _ok0)

    print("\n`_stress`：场况危险度（复用 `meld` 0.9.67 那一套，立直恒 0.85）")
    _base = dict(me=0, oya=0, turn=0, hand=list(_TWO_SIDED),
                 melds=[[], [], [], []], river=[[], [], [], []],
                 riichi=[False] * 4, dora_markers=[])
    #: 2026-12-16 按巡细化：0 巡（牌河为空）门清是 0.01%，不是四段表 0–5 巡的均值 0.3%。
    check("全家门清 0 巡（另三家各 0.01%）",
          round(riichi._stress(SimpleNamespace(**_base)), 2), 0.0)
    _d1 = dict(_base, riichi=[False, True, False, False])
    check("单家立直 ≈ 0.85",
          round(riichi._stress(SimpleNamespace(**_d1)), 2), 0.85)
    _d2 = dict(_base, riichi=[False, True, True, False])
    check("两家立直 ≈ 0.978",
          round(riichi._stress(SimpleNamespace(**_d2)), 2), 0.98)

    print("\n`threat_cost`：威胁越高门槛越高（2026-12-11 起默认 850）")
    _thr = SimpleNamespace(**_d1)
    _r_off = riichi._worth_detail(_thr, 3, 30, 4.0,
                                  riichi.RiichiConfig(threat_cost=0.0))
    _r_on = riichi._worth_detail(_thr, 3, 30, 4.0,
                                 riichi.RiichiConfig(threat_cost=20000.0))
    check("threat_cost=0 时照样立（3 番 30 符、4 枚）", _r_off[0], True)
    check("threat_cost 加大后在单家立直下不立", _r_on[0], False)

    print("\n`MJ_RIICHI_TSUMO_SHARE`：env 读入（默认 0.4733）")
    _old2 = os.environ.get("MJ_RIICHI_TSUMO_SHARE")
    try:
        os.environ["MJ_RIICHI_TSUMO_SHARE"] = "0.5"
        check("0.5", riichi._tsumo_share_from_env(), 0.5)
        os.environ["MJ_RIICHI_TSUMO_SHARE"] = "9"
        check("超过 1 夹到 1.0", riichi._tsumo_share_from_env(), 1.0)
        os.environ["MJ_RIICHI_TSUMO_SHARE"] = "abc"
        check("非法值回默认 0.4733", riichi._tsumo_share_from_env(), 0.4733)
        del os.environ["MJ_RIICHI_TSUMO_SHARE"]
        check("未设回默认 0.4733", riichi._tsumo_share_from_env(), 0.4733)
    finally:
        if _old2 is None:
            os.environ.pop("MJ_RIICHI_TSUMO_SHARE", None)
        else:
            os.environ["MJ_RIICHI_TSUMO_SHARE"] = _old2

    print(f"\n{ok} 项通过，{fail} 项失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
