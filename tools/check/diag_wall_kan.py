"""杠一次，`len(env.wall)` 到底少几张？——只在**这一步**是杠时比。

    python tools/check/diag_wall_kan.py 30

包住 `env.step`，进前后各读一次 `len(wall)`。这样中间不会有别人的摸打混进来。

`env.wall` 里含 14 张王牌，所以「少几张」不等于「可摸少几张」——杠会同时
抽走一张岭上牌、再拿牌山末张补进王牌，净效果按规则该是 wall 少 2、可摸少 1。
这里只验事实。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

from collections import defaultdict

import riichienv


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30

    import run_env

    orig_step = riichienv.RiichiEnv.step
    rows: list[tuple[str, int, int, int, int]] = []

    def step(self, actions):
        before = len(self.wall)
        before_dora = len(list(self.dora_indicators))
        try:
            kinds = [run_env._as_dict(a.to_mjai()).get("type") for a in actions.values()]
        except Exception:                                  # noqa: BLE001
            kinds = []
        out = orig_step(self, actions)
        after = len(self.wall)
        after_dora = len(list(self.dora_indicators))
        for k in ("ankan", "daiminkan", "kakan"):
            if k in kinds:
                rows.append((k, before, after, after_dora - before_dora,
                             after - before))
        return out

    riichienv.RiichiEnv.step = step
    import run_env
    try:
        for i in range(n):
            run_env.play_one(9400 + i)
    finally:
        riichienv.RiichiEnv.step = orig_step

    print(f"{n} 场，观察到 {len(rows)} 次杠\n")
    gap = defaultdict(int)
    for k, _b, _a, _d, g in rows:
        gap[(k, g)] += 1
    print("| 杠种类 | wall 变化 | 次数 |")
    print("|---|---|---|")
    for (k, g), c in sorted(gap.items()):
        print(f"| {k} | {g:+d} | {c} |")

    dora = defaultdict(int)
    for k, _b, _a, d, _g in rows:
        dora[(k, d)] += 1
    print("\n| 杠种类 | 宝牌指示牌多了 | 次数 |")
    print("|---|---|---|")
    for (k, d), c in sorted(dora.items()):
        print(f"| {k} | {d:+d} | {c} |")

    print("\n样本（种类, 杠前, 杠后, 宝牌+, wall变化）：")
    for r in rows[:10]:
        print("   ", r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
