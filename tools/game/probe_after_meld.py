#!/usr/bin/env python3
"""抓「鸣完判听牌，其实听不了」的局面。

    python tools/game/probe_after_meld.py [场数]

`_try_meld` 里判的是 `shanten(c2, need-1)`，而 `c2` 是**鸣完但还没打牌**的手牌，
比正确的听牌张数（`3*need+1`）多一张。多出来那张会被向听算法当成额外的搭子，
于是 `after` 可能比真实值低一档——判出「鸣完就听牌」，实际上打掉哪张都听不了。

这个脚本不改代码，只在 `act.shanten` 外面包一层：凡是被问到「`3*need+2` 张、
还算出 0 向听」的，就自己验一遍「打掉一张之后是不是真的有听牌」。

输出三类：
    真的听  打掉某一张确实有 0 向听
    假的    打哪张都不是 0 向听 —— 这就是偏乐观的那些
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import mjbot.act as A
from mjbot.tiles import name_of

_real = A.shanten
#: 防重入：这个包装里自己也会调 `_real`，但调的是 `_real` 不是 `A.shanten`，安全。
records: list[dict] = []
_checked = 0
_fake = 0


def _describe(counts) -> str:
    return " ".join(name_of(t) for t, n in enumerate(counts) for _ in range(n))


def patched(c, need=4):
    global _checked, _fake
    r = _real(c, need)
    # 只在「多一张」的形态上检查：`3*need+2` 张正是「鸣完还没打牌」。
    if sum(c) == 3 * need + 2 and r == 0:
        _checked += 1
        best = 99
        best_tile = None
        for t in range(34):
            if not c[t]:
                continue
            c[t] -= 1
            sh = _real(c, need)
            if sh < best:
                best, best_tile = sh, t
            c[t] += 1
        if best != 0:
            _fake += 1
            if len(records) < 12:
                records.append({
                    "hand": _describe(c),
                    "n": sum(c),
                    "need": need,
                    "after": r,
                    "best_after_discard": best,
                    "best_tile": name_of(best_tile) if best_tile is not None else "?",
                })
    return r


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    A.shanten = patched
    import run_env
    try:
        for i in range(n):
            run_env.play_one(11000 + i)
    finally:
        A.shanten = _real

    print(f"跑了 {n} 场")
    print(f"「{3}x?+2 张判 0 向听」共 {_checked} 次，其中打哪张都听不了的 {_fake} 次"
          + (f"（{_fake / _checked * 100:.1f}%）" if _checked else ""))
    if records:
        print("\n样例：")
        for r in records:
            print(f"  手牌 {r['n']} 张：{r['hand']}")
            print(f"    need={r['need']} 判 after={r['after']}，"
                  f"实际打一张后最好 {r['best_after_discard']} 向听"
                  f"（打 {r['best_tile']}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
