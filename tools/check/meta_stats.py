#!/usr/bin/env python3
"""读 meta 日志，回答一个问题：**执行器的选择到底有多稳。**

    python tools/check/meta_stats.py                      读最新一批
    python tools/check/meta_stats.py artifacts/meta-logs/12x2

## 为什么要看「分差」

如果绝大多数决策是「第一名甩开第二名一大截」，那说明这套特征已经能定结果了，
权重怎么调都无所谓。反过来，如果大量决策卡在 0~1 分的差距上，那就是
**权重和特征的精度在决定结果**——调参的收益大，风险也大（动一个 0.5
就可能换掉一批牌，而人类的选择也未必就在这一边）。

这个指标比「一致率」更靠近本质：一致率只告诉你「对了几成」，
分差告诉你「剩下那几成有多难」。

## 局限

日志只记 top3。第 3 名以外的候选看不到，所以「分差」只统计到第三名为止。
要更细就调高 `MJ_META_TOP` 重跑，但成本是日志线性变大。
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import glob
import json

from mjbot.paths import ARTIFACTS, REPORTS

LOG_ROOT = ARTIFACTS / "meta-logs"


def load(paths: list[str]) -> list[dict]:
    rows = []
    for p in paths:
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return rows


def bucket(d: float) -> str:
    if d <= 0:
        return "0（完全平手）"
    if d < 1:
        return "0~1"
    if d < 2:
        return "1~2"
    if d < 5:
        return "2~5"
    if d < 10:
        return "5~10"
    return "10 以上"


BUCKETS = ["0（完全平手）", "0~1", "1~2", "2~5", "5~10", "10 以上"]


def main() -> int:
    argv = [a for a in sys.argv[1:] if not a.startswith("-")]
    if argv:
        paths = sorted(glob.glob(str(Path(argv[0]) / "meta-*.jsonl")))
        label = Path(argv[0]).name
    else:
        dirs = sorted(LOG_ROOT.glob("*x*"), key=lambda p: p.stat().st_mtime)
        if not dirs:
            print("没有日志。先跑 tools/game/bench_instances.py")
            return 2
        paths = sorted(glob.glob(str(dirs[-1] / "meta-*.jsonl")))
        label = dirs[-1].name

    rows = load(paths)
    if not rows:
        print(f"{label} 里没有可读的日志")
        return 2

    n = len(rows)
    out: list[str] = []
    add = out.append
    add(f"# 决策依据日志分析（{label}）")
    add("")
    add(f"{len(paths)} 个文件，**{n}** 个打牌决策点。")
    add("")

    # ── 一、分差 ──
    gaps = []
    ties = 0
    chosen_not_top = 0
    for r in rows:
        top = r.get("top") or []
        if len(top) >= 2:
            d = top[0]["score"] - top[1]["score"]
            gaps.append(d)
            if d <= 0:
                ties += 1
        if top and r.get("chosen") and top[0]["pai"] != r["chosen"]:
            chosen_not_top += 1

    add("## 一、第一名甩开第二名多少")
    add("")
    add("这一节是这份报告的重点。分差小 = 靠权重和精度定输赢。")
    add("")
    cnt = Counter(bucket(g) for g in gaps)
    add("| 分差 | 次数 | 占比 |")
    add("|---|---|---|")
    for b in BUCKETS:
        c = cnt.get(b, 0)
        if c:
            add(f"| {b} | {c} | {c / len(gaps) * 100:.1f}% |")
    add("")
    if gaps:
        gaps_sorted = sorted(gaps)
        med = gaps_sorted[len(gaps_sorted) // 2]
        add(f"中位数 **{med:.2f} 分**，平均 {sum(gaps) / len(gaps):.2f} 分。")
        add(f"完全平手 **{ties}** 次（{ties / len(gaps) * 100:.1f}%）。")
    if chosen_not_top:
        add("")
        add(f"⚠ 有 **{chosen_not_top}** 次选中的不是分数第一名——"
            "说明排序和选择用的不是同一个打分，或者 scope 介入过。")
    add("")

    # ── 二、平手时靠什么决定 ──
    if ties:
        add("## 二、完全平手时打的是哪张")
        add("")
        pick = Counter()
        for r in rows:
            top = r.get("top") or []
            if len(top) >= 2 and top[0]["score"] - top[1]["score"] <= 0:
                t = top[0]
                bits = []
                if t.get("drawn"):
                    bits.append("摸切")
                if t.get("n_dora"):
                    bits.append("宝牌")
                if t.get("kind"):
                    bits.append("幺九字牌" if t["kind"] in (1, 9, 11, 12, 13, 14, 15)
                                else "数牌")
                pick["+".join(bits) or "普通牌"] += 1
        add("| 特征 | 次数 |")
        add("|---|---|")
        for k, v in pick.most_common():
            add(f"| {k} | {v} |")
        add("")
        add("平手时最后是按牌 id 小的优先定的——那只是让答案稳定，没有策略含义。"
            "**这一批决策等于「随便挑一张」**，是调参最该盯的地方。")
        add("")

    # ── 三、选择的特征 ──
    add("## 三、选中的牌长什么样")
    add("")
    drawn = sum(1 for r in rows if (r.get("top") or [{}])[0].get("drawn"))
    dora = sum(1 for r in rows if (r.get("top") or [{}])[0].get("n_dora"))
    # 12-07 起日志里是 `kind`（牌种档位 1~15），不再是 `terminal` 布尔。
    # **旧日志两个字段都没有**（`brief()` 12-07 之前只写 pai/score/eff/danger），
    # 拿旧日志跑这一节会全是 0，那是数据缺，不是统计错了。
    term = sum(1 for r in rows if (r.get("top") or [{}])[0].get("kind"))
    genbutsu = 0
    worst_danger = Counter()
    # 注意用 `chosen_danger` 而不是 `top[0].danger`：范围生效时选中的
    # 不是分数第一名，拿 top[0] 统计会得出「范围没起作用」的错误结论。
    # （第一版就是这么写的，打开范围之后「都没」那档还是 97%。）
    for r in rows:
        d = r.get("chosen_danger")
        if d is None:
            d = (r.get("top") or [{}])[0].get("danger")
        if not d:
            continue
        worst_danger[max(d)] += 1
        if max(d) == 0:
            genbutsu += 1
    add("| 特征 | 次数 | 占比 |")
    add("|---|---|---|")
    add(f"| 摸切 | {drawn} | {drawn / n * 100:.1f}% |")
    add(f"| 宝牌 | {dora} | {dora / n * 100:.1f}% |")
    add(f"| 幺九 / 字牌 | {term} | {term / n * 100:.1f}% |")
    add(f"| 三家全现物 | {genbutsu} | {genbutsu / n * 100:.1f}% |")
    add("")
    add("危险度（取三家里最坏的那档）：")
    add("")
    add("| 最坏一档 | 次数 | 占比 |")
    add("|---|---|---|")
    for k in (0, 1, 2):
        c = worst_danger.get(k, 0)
        add(f"| {k}（{'现物' if k == 0 else '筋' if k == 1 else '都没'}) | {c} | "
            f"{c / max(sum(worst_danger.values()), 1) * 100:.1f}% |")
    add("")
    add("**这一行是「范围」该动的地方。** 现在 `danger_cap` 不设限，"
        "所以「都没」那档占多少，就是纯牌效放出去的危险牌有多少。")
    add("")

    # ── 四、按局面分组 ──
    add("## 四、分组看")
    add("")
    add("| 分组 | 决策点 | 平均分差 | 平手率 |")
    add("|---|---|---|---|")
    groups: dict[str, list[dict]] = {
        "有人立直": [r for r in rows if r.get("opp_riichi", 0) > 0],
        "没人立直": [r for r in rows if r.get("opp_riichi", 0) == 0],
        "门清": [r for r in rows if r.get("closed")],
        "已副露": [r for r in rows if not r.get("closed")],
        "带宝牌": [r for r in rows if r.get("n_dora", 0) > 0],
        "1 向听以内": [r for r in rows if r.get("shanten", 9) <= 1],
        "2 向听以上": [r for r in rows if r.get("shanten", 9) >= 2],
    }
    for name, rs in groups.items():
        if not rs:
            continue
        g = []
        t = 0
        for r in rs:
            top = r.get("top") or []
            if len(top) >= 2:
                d = top[0]["score"] - top[1]["score"]
                g.append(d)
                if d <= 0:
                    t += 1
        avg = sum(g) / len(g) if g else 0
        add(f"| {name} | {len(rs)} | {avg:.2f} | {t / len(rs) * 100:.1f}% |")
    add("")

    # ── 五、候选数与范围 ──
    add("## 五、候选数")
    add("")
    sizes = Counter(r.get("n_options", 0) for r in rows)
    add("| 候选数 | 次数 |")
    add("|---|---|")
    for k in sorted(sizes)[:8]:
        add(f"| {k} | {sizes[k]} |")
    add("")
    lv = Counter(r.get("scope_level", 0) for r in rows)
    add(f"状态机档位分布：{dict(lv)}（0 = 全攻，现在恒为 0，因为范围是关的）")
    add("")

    text = "\n".join(out) + "\n"
    REPORTS.mkdir(parents=True, exist_ok=True)
    dst = REPORTS / "meta-stats.md"
    dst.write_text(text, encoding="utf-8")
    print(text)
    print(f"written -> {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
