"""生成 `役种参数.md`：25 项役种「口径 B」全表。

    python tools/check/dump_yaku_table.py
    python tools/check/fmt_md_tables.py --write     # 对齐表格宽度

**只出表，不动 `mjbot/potential.py`。** 番数、和率、偏好、满分全部从代码里
直接 import 读（`_PROB_HAN` / `_WIN_RATE` / `_YAKU_PREF` / `_full_value`），
所以改了那边重跑本脚本，文档不会和代码漂——2026-12-14 之前这份文档漂过一次
（写着「口径 B 待做」的旧表 + 计划中的国士公式，而代码早已是另一套）。

脚本开头几条 assert 是**文档与代码的一致性闸**：项数变了、
`大四喜` 被接线了，都会在这里失败，而不是安静地写出一份过时的表。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot import potential as P

CFG = P.PotentialConfig()
#: 满分表按**公式原值**算（`scale = 1.0`），不按当前默认——这样 25 项的满分是
#: 「番数 × 和率 × pph × 偏好」的定义值，和 `yaku_pref_scale` 取多少无关；后者
#: 是量级旋钮，名义满分是表值 × 它。逐项名义和不等于实际 `yaku_value`
#: （见「名义总分 vs 实际 `yaku_value`」一节）。当前默认写在下面的说明里。
FULL_CFG = P.replace(CFG, yaku_pref_scale=1.0) if hasattr(P, "replace") else CFG

#: 役名 → `PotentialConfig` 里那个「旧字段」。
#: **口径 B 下这些字段只在 `yaku_pph = 0` 时被读**（当 fallback），改它们不再
#: 影响默认行为的量级——分值上界已经由「番数 × 和率 × 偏好」决定。
FIELD = {
    "断幺": "danyao_a", "役牌": "yakuhai_triplet", "混一色": "honitsu",
    "清一色": "chinitsu_extra", "对对和": "toitoi", "三色": "sanshoku",
    "一通": "ittsu", "混全带": "chanta", "纯全带": "junchan_extra",
    "七对子": "chiitoi", "小三元": "shousangen", "一杯口": "iipeikou",
    "平和": "heiping", "混老头": "honroutou", "三色同刻": "sanshoku_doukou",
    "三暗刻": "ankan_triplet", "四暗刻": "suuankou", "国士": "kokushi",
    "大三元": "daisangen", "清老头": "chinroutou", "小四喜": "shousuushii",
    "大四喜": "daisuushii", "字一色": "tsuuiisou", "绿一色": "ryuuiisou",
    "九莲宝灯": "chuuren",
}

YAKUMAN = ("国士", "四暗刻", "大三元", "清老头", "小四喜", "大四喜",
           "字一色", "绿一色", "九莲宝灯")
SASHITE = ("清一色", "混一色")

#: 2026-12-14 逐行核对过代码的进度口径（`yaku_parts` 各段）；
#: 2026-12-16 v1.0.7 同步 7 项无曲线役的 `_out_rival_cost` 线外阻力。
PROGRESS = {
    "断幺": "`danyao_a × t(幺九枚) × r`，`t = max(0, 1 − 0.015n(n+1))`",
    "役牌": "刻 / 对 / 孤张加权；三元 s=1.0、场风 0.8、自风 0.6",
    "混一色": "主门+字牌占比 −1/3 零点；÷(1+2×线外搭子)；×巡目；`_drop`；线外宝牌 −3/张",
    "清一色": "主门数牌占比 −1/3 零点；÷(1+2×线外搭子)；÷(1+0.5×成对字牌)；×巡目；`_drop(·,2)`",
    "对对和": "暗刻 9 / 明刻 7 / 对子 = 2·w；top5；组数 ≤3 ×0.65 / =4 ×0.85 / ≥5 ×1.0；`prog = min(1, 折后分/20)`；`_drop`",
    "三色": "每门 成形 1.0 / 两面 0.6 / 嵌张 0.5；取最好 rank，(成形门 + 0.5×搭子门)/3",
    "一通": "每段 成形 1.0 / 两面 0.6 / 嵌张 0.5；取最好花色，(成形段 + 0.5×搭子段)/3",
    "混全带": "互斥拆组打分 + 倍率（`prog = min(1, 总分/12)`，`_base = chanta×prog²`）→ 同形设计曲线 `y = 100 × x^2.486365`（`x = _base/chanta = (raw/12)²`，raw = `_chanta_new_total` 原始总分满 12；显式锚点 raw 8.5（x=0.50173611）→ 18.0%，末值 100 = 满值百分比，完成度 = (raw/12)^4.973；2026-12-16 v1.0.5，旧 2026-12-11 PAVA 观测曲线作废）；否决 345/456/567 顺子、4~6 暗刻、2~8 暗杠（特例）、不带幺副露",
    "纯全带": "混全带分 × `junchan_extra/chanta`（走共通项总分）；与混全带同形设计曲线 `y = 100 × x^2.486365`（`x = _base/chanta = (raw/12)²`，锚点 raw 8.5 → 18.0%，末值 100 = 满值百分比，2026-12-16 v1.0.5；旧 2026-12-11 观测曲线末值 0.8934 作废）；一张字牌都没有时才给；偏好 1.2（照清一色）",
    "七对子": "对子数查表（3~6 对 = 1 : 5 : 35 : 350）；÷(1 + 0.3×顺子强度)",
    "小三元": "`_triple_sum(三元)/79`：刻子 30 / 对子 6 / 单张 1；2 刻 + 1 对 = 66 分是小三元成役态、也是最高基础进度（66/79 ≈ 83.5%；之后还要 ÷(1 + `_out_rival_cost`)）；若沿用大三元那条 /90，成役态只拿 66/90 ≈ 73%，所以取 79",
    "一杯口": "最长连续对子段 `(len − 1)/2`",
    "平和": "`r/need`；刻子 ÷(1 + 1.5×n)；超一对 ÷(1 + 0.5×(n−1))；役牌雀头 ×0.6",
    "混老头": "`_grp_points(幺九+字)/85`，刻+对 ≥4 组 ×1.8；÷(1 + `_out_rival_cost`)（只数完全由线外牌组成的顺子/刻子 2.0、对子 1.1、两面搭子 1.0（只计 23~78；边张/嵌张不计，不做嵌张最大匹配）、线外宝牌 1.5/张；线外浮牌、线内结构、混合搭子不计；2026-12-16 v1.0.7）；`_drop`；三对起",
    "三色同刻": "`_triple_sum(同 rank 三门)/90`；÷(1 + `_out_rival_cost`)（线内 = 最佳 rank 的三门，v1.0.7）",
    "三暗刻": "`(暗刻 + 0.5×对)/3`，暗刻 ≥1；`_drop`",
    "四暗刻": "`(暗刻 + 0.5×对)/4`，暗刻 ≥3，门清",
    "国士": "`kinds/13 ÷ (1 + 0.3×中张枚)`；集 ≥6 种",
    "大三元": "`_triple_sum(三元)/90`",
    "清老头": "`_grp_points(111/999)/85`，组 ≥4 ×1.8；÷(1 + `_out_rival_cost`)（线内 = 数牌幺九 6 种；2026-12-16 v1.0.7 起不再用 `_honor_cost`，字牌孤张不计）；`_drop`",
    "小四喜": "档位 3刻+对 1.0 / 3刻 0.7 / 2刻+对 0.3 / 2刻 0.2 / 1刻+对 0.1；÷(1 + `_out_rival_cost`)（线内 = 风牌 4 种，v1.0.7）；四风各≥2 张 ×1.1",
    "大四喜": "**键恒 0**（`YAKU_KEYS` 保留、`yaku_parts` 不赋值）——与小四喜档位共线（四风各 ≥2 张 ×1.1，clamp 到 1.0）",
    "字一色": "`_grp_points(字牌)/85`，组 ≥4 ×1.8；÷(1 + `_out_rival_cost`)（线内 = 字牌 7 种，v1.0.7）；`_drop`",
    "绿一色": "`_grp_points(绿)/85`（234s 顺子 20/组）；÷(1 + `_out_rival_cost`)（线内 = `_GREEN` 234s/666s/888s/发 6 种，v1.0.7）",
    "九莲宝灯": "同色 1112345678999：1/9 逐张边际 1:2:4（累计 1/3/7，第 4 张封顶 7）；2~8 每种至少一张 +1（共 7）；满分 21；÷21；÷(1 + 0.3×门外杂牌张数)；同门加权 ≥8 才进曲线",
}

#: 有名无实的项：`_PROB_HAN` 里有番数（大四喜 13），`yaku_parts` 用
#: `dict.fromkeys(YAKU_KEYS, 0.0)` 初始化后从不给它赋值，所以值恒为 0；
#: `yaku_split` 的 25 列契约仍保留该键（恒 0）。满分只在生成名义表时
#: 由 `_full_value` 算出，是名义值、不进 `yaku_value`。
#: 契约 / 口径债见「名义总分 vs 实际 `yaku_value`」与「待办」。
DEAD = {
    "大四喜": "0.9.235 起与小四喜「档位共线」（四风各 ≥2 张 ×1.1），不单独出项",
}

#: 2026-12-13 那套**逐项和率推值**（国士 70% 是用户锚点，其余按典型听牌张数
#: 递减）。2026-12-14 口径 B 改成**统一 0.70**（四暗刻 0.30）后没有采用，
#: 只留作将来「逐项重标和率」的起点。
OLD_WIN_RATE = {
    "国士": 70, "清一色": 58, "四暗刻": 28, "七对子": 38, "混一色": 52,
    "大四喜": 30, "一通": 52, "三色": 52, "役牌": 40, "清老头": 30,
    "小四喜": 32, "字一色": 30, "绿一色": 36, "断幺": 55, "平和": 58,
    "一杯口": 50, "对对和": 40, "三暗刻": 34, "大三元": 26, "小三元": 28,
    "混老头": 33, "三色同刻": 32, "纯全带": 32, "混全带": 33,
}

#: 口径 B 之前的旧满分总量（`yaku_value` 字段值直接当满分）。
OLD_TOTAL = 511.4567


def _row(cells) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def _table(headers, rows) -> list[str]:
    out = [_row(headers), "|" + "|".join("---" for _ in headers) + "|"]
    out.extend(_row(r) for r in rows)
    return out


def _pct(x: float) -> str:
    return f"{x * 100:g}%"


def main() -> int:
    assert len(P._PROB_HAN) == 25, f"_PROB_HAN 不是 25 项: {len(P._PROB_HAN)}"
    assert len(P.YAKU_KEYS) == 25, f"YAKU_KEYS 不是 25 项: {len(P.YAKU_KEYS)}"
    assert set(P._PROB_HAN) == set(P.YAKU_KEYS), "_PROB_HAN 与 YAKU_KEYS 不同集"
    assert CFG.yaku_pph > 0.0, "yaku_pph = 0 时本表不成立（走的是旧字段路线）"

    full = {k: P._full_value(k, FULL_CFG) for k in P.YAKU_KEYS}
    total = sum(full.values())
    dead_total = sum(full[k] for k in DEAD)
    live_total = total - dead_total

    #: 2026-12-14 晚：「四条满分关系」的断言连同 `tests/test_potential.py` 里那份一起删了
    #: ——偏好是手拍粗值，接下来要按项间比例微调。

    #: `大四喜` 目前只保留键、值恒 0。它一旦被真接线，这一行会失败——
    #: 那时回来重定「保留键、名义剔除」还是「双倍役满真接线」，再改文档。
    src = Path(P.__file__).read_text(encoding="utf-8")
    assert 'out["大四喜"]' not in src, "大四喜接线了：重定 DEAD/名义口径并重跑本脚本"

    out: list[str] = []
    add = out.append

    add("# 役种参数（口径 B：番数 × 和率 × pph × 偏好）")
    add("")
    add("由 `tools/check/dump_yaku_table.py` 从 `mjbot/potential.py` **直接 import 生成**。"
        "改番数 / 和率 / 偏好后重跑，不要手改本文件。")
    add("")
    add("**口径 B（2026-12-14，0.9.236 落地）：** 一项在满进度时的分值 =")
    add("")
    add("~~~")
    add("V = 番数 × 和率 × yaku_pph × 偏好 × yaku_pref_scale")
    _rates = " | ".join(f"{v:g}" for v in sorted(set(P._WIN_RATE.values()) | {P._WIN_RATE_DEFAULT}, reverse=True))
    _prefs = " | ".join(f"{v:g}" for v in sorted(set(P._YAKU_PREF.values()), reverse=True))
    add(f"  = 番数 × ({_rates}) × {CFG.yaku_pph} × ({_prefs}) × {CFG.yaku_pref_scale}")
    add("~~~")
    add("")
    add("五个乘数各管一件事，**跨项比例由「番数 × 和率 × 偏好」决定**：")
    add("")
    out.extend(_table(
        ["乘数", "写在哪", "管什么", "当前值"],
        [
            ["番数", "`_PROB_HAN`", "役本身的番（门清口径）", "1~13"],
            ["和率", "`_WIN_RATE`（缺省 0.70）", "满进度听牌后能不能和出去",
             f"缺省 {P._WIN_RATE_DEFAULT:g}；{len(P._WIN_RATE)} 项单独设（见主表）"],
            ["`yaku_pph`", "`PotentialConfig.yaku_pph`", "把「番」换成「分」的汇率", f"{CFG.yaku_pph}"],
            ["偏好", "`_YAKU_PREF`（缺省 1.0）",
             "项间偏好（2026-12-15 用户定；2026-12-16 v1.0.5 补纯全带 1.2，见下节）",
             f"{len(P._YAKU_PREF)} 项 ≠ 1.0（见下节）"],
            ["`yaku_pref_scale`", "`PotentialConfig.yaku_pref_scale`",
             "**全局量级**旋钮，不动项间比例", f"{CFG.yaku_pref_scale}"],
        ]))
    add("")
    add("### 形状：曲线只当形状")
    add("")
    add("满进度只是一个点，0 → 满之间还得有形状。两条路：")
    add("")
    n_curve = sum(1 for k in P.YAKU_KEYS if k in P._PROB_CURVE)
    out.extend(_table(
        ["路", "项数", "形状从哪来", "函数"],
        [
            ["曲线", str(n_curve),
             "`_PROB_CURVE`（x 0~1）归一化成 `P(x)/P(满) ∈ [0,1]`", "`_score`"],
            ["加和进度", str(len(P.YAKU_KEYS) - n_curve),
             "`yaku_parts` 那段自己算的 0~1 进度", "`_score_prog`"],
        ]))
    add("")
    add("**曲线不再决定跨项比例**（那是 0.9.116~0.9.235 的做法，靠 `_PROB_B` 逐项缩放）。"
        "现在曲线只提供「进度 0→1 之间怎么长」，量级全交给上面五个乘数。"
        "`_PROB_B` / `_prob_score` 只剩 `yaku_prob` 那条默认关闭的老路在用。")
    add("")
    add("**x 轴 2026-12-14 晚统一重标成 0~1**：节点 x = 旧分值 ÷ `_PROB_XMAX`"
        "（重标前的末节点；旧分值是 `yaku_pph=0` 时 `yaku_parts` 的 raw，不是番数、"
        "也不是概率）。`_prob_pct` 入口仍收旧分值、先除该分母；只换刻度，`P(x)` 不变。"
        "断幺 / 平和的起点略负（−0.0433 / −0.0625），三色 0.0250 起，其余从 0 起。")
    add("")
    _n_eq = sum(1 for k in P._PROB_CURVE
                if abs(P._PROB_XMAX[k] - getattr(CFG, FIELD[k])) < 1e-9)
    add(f"{n_curve} 条里 {_n_eq} 条的上界 == 旧字段值（raw = 字段 × 0~1 进度）；另 {n_curve - _n_eq} 条"
        "是复合公式或观测上界，不能按旧字段归一（断幺 x 上界 6.6903 vs `danyao_a` 1.538、"
        "国士 16.2426 vs `kokushi` 20 等）。")
    add("")
    out.extend(_table(
        ["役", "`_PROB_XMAX`（旧 x 上界）", "旧字段值", "相等？"],
        [[k, f"{P._PROB_XMAX[k]:g}", f"{getattr(CFG, FIELD[k]):g}",
          "是" if abs(P._PROB_XMAX[k] - getattr(CFG, FIELD[k])) < 1e-9 else "否"]
         for k in P._PROB_CURVE]))
    add("")

    add("## 满分主表（25 项）")
    add("")
    add("按 `YAKU_KEYS` 顺序（= `DiscardOption.yaku_split` 的列序，**线上契约**）。")
    add("")
    add("**这些是 `yaku_pref_scale = 1.0` 下的逐项满分名义和**（口径 B 的公式原值）；"
        f"默认 × `{CFG.yaku_pref_scale}` 后仍是**名义**：名义合计 "
        f"**{total * CFG.yaku_pref_scale:,.2f}**（纯全带 "
        f"{full['纯全带'] * CFG.yaku_pref_scale:.4f}、混全带 "
        f"{full['混全带'] * CFG.yaku_pref_scale:.4f}）。")
    add("")
    add("**实际总分不是 25/24 项直接相加**：`yaku_value` 走 `yaku_total(parts)`"
        "（v1.0.6 起，`mjbot/potential.py:1483-1497`），三条路线互斥取最高——"
        "`max(国士, 七对子, 一般型之和)`，一般型之和 = 除「国士」「七对子」外全部分项之和。"
        "名义和不是成役概率，也不是期望贡献。")
    add("")
    rows = []
    for i, k in enumerate(P.YAKU_KEYS, 1):
        has = k in P._PROB_CURVE
        pref = P._YAKU_PREF.get(k, 1.0)
        shape = "曲线" if has else "加和"
        if k in DEAD:
            shape += " †"
        rows.append([
            i, k, f"`{FIELD[k]}`", P._PROB_HAN[k],
            _pct(P._WIN_RATE.get(k, P._WIN_RATE_DEFAULT)),
            f"{pref:.2f}", f"{full[k]:.2f}", f"{full[k] / total * 100:.2f}%", shape,
        ])
    rows.append(["", "**名义合计**", "", "", "", "", f"**{total:,.2f}**", "100%", ""])
    out.extend(_table(
        ["#", "役", "旧字段", "番", "和率", "偏好", "满分", "占比", "形状"], rows))
    add("")
    add("**旧字段**列是 `PotentialConfig` 里那个名字。`yaku_pph > 0` 时它**不再决定该项满分上界**"
        "（满分由番数/和率/偏好给），但曲线项的 raw/x 仍由旧字段计算，改它会改变进度形状与中段得分，"
        "仍会影响实际得分；只有 `yaku_pph = 0` 时旧字段才作为整项旧分值 fallback。"
        "要改满分请改番数 / 和率 / 偏好。")
    add("")

    add("## 分组占比")
    add("")
    rest = [k for k in P.YAKU_KEYS if k not in YAKUMAN and k not in SASHITE]
    grp_rows = []
    for label, names in (("役满", YAKUMAN), ("染手", SASHITE), ("常规 + 组合", rest)):
        s = sum(full[k] for k in names)
        grp_rows.append([label, len(names), f"{s:,.2f}", f"{s / total * 100:.2f}%"])
    grp_rows.append(["合计", len(P.YAKU_KEYS), f"{total:,.2f}", "100%"])
    out.extend(_table(["分组", "项数", "满分合计", "占比"], grp_rows))
    add("")
    add(f"口径 B 把「役满名义占比」推到 {sum(full[k] for k in YAKUMAN) / total * 100:.1f}%"
        "（旧口径 54.7%）——役满的番数（13）不再被 P_max 稀释，"
        "**这是口径本身的推论，不是和率标定的结果**。要压只能靠偏好或和率。")
    add("")
    add("表里是**名义满分口径**（含不接线的大四喜）；名义上扣掉它之后役满占比 "
        f"{sum(full[k] for k in YAKUMAN if k not in DEAD) / live_total * 100:.1f}%。"
        "以上占比都是**名义满分份额**，不是成役概率或期望贡献。")
    add("")

    add("## 项间偏好 `_YAKU_PREF`（2026-12-15 00:12 用户逐项定；2026-12-16 v1.0.5 补纯全带 1.2）")
    add("")
    add("2026-12-14 晚删掉了 `tests/test_potential.py` 里钉住「四条满分关系」的断言，这些数不再要求互相成比例。"
        "2026-12-15 00:12 用户给了一份逐项清单，本表已按它改。"
        "2026-12-16 用户定（v1.0.5）：新增纯全带 1.2（照清一色），混全带仍 1.35（不额外加）；"
        "只改现役表，`_YAKU_PREF_LEGACY` 不变：")
    add("")
    out.extend(_table(
        ["役", "偏好", "满分"],
        [[k, f"{v:g}", f"{full[k]:.2f}"] for k, v in P._YAKU_PREF.items()]))
    add("")
    add("没列的项偏好都是 1.0（原样按番数）。**和率**也按同批清单逐项改了（`_WIN_RATE` 的 7 项，"
        f"缺省 {P._WIN_RATE_DEFAULT:g}；见满分主表「和率」列）。")
    add("")

    add("## 名义总分 vs 实际 `yaku_value`")
    add("")
    add("下表三项**全是名义和**（`_full_value` 逐项相加），不是实际 `yaku_value`，"
        "不是可达总分，也不是紧上界，更不是成役概率或期望贡献：")
    add("")
    out.extend(_table(
        ["口径（均为逐项名义和）", "项数", "合计"],
        [
            ["25 项名义（`_PROB_HAN` 全部，含大四喜）", 25, f"{total:,.2f}"],
            ["名义不含大四喜（24 项，仍不是实际总和）", 24, f"{live_total:,.2f}"],
            ["大四喜（名义项，实际值恒 0）", 1, f"{dead_total:,.2f}"],
        ]))
    add("")
    add("**实际总分**：`yaku_value` 调 `yaku_total(parts)`（v1.0.6 起，"
        "`mjbot/potential.py:1483-1497`）= `max(parts['国士'], parts['七对子'], 一般型之和)`；"
        "一般型之和 = 除「国士」「七对子」外全部分项之和（内部仍叠加）。"
        f"所以 25 项名义和 {total:,.2f} / 名义不含大四喜 {live_total:,.2f} / 默认 × "
        f"{CFG.yaku_pref_scale} 的 {total * CFG.yaku_pref_scale:,.2f} 都不能当实际总分或期望；"
        "真实取值要按三路线取最高算。")
    add("")
    add("**`大四喜` 是「保留键、值恒 0」，不是「`yaku_parts` 不输出这个键」**："
        "`YAKU_KEYS` 25 键含它；`yaku_parts` 用 `dict.fromkeys(YAKU_KEYS, 0.0)` 初始化，"
        "全函数从不给它赋值，所以 `parts['大四喜']` 恒 0；`yaku_split` 的 25 列契约"
        "包含它（值恒 0）。`mjbot/yaku.py:64,395` 的和牌结算仍按**双倍役满 2×**；"
        "潜力层 `_PROB_HAN['大四喜'] = 13`，四风各 ≥2 张时走小四喜 ×1.1、"
        "被 `min(1.0, …)` 截平到 1.0，四刻齐与成役小四喜在潜力层的基础档位同为满档"
        "（仍会被 `_out_rival_cost` 折减）——这是**设计债 / 口径债**。")
    add("")
    add("**不能只删 `_PROB_HAN` 那行**：25 键被 `_PROB_HAN` 与 `YAKU_KEYS` 的一致性断言、"
        "测试和 `yaku_split` 的线上契约锁住。要先定口径：**保留 25 键、从名义合计中剔除大四喜**，"
        "还是**真接线双倍役满**；未定之前，本表只把大四喜当名义项，不能当实际得分。")
    add("")

    add("## 量级：`yaku_pref_scale`（2026-12-14 历史）")
    add("")
    add("**当前默认（2026-12-18 核）**：`yaku_pref_scale = 0.35`（0.10.6 起；0.10.0~0.10.5 为 0.5）、"
        "`Weights.yaku = 0.0197`（v1.1.2 fixed-offset E+sum 联合条件 logit 重标，"
        "`mjbot/rule.py:425-427`）、`potential_pts_per_point = 63.0`（v1.0.2 G1/G2 由 126.0 下调，"
        "`mjbot/meld.py:576`）。下游早已变过，下面旧段里的 0.160 / 126.0 / 「没跟着动 / 被整体放大」"
        "不再是当前事实。")
    add("")
    add("**以下均为 2026-12-14 口径 B 刚落地时的历史记录**：当时的 0.160 / 126.0 / 12.84× / "
        "6.83× / 0.146 只属当时，**不再作当前量级证据**。")
    add("")
    add(f"当时：旧口径（字段值直接当满分）合计 {OLD_TOTAL:,.4f}，口径 B 名义 {total:,.2f}，"
        f"名义上 **{total / OLD_TOTAL:.2f}×**。但当时下游 `Weights.yaku`（`rule.py:395`，0.160）与 "
        "`potential_pts_per_point`（`meld.py:694`，126.0）还没有跟着重标，"
        "役种潜力在决策里被整体放大，行为整体偏移（当时冒烟）：")
    add("")
    out.extend(_table(
        ["指标", "口径 B 前", "口径 B 后（`scale = 1.0`，当时）"],
        [
            ["鸣牌 / 打牌", "0.300 ~ 0.313", "**0.691 ~ 0.727**（×2.3）"],
            ["满 1 副露", "21 ~ 23.5%", "35.3 ~ 40.9%"],
            ["满 2 副露", "6.2 ~ 7.5%", "21.2 ~ 22.9%"],
            ["满 3 副露", "0.8 ~ 1.6%", "8.5 ~ 10.0%"],
            ["立直", "20.9 ~ 24.8%", "13.4 ~ 16.3%"],
        ]))
    add("")
    add("口径 B 前后各一次冒烟，种子不同，所以只看比例关系；两次都是四席全 `all`、"
        "40 半庄、出错 0。**这是接线证据，不是强弱证据。**")
    add("")
    add("（历史）**实测缩放系数**（3,000 手随机 13 张，`yaku_pph = 0` vs 当时默认）：`yaku_value` 均值 "
        "**6.7531 → 46.1124**，比 **6.83×**。当时反解「要让总盘回到旧量级，`yaku_pref_scale ≈ 0.146`」；"
        "**不用满分总量比的 0.125**，因为进度分布不同（低进度样本多，均值比不等于满分比）。"
        "该 0.146 未采用，也不是当前建议。")
    add("")
    add("`yaku_pref_scale` 只整体平移、**不动项与项之间的比例**——所以扫它和扫「役种相对价值」"
        "是两件正交的事：先定量级，再谈项间比例。")
    add("")
    add("**已扫完并定档（2026-12-14，0.10.0）**：20 档 × 16,000 半庄。"
        "0.2~0.65 顺位彼此分不开（相邻 `t` < 1）、0.7 以上一致变差"
        "（`t` +3.3~+6.8）。0.10.0~0.10.5 取 0.5——落在「顺位分不开」"
        "段的中段，做役已明显增强（混一色副露每千座位场 54 → 118），副露量还没"
        "到人类上沿。表已清理（2026-12-17）。")
    add("")
    add("**2026-12-15 第二轮 2×2 定 0.35，0.10.6 起为默认**：保留 0.10.4 新表，"
        "`yaku_pref_scale` 0.5 vs 0.35 × `speed_weight` 随机区间 1.35~1.80 vs 1.10~1.60"
        "（2,000 种子 group 4 分位配对、8,000 半庄）：0.35 主效应显著更好——顺位 −0.0932"
        "（t −5.55）、奖励 +5.170（t +5.74）；三副露局占比 −1.433pp、每局鸣牌 −0.076、"
        "和了 +1.354pp。四格最好 1.10~1.60 × 0.35，成为 0.10.6 基线。"
        "表已清理（2026-12-17）。")
    add("")
    add("**`yaku_pph` 和 `yaku_pref_scale` 数学等价**（都在 `_full_value` 里当乘法因子），"
        "但扫量级只能用后者：`yaku_pph = 0` 是「关闭口径 B」的哨兵（`_score` 判 `> 0`），"
        "不能当连续旋钮；`yaku_pref_scale` 没有这层语义。**扫量级只动 `yaku_pref_scale`，"
        "`yaku_pph = 38.372` 冻结**，留着当「番 → 分」的汇率定义。")
    add("")
    add("## 每项的进度形状")
    add("")
    add("`形状` 列的「曲线」靠 `_PROB_CURVE` 归一化，「加和」是 `yaku_parts` 里直接算出来的 0~1。"
        "下表是**当前代码**的算法，改形状按它找段。")
    add("")
    out.extend(_table(
        ["役", "形状", "进度算法"],
        [[k,
          ("曲线" if k in P._PROB_CURVE else "加和") + (" †" if k in DEAD else ""),
          PROGRESS[k]] for k in P.YAKU_KEYS]))
    add("")
    add("**† 大四喜**：键保留、值恒 0（见「名义总分 vs 实际 `yaku_value`」一节与待办）；"
        "`_drop(x, k)` 是水滴化 `x**k`（k>1 压扁低段、不改端点）——`yaku_drop_k = 2.0`。")
    add("")

    add("## 想改分值，动哪里")
    add("")
    out.extend(_table(
        ["想改的东西", "位置", "注意"],
        [
            ["某项的番", "`potential.py` `_PROB_HAN`", "番数直接乘进满分"],
            ["某项的和率", "`potential.py` `_WIN_RATE`", "缺省 0.70，只列偏离项；加一项即可，不用动 `_score`"],
            ["某项的偏好", "`potential.py` `_YAKU_PREF`",
             "项间偏好（2026-12-15 用户逐项定；2026-12-16 v1.0.5 纯全带 1.2，照清一色）；满分关系断言已删，可自由调"],
            ["全局量级", "`yaku_pref_scale`（config）",
             f"不动项间比例；**当前 {CFG.yaku_pref_scale}**（0.10.6 起，第二轮 2×2 定；0.10.0~0.10.5 为 0.5）"],
            ["曲线形状", "`potential.py` `_PROB_CURVE`",
             "只影响 0→1 的长法，不影响满分；x 已重标成 0~1；混全 / 纯全 2026-12-16 v1.0.5 改为同形完成度设计曲线（锚点 raw 8.5 → 18.0%），旧观测 PAVA 曲线作废"],
            ["曲线 x 轴分母", "`potential.py` `_PROB_XMAX`", "旧分值 → 0~1 的除数（= 重标前末节点）；改它要连 `_PROB_CURVE` 的 x 一起改"],
            ["加和形状", "`yaku_parts` 里对应那段", "`_triple_sum` / `_grp_points` 是共用纯函数"],
            ["加一个新役", "4 处", "`YAKU_KEYS`、`yaku_parts`、`_PROB_HAN`、（曲线 或 `_score_prog`）；`YAKU_KEYS` 顺序是线上契约"],
        ]))
    add("")

    add("## 附：2026-12-13 的逐项和率推值（**未采用**）")
    add("")
    add("口径 B 初版统一取 0.70；2026-12-15 00:12 用户已逐项调了 7 项（见满分主表）。"
        "下表是 2026-12-13 的推值，**从未参与计算**。")
    add("")
    pairs = list(OLD_WIN_RATE.items())
    half = (len(pairs) + 1) // 2
    out.extend(_table(
        ["役", "旧和率", "役", "旧和率"],
        [[pairs[i][0], f"{pairs[i][1]}%",
          pairs[i + half][0] if i + half < len(pairs) else "",
          f"{pairs[i + half][1]}%" if i + half < len(pairs) else ""]
         for i in range(half)]))
    add("")

    add("## 待办")
    add("")
    add("1. **`_YAKU_PREF` / `_WIN_RATE`（2026-12-15 00:12 用户逐项定）**：0.10.5 第一轮 2×2 "
        "已在 1.35~1.80 区间把它判负（1−0 顺位 +0.0629，t +3.19）；**用户暂保留新表**，"
        "并在第二轮把 `yaku_pref_scale` 调到 0.35 作为 0.10.6 基线（三副露 −1.433pp、顺位 t −5.55）。"
        "旧表回滚不再是待办。")
    add("2. **`Weights.yaku` / `potential_pts_per_point` 标定状态**："
        "`Weights.yaku = 0.0197` 已在 v1.1.2 fixed-offset E+sum 联合条件 logit 重标、"
        "并经 5 折 OOF 固定复核（自由基线均值 0.019656 ± 0.000446；固定 0.0197 的 ΔLL "
        "+0.000005，95% CI 跨 0），但**没有单独的对局级单因子扫描**；"
        "`potential_pts_per_point = 63.0` 来自 v1.0.2 G1/G2（126→63），"
        "在 `Weights.yaku = 0.0197` 的新底座上**未联合复标**——若要做是另一项实验，尚未做。")
    add("3. **大四喜契约 / 口径债**：不是「删掉 `_PROB_HAN` 那行」可解——`YAKU_KEYS` 25 键含它，"
        "`_PROB_HAN` 与 `YAKU_KEYS` 的一致性断言、测试与 `yaku_split` 的 25 列线上契约都锁着；"
        "`yaku_parts` 初始化后该项恒 0，`yaku.py` 结算仍按双倍役满 2×，潜力层 `_PROB_HAN` 给 13 "
        "且四风各 ≥2 张的 ×1.1 被 `min(1.0, …)` 截平。需先定口径：保留键、名义合计剔除大四喜，"
        "还是真接线双倍役满；未定前只当名义项。")
    add("")

    add("## 当前状态 / 与标定关系（2026-12-18）")
    add("")
    add("- **当前默认**：`yaku_pref_scale = 0.35`、`Weights.yaku = 0.0197`、`potential_pts_per_point = 63.0`。")
    add("- **`Weights.yaku = 0.0197` 不是 `yaku_pph = 38.372`**：前者是役种潜力总分进决策打分的权重"
        "（`mjbot/rule.py:425-427`），v1.1.2 fixed-offset E+sum 联合条件 logit 重标 0.160 → 0.0197；"
        "后者是本表「番 → 分」的汇率（`mjbot/potential.py:675`），冻结。")
    add("- **OOF 5 折只复核了 `Weights.yaku` 固定为 0.0197 的版本**：自由基线 OOF 均值 0.019656 ± 0.000446，"
        "固定 0.0197 相对自由 baseline 的 ΔLL = +0.000005（95% CI −0.000004 ~ +0.000014，跨 0）；"
        "OOF 没有重估本表 `_PROB_HAN` / `_WIN_RATE` / `_YAKU_PREF` 的逐项取值，"
        "**不能称「役种表已标定」**，也没有单独的对局级单因子扫描。")
    add("- **`yaku_pph` 与 `yaku_pref_scale` 数学等价**（都乘在 `_full_value` 上）；"
        "扫量级只动 `yaku_pref_scale`，`yaku_pph` 冻结（`yaku_pph = 0` 是关闭口径 B 的哨兵）。")
    add("- `potential_pts_per_point = 63.0` 来自 v1.0.2 G1/G2（126 → 63，`mjbot/meld.py:576`），"
        "未在 `Weights.yaku = 0.0197` 的新底座上联合复标。")
    add("- 版本状态：v1.1.3 为当前默认并上线（2026-12-18；含 v1.1.1/v1.1.2 全部未发布改动"
        " + 臂3 struct 默认）；本表机器数值未因 v1.1.3 改动。")
    add("")
    path = ROOT / "役种参数.md"
    path.write_text(chr(10).join(out), encoding="utf-8")
    print(f"写出 {path}（{len(out)} 行）")
    print(f"名义 25 项 {total:,.2f}  名义不含大四喜 {live_total:,.2f}  "
          f"大四喜名义 {dead_total:,.2f}  倍数 {total / OLD_TOTAL:.2f}x"
          "（实际 yaku_value 不是逐项相加）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
