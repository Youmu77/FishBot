#!/usr/bin/env python3
"""立直激进度的敏感性扫描：哪个参数真的能推动立直率。

    python tools/check/probe_riichi_sensitivity.py 20

## 为什么做这个

2026-12-09 晚上发现 `gain_riichi` 从 0.5 到 32 跑出来的立直率**精确相同**
（14.6%）。查下来：一场半庄只有 9 次 `should_riichi` 调用，其中一半是
`han=0`（无役必立）直接放行，剩下的判定点全部远离阈值——`gain_riichi` 只能把
`bias` 的**偏离量**（`w−1`）放大，而 `w` 只在 0.601~1.150 之间，放大 64 倍也不够
翻转任何一次。

所以「调立直该怎么调」这个问题，得先知道**哪个参数有作用点**。这个脚本逐项扫。

## 扫哪些

各参数取一个明显偏离的值，跑同一批种子（配对），比立直率。

## 注意

立直率是**小局口径**，20 场约 200 局、~30 次立直，单组标准误约 18%。所以只读
**变化幅度大的**；变化在 ±2pt 以内的一律当「测不出来」，不要拿它下结论。

**口径**：这里的立直率 = 立直次数 / **局数**（四家合计），所以 60% 这种数看着高
——它不是说六成的局有人立直，而是「平均每局 0.6 次立直」。`quad.py` 那张表除的是
**座位局**（局数 × 4），同一个现象在那边显示约 15%。两者差 4 倍，别混着比。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tune"))

import concurrent.futures as cf     # noqa: E402
import statistics                   # noqa: E402
from dataclasses import replace     # noqa: E402

from duel import _cfg               # noqa: E402

BASE = _cfg("all")

#: (标签, `RiichiConfig` 的覆盖, `PlanConfig` 的覆盖)
CASES = [
    ("基线", {}, {}),
    # bar_cost 是 `p*gain >= (1-p)*bar_cost*bias` 的右端，直接线性
    ("bar_cost=200", {"bar_cost": 200.0}, {}),
    ("bar_cost=5000", {"bar_cost": 5000.0}, {}),
    # 关掉和率估法：p 的来源换掉，判据另一侧
    ("use_winrate=False", {"use_winrate": False}, {}),
    #: **待牌加权那一路（`middle_weight` / `honor_weight` / `terminal_weight` /
    #: `tanki_middle_scale`）和 `skip_max_tiles` 这 12 格 2026-12-10 删掉了**——
    #: 那些字段已经从 `RiichiConfig` 删了：三档权重换成和率口径的
    #: `TENPAI_KIND_WEIGHT`（见 `riichi.tile_weight`），`skip_max_tiles` 那道闸
    #: 整个由 EV 判据接管。要扫待牌权重现在得改 `TENPAI_KIND_WEIGHT` 那张表。
    #: **`furiten_penalty = 4.0` 是拍的**：单变量估 3.7、多变量估 2.6，取 4.0 只是
    #: 为了让「8 张振听 < 4 张非振听」严格成立。振听只占 1.38% 的决策点。
    ("furiten_penalty=0.0", {"furiten_penalty": 0.0}, {}),
    ("furiten_penalty=2.6", {"furiten_penalty": 2.6}, {}),
    # 场况那条路（bias 的来源）
    ("gain_riichi=0.1", {}, {"gain_riichi": 0.1}),
    ("gain_riichi=20", {}, {"gain_riichi": 20.0}),
    ("up_widen=0.02", {}, {"up_widen": 0.02}),
    ("up_widen=0.8", {}, {"up_widen": 0.8}),
    ("down_widen=0.02", {}, {"down_widen": 0.02}),
    ("down_widen=0.8", {}, {"down_widen": 0.8}),
]

CFGS: dict[str, tuple] = {}
for label, ri_kw, pl_kw in CASES:
    t = list(BASE)
    if ri_kw:
        t[3] = replace(BASE[3], **ri_kw)
    if pl_kw:
        t[6] = replace(BASE[6], **pl_kw)
    CFGS[label] = tuple(t)


def work(task):
    label, seed = task
    from run_env import play_lineup

    cfg = CFGS[label]
    r = play_lineup(seed, {s: cfg for s in range(4)})
    st = r["seats"]
    return (
        label,
        sum(st[s]["riichis"] for s in range(4)),
        r["n_kyoku"],
        sum(st[s]["wins"] for s in range(4)),
        sum(st[s]["deals"] for s in range(4)),
        sum(st[s]["melds"] for s in range(4)),
        r["scores"],
        r["ranks"],
        sum(1 for v in r["errors"].values() for _ in v) + r["illegal"],
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:]
    only = None
    if "--only" in argv:
        i = argv.index("--only")
        if i + 1 >= len(argv):
            raise SystemExit("--only 后面要跟一个标签子串")
        only = argv[i + 1]
        del argv[i:i + 2]
    n = int(argv[0]) if argv and argv[0].isdigit() else 20
    cases = CASES if only is None else [c for c in CASES if only in c[0]]
    if not cases:
        raise SystemExit(f"没有匹配 {only!r} 的组；可选 {[c[0] for c in CASES]}")
    #: 基线永远一起跑，不然「相对基线」那一列没有参照。
    if not any(c[0] == "基线" for c in cases):
        cases = [CASES[0]] + cases
    seeds = [30000 + 100 * i for i in range(n)]
    jobs = [(label, s) for label, _a, _b in cases for s in seeds]

    acc: dict[str, dict] = {label: dict(ri=0, ky=0, wins=0, deals=0, melds=0,
                                        pts=[], rk=[], bad=0)
                            for label, _a, _b in cases}
    print(f"{len(cases)} 组 × {n} 场 = {len(jobs)} 场，12 进程\n")
    done = 0
    with cf.ProcessPoolExecutor(max_workers=16) as ex:
        for label, ri, ky, w, d, m, scores, ranks, bad in ex.map(work, jobs):
            a = acc[label]
            a["ri"] += ri
            a["ky"] += ky
            a["wins"] += w
            a["deals"] += d
            a["melds"] += m
            a["pts"].append(sum(scores) / 4)
            a["rk"].append(statistics.mean(ranks))
            a["bad"] += bad
            done += 1
            if done % 40 == 0:
                print(f"  {done}/{len(jobs)}", flush=True)

    base_ri = acc["基线"]["ri"] / max(acc["基线"]["ky"], 1)
    print("\n| 组 | 立直率 | 相对基线 | 和了 | 放铳 | 鸣牌 | 平均点数 | 平均顺位 |")
    print("|---|---|---|---|---|---|---|---|")
    for label, _a, _b in cases:
        a = acc[label]
        ky = max(a["ky"], 1)
        ri = a["ri"] / ky
        print(f"| {label} | {ri:.1%} | {100 * (ri - base_ri):+.1f}pt | "
              f"{a['wins'] / ky:.1%} | {a['deals'] / ky:.1%} | "
              f"{a['melds'] / ky:.3f} | {statistics.mean(a['pts']):,.0f} | "
              f"{statistics.mean(a['rk']):.3f} |")

    print(f"\n基线立直率 {base_ri:.1%}，{acc['基线']['ky']} 局、"
          f"{acc['基线']['ri']} 次立直；单组标准误约 "
          f"{100 * (base_ri * (1 - base_ri) / max(acc['基线']['ri'], 1)) ** 0.5:.1f}pt。")
    print("绝对值小于 2pt 的当测不出来；排序也只在差异明显时可信。")
    bad = sum(a["bad"] for a in acc.values())
    print(f"出错 {bad} 次。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
