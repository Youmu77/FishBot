"""struct.py 的自测。不依赖 pytest，直接 python test_struct.py。"""


import sys
from pathlib import Path

#: 让 `python tests/test_struct.py` 和 `python -m tests.test_struct` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot.struct import structure_score  # noqa: E402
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
