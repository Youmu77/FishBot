"""扫 `kan_threshold` × `kakan_risk_pts`，把暗杠 / 加杠的杠率往人类靠。

    python tools/check/sweep_kan.py 40

**⚠ 这个脚本已经过时（2026-12-08 夜）。** 它成立的前提是「V 里三个分量几乎都是
常数、门槛一动就是全开或全关」。那个前提被两处改动去掉了：`kan_draw_bonus` 改成
按向听衰减（`KAN_DRAW_BY_SHANTEN`，2026-12-08 23:19–23:28 从进张那张表里拆出来的），
新宝牌项改成随和牌率变号。现在门槛是 0.0，分层靠向听，扫门槛没有意义。

要做现在的同类事情，用 **`probe_kan_by_shanten.py`**（按向听拆开报）或
`probe_kan.py`（只报总比例）。留着这份是为了对照——当年那四行表（0.00 → 77.8%、
0.35 → 65.5%、0.50 → 65.5%、0.65 → 0%）是「参数接上了但作用得不细」的现场证据。

人类参照（`fit_riichi_kan.py`）：暗杠 35.3%、加杠 43.8%。
分母口径见 `probe_kan.py` 的 docstring —— 「规则允许的机会」。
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
sys.path.insert(0, str(ROOT / "tools" / "check"))

from seeds import seeds as seed_list  # noqa: E402  （步长 37，别改回连续种子）

#: (门槛, 加杠风险点数)
CONFIGS = [
    (0.00, -200.0),
    (0.20, -100.0),
    (0.35, -100.0),
    (0.50, -80.0),
    (0.65, -60.0),
]


def _init(cfg) -> None:
    from mjbot import act, meld

    thr, risk = cfg
    meld.configure(kan_threshold=thr, kakan_risk_pts=risk)

    orig = act._kan_option
    stats = Counter()

    def wrapper(state):
        got = orig(state)
        me = state.me or 0
        riichi = state.riichi[me] or state.riichi_pending
        counts = state.my_counts()
        if act.wall_left(state) > 0:
            if not riichi and any(m["kind"] == "pon" and counts[m["tiles"][0]] > 0
                                  for m in state.melds[me]):
                stats["kakan_opp"] += 1
            elif any(c == 4 and (not riichi or act._ankan_keeps_waits(state, t))
                     for t, c in enumerate(counts)):
                stats["ankan_opp"] += 1
        if got is not None:
            stats[got["type"]] += 1
        act._KAN_PROBE = stats
        return got

    act._kan_option = wrapper


def work(seed: int):
    import run_env
    from mjbot import act

    act._KAN_PROBE = Counter()
    run_env.play_one(seed)
    return Counter(act._KAN_PROBE)


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    seeds = seed_list(n)
    workers = min(16, n, os.cpu_count() or 1)
    print(f"每组 {n} 场，seed {seeds[0]}~{seeds[-1]}\n")
    print("| 门槛 | 加杠风险 | 暗杠 | 加杠 | 暗杠率 | 加杠率 |")
    print("|---|---|---|---|---|---|")
    for cfg in CONFIGS:
        tot: Counter = Counter()
        with ProcessPoolExecutor(max_workers=workers, initializer=_init,
                                 initargs=(cfg,)) as ex:
            for c in ex.map(work, seeds):
                tot.update(c)
        a_opp = tot.get("ankan_opp", 0)
        k_opp = tot.get("kakan_opp", 0)
        a = tot.get("ankan", 0)
        k = tot.get("kakan", 0)
        ra = f"{a / a_opp * 100:.1f}%" if a_opp else "—"
        rk = f"{k / k_opp * 100:.1f}%" if k_opp else "—"
        print(f"| {cfg[0]:.2f} | {cfg[1]:.0f} | {a}/{a_opp} | {k}/{k_opp} "
              f"| **{ra}** | **{rk}** |")
    print("\n人类：暗杠 35.3%、加杠 43.8%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
