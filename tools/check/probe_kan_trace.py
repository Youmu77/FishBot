"""暗杠 / 加杠的 V 分解：**看一眼每个分量到底多大**。

    python tools/check/probe_kan_trace.py 40

起因是接上 `winrate` 之后杠率一点没动（68.0% 进 68.0% 出），怀疑
`d_points` 那一维被 `d_speed` 的 `kan_draw_bonus` 盖住。这个脚本把每次
`_kan_try` 的返回值摊开，看三件事：

1. `d_speed` 里向听差和进张各贡献多少
2. 新宝牌项（`满值 × (2p − 1)`）实际是多少点
3. `p` 落在什么区间——如果它恒等于 0.5 那项就恒为 0

包的是 `act._kan_try`，不改任何判据。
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

    orig = act._kan_try
    rows: list[tuple] = []

    def wrapper(state, kind, tile, *a, **kw):
        #: `*a, **kw`：`_kan_try` 2026-12-09 多了 `level` 参数，固定签名会
        #: TypeError 而整份输出空白——静默失败最难查。
        value, ctx = orig(state, kind, tile, *a, **kw)
        rows.append((
            kind,
            ctx.shanten_before,
            ctx.gives_tenpai,
            value.d_speed,
            value.d_points,
            ctx.eff_before,
            ctx.eff_after,
        ))
        act._KAN_ROWS = rows
        return value, ctx

    act._kan_try = wrapper


def work(seed: int) -> list[tuple]:
    import run_env
    from mjbot import act

    act._KAN_ROWS = []
    run_env.play_one(seed)
    return list(act._KAN_ROWS)


def _pct(xs: list[float], q: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, int(len(xs) * q)))]


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    seeds = seed_list(n)
    workers = min(12, n, os.cpu_count() or 1)
    print(f"{n} 场，{workers} 进程\n")

    rows: list[tuple] = []
    with ProcessPoolExecutor(max_workers=workers, initializer=_init) as ex:
        for part in ex.map(work, seeds):
            rows.extend(part)

    if not rows:
        print("没有杠的候选")
        return 1

    print(f"{len(rows)} 个候选（`_kan_try` 被调用的次数，含不杠的）\n")

    for kind, label in (("ankan", "暗杠"), ("kakan", "加杠")):
        sub = [r for r in rows if r[0] == kind]
        if not sub:
            continue
        sp = [r[3] for r in sub]
        pt = [r[4] for r in sub]
        eb = [r[5] for r in sub]
        ea = [r[6] for r in sub]
        print(f"## {label}（{len(sub)} 次候选）\n")
        print("| 分量 | 中位 | 25% | 75% | 最小 | 最大 |")
        print("|---|---|---|---|---|---|")
        print(f"| d_speed | {_pct(sp, .5):.3f} | {_pct(sp, .25):.3f} "
              f"| {_pct(sp, .75):.3f} | {min(sp):.3f} | {max(sp):.3f} |")
        print(f"| d_points（点） | {_pct(pt, .5):.0f} | {_pct(pt, .25):.0f} "
              f"| {_pct(pt, .75):.0f} | {min(pt):.0f} | {max(pt):.0f} |")
        print(f"| eff_before | {_pct(eb, .5):.0f} | {_pct(eb, .25):.0f} "
              f"| {_pct(eb, .75):.0f} | {min(eb)} | {max(eb)} |")
        print(f"| eff_after | {_pct(ea, .5):.0f} | {_pct(ea, .25):.0f} "
              f"| {_pct(ea, .75):.0f} | {min(ea)} | {max(ea)} |")
        n_zero = sum(1 for x in sp if x <= 0.8001)
        n_eff0 = sum(1 for a, b in zip(eb, ea) if a == 0 or b == 0)
        n_same = sum(1 for a, b in zip(eb, ea) if a == b)
        print(f"\n`d_speed` 恰好等于 0.800（进张没贡献）的：{n_zero}/{len(sub)}"
              f"（{n_zero / len(sub) * 100:.0f}%）")
        print(f"eff 有一边是 0 的：{n_eff0}/{len(sub)}")
        print(f"eff 两边相等的：{n_same}/{len(sub)}")
        #: d_points 对 V 的贡献（除以 1000 换成速度刻度）
        as_unit = [x / 1000.0 for x in pt]
        print(f"d_points 折成速度刻度：中位 {_pct(as_unit, .5):.3f}，"
              f"范围 {min(as_unit):.3f} ~ {max(as_unit):.3f}")
        print()

    kinds = Counter(r[0] for r in rows)
    print(f"候选分布：{dict(kinds)}\n")

    #: 按向听再看一遍。分层设计全靠这一列——`d_speed` 随向听掉下去，
    #: `d_points` 相对稳定，所以 V 的排序应该跟着向听走。
    print("## 按向听（暗杠，V = d_speed + d_points/1000）\n")
    print("| 向听 | 次数 | d_speed 中位 | d_points 中位 | V 中位 | V>0 的比例 |")
    print("|---|---|---|---|---|---|")
    by_s: dict[int, list[tuple[float, float]]] = {}
    for r in rows:
        if r[0] != "ankan":
            continue
        s = r[1] if r[1] is not None else -1
        by_s.setdefault(s, []).append((r[3], r[4]))
    for s in sorted(by_s):
        sub = by_s[s]
        sp = [x[0] for x in sub]
        pt = [x[1] for x in sub]
        vv = [a + b / 1000.0 for a, b in sub]
        pos = sum(1 for x in vv if x > 0)
        name = "听牌" if s <= 0 else f"{s} 向听"
        print(f"| {name} | {len(sub)} | {_pct(sp, .5):.3f} | {_pct(pt, .5):.0f} "
              f"| {_pct(vv, .5):+.3f} | {pos / len(sub) * 100:.0f}% |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
