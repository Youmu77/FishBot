"""在 `tenkei_by_shanten` 定下来之后，扫门槛把**总量**压回人类水平。

**为什么分两步**：加权表管的是「第一口鸣在几向听」（形状），门槛管的是
「一局到底鸣几组」（总量）。两个一起扫会分不清谁在起作用。

`tenkei_by_shanten` 的比较已经做完了（`sweep_tenkei_shanten.py`，48 场）：

    配置          1 向听   2 向听   3 向听   离人类   门清率
    基线（全1.0）  61.7%   38.3%    0.0%    0.738   52.3%
    D 压1抬2半     22.9%   33.3%   41.7%    0.301   36.0%   ← 形状最好
    人类           24.8%   41.6%   26.6%    —       63.87%

D 的形状最接近，但它把 V 整体抬高了 → 鸣得太多 → 门清 36% 对 63.87%。
所以拿 D 固定，只扫门槛。

    python tools/check/sweep_tenkei_threshold.py        # 每组 48 场
    python tools/check/sweep_tenkei_threshold.py 96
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

#: `sweep_tenkei_shanten.py` 里 D 那张
TENKEI_TBL = (1.0, 0.6, 1.5, 2.2, 2.5, 2.5)

HUMAN_SH = {0: 0.003, 1: 0.248, 2: 0.416, 3: 0.266, 4: 0.067}
HUMAN_DIST = (63.87, 21.18, 11.86, 3.08, 0.54)

THRESHOLDS = (2.65,)


def _init_worker(th: float) -> None:
    configure(cfg=MeldConfig(enabled=True, meld_threshold_by_count=(th, th, th, th),
                             tenkei_by_shanten=TENKEI_TBL))


def work(seed: int) -> dict:
    from run_env import play_one
    r = play_one(seed)
    st = GameState()
    st.me = 0
    n_meld = 0
    first_sh = None
    per_kyoku: list[int] = []
    cnt = 0
    started = False
    hora = 0
    for ev in r["events"]:
        t = ev.get("type")
        if t == "start_kyoku":
            if started:
                per_kyoku.append(cnt)
            started = True
            n_meld = 0
            cnt = 0
            st.apply(ev)
            continue
        if t in MELD_ADD and ev.get("actor") == 0:
            if n_meld == 0 and len(st.hand) == 13:
                first_sh = min(shanten(st.my_counts(), 4 - n_meld), 5)
            n_meld += 1
            cnt += 1
        elif t == "hora" and ev.get("actor") == 0:
            hora += 1
        st.apply(ev)
    if started:
        per_kyoku.append(cnt)
    return {"first_sh": first_sh, "per_kyoku": per_kyoku, "hora": hora,
            "rank": r["ranks"][0] if r.get("ranks") else 0,
            "score": r["scores"][0]}


def main() -> int:
    n_games = int(sys.argv[1]) if len(sys.argv) > 1 else 48
    seeds = [6000 + i for i in range(n_games)]
    workers = min(16, n_games, os.cpu_count() or 1)
    print(f"每组 {n_games} 场，tenkei_by_shanten = {TENKEI_TBL}\n")

    rows = []
    for th in THRESHOLDS:
        with cf.ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                                    initargs=(th,)) as ex:
            res = list(ex.map(work, seeds))
        sh: Counter = Counter()
        seats: list[int] = []
        for r in res:
            if r["first_sh"] is not None:
                sh[r["first_sh"]] += 1
            seats.extend(r["per_kyoku"])
        n1 = max(1, sum(sh.values()))
        dist = {k: sh.get(k, 0) / n1 for k in range(5)}
        err = sum(abs(dist[k] - HUMAN_SH[k]) for k in range(5))
        d = [0] * 5
        for x in seats:
            d[min(x, 4)] += 1
        ns = max(1, len(seats))
        rows.append({
            "th": th, "dist": dist, "err": err,
            "d0": d[0] / ns * 100, "d1": d[1] / ns * 100,
            "d2": d[2] / ns * 100, "d3": (d[3] + d[4]) / ns * 100,
            "mean": sum(seats) / ns,
            "hora": sum(r["hora"] for r in res) / len(res),
            "rank": sum(r["rank"] for r in res) / len(res),
            "score": sum(r["score"] for r in res) / len(res),
        })
        print(f"  V ≥ {th:.2f}  门清 {rows[-1]['d0']:5.1f}%  1 组 {rows[-1]['d1']:5.1f}%  "
              f"2 组 {rows[-1]['d2']:5.1f}%  3 组+ {rows[-1]['d3']:4.1f}%  "
              f"平均 {rows[-1]['mean']:.2f}  首鸣误差 {err:.3f}")

    print("\n| 门槛 | 门清 | 1 组 | 2 组 | 3 组+ | 平均 | 和牌/场 | 平均名次 |")
    print("|---|---|---|---|---|---|---|---|")
    print(f"| **人类** | {HUMAN_DIST[0]}% | {HUMAN_DIST[1]}% | {HUMAN_DIST[2]}% "
          f"| {HUMAN_DIST[3]}% | {HUMAN_DIST[4]} | — | — |")
    for r in rows:
        print(f"| {r['th']:.2f} | {r['d0']:.1f}% | {r['d1']:.1f}% "
              f"| {r['d2']:.1f}% | {r['d3']:.1f}% | {r['mean']:.2f} "
              f"| {r['hora']:.2f} | {r['rank']:.2f} |")

    print("\n**首鸣向听分布**\n")
    print("| 门槛 | 1 向听 | 2 向听 | 3 向听 | 4+ | 离人类 |")
    print("|---|---|---|---|---|---|")
    print("| **人类** | 24.8% | 41.6% | 26.6% | 6.7% | — |")
    for r in rows:
        dd = r["dist"]
        print(f"| {r['th']:.2f} | {dd[1]*100:.1f}% | {dd[2]*100:.1f}% "
              f"| {dd[3]*100:.1f}% | {dd[4]*100:.1f}% | {r['err']:.3f} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
