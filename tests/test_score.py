"""符与点数的正例。

符的用例都是手工能算的：底符 20、门清荣和 +10、自摸 +2、幺九暗刻 +8、
七对子固定 25、平和自摸固定 20、副露凑成 20 的话按 30 算。

点数的用例取的是「切上规」最容易出错的几个：同样 30 符 3 番，
子家自摸 4000、荣和 3900，差的那 100 点是三次切上。
"""


import sys
from pathlib import Path

#: 让 `python tests/test_score.py` 和 `python -m tests.test_score` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sys

sys.path.insert(0, ".")

from mjbot.score import (basic_points, compute_fu, hand_points,   # noqa: E402
                         kan_fu_delta)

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


# compute_fu(meld_list, fuuro, pair, win_tile, is_tsumo, closed,
#            is_pinfu, is_chiitoi, seat_wind, round_wind)
def main() -> int:
    global ok, fail
    SHUN = [("shun", 0, 0)]  # 123m
    PAIR = 13                # 5p
    WIN = 4                  # 5m

    print("== 符 ==")
    check("平和自摸固定 20 符",
          compute_fu(SHUN, [], PAIR, WIN, True, True, True, False, 27, 27), 20)
    check("平和荣和 20+10 = 30 符",
          compute_fu(SHUN, [], PAIR, WIN, False, True, True, False, 27, 27), 30)
    check("七对子固定 25 符",
          compute_fu([], [], 0, 0, False, True, False, True, 27, 27), 25)

    # 111m 暗刻（幺九暗刻 8 符）+ 自摸 2 符
    check("幺九暗刻 +8、自摸 +2 = 30 符",
          compute_fu([("kou", 0)], [], PAIR, WIN, True, True, False, False, 27, 27), 30)

    # 副露和牌凑成 20 符时按 30 算
    check("副露 20 符按 30 算",
          compute_fu([], [], PAIR, WIN, False, False, False, False, 27, 27), 30)

    # 单骑：和牌张就是雀头。20 底 + 10 门清荣和 + 2 单骑 = 32，切上到 40
    check("单骑 +2 → 32 切上成 40",
          compute_fu([("shun", 0, 0)], [], WIN, WIN, False, True, False, False, 27, 27),
          40)

    print("\n== 点数：切上 ==")
    check("子家 30 符 3 番 荣和 = 3900", hand_points(3, 30, False, False)["total"], 3900)
    check("子家 30 符 3 番 自摸 = 4000", hand_points(3, 30, False, True)["total"], 4000)
    check("  自摸的每一笔各自切上", hand_points(3, 30, False, True)["pay"], [0, 1000, 1000, 2000])
    check("亲家 30 符 3 番 荣和 = 5800", hand_points(3, 30, True, False)["total"], 5800)
    check("亲家 30 符 3 番 自摸 = 6000", hand_points(3, 30, True, True)["total"], 6000)
    check("子家 20 符 1 番 荣和 = 700", hand_points(1, 20, False, False)["total"], 700)
    check("子家 20 符 1 番 自摸 = 800", hand_points(1, 20, False, True)["total"], 800)

    print("\n== 点数：满贯以上 ==\n")
    check("基本点 5 番 = 2000（满贯）", basic_points(5, 30), 2000)
    check("  子家荣和 8000", hand_points(5, 30, False, False)["total"], 8000)
    check("  亲家荣和 12000", hand_points(5, 30, True, False)["total"], 12000)
    check("  子家自摸 8000", hand_points(5, 30, False, True)["total"], 8000)
    check("跳满 子家荣和 12000", hand_points(6, 30, False, False)["total"], 12000)
    check("倍满 子家荣和 16000", hand_points(8, 30, False, False)["total"], 16000)
    check("三倍满 子家荣和 24000", hand_points(11, 30, False, False)["total"], 24000)
    check("役满 子家荣和 32000", hand_points(13, 30, False, False)["total"], 32000)

    # 满贯的边界：4 番 30 符够不到，4 番 40 符才够
    check("4 番 30 符不到满贯（7700）",
          hand_points(4, 30, False, False)["total"], 7700)
    check("4 番 40 符切上满贯（8000）",
          hand_points(4, 40, False, False)["total"], 8000)
    check("3 番 70 符切上满贯（8000）",
          hand_points(3, 70, False, False)["total"], 8000)

    print("\n== 点数：役满 ==")
    # 役满不走番数，直接给基本点。8000 代进同一套公式就是标准支付。
    check("役满 子家荣和 32000", hand_points(0, 0, False, False, 1)["total"], 32000)
    check("役满 亲家荣和 48000", hand_points(0, 0, True, False, 1)["total"], 48000)
    check("  子家自摸每家 8000 / 亲 16000",
          hand_points(0, 0, False, True, 1)["pay"], [0, 8000, 8000, 16000])
    check("  子家自摸合计 32000", hand_points(0, 0, False, True, 1)["total"], 32000)
    check("  亲家自摸 16000 all",
          hand_points(0, 0, True, True, 1)["pay"], [0, 16000, 16000, 16000])
    check("  亲家自摸合计 48000", hand_points(0, 0, True, True, 1)["total"], 48000)
    check("双倍役满 子家荣和 64000", hand_points(0, 0, False, False, 2)["total"], 64000)
    check("双倍役满 亲家荣和 96000", hand_points(0, 0, True, False, 2)["total"], 96000)
    check("三倍役满 子家荣和 96000", hand_points(0, 0, False, False, 3)["total"], 96000)
    check("役满时番数不参与", basic_points(0, 0, 1), 8000)
    check("label 认双倍", hand_points(0, 0, False, False, 2)["label"], "2倍役满")
    check("累计役满也按 8000 算", basic_points(13, 30), 8000)

    print("\n== 杠的符 ==")
    # 四张同种是杠，暗杠 16/32、明杠 8/16。这里是「20 底 + 杠符」，
    # 门清荣和那 10 符要看 closed 参数——暗杠不破门清，所以暗杠那两行带着它。
    KAN_1M = [("kan", 0)]   # 1111m，幺九
    KAN_2M = [("kan", 1)]   # 2222m，中张
    check("暗杠幺九 32 符（+门清荣和 10）= 70",
          compute_fu([], KAN_1M, PAIR, WIN, False, True, False, False, 27, 27,
                     fuuro_open=[False]), 70)
    check("暗杠中张 16 符（+门清荣和 10）= 50",
          compute_fu([], KAN_2M, PAIR, WIN, False, True, False, False, 27, 27,
                     fuuro_open=[False]), 50)
    check("明杠幺九 16 符 = 40",
          compute_fu([], KAN_1M, PAIR, WIN, False, False, False, False, 27, 27,
                     fuuro_open=[True]), 40)
    check("明杠中张 8 符 = 30",
          compute_fu([], KAN_2M, PAIR, WIN, False, False, False, False, 27, 27,
                     fuuro_open=[True]), 30)

    print("\n== 杠的符数增量（2026-12-12）==")
    #: 暗杠是「手里的暗刻 → 暗杠」，加杠是「碰出去的明刻 → 明杠」，两种杠的
    #: 基线不一样，所以**同样的牌两种杠的增量也不同**。这一项接在
    #: `_kan_try` 的 `d_points` 里（`MeldConfig.kan_fu_pts`）。
    check("暗杠幺九 = 32 − 8 = 24", kan_fu_delta("ankan", 18), 24)
    check("暗杠中张 = 16 − 4 = 12", kan_fu_delta("ankan", 4), 12)
    check("加杠幺九 = 16 − 4 = 12", kan_fu_delta("kakan", 18), 12)
    check("加杠中张 = 8 − 2 = 6", kan_fu_delta("kakan", 4), 6)
    #: 字牌按幺九算（`is_yaochu` 含字牌），和 `_KOU_FU` 的口径一致。
    check("暗杠字牌按幺九算 = 24", kan_fu_delta("ankan", 27), 24)
    #: 中张暗杠恰好是幺九的一半——「中张杠便宜」这件事在符数上也成立。
    check("中张暗杠是幺九的一半", kan_fu_delta("ankan", 4) * 2,
          kan_fu_delta("ankan", 18))

    print("\n== 边界 ==")
    check("0 番按无役算", hand_points(0, 30, False, False)["total"], 0)

    print(f"\n{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
