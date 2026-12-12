#!/usr/bin/env python3
"""replay：离线跑牌谱，把每个决策点的选择写成一张表。

    python replay.py 牌谱.jsonl                  跑一份，决策打到 stdout
    python replay.py 牌谱.jsonl -o 决策表.jsonl   存成文件
    python replay.py 牌谱.jsonl --me 2           站在第 2 家视角跑
    python replay.py 牌谱目录/ -o 全部.jsonl      跑目录里所有 .jsonl
    python replay.py 牌谱.jsonl --verify         重放校验（不产出决策表）
    python replay.py 旧.jsonl --diff 新.jsonl     比较两张决策表

对应工程文档 6.2：**不产生 stdout 协议输出，只产出一份决策表。** 用途是标定参数、
回归测试、和别的 policy 对照、统计役种覆盖率。

## 决策点由牌谱定，不由 host 定

这是这个文件里最重要的一个决定。

在线的时候，引擎只在「你确实有合法动作」时才问你，所以一次半庄问到的次数是
一百来次。而牌谱里「别人打了一张牌」这个位置，对任何策略都是存在的——
对我这个策略，那些位置里绝大多数答案是「过」。

两种口径都对，但不能混。**这里选牌谱口径**：只要牌谱走到那个位置就问一次。
理由是同一份牌谱对任何策略都能跑，回归基线不会因为策略变了就作废。
代价是决策次数比在线多，数字不能直接比。

实测过差别：同一场半庄，在线问 119 次，牌谱口径 381 次，其中真正想动的是 104 次，
差的 15 次就是「引擎给了选项、策略选了过」。

## 四家视角

牌谱是全知的（`start_kyoku.tehais` 四家都有），所以 `--me` 设 0/1/2/3 就得到
四个不同的视角——**一份牌谱能当四份用**，同一次对局能验四个座位的决策。

## 这是观察，不是模拟

一句要紧的话：**replay 只回答「在这个位置我会怎么选」，不回答「如果我这么选了
后面会怎样」。**

后面的事件仍然按牌谱走。所以它测不出「换一条路会赢还是会输」，那要真跑对局。
拿它做参数标定也要留意这一点——它给的是选择分布的偏移，不是胜负的偏移。

有一个地方能看出区别：牌谱里某家立直了，站在那个视角 replay，`decide` 会在
「打宣言牌」那一步给出**它自己想打的牌**，而不是牌谱里那张。两个不一样，说明
这个策略在那个位置不会立直——这是一个有效的观察，但不能理解成「它没立直」。

## 真引擎那条链和这里的差别

`run_env.py` 是「我们的 bot 坐在引擎里打」，它要在桥那层把引擎的 `reach` 事件
改写成 `reach_accepted`。这里也一样，见 `mjbot.mjai.normalize_reach`。两个地方
改的是同一件事，因为两边吃的是同一种流水账。
"""

from __future__ import annotations

import sys
from pathlib import Path

#: 让 `python tools/corpus/replay.py` 和 `python -m tools.corpus.replay` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import hashlib
import json
import os
import sys
from collections import Counter

from mjbot.act import decide
from mjbot.mjai import trigger_of
from mjbot.mjai import normalize_reach as _normalize_events
from mjbot.state import GameState
from mjbot.tiles import NAMES



# ── 状态指纹：重放校验用的东西 ──────────────────────────────────


def fingerprint(st: GameState) -> str:
    """把「此刻的局面」压成一个短哈希。

    要包含所有会影响决策的字段。漏一个，重放校验就会在「其实已经不一样了」
    的时候报一致——那比不校验更糟。

    集合要排序、`melds` 是嵌套 dict 也要排序键名，否则同样的状态会算出两个哈希。
    """
    payload = {
        "me": st.me,
        "bakaze": st.bakaze, "kyoku": st.kyoku, "honba": st.honba,
        "kyotaku": st.kyotaku, "oya": st.oya,
        "scores": st.scores,
        "dora": st.dora_markers, "ura": st.ura_markers,
        "hand": sorted(st.hand), "drawn": st.drawn, "red": st.my_red,
        "river": st.river, "melds": st.melds,
        "de": sorted(st.discarded_ever),
        "riichi": st.riichi, "riichi_pending": st.riichi_pending,
        "riichi_tile": st.riichi_tile,
        "riichi_waits": sorted(st.riichi_waits) if st.riichi_waits else None,
        "turn": st.turn,
        "furiten_riichi": st.furiten_riichi, "furiten_turn": st.furiten_turn,
    }
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:12]


def hand_text(st: GameState) -> str:
    """手牌写成紧凑串，放进决策表里，出事时肉眼能看出来。"""
    return "".join(NAMES[t] for t in sorted(st.hand))


# ── 读牌谱 ──────────────────────────────────────────────────────


def load_jsonl(path: str) -> tuple[list[dict], list[str]]:
    """读一份 mjai 牌谱。坏行跳过并记账，不整份丢掉。"""
    events, bad = [], []
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError as exc:
                bad.append(f"{os.path.basename(path)}:{lineno} {exc.msg}")
                continue
            if not isinstance(ev, dict) or "type" not in ev:
                bad.append(f"{os.path.basename(path)}:{lineno} 不是 mjai 事件")
                continue
            events.append(ev)
    return events, bad


# ── 跑一份牌谱 ──────────────────────────────────────────────────


def run(events: list[dict], me: int = 0, source: str = "",
        keep_pass: bool = True) -> dict:
    """把一份牌谱跑成一张决策表。

    `keep_pass=False` 只留真正有动作的决策，回归对比时更省事——但会漏掉
    「本来该鸣现在不鸣」这类变化，所以默认保留。

    每一行除了「我会怎么选」（`action`），还记下「牌谱里那个人实际怎么选」
    （`actual`）。**这一列是标定权重的唯一依据**：没有它，就只能验
    「代码有没有崩」，验不了「选得对不对」。
    """
    events = _normalize_events(events, me)
    st = GameState()
    st.me = me

    batch: list[dict] = []
    rows: list[dict] = []
    errors: list[str] = []

    #: 上一个决策点，等着回填人类的选择
    pending: dict | None = None

    for idx, ev in enumerate(events):
        t = ev.get("type")
        actor = ev.get("actor")

        # ── 先回填上一个决策点的「人类选择」──
        if pending is not None:
            if t == "dahai" and actor == me:
                pending["actual"] = {"type": "dahai", "pai": ev.get("pai")}
                pending = None
            elif t in ("pon", "chi", "daiminkan", "hora") and actor == me:
                pending["actual"] = {"type": t, "pai": ev.get("pai")}
                pending = None
            elif pending["trigger"] == "opp_discard":
                # 别人打了牌，我没鸣也没和，就是过。
                # 不能等到下一次自己摸牌才判——那中间已经过了好几家。
                pending["actual"] = {"type": "none"}
                pending = None
            # 其余情况继续等：self_draw 之后可能先 ankan / kakan / reach，
            # 那些都是同一个决策点内部的动作，真正的选择在后面的 dahai。

        # `start_game` 里可能带 id（单座位视角的牌谱），以它为准
        if ev.get("type") == "start_game" and "id" in ev:
            st.me = me = int(ev["id"])
        st.apply(ev)
        batch.append(ev)

        kind = trigger_of(ev, me)
        if kind is None:
            continue

        kyoku = f"{st.bakaze}{st.kyoku}"
        fp = fingerprint(st)
        try:
            action = decide(st, batch)
        except Exception as exc:                     # noqa: BLE001
            errors.append(f"{source} 第 {idx} 条（{kind}）：{exc!r}")
            batch = []
            continue

        if keep_pass or action.get("type") != "none":
            row = {
                "src": source,
                "kyoku": kyoku,
                "i": idx,
                "trigger": kind,
                "fp": fp,
                "hand": hand_text(st),
                "action": action,
                "actual": None,          # 等后面的事件回填
            }
            rows.append(row)
            pending = row
        batch = []

    return {
        "rows": rows,
        "errors": errors,
        "fingerprints": None,
        "counts": Counter(r["trigger"] for r in rows),
        "acted": sum(1 for r in rows if r["action"].get("type") != "none"),
    }


def run_with_trace(events: list[dict], me: int = 0) -> tuple[dict, list[str]]:
    """同一件事，但每一步都记指纹。重放校验要用。"""
    events = _normalize_events(events, me)
    st = GameState()
    st.me = me
    trace = []
    batch: list[dict] = []
    result = {"rows": [], "errors": [], "counts": Counter(), "acted": 0}

    for idx, ev in enumerate(events):
        if ev.get("type") == "start_game" and "id" in ev:
            st.me = me = int(ev["id"])
        st.apply(ev)
        batch.append(ev)
        trace.append(fingerprint(st))

        kind = trigger_of(ev, me)
        if kind is None:
            continue
        fp = trace[-1]
        try:
            action = decide(st, batch)
        except Exception as exc:                     # noqa: BLE001
            result["errors"].append(f"第 {idx} 条（{kind}）：{exc!r}")
            batch = []
            continue
        result["rows"].append({"kyoku": f"{st.bakaze}{st.kyoku}", "i": idx,
                               "trigger": kind, "fp": fp,
                               "hand": hand_text(st), "action": action})
        result["counts"][kind] += 1
        if action.get("type") != "none":
            result["acted"] += 1
        batch = []
    return result, trace


# ── 重放校验 ────────────────────────────────────────────────────


def verify(events: list[dict], me: int = 0, points: int = 7,
           source: str = "") -> list[str]:
    """从中间截断重放，看状态和从头跑一致不一致。

    工程文档 3.4 那条硬要求：**从任意位置截断喂给状态层，输出的手牌、舍牌河、
    分数要和从头跑一致。**

    做法是拿从头跑每一格的指纹当标准答案，再挑几个截断点重跑一遍比。
    截断点除均匀采样外，一定包含「每条 start_kyoku 之后一格」——
    host 重启就是从局中间接手的，那是最要紧的一类。
    """
    events = _normalize_events(events, me)
    _, trace = run_with_trace(events, me)

    n = len(trace)
    if n == 0:
        return [f"{source} 空牌谱"]

    picks = set()
    for k in range(1, points + 1):
        picks.add(max(1, n * k // (points + 1)))
    for i, ev in enumerate(events):
        if ev.get("type") == "start_kyoku":
            picks.add(min(n, i + 1))

    problems = []
    for k in sorted(picks):
        st = GameState()
        st.me = me
        for ev in events[:k]:
            if ev.get("type") == "start_game" and "id" in ev:
                st.me = int(ev["id"])
            st.apply(ev)
        if fingerprint(st) != trace[k - 1]:
            problems.append(f"{source} 前 {k} 条重放指纹不一致")
    return problems


# ── 输出 ────────────────────────────────────────────────────────


def write_table(rows: list[dict], out) -> None:
    """决策表一行一条，纯 JSONL，方便 diff 和二次处理。"""
    for r in rows:
        out.write(json.dumps(r, ensure_ascii=False) + "\n")


def diff_tables(old_path: str, new_path: str) -> int:
    """比较两张决策表。回归测试就是拿这个比。"""
    def load(p):
        return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]

    old, new = load(old_path), load(new_path)
    key = lambda r: (r["src"], r["i"])            # noqa: E731
    om = {key(r): r for r in old}
    nm = {key(r): r for r in new}

    only_old = [k for k in om if k not in nm]
    only_new = [k for k in nm if k not in om]
    changed = []
    for k in om.keys() & nm.keys():
        a, b = om[k]["action"], nm[k]["action"]
        if a != b:
            changed.append((om[k], nm[k]))

    print(f"旧 {len(old)} 条 / 新 {len(new)} 条")
    print(f"只出现在旧表 {len(only_old)}   只出现在新表 {len(only_new)}   "
          f"选择变了 {len(changed)}")
    for a, b in changed[:20]:
        print(f"  {a['src']} {a['kyoku']} #{a['i']} [{a['trigger']}]  "
              f"{a['action']} -> {b['action']}")
    if len(changed) > 20:
        print(f"  …还有 {len(changed) - 20} 处")
    return 0 if not (only_old or only_new or changed) else 1


# ── CLI ─────────────────────────────────────────────────────────


def _collect(paths: list[str]) -> list[str]:
    """收文件。目录就展开里面所有 .jsonl。"""
    out = []
    for p in paths:
        if os.path.isdir(p):
            for name in sorted(os.listdir(p)):
                if name.endswith((".jsonl", ".mjai", ".json")):
                    out.append(os.path.join(p, name))
        else:
            out.append(p)
    return out


def main() -> int:
    argv = sys.argv[1:]
    if not argv:
        print(__doc__)
        return 2

    # 手写解析。第一版用 `--xxx in argv` 找标志、再按位置猜值，结果 `-o 决策表.jsonl`
    # 里那个输出文件名被当成输入牌谱收进去了，一跑就 FileNotFoundError。
    me = 0
    out_path = None
    diff_new = None
    verify_mode = False
    keep_all = True
    files: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--me", "-o", "--out", "--diff"):
            if i + 1 >= len(argv):
                print(f"{a} 后面要跟一个值")
                return 2
            val = argv[i + 1]
            if a == "--me":
                me = int(val)
            elif a == "--diff":
                diff_new = val
            else:
                out_path = val
            i += 2
            continue
        if a == "--verify":
            verify_mode = True
        elif a == "--no-pass":
            keep_all = False
        elif a.startswith("-"):
            print(f"不认识的选项 {a}")
            return 2
        else:
            files.append(a)
        i += 1

    if diff_new is not None:
        if not files:
            print("--diff 前面要给旧决策表")
            return 2
        return diff_tables(files[0], diff_new)

    files = _collect(files)
    if not files:
        print("没给牌谱文件")
        return 2

    if verify_mode:
        total_bad = 0
        for path in files:
            events, bad = load_jsonl(path)
            problems = verify(events, me, source=os.path.basename(path))
            total_bad += len(problems) + len(bad)
            mark = "一致" if not problems and not bad else "有问题"
            print(f"  {os.path.basename(path):30s} {len(events):5d} 条  "
                  f"{len(problems) + len(bad):3d} 处问题  {mark}")
            for p in (problems + bad)[:5]:
                print(f"      {p}")
        print(f"\n{'全部一致' if total_bad == 0 else f'{total_bad} 处问题'}")
        return 0 if total_bad == 0 else 1

    all_rows, all_errors = [], []
    totals = Counter()
    acted = 0
    for path in files:
        events, bad = load_jsonl(path)
        all_errors.extend(bad)
        r = run(events, me, source=os.path.basename(path), keep_pass=keep_all)
        all_rows.extend(r["rows"])
        all_errors.extend(r["errors"])
        totals.update(r["counts"])
        acted += r["acted"]
        print(f"  {os.path.basename(path):30s} {len(events):5d} 条事件  "
              f"{len(r['rows']):4d} 个决策  其中想动 {r['acted']:4d}")

    print(f"\n合计 {len(files)} 份，{len(all_rows)} 个决策点，想动 {acted} 个")
    print("按触发点：", dict(totals))
    if all_errors:
        print(f"错误 {len(all_errors)} 条：")
        for e in all_errors[:10]:
            print("   ", e)

    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            write_table(all_rows, f)
        print(f"决策表写到 {out_path}")
    return 0 if not all_errors else 1


if __name__ == "__main__":
    sys.exit(main())
