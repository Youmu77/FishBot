"""扫参工具共用的统计小函数。

`quad.py` 和 `quad_scan.py` 原来各抄了一份——`quad.py:348-351` 与
`quad_scan.py:254-257` **逐字相同**，`_t` 也只差一个短样本保护
（`quad_scan` 多一句 `len(xs) < 2`，因为某个配置可能只在 1 个种子里出现过）。
2026-12-11 审计时抽出来。

`quad_scan.py:70` 本来就 `from quad import _build`——复用了别的，却没复用这两段，
是「本可以复用而没有复用」里最典型的一条。

**口径不能在这里改。** 那两个脚本的历史输出（`测试日志.md`（已删） 里每一张扫参表）
都是按这两行算的，改了数字就对不上历史记录。
"""

from __future__ import annotations

import math
import statistics


def mean_se(xs: list[float]) -> tuple[float, float]:
    """均值和它的标准误（样本标准差 / √n）。"""
    return statistics.mean(xs), statistics.stdev(xs) / math.sqrt(len(xs))


def t_stat(xs: list[float], base: float) -> float:
    """`(均值 − base) / 标准误`。

    `xs` 少于 2 个、或全等（标准差 0）时返回 0.0。`quad_scan` 里某个配置可能
    只在 1 个种子里出现过——没有这层保护会直接炸在 `statistics.stdev` 上。
    """
    if len(xs) < 2:
        return 0.0
    sd = statistics.stdev(xs)
    return (statistics.mean(xs) - base) / (sd / math.sqrt(len(xs))) if sd else 0.0


def t_pair(a: list[float], b: list[float]) -> float:
    """`b − a` 的**配对** t，符号和打印出来的差同向。

    2026-12-11 用户当场指出：早先这里是 `zip(b, a)` 配 `y − x`，实际算出的是
    `a − b`——于是「`3 − 0` 顺位差 −0.0141、t 却 +1.37」看着像自相矛盾，
    读表的人把「0.2 组两项都更好」误读成了「符号打架」。
    """
    d = [y - x for x, y in zip(a, b)]
    if len(d) < 2:
        return 0.0
    sd = statistics.stdev(d)
    return statistics.mean(d) / (sd / math.sqrt(len(d))) if sd else 0.0
