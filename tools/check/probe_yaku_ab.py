"""七项新役判据到底改了什么：同一个 seed 集跑两遍对照。

    python tools/check/probe_yaku_ab.py 96          # 每种配置 96 场

`probe_yaku_scale.py` 只能说明「分值涨了多少」，说明不了「打得怎么样」。
加判据的时候分值涨、系数缩，净效果理论上守恒，但守恒的是**标量**，不是
**决策**——同一手牌里各役此消彼长，`d_points` 的符号可能翻。

两组配置：

    prev  这一轮之前的十二项，`potential_pts_per_point = 147`
    now   现役十九项，`potential_pts_per_point = 126`

**`rule.Weights.yaku` 两组相同（现役值；0.9.128 起是 0.148）。** 它在模块 import
时就绑进了函数默认参数，worker 里改不动；而它对两组的影响一样，不影响差值的方向。
"""
from __future__ import annotations

import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

MELD_ADD = ("chi", "pon", "daiminkan", "ankan")
THRESHOLD = 2.65


def _init(mode: str) -> None:
    from mjbot import meld, potential
    from mjbot.meld import MeldConfig
    from mjbot.potential import PotentialConfig

    if mode == "prev":
        #: 把这一轮加的七项全关掉，系数退回上一轮的标定值。
        potential.configure(cfg=PotentialConfig(
            heiping=0.0, honroutou=0.0, sanshoku_doukou=0.0,
            ankan_triplet=0.0, suuankou=0.0, kokushi=0.0, daisangen=0.0))
        meld.configure(cfg=MeldConfig(enabled=True,
                                      meld_threshold_by_count=(THRESHOLD, THRESHOLD, THRESHOLD, THRESHOLD),
                                      potential_pts_per_point=147.0))
    else:
        meld.configure(cfg=MeldConfig(enabled=True,
                                      meld_threshold_by_count=(THRESHOLD, THRESHOLD, THRESHOLD, THRESHOLD)))


def work(seed: int) -> tuple[list[int], int, int, int, int]:
    from run_env import play_one
    r = play_one(seed)
    per_kyoku: list[int] = []
    n = 0
    started = False
    hora = 0
    deal_in = 0
    for e in r["events"]:
        t = e.get("type")
        if t == "start_kyoku":
            if started:
                per_kyoku.append(n)
            started = True
            n = 0
        elif t in MELD_ADD and e.get("actor") == 0:
            n += 1
        elif t == "hora":
            if e.get("actor") == 0:
                hora += 1
            elif e.get("target") == 0:
                deal_in += 1
    if started:
        per_kyoku.append(n)
    rank = r["ranks"][0] if r.get("ranks") else 0
    score = r["scores"][0] if r.get("scores") else 0
    return per_kyoku, hora, deal_in, rank, score


def run(mode: str, seeds: list[int], workers: int) -> dict:
    seats: list[int] = []
    hora = deal_in = 0
    ranks: list[int] = []
    scores: list[int] = []
    with ProcessPoolExecutor(max_workers=workers, initializer=_init,
                             initargs=(mode,)) as ex:
        for ks, h, d, rk, sc in ex.map(work, seeds):
            seats.extend(ks)
            hora += h
            deal_in += d
            ranks.append(rk)
            scores.append(sc)
    n = len(seats)
    dist = [0, 0, 0, 0, 0]
    for x in seats:
        dist[min(x, 4)] += 1
    return {
        "n": n,
        "dist": [x / n * 100 for x in dist],
        "meld_avg": sum(seats) / n,
        "hora": hora / len(seeds),
        "deal_in": deal_in / len(seeds),
        "rank": sum(ranks) / max(1, len(ranks)),
        "score": sum(scores) / max(1, len(scores)),
    }


def main() -> int:
    n_games = int(sys.argv[1]) if len(sys.argv) > 1 else 96
    seeds = [7000 + i for i in range(n_games)]
    workers = min(12, n_games, os.cpu_count() or 1)
    print(f"每组 {n_games} 场（seed {seeds[0]}~{seeds[-1]}），{workers} 进程\n")

    res = {m: run(m, seeds, workers) for m in ("prev", "now")}

    print("| 指标 | 十二项（系数 147） | 十九项（系数 126） | 差 |")
    print("|---|---|---|---|")
    for key, lab, fmt in (
            ("meld_avg", "平均副露组数", "{:.3f}"),
            ("hora", "和牌/场", "{:.2f}"),
            ("deal_in", "放铳/场", "{:.2f}"),
            ("rank", "平均名次", "{:.2f}"),
            ("score", "平均得点", "{:,.0f}")):
        a, b = res["prev"][key], res["now"][key]
        print(f"| {lab} | {fmt.format(a)} | {fmt.format(b)} "
              f"| {b - a:+.3f} |")

    print("\n| 最终组数 | 十二项 | 十九项 | 人类 |")
    print("|---|---|---|---|")
    human = [63.87, 21.18, 11.86, 3.08, 0.10]
    for i, lab in enumerate(["0", "1", "2", "3", "4+"]):
        print(f"| {lab} | {res['prev']['dist'][i]:.2f}% "
              f"| {res['now']['dist'][i]:.2f}% | {human[i]:.2f}% |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
