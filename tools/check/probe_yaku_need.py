"""`yaku_value` 的绝对值随 `need`（还差几个面子）怎么变。

怀疑：`_r_of(counts13, need, ...)` 搜索「need 个面子 + 1 个雀头」的最佳搭子分，
**块数越多分数越高**。所以副露一组、need 从 4 降到 3 时，这个数天然下降——
跟牌好不好无关。

如果成立，`_meld_yaku_gain` 里 `v_after - v_before` 做差就系统性为负：
副露越多 → need 越小 → yaku_value 越小 → Δpoints 越负 → 第三组永远鸣不出去。

    python tools/check/probe_yaku_need.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot.potential import _r_of, yaku_value              # noqa: E402
from mjbot.tiles import counts_of, to_id                    # noqa: E402


def hand(names: str) -> list[int]:
    return [to_id(x) for x in names.split()]


def show(label: str, names: str) -> None:
    tiles = hand(names)
    print(f"\n{label}　{names}")
    print("| 组数 | need | 张数 | _r_of | yaku_value |")
    print("|---|---|---|---|---|")
    for k in range(4):
        need = 4 - k
        want = 3 * need + 1
        sub = sorted(tiles)[:want]
        if len(sub) != want:
            continue
        c13 = counts_of(sub)
        r = _r_of(c13, need, 0.5, 0.6)
        v = yaku_value(c13, (), k, 27, 27)
        print(f"| {k} | {need} | {want} | {r:.3f} | {v:.3f} |")


def main() -> int:
    # 同一批牌，逐张减少，看 _r_of 随 need 的走势
    show("A 顺子多的牌", "2m 3m 4m 5m 6m 7m 2p 3p 4p 5s 6s 7s 9s")
    show("B 对子多的牌", "2m 2m 5m 5m 8m 8m 3p 3p 6p 6p 9s 9s 1s")
    show("C 断幺形", "2m 3m 4m 5m 6m 7m 3p 4p 5p 6s 7s 8s 5s")
    show("D 全幺九", "1m 1m 9m 9m 1p 1p 9p 9p 1s 1s 9s 9s 1s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
