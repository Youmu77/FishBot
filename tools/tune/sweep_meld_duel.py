#!/usr/bin/env python3
"""副露参数的交叉扫参：每个组合和「现役默认」2v2 对打。

    python tools/tune/sweep_meld_duel.py --n 200 \
        --grid "chi_penalty=0.5,0.9" \
        --grid "speed_weight=1.0,1.2"

## 为什么用自对抗，不用打 SimpleAgent

`simple.py` 是 1 个 bot + 3 个简易 agent。那三个不会读牌、不会因为怕你立直
而收敛，副露的收益和代价都被扭曲（实测 `off` 档立直 28.6%、鸣牌 0.31，
`all` 档立直 14.5%、鸣牌 0.87 —— 差距一大半来自对手不会反抗）。

这里两两对打：X 坐两个座位、Y 坐两个座位、**同一副牌**，一侧占 1+2 另一侧就
只能 3+4，所以配对差是干净的。

## 半庄数怎么选

60 半庄的顺位配对差标准误约 0.085（实测 all vs all 的 t 在 0.6 上下）。
200 半庄压到约 0.047，能分辨 0.09 的差；400 半庄 0.033。每组 200 半庄约
80 秒，所以 9 组十分钟、36 组五十分钟。

**别用 60 以下**：种子步长是 `run_env.SEED_STRIDE`，场次太少时 X 侧可能
一次都不在一号位。

## 看哪个数

* 顺位配对差：**负 = 变体比默认好**（X 是变体）；
* 奖励配对差：**正 = 变体比默认好**（间距 50/40/30，比顺位灵敏）；
* `t`：|t| > 2 才算分得开。**同配置对打时顺位 t 会到 ±0.6**，所以单个
  |t| 在 1.5 以内都不能当结论。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "tune"))

import itertools                      # noqa: E402
import math                           # noqa: E402
import os                             # noqa: E402
import statistics                     # noqa: E402
from dataclasses import replace       # noqa: E402

from duel import _cfg, work           # noqa: E402


def _parse(grid: list[str]) -> tuple[list[str], list[list]]:
    """`["a=1,2", "b=0.5,0.9"]` → 字段名列表 + 每种字段的取值列表。"""
    from mjbot.meld import MeldConfig

    default = MeldConfig()
    names, values = [], []
    for item in grid:
        if "=" not in item:
            raise SystemExit(f"网格项要写成 字段=值1,值2：{item!r}")
        name, raw = item.split("=", 1)
        name = name.strip()
        if not hasattr(default, name):
            raise SystemExit(f"MeldConfig 没有字段 {name!r}")
        cur = getattr(default, name)
        cast = float if isinstance(cur, float) else (
            int if isinstance(cur, int) else str)
        vals = []
        for v in raw.split(","):
            v = v.strip()
            if not v:
                continue
            vals.append(int(float(v)) if cast is int else cast(v))
        names.append(name)
        values.append(vals)
    return names, values


def _variant(kwargs: dict):
    """现役默认的配置元组，只把 MeldConfig 里指定的字段换掉。"""
    base = _cfg("all")
    return (replace(base[0], **kwargs),) + tuple(base[1:])


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    args = sys.argv[1:]
    n = 200
    base_seed = 10800
    grids: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--n":
            n = int(args[i + 1])
            i += 2
        elif a == "--seed":
            base_seed = int(args[i + 1])
            i += 2
        elif a == "--grid":
            grids.append(args[i + 1])
            i += 2
        else:
            raise SystemExit(f"不认识的参数 {a!r}")
    if not grids:
        raise SystemExit("至少给一个 --grid")

    names, values = _parse(grids)
    combos = list(itertools.product(*values))
    print(f"网格 {' × '.join(f'{k}{v}' for k, v in zip(names, values))}"
          f" = {len(combos)} 组 × {n} 半庄，种子 {base_seed}+{100}k\n")

    from run_env import SEED_STRIDE

    default = _cfg("all")
    #: 默认 12 个 worker（2026-12-16 用户定）；`MJ_WORKERS` 可覆盖。
    workers = int(os.environ.get("MJ_WORKERS") or min(12, os.cpu_count() or 1))
    results = []
    import concurrent.futures as cf

    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for idx, combo in enumerate(combos, 1):
            kwargs = dict(zip(names, combo))
            x = _variant(kwargs)
            jobs = [(base_seed + SEED_STRIDE * k, k % 2, x, default)
                    for k in range(n)]
            rows = list(ex.map(work, jobs))
            bad = sum(r["bad"] for r in rows)

            d = [r["x"]["rank"] - 2.5 for r in rows]
            m = statistics.mean(d)
            se = statistics.stdev(d) / math.sqrt(n) if n > 1 else 0.0
            dr = [r["x"]["reward"] - r["y"]["reward"] for r in rows]
            mr = statistics.mean(dr)
            ser = statistics.stdev(dr) / math.sqrt(n) if n > 1 else 0.0

            def side(key, denom):
                return sum(r["x"][key] for r in rows) / denom

            kx = sum(r["x"]["kyokus"] for r in rows) or 1
            results.append({
                "combo": kwargs,
                "m": m, "se": se, "t": m / se if se else 0.0,
                "mr": mr, "ser": ser, "tr": mr / ser if ser else 0.0,
                "melds": side("melds", kx),
                "m1": side("m1", kx), "m2": side("m2", kx), "m3": side("m3", kx),
                "wins": side("wins", kx), "deals": side("deals", kx),
                "riichis": side("riichis", kx),
                "win_pts": side("win_pts", sum(r["x"]["wins"] for r in rows) or 1),
                "bad": bad,
            })
            print(f"  [{idx}/{len(combos)}] {kwargs} → "
                  f"顺位{m:+.3f} t{m / se if se else 0:+.1f}　"
                  f"奖励{mr:+.2f} t{mr / ser if ser else 0:+.1f}")

    hdr = "| " + " | ".join(names) + " | 顺位差 | t | 奖励差 | t | 鸣牌局均 | 满1 | 满2 | 满3 | 和了 | 放铳 | 立直 |"
    print("\n" + hdr)
    print("|" + "---|" * (len(names) + 12))
    for r in sorted(results, key=lambda r: -r["mr"]):
        cells = [str(r["combo"][k]) for k in names]
        print("| " + " | ".join(cells) +
              f" | {r['m']:+.3f} | {r['t']:+.1f} | {r['mr']:+.2f} | {r['tr']:+.1f}"
              f" | {r['melds']:.3f} | {r['m1']:.1%} | {r['m2']:.1%} | {r['m3']:.1%}"
              f" | {r['wins']:.1%} | {r['deals']:.1%} | {r['riichis']:.1%} |")
    print("\n顺位差负 = 该组比默认好；奖励差正 = 该组比默认好（两者方向相反）。"
          f" 出错 {sum(r['bad'] for r in results)} 次。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
