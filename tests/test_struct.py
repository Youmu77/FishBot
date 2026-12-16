"""struct.py 的自测。不依赖 pytest，直接 python test_struct.py。"""


import sys
from pathlib import Path

#: 让 `python tests/test_struct.py` 和 `python -m tests.test_struct` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot.struct import excess_pairs, structure_score  # noqa: E402
from mjbot.tiles import counts_of, to_id  # noqa: E402


def C(s: str) -> list[int]:
    """'1m 2m 3m' → 34 长度计数表。"""
    return counts_of(to_id(x) for x in s.split())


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
        print(f"  FAIL {label}\n         得到 {got}\n         期望 {want}")
    if fail > _fb and "pytest" in sys.modules:
        raise AssertionError(label)


def main() -> int:
    #: 5 对子 + 3 张散牌（13 张，`need=4` 即门清）。就是 `evs[449]` 那手的形状：
    #: 打 1m 之后是 `2m2m 3m3m 4m 5m5m 1p1p 4p 6p 9p9p`，这里换个牌种摆同一结构。
    h5 = C("1p 1p 9p 9p 2s 2s 3m 3m 5m 5m 4p 6p 1s")

    print("\n== 七对子形态项（2026-12-12 选 B） ==")
    check("默认系数 0，和旧口径逐位相同",
          structure_score(h5), structure_score(h5, chiitoi_pair=0.0))
    check("系数 1.0 × 5 对，正好高 5.0",
          round(structure_score(h5, chiitoi_pair=1.0) - structure_score(h5), 9),
          5.0)
    check("系数 0.4 × 5 对，正好高 2.0",
          round(structure_score(h5, chiitoi_pair=0.4) - structure_score(h5), 9),
          2.0)

    #: 刻子的三张在七对子里只能算「一对 + 一张废牌」，所以不算对子——
    #: 和 `potential.yaku_parts` 里七对子那一项同一个口径（`potential.py:2004`）。
    h_ke = C("1p 1p 1p 9p 9p 2s 2s 3m 3m 5m 5m 4p 6p")
    check("刻子不算对子：3 张 1p + 4 对 → 只加 4.0",
          round(structure_score(h_ke, chiitoi_pair=1.0)
                - structure_score(h_ke), 9), 4.0)

    #: 四张同种在七对子里只算一对（规则要求 7 种不同的牌）。
    h4 = C("1p 1p 1p 1p 9p 9p 2s 2s 3m 3m 5m 5m 4p")
    check("四张同种只算一对：1p×4 + 4 对 → 加 5.0",
          round(structure_score(h4, chiitoi_pair=1.0)
                - structure_score(h4), 9), 5.0)

    print("\n== 多余对子惩罚（2026-12-16 用户口径） ==")
    check("h5：5 对 − 2 = 超出 3 对", excess_pairs(h5), 3)
    check("默认系数 0：与旧口径逐位相同",
          structure_score(h5, excess_pair_penalty=0.0), structure_score(h5))
    check("罚 0.4/对：5−2=3 对 → 扣 1.2",
          round(structure_score(h5)
                - structure_score(h5, excess_pair_penalty=0.4), 9), 1.2)
    check("刻子不算对子：h_ke 超 2 对", excess_pairs(h_ke), 2)
    check("四张同种按面子手拆成刻子：h4 剩 4 对 → 超 2 对", excess_pairs(h4), 2)
    check("罚到负也照扣（不夹下限）：h5 罚 9/对 → 4.0−27",
          round(structure_score(h5, excess_pair_penalty=9.0), 9), -23.0)

    print("\n== 顺子 + x 不算对子（2026-12-16 用户修订） ==")
    h33445 = C("3m 3m 4m 4m 5m 9p 9p 1s 2s 3s 5s 6s 7s")
    check("33445m = 345m 顺子 + 34m 两面：只剩 9p 1 对，不罚",
          excess_pairs(h33445), 0)
    check("33445m 手：罚 0.5 时形态分不变",
          structure_score(h33445, excess_pair_penalty=0.5),
          structure_score(h33445))
    h6778 = C("6m 7m 7m 8m 9p 9p 1s 2s 3s 5s 6s 7s 1p")
    check("6778m = 678m 顺子 + 67m 两面：只剩 9p 1 对，不罚",
          excess_pairs(h6778), 0)
    check("6778m 手：罚 0.5 时形态分不变",
          structure_score(h6778, excess_pair_penalty=0.5),
          structure_score(h6778))
    h1123 = C("1m 1m 2m 3m 4p 4p 7s 7s 5m 8p 9p 2s 5s")
    check("1123m = 123m + 1m：不是对子（只剩 4p / 7s 2 对）",
          excess_pairs(h1123), 0)

    hii = C("2m 2m 3m 3m 4m 4m 6p 6p 7p 8p 9p 8s 8s")
    check("223344m 成型一杯口 = 两组顺子 → 不计对子（剩 6p / 8s 2 对）",
          excess_pairs(hii), 0)
    check("一杯口手：罚 0.5 时形态分不变",
          structure_score(hii, excess_pair_penalty=0.5),
          structure_score(hii))
    h_two = C("1m 1m 2m 2m 3m 3m 4m 4m 5m 5m 6m 6m 1p")
    check("112233445566m 二杯口扣两组 → 0 对超出",
          excess_pairs(h_two), 0)
    check("副露手（need=2）也按结构拆：223344m → 0 对",
          excess_pairs(C("2m 2m 3m 3m 4m 4m 1p"), need=2), 0)
    h3 = C("1m 1m 9p 9p 1s 1s E S W N P F C")
    check("3 个孤立对子：超出 1 对", excess_pairs(h3), 1)
    check("罚 0.5/对：3 个孤立对子扣 0.5",
          round(structure_score(h3)
                - structure_score(h3, excess_pair_penalty=0.5), 9), 0.5)
    h6 = C("1m 1m 2p 2p 9m 9m 4s 4s 6s 6s 9p 9p 5m")
    check("6 对子无顺子：cap=need+2 数全 6 对 → 超 4 对",
          excess_pairs(h6), 4)

    print("\n== 边界 ==")
    #: 七对子要求门清，`need != 4` 时这条路线根本不存在。
    check("need=1（有一组副露）时不计七对子项",
          structure_score(C("1p 1p 9p 9p"), need=1, chiitoi_pair=1.0),
          structure_score(C("1p 1p 9p 9p"), need=1))
    check("张数不对直接返回 0", structure_score(C("1p 1p")), 0.0)
    check("张数不对时也不加七对子项",
          structure_score(C("1p 1p 9p 9p 2s 2s"), chiitoi_pair=9.0), 0.0)

    print(f"\n{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
