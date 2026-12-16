"""役种报告（`tools/tune/yaku_report.py`）与 quad / quad_scan 的役种开关。

    python tests/test_yaku_report.py

## 钉什么

1. `merge_yaku`：`役名(门清)` / `役名(副露)` 按役名合并成 `(总数, 门清数)`；
   无后缀键计入总数、不计门清（不静默丢次数）。
2. `sorted_rows` / `merged_lines`：行按所有配置的合计总数降序、同数按役名升序。
3. `merged_lines`（`--yaku-merged`）：表头用配置编号 `0..N-1` + `合计`；
   `和了` 行口径是 `acc[idx]["wins"]`；每个役只写门清 + 副露合并后的整数
   （不带括号、不分门清 / 副露）；「食い下がり六役」表沿用默认格式的三行
   （门清 / 副露 / 副露占比），列标题也用编号。
4. `group_lines` 的旧输出逐字不变（`--yaku-by-group` 的格式不许变）。
5. `quad_scan.py` 的 `--yaku-merged` 被当开关解析；与 `--yaku-by-group`
   互斥（中文 `SystemExit`），互斥时不会跑到对局。
6. `merged_pct_lines`（`quad.py --yaku-merged-pct`）：门清 + 副露合并后只出
   百分比宽表、3 位小数（含进位舍入）、`合计` 列池化、`wins=0` 写 `—`、
   不出现拆分表与 `(门清)` / `(副露)` 后缀、排序与 0 次役不列。
7. `quad.py --yaku-merged-pct` 被当开关解析，与 `--yaku` / `--yaku-by-group`
   互斥（中文 `SystemExit`）；只测到配置数 / 互斥校验，不进入对局。
"""

import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "tune"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from yaku_report import (SASHI, group_lines, merge_yaku,  # noqa: E402
                         merged_lines, merged_pct_lines, sorted_rows)

ok = 0
fail = 0


def check(label, got, want):
    global ok, fail
    _fb = fail
    if got == want:
        ok += 1
        print(f"  ok   {label}")
    else:
        fail += 1
        print(f"  FAIL {label}\n         得到 {got!r}\n         期望 {want!r}")
    if fail > _fb and "pytest" in sys.modules:
        raise AssertionError(label)


def _acc4():
    """4 个配置的假 `acc`：混一色(门清)1+副露4+无后缀1 验证三路合并。"""
    return [
        {"wins": 10, "yaku": Counter({
            "立直(门清)": 3, "立直(副露)": 2,
            "混一色(门清)": 1, "混一色(副露)": 4, "混一色": 1,
            "平和(门清)": 2})},
        {"wins": 12, "yaku": Counter({
            "断幺九(门清)": 2, "平和(副露)": 1, "混一色(门清)": 2})},
        {"wins": 8, "yaku": Counter({"混一色(副露)": 3, "立直(门清)": 1})},
        {"wins": 0, "yaku": Counter()},
    ]


def test_merge_yaku():
    c = Counter({"立直(门清)": 3, "立直(副露)": 2,
                 "混一色(门清)": 1, "混一色(副露)": 4, "混一色": 1})
    check("立直合并总数 5（门清 3）", merge_yaku(c)["立直"], (5, 3))
    check("混一色合并总数 6（门清 1；无后缀计入总数、不计门清）",
          merge_yaku(c)["混一色"], (6, 1))
    check("sorted_rows 总数降序（混一色 6 在立直 5 前）",
          sorted_rows(c), [("混一色", 6, 1), ("立直", 5, 3)])
    c2 = Counter({"断幺九(门清)": 2, "平和(门清)": 2})
    check("同数按役名升序（码点：平和 < 断幺九）",
          sorted_rows(c2), [("平和", 2, 2), ("断幺九", 2, 2)])


def test_merged_lines():
    lines = merged_lines(_acc4(), 32000)
    want = [
        "## 役种达成次数（门清 + 副露，不区分）",
        "",
        "每档 32000 座位场（≈ 8000 场对局的份额）；分母见「和了」一行。",
        "",
        "| 役 | 0 | 1 | 2 | 3 | 合计 |",
        "|---|---|---|---|---|---|",
        "| **和了** | 10 | 12 | 8 | 0 | 30 |",
        "| 混一色 | 6 | 2 | 3 | 0 | 11 |",
        "| 立直 | 5 | 0 | 1 | 0 | 6 |",
        "| 平和 | 2 | 1 | 0 | 0 | 3 |",
        "| 断幺九 | 0 | 2 | 0 | 0 | 2 |",
        "",
        "### 食い下がり六役：门清 / 副露拆分",
        "",
        "| 役 | 达成 | 0 | 1 | 2 | 3 |",
        "|---|---|---|---|---|---|",
        "| 混一色 | 门清 | 1 | 2 | 0 | 0 |",
        "| 混一色 | 副露 | 4 | 0 | 3 | 0 |",
        "| 混一色 | 副露占比 | 80% | 0% | 100% | - |",
        "| 清一色 | 门清 | 0 | 0 | 0 | 0 |",
        "| 清一色 | 副露 | 0 | 0 | 0 | 0 |",
        "| 清一色 | 副露占比 | - | - | - | - |",
        "| 一气通贯 | 门清 | 0 | 0 | 0 | 0 |",
        "| 一气通贯 | 副露 | 0 | 0 | 0 | 0 |",
        "| 一气通贯 | 副露占比 | - | - | - | - |",
        "| 三色同顺 | 门清 | 0 | 0 | 0 | 0 |",
        "| 三色同顺 | 副露 | 0 | 0 | 0 | 0 |",
        "| 三色同顺 | 副露占比 | - | - | - | - |",
        "| 混全带幺九 | 门清 | 0 | 0 | 0 | 0 |",
        "| 混全带幺九 | 副露 | 0 | 0 | 0 | 0 |",
        "| 混全带幺九 | 副露占比 | - | - | - | - |",
        "| 纯全带幺九 | 门清 | 0 | 0 | 0 | 0 |",
        "| 纯全带幺九 | 副露 | 0 | 0 | 0 | 0 |",
        "| 纯全带幺九 | 副露占比 | - | - | - | - |",
    ]
    check("merged_lines 整段逐字（表头编号/合并数/排序/拆分三行）",
          lines, want)
    table_rows = [x for x in lines if x.startswith("|")]
    check("表格单元格不带括号、不区分门清 / 副露",
          any(("（" in x or "(" in x) for x in table_rows), False)
    check("六役顺序与默认表一致", list(SASHI),
          ["混一色", "清一色", "一气通贯", "三色同顺",
           "混全带幺九", "纯全带幺九"])


def test_group_lines_unchanged():
    old_acc = [{"wins": 7, "yaku": Counter({
        "立直(门清)": 5, "三色同顺(门清)": 2, "三色同顺(副露)": 1,
        "混一色(副露)": 2})}]
    want = [
        "## 役种达成次数（按配置分组）",
        "",
        "### [0] all",
        "",
        "和了 7 次",
        "",
        "| 役种 | 总数 |",
        "|---|---|",
        "| 立直 | 5（5） |",
        "| 三色同顺 | 3（2） |",
        "| 混一色 | 2（0） |",
    ]
    check("group_lines 旧输出逐字不变", group_lines(old_acc, ["all"]), want)


def _run_main(argv):
    """给 `quad_scan.main()` 喂 argv，只抓 SystemExit 的文本（不跑对局）。"""
    import quad_scan

    old = sys.argv
    try:
        sys.argv = ["quad_scan.py"] + argv
        try:
            quad_scan.main()
            return "（没有抛 SystemExit）"
        except SystemExit as exc:
            return str(exc)
    finally:
        sys.argv = old


def test_quad_scan_switch():
    got = _run_main(["--yaku-merged", "--yaku-by-group",
                     "all", "all", "all", "all"])
    check("--yaku-merged 与 --yaku-by-group 互斥，中文退出说明",
          "--yaku-merged" in got and "--yaku-by-group" in got
          and "只能选一个" in got, True)
    got = _run_main(["--yaku-merged"])
    check("--yaku-merged 被当开关解析（不落进配置列表）",
          "配置数要是 4 的倍数" in got and "给了 0 个" in got, True)


def test_merged_pct_lines():
    lines = merged_pct_lines(_acc4(), 32000)
    want = [
        "## 役种达成次数百分比（门清 + 副露，不区分；分母：各配置和了次数 wins）",
        "",
        "每档 32000 座位场（≈ 8000 场对局的份额）。",
        "",
        "| 役 | 0 | 1 | 2 | 3 | 合计 |",
        "|---|---|---|---|---|---|",
        "| 混一色 | 60.000% | 16.667% | 37.500% | — | 36.667% |",
        "| 立直 | 50.000% | 0.000% | 12.500% | — | 20.000% |",
        "| 平和 | 20.000% | 8.333% | 0.000% | — | 10.000% |",
        "| 断幺九 | 0.000% | 16.667% | 0.000% | — | 6.667% |",
        "",
        "分母（各配置和了次数 wins）：0=10，1=12，2=8，3=0，合计=30。",
        "口径：单元格 = 该配置该役合并达成次数（门清 + 副露，不区分）"
        "÷ 该配置 wins × 100%，保留 3 位小数；wins=0 的配置记 `—`，"
        "计数 0 记 `0.000%`。",
        "`合计` 列 = 所有配置该役次数合计 ÷ 所有配置 wins 合计 × 100%"
        "（池化，不是百分比平均），保留 3 位小数；总 wins=0 时记 `—`。",
        "各役可重复计（同一局可同时成立多役），百分比之和不要求 100%；"
        "只列出现过的役，行按合计次数降序、同数按役名升序。",
    ]
    check("merged_pct_lines 整段逐字（合并/百分比/池化/占位/排序）",
          lines, want)
    text = "\n".join(lines)
    check("门清+副露合并：混一色 6、立直 5、平和 2、断幺九 2（无反斜杠丢失）",
          [x.split("|")[1].strip() for x in lines[6:10]],
          ["混一色", "立直", "平和", "断幺九"])
    simple = ((6 / 10) + (2 / 12) + (3 / 8)) / 3 * 100
    check("合计列池化 11/30=36.667%，不是百分比简单平均 38.056%",
          (lines[6].endswith("| 36.667% |")
           and f"{simple:.3f}%" not in lines[6]), True)
    check("wins=0 的配置列写 —，wins>0 的计数 0 写 0.000%",
          ("| 37.500% | — | 36.667% |" in lines[6]
           and "| 50.000% | 0.000% | 12.500% |" in lines[7]), True)
    check("无 (门清) / (副露) 后缀",
          any(("(门清)" in x or "(副露)" in x
               or "（门清）" in x or "（副露）" in x) for x in lines), False)
    check("无食い下がり拆分表、无副露占比行",
          any(("食い下がり" in x or "副露占比" in x) for x in lines), False)
    cells_ok = True
    for row in lines[6:10]:
        cells = [c.strip() for c in row.strip("|").split("|")]
        cells_ok = cells_ok and len(cells) == 6 and all(
            re.fullmatch(r"\d+\.\d{3}%|—", c) for c in cells[1:])
    check("数据单元格只输出 3 位小数百分比或 —（只列出现过的役）",
          cells_ok, True)
    from fmt_md_tables import process as fmt_process
    _new_text, tables, _changed = fmt_process(text)
    check("新表被 fmt_md_tables 识别为 1 个表格块", tables, 1)


def test_merged_pct_edges():
    acc = [{"wins": 10, "yaku": Counter({
        "立直(门清)": 3, "平和(门清)": 2, "断幺九(门清)": 2,
        "清一色(门清)": 0, "混一色": 0})}]
    lines = merged_pct_lines(acc, 400)
    role_rows = [x for x in lines if x.startswith("| ")
                 and not x.startswith("| 役 |")]
    names = [x.split("|")[1].strip() for x in role_rows]
    check("只列合计次数>0 的役；按次数降序、同数按役名升序（平和 < 断幺九）",
          names, ["立直", "平和", "断幺九"])
    check("0 次的役不出现", any("清一色" in x or "混一色" in x for x in lines),
          False)
    check("计数 0 写 0.000%（wins>0 时）",
          "| 立直 | 30.000% | 30.000% |" in lines, True)

    acc = [{"wins": 3, "yaku": Counter({"立直(门清)": 2})}]
    lines = merged_pct_lines(acc, 400)
    check("2/3 = 66.667%（需要向上舍入的例）",
          "| 立直 | 66.667% | 66.667% |" in lines, True)

    acc = [{"wins": 0, "yaku": Counter({"立直(门清)": 3})},
           {"wins": 5, "yaku": Counter({"立直(门清)": 1})},
           {"wins": 5, "yaku": Counter()}]
    lines = merged_pct_lines(acc, 400)
    check("wins=0 配置写 —（即便有计数也不除零）；合计 4/10=40.000%",
          "| 立直 | — | 20.000% | 0.000% | 40.000% |" in lines, True)

    acc = [{"wins": 0, "yaku": Counter({"立直(门清)": 1})}]
    lines = merged_pct_lines(acc, 400)
    check("全部 wins=0：配置列与合计列都写 —",
          "| 立直 | — | — |" in lines, True)


def _run_quad_main(argv):
    """给 `quad.main()` 喂 argv，只抓 SystemExit 的文本（不跑对局）。"""
    import quad

    old = sys.argv
    try:
        sys.argv = ["quad.py"] + argv
        try:
            quad.main()
            return "（没有抛 SystemExit）"
        except SystemExit as exc:
            return str(exc)
    finally:
        sys.argv = old


def test_quad_merged_pct_switch():
    got = _run_quad_main(["--yaku-merged-pct"])
    check("quad --yaku-merged-pct 被当开关解析（不落进配置列表）",
          "要正好 4 个配置，给了 0 个" in got, True)
    got = _run_quad_main(["--yaku-merged-pct", "--yaku", "all"])
    check("--yaku-merged-pct 与 --yaku 互斥，中文退出说明",
          ("--yaku-merged-pct" in got and "--yaku" in got
           and "互斥" in got and "只能选一个" in got), True)
    got = _run_quad_main(["--yaku-merged-pct", "--yaku-by-group", "all"])
    check("--yaku-merged-pct 与 --yaku-by-group 互斥，中文退出说明",
          ("--yaku-merged-pct" in got and "--yaku-by-group" in got
           and "互斥" in got and "只能选一个" in got), True)
    got = _run_quad_main(["--yaku-merged-pct", "--turns"])
    check("--yaku-merged-pct 与 --turns 可同开（都被当开关）",
          "要正好 4 个配置，给了 0 个" in got, True)
    got = _run_quad_main(["--yaku"])
    check("旧 --yaku 仍被当开关解析、不被新互斥误伤",
          "要正好 4 个配置，给了 0 个" in got, True)


def main() -> int:
    print("── merge_yaku / sorted_rows ──")
    test_merge_yaku()
    print("\n── merged_lines（--yaku-merged）──")
    test_merged_lines()
    print("\n── group_lines（--yaku-by-group，旧格式不变）──")
    test_group_lines_unchanged()
    print("\n── quad_scan --yaku-merged / --yaku-by-group 开关 ──")
    test_quad_scan_switch()
    print("\n── merged_pct_lines（quad --yaku-merged-pct）──")
    test_merged_pct_lines()
    print("\n── merged_pct_lines 边界 ──")
    test_merged_pct_edges()
    print("\n── quad --yaku-merged-pct / 冲突开关 ──")
    test_quad_merged_pct_switch()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试。"""
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
