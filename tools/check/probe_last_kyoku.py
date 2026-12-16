"""最后一局和了牌、最终却还是四位 —— 这种「无效和牌」有多少。

    python tools/check/probe_last_kyoku.py 200 all
    python tools/check/probe_last_kyoku.py 200 off

## 为什么单独量这个

2026-12-09 用户定了现阶段的目标：**四位率不重要，但别出现「最后一局和了牌、
最后还是四位」**。那种和牌既没升位，还把「后面还有一手」的机会用掉了。

`_demand_short` 的 `gap` 判据理论上保证「和了这一手就超过追的那家」，所以这种
场次只可能来自三处：

1. 和完之后这局没结束，别人又和 / 自摸，把顺位压回去
2. `plan.hard` 没醒（`last` 判早了）
3. 和的时候追的那家，和完之后不再是第 3 名

探针不做归因，只把「最后一局 bot 和了」和「最终 rank」对上，给个分母。
归因要拿到具体 seed 再回去看牌谱。

## 口径

- 一个「座位场次」= 一场半庄里的一个座位，所以 n 局半庄是 4n 个样本
- 「最后一局」= 最后一个 `start_kyoku` 到牌谱结尾
- 四家都用同一个 tier，不混搭——混搭的话「谁的和牌」和「谁的配置」纠缠在一起
"""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "tools" / "game"))
sys.path.insert(0, str(_ROOT / "tools" / "tune"))

import run_env                    # noqa: E402
from duel import _cfg             # noqa: E402


def _one(seed: int, tier: str) -> list[tuple[int, bool, int, bool]]:
    """每个座位返回 (座位, 最后一局有没有和, 最终 rank, 那个和是不是自摸)。"""
    cfgs = {s: _cfg(tier) for s in range(4)}
    out = run_env.play_lineup(seed, cfgs, keep_log=True)
    log = out["mjai_log"]
    starts = [i for i, e in enumerate(log) if e.get("type") == "start_kyoku"]
    if not starts:
        return []
    tail = log[starts[-1]:]
    rows = []
    for s in range(4):
        ev = next((e for e in tail
                   if e.get("type") == "hora" and e.get("actor") == s), None)
        #: mjai 的 `hora` 用 `actor == target` 表示自摸。
        tsumo = bool(ev and ev.get("actor") == ev.get("target"))
        rows.append((s, ev is not None, out["ranks"][s], tsumo))
    return rows


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    tier = sys.argv[2] if len(sys.argv) > 2 else "all"
    seeds = [10800 + 100 * i for i in range(n)]
    with ProcessPoolExecutor(max_workers=12) as ex:
        rows_all = list(ex.map(_one, seeds, [tier] * n))

    flat = [r for rows in rows_all for r in rows]
    last_won = [r for r in flat if r[1]]
    rank4 = [r for r in flat if r[2] == 4]
    bad = [r for r in last_won if r[2] == 4]
    bad_tsumo = [r for r in bad if r[3]]
    won_tsumo = [r for r in last_won if r[3]]

    print(f"{tier}：{n} 半庄 × 4 座 = {len(flat)} 个座位场次")
    print(f"  最后一局和了   {len(last_won):5d} ({len(last_won) / max(1, len(flat)):.1%})")
    print(f"    其中自摸     {len(won_tsumo):5d}"
          f" ({len(won_tsumo) / max(1, len(last_won)):.1%})")
    print(f"  最终四位       {len(rank4):5d} ({len(rank4) / max(1, len(flat)):.1%})")
    print(f"  和了但四位     {len(bad):5d}"
          f" ({len(bad) / max(1, len(last_won)):.1%} 占「最后一局和了」)")
    print(f"    其中自摸     {len(bad_tsumo):5d}"
          f"（荣和 {len(bad) - len(bad_tsumo)}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
