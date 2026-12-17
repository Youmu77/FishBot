"""全指标模块（`tools/tune/quad_extra.py`）与 `quad.py --full-metrics`。

    python tests/test_quad_extra.py

## 钉什么

1. `bucket_of`：`probe_turn.BUCKETS` 六档边界（1/3、4/6、7/9、10/12、13/15、
   16/99，>99 并入 16+），档名顺序与 `BUCKETS` 一致。
2. `aggregate_yaku_rates`：门清 + 副露合并计数、次数 / wins 率、只列出现过的役、
   按合计次数降序 / 同数役名升序、`wins=0` 的配置率记 `None`（不除零）；
   `3 − 0` 百分点差与种子级配对 t 的数值 / 符号 / 配对种子数，`wins=0` 的
   种子跳过（不按 0）；base / cmp 可换，方向随之反号；单种子 t 保护 0.0。
3. `aggregate_sashi_ratio`：`yaku_report.SASHI` 六役固定顺序、门清 / 副露次数、
   副露占比（副露 ÷（门清 + 副露））、`3 − 0` 占比差与配对 t；该役
   门清 + 副露 = 0 的种子跳过。
4. `aggregate_turn_buckets`：立直 / 和牌（三类合计）/ 和牌按 立直 / 副露 /
   门清 拆分的六档计数、百分比、样本、均值；空样本、缺失 turns、坏数据不崩。
5. `render_full_metrics`：三块表的表头 / 数据行 / 占位 / 口径说明；空样本渲染；
   整段能被 `fmt_md_tables` 识别为 5 个表格块；配置标签里的 `|` 被转义。
6. `--full-metrics` CLI：被当开关解析、不占配置名额；与 `--yaku` /
   `--yaku-by-group` / `--yaku-merged-pct` 互斥（中文 `SystemExit`）；
   与 `--behaviour` / `--turns` 可同开。
7. 端到端 wiring（打桩 `quad.work` + 内联执行器，不真跑对局）：
   `--full-metrics` 隐含 yaku / turns 收集，保留原有 behaviour / turns 两节，
   打出新报告且不重复旧 `--yaku` 大表 / 旧六役拆表；无 flag 时既不收集
   yaku / turns，也不打任何新增 section。
"""

import concurrent.futures
import contextlib
import io
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "tune"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

import quad  # noqa: E402
import quad_extra  # noqa: E402
from probe_turn import BUCKETS  # noqa: E402
from stats import t_stat  # noqa: E402
from yaku_report import SASHI  # noqa: E402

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


_LABELS = ["all", "pen0", "pen1", "pen2"]


def _turns(reach=(), riichi=(), fuuro=(), monchin=()):
    return {"reach": list(reach),
            "hora": {"立直": list(riichi), "副露": list(fuuro),
                     "门清": list(monchin)}}


#: 3 个种子 × 4 配置，cfg_idx 默认 == seat（合成数据，字段口径同 quad.work 的 row）。
#: 种子 102 的 cfg0 wins=0（yaku 空），用来验「分母 wins=0 的种子跳过」。
_SCENARIO = {
    101: {
        0: {"wins": 4,
            "yaku": {"立直(门清)": 2, "混一色(门清)": 1, "混一色(副露)": 1,
                     "三色同顺(门清)": 1, "断幺九(门清)": 2},
            "turns": _turns(reach=[1, 4], riichi=[6], fuuro=[1, 3],
                            monchin=[7])},
        1: {"wins": 2, "yaku": {"立直(门清)": 1, "混一色(副露)": 2},
            "turns": _turns(reach=[3], riichi=[4], monchin=[10])},
        2: {"wins": 5, "yaku": {"立直(门清)": 3, "三色同顺(门清)": 2,
                                "三色同顺(副露)": 1},
            "turns": _turns(reach=[2, 5, 16, 40, 120], riichi=[12],
                            fuuro=[20])},
        3: {"wins": 4, "yaku": {"立直(门清)": 4, "混一色(门清)": 3,
                                "混一色(副露)": 1},
            "turns": _turns(reach=[9], riichi=[13], fuuro=[1], monchin=[15])},
    },
    102: {
        0: {"wins": 0, "yaku": {}, "turns": _turns(reach=[16])},
        1: {"wins": 3, "yaku": {"立直(门清)": 1, "混一色(副露)": 1},
            "turns": _turns(reach=[7], riichi=[7], fuuro=[8])},
        2: {"wins": 1, "yaku": {"立直(门清)": 1},
            "turns": _turns(fuuro=[11], monchin=[12])},
        3: {"wins": 2, "yaku": {"立直(门清)": 1, "混一色(门清)": 1},
            "turns": _turns(reach=[15], riichi=[2], fuuro=[5], monchin=[14])},
    },
    103: {
        0: {"wins": 5, "yaku": {"立直(门清)": 3, "混一色(副露)": 1},
            "turns": _turns(reach=[3, 10], riichi=[10], fuuro=[2],
                            monchin=[13])},
        1: {"wins": 4, "yaku": {"立直(门清)": 2, "混一色(门清)": 1},
            "turns": _turns(fuuro=[6], monchin=[8])},
        2: {"wins": 2, "yaku": {"混一色(副露)": 1},
            "turns": _turns(reach=[6], riichi=[9])},
        3: {"wins": 5, "yaku": {"立直(门清)": 2, "混一色(门清)": 2},
            "turns": _turns(reach=[4], riichi=[3], fuuro=[7], monchin=[11])},
    },
}


def _raw_rows():
    """把 `_SCENARIO` 变成 quad rows：seat == 配置号（3 个种子各 1 场）。"""
    rows = []
    for seed, by_cfg in _SCENARIO.items():
        seats = {seat: (cfg, dict(by_cfg[cfg]))
                 for seat, cfg in enumerate(range(4))}
        rows.append({"seed": seed, "seats": seats})
    return rows


# ── 巡目分档 ────────────────────────────────────────────────────────────────

def test_bucket_of():
    check("档名顺序 = probe_turn.BUCKETS 六档",
          quad_extra.BUCKET_NAMES, tuple(b[0] for b in BUCKETS))
    cases = [(1, "1~3"), (3, "1~3"), (4, "4~6"), (6, "4~6"),
             (7, "7~9"), (9, "7~9"), (10, "10~12"), (12, "10~12"),
             (13, "13~15"), (15, "13~15"), (16, "16+"), (99, "16+"),
             (100, "16+"), (120, "16+")]
    check("六档边界（>99 并入 16+，同 probe_turn._bucket）",
          [quad_extra.bucket_of(t) for t, _b in cases],
          [b for _t, b in cases])


# ── 全役种达成率 ────────────────────────────────────────────────────────────

def test_yaku_rates():
    res = quad_extra.aggregate_yaku_rates(_raw_rows(), _LABELS)
    check("wins 按配置求和", res["wins"], [9, 9, 8, 11])
    check("n_seeds = 3（cfg0 某种子 wins=0 仍算一个种子）", res["n_seeds"], 3)
    check("默认对比 3 − 0", (res["base"], res["cmp"], res["compare"]),
          (0, 3, True))
    check("只列出现过的役，按合计次数降序、同数役名升序",
          [(r["name"], r["total"]) for r in res["rows"]],
          [("立直", 20), ("混一色", 15), ("三色同顺", 4), ("断幺九", 2)])
    by = {r["name"]: r for r in res["rows"]}

    check("立直合并计数（门清 + 副露）", by["立直"]["counts"], [5, 4, 4, 7])
    check("立直率（百分点，3 位小数）",
          [round(x, 3) for x in by["立直"]["rates"]],
          [55.556, 44.444, 50.0, 63.636])
    check("三色同顺计数（门清 2 + 副露 1 合并到 cfg2）",
          by["三色同顺"]["counts"], [1, 0, 3, 0])
    check("混一色计数（cfg0：门清 1 + 副露 2）",
          by["混一色"]["counts"], [3, 4, 1, 7])
    check("wins>0 时计数 0 的率是 0.0 不是 None",
          [round(x, 3) for x in by["三色同顺"]["rates"]],
          [11.111, 0.0, 37.5, 0.0])
    check("断幺九率", [round(x, 3) for x in by["断幺九"]["rates"]],
          [22.222, 0.0, 0.0, 0.0])

    # 立直：种子 101 d=4/4−2/4=+0.5；102 cfg0 wins=0 跳过；103 d=2/5−3/5=−0.2。
    check("立直 3 − 0 差 +15.0pp、配对种子 2（wins=0 的种子跳过、不按 0）",
          (round(by["立直"]["diff_pp"], 6), by["立直"]["n_seeds"]),
          (15.0, 2))
    check("立直 t = t_stat([0.5, −0.2], 0)",
          round(by["立直"]["t"], 9), round(t_stat([0.5, -0.2], 0.0), 9))
    check("立直 t 手算 0.428571", round(by["立直"]["t"], 6), 0.428571)
    # 混一色：101 d=4/4−2/4=+0.5；103 d=2/5−1/5=+0.2 → 均值 0.35 → +35pp。
    check("混一色 3 − 0 差 +35.0pp、t=+2.333333",
          (round(by["混一色"]["diff_pp"], 6),
           round(by["混一色"]["t"], 6), by["混一色"]["n_seeds"]),
          (35.0, 2.333333, 2))
    # 三色同顺：101 d=0/4−1/4=−0.25；103 d=0/5−0/5=0 → 均值 −0.125 → −12.5pp。
    check("三色同顺 3 − 0 差 −12.5pp、t=−1.0",
          (round(by["三色同顺"]["diff_pp"], 6),
           round(by["三色同顺"]["t"], 6), by["三色同顺"]["n_seeds"]),
          (-12.5, -1.0, 2))
    # 断幺九：101 d=0/4−2/4=−0.5；103 d=0 → 均值 −0.25 → −25pp。
    check("断幺九 3 − 0 差 −25.0pp",
          round(by["断幺九"]["diff_pp"], 6), -25.0)

    rev = quad_extra.aggregate_yaku_rates(_raw_rows(), _LABELS, base=3, cmp=0)
    rev_by = {r["name"]: r for r in rev["rows"]}
    check("方向：base=3, cmp=0 时差严格反号（3−0 vs 0−3）",
          [round(rev_by[k]["diff_pp"], 6) for k in ("立直", "混一色")],
          [-15.0, -35.0])

    # 只给 1 个种子：t 的 <2 保护记 0.0，差仍给出，配对种子 1。
    one = quad_extra.aggregate_yaku_rates(_raw_rows()[:1], _LABELS)
    one_r = {r["name"]: r for r in one["rows"]}["立直"]
    check("单种子：差 +50.0pp、t 保护 0.0、配对种子 1",
          (round(one_r["diff_pp"], 6), one_r["t"], one_r["n_seeds"]),
          (50.0, 0.0, 1))


def test_yaku_rates_wins_zero():
    rows = [{"seed": 1, "seats": {
        0: (0, {"wins": 0, "yaku": {"立直(门清)": 1}}),
        1: (1, {"wins": 5, "yaku": {"立直(门清)": 2}}),
        2: (2, {"wins": 5, "yaku": {"立直(门清)": 3}}),
        3: (3, {"wins": 5, "yaku": {"立直(门清)": 4}}),
    }}]
    res = quad_extra.aggregate_yaku_rates(rows, _LABELS)
    r = res["rows"][0]
    check("wins=0 的配置率记 None（不除零、不是 0%）", r["rates"][0], None)
    check("wins=0 的配置计数仍保留", r["counts"][0], 1)
    check("wins=0 的配置不参与配对：n_seeds=0、差 None、t 0.0",
          (r["n_seeds"], r["diff_pp"], r["t"]), (0, None, 0.0))
    check("其余配置率正常（2/5, 3/5, 4/5）",
          [round(x, 3) for x in r["rates"][1:]], [40.0, 60.0, 80.0])

    res2 = quad_extra.aggregate_yaku_rates(
        [{"seed": 1, "seats": {0: (0, {"wins": 4, "yaku": {"立直(门清)": 2}}),
                               1: (1, {"wins": 4, "yaku": {}}),
                               2: (2, {"wins": 4, "yaku": {}}),
                               3: (3, {"wins": 4, "yaku": {"立直(门清)": 4}})}}],
        _LABELS)
    r2 = res2["rows"][0]
    check("单种子且两档 wins>0：差 +50.0pp、t 0.0、配对种子 1",
          (round(r2["diff_pp"], 6), r2["t"], r2["n_seeds"]),
          (50.0, 0.0, 1))


# ── 食い下がり六役 ──────────────────────────────────────────────────────────

def test_sashi_ratio():
    res = quad_extra.aggregate_sashi_ratio(_raw_rows(), _LABELS)
    check("六役顺序与 yaku_report.SASHI 一致",
          [r["name"] for r in res["rows"]], list(SASHI))
    by = {r["name"]: r for r in res["rows"]}

    h = by["混一色"]
    check("混一色门清 / 副露次数", (h["closed"], h["open"]),
          ([1, 1, 0, 6], [2, 3, 1, 1]))
    check("混一色副露占比（百分点）",
          [None if x is None else round(x, 1) for x in h["shares"]],
          [66.7, 75.0, 100.0, 14.3])
    # 101：cfg0 副露占比 0.5、cfg3 0.25 → d=−0.25；103：1.0 vs 0.0 → d=−1.0。
    check("混一色 3 − 0 占比差 −62.5pp、t=−1.666667、配对种子 2",
          (round(h["diff_pp"], 6), round(h["t"], 6), h["n_seeds"]),
          (-62.5, -1.666667, 2))

    s = by["三色同顺"]
    check("三色同顺门清 / 副露次数（cfg2：门清 2 副露 1）",
          (s["closed"], s["open"]), ([1, 0, 2, 0], [0, 0, 1, 0]))
    check("三色同顺占比 [0%, —, 33.3%, —]（total=0 记 None）",
          [None if x is None else round(x, 1) for x in s["shares"]],
          [0.0, None, 33.3, None])
    check("三色同顺 3 − 0 无配对：差 None、t 0.0、n=0（分母为 0 的种子跳过）",
          (s["diff_pp"], s["t"], s["n_seeds"]), (None, 0.0, 0))

    q = by["清一色"]
    check("清一色零样本：次数 0、占比 None、差 None、t 0.0、n 0",
          (q["closed"], q["open"], q["shares"], q["diff_pp"], q["t"],
           q["n_seeds"]),
          ([0, 0, 0, 0], [0, 0, 0, 0], [None] * 4, None, 0.0, 0))
    check("六役合计次数", [r["total"] for r in res["rows"]],
          [15, 0, 0, 4, 0, 0])

    rev = quad_extra.aggregate_sashi_ratio(_raw_rows(), _LABELS,
                                           base=3, cmp=0)
    rh = {r["name"]: r for r in rev["rows"]}["混一色"]
    check("副露占比差 base=3, cmp=0 反号（+62.5pp）",
          round(rh["diff_pp"], 6), 62.5)


# ── 巡目分档分布 ────────────────────────────────────────────────────────────

def _counts_summary(t):
    return [(d["n"], None if d["mean"] is None else round(d["mean"], 4))
            for d in t]


def test_turn_buckets():
    t = quad_extra.aggregate_turn_buckets(_raw_rows(), _LABELS)
    check("六档表头",
          t["buckets"], ["1~3", "4~6", "7~9", "10~12", "13~15", "16+"])
    check("立直样本 / 均值（四档）", _counts_summary(t["reach"]),
          [(5, 6.8), (2, 5.0), (6, 31.5), (3, 9.3333)])
    check("cfg0 立直六档计数",
          t["reach"][0]["counts"],
          {"1~3": 2, "4~6": 1, "7~9": 0, "10~12": 1, "13~15": 0, "16+": 1})
    check("cfg0 立直六档百分比",
          [round(t["reach"][0]["pct"][b], 1) for b in t["buckets"]],
          [40.0, 20.0, 0.0, 20.0, 0.0, 20.0])
    check("cfg2 立直：16 / 40 / 120 都并入 16+（共 3）",
          t["reach"][2]["counts"],
          {"1~3": 1, "4~6": 2, "7~9": 0, "10~12": 0, "13~15": 0, "16+": 3})
    check("cfg3 立直：4~6 / 7~9 / 13~15 三个边界各 1",
          t["reach"][3]["counts"],
          {"1~3": 0, "4~6": 1, "7~9": 1, "10~12": 0, "13~15": 1, "16+": 0})
    check("立直 n=0 的配置没有（样例仅验非空）", t["reach"][0]["pct"]["1~3"],
          40.0)

    check("和牌（立直+副露+门清合计）样本 / 均值", _counts_summary(t["hora"]),
          [(7, 6.0), (6, 7.1667), (5, 12.8), (9, 7.8889)])
    check("cfg0 和牌六档计数",
          t["hora"][0]["counts"],
          {"1~3": 3, "4~6": 1, "7~9": 1, "10~12": 1, "13~15": 1, "16+": 0})
    check("cfg2 和牌六档计数",
          t["hora"][2]["counts"],
          {"1~3": 0, "4~6": 0, "7~9": 1, "10~12": 3, "13~15": 0, "16+": 1})

    wants = {
        "立直": [(2, 8.0), (2, 5.5), (2, 10.5), (3, 6.0)],
        "副露": [(3, 2.0), (2, 7.0), (2, 15.5), (3, 4.3333)],
        "门清": [(2, 10.0), (2, 9.0), (1, 12.0), (3, 13.3333)],
    }
    for kind in quad_extra.HORA_KINDS:
        check(f"和牌类型 {kind} 拆分：样本 / 均值",
              _counts_summary(t["hora_kinds"][kind]), wants[kind])
    check("三类拆分样本之和 = 合计样本",
          [sum(t["hora_kinds"][k][i]["n"] for k in quad_extra.HORA_KINDS)
           for i in range(4)],
          [d["n"] for d in t["hora"]])


def test_turn_buckets_empty_and_missing():
    t = quad_extra.aggregate_turn_buckets([], _LABELS)
    check("空 rows：reach 四档 n=0、mean=None",
          [(d["n"], d["mean"]) for d in t["reach"]], [(0, None)] * 4)
    check("空 rows：hora 四档 n=0、mean=None",
          [(d["n"], d["mean"]) for d in t["hora"]], [(0, None)] * 4)
    check("空 rows：hora 三类拆分也全空",
          all(d["n"] == 0 and d["mean"] is None
              for kind in quad_extra.HORA_KINDS
              for d in t["hora_kinds"][kind]), True)
    check("空 rows：六档计数全 0", t["reach"][0]["counts"],
          {b: 0 for b in t["buckets"]})
    check("空 rows：六档百分比全 None（不除零）", t["reach"][0]["pct"],
          {b: None for b in t["buckets"]})

    rows = [{"seed": 5, "seats": {
        0: (0, {}),
        1: (1, {"turns": None}),
        2: (2, {"turns": {}}),
        3: (3, {"turns": {"reach": [3], "hora": None}}),
        "越界": (4, {"turns": {"reach": [1]}}),
        "坏形状": 5,
        "坏索引": (None, {"turns": {"reach": [1]}}),
        "x": (1, {"turns": {"reach": [2]}}),
    }}]
    t = quad_extra.aggregate_turn_buckets(rows, _LABELS)
    check("缺 turns / 空字典 / turns=None 视作无样本；越界与坏形状忽略",
          [(d["n"], None if d["mean"] is None else round(d["mean"], 4))
           for d in t["reach"]],
          [(0, None), (1, 2.0), (0, None), (1, 3.0)])
    check("hora=None 不崩：hora 全 0",
          [d["n"] for d in t["hora"]], [0, 0, 0, 0])


# ── 渲染 ────────────────────────────────────────────────────────────────────

def test_render_full_metrics():
    res = quad_extra.aggregate_full_metrics(_raw_rows(), _LABELS)
    lines = quad_extra.render_full_metrics(res)
    text = "\n".join(lines)

    check("总标题含 --full-metrics / 种子数 / 画像声明", lines[0],
          "## 全指标报告（--full-metrics；3 个种子；画像指标，不替代战绩主判）")
    for heading in (
        "### 全役种达成率（门清 + 副露合并；分母：各配置和了次数 wins）",
        "### 食い下がり六役：门清 / 副露次数与副露占比",
        "### 巡目分档分布（probe_turn.BUCKETS 六档；单元格 = 计数（占该配置"
        "样本的百分比）；均值按全部事件样本）",
        "#### 立直巡目",
        "#### 和牌巡目（立直 + 副露 + 门清合计）",
        "#### 和牌巡目：按和牌类型拆分",
    ):
        check(f"小节标题：{heading[:24]}…", heading in lines, True)
    H_YAKU = "### 全役种达成率（门清 + 副露合并；分母：各配置和了次数 wins）"
    H_SASHI = "### 食い下がり六役：门清 / 副露次数与副露占比"
    H_TURNS = ("### 巡目分档分布（probe_turn.BUCKETS 六档；单元格 = 计数（占该配置"
               "样本的百分比）；均值按全部事件样本）")
    H_SPLIT = "#### 和牌巡目：按和牌类型拆分"
    yaku_lines = lines[lines.index(H_YAKU):lines.index(H_SASHI)]
    sashi_lines = lines[lines.index(H_SASHI):lines.index(H_TURNS)]
    yaku_data = [x for x in yaku_lines
                 if x.startswith("| ") and not x.startswith("| 役 |")]
    sashi_data = [x for x in sashi_lines
                  if x.startswith("| ") and not x.startswith("| 役 |")]
    split_at = lines.index(H_SPLIT)
    split_rows = []
    for x in lines[split_at + 1:]:
        if x.startswith("|"):
            split_rows.append(x)
        elif split_rows:
            break
    split_data = split_rows[2:]          # 去掉表头与分隔行

    # ── 全役种达成率表 ──
    check("yaku 表头（4 配置 次数 / 率 + 3−0 差 / t / 配对种子）",
          "| 役 | 0 次 | 0 率 | 1 次 | 1 率 | 2 次 | 2 率 | 3 次 | 3 率 | "
          "3 − 0 差 (pp) | t | 配对种子 |" in lines, True)
    for line in (
        "| 立直 | 5 | 55.556% | 4 | 44.444% | 4 | 50.000% | 7 | 63.636% | "
        "+15.000 | +0.43 | 2 |",
        "| 混一色 | 3 | 33.333% | 4 | 44.444% | 1 | 12.500% | 7 | 63.636% | "
        "+35.000 | +2.33 | 2 |",
        "| 三色同顺 | 1 | 11.111% | 0 | 0.000% | 3 | 37.500% | 0 | 0.000% | "
        "-12.500 | -1.00 | 2 |",
        "| 断幺九 | 2 | 22.222% | 0 | 0.000% | 0 | 0.000% | 0 | 0.000% | "
        "-25.000 | -1.00 | 2 |",
    ):
        check(f"yaku 行：{line[:18]}…", line in lines, True)
    check("wins 分母行",
          "分母（各配置和了次数 wins）：0=9，1=9，2=8，3=11，合计=37。"
          in lines, True)
    check("yaku 行序：按合计次数降序",
          [x.split("|")[1].strip() for x in yaku_data],
          ["立直", "混一色", "三色同顺", "断幺九"])

    # ── 食い下がり六役表 ──
    check("六役表头（每配置 门清 / 副露 / 副露占比 + 3−0 差 / t / 配对种子）",
          "| 役 | 0 门清 | 0 副露 | 0 副露占比 | 1 门清 | 1 副露 | 1 副露占比 | "
          "2 门清 | 2 副露 | 2 副露占比 | 3 门清 | 3 副露 | 3 副露占比 | "
          "3 − 0 占比差 (pp) | t | 配对种子 |" in lines, True)
    for line in (
        "| 混一色 | 1 | 2 | 66.7% | 1 | 3 | 75.0% | 0 | 1 | 100.0% | "
        "6 | 1 | 14.3% | -62.50 | -1.67 | 2 |",
        "| 清一色 | 0 | 0 | — | 0 | 0 | — | 0 | 0 | — | 0 | 0 | — | "
        "— | — | 0 |",
        "| 三色同顺 | 1 | 0 | 0.0% | 0 | 0 | — | 2 | 1 | 33.3% | "
        "0 | 0 | — | — | — | 0 |",
    ):
        check(f"六役行：{line[:18]}…", line in lines, True)
    check("六役表按 SASHI 顺序排（混一色 … 纯全带幺九）",
          [x.split("|")[1].strip() for x in sashi_data],
          list(SASHI))

    # ── 巡目分档表 ──
    check("立直分档表头",
          "| # | 配置 | 1~3 | 4~6 | 7~9 | 10~12 | 13~15 | 16+ | 样本 | 均值 |"
          in lines, True)
    check("和牌拆分表头",
          "| 类型 | # | 配置 | 1~3 | 4~6 | 7~9 | 10~12 | 13~15 | 16+ | "
          "样本 | 均值 |" in lines, True)
    for line in (
        "| 0 | all | 2（40.0%） | 1（20.0%） | 0（0.0%） | 1（20.0%） | "
        "0（0.0%） | 1（20.0%） | 5 | 6.80 |",
        "| 1 | pen0 | 1（50.0%） | 0（0.0%） | 1（50.0%） | 0（0.0%） | "
        "0（0.0%） | 0（0.0%） | 2 | 5.00 |",
        "| 2 | pen1 | 1（16.7%） | 2（33.3%） | 0（0.0%） | 0（0.0%） | "
        "0（0.0%） | 3（50.0%） | 6 | 31.50 |",
        "| 3 | pen2 | 0（0.0%） | 1（33.3%） | 1（33.3%） | 0（0.0%） | "
        "1（33.3%） | 0（0.0%） | 3 | 9.33 |",
        "| 0 | all | 3（42.9%） | 1（14.3%） | 1（14.3%） | 1（14.3%） | "
        "1（14.3%） | 0（0.0%） | 7 | 6.00 |",
        "| 1 | pen0 | 0（0.0%） | 2（33.3%） | 3（50.0%） | 1（16.7%） | "
        "0（0.0%） | 0（0.0%） | 6 | 7.17 |",
        "| 2 | pen1 | 0（0.0%） | 0（0.0%） | 1（20.0%） | 3（60.0%） | "
        "0（0.0%） | 1（20.0%） | 5 | 12.80 |",
        "| 3 | pen2 | 3（33.3%） | 1（11.1%） | 1（11.1%） | 1（11.1%） | "
        "3（33.3%） | 0（0.0%） | 9 | 7.89 |",
        "| 立直 | 0 | all | 0（0.0%） | 1（50.0%） | 0（0.0%） | "
        "1（50.0%） | 0（0.0%） | 0（0.0%） | 2 | 8.00 |",
        "| 副露 | 0 | all | 3（100.0%） | 0（0.0%） | 0（0.0%） | "
        "0（0.0%） | 0（0.0%） | 0（0.0%） | 3 | 2.00 |",
        "| 门清 | 0 | all | 0（0.0%） | 0（0.0%） | 1（50.0%） | "
        "0（0.0%） | 1（50.0%） | 0（0.0%） | 2 | 10.00 |",
        "| 立直 | 3 | pen2 | 2（66.7%） | 0（0.0%） | 0（0.0%） | "
        "0（0.0%） | 1（33.3%） | 0（0.0%） | 3 | 6.00 |",
        "| 副露 | 3 | pen2 | 1（33.3%） | 1（33.3%） | 1（33.3%） | "
        "0（0.0%） | 0（0.0%） | 0（0.0%） | 3 | 4.33 |",
        "| 门清 | 2 | pen1 | 0（0.0%） | 0（0.0%） | 0（0.0%） | "
        "1（100.0%） | 0（0.0%） | 0（0.0%） | 1 | 12.00 |",
    ):
        check(f"巡目行：{line[:22]}…", line in lines, True)
    check("和牌三类拆分共 3 × 4 = 12 行",
          len(split_data), 12)
    check("拆分表第一列按 立直 / 副露 / 门清 分组",
          [x.split("|")[1].strip() for x in split_data],
          ["立直"] * 4 + ["副露"] * 4 + ["门清"] * 4)

    # ── 口径说明与不重复旧表 ──
    for phrase in (
        "`|t| > 2` 才分得开", "不替代战绩主判", "种子级配对", "不按 0",
        "wins=0", "`16+` 含 100 以上", "`ankan` 不算破门清",
        "自摸含本次，荣和取上次摸牌", "门清 + 副露 = 0 的配置记 `—`",
    ):
        check(f"口径说明含：{phrase}", phrase in text, True)
    check("不再出现 (门清) / (副露) 旧键后缀",
          any(("(门清)" in x or "(副露)" in x) for x in lines), False)
    check("不出现旧 --yaku 大表 / 旧六役拆表标题",
          ("## 役种达成次数（`split_open`" in text
           or "### 食い下がり六役：门清 / 副露拆分" in text), False)

    from fmt_md_tables import process as fmt_process
    _new_text, tables, _changed = fmt_process(text)
    check("整段渲染被 fmt_md_tables 识别为 5 个表格块", tables, 5)


def test_render_empty_and_escape():
    res = quad_extra.aggregate_full_metrics([], _LABELS)
    lines = quad_extra.render_full_metrics(res)
    text = "\n".join(lines)
    check("空 rows：标题 0 个种子", lines[0],
          "## 全指标报告（--full-metrics；0 个种子；画像指标，不替代战绩主判）")
    H_YAKU = "### 全役种达成率（门清 + 副露合并；分母：各配置和了次数 wins）"
    H_SASHI = "### 食い下がり六役：门清 / 副露次数与副露占比"
    yaku_lines = lines[lines.index(H_YAKU):lines.index(H_SASHI)]
    check("空 rows：yaku 表无数据行（只有表头）",
          [x for x in yaku_lines
           if x.startswith("| ") and not x.startswith("| 役 |")], [])
    check("空 rows：wins 分母全 0",
          "分母（各配置和了次数 wins）：0=0，1=0，2=0，3=0，合计=0。"
          in lines, True)
    check("空 rows：六役行全零 + 占比 / 差占位",
          "| 混一色 | 0 | 0 | — | 0 | 0 | — | 0 | 0 | — | 0 | 0 | — | "
          "— | — | 0 |" in lines, True)
    check("空 rows：立直分档整行 —",
          "| 0 | all | — | — | — | — | — | — | 0 | — |" in lines, True)
    check("空 rows：和牌分档整行 —",
          lines.count("| 0 | all | — | — | — | — | — | — | 0 | — |"), 2)
    check("空 rows：和牌拆分整行 —",
          "| 立直 | 0 | all | — | — | — | — | — | — | 0 | — |" in lines,
          True)
    split_at = lines.index("#### 和牌巡目：按和牌类型拆分")
    split_rows = []
    for x in lines[split_at + 1:]:
        if x.startswith("|"):
            split_rows.append(x)
        elif split_rows:
            break
    check("空 rows：拆分行数仍为 12", len(split_rows) - 2, 12)
    check("空 rows：仍写出口径说明", "不替代战绩主判" in text, True)

    labels = ["a|b", "c", "d", "e"]
    res = quad_extra.aggregate_full_metrics(_raw_rows(), labels)
    lines = quad_extra.render_full_metrics(res)
    check("配置标签里的 | 被转义",
          any("a\\|b" in x for x in lines), True)
    check("未转义的 a|b 不出现", any("| a|b |" in x for x in lines), False)
    from fmt_md_tables import process as fmt_process
    _new_text, tables, _changed = fmt_process("\n".join(lines))
    check("转义后仍是 5 个表格块", tables, 5)


# ── --full-metrics CLI 开关（只到配置数 / 互斥校验，不进入对局）─────────────

def _run_quad_main(argv):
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


def test_full_metrics_cli_switch():
    got = _run_quad_main(["--full-metrics"])
    check("--full-metrics 被当开关解析（不落进配置列表）",
          "要正好 4 个配置，给了 0 个" in got, True)
    got = _run_quad_main(["--full-metrics", "all", "all", "all"])
    check("--full-metrics 不占配置名额（给 3 个报 3 个）",
          "要正好 4 个配置，给了 3 个" in got, True)
    got = _run_quad_main(["--full-metrics", "--behaviour", "--turns"])
    check("--full-metrics 与 --behaviour / --turns 可同开（都当开关）",
          "要正好 4 个配置，给了 0 个" in got, True)
    for flag in ("--yaku", "--yaku-by-group", "--yaku-merged-pct"):
        got = _run_quad_main(["--full-metrics", flag, "all"])
        check(f"--full-metrics 与 {flag} 互斥，中文退出说明",
              ("--full-metrics" in got and flag in got
               and "互斥" in got and "只能选一个" in got), True)
    got = _run_quad_main(["--yaku", "--full-metrics", "all"])
    check("反序 --yaku --full-metrics 也互斥（仍是中文退出）",
          ("--full-metrics" in got and "--yaku" in got
           and "互斥" in got), True)


# ── 端到端 wiring：内联执行器 + 打桩 quad.work（不真跑对局）─────────────────

#: `--n 3 --seed 101 --step 26` 的 job 种子 → `_SCENARIO` 里的种子。
_SCENARIO_SEED_OF = {101: 101, 127: 102, 153: 103}


class _InlineFuture:
    def __init__(self, value):
        self._value = value

    def result(self):
        return self._value


class _InlinePool:
    """同步执行 submit(fn, job) 的假执行器（替代 ProcessPoolExecutor）。"""

    def __init__(self, max_workers=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def submit(self, fn, job):
        return _InlineFuture(fn(job))


def _run_quad_main_inline(argv):
    """进程内跑 `quad.main()`：内联执行器 + 打桩 `quad.work`；返回 (stdout, calls)。"""
    calls = []

    def fake_work(task):
        seed, seat_cfg = task[0], task[1]
        want_yaku = bool(task[2]) if len(task) > 2 else False
        want_turns = bool(task[3]) if len(task) > 3 else False
        calls.append({"seed": seed, "yaku": want_yaku, "turns": want_turns})
        by_cfg = _SCENARIO[_SCENARIO_SEED_OF[seed]]
        seats = {}
        for seat, (_cfg, cfg_idx) in seat_cfg.items():
            d = by_cfg[cfg_idx]
            rank = 1 + (cfg_idx + seed) % 4
            row = {"rank": rank, "reward": [65, 15, -25, -55][rank - 1],
                   "score": 30000, "wins": d["wins"], "deals": 0,
                   "riichis": 0, "melds": 0, "kans": 0, "kyoku": 6,
                   "m1": 0, "m2": 0, "m3": 0, "win_pts": 0}
            if want_yaku:
                row["yaku"] = dict(d["yaku"])
            if want_turns:
                row["turns"] = d["turns"]
            seats[seat] = (cfg_idx, row)
        return {"seed": seed, "bad": 0, "errs": [], "illegal": 0,
                "seats": seats}

    old_argv = sys.argv
    old_work = quad.work
    old_pool = concurrent.futures.ProcessPoolExecutor
    old_wait = concurrent.futures.wait
    buf = io.StringIO()
    try:
        sys.argv = (["quad.py", "--n", "3", "--seed", "101", "--step", "26"]
                    + argv)
        quad.work = fake_work
        concurrent.futures.ProcessPoolExecutor = _InlinePool
        concurrent.futures.wait = lambda fs, **kw: (set(fs), set())
        with contextlib.redirect_stdout(buf):
            rc = quad.main()
        return buf.getvalue(), calls, rc
    finally:
        sys.argv = old_argv
        quad.work = old_work
        concurrent.futures.ProcessPoolExecutor = old_pool
        concurrent.futures.wait = old_wait


def test_full_metrics_end_to_end():
    out, calls, rc = _run_quad_main_inline(
        ["--full-metrics", "all", "all", "all", "all"])
    check("--full-metrics 正常返回 0", rc, 0)
    check("3 个 job 都开了 yaku 与 turns 收集（隐含 --yaku / --turns）",
          [(c["yaku"], c["turns"]) for c in calls], [(True, True)] * 3)
    check("保留原有行为画像 section",
          "## 行为画像（--behaviour；" in out, True)
    check("保留原有巡目探针 section",
          "## 巡目探针（--turns；" in out, True)
    check("打出全指标报告（n_seeds=3）",
          "## 全指标报告（--full-metrics；3 个种子；画像指标，不替代战绩主判）"
          in out, True)
    for line in (
        "| 立直 | 5 | 55.556% | 4 | 44.444% | 4 | 50.000% | 7 | 63.636% | "
        "+15.000 | +0.43 | 2 |",
        "| 混一色 | 1 | 2 | 66.7% | 1 | 3 | 75.0% | 0 | 1 | 100.0% | "
        "6 | 1 | 14.3% | -62.50 | -1.67 | 2 |",
        "| 0 | all | 2（40.0%） | 1（20.0%） | 0（0.0%） | 1（20.0%） | "
        "0（0.0%） | 1（20.0%） | 5 | 6.80 |",
    ):
        check(f"端到端输出行：{line[:20]}…", line in out, True)
    check("新报告不重复旧 --yaku 大表 / 旧六役拆表",
          ("## 役种达成次数（`split_open`，门清 / 副露分开）" in out
           or "### 食い下がり六役：门清 / 副露拆分" in out), False)

    out0, calls0, rc0 = _run_quad_main_inline(["all", "all", "all", "all"])
    check("无 flag 正常返回 0", rc0, 0)
    check("无 flag 不收集 yaku / turns",
          [(c["yaku"], c["turns"]) for c in calls0], [(False, False)] * 3)
    check("无 flag 输出不含任何可选 section",
          [s for s in ("全指标报告", "行为画像", "巡目探针",
                       "役种达成次数", "食い下がり") if s in out0], [])
    check("无 flag 仍打主表（含「顺位」表头）",
          "| # | 顺位 | t | 奖励 | t | 点数 | 和了 | 打点 | 放铳 | 立直 | "
          "鸣牌 | 杠 | 满1 | 满2 | 满3 |" in out0, True)


def main() -> int:
    print("── bucket_of（六档边界）──")
    test_bucket_of()
    print("\n── aggregate_yaku_rates（全役种达成率）──")
    test_yaku_rates()
    test_yaku_rates_wins_zero()
    print("\n── aggregate_sashi_ratio（食い下がり六役）──")
    test_sashi_ratio()
    print("\n── aggregate_turn_buckets（巡目分档）──")
    test_turn_buckets()
    test_turn_buckets_empty_and_missing()
    print("\n── render_full_metrics（渲染 / 空样本 / 转义）──")
    test_render_full_metrics()
    test_render_empty_and_escape()
    print("\n── --full-metrics CLI 开关 ──")
    test_full_metrics_cli_switch()
    print("\n── 端到端 wiring（内联执行器 + 打桩 work）──")
    test_full_metrics_end_to_end()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试。"""
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
