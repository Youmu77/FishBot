"""生成 `役种参数.md`：24 项役种的 `prog × 听牌后和率` 口径全表。

    python tools/check/dump_yaku_table.py

**只出表，不动 `mjbot/potential.py`。** 表里「听牌后和率」是**推的**（国士 70%
是用户给的锚点），不是标定结果；「旧满分」列直接 import 当前的 `_PROB_HAN` /
`_PROB_CURVE` 算，所以 `_PROB_CURVE` 一旦废弃（代码改动清单第 7 条），
这一列会算不出来——到那时把「旧P%」「旧满分」「倍数」三列一起删掉即可。

改和率或番数后重跑，表跟着变；表格宽度由 `tools/check/fmt_md_tables.py --write` 统一。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot import potential as P

PPH = float(P.PotentialConfig().yaku_pph)
assert abs(PPH - 38.372) < 1e-6, f"yaku_pph 变了: {PPH}"

#: 「听牌后和率」= **turn=0 的基准**（`0.7^(1+0.2·turn)` 里 turn=0 的值）。
#: 每项按「该役典型听牌形态的有效张数」估，国士 70% 是用户给定的锚点，其余按形态递减。
#: 全部是**推的**，不是标定结果。
ROWS = [
    # 役, 字段, prog 上界(raw 满分), 番数, 和率 %, 典型听牌形态
    ("国士",     "kokushi",         20.0,  13, 70, "十三面 / 单骑（用户定的锚点）"),
    ("清一色",   "chinitsu_extra",  12.0,   6, 58, "多面 2~4，门清牌型隐蔽"),
    ("四暗刻",   "suuankou",        12.0,  13, 28, "双碰，**必须自摸**"),
    ("七对子",   "chiitoi",          4.684, 2, 38, "单骑，听张是孤张"),
    ("混一色",   "honitsu",          6.926, 3, 52, "多面，字牌可留"),
    ("大四喜",   "daisuushii",      24.0,  13, 30, "双碰，风牌被扣（番数待定）"),
    ("一通",     "ittsu",            3.588, 2, 52, "两面为主"),
    ("三色",     "sanshoku",         3.556, 2, 52, "两面为主"),
    ("役牌",     "yakuhai_triplet",  4.135, 1, 40, "双碰 / 单骑"),
    ("清老头",   "chinroutou",      12.0,  13, 30, "双碰，幺九被扣"),
    ("小四喜",   "shousuushii",     12.0,  13, 32, "双碰，风牌被扣"),
    ("字一色",   "tsuuiisou",       12.0,  13, 30, "双碰，字牌被扣"),
    ("绿一色",   "ryuuiisou",       12.0,  13, 36, "两面 / 嵌张，牌池只有 6 种"),
    ("断幺",     "danyao_a",         7.69,  1, 55, "两面，中张不被扣"),
    ("平和",     "heiping",          1.989, 1, 58, "两面 / 四面，最标准"),
    ("一杯口",   "iipeikou",         1.559, 1, 50, "两面，同门两顺占位"),
    ("对对和",   "toitoi",           6.084, 2, 40, "双碰"),
    ("三暗刻",   "ankan_triplet",    2.923, 2, 34, "单骑 / 双碰"),
    ("大三元",   "daisangen",       12.0,  13, 26, "单骑，三元被扣极重"),
    ("小三元",   "shousangen",       3.0,   2, 28, "单骑，三元被扣"),
    ("混老头",   "honroutou",        3.0,   2, 33, "双碰，幺九字被扣"),
    ("三色同刻", "sanshoku_doukou",  3.0,   2, 32, "双碰"),
    ("纯全带",   "junchan_extra",    2.53,  3, 32, "边张 / 嵌张"),
    ("混全带",   "chanta",           3.681, 2, 33, "边张 / 嵌张"),
]

YAKUMAN = ["国士", "四暗刻", "大四喜", "清老头", "小四喜",
           "字一色", "绿一色", "大三元"]
SASHITE = ["清一色", "混一色"]

#: 旧口径满分：pph 路线 = 番数 × 曲线末端 P% / 100 × pph；raw 路线 = 字段值本身。
def _old(name: str, prog_max: float):
    if name in P._PROB_HAN:
        pct = P._PROB_CURVE[name][-1][1]
        han = P._PROB_HAN[name]
        return han * pct / 100.0 * PPH, han, pct
    return prog_max, None, None


#: 各役当前的进度/计算方式（沿用旧描述，未随新口径修订）。并进主表最后一列。
PROGRESS = {
    "国士": "k/(12×(1+0.4×(12−k))) ÷(1+0.6×搭子分) ÷(1+0.75×中张宝牌数)",
    "清一色": "主门数牌占比减 1/3 零点；÷(1+2×线外搭子)；÷(1+0.5×字牌阻力)；×巡目；_drop(·,2k)",
    "四暗刻": "暗刻/4，暗刻≥3",
    "七对子": "对子数查表（3/4/5/6 对 = 1:5:35:350）；÷(1+0.3×顺子强度)",
    "混一色": "(主门数+字牌)占比减 1/3 零点；÷(1+2×线外搭子)；×巡目；_drop；减线外宝牌 3/张",
    "大四喜": "4 刻直接满分（与小四喜互斥）",
    "一通": "每段：成形 1.0 / 两面 0.6 / 嵌张 0.5 / 0；取最好花色，(成形段+0.5×搭子段)/3",
    "三色": "每门每档：成形 1.0 / 两面 0.6 / 嵌张 0.5 / 单张 0；取最好 rank，(成形门+0.5×搭子门)/3",
    "役牌": "刻 4.135×s，对 2.274×s，孤张 0.517×s；三元 s=1.0，场风 0.8，自风 0.6",
    "清老头": "_grp_prog(幺九数牌组)×(1−中张占比)÷(1+0.5×字牌阻力)",
    "小四喜": "3刻+对 1.0 / 3刻 0.7 / 2刻+对 0.3 / 2刻 0.2 / 1刻+对 0.1",
    "字一色": "_grp_prog(字牌组)×(1−数牌占比)",
    "绿一色": "_grp_prog(绿牌组)×(1−非绿占比)",
    "断幺": "danyao_a × t(幺九枚) × r(面子进度)，t=max(0,1−0.015n(n+1))",
    "平和": "r/need；刻子 ÷(1+1.5×n)；超一对 ÷(1+0.5×(n−1))；役牌雀头 ×0.6",
    "一杯口": "最长连续对子段 (len−1)/2",
    "对对和": "(3×刻+2×对)/(3need+2)；÷(1+0.35×中张搭子强度)；_drop",
    "三暗刻": "(暗刻+0.5×对)/3，暗刻≥1，_drop",
    "大三元": "3刻 1.0 / 2刻+对 0.4 / 2刻 0.2 / 1刻+对 0.1",
    "小三元": "2刻+对 1.0 / 2刻+单 0.6 / 1刻+对 0.3",
    "混老头": "_grp_prog(幺九字牌组)×(1−中张占比)，_drop",
    "三色同刻": "(成形门数−1)/2；一成形+两对 0.3（该档 _drop）",
    "纯全带": "混全带分 × (junchan_extra/chanta)",
    "混全带": "_yao_groups/need，_drop；门禁：断幺 raw<2.0 且无中张刻子",
}


def _row(cells) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def _table(headers, rows) -> list[str]:
    out = [_row(headers), "|" + "|".join("---" for _ in headers) + "|"]
    out.extend(_row(r) for r in rows)
    return out


def main() -> int:
    recs = []
    old_sum = new_sum = 0.0
    for i, (name, field, pmax, han, rate, shape) in enumerate(ROWS, 1):
        old, han_chk, pct = _old(name, pmax)
        if han_chk is not None:
            assert han_chk == han, f"{name}: _PROB_HAN {han_chk} != 本表 {han}"
        new = han * rate / 100.0 * PPH
        recs.append((i, name, field, pmax, han, pct, old, rate, new, shape))
        old_sum += old
        new_sum += new

    by_name = {r[1]: r for r in recs}
    rest = [n for n in by_name if n not in YAKUMAN and n not in SASHITE]

    out: list[str] = []
    add = out.append

    add("# 役种参数（`prog × 听牌后和率` 口径）")
    add("")
    add("由 `tools/check/dump_yaku_table.py` 从 `mjbot/potential.py` 生成。改和率或番数后重跑。")
    add("")
    add("**口径（2026-12-13 定）：**")
    add("")
    add("- 分值 = `番数 × prog × 和率(turn) × yaku_pph`，`yaku_pph = 38.372`")
    add("- `prog ∈ [0,1]`：该役的完成进度，**`prog = 1` 即听牌**")
    add("- `和率(turn) = 基准 × 0.7^(0.2·turn)`，`turn` = 自己已摸次数")
    add("- 24 项**全部**走这条路线（含原来走 raw 的 8 项）")
    add("- 旧口径（2026-12-11 的 16 条经验曲线）**作废**，只在表里留作对比")
    add("")
    add("**数据来源：** 番数、旧满分列 = **已查**（`mjbot/potential.py` 的 `_PROB_HAN` / "
        "`_PROB_CURVE`，脚本直接 import 读取）；「听牌后和率」全部 = **推的**，"
        "国士 70% 是给定的锚点。")
    add("")
    add(f"旧满分合计 {old_sum:.4f}，新满分合计 {new_sum:.2f}，"
        f"**量级 {new_sum / old_sum:.3f}×**。")
    add("")
    add("## 主表")
    add("")
    add("最后一列「进度/计算」是**当前代码**的算法（未随新口径修订），重构时按它找改哪一段。")
    add("")
    main_rows = []
    for i, name, field, pmax, han, pct, old, rate, new, shape in recs:
        tag = "†" if name == "大四喜" else ""
        main_rows.append([
            i, name, f"`{field}`", f"{pmax:g}", han,
            "" if pct is None else f"{pct:.1f}",
            f"{old:.4f}", rate, f"{new:.2f}{tag}",
            f"{new / new_sum * 100:.2f}%", f"{new / old:.2f}x", shape,
            PROGRESS[name],
        ])
    main_rows.append(["", "合计", "", "", "", "",
                      f"{old_sum:.4f}", "", f"{new_sum:.2f}",
                      "100%", f"{new_sum / old_sum:.3f}x", "", ""])
    out.extend(_table(
        ["#", "役", "字段", "prog上界", "番", "旧P%", "旧满分",
         "和率%", "新满分", "新占比", "倍数", "典型听牌形态", "进度/计算"],
        main_rows))
    add("")
    dbl = 26 * 30 / 100.0 * PPH
    add("**† 大四喜番数待定。** 表里按单倍役满 13 番算 = 149.65；"
        f"按天凤双倍役满 26 番算 = **{dbl:.2f}**（约国士的 86%，"
        f"总量变 {new_sum - 149.65 + dbl:.2f}）。")
    add("")

    # ── 巡目衰减 ──
    add("## 巡目衰减（24 项同一个因子）")
    add("")
    add("`和率(turn) = 基准 × 0.7^(0.2·turn)`。国士 70% 在 turn=10.4 时落到 1/3。")
    add("")
    turns = [0, 3, 5, 8, 10, 12, 15, 17]
    out.extend(_table(
        ["turn"] + [str(t) for t in turns],
        [["因子"] + [f"{0.7 ** (0.2 * t):.3f}" for t in turns],
         ["国士%"] + [f"{70 * 0.7 ** (0.2 * t):.1f}" for t in turns]]))
    add("")

    # ── 国士进度 ──
    add("## 国士进度")
    add("")
    add("```")
    add("prog = k / (12 × (1 + 0.4 × (12 − k)))")
    add("       ÷ (1 + 0.6 × 中张搭子分)")
    add("       ÷ (1 + 0.75 × 中张宝牌张数)")
    add("```")
    add("")
    add("- `k` = 已集齐的幺九字牌种类数，归一化基准 `k = 12`（12 种 + 一对 = 单骑听）")
    add("- **两个中张惩罚都是乘性阻力**：中张搭子系数 0.6、中张宝牌系数 0.75")
    add("- 听牌态（13 张全是幺九字）两个阻力自动为 0，`prog = 1`")
    add("")
    kok_rows = []
    for k in range(6, 14):
        d = 12 - k
        prog = k / (12.0 * (1.0 + 0.4 * d))
        note = ""
        if k == 12:
            note = "12 种 + 一对 = 单骑听，向听 0"
        elif k == 13:
            note = "13 种各一张 = 十三面听（prog 溢出，已确认保留）"
        kok_rows.append([k, d, f"{prog:.4f}", f"{20.0 * prog:.2f}",
                         f"{13 * prog * 0.70 * PPH:.2f}", note])
    out.extend(_table(["k", "12−k", "prog(无阻力)", "raw=20·prog",
                       "分值(turn=0)", "备注"], kok_rows))
    add("")
    add("**`k = 13` 的 `prog = 1.806` 是外推，不 clamp**——十三面听的稀有度和"
        "听牌后和率都足以支撑任何分值，630 已确认接受。")
    add("")
    add("两个中张阻力叠上去之后的折扣（`k = 12` 及 `k = 13` 时手牌全是幺九字，"
        "阻力恒为 0，不用查这张表）：")
    add("")
    disc_rows = []
    for r in (0, 1, 2, 3):
        for dm in (0, 1):
            if r == 3 and dm == 1:
                continue
            disc = 1.0 / (1.0 + 0.6 * r) / (1.0 + 0.75 * dm)
            disc_rows.append([r, dm, f"{disc:.3f}",
                              f"{0.4630 * disc:.3f}", f"{0.2564 * disc:.3f}"])
    out.extend(_table(["中张搭子", "中张宝牌", "阻力折扣",
                       "k=10 后 prog", "k=8 后 prog"], disc_rows))
    add("")

    # ── 影响 ──
    add("## 影响（改代码前必须知道的三件事）")
    add("")
    add("**一、满分合计涨到 3.866 倍。** 511.46 → 1977.31。实际 `yaku_value` 均值"
        "**不一定**同比例涨（取决于 prog 分布），但量级变了就必须同步调 `Weights.yaku`，"
        "否则 bot 会突然变得极想做大牌。")
    add("")
    grp_rows = []
    for label, names in (("役满", YAKUMAN), ("染手", SASHITE), ("其余常规+组合", rest)):
        o = sum(by_name[n][6] for n in names)
        w = sum(by_name[n][8] for n in names)
        grp_rows.append([label, len(names),
                         f"{o / old_sum * 100:.2f}%", f"{w / new_sum * 100:.2f}%"])
    out.extend(_table(["分组", "项数", "旧占比", "新占比"], grp_rows))
    add("")
    add("**二、役满占比从 54.7% 涨到 71.1%。** 8 项 raw 从「字段值 3~24 分」跳到"
        "「番数 × 和率 × pph = 21~180 分」，涨 6~15 倍。**这是已定的改动**"
        "（raw 路线一并移入 pph），但占比变化要另外消化——要么调 `Weights.yaku`，"
        "要么靠和率重标。")
    add("")
    add("**三、涨幅最离谱的几项**（全是旧 P_max 极低的项）：")
    add("")
    low_old = {
        "大三元": "成役 0.7%（三刻极难凑齐，但凑齐后听牌和率并不低）",
        "纯全带": "成役 0.9%（同一项同时要混全带 + 全带幺九）",
        "混全带": "成役 1.1%（门禁严，满进度样本少）",
        "绿一色": "raw 12 分，本就按「役满」给，但没乘番数",
        "小四喜": "raw 12 分，同上",
    }
    wild_rows = []
    for name in sorted(by_name, key=lambda n: -by_name[n][8] / by_name[n][6])[:5]:
        r = by_name[name]
        wild_rows.append([name, f"{r[6]:.4f}", f"{r[8]:.2f}",
                          f"{r[8] / r[6]:.2f}x", low_old.get(name, "")])
    out.extend(_table(["役", "旧满分", "新满分", "倍数", "旧满分为什么低"], wild_rows))
    add("")
    add("这几项翻 13~39 倍，根因是**旧 P_max 混了「做牌失败」**——大三元进度满的样本里"
        "只有 0.7% 最终成役。新口径把这两段拆开，`prog = 1` 只承担后半段。"
        "涨幅大不等于和率给错，但真要压它们，能调的只有和率。")
    add("")

    # ── 待确认 ──
    add("## 待确认")
    add("")
    add("**1. 24 个和率值全部是推的**（国士 70% 是锚点，其余按典型听牌张数递减）。"
        "这是这次修订最关键的输入，代码改完就按这张表跑，之后调不回来只能靠权重补。")
    add("")
    add(f"**2. 大四喜番数**：按 13 番 = 149.65；按 26 番 = {dbl:.2f}（约国士的 86%）。")
    add("")
    add("**3. `prog 上界` 有几项不是常数**：役牌可到 `4.135 × 3 = 12.405`（三役牌刻）、"
        "断幺随副露 `need` 变（`1.538 × (need + 1)`）。归一化要用**动态上界**"
        "并 clamp 到 1，不能写死表里的数。")
    add("")

    # ── 代码改动清单 ──
    add("## 代码改动清单（待做，本轮未动）")
    add("")
    plan = [
        ("1", "`potential.py:991` `_PROB_HAN`",
         "加 8 项：大四喜 13(或26)、小四喜 13、字一色 13、绿一色 13、"
         "清老头 13、小三元 2、混老头 2、三色同刻 2"),
        ("2", "新增 `_YAKU_PROG_MAX`",
         "24 项的 raw 上界（表里 prog上界 列）；役牌/断幺要动态算再 clamp"),
        ("3", "新增 `_YAKU_WIN_RATE`", "24 项的和率基准（表里 和率% 列 / 100）"),
        ("4", "`potential.py:1041` `_score`",
         "第 1 条路改成 `han × prog × win_rate × turn_factor × pph`；签名加 `turn`"),
        ("5", "全部 `_score(...)` 调用点", "传 `turn`（`yaku_parts` 已有该参数）"),
        ("6", "`potential.py:2521` 国士",
         "prog 改 `k/(12×(1+0.4×(12-k))) ÷(1+0.6×搭子分) ÷(1+0.75×中张宝牌数)`"),
        ("7", "`_PROB_CURVE` / `_prob_pct`", "废弃或保留给 `yaku_prob` 老路（默认关）"),
        ("8", "`_PROB_B`", "只服务 `yaku_prob` 老路，不受影响，保留"),
    ]
    out.extend(_table(["#", "位置", "改动"], plan))
    add("")
    add("**`turn_factor = 0.7 ** (0.2 * turn)`**，全 24 项共用一个因子。")
    add("")

    # ── 附录：进度/计算 ──
    path = ROOT / "役种参数.md"
    path.write_text("\n".join(out), encoding="utf-8")
    print(f"写出 {path}（{len(out)} 行）")
    print(f"旧合计 {old_sum:.4f}  新合计 {new_sum:.2f}  倍数 {new_sum / old_sum:.3f}x")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
