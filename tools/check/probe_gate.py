"""门槛解算在实战里触发多少、要求多高。

    python tools/check/probe_gate.py 30

分两种：**硬门槛**（`Plan.hard`，最后一局，该否决动作）和 **提醒**（局号还没到
最后，但有别的家点数低到一发满贯就能飞，这局可能提前结束）。两组的数一样，重量
不一样。

一局里 `from_state` 会被调几十次，所以按 (局号) 去重——同一局点数不变，门槛也不变。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import concurrent.futures as cf
import os
from collections import Counter


def work(seed: int) -> list[dict]:
    import mjbot.planner as planner
    import run_env

    planner.configure(enabled=True)
    orig = planner.from_state
    seen: dict[tuple, dict] = {}

    def spy(state, cfg=None):
        p = orig(state, cfg)
        key = (state.bakaze, state.kyoku)
        if key not in seen:
            played = planner.rounds_played(state.bakaze, state.kyoku)
            last = played >= planner.rounds_total() - 1
            if last or p.gap > 0:
                me = state.me or 0
                seen[key] = {
                    "me": me,
                    "last": last,
                    "hard": p.hard,
                    "chase": p.chase,
                    "gap": p.gap,
                    "target_han": p.target_han,
                    "need_tsumo": p.need_tsumo,
                    "need_ron_pass": p.need_ron_pass,
                    "score": state.scores[me],
                    "oya": state.oya == me,
                }
        return p

    planner.from_state = spy
    try:
        res = run_env.play_one(seed)
    finally:
        planner.from_state = orig

    scores = res["scores"]
    for v in seen.values():
        v["made"] = (scores[v["me"]] > scores[v["chase"]]) if v["hard"] else None
        v["gain"] = scores[v["me"]] - v["score"]
    return list(seen.values())


def _q(vals, pct: float) -> int:
    if not vals:
        return 0
    s = sorted(vals)
    return s[min(len(s) - 1, int(len(s) * pct))]


def _row(label: str, hard: list[dict], soft: list[dict], key: str) -> str:
    a = [r[key] for r in hard]
    b = [r[key] for r in soft]
    return (f"| {label} | {_q(a, .5) if a else '—'} | {max(a) if a else '—'} | "
            f"{_q(b, .5) if b else '—'} | {max(b) if b else '—'} |")


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    rows: list[dict] = []
    with cf.ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as ex:
        for part in ex.map(work, [10400 + i for i in range(n)]):
            rows.extend(part)

    hard = [r for r in rows if r["hard"]]
    soft = [r for r in rows if r["gap"] > 0 and not r["hard"]]
    print(f"{n} 场，有门槛的局 {len(hard) + len(soft)} 个"
          f"（硬 {len(hard)}／提醒 {len(soft)}）")
    print(f"  最后一局共 {sum(1 for r in rows if r['last'])} 个，"
          f"其中在追人的 {len(hard)} 个")

    print("\n| 门槛（点） | 硬 · 中位 | 硬 · 最大 | 提醒 · 中位 | 提醒 · 最大 |")
    print("|---|---|---|---|---|")
    for key, label in (("gap", "差多少"), ("need_tsumo", "自摸每家"),
                       ("need_ron_pass", "直击他"), ("target_han", "折成番数")):
        print(_row(label, hard, soft, key))

    for setname, group in (("硬门槛", hard), ("提醒", soft)):
        if not group:
            continue
        print(f"\n{setname}的目标番数：", end=" ")
        print("　".join(f"{k} 番 {c} 个" for k, c in
                       sorted(Counter(r["target_han"] for r in group).items())))

    if hard:
        made = sum(1 for r in hard if r["made"])
        print(f"\n硬门槛追上：{made}／{len(hard)}（{made / len(hard):.0%}）"
              f"　净增点中位 {_q([r['gain'] for r in hard], .5):+d}")
        won = [r for r in hard if r["gain"] > 0]
        print(f"有和牌的：{len(won)}／{len(hard)}（{len(won) / len(hard):.0%}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
