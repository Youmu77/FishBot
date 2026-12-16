#!/usr/bin/env python3
"""现役基底上叠交叉项，一组一组对着现役打。

    python tools/tune/cross.py 400
    python tools/tune/cross.py 400 10800 现役+断幺      # 只跑一格

## 为什么反过来

A~E 那套陪练版本测下来其实是同一件事：**别鸣**。三种机制完全不同的改法
（关速度维 / 不许吃 / 抬门槛）都收敛到「每座位局 0.02~0.2 次副露」，顺位打平，
过程指标一律往门清立直靠——立直 45%+、和了 21%+、打点 9000 上下。

那个方向是「把失误关掉」，天花板也就停在「不输」。没测过的是反过来：
**现役当基底，往上叠能涨上限的东西。** 现役是桌上唯一会主动提速的配置
（鸣牌 0.478/座位局），它的低和了率是鸣牌的代价，不是它没本事——换到的是
抓放铳、抢速度，和一条别人根本没有的副露路线。那条路的上限没人量过。

## 叠哪些

| 组 | 叠什么 | 为什么是这一格 |
|---|---|---|
| 断幺 | `StyleConfig(tanyao)` | 打点维度从没在现役上试过（D 是 A 基底） |
| 混一色 | `StyleConfig(honitsu)` | 同上；染手是唯一能主动造高打点的路 |
| 守 | `ScopeConfig(enabled=True)` | 现役的 `defend_penalty` 一直没生效过 |
| 守A | 上一条 + `enter_shanten_above=1, exit_need=99` | 跟 A 同口径，只换基底 |
| 阈值2+断幺 | 阈值 2 + 断幺 | 阈值 2 是唯一方向偏正的单点 |
| 阈值2+混一色 | 阈值 2 + 混一色 | 同上 |

**「守」那两格值得单说。** `ScopeConfig.enabled=False` 时 `level` 恒 0，
`MeldConfig.defend_penalty` 从来没乘进去过——也就是说现役的副露判据**完全
没有防守侧，它不知道自己在守**。打开 scope 不改打牌的危险度评分（那个在
`Weights.safety` 里，一直在算），只做一件事：危险的时候让鸣牌变贵。

那是「场况相关地少鸣」，跟无差别抬阈值不是一回事：抬阈值会把顺风时的鸣牌
也一起砍掉，守只在别人立直/三副露的时候砍。

## 种子

所有组共用同一批种子（默认 10800 起，步长 `run_env.SEED_STRIDE` = 100），牌堆
一样，组间可以直接比。

**步长不能是 1。** riichienv 的牌山按 `seed + 第几个 start_kyoku` 取，相邻种子
会共用大半牌山——实测步长 1 时 45% 的对局是重复的，配对方差被压低，`t` 虚高。
座位按**序号** `i % 2` 分，不按种子（步长 100 之后种子全是偶数）。
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "tools" / "game"))
sys.path.insert(0, str(_HERE))

import concurrent.futures as cf
import math
import os
import statistics
import time
from collections import Counter

import duel
from mjbot.meld import MeldConfig
from mjbot.riichi import RiichiConfig
from mjbot.scope import ScopeConfig
from mjbot.style import StyleConfig

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_OFF_SCOPE = ScopeConfig(enabled=False)
_OFF_STYLE = StyleConfig(enabled=False)

#: 现役：三维判据全开、不守、打牌不设限。所有候选都是它加一样东西。
BASE = (MeldConfig(enabled=True), _OFF_SCOPE, _OFF_STYLE)


def _meld(**kw) -> MeldConfig:
    return MeldConfig(enabled=True, **kw)


CANDIDATES: list[tuple[str, tuple]] = [
    ("现役+断幺", (_meld(), _OFF_SCOPE,
                   StyleConfig(enabled=True, mode="tanyao"))),
    ("现役+混一色", (_meld(), _OFF_SCOPE,
                     StyleConfig(enabled=True, mode="honitsu"))),
    ("现役+守", (_meld(), ScopeConfig(enabled=True), _OFF_STYLE)),
    ("现役+守A", (_meld(),
                  ScopeConfig(enabled=True, enter_shanten_above=1,
                              danger_cap_defend=0.0, step_out=0.0),
                  _OFF_STYLE)),
    ("阈值2+断幺", (_meld(meld_threshold_by_count=(2.0, 2.0, 2.0, 2.0)), _OFF_SCOPE,
                    StyleConfig(enabled=True, mode="tanyao"))),
    ("阈值2+混一色", (_meld(meld_threshold_by_count=(2.0, 2.0, 2.0, 2.0)), _OFF_SCOPE,
                      StyleConfig(enabled=True, mode="honitsu"))),
    # 立直判据：`enabled` 一档就够。**下面原来还有七项（`现役+立直番` /
    # `现役+立直听` / `现役+立直3` / `现役+立直4` / `现役+立直全拦` /
    # `现役+立直听3` / `现役+立直听4`）2026-12-10 删掉了**——它们想关的闸
    # （番数 / 符数 / 加权枚数 / 三档权重）早被 EV 判据接管、字段也从
    # `RiichiConfig` 删了，跑出来和这一项逐位相同，名字却在说有区别。
    ("现役+立直", (_meld(), _OFF_SCOPE, _OFF_STYLE, RiichiConfig(enabled=True))),
]


def work(task: tuple[int, int, int]) -> dict:
    """一格一局。真正的对局交给 `duel.work`——座位轮换、过程指标都在那边。"""
    seed, ci, flip = task
    out = duel.work((seed, flip, CANDIDATES[ci][1], BASE))
    out["ci"] = ci
    return out


def _agg(rows: list[dict], side: str) -> dict:
    """把一侧的计数合并。`duel._side` 已经归好类，这里只管加。"""
    keys = rows[0][side].keys()
    out = {k: sum(r[side][k] for r in rows) for k in keys}
    return out


def _line(name: str, x: dict, k: int, m: float, se: float, t: float) -> str:
    def pct(a: int) -> str:
        return f"{a / k:.1%}" if k else "—"

    def per(a: int) -> str:
        return f"{a / k:.3f}" if k else "—"

    pts = f"{x['win_pts'] / x['wins']:,.0f}" if x["wins"] else "—"
    return (f"| {name} | {m + 2.5:.3f} | {m:+.3f} | {se:.3f} | {t:+.1f} "
            f"| {pct(x['wins'])} | {pts} | {pct(x['deals'])} | {pct(x['riichis'])} "
            f"| {per(x['melds'])} | {pct(x['m1'])} | {pct(x['m2'])} | {pct(x['m3'])} |")


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 400
    base_seed = int(sys.argv[2]) if len(sys.argv) > 2 else 10800
    only = sys.argv[3].split(",") if len(sys.argv) > 3 else None

    picks = [(i, nm) for i, (nm, _) in enumerate(CANDIDATES)
             if only is None or nm in only]
    if not picks:
        raise SystemExit(f"没有配置 {only!r}。可选：{[nm for nm, _ in CANDIDATES]}")

    #: 默认 12 个 worker（2026-12-16 用户定）；`MJ_WORKERS` 可覆盖。
    workers = int(os.environ.get("MJ_WORKERS") or min(12, os.cpu_count() or 1))
    print(f"{len(picks)} 格 × {n} 局，对现役，{workers} 个进程……"
          f"（{time.strftime('%Y-%m-%d %H:%M')} 开始）")

    from run_env import SEED_STRIDE

    jobs = [(base_seed + SEED_STRIDE * i, ci, i % 2)
            for ci, _ in picks for i in range(n)]
    rows: list[dict] = []
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for part in ex.map(work, jobs):
            rows.append(part)

    by_ci: dict[int, list[dict]] = {}
    for r in rows:
        by_ci.setdefault(r["ci"], []).append(r)

    print("\n| 候选 | 平均顺位 | 相对现役 | 标准误 | t | 和了率 | 平均打点 "
          "| 放铳率 | 立直率 | 鸣牌/座局 | 1副露 | 2副露 | 3副露 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for ci, nm in picks:
        rs = by_ci[ci]
        d = [r["x"]["rank"] - 2.5 for r in rs]
        m = statistics.mean(d)
        se = statistics.stdev(d) / math.sqrt(len(d)) if len(d) > 1 else 0.0
        t = m / se if se else 0.0
        sx = _agg(rs, "x")
        k = sx["kyokus"]
        print(_line(nm, sx, k, m, se, t))

    # 现役那一侧：所有格共用的对手，合起来看一遍，好知道这一批种子下现役什么样。
    ally = _agg(rows, "y")
    ky = ally["kyokus"]
    print(_line("（对面）现役", ally, ky, 0.0, 0.0, 0.0).replace("| +0.000 | 0.000 | +0.0 ", "| — | — | — "))

    bad = sum(r["bad"] for r in rows)
    ryukyoku = sum(r["n_ryukyoku"] for r in rows)
    kyoku_all = ally["kyokus"] / 2
    print(f"\n流局率 {ryukyoku / kyoku_all:.1%}　出错 {bad}")
    # 错误种类要露出来：`illegal`（引擎判非法）和 `decide`（判据抛异常）完全是
    # 两件事，只看总数分不出是自己写崩了还是引擎那边。
    kinds = Counter(k for r in rows for k in r.get("errs", []))
    if kinds:
        print(f"  └ {dict(kinds)}")
    print("「相对现役」负 = 这一格比现役好。|t| > 2 才算分得开。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
