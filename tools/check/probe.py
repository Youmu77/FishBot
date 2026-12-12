"""临时探针：量 pick_discard 的时间和缓存命中率，不是项目文件。"""

import sys
from pathlib import Path

#: 让 `python tools/check/probe.py` 和 `python -m tools.check.probe` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import random
import sys
import time

sys.path.insert(0, ".")

from mjbot.rule import pick_discard
from mjbot.shape import _shanten_cached
from mjbot import shape

# 统计 _meld_and_partial 被调多少次
calls = {"meld": 0}
_orig = shape._meld_and_partial


def _counted(*a, **kw):
    calls["meld"] += 1
    return _orig(*a, **kw)


shape._meld_and_partial = _counted
shape._shanten_cached.cache_clear()

rng = random.Random(20261205)
times = []
shanten_before = 0

for trial in range(80):
    deck = [t for t in range(34) for _ in range(4)]
    rng.shuffle(deck)
    hand = deck[:13]
    counts = [0] * 34
    for t in hand:
        counts[t] += 1
    # 模拟一局：摸一张、决策、打掉
    for i in range(13, 60):
        drawn = deck[i] if i < len(deck) else rng.randrange(34)
        counts[drawn] += 1
        seen = [0] * 34
        for t in range(34):
            seen[t] = max(0, 4 - counts[t] - rng.randint(0, 1))
        t0 = time.perf_counter()
        pick_discard(counts, drawn, seen, 4)
        times.append(time.perf_counter() - t0)
        counts[drawn] -= 1
        counts[drawn] += 1
        # 随便打一张，让手牌演化
        drop = rng.choice([t for t in range(34) if counts[t] > 0])
        counts[drop] -= 1
        counts[drawn] += 0

times.sort()
n = len(times)
print(f"决策 {n} 次")
print(f"p50 {times[n//2]*1000:.1f} ms   p90 {times[int(n*0.9)]*1000:.1f} ms")
print(f"p99 {times[min(int(n*0.99), n-1)]*1000:.1f} ms   max {times[-1]*1000:.1f} ms")
print(f"_meld_and_partial 调用 {calls['meld']} 次（每次决策 {calls['meld']/n:.1f}）")
print(_shanten_cached.cache_info())
