"""巡目探针（`probe_turn.scan_events_by_seat` / `quad.py --turns`）与主表打点列。

    python tests/test_quad_turns.py

## 钉什么

1. `scan_events_by_seat`：座位归属（4 个真实 actor）、reach 无 hora 仍记样本、
   立直 / 副露 / 门清三类和牌、`ankan` 不算副露、`chi`/`pon`/`minkan` 算副露、
   `start_kyoku` 重置、`tsumo=0` 不计（但保留旧版 `riichi.add` 细节）、非法 actor 忽略。
2. `scan_events` 与旧实现逐位一致（含事件顺序），并与按座位版合并样本一致。
3. `quad.aggregate_turn_probe`：全局样本数 / 均值（和牌 = 三类合计）、种子级两两
   配对差符号 `j − i` 与 `t_stat(d, 0)`、缺失种子跳过并报配对种子数、同种子同配置
   跨场先求均值、配置 / 座位映射。
4. `quad.render_turn_probe`：单独一节、四档标签、表头「平均立直巡目 / 平均和牌巡目」、
   配对种子数、口径与判据说明。
5. `quad.work`：`--turns` 时取一次日志并只回传每座样本（不含 `mjai_log`），
   旧 2 / 3 元组仍兼容，`--yaku` 与 `--turns` 同开只取一次日志。
6. 主表「打点」列：`SIDE` 含 `win_pts`、平均打点公式与 `wins=0` 边界、
   表头 / 分隔行列数。
7. `--turns` CLI 被当开关解析（只测配置数校验，不触发对局）。
"""

import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "tune"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from probe_turn import scan_events, scan_events_by_seat  # noqa: E402
from stats import t_stat  # noqa: E402
import quad  # noqa: E402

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


# ── probe_turn：旧实现参考与事件流构造 ──────────────────────────────────────

def _legacy_scan_events(events):
    """改动前的旧实现，仅用来逐位对比 `scan_events` 的输出。"""
    reach_turns = []
    hora = {"立直": [], "副露": [], "门清": []}
    n_tsumo = [0, 0, 0, 0]
    riichi = set()
    open_hand = set()
    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            n_tsumo = [0, 0, 0, 0]
            riichi = set()
            open_hand = set()
        elif t == "tsumo":
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                n_tsumo[a] += 1
        elif t == "reach":
            a = ev.get("actor")
            riichi.add(a)
            if isinstance(a, int) and 0 <= a < 4 and n_tsumo[a] > 0:
                reach_turns.append(n_tsumo[a])
        elif t in ("chi", "pon", "minkan"):
            a = ev.get("actor")
            if isinstance(a, int):
                open_hand.add(a)
        elif t == "hora":
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4 and n_tsumo[a] > 0:
                if a in riichi:
                    hora["立直"].append(n_tsumo[a])
                elif a in open_hand:
                    hora["副露"].append(n_tsumo[a])
                else:
                    hora["门清"].append(n_tsumo[a])
    return reach_turns, hora


def _merge_by_seat(by_seat):
    """把按座位版按座位顺序简单拼接（只用于比较样本多重集）。"""
    reach = []
    hora = {"立直": [], "副露": [], "门清": []}
    for seat in by_seat:
        reach.extend(seat["reach"])
        for k in hora:
            hora[k].extend(seat["hora"][k])
    return reach, hora


def _ev(kind, actor=None):
    ev = {"type": kind}
    if actor is not None:
        ev["actor"] = actor
    return ev


def _tsumo(actor):
    return {"type": "tsumo", "actor": actor}


def _empty_seat():
    return {"reach": [], "hora": {"立直": [], "副露": [], "门清": []}}


def _check_merge_matches(events, by_seat):
    got_reach, got_hora = scan_events(events)
    m_reach, m_hora = _merge_by_seat(by_seat)
    check("scan_events 与按座位版合并：reach 样本一致（排序）",
          sorted(got_reach), sorted(m_reach))
    for k in ("立直", "副露", "门清"):
        check(f"scan_events 与按座位版合并：hora[{k}] 一致（排序）",
              sorted(got_hora[k]), sorted(m_hora[k]))


def test_probe_empty():
    by_seat = scan_events_by_seat([])
    want = [{"reach": [], "hora": {"立直": [], "副露": [], "门清": []}}
            for _ in range(4)]
    check("按座位版空流：长度 4 且每座空样本", by_seat, want)
    check("按座位版各座不共享列表", by_seat[0]["reach"] is by_seat[1]["reach"],
          False)
    a = scan_events_by_seat([])
    a[0]["reach"].append(9)
    b = scan_events_by_seat([])
    check("两次调用互不污染", b[0]["reach"], [])
    reach, hora = scan_events([])
    check("scan_events 空流：reach 空", reach, [])
    check("scan_events 空流：hora 三桶空", hora,
          {"立直": [], "副露": [], "门清": []})


def _main_events():
    return [
        _ev("start_kyoku"),
        *[_tsumo(0) for _ in range(4)],
        _ev("reach", 0), _ev("hora", 0),
        _ev("start_kyoku"),
        _tsumo(1), _tsumo(1),
        _ev("pon", 1), _ev("hora", 1),
        _ev("start_kyoku"),
        *[_tsumo(2) for _ in range(3)],
        _ev("ankan", 2), _ev("hora", 2),
        _ev("start_kyoku"),
        *[_tsumo(3) for _ in range(5)],
        _ev("reach", 3),
    ]


def test_probe_by_seat():
    events = _main_events()
    by_seat = scan_events_by_seat(events)
    check("四座真实 actor：总长度 4", len(by_seat), 4)
    check("座位 0：立直宣言 + 立直和牌（回合计第 4 次摸牌）", by_seat[0],
          {"reach": [4], "hora": {"立直": [4], "副露": [], "门清": []}})
    check("座位 1：pon 后和牌归副露", by_seat[1],
          {"reach": [], "hora": {"立直": [], "副露": [2], "门清": []}})
    check("座位 2：ankan 后和牌仍门清", by_seat[2],
          {"reach": [], "hora": {"立直": [], "副露": [], "门清": [3]}})
    check("座位 3：reach 无 hora 仍记立直样本", by_seat[3],
          {"reach": [5], "hora": {"立直": [], "副露": [], "门清": []}})
    check("scan_events 与旧实现逐位一致",
          scan_events(events), _legacy_scan_events(events))
    _check_merge_matches(events, by_seat)


def test_open_kinds_and_ankan():
    events = [
        _ev("start_kyoku"), _tsumo(1), _ev("chi", 1), _ev("hora", 1),
        _ev("start_kyoku"), _tsumo(2), _tsumo(2), _ev("minkan", 2),
        _ev("hora", 2),
        _ev("start_kyoku"), _tsumo(3), _tsumo(3), _ev("ankan", 3),
        _ev("hora", 3),
    ]
    by_seat = scan_events_by_seat(events)
    check("chi 算副露", by_seat[1]["hora"],
          {"立直": [], "副露": [1], "门清": []})
    check("minkan 算副露", by_seat[2]["hora"],
          {"立直": [], "副露": [2], "门清": []})
    check("ankan 不算副露（门清）", by_seat[3]["hora"],
          {"立直": [], "副露": [], "门清": [2]})
    check("open_hand 事件流：旧接口逐位一致",
          scan_events(events), _legacy_scan_events(events))
    _check_merge_matches(events, by_seat)


def test_start_kyoku_reset():
    events = [
        _ev("start_kyoku"),
        _tsumo(0), _tsumo(0), _tsumo(0),
        _ev("reach", 0), _ev("hora", 0),
        _tsumo(1), _tsumo(1), _ev("chi", 1), _ev("hora", 1),
        _ev("start_kyoku"),
        _tsumo(0), _ev("hora", 0),
        _tsumo(1), _ev("hora", 1),
    ]
    by_seat = scan_events_by_seat(events)
    check("重置后座位 0：计数/立直归零，第二局门清 1", by_seat[0],
          {"reach": [3], "hora": {"立直": [3], "副露": [], "门清": [1]}})
    check("重置后座位 1：计数/副露归零，第二局门清 1", by_seat[1],
          {"reach": [], "hora": {"立直": [], "副露": [2], "门清": [1]}})
    check("重置事件流：旧接口逐位一致",
          scan_events(events), _legacy_scan_events(events))
    _check_merge_matches(events, by_seat)


def test_zero_tsumo():
    events = [
        _ev("start_kyoku"),
        {"type": "reach", "actor": 0},
        {"type": "hora", "actor": 0},
        {"type": "reach", "actor": 1},
        _tsumo(1),
        {"type": "hora", "actor": 1},
        _ev("start_kyoku"),
        _tsumo(2), _ev("reach", 2), _ev("hora", 2),
    ]
    by_seat = scan_events_by_seat(events)
    check("tsumo=0 的 reach/hora 不计（座位 0）", by_seat[0], _empty_seat())
    check("tsumo=0 的 reach 不记样本（座位 1）", by_seat[1]["reach"], [])
    check("tsumo=0 时旧的 riichi.add 仍保留：之后和牌按立直归类（座位 1）",
          by_seat[1]["hora"], {"立直": [1], "副露": [], "门清": []})
    check("正常立直和牌（座位 2）", by_seat[2],
          {"reach": [1], "hora": {"立直": [1], "副露": [], "门清": []}})
    check("tsumo=0 事件流：旧接口逐位一致",
          scan_events(events), _legacy_scan_events(events))
    _check_merge_matches(events, by_seat)


def test_invalid_actor():
    events = [
        _ev("start_kyoku"),
        {"type": "tsumo", "actor": 4},
        {"type": "tsumo", "actor": -1},
        {"type": "tsumo", "actor": None},
        {"type": "tsumo", "actor": "0"},
        {"type": "reach", "actor": 4},
        {"type": "reach", "actor": -1},
        {"type": "reach", "actor": None},
        {"type": "hora", "actor": 4},
        {"type": "hora", "actor": -1},
        {"type": "hora", "actor": None},
        {"type": "chi", "actor": None},
        {"type": "pon", "actor": "x"},
        {"type": "minkan", "actor": None},
        _tsumo(0),
        {"type": "hora", "actor": 0},
    ]
    by_seat = scan_events_by_seat(events)
    check("非法 actor 不崩、不占座位样本", by_seat[0],
          {"reach": [], "hora": {"立直": [], "副露": [], "门清": [1]}})
    check("其余座位仍为空", by_seat[1:],
          [_empty_seat() for _ in range(3)])
    check("非法 actor 事件流：旧接口逐位一致",
          scan_events(events), _legacy_scan_events(events))
    _check_merge_matches(events, by_seat)


def test_interleaved_order():
    events = [
        _ev("start_kyoku"),
        _tsumo(0), _tsumo(1), _tsumo(1),
        _tsumo(2), _tsumo(2), _tsumo(2),
        _ev("reach", 2), _ev("reach", 0), _ev("reach", 1),
        _ev("hora", 2), _ev("hora", 0), _ev("hora", 1),
    ]
    by_seat = scan_events_by_seat(events)
    check("按座位版：座位 0 的 reach", by_seat[0]["reach"], [1])
    check("按座位版：座位 1 的 reach", by_seat[1]["reach"], [2])
    check("按座位版：座位 2 的 reach", by_seat[2]["reach"], [3])
    check("旧接口保持事件顺序（不是座位顺序）",
          scan_events(events)[0], [3, 1, 2])
    check("旧接口 hora 也保持事件顺序", scan_events(events)[1]["立直"],
          [3, 1, 2])
    check("交错事件流：旧接口逐位一致",
          scan_events(events), _legacy_scan_events(events))
    _check_merge_matches(events, by_seat)


# ── quad.aggregate_turn_probe / render_turn_probe ───────────────────────────

_LABELS = ["pen0", "pen02", "pen04", "pen08"]


def _turns(reach=(), riichi=(), fuuro=(), monchin=()):
    return {"reach": list(reach),
            "hora": {"立直": list(riichi), "副露": list(fuuro),
                     "门清": list(monchin)}}


def _row(seed, seat_map):
    return {"seed": seed,
            "seats": {seat: (idx, {"turns": turns})
                      for seat, (idx, turns) in seat_map.items()}}


def _scenario_a():
    """2 个种子；配置 0/1 每种子都有 reach，配置 2 缺种子 1，配置 3 缺种子 1 全部。"""
    rows = [
        _row(1, {
            0: (0, _turns(reach=[2, 4], riichi=[5], fuuro=[3], monchin=[4])),
            1: (1, _turns(reach=[4, 6], riichi=[6], fuuro=[5], monchin=[7])),
            2: (2, _turns(monchin=[8])),
            3: (3, _turns()),
        }),
        _row(2, {
            0: (2, _turns(reach=[10], riichi=[11], fuuro=[12], monchin=[13])),
            1: (0, _turns(reach=[6], riichi=[7], fuuro=[8], monchin=[9])),
            2: (1, _turns(reach=[9], riichi=[10], fuuro=[11], monchin=[12])),
            3: (3, _turns(monchin=[14])),
        }),
    ]
    return quad.aggregate_turn_probe(rows, _LABELS)


def test_aggregate_overall_and_pairs():
    res = _scenario_a()
    check("四个配置标签原样带回", res["labels"], _LABELS)
    check("种子总数 2", res["n_seeds"], 2)
    got = [(c["idx"], c["label"], c["reach"]["n"], c["reach"]["mean"],
            c["hora"]["n"], c["hora"]["mean"]) for c in res["per_cfg"]]
    check("全局样本数/均值（和牌=立直+副露+门清合计）", got, [
        (0, "pen0", 3, statistics.mean([2, 4, 6]), 6, 6.0),
        (1, "pen02", 3, statistics.mean([4, 6, 9]), 6, 8.5),
        (2, "pen04", 1, 10.0, 4, 11.0),
        (3, "pen08", 0, None, 1, 14.0),
    ])
    pairs = {(p["i"], p["j"]): p for p in res["pairs"]}
    check("两两配对共 C(4,2)=6 对", sorted(pairs),
          [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)])
    check("配对项带配置标签", (pairs[(0, 1)]["label_i"],
                              pairs[(0, 1)]["label_j"]), ("pen0", "pen02"))
    p01 = pairs[(0, 1)]
    check("reach：j−i 为正、均值 2.5（种子级 d=[2,3]）",
          p01["reach"]["mean_diff"], 2.5)
    check("hora：j−i 为正、均值 2.5（种子级 d=[2,3]）",
          p01["hora"]["mean_diff"], 2.5)
    check("配对种子数=2（每档每种子都有样本）",
          (p01["reach"]["n_seeds"], p01["hora"]["n_seeds"]), (2, 2))
    check("t 等于 t_stat([2,3], 0)",
          p01["reach"]["t"], t_stat([2.0, 3.0], 0.0))
    check("reach t 手算 5.0", round(p01["reach"]["t"], 9), 5.0)
    check("hora t 手算 5.0", round(p01["hora"]["t"], 9), 5.0)
    check("全局均值差(19/3−4) 不是配对均值差(2.5)",
          res["per_cfg"][1]["reach"]["mean"]
          - res["per_cfg"][0]["reach"]["mean"], 19 / 3 - 4.0)

    p02 = pairs[(0, 2)]
    check("reach：配置 2 种子 1 缺 → 只配 1 个种子（不按 0）",
          (p02["reach"]["n_seeds"], p02["reach"]["mean_diff"],
           p02["reach"]["t"]), (1, 4.0, 0.0))
    check("hora：同一种子两档都有样本 → 配对 2 个种子",
          p02["hora"]["n_seeds"], 2)
    check("hora：d=[4,4] 均值 4.0、t=0",
          (p02["hora"]["mean_diff"], p02["hora"]["t"]), (4.0, 0.0))
    p03 = pairs[(0, 3)]
    check("两档该种子都缺 reach → 不崩、n_seeds=0、None",
          (p03["reach"]["n_seeds"], p03["reach"]["mean_diff"],
           p03["reach"]["t"]), (0, None, 0.0))
    check("hora：配置 3 种子 1 缺 → 配对种子数 1、差=14−8",
          (p03["hora"]["n_seeds"], p03["hora"]["mean_diff"],
           p03["hora"]["t"]), (1, 6.0, 0.0))
    p12 = pairs[(1, 2)]
    check("reach：配对种子数 1、差=10−9",
          (p12["reach"]["n_seeds"], p12["reach"]["mean_diff"]), (1, 1.0))
    check("hora：d=[8−6, 12−11] → t_stat([2,1], 0)",
          p12["hora"]["t"], t_stat([2.0, 1.0], 0.0))
    check("hora：t 手算 3.0", round(p12["hora"]["t"], 9), 3.0)
    p13 = pairs[(1, 3)]
    check("配置 3 reach 全缺 → (1,3) 也 None/0",
          (p13["reach"]["n_seeds"], p13["reach"]["mean_diff"]), (0, None))


def _rotation_rows(seed, vals):
    """按 `_layout` 的轮转布局：rot 场里配置 j 坐 `(j+rot)%4` 号座位。"""
    rows = []
    for rot in range(4):
        seat_map = {}
        for j in range(4):
            seat = (j + rot) % 4
            seat_map[seat] = (j, _turns(reach=[vals[j][rot]]))
        rows.append(_row(seed, seat_map))
    return rows


def test_aggregate_mapping_and_seed_pooling():
    rows = _rotation_rows(
        200, [[2, 4, 6, 8], [100, 102, 103, 104],
              [200, 202, 203, 204], [300, 301, 303, 304]])
    rows += _rotation_rows(
        201, [[10, 12, 14, 16], [20, 22, 24, 26],
              [40, 42, 44, 46], [60, 62, 64, 66]])
    res = quad.aggregate_turn_probe(rows, _LABELS)
    check("两个种子 × 四场（轮转）识别为 2 个种子", res["n_seeds"], 2)
    got = [(c["reach"]["n"], c["reach"]["mean"]) for c in res["per_cfg"]]
    want = [
        (8, statistics.mean([2, 4, 6, 8, 10, 12, 14, 16])),
        (8, statistics.mean([100, 102, 103, 104, 20, 22, 24, 26])),
        (8, statistics.mean([200, 202, 203, 204, 40, 42, 44, 46])),
        (8, statistics.mean([300, 301, 303, 304, 60, 62, 64, 66])),
    ]
    check("按 seat_cfg 的配置 idx 归属（轮转 4 场归对、不串座）", got, want)
    check("配置 0 跨 4 场 8 个样本均值 9.0（不是按固定座位误并）",
          got[0][1], 9.0)
    pair = [p for p in res["pairs"] if (p["i"], p["j"]) == (0, 1)][0]
    check("每种子先跨 4 场求均值：d=[102.25−5.0, 23.0−13.0]",
          pair["reach"]["n_seeds"], 2)
    check("配对差均值 = 53.625",
          pair["reach"]["mean_diff"], statistics.mean([97.25, 10.0]))
    check("t 由两个种子级差算", pair["reach"]["t"],
          t_stat([97.25, 10.0], 0.0))


def test_aggregate_empty_and_missing_turns():
    res = quad.aggregate_turn_probe([], _LABELS)
    check("空 rows：n_seeds=0", res["n_seeds"], 0)
    check("空 rows：四档全零且均值为 None",
          [(c["reach"]["n"], c["reach"]["mean"], c["hora"]["n"],
            c["hora"]["mean"]) for c in res["per_cfg"]],
          [(0, None, 0, None)] * 4)
    check("空 rows：6 对全缺、不崩",
          [(p["reach"]["n_seeds"], p["reach"]["mean_diff"], p["reach"]["t"],
            p["hora"]["n_seeds"], p["hora"]["mean_diff"], p["hora"]["t"])
           for p in res["pairs"]],
          [(0, None, 0.0, 0, None, 0.0)] * 6)
    lines = quad.render_turn_probe(res)
    check("空 rows 渲染不崩、占位正确",
          "| 0 | pen0 | 0 | — | 0 | — |" in lines, True)

    rows = [{"seed": 5, "seats": {
        0: (0, {}),
        1: (1, {"turns": None}),
        2: (2, {"turns": {}}),
        3: (3, {"turns": {"reach": [3], "hora": None}}),
    }}]
    res = quad.aggregate_turn_probe(rows, _LABELS)
    check("缺 turns / 空字典视作无样本、不崩",
          [(c["reach"]["n"], c["hora"]["n"]) for c in res["per_cfg"]],
          [(0, 0), (0, 0), (0, 0), (1, 0)])


def test_render_turn_probe():
    lines = quad.render_turn_probe(_scenario_a())
    check("单独一节标题", lines[0],
          "## 巡目探针（--turns；口径同 probe_turn.py：该家本局摸牌次数）")
    for line in (
        "| 0 | pen0 | 3 | 4.00 | 6 | 6.00 |",
        "| 1 | pen02 | 3 | 6.33 | 6 | 8.50 |",
        "| 2 | pen04 | 1 | 10.00 | 4 | 11.00 |",
        "| 3 | pen08 | 0 | — | 1 | 14.00 |",
        "| 1 − 0 | +2.500 | +5.00 | 2 | +2.500 | +5.00 | 2 |",
        "| 2 − 0 | +4.000 | +0.00 | 1 | +4.000 | +0.00 | 2 |",
        "| 3 − 0 | — | — | 0 | +6.000 | +0.00 | 1 |",
        "| 2 − 1 | +1.000 | +0.00 | 1 | +1.500 | +3.00 | 2 |",
    ):
        check(f"输出行：{line}", line in lines, True)
    text = "\n".join(lines)
    check("全部事件样本表列名：平均立直巡目 / 平均和牌巡目",
          "| # | 配置 | 立直样本 | 平均立直巡目 | 和牌样本 | 平均和牌巡目 |"
          in lines, True)
    check("旧列名「立直均巡 / 和牌均巡」不再出现",
          ("立直均巡" in text or "和牌均巡" in text), False)
    check("配对表列名保持不变",
          "| 对比 | 立直差 (j−i) | t | 配对种子 | 和牌差 (j−i) | t | 配对种子 |"
          in lines, True)
    check("注明自摸含本次、荣和取上次摸牌",
          "自摸含本次，荣和取上次摸牌" in text, True)
    check("注明和牌取三类合计", "立直+副露+门清合计" in text, True)
    check("注明 t 基于种子级均值、不把事件当独立观测",
          "不把事件当独立观测" in text, True)
    check("注明缺失种子跳过、不按 0",
          "缺失种子跳过（不按 0）" in text, True)
    check("注明 |t|>2 才分得开", "`|t| > 2` 才分得开" in text, True)
    check("注明行为画像不替代战绩判据",
          "这是行为画像，不替代战绩判据" in text, True)
    check("四档标签都在表里",
          all(("| " + x + " |") in text for x in _LABELS), True)
    pair_rows = [x for x in lines if x.startswith("| ") and " − " in x]
    check("四档两两共 6 行配对表", len(pair_rows), 6)


# ── quad.work：打桩 play_lineup，不真跑对局 ────────────────────────────────

def _fake_play_result(log):
    return {
        "seats": {
            s: {"rank": 1, "score": 30000, "wins": 2, "deals": 1,
                "riichis": 1, "melds": 0, "kans": 0, "win_pts": 7000 + s,
                "per_kyoku": [0, 1], "bad": 0}
            for s in range(4)
        },
        "illegal": 0,
        "errors": {},
        "mjai_log": log,
    }


def _has_key(obj, key):
    if isinstance(obj, dict):
        return key in obj or any(_has_key(v, key) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(_has_key(v, key) for v in obj)
    return False


def test_work_turns_and_side():
    import run_env
    import probe_turn
    import lineup_2v2

    old_play = run_env.play_lineup
    old_scan = probe_turn.scan_events_by_seat
    old_analyze = lineup_2v2.analyze
    calls = []
    scans = []
    analyses = []
    fake_log = [{"type": "start_kyoku"}, {"type": "tsumo", "actor": 0}]

    def fake_play(seed, seat_cfgs, keep_log=False):
        calls.append({"seed": seed, "seat_cfgs": dict(seat_cfgs),
                      "keep_log": keep_log})
        return _fake_play_result(fake_log)

    def fake_scan(log):
        scans.append(log)
        return [{"reach": [10 + s],
                 "hora": {"立直": [], "副露": [], "门清": [20 + s]}}
                for s in range(4)]

    def fake_analyze(log, mine, split_open=False):
        analyses.append((log, set(mine), split_open))
        return {"seats": {s: {"yaku": {"立直(门清)": 1}} for s in mine}}

    run_env.play_lineup = fake_play
    probe_turn.scan_events_by_seat = fake_scan
    lineup_2v2.analyze = fake_analyze
    cfgs = [object() for _ in range(4)]
    seat_cfg = {0: (cfgs[2], 2), 1: (cfgs[0], 0),
                2: (cfgs[1], 1), 3: (cfgs[3], 3)}
    try:
        # 旧 2 元组：不取日志、不扫巡目、不调 analyze
        res = quad.work((111, seat_cfg))
        check("旧 2 元组 keep_log=False", calls[-1]["keep_log"], False)
        check("旧 2 元组只跑一场 play_lineup", len(calls), 1)
        check("旧 2 元组实际配置按座位传入",
              calls[-1]["seat_cfgs"],
              {s: c for s, (c, _i) in seat_cfg.items()})
        check("旧 2 元组不调用按座位扫描", len(scans), 0)
        check("旧 2 元组不调用 analyze", len(analyses), 0)
        check("旧 2 元组各座 row 无 turns",
              all("turns" not in row for _idx, row in res["seats"].values()),
              True)
        row0 = res["seats"][0][1]
        check("SIDE 取到 win_pts", row0["win_pts"], 7000)
        check("SIDE 取到其余计数", (row0["wins"], row0["deals"]), (2, 1))

        # 旧 3 元组（want_yaku=False）仍兼容
        res = quad.work((112, seat_cfg, False))
        check("旧 3 元组 keep_log=False", calls[-1]["keep_log"], False)
        check("旧 3 元组不调用按座位扫描", len(scans), 0)
        check("旧 3 元组 row 无 turns",
              all("turns" not in row for _idx, row in res["seats"].values()),
              True)

        # 只开 --turns：取日志一次、扫描一次、不调 analyze
        before_calls, before_scans = len(calls), len(scans)
        res = quad.work((113, seat_cfg, False, True))
        check("--turns 时 keep_log=True", calls[-1]["keep_log"], True)
        check("--turns 时只跑一场 play_lineup",
              len(calls) - before_calls, 1)
        check("--turns 时按座位扫描一次", len(scans) - before_scans, 1)
        check("--turns 时用 play_lineup 的 mjai_log 扫描",
              scans[-1] is fake_log, True)
        check("--turns 不开 yaku 时不调用 analyze", len(analyses), 0)
        check("--turns 返回值不含 mjai_log", _has_key(res, "mjai_log"), False)
        ok_map = True
        for seat, (_cfg, idx) in seat_cfg.items():
            got_idx, row = res["seats"][seat]
            ok_map = ok_map and got_idx == idx
            check(f"座位 {seat} 的样本按 seat_cfg 归到配置 {idx}",
                  row["turns"], {"reach": [10 + seat],
                                 "hora": {"立直": [], "副露": [],
                                          "门清": [20 + seat]}})
            check(f"座位 {seat} 的 row 带 win_pts", row["win_pts"],
                  7000 + seat)
        check("座位→配置 idx 映射正确", ok_map, True)

        # --turns 与 --yaku 同开：只取一次日志、两套统计都有
        before_calls, before_scans, before_ana = (
            len(calls), len(scans), len(analyses))
        res = quad.work((114, seat_cfg, True, True))
        check("同开只跑一场 play_lineup", len(calls) - before_calls, 1)
        check("同开 keep_log=True", calls[-1]["keep_log"], True)
        check("同开按座位扫描一次", len(scans) - before_scans, 1)
        check("同开 analyze 一次", len(analyses) - before_ana, 1)
        check("同开 analyze 用同一份 mjai_log 且 split_open=True",
              (analyses[-1][0] is fake_log, analyses[-1][2]), (True, True))
        check("同开返回值不含 mjai_log", _has_key(res, "mjai_log"), False)
        for seat in range(4):
            row = res["seats"][seat][1]
            check(f"同开座位 {seat} row 同时有 turns 与 yaku",
                  (row["turns"]["reach"], row["yaku"]),
                  ([10 + seat], {"立直(门清)": 1}))

        # 只开 --yaku（旧 3 元组里的 True）：仍兼容且不扫巡目
        before_scans, before_ana = len(scans), len(analyses)
        res = quad.work((115, seat_cfg, True))
        check("--yaku 单独开 keep_log=True", calls[-1]["keep_log"], True)
        check("--yaku 单独开不调用按座位扫描",
              len(scans) - before_scans, 0)
        check("--yaku 单独开调用 analyze 一次",
              len(analyses) - before_ana, 1)
        check("--yaku 单独开 row 有 yaku、无 turns",
              ("yaku" in res["seats"][0][1],
               "turns" in res["seats"][0][1]), (True, False))
    finally:
        run_env.play_lineup = old_play
        probe_turn.scan_events_by_seat = old_scan
        lineup_2v2.analyze = old_analyze


# ── 主表「打点」列 ──────────────────────────────────────────────────────────

def test_avg_win_pts_and_side():
    check("SIDE 含 win_pts", "win_pts" in quad.SIDE, True)
    check("平均打点 = win_pts / wins（36000 / 3 = 12000）",
          quad.avg_win_pts(36000, 3), 12000.0)
    check("平均打点非整数也按浮点算", quad.avg_win_pts(100, 3), 100 / 3)
    check("wins=0 不除零（0 / 1 = 0）", quad.avg_win_pts(0, 0), 0.0)
    check("wins=0 时走 or 1（字面公式）", quad.avg_win_pts(500, 0), 500.0)
    src = Path(quad.__file__).read_text(encoding="utf-8")
    check("主表头在「和了」后、「放铳」前加「打点」",
          "| # | 顺位 | t | 奖励 | t | 点数 | 和了 | 打点 | 放铳 | "
          "立直 | 鸣牌 | 杠 | 满1 | 满2 | 满3 |" in src, True)
    check("主表分隔行 15 列",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|" in src, True)
    check("主表打印调用 avg_win_pts(win_pts, wins)",
          "avg_win_pts(a['win_pts'], a['wins'])" in src, True)


# ── --turns CLI 解析（只到配置数校验，绝不进入对局）────────────────────────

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


def test_cli_turns_switch():
    got = _run_quad_main(["--turns"])
    check("--turns 被当开关吃成 0 个配置（不落进 specs）",
          ("要正好 4 个配置，给了 0 个" in got), True)
    got = _run_quad_main(["--turns", "--behaviour"])
    check("--turns 与 --behaviour 同开都被当开关（配置 0 个）",
          "要正好 4 个配置，给了 0 个" in got, True)
    got = _run_quad_main(["--turns", "all", "all", "all"])
    check("--turns 不占配置名额（给 3 个配置时报 3 个）",
          "要正好 4 个配置，给了 3 个" in got, True)


def main() -> int:
    print("── scan_events_by_seat / scan_events ──")
    test_probe_empty()
    test_probe_by_seat()
    test_open_kinds_and_ankan()
    test_start_kyoku_reset()
    test_zero_tsumo()
    test_invalid_actor()
    test_interleaved_order()
    print("\n── aggregate_turn_probe ──")
    test_aggregate_overall_and_pairs()
    test_aggregate_mapping_and_seed_pooling()
    test_aggregate_empty_and_missing_turns()
    print("\n── render_turn_probe ──")
    test_render_turn_probe()
    print("\n── quad.work（play_lineup 打桩，不跑对局）──")
    test_work_turns_and_side()
    print("\n── 主表打点列 ──")
    test_avg_win_pts_and_side()
    print("\n── --turns CLI 开关 ──")
    test_cli_turns_switch()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试。"""
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
