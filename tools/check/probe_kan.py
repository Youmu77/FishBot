"""暗杠 / 加杠：**出现机会**和**真杠**的比例。

    python tools/check/probe_kan.py 60

接进 V 之前是「规则允许就杠」（杠率 100%）。接进之后杠不杠由
`kan_draw_bonus` / `kan_new_dora_pts` / `kakan_risk_pts` 三个数决定，
所以需要一个和人类能对上的口径：**手里出现四张（暗杠）或碰后又摸到第四张
（加杠）的那些机会里，实际杠了几次**。

人类参照（`fit_riichi_kan.py` 那批）：暗杠 35.3%、加杠 43.8%。

## 怎么数

`act._kan_option` 包一层：调用它时先把「有没有候选」和「返回了什么」都记下来。
规则门槛（海底、立直后听牌不变、立直后不加杠）在候选筛选之前就返回 None，
所以这里数到的分母是「规则允许的机会」，和人类那 35.3% 的分母口径一致。

**`_kan_option` 只在自摸后调用**（`_on_self_draw`），所以加杠那一半也只在
「摸到第四张」那一刻才算一次机会——碰完那一刻不算。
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


def _init(_x=None) -> None:
    from mjbot import act

    orig = act._kan_option
    stats = Counter()

    def wrapper(state):
        got = orig(state)
        #: 有没有候选：重算一遍规则筛。`_kan_option` 里那几道规则门槛和这里
        #: 必须一致，所以直接看它返回值的**前一步**——改成一个独立函数不值得。
        me = state.me or 0
        riichi = state.riichi[me] or state.riichi_pending
        counts = state.my_counts()
        has = False
        if act.wall_left(state) > 0:
            if not riichi and any(m["kind"] == "pon" and counts[m["tiles"][0]] > 0
                                  for m in state.melds[me]):
                has = True
                stats["kakan_opp"] += 1
            elif any(c == 4 and (not riichi or act._ankan_keeps_waits(state, t))
                     for t, c in enumerate(counts)):
                has = True
                stats["ankan_opp"] += 1
        if got is not None:
            stats[got["type"]] += 1
        act._KAN_PROBE = stats
        return got

    act._kan_option = wrapper


def work(seed: int) -> tuple[int, Counter]:
    import run_env
    from mjbot import act

    act._KAN_PROBE = Counter()
    run_env.play_one(seed)
    return seed, Counter(act._KAN_PROBE)


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    seeds = seed_list(n)
    workers = min(12, n, os.cpu_count() or 1)
    print(f"{n} 场，{workers} 进程\n")

    tot: Counter = Counter()
    with ProcessPoolExecutor(max_workers=workers, initializer=_init) as ex:
        for _seed, c in ex.map(work, seeds):
            tot.update(c)

    for kind, label in (("ankan", "暗杠"), ("kakan", "加杠")):
        opp = tot.get(f"{kind}_opp", 0)
        done = tot.get(kind, 0)
        rate = f"{done / opp * 100:.1f}%" if opp else "—"
        human = "35.3%" if kind == "ankan" else "43.8%"
        print(f"| {label} | 机会 {opp} | 真杠 {done} | **杠率 {rate}** | 人类 {human} |")

    print(f"\n合计：机会 {tot.get('ankan_opp', 0) + tot.get('kakan_opp', 0)}，"
          f"杠 {tot.get('ankan', 0) + tot.get('kakan', 0)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
