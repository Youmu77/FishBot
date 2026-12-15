"""按「鸣之前的向听」分桶，看第一次鸣牌的候选卡在哪。

**要回答的问题**：bot 第一次鸣牌 294 次**全在 1 向听**，2 向听 0 次；人类
2 向听占 41.6%。按现有 V 手算，2 向听、5 巡的分数是 1.70 > 门槛 1.35，本该过。
所以不是门槛的事，是更早的某道闸。

    python tools/check/probe_meld_gate.py           # 48 场
    python tools/check/probe_meld_gate.py 96

按 `before`（鸣之前的向听）分桶记五类：
- **听牌早退**：`_meld_prepare` 里 `before <= 0 and not meld_when_tenpai`
- **形态筛**：`_meld_shape_blocked`
- **挑不出打牌**：`_post_meld_choice` 返回 None
- **鸣了** / **V 不过线**：进到 accept 之后的结果，同时记 V 的三维分解

只统计**第一次**鸣牌（这一局还没有任何副露）的候选。
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

import mjbot.act as act                                # noqa: E402
from mjbot import meld as meldmod                      # noqa: E402
from mjbot.meld import MeldConfig, configure           # noqa: E402
from mjbot.shape import shanten                        # noqa: E402

THRESHOLD = 1.35

_orig_prepare = act._meld_prepare
_orig_accept = act._meld_accept

#: 每个 worker 自己的计数器，由 `work` 建好
ST: dict = {}


def _fresh() -> dict:
    return {"prep": Counter(), "choice": Counter(),
            "take": Counter(), "rej": Counter(),
            "vsum": defaultdict(lambda: [0.0] * 7), "vcnt": Counter()}


def _prepare(state, tile, counts):
    me = state.me or 0
    if state.melds[me]:                      # 已经有副露，不是第一次
        return _orig_prepare(state, tile, counts)
    before = shanten(counts, state.need)
    t = _orig_prepare(state, tile, counts)
    if t is None and before <= 0:
        ST["prep"][before] += 1
    return t


def _accept(t, kind, win_tile, after_counts, banned, consumed):
    me = t.state.me or 0
    first = not t.state.melds[me]
    ok, discard = _orig_accept(t, kind, win_tile, after_counts, banned, consumed)
    if not first:
        return ok, discard
    b = t.before
    if ok:
        ST["take"][b] += 1
    elif discard is None:
        ST["choice"][b] += 1
    else:
        ST["rej"][b] += 1
    #: 记这一手的 V 分项（不管过没过），要在 orig 之后补算
    if discard is not None:
        try:
            melds_new = list(t.state.melds[me])
            melds_new.append({"kind": kind, "open": True,
                              "tiles": [win_tile] + list(consumed)})
            r = act._post_meld_choice(
                after_counts, t.need - 1, t.seen, banned,
                points_of=(lambda x: act._meld_points_of(
                    t, after_counts, melds_new, x)))
            if r is not None:
                d, after, eff = r
                v, has = act._meld_value(t, kind, win_tile, after_counts,
                                         d, after, eff, consumed)
                cost = meldmod.route_cost(len(t.state.melds[me]), t.state.turn,
                                          t.cfg, dora=t.n_dora,
                                          shanten=t.before, has_yaku=has)
                a = ST["vsum"][b]
                a[0] += v.d_speed
                a[1] += v.d_points
                a[2] += v.d_safety
                a[3] += cost
                a[4] += v.d_speed + v.d_points / 1000.0 + v.d_safety - cost
                a[5] += after
                a[6] += t.state.turn
                ST["vcnt"][b] += 1
        except Exception:                                 # noqa: BLE001
            pass
    return ok, discard


def work(seed: int) -> dict:
    from run_env import play_one
    global ST
    ST = _fresh()
    configure(cfg=MeldConfig(enabled=True, meld_threshold_by_count=(THRESHOLD, THRESHOLD, THRESHOLD, THRESHOLD)))
    act._meld_prepare = _prepare
    act._meld_accept = _accept
    try:
        play_one(seed)
    finally:
        act._meld_prepare = _orig_prepare
        act._meld_accept = _orig_accept
    return {"prep": dict(ST["prep"]), "choice": dict(ST["choice"]),
            "take": dict(ST["take"]), "rej": dict(ST["rej"]),
            "vsum": {k: list(v) for k, v in ST["vsum"].items()},
            "vcnt": dict(ST["vcnt"])}


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 48
    import concurrent.futures as cf
    import os
    seeds = [6000 + i for i in range(n)]
    workers = min(16, n, os.cpu_count() or 1)
    print(f"{n} 场，门槛 {THRESHOLD}，只统计门清（第一次鸣牌）的候选\n")

    prep, choice, take, rej = Counter(), Counter(), Counter(), Counter()
    vsum: dict[int, list[float]] = defaultdict(lambda: [0.0] * 7)
    vcnt: Counter = Counter()
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for r in ex.map(work, seeds):
            prep.update(r["prep"]); choice.update(r["choice"])
            take.update(r["take"]); rej.update(r["rej"])
            vcnt.update(r["vcnt"])
            for k, v in r["vsum"].items():
                for i in range(7):
                    vsum[k][i] += v[i]

    print("| 鸣之前向听 | 听牌早退 | 挑不出打牌 | **鸣了** | V 不过线 |")
    print("|---|---|---|---|---|")
    for b in sorted(set(list(take) + list(rej) + list(choice) + list(prep))):
        print(f"| {b} | {prep.get(b, 0):,} | {choice.get(b, 0):,} "
              f"| **{take.get(b, 0):,}** | {rej.get(b, 0):,} |")

    print("\n**进到 accept 的候选，V 分项均值**\n")
    print("| 向听 | 样本 | Δspeed | Δpoints | Δsafety | route | 净 V | 鸣完向听 | 巡目 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for b in sorted(vcnt):
        a, c = vsum[b], vcnt[b]
        print(f"| {b} | {c:,} | {a[0]/c:.2f} | {a[1]/c:.0f} | {a[2]/c:.2f} "
              f"| {a[3]/c:.2f} | {a[4]/c:.2f} | {a[5]/c:.2f} | {a[6]/c:.1f} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
