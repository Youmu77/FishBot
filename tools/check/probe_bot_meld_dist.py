"""单独测一个 `meld_threshold` 下，座位 0 的「局 × 座」副露组数五档分布。

`sweep_threshold.py` 一次跑七档，样本摊薄。这个只跑一档、样本加厚，
专门看 `3 组` 和 `4 组+` 是不是真的为 0，还是 9.6% 的「2 组」摊下来
本来就凑不出几个样本。

    python tools/check/probe_bot_meld_dist.py            # 200 场
    python tools/check/probe_bot_meld_dist.py 400 0.20

第二个参数是门槛，默认 0.20。

额外输出**每一次鸣牌发生时手里已有的组数**（「第几次鸣」），
这个比最终组数更直接——「2 组 → 3 组」那一步到底有没有发生过。
"""
from __future__ import annotations

import os
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

from mjbot.meld import MeldConfig                       # noqa: E402

MELD_ADD = ("chi", "pon", "daiminkan", "ankan")


def _init(threshold: float) -> None:
    from mjbot import meld
    meld.configure(cfg=MeldConfig(enabled=True, meld_threshold_by_count=(threshold, threshold, threshold, threshold)))


def work(seed: int) -> tuple[list[int], list[int], int, int, int, int]:
    from run_env import play_one
    r = play_one(seed)
    per_kyoku: list[int] = []
    nth: list[int] = []          # 每次鸣牌之前的已有组数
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
        elif t in MELD_ADD:
            if e.get("actor") == 0:
                nth.append(n)
                n += 1
        elif t == "hora":
            if e.get("actor") == 0:
                hora += 1
            elif e.get("target") == 0:
                deal_in += 1
    if started:
        per_kyoku.append(n)
    #: 名次只看座位 0。`play_one` 的 `ranks` 是四家各一个（1 = 一位）。
    rank = r["ranks"][0] if r.get("ranks") else 0
    score = r["scores"][0] if r.get("scores") else 0
    return per_kyoku, nth, hora, deal_in, rank, score


def main() -> int:
    n_games = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    thr = float(sys.argv[2]) if len(sys.argv) > 2 else 0.20
    seeds = [7000 + i for i in range(n_games)]
    workers = min(16, n_games, os.cpu_count() or 1)
    print(f"门槛 {thr}，{n_games} 场（seed {seeds[0]}~{seeds[-1]}），{workers} 进程\n")

    seats: list[int] = []
    nth: list[int] = []
    hora = 0
    deal_in = 0
    ranks: list[int] = []
    scores: list[int] = []
    with ProcessPoolExecutor(max_workers=workers, initializer=_init,
                             initargs=(thr,)) as ex:
        for ks, ns, h, d, rk, sc in ex.map(work, seeds):
            seats.extend(ks)
            nth.extend(ns)
            hora += h
            deal_in += d
            ranks.append(rk)
            scores.append(sc)

    n = len(seats)
    dist = [0, 0, 0, 0, 0]
    for x in seats:
        dist[min(x, 4)] += 1
    #: 四个数一起看才有意义：只看副露分布，会把「多鸣但更常放铳」也当成改善。
    print(f"局 × 座 {n:,} 个　和牌/场 {hora / n_games:.2f}　"
          f"放铳/场 {deal_in / n_games:.2f}　"
          f"名次 {sum(ranks) / max(1, len(ranks)):.2f}　"
          f"得点 {sum(scores) / max(1, len(scores)):,.0f}\n")
    print("| 组数 | 座位数 | 占比 | 人类 |")
    print("|---|---|---|---|")
    human = [63.87, 21.18, 11.86, 3.08, 0.10]
    for i, lab in enumerate(["0", "1", "2", "3", "4+"]):
        print(f"| {lab} | {dist[i]:,} | {dist[i] / n * 100:.2f}% "
              f"| {human[i]:.2f}% |")

    print("\n**第 k 次鸣牌时手里已有 k-1 组**（这条直接看「2 组 → 3 组」有没有发生）\n")
    c = Counter(nth)
    tot = sum(c.values())
    print(f"合计 {tot:,} 次鸣牌")
    for k in sorted(c):
        print(f"  已有 {k} 组时鸣：{c[k]:,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
