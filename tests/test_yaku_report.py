"""役种报告（`tools/tune/yaku_report.py`）与 `quad_scan.py --yaku-merged` 开关。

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
"""

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "tune"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from yaku_report import (SASHI, group_lines, merge_yaku,  # noqa: E402
                         merged_lines, sorted_rows)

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


def main() -> int:
    print("── merge_yaku / sorted_rows ──")
    test_merge_yaku()
    print("\n── merged_lines（--yaku-merged）──")
    test_merged_lines()
    print("\n── group_lines（--yaku-by-group，旧格式不变）──")
    test_group_lines_unchanged()
    print("\n── quad_scan --yaku-merged / --yaku-by-group 开关 ──")
    test_quad_scan_switch()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试。"""
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
