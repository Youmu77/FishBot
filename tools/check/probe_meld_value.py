"""副露判据的三个增量在真实对局里是什么数。

    python tools/check/probe_meld_value.py 30

「三元组」= `MeldValue` 的 `(d_speed, d_points, d_safety)`。现在只有 `d_speed`
是真填的（值就是向听差 `drop`），另外两个恒 0——所以这个脚本测出来会是
「一维真、两维零」，那本身就是结论：`V` 现在只被速度这一维决定，而它跟
`route_cost` 根本不在一个量级上。

一并记录 `route_cost`、`level` 和最终的 `V`，看清是哪一项在压着判据。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import concurrent.futures as cf
import os
from collections import Counter


def work(seed: int) -> list[dict]:
    import mjbot.act as act_mod
    import mjbot.meld as meld
    import run_env

    meld.configure(enabled=True)

    orig = act_mod.should_meld
    rows: list[dict] = []

    def spy(v, ctx, cfg=None, level=0.0):
        d = orig(v, ctx, cfg, level)
        rows.append({
            "d_speed": v.d_speed,
            "d_points": v.d_points,
            "d_safety": v.d_safety,
            "n_melds": ctx.n_melds,
            "turn": ctx.turn,
            "left": ctx.tiles_left,
            "level": level,
            "score": d.score,
            "take": bool(d.take),
            "kind": ctx.meld_kind,
        })
        return d

    act_mod.should_meld = spy
    try:
        run_env.play_one(seed)
    finally:
        act_mod.should_meld = orig
        meld.configure(enabled=False)
    return rows


def _q(vals: list[float]) -> str:
    if not vals:
        return "-"
    v = sorted(vals)
    n = len(v)
    return (f"{v[0]:.2f} / {v[n // 4]:.2f} / {v[n // 2]:.2f} / "
            f"{v[3 * n // 4]:.2f} / {v[-1]:.2f}")


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    rows: list[dict] = []
    with cf.ProcessPoolExecutor(max_workers=min(16, os.cpu_count() or 1)) as ex:
        for part in ex.map(work, [10200 + i for i in range(n)]):
            rows.extend(part)

    print(f"{n} 场，{len(rows)} 次「有机会鸣」的判定\n")
    if not rows:
        print("一次都没走到判据——`_try_meld` 可能根本没被调用。")
        return 0

    print("| 项 | 分布（最小 / 25% / 中位 / 75% / 最大） |")
    print("|---|---|")
    for key, label in (("d_speed", "d_speed（向听差）"),
                       ("d_points", "d_points"),
                       ("d_safety", "d_safety"),
                       ("score", "V"),
                       ("level", "level")):
        print(f"| {label} | {_q([r[key] for r in rows])} |")

    print("\nd_speed 取值：")
    for k, c in sorted(Counter(r["d_speed"] for r in rows).items()):
        print(f"   {k}  ×{c}")
    print(f"d_points 非零：{sum(1 for r in rows if r['d_points'])} 次")
    print(f"d_safety 非零：{sum(1 for r in rows if r['d_safety'])} 次")

    print("\n按副露次数分组（V 中位 / 鸣了几次）：")
    print("| 已有副露 | 次数 | V 中位 | 鸣了 |")
    print("|---|---|---|---|")
    for nm in sorted({r["n_melds"] for r in rows}):
        sub = [r for r in rows if r["n_melds"] == nm]
        vs = sorted(r["score"] for r in sub)
        print(f"| {nm} | {len(sub)} | {vs[len(vs) // 2]:.2f} | "
              f"{sum(1 for r in sub if r['take'])} |")

    # `d_safety` 只对「正在威胁你」的家算，所以守的时候才该非零。
    # 这一节是它的验收：攻的时候是 0，守的时候明显为负。
    print("\n按档位分组（`d_safety` 的验收）：")
    print("| 档位 | 次数 | d_safety 中位 | d_safety 最小 | d_safety 非零 |")
    print("|---|---|---|---|---|")
    for label, lo, hi in (("全攻 0", 0.0, 0.001), ("半押", 0.001, 0.999),
                          ("全守 1", 0.999, 1.001)):
        sub = [r for r in rows if lo <= r["level"] < hi]
        if not sub:
            continue
        ds = sorted(r["d_safety"] for r in sub)
        nz = sum(1 for x in ds if x != 0.0)
        print(f"| {label} | {len(sub)} | {ds[len(ds) // 2]:.2f} | "
              f"{ds[0]:.2f} | {nz} |")

    print(f"\n鸣牌种类：{dict(Counter(r['kind'] for r in rows))}")
    print(f"总计鸣了 {sum(1 for r in rows if r['take'])} 次 / {len(rows)} 次机会")
    return 0


if __name__ == "__main__":
    sys.exit(main())
