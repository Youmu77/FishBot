"""两副露之后，还有多少是「没听牌」的。

**要回答的问题**：bot 的 3 组+ 一直是 0.0%，是因为「两副露之后基本都听牌了，
再鸣没有意义」，还是因为判据把该走的候选挡住了？

分母是**有两组副露的局 × 座**，分子是其中「至少出现过一次『两组副露 + 未听牌』」
的那些。如果未听牌的比例很低，那 3 组+ 为 0 就是正常的——牌已经成型了；
如果很高，说明机会一直在，是判据没让它走。

    python tools/check/probe_2meld_tenpai.py           # 48 场（同 sweep 的 seed）
    python tools/check/probe_2meld_tenpai.py 100

口径：
- 单位是「局 × 座」，这个脚本只看座位 0（和 `sweep_threshold.py` 一致）。
- 「有两组副露的局座」：这一局里座位 0 的副露组数**达到过** 2。
- 「两副露后未听牌」：在组数 == 2 期间，座位 0 每次打完牌之后算一次向听数；
  只要有一次 > 0 就算命中。全听牌则不算。
- 加杠不算新的一组（和 `sweep_threshold.py` 一致）。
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

#: 门槛。默认和 `MeldConfig` 一致；命令行第二个参数可以覆盖。
THRESHOLD = 1.35


def _init_worker(th: float) -> None:
    configure(cfg=MeldConfig(enabled=True, meld_threshold_by_count=(th, th, th, th)))


def work(seed: int) -> dict:
    from run_env import play_one
    r = play_one(seed)
    st = GameState()
    st.me = 0

    n_meld = 0
    #: 这一局：有过 2 组副露吗？有的话，其中未听牌过吗？
    hit2 = False
    unhit2 = False
    #: 局面口径：组数==2 且打完牌后未听牌的次数 / 组数==2 的总次数
    snaps2 = 0
    un2 = 0
    sh_dist: Counter = Counter()

    started = False

    def flush() -> None:
        nonlocal hit2, unhit2
        if hit2:
            out["seats2"] += 1
            if unhit2:
                out["seats2_untenpai"] += 1

    out = {"seats2": 0, "seats2_untenpai": 0,
           "snaps2": 0, "un2": 0, "dist": Counter()}

    for ev in r["events"]:
        t = ev.get("type")
        if t == "start_kyoku":
            if started:
                flush()
            started = True
            n_meld = 0
            hit2 = False
            unhit2 = False
            st.apply(ev)
            continue
        if t in ("hora", "ryukyoku"):
            st.apply(ev)
            continue

        st.apply(ev)

        if t in MELD_ADD and ev.get("actor") == 0:
            n_meld += 1
        if t != "dahai" or ev.get("actor") != 0:
            continue
        if n_meld != 2:
            continue
        need = 4 - n_meld
        if len(st.hand) != 13 - 3 * n_meld:
            continue
        s = shanten(st.my_counts(), need)
        hit2 = True
        snaps2 += 1
        sh_dist[min(s, 4)] += 1
        if s > 0:
            un2 += 1
            unhit2 = True

    if started:
        flush()
    return {"seats2": out["seats2"], "seats2_untenpai": out["seats2_untenpai"],
            "snaps2": snaps2, "un2": un2, "dist": dict(sh_dist)}


def main() -> int:
    n_games = int(sys.argv[1]) if len(sys.argv) > 1 else 48
    th = float(sys.argv[2]) if len(sys.argv) > 2 else THRESHOLD
    seeds = [6000 + i for i in range(n_games)]
    workers = min(12, n_games, os.cpu_count() or 1)
    print(f"{n_games} 场（seed {seeds[0]}~{seeds[-1]}），门槛 V ≥ {th}，{workers} 进程\n")

    agg = {"seats2": 0, "seats2_untenpai": 0, "snaps2": 0, "un2": 0}
    dist: Counter = Counter()
    with cf.ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                                initargs=(th,)) as ex:
        for r in ex.map(work, seeds):
            for k in agg:
                agg[k] += r[k]
            dist.update(r["dist"])

    s2, su = agg["seats2"], agg["seats2_untenpai"]
    p2, pu = agg["snaps2"], agg["un2"]
    print("## 局 × 座口径（座位 0）\n")
    print(f"有 2 组副露的局座　　{s2:,}")
    print(f"其中曾「2 组 + 未听牌」{su:,}"
          + (f"　　{su / s2 * 100:.1f}%" if s2 else ""))

    print("\n## 局面口径（组数 == 2 时，每次打完牌算一次）\n")
    print(f"局面数　　　　　　　　{p2:,}")
    print(f"未听牌的局面　　　　　{pu:,}"
          + (f"　　{pu / p2 * 100:.1f}%" if p2 else ""))
    if p2:
        print("\n| 向听（两组副露时） | 局面 | 占比 |")
        print("|---|---|---|")
        for k in sorted(dist):
            print(f"| {k if k < 4 else '4+'} | {dist[k]:,} | {dist[k] / p2 * 100:.1f}% |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
