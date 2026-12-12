#!/usr/bin/env python3
"""三向听的暗杠/加杠：人类在什么场况下出手，出手之后结果如何。

    python tools/check/probe_kan_shanten3.py --n 4000 --workers 16

## 为什么要这个

`fit_riichi_kan.py` 给出的是**无条件**杠率：暗杠听牌 77.2% / 1 向 37.2% /
2 向 13.8% / 3 向 7.7%。bot 一直在往这几个数上调（`kan_draw_by_shanten`），
但总有调不动的时候——三向听那一档尤其：岭上项从 0.08 砍到 0.032，杠率不降反升。

砍不动可能有两个完全不同的原因，调参分不出来：

1. **拟合问题**：人类在 3 向听就是极少杠，7.7% 是真实的无条件倾向，bot 该降。
2. **战术偏置**：7.7% 是个**平均值**，人类其实是在「特定场况」（亲家、落后、
   宝牌多、南场该搏）下才杠，其余时刻一律不杠。把平均当成无条件概率去拟合，
   就把「有条件才做的事」摊平成了「一律很少做」。

区分办法：回到语料，把三向听的杠点按场况切，看**杠 vs 没杠**的分布差；
再补上**结果**（该局和了/放铳/点数变化），看人类那些「远向听还杠」的选择
是不是真的划算。

## 口径

和 `fit_riichi_kan.py` 严格一致：摸到第四张（暗杠）或碰后又摸到第四张
（加杠）那一刻记一个点；在下一次自己出牌之前出现对应杠事件就是正样本，
否则（包括这局直接结束）是负样本。`shanten` 用的是**杠完之后**的向听。

结果按局结算：`hora` / `ryukyoku` 事件自带四家 `deltas`，所以「这局该家
和了没有、放铳没有、点数变了多少、排名从第几变到第几」都能直接读出来。
"""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.feat import wall_left                              # noqa: E402
from mjbot.rule import dora_set                               # noqa: E402
from mjbot.shape import shanten                               # noqa: E402
from mjbot.state import GameState                             # noqa: E402
from mjbot.tiles import Z_START, dora_from, to_id             # noqa: E402
from mjlog2mjai import parse                                  # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

#: 场况特征列。**顺序就是 dump 出来的列序。**
COLS = (
    "shanten",         # 杠完之后的向听（和 `fit_riichi_kan.py` 同口径）
    "turn",            # 第几巡
    "wall_left",       # 牌山还剩几张
    "n_dora_marker",   # 宝牌指示牌几张
    "hand_dora",       # 手上普通宝牌张数
    "hand_red",        # 手上赤五张数
    "honba",           # 本场
    "deal_before",     # 庄家
    "is_south",        # 南场及以后（跨场）
    "kyoku",           # 第几局（1~4）
    "rank_before",     # 自己点数排名
    "gap_first",       # 与一位的点数差（分）
    "n_riichi_live",   # 场上已立直的家人数
    "is_open",         # 已经副露过
    "n_melds",         # 副露组数
    "tile_kind",       # 0 幺九 / 1 二八 / 2 中张 / 3 三元 / 4 役风 / 5 客风
    "tile_terminal",   # 被杠的牌是幺九
    "tile_dora",       # 被杠的这张**本身**是几重宝牌（逐指示牌数，双宝算 2）
    "tile_red",        # 见 `_kan_point` 末尾：暗杠上等价于「是五」，加杠上才是真赤
)

#: 元组里结果字段的下标（`COLS` 之后的部分）。
WON, DEAL, DELTA, RB, RA = 3, 4, 5, 6, 7

KAN_KINDS = ("ankan", "kakan")

#: 被杠牌的种类。**「字牌 / 数牌」这个二分太粗**，两边内部都还有结构。
#:
#: 数牌按「能参与几个顺子」分——暗杠把这四张锁进副露，代价就是**顺子通道变少**：
#:
#:   幺九 1/9   只能出现在 123 / 789 这一种顺子里，杠掉它损失的通道最少
#:   二八 2/8   两种（123+234 或 678+789）
#:   中张 3-7   三种，杠掉它毁掉的搭子最多；其中 5 还带赤宝
#:
#: 字牌按「暗杠之后有没有役」分：
#:
#:   三元牌 白发中   暗杠 = 确定役，杠掉几乎是白拿
#:   役风   自风/场风  有役（一飜）
#:   客风   没人要     暗杠**无役**，而且客风本该早切，攒到四张是「有刻子没役」
TILE_KINDS = ("幺九", "二八", "中张", "三元", "役风", "客风")


def _tile_kind(st, me: int, tile: int) -> int:
    """0 幺九 / 1 二八 / 2 中张 / 3 三元 / 4 役风 / 5 客风。

    `state.seat_wind` / `state.round_wind` **已经返回绝对牌 ID**（27~30），
    不要再加 `Z_START`——加过一次，役风那一列全空，一眼看以为是「样本里
    没有役风暗杠」，其实是判据根本没命中。
    """
    if tile < Z_START:
        r = tile % 9
        if r in (0, 8):
            return 0
        if r in (1, 7):
            return 1
        return 2
    if tile >= Z_START + 4:
        return 3
    if tile in (st.round_wind(), st.seat_wind(me)):
        return 4
    return 5


def _kan_point(st, seat: int, tile: int, kind: str, ctx: dict):
    """杠点特征。只收**杠完之后向听 == 3** 的。"""
    me = seat
    if wall_left(st) <= 0:
        return None
    counts = st.my_counts()
    if counts[tile] <= 0:
        return None

    probe = counts.copy()
    if kind == "ankan":
        probe[tile] -= 4
        need_after = st.need - 1
    else:
        probe[tile] -= 1
        need_after = st.need

    try:
        sh = shanten(probe, need_after)
    except Exception:                                        # noqa: BLE001
        return None

    dora = dora_set(st.dora_markers)
    hand_dora = sum(c for i, c in enumerate(counts) if i in dora)
    scores = ctx.get("scores") or [25000] * 4
    mine = scores[me]
    gap = max(scores) - mine

    #: **被杠的这张本身**是几重宝牌。`dora_set` 是去重过的集合，数重数要按
    #: 指示牌逐张来——两张指示牌指着同一张牌时那是双宝，去重就只剩 1。
    #:
    #: 这一列问的是「这张牌是宝牌，会不会改变人类杠不杠」。
    #: 打点上它其实**不该**有影响：杠不改变宝牌张数（四张宝的暗杠和了还是数 4
    #: 张宝），所以这一维在打点上没有可损失的东西。要真有差异，那是「宝牌
    #: 锁进杠子可惜」的灵活性考虑，得由数据说话。
    mk = [dora_from(m) for m in (st.dora_markers or ())]
    tile_dora = sum(1 for m in mk if m == tile)
    #: 赤。**暗杠这一列不是独立信息**：一张五一共只有 4 张，其中 1 张是赤，
    #: 所以「手里有四张五」等价于「必含一赤」——它和「是五」完全等价，
    #: 看它等于看中张里的五。
    #:
    #: 加杠才是真赤信息，而且这里刚好准确：本探针的加杠机会只取自
    #: 「刚摸到的那张能和碰凑成四张」（`tile == drawn`），`drawn_red` 就是它。
    tile_red = (1.0 if tile in (4, 13, 22) else 0.0) if kind == "ankan" \
        else (1.0 if getattr(st, "drawn_red", False) else 0.0)

    return [
        float(sh),
        float(st.turn),
        float(wall_left(st)),
        float(len(st.dora_markers)),
        float(hand_dora),
        float(st.my_red or 0),
        float(ctx.get("honba", 0)),
        1.0 if ctx.get("oya") == me else 0.0,
        0.0 if ctx.get("bakaze") == "E" else 1.0,
        float(ctx.get("kyoku", 1)),
        float(1 + sum(1 for s in scores if s > mine)),
        float(gap),
        float(sum(1 for r in st.riichi if r)),
        1.0 if st.melds[me] else 0.0,
        float(len(st.melds[me])),
        float(_tile_kind(st, me, tile)),
        1.0 if (tile < Z_START and tile % 9 in (0, 8)) else 0.0,
        float(tile_dora),
        float(tile_red),
    ]


def scan_file(path: Path) -> dict:
    """一份牌谱 → 三向听杠点（含结果）。"""
    out = {"fatal": None, "kan": []}
    try:
        events, _w = parse(path.read_bytes())
    except Exception as exc:                                 # noqa: BLE001
        out["fatal"] = f"{path.name}: {type(exc).__name__}"
        return out

    for seat in range(4):
        st = GameState()
        st.me = seat
        pending: list[tuple[str, list[float]]] = []
        #: 本局已发生、等结果补上来的点
        wait: list[tuple[list[float], int, str]] = []
        ctx: dict = {}

        for ev in events:
            t = ev.get("type")

            if t == "start_kyoku":
                pending.clear()
                wait.clear()
                ctx = {
                    "bakaze": ev.get("bakaze", "E"),
                    "kyoku": ev.get("kyoku", 1),
                    "honba": ev.get("honba", 0),
                    "oya": ev.get("oya", 0),
                    "scores": list(ev.get("scores") or [25000] * 4),
                }

            # ── 事件之前：是不是杠了 ──
            if t in KAN_KINDS and ev.get("actor") == seat:
                for i, (kind, feat) in enumerate(pending):
                    if kind == t:
                        wait.append((feat, 1, kind))
                        pending.pop(i)
                        break

            # ── 自己出牌 = 上一次摸牌的杠机会结算（没杠） ──
            elif t == "dahai" and ev.get("actor") == seat:
                for kind, feat in pending:
                    wait.append((feat, 0, kind))
                pending.clear()

            try:
                st.apply(ev)
            except Exception:                                # noqa: BLE001
                break

            # ── 事件之后：刚摸完牌，这才是暗杠 / 加杠的决策时刻 ──
            if t == "tsumo" and ev.get("actor") == seat:
                drawn = to_id(ev["pai"])
                counts = st.my_counts()
                if counts[drawn] == 4:
                    feat = _kan_point(st, seat, drawn, "ankan", ctx)
                    if feat is not None:
                        pending.append(("ankan", feat))
                for m in st.melds[seat]:
                    if m["kind"] == "pon" and m["tiles"][0] == drawn:
                        feat = _kan_point(st, seat, drawn, "kakan", ctx)
                        if feat is not None:
                            pending.append(("kakan", feat))
                        break

            # ── 局结束：把本局的点补上结果 ──
            if t in ("hora", "ryukyoku"):
                #: 到局终还没结算的点也算「没杠」
                for kind, feat in pending:
                    wait.append((feat, 0, kind))
                pending.clear()
                deltas = ev.get("deltas") or [0, 0, 0, 0]
                before = ctx.get("scores") or [25000] * 4
                after = [a + b for a, b in zip(before, deltas)]
                won = 1 if (t == "hora" and ev.get("actor") == seat) else 0
                deal = 1 if (t == "hora" and ev.get("target") == seat
                             and ev.get("actor") != seat) else 0
                rank_before = 1 + sum(1 for s in before if s > before[seat])
                rank_after = 1 + sum(1 for s in after if s > after[seat])
                for feat, y, kind in wait:
                    out["kan"].append(
                        (feat, y, kind, won, deal,
                         float(deltas[seat]), rank_before, rank_after))
                wait.clear()

    return out


def _mean(vals) -> float:
    return float(np.mean(vals)) if len(vals) else float("nan")


def _pct(seg, key: str) -> str:
    """一组的杠率。"""
    if not seg:
        return "—"
    return f"{sum(r[1] for r in seg) / len(seg) * 100:.1f}%"


def report(res: list[dict]) -> None:
    rows = [r for d in res for r in d["kan"]]
    fatal = [d["fatal"] for d in res if d["fatal"]]
    print(f"\n文件 {len(res)} 份，解析失败 {len(fatal)}")
    if fatal:
        print("  " + "、".join(fatal[:5]))
    for kind in KAN_KINDS:
        seg = [r for r in rows if r[2] == kind]
        if seg:
            print(f"\n{kind}（杠后向听 == 3）：点 {len(seg):,}，"
                  f"杠 {sum(r[1] for r in seg):,}（{_pct(seg, 'y')}）")
    if not rows:
        return

    idx = {name: i for i, name in enumerate(COLS)}

    #: ── 〇、向听 × 牌种 ──────────────────────────────────────────
    #:
    #: 这一张是「字牌维度要不要加、加多少」的依据。杠的岭上系数现在**只按向听
    #: 索引**（`kan_draw_by_shanten`），「被杠的是什么牌」这条信息完全没进模型。
    #: 而字牌不能组顺子，杠掉它不破坏任何搭子；数牌暗杠会把相邻的搭子一起锁死。
    print("\n## 〇、杠后向听 × 被杠牌种")
    print("| 杠后向听 | " + " | ".join(TILE_KINDS) + " |")
    print("|---" * (len(TILE_KINDS) + 1) + "|")
    for sh in range(0, 5):
        cells = []
        for tk in range(len(TILE_KINDS)):
            seg = [r for r in rows if int(r[0][idx["shanten"]]) == sh
                   and int(r[0][idx["tile_kind"]]) == tk]
            cells.append(
                f"{sum(r[1] for r in seg) / len(seg) * 100:.1f}%" if seg else "—")
        print(f"| {sh} | " + " | ".join(cells) + " |")
    print("\n同表的**点数**（分母规模）：")
    print("| 杠后向听 | " + " | ".join(TILE_KINDS) + " |")
    print("|---" * (len(TILE_KINDS) + 1) + "|")
    for sh in range(0, 5):
        cells = []
        for tk in range(len(TILE_KINDS)):
            seg = [r for r in rows if int(r[0][idx["shanten"]]) == sh
                   and int(r[0][idx["tile_kind"]]) == tk]
            cells.append(f"{len(seg):,}" if seg else "—")
        print(f"| {sh} | " + " | ".join(cells) + " |")
    for kind in KAN_KINDS:
        print(f"\n【{kind}】(杠后向听 × 牌种)")
        print("| 杠后向听 | 数牌点 | 数牌杠率 | 字牌点 | 字牌杠率 |")
        print("|---|---|---|---|---|")
        for sh in range(0, 5):
            a = [r for r in rows if r[2] == kind
                 and int(r[0][idx["shanten"]]) == sh
                 and int(r[0][idx["tile_kind"]]) == 0]
            b = [r for r in rows if r[2] == kind
                 and int(r[0][idx["shanten"]]) == sh
                 and int(r[0][idx["tile_kind"]]) >= 1]
            fa = (f"{sum(r[1] for r in a) / len(a) * 100:.1f}%"
                  if a else "—")
            fb = (f"{sum(r[1] for r in b) / len(b) * 100:.1f}%"
                  if b else "—")
            print(f"| {sh} | {len(a):,} {fa} | {len(b):,} {fb} |")

    #: ── 〇之二、被杠的这张是不是宝牌 ─────────────────────────────
    #:
    #: 用户问的「宝牌 / 赤对杠的判断有没有影响」，这是语料侧的答案。
    #: **打点上它本该没有影响**：杠不改变宝牌张数（四张宝的暗杠和了还是数 4
    #: 张宝），所以「杠的这张是宝」没有可损失的打点。真要是有差异，那是人类在
    #: 为「宝牌锁进杠子、形状变死」定价，属于另一条通道。
    print("\n## 〇之二、被杠的这张是宝牌吗（按杠后向听）")
    print("| 杠后向听 | 非宝·点 | 非宝·杠率 | 宝·点 | 宝·杠率 | 双宝+·点 | 双宝+·杠率 |")
    print("|---|---|---|---|---|---|---|")
    for sh in range(0, 5):
        def _b(lo, hi, _sh=sh):
            return [r for r in rows
                    if int(r[0][idx["shanten"]]) == _sh
                    and lo <= r[0][idx["tile_dora"]] < hi]
        a, b, c = _b(0, 1), _b(1, 2), _b(2, 99)
        print(f"| {sh} | {len(a):,} | {_pct(a, 'y')} | "
              f"{len(b):,} | {_pct(b, 'y')} | "
              f"{len(c):,} | {_pct(c, 'y')} |")
    #: 分向听之后单格样本只有几十，看不了。合并起来才有一点分辨率——
    #: 但**混杂很重**：暗杠四张宝牌时 `hand_dora` 直接 +4，那是完全不同的一类
    #: 手牌（打点极高），不是「同一手牌换个牌种」。所以这一行只能当**现象**看，
    #: 不能当因果。
    tot0 = [r for r in rows if r[0][idx["tile_dora"]] < 1]
    tot1 = [r for r in rows if r[0][idx["tile_dora"]] >= 1]
    print(f"\n合并所有向听：非宝 {len(tot0):,} 点 {_pct(tot0, 'y')}，"
          f"宝 {len(tot1):,} 点 {_pct(tot1, 'y')}，"
          f"占比 {len(tot1) / max(1, len(tot0) + len(tot1)) * 100:.1f}%")

    print("\n## 〇之三、三向听：同一牌种内，宝牌 vs 非宝")
    print("| 牌种 | 非宝·点 | 非宝·杠率 | 宝·点 | 宝·杠率 | 差(pt) |")
    print("|---|---|---|---|---|---|")
    for tk in range(len(TILE_KINDS)):
        seg = [r for r in rows
               if int(r[0][idx["shanten"]]) == 3
               and int(r[0][idx["tile_kind"]]) == tk]
        a = [r for r in seg if r[0][idx["tile_dora"]] < 1]
        b = [r for r in seg if r[0][idx["tile_dora"]] >= 1]
        if not a or not b:
            continue
        pa = sum(r[1] for r in a) / len(a) * 100
        pb = sum(r[1] for r in b) / len(b) * 100
        print(f"| {TILE_KINDS[tk]} | {len(a):,} | {pa:.1f}% | "
              f"{len(b):,} | {pb:.1f}% | {pb - pa:+.1f} |")

    print("\n## 〇之四、赤")
    print("| 杠 | 非赤·点 | 非赤·杠率 | 含赤·点 | 含赤·杠率 | 差(pt) |")
    print("|---|---|---|---|---|---|")
    for kind in KAN_KINDS:
        seg = [r for r in rows
               if r[2] == kind and int(r[0][idx["shanten"]]) == 3]
        a = [r for r in seg if r[0][idx["tile_red"]] < 0.5]
        b = [r for r in seg if r[0][idx["tile_red"]] >= 0.5]
        if not a or not b:
            continue
        pa = sum(r[1] for r in a) / len(a) * 100
        pb = sum(r[1] for r in b) / len(b) * 100
        print(f"| {kind} | {len(a):,} | {pa:.1f}% | "
              f"{len(b):,} | {pb:.1f}% | {pb - pa:+.1f} |")

    #: 后面几节都只看三向听
    rows = [r for r in rows if int(r[0][idx["shanten"]]) == 3]

    #: 两种杠放一起看场况（它们在三向听的决策逻辑本来就该不同，但先看总体）
    pos = [r for r in rows if r[1]]
    neg = [r for r in rows if not r[1]]

    print("\n## 一、杠 vs 没杠：场况均值")
    print("| 场况 | 杠了 | 没杠 | 差 |")
    print("|---|---|---|---|")
    for name in COLS:
        i = idx[name]
        a = _mean([r[0][i] for r in pos])
        b = _mean([r[0][i] for r in neg])
        print(f"| {name} | {a:.2f} | {b:.2f} | {a - b:+.2f} |")

    print("\n## 二、杠 vs 没杠：结果")
    print("| 结果 | 杠了 | 没杠 | 差 |")
    print("|---|---|---|---|")
    for i, name in ((WON, "本局和了"), (DEAL, "本局放铳"),
                    (DELTA, "本局点数变化"), (RA, "局后排名")):
        a = _mean([r[i] for r in pos])
        b = _mean([r[i] for r in neg])
        unit = "%" if i in (3, 4) else ""
        mul = 100 if i in (3, 4) else 1
        print(f"| {name} | {a * mul:.2f}{unit} | {b * mul:.2f}{unit} | "
              f"{(a - b) * mul:+.2f}{unit} |")

    print("\n## 三、分场况的杠率")
    for name in ("deal_before", "is_south", "rank_before", "n_dora_marker",
                 "n_riichi_live", "is_open", "turn", "hand_dora", "tile_dora"):
        i = idx[name]
        print(f"\n【{name}】")
        print("| 分桶 | 点 | 杠 | 杠率 |")
        print("|---|---|---|---|")
        if name == "turn":
            edges = [0, 3, 6, 9, 12, 15, 99]
        elif name == "n_dora_marker":
            edges = [1, 2, 3, 4, 9]
        elif name in ("hand_dora", "tile_dora"):
            edges = [0, 1, 2, 3, 4, 20]
        elif name == "rank_before":
            edges = [1, 2, 3, 4, 5]
        else:
            edges = [0, 1, 2, 3, 4, 5]
        for lo, hi in zip(edges[:-1], edges[1:]):
            seg = [r for r in rows if lo <= r[0][i] < hi]
            if not seg:
                continue
            print(f"| {lo}~{hi - 1} | {len(seg):,} | "
                  f"{sum(r[1] for r in seg):,} | {_pct(seg, 'y')} |")

    #: ── 交叉与分层 ──────────────────────────────────────────────
    #:
    #: 「杠了的人更落后」会让「杠 vs 没杠」的结果差混进「落后本来就更激进」。
    #: 所以后两张表都按 `rank_before` 分层，同层内才可比。
    print("\n## 四、已副露 × 排名 的杠率")
    print("| 排名 | 门清点 | 门清杠率 | 副露点 | 副露杠率 |")
    print("|---|---|---|---|---|")
    for rk in (1, 2, 3, 4):
        a = [r for r in rows
             if r[0][idx["rank_before"]] == rk and r[0][idx["is_open"]] == 0]
        b = [r for r in rows
             if r[0][idx["rank_before"]] == rk and r[0][idx["is_open"]] == 1]
        print(f"| {rk} | {len(a):,} | {_pct(a, 'y')} | "
              f"{len(b):,} | {_pct(b, 'y')} |")

    print("\n## 五、被杠的牌种（4 分类）")
    print("| 牌种 | 点 | 杠 | 杠率 | 和了 | 放铳 | 点数变化 |")
    print("|---|---|---|---|---|---|---|")
    for h, name in enumerate(TILE_KINDS):
        seg = [r for r in rows if int(r[0][idx["tile_kind"]]) == h]
        segp = [r for r in seg if r[1]]
        if not seg:
            continue
        print(f"| {name} | {len(seg):,} | {len(segp):,} | "
              f"{_pct(seg, 'y')} | "
              f"{_mean([r[WON] for r in segp]) * 100:.1f}% | "
              f"{_mean([r[DEAL] for r in segp]) * 100:.1f}% | "
              f"{_mean([r[DELTA] for r in segp]):+.0f} |")

    print("\n## 六、同一排名层内：杠 vs 没杠的结果（控制「本来就落后」）")
    print("| 排名 | 杠点 | 杠·和了 | 杠·放铳 | 杠·点变 | "
          "没杠点 | 没杠·和了 | 没杠·放铳 | 没杠·点变 |")
    print("|---|---|---|---|---|---|---|---|")
    for rk in (1, 2, 3, 4):
        pos = [r for r in rows if r[1] and r[0][idx["rank_before"]] == rk]
        neg = [r for r in rows if not r[1] and r[0][idx["rank_before"]] == rk]
        print(f"| {rk} | {len(pos):,} | "
              f"{_mean([r[WON] for r in pos]) * 100:.1f}% | "
              f"{_mean([r[DEAL] for r in pos]) * 100:.1f}% | "
              f"{_mean([r[DELTA] for r in pos]):+.0f} | "
              f"{len(neg):,} | "
              f"{_mean([r[WON] for r in neg]) * 100:.1f}% | "
              f"{_mean([r[DEAL] for r in neg]) * 100:.1f}% | "
              f"{_mean([r[DELTA] for r in neg]):+.0f} |")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=4000)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--dump", type=str, default="")
    args = ap.parse_args()

    files = sorted(CORPUS.glob("*.mjlog"))[:args.n]
    if not files:
        files = sorted(CORPUS.glob("**/*.mjlog"))[:args.n]
    print(f"牌谱 {len(files)} 份，{args.workers} 进程")

    t0 = time.time()
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        res = list(ex.map(scan_file, files))
    print(f"提取完成，{time.time() - t0:.1f} 秒")

    report(res)

    if args.dump:
        rows = [r for d in res for r in d["kan"]]
        np.savez_compressed(
            args.dump,
            x=np.array([r[0] for r in rows], dtype=np.float32),
            y=np.array([r[1] for r in rows], dtype=np.int8),
            kind=np.array([KAN_KINDS.index(r[2]) for r in rows], dtype=np.int8),
            won=np.array([r[3] for r in rows], dtype=np.int8),
            dealt=np.array([r[4] for r in rows], dtype=np.int8),
            delta=np.array([r[5] for r in rows], dtype=np.float32),
            rank_before=np.array([r[6] for r in rows], dtype=np.int8),
            rank_after=np.array([r[7] for r in rows], dtype=np.int8),
            cols=np.array(COLS),
        )
        print(f"\n存到 {args.dump}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
