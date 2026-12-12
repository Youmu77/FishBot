"""`yaku_value` 各分项各给了多少分——**直接读主实现，不复制一份**。

早先这个探针自己抄了一遍计算过程，结果主实现改了它不知道，打印出来的还是
旧数——比没有探针更糟。现在 `potential.yaku_parts()` 就是主实现本身，探针只负责
把它排成表。

    python tools/check/probe_yaku_parts.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot.meld import MeldConfig                       # noqa: E402
from mjbot.potential import current, yaku_parts         # noqa: E402
from mjbot.tiles import counts_of, to_id                # noqa: E402


def m(names: str) -> tuple[int, ...]:
    return tuple(to_id(x) for x in names.split())


def show(label: str, hand: str, melds: list[tuple[int, ...]], actual: int,
         kinds: list[str] | None = None) -> None:
    c = counts_of([to_id(x) for x in hand.split()])
    flat = [t for mm in melds for t in mm]
    #: 三暗刻 / 四暗刻要 `kind`（碰和暗杠在平铺 id 里长得一样）。不给 `kinds`
    #: 时按「碰」填——那是最保守的假设，不会把暗刻白算进去。
    struct = [{"kind": (kinds[i] if kinds and i < len(kinds) else "pon"),
               "tiles": list(mm)} for i, mm in enumerate(melds)]
    p = yaku_parts(c, flat, len(melds), 27, 27, melds=struct)
    tot = sum(p.values())
    k = MeldConfig().potential_pts_per_point
    print(f"\n### {label}")
    print(f"`{hand}`　副露 {len(melds)} 组　**合计 {tot:.2f} 分**"
          f"（×{k:.0f} = {tot * k:,.0f} 点　实际 {actual:,} 点）")
    for name, v in sorted(p.items(), key=lambda kv: -kv[1]):
        if abs(v) > 1e-9:
            print(f"- {name}：{v:.2f}")


def main() -> int:
    cfg = current()
    k = MeldConfig().potential_pts_per_point
    print("**役种潜力配置**\n")
    print(f"- 断幺 danyao_a={cfg.danyao_a}　雀头罚 {cfg.pair_penalty}")
    print(f"- 役牌 刻/对/孤 = {cfg.yakuhai_triplet} / {cfg.yakuhai_pair} / "
          f"{cfg.yakuhai_single}")
    print(f"- 混一色 {cfg.honitsu}　清一色额外 {cfg.chinitsu_extra}")
    print(f"- 对对和 {cfg.toitoi}　三色 {cfg.sanshoku}　一通 {cfg.ittsu}　"
          f"混全带 {cfg.chanta}")
    print(f"- 纯全带额外 {cfg.junchan_extra}　七对子 {cfg.chiitoi}"
          f"（顺子压制 {cfg.chiitoi_run_damp}）　小三元 {cfg.shousangen}　"
          f"一杯口 {cfg.iipeikou}")
    print(f"- 平和 {cfg.heiping}　混老头 {cfg.honroutou}　三色同刻 "
          f"{cfg.sanshoku_doukou}　三暗刻 {cfg.ankan_triplet}")
    print(f"- 四暗刻 {cfg.suuankou}　国士 {cfg.kokushi}"
          f"（中张压制 {cfg.kokushi_mid_damp}，最少 {cfg.kokushi_min_kinds} 种）"
          f"　大三元 {cfg.daisangen}")
    print(f"- 换算 `potential_pts_per_point` = **{k:.0f}**")

    show("混一色 + 对对（三副露，万子三组碰 + 手里一对）",
         "2m 2m 3m 4m",
         [m("5m 5m 5m"), m("7m 7m 7m"), m("8m 8m 8m")],
         7700)
    show("断幺 + 宝牌 4（两副露）",
         "2p 3p 4p 6s 6s 7s 8s",
         [m("2m 3m 4m"), m("5s 5s 5s")],
         12000)
    show("纯断幺（两副露，对照组）",
         "2p 3p 4p 6s 6s 7s 8s",
         [m("2m 3m 4m"), m("3s 3s 3s")],
         1000)
    show("三色同顺（三副露）",
         "2p 3p 4p 6m 7m 8m 5s",
         [m("2m 3m 4m"), m("2s 3s 4s")],
         2000)
    show("一气通贯（三副露）",
         "7p 8p 9p 5s 6s 7s 1m",
         [m("1m 2m 3m"), m("4m 5m 6m")],
         2000)
    show("清一色（两副露）",
         "2m 3m 4m 6m 7m 8m 9m",
         [m("1m 1m 1m"), m("5m 5m 5m")],
         8000)

    # ── 2026-12-08 新增的四项 ──
    show("纯全带幺九（门清，123m 789m 11p 99p 123s）",
         "1m 2m 3m 7m 8m 9m 1p 1p 9p 9p 1s 2s 3s",
         [], 3900)
    show("七对子（门清，五对 + 三张单）",
         "1m 1m 2p 2p 3s 3s 4m 4m 7p 7p 8p 9p 9s",
         [], 2400)
    show("小三元（门清，發發發 中中中 白白）",
         "F F F C C C P P 1m 2m 3m 4p 5p",
         [], 7700)
    show("一杯口（门清，223344m）",
         "2m 2m 3m 3m 4m 4m 5p 6p 7p 9s 9s N N",
         [], 2600)

    # ── 2026-12-08 深夜新增的七项 ──
    show("平和（门清，三顺子 + 8s8s 雀头 + 6m7m 两面）",
         "2m 3m 4m 5p 6p 7p 3s 4s 5s 8s 8s 6m 7m",
         [], 1000)
    show("混老头（只差三张中张要打）",
         "1m 1m 1m 9p 9p 9p 1s E E E 5m 6m 7m",
         [], 8000)
    show("三色同刻（三副露，222m 222p 222s）",
         "5m 6m 7m 9p",
         [m("2m 2m 2m"), m("2p 2p 2p"), m("2s 2s 2s")],
         5200)
    show("三暗刻（门清，两个刻子 + 一组暗杠）",
         "5p 5p 5p 7s 7s 7s 1m 9p 3s",
         [m("4m 4m 4m 4m")], 5200, kinds=["ankan"])
    show("  同一手，但那组 4m 换成明碰",
         "5p 5p 5p 7s 7s 7s 1m 9p 3s",
         [m("4m 4m 4m")], 2600, kinds=["pon"])
    show("四暗刻（门清，三个暗刻 + 单张）",
         "2m 2m 2m 5p 5p 5p 7s 7s 7s 1m 9p 3s 4s",
         [], 32000)
    show("国士（门清，十三种齐、一张中张都没有）",
         "1m 9m 1p 9p 1s 9s E S W N P F C",
         [], 32000)
    show("  只有七种 + 六张中张（压到很低）",
         "1m 9m 1p 9p 1s 9s E 2m 3m 4m 5m 6m 7m",
         [], 0)
    show("大三元（门清，三刻已成）",
         "P P P F F F C C C 2m 3m 4m 9p",
         [], 32000)
    show("  小三元那一手（两刻一对，大三元压到四成）",
         "P P P F F F C C 2m 3m 4m 5p 6p",
         [], 7700)
    return 0


if __name__ == "__main__":
    sys.exit(main())
