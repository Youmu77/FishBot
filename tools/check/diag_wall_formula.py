"""几个候选公式排队，看哪个和 `env.wall` 完全一致。

    python tools/check/diag_wall_formula.py 60

`env.wall` 是引擎的账，不含猜。每个决策点记一次，最后按候选公式算一致率：

    A  70 − 本局 tsumo 数                       （杠不加回）
    B  70 − 本局 tsumo 数 + 杠数                （岭上牌不占可摸区）
    C  71 − 本局 tsumo 数 + 杠数                （庄家起手多一张）
    D  wall − 14
    E  wall − 13

tsumo 数是**数 mjai 事件**得到的，不是推的。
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


def work(seed: int) -> list[tuple[int, int, int, int, int, int]]:
    """[(wall, ours, 本局tsumo, 本局杠, dora, 是否刚开局)]"""
    import run_env
    from mjbot.feat import wall_left

    live: dict[str, int] = {}
    orig_get = riichienv.RiichiEnv.get_observations

    def get_obs(self):
        live["wall"] = len(self.wall)
        live["dora"] = len(list(self.dora_indicators))
        return orig_get(self)

    riichienv.RiichiEnv.get_observations = get_obs

    BotSeat = run_env.BotSeat
    orig_act = BotSeat.act
    out: list[tuple[int, int, int, int, int, int]] = []

    def act(self, legal, obs):
        if getattr(obs, "player_id", None) == 0 and "wall" in live:
            acc = getattr(self, "_acc", None)
            if acc is None:
                acc = {"tsumo": 0, "kan": 0}
                self._acc = acc
            for e in self.batch:
                t = e.get("type")
                if t == "start_kyoku":
                    acc["tsumo"] = 0
                    acc["kan"] = 0
                elif t == "tsumo":
                    acc["tsumo"] += 1
                elif t in ("ankan", "daiminkan", "kakan"):
                    acc["kan"] += 1
            out.append((live["wall"], wall_left(self.state), acc["tsumo"],
                        acc["kan"], live["dora"], 0))
        return orig_act(self, legal, obs)

    BotSeat.act = act
    try:
        run_env.play_one(seed)
    finally:
        BotSeat.act = orig_act
        riichienv.RiichiEnv.get_observations = orig_get
    return out


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    rows: list[tuple[int, int, int, int, int, int]] = []
    with cf.ProcessPoolExecutor(max_workers=min(16, os.cpu_count() or 1)) as ex:
        for part in ex.map(work, [9500 + i for i in range(n)]):
            rows.extend(part)

    print(f"{len(rows)} 个时刻\n")

    def rate(name: str, fn) -> None:
        hit = sum(1 for w, ours, ts, kan, _d, _z in rows if fn(w, ts, kan) == w - 14)
        print(f"| {name} | {hit / len(rows) * 100:.1f}% |")

    print("| 候选 | 和 wall − 14 一致 |")
    print("|---|---|")
    print(f"| ours（现在的 wall_left） | "
          f"{sum(1 for r in rows if r[1] == r[0] - 14) / len(rows) * 100:.1f}% |")
    rate("A  70 − tsumo", lambda w, ts, kan: 70 - ts)
    rate("B  70 − tsumo + kan", lambda w, ts, kan: 70 - ts + kan)
    rate("C  71 − tsumo + kan", lambda w, ts, kan: 71 - ts + kan)
    rate("D  wall − 14", lambda w, ts, kan: w - 14)
    rate("E  wall − 13", lambda w, ts, kan: w - 13)

    print("\n几个现场（wall, ours, tsumo, kan, dora）：")
    for r in rows[:8]:
        print("   ", r[:5])
    return 0


if __name__ == "__main__":
    sys.exit(main())
