"""shape.py 的自测。不依赖 pytest，直接 python test_shape.py。"""


import sys
from pathlib import Path

#: 让 `python tests/test_shape.py` 和 `python -m tests.test_shape` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sys

from mjbot.tiles import NAME_TO_ID, counts_of, to_id
from mjbot.shape import (is_win, is_tenpai, shanten, standard_shanten,
                         winning_tiles)


def C(s: str) -> list[int]:
    """'1m 2m 3m' → 34 长度计数表。"""
    return counts_of(to_id(x) for x in s.split())


def T(name: str) -> int:
    return NAME_TO_ID[name]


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
    global ok, fail
    print("== 和了型：标准型 ==")
    # 四面子一雀头
    check("123m456m789m123p55p 是和了",
          is_win(C("1m 2m 3m 4m 5m 6m 7m 8m 9m 1p 2p 3p 5p 5p")), True)
    # 一张不同就散
    check("同样的牌把 5p 换成 4p 不和",
          is_win(C("1m 2m 3m 4m 5m 6m 7m 8m 9m 1p 2p 3p 4p 5p")), False)
    # 刻子形
    check("111m222p333s456p77p 是和了",
          is_win(C("1m 1m 1m 2p 2p 2p 3s 3s 3s 4p 5p 6p 7p 7p")), True)

    print("\n== 和了型：七对子 ==")
    check("七对子和",
          is_win(C("1m 1m 2m 2m 3m 3m 4m 4m 5m 5m 6m 6m 9p 9p")), True)
    # 四张一样不算两对，而且这手标准型也拆不出来
    check("1111m 1111p 1111s EE 不和（四张不能当两对，也没有第 4 个面子）",
          is_win(C("1m 1m 1m 1m 1p 1p 1p 1p 1s 1s 1s 1s E E")), False)

    print("\n== 和了型：国士 ==")
    check("国士和",
          is_win(C("1m 9m 1p 9p 1s 9s E S W N P F C C")), True)
    check("缺一种幺九（拿 2m 顶替中）不和",
          is_win(C("1m 1m 9m 1p 9p 1s 9s E S W N P F 2m")), False)

    print("\n== 听牌张 ==")
    h = C("1m 2m 3m 4m 5m 6m 7m 8m 9m 1p 2p 3p 5p")
    check("13 张四面子单骑，只等 5p", winning_tiles(h), [T("5p")])
    check("  确实听牌", is_tenpai(h), True)

    # 这手是七对子 + 一杯口的复合形，加 1m 能用 1m 当雀头拆成 123+234+456+567，
    # 所以是 1m/4m/7m 三面听，不是只等 7m。一开始我把它当单吊写错了。
    h7 = C("1m 1m 2m 2m 3m 3m 4m 4m 5m 5m 6m 6m 7m")
    check("六对半的复合形，1m/4m/7m 三面听",
          winning_tiles(h7), [T("1m"), T("4m"), T("7m")])

    hk = C("1m 9m 1p 9p 1s 9s E S W N P F C")
    check("国士十三面，幺九全能等", len(winning_tiles(hk)), 13)

    print("\n== 向听数 ==")
    check("上面那手是听牌（0 向听）", shanten(h), 0)
    check("加上 5p 是和了（-1）",
          shanten(C("1m 2m 3m 4m 5m 6m 7m 8m 9m 1p 2p 3p 5p 5p")), -1)
    check("孤张一手，七对子路径是 6 向听（标准型要 8，取小的）",
          shanten(C("1m 4m 7p 2s 5s 8s E S W N P F 3p")), 6)
    check("五组现成面子差一张 = 听牌",
          shanten(C("1m 2m 3m 4m 5m 6m 7m 8m 9m 1p 2p 3p 5p")), 0)

    print("\n== standard_shanten：只看面子手（2026-12-12） ==")
    #: 七对子听牌（6 对 + 1 单）：合并口径 0 向听，面子手还远。
    h7 = C("1m 1m 2p 2p 3s 3s 4m 4m 5p 5p 6s 6s 7s")
    check("七对子听牌：合并口径是 0", shanten(h7), 0)
    check("  面子手口径严格大于合并口径",
          standard_shanten(h7) > shanten(h7), True)

    #: 国士听牌：13 种么九各一张，面子手是「一手孤张」。
    hk2 = C("1m 9m 1p 9p 1s 9s E S W N P F C")
    check("国士听牌：合并口径是 0", shanten(hk2), 0)
    check("  面子手口径 = 8（一张面子都没有）", standard_shanten(hk2), 8)

    #: 七对子和牌、面子手不和——两个口径最容易混的一处。
    h7w = C("1m 1m 2p 2p 3s 3s 4m 4m 5p 5p 6s 6s 7s 7s")
    check("七对子和牌：合并口径 -1", shanten(h7w), -1)
    check("  面子手口径 >= 0（它不和）", standard_shanten(h7w) >= 0, True)

    #: 标准型和牌：两边都是 -1。
    hw = C("1m 2m 3m 4m 5m 6m 7m 8m 9m 1p 2p 3p 5p 5p")
    check("标准型和牌：两个口径都是 -1",
          (shanten(hw), standard_shanten(hw)), (-1, -1))

    #: 副露之后七对子 / 国士不成立，两个口径必须恒等。
    check("副露（need=1）：两个口径相等",
          standard_shanten(C("1p 1p 9p 9p"), need=1),
          shanten(C("1p 1p 9p 9p"), need=1))

    print("\n== 边界 ==")
    # 手上四张一样的，不能再摸到第五张
    h4 = C("1m 1m 1m 1m 2m 3m 4m 5m 6m 7m 8m 9m 9p")
    check("四张 1m 时听牌张里没有 1m",
          T("1m") in winning_tiles(h4), False)

    print("\n== 块拆分 vs 整手 DFS（2026-12-14） ==")
    #: 块拆分版（`_standard_win` / `_winning_cached`）是等价重写，必须和整手 DFS
    #: 版逐一相同。**边界必须进这里**：实战样本全是 13/14 张，抓不到「张数不足时
    #: 把『正好 need 个面子、没雀头』判成和牌」那个 bug——它是在 `test_table.py`
    #: 的 86,663 手穷举里露出来的（12 处）。所以 k 覆盖 2~14 张、need 覆盖 1~4。
    import random as _random

    from mjbot.shape import (_standard_win, _standard_win_dfs,
                             _winning_cached, _winning_cached_dfs)

    _rng = _random.Random(20261214)
    _deck = [t for t in range(34) for _ in range(4)]
    _bad = 0
    for _ in range(20000):
        _rng.shuffle(_deck)
        _k = _rng.choice([2, 4, 7, 10, 11, 12, 13, 14])
        _c = [0] * 34
        for _t in _deck[:_k]:
            _c[_t] += 1
        _need = _rng.choice([1, 2, 3, 4])
        if _standard_win(list(_c), _need) != _standard_win_dfs(list(_c), _need):
            _bad += 1
        if _winning_cached(tuple(_c), _need) != _winning_cached_dfs(tuple(_c), _need):
            _bad += 1
    check("20,000 手（含张数不足）两个实现逐一相同", _bad, 0)

    print(f"\n{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
