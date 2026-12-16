"""「已通过筋组数」在对局里到底长什么样。

    python tools/check/probe_suji.py 30

统计每个决策点上三家对手的这个数，按「这位对手牌河里有几张」分桶。
如果它在牌河长起来以后一直停在 0~2，那这个数就没有信息量，不值得往
danger 里塞；如果能拉到 8 以上，说明它确实在刻画「牌河把形状压窄了」。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import concurrent.futures as cf
import os
from collections import defaultdict


def work(seed: int) -> list[tuple[int, int, int]]:
    """[(对手牌河张数, 通过组数, 是否立直)]"""
    import run_env
    from mjbot.feat import passed_suji

    BotSeat = run_env.BotSeat
    orig_act = BotSeat.act
    out: list[tuple[int, int, int]] = []

    def act(self, legal, obs):
        if getattr(obs, "player_id", None) == 0:
            st = self.state
            me = st.me or 0
            for i in (1, 2, 3):
                seat = (me + i) % 4
                safe = st.all_discards[seat] | st.after_riichi[seat]
                out.append((len(st.river[seat]), len(passed_suji(safe)),
                            1 if st.riichi[seat] else 0))
        return orig_act(self, legal, obs)

    BotSeat.act = act
    try:
        run_env.play_one(seed)
    finally:
        BotSeat.act = orig_act
    return out


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    rows: list[tuple[int, int, int]] = []
    with cf.ProcessPoolExecutor(max_workers=min(12, os.cpu_count() or 1)) as ex:
        for part in ex.map(work, [9900 + i for i in range(n)]):
            rows.extend(part)

    print(f"{n} 场，{len(rows)} 个「某家对手」观测\n")
    buckets: dict[str, list[int]] = defaultdict(list)
    for disc, suji, _r in rows:
        key = "0-3 张" if disc <= 3 else "4-7 张" if disc <= 7 \
            else "8-11 张" if disc <= 11 else "12+ 张"
        buckets[key].append(suji)

    print("| 他的牌河 | 观测数 | 通过组数 均值 | 中位 | 最大 |")
    print("|---|---|---|---|---|")
    for k in ("0-3 张", "4-7 张", "8-11 张", "12+ 张"):
        v = sorted(buckets.get(k, []))
        if not v:
            continue
        print(f"| {k} | {len(v)} | {sum(v) / len(v):.2f} | "
              f"{v[len(v) // 2]} | {v[-1]} |")

    riichi = [s for _d, s, r in rows if r]
    if riichi:
        riichi.sort()
        print(f"\n立直那家：{len(riichi)} 个观测，"
              f"通过组数 均值 {sum(riichi) / len(riichi):.2f}、"
              f"中位 {riichi[len(riichi) // 2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
