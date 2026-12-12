"""对拍：`state.scores` vs 引擎的 `env.scores()`，每个决策点比一次。

    python tools/check/probe_scores.py 24

局末的分数是准的（`_settle` 用引擎给的 `deltas`），会分叉的是**局中**——
立直棒从立直者手里扣进供托，而 `reach_accepted` 事件不带 `deltas`。
这个脚本分开统计「局中」和「局末」，免得局末的正确掩盖局中的错。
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


def work(seed: int) -> tuple[list[tuple[int, ...]], list[tuple[int, ...]]]:
    """返回 (局中分叉, 局末分叉)。每条是 state 和引擎的差。"""
    import run_env

    live: dict[str, list[int]] = {}
    orig_get = riichienv.RiichiEnv.get_observations

    def get_obs(self):
        live["scores"] = list(self.scores())
        live["log_len"] = len(self.mjai_log)
        return orig_get(self)

    riichienv.RiichiEnv.get_observations = get_obs

    BotSeat = run_env.BotSeat
    orig_act = BotSeat.act
    mid: list[tuple[int, ...]] = []
    end: list[tuple[int, ...]] = []

    def act(self, legal, obs):
        if getattr(obs, "player_id", None) == 0 and "scores" in live:
            theirs = tuple(live["scores"])
            mine = tuple(self.state.scores)
            diff = tuple(a - b for a, b in zip(mine, theirs))
            if any(diff):
                (end if self.state.kyoku_over else mid).append(diff)
        return orig_act(self, legal, obs)

    BotSeat.act = act
    try:
        run_env.play_one(seed)
    finally:
        BotSeat.act = orig_act
        riichienv.RiichiEnv.get_observations = orig_get
    return mid, end


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 24
    mids: list[tuple[int, ...]] = []
    ends: list[tuple[int, ...]] = []
    with cf.ProcessPoolExecutor(max_workers=min(16, os.cpu_count() or 1)) as ex:
        for a, b in ex.map(work, [9600 + i for i in range(n)]):
            mids.extend(a)
            ends.extend(b)

    print(f"{n} 场\n")
    print(f"局中分叉：{len(mids)} 次")
    for d, c in Counter(mids).most_common(6):
        print(f"   {d}  ×{c}")
    print(f"局末分叉：{len(ends)} 次")
    for d, c in Counter(ends).most_common(6):
        print(f"   {d}  ×{c}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
