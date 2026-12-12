"""役种判定的正反例。

断言主要看「有没有这个役」，不卡总番——因为役会复合，一手牌算出来几番
取决于几个役撞在一起，那个数随用例微调就变。总番只在无役那条精确断言。

平和单独一组四个正反例：它是唯一还要看「怎么等的」的役。

    python test_yaku.py
"""


import sys
from pathlib import Path

#: 让 `python tests/test_yaku.py` 和 `python -m tests.test_yaku` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sys

sys.path.insert(0, ".")

from mjbot.tiles import NAME_TO_ID as N
from mjbot.yaku import score_hand, score_yaku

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


def cnt(names):
    c = [0] * 34
    for x in names:
        c[N[x]] += 1
    return c


def yaku_of(names, win, **kw):
    hand = list(names)
    hand.remove(win)
    y, t = score_yaku(cnt(hand), [], N[win], **kw)
    return [n for n, _ in y], t


def has(label, names, win, want, **kw):
    y, _ = yaku_of(names, win, **kw)
    check(label, want in y, True)


def lacks(label, names, win, want, **kw):
    y, _ = yaku_of(names, win, **kw)
    check(label, want in y, False)


# 123m 456m 789p 234s 99s，和 4s 是两面
def main() -> int:
    global ok, fail
    P1 = ["1m", "2m", "3m", "4m", "5m", "6m", "7p", "8p", "9p",
          "2s", "3s", "4s", "9s", "9s"]

    print("== 逐个役 ==")
    has("立直", P1, "4s", "立直", is_riichi=True)
    has("门清自摸", P1, "4s", "门清自摸", is_tsumo=True)
    has("断幺九", ["2m", "3m", "4m", "5m", "6m", "7m", "2p", "3p", "4p",
                   "5p", "6p", "7p", "5s", "5s"], "4p", "断幺九")
    has("役牌（P 就是白）", ["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s",
                            "P", "P", "P", "5s", "5s"], "P", "役牌 白")
    has("一杯口", ["1m", "1m", "2m", "2m", "3m", "3m", "4p", "5p", "6p",
                   "7p", "8p", "9p", "9s", "9s"], "3m", "一杯口")
    has("混一色", ["1m", "2m", "3m", "4m", "5m", "6m", "2m", "3m", "4m",
                   "1m", "1m", "E", "E", "E"], "6m", "混一色")
    has("清一色", ["1m", "2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m",
                   "2m", "3m", "4m", "5m", "5m"], "9m", "清一色")
    has("七对子", ["1m", "1m", "2m", "2m", "3p", "3p", "4p", "4p",
                   "5s", "5s", "6s", "6s", "E", "E"], "E", "七对子")
    has("对对和", ["1m", "1m", "1m", "4m", "4m", "4m", "2p", "2p", "2p",
                   "3s", "3s", "3s", "5m", "5m"], "4m", "对对和")
    has("三暗刻", ["1m", "1m", "1m", "4m", "4m", "4m", "2p", "2p", "2p",
                   "3s", "3s", "3s", "5m", "5m"], "4m", "三暗刻")
    has("三色同顺", ["1m", "2m", "3m", "1p", "2p", "3p", "1s", "2s", "3s",
                     "4m", "5m", "6m", "9m", "9m"], "3s", "三色同顺")
    has("一气通贯", ["1m", "2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m",
                     "1p", "2p", "3p", "9p", "9p"], "3p", "一气通贯")
    has("混全带幺九", ["1m", "2m", "3m", "7m", "8m", "9m", "1p", "2p", "3p",
                       "7s", "8s", "9s", "E", "E"], "3p", "混全带幺九")
    has("纯全带幺九", ["1m", "1m", "1m", "2m", "3m", "7m", "8m", "9m",
                       "1p", "2p", "3p", "7s", "8s", "9s"], "1m", "纯全带幺九")

    print("\n== 平和：唯一要看「怎么等的」的役 ==")
    has("两面和 4s 算平和", P1, "4s", "平和")
    # 13m 等 2m 是嵌张，和出来同样的形，但不算平和
    lacks("嵌张和 2m 不算平和",
          ["1m", "3m", "4m", "5m", "6m", "7p", "8p", "9p",
           "2s", "3s", "4s", "9s", "9s", "2m"], "2m", "平和")
    # 12m 等 3m 是边张
    lacks("边张和 3m 不算平和",
          ["1m", "2m", "4m", "5m", "6m", "7p", "8p", "9p",
           "2s", "3s", "4s", "9s", "9s", "3m"], "3m", "平和")
    # 9s 单骑
    lacks("单骑和 9s 不算平和",
          ["1m", "2m", "3m", "4m", "5m", "6m", "7p", "8p", "9p",
           "2s", "3s", "4s", "9s", "9s"], "9s", "平和")

    print("\n== 边界 ==")
    # 嵌张那手牌，门清荣和：断幺不成立（有 1m），平和不成立（嵌张），
    # 别的役也没有——**判成无役的后果是不和**，宁可少和一次，
    # 不可发一个 host 判非法的 hora。
    _, t = yaku_of(["1m", "3m", "4m", "5m", "6m", "7p", "8p", "9p",
                    "2s", "3s", "4s", "9s", "9s", "2m"], "2m")
    check("嵌张那手是无役，0 番", t, 0)

    # 有立直就一定不是无役
    _, t = yaku_of(["1m", "3m", "4m", "5m", "6m", "7p", "8p", "9p",
                    "2s", "3s", "4s", "9s", "9s", "2m"], "2m", is_riichi=True)
    check("同样的牌加上立直就是 1 番", t, 1)

    print("\n== 新加的普通役 ==")
    # 112233m 445566p 77s：两组 123m、两组 456p
    has("二杯口", ["1m", "1m", "2m", "2m", "3m", "3m", "4p", "4p", "5p", "5p",
                  "6p", "6p", "7s", "7s"], "3m", "二杯口")
    lacks("二杯口那手不再另算一杯口", ["1m", "1m", "2m", "2m", "3m", "3m",
                                    "4p", "4p", "5p", "5p", "6p", "6p",
                                    "7s", "7s"], "3m", "一杯口")
    has("三色同刻", ["1m", "1m", "1m", "1p", "1p", "1p", "1s", "1s", "1s",
                    "2m", "3m", "4m", "5p", "5p"], "1m", "三色同刻")
    has("小三元", ["P", "P", "P", "F", "F", "F", "2m", "3m", "4m", "5p", "6p",
                  "7p", "C", "C"], "P", "小三元")
    # 混老头用七对子形，免得自己长成四暗刻
    has("混老头（七对子形）", ["1m", "1m", "9m", "9m", "1p", "1p", "9p", "9p",
                           "E", "E", "S", "S", "W", "W"], "W", "混老头")
    # 混老头和混全带不复合：全是幺九的手牌当然满足混全带，但天凤规不叠加
    MH = ["1m", "1m", "1m", "9m", "9m", "9m", "1p", "1p", "1p",
          "E", "E", "E", "P", "P"]
    lacks("混老头不与混全带复合", MH, "1m", "混全带幺九")
    has("混老头荣和那手还是对对和", MH, "1m", "对对和")
    # 混老头2 + 连风2（自风场风都是东，一个东刻子给两份）+ 对对和2 + 三暗刻2 = 8 番
    _, t = yaku_of(MH, "1m")
    check("混老头荣和是 8 番", t, 8)

    print("\n== 暗刻的明暗：荣和补进去的那个不算暗刻 ==")
    SAN = ["1m", "1m", "1m", "4m", "4m", "4m", "2p", "2p", "2p",
           "3s", "4s", "5s", "9m", "9m"]
    has("三暗刻：自摸算", SAN, "4m", "三暗刻", is_tsumo=True)
    lacks("三暗刻：荣和补在刻子里就不算", SAN, "4m", "三暗刻")
    # 而且这手荣和之后别的役也全不成立——无役，不能报和
    _, t = yaku_of(SAN, "4m")
    check("荣和补刻那手是无役", t, 0)

    print("\n== 高点法要跨拆法比：刻子还是顺子 ==")
    # 同一手牌两条路：
    #   111 + 222 + 333 + 789s + 11s   三暗刻 3 番 40 符 -> 5200
    #   123 + 123 + 123 + 789s + 11s   一杯口+纯全带 5 番 30 符 -> 8000
    # 取后者。两条路各自内部都按「有顺子就归顺子」走，胜负另由点数决定。
    TRIPLE = ["1m", "1m", "1m", "2m", "2m", "2m", "3m", "3m", "3m",
              "1s", "1s", "7s", "8s", "9s"]
    _, t = yaku_of(TRIPLE, "3m", is_tsumo=True)
    check("11122233m + 3m 走顺子那条（5 番）", t, 5)
    has("…所以有纯全带幺九", TRIPLE, "3m", "纯全带幺九", is_tsumo=True)
    lacks("…三个刻子那条路被放弃，三暗刻不出现", TRIPLE, "3m", "三暗刻", is_tsumo=True)

    print("\n== 同一手牌，副露之后结论反过来 ==")
    # 789s 变成明顺子之后，一杯口是门清限定，顺子那条路塌了：
    #   111+222+333   三暗刻 2 番 40 符 -> 2700   ← 这次是它赢
    #   123×3         纯全带 2 番 30 符 -> 2000
    OPEN10 = ["1m", "1m", "1m", "2m", "2m", "2m", "3m", "3m", "1s", "1s"]
    _r = score_hand(cnt(OPEN10), [[N["7s"], N["8s"], N["9s"]]], N["3m"], is_tsumo=True)
    check("789s 副露后改走刻子那条",
          (_r["han"], _r["fu"], [n for n, _ in _r["yaku"]]), (2, 40, ["三暗刻"]))

    print("\n== 两个杠、一副吃，手里只剩一对 ==")
    # 副露 7777z | 暗杠 8888s | 吃 123m | 3499p | 5pr 荣和
    #   役：役牌中 1 + 赤宝 1 = 2 番
    #   符：底 20 + 中明杠 16 + 8s 暗杠 16 + 嵌张 2 = 54 → 60
    #   点：2 番 60 符，基本点 60×2^4 = 960，子家荣和 3840 → 3900
    # 这一手同时压着三件事：杠的明暗符不一样、和牌张是嵌张、赤五在手上。
    TWO_KAN = ["3p", "4p", "9p", "9p"]
    _f = [{"tiles": [N["C"]] * 4, "open": True},          # 中 明杠
          {"tiles": [N["8s"]] * 4, "open": False},        # 8s 暗杠
          {"tiles": [N["1m"], N["2m"], N["3m"]], "open": True}]
    _r = score_hand(cnt(TWO_KAN), _f, N["5p"], is_tsumo=False, dora=1)
    check("2 番 60 符 3900 点",
          (_r["han"], _r["fu"], _r["points"]), (2, 60, 3900))

    print("\n== 局信息役（靠 flags 传）==")
    has("一发", P1, "4s", "一发", is_riichi=True, flags={"ippatsu": True})
    has("海底摸月", P1, "4s", "海底摸月", is_tsumo=True, flags={"haitei": True})
    has("河底捞鱼", P1, "4s", "河底捞鱼", flags={"houtei": True})
    lacks("荣和时没有海底摸月", P1, "4s", "海底摸月", flags={"haitei": True})
    lacks("自摸时没有河底捞鱼", P1, "4s", "河底捞鱼", is_tsumo=True,
          flags={"houtei": True})
    lacks("不给 flag 就没有一发", P1, "4s", "一发", is_riichi=True)
    has("抢杠", P1, "4s", "抢杠", flags={"chankan": True})
    lacks("不给 flag 就没有抢杠", P1, "4s", "抢杠")

    #: **抢杠是唯一一个「不立直也能有役」的入口。** 立直、门清自摸各占 1 番，
    #: 所以那两类手永远走不到「无役」这一支；只有静听的手才会。这条要钉住的
    #: 就是那个入口本身：`_flag_yaku` 里那一行要是漏接，或者 `consider` 在
    #: `real <= 0` 时提前 return，症状都是「该抢的不抢」——而它在立直占绝大多数
    #: 的牌谱里几乎不显形。
    #:
    #: 123m 789m 123p 46s 白白，坎张听 5s。成和形 123m 789m 123p 456s 白白：
    #:   断幺九   123m / 789m / 123p 都带幺九        → 不是
    #:   平和     雀头是白（三元牌）                  → 不是
    #:   一杯口   四组顺子互不相同                    → 不是
    #:   三色同顺 只有 m/p 的 123，s 那边是 456       → 不是
    #:   混全带   456s 不带幺九                        → 不是
    #:   混/清    三门                                → 不是
    #:   役牌     白白是**雀头**不是刻子               → 不是
    NOYAKU = ["1m", "2m", "3m", "7m", "8m", "9m", "1p", "2p", "3p",
              "4s", "6s", "P", "P", "5s"]
    _y, _t = yaku_of(NOYAKU, "5s")
    check("无役手牌：牌面 0 番", _t, 0)
    _y, _t = yaku_of(NOYAKU, "5s", flags={"chankan": True})
    check("  同一手 + 抢杠 → 1 番", _t, 1)
    check("  役只有抢杠", _y, ["抢杠"])


    def full_of(names, win, fuuro=None, **kw):
        hand = list(names)
        hand.remove(win)
        return score_hand(cnt(hand), fuuro or [], N[win], **kw)


    def ids(*names):
        return [N[x] for x in names]


    def yk(label, names, win, want_mult, want_points, **kw):
        r = full_of(names, win, **kw)
        check(label, (r["yakuman"], r["points"]), (want_mult, want_points))


    print("\n== 役满 ==")
    # 和牌前 13 张：一种两张、其余 11 种各一张、缺 C → 只听 C
    yk("国士无双（单面）", ["1m", "1m", "9m", "1p", "9p", "1s", "9s",
                        "E", "S", "W", "N", "P", "F", "C"], "C", 1, 32000)
    # 和牌前 13 张正好十三种各一张 → 十三面
    yk("国士无双十三面", ["1m", "9m", "1p", "9p", "1s", "9s", "E", "S", "W", "N",
                      "P", "F", "C", "1m"], "1m", 2, 64000)
    yk("四暗刻", ["1m", "1m", "1m", "2p", "2p", "2p", "3s", "3s", "3s",
                "E", "E", "E", "9m", "9m"], "1m", 1, 32000, is_tsumo=True)
    yk("四暗刻单骑（荣和也行，双倍）",
       ["1m", "1m", "1m", "2p", "2p", "2p", "3s", "3s", "3s",
        "E", "E", "E", "9m", "9m"], "9m", 2, 64000)
    # 荣和补在刻子里：四暗刻不成立，降成三暗刻
    r = full_of(["1m", "1m", "1m", "2p", "2p", "2p", "3s", "3s", "3s",
                 "E", "E", "E", "9m", "9m"], "1m")
    check("四暗刻荣和降成三暗刻", (r["yakuman"], r["han"]), (0, 6))
    yk("大三元", ["P", "P", "P", "F", "F", "F", "C", "C", "C",
                "2m", "3m", "4m", "5s", "5s"], "P", 1, 32000, is_tsumo=True)
    yk("小四喜", ["E", "E", "E", "S", "S", "S", "W", "W", "W",
                "2m", "3m", "4m", "N", "N"], "E", 1, 32000, is_tsumo=True)
    yk("大四喜 + 四暗刻 = 三倍",
       ["E", "E", "E", "S", "S", "S", "W", "W", "W", "N", "N", "N", "5m", "5m"],
       "E", 3, 96000, is_tsumo=True)
    yk("字一色（七对子形）", ["E", "E", "S", "S", "W", "W", "N", "N",
                        "P", "P", "F", "F", "C", "C"], "C", 1, 32000)
    yk("绿一色", ["2s", "3s", "4s", "2s", "3s", "4s", "6s", "6s", "6s",
                "8s", "8s", "8s", "F", "F"], "2s", 1, 32000, is_tsumo=True)
    yk("清老头 + 四暗刻", ["1m", "1m", "1m", "9m", "9m", "9m", "1p", "1p", "1p",
                       "9p", "9p", "9p", "1s", "1s"], "1m", 2, 64000,
       is_tsumo=True)
    # 和牌前是 1112345678999 这种九面听，才是纯正
    yk("纯正九莲宝灯", ["1m", "1m", "1m", "2m", "3m", "4m", "5m", "6m", "7m",
                    "8m", "9m", "9m", "9m", "6m"], "6m", 2, 64000, is_tsumo=True)
    # 和牌前是 1111m 2345678m 99m，只听 9m → 单面
    yk("九莲宝灯（单面）", ["1m", "1m", "1m", "1m", "2m", "3m", "4m", "5m", "6m",
                      "7m", "8m", "9m", "9m", "9m"], "9m", 1, 32000,
       is_tsumo=True)
    yk("天和", P1, "4s", 1, 32000, is_tsumo=True, flags={"tenhou": True})
    # 役满不吃普通番：这手同时是混一色 + 一杯口 + 门清自摸
    r = full_of(["2s", "3s", "4s", "2s", "3s", "4s", "6s", "6s", "6s",
                 "8s", "8s", "8s", "F", "F"], "2s", is_tsumo=True)
    check("役满不叠普通番", r["han"], 0)

    print("\n== 杠 ==")
    ANKAN_2M = [{"tiles": ids("2m", "2m", "2m", "2m"), "open": False,
                "kind": "ankan"}]
    DAIMIN_2M = [{"tiles": ids("2m", "2m", "2m", "2m"), "open": True,
                  "kind": "daiminkan"}]
    # 234m 567m 234p + 55s 雀头，另有一组 2m 杠
    H11 = ["2m", "3m", "4m", "5m", "6m", "7m", "2p", "3p", "4p", "5s", "5s"]

    r = full_of(H11, "5s", fuuro=ANKAN_2M, is_tsumo=True)
    check("暗杠不破门清（门清自摸成立）",
          "门清自摸" in [n for n, _ in r["yaku"]], True)
    check("暗杠中张 16 符 + 自摸 2 + 单骑 2 = 40", r["fu"], 40)

    r = full_of(H11, "5s", fuuro=DAIMIN_2M, is_tsumo=True)
    check("明杠破门清（门清自摸不成立）",
          "门清自摸" in [n for n, _ in r["yaku"]], False)

    # 杠在判役时和碰是同一种东西。这里三组暗刻加一组**明**杠：不构成四暗刻，
    # 正好只剩对对和。（换成暗杠就是四暗刻了，下面那条测的就是它。）
    r = full_of(["5p", "5p", "5p", "7s", "7s", "7s", "E", "E", "E", "9s", "9s"],
                "E", fuuro=DAIMIN_2M, is_tsumo=True)
    check("杠也算一组刻子（对对和）",
          "对对和" in [n for n, _ in r["yaku"]], True)
    # 同一手换成暗杠：四个暗刻，是四暗刻
    r = full_of(["5p", "5p", "5p", "7s", "7s", "7s", "E", "E", "E", "9s", "9s"],
                "E", fuuro=ANKAN_2M, is_tsumo=True)
    check("暗杠也算一个暗刻（凑成四暗刻）", r["yakuman"], 1)

    print("\n== 宝牌 ==")
    # 234m 567m 234p 567p + 55s 雀头，和 4p。4p 补在 23p 后面是两面，
    # 所以平和也成立：断幺 1 + 平和 1 + 表宝 2 + 里宝 1 = 5 番
    r = full_of(["2m", "3m", "4m", "5m", "6m", "7m", "2p", "3p", "4p",
                 "5p", "6p", "7p", "5s", "5s"], "4p", dora=2, ura=1)
    check("表宝和里宝都是加番", r["han"], 5)
    check("  表宝记在役表里", "宝牌" in [n for n, _ in r["yaku"]], True)
    check("  里宝也记在役表里", "里宝" in [n for n, _ in r["yaku"]], True)
    # 无役的时候宝牌救不了：宝牌不是役
    r = full_of(["1m", "3m", "4m", "5m", "6m", "7p", "8p", "9p",
                 "2s", "3s", "4s", "9s", "9s", "2m"], "2m", dora=3)
    check("无役时宝牌不能顶替役", (r["han"], r["points"]), (0, 0))

    print("\n== 无役 ==")

    print(f"\n{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
