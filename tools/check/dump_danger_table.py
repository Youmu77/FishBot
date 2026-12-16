"""把 `mjbot/danger.py` 里的危险度表导成 `危险度因子表.md`。

    python tools/check/dump_danger_table.py

表里是**原始值**（实测概率 × 10）。归一化值 = min(2.0, 原始值 ÷ NORM)。
改 `CURVES` / `HONOR` 之后重跑，表跟着变。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot.danger import (CAP, CURVES, HALF5, HALF_IN, HALF_OUT, HONOR,
                          NORM, NO_SUJI, ONE_SUJI, TURN_WEIGHT, danger_of,
                          honor_danger, raw)
from mjbot.rule import KIND_NAMES

COLS = (0, 3, 6, 9, 12, 15, 18, 20)

_STATE_NAMES = {NO_SUJI: "无筋", ONE_SUJI: "一筋", HALF_OUT: "半筋外",
                HALF_IN: "半筋内", HALF5: "半筋5"}


def _row(label, cells):
    return "| " + label + " | " + " | ".join(cells) + " |"


def main() -> int:
    lines: list[str] = []
    add = lines.append

    add("# 危险度因子表")
    add("")
    add("由 `tools/check/dump_danger_table.py` 从 `mjbot/danger.py` 生成。改 "
        "`CURVES` / `HONOR` 后重跑，表跟着变。")
    add("")
    add("**表里是原始值**（实测放铳率 × 10，1.28 ↔ 12.8%）。")
    add(f"归一化值 = min({CAP:g}, 原始值 ÷ 1.28)。例外：字牌 m=4 一律暂记为 0（只点国士；见下）。")
    add("")
    add("## 数字牌：`z` 曲线")
    add("")
    add(f"`z = n_suji_passed + {TURN_WEIGHT} × 巡目`（巡目 = 打牌者已打出的张数）。")
    add("`n_suji_passed` 是对这家已通过的筋组数；0.3 是全量二项 logistic 的剖面似然最优。")
    add("表按整数 z 排；表外两端取端值（不外推），z 连续时线性插值。")
    add("")
    add("状态：NO_SUJI 无筋；ONE_SUJI 一筋（这张牌的筋组全过）；")
    add("HALF_OUT 半筋·外侧通过（4 的 1-4 通过 / 6 的 6-9 通过）；")
    add("HALF_IN 半筋·内侧通过（4 的 4-7 通过 / 6 的 3-6 通过）；")
    add("HALF5 5 的半筋（2-5 或 5-8 通过——全量无差，合并）。")
    add("")

    for title, state in (("一、无筋", NO_SUJI), ("二、一筋（组全通过）", ONE_SUJI)):
        add(f"### {title}")
        add("")
        add("| 牌种 | " + " | ".join(f"z={z:g}" for z in COLS) + " |")
        add("|---|" + "---|" * len(COLS))
        for k in range(1, 10):
            add(_row(KIND_NAMES[k], [f"{raw(k, state, z):.2f}" for z in COLS]))
        add("")

    add("### 三、半筋")
    add("")
    add("| 牌 | 状态 | " + " | ".join(f"z={z:g}" for z in COLS) + " |")
    add("|---|---|" + "---|" * len(COLS))
    half_rows = (("四", "外侧通过（1-4）", 4, HALF_OUT),
                 ("四", "内侧通过（4-7）", 4, HALF_IN),
                 ("六", "外侧通过（6-9）", 6, HALF_OUT),
                 ("六", "内侧通过（3-6）", 6, HALF_IN),
                 ("五", "半筋（2-5/5-8 合并）", 5, HALF5))
    for nm, label, k, st in half_rows:
        add(_row(nm, [label] + [f"{raw(k, st, z):.2f}" for z in COLS]))
    add("")
    add("4/6 外侧通过（别人打过 1 / 9）比内侧通过更危险——全量 4 外 9.46% vs 内 8.31%、")
    add("6 外 9.45% vs 内 8.58%。5 两侧全量 9.07% vs 9.13%，无差，合成 HALF5。")
    add("")

    add("## 四、字牌：kind × m × n（原始值）")
    add("")
    add("`m` = 已出现枚（`all_seen()` 的可见数 + 自己手牌），`n` = 自己手牌里的枚数。")
    add("字牌没有筋，**不进 z**。kind 11 客风 / 12 自风 / 13 场风 / 14 连风 / 15 三元。")
    add("")
    add("| 牌种 | m1n1 | m2n1 | m2n2 | m3n1 | m3n2 | m3n3 | m4n1 | m4n2 | m4n3 | m4n4 |")
    add("|---|---|---|---|---|---|---|---|---|---|---|")
    for k in (11, 12, 13, 14, 15):
        cells = [f"{HONOR.get((k, m, n), 0.0):g}" for m in range(1, 5) for n in range(1, m + 1)]
        add(_row(KIND_NAMES[k], cells))
    add("")
    m4_nz = "、".join(f"{KIND_NAMES[k]} m4n{n}={v:g}"
                     for (k, m, n), v in sorted(HONOR.items())
                     if m == 4 and v)
    add("m=4 的格一律暂记为 0（只点国士；待读牌模块设计完成后调整，见 `待办事项.md`）；"
        f"原始值表照实测保留（仅{m4_nz or '无'} 非零），`honor_danger` 对 m=4 一律返回 0。"
        "m 越多越安全；")
    add("同一 m 下 n 越大越危险（m=2：n=1 2.19% → n=2 4.81%）。")
    add("")

    add("## 五、归一化后的量纲（给 `danger_cap` 用）")
    add("")
    add("| 情形 | 归一化值 |")
    add("|---|---|")
    for label, k, st, z in (
        ("5 无筋 @ z=10（≈ 1.0 锚）", 5, NO_SUJI, 10),
        ("5 无筋 @ z=3", 5, NO_SUJI, 3),
        ("5 无筋 @ z=12", 5, NO_SUJI, 12),
        ("5 无筋 @ z=18", 5, NO_SUJI, 18),
        ("5 无筋 @ z=19（到 2.0 上限）", 5, NO_SUJI, 19),
        ("5 一筋 @ z=10", 5, ONE_SUJI, 10),
        ("5 半筋 @ z=10", 5, HALF5, 10),
        ("4 半筋·外 @ z=10", 4, HALF_OUT, 10),
        ("4 半筋·内 @ z=10", 4, HALF_IN, 10),
        ("4 无筋 @ z=20（封顶）", 4, NO_SUJI, 20),
    ):
        add(f"| {label} | {danger_of(k, st, z):.2f} |")
    add("")
    add("| 字牌 | 归一化值 |")
    add("|---|---|")
    for label, k, m, n in (("客风 m1n1", 11, 1, 1), ("自风 m1n1", 12, 1, 1),
                          ("场风 m1n1", 13, 1, 1), ("连风 m1n1", 14, 1, 1),
                          ("三元 m1n1", 15, 1, 1), ("三元 m2n1", 15, 2, 1),
                          ("三元 m2n2", 15, 2, 2), ("三元 m3n3", 15, 3, 3),
                          ("三元 m4n1", 15, 4, 1)):
        add(f"| {label} | {honor_danger(k, m, n):.2f} |")
    add("")
    pts = [(v, k, st, z) for (k, st), cv in CURVES.items() for z, v in cv]
    top_v, top_k, top_st, top_z = max(pts)
    un_v, un_k, un_st, un_z = max(p for p in pts if p[0] / NORM < CAP)
    add("**CAP = 2.0 沿用旧 cap**：≥25.6% 的格全部按 2.0（扣分上限 2.0×1.773=3.55）。")
    add(f"原始值最高是{KIND_NAMES[top_k]}{_STATE_NAMES[top_st]} z={top_z:g} = {top_v:g}"
        f"（{top_v * 10:.1f}%，归一化 {top_v / NORM:.2f} → CAP {CAP:.1f} 封顶）；"
        f"未封顶最高格是{KIND_NAMES[un_k]}{_STATE_NAMES[un_st]} z={un_z:g} = {un_v:g}"
        f"（{un_v * 10:.1f}% → {un_v / NORM:.2f}）。"
        "被切掉的尾巴很少（候选的 ~0.1%）。")
    add("")
    add("## 六、这张表**没有**包含的")
    add("")
    add("- **壁（剩余枚数）**：逐牌的事实，摊不进这张表。")
    add("- **字牌的 z/巡目**：字牌只按 kind×m×n；数牌才带 z。")
    add("- **对方打点/役种**、**读牌**：都不在 `danger()` 里。")
    add("")

    out = ROOT / "危险度因子表.md"
    out.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")
    print(f"写了 {out}（{len(lines)} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
