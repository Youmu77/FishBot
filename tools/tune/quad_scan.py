#!/usr/bin/env python3
"""大范围扫参：N 个配置（4 的倍数）随机分组上桌，每桌 4 场轮转。

    python tools/tune/quad_scan.py --n 1200 --spread \
        "meld_threshold_by_count=2.9:2.9:2.9:2.9" "meld_threshold_by_count=3.1:3.1:3.1:3.1" "meld_threshold_by_count=3.3:3.3:3.3:3.3" \
        "meld_threshold_by_count=3.5:3.5:3.5:3.5" "chanta=3.0" "chanta=3.5" "chanta=4.0" \
        "honitsu=5.0" "honitsu=6.0" "honitsu=7.0" "toitoi=5.0" "toitoi=7.0"

## 它夹在 2v2 和 group 4 之间

| 口径 | 配置数 | 每配置场次 | 配对强度 |
|---|---|---|---|
| 2v2（`duel.py`） | 2 | n | 强（同牌同对手，两席互对） |
| **扫参（这里）** | **N（4 的倍数）** | **4n/N** | 弱（同牌同组，但对手随机） |
| group 4（`quad.py --group 4`） | 固定 4 | n | 强（同牌，四席全轮转） |

`quad.py` 硬要求正好 4 个配置——想一次扫 8~12 组参数就得跑 2~3 轮，而且轮与轮
之间**换种子池**（`seeds.py` 的规定），跨轮不可比。这里把「四个配置一桌」推广成
「**每桌四个、配置池随机抽**」：一次跑完，同一批种子。

代价是配对强度下降：两个配置不一定同桌，所以**不能算两两配对差**，只能看
「顺位 − 2.5」这个单样本量。换来的是**一次扫完十来个配置**。

## 座位为什么还是配平的

每一「周期」把配置池打乱一次，然后按 `4 个一组` 切给 `N/4` 个种子；每个种子内部
跑 4 场循环移位（`group=4` 的老行为），所以**每配置每周期在每个座位各坐一次**。
座位偏差被平均掉，这一条和 `quad.py` 完全一样。

周期之间重新打乱的意义：**对手组成也随机化**。否则「A 组」和「B 组」的差里会混进
「A 组那三家的强度」，而组是固定的。

## 种子

`--spread` 走 `spread_seeds`（`-r` 口径，随机间距），`--seed`/`--step` 走等步长，
`--seedfile` 一行一个。种子数 = `n / 4`（每种子 4 场），所以 `--n` 必须是 4 的倍数；
又因为每周期 `N/4` 个种子，`--n` 还必须是 `N` 的倍数。

## 看什么

每个配置一行：`顺位`（以 2.5 为中心）、`t`（相对 2.5）、`奖励`（四家和为 0，
直接看正负）、`t`；再加和了 / 打点 / 放铳 / 立直 / 鸣牌 / 杠 / 满 1~3。

**另出两张役种表**（`split_open`）：每役每档的达成次数，役名带 `(门清)` /
`(副露)` 后缀；食い下がり的六役（混一色 / 清一色 / 一通 / 三色 / 混全带 /
纯全带）再单独拆一张，带「副露占比」行。役种是**现算的**——`hora` 事件里
riichienv 不写 `yaku`，所以拿事件流重放四家手牌再调 `yaku.score_yaku`
（复用 `lineup_2v2.analyze`，别复制）。**不含宝牌**（宝牌是番不是役）。

**`--yaku-by-group`（2026-12-16 补）**：役种表改成**按配置分组**——每个配置单独
一节（`### [编号] 配置标签`），节内先一行「和了 N 次」作分母，表头固定
`| 役种 | 总数 |`；行按总数降序、同数按役名升序，役名去掉 `(门清)` / `(副露)`
后缀合并；「总数」写成 `总达成次数（其中门清次数）`（全角括号、无空格，门清 0
也写 `N（0）`，例 `399（260）`）。此模式**不打印**旧的门清 / 副露分列役种表与
「食い下がり六役」拆表（信息已并入每组表）；不开时输出与以前逐字一致。

**`--yaku-merged`（2026-12-16 补）**：役种部分**只出两张表**（行为表、按种子
聚合表、配置列表、开头日志等其余输出与默认完全一致）：

1. 「役种达成次数（门清 + 副露，不区分）」：一张宽表，列为配置编号
   `0..N-1` + `合计`（列标题只写编号，不写配置值）；`和了` 行口径同默认模式
   （`acc[idx]["wins"]`）；每个役的计数 = 门清 + 副露合并后的总数，单元格只写
   整数、不带括号、不分门清 / 副露；行按所有配置的合计总数降序、同数按役名
   升序；只列出现过的役（同旧表 `for k in sorted(tot, ...)`）。例（4 配置）：

   | 役 | 0 | 1 | 2 | 3 | 合计 |
   |---|---|---|---|---|---|
   | **和了** | 120 | 118 | 121 | 119 | 478 |
   | 立直 | 97 | 95 | 99 | 96 | 387 |
   | 混一色 | 5 | 4 | 6 | 5 | 20 |

   表前说明行：`每档 {n*4//N} 座位场（≈ {n//N} 场对局的份额）；分母见「和了」一行。`

2. 「食い下がり六役：门清 / 副露拆分」：沿用默认模式那一段的格式
   （`| 役 | 达成 | 列... |`，每役三行：门清 / 副露 / 副露占比），列标题同样
   只写配置编号 `0..N-1`。六役：混一色、清一色、一气通贯、三色同顺、
   混全带幺九、纯全带幺九。

此模式**不打印** `split_open` 分列役种表与按配置分组表；与 `--yaku-by-group`
**互斥**（同时给出报中文错误退出）。开关关闭时输出与以前逐字一致。

**`t` 是单样本口径**：`(顺位 − 2.5) / (种子间标准差 / √种子数)`，不是配对差。
它比 2v2 的配对 `t` 钝，所以**扫参只用来粗排**——把明显好和明显差的挑出来，
入围的再上 2v2 / group 4 精测。

判别力量级：每配置 400 场时配对标准误约 0.03 顺位，即「0.06 以上的差才看得见」。
扫参的参数跨度通常远大于这个（阈值 0.2、权重 1.0 这种），所以够用。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "tune"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

import concurrent.futures as cf
import os
import random
import statistics
from collections import Counter

from duel import _reward          # noqa: E402
from quad import _build           # noqa: E402
from stats import mean_se, t_stat  # noqa: E402  （同目录 stats.py）
from yaku_report import (SASHI, group_lines, label_of,  # noqa: E402  （同目录 yaku_report.py）
                         merged_lines)

SIDE = ("rank", "score", "wins", "deals", "riichis", "melds", "kans", "win_pts")


def work(task):
    seed, seat_cfg = task
    from run_env import play_lineup
    #: 役种统计**复用 `lineup_2v2.analyze`**——全项目只有这一份「把事件流重放成
    #: 手牌、再调 `yaku.score_yaku` 现算」的实现。`hora` 事件里 riichienv 不写
    #: `yaku`，所以自己复制一份的话，两份漂了没有任何东西会报错。
    #: `split_open=True` 让役名带 `(门清)` / `(副露)` 后缀。
    from lineup_2v2 import analyze

    r = play_lineup(seed, {s: c for s, (c, _i) in seat_cfg.items()},
                    keep_log=True)
    yak = analyze(r["mjai_log"], {0, 1, 2, 3}, split_open=True)["seats"]
    out = {}
    for seat, (_c, idx) in seat_cfg.items():
        s = r["seats"][seat]
        row = {k: s[k] for k in SIDE}
        row["reward"] = _reward(s)
        row["kyoku"] = len(s["per_kyoku"])
        for n in (1, 2, 3):
            row[f"m{n}"] = sum(1 for c in s["per_kyoku"] if c >= n)
        row["yaku"] = yak[seat]["yaku"]
        out[seat] = (idx, row)
    return {
        "seed": seed,
        "bad": sum(v["bad"] for v in r["seats"].values()) + r["illegal"],
        "errs": [(seed, s, k, d)
                 for s, lst in r["errors"].items() for k, d in lst],
        "illegal": r["illegal"],
        "seats": out,
    }


def _label(kw) -> str:
    """配置的一行标签。`_build` 走的两个分支返回的东西不一样：档位名那个分支
    返回字符串（`all`），字段覆盖那个分支返回 `{字段: 值}` 的 dict。两种都要能打。
    """
    return label_of(kw)


def _schedule(cfgs, seeds_list, mixer: int):
    """每个种子一桌 4 个配置，每周期把配置池重排一次。

    返回 `[(seed, {座位: (配置, 配置序号)})]`，每种子 4 条（4 场循环移位）。
    """
    n_cfg = len(cfgs)
    per_cycle = n_cfg // 4
    rng = random.Random(mixer)
    jobs = []
    order: list[int] = []
    for s, seed in enumerate(seeds_list):
        if s % per_cycle == 0:
            order = list(range(n_cfg))
            rng.shuffle(order)
        g = order[(s % per_cycle) * 4:(s % per_cycle) * 4 + 4]
        for rot in range(4):
            seat_cfg = {(j + rot) % 4: (cfgs[g[j]][0], g[j]) for j in range(4)}
            jobs.append((seed, seat_cfg))
    return jobs


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    args = sys.argv[1:]
    #: 默认**每次实验随机抽一批**（`seeds.random_seeds`，1,000~999,999 的随机质数
    #: 步长）；`--seed` / `--step` 显式给了才走等步长兜底。
    n, base_seed, step = 1200, 186437, 53
    seed_given = False
    seedfile = ""
    spread = False
    mixer = None
    #: 役种表按配置分组（2026-12-16 补）；默认关，旧输出一字不变。
    yaku_by_group = False
    #: 役种表合并宽表（门清 + 副露），与 `--yaku-by-group` 互斥；默认关。
    yaku_merged = False
    specs: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--n":
            n = int(args[i + 1]); i += 2
        elif a == "--seed":
            base_seed = int(args[i + 1]); seed_given = True; i += 2
        elif a == "--step":
            step = int(args[i + 1]); seed_given = True; i += 2
        elif a == "--seedfile":
            seedfile = args[i + 1]; i += 2
        elif a == "--spread":
            spread = True; i += 1
        elif a == "--mixer":
            mixer = int(args[i + 1]); i += 2
        elif a == "--yaku-by-group":
            yaku_by_group = True; i += 1
        elif a == "--yaku-merged":
            yaku_merged = True; i += 1
        else:
            specs.append(a); i += 1

    if yaku_merged and yaku_by_group:
        raise SystemExit("--yaku-merged 和 --yaku-by-group 互斥，只能选一个")
    n_cfg = len(specs)
    if n_cfg < 4 or n_cfg % 4:
        raise SystemExit(f"配置数要是 4 的倍数，给了 {n_cfg} 个")
    if n % 4 or n % n_cfg:
        raise SystemExit(f"--n {n} 要能被 4 和配置数 {n_cfg} 整除")
    n_seeds = n // 4
    if spread and seedfile:
        raise SystemExit("--spread 和 --seedfile 只能选一个")

    seed_list: list[int]
    seed_note: str
    if spread:
        from seeds import spread_seeds

        seed_list, _master = spread_seeds(n_seeds)
        seed_note = (f"随机间距，master={_master}"
                     f"（`spread_seeds({n_seeds}, master={_master})` 可复现）")
    elif seedfile:
        seed_list = [int(x) for x in Path(seedfile).read_text().split() if x.strip()]
        if len(seed_list) != n_seeds:
            raise SystemExit(f"--seedfile 给了 {len(seed_list)} 个种子，要 {n_seeds} 个")
        seed_note = f"来自 {seedfile}"
    elif seed_given:
        if step <= 25:
            raise SystemExit(f"步长 {step} 不大于 25，样本会相关")
        seed_list = [base_seed + step * i for i in range(n_seeds)]
        seed_note = f"等步长 {base_seed}+{step}k（显式给 --seed/--step）"
    else:
        from seeds import random_seeds

        seed_list, base_seed, step = random_seeds(n_seeds)
        seed_note = (f"等步长 {base_seed}+{step}k（随机质数步长；"
                     f"换一批就是 `random_seeds({n_seeds})`）")

    if mixer is None:
        mixer = random.Random().randrange(2 ** 63)
    cfgs = [(_build(sp)) for sp in specs]
    #: `n` 是**总半庄数**（和 `quad.py` 一个口径），每场 4 个座位，所以每个配置
    #: 的座位场数是 `4n / N`，而它在**每个座位**上各坐 `n / N` 次。
    print(f"扫参，{n_cfg} 个配置 × 每配置 {n * 4 // n_cfg} 场座位 = {n} 半庄"
          f"（{n_seeds} 个种子 × 每种子 4 场）")
    print(f"{seed_note}；分组打乱 mixer={mixer}"
          f"（复现：--mixer {mixer}）\n")
    for k, (_c, kw) in enumerate(cfgs):
        print(f"  [{k}] {kw}")

    jobs = _schedule(cfgs, seed_list, mixer)

    #: 覆盖自检：每配置在每个座位应当出现 `n / n_cfg` 次。
    cover: dict[tuple[int, int], int] = {}
    for _seed, sc in jobs:
        for seat, (_c, idx) in sc.items():
            cover[(idx, seat)] = cover.get((idx, seat), 0) + 1
    want = n // n_cfg
    wrong = {k: v for k, v in cover.items() if v != want}
    if wrong:
        raise SystemExit(f"座位覆盖不均（应为每格 {want} 次）：{wrong}")
    print(f"覆盖自检通过：{len(cover)} 个（配置, 座位）格，每格 {want} 次")

    #: 默认 12 个 worker（2026-12-16 用户定）；`MJ_WORKERS` 可覆盖。只有用户在测试需求里
    #: 明确写「可以开 16 workers」时才用 16（不要用 20）。
    workers = int(os.environ.get("MJ_WORKERS") or min(12, os.cpu_count() or 1))
    rows = []
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        fut = {ex.submit(work, job): job[0] for job in jobs}
        remaining = set(fut)
        done = 0
        while remaining:
            got, remaining = cf.wait(remaining, timeout=120,
                                     return_when="FIRST_COMPLETED")
            for f in got:
                rows.append(f.result())
                done += 1
            if not got:
                pend = sorted(fut[f] for f in remaining)
                print(f"!! 停滞：已完成 {done}/{len(jobs)}，未完成 {len(pend)} 个，"
                      f"前几个 {pend[:8]}", flush=True)
            elif done % 100 == 0 or done == len(jobs):
                print(f"  {done}/{len(jobs)}", flush=True)

    #: 每配置收自己的座位场。
    acc = [dict(rank=[], reward=[], score=0, wins=0, deals=0, riichis=0,
                melds=0, kans=0, kyoku=0, m1=0, m2=0, m3=0, win_pts=0,
                yaku=Counter())
           for _ in cfgs]
    #: 按种子聚合：同一个种子的 4 场是同一副牌山，高度相关，标准误要按种子算。
    per_seed: dict[int, dict[int, dict]] = {}
    bad = sum(r["bad"] for r in rows)
    for r in rows:
        slot = per_seed.setdefault(r["seed"], {})
        for _seat, (idx, row) in r["seats"].items():
            a = acc[idx]
            a["rank"].append(row["rank"])
            a["reward"].append(row["reward"])
            a["score"] += row["score"]
            for k in ("wins", "deals", "riichis", "melds", "kans",
                      "kyoku", "m1", "m2", "m3", "win_pts"):
                a[k] += row[k]
            a["yaku"].update(row["yaku"])
            d = slot.setdefault(idx, {"rank": [], "reward": []})
            d["rank"].append(row["rank"])
            d["reward"].append(row["reward"])

    print("\n| # | 顺位 | t | 奖励 | t | 点数 | 和了 | 打点 | 放铳 | 立直 | 鸣牌 | 杠 | 满1 | 满2 | 满3 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for idx, (_c, kw) in enumerate(cfgs):
        a = acc[idx]
        m, se = mean_se(a["rank"])
        mr, ser = mean_se(a["reward"])
        ky = a["kyoku"] or 1
        print(f"| {idx} | {m:.3f} | {(m - 2.5) / se:+.1f} | {mr:+.2f} | "
              f"{mr / ser:+.1f} | {a['score'] / len(a['rank']):,.0f} | "
              f"{a['wins'] / ky:.1%} | {a['win_pts'] / (a['wins'] or 1):,.0f} | "
              f"{a['deals'] / ky:.1%} | "
              f"{a['riichis'] / ky:.1%} | {a['melds'] / ky:.3f} | "
              f"{a['kans'] / ky:.3f} | "
              f"{a['m1'] / ky:.1%} | {a['m2'] / ky:.1%} | {a['m3'] / ky:.1%} |")

    #: 种子级口径。上面那张表的 `t` 把每个座位场当独立观测，同种子 4 场相关，
    #: `t` 会虚高；这一张每配置每种子只给一个均值，才是能引用显著性口径。
    if len(per_seed) > 1:
        seeds = sorted(per_seed)
        n_s = len(seeds)
        mr = {i: [statistics.mean(per_seed[s][i]["rank"]) for s in seeds
                  if i in per_seed[s]] for i in range(n_cfg)}
        mw = {i: [statistics.mean(per_seed[s][i]["reward"]) for s in seeds
                  if i in per_seed[s]] for i in range(n_cfg)}

        def _t(xs: list[float], base: float) -> float:
            return t_stat(xs, base)

        print(f"\n**按种子聚合**（每配置只统计它出现的种子；种子间标准误）")
        print("\n| # | 顺位均值 | t | 奖励均值 | t | 种子数 |")
        print("|---|---|---|---|---|---|")
        for i in range(n_cfg):
            print(f"| {i} | {statistics.mean(mr[i]):.4f} | "
                  f"{_t(mr[i], 2.5):+.2f} | {statistics.mean(mw[i]):+.3f} | "
                  f"{_t(mw[i], 0.0):+.2f} | {len(mr[i])} |")
        print(f"\n这一张的 |t| > 2 才算分得开。**扫参只用来粗排**：配置之间不同桌、"
              f"对手组成不同，`t` 是单样本口径（相对 2.5），比 2v2 的配对 t 钝；"
              f"入围的再上 2v2 / group 4 精测。出错 {bad} 次。")

    # ── 役种达成次数 ──
    #: `split_open=True` 已经把每个役拆成 `(门清)` / `(副露)` 两条。食い下がり
    #: 的六役靠这个才看得清「副露减番的达成」和「门清达成的达成」各多少次；
    #: 不分的话同一个役名混着两种番数，读不出「做牌倾向」偏在哪一侧。
    labels = [_label(kw) for _c, kw in cfgs]
    if yaku_by_group:
        print()
        for line in group_lines(acc, labels):
            print(line)
        return 0
    if yaku_merged:
        print()
        for line in merged_lines(acc, n):
            print(line)
        return 0
    tot = Counter()
    for idx in range(n_cfg):
        tot.update(acc[idx]["yaku"])
    print("\n## 役种达成次数（`split_open`，门清 / 副露分开）")
    print(f"\n每档 {n * 4 // n_cfg} 座位场（≈ {n // n_cfg} 场对局的份额）；"
          f"分母见「和了」一行。")
    print("\n| 役 | " + " | ".join(labels) + " | 合计 |")
    print("|---|" + "---|" * len(labels) + "---|")
    print("| **和了** | " + " | ".join(str(a["wins"]) for a in acc)
          + f" | {sum(a['wins'] for a in acc)} |")
    for k in sorted(tot, key=lambda x: (-tot[x], x)):
        print(f"| {k} | " + " | ".join(str(a["yaku"].get(k, 0)) for a in acc)
              + f" | {tot[k]} |")

    # ── 食い下がり六役 ──
    #: 六役名单在 `yaku_report.SASHI`（`yaku.score_yaku` 的写法，不是
    #: `potential.py` 的短名）；默认表与 `--yaku-merged` 的拆分表共用。
    print("\n### 食い下がり六役：门清 / 副露拆分")
    print("\n| 役 | 达成 | " + " | ".join(labels) + " |")
    print("|---|---|" + "---|" * len(labels))
    for name in SASHI:
        for tag in ("门清", "副露"):
            key = f"{name}({tag})"
            print(f"| {name} | {tag} | "
                  + " | ".join(str(a["yaku"].get(key, 0)) for a in acc) + " |")
        share = []
        for a in acc:
            mo = a["yaku"].get(f"{name}(门清)", 0)
            op = a["yaku"].get(f"{name}(副露)", 0)
            share.append(f"{op / (mo + op):.0%}" if mo + op else "-")
        print(f"| {name} | 副露占比 | " + " | ".join(share) + " |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
