"""`quad.py --full-metrics` 的纯函数指标模块：役种达成率 / 食い下がり副露比 / 巡目分档。

全部从 quad 主进程的 `rows` 计算（入参同 `aggregate_turn_probe`）：
`rows = [{"seed": int, "seats": {seat: (cfg_idx, row)}, ...}]`，其中

* `row["wins"]`：该座位场和了次数（也是达成率的分母）；
* `row["yaku"]`：`lineup_2v2.analyze(..., split_open=True)` 的计数，
  键为 `役名(门清)` / `役名(副露)`；
* `row["turns"]`：`probe_turn.scan_events_by_seat` 的按座位结果
  `{"reach": [...], "hora": {"立直": [...], "副露": [...], "门清": [...]}}`。

三块指标（数值单位：`rates` / `shares` / `diff_pp` 都是百分点，0..100）：

1. **全役种达成率**（`aggregate_yaku_rates`）：按 `yaku_report.merge_yaku`
   把门清 + 副露合并；每配置 `次数 / wins × 100%`；只列出现过的役，行按
   合计次数降序、同数按役名升序。另给 `3 − 0` 差（百分点）与种子级配对 `t`：
   同一（种子, 配置）跨场先合并成 `该役次数 / wins` 一个比例，再在同一种子内
   做 `配置 3 − 配置 0`；`wins=0` 或该配置缺失的种子跳过（不按 0）。
2. **食い下がり六役**（`aggregate_sashi_ratio`，名单 `yaku_report.SASHI`）：
   每配置的门清次数、副露次数、副露占比（副露 ÷（门清 + 副露）× 100%）；
   另给 `3 − 0` 占比差（百分点）与种子级配对 `t`（分母 = 门清 + 副露，
   为 0 或该配置缺失的种子跳过）。
3. **巡目分档**（`aggregate_turn_buckets`）：按 `probe_turn.BUCKETS` 六档
   （1~3 / 4~6 / 7~9 / 10~12 / 13~15 / 16+；超出区间并入最后一档，与
   `probe_turn._bucket` 一致）给每配置的计数 / 百分比 / 样本 / 均值；立直与
   和牌（立直 + 副露 + 门清合计）各一份，和牌再按 立直 / 副露 / 门清 拆分。

`aggregate_full_metrics(rows, labels)` 合成上述三块；`render_full_metrics(result)`
输出 markdown 行。都是纯函数，便于单测。

`quad.py --full-metrics` 隐含 `--yaku` / `--turns` / `--behaviour` 的数据收集，
保留原有 `--behaviour` 与 `--turns` 两节；役种部分用本模块三张新表**替代**旧
`--yaku` 大表与旧食い下がり拆表（不重复），因此与 `--yaku` / `--yaku-by-group` /
`--yaku-merged-pct` 互斥。只作画像指标，不替代战绩主判；`|t| > 2` 才分得开。
"""

from __future__ import annotations

import statistics
from collections import Counter

from probe_turn import BUCKETS
from stats import t_stat
from yaku_report import SASHI, merge_yaku

#: 和牌三类的固定顺序（同 `probe_turn.scan_events_by_seat` 的 hora 键）。
HORA_KINDS = ("立直", "副露", "门清")

#: `probe_turn.BUCKETS` 的六个档名（顺序即表头顺序）。
BUCKET_NAMES = tuple(name for name, _lo, _hi in BUCKETS)

#: 默认的 `3 − 0` 对比：配置 0 = (低, 低)，配置 3 = (高, 高)。
BASE_CFG = 0
CMP_CFG = 3


def bucket_of(turn: int) -> str:
    """巡目 → `BUCKETS` 档名；区间外并入最后一档（与 `probe_turn._bucket` 一致）。"""
    for name, lo, hi in BUCKETS:
        if lo <= turn <= hi:
            return name
    return BUCKETS[-1][0]


def _safe_pair(item):
    """`(cfg_idx, row)`；形状不对返回 `None`（坏数据不崩）。"""
    try:
        idx, row = item
    except (TypeError, ValueError):
        return None
    if (not isinstance(idx, int) or isinstance(idx, bool)
            or not isinstance(row, dict)):
        return None
    return idx, row


def _collect(rows, n_cfg: int) -> dict[int, dict[int, dict]]:
    """按（种子, 配置）汇总：`{seed: {idx: {"wins": int, "yaku": Counter}}}`。

    同一种子、同一配置可能跨多场、多座位出现（`--group` / 全排列），这里
    全部累加；配置号越界或行形状不对的跳过。
    """
    per_seed: dict[int, dict[int, dict]] = {}
    for r in rows:
        slot = per_seed.setdefault(r.get("seed"), {})
        for item in (r.get("seats") or {}).values():
            parsed = _safe_pair(item)
            if parsed is None:
                continue
            idx, row = parsed
            if not 0 <= idx < n_cfg:
                continue
            d = slot.setdefault(idx, {"wins": 0, "yaku": Counter()})
            d["wins"] += int(row.get("wins") or 0)
            d["yaku"].update(row.get("yaku") or {})
    return per_seed


def _paired_diff(per_seed, base: int, cmp: int, value_of) -> dict:
    """种子级配对 `cmp − base`：`value_of(seed, idx) -> float | None`。

    `None` 表示该种子该配置分母为 0（或该配置在种子里缺失），整对跳过、
    不按 0 计。返回值里 `mean` 是比例差的均值（0..1 量纲，调用方 ×100 成
    百分点），`t = t_stat(d, 0)`。
    """
    diffs: list[float] = []
    for seed in sorted(per_seed):
        a = value_of(seed, base)
        b = value_of(seed, cmp)
        if a is None or b is None:
            continue
        diffs.append(b - a)
    return {"n_seeds": len(diffs),
            "mean": statistics.mean(diffs) if diffs else None,
            "t": t_stat(diffs, 0.0)}


def aggregate_yaku_rates(rows, labels, base: int = BASE_CFG,
                         cmp: int | None = None) -> dict:
    """全役种达成率（门清 + 副露合并）。

    返回 `{"labels", "n_cfg", "base", "cmp", "compare", "n_seeds", "wins",
    "rows"}`；`rows` 每项 `{"name", "counts", "rates", "total", "diff_pp",
    "t", "n_seeds"}`：

    * `counts[i]` = 配置 i 该役合并达成次数；`rates[i]` = `counts[i] / wins[i]
      × 100`（百分点），`wins[i]=0` 时 `None`；
    * `diff_pp` = 种子级比例差 `3 − 0` 的均值 × 100；`t` 为该种子级差的
      `t_stat(d, 0)`；`n_seeds` 为参与配对的种子数（`wins=0` / 缺失跳过）。
    * 只列出现过的役（合计次数 > 0），按合计次数降序、同数按役名升序。
    """
    labels = [str(x) for x in labels]
    n_cfg = len(labels)
    if cmp is None:
        cmp = n_cfg - 1
    compare = 0 <= base < n_cfg and 0 <= cmp < n_cfg and base != cmp

    per_seed = _collect(rows, n_cfg)
    seed_merged = {seed: {idx: merge_yaku(d["yaku"])
                          for idx, d in slot.items()}
                   for seed, slot in per_seed.items()}
    wins = [0] * n_cfg
    counters = [Counter() for _ in range(n_cfg)]
    for slot in per_seed.values():
        for idx, d in slot.items():
            wins[idx] += d["wins"]
            counters[idx].update(d["yaku"])
    merged = [merge_yaku(c) for c in counters]
    totals: Counter = Counter()
    for m in merged:
        for name, (total, _closed) in m.items():
            totals[name] += total
    names = sorted((name for name in totals if totals[name] > 0),
                   key=lambda name: (-totals[name], name))

    out_rows = []
    for name in names:
        counts = [merged[i].get(name, (0, 0))[0] for i in range(n_cfg)]
        rates = [(c / wins[i] * 100.0) if wins[i] else None
                 for i, c in enumerate(counts)]
        row = {"name": name, "counts": counts, "rates": rates,
               "total": totals[name], "diff_pp": None, "t": 0.0,
               "n_seeds": 0}
        if compare:
            def value_of(seed: int, idx: int, _name=name) -> float | None:
                d = per_seed[seed].get(idx)
                if not d or not d["wins"]:
                    return None
                return (seed_merged[seed][idx].get(_name, (0, 0))[0]
                        / d["wins"])

            dd = _paired_diff(per_seed, base, cmp, value_of)
            row["t"] = dd["t"]
            row["n_seeds"] = dd["n_seeds"]
            if dd["mean"] is not None:
                row["diff_pp"] = dd["mean"] * 100.0
        out_rows.append(row)
    return {"labels": labels, "n_cfg": n_cfg, "base": base, "cmp": cmp,
            "compare": compare, "n_seeds": len(per_seed), "wins": wins,
            "rows": out_rows}


def aggregate_sashi_ratio(rows, labels, base: int = BASE_CFG,
                          cmp: int | None = None) -> dict:
    """食い下がり六役（`yaku_report.SASHI`）的门清 / 副露次数与副露占比。

    返回 `{"labels", "n_cfg", "base", "cmp", "compare", "n_seeds", "rows"}`；
    `rows` 按 `SASHI` 顺序，每项 `{"name", "total", "closed", "open",
    "shares", "diff_pp", "t", "n_seeds"}`：

    * `closed[i]` / `open[i]` = 配置 i 该役门清 / 副露次数；
      `shares[i]` = `open[i] / total[i] × 100`（百分点），`total[i]=0` 时 `None`；
    * `diff_pp` = 种子级副露占比差 `3 − 0` 的均值 × 100；`t` 为
      `t_stat(d, 0)`；分母（门清 + 副露）= 0 或缺失的种子跳过。
    """
    labels = [str(x) for x in labels]
    n_cfg = len(labels)
    if cmp is None:
        cmp = n_cfg - 1
    compare = 0 <= base < n_cfg and 0 <= cmp < n_cfg and base != cmp

    per_seed = _collect(rows, n_cfg)
    seed_merged = {seed: {idx: merge_yaku(d["yaku"])
                          for idx, d in slot.items()}
                   for seed, slot in per_seed.items()}
    counters = [Counter() for _ in range(n_cfg)]
    for slot in per_seed.values():
        for idx, d in slot.items():
            counters[idx].update(d["yaku"])
    merged = [merge_yaku(c) for c in counters]

    out_rows = []
    for name in SASHI:
        totals = [merged[i].get(name, (0, 0))[0] for i in range(n_cfg)]
        closed = [merged[i].get(name, (0, 0))[1] for i in range(n_cfg)]
        open_ = [totals[i] - closed[i] for i in range(n_cfg)]
        shares = [(open_[i] / totals[i] * 100.0) if totals[i] else None
                  for i in range(n_cfg)]
        row = {"name": name, "total": sum(totals), "closed": closed,
               "open": open_, "shares": shares, "diff_pp": None, "t": 0.0,
               "n_seeds": 0}
        if compare:
            def value_of(seed: int, idx: int, _name=name) -> float | None:
                m = seed_merged[seed].get(idx)
                if m is None:
                    return None
                total, closed_n = m.get(_name, (0, 0))
                if not total:
                    return None
                return (total - closed_n) / total

            dd = _paired_diff(per_seed, base, cmp, value_of)
            row["t"] = dd["t"]
            row["n_seeds"] = dd["n_seeds"]
            if dd["mean"] is not None:
                row["diff_pp"] = dd["mean"] * 100.0
        out_rows.append(row)
    return {"labels": labels, "n_cfg": n_cfg, "base": base, "cmp": cmp,
            "compare": compare, "n_seeds": len(per_seed), "rows": out_rows}


def _clean_turns(xs) -> list[int]:
    """只收数值型巡目（`probe_turn` 产出的都是正整数）；坏数据忽略不崩。"""
    out: list[int] = []
    for x in xs or []:
        if isinstance(x, bool):
            continue
        if isinstance(x, int):
            out.append(x)
        elif isinstance(x, float) and x.is_integer():
            out.append(int(x))
    return out


def _turn_samples(rows, n_cfg: int):
    """按配置收集立直 / 和牌（三类合计）/ 各和牌类型的巡目样本。"""
    reach = [[] for _ in range(n_cfg)]
    hora = [[] for _ in range(n_cfg)]
    by_kind = {kind: [[] for _ in range(n_cfg)] for kind in HORA_KINDS}
    for r in rows:
        for item in (r.get("seats") or {}).values():
            parsed = _safe_pair(item)
            if parsed is None:
                continue
            idx, row = parsed
            if not 0 <= idx < n_cfg:
                continue
            t = row.get("turns") or {}
            reach[idx].extend(_clean_turns(t.get("reach")))
            h = t.get("hora") or {}
            for kind in HORA_KINDS:
                vals = _clean_turns(h.get(kind))
                by_kind[kind][idx].extend(vals)
                hora[idx].extend(vals)
    return reach, hora, by_kind


def _bucket_dist(values: list[int]) -> dict:
    """一组巡目样本的六档分布：`{"n", "mean", "counts", "pct"}`。"""
    n = len(values)
    counts = {name: 0 for name in BUCKET_NAMES}
    for value in values:
        counts[bucket_of(value)] += 1
    return {"n": n,
            "mean": statistics.mean(values) if values else None,
            "counts": counts,
            "pct": {name: (counts[name] / n * 100.0 if n else None)
                    for name in BUCKET_NAMES}}


def aggregate_turn_buckets(rows, labels) -> dict:
    """立直 / 和牌巡目按 `probe_turn.BUCKETS` 六档分布（每配置）。

    返回 `{"labels", "n_cfg", "buckets", "reach", "hora", "hora_kinds"}`：
    `reach[i]` / `hora[i]` 是配置 i 的分布（`hora` = 立直 + 副露 + 门清合计），
    `hora_kinds[kind][i]` 是按和牌类型拆分的分布；每个分布见 `_bucket_dist`。
    """
    labels = [str(x) for x in labels]
    n_cfg = len(labels)
    reach, hora, by_kind = _turn_samples(rows, n_cfg)
    return {"labels": labels, "n_cfg": n_cfg,
            "buckets": list(BUCKET_NAMES),
            "reach": [_bucket_dist(xs) for xs in reach],
            "hora": [_bucket_dist(xs) for xs in hora],
            "hora_kinds": {kind: [_bucket_dist(xs) for xs in by_kind[kind]]
                           for kind in HORA_KINDS}}


def aggregate_full_metrics(rows, labels, base: int = BASE_CFG,
                           cmp: int | None = None) -> dict:
    """合成 `--full-metrics` 的全部指标（纯函数）。

    `cmp` 默认取最后一个配置（quad 四档即 `3 − 0`）。返回
    `{"labels", "n_cfg", "n_seeds", "base", "cmp", "compare", "wins",
    "yaku", "sashi", "turns"}`；三块子结果分别见上面三个 `aggregate_*`。
    """
    labels = [str(x) for x in labels]
    if cmp is None:
        cmp = len(labels) - 1
    yaku = aggregate_yaku_rates(rows, labels, base=base, cmp=cmp)
    sashi = aggregate_sashi_ratio(rows, labels, base=base, cmp=cmp)
    turns = aggregate_turn_buckets(rows, labels)
    return {"labels": labels, "n_cfg": len(labels),
            "n_seeds": yaku["n_seeds"], "base": base, "cmp": cmp,
            "compare": yaku["compare"], "wins": yaku["wins"],
            "yaku": yaku, "sashi": sashi, "turns": turns}


# ── 渲染 ────────────────────────────────────────────────────────────────────

def _md_label(label) -> str:
    """表格单元格里的配置标签：转义 `|`（同 `render_turn_probe`）。"""
    return str(label).replace("|", "\\|")


def _fmt_rate3(rate) -> str:
    """达成率单元格：3 位小数百分比；`None`（wins=0）写 `—`。"""
    return "—" if rate is None else f"{rate:.3f}%"


def _fmt_diff3(diff, t: float, n_seeds: int) -> list[str]:
    """`3 − 0` 差（3 位小数）/ t（2 位）/ 配对种子；无配对时前两格 `—`。"""
    if diff is None:
        return ["—", "—", str(n_seeds)]
    return [f"{diff:+.3f}", f"{t:+.2f}", str(n_seeds)]


def _fmt_diff2(diff, t: float, n_seeds: int) -> list[str]:
    """副露占比差（2 位小数）/ t / 配对种子。"""
    if diff is None:
        return ["—", "—", str(n_seeds)]
    return [f"{diff:+.2f}", f"{t:+.2f}", str(n_seeds)]


def _yaku_lines(y: dict) -> list[str]:
    n_cfg = y["n_cfg"]
    base, cmp = y["base"], y["cmp"]
    compare = y["compare"]
    lines = [
        "### 全役种达成率（门清 + 副露合并；分母：各配置和了次数 wins）",
        "",
    ]
    head = ["役"]
    for i in range(n_cfg):
        head += [f"{i} 次", f"{i} 率"]
    if compare:
        head += [f"{cmp} − {base} 差 (pp)", "t", "配对种子"]
    lines.append("| " + " | ".join(head) + " |")
    lines.append("|" + "|".join("---" for _ in head) + "|")
    for row in y["rows"]:
        cells = [row["name"]]
        for i in range(n_cfg):
            cells += [str(row["counts"][i]), _fmt_rate3(row["rates"][i])]
        if compare:
            cells += _fmt_diff3(row["diff_pp"], row["t"], row["n_seeds"])
        lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        "分母（各配置和了次数 wins）："
        + "，".join(f"{i}={y['wins'][i]}" for i in range(n_cfg))
        + f"，合计={sum(y['wins'])}。",
        "口径：单元格计数 = 该配置该役合并达成次数（门清 + 副露，不区分）；"
        "率 = 次数 ÷ 该配置 wins × 100%，保留 3 位小数；wins=0 的配置记 `—`，"
        "计数 0 记 `0.000%`。只列出现过的役，行按合计次数降序、同数按役名"
        "升序；各役可重复计，率之和不必为 100%。",
    ]
    if compare:
        lines.append(
            f"`{cmp} − {base}` 差 = 配置 {cmp} − 配置 {base} 的达成率差（百分点）；"
            "种子级配对：同一（种子, 配置）跨场先合并成「该役次数 ÷ wins」"
            "一个比例，再在同一种子内做差；wins=0 或该配置缺失的种子跳过"
            "（不按 0），`t = t_stat(d, 0)`，配对种子 < 2 时 t 记 0.00。"
            "`|t| > 2` 才分得开；这是画像指标，不替代战绩主判。")
    return lines


def _sashi_lines(s: dict) -> list[str]:
    n_cfg = s["n_cfg"]
    base, cmp = s["base"], s["cmp"]
    compare = s["compare"]
    lines = ["### 食い下がり六役：门清 / 副露次数与副露占比", ""]
    head = ["役"]
    for i in range(n_cfg):
        head += [f"{i} 门清", f"{i} 副露", f"{i} 副露占比"]
    if compare:
        head += [f"{cmp} − {base} 占比差 (pp)", "t", "配对种子"]
    lines.append("| " + " | ".join(head) + " |")
    lines.append("|" + "|".join("---" for _ in head) + "|")
    for row in s["rows"]:
        cells = [row["name"]]
        for i in range(n_cfg):
            share = row["shares"][i]
            cells += [str(row["closed"][i]), str(row["open"][i]),
                      "—" if share is None else f"{share:.1f}%"]
        if compare:
            cells += _fmt_diff2(row["diff_pp"], row["t"], row["n_seeds"])
        lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        "口径：门清 / 副露次数来自 `split_open`；副露占比 = 副露 ÷（门清 + 副露）"
        "× 100%，保留 1 位小数；门清 + 副露 = 0 的配置记 `—`。",
    ]
    if compare:
        lines.append(
            f"`{cmp} − {base}` 差 = 配置 {cmp} − 配置 {base} 的副露占比差（百分点）；"
            "种子级配对：同一（种子, 配置）跨场先合并门清 / 副露次数再算占比，"
            "再在同一种子内做差；分母（门清 + 副露）= 0 或该配置缺失的种子跳过"
            "（不按 0），`t = t_stat(d, 0)`，配对种子 < 2 时 t 记 0.00。"
            "`|t| > 2` 才分得开；这是画像指标，不替代战绩主判。")
    return lines


def _dist_line(prefix: list[str], buckets, dist: dict) -> str:
    """一行分布：前缀单元格 + 六档 `计数（百分比）` + 样本 + 均值。"""
    cells = list(prefix)
    n = dist["n"]
    for name in buckets:
        if not n:
            cells.append("—")
        else:
            cells.append(f"{dist['counts'][name]}（{dist['pct'][name]:.1f}%）")
    cells.append(str(n))
    cells.append("—" if dist["mean"] is None else f"{dist['mean']:.2f}")
    return "| " + " | ".join(cells) + " |"


def _turn_lines(t: dict) -> list[str]:
    n_cfg = t["n_cfg"]
    labels = t["labels"]
    buckets = t["buckets"]
    lines = [
        "### 巡目分档分布（probe_turn.BUCKETS 六档；单元格 = 计数（占该配置"
        "样本的百分比）；均值按全部事件样本）",
        "",
        "#### 立直巡目",
        "",
        "| # | 配置 | " + " | ".join(buckets) + " | 样本 | 均值 |",
        "|" + "|".join("---" for _ in range(len(buckets) + 4)) + "|",
    ]
    for i in range(n_cfg):
        lines.append(_dist_line([str(i), _md_label(labels[i])], buckets,
                                t["reach"][i]))
    lines += [
        "",
        "#### 和牌巡目（立直 + 副露 + 门清合计）",
        "",
        "| # | 配置 | " + " | ".join(buckets) + " | 样本 | 均值 |",
        "|" + "|".join("---" for _ in range(len(buckets) + 4)) + "|",
    ]
    for i in range(n_cfg):
        lines.append(_dist_line([str(i), _md_label(labels[i])], buckets,
                                t["hora"][i]))
    lines += [
        "",
        "#### 和牌巡目：按和牌类型拆分",
        "",
        "| 类型 | # | 配置 | " + " | ".join(buckets) + " | 样本 | 均值 |",
        "|" + "|".join("---" for _ in range(len(buckets) + 5)) + "|",
    ]
    for kind in HORA_KINDS:
        for i in range(n_cfg):
            lines.append(_dist_line([kind, str(i), _md_label(labels[i])],
                                    buckets, t["hora_kinds"][kind][i]))
    lines += [
        "",
        "说明：巡目 = 该家本局 `tsumo` 次数（口径同 probe_turn.py；自摸含本次，"
        "荣和取上次摸牌）；和牌按和牌者本局是否宣过立直 / 有 `chi`/`pon`/"
        "`minkan` / 其余门清归类（`ankan` 不算破门清）；`16+` 含 100 以上"
        "（超出区间并入最后一档，同 `probe_turn._bucket`）；空样本的配置整行"
        "记 `—`；均值按全部事件样本，仅作画像。",
    ]
    return lines


def render_full_metrics(result: dict) -> list[str]:
    """把 `aggregate_full_metrics` 的结果排成 markdown 行（纯函数）。"""
    lines = [
        "## 全指标报告（--full-metrics；"
        f"{result['n_seeds']} 个种子；画像指标，不替代战绩主判）",
        "",
    ]
    lines += _yaku_lines(result["yaku"])
    lines.append("")
    lines += _sashi_lines(result["sashi"])
    lines.append("")
    lines += _turn_lines(result["turns"])
    return lines
