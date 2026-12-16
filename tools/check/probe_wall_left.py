"""对拍：我们算的牌山剩余 vs 引擎的 `env.wall`。

    python tools/check/probe_wall_left.py 200

`feat.wall_left` 是个推算式（牌河 + 副露 + 摸没摸牌），而引擎直接有 `env.wall`。
这个脚本每一步都拿两个数比一次，**特别是杠的场次**——杠完从岭上摸一张，
那张来自王牌、不占可摸牌山，推算时最容易漏。

结果按「差几张」分布，差 0 才对。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import concurrent.futures as cf
import os
from collections import Counter

import riichienv


def work(seed: int) -> list[tuple[int, int, int]]:
    """返回 [(我们算的, 引擎的, 当时的岭上摸牌次数)]。"""
    import run_env
    from mjbot.feat import wall_left

    live: dict[str, int] = {}
    orig_get = riichienv.RiichiEnv.get_observations

    def get_obs(self):
        live["wall"] = len(self.wall)
        live["rinshan"] = int(self.rinshan_draw_count)
        return orig_get(self)

    riichienv.RiichiEnv.get_observations = get_obs

    BotSeat = run_env.BotSeat
    orig_act = BotSeat.act
    out: list[tuple[int, int, int]] = []

    def act(self, legal, obs):
        if getattr(obs, "player_id", None) == 0 and "wall" in live:
            # `env.wall` 含全部 14 张王牌（开局 83 = 136 − 52 配牌 − 1 张已翻的
            # 宝牌指示），所以 **wall − 14 就是可摸剩余**。
            #
            # 不用再补岭上摸牌张数：开杠时岭上牌从 wall 末尾抽走、
            # 原本的海底牌挪进王牌补位，两件事都体现在 `len(wall)` 上，
            # 净效果就是可摸牌山少一张；`feat.wall_left`（`70 − n_tsumo`）
            # 因为岭上摸牌也是一个 `tsumo` 事件而同样少一张，两者一致。
            theirs = live["wall"] - 14
            out.append((wall_left(self.state), theirs, live.get("rinshan", 0)))
        return orig_act(self, legal, obs)

    BotSeat.act = act
    try:
        run_env.play_one(seed)
    finally:
        BotSeat.act = orig_act
        riichienv.RiichiEnv.get_observations = orig_get
    return out


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    workers = min(12, os.cpu_count() or 1)
    print(f"{n} 场，{workers} 个进程……")
    rows: list[tuple[int, int, int]] = []
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for part in ex.map(work, [8000 + i for i in range(n)]):
            rows.extend(part)

    print(f"\n比对了 {len(rows)} 个时刻\n")
    diff = Counter(ours - theirs for ours, theirs, _ in rows)
    print("| 我们的 − 引擎的 | 次数 |")
    print("|---|---|")
    for d in sorted(diff):
        print(f"| {d:+d} | {diff[d]} |")

    kan = [(o, t, k) for o, t, k in rows if k > 0]
    if kan:
        print(f"\n有杠的时刻 {len(kan)} 个：")
        kd = Counter(o - t for o, t, _ in kan)
        print("| 我们的 − 引擎的 | 次数 |")
        print("|---|---|")
        for d in sorted(kd):
            print(f"| {d:+d} | {kd[d]} |")
        print("\n样本（我们 / 引擎 / 岭上摸牌次数）：")
        for x in kan[:8]:
            print("   ", x)
    else:
        print("\n这批没撞上杠。")
    return 0 if set(diff) == {0} else 1


if __name__ == "__main__":
    sys.exit(main())
