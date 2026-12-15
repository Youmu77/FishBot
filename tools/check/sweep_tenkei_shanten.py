"""扫 `tenkei_by_shanten`：把第一次鸣牌的向听分布往人类那侧推。

**要修的问题**（`probe_meld_timing.py`，96 场 vs 300 份人类牌谱）：

    鸣之前向听   bot      人类
    1 向听      46.0%    24.8%
    2 向听      48.4%    41.6%
    3 向听       5.6%    26.6%     ← 差得最狠
    4+ 向听      0.0%     6.7%
    平均        1.60     2.14

巡目几乎一样（5.3 / 5.7），所以不是「鸣得晚」，是「不肯在远向听鸣」。
定型收益原来是常数，远向听那一头太薄。这个脚本扫那张加权表。

    python tools/check/sweep_tenkei_shanten.py          # 每组 48 场
    python tools/check/sweep_tenkei_shanten.py 96

评的是**第一次鸣牌的向听分布**离人类有多远（各档占比的绝对差之和，
越小越好），顺带报副露组数分布和平均巡目。
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

import concurrent.futures as cf                          # noqa: E402
import os                                                # noqa: E402

from mjbot.meld import MeldConfig, configure             # noqa: E402
from mjbot.shape import shanten                          # noqa: E402
from mjbot.state import GameState                        # noqa: E402

MELD_ADD = ("chi", "pon", "daiminkan", "ankan")
THRESHOLD = 1.35

#: 人类首鸣向听分布（`probe_meld_timing.py human 300`，2,305 次）
HUMAN_SH = {0: 0.003, 1: 0.248, 2: 0.416, 3: 0.266, 4: 0.067}
HUMAN_TURN = 5.7

#: (名字, 加权表)。索引 = 鸣之前的向听。
CONFIGS: list[tuple[str, tuple[float, ...]]] = [
    ("基线（全 1.0）", (1.0, 1.0, 1.0, 1.0, 1.0, 1.0)),
    ("A 压1抬3", (1.0, 0.5, 1.2, 2.5, 3.0, 3.0)),
    ("B 更激进", (1.0, 0.4, 1.4, 3.0, 3.5, 3.5)),
    ("C 只抬3", (1.0, 0.8, 1.0, 3.0, 3.0, 3.0)),
    ("D 压1抬2半", (1.0, 0.6, 1.5, 2.2, 2.5, 2.5)),
]


def _init_worker(tbl: tuple[float, ...]) -> None:
    configure(cfg=MeldConfig(enabled=True, meld_threshold_by_count=(THRESHOLD, THRESHOLD, THRESHOLD, THRESHOLD),
                             tenkei_by_shanten=tbl))


def work(seed: int) -> dict:
    from run_env import play_one
    r = play_one(seed)
    st = GameState()
    st.me = 0
    n_meld = 0
    first_sh = None
    first_turn = None
    per_kyoku: list[int] = []
    cnt = 0
    started = False

    def flush() -> None:
        per_kyoku.append(cnt)

    for ev in r["events"]:
        t = ev.get("type")
        if t == "start_kyoku":
            if started:
                flush()
            started = True
            n_meld = 0
            cnt = 0
            st.apply(ev)
            continue
        if t in MELD_ADD and ev.get("actor") == 0:
            if n_meld == 0 and len(st.hand) == 13:
                first_sh = min(shanten(st.my_counts(), 4 - n_meld), 5)
                first_turn = st.turn
            n_meld += 1
            cnt += 1
        st.apply(ev)
    if started:
        flush()
    return {"first_sh": first_sh, "first_turn": first_turn,
            "per_kyoku": per_kyoku}


def main() -> int:
    n_games = int(sys.argv[1]) if len(sys.argv) > 1 else 48
    seeds = [6000 + i for i in range(n_games)]
    workers = min(16, n_games, os.cpu_count() or 1)
    print(f"每组 {n_games} 场，门槛 {THRESHOLD}，{workers} 进程")
    print(f"人类首鸣向听：1 向听 24.8% / 2 向听 41.6% / 3 向听 26.6% / 4+ 6.7%\n")

    rows = []
    for name, tbl in CONFIGS:
        with cf.ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                                    initargs=(tbl,)) as ex:
            res = list(ex.map(work, seeds))
        sh: Counter = Counter()
        turns = []
        seats = []
        for r in res:
            if r["first_sh"] is not None:
                sh[r["first_sh"]] += 1
                turns.append(r["first_turn"])
            seats.extend(r["per_kyoku"])
        n1 = max(1, sum(sh.values()))
        dist = {k: sh.get(k, 0) / n1 for k in range(5)}
        #: 离人类有多远：各档占比绝对差之和
        err = sum(abs(dist[k] - HUMAN_SH[k]) for k in range(5))
        #: 副露组数分布
        d = [0] * 5
        for x in seats:
            d[min(x, 4)] += 1
        ns = max(1, len(seats))
        rows.append({
            "name": name, "n": sum(sh.values()), "dist": dist, "err": err,
            "turn": sum(turns) / len(turns) if turns else 0,
            "d0": d[0] / ns * 100, "d1": d[1] / ns * 100,
            "d2": d[2] / ns * 100, "d3": (d[3] + d[4]) / ns * 100,
            "mean": sum(seats) / ns,
        })
        print(f"  {name:<14} 首鸣 {sum(sh.values()):4d} 次  "
              f"1向听 {dist[1]*100:5.1f}%  2向听 {dist[2]*100:5.1f}%  "
              f"3向听 {dist[3]*100:5.1f}%  巡目 {rows[-1]['turn']:.1f}  "
              f"误差 {err:.3f}")

    print("\n| 配置 | 1 向听 | 2 向听 | 3 向听 | 4+ | 平均巡目 | 离人类 |")
    print("|---|---|---|---|---|---|---|")
    print("| **人类** | 24.8% | 41.6% | 26.6% | 6.7% | 5.7 | — |")
    for r in rows:
        dd = r["dist"]
        print(f"| {r['name']} | {dd[1]*100:.1f}% | {dd[2]*100:.1f}% "
              f"| {dd[3]*100:.1f}% | {dd[4]*100:.1f}% | {r['turn']:.1f} "
              f"| **{r['err']:.3f}** |")

    print("\n| 配置 | 门清 | 1 组 | 2 组 | 3 组+ | 平均 |")
    print("|---|---|---|---|---|---|")
    print("| **人类** | 63.87% | 21.18% | 11.86% | 3.08% | 0.54 |")
    for r in rows:
        print(f"| {r['name']} | {r['d0']:.1f}% | {r['d1']:.1f}% "
              f"| {r['d2']:.1f}% | {r['d3']:.1f}% | {r['mean']:.2f} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
