"""风格层：断幺改 kind、混一色改 suit，**符号方向单独钉死**。

    python tests/test_style.py

符号是这个模块最容易写反的地方：正的 `kind` / `suit` 读作「更想打出去」。写反了
「留中张打幺九」会变成「死守幺九、赶着打中张」，而且顺位照样有变化，从结果上看
不出来。所以这里有一条拿 `score_option` 真打分对拍的测试。
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot import style
from mjbot.rule import DEFAULT_WEIGHTS, Weights, score_option
from mjbot.style import StyleConfig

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


def _state(hand, markers=(), melds=None, red=0, me=0, seat=0, rnd=0, seen=()):
    return SimpleNamespace(
        me=me,
        hand=list(hand),
        melds=melds if melds is not None else [[], [], [], []],
        dora_markers=list(markers),
        my_red=red,
        seat_wind=lambda p: seat,
        round_wind=lambda: rnd,
        all_seen=lambda: list(seen),
    )


#: 4m5m5m6m7m8m 1p2p3p 1s2s3s 东。宝牌 5m 两张（指示牌 4m）。
_TANYAO_HAND = [3, 4, 4, 5, 6, 7, 9, 10, 11, 18, 19, 20, 27]

#: 万 5 张、筒 4 张、索 4 张，没有字牌。
_HONITSU_HAND = [0, 2, 4, 6, 8, 9, 11, 13, 15, 18, 20, 22, 24]

#: 万 5 张、筒 3 张、索 3 张、白板两张（三元那档成了对子）。
_HONITSU_PAIR = [0, 2, 4, 6, 8, 9, 11, 13, 31, 31, 18, 20, 22]

#: 万 5 张、筒 2 张、索 4 张、南（客风，自风与场风都是东）一张、白板一张。
_HONITSU_MIXED = [0, 2, 4, 6, 8, 9, 11, 18, 20, 22, 24, 28, 31]


def test_default_off():
    print("\n【默认关着】")
    cfg = StyleConfig()
    check("默认关", cfg.enabled, False)
    check("关着时 patch 返回 None", style.patch(_state(_TANYAO_HAND), cfg), None)
    check("关着时 intent 返回 None", style.intent(_state(_TANYAO_HAND), cfg), None)
    check("mode 写错要报错",
          _raises(lambda: StyleConfig(mode="chinitsu")), True)


def test_tanyao():
    print("\n【断幺】")
    cfg = StyleConfig(enabled=True, mode="tanyao")
    st = _state(_TANYAO_HAND, markers=[3])      # 指示牌 4m → 宝牌 5m，手上有两张
    check("宝牌够就奔断幺", style.intent(st, cfg), "tanyao")

    kind, suit, kn = style.patch(st, cfg)
    check("断幺只改 kind", suit, None)
    # **这一条是符号**：正的读作「更想打出去」。1/9 和字牌必须为正，中张必须为负。
    check("一 9 想打出去", kind[1] > 0, True)
    check("九 想打出去", kind[9] > 0, True)
    check("字牌想打出去", kind[11] > 0, True)
    check("中张要留着（负）", kind[5] < 0, True)
    check("中张要留着（负，七）", kind[7] < 0, True)
    check("幺九比中张狠", abs(kind[1]) > abs(kind[5]), True)

    # 宝牌不够就不奔
    st1 = _state(_TANYAO_HAND, markers=[14])    # 指示牌 6p → 宝牌 7p，手上没有
    check("宝牌不够不奔", style.intent(st1, cfg), None)
    check("不奔时 patch 是 None", style.patch(st1, cfg), None)


def test_honitsu():
    print("\n【混一色】")
    cfg = StyleConfig(enabled=True, mode="honitsu")
    st = _state(_HONITSU_HAND)
    check("万最多就染万", style.intent(st, cfg), "honitsu")

    kind, suit, kn = style.patch(st, cfg)
    check("混一色两份都给", (kind is not None, suit is not None), (True, True))
    check("万是三格里第一格", len(suit), 3)
    check("目标色（万）拉负", suit[0] < 0, True)
    check("另外两色拉正", (suit[1] > 0, suit[2] > 0), (True, True))

    # **字牌看的是「见过没有」，不是客风还是役牌。**
    # 生张打出去有风险，排到别的花色数牌之后；场上见过的就是安全浮牌，早点打掉。
    st_pair = _state(_HONITSU_PAIR)
    k2, s2, _n_pair = style.patch(st_pair, cfg)
    check("对子字牌要留（负）", k2[15] < 0, True)
    check("另外两色拉正", (s2[1] > 0, s2[2] > 0), (True, True))

    # 南是客风（自风场风都是东），白是三元，两张都是生张。
    st_live = _state(_HONITSU_MIXED)
    k3, s3, _n_live = style.patch(st_live, cfg)
    check("生张字牌比别色数牌晚打（客风）", k3[11] < s3[1], True)
    check("生张字牌比别色数牌晚打（三元）", k3[15] < s3[1], True)
    check("生张字牌还是要打（正）", k3[15] > 0, True)

    # 同样的手牌，但这两张场上都见过了。
    st_seen = _state(_HONITSU_MIXED, seen=[28, 31])
    k4, s4, _n_seen = style.patch(st_seen, cfg)
    check("见过的字牌比别色数牌早打", k4[11] > s4[1], True)
    check("见过的字牌比生张更急", k4[11] > k3[11], True)
    check("数牌那侧交给 suit，不插手", all(k == 0 for k in k4[1:10]), True)

    # 某项不够 5 张就不奔
    st1 = _state([0, 9, 18, 27, 1, 10, 19, 28, 2, 11, 20, 29, 3])
    check("没有一种花色到 5 张就不奔", style.intent(st1, cfg), None)

    # 染筒而不是万
    st2 = _state([9, 10, 11, 12, 13, 0, 3, 6, 18, 21, 24, 27, 28])
    s2 = style.patch(st2, cfg)
    check("筒最多就染筒", s2[1][1] < 0 and s2[1][0] > 0, True)

def test_chiitoi():
    """七对子只能走 `kind_n`——`kind` 分不出「对子里的 3m」和「孤张 3m」。"""
    print("\n【七对子】")
    cfg = StyleConfig(enabled=True, mode="chiitoi")
    # 0/9/18/27 各一对（1m 1m 1p 1p 1s 1s 东东）+ 5 张散牌
    st = _state([0, 0, 9, 9, 18, 18, 27, 27, 2, 4, 6, 11, 20])
    check("四个对子就奔七对子", style.intent(st, cfg), "chiitoi")

    kind, suit, kn = style.patch(st, cfg)
    check("七对子不动 kind", kind, None)
    check("七对子不动 suit", suit, None)
    check("对子档（kind_n=0）要留（负）", kn[0] < 0, True)
    check("孤张档要打（正）", kn[3] > 0, True)
    check("对子比孤张狠", abs(kn[0]) > abs(kn[3]), True)
    check("字牌孤张也要打（正）", kn[9] > 0, True)

    # 三个对子不够（默认 min_pairs=4）
    st3 = _state([0, 0, 9, 9, 18, 18, 2, 4, 6, 8, 11, 13, 20])
    check("三个对子不奔", style.intent(st3, cfg), None)
    check("不奔时 patch 是 None", style.patch(st3, cfg), None)

    # 门槛是配置项，抬到 5 就不奔
    cfg5 = StyleConfig(enabled=True, mode="chiitoi", min_pairs=5)
    check("门槛抬到 5 就不奔", style.intent(st, cfg5), None)

    # **副露一条就不做**——七对子要求门清，这是规则不是权重。
    melds = [[{"kind": "pon", "open": True, "tiles": [27, 27, 27]}], [], [], []]
    st_meld = _state([0, 0, 9, 9, 18, 18, 2, 4, 6, 11], melds=melds)
    check("有副露就不奔", style.intent(st_meld, cfg), None)

    # bias 缩放
    cfg_hi = StyleConfig(enabled=True, mode="chiitoi", bias=6.0)
    _k, _s, kn_hi = style.patch(st, cfg_hi)
    check("bias 加倍，权重也加倍", round(kn_hi[0] / kn[0], 6), 2.0)


def test_suit_scoring():
    """拿 `score_option` 真打分：suit 偏向万的时候该打筒，不是打万。"""
    print("\n【suit 在打分里是减分项】")

    def opt(tile):
        return SimpleNamespace(effective=2.0, is_drawn=False, n_dora=0,
                               is_red=False, tile_kind=0, danger=(), tile=tile)

    zero_kind = (0.0,) * 16
    w = Weights(kind=zero_kind, suit=(-6.0, 3.0, 3.0))   # 留万、打筒索
    man, pin = opt(0), opt(9)
    check("留万的时候万的分更低", score_option(man, w) < score_option(pin, w), True)

    w2 = Weights(kind=zero_kind, suit=(3.0, -6.0, 3.0))  # 反过来
    check("留筒的时候筒的分更低", score_option(pin, w2) < score_option(man, w2), True)

    plain = Weights(kind=zero_kind)
    check("suit 全 0 时两张同分", score_option(man, plain) == score_option(pin, plain), True)


def test_guards():
    print("\n【护栏】")
    check("suit 要 3 格", _raises(lambda: Weights(suit=(1.0, 2.0))), True)
    check("suit 要有限数", _raises(lambda: Weights(suit=(0.0, float("nan"), 0.0))), True)
    check("默认 suit 全 0", DEFAULT_WEIGHTS.suit, (0.0, 0.0, 0.0))
    check("有 suit 就不算纯牌效",
          Weights(kind=(0.0,) * 16, suit=(1.0, 0.0, 0.0)).is_pure_eff(), False)
    check("bias 不能是 0", _raises(lambda: StyleConfig(bias=0.0)), True)


def test_wiring():
    """接线：不带 state 时 `_plan_weights` 和以前逐位相同。"""
    print("\n【接线】")
    from mjbot import act, rule, value
    from mjbot.planner import OPEN_PLAN

    #: **value 层要临时关掉**（2026-12-10 23:4x，0.9.141）。它落默认之后
    #: `_plan_weights` 会把 `Weights.value` 自动填成 3.0，`_plan_weights` 就
    #: 不再等于 `DEFAULT_WEIGHTS` 了。那个副作用归 value 层，不归 style。
    value.configure(cfg=value.ValueConfig(enabled=False))
    try:
        check("不带 state 时不动 kind / suit",
              act._plan_weights(OPEN_PLAN), rule.DEFAULT_WEIGHTS)
        check("带上中性场况也不动",
              act._plan_weights(OPEN_PLAN, _state([0] * 13)), rule.DEFAULT_WEIGHTS)
    finally:
        value.reset()


def _raises(fn) -> bool:
    try:
        fn()
    except (TypeError, ValueError):
        return True
    return False


if __name__ == "__main__":
    test_default_off()
    test_tanyao()
    test_honitsu()
    test_chiitoi()
    test_suit_scoring()
    test_guards()
    test_wiring()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    sys.exit(0 if fail == 0 else 1)
