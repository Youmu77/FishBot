#!/usr/bin/env python3
"""四个配置一桌，**按座位轮转**，每个配置在每个位置各坐一遍。

    python tools/tune/quad.py --n 400 --seed 186437 --step 53 \
        tenkei_bonus=1.8,meld_threshold_by_count=3.3:3.3:3.3:3.3 \
        tenkei_bonus=1.6,meld_threshold_by_count=3.3:3.3:3.3:3.3 \
        tenkei_bonus=1.8,meld_threshold_by_count=3.6:3.6:3.6:3.6 \
        tenkei_bonus=1.6,meld_threshold_by_count=3.6:3.6:3.6:3.6

## 为什么不两两对打

`duel.py` 是 X/Y 各两席，4 个配置要比完得跑 6 组。这里一桌放 4 个配置、
每场轮转一次座位，**4 场就是一个完整轮转**（每个配置在每个座位各一次），
400 半庄 = 每个配置 × 每个座位各 100 次。座位偏差被彻底平均掉，而且
四个配置的相对强弱是一次跑出来的——同一批种子，不存在「对手组成不同」。

## 种子

**默认每次实验随机抽一批**（2026-12-11 改）：`seeds.random_seeds`，等步长、
步长是 1,000~999,999 的**随机质数**，base 也随机。理由见 `seeds.py` 的两节
（「不同实验组要换种子池」+「等步长的步长必须是质数」）。

`--seed 186437 --step 53` 显式给了就走老的等步长（**步长必须大于 25**，见
`seeds.py`：连续种子会让前后两半样本差 0.3 个顺位）。历史实验全是那个池。

**`--seedfile <path>`：一行一个种子**（2026-12-10 补）。给「从既有种子池里随机
抽一批」用——等步长表达不了随机抽样。文件里的种子数必须等于 `--n / --group`。

**`--group N`：N 场共用一个种子**（2026-12-09 19:40 补）。默认 1 = 每场一个新种子。
设成 4 就是「同一个种子跑 4 场、四个配置各坐一次每个座位」——**配对强度比默认的
「相邻 4 个种子轮转」更高**：四场的牌山一模一样，差别只有「哪家拿哪副手牌」，
所以配置之间的差不会被「牌运不同」污染。用户 19:38 那次明确要的是这个口径。

**`--spread`：随机间距种子**（2026-12-10 15:40 补，`-r` 口径）。默认的
`--seed`/`--step` 是**等步长**（系统抽样）：所有样本共享一个周期，如果种子空间
有结构会系统性地只采到某些区域，而且偏差不随样本量稀释。`--spread` 让每两个
种子之间的距离自己也是随机的，只保证 ≥ 26（牌山区间不重叠的硬下限）。开销一样。
**日志里会打 `master=`，那是复现的唯一依据**；实验标签记得带 `-r` 后缀。

**`--group 24` 用 4! 全排列**（2026-12-09 21:00 补）。`group=4` 只是循环移位，
全排列还会把「A 和 B 对调」这类分配也打一遍——一个种子 24 场，每个配置在每个
座位各 6 次，相对位置也配平。用户 20:47 要的就是这个口径（500 种子 × 24 场）。

`--n` 要能被 `--group` 整除；种子序号是 `base + step × (t // group)`，
所以 600 半庄 + `--group 4` = 150 个种子 × 4 场，12,000 半庄 + `--group 24`
= 500 个种子 × 24 场。构造完会自检「每格（配置, 座位）出现次数是否相等」。

**`--interaction`：按 2×2 布局拆主效应与交互项**（2026-12-11 补）。四个配置
按「第 1 个因素的两档 × 第 2 个因素的两档」排成 `0=(a低,b低) 1=(a低,b高)
2=(a高,b低) 3=(a高,b高)`，跑完额外打一张表：两个主效应（各自把另一因素两档
合并）和交互项 `(3−1)−(2−0)`。全是**种子级配对**，同一套 `per_seed` 数据，
和下面那两张表口径一致。不加这个开关时输出一字不变。

要判「A 抬高了，B 的坏处是不是被抵消」，看的就是交互项；只看两两对比会漏。

**`--speed-range` / `--yaku`（2026-12-15 补）**：`--speed-range lo:hi,lo:hi,lo:hi,lo:hi`
按配置给 `meld.speed_weight` 的随机区间（`-` = 该配置不随机）。每场抽一个
`u ~ U(0,1)`，同一场四席共用同一个分位，`speed_weight = round(lo + (hi−lo) × u, 3)`；
这样两档区间是**分位配对**的（同一副牌、同一分位，只差区间本身），不是独立抽签。
`--yaku` 时 `work` 额外调 `lineup_2v2.analyze` 现算四席役种（`split_open`），跑完
按配置打「役种达成次数」与食い下がり六役表（口径同 `quad_scan`）。

**`--yaku-by-group`（2026-12-16 补）**：隐含 `--yaku`（要统计才有役种数）。役种表改成
**按配置分组**——每个配置单独一节（`### [编号] 配置标签`），节内先一行「和了 N 次」
作分母，表头固定 `| 役种 | 总数 |`；行按总数降序、同数按役名升序，役名去掉
`(门清)` / `(副露)` 后缀合并；「总数」写成 `总达成次数（其中门清次数）`（全角括号、
无空格，门清 0 也写 `N（0）`，例 `399（260）`）。此模式**不打印**旧的 `split_open`
分列役种表与「食い下がり六役」拆表（信息已并入每组表）；不开时输出与以前逐字一致。

**`--yaku-merged-pct`（2026-12-17 补）**：隐含 `--yaku`（要统计才有役种数）。
只输出一张「门清 + 副露，不区分」的役种合并百分比表（`yaku_report.merged_pct_lines`）：
单元格 = 该配置该役合并达成次数 ÷ 该配置和了次数 wins × 100%（3 位小数），
`合计` 列按所有配置次数合计 ÷ 所有配置 wins 合计池化；`wins=0` 记 `—`，计数 0 记
`0.000%`。不输出门清 / 副露拆分表与「食い下がり六役」拆分表，役名不带后缀。
与 `--yaku` / `--yaku-by-group` 互斥（中文 `SystemExit`）；与 `--turns` 可同开。
不开时旧输出不变。

**`--behaviour`（2026-12-15 补）**：副露 / 对局行为画像。全桌四格合并的「每局副露
≥1/≥2/≥3」（= 主表 `满1/满2/满3`；只数 pon/chi/daiminkan，不含暗杠/加杠）、每局鸣牌 /
立直、和了 / 放铳局占比；并按种子级配对给这些指标的 a / b 主效应、交互项与两两差。
主表的比例是座位场口径，判「降低役种总权重是否减少三副露倾向」要看这里的配对 t。

**`--turns`（2026-12-17 补）**：巡目探针。worker 内用
`probe_turn.scan_events_by_seat` 解析 `mjai_log`（不把整份日志带回主进程），再按
`seat_cfg` 把每座样本归到该座配置。主进程单独打一节：按配置统计全部立直 / 和牌
（立直+副露+门清合计）事件的样本数与均值（「全部事件样本」表两列为
「平均立直巡目」「平均和牌巡目」），并做种子级两两配对差 `j − i`（先对
「该种子、该配置」的 4 场事件求均值再相减；两档该种子都有样本才计入，缺失跳过）。
口径同 `probe_turn.py`：巡目 = 该家本局 `tsumo` 次数（自摸含本次、荣和取上次摸牌）。
与 `--behaviour` 独立、可同开；`|t| > 2` 才分得开，这是行为画像，不替代战绩判据。

**`--full-metrics`（2026-12-17 补）**：一次打全画像指标：隐含 `--yaku` /
`--turns` / `--behaviour` 的数据收集，并保留原有 `--behaviour` 与 `--turns`
两节；役种部分改由 `quad_extra.py` 出三块新表（**替代**旧 `--yaku` 大表与旧
「食い下がり六役」拆表，不重复；非六役只保留门清 + 副露合并的次数/率，
不再输出逐役门清/副露分列次数）：

1. 全役种达成率：门清 + 副露合并，`次数 ÷ wins × 100%`，含 `3 − 0` 百分点差
   与种子级配对 `t`（同一（种子, 配置）跨场先合并成 `该役次数 ÷ wins` 一个
   比例再配对；`wins=0` 的种子跳过）；
2. 食い下がり六役（`yaku_report.SASHI`）门清 / 副露次数、副露占比，含
   `3 − 0` 占比差与种子级配对 `t`（分母 = 门清 + 副露，为 0 的种子跳过）；
3. 立直巡目 / 和牌巡目按 `probe_turn.BUCKETS` 六档分布（计数、百分比、样本、
   均值），和牌另按 立直 / 副露 / 门清 拆分。

与 `--yaku` / `--yaku-by-group` / `--yaku-merged-pct` 互斥（中文 `SystemExit`）；
可与 `--behaviour` / `--turns` 同开（冗余、无害）。只作画像，不替代战绩主判。
不加此开关时输出逐字不变。

**主表「打点」列（2026-12-17 补）**：口径同 `quad_scan.py`。`win_pts` 是
`run_env._seat_stats` 的 `hora.deltas[seat]` 净收入之和（每配置 `acc[idx]["win_pts"]`
累加），主表打印 `win_pts / (wins or 1)`（`wins=0` 时为 `0`）。加在「和了」之后、
「放铳」之前；种子聚合表与 `--behaviour` 表不变。

## 看什么

四个座位都在自己手里，所以：

* **顺位均值**：恒以 2.5 为中心（一桌顺位和恒为 10），`顺位 − 2.5` 直接可比；
* **平均奖励**：`顺位分[65,15,-25,-55] + (点数/1000 − 25)`，四个座位之和恒为 0，
  所以直接看正负；
* `t` 用「每半庄一个观测」算，**|t| > 2 才算分得开**。

小局口径的和了率 / 放铳率 / 立直率 / 副露率不能拿来判显著（同一半庄内高度相关），
只当画像看。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "tune"))
#: `--spread` 要 `seeds.spread_seeds`，它在 `tools/check` 里。
sys.path.insert(0, str(ROOT / "tools" / "check"))

import os                         # noqa: E402
import statistics                 # noqa: E402
import random                     # noqa: E402
from collections import Counter   # noqa: E402
from dataclasses import replace   # noqa: E402

import knobs                      # noqa: E402  （tools/game，上面已在 path 里）
from duel import CONFIGS, _cfg, _reward, _TIER_LAYERS, _YAKU_TIERS    # noqa: E402
from stats import mean_se, t_pair, t_stat   # noqa: E402  （同目录 stats.py）
from yaku_report import (group_lines, label_of,  # noqa: E402  （同目录 yaku_report.py）
                         merged_pct_lines)

SIDE = ("rank", "score", "wins", "deals", "riichis", "melds", "kans", "win_pts")


def _build(spec: str):
    """`tenkei_bonus=1.8,meld_threshold_by_count=3.3:3.3:3.3:3.3` → 现役默认 + 这两处覆盖。

    **也可以直接给档位名**（2026-12-14 补）：`all` / `meld-only`
    （`duel._TIER_LAYERS`）、`yaku-grad` / `yaku-old`（`duel._YAKU_TIERS`）
    以及 `CONFIGS` 里的名字都认，整份取、不叠覆盖。回归冒烟是四席全 `all`：
    `quad.py --n 40 all all all all`；比强弱才用四档同台，例如
    `quad.py --n 400 --group 4 all meld-only yaku-grad yaku-old`。

    元组字段用冒号分隔：`kan_draw_by_shanten=1.5:0.5:0.12:0.04:0.05`。

    **字段名归位走 `knobs`（2026-12-10 23:3x）。** 原来这里是 `if/elif` 链，只认
    `PlanConfig` / `RiichiConfig` / `PotentialConfig` / `Weights` / `WinRateConfig`
    五个，其余兜底塞 `MeldConfig`。`simple.py --set` 那边另有一份，两份不同步过：
    0.9.139 给这边加了 `winrate_names`，那边忘了。现在共用 `tools/game/knobs.py`，
    `ScopeConfig` / `StyleConfig` / `ValueConfig` 也随之有了出口——之前这三类
    40 个字段只有 `MJ_*` 环境变量，扫不了参。

    代价是**重名字段要写前缀**：`enabled` 在 7 个配置类里都有，裸写会报歧义，
    得写 `meld.enabled=false` / `plan.enabled=false`。裸写不再静默改 `MeldConfig`。

    **基座是 `all`**（2026-12-11 起）：它自己就含 planner 和 value depth 1，四个
    gain 都乘在真实的场况上。`all+plan` 别名已删（见 `duel._TIER_LAYERS`）。
    """
    #: 档位名直接整份取（2026-12-14 补）：冒烟要四档同台，写 `all` / `off` 比写
    #: 一串 `enabled=false` 干净，也和 `duel.py` / `baseline.py` 的档名一致。
    if (spec in _TIER_LAYERS or spec in _YAKU_TIERS
            or any(spec == n for n, _c in CONFIGS)):
        return _cfg(spec), spec
    base = _cfg("all")
    tup = list(base)
    parsed, raw = knobs.parse(spec)
    reg = knobs.registry()
    for key, kw in parsed.items():
        i = knobs.slot(key)
        #: 基座现在给满 9 格里的 8 个：`value` 是 2026-12-11 补的
        #: （`duel._TIER_LAYERS` 第 6 位）。`potential` 和 `weights` 仍是 `None`——
        #: `potential` 的 `None` 是「跳过」，`weights` 的 `None` 是 `rule.reset()`。
        #: 那两个要扫参就现造一份再 `replace`（`replace(None, ...)` 会炸，下面那句
        #: `tup[i] if tup[i] is not None else reg[key]()` 干的就是这个）。
        while len(tup) <= i:
            tup.append(None)
        cur = tup[i] if tup[i] is not None else reg[key]()
        tup[i] = replace(cur, **kw)
    return tuple(tup), raw


def avg_win_pts(win_pts, wins) -> float:
    """主表「打点」列：`win_pts / (wins or 1)`，口径同 `quad_scan.py`。

    `wins=0` 时走 `or 1`，不得除零（真实数据此时 `win_pts=0`）。
    """
    return win_pts / (wins or 1)


TURN_KINDS = ("reach", "hora")


def aggregate_turn_probe(rows, labels) -> dict:
    """汇总 `--turns` 巡目探针（纯函数，不依赖对局）。

    `rows` 同主进程收到的 worker 返回：
    `{"seed": int, "seats": {seat: (cfg_idx, row)}, ...}`，其中
    `row["turns"]` 形如 `{"reach": [...], "hora": {"立直": [...], "副露": [...],
    "门清": [...]}}`（即 `probe_turn.scan_events_by_seat` 的单个座位结果）。
    `labels` 是配置标签列表，长度 = 配置数。

    返回 `{"labels", "n_seeds", "per_cfg", "pairs"}`：

    * `per_cfg[i]["reach"|"hora"]` = `{"n": 事件样本数, "mean": 全部事件样本均值或 None}`；
      `hora` 是立直 + 副露 + 门清合计。
    * `pairs` 每个 `i < j` 一项，`reach` / `hora` 各自
      `{"n_seeds", "mean_diff", "t"}`：先对每个（种子, 配置）在该种子全部场次内的
      事件求均值，再在同一种子内做 `j − i`；只有两档该种子都有样本才计入，
      缺失种子跳过（不按 0）。`t = stats.t_stat(d, 0.0)`，配对种子 < 2 时为 0.0。
    """
    labels = [str(x) for x in labels]
    n_cfg = len(labels)
    events = {"reach": [[] for _ in range(n_cfg)],
              "hora": [[] for _ in range(n_cfg)]}
    per_seed: dict[int, dict[int, dict[str, list[int]]]] = {}
    for r in rows:
        slot = per_seed.setdefault(r.get("seed"), {})
        for _seat, (idx, row) in (r.get("seats") or {}).items():
            if not 0 <= idx < n_cfg:
                continue
            t = row.get("turns") or {}
            h = t.get("hora") or {}
            reach = list(t.get("reach") or [])
            hora = (list(h.get("立直") or []) + list(h.get("副露") or [])
                    + list(h.get("门清") or []))
            events["reach"][idx].extend(reach)
            events["hora"][idx].extend(hora)
            d = slot.setdefault(idx, {"reach": [], "hora": []})
            d["reach"].extend(reach)
            d["hora"].extend(hora)

    def _stats(xs: list[int]) -> dict:
        return {"n": len(xs), "mean": statistics.mean(xs) if xs else None}

    per_cfg = [
        {"idx": idx, "label": label,
         "reach": _stats(events["reach"][idx]),
         "hora": _stats(events["hora"][idx])}
        for idx, label in enumerate(labels)
    ]

    seeds = sorted(per_seed)
    pairs = []
    for i in range(n_cfg):
        for j in range(i + 1, n_cfg):
            item = {"i": i, "j": j, "label_i": labels[i], "label_j": labels[j]}
            for kind in TURN_KINDS:
                d: list[float] = []
                for s in seeds:
                    a = per_seed[s].get(i, {}).get(kind) or []
                    b = per_seed[s].get(j, {}).get(kind) or []
                    if a and b:
                        d.append(statistics.mean(b) - statistics.mean(a))
                item[kind] = {"n_seeds": len(d),
                              "mean_diff": statistics.mean(d) if d else None,
                              "t": t_stat(d, 0.0)}
            pairs.append(item)
    return {"labels": labels, "n_seeds": len(seeds), "per_cfg": per_cfg,
            "pairs": pairs}


def render_turn_probe(result: dict) -> list[str]:
    """把 `aggregate_turn_probe` 的结果排成输出行（纯函数，便于单测）。"""
    lines = [
        "## 巡目探针（--turns；口径同 probe_turn.py：该家本局摸牌次数）",
        "",
        "口径：巡目 = 该家本局 `tsumo` 次数；立直取 `reach` 宣言事件"
        "（`reach_accepted` 前也计）；和牌按和牌者本局是否宣过立直 / 有 "
        "`chi`/`pon`/`minkan` / 其余门清归类（`ankan` 不算破门清），"
        "`start_kyoku` 重置，`tsumo=0` 不计。和牌平均巡目取全部和牌"
        "（立直+副露+门清合计）；自摸含本次，荣和取上次摸牌。",
        "",
        f"### 全部事件样本（{result['n_seeds']} 个种子；均值按全部事件样本，仅作画像）",
        "",
        "| # | 配置 | 立直样本 | 平均立直巡目 | 和牌样本 | 平均和牌巡目 |",
        "|---|---|---|---|---|---|",
    ]
    for c in result["per_cfg"]:
        reach, hora = c["reach"], c["hora"]
        rm = f"{reach['mean']:.2f}" if reach["mean"] is not None else "—"
        hm = f"{hora['mean']:.2f}" if hora["mean"] is not None else "—"
        label = c["label"].replace("|", "\\|")
        lines.append(f"| {c['idx']} | {label} | {reach['n']:,} | {rm} | "
                     f"{hora['n']:,} | {hm} |")
    lines += [
        "",
        "### 种子级两两配对差（j − i；先同种子同配置跨场求均值，再配对；"
        "t 基于种子级均值，不把事件当独立观测）",
        "",
        "| 对比 | 立直差 (j−i) | t | 配对种子 | 和牌差 (j−i) | t | 配对种子 |",
        "|---|---|---|---|---|---|---|",
    ]
    for p in result["pairs"]:
        cells = []
        for kind in TURN_KINDS:
            d = p[kind]
            if d["mean_diff"] is None:
                cells += ["—", "—", str(d["n_seeds"])]
            else:
                cells += [f"{d['mean_diff']:+.3f}", f"{d['t']:+.2f}",
                          str(d["n_seeds"])]
        lines.append(f"| {p['j']} − {p['i']} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "说明：配对差只在两档该种子都有样本时计入，缺失种子跳过（不按 0）；"
        "配对种子 < 2 时 `t_stat` 的保护记为 0.00。`|t| > 2` 才分得开；"
        "这是行为画像，不替代战绩判据。",
    ]
    return lines


def work(task):
    seed, seat_cfg = task[0], task[1]
    #: `--yaku` 的标记是 task 的第 3 项（旧的两元组也认，默认不算役种）。
    want_yaku = bool(task[2]) if len(task) > 2 else False
    #: `--turns` 的巡目标记是 task 的第 4 项（旧的 2/3 元组默认不算巡目）。
    want_turns = bool(task[3]) if len(task) > 3 else False
    from run_env import play_lineup

    r = play_lineup(seed, {s: c for s, (c, _i) in seat_cfg.items()},
                    keep_log=want_yaku or want_turns)
    turns_by_seat = None
    if want_turns:
        from probe_turn import scan_events_by_seat
        turns_by_seat = scan_events_by_seat(r.get("mjai_log") or [])
    yak = None
    if want_yaku:
        from lineup_2v2 import analyze
        yak = analyze(r["mjai_log"], {0, 1, 2, 3}, split_open=True)["seats"]
    out = {}
    for seat, (_c, idx) in seat_cfg.items():
        s = r["seats"][seat]
        row = {k: s[k] for k in SIDE}
        row["reward"] = _reward(s)
        row["kyoku"] = len(s["per_kyoku"])
        for n in (1, 2, 3):
            row[f"m{n}"] = sum(1 for c in s["per_kyoku"] if c >= n)
        row["bad"] = s.get("bad", 0)
        if turns_by_seat is not None:
            #: 每座位只带该座样本（按 seat_cfg 归到配置 idx 由 out[seat] 带出），
            #: 不把整份 `mjai_log` 返回主进程。
            row["turns"] = turns_by_seat[seat]
        if yak is not None:
            row["yaku"] = yak[seat]["yaku"]
        out[seat] = (idx, row)
    return {
        "seed": seed,
        "bad": sum(v["bad"] for v in r["seats"].values()) + r["illegal"],
        #: 详情也带出来（2026-12-09 18:20）。上一批 8000 座位场报了「出错 1 次」，
        #: 但 `bad` 只有一个计数，查不出是哪个种子、哪一类——`errors` 里其实有
        #: `hand` / `red` / `decide` 四种，各有各的处置，不能只留一个数字。
        "errs": [(seed, s, k, d)
                 for s, lst in r["errors"].items() for k, d in lst],
        "illegal": r["illegal"],
        "seats": out,
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    args = sys.argv[1:]
    #: 默认**每次实验随机抽一批**（`seeds.random_seeds`，1,000~999,999 的随机质数
    #: 步长）；`--seed` / `--step` 显式给了才走 `186437 + 53k` 那套等步长兜底。
    n, base_seed, step = 400, 186437, 53
    seed_given = False
    log_path = ""
    err_path = ""
    stall = 60
    group = 1
    seedfile = ""
    spread = False
    #: 2×2 布局：额外打主效应 + 交互项（见 docstring）。默认关，输出与以前一致。
    interaction = False
    speed_range_arg = ""
    yaku_stats = False
    #: 役种表按配置分组（2026-12-16 补）；隐含 `--yaku`。默认关，旧输出一字不变。
    yaku_by_group = False
    #: 役种合并百分比表（2026-12-17 补）；隐含 `--yaku`。与 `--yaku` /
    #: `--yaku-by-group` 互斥；默认关，旧输出不变。
    yaku_merged_pct = False
    #: 显式给了 `--yaku`（`--yaku-by-group` 隐含的不算），供互斥检查。
    yaku_explicit = False
    behaviour = False
    #: 巡目探针（2026-12-17 补）；默认关，旧输出不变。
    turns_stats = False
    #: 全指标报告（2026-12-17 补）：隐含 `--yaku` / `--turns` / `--behaviour`
    #: 的收集与原有 section；役种部分由 `quad_extra` 三块新表替代旧 `--yaku`
    #: 大表。与 `--yaku` / `--yaku-by-group` / `--yaku-merged-pct` 互斥。
    full_metrics = False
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
            #: 一行一个种子。给「从既有种子池里随机抽一批」用——等步长表达不了
            #: 随机抽样，见 `--seed` / `--step` 那套的局限。
            seedfile = args[i + 1]; i += 2
        elif a == "--log":
            log_path = args[i + 1]; i += 2
        elif a == "--errfile":
            err_path = args[i + 1]; i += 2
        elif a == "--stall":
            stall = int(args[i + 1]); i += 2
        elif a == "--group":
            group = int(args[i + 1]); i += 2
        elif a == "--spread":
            #: 随机间距种子（`-r` 口径）。和 `--seed` / `--step` / `--seedfile`
            #: 三选一：等步长是**系统抽样**，如果种子空间有结构会系统性地只采到
            #: 某些区域，随机间距没这个隐患。见 `seeds.spread_seeds`。
            spread = True; i += 1
        elif a == "--interaction":
            #: 2×2 布局：`0=(低,低) 1=(低,高) 2=(高,低) 3=(高,高)`。
            interaction = True; i += 1
        elif a == "--speed-range":
            speed_range_arg = args[i + 1]; i += 2
        elif a == "--yaku":
            yaku_stats = True
            yaku_explicit = True; i += 1
        elif a == "--yaku-by-group":
            yaku_stats = True
            yaku_by_group = True; i += 1
        elif a == "--yaku-merged-pct":
            yaku_stats = True
            yaku_merged_pct = True; i += 1
        elif a == "--behaviour":
            behaviour = True; i += 1
        elif a == "--turns":
            turns_stats = True; i += 1
        elif a == "--full-metrics":
            full_metrics = True; i += 1
        else:
            specs.append(a); i += 1
    if yaku_merged_pct and (yaku_explicit or yaku_by_group):
        raise SystemExit(
            "--yaku-merged-pct 与 --yaku / --yaku-by-group 互斥，只能选一个")
    if full_metrics and (yaku_explicit or yaku_by_group or yaku_merged_pct):
        raise SystemExit(
            "--full-metrics 与 --yaku / --yaku-by-group / --yaku-merged-pct "
            "互斥，只能选一个")
    if full_metrics:
        #: 隐含三套数据收集；原有 `--behaviour` / `--turns` section 照常打印，
        #: 役种部分由 `quad_extra` 的新表替代旧 `--yaku` 大表（不重复）。
        yaku_stats = True
        turns_stats = True
        behaviour = True
    if len(specs) != 4:
        raise SystemExit(f"要正好 4 个配置，给了 {len(specs)} 个")
    speed_ranges: list[tuple[float, float] | None] | None = None
    if speed_range_arg:
        parts = speed_range_arg.split(",")
        if len(parts) != 4:
            raise SystemExit("--speed-range 要 4 个区间（逗号分隔），`-` = 不随机")
        speed_ranges = []
        for part in parts:
            part = part.strip()
            if part in ("", "-", "none"):
                speed_ranges.append(None)
                continue
            try:
                lo_s, hi_s = part.split(":", 1)
                lo, hi = float(lo_s), float(hi_s)
            except ValueError:
                raise SystemExit(f"--speed-range 的 {part!r} 要是 lo:hi")
            if not (0.0 < lo <= hi):
                raise SystemExit(f"--speed-range 的 {part!r} 要 0 < lo <= hi")
            speed_ranges.append((lo, hi))
        if all(r is None for r in speed_ranges):
            speed_ranges = None
    if group < 1 or n % group:
        raise SystemExit(f"--group {group} 必须 ≥1 且整除 --n {n}")
    if spread and seedfile:
        raise SystemExit("--spread 和 --seedfile 只能选一个")
    seed_list: list[int] | None = None
    seed_note = ""
    if spread:
        from seeds import spread_seeds

        seed_list, _master = spread_seeds(n // group)
        seed_note = (f"随机间距，master={_master}"
                     f"（`spread_seeds({n // group}, master={_master})` 可复现）")
    elif seedfile:
        seed_list = [int(x) for x in Path(seedfile).read_text().split() if x.strip()]
        if len(seed_list) != n // group:
            raise SystemExit(
                f"--seedfile 给了 {len(seed_list)} 个种子，--n {n} + --group {group}"
                f" 要 {n // group} 个")
        seed_note = f"来自 {seedfile}"
    elif seed_given:
        if step <= 25:
            raise SystemExit(f"步长 {step} 不大于 25，样本会相关")
        seed_note = f"等步长 {base_seed}+{step}k（显式给 --seed/--step）"
    else:
        from seeds import random_seeds

        seed_list, base_seed, step = random_seeds(n // group)
        seed_note = (f"等步长 {base_seed}+{step}k（随机质数步长；"
                     f"换一批就是 `random_seeds({n // group})`）")

    cfgs = []
    for sp in specs:
        cfg, kwargs = _build(sp)
        cfgs.append((cfg, kwargs))
    print(f"四配置轮转，{n} 半庄（{n // group} 个种子 × 每种子 {group} 场），"
          f"{seed_note}\n")
    for k, (_c, kw) in enumerate(cfgs):
        print(f"  [{k}] {kw}")
    if speed_ranges is not None:
        print("speed_weight 随机区间（每场一个 u，同场四席同一分位）: "
              + " ".join(f"[{k}] " + ("-" if rg is None else f"{rg[0]:g}~{rg[1]:g}")
                          for k, rg in enumerate(speed_ranges)))

    import concurrent.futures as cf
    from itertools import permutations

    #: `--group 24` 用**全排列**：4 个配置在 4 个座位上的 4! = 24 种分配，
    #: 一个种子跑遍。比 4 场循环移位强在**相对位置也配平了**——循环移位只让
    #: 「A 换到 B 的位置」循环出现，全排列会把「A 和 B 对调」这类也打一遍。
    #: 24 场 = 每个配置在每个座位各 6 次。
    _all_perms = list(permutations(range(4)))

    def _layout(t: int) -> dict:
        """第 `t` 场的座位分配：`{座位: (配置, 配置序号)}`。"""
        k = t % group
        if group == 24:
            p = _all_perms[k]
            return {seat: (cfgs[p[seat]][0], p[seat]) for seat in range(4)}
        # 老行为：4 场一个循环移位，`group=4` 就是完整轮转
        rot = k % 4
        return {(j + rot) % 4: (cfgs[j][0], j) for j in range(4)}

    jobs = []
    sw_draws: list[list[float]] = [[] for _ in cfgs]
    for t in range(n):
        if seed_list is not None:
            seed = seed_list[t // group]
        else:
            seed = base_seed + step * (t // group)
        seat_cfg = _layout(t)
        if speed_ranges is not None:
            u = random.Random(f"{seed}:{t}").random()
            new_cfg = {}
            for seat, (ctup, idx) in seat_cfg.items():
                rg = speed_ranges[idx]
                if rg is None:
                    new_cfg[seat] = (ctup, idx)
                    continue
                lo, hi = rg
                sw = round(lo + (hi - lo) * u, 3)
                meld_cfg = replace(ctup[0], speed_weight=sw)
                new_cfg[seat] = ((meld_cfg,) + tuple(ctup[1:]), idx)
                sw_draws[idx].append(sw)
            seat_cfg = new_cfg
        jobs.append((seed, seat_cfg, yaku_stats, turns_stats))

    #: 覆盖自检：每个 (配置, 座位) 应当出现 `group/4` 次（24 时是 6 次）。
    #: 差一个就说明排列没铺满，那样「位置偏差被平均掉」这句话就不成立。
    if group % 4 == 0:
        cover: dict[tuple[int, int], int] = {}
        for _seed, sc, _y, _t in jobs:
            for seat, (_c, idx) in sc.items():
                cover[(idx, seat)] = cover.get((idx, seat), 0) + 1
        want = (group // 4) * (n // group)
        wrong = {k: v for k, v in cover.items() if v != want}
        if wrong:
            raise SystemExit(f"座位覆盖不均（应为每格 {want} 次）：{wrong}")
        print(f"覆盖自检通过：{len(cover)} 个（配置, 座位）格，每格 {want} 次")
    if speed_ranges is not None:
        for k, xs in enumerate(sw_draws):
            if xs:
                print(f"  [{k}] speed_weight 实抽 n={len(xs)} 均值 {statistics.mean(xs):.4f} "
                      f"SD {statistics.stdev(xs):.4f} 范围 {min(xs):.3f}~{max(xs):.3f}")

    #: `MJ_WORKERS` 可覆盖——默认 12 个 worker（2026-12-16 用户定）；只有用户在测试需求里
    #: 明确写「可以开 16 workers」时才用 16（不要用 20）。16 个 worker 在 265K 上会顶到
    #: 104 °C 触发过热降频，长跑（>30 分钟）建议设 12。不设时行为不变。
    workers = int(os.environ.get("MJ_WORKERS") or min(12, os.cpu_count() or 1))
    rows = []
    #: **每个完成的种子落一行日志**（2026-12-09 18:02 补）。上一次 2000 半庄跑到一半
    #: 卡死，因为 `ex.map` 只在结束时给汇总、中途什么都不留，kill 完就查不出卡在哪个
    #: 种子。这里改成 `submit` + `wait`：日志的最后一行就是最后一个跑完的种子，停滞时
    #: 再把「未完成的那几个」打出来，事后能直接复现。
    log = (open(log_path, "w", encoding="utf-8", buffering=1)
           if log_path else None)
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        fut = {ex.submit(work, job): job[0] for job in jobs}
        remaining = set(fut)
        done = 0
        last_seed = -1
        while remaining:
            got, remaining = cf.wait(remaining, timeout=stall,
                                     return_when="FIRST_COMPLETED")
            for f in got:
                part = f.result()
                rows.append(part)
                if log:
                    log.write(f"{part['seed']}\n")
                done += 1
                last_seed = part["seed"]
            if not got:
                pend = sorted(fut[f] for f in remaining)
                msg = (f"!! 停滞 {stall} 秒：已完成 {done}/{len(jobs)}，"
                       f"上次完成种子 {last_seed}，未完成 {len(pend)} 个，"
                       f"前几个 {pend[:8]}")
                print(msg, flush=True)
                if log:
                    log.write(f"STALL {msg}\n")
            elif done % 50 == 0 or done == len(jobs):
                print(f"  {done}/{len(jobs)}（种子 {last_seed}）", flush=True)
    if log:
        log.close()

    # 每个配置收自己的座位场
    acc = [dict(rank=[], reward=[], score=0, wins=0, deals=0, riichis=0,
                melds=0, kans=0, kyoku=0, m1=0, m2=0, m3=0, win_pts=0,
                yaku=Counter())
           for _ in cfgs]
    #: 按种子聚合（2026-12-09 21:00）。`group > 1` 时同一种子的 N 场是**同一副
    #: 牌山**，高度相关——把它们当独立观测算标准误，`t` 会虚高。这里同时收一份
    #: 「每个种子、每个配置的均值」，配对检验用那一份。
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
            if yaku_stats:
                a["yaku"].update(row.get("yaku") or {})
            d = slot.setdefault(idx, {"rank": [], "reward": [],
                                      "kyoku": 0, "wins": 0, "deals": 0,
                                      "riichis": 0, "melds": 0,
                                      "m1": 0, "m2": 0, "m3": 0})
            d["rank"].append(row["rank"])
            d["reward"].append(row["reward"])
            for k in ("kyoku", "wins", "deals", "riichis", "melds",
                      "m1", "m2", "m3"):
                d[k] += row[k]

    print("\n| # | 顺位 | t | 奖励 | t | 点数 | 和了 | 打点 | 放铳 | 立直 | 鸣牌 | 杠 | 满1 | 满2 | 满3 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for idx, (_c, kw) in enumerate(cfgs):
        a = acc[idx]
        m, se = mean_se(a["rank"])
        mr, ser = mean_se(a["reward"])
        ky = a["kyoku"] or 1
        print(f"| {idx} | {m:.3f} | {(m - 2.5) / se:+.1f} | {mr:+.2f} | "
              f"{mr / ser:+.1f} | {a['score'] / len(a['rank']):,.0f} | "
              f"{a['wins'] / ky:.1%} | {avg_win_pts(a['win_pts'], a['wins']):,.0f} | "
              f"{a['deals'] / ky:.1%} | "
              f"{a['riichis'] / ky:.1%} | {a['melds'] / ky:.3f} | "
              f"{a['kans'] / ky:.3f} | "
              f"{a['m1'] / ky:.1%} | {a['m2'] / ky:.1%} | {a['m3'] / ky:.1%} |")

    print(f"\n顺位以 2.5 为中心（一桌和恒为 10），t 是 (顺位 − 2.5) / 标准误；"
          f"奖励四家和恒为 0，直接看正负。|t| > 2 才算分得开。出错 {bad} 次。")

    #: 种子级配对（上面那张表的 t **只能看方向**，不能当显著性用）。
    if group > 1 and len(per_seed) > 1:
        seeds = sorted(per_seed)
        mr = {i: [statistics.mean(per_seed[s][i]["rank"]) for s in seeds]
              for i in range(len(cfgs))}
        mw = {i: [statistics.mean(per_seed[s][i]["reward"]) for s in seeds]
              for i in range(len(cfgs))}
        n_s = len(seeds)

        def _tpair(a: list[float], b: list[float]) -> float:
            """`b − a` 的配对 t，**符号必须和打印的差同向**。

            2026-12-11 用户当场指出：早先这里是 `zip(b, a)` 配 `y − x`，实际算出
            的是 `a − b`——于是「`3 − 0` 顺位差 −0.0141、t 却 +1.37」看着像自相
            矛盾，读表的人（包括我）把「0.2 组两项都更好」误读成了「符号打架」。

            实现已搬到 `tools/tune/stats.py:t_pair`，这里留薄壳只为少改调用点。
            """
            return t_pair(a, b)

        print(f"\n**按种子聚合**（{n_s} 个种子，每个种子给一个均值；同种子的 "
              f"{group} 场是同一副牌山，不能当独立观测）")
        print("\n| # | 顺位均值 | t | 奖励均值 | t |")
        print("|---|---|---|---|---|")
        for i in range(len(cfgs)):
            print(f"| {i} | {statistics.mean(mr[i]):.4f} | "
                  f"{t_stat(mr[i], 2.5):+.2f} | {statistics.mean(mw[i]):+.3f} | "
                  f"{t_stat(mw[i], 0.0):+.2f} |")

        print(f"\n两两配对差（行 − 列，跨 {n_s} 个种子配对）：")
        print("| 对比 | 顺位差 | t | 奖励差 | t |")
        print("|---|---|---|---|---|")
        for i in range(len(cfgs)):
            for j in range(i + 1, len(cfgs)):
                dr = statistics.mean(mr[j]) - statistics.mean(mr[i])
                dw = statistics.mean(mw[j]) - statistics.mean(mw[i])
                print(f"| {j} − {i} | {dr:+.4f} | {_tpair(mr[i], mr[j]):+.2f} | "
                      f"{dw:+.3f} | {_tpair(mw[i], mw[j]):+.2f} |")
        print(f"\n这一段的 |t| > 2 才是分得开；每种子 {group} 场的口径下，"
              f"标准误按**种子间**方差算。")

        #: 2×2 布局的主效应与交互项（`--interaction`）。
        #: 布局约定：0=(a低,b低) 1=(a低,b高) 2=(a高,b低) 3=(a高,b高)。
        #: 主效应 = 另一因素两档合并后的平均差；交互项 = `(3−1)−(2−0)`，
        #: 即「a 从低到高时，b 高相对 b 低的差变了多少」——不为 0 就说明两者
        #: 不是各干各的，抬 a 会连带改 b 的效果。
        if interaction:
            def _m(k: int, s: int, fld: str) -> float:
                return statistics.mean(per_seed[s][k][fld])

            def _lay(k: str, fld: str) -> list[float]:
                """主效应 = 另一因素两档合并后的差；交互 = `(3−1)−(2−0)`。"""
                if k == "a":
                    return [((_m(2, s, fld) + _m(3, s, fld))
                             - (_m(0, s, fld) + _m(1, s, fld))) / 2.0
                            for s in seeds]
                if k == "b":
                    return [((_m(1, s, fld) + _m(3, s, fld))
                             - (_m(0, s, fld) + _m(2, s, fld))) / 2.0
                            for s in seeds]
                return [(_m(3, s, fld) - _m(1, s, fld))
                        - (_m(2, s, fld) - _m(0, s, fld)) for s in seeds]

            print("\n**2×2 主效应与交互项**（布局 0=(低,低) 1=(低,高) "
                  "2=(高,低) 3=(高,高)，种子级配对）")
            print("\n| 项 | 顺位 | t | 奖励 | t |")
            print("|---|---|---|---|---|")
            for k, label in (("a", "第一因素主效应"),
                             ("b", "第二因素主效应"),
                             ("i", "交互项 (3−1)−(2−0)")):
                r, w = _lay(k, "rank"), _lay(k, "reward")
                print(f"| {label} | {statistics.mean(r):+.4f} | {t_stat(r, 0.0):+.2f} | "
                      f"{statistics.mean(w):+.3f} | {t_stat(w, 0.0):+.2f} |")
            print("\n交互项 |t| > 2 = 两个因素不是各干各的。")

    # ── 行为画像（--behaviour）──
    #: 2026-12-15 补：针对「全桌三副露倾向过重」，把每局副露 ≥1/≥2/≥3 的局占比、
    #: 每局鸣牌 / 立直、和了 / 放铳做种子级配对。口径同 `run_env._seat_stats`：
    #: 副露只数 pon/chi/daiminkan（不含暗杠/加杠）；m1/m2/m3 = 副露 ≥1/≥2/≥3 的局数。
    #: per_seed 里每个 (种子, 配置) 收该种子 4 场合计；比值 = 计数 / 局数。
    if behaviour and len(per_seed) > 1:
        seeds = sorted(per_seed)
        n_s = len(seeds)
        KY = ("kyoku", "wins", "deals", "riichis", "melds", "m1", "m2", "m3")

        def _rv(i: int, s: int, fld: str) -> float:
            d = per_seed[s][i]
            return d[fld] / d["kyoku"] if d["kyoku"] else 0.0

        def _eff(kind: str, fld: str) -> list[float]:
            out = []
            for s in seeds:
                if kind == "a":
                    out.append((_rv(2, s, fld) + _rv(3, s, fld)
                                - _rv(0, s, fld) - _rv(1, s, fld)) / 2.0)
                elif kind == "b":
                    out.append((_rv(1, s, fld) + _rv(3, s, fld)
                                - _rv(0, s, fld) - _rv(2, s, fld)) / 2.0)
                else:
                    out.append((_rv(3, s, fld) - _rv(1, s, fld))
                               - (_rv(2, s, fld) - _rv(0, s, fld)))
            return out

        tot = {k: sum(acc[i][k] for i in range(4)) for k in KY}
        ky = tot["kyoku"] or 1
        print("\n## 行为画像（--behaviour；副露只数 pon/chi/daiminkan，不含暗杠/加杠）")
        print(f"\n全桌四格合并：{ky} 局；副露≥1 {tot['m1']/ky:.2%}、≥2 {tot['m2']/ky:.2%}、"
              f"≥3 {tot['m3']/ky:.2%}；每局鸣牌 {tot['melds']/ky:.3f}；"
              f"和了 {tot['wins']/ky:.2%}；放铳 {tot['deals']/ky:.2%}；立直 {tot['riichis']/ky:.2%}")
        print(f"\n种子级配对（{n_s} 个种子；比值 = 该种子该配置 4 场的计数 / 局数；"
              "a 主效应 = [(2+3)−(0+1)]/2，b 主效应 = [(1+3)−(0+2)]/2，"
              "交互 = (3−1)−(2−0)）")
        print("\n| 指标 | a 主效应 | t | b 主效应 | t | 交互项 | t |")
        print("|---|---|---|---|---|---|---|")
        for fld, label, pct in (("m3", "副露≥3 局占比 (pp)", True),
                                ("m2", "副露≥2 局占比 (pp)", True),
                                ("m1", "副露≥1 局占比 (pp)", True),
                                ("melds", "每局鸣牌", False),
                                ("riichis", "每局立直", False),
                                ("wins", "和了局占比 (pp)", True),
                                ("deals", "放铳局占比 (pp)", True)):
            ra, rb, ri = _eff("a", fld), _eff("b", fld), _eff("i", fld)
            mul = 100.0 if pct else 1.0
            print(f"| {label} | {statistics.mean(ra)*mul:+.3f} | {t_stat(ra, 0.0):+.2f} | "
                  f"{statistics.mean(rb)*mul:+.3f} | {t_stat(rb, 0.0):+.2f} | "
                  f"{statistics.mean(ri)*mul:+.3f} | {t_stat(ri, 0.0):+.2f} |")
        print("\n两两配对差（行 − 列；副露≥3 为百分点，鸣牌/立直为每局次数）：")
        print("\n| 对比 | 副露≥3 差 (pp) | t | 每局鸣牌差 | t | 每局立直差 | t |")
        print("|---|---|---|---|---|---|---|")
        for i in range(4):
            for j in range(i + 1, 4):
                v3 = [_rv(j, s, "m3") - _rv(i, s, "m3") for s in seeds]
                vm = [_rv(j, s, "melds") - _rv(i, s, "melds") for s in seeds]
                vr = [_rv(j, s, "riichis") - _rv(i, s, "riichis") for s in seeds]
                print(f"| {j} − {i} | {statistics.mean(v3)*100:+.3f} | "
                      f"{t_stat(v3, 0.0):+.2f} | {statistics.mean(vm):+.4f} | "
                      f"{t_stat(vm, 0.0):+.2f} | {statistics.mean(vr):+.3f} | "
                      f"{t_stat(vr, 0.0):+.2f} |")
        print("\n这一段的 |t| > 2 才是分得开；标准误按种子间方差算。")

    # ── 巡目探针（--turns）──
    #: 2026-12-17 补：单独一节，不塞进 `--behaviour` 的 a/b 主效应（四档不是 2×2）。
    #: 数据来自 worker 按座位解析、随 `row["turns"]` 带出的样本；主进程不碰 mjai_log。
    if turns_stats:
        #: 标签用命令行原始规格（如 `potential.excess_pair_penalty=0.2`）：
        #: `kw` 对字段覆盖是 dict，直接打印会变成一长串 `{...}`，不好读。
        turn_result = aggregate_turn_probe(rows, specs)
        print()
        for line in render_turn_probe(turn_result):
            print(line)

    # ── 役种达成次数（--yaku）──
    #: 口径同 `quad_scan`：`split_open=True` 已把每役拆成 `(门清)` / `(副露)`；
    #: `hora` 里 riichienv 不写役种，`lineup_2v2.analyze` 用事件流重放现算。
    #: **不含宝牌**（宝牌是番不是役）。
    if full_metrics:
        #: 2026-12-17 补：全指标报告（全役种达成率 / 食い下がり副露比 / 巡目分档）。
        #: 六役门清/副露拆表与合并役率已并入新表；非六役只出合并次数/率，
        #: 不再输出旧 `--yaku` 的逐役门清/副露分列计数。
        from quad_extra import aggregate_full_metrics, render_full_metrics

        metrics = aggregate_full_metrics(rows, specs)
        print()
        for line in render_full_metrics(metrics):
            print(line)
    elif yaku_stats:
        if yaku_merged_pct:
            print()
            for line in merged_pct_lines(acc, n):
                print(line)
        elif yaku_by_group:
            labels = [label_of(kw) for _c, kw in cfgs]
            print()
            for line in group_lines(acc, labels):
                print(line)
        else:
            tot = Counter()
            for a in acc:
                tot.update(a["yaku"])
            print("\n## 役种达成次数（`split_open`，门清 / 副露分开）")
            print(f"\n每配置 {len(acc[0]['rank'])} 座位场；分母见「和了」一行。")
            print("\n| 役 | 0 | 1 | 2 | 3 | 合计 |")
            print("|---|---|---|---|---|---|")
            print("| **和了** | " + " | ".join(str(a["wins"]) for a in acc)
                  + f" | {sum(a['wins'] for a in acc)} |")
            for k in sorted(tot, key=lambda x: (-tot[x], x)):
                print(f"| {k} | " + " | ".join(str(a["yaku"].get(k, 0)) for a in acc)
                      + f" | {tot[k]} |")

            SASHI = ("混一色", "清一色", "一气通贯", "三色同顺",
                     "混全带幺九", "纯全带幺九")
            print("\n### 食い下がり六役：门清 / 副露拆分")
            print("\n| 役 | 达成 | 0 | 1 | 2 | 3 |")
            print("|---|---|---|---|---|---|")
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

    errs_all = [e for r in rows for e in (r.get("errs") or [])]
    illegal = sum(r.get("illegal", 0) for r in rows)
    if errs_all or illegal:
        print(f"\n出错明细：bot.errors {len(errs_all)} 条，引擎判非法 {illegal} 次")
        for seed, seat, kind, detail in errs_all[:20]:
            print(f"  种子 {seed} 座位 {seat} [{kind}] {str(detail)[:500]}")
        if len(errs_all) > 20:
            print(f"  ……还有 {len(errs_all) - 20} 条")
        if err_path and errs_all:
            #: 整份现场落盘（用户 2026-12-09 18:25 要求）：种子、局面、点数、
            #: 四家牌河、手牌、宝牌指示牌、请求动作、合法动作，全在 `detail` 里。
            import json
            with open(err_path, "w", encoding="utf-8") as fh:
                for seed, seat, kind, detail in errs_all:
                    fh.write(json.dumps(
                        {"seed": seed, "seat": seat, "kind": kind,
                         "detail": detail}, ensure_ascii=False) + "\n")
            print(f"  详情已写入 {err_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
