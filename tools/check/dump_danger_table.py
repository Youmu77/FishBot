"""把 `mjbot/danger.py` 里的危险度表导成 `危险度因子表.md`。

    python tools/check/dump_danger_table.py

表里是**原始值**（实测概率 × 10）。归一化值 = min(2.0, 原始值 ÷ NORM)。
改 `CURVES` / `HONOR_ALPHA` / `HONOR_TURN_MN` / `HONOR_TURN_KIND` 之后重跑，表跟着变。
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot.danger import (CAP, CURVES, HALF5, HALF_IN, HALF_OUT, HONOR_ALPHA,
                          HONOR_TURN_KIND, HONOR_TURN_MN, MN_FIX, NORM, NO_SUJI,
                          ONE_SUJI, TURN_WEIGHT, WALL_FAR, WALL_NEAR, danger_of,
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
        "`CURVES` / `HONOR_ALPHA` / `HONOR_TURN_MN` / `HONOR_TURN_KIND` 后重跑，表跟着变。")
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

    add("## 四、字牌：26 参数 logistic（2026-12-17 全量重拟合）")
    add("")
    add("`m` = 已出现枚（`all_seen()` 的可见数 + 自己手牌），`n` = 自己手牌里的枚数；")
    add("`turn` = 打牌者已打出的张数（0 起，与数牌 `z` 里的巡目同口径）。")
    add("kind 11 客风 / 12 自风 / 13 场风 / 14 连风 / 15 三元。")
    add("字牌没有筋，**不进 z**；m>=4 一律暂记为 0（只点国士；待读牌模块设计完成后调整，见 `待办事项.md`）。")
    add("")
    add("    m<3：logit p = α[kind,m,n] + β_mn[m,n] × turn + δ_kind × turn")
    add("    m=3：logit p = α[0,3,n] + β_m3 × turn   （只点单骑，kind 合并、不区分是否役牌；n 仍分档）")
    add("    原始值 = p × 10；归一化危险度 = min(2.0, 原始值 / 1.28)")
    add("")
    add("### 4.1 截距 α（logit，turn=0 基线）")
    add("")
    add("| 牌种 | m1n1 | m2n1 | m2n2 | m3n1 | m3n2 | m3n3 |")
    add("|---|---|---|---|---|---|---|")
    for k in (11, 12, 13, 14, 15):
        cells = [f"{HONOR_ALPHA[(k, m, n)]:.6f}" for m, n in ((1, 1), (2, 1), (2, 2))] + ["—"] * 3
        add(_row(KIND_NAMES[k], cells))
    add(_row("合并（m=3，只点单骑）", ["—"] * 3 + [f"{HONOR_ALPHA[(0, 3, n)]:.6f}" for n in (1, 2, 3)]))
    add("")
    add("### 4.2 巡目斜率（logit / 巡）")
    add("")
    add("`HONOR_TURN_MN`（连风基准；`(3,0)` 表示 m=3 合并）：")
    add("")
    add("| (m,n) 组 | β_mn | OR/巡 |")
    add("|---|---:|---:|")
    for (m, n) in ((1, 1), (2, 1), (2, 2), (3, 0)):
        b = HONOR_TURN_MN[(m, n)]
        lab = "m=3（合并，任意 n）" if (m, n) == (3, 0) else f"m{m}n{n}"
        add(f"| {lab} | {b:.6f} | {math.exp(b):.4f} |")
    add("")
    add("`HONOR_TURN_KIND`（kind 额外斜率 δ_kind，相对连风 14；只对 m<3 生效）：")
    add("")
    add("| 牌种 | δ_kind |")
    add("|---|---:|")
    for k in (11, 12, 13, 15):
        add(f"| {KIND_NAMES[k]} | {HONOR_TURN_KIND[k]:.6f} |")
    add("| 连风（基准） | 0 |")
    add("")
    add("实际斜率 β = β_mn + δ_kind（m<3）：")
    add("")
    add("| 牌种 | m1n1 | m2n1 | m2n2 |")
    add("|---|---:|---:|---:|")
    for k in (11, 12, 13, 14, 15):
        cells = [f"{HONOR_TURN_MN[(m, n)] + HONOR_TURN_KIND.get(k, 0.0):.6f}"
                 for m, n in ((1, 1), (2, 1), (2, 2))]
        add(_row(KIND_NAMES[k], cells))
    add("")
    add(f"m=3（kind 合并）：β_m3 = {HONOR_TURN_MN[(3, 0)]:.6f}"
        f"（OR/巡 {math.exp(HONOR_TURN_MN[(3, 0)]):.4f}），所有 kind 共用。")
    add("")
    add("### 4.3 典型巡目的归一化危险度（`honor_danger`；min(2.0, 10p/1.28)）")
    add("")
    add("| 格位 | t=0 | t=5 | t=10 | t=14 | t=18 |")
    add("|---|---:|---:|---:|---:|---:|")
    for k in (11, 12, 13, 14, 15):
        for m, n in ((1, 1), (2, 1), (2, 2)):
            add(f"| {KIND_NAMES[k]} m{m}n{n} | "
                + " | ".join(f"{honor_danger(k, m, n, t):.3f}" for t in (0, 5, 10, 14, 18)) + " |")
    for n in (1, 2, 3):
        add(f"| 合并 m3n{n} | "
            + " | ".join(f"{honor_danger(11, 3, n, t):.3f}" for t in (0, 5, 10, 14, 18)) + " |")
    add("")
    add("m=3 只点单骑，不区分是否役牌，所以 5 kind 合并；同一 m=3 下 n 越大越危险。"
        "m 越多越安全（turn=0 下三元 m1n1 > m2n1 > m3n1）。")
    add("m=4 一律暂记 0（只点国士；待读牌模块设计完成后调整，见 `待办事项.md`）。")
    add("")

    add("## 五、数字牌 (m, n, 壁) 修正（2026-12-16 全量拟合）")
    add("")
    add("`danger_of(kind, state, z, m, n, v1, v2)` 在 z 曲线上再乘三张表：")
    add("`base × MN_FIX[(state, k, n)] × WALL_NEAR[(state, kind)][v1] × WALL_FAR[(state, kind)][v2]`，")
    add("最后仍夹到 `[0, CAP]`。`m = seen + own`（已见合计，含自己手牌），`n = own`（自己手牌枚数），")
    add("`k = m − n`（场上可见，不含自己手牌）。`m ≥ 4` 直接返回 0（四张全见 / 自己手里第 4 张：")
    add("剩余 0 张，不可能再被和出）。`n = 0` 或缺 m/n 参数 → 旧口径（只取 z 曲线）。")
    add("")
    add("`v1` = 同花色紧邻 x±1 的可见合计，`v2` = 隔一 x±2 的可见合计（均含自己手牌，边界只算存在的一侧）。")
    add("一筋的 `WALL_FAR` 多数 > 1：筋已经排除两面，隔一壁只剩信息量副作用（专栏「筋与壁干涉」）；")
    add("`WALL_FAR[0]` 不一定是 1（IPF 归一固定 `WALL_NEAR[0] = 1`）。")
    add("")
    add("### 枚数修正 MN_FIX（行 = 筋状态，列 = (k, n)）")
    add("")
    mn_cols = [(0, 1), (0, 2), (0, 3), (1, 1), (1, 2), (2, 1)]
    add("| 状态 | " + " | ".join(f"k={k},n={n}" for k, n in mn_cols) + " |")
    add("|---|" + "---|" * len(mn_cols))
    for st, label in ((NO_SUJI, "无筋"), (ONE_SUJI, "一筋"), (HALF_OUT, "半筋·外"),
                      (HALF_IN, "半筋·内"), (HALF5, "半筋5")):
        add(_row(label, [f"{MN_FIX[(st, k, n)]:.4f}" if (st, k, n) in MN_FIX else "—"
                         for k, n in mn_cols]))
    add("")
    add("### 壁修正 WALL_NEAR（紧邻 x±1）/ WALL_FAR（隔一 x±2）")
    add("")
    add("| 状态 | 牌种 | 表 | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |")
    add("|---|---|---|---|---|---|---|---|---|---|---|---|")
    st_labels = ((NO_SUJI, "无筋"), (ONE_SUJI, "一筋"), (HALF_OUT, "半筋·外"),
                 (HALF_IN, "半筋·内"), (HALF5, "半筋5"))
    for st, st_label in st_labels:
        for kind in range(1, 10):
            for tname, tab in (("紧邻", WALL_NEAR), ("隔一", WALL_FAR)):
                vals = tab.get((st, kind))
                if vals is None:
                    continue
                cells = [f"{v:g}" for v in vals] + ["—"] * (9 - len(vals))
                add("| " + " | ".join([st_label, KIND_NAMES[kind], tname] + cells) + " |")
    add("")
    add("## 六、归一化后的量纲（给 `danger_cap` 用）")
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
    add("| 字牌格 | t=0 | t=10 | t=18 |")
    add("|---|---:|---:|---:|")
    for label, k, m, n in (("客风 m1n1", 11, 1, 1), ("自风 m1n1", 12, 1, 1),
                          ("场风 m1n1", 13, 1, 1), ("连风 m1n1", 14, 1, 1),
                          ("三元 m1n1", 15, 1, 1), ("三元 m2n1", 15, 2, 1),
                          ("三元 m2n2", 15, 2, 2), ("三元 m3n3", 15, 3, 3),
                          ("三元 m4n1", 15, 4, 1)):
        add(f"| {label} | " + " | ".join(f"{honor_danger(k, m, n, t):.2f}" for t in (0, 10, 18)) + " |")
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
    add("## 七、这张表**没有**包含的")
    add("")
    add("- **壁与剩余枚数**已并入第五节（`MN_FIX` / `WALL_NEAR` / `WALL_FAR`）；上面的一~四节只是底表。")
    add("- **字牌的筋/壁**：字牌没有筋、壁项；巡目已并入第四节的 logistic（不进数牌 z 曲线）；m=4 暂记 0。")
    add("- **对方打点/役种**、**读牌**：都不在 `danger()` 里。")
    add("")

    out = ROOT / "危险度因子表.md"
    out.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")
    print(f"写了 {out}（{len(lines)} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
