"""决策层的规则判定。

这里测的不是「打哪张」，是**哪些动作规则上允许**。这类判错了引擎会直接判非法，
那一下就是 chombo，所以每条都要有正反两例——只测反例的话，「一律拒绝」也能通过。

    python test_act.py
"""


import sys
from pathlib import Path

#: 让 `python tests/test_act.py` 和 `python -m tests.test_act` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sys

sys.path.insert(0, ".")

from mjbot.act import (_RIICHI_BET_P, _daiminkan_ok, _daiminkan_value,
                       _demand_short, _furiten, _kan_option, _riichi_reach_p,
                       _riichi_short, _score_win, decide)
from mjbot.shape import winning_tiles
from mjbot.state import GameState
from mjbot.tiles import NAMES, NAME_TO_ID as N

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


def cnt(ns):
    c = [0] * 34
    for x in ns:
        c[N[x]] += 1
    return c


def names(ids):
    return "".join(NAMES[t] for t in sorted(ids))


def mk(hand13, drawn=None, riichi=False, melds=None):
    """造一个局面。riichi 为真时把「立直时听什么」按这 13 张算好填进去。

    `drawn` 同时写进 `s.drawn`：立直中的暗杠要看「杠的是不是刚摸的那张」
    （见 `act._riichi_ankan_ok`），光把手牌凑成 14 张不带这个字段是不够的。
    """
    s = GameState()
    s.me = 0
    s.hand = [N[x] for x in hand13] + ([N[drawn]] if drawn else [])
    if drawn is not None:
        s.drawn = N[drawn]
    s.melds = [melds or []] + [[] for _ in range(3)]
    s.riichi = [riichi, False, False, False]
    if riichi:
        s.riichi_waits = set(winning_tiles(cnt(hand13), 4))
    return s


def kind(kan):
    return None if kan is None else kan["type"]


def open_tenpai_state(turn=11):
    """碰 5p 就听牌、但听的全是无役——`efea5834` 东2局1本场那一手。

    手牌里那张 **9s 是幺九**，碰完 `3s3s4s5s6p7p7s8p8s9s` 听 3s/6s，断幺九不成立、
    也没有别的役，等于「听了但和不了」。旧判据只有 `d_speed` 在推，`V=2.925`
    过了门槛 2.60，于是就碰了。
    """
    s = GameState()
    s.apply({"type": "start_game", "id": 0})
    s.apply({"type": "start_kyoku", "bakaze": "E", "kyoku": 2, "honba": 1,
             "kyotaku": 0, "oya": 1, "dora_marker": "9m",
             "scores": [25000] * 4,
             "tehais": [["3s", "3s", "4s", "5p", "5p", "5s", "6p", "6p",
                         "7p", "7s", "8p", "8s", "9s"],
                        ["?"] * 13, ["?"] * 13, ["?"] * 13]})
    s.turn = turn
    return s


def main() -> int:
    global ok, fail
    print("== 立直后的暗杠：听牌张不许变 ==")

    # 立直听 2/3/5/6/8m。杠掉 7777m 之后剩下 3456m 222p 678s，只听 3/6m —— 变了
    H1 = ["3m", "4m", "5m", "6m", "7m", "7m", "7m", "2p", "2p", "2p",
          "6s", "7s", "8s"]
    check("听牌变了就不给暗杠", kind(_kan_option(mk(H1, "7m", riichi=True))), None)
    check("  对照：立直那一刻听的是 " + names(winning_tiles(cnt(H1), 4)),
          names(winning_tiles(cnt(H1), 4)), "2m3m5m6m8m")

    # 立直听 3s/6s。杠掉 1111m 之后剩下 234m 567m 88p 45s，还是听 3s/6s —— 没变。
    # 刚摸的是 1m，正是凑成四张的那张，引擎放行。
    H2 = ["1m", "1m", "1m", "2m", "3m", "4m", "5m", "6m", "7m",
          "8p", "8p", "4s", "5s"]
    check("听牌不变 + 刚摸的就是第 4 张 → 给暗杠",
          kind(_kan_option(mk(H2, "1m", riichi=True))), "ankan")

    # **立直后暗杠的第 1 条标准规则**：杠的那 4 张里必须有这巡刚摸到的那张。
    # 道理是立直不许换牌——杠手里早就攒着的 4 张，杠完还要摸岭上、再打一张，
    # 等于把立直锁住的手牌又动了一遍。这里四张是 1m、摸的是 5s，所以不给。
    # 2026-12-09 之前只实现了「听牌不变」那一半，400 半庄撞了 2 次 `[map]`。
    H2B = ["1m", "1m", "1m", "1m", "2m", "3m", "4m", "5m", "6m", "7m",
           "8p", "8p", "4s"]
    check("立直中 · 四张不是刚摸的那张 → 不给（只听牌不变还不够）",
          kind(_kan_option(mk(H2B, "5s", riichi=True))), None)

    # 立直宣言了、`reach_accepted` 还没到（riichi_stage），引擎整段不给暗杠
    s = mk(H2, "1m", riichi=True)
    s.riichi_pending = True
    check("立直宣言未确认 → 不给暗杠",
          kind(_kan_option(s)), None)

    print("\n== 立直后的加杠：规则上禁止 ==")
    PON5P = [{"tiles": [N["5p"]] * 3, "open": True, "kind": "pon"}]
    H3 = ["1m", "2m", "3m", "4m", "5m", "6m", "7s", "8s", "9s", "E", "5p"]
    s = mk(H3, riichi=True, melds=PON5P)
    check("立直后不给加杠", kind(_kan_option(s)), None)

    print("\n== 没立直的时候，规则允许就杠 ==")
    s = mk(["1m", "2m", "3m", "4m", "4m", "4m", "4m", "5p", "6p", "7p",
            "8s", "9s", "E"])
    check("没立直 · 手里四张 → 暗杠", kind(_kan_option(s)), "ankan")
    s = mk(H3, melds=PON5P)
    check("没立直 · 有碰又摸到第四张 → 加杠", kind(_kan_option(s)), "kakan")

    print("\n== 杠走 V 之后：开关和门槛都要能作用于决策 ==")
    import mjbot.meld as _MK                                          # noqa: E402
    #: `kan_enabled=False` 回到「规则允许就杠」。这条是回归钉子——2026-12-08 夜
    #: 把杠接进 V 之前，行为就是这个；接进去之后必须还能退回来做对照。
    _MK.configure(kan_enabled=False)
    s = mk(["1m", "2m", "3m", "4m", "4m", "4m", "4m", "5p", "6p", "7p",
            "8s", "9s", "E"])
    check("kan_enabled=False → 照杠", kind(_kan_option(s)), "ankan")

    #: 门槛抬到不可能过的高度 → 一次都不杠。证明门槛真的接在判定上，不是摆设
    #: （这正是「参数能作用到决策」那句话的最小检验）。
    #: **2026-12-09 拆成暗杠 / 加杠两个数**，这里两个都设——只设一个的话下面
    #: 那条测试会漏掉「另一个门槛没接上」这种错。
    _MK.configure(kan_enabled=True,
                  kan_threshold_ankan=999.0, kan_threshold_kakan=999.0)
    s = mk(["1m", "2m", "3m", "4m", "4m", "4m", "4m", "5p", "6p", "7p",
            "8s", "9s", "E"])
    check("门槛 999 → 不杠", kind(_kan_option(s)), None)

    #: 现役默认（门槛 0.0 + 加成按向听衰减）下的两条钉子。
    #:
    #: 门槛从 0.35 挪到 0.0 是为了**让向听自己分层**：一向听靠 `kan_draw_bonus`
    #: 那 0.4 就过线，二向听 0.16 不够、得靠打点补，三向听 0.08 基本补不上。
    #: 拿 0.35 当门槛会把二向听整片切掉，那正是「开关式」的来处。
    _MK.configure(kan_threshold_ankan=0.0, kan_threshold_kakan=0.0)
    s = mk(["1m", "2m", "3m", "4m", "4m", "4m", "4m", "5p", "6p", "7p",
            "8s", "9s", "E"])
    check("现役默认 → 暗杠照给", kind(_kan_option(s)), "ankan")
    s = mk(H3, melds=PON5P)
    check("现役默认 → 加杠照给", kind(_kan_option(s)), "kakan")

    #: **两个门槛互不牵连**（2026-12-09 拆开的目的就是这个）。
    #: 压加杠不该动暗杠、压暗杠不该动加杠——共用一个数时这两条都做不到。
    _MK.configure(kan_threshold_ankan=0.0, kan_threshold_kakan=999.0)
    check("只压加杠 → 暗杠照给",
          kind(_kan_option(mk(["1m", "2m", "3m", "4m", "4m", "4m", "4m",
                              "5p", "6p", "7p", "8s", "9s", "E"]))), "ankan")
    check("只压加杠 → 加杠被拦", kind(_kan_option(mk(H3, melds=PON5P))), None)
    _MK.configure(kan_threshold_ankan=999.0, kan_threshold_kakan=0.0)
    check("只压暗杠 → 加杠照给", kind(_kan_option(mk(H3, melds=PON5P))), "kakan")
    check("只压暗杠 → 暗杠被拦",
          kind(_kan_option(mk(["1m", "2m", "3m", "4m", "4m", "4m", "4m",
                              "5p", "6p", "7p", "8s", "9s", "E"]))), None)

    print("\n== 大明杠的软锁 ==")
    H4 = ["1m", "2m", "3m", "4m", "5m", "6m", "7s", "8s", "9s", "E"]

    s = mk(H4, melds=PON5P)
    check("已副露 · 一向听 → 杠", _daiminkan_ok(s, N["4p"]), True)

    s = mk(H4, melds=[])
    check("门清 → 不杠（还在做牌）", _daiminkan_ok(s, N["4p"]), False)

    # 散牌：已经副露，但离听牌还远。杠只是浪费一次摸牌、白送对手一张宝牌
    FAR = ["1m", "4m", "7m", "2p", "5p", "8p", "3s", "6s", "9s", "E"]
    s = mk(FAR, melds=PON5P)
    check("已副露 · 离听牌还远 → 不杠", _daiminkan_ok(s, N["4p"]), False)

    print("\n== 软锁是软的：各项加权，0 是分界 ==")
    # 分数不是「过/不过」，是加权和。所以两条都满足是 +2，只有一条是 0，都没有是负数。
    # 0 正好卡在分界上——这就是「现在的权重恰好表现为两项都要」，而不是代码写死了。
    s = mk(H4, melds=PON5P)
    check("已副露 + 一向听 → +2", _daiminkan_value(s, N["4p"]), 2.0)
    s = mk(H4, melds=[])
    check("门清 + 一向听 → 0（临界）", _daiminkan_value(s, N["4p"]), 0.0)
    # 散牌那手在两边的向听数并不相同：门清 need=4、副露 need=3，同一个 shanten
    # 调用拿到的基准不一样，所以扣分差得远。这不是 bug——门清那把本来就最不该杠。
    s = mk(FAR, melds=PON5P)
    check("已副露 + 散牌 → −2", _daiminkan_value(s, N["4p"]), -2.0)
    s = mk(FAR, melds=[])
    check("门清 + 散牌 → −8", _daiminkan_value(s, N["4p"]), -8.0)

    print("\n== 分界能被翻案：补一个正的期望项，门清也会杠 ==")
    # 特殊战术（末盘抢岭上、杠宝逼和）就是这种「正的期望项」。
    # 这条守着 `_daiminkan_ok` 不许偷偷加 if——只要估值过了 0，它就放行。
    import mjbot.act as _A
    _real = _A._daiminkan_value
    _A._daiminkan_value = lambda state, tile: 0.1
    s = mk(H4, melds=[])
    check("门清 · 但有一个正项 → 杠", _daiminkan_ok(s, N["4p"]), True)
    s = mk(FAR, melds=[])
    check("散牌 · 但有一个正项 → 杠", _daiminkan_ok(s, N["4p"]), True)
    _A._daiminkan_value = _real

    print("\n== 振听：判的是「听牌集合」，不是「要和的这一张」 ==")

    # 这手牌是 seed=10900 那次 `map` 异常的现场：碰了 5m，剩 234m 23p 66p 678s，
    # 听 1p/4p。1p 和出来是 123p 带幺，破断幺九、无役；4p 才是断幺九。
    # 旧代码只查「4p 我打过没」，4p 没打过就放行 —— 引擎只给吃，bot 发了 hora。
    RON_HAND = ["2m", "3m", "4m", "2p", "3p", "6p", "6p", "6s", "7s", "8s"]
    PON5M = [{"tiles": [N["5m"]] * 3, "open": True, "kind": "pon"}]


    def ron_state(discarded=(), riichi=False):
        s = mk(RON_HAND, melds=PON5M, riichi=riichi)
        s.discarded_ever = {N[x] for x in discarded}
        return s


    check("听的是", names(winning_tiles(cnt(RON_HAND), 3)), "1p4p")
    check("没打过听牌张 → 不振听", _furiten(ron_state()), False)
    check("打过 1p（不是要和的 4p）→ 振听", _furiten(ron_state(["1p"])), True)
    check("打过 4p 本身 → 振听", _furiten(ron_state(["4p"])), True)
    check("打过无关的 9s/E → 不振听", _furiten(ron_state(["9s", "E"])), False)

    print("\n== 振听：同巡与立直见逃是整手锁，不按张算 ==")
    s = ron_state()
    s.furiten_turn = True
    check("同巡振听 → 锁住", _furiten(s), True)

    s = ron_state()
    s.furiten_riichi = True
    check("立直见逃 → 锁住", _furiten(s), True)

    print("\n== 同巡振听：引擎不叫 bot 的那些「无役形听点」也要记 ==")
    # 2026-12-08 seed 12864 的现场：上家打 9s（9 是幺九 → 断幺九不成立，无役），
    # 引擎认为没有合法动作，**根本不调 decide**；同巡下家再打 6s（这面有断幺九），
    # bot 不知道 9s 已经被放过，报了荣和，引擎按同巡振听拒掉。
    #
    # 修法：`state.same_turn` 记「自己上次打牌之后别人打过的每一张」，_furiten 求交。
    s = ron_state()
    s.same_turn = [N["1p"]]          # 同巡里别人打过 1p（形式听牌、无役，被放过）
    check("同巡放过 1p → 4p 也锁住", _furiten(s, exclude=N["4p"]), True)
    check("  正在判的这张不算（那是刚打进来的）", _furiten(s, exclude=N["1p"]), False)
    check("  自己打牌后窗口关闭",
          (s.apply({"type": "dahai", "actor": 0, "pai": "9s"}), s.same_turn)[1], [])

    print("\n== mark_passed：放过一张，锁多久看有没有立直 ==")
    s = ron_state()
    s.mark_passed()
    check("非立直放过 → 只锁同巡", (s.furiten_turn, s.furiten_riichi), (True, False))

    s = ron_state(riichi=True)
    s.mark_passed()
    check("立直中放过 → 再锁整局", (s.furiten_turn, s.furiten_riichi), (True, True))

    s = ron_state()
    s.mark_passed()
    s.hand.append(N["9s"])                                  # 摸一张
    s.apply({"type": "dahai", "actor": 0, "pai": "9s"})      # 再打出去
    check("自己打牌 → 同巡解除", s.furiten_turn, False)
    check("  这一手本来不振听，所以重新能荣", _furiten(s), False)

    print("\n== 端到端：无役的牌被打出来，也算放过 ==")
    # 这是这次改动的**核心**。规则上「见逃」看的是形式和牌型，不是「有役却不和」。
    # 1p 报不出来（无役），可它仍然是和牌张；别人打出来没和，同巡内的 4p 一起锁住。
    from mjbot.act import _on_opponent_discard

    s = ron_state()
    resp = _on_opponent_discard(s, {"type": "dahai", "actor": 3, "pai": "1p"})
    check("别人打 1p：无役报不出来", resp["type"] != "hora", True)
    check("  但仍然记了一笔放过", s.furiten_turn, True)
    resp = _on_opponent_discard(s, {"type": "dahai", "actor": 3, "pai": "4p"})
    check("  紧接着 4p 也不能荣（同巡锁住，有役也没用）",
          resp["type"] != "hora", True)

    s = ron_state()
    resp = _on_opponent_discard(s, {"type": "dahai", "actor": 3, "pai": "4p"})
    check("对照：一上来就是 4p → 断幺九，能荣", resp["type"], "hora")

    s = ron_state(["1p"])
    resp = _on_opponent_discard(s, {"type": "dahai", "actor": 3, "pai": "4p"})
    check("对照：打过 1p → 4p 不能荣（seed=10900 就漏了这一条）",
          resp["type"] != "hora", True)

    print("\n== d_points：役种变化 ==")
    # 待办 F 的验收：碰一个雀头转对对、吃一口补齐三色，`d_points` 要从 0 变成正数。
    # 之前这一维只算宝牌进账——被鸣的那张不是宝牌就恒 0，加番的鸣牌全被当成 0。
    import mjbot.act as _act
    import mjbot.meld as _meld


    def meld_of(kind, names):
        """一副露。`tiles` 存的是**种类 id**，不是牌名——`state.melds` 就是这个格式。"""
        return {"kind": kind, "open": True, "tiles": [N[x] for x in names]}


    def meld_value(hand13, melds, tile, target=3, tenpai_ok=False, riichi=(),
                   **cfg_kw):
        """鸣这一张时算出来的三个增量，外加打完落定哪张的 state。

        `tenpai_ok=True` 才允许「已经听牌还去鸣」——那道闸默认关着，因为它本来是
        0.2 的权宜，不是规则。`riichi` 是哪些座位已经立直（用来测 `d_safety`）。
        `cfg_kw` 透传给 `MeldConfig`，给「同一行为两种配置各钉一次」用。
        """
        s = GameState()
        s.me = 0
        s.hand = [N[x] for x in hand13]
        s.melds = [melds] + [[] for _ in range(3)]
        s.riichi = [i in riichi for i in range(4)]
        got = {}
        orig = _act.should_meld
        #: **门槛压到 0。** 这一组测的是「鸣完之后打哪张」，不是「该不该鸣」。
        #: `meld_threshold` 2026-12-09 从 2.65 抬到 3.6 之后，用例2（碰 9m 转
        #: 对对和）的 V 落在 3.6 以下，不压门槛就根本走不到打牌那一步。
        _prev_cfg = _meld.current()
        _meld.configure(cfg=_meld.MeldConfig(enabled=True, meld_when_tenpai=tenpai_ok,
                                            meld_threshold_by_count=(0.0,) * 4,
                                            **cfg_kw))

        def spy(v, ctx, cfg=None, level=0.0):
            got["v"] = v
            return orig(v, ctx, cfg, level)

        _act.should_meld = spy
        try:
            _act._try_meld(s, N[tile], target)
        finally:
            _act.should_meld = orig
            _meld.configure(cfg=_prev_cfg)
        return got.get("v"), s


    # ── 对手给的三个用例 ──
    #
    # 用例1：`345567m4588p | _5s4s6s | 上家打 6m`
    #   吃之前听 3p/6p，都是断幺 1500；吃 6m 打 3m 之后 `345m` 变 `456m`，
    #   和 6p 时凑成三色 456m/456p/456s → 2900。
    #
    #   **但那是「一面 2900、另一面 1500」，不是「一定 2900」。** 两面各剩 4 张，
    #   期望 (1500+2900)/2 = 2200，比吃之前的 1500 多 700。早先取「最高那种和法」
    #   报成 +1400，等于说「一定摸到 6p」——把「不一定有」当成「一定有」。
    v, _ = meld_value(["3m", "4m", "5m", "5m", "6m", "7m",
                       "4p", "5p", "8p", "8p"],
                      [meld_of("chi", ["5s", "4s", "6s"])], "6m", tenpai_ok=True)
    check("用例1 吃 6m 凑三色：按枚数加权，期望 1500 → 2200",
          round(v.d_points), 700)

    #: **已立直的手牌不判鸣**（2026-12-10 补）。立直之后只能自摸 / 荣和，
    #: 吃碰杠全都不行。这条以前没显式写——`meld_when_tenpai=False` 时听牌早退
    #: 顺带拦住了（立直必然听牌），开关一打开就露出来：A/B 里 6 次 `[map]`
    #: 报错全是「已立直还想碰」，引擎给的合法动作只有 hora / none。
    v_riichi, _ = meld_value(["3m", "4m", "5m", "5m", "6m", "7m",
                              "4p", "5p", "8p", "8p"],
                             [meld_of("chi", ["5s", "4s", "6s"])], "6m",
                             tenpai_ok=True, riichi=[0])
    check("已立直的手牌根本不进判据（_meld_prepare 返回 None）", v_riichi, None)

    # 用例2：`2499mFFF | 1p1p_1p | _EEE | 下家打 9m`
    #   听 3m 时是 3 番 7700（发 + 连风东 2 番）。碰 9m 之后 `999m` 成刻子，
    #   听单吊变**满贯 12000**（再加对对和）。
    #
    #   这一条还兼管另外两件事：
    #   a) 打完哪张必须看打点。打「发」留 `FF` 听 3m 有 4 张、打 2m/4m 留 `FFF`
    #      听单吊只有 3 张——只数枚数会选前者，把满贯打成 2 番 3900。
    #   b) 打 2m 听 4m、打 4m 听 2m，打点和枚数都一样，此时**听边上的**：
    #      2m 是边张，比 4m 容易被打出来。两个都留着 `FFF`，区别只在听口。
    v, s = meld_value(["2m", "4m", "9m", "9m", "F", "F", "F"],
                      [meld_of("pon", ["1p", "1p", "1p"]),
                       meld_of("pon", ["E", "E", "E"])],
                      "9m", target=1, tenpai_ok=True)
    check("用例2 碰 9m 转对对和：7700 → 12000 满贯", round(v.d_points), 4300)
    check("  打的是 2m/4m 留 FFF，不是发", s.pending_discard in (N["2m"], N["4m"]), True)
    check("  两者打点枚数并列时听边张：打 4m 听 2m",
          s.pending_discard, N["4m"])

    # ── 自己补的几个，钉住口径 ──

    # 碰白板 → 役牌 1 番；再加对对和 2 番 = 3 番。立直才 1 番，多出来的算进账。
    v, _ = meld_value(["P", "P", "2m", "2m", "2m", "3p", "3p", "3p",
                       "4s", "4s", "5s", "5s", "9s"], [], "P")
    check("碰白板 + 对对和 → d_points 为正", v is not None and v.d_points > 0, True)

    # 吃 4p 把 234p 补齐（三色：234m 234s 234p），再加断幺 = 2 番。
    v, _ = meld_value(["2m", "3m", "4m", "2s", "3s", "4s", "2p", "3p",
                       "5p", "5p", "7s", "8s", "9m"], [], "4p")
    check("吃成三色 → d_points 为正", v is not None and v.d_points > 0, True)

    # 对照一：碰了但离听牌还远。碰白板是确定的 1 番，手牌从「无役」到「有役」，
    # 潜力分的「前后差」为正。
    #
    # **2026-12-10 试过砍掉正值那一半，试完撤回了**——效应符号依赖种子池：
    # 9700 池顺位 +0.0450（t +2.32，变差）、50000 池 −0.0467（t −2.02，变好）。
    # 一个符号能在池之间翻转的改动不是「效应」，详见 `MeldConfig.potential_up_scale`。
    # 所以这里钉的仍是原行为，开关的行为在下面单独钉一条。
    v, _ = meld_value(["P", "P", "1m", "4m", "7m", "2p", "5p", "8p",
                       "3s", "6s", "9s", "E", "S"], [], "P")
    check("散牌碰白板，鸣完不听牌 → d_points 为正（确定 1 番）",
          v is not None and v.d_points > 0, True)

    # 同一手牌，把正值那一半关掉（A/B 用的就是这个开关）：正差值不再进账。
    v, _ = meld_value(["P", "P", "1m", "4m", "7m", "2p", "5p", "8p",
                       "3s", "6s", "9s", "E", "S"], [], "P",
                      potential_up_scale=0.0)
    check("  关掉正值那一半之后 → d_points 不再为正",
          v is not None and v.d_points <= 0, True)

    # 反向：**毁掉打点的鸣牌要给负分**——这是惩罚那一半存在的理由，两种配置都成立。
    # 六对子碰掉一对，七对子那一项（5.0 × 进度）当场归零。
    v, _ = meld_value(["1m", "1m", "2p", "2p", "3s", "3s", "4m", "4m",
                       "5p", "5p", "6s", "6s", "6s"], [], "6s")
    check("六对子碰掉一对 → d_points 为负（潜力分惩罚）",
          v is not None and v.d_points < 0, True)

    # 对照二：**役牌只是替代了立直，不算进账**。1 番换 1 番，打点没变。
    v, _ = meld_value(["P", "P", "1m", "2m", "3m", "4p", "5p", "6p",
                       "6s", "7s", "8s", "5s", "5m"], [], "P", tenpai_ok=True)
    check("碰白板但只有白 1 番（1m 破了断幺）→ 和听牌时的打点一样，为 0",
          v is not None and v.d_points, 0.0)

    print("\n== d_safety：按「对手听牌概率」谈退路 ==")
    # 同一个碰，两次唯一的差别是「有没有人立直」。
    #: **2026-12-09 改了口径**：早先威胁是布尔的（立直 / 三副露才算），没人立直时
    #: `d_safety` 恒 0。现在用人类牌谱拟合的「他此刻听牌的概率」（`meld.THREAT_P`），
    #: 门清家在早期也有 1.1%、中巡 26%、14 巡后 37.9%——那不再是「噪声」，是真实
    #: 的威胁。所以这里不再断言「恒 0」，而是「不动比立直小一个量级」。
    _hand = ["P", "P", "2m", "2m", "2m", "3p", "3p", "3p",
             "4s", "4s", "5s", "5s", "9s"]
    v, _ = meld_value(_hand, [], "P")
    check("没人立直 → d_safety 不再是 0（门清按听牌概率参与）",
          v.d_safety < 0, True)
    check("  但比立直时小一个量级（门清 1.1% 对 100%）",
          v.d_safety > -0.3, True)
    v, _ = meld_value(_hand, [], "P", riichi=(1,))
    check("有人立直 → d_safety 为负（少两张就是少两条退路）", v.d_safety < 0, True)
    check("  而且不只是「负一点」，量级和一张安全牌相当", v.d_safety < -1.0, True)

    print("\n== lost_han：门清限定役 / 副露降番役按进度折算 ==")
    # 2026-12-09 00:52 之前它只有两个值（门清 1.0 / 已副露 0.0），`route_cost` 的
    # `1 + w×lost_han` 那一条等于只在区分「门清 / 已经副露」。现在按
    # `potential.yaku_parts` 的进度折算，门清点在 1.0~4.0 之间。
    from types import SimpleNamespace


    def lost_han_of(hand13, menzen=True, cfg=None, markers=None):
        c = [0] * 34
        for x in hand13:
            c[N[x]] += 1
        st = SimpleNamespace(seat_wind=lambda s: 0, round_wind=lambda: 0)
        if markers is not None:
            st.dora_markers = markers
        t = SimpleNamespace(menzen=menzen, cfg=cfg or _meld.MeldConfig(),
                            counts=c, state=st, me=0)
        return _act._meld_lost_han(t)


    _plain = ["2m", "3m", "4m", "5m", "6m", "7m", "2p", "3p", "4p", "5p", "6p", "8s", "5s"]
    _honi = ["1m", "2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m", "1m", "1m", "E", "E"]
    _chiitoi = ["1m", "1m", "3m", "3m", "5m", "5m", "7m", "7m", "2p", "2p", "4s", "4s", "9s"]
    _on = _meld.MeldConfig(lost_han_shape=True)
    check("已副露 → 0（再鸣一次不会再降番）", lost_han_of(_honi, menzen=False), 0.0)
    check("默认关：门清只算立直那 1 番（形状折算没给数据支持，见 0.9.49）",
          lost_han_of(_honi), 1.0)
    #: 2026-12-15 新全带算法：`_plain` 的 345/456 顺子让它混全带 progress 归零，
    #: 旧阈值（对 `_plain` +1.0）不再成立；直接和开关关着的 1.0 比，验「按形状折」本身。
    check("打开开关 → 混一色按形状折算（比只算立直多 >1 番）",
          lost_han_of(_honi, cfg=_on)
          > lost_han_of(_honi, cfg=_meld.MeldConfig(lost_han_shape=False)) + 1.0, True)
    check("打开开关 → 七对子（限定 2 番）也高于只算立直",
          lost_han_of(_chiitoi, cfg=_on) > 1.5, True)
    check("打开开关 → 上限不是无限大（进度夹在 0~1）",
          lost_han_of(_honi, cfg=_on) < 6.0, True)
    check("门清至少含立直那 1 番", lost_han_of(_plain, cfg=_on) >= 1.0, True)

    print("\n== open_han：鸣掉之后还剩几番（`lost_han` 的另一半）==")
    # 2026-12-09 01:2x 接进来（`开发记录.md` 0.9.50）。人类回归里 β(open_han) = +0.989
    # 是唯一成立的那个方向；β(lost_han) = +0.100 说明「丢番」那一侧没有成本效应。
    #
    # **和 `lost_han` 的开关是分开的**：`lost_han_shape` 管的是「丢番要不要按形状
    # 折算」，这一项是「剩番」，没有理由跟着关。


    def open_han_of(hand13, menzen=True, cfg=None, markers=None):
        c = [0] * 34
        for x in hand13:
            c[N[x]] += 1
        st = SimpleNamespace(seat_wind=lambda s: 0, round_wind=lambda: 0)
        if markers is not None:
            st.dora_markers = markers
        t = SimpleNamespace(menzen=menzen, cfg=cfg or _meld.MeldConfig(),
                            counts=c, state=st, me=0)
        return _act._meld_open_han(t)


    _oh_on = _meld.MeldConfig(open_han_weight=0.23)
    #: **2026-12-11 23:2x 起出厂默认是 0**，所以下面第一条必须显式给 0.23。
    #: 它原来写的是裸 `MeldConfig()`——靠「出厂默认就是 0.23」这个前提蒙对，
    #: 而 `_oh_on` 定义了却没用上。这个 bug 是归零当场炸出来的，正好修掉。
    check("open_han_weight=0.23 → 这一项在算（6.16 番）",
          open_han_of(_honi, cfg=_oh_on) > 0, True)
    check("  出厂默认 0 → 短路，连 `yaku_parts` 都不调",
          open_han_of(_honi), 0.0)
    check("  显式设成 0 → 和出厂默认一样",
          open_han_of(_honi, cfg=_meld.MeldConfig(open_han_weight=0.0)), 0.0)
    check("已副露 → 0（那是另一件事，而且 `han_split` 是门清口径）",
          open_han_of(_honi, menzen=False, cfg=_oh_on), 0.0)
    check("混一色门清 → 剩番含混一色那 2 番",
          open_han_of(_honi, cfg=_oh_on) > 2.0, True)
    #: **2026-12-11 门槛从 2.0 放宽到 2.2。** 这手 `234m567m 234p56p 8s 5s` 同时
    #: 是三色雏形（`234m` + `234p`，还差 `234s`）和一气雏形（`456m` 已成形、
    #: `23m` 是两面）。旧判据「两门成形才算三色、两段成形才算一气」给它
    #: 三色 0.5 / 一气 0，剩番 1.5；新判据按完成度算，给三色 0.667 / 一气 0.393，
    #: 剩番 2.06。**两个数字对应的是同一手牌的不同估计，不是两个不同的手牌**，
    #: 所以这里改的是门槛，不是手牌。
    #: 注意这条测的是「断幺两面别被算成高番」——2.06 仍远低于混一色那手（`_honi`
    #: 含混一色 2 番），下面那条相对比较才是真正有判别力的断言。
    check("断幺两面 → 剩番只有 1~2 番（断幺 + 三色/一气雏形）",
          open_han_of(_plain, cfg=_oh_on) < 2.2, True)
    check("混一色的剩番高于断幺手牌（副露后照样成立，但牌型更值钱）",
          open_han_of(_honi, cfg=_oh_on) > open_han_of(_plain, cfg=_oh_on), True)
    check("七对子副露后就没了，剩番里不该有那 2 番",
          open_han_of(_chiitoi, cfg=_oh_on) < open_han_of(_honi, cfg=_oh_on), True)

    #: 2026-12-16 v1.0.7 并入：`_meld_lost_han` / `_meld_open_han` 把 state 的宝牌
    #: 种类传进 `potential.lost_han_if_opened` / `open_han_if_opened` →
    #: `_yaku_progress`（线外宝牌惩罚）。9p 指示牌 → 宝牌 1p（混一色的线外数牌）。
    _honi_p = ["1m", "2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m",
               "1m", "1m", "E", "1p"]
    _lost_none = lost_han_of(_honi_p, cfg=_on)
    _open_none = open_han_of(_honi_p, cfg=_oh_on)
    check("v1.0.7 接线：_meld_lost_han 吃 state.dora_markers（线外宝牌 1p → 丢番变小）",
          lost_han_of(_honi_p, cfg=_on, markers=[N["9p"]]) < _lost_none, True)
    check("v1.0.7 接线：_meld_open_han 吃 state.dora_markers（线外宝牌 1p → 剩番变小）",
          open_han_of(_honi_p, cfg=_oh_on, markers=[N["9p"]]) < _open_none, True)
    check("  state 缺 dora_markers 的替身 → 不传 dora（旧值不变）",
          lost_han_of(_honi_p, cfg=_on), _lost_none)

    # ── planner 的门槛：见逃与立直 ──────────────────────────────
    print("\n== planner 的门槛：见逃 / 立直 ==")
    from mjbot.planner import OPEN_PLAN, Plan, PlanConfig, _View, demand, plan

    #: **真实的 AL（南四）局面**，不手写门槛值。四家：我 0 号 10000（第 4）、
    #: 3 号 26000（第 3），差 16000 → `demand()` 的 `_just_over` 给 4100 / 8100 /
    #: 16100，而**不是** gap/4、gap/2、gap（`ceil100(int(x)+1)`，15000/4 那类
    #: 整除的会被它 +1 破掉，否则只是打平没超过）。`target_han` 取三条路最小。
    AL = plan(_View("S", 4, (10000, 30000, 34000, 26000), 0, 1),
              PlanConfig(enabled=True))

    check("AL 局面：最后一局 / 追 3 号 / 差 16000",
          (AL.hard, AL.chase, AL.gap), (True, 3, 16000))
    # 三条门槛留在 `Demand` 里——`Plan` 只带 `gap`（执行器自己乘，见 `Plan.gap`）
    d = demand((10000, 30000, 34000, 26000), 0, "auto")
    check("  Demand 的三条门槛 4100 / 8100 / 16100",
          (d.tsumo, d.ron_pass, d.ron_other), (4100, 8100, 16100))
    check("  target_han 取三条路最小 = 6", AL.target_han, 6)

    def ron(pts):
        return {"points": pts, "pay": [0, 0, 0, 0]}

    def tsumo(pay):
        return {"points": sum(pay), "pay": pay}

    # 关着时一律不否决——这是「接线本身不改变行为」的前提
    check("planner 关着 → 小牌也照和",
          _demand_short(OPEN_PLAN, ron(1000), 3, False), False)
    check("planner 关着 → 立直照立",
          _riichi_short(OPEN_PLAN, 7, 1, 30, False), False)
    check("门槛 0 → 不否决荣和（一般场况）",
          _demand_short(Plan(hard=True), ron(1000), 3, False), False)

    # 荣和：点差 = 2v（直击追的）/ v（直击别人），比 gap=16000
    check("直击 3 号（追的）· 1000 点 → 点差 2000 < 16000，见逃",
          _demand_short(AL, ron(1000), 3, False), True)
    check("直击 3 号（追的）· 12000 点 → 点差 24000 > 16000，和",
          _demand_short(AL, ron(12000), 3, False), False)
    # 满贯直击 8000 正好把点差做到 16000，**打平不算超过** —— 这就是「满贯直击
    # 得有本场或场上立直棒」在代码里的样子（那两个目前没算进来，见下面的注释）
    check("直击 3 号（追的）· 满贯 8000 正好打平 → 还是见逃",
          _demand_short(AL, ron(8000), 3, False), True)
    check("直击别人 · 9000 点 → 点差 9000 < 16000，见逃",
          _demand_short(AL, ron(9000), 1, False), True)
    # 两个「差一口气」的规格恰好都落在 gap 上，别记混：
    #   满贯直击追的家 8000 ×2 = 16000（打平逆三）
    # 2026-12-09 改判：`goals` 有了三档之后，「乘几」要看打的是不是**某一档**
    # 的目标座位。1 号是第 2 名，直击他 ×2 = 32000，超过逆二要的 20000，够——
    # 旧口径只盯逆三那一家（3 号），会把这手误判成不够。
    check("倍满 16000 直击 1 号（第 2 名）→ ×2 到 32000 > 逆二 20000，和",
          _demand_short(AL, ron(16000), 1, False), False)
    check("满贯 8000 直击 1 号 → ×2 只 16000，三档都够不着，见逃",
          _demand_short(AL, ron(8000), 1, False), True)
    check("直击别人 · 20000 点 → 点差 20000 > 16000，和",
          _demand_short(AL, ron(20000), 1, False), False)

    # 自摸看点差 `total + pay[chase]`，**不是** `pay[chase]` 单独比 need_tsumo。
    # 倍满闲家自摸：total=16000、追闲家付 4000 → 点差 20000 > 16000，够；
    # 而 `pay[1]=4000 <= need_tsumo(4100)` 会误判成不够（2026-12-09 修的就是这条）。
    check("自摸 · 追庄家（3 号）满贯 → 点差 8000+4000=12000，见逃",
          _demand_short(AL, tsumo([0, 2000, 2000, 4000]), 3, True), True)
    check("自摸 · 追庄家（3 号）跳满 → 点差 12000+6000=18000，和",
          _demand_short(AL, tsumo([0, 3000, 3000, 6000]), 3, True), False)
    check("自摸 · 追闲家（1 号）满贯 → 点差 8000+2000=10000，见逃",
          _demand_short(AL, tsumo([0, 2000, 2000, 4000]), 1, True), True)
    check("自摸 · 追闲家（1 号）倍满 → 点差 16000+4000=20000，和",
          _demand_short(AL, tsumo([0, 4000, 4000, 8000]), 1, True), False)

    # ── 保位估值：非四位时的见逃门槛（2026-12-09）──────────────────
    #: **守得住就允许见逃去做大的，守不住就有和就和。**
    #:
    #: 判据 `_hold_risk = 1 - 领先身后的点数 / (4000 × 剩余局数)`，到
    #: `_HOLD_DANGER` 以上就不许见逃。两个局面只差「领先第 4 名多少」。
    check("保位参数：危险线 0.5、每局追回 4000",
          (_act._HOLD_DANGER, _act._HOLD_THREAT_PTS), (0.5, 4000))
    #: 三位、南四。safe 领先第 4 名 18000（一局追不回），danger 只领先 1000。
    _safe = plan(_View("S", 4, (28000, 50000, 40000, 10000), 0, 1),
                 PlanConfig(enabled=True))
    _danger = plan(_View("S", 4, (21000, 50000, 40000, 20000), 0, 1),
                   PlanConfig(enabled=True))
    check("安全：三位领先第 4 名 18000 → hold 30000 / 风险 0",
          (_safe.hold, _act._hold_risk(_safe)), (30_000, 0.0))
    check("危险：三位领先第 4 名 1000 → 风险 0.75",
          round(_act._hold_risk(_danger), 3), 0.75)
    check("四位没有可守的名次 → 风险恒 0", _act._hold_risk(OPEN_PLAN), 0.0)
    #: **非四位一律不放行见逃，安全也不放。** 第一版在这里写成「保位安全就允许
    #: 见逃去做大的」，400 半庄看到和率掉 2.2 点、四位率涨——等于多了一条
    #: 「为了升一位把名次赌掉」的路。保位估值只收紧，不放宽。
    check("保位安全 + 小牌升不了位 → 照和（不新增见逃）",
          _demand_short(_safe, ron(1000), 1, False), False)
    check("保位危险 + 小牌 → 照和",
          _demand_short(_danger, ron(1000), 1, False), False)
    check("保位安全 + 大牌 → 照和",
          _demand_short(_safe, ron(12000), 1, False), False)

    # 立直：立直会**锁死手牌**，所以这个听牌到不了门槛就别立——留着去搏四暗刻 /
    # 国士 / 门清清一色那类能翻盘的特殊路线。不是心疼 1000 点立直棒。
    # **判据用概率**：立直之后两条几乎白送的加番是一发（10%）和里宝
    # （≈ 种类数/34），各值一番（设计稿 8.3）。差几番决定要中几项。
    check("差 0 番：立直后已经够，不用赌",
          _riichi_reach_p(7, 0), 1.0)
    check("差 1 番：一发或里宝任中一项 → 0.285",
          round(_riichi_reach_p(7, 1), 3), 0.285)
    check("差 2 番：两项都得中 → 0.021",
          round(_riichi_reach_p(7, 2), 3), 0.021)
    # 门限 0.20 正好卡在「差 1 番」这一档上：kinds=3 的 0.179 不到，kinds=4
    # 的 0.206 刚过。真实暗听形一般 6~9 种，都在这条线上面。
    check("门限 0.20：kinds=3 不够、kinds=4 刚够",
          (_riichi_reach_p(3, 1) < _RIICHI_BET_P,
           _riichi_reach_p(4, 1) >= _RIICHI_BET_P), (True, True))
    check("立直后 3 番、差 3 番 → 不立",
          _riichi_short(AL, 7, 2, 30, False), True)
    # **这一条是这次改动的行为变化点**：立直后 4 番、差 2 番，原先的「2 番余量」
    # 会放行，现在要一发和里宝同时命中（0.021），所以判不立。
    check("立直后 4 番、差 2 番要两项同时中 → 不立（原先放行）",
          _riichi_short(AL, 7, 3, 30, False), True)
    # 立直后 5 番、差 1 番：赌中一发/里宝就是 6 番（跳满），自摸点差
    # 12000+6000 = 18000 > 16000 → 立
    check("立直后 5 番、赌中那 1 番到 6 番跳满 → 立",
          _riichi_short(AL, 7, 4, 30, False), False)
    # 差距 30000 时同样的 6 番就不够了：18000 <= 30000 → 还是别立
    check("差距 30000 时 6 番自摸只 18000 → 不立",
          _riichi_short(Plan(hard=True, gap=30000, chase=3, target_han=6),
                        7, 4, 30, False), True)

    print("\n== 抢杠：加杠的牌正好是自己的听牌张 ==")

    #: 种子 40078015996776 那一手。引擎会把 `kakan` 当「可和的牌」问 `decide`
    #: 一遍，而 `decide` 原来没有这个分支、掉到默认的 `none`：**无条件见逃**，
    #: 而且**不记账**。引擎按规则把抢杠见逃记成同巡振听，bot 不知道，同巡上家
    #: 再打 2s 时照样报荣和，host 拒收（`map` 错误）。
    H_KAN = ["3p", "3p", "4p", "4p", "4p", "6p", "7p", "8p",
             "3s", "4s", "6s", "6s", "6s"]
    KAKAN = {"type": "kakan", "actor": 1, "pai": "5s",
             "consumed": ["5sr", "5s", "5s"]}

    s = mk(H_KAN)
    check("  听的是 2s/5s", names(winning_tiles(cnt(H_KAN), 4)), "2s5s")
    a = decide(s, [KAKAN])
    check("抢杠：加杠的正是听牌张 → 报荣和", a["type"], "hora")
    check("  目标记在加杠者身上", a.get("target"), 1)

    #: 抢杠算 1 番：断幺九 1 番 + 抢杠 1 番 = 2 番。不传 `chankan` 会少算,
    #: 那不只是点数问题，`_can_win` 只认「有没有役」所以不影响报不报——
    #: 但 `_demand_short` 的番数门槛会看它，少 1 番可能该抢的不抢。
    _r = _score_win(s, N["5s"], False, flags={"chankan": True})
    check("  抢杠算进番数（断幺九 + 抢杠）", _r["han"], 2)

    #: 已经振听就不该报。这条同时钉住「见逃要走 mark_passed 那条路」——
    #: 只要有一道门没过就记账，不做「门没过就静悄悄放过」。
    s2 = mk(H_KAN)
    s2.furiten_turn = True
    a2 = decide(s2, [KAKAN])
    check("抢杠：已振听 → 不报和", a2["type"], "none")

    #: 不成和牌形时不该记账（没听过这张牌，谈不上「放过」）
    s3 = mk(["1m", "4m", "7m", "1p", "4p", "7p", "1s", "4s", "7s",
             "2m", "5p", "8s", "E"])
    a3 = decide(s3, [KAKAN])
    check("抢杠：不成和牌形 → 不报和", a3["type"], "none")
    check("  也没被记成振听", s3.furiten_turn, False)

    print("\n== 抢杠：牌面无役（静听）时，这 1 番是唯一的役 ==")

    #: 上面那组用断幺九（1 番），走的是「有役的手报荣和」那条路，**测不到
    #: 无役**——而抢杠的关键作用正是在这里：立直和门清自摸各占 1 番，所以
    #: 只有「门清静听」的手才会走到牌面 0 番，抢杠是它唯一能荣和的路。
    #: 现实里这种手就是「一枚残的坎张不值得立直，就这么静着」。
    #:
    #: 123m 789m 123p 46s 白白，坎张听 5s。成和形 123m 789m 123p 456s 白白：
    #: 断幺被幺九破、平和被白雀头破、一杯口/三色/混全带都不成立 → 0 番。
    H_NOYAKU = ["1m", "2m", "3m", "7m", "8m", "9m", "1p", "2p", "3p",
                "4s", "6s", "P", "P"]

    s4 = mk(H_NOYAKU)
    check("  听的是 5s 坎张", names(winning_tiles(cnt(H_NOYAKU), 4)), "5s")

    # 对照：同一张牌，别人**打**出来 —— 无役，报不出去
    a4 = decide(s4, [{"type": "dahai", "actor": 1, "pai": "5s"}])
    check("无役：别人打出 5s → 报不了荣和", a4["type"], "none")
    check("  它仍是和牌张，要记进同巡振听", s4.furiten_turn, True)

    # 同一张牌改成「对手把碰加杠」——这时它带了抢杠 1 番，能报
    s5 = mk(H_NOYAKU)
    s5.melds[1] = [{"tiles": [N["5s"]] * 3, "open": True,
                    "kind": "pon", "n_red": 0}]
    a5 = decide(s5, [{"type": "kakan", "actor": 1, "pai": "5s",
                      "consumed": ["5s", "5s", "5s"]}])
    check("同一手牌走抢杠 → 报荣和", a5["type"], "hora")
    check("  target 是加杠的那家", a5.get("target"), 1)
    check("  牌面 0 番 + 抢杠 = 1 番", _score_win(
        s5, N["5s"], False, flags={"chankan": True})["han"], 1)

    #: 引擎侧独立复核过（`artifacts/probe_engine_chankan.py`）：
    #: 同一手牌 `HandEvaluator.calc_from_text` 在 `chankan=False` 时
    #: `is_win=False / 0 番`，`chankan=True` 时 `is_win=True / 1 番（槍槓）`。
    #: 也就是说「无役能靠抢杠成立」是引擎的判定，不是我们自己的想当然——
    #: 只要我们这边漏了那 1 番，就会白白放过一手能和的牌。

    #: 已经振听的话，抢杠也要放过（抢杠不豁免振听）
    s6 = mk(H_NOYAKU)
    s6.melds[1] = [dict(s5.melds[1][0])]
    s6.furiten_turn = True
    a6 = decide(s6, [{"type": "kakan", "actor": 1, "pai": "5s",
                      "consumed": ["5s", "5s", "5s"]}])
    check("无役抢杠：已振听 → 不报", a6["type"], "none")

    # ── 鸣完听牌但无役：2026-12-16 用户新口径 ──
    print("\n== 鸣完听牌但所有和牌张都无役（2026-12-16 新口径） ==")
    import mjbot.meld as _meld

    #: **显式装一份配置当护栏。** 0.10.1 之前 `meld_value()` 的 finally 调的是
    #: `_meld.configure(enabled=False)`，会把整份 MeldConfig 重置成默认值——
    #: 后面 100 多条用例跑在「模块关着」的基线上。现在它恢复调用前的配置
    #: （`_meld.configure(cfg=_prev_cfg)`），这里照旧存一份 `_old` 兜底。
    _old = _meld.current()
    _ev = {"type": "dahai", "actor": 1, "pai": "5p"}
    try:
        _meld.configure(cfg=_meld.MeldConfig(enabled=True))
        _s = open_tenpai_state()
        _s.apply(_ev)
        #: **新口径**：听牌无役不再扣 `yaku_risk_pts` 满格，而是
        #: `should_meld` 把速度项与定型项清零（`gives_tenpai=True` 且
        #: `has_yaku_after=False` → factor=0），打点记正的形听打点
        #: `3000 / max(1.0, 17.5 − 11) = 461.538…`。实测这一手仍不碰，但原因换了：
        #: `V = 461.538/1000×2.4 + d_safety − route_cost ≈ −0.06 < 门槛 2.60`
        #: （旧口径的 V=2.925 靠 `d_speed=4.515`，现在被清零）。
        check("听牌无役 · 新口径：实测仍不碰（V≈−0.06 < 2.60）",
              decide(_s, [_ev])["type"], "none")

        #: `yaku_risk_pts` 已不参与听牌无役：置 0 不再「回到旧行为」，结果相同。
        _meld.configure(yaku_risk_pts=0.0)
        _s2 = open_tenpai_state()
        _s2.apply(_ev)
        check("关掉 yaku_risk_pts → 行为不变（听牌无役不扣它），仍不碰",
              decide(_s2, [_ev])["type"], "none")
    finally:
        _meld.configure(cfg=_old)

    # ── 2026-12-16 无役风险新口径：形听打点 / 速度清零 / prog 传递 ──
    print("\n== 无役风险新口径：听牌无役的形听打点与清零 ==")
    import mjbot.act as _act3
    import mjbot.potential as _pot3

    _orig_value3, _orig_ctx3 = _act3._meld_value, _act3._meld_ctx
    _cap3 = {}

    def _spy_value3(*a, **_k):
        r = _orig_value3(*a, **_k)
        _cap3["v"] = r
        _cap3["args"] = a
        return r

    def _spy_ctx3(*a, **_k):
        c = _orig_ctx3(*a, **_k)
        _cap3["ctx"] = c
        return c

    _act3._meld_value, _act3._meld_ctx = _spy_value3, _spy_ctx3
    try:
        _meld.configure(cfg=_meld.MeldConfig(enabled=True))
        _s3 = open_tenpai_state()
        _s3.apply(_ev)
        decide(_s3, [_ev])
        _v, _has, _prog = _cap3["v"]
        _c = _cap3["ctx"]
        _t = _cap3["args"][0]
        _args = _cap3["args"]
        check("听牌无役：_meld_value 的 has_yaku=False", _has, False)
        check("听牌无役：_meld_value 的 yaku_prog 固定 1.0", _prog, 1.0)
        check("形听打点 = 3000 / max(1.0, yaku_turns_total − turn)（被碰 5p 无宝牌进账）",
              round(_v.d_points, 9),
              round(_meld.MeldConfig().mumyaku_tenpai_pts
                    / max(1.0, _pot3.current().yaku_turns_total
                          - _t.state.turn), 9))
        check("  即 3000 / (17.5 − 11) = 461.538461538",
              round(_v.d_points, 9), round(3000.0 / (17.5 - 11), 9))
        check("ctx：gives_tenpai / has_yaku_after / yaku_progress_after",
              (_c.gives_tenpai, _c.has_yaku_after, _c.yaku_progress_after),
              (True, False, 1.0))
        #: 听牌无役：`should_meld` 的 V 应等于 `d_points/1000×points_weight
        #: + d_safety×safety_weight − route_cost + 例外加分`，**不含 d_speed 和
        #: tenkei**（旧口径这里还会加 `d_speed=4.515` 的速度分与定型项）。
        _bonus3 = sum(e.weight for e in _meld._triggers(_c, _t.cfg))
        _cost3 = _meld.route_cost(
            _c.n_melds, _c.turn, _t.cfg, dora=_c.dora, lost_han=_c.lost_han,
            open_han=_c.open_han, shanten=_c.shanten_before,
            has_yaku=_c.has_yaku_after, stress=_c.stress)
        check("听牌无役：V 不含 d_speed / tenkei（只剩形听打点 − 成本 + 例外）",
              round(_meld.should_meld(_v, _c, _t.cfg, _t.level).score, 9),
              round(_v.d_points / 1000.0 * _t.cfg.points_weight
                    + _v.d_safety * _t.cfg.safety_weight
                    - _cost3
                    - _t.cfg.chi_penalty * (_c.meld_kind == "chi")
                    - _t.cfg.defend_penalty * _t.level + _bonus3, 9))
        check("  V 低于门槛（没被 d_speed 4.515 顶过线）",
              _meld.should_meld(_v, _c, _t.cfg, _t.level).score
              < _t.cfg.meld_threshold_by_count[0], True)

        #: `yaku_risk_pts` = 4000 与 = 0：听牌无役的 `_meld_yaku_gain` 输出逐位相同。
        _g4000 = _act3._meld_yaku_gain(
            _t, _args[1], _args[2], _args[3], _args[4], _args[5], _args[7])
        _meld.configure(cfg=_meld.MeldConfig(enabled=True, yaku_risk_pts=0.0))
        _s4 = open_tenpai_state()
        _s4.apply(_ev)
        _t0 = _act3._meld_prepare(_s4, N["5p"], _s4.my_counts())
        _g0 = _act3._meld_yaku_gain(
            _t0, _args[1], _args[2], _args[3], _args[4], _args[5], _args[7])
        check("听牌无役：yaku_risk_pts=4000 与 =0 的 _meld_yaku_gain 逐位相同",
              _g0, _g4000)
        _cap3.clear()
        decide(_s4, [_ev])
        _v0, _has0, _prog0 = _cap3["v"]
        check("   yaku_risk_pts=0：d_points 仍只有形听打点",
              (_v0.d_points, _has0, _prog0), (_v.d_points, _has, _prog))
        check("   且 ctx.yaku_progress_after 仍传 1.0",
              _cap3["ctx"].yaku_progress_after, 1.0)
    finally:
        _act3._meld_value, _act3._meld_ctx = _orig_value3, _orig_ctx3
        _meld.configure(cfg=_old)

    # ── 2026-12-16 无役风险新口径：未听牌的 prog 传递与连续罚分 ──
    print("\n== 无役风险新口径：未听牌按 prog 折算（罚分仍在 d_points 里） ==")
    from dataclasses import replace as _rep3
    from mjbot.shape import shanten as _shanten3

    _H5 = ["1m", "1m", "4m", "7m", "1p", "4p", "7p",
           "1s", "4s", "7s", "E", "E", "S"]
    _s5 = mk(_H5)
    _counts5 = _s5.my_counts()
    _t5 = _act3._meld_prepare(_s5, N["1m"], _counts5)
    _after5 = list(_counts5)
    _after5[N["1m"]] -= 2
    _discard5 = N["S"]
    _ah5 = list(_after5)
    _ah5[_discard5] -= 1
    _after_n5 = _shanten3(_ah5, _t5.need - 1)
    _consumed5 = [N["1m"], N["1m"]]
    check("未听牌局面：after > 0（不走听牌那条路）", _after_n5 > 0, True)
    _melds_now5 = list(_s5.melds[0])
    _flat_now5 = [x for m in _melds_now5 for x in m["tiles"]]
    _flat_after5 = _flat_now5 + [N["1m"]] + _consumed5
    _melds_after5 = _melds_now5 + [{"kind": "pon",
                                    "tiles": [N["1m"]] + _consumed5}]
    _prog5 = _pot3.open_yaku_progress(
        _ah5, _flat_after5, len(_melds_now5) + 1, _melds_after5,
        seat_wind=_s5.seat_wind(0), round_wind=_s5.round_wind(),
        dora=_pot3.dora_types(_s5.dora_markers), turn=_s5.turn)
    check("构造的未听牌局面 prog 在 (0,1)：能区分 0 / 1 两档",
          0.0 < _prog5 < 1.0, True)
    _g5 = _act3._meld_yaku_gain(_t5, "pon", N["1m"], _after5, _discard5,
                                _after_n5, _consumed5)
    check("_meld_yaku_gain 返回 (has_yaku, pts, prog)：未听牌默认 has_yaku=True",
          (_g5[0], _g5[2]), (True, _prog5))
    #: `yaku_risk_pts=0`：罚分没有，但 prog 仍被算出来返回（不是 1.0）。
    _t5_z = _rep3(_t5, cfg=_rep3(_t5.cfg, yaku_risk_pts=0.0))
    _g5_z = _act3._meld_yaku_gain(_t5_z, "pon", N["1m"], _after5, _discard5,
                                  _after_n5, _consumed5)
    check("yaku_risk_pts=0：prog 仍返回（缩放不会失效）",
          _g5_z[2], _prog5)
    check("  yaku_risk_pts=0：pts 比默认高 800 点（不再扣罚分）",
          round(_g5_z[1] - _g5[1], 9), 800.0)
    check("罚分恰好是 yaku_risk_pts × (1 − prog) = 4000 × 0.2 = 800 点",
          round(_g5_z[1] - _g5[1], 9),
          round(4000.0 * (1.0 - _prog5), 9))
    #: `potential_pts_per_point=0`：潜力分不算，但 prog 照样返回、罚分照样扣。
    _t5_p = _rep3(_t5, cfg=_rep3(_t5.cfg, potential_pts_per_point=0.0))
    _g5_p = _act3._meld_yaku_gain(_t5_p, "pon", N["1m"], _after5, _discard5,
                                  _after_n5, _consumed5)
    check("potential_pts_per_point=0：prog 仍返回",
          _g5_p[2], _prog5)
    check("  pts 只剩 −yaku_risk_pts×(1−prog) = −800",
          round(_g5_p[1], 9),
          round(-4000.0 * (1.0 - _prog5), 9))
    #: `_meld_ctx` 把 prog 传进 ctx；`should_meld` 用它把 d_speed 项按 prog 折算。
    _c5 = _act3._meld_ctx(
        _t5, "pon", _after_n5, True, counts_after=_after5, han_after=-1,
        eff_after=0, discard=_discard5, yaku_progress_after=_g5_z[2])
    check("_meld_ctx：gives_tenpai=False / yaku_progress_after=prog",
          (_c5.gives_tenpai, _c5.yaku_progress_after), (False, _prog5))
    _vv5 = _meld.MeldValue(d_speed=10.0)
    _zz5 = _meld.MeldValue()
    _w5 = 10.0 * _t5.cfg.speed_weight * _t5.cfg.situation_gain
    _c5_1 = _rep3(_c5, yaku_progress_after=1.0)
    check("should_meld：d_speed 项按 prog 缩放（10 × 0.8 = 8）",
          round(_meld.should_meld(_vv5, _c5, _t5.cfg).score
                - _meld.should_meld(_zz5, _c5, _t5.cfg).score, 9),
          round(_w5 * _prog5, 9))
    check("  对照 yaku_progress_after=1.0：d_speed 项 = 10",
          round(_meld.should_meld(_vv5, _c5_1, _t5.cfg).score
                - _meld.should_meld(_zz5, _c5_1, _t5.cfg).score, 9),
          round(_w5, 9))

    # ── 暗杠不算副露次数（2026-12-15）：MeldContext.n_melds 只数明副露 ──
    # `_meld_ctx` 原来填 `len(state.melds)`，把暗杠也算一格 → 暗杠后的下一次
    # 吃 / 碰会走第 1 格（成本 1.05 / 门槛 1.3），应走第 0 格（1.86 / 2.6）。
    print("\n== 暗杠不算副露次数（n_melds 口径） ==")
    from types import SimpleNamespace
    import mjbot.act as _act2
    ANKAN1M = {"tiles": [N["1m"]] * 4, "open": False, "kind": "ankan"}
    HAND13 = ["2m", "3m", "4m", "4m", "4m", "4m", "5p", "6p", "7p",
              "8s", "8s", "9s", "9s"]
    HAND10 = HAND13[:10]
    HAND7 = HAND13[:7]

    def _ctx_of(state):
        t = SimpleNamespace(state=state, me=0, before=1, eff_before=0,
                            menzen=False, plan=SimpleNamespace(target_han=0),
                            target=-1, opps=(), counts=state.my_counts())
        return _act2._meld_ctx(t, "pon", after=1)

    check("无副露 → n_melds 0", _ctx_of(mk(HAND13)).n_melds, 0)
    check("一副暗杠 → n_melds 仍是 0（不是 len(melds)=1）",
          _ctx_of(mk(HAND10, melds=[ANKAN1M])).n_melds, 0)
    check("暗杠 + 碰 → n_melds 1（只数碰那一组）",
          _ctx_of(mk(HAND7, melds=[ANKAN1M] + PON5P)).n_melds, 1)

    # 杠路径的 ctx 与吃碰同一口径：暗杠不算、加杠不增组。
    _v, _c = _act2._kan_try(mk(HAND13, drawn="1m"), "ankan", N["1m"], 0.0)
    check("_kan_try 暗杠 ctx.n_melds = 0", _c.n_melds, 0)
    _v, _c = _act2._kan_try(
        mk(["2p", "3p", "4p", "6s", "7s", "8s", "9s"], drawn="5p",
           melds=[ANKAN1M] + PON5P), "kakan", N["5p"], 0.0)
    check("_kan_try 暗杠 + 碰后加杠 ctx.n_melds = 1（暗杠不算）", _c.n_melds, 1)

    # ── 2026-12-16：混全带 / 纯全带两个入参在杠与鸣牌路径上补传 ──
    print("\n== 混全带 / 纯全带入参：杠 / 鸣牌路径传 chanta_dora / hand_red_kinds ==")
    _cap6 = {"yv": [], "op": []}
    _orig_yv6, _orig_op6 = _act2.yaku_value, _act2.open_yaku_progress

    def _rec_yv6(*a, **kw):
        _cap6["yv"].append(dict(kw))
        return _orig_yv6(*a, **kw)

    def _rec_op6(*a, **kw):
        _cap6["op"].append(dict(kw))
        return _orig_op6(*a, **kw)

    #: 杠：手牌含 5p 一张（赤），首张指示牌 8m → 宝牌 9m。
    _s6k = mk(HAND13, drawn="1m")
    _s6k.hand_red_kinds = {N["5p"]}
    _s6k.dora_markers = [N["8m"]]
    try:
        _act2.yaku_value = _rec_yv6
        _act2.open_yaku_progress = _rec_op6
        _act2._kan_try(_s6k, "ankan", N["1m"], 0.0)
    finally:
        _act2.yaku_value, _act2.open_yaku_progress = _orig_yv6, _orig_op6
    check("杠路径：yaku_value(before13 / after) 都传 chanta_dora = 9m、hand_red_kinds = {5p}",
          [(kw.get("chanta_dora"), kw.get("hand_red_kinds"))
           for kw in _cap6["yv"]],
          [(N["9m"], {N["5p"]}), (N["9m"], {N["5p"]})])

    #: 加杠：手里唯一一张 5p 是赤 → 杠走之后手牌区不再含赤（按 counts 过滤为空）。
    _cap6["yv"].clear()
    _cap6["op"].clear()
    _s6l = mk(["2p", "3p", "4p", "6s", "7s", "8s", "9s"], drawn="5p",
              melds=[ANKAN1M] + PON5P)
    _s6l.hand_red_kinds = {N["5p"]}
    _s6l.dora_markers = [N["8m"]]
    try:
        _act2.yaku_value = _rec_yv6
        _act2.open_yaku_progress = _rec_op6
        _act2._kan_try(_s6l, "kakan", N["5p"], 0.0)
    finally:
        _act2.yaku_value, _act2.open_yaku_progress = _orig_yv6, _orig_op6
    check("加杠拿走唯一一张 5p（赤）→ hand_red_kinds 过滤为空；chanta_dora 仍传 9m",
          [(kw.get("chanta_dora"), kw.get("hand_red_kinds"))
           for kw in _cap6["yv"]],
          [(N["9m"], set()), (N["9m"], set())])

    #: 鸣牌（碰 1m 后打 S，未听牌）：手牌含 5p 一张（赤），宝牌仍取首张指示牌 8m。
    _H6 = ["1m", "1m", "4m", "7m", "1p", "5p", "7p",
           "1s", "4s", "7s", "E", "E", "S"]
    _s6m = mk(_H6)
    _s6m.hand_red_kinds = {N["5p"]}
    _s6m.dora_markers = [N["8m"]]
    _counts6 = _s6m.my_counts()
    _t6 = _act2._meld_prepare(_s6m, N["1m"], _counts6)
    _after6 = list(_counts6)
    _after6[N["1m"]] -= 2
    _ah6 = list(_after6)
    _ah6[N["S"]] -= 1
    _after_n6 = _shanten3(_ah6, _t6.need - 1)
    _cap6["yv"].clear()
    _cap6["op"].clear()
    try:
        _act2.yaku_value = _rec_yv6
        _act2.open_yaku_progress = _rec_op6
        _act2._meld_yaku_gain(_t6, "pon", N["1m"], _after6, N["S"],
                              _after_n6, [N["1m"], N["1m"]])
    finally:
        _act2.yaku_value, _act2.open_yaku_progress = _orig_yv6, _orig_op6
    check("鸣牌路径：open_yaku_progress 1 次 + yaku_value 2 次都传 chanta_dora = 9m、hand_red_kinds = {5p}",
          [(kw.get("chanta_dora"), kw.get("hand_red_kinds"))
           for kw in _cap6["op"] + _cap6["yv"]],
          [(N["9m"], {N["5p"]})] * 3)

    #: 同一局面改打 5p（手里唯一一张赤）：after_hand 不再含 5p → 集合为空；
    #: before（b13，鸣前 13 张）仍含赤 → 保留 {5p}。
    _ah6b = list(_after6)
    _ah6b[N["5p"]] -= 1
    _after_n6b = _shanten3(_ah6b, _t6.need - 1)
    _cap6["yv"].clear()
    _cap6["op"].clear()
    try:
        _act2.yaku_value = _rec_yv6
        _act2.open_yaku_progress = _rec_op6
        _act2._meld_yaku_gain(_t6, "pon", N["1m"], _after6, N["5p"],
                              _after_n6b, [N["1m"], N["1m"]])
    finally:
        _act2.yaku_value, _act2.open_yaku_progress = _orig_yv6, _orig_op6
    check("打掉手里唯一一张 5p（赤）→ after_hand 的 hand_red_kinds 为空，before 仍持赤",
          [kw.get("hand_red_kinds") for kw in _cap6["op"] + _cap6["yv"]],
          [set(), {N["5p"]}, set()])

    print(f"\n{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
