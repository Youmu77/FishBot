"""赤宝牌：状态层怎么记、打分怎么分、打哪一张、发出去的牌名怎么标。

四条要盯住的：

    1. `red_kinds` / `hand_red_kinds` / `drawn_red` 有没有跟上事件
    2. 普通宝和赤五的权重**能不能分开调**（合起来就调不动了）
    3. 平手时先打普通的那张
    4. **副露的 `consumed` / `pai` 也得写赤**——种类 id 里赤和普通五是同一个数，
       所以这一步不会自己「对」：暗杠四张五必含赤、加杠那张可能是赤、
       别人的赤五被吃碰时要照写。漏了它，本地看不出来（`run_env` 是从引擎的
       legal 里挑原生 action 再发），真 host 上就是一张不存在的牌。

    python tests/test_dora.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot.feat import extract
from mjbot.rule import (DiscardOption, Weights, choose_option,
                        score_option)
from mjbot.state import GameState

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


def fresh(tehai, dora_marker="1p", me=0):
    """开一局，手牌给定（13 张），其余三家是 ?。"""
    s = GameState()
    s.apply({"type": "start_game", "id": me})
    s.apply({
        "type": "start_kyoku", "bakaze": "E", "kyoku": 1, "honba": 0,
        "kyotaku": 0, "oya": 0, "dora_marker": dora_marker,
        "scores": [25000] * 4,
        "tehais": [tehai if i == me else ["?"] * 13 for i in range(4)],
    })
    return s


def opt(tile=4, eff=10, n_dora=0, is_red=False, drawn=False, tile_kind=None):
    if tile_kind is None:
        tile_kind = tile % 9 + 1 if tile < 27 else 11
    return DiscardOption(tile=tile, shanten=1, effective=eff,
                         is_drawn=drawn, n_dora=n_dora, is_red=is_red,
                         tile_kind=tile_kind)


# ── 一、状态层记不记得住 ==


def test_state_tracks_red():
    print("\n【状态层：红五是哪几个种类】")
    s = fresh(["1m", "2m", "3m", "4m", "5mr", "5m",
               "7m", "8m", "9m", "1p", "2p", "3p", "4p"])
    check("手里有赤五（5m）", s.red_kinds, {4})
    check("赤五数量是 1", s.my_red, 1)
    check("别的种类没有赤", 0 in s.red_kinds, False)

    s.apply({"type": "tsumo", "actor": 0, "pai": "5pr"})
    check("摸到赤五（5p）", s.drawn_red, True)
    check("drawn 只有种类 id（5p=13）", s.drawn, 13)
    check("red_kinds 多了一个种类", s.red_kinds, {4, 13})

    s.apply({"type": "dahai", "actor": 0, "pai": "5pr"})
    check("打掉赤五后 drawn_red 清掉", s.drawn_red, False)
    check("red_kinds 少一个", s.red_kinds, {4})

    # 摸普通牌不该影响
    s.apply({"type": "tsumo", "actor": 0, "pai": "9s"})
    check("摸普通牌 drawn_red 是 False", s.drawn_red, False)
    check("red_kinds 不动", s.red_kinds, {4})


# ── 二、打分：普通宝和赤五各算各的 ==


def test_score_splits():
    print("\n【打分：普通宝和赤五分两条线】")
    #: **`shanten` / `shanten_std` 显式清零**：这一节只测宝牌和赤五两项，而
    #: 2026-12-13 起 `Weights()` 默认带 `shanten=2.0`，会把 `opt()` 的
    #: `shanten=1` 扣成 −2.0，和被测项混在同一份基准分里。
    w = Weights(shanten=0.0, shanten_std=0.0, kind=(0.0,) * 16)
    #: `opt()` 的 eff=10，而且 kind_n 默认 −1（不查那张表），所以基准分就是 10 张进张
    base = w.eff * 10
    check("普通五（不是宝）", score_option(opt(), w), base)
    check("赤五（不带普通宝）", score_option(opt(is_red=True), w), base + w.red)
    wd = w.dora[5]                                # 5m 的 tile_kind = 5
    check("普通宝一重", score_option(opt(n_dora=1), w), base + wd)
    check("赤五 + 普通宝（双宝）",
          score_option(opt(n_dora=1, is_red=True), w), base + w.red + wd)
    check("杠后双宝（n_dora=2）", score_option(opt(n_dora=2), w), base + 2 * wd)

    # 分开调：赤五更该留，就把它压得更狠
    w2 = Weights(dora=(0.0,) + (-1.0,) * 15, red=-5.0,
                 shanten=0.0, shanten_std=0.0, kind=(0.0,) * 16)
    b2 = w2.eff * 10
    check("普通宝权重轻 → 只扣 1", score_option(opt(n_dora=1), w2), b2 - 1.0)
    check("赤五权重重 → 扣 5", score_option(opt(is_red=True), w2), b2 - 5.0)
    check("两者能拉开差距",
          score_option(opt(n_dora=1), w2) - score_option(opt(is_red=True), w2), 4.0)

    # dora 表按下标 tile_kind 查：5m（5）与连风（14）可以分别设
    dt = [0.0] * 16
    dt[5] = -2.0
    dt[14] = -0.5
    w3 = Weights(dora=tuple(dt), shanten=0.0, shanten_std=0.0,
                 kind=(0.0,) * 16)
    check("dora 按 tile_kind：5 万", score_option(opt(tile=4, n_dora=1), w3),
          base - 2.0)
    check("dora 按 tile_kind：连风",
          score_option(opt(tile=30, n_dora=1, tile_kind=14), w3), base - 0.5)
    check("dora 表仍乘重数：连风双宝",
          score_option(opt(tile=30, n_dora=2, tile_kind=14), w3), base - 1.0)


# ── 三、打哪一张 ==


def test_pick_plain_first():
    print("\n【同有普通五和赤五时，打普通的】")
    pool = [opt(tile=4, is_red=True), opt(tile=4, is_red=False)]

    # 默认权重下赤五分低，自然落选
    pick = choose_option(pool, Weights())
    check("默认权重：打普通的", pick.is_red, False)

    # 把赤五权重归零，两者同分 —— 这时靠排序键兜底
    pick2 = choose_option(pool, Weights(red=0.0))
    check("同分时也打普通的", pick2.is_red, False)
    check("两者 tile 一样", pick2.tile, 4)


# ── 四、候选展开 ==


def test_options_expand():
    print("\n【候选：一张赤一张普通要展开成两个】")
    # 手里同时有 5m 和 5mr（都是种类 4）
    s = fresh(["1m", "2m", "3m", "4m", "5mr", "5m",
               "7p", "8p", "9p", "1s", "2s", "3s", "4s"])
    s.apply({"type": "tsumo", "actor": 0, "pai": "9s"})
    f = extract(s)
    fives = [o for o in f.self.options if o.tile == 4]
    check("5m 有两个候选", len(fives), 2)
    check("一个赤一个不赤", sorted(o.is_red for o in fives), [False, True])

    # 只有赤五一张时，不该拆成两个
    s2 = fresh(["1m", "2m", "3m", "5mr",
                "7p", "8p", "9p", "1s", "2s", "3s", "4s", "6s", "7s"])
    s2.apply({"type": "tsumo", "actor": 0, "pai": "9s"})
    f2 = extract(s2)
    fives2 = [o for o in f2.self.options if o.tile == 4]
    if fives2:
        check("单张赤五只有一个候选", len(fives2), 1)
        check("而且标成赤", fives2[0].is_red, True)
    else:
        check("单张赤五这张不在最优候选里（也算对）", True, True)


# ── 五、动作层：吃碰杠的牌名要标赤 ──


def test_red_from_meld_is_not_hand_red():
    print("\n【副露里的赤不算成手里的赤】")
    #: 线上 `3caefa57` 东三局：我们吃进**别人的**赤五筒（步 256），自己起手那张
    #: 赤五早就打掉了。之后摸到**普通** 5p（步 344），特征层按 `red_kinds`
    #: （含副露区）把它判成赤，`decide` 发 `5pr`；而服务器 `possible_actions`
    #: 里只有 `5p` → exact/relaxed 都不中、掉到 `kind` 档 → `KeyError: 'kind'`
    #: → 进程退出，那局被托管打完。`feat` / `act` 必须查 `hand_red_kinds`。
    s = fresh(["1m", "2m", "3m", "4m", "5m", "6m",
               "6p", "7p", "7p", "8p", "9s", "9s", "S"])
    s.apply({"type": "dahai", "actor": 0, "pai": "S"})
    s.apply({"type": "chi", "actor": 0, "target": 1, "pai": "5pr",
             "consumed": ["6p", "7p"]})                        # 吃别人的赤五
    check("副露组记下 1 张赤", s.melds[0][0]["n_red"], 1)
    check("red_kinds 含 5p（副露区也算）", 13 in s.red_kinds, True)
    check("hand_red_kinds 不含 5p（手里没有赤）", 13 in s.hand_red_kinds, False)

    s.apply({"type": "tsumo", "actor": 0, "pai": "5p"})
    f = extract(s)
    fives = [o for o in f.self.options if o.tile == 13]
    check("5p 进了候选", len(fives) >= 1, True)
    check("候选里这张普通五**不**标赤",
          all(o.is_red is False for o in fives), True)


def test_action_names_red():
    print("\n【动作层：副露的牌名必须标赤】")
    from mjbot import act

    #: **一张五一共只有 4 张，其中 1 张是赤**，所以「四张五的暗杠」必然含赤。
    #: 写成 `["5m"] * 4` 就是在说「我有四张普通五」——严格一点的 host 按牌名
    #: 扣牌会扣不出来，宽容的 host 会把赤当普通五吞掉，赤就静默消失。
    s = fresh(["5mr", "5m", "5m", "5m", "1p", "2p", "3p",
               "4s", "5s", "6s", "7p", "8p", "9p"])
    check("手里四张五", s.my_counts()[4], 4)
    check("hand_red_kinds 记到 5m", s.hand_red_kinds, {4})
    a = act._kan_action("ankan", 4, 0, s)
    check("暗杠的 consumed 有一个 5mr", a["consumed"].count("5mr"), 1)
    check("另外三张是普通五", a["consumed"].count("5m"), 3)

    #: 非五的牌不该凭空冒出赤（`RED_NAME_BY_ID` 里只有三个种类）
    a1 = act._kan_action("ankan", 0, 0, s)
    check("一万的暗杠全是普通牌名", a1["consumed"], ["1m"] * 4)

    #: 碰走的两张里含赤 → 加杠时 `pai` 是普通五，`consumed` 里那张赤要写出来
    s2 = fresh(["5mr", "5m", "5m", "1m", "2m", "3m", "1p", "2p", "3p",
                "4s", "5s", "6s", "7p"])
    s2.apply({"type": "pon", "actor": 0, "target": 1, "pai": "5m",
              "consumed": ["5mr", "5m"]})
    check("碰的组里记下 1 张赤", s2.melds[0][0]["n_red"], 1)
    check("碰走赤之后手里没有赤", s2.hand_red_kinds, set())
    check("手里还剩一张普通五", s2.hand.count(4), 1)
    a2 = act._kan_action("kakan", 4, 0, s2)
    check("加杠的 pai 是普通五", a2["pai"], "5m")
    check("consumed 里有碰进的那张赤", a2["consumed"].count("5mr"), 1)

    #: 反过来：碰走两张普通五，赤留在手里 → 加杠那张才是赤
    s3 = fresh(["5mr", "5m", "5m", "1m", "2m", "3m", "1p", "2p", "3p",
                "4s", "5s", "6s", "7p"])
    s3.apply({"type": "pon", "actor": 0, "target": 1, "pai": "5m",
              "consumed": ["5m", "5m"]})
    check("碰走两张普通五，赤还在手里", s3.hand_red_kinds, {4})
    a3 = act._kan_action("kakan", 4, 0, s3)
    check("加杠的 pai 是赤", a3["pai"], "5mr")
    check("consumed 三张都是普通五（碰里没有赤）",
          a3["consumed"], ["5m", "5m", "5m"])

    #: 暗杠之后：手牌里没了，副露组里记下那张赤
    s4 = fresh(["5mr", "5m", "5m", "5m", "1p", "2p", "3p",
                "4s", "5s", "6s", "7p", "8p", "9p"])
    s4.apply({"type": "ankan", "actor": 0,
              "consumed": ["5mr", "5m", "5m", "5m"]})
    check("暗杠后手里没有五了", s4.hand.count(4), 0)
    check("hand_red_kinds 清掉", s4.hand_red_kinds, set())
    check("副露组记 1 张赤", s4.melds[0][0]["n_red"], 1)

    #: 吃碰大明杠的 `pai` 是**别人**打的那张，赤信息在 `last_dahai_red` 上
    s5 = fresh(["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s",
                "1p", "2p", "3s", "4s"])
    s5.apply({"type": "dahai", "actor": 1, "pai": "5sr"})
    check("别人打赤五，记下", s5.last_dahai_red, True)
    s5.apply({"type": "dahai", "actor": 1, "pai": "5s"})
    check("接着打普通五，清掉", s5.last_dahai_red, False)


if __name__ == "__main__":
    test_state_tracks_red()
    test_score_splits()
    test_pick_plain_first()
    test_options_expand()
    test_red_from_meld_is_not_hand_red()
    test_action_names_red()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    sys.exit(0 if fail == 0 else 1)
