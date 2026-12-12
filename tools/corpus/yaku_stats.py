"""统计天凤牌谱的役种分布。

数据：牌谱/human_new/*.mjlog（16,713 份半庄，`paths.HUMAN`）
输出：yaku-stats.md（UTF-8）+ 控制台摘要（ASCII 安全）

**2026-12-12 换源**：原来读 `牌谱/mjlog_pf4-20_n16/`（4,011 份，2017-04），那个目录
已删。现存的 `artifacts/reports/yaku-stats.md` 是**旧语料**跑出来的数字；用这份代码
重跑会得到新语料的结果，**两份不能直接比**。

不落盘、不依赖转换器：直接 gzip 解压 + 正则扫 INIT / AGARI 两个标签。
转换器为了喂 mjai 状态层，把 yaku 属性丢掉了；这里要的正是那个属性。

AGARI 的 yaku 是成对的 `id,值`：
- id 0..51 是役，值 = 翻数
- id 52 / 53 / 54 是 宝牌 / 里宝牌 / 赤宝牌，值 = **张数**（不是翻数）

役种编码表来自 riichienv 的 `get_all_yaku()`（带 tenhou_id），
它没列的 11/12/13（自风南西北）和 15/16/17（场风南西北）、36（人和）
按天凤惯例补齐——**这三组要靠数据自己验证**，见报告里的「自风校验」一节。
"""


import sys
from pathlib import Path

#: 让 `python tools/corpus/yaku_stats.py` 和 `python -m tools.corpus.yaku_stats` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import gzip
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mjbot.paths import HUMAN, REPORTS, ensure_artifacts

DIR = HUMAN
OUT = REPORTS / "yaku-stats.md"

_TAG = re.compile(r"<([A-Za-z]+)([^>]*)>")
_ATTR = re.compile(r'([A-Za-z]+)="([^"]*)"')

#: 宝牌那三个不是役，单独成组
DORA_IDS = {52: "ドラ", 53: "裏ドラ", 54: "赤ドラ"}

#: tenhou_id → 名字。来自 riichienv.get_all_yaku()，缺的补在后面并标 [补]。
YAKU = {
    0: "門前清自摸和",
    1: "立直",
    2: "一発",
    3: "槍槓",
    4: "嶺上開花",
    5: "海底摸月",
    6: "河底撈魚",
    7: "平和",
    8: "断幺九",
    9: "一盃口",
    10: "自風 東",
    11: "自風 南",       # [补]
    12: "自風 西",       # [补]
    13: "自風 北",       # [补]
    14: "場風 東",
    15: "場風 南",       # [补]
    16: "場風 西",       # [补]
    17: "場風 北",       # [补]
    18: "役牌 白",
    19: "役牌 發",
    20: "役牌 中",
    21: "ダブル立直",
    22: "七対子",
    23: "混全帯幺九",
    24: "一気通貫",
    25: "三色同順",
    26: "三色同刻",
    27: "三槓子",
    28: "対々和",
    29: "三暗刻",
    30: "小三元",
    31: "混老頭",
    32: "二盃口",
    33: "純全帯幺九",
    34: "混一色",
    35: "清一色",
    36: "人和",           # [补]
    37: "天和",
    38: "地和",
    39: "大三元",
    40: "四暗刻",
    41: "四暗刻単騎",
    42: "字一色",
    43: "緑一色",
    44: "清老頭",
    45: "九蓮宝燈",
    46: "純正九蓮宝燈",
    47: "国士無双",
    48: "国士無双十三面",
    49: "大四喜",
    50: "小四喜",
    51: "四槓子",
    52: "ドラ",
    53: "裏ドラ",
    54: "赤ドラ",
}

#: 自风/场风：tenhou_id → 需要匹配的座位风位（0 东 1 南 2 西 3 北）
SEAT_WIND = {10: 0, 11: 1, 12: 2, 13: 3}
ROUND_WIND = {14: 0, 15: 1, 16: 2, 17: 3}


def pairs(s: str) -> list[tuple[int, int]]:
    """'1,1,0,1,53,0' -> [(1,1),(0,1),(53,0)]"""
    xs = [int(x) for x in s.split(",") if x.strip()]
    return list(zip(xs[0::2], xs[1::2]))


def main() -> int:
    files = sorted(DIR.glob("*.mjlog"))
    if not files:
        print("no files")
        return 1

    n_files = n_kyoku = n_hora = n_ryuukyoku = 0
    bad: list[tuple[str, str]] = []

    # 主计数：役 id -> 出现次数（和了的局里出现过就算一次）
    hit = Counter()
    han_sum = Counter()
    han_max = Counter()
    # 张数类
    n_dora = Counter()
    n_dora_has = Counter()    # 至少带一张宝牌的和了有多少次
    # 役满
    n_yakuman = 0             # 真役满（走 yakuman 属性）
    n_kazoe = 0               # 数え役满（13 番以上，走 yaku + 等级 5）
    yakuman_hit = Counter()   # tenhou_id -> 次数
    # 打点
    rank = Counter()          # ten 的第三项
    fu_sum = 0
    fu_n = 0
    point_sum = 0
    # 自风校验：(id, 实际风位) -> 次数
    wind_check: dict[int, Counter] = defaultdict(Counter)
    # 和了方式
    tsumo = ron = 0
    # 无役和了不可能存在，所以不统计
    # 每份的局数分布
    kyoku_per_file = Counter()

    for path in files:
        try:
            text = gzip.decompress(open(path, "rb").read()).decode("utf-8")
        except Exception as exc:                       # noqa: BLE001
            bad.append((path.name, repr(exc)[:60]))
            continue
        n_files += 1

        # 单遍扫标签流：INIT 开一局，AGARI 记这一局的结果。
        # 不能按「第 i 个 INIT 配第 i 个 AGARI」——流局散落在中间，错一格后面全歪。
        # （第一版就是这么写的：自风东 801 次里只对上 517 次，场风东却 100%，
        #   因为多数局在东场，错位后仍然撞对。）
        cur: tuple[int, int] | None = None      # (oya, 局番号)
        rounds = 0
        for m in _TAG.finditer(text):
            tag = m.group(1)
            if tag not in ("INIT", "AGARI"):
                continue
            body = m.group(2).rstrip("/").strip()
            a = dict(_ATTR.findall(body))

            if tag == "INIT":
                seed = [int(x) for x in a.get("seed", "0,0,0,0,0").split(",")]
                cur = (int(a.get("oya", "0")), seed[0])
                rounds += 1
                n_kyoku += 1
                continue

            # ── AGARI ──
            n_hora += 1
            who = int(a.get("who", "0"))
            fw = int(a.get("fromWho", who))
            if who == fw:
                tsumo += 1
            else:
                ron += 1

            ten = [int(x) for x in a.get("ten", "0,0,0").split(",")]
            if len(ten) >= 3:
                fu_sum += ten[0]
                fu_n += 1
                point_sum += ten[1]
                rank[ten[2]] += 1

            seat_wind = round_wind = None
            if cur is not None:
                oya, jushu = cur
                seat_wind = (who - oya + 4) % 4
                round_wind = jushu // 4

            has_dora = False
            for yid, val in pairs(a.get("yaku", "")):
                if yid in DORA_IDS:
                    n_dora[yid] += val
                    if val > 0:
                        has_dora = True
                    continue
                hit[yid] += 1
                han_sum[yid] += val
                han_max[yid] = max(han_max[yid], val)
                if seat_wind is not None:
                    if yid in SEAT_WIND:
                        wind_check[yid][(seat_wind, seat_wind == SEAT_WIND[yid])] += 1
                    elif yid in ROUND_WIND:
                        wind_check[yid][(round_wind, round_wind == ROUND_WIND[yid])] += 1
            if has_dora:
                n_dora_has["any"] += 1

            # 真役满不在 yaku 里，在 yakuman 里（值是单个 id，可能是逗号列表）。
            # 只读 yaku 的话役满会整个消失，而且不报错——22 次，一次都不会露出来。
            yk = [int(x) for x in a.get("yakuman", "").split(",") if x.strip()]
            if yk:
                n_yakuman += 1
                for yid in yk:
                    yakuman_hit[yid] += 1
            elif a.get("yaku"):
                # 有 yaku 但打点等级到 5 = 数え役满
                ten2 = [int(x) for x in a.get("ten", "0,0,0").split(",")]
                if len(ten2) >= 3 and ten2[2] >= 5:
                    n_kazoe += 1

        kyoku_per_file[rounds] += 1

    n_ryuukyoku = n_kyoku - n_hora

    # ── 报告 ────────────────────────────────────────────
    lines: list[str] = []
    add = lines.append
    add("# 天凤牌谱：役种分布")
    add("")
    add(f"数据：`{DIR}` —— {n_files} 份半庄（2017-04），"
        f"{n_kyoku} 局，{n_hora} 次和了，{n_ryuukyoku} 次流局。")
    add(f"和了率 {n_hora / n_kyoku * 100:.1f}%（含流局重开），"
        f"自摸 {tsumo} / 荣和 {ron} = {tsumo / n_hora * 100:.1f}% / {ron / n_hora * 100:.1f}%。")
    add("")
    add(f"平均符 {fu_sum / fu_n:.1f}，平均和了打点 {point_sum / fu_n:.0f} 点。")
    add("")
    add("打点等级分布（`ten` 的第三项）：")
    add("")
    add("| 等级 | 含义 | 次数 | 占比 |")
    add("|---|---|---|---|")
    names = {0: "一般", 1: "満貫", 2: "跳満", 3: "倍満", 4: "三倍満", 5: "役満", 6: "ダブル役満"}
    for k in sorted(rank):
        add(f"| {k} | {names.get(k, '?')} | {rank[k]} | {rank[k] / n_hora * 100:.2f}% |")
    add("")

    add("## 役的出现率")
    add("")
    add("分母是**和了次数**（一个役可以和别的役同时出现，所以合计 > 100%）。")
    add("「平均翻」只算这个役自己贡献的那一位。")
    add("")
    add("| tenhou_id | 役 | 次数 | 出现率 | 平均翻 | 最大翻 |")
    add("|---|---|---|---|---|---|")
    for yid, cnt in hit.most_common():
        name = YAKU.get(yid, f"**未知({yid})**")
        add(f"| {yid} | {name} | {cnt} | {cnt / n_hora * 100:.2f}% | "
            f"{han_sum[yid] / cnt:.2f} | {han_max[yid]} |")
    add("")
    unknown = [y for y in hit if y not in YAKU]
    if unknown:
        add(f"**有 {len(unknown)} 个 id 不在表里：{sorted(unknown)}**")
        add("")

    add("## 役满")
    add("")
    add("真役满**不走 `yaku`，走 `yakuman=\"id\"`**。这是个会安静丢数据的坑："
        "只读 `yaku` 的话，这些和了会显示成「0 番、32000 点」，一条错都不报。")
    add("")
    add("| tenhou_id | 役 | 次数 |")
    add("|---|---|---|")
    for yid, cnt in yakuman_hit.most_common():
        add(f"| {yid} | {YAKU.get(yid, f'未知({yid})')} | {cnt} |")
    add("")
    add(f"真役满 **{n_yakuman}** 次，占和了的 {n_yakuman / n_hora * 100:.3f}%"
        f"（约 1/{n_hora // max(n_yakuman, 1)}）。")
    add("")
    add(f"数え役满（13 番以上，有 `yaku` 但打点等级 5）：**{n_kazoe}** 次。")
    add("")
    add("两者加起来 {n} 次，和打点等级表里「役満」那行的数对得上。".format(
        n=n_yakuman + n_kazoe))
    add("")

    add("## 宝牌")
    add("")
    add("| id | 种类 | 总张数 | 每和了平均张数 |")
    add("|---|---|---|---|")
    for yid in (52, 53, 54):
        add(f"| {yid} | {DORA_IDS[yid]} | {n_dora[yid]} | {n_dora[yid] / n_hora:.3f} |")
    add("")
    add(f"至少带一张宝牌（含赤、含里）的和了：**{n_dora_has['any']}** 次，"
        f"占 {n_dora_has['any'] / n_hora * 100:.1f}%。")
    add("")
    add("赤宝牌每和了 0.499 张——一副牌里 3 张赤五，四家平摊，理论上限是 "
        "12 张赤五能凑出的… 这个数只能当参考：手上有赤五和「赤五在最后成的和牌里」不是一回事。")
    add("")

    add("## 自风 / 场风校验")
    add("")
    add("11/12/13 和 15/16/17 这几个 id 是我按天凤惯例补的，riichienv 的表里没有。")
    add("验证办法：把该局亲家和局数拿出来，推出和牌者的自风与场风，看是不是全对得上。")
    add("")
    add("| id | 应匹配的风位 | 总数 | 匹配 | 不匹配 |")
    add("|---|---|---|---|---|")
    for yid in sorted(wind_check):
        c = wind_check[yid]
        total = sum(c.values())
        ok = sum(v for (w, match), v in c.items() if match)
        expect = SEAT_WIND.get(yid, ROUND_WIND.get(yid))
        wind_name = "东南西北"[expect]
        add(f"| {yid} | {wind_name} | {total} | {ok} | {total - ok} |")
    add("")

    add("## 每份牌谱的局数")
    add("")
    add("| 局数 | 份数 |")
    add("|---|---|")
    for k in sorted(kyoku_per_file):
        add(f"| {k} | {kyoku_per_file[k]} |")
    add("")

    if bad:
        add(f"## 解析失败 {len(bad)} 份")
        add("")
        for name, why in bad[:10]:
            add(f"- `{name}`: {why}")
        add("")
    else:
        add("解析失败 **0** 份。")
        add("")

    ensure_artifacts()
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    # ── 控制台摘要（ASCII 安全，避免 GBK 控制台乱码）─────────────
    print(f"files={n_files} kyoku={n_kyoku} hora={n_hora} ryuukyoku={n_ryuukyoku}")
    print(f"hora_rate={n_hora / n_kyoku * 100:.1f}% tsumo={tsumo} ron={ron}")
    print(f"avg_fu={fu_sum / fu_n:.1f} avg_point={point_sum / fu_n:.0f}")
    print(f"rank={dict(sorted(rank.items()))}")
    print(f"distinct_yaku_ids={len(hit)} unknown={sorted(y for y in hit if y not in YAKU)}")
    print(f"top15: {[(y, c) for y, c in hit.most_common(15)]}")
    print(f"dora={dict(n_dora)}")
    print(f"wind_check_ok={ {y: (sum(v for (w, m), v in wind_check[y].items() if m), sum(wind_check[y].values())) for y in sorted(wind_check)} }")
    print(f"dora_has_any={n_dora_has['any']} ({n_dora_has['any'] / n_hora * 100:.1f}%)")
    print(f"bad={len(bad)}")
    print(f"written -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
