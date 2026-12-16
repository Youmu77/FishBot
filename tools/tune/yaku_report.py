"""役种达成次数：`--yaku-by-group` 的「按配置分组」表与 `--yaku-merged` 的合并宽表。

役种计数来自 `lineup_2v2.analyze(..., split_open=True)`：`yaku` 的键是
`役名(门清)` / `役名(副露)`。`--yaku-by-group` 打开时，每个配置单独一张表：

- 役名去掉后缀、按役种合并；「总数」= 门清 + 副露的达成次数；
- 单元格写成 `总达成次数（其中门清次数）`：全角括号、无空格，门清 0 次也写
  `N（0）`（例：三色同顺 399 次、其中 260 次门清 → `399（260）`）；
- 行按总数降序，总数相同按役名升序；
- 节标题带编号与配置标签，节内先打一行「和了 N 次」当分母口径，表头固定
  `| 役种 | 总数 |`。

格式：

    ### [0] all

    和了 120 次

    | 役种 | 总数 |
    |---|---|
    | 立直 | 97（97） |
    | 三色同顺 | 12（8） |
    | 混一色 | 5（0） |

用法（两个扫参工具都认 `--yaku-by-group`；`quad.py` 里它隐含 `--yaku`）：

    python tools/tune/quad_scan.py --n 1200 --yaku-by-group <配置...>
    python tools/tune/quad.py --n 400 --yaku-by-group all all all all

开关关闭时两个工具都不走这里，输出与以前逐字一致。

## `--yaku-merged`（`quad_scan.py` 的合并宽表）

`merged_lines(acc, n)` 用同一份 `split_open` 计数出两张表（`n` 是总半庄数）：

1. 「役种达成次数（门清 + 副露，不区分）」：**一张宽表**，列为配置编号
   `0..N-1` + `合计`（列标题只写编号，不写配置值）；`和了` 行口径是
   `acc[idx]["wins"]`；每个役的计数 = `merge_yaku` 的 total（门清 + 副露
   合并，单元格只写整数、不带括号）；行按所有配置的合计总数降序、同数按
   役名升序；只列出现过的役。
2. 「食い下がり六役：门清 / 副露拆分」：沿用默认 `split_open` 表的三行格式
   （门清 / 副露 / 副露占比），列标题同样只写配置编号 `0..N-1`。

格式（4 配置的合并宽表示例）：

    ## 役种达成次数（门清 + 副露，不区分）

    每档 32000 座位场（≈ 8000 场对局的份额）；分母见「和了」一行。

    | 役 | 0 | 1 | 2 | 3 | 合计 |
    |---|---|---|---|---|---|
    | **和了** | 120 | 118 | 121 | 119 | 478 |
    | 立直 | 97 | 95 | 99 | 96 | 387 |
    | 混一色 | 5 | 4 | 6 | 5 | 20 |

    ### 食い下がり六役：门清 / 副露拆分

    | 役 | 达成 | 0 | 1 | 2 | 3 |
    |---|---|---|---|---|---|
    | 混一色 | 门清 | ... |
    | 混一色 | 副露 | ... |
    | 混一色 | 副露占比 | ... |

`merged_lines` 是纯函数；`quad_scan.py --yaku-merged` 与 `--yaku-by-group`
互斥。`group_lines` 的旧输出不变。

## `--yaku-merged-pct`（`quad.py` 的合并百分比表）

`merged_pct_lines(acc, n)` 只出一张「门清 + 副露，不区分」的百分比宽表
（列标题为配置编号 `0..N-1` + `合计`）：每役计数仍用 `merge_yaku` 的 total；
单元格 = 该配置该役计数 ÷ 该配置 `wins` × 100%（3 位小数，`wins=0` 写 `—`，
计数 0 写 `0.000%`）；`合计` 列按「所有配置次数合计 ÷ 所有配置 wins 合计」池化。
不输出门清 / 副露拆分表，也不输出「食い下がり六役」拆分表；行按合计次数降序、
同数按役名升序，只列合计次数 > 0 的役。`quad.py --yaku-merged-pct` 调用它。
"""

from __future__ import annotations

from collections import Counter

_CLOSED_SUFFIX = "(门清)"
_OPEN_SUFFIX = "(副露)"

#: 食い下がり六役：名字用 `yaku.score_yaku` 的写法（`混全带幺九` / `一气通贯` /
#: `三色同顺`），不是 `potential.py` 的短名（`混全带` / `一通` / `三色`）。
#: 默认表与 `--yaku-merged` 的拆分表共用这一份，抄错名字只会静默出 0。
SASHI = ("混一色", "清一色", "一气通贯", "三色同顺",
         "混全带幺九", "纯全带幺九")


def merge_yaku(yaku: Counter) -> dict[str, tuple[int, int]]:
    """`{役名(门清): n, 役名(副露): m}` → `{役名: (总数, 门清数)}`。

    `split_open=True` 的计数每个键都带后缀；万一出现无后缀的键（理论上不会），
    也保留：计入总数、不计入门清——不静默丢次数。
    """
    merged: dict[str, tuple[int, int]] = {}
    for key, n in yaku.items():
        if key.endswith(_CLOSED_SUFFIX):
            name = key[:-len(_CLOSED_SUFFIX)]
            total, closed = merged.get(name, (0, 0))
            merged[name] = (total + n, closed + n)
        elif key.endswith(_OPEN_SUFFIX):
            name = key[:-len(_OPEN_SUFFIX)]
            total, closed = merged.get(name, (0, 0))
            merged[name] = (total + n, closed)
        else:
            total, closed = merged.get(key, (0, 0))
            merged[key] = (total + n, closed)
    return merged


def sorted_rows(yaku: Counter) -> list[tuple[str, int, int]]:
    """`[(役名, 总数, 门清数)]`：总数降序，再按役名升序。"""
    return [(name, total, closed)
            for name, (total, closed)
            in sorted(merge_yaku(yaku).items(),
                      key=lambda item: (-item[1][0], item[0]))]


def cell(total: int, closed: int) -> str:
    """「总数」单元格：`总达成次数（其中门清次数）`，全角括号、无空格。"""
    return f"{total}（{closed}）"


def label_of(kw) -> str:
    """配置标签：档位名原样；字段覆盖（dict）取值的逗号串（同旧表头）。"""
    if isinstance(kw, str):
        return kw
    if not kw:
        return "-"
    return ",".join(str(v) for v in kw.values())


def section_lines(index: int, label: str, yaku: Counter, wins: int) -> list[str]:
    """一个配置的一节 markdown 行：`### [编号] 标签` + `和了 N 次` + 两列表。"""
    lines = [f"### [{index}] {label}", "", f"和了 {wins} 次", "",
             "| 役种 | 总数 |", "|---|---|"]
    for name, total, closed in sorted_rows(yaku):
        lines.append(f"| {name} | {cell(total, closed)} |")
    return lines


def group_lines(acc, labels, heading: str = "## 役种达成次数（按配置分组）") -> list[str]:
    """整段「按配置分组」的 markdown 行：`acc[i]` 要有 `yaku` 与 `wins`。"""
    lines = [heading]
    for idx, a in enumerate(acc):
        lines += [""] + section_lines(idx, labels[idx], a["yaku"], a["wins"])
    return lines


def merged_lines(acc, n: int) -> list[str]:
    """整段 `--yaku-merged` 的 markdown 行：合并役种宽表 + 食い下がり拆分表。

    `acc[i]` 要有 `yaku` 与 `wins`；`n` 是总半庄数（只用于说明每档座位场）。
    列标题一律用配置编号 `0..len(acc)-1`，不写配置值。每个役的计数 =
    门清 + 副露合并后的总数（`merge_yaku` 的 total），单元格只写整数。
    行按所有配置的合计总数降序，同数按役名升序；只列出现过的役。
    """
    n_cfg = len(acc)
    ids = [str(i) for i in range(n_cfg)]
    merged = [merge_yaku(a["yaku"]) for a in acc]
    tot: Counter = Counter()
    for m in merged:
        for name, (total, _closed) in m.items():
            tot[name] += total
    lines = [
        "## 役种达成次数（门清 + 副露，不区分）",
        "",
        f"每档 {n * 4 // n_cfg} 座位场（≈ {n // n_cfg} 场对局的份额）；"
        f"分母见「和了」一行。",
        "",
        "| 役 | " + " | ".join(ids) + " | 合计 |",
        "|---|" + "---|" * (n_cfg + 1),
        "| **和了** | " + " | ".join(str(a["wins"]) for a in acc)
        + f" | {sum(a['wins'] for a in acc)} |",
    ]
    for name in sorted(tot, key=lambda x: (-tot[x], x)):
        lines.append(f"| {name} | "
                     + " | ".join(str(m.get(name, (0, 0))[0]) for m in merged)
                     + f" | {tot[name]} |")

    lines += [
        "",
        "### 食い下がり六役：门清 / 副露拆分",
        "",
        "| 役 | 达成 | " + " | ".join(ids) + " |",
        "|---|---|" + "---|" * n_cfg,
    ]
    for name in SASHI:
        for tag in ("门清", "副露"):
            key = f"{name}({tag})"
            lines.append(f"| {name} | {tag} | "
                         + " | ".join(str(a["yaku"].get(key, 0)) for a in acc)
                         + " |")
        share = []
        for a in acc:
            mo = a["yaku"].get(f"{name}(门清)", 0)
            op = a["yaku"].get(f"{name}(副露)", 0)
            share.append(f"{op / (mo + op):.0%}" if mo + op else "-")
        lines.append(f"| {name} | 副露占比 | " + " | ".join(share) + " |")
    return lines


def _pct_cell(count: int, wins: int) -> str:
    """百分比单元格：`count / wins × 100`，3 位小数；`wins=0` 写 `—`。"""
    if not wins:
        return "—"
    return f"{count / wins * 100:.3f}%"


def merged_pct_lines(acc, n: int) -> list[str]:
    """整段 `--yaku-merged-pct` 的 markdown 行：役种合并百分比宽表。

    `acc[i]` 要有 `yaku` 与 `wins`；`n` 是总半庄数（只用于说明每档座位场）。
    每役计数 = `merge_yaku` 的 total（门清 + 副露合并，不区分）；单元格 =
    该配置该役次数 ÷ 该配置 `wins` × 100%（3 位小数，`wins=0` 写 `—`，
    计数 0 写 `0.000%`）；`合计` 列 = 所有配置该役次数合计 ÷ 所有配置
    `wins` 合计 × 100%（池化，不是百分比平均）。行按所有配置合计次数降序、
    同数按役名升序，只列合计次数 > 0 的役。

    纯函数；不输出门清 / 副露拆分表，也不输出食い下がり拆分表。
    """
    n_cfg = len(acc)
    ids = [str(i) for i in range(n_cfg)]
    merged = [merge_yaku(a["yaku"]) for a in acc]
    tot: Counter = Counter()
    for m in merged:
        for name, (total, _closed) in m.items():
            tot[name] += total
    total_wins = sum(a["wins"] for a in acc)
    wins_text = "，".join(f"{idx}={a['wins']}" for idx, a in enumerate(acc))
    lines = [
        "## 役种达成次数百分比（门清 + 副露，不区分；"
        "分母：各配置和了次数 wins）",
        "",
        f"每档 {n * 4 // n_cfg} 座位场（≈ {n // n_cfg} 场对局的份额）。",
        "",
        "| 役 | " + " | ".join(ids) + " | 合计 |",
        "|---|" + "---|" * (n_cfg + 1),
    ]
    for name in sorted((x for x in tot if tot[x] > 0),
                       key=lambda x: (-tot[x], x)):
        cells = []
        for idx, a in enumerate(acc):
            count = merged[idx].get(name, (0, 0))[0]
            cells.append(_pct_cell(count, a["wins"]))
        cells.append(_pct_cell(tot[name], total_wins))
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    lines += [
        "",
        f"分母（各配置和了次数 wins）：{wins_text}，合计={total_wins}。",
        "口径：单元格 = 该配置该役合并达成次数（门清 + 副露，不区分）"
        "÷ 该配置 wins × 100%，保留 3 位小数；wins=0 的配置记 `—`，"
        "计数 0 记 `0.000%`。",
        "`合计` 列 = 所有配置该役次数合计 ÷ 所有配置 wins 合计 × 100%"
        "（池化，不是百分比平均），保留 3 位小数；总 wins=0 时记 `—`。",
        "各役可重复计（同一局可同时成立多役），百分比之和不要求 100%；"
        "只列出现过的役，行按合计次数降序、同数按役名升序。",
    ]
    return lines
