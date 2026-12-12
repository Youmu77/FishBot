"""离线建向听数查表。

产物（写进 mjbot/）：

    table_num.npy     数牌花色，9 种牌      5^9 = 1,953,125 格
    table_honor.npy   字牌，7 种牌          5^7 =    78,125 格

每格一个 uint16，打包 5 个 3-bit 字段：

    best[m] = 这个花色在**恰好用 m 个面子**时，最多能凑出几个搭子

m 取 0..4。值 5 表示该 m 不可达（比如一手孤张凑不出两个面子）。
块内先把 t 截到 4-m，因为合并时全局还会截一次，而截断规则只看 m，
所以块内提前截不会丢信息。

用法：
    python build_table.py            # 全量，几十分钟
    python build_table.py 2000       # 只算前 2000 格，用来量速度
"""


import sys
from pathlib import Path

#: 让 `python tools/check/build_table.py` 和 `python -m tools.check.build_table` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import sys
import time
from pathlib import Path

import numpy as np

P5 = [5 ** i for i in range(9)]
UNREACHABLE = 5
MAX_CARDS = 14


def block_best(c, n):
    """c 是长度 n 的分布（n=9 数牌 / n=7 字牌），返回长度 5 的数组。"""
    best = [UNREACHABLE] * 5

    def dfs(i, m, t):
        if m > 4:
            return
        cap_t = 4 - m
        tt = t if t < cap_t else cap_t
        if best[m] == UNREACHABLE or best[m] < tt:
            best[m] = tt
        if m + t >= 4:
            return
        while i < n and c[i] == 0:
            i += 1
        if i >= n:
            return

        # 刻子
        if c[i] >= 3:
            c[i] -= 3
            dfs(i, m + 1, t)
            c[i] += 3
        # 顺子（字牌没有）
        if n == 9 and i <= 6 and c[i + 1] and c[i + 2]:
            c[i] -= 1
            c[i + 1] -= 1
            c[i + 2] -= 1
            dfs(i, m + 1, t)
            c[i] += 1
            c[i + 1] += 1
            c[i + 2] += 1
        # 对子当搭子
        if c[i] >= 2:
            c[i] -= 2
            dfs(i, m, t + 1)
            c[i] += 2
        # 两面 / 嵌张
        if n == 9 and i <= 7 and c[i + 1]:
            c[i] -= 1
            c[i + 1] -= 1
            dfs(i, m, t + 1)
            c[i] += 1
            c[i + 1] += 1
        if n == 9 and i <= 6 and c[i + 2]:
            c[i] -= 1
            c[i + 2] -= 1
            dfs(i, m, t + 1)
            c[i] += 1
            c[i + 2] += 1
        # 这一种牌一张都不用
        dfs(i + 1, m, t)

    dfs(0, 0, 0)
    return best


def pack(best):
    v = 0
    for m in range(5):
        v |= best[m] << (3 * m)
    return v


def build(n, limit=None):
    size = 5 ** n
    table = np.zeros(size, dtype=np.uint16)
    t0 = time.perf_counter()
    done = 0
    # 递归枚举所有「每种牌 0..4 张、总数 <= 14」的分布
    c = [0] * n

    def walk(i, idx, total):
        nonlocal done
        if limit is not None and done >= limit:
            return
        if i == n:
            table[idx] = pack(block_best(c, n))
            done += 1
            if done % 50000 == 0:
                el = time.perf_counter() - t0
                rate = done / el
                print(f"  {done}/{limit or size}  {el:.0f}s  {rate:.0f} 格/秒", flush=True)
            return
        for k in range(5):
            if total + k > MAX_CARDS:
                break
            c[i] = k
            walk(i + 1, idx + k * (5 ** i), total + k)
        c[i] = 0

    walk(0, 0, 0)
    return table, done, time.perf_counter() - t0


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    out = Path(__file__).parent / "mjbot"

    if limit:
        _, done, el = build(9, limit)
        print(f"样本 {done} 格，用时 {el:.1f}s，{done/el:.0f} 格/秒")
        print(f"推算全量 1,953,125 格约需 {1953125/(done/el)/60:.1f} 分钟")
        return

    for n, name in ((9, "table_num"), (7, "table_honor")):
        print(f"建 {name}（{n} 种牌，{5**n} 格）")
        table, done, el = build(n)
        npy = out / f"{name}.npy"
        np.save(npy, table)
        # 运行时读的是这个：原始小端字节，省掉 import numpy
        binp = out / f"{name}.bin"
        binp.write_bytes(table.astype("<u2").tobytes())
        print(f"  有效格 {done}  用时 {el:.0f}s  {binp.stat().st_size/1024:.0f} KB")


if __name__ == "__main__":
    main()
