"""把 `mjbot/danger.py` 里的危险度曲线导成表。

    python tools/check/dump_danger_table.py

输出 `危险度因子表.md`（项目根目录）。表里是**原始值**（实测统计口径），
归一化值 = 原始值 ÷ `danger.NORM`（1.28），让「中张无筋 @ 7.1 组 = 1.00」。

改 `danger.py` 的 `CURVES` 之后重跑，表跟着变。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot.danger import (CURVES, HALF_SUJI, NORM, NO_SUJI, ONE_SUJI,
                          danger_of, raw)
from mjbot.rule import KIND_NAMES

#: 铺开哪几个位置。7.1 是基准位，单独标出来。
COLS = (0, 3, 6, 7.1, 9, 12, 15, 18)

GROUPS = (
    ("一、无筋牌", NO_SUJI, (1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15)),
    ("二、一筋（组全通过）", ONE_SUJI, (1, 2, 3, 4, 5, 6, 7, 8, 9)),
    ("三、半筋（两组只过一组）", HALF_SUJI, (4, 5, 6)),
)


def _header() -> list[str]:
    cells = ["0 组", "3 组", "6 组", "**7.1**", "9 组", "12 组", "15 组", "18 组"]
    return ["| 牌种 | " + " | ".join(cells) + " |",
            "|---|" + "---|" * len(COLS)]


def main() -> int:
    lines: list[str] = []
    add = lines.append

    add("# 危险度因子表")
    add("")
    add("由 `tools/check/dump_danger_table.py` 从 `mjbot/danger.py` 生成。改")
    add("`CURVES` 后重跑，表跟着变。")
    add("")
    add("**表里是原始统计值。** 归一化值 = 原始 ÷ "
        f"{NORM}，锚点是「中张（五）无筋 @ 7.1 组 = 1.00」。")
    add("")
    add("`n` 是**对手已通过筋组数**，不是巡目。两者同向，只用这一个。")
    add("")
    add("`7.1` 那一列是基准位（统计数据整体均值落在这里），不是插值凑的。")
    add("")

    for title, state, kinds in GROUPS:
        add(f"## {title}")
        add("")
        lines.extend(_header())
        for k in kinds:
            if (k, state) not in CURVES:
                continue
            cells = " | ".join(f"{raw(k, state, n):.2f}" for n in COLS)
            add(f"| {KIND_NAMES[k]} | {cells} |")
        add("")
        if state == ONE_SUJI:
            add("只有 3 组和 12 组两处是实测，中间段是这两点之间线性插值。")
            add("")
            add("**4~6 比 3、7 更安全**（0.20 对 0.52）不是填错：边张和坎张听牌")
            add("只可能等 3/7 那一侧，中张的筋反而更硬。")
        elif state == HALF_SUJI:
            add("只有 4、5、6 谈得上「过一半」——只有落在两组里的数字才有两组可过。")
            add("这四行（3/6/9/12 组）都是实测。")
        add("")

    add("## 四、段外怎么处理")
    add("")
    add("| 位置 | 做法 | 理由 |")
    add("|---|---|---|")
    add("| n < 3 | 按 3→7.1 段斜率外推，贴 0 为止 | 早巡样本少 |")
    add("| n > 12 | 按末段斜率线性延伸 | 压到 12 组以上多数要多家对攻，"
        "那种局面作为非对攻方一般不会再打危险牌 |")
    add("| 无筋、n ≥ 18 | 外推值没人用 | **18 组时不存在无筋牌**：三门全被压过"
        "一遍，任何牌至少一筋 |")
    add("")
    add("## 五、这张表**没有**包含的")
    add("")
    add("- **巡目**。和筋组数同向，加进来就是重复罚。")
    add("- **壁**。这张牌还剩几张活牌会显著改危险度，但那是逐牌的，"
        "摊不进这张表。")
    add("- **字牌分档**。`OppView` 拿不到风位，字牌统一走客风那条曲线"
        "（四档原本是 0.40 / 0.46 / 0.52 / 0.46，差别不大）。")
    add("")
    add("## 六、归一化后的量纲（给 `danger_cap` 用）")
    add("")
    add("| 情形 | 归一化值 |")
    add("|---|---|")
    for label, k, state, n in (
        ("中张无筋 @ 7.1 组", 5, NO_SUJI, 7.1),
        ("中张无筋 @ 3 组", 5, NO_SUJI, 3),
        ("中张无筋 @ 12 组", 5, NO_SUJI, 12),
        ("幺九无筋 @ 7.1 组", 1, NO_SUJI, 7.1),
        ("字牌 @ 7.1 组", 11, NO_SUJI, 7.1),
        ("中张一筋 @ 7.1 组", 5, ONE_SUJI, 7.1),
        ("中张半筋 @ 7.1 组", 5, HALF_SUJI, 7.1),
        ("中张无筋 @ 12 组（差不多是最坏）", 5, NO_SUJI, 12),
    ):
        add(f"| {label} | {danger_of(k, state, n):.2f} |")
    add("")
    add("所以 `danger_cap=2.0` 仍然是「不限」——最坏的格子到不了 2.0。")

    out = ROOT / "危险度因子表.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"写了 {out}（{len(lines)} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
