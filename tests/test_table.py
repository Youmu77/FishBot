"""对拍：查表版 shanten 和递归版必须逐手相同。

表是离线算的，递归版是现场算的，两套实现只要有一丁点语义差别，
就会在这里暴露。跑一遍大约半分钟，改动 shape.py 后都该跑。
"""


import sys
from pathlib import Path

#: 让 `python tests/test_table.py` 和 `python -m tests.test_table` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import random
import sys

sys.path.insert(0, ".")

from mjbot.shape import _shanten_cached, _shanten_table, _table_ready

if not _table_ready():
    print("表还没建好，先跑 build_table.py")
    sys.exit(2)

rng = random.Random(20261205)
bad = 0
n = 0


def check(counts, need=4):
    global bad, n
    #: `test_table.py` 的计数器叫 `bad` / `n`，不是 `ok` / `fail`——
    #: 批量加 pytest 守卫时差点把它改坏（2026-12-09 02:37 修）。
    _fb = bad
    a = _shanten_cached(tuple(counts), need)
    b = _shanten_table(counts, need)
    n += 1
    if a != b:
        bad += 1
        if bad <= 10:
            print(f"  不一致  递归 {a}  查表 {b}  need={need}  {counts}")
    if bad > _fb and "pytest" in sys.modules:
        raise AssertionError(f"向听表不一致 need={need} {counts}")


def main() -> int:
    global ok, fail
    deck = [t for t in range(34) for _ in range(4)]

    # 一、随机 13/14 张
    for _ in range(50000):
        rng.shuffle(deck)
        k = rng.choice([13, 14])
        counts = [0] * 34
        for t in deck[:k]:
            counts[t] += 1
        check(counts)
    print(f"随机手牌 {n} 手，不一致 {bad}")

    # 二、单花色（最容易出「搭子数超过全局上限」的边界）
    for _ in range(5000):
        counts = [0] * 34
        suit = rng.randrange(3)
        for _ in range(rng.choice([13, 14])):
            i = suit * 9 + rng.randrange(9)
            if counts[i] < 4:
                counts[i] += 1
        check(counts)
    print(f"单花色   {n} 手，不一致 {bad}")

    # 三、全字牌
    for _ in range(5000):
        counts = [0] * 34
        for _ in range(rng.choice([13, 14])):
            i = 27 + rng.randrange(7)
            if counts[i] < 4:
                counts[i] += 1
        check(counts)
    print(f"全字牌   {n} 手，不一致 {bad}")

    # 四、和牌型（14 张，必须都是 -1）
    wins = 0
    for _ in range(3000):
        counts = [0] * 34
        # 随机拼 4 个面子 + 1 个雀头
        for _ in range(4):
            if rng.random() < 0.5:
                i = rng.randrange(34)
                if counts[i] + 3 > 4:
                    continue
                counts[i] += 3
            else:
                suit = rng.randrange(3)
                i = suit * 9 + rng.randrange(7)
                if any(counts[i + d] >= 4 for d in range(3)):
                    continue
                for d in range(3):
                    counts[i + d] += 1
        pi = rng.randrange(34)
        if counts[pi] + 2 <= 4:
            counts[pi] += 2
        if sum(counts) == 14:
            wins += 1
            check(counts)
    print(f"和牌型   {n} 手（{wins} 手成牌），不一致 {bad}")

    # 五、副露之后只剩更少的面子要自己凑：need=3 是 10 张，need=2 是 7 张。
    # 这一档以前是空白——0.0 从不鸣牌，need 永远是 4，写死成 8 的那个 bug
    # 一直藏着，直到要加鸣牌才露出来。
    for need, size in ((3, 10), (2, 7), (1, 4)):
        for _ in range(8000):
            rng.shuffle(deck)
            counts = [0] * 34
            for t in deck[:size]:
                counts[t] += 1
            check(counts, need)
        print(f"need={need}（{size} 张）{n} 手，不一致 {bad}")

    print(f"\n合计 {n} 手，不一致 {bad}")
    return 0 if bad == 0 else 1


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
