"""三副露的典型手牌，`yaku_value` 给多少分？够不够撑起打点这一维？

用户点的两类牌：

- **混一色 + 对对**：碰出来三组，手里剩一对 + 一组待凑
- **断幺 + dora4**：宝牌全在手里/副露里

`yaku_value` 只有三项（断幺 / 役牌 / 混一色）。对对和、三色、一通、
混全带、清一色、宝牌**一个都没有**。所以先量一下缺多少。

两个数对比：
- `yaku_value` 给的分
- 这手牌真打出来值多少点（直接查 `score.hand_points`）

    python tools/check/probe_yaku_coverage.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot.potential import yaku_value                  # noqa: E402
from mjbot.score import hand_points                     # noqa: E402
from mjbot.tiles import counts_of, to_id                # noqa: E402


def c(names: str) -> list[int]:
    return counts_of([to_id(x) for x in names.split()])


def meld(names: str) -> tuple[int, ...]:
    return tuple(to_id(x) for x in names.split())


def show(label: str, hand_names: str, melds: list[tuple[int, ...]],
         han: int, fu: int, notes: str) -> None:
    h = c(hand_names)
    flat = [t for m in melds for t in m]
    v = yaku_value(h, flat, len(melds), 27, 27)
    pts = hand_points(han, fu, is_oya=False, is_tsumo=False)["total"]
    print(f"\n### {label}")
    print(f"手牌 `{hand_names}`　副露 {len(melds)} 组")
    print(f"`yaku_value` = **{v:.2f} 分**　→ ×220 = {v * 220:,.0f} 点")
    print(f"实际 {han} 番 {fu} 符 = **{pts:,} 点**")
    print(f"缺口：{pts - v * 220:+,.0f} 点（`yaku_value` {'低估' if pts > v * 220 else '高估'}）")
    print(f"备注：{notes}")


def main() -> int:
    print("# `yaku_value` 覆盖不到的役，差多少")
    print("\n换算按 `potential_pts_per_point = 220`，即「潜力分 → 点数」。")

    # 混一色 + 对对（三副露）：碰了三组，手里一对 + 一个搭子
    show("混一色 + 对对（三副露）",
         "2m 2m 3m 4m", [meld("5m 5m 5m"), meld("7m 7m 7m"), meld("8m 8m 8m")],
         han=4, fu=30,
         notes="混一 2 + 对对 2 = 4 番。`yaku_value` 里有混一色（6 分），"
               "**对对和完全没有这一项**")

    # 断幺 + dora4（三副露）
    show("断幺 + 宝牌 4（三副露）",
         "2p 3p 4p 6s 6s 7s 8s", [meld("2m 3m 4m"), meld("5s 5s 5s")],
         han=6, fu=30,
         notes="断幺 1 + 宝牌 4 + （碰的时代牌）。断幺那项只有 1.0 分权重，"
               "**宝牌在 `yaku_value` 里一分都不给**")

    # 纯断幺（两副露）
    show("纯断幺（两副露）",
         "2p 3p 4p 6s 6s 7s 8s", [meld("2m 3m 4m"), meld("3s 3s 3s")],
         han=1, fu=30,
         notes="只有断幺。这一项 `yaku_value` 是覆盖的，作为对照")

    # 三色同顺（三副露）——完全没有
    show("三色同顺（三副露）",
         "2p 3p 4p 6m 7m 8m 5s", [meld("2m 3m 4m"), meld("2s 3s 4s")],
         han=2, fu=30,
         notes="三色 2 番（副露降 1 番）。`yaku_value` 里**没有三色**，只剩断幺/役牌")

    # 一通（三副露）
    show("一气通贯（三副露）",
         "7p 8p 9p 5s 6s 7s 1m", [meld("1m 2m 3m"), meld("4m 5m 6m")],
         han=2, fu=30,
         notes="一通 2 番（副露降 1 番）。**没有一通这一项**")

    # 清一色（三副露）
    show("清一色（三副露）",
         "2m 3m 4m 6m 7m 8m 9m", [meld("1m 1m 1m"), meld("5m 5m 5m")],
         han=5, fu=30,
         notes="清一色 5 番（副露降 1 番）。`yaku_value` 只有 `honitsu` 给 6 分，"
               "清一色与混一色**同样对待**")
    return 0


if __name__ == "__main__":
    sys.exit(main())
