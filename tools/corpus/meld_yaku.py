"""人类侧逐役副露占比：每个役种的「副露和占比」。

**只读牌谱，不改任何源码。** 输出 `artifacts/reports/yaku-meld-split.md`。

数据：`牌谱/human_new/*.mjlog`（16,713 份，`paths.HUMAN`）。**2026-12-12 换源**：
原来读 4,011 份旧语料 `mjlog_pf4-20_n16`（已删）。现存报告是旧语料的数字，
用这份代码重跑会变，**两份不能直接比**。

和 `tools/check/probe_hora.py` 的「副露和占比」一列**同口径**：`AGARI` 的 `m`
属性非空 = 有鸣牌（**含暗杠**——暗杠不破门清，天凤仍记在 `m` 里），为空 = 门清和。
所以这一列比「真副露（吃/碰/明杠/加杠）」略宽，宽出来的就是暗杠；脚本里两种
口径都统计，差值摊在末尾的对照表里。

口径（按委托方给的）：
- `<AGARI m="...">` 的 `m` 非空 = 副露和，为空 = 门清和。
- `yaku` = 成对 `id,值`（值对役是番数，对 52/53/54 是张数）。
- 真役满另走 `yakuman="id"`，**两个都统计**。
- 别名：id 10-13 合并成「自风」，14-17 合并成「场风」，「役牌 發」→「役牌 发」。
  其余名字取项目 own 的简体名（mjbot/yaku.py 的 _HAN / _YAKUMAN 那套写法）。

复用而不是另抄：
- 役 id → 日文名：`tools.corpus.yaku_stats.YAKU`（原样 import）
- `id,值` 成对切分：`tools.corpus.yaku_stats.pairs`
- 宝牌 id：`tools.corpus.yaku_stats.DORA_IDS`
- 副露编码解码：`tools.corpus.mjlog2mjai.decode_meld`（能区分暗杠/明副露）

顺着 yaku_stats.py 的做法流式扫 `(INIT, AGARI)`，不按「第 i 个 INIT 配第 i 个 AGARI」——
流局散落在中间，那样会错位。

额外做了一层校验：`decode_meld` 认得出 `ankan`（暗杠）。**暗杠不破门清**，所以
「m 非空」比「真副露」宽一点。两者都算，差值就是暗杠。
"""

from __future__ import annotations

import gzip
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot.paths import HUMAN, REPORTS, ensure_artifacts  # noqa: E402
from tools.corpus.mjlog2mjai import decode_meld     # noqa: E402
from tools.corpus.yaku_stats import DORA_IDS, YAKU, pairs  # noqa: E402

_TAG = re.compile(r"<([A-Za-z]+)([^>]*)>")
_ATTR = re.compile(r'([A-Za-z]+)="([^"]*)"')

#: 日文名 → 项目简体名。只写「不一样」的那些，其余中日同形直接用 YAKU[id]。
RENAME = {
    "門前清自摸和": "门清自摸",
    "一発": "一发",
    "槍槓": "抢杠",
    "嶺上開花": "岭上开花",
    "河底撈魚": "河底捞鱼",
    "一盃口": "一杯口",
    "ダブル立直": "两立直",
    "七対子": "七对子",
    "混全帯幺九": "混全带幺九",
    "一気通貫": "一气通贯",
    "三色同順": "三色同顺",
    "三槓子": "三杠子",
    "対々和": "对对和",
    "混老頭": "混老头",
    "二盃口": "二杯口",
    "純全帯幺九": "纯全带幺九",
    "四暗刻単騎": "四暗刻单骑",
    "緑一色": "绿一色",
    "清老頭": "清老头",
    "九蓮宝燈": "九莲宝灯",
    "純正九蓮宝燈": "纯正九莲宝灯",
    "国士無双": "国士无双",
    "国士無双十三面": "国士无双十三面",
    "四槓子": "四杠子",
    "役牌 發": "役牌 发",
}

#: 风牌：东南西北合成一个役名
WIND_MERGE = {
    10: "自风", 11: "自风", 12: "自风", 13: "自风",
    14: "场风", 15: "场风", 16: "场风", 17: "场风",
}

#: 要求门清（天凤/项目 _HAN 里副露番数为 0）的役 id。用来校验 m 的语义：
#: 这些役出现时 m 必须是空的。非 0 就说明 m 把暗杠也算进来了。
CLOSED_ONLY = frozenset({0, 1, 2, 7, 9, 21, 22, 32, 36, 37, 38, 40, 41, 45, 46, 47, 48})

#: 破门清的副露种类
OPEN_KINDS = frozenset({"chi", "pon", "daiminkan", "kakan"})

MIN_TOTAL = 20

#: 正式报告落这里（和 `yaku_stats.py` 的 `OUT = REPORTS / "..."` 一个写法）
OUT = REPORTS / "yaku-meld-split.md"


def name_of(yid: int) -> str:
    if yid in WIND_MERGE:
        return WIND_MERGE[yid]
    ja = YAKU.get(yid)
    if ja is None:
        return f"未知({yid})"
    return RENAME.get(ja, ja)


def _dw(s: str) -> int:
    """显示宽度：中日韩全宽算 2。"""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _lpad(s: str, n: int) -> str:
    return s + " " * max(0, n - _dw(s))


def _rpad(s: str, n: int) -> str:
    return " " * max(0, n - _dw(s)) + s


def main() -> int:
    files = sorted(HUMAN.glob("*.mjlog"))
    if not files:
        print(f"no files: {HUMAN}")
        return 1

    n_files = n_kyoku = n_hora = 0
    bad: list[tuple[str, str]] = []

    total: Counter[str] = Counter()
    meld: Counter[str] = Counter()
    strict_meld: Counter[str] = Counter()
    han_sum: Counter[str] = Counter()

    n_meld = n_strict = 0
    n_yakuman = 0
    decode_fail = 0
    melds_per_hand = Counter()          # 一手牌有几副外来鸣牌
    kind_count: Counter[str] = Counter()
    closed_violation: Counter[str] = Counter()   # 门清限定役却 m 非空的样本
    unknown_ids: Counter[int] = Counter()
    yakuman_ids: Counter[int] = Counter()

    #: 第二重校验：AGARI 的 `ha` 是**和牌者手牌**（不含鸣牌），门清 14 张、
    #: 每副露少 3 张。若 m 的个数与 ha 张数处处对得上，m 就是和牌者自己的鸣牌。
    ha_mismatch: Counter[str] = Counter()
    ha_examples: list[str] = []

    for path in files:
        try:
            text = gzip.decompress(path.read_bytes()).decode("utf-8")
        except Exception as exc:                    # noqa: BLE001
            bad.append((path.name, repr(exc)[:60]))
            continue
        n_files += 1

        for mt in _TAG.finditer(text):
            tag = mt.group(1)
            if tag not in ("INIT", "AGARI"):
                continue
            a = dict(_ATTR.findall(mt.group(2).rstrip("/").strip()))
            if tag == "INIT":
                n_kyoku += 1
                continue

            # ── AGARI ──
            n_hora += 1
            raw_m = (a.get("m") or "").strip()
            codes = [int(x) for x in raw_m.split(",") if x.strip()]

            # 口径 1（委托方指定）：m 非空 = 副露和
            has_meld = bool(codes)
            # 口径 2（更准）：只有吃/碰/明杠/加杠才破门清，暗杠不算
            open_n = 0
            for code in codes:
                d = decode_meld(code)
                if d is None:
                    decode_fail += 1
                    open_n += 1          # 解不出就当副露，宁可宽一点
                    kind_count["decode_fail"] += 1
                    continue
                kind_count[d["kind"]] += 1
                if d["kind"] in OPEN_KINDS:
                    open_n += 1
            has_open = open_n > 0

            if has_meld:
                n_meld += 1
                melds_per_hand[open_n] += 1
            if has_open:
                n_strict += 1

            # hai = 和牌者手牌（不含鸣牌）。门清 14 张，每副露少 3 张。
            ha_n = len([x for x in (a.get("hai") or "").split(",") if x.strip()])
            expect = 14 - 3 * len(codes)
            if ha_n != expect:
                tag2 = f"m{len(codes)}->期望{expect}张,实际{ha_n}张"
                ha_mismatch[tag2] += 1
                if len(ha_examples) < 5:
                    ha_examples.append(f"{path.name}: m={raw_m!r} ha_n={ha_n} "
                                       f"yaku={a.get('yaku', '')[:40]}")

            yids: list[int] = []
            for yid, val in pairs(a.get("yaku", "")):
                if yid in DORA_IDS:
                    continue
                yids.append(yid)
                han_sum[yid] += val
            raw_yk = (a.get("yakuman") or "").strip()
            if raw_yk:
                n_yakuman += 1
                for s in raw_yk.split(","):
                    if s.strip():
                        yid = int(s)
                        yids.append(yid)
                        yakuman_ids[yid] += 1

            for yid in yids:
                nm = name_of(yid)
                if nm.startswith("未知"):
                    unknown_ids[yid] += 1
                total[nm] += 1
                if has_meld:
                    meld[nm] += 1
                if has_open:
                    strict_meld[nm] += 1
                if has_meld and yid in CLOSED_ONLY:
                    closed_violation[nm] += 1

    # ── 输出 ────────────────────────────────────────────
    pct = n_meld / n_hora * 100 if n_hora else 0.0
    out: list[str] = []
    add = out.append

    add(f"人类 {n_files:,} 份，{n_hora} 次和了，副露和 {n_meld} 次 = {pct:.1f}%")
    add("    " + _lpad("役", 16) + _rpad("总次数", 8) + _rpad("副露和", 8) + _rpad("占比", 8))
    rows = sorted(((nm, c) for nm, c in total.items() if c >= MIN_TOTAL),
                  key=lambda kv: (-kv[1], kv[0]))
    for nm, c in rows:
        m = meld[nm]
        add("    " + _lpad(nm, 16) + _rpad(str(c), 8) + _rpad(str(m), 8)
            + _rpad(f"{m / c * 100:.1f}%", 8))

    # ── 校验（不改变上面的表，只是把口径差异摊开）─────────
    add("")
    add(f"[校验] 局数 {n_kyoku}，和了 {n_hora}，流局 {n_kyoku - n_hora}；真役满 {n_yakuman} 次。")
    add(f"[校验] m 非空（任务口径，含暗杠）{n_meld} 次 = {n_meld / n_hora * 100:.2f}%；"
        f"剔除暗杠后真副露 {n_strict} 次 = {n_strict / n_hora * 100:.2f}%；"
        f"差值 {n_meld - n_strict} 次（暗杠/解码失败）。")
    add(f"[校验] 鸣牌种类计数 {dict(sorted(kind_count.items()))}，decode_meld 解不出 {decode_fail} 个。")
    if ha_mismatch:
        add("[校验] **ha 张数 ≠ 14-3×副露数** 的样本 "
            + str(dict(ha_mismatch.most_common(6))))
        for e in ha_examples:
            add("        " + e)
    else:
        add("[校验] ha 张数处处 = 14 - 3×副露数（m 的个数与和牌者手牌严格咬合）。")
    add("[校验] m 非空那一手里，破门清的副露个数分布 "
        + str(dict(sorted(melds_per_hand.items()))) + "（0 = 只有暗杠）")
    add(f"[校验] yakuman 属性 {n_yakuman} 次，id 明细 "
        + "，".join(f"{yid}={name_of(yid)}×{c}" for yid, c in sorted(yakuman_ids.items())))
    if closed_violation:
        add("[校验] **门清限定役但 m 非空**（说明 m 会把暗杠算进来）："
            + "，".join(f"{k} {v}" for k, v in closed_violation.most_common()))
    else:
        add("[校验] 门清限定役出现在 m 非空的局里：0 次（m 语义与门清一致）。")
    if unknown_ids:
        add(f"[校验] **不在 YAKU 表里的 id**：{dict(sorted(unknown_ids.items()))}")
    else:
        add("[校验] 所有役 id 都在 yaku_stats.YAKU 表里，无未知 id。")

    #: 表里没列出来的小役（总次数 < 20），给个清单避免「悄悄丢了」
    small = [(nm, c) for nm, c in total.items() if c < MIN_TOTAL]
    add(f"[校验] 总次数 < {MIN_TOTAL} 未入表的役（{len(small)} 种，合计 {sum(c for _, c in small)} 次）："
        + ("，".join(f"{nm} {c}" for nm, c in sorted(small, key=lambda kv: -kv[1])) or "无"))

    #: 真副露口径的对照表（只列差异非 0 的）
    diff = [(nm, total[nm], meld[nm], strict_meld[nm])
            for nm, _ in rows if meld[nm] != strict_meld[nm]]
    if diff:
        add("")
        add("[对照] 两种口径不同的役（总次数 / m非空 / 真副露）：")
        for nm, t, m1, m2 in diff:
            add(f"    {nm}  {t}  {m1}  {m2}")

    if bad:
        add(f"[校验] 解析失败 {len(bad)} 份：" + "；".join(f"{n}({w})" for n, w in bad[:5]))

    text_out = "\n".join(out)
    print(text_out)

    #: 顺手存一份正式报告。被 `python ... | Out-File ...` 抢了句柄时让掉——
    #: 管道那侧写的是同样的内容，不该因此报错退出。
    ensure_artifacts()
    try:
        OUT.write_text(text_out + "\n", encoding="utf-8")
    except OSError:
        pass
    print(f"written -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
