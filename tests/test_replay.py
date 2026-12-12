#!/usr/bin/env python3
"""replay 层：触发点、指纹、截断重放、确定性。

    python test_replay.py

只测那种「错了不会报错、只会让回归基线变成废纸」的东西：

- 触发点认错  → 决策表少几条或多几条，diff 全是噪音
- 指纹漏字段  → 重放校验在「其实已经不一样」的时候报一致，比不校验更糟
- 不确定      → 同一份牌谱跑两遍结果不同，基线无从谈起
"""


import sys
from pathlib import Path

#: 让 `python tests/test_replay.py` 和 `python -m tests.test_replay` 两种跑法都能找到项目根。
_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
#: replay 住在 tools/corpus/，这里直接跑它（它自己有 bootstrap，能 import 到 mjbot）。
sys.path.insert(0, str(_ROOT / "tools" / "corpus"))

import json
import os
import tempfile

import replay as R
import mjbot.mjai as M
from mjbot.state import GameState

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


# ── 一份手写的小牌谱 ────────────────────────────────────────────
# 全散牌，摸什么都只会打一张，方便预期。

def main() -> int:
    global ok, fail
    HAND = ["1m", "3m", "5m", "7m", "9m", "1p", "4p", "7p",
            "1s", "4s", "7s", "E", "S"]
    OTHER = ["?"] * 13


    def kyoku():
        return {"type": "start_kyoku", "bakaze": "E", "kyoku": 1, "honba": 0,
                "kyotaku": 0, "oya": 0, "dora_marker": "1p",
                "scores": [25000] * 4, "tehais": [HAND] + [OTHER] * 3}


    EVENTS = [
        {"type": "start_game"},
        kyoku(),
        {"type": "tsumo", "actor": 0, "pai": "N"},
        {"type": "dahai", "actor": 0, "pai": "1m", "tsumogiri": False},
        {"type": "tsumo", "actor": 1, "pai": "?"},
        {"type": "dahai", "actor": 1, "pai": "P", "tsumogiri": False},
        {"type": "tsumo", "actor": 2, "pai": "?"},
        {"type": "dahai", "actor": 2, "pai": "C", "tsumogiri": False},
        {"type": "tsumo", "actor": 3, "pai": "?"},
        {"type": "dahai", "actor": 3, "pai": "F", "tsumogiri": False},
        {"type": "tsumo", "actor": 0, "pai": "W"},
        {"type": "dahai", "actor": 0, "pai": "S", "tsumogiri": False},
    ]

    print("== 触发点 ==")
    check("我摸牌 → self_draw", M.trigger_of({"type": "tsumo", "actor": 0}, 0), "self_draw")
    check("别人摸牌 → 不触发", M.trigger_of({"type": "tsumo", "actor": 1}, 0), None)
    check("别人打牌 → opp_discard", M.trigger_of({"type": "dahai", "actor": 1}, 0), "opp_discard")
    check("我打牌 → 不触发", M.trigger_of({"type": "dahai", "actor": 0}, 0), None)
    check("我的 reach → reach_2nd", M.trigger_of({"type": "reach", "actor": 0}, 0), "reach_2nd")
    check("别人 reach → 不触发", M.trigger_of({"type": "reach", "actor": 1}, 0), None)
    check("我碰完 → my_meld", M.trigger_of({"type": "pon", "actor": 0}, 0), "my_meld")
    check("别人碰 → 不触发", M.trigger_of({"type": "pon", "actor": 2}, 0), None)

    print("\n== 立直那条的改写 ==")
    evs = [{"type": "reach", "actor": 0}, {"type": "dahai", "actor": 0}]
    check("流水账的 reach 改成 reach_accepted",
          M.normalize_reach(evs, 0)[0]["type"], "reach_accepted")
    check("别人的 reach 不动",
          M.normalize_reach([{"type": "reach", "actor": 1}], 0)[0]["type"], "reach")
    evs2 = [{"type": "reach", "actor": 0}, {"type": "reach_accepted", "actor": 0}]
    n2 = M.normalize_reach(evs2, 0)
    check("已经有 reach_accepted 就不改写", n2[0]["type"], "reach")
    check("那条 reach_accepted 原样留着", n2[1]["type"], "reach_accepted")

    print("\n== 指纹 ==")
    s1, s2 = GameState(), GameState()
    for s in (s1, s2):
        s.me = 0
        for e in EVENTS[:6]:
            s.apply(e)
    check("同样的事件喂两遍，指纹一样", R.fingerprint(s1), R.fingerprint(s2))

    s3 = GameState()
    s3.me = 0
    for e in EVENTS[:6]:
        s3.apply(e)
    s3.hand = list(reversed(s3.hand))
    check("手牌顺序不影响指纹", R.fingerprint(s1), R.fingerprint(s3))

    s4 = GameState()
    s4.me = 0
    for e in EVENTS[:6]:
        s4.apply(e)
    s4.discarded_ever = set(s4.discarded_ever)
    check("集合重建一次不影响指纹", R.fingerprint(s1), R.fingerprint(s4))

    s5 = GameState()
    s5.me = 0
    for e in EVENTS[:6]:
        s5.apply(e)
    s5.scores[1] += 100
    check("分数变了指纹就变（不能漏字段）", R.fingerprint(s1) != R.fingerprint(s5), True)

    s6 = GameState()
    s6.me = 1
    for e in EVENTS[:6]:
        s6.apply(e)
    check("换视角指纹就变", R.fingerprint(s1) != R.fingerprint(s6), True)

    print("\n== 决策表 ==")
    r = R.run(EVENTS, me=0, source="小牌谱")
    # 数一遍：tsumo(0) 两次、别人 dahai 三次。dahai(0) 是自己上一步的结果，不算决策点。
    check("决策点数量", len(r["rows"]), 5)
    check("按触发点分类", dict(r["counts"]),
          {"self_draw": 2, "opp_discard": 3})
    check("第一次是我摸牌后打牌", r["rows"][0]["action"]["type"], "dahai")
    check("那一步打的是手里的一张",
          r["rows"][0]["action"]["pai"] in
          [t for t in HAND + ["N"]], True)
    check("别人打牌那几步一律过",
          {x["action"]["type"] for x in r["rows"] if x["trigger"] == "opp_discard"},
          {"none"})
    check("没有错误", r["errors"], [])

    r_no = R.run(EVENTS, me=0, source="小牌谱", keep_pass=False)
    check("--no-pass 只留有动作的", len(r_no["rows"]), 2)

    print("\n== 确定性 ==")
    a = R.run(EVENTS, me=0, source="x")
    b = R.run(EVENTS, me=0, source="x")
    check("跑两遍决策表一模一样",
          json.dumps(a["rows"], sort_keys=True), json.dumps(b["rows"], sort_keys=True))

    print("\n== 截断重放 ==")
    problems = R.verify(EVENTS, me=0, source="小牌谱")
    check("没有不一致", problems, [])

    # 故意改一条历史事件，指纹必须变——否则等于校验没在工作
    tampered = [dict(e) for e in EVENTS]
    tampered[3] = {"type": "dahai", "actor": 0, "pai": "3m", "tsumogiri": False}
    _, trace_a = R.run_with_trace(EVENTS, 0)
    _, trace_b = R.run_with_trace(tampered, 0)
    check("改了一手牌，后面的指纹全变", trace_a[3:] != trace_b[3:], True)

    print("\n== 牌谱读写 ==")
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "t.jsonl")
        with open(p, "w", encoding="utf-8") as f:
            for e in EVENTS:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
            f.write("这一行不是 json\n")            # 坏行要跳过，不能整份丢掉
        evs, bad = R.load_jsonl(p)
        check("坏行跳过，好的都读进来", len(evs), len(EVENTS))
        check("坏行有记账", len(bad), 1)

    print("\n== 决策表能 diff 出差价 ==")
    with tempfile.TemporaryDirectory() as d:
        old, new = os.path.join(d, "old.jsonl"), os.path.join(d, "new.jsonl")
        rows = R.run(EVENTS, me=0, source="小牌谱")["rows"]
        with open(old, "w", encoding="utf-8") as f:
            R.write_table(rows, f)
        changed = json.loads(json.dumps(rows))
        changed[0]["action"] = {"type": "dahai", "pai": "9m", "tsumogiri": False}
        with open(new, "w", encoding="utf-8") as f:
            R.write_table(changed, f)
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = R.diff_tables(old, new)
        check("diff 退出码表示有差异", code, 1)
        check("diff 说清有一处变了", "选择变了 1" in buf.getvalue(), True)

    print(f"\n{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
