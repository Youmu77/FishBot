"""打分各项在真实对局里的量级。

    python tools/check/probe_scale.py 30

**比的是「同一个决策点上不同候选之间的极差」**，不是绝对值——`score_option`
只在候选之间排序，10 分和 11 分的差别跟 0 分和 1 分一样。要看「加一项新的
会怎样」，得知道现有各项能把候选拉开多少。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import concurrent.futures as cf
import os
import statistics


def work(seed: int) -> list[dict]:
    import run_env
    from mjbot.feat import extract
    from mjbot.rule import DEFAULT_WEIGHTS as W, score_option

    BotSeat = run_env.BotSeat
    orig_act = BotSeat.act
    rows: list[dict] = []

    def act(self, legal, obs):
        if getattr(obs, "player_id", None) == 0:
            try:
                f = extract(self.state)
            except Exception:                          # noqa: BLE001
                return orig_act(self, legal, obs)
            opts = f.self.options
            if len(opts) >= 2:
                eff = [W.eff * o.effective for o in opts]
                kind = [W.kind[o.tile_kind] if 0 < o.tile_kind < len(W.kind) else 0.0
                        for o in opts]
                extra = [float(W.tsumogiri * bool(o.is_drawn)
                               + (W.dora[o.tile_kind]
                                  if 0 < o.tile_kind < len(W.dora) else 0.0)
                               * o.n_dora + W.red * bool(o.is_red))
                         for o in opts]
                total = [score_option(o, W) for o in opts]
                rows.append({
                    "n": len(opts),
                    "eff": max(eff) - min(eff),
                    "kind": max(kind) - min(kind),
                    "extra": max(extra) - min(extra),
                    "total": max(total) - min(total),
                    "won_by": sorted(total)[-1] - sorted(total)[-2],
                })
        return orig_act(self, legal, obs)

    BotSeat.act = act
    try:
        run_env.play_one(seed)
    finally:
        BotSeat.act = orig_act
    return rows


def _fmt(vals: list[float]) -> str:
    if not vals:
        return "-"
    v = sorted(vals)
    return (f"中位 {statistics.median(v):.1f} / "
            f"p90 {v[int(len(v) * 0.9)]:.1f} / 最大 {v[-1]:.1f}")


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    rows: list[dict] = []
    with cf.ProcessPoolExecutor(max_workers=min(12, os.cpu_count() or 1)) as ex:
        for part in ex.map(work, [10100 + i for i in range(n)]):
            rows.extend(part)

    print(f"{n} 场，{len(rows)} 个决策点（只算有 2 个以上候选的）\n")
    print(f"候选张数：中位 {statistics.median(r['n'] for r in rows):.0f}"
          f"，最多 {max(r['n'] for r in rows)}\n")

    print("| 项目 | 同一决策点内的极差（最高−最低） |")
    print("|---|---|")
    for key, label in (("eff", "eff × 有效牌枚数"),
                       ("kind", "kind[牌种]"),
                       ("extra", "刚摸+宝牌+赤"),
                       ("total", "**合计**"),
                       ("won_by", "冠军领先亚军")):
        print(f"| {label} | {_fmt([r[key] for r in rows])} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
