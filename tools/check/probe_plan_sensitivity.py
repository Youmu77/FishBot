# -*- coding: utf-8 -*-
"""人在中局会因为点数不同而改变打法吗。

    python tools/check/probe_plan_sensitivity.py --n 20000

**这个问题决定了 planner 中局做不做。** 现在的 `aggr` 只有两个自变量
（我的点数偏离 25000、已打几成），基准场况下恒等于 1、开和关逐位相同；`goals`
和 `hold` 在中局都是空的（见 `待办事项.md` §G）。如果人类中局本来就不看点数，
那这个「恒等」就是正确答案，不用动。

## 分桶

用户 2026-12-09 要求「细一点」，所以：

* 局数：`played` 0~7（东一 → 南四），由 `planner.rounds_played` 算，和代码同口径
* 点数：**7 档**，围绕 25000 对称（10000 的步长太粗，中局的偏离大多在 5000 以内）
* 名次：1~4
* 亲家：是 / 否

**点数、名次、局数三样高度相关**，所以报告里先给二维表（局数 × 点数），再给
「控制名次之后点数还有没有影响」——那才是 `aggr` 该不该动的判据。

## 看什么

`aggr` 的方向是「激进度」：落后要凶、领先要收。对应的可观测行为：

* **立直率**：凶 → 立得多（`riichi_bias = 1/aggr`）
* **副露率**：凶 → 鸣得多（`meld.speed/points/safety` 三个权重）
* **杠过率**：落后多杠（打点：杠宝牌、岭上）——四个决策里敏感性最强（3.0×，见 0.9.73）
* **放铳率**：凶的代价，用来判「凶」是不是真的在拿安全换
* **和了率 / 打点**：另一头

读法：如果「落后 5000 点」和「领先 5000 点」在**同一个 `played` 档里**的立直率
差不出 3 个点，那中局就没有场况敏感性可言，planner 不该动。
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjlog2mjai import parse                               # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

#: 点数箱。**7 档、以 25000 对称**——10000 的步长在中局太粗，大部分偏离都在 5000 内。
SCORE_EDGES = (0, 12500, 17500, 22500, 25000, 27500, 32500, 37500, 10 ** 9)
SCORE_LABELS = ("<1.25万", "1.25~1.75", "1.75~2.25", "2.25~2.5",
                "2.5~2.75", "2.75~3.25", "3.25~3.75", ">3.75万")

#: 与一位的差（只对非一位有意义）。5 档。
GAP_EDGES = (0, 3000, 8000, 15000, 25000, 10 ** 9)
GAP_LABELS = ("0~3千", "3~8千", "8千~1.5万", "1.5~2.5万", ">2.5万")

#: 「自己 − 全场平均」的差。**带符号**：负数是落后、正数是领先，两头都是样本。
#: 用户 2026-12-09 的判据是「**20000 点差以内**，落后少鸣牌是对的」，所以分档
#: 直接以 2 万为界，而不是我原来那个绝对点数的 8 档——绝对点数低不等于落后
#: （开局全 25000 时，低点数只是「这一局之前输过」，点差才是场况）。
MEAN_EDGES = (-10 ** 9, -20000, -8000, -3000, 3000, 8000, 20000, 10 ** 9)
MEAN_LABELS = ("落后>2万", "落后8千~2万", "落后3~8千", "持平±3千",
               "领先3~8千", "领先8千~2万", "领先>2万")

#: 一行的字段。
KEYS = ("played", "score", "rank", "is_oya", "gap_first",
        "riichi", "melds", "won", "deal", "pts",
        "won_menzen", "gap_mean", "kan")


def scan_file(path: Path) -> list[tuple]:
    """一份牌谱 → 每个「座位场」一行（该局该座位的场况 + 行为 + 结果）。

    **`played` 是「这一局之前已经打了几局」，自己数的，不用
    `planner.rounds_played`。** 后者按 `bakaze + kyoku` 算，**连庄时不动**
    ——东一连庄第二次它还是 0，于是那一局的点数已经变了、`w` 却还停在 0。
    对 `planner` 来说这是个低估进度的口径问题；这里要知道「东一局到底有没有
    场况差异」，所以按真实局数数。超过 7 的（南四连庄 / 延长战）并进第 7 档。
    """
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                    # noqa: BLE001
        return []

    rows: list[tuple] = []
    ctx: dict | None = None
    acts: list[dict] | None = None
    n_done = 0

    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            ctx = {
                "played": min(n_done, 7),
                "scores": list(ev.get("scores") or [25000] * 4),
                "oya": ev.get("oya", 0),
            }
            n_done += 1
            acts = [{"riichi": 0, "melds": 0, "won": 0, "deal": 0, "pts": 0,
                     "won_menzen": 0, "kan": 0} for _ in range(4)]
        elif ctx is None or acts is None:
            continue
        elif t == "reach":
            acts[ev["actor"]]["riichi"] = 1
        elif t in ("pon", "chi", "daiminkan"):
            acts[ev["actor"]]["melds"] += 1
            if t == "daiminkan":
                acts[ev["actor"]]["kan"] += 1
        elif t in ("ankan", "kakan"):
            #: 杠单独记。`ankan` / `kakan` **不算副露**（暗杠保持门清、加杠本来就有副露），
            #: 所以不并进 `melds`；`daiminkan` 两样都算。
            acts[ev["actor"]]["kan"] += 1
        elif t in ("hora", "ryukyoku"):
            if t == "hora":
                a = ev["actor"]
                acts[a]["won"] = 1
                #: 门清和牌 = 这一局没吃过碰过也没大明杠过。**暗杠算门清**（`ankan`
                #: 本来就没计进 `melds`），加杠要求先碰过、已经被计过了，不重复。
                if acts[a]["melds"] == 0:
                    acts[a]["won_menzen"] = 1
                if not ev.get("tsumo") and ev.get("target") is not None:
                    acts[ev["target"]]["deal"] = 1
                deltas = ev.get("deltas") or [0] * 4
                for i in range(4):
                    acts[i]["pts"] = int(deltas[i])
            sc = ctx["scores"]
            avg = sum(sc) / 4.0
            for seat in range(4):
                mine = sc[seat]
                rank = 1 + sum(1 for v in sc if v > mine)
                gap = max(sc) - mine
                rows.append((
                    ctx["played"], mine, rank,
                    1 if ctx["oya"] == seat else 0, gap,
                    acts[seat]["riichi"], acts[seat]["melds"],
                    acts[seat]["won"], acts[seat]["deal"], acts[seat]["pts"],
                    acts[seat]["won_menzen"], int(mine - avg), acts[seat]["kan"],
                ))
            ctx = None
            acts = None
    return rows


def _bin(x: float, edges) -> int:
    for i in range(len(edges) - 1):
        if edges[i] <= x < edges[i + 1]:
            return i
    return len(edges) - 2


def _pct(vals) -> str:
    return f"{sum(vals) / len(vals) * 100:.1f}%" if vals else "—"


def _pctv(vals) -> float:
    """百分比的数值版，给「两个百分比相减」用。"""
    return sum(vals) / len(vals) * 100 if vals else 0.0


def _mean(vals) -> float:
    return sum(vals) / len(vals) if vals else 0.0


def report(rows) -> None:
    print(f"\n座位场 {len(rows):,} 个")
    if not rows:
        return

    #: ── 一、局数 × 点数 → 立直率 ───────────────────────────────
    print("\n## 一、立直率：局数 × 自己点数（**中局那几行才是关键**）")
    print("| 已打局 | " + " | ".join(SCORE_LABELS) + " |")
    print("|---" * (len(SCORE_LABELS) + 1) + "|")
    for p in range(8):
        cells = []
        for b in range(len(SCORE_LABELS)):
            seg = [r for r in rows if r[0] == p
                   and _bin(r[1], SCORE_EDGES) == b]
            cells.append(_pct([r[5] for r in seg]))
        print(f"| {p} | " + " | ".join(cells) + " |")

    print("\n同表的**样本数**（每格能不能读）：")
    print("| 已打局 | " + " | ".join(SCORE_LABELS) + " |")
    print("|---" * (len(SCORE_LABELS) + 1) + "|")
    for p in range(8):
        cells = []
        for b in range(len(SCORE_LABELS)):
            seg = [r for r in rows if r[0] == p
                   and _bin(r[1], SCORE_EDGES) == b]
            cells.append(f"{len(seg):,}" if seg else "—")
        print(f"| {p} | " + " | ".join(cells) + " |")

    #: ── 二、局数 × 点数 → 副露率 ───────────────────────────────
    print("\n## 二、副露率（每局鸣几次的平均值，不是百分比）")
    print("| 已打局 | " + " | ".join(SCORE_LABELS) + " |")
    print("|---" * (len(SCORE_LABELS) + 1) + "|")
    for p in range(8):
        cells = []
        for b in range(len(SCORE_LABELS)):
            seg = [r for r in rows if r[0] == p
                   and _bin(r[1], SCORE_EDGES) == b]
            cells.append(f"{np.mean([r[6] for r in seg]):.3f}" if seg else "—")
        print(f"| {p} | " + " | ".join(cells) + " |")

    #: ── 三、局数 × 名次 → 立直率 / 副露率 / 放铳率 ──────────────
    #:
    #: 名次是点数的**排序**结果，两者高度相关。这一节是「如果只看名次，
    #: 不看绝对点数」的版本——差集就是「名次之外的点数效应」。
    print("\n## 三、局数 × 名次")
    for label, idx, fmt in (("立直率", 5, "pct"), ("和了率", 7, "pct"),
                            ("放铳率", 8, "pct"), ("鸣牌次数", 6, "mean")):
        print(f"\n【{label}】")
        print("| 已打局 | 一位 | 二位 | 三位 | 四位 |")
        print("|---|---|---|---|---|")
        for p in range(8):
            cells = []
            for rk in (1, 2, 3, 4):
                seg = [r for r in rows if r[0] == p and r[2] == rk]
                if not seg:
                    cells.append("—")
                elif fmt == "pct":
                    cells.append(_pct([r[idx] for r in seg]))
                else:
                    cells.append(f"{np.mean([r[idx] for r in seg]):.3f}")
            print(f"| {p} | " + " | ".join(cells) + " |")

    #: ── 四、控制名次之后，点数还有没有影响 ────────────────────
    #:
    #: **这才是 `aggr` 该不该动的判据。** `aggr` 读的是点数，不是名次；
    #: 如果同一名次内点数高低不改变行为，那按点数算激进度就是无依据的。
    print("\n## 四、控制名次后：同一名次内，点数上/下三成的立直率")
    print("| 已打局 | 一位·低 | 一位·高 | 二位·低 | 二位·高 | 三位·低 | 三位·高 | 四位·低 | 四位·高 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for p in range(8):
        cells = []
        for rk in (1, 2, 3, 4):
            seg = [r for r in rows if r[0] == p and r[2] == rk]
            if len(seg) < 40:
                cells += ["—", "—"]
                continue
            scores = sorted(r[1] for r in seg)
            lo, hi = scores[len(scores) // 3], scores[2 * len(scores) // 3]
            a = [r[5] for r in seg if r[1] <= lo]
            b = [r[5] for r in seg if r[1] >= hi]
            cells += [_pct(a), _pct(b)]
        print(f"| {p} | " + " | ".join(cells) + " |")

    #: ── 五、与一位的差 ────────────────────────────────────────
    print("\n## 五、与一位的点数差 → 立直率（只看非一位）")
    print("| 已打局 | " + " | ".join(GAP_LABELS) + " |")
    print("|---" * (len(GAP_LABELS) + 1) + "|")
    for p in range(8):
        cells = []
        for b in range(len(GAP_LABELS)):
            seg = [r for r in rows if r[0] == p and r[2] > 1
                   and _bin(r[4], GAP_EDGES) == b]
            cells.append(_pct([r[5] for r in seg]))
        print(f"| {p} | " + " | ".join(cells) + " |")

    #: ── 六、亲家 ──────────────────────────────────────────────
    print("\n## 六、亲家 vs 子家（立直率 / 鸣牌次数）")
    print("| 已打局 | 亲·立直 | 子·立直 | 亲·鸣牌 | 子·鸣牌 |")
    print("|---|---|---|---|---|")
    for p in range(8):
        oya = [r for r in rows if r[0] == p and r[3] == 1]
        ko = [r for r in rows if r[0] == p and r[3] == 0]
        if not oya or not ko:
            continue
        print(f"| {p} | {_pct([r[5] for r in oya])} | {_pct([r[5] for r in ko])} "
              f"| {np.mean([r[6] for r in oya]):.3f} "
              f"| {np.mean([r[6] for r in ko]):.3f} |")


    #: ── 七、点差 → 鸣牌：用户 2026-12-09 的判据 ────────────────
    #:
    #: 「**20000 点差以内，落后少鸣牌基本是对的**（因为更需要保持门清、立直搓
    #: 大牌；立直+自摸+七对子单骑宝牌就是跳满确定，中里就是倍满）」。
    #:
    #: 三件事一起看，缺一不可：
    #:
    #: 1. **鸣过率**（该局有没有鸣过，0/1）——比「平均鸣几次」更接近「倾向」，
    #:    不会被「鸣了一次还是三次」拉偏；
    #: 2. **门清和牌占和牌的比例**——用户给的机制直接落在这里。落后时如果靠的是
    #:    门清（立直 / 七对子），这个比例该上升、副露和牌该下降；
    #: 3. **和牌打点**——「跳满确定」是个能测的数，不是说法。
    #:
    #: 配牌独立同分布，所以「落后」和「这一局手牌好不好」在**配牌层面独立**，
    #: 分母（可鸣机会）不会系统性偏。要小心的只有 `played`：局数越深点数离散越
    #: 大，所以第八节按 `played` 分块。
    print("\n## 七、点差（自己 − 全场平均）→ 鸣牌与和牌方式")
    print("| 点差 | 座位场 | 鸣过率 | 鸣牌次数 | 和牌率 | 门清占和牌 | 和牌得点 |")
    print("|---|---|---|---|---|---|---|")
    for b in range(len(MEAN_LABELS)):
        seg = [r for r in rows if _bin(r[11], MEAN_EDGES) == b]
        if not seg:
            continue
        won = [r for r in seg if r[7]]
        meld_once = sum(1 for r in seg if r[6] > 0) / len(seg) * 100
        pts = f"{np.mean([r[9] for r in won]):+.0f}" if won else "—"
        print(f"| {MEAN_LABELS[b]} | {len(seg):,} | {meld_once:.1f}% "
              f"| {np.mean([r[6] for r in seg]):.3f} "
              f"| {len(won) / len(seg) * 100:.1f}% "
              f"| {_pct([r[10] for r in won])} | {pts} |")

    #: ── 八、控制局数之后还在不在 ──────────────────────────────
    print("\n## 八、控制局数后（落后>8千 / 持平 / 领先>8千）")
    print("| 已打局 | 落后·鸣过率 | 持平·鸣过率 | 领先·鸣过率 | 落后·门清占 | 领先·门清占 |")
    print("|---|---|---|---|---|---|")
    for lo, hi, name in ((0, 1, "0~1"), (2, 3, "2~3"), (4, 5, "4~5"), (6, 7, "6~7")):
        base = [r for r in rows if lo <= r[0] <= hi]
        cells = []
        for cond in (lambda d: d < -8000, lambda d: abs(d) <= 3000,
                     lambda d: d > 8000):
            seg = [r for r in base if cond(r[11])]
            cells.append(f"{sum(1 for r in seg if r[6] > 0) / len(seg) * 100:.1f}%"
                         if seg else "—")
        for cond in (lambda d: d < -8000, lambda d: d > 8000):
            seg = [r for r in base if cond(r[11]) and r[7]]
            cells.append(_pct([r[10] for r in seg]))
        print(f"| {name} | " + " | ".join(cells) + " |")


    #: ── 九、杠：唯一一直没测的那一项 ──────────────────────────
    #:
    #: 杠是四个决策里唯一「不知道有没有场况敏感性」的。机制上它有理由两边都成立：
    #: 落后要打点 → 杠宝牌、杠岭上；但杠也是赌博（岭上摸到废牌就白送一张）且暗杠
    #: 破坏门清听牌的形状。所以这一节只看方向，不下「该不该」的结论。
    print("\n## 九、点差 → 杠（**补上一直没测的那一项**）")
    print("| 点差 | 座位场 | 杠过率 | 杠次数 |")
    print("|---|---|---|---|")
    for b in range(len(MEAN_LABELS)):
        seg = [r for r in rows if _bin(r[11], MEAN_EDGES) == b]
        if not seg:
            continue
        print(f"| {MEAN_LABELS[b]} | {len(seg):,} "
              f"| {sum(1 for r in seg if r[12] > 0) / len(seg) * 100:.1f}% "
              f"| {np.mean([r[12] for r in seg]):.3f} |")

    #: ── 十、四个决策是不是**同一个**场况信号在推 ──────────────
    #:
    #: 前九节一列一列地证明「每个决策都读场况」。但那不等于「它们该由**一个**
    #: planner 统一调度」——四个决策各自读场况、各调各的，在行为数据上也可以长成
    #: 这样。要区分，得看两件事：
    #:
    #: 1. **同向性**：落后/持平/领先三组，四个决策的偏移是不是指向同一个方向
    #:    （「追分 = 门清 + 大牌 + 敢冒险」这一束）；
    #: 2. **组内相关**：控制局数之后，同一个座位场的四个行为还相不相关。如果相关，
    #:    说明背后有一个共同因子在动；如果不相关，那更像是四个独立的旋钮。
    print("\n## 十、四个决策的场况响应（同一批人，按点差分组）")
    vecs = (("立直率", lambda r: r[5]), ("鸣过率", lambda r: 1 if r[6] else 0),
            ("杠过率", lambda r: 1 if r[12] else 0), ("放铳率", lambda r: r[8]))
    for title, base in (("全部局数", rows),
                        ("控制局数（4~5 局）", [r for r in rows if 4 <= r[0] <= 5])):
        print(f"\n【{title}】")
        print("| 点差 | " + " | ".join(n for n, _ in vecs) + " |")
        print("|---" * (len(vecs) + 1) + "|")
        for name, cond in (("落后>8千", lambda d: d < -8000),
                           ("持平±3千", lambda d: abs(d) <= 3000),
                           ("领先>8千", lambda d: d > 8000)):
            seg = [r for r in base if cond(r[11])]
            print(f"| {name} | " + " | ".join(_pct([f(r) for r in seg])
                                               for _, f in vecs) + " |")

    print("\n组内相关（控制局数后加权平均的 phi，0/1 与 0/1 的 Pearson 即 phi）")
    print("| | " + " | ".join(n for n, _ in vecs) + " |")
    print("|---" * (len(vecs) + 1) + "|")
    for na, fa in vecs:
        cells = []
        for nb, fb in vecs:
            cells.append("—" if na == nb else f"{_phi(rows, fa, fb):+.3f}")
        print(f"| {na} | " + " | ".join(cells) + " |")

    #: ── 十一、场况敏感性随局数怎么展开 ────────────────────────
    #:
    #: 用户 2026-12-09 18:55 的判断：「`aggr` 随局数的变化应该是**从东一开始快速
    #: 扩散，到东四/南一已经有 80% 以上，然后慢慢在南场亲家左右的时候扩散到
    #: 100%**」。
    #:
    #: 现在的 `w = played / total`、放大系数 `1 + 4w` 是**直线**：played 1/4/7 归一
    #: 之后是 33% / 67% / 100%。这一节量人类到底是不是直线。
    #:
    #: 效应量取「落后>8千 − 领先>8千」的行为差，再按**最大值**归一化。用这个口径
    #: 而不是「点差跨度」，是因为早期的点差样本都挤在 25000 附近，跨度会被小格子
    #: 的噪声主导；固定 8 千的阈值在各档之间含义一致。
    print("\n## 十一、场况敏感性随局数怎么展开（用户 18:55 的判断）")
    dims = (("立直率", lambda r: r[5]), ("鸣过率", lambda r: 1 if r[6] else 0),
            ("杠过率", lambda r: 1 if r[12] else 0), ("放铳率", lambda r: r[8]))
    for name, f in dims:
        print(f"\n【{name}】")
        print("| 已打局 | 落后>8千 | 领先>8千 | 差 | 归一化 | 样本(落/领) |")
        print("|---|---|---|---|---|---|")
        vals = []
        for p in range(8):
            base = [r for r in rows if r[0] == p]
            lag = [f(r) for r in base if r[11] < -8000]
            lead = [f(r) for r in base if r[11] > 8000]
            if len(lag) < 300 or len(lead) < 300:
                print(f"| {p} | — | — | — | — | {len(lag)}/{len(lead)} |")
                continue
            a, b = sum(lag) / len(lag), sum(lead) / len(lead)
            vals.append((p, a, b, a - b, len(lag), len(lead)))
        mx = max((abs(v[3]) for v in vals), default=0.0)
        for p, a, b, d, nl, ng in vals:
            pct = abs(d) / mx * 100 if mx else 0.0
            print(f"| {p} | {a * 100:.1f}% | {b * 100:.1f}% | {d * 100:+.1f}pt "
                  f"| **{pct:.0f}%** | {nl:,}/{ng:,} |")

    #: 南场的亲家单独看：用户点名「南场亲家左右」到 100%。连庄会让南场亲家局变多，
    #: 而且亲家的杠和立直都更凶（0.9.73），所以这一格单独列。
    print("\n【南场（已打 ≥ 4）亲家 vs 子家，立直率】")
    print("| 已打局 | 亲·落后 | 亲·领先 | 子·落后 | 子·领先 |")
    print("|---|---|---|---|---|")
    for p in range(4, 8):
        cells = []
        for oya in (1, 0):
            for cond in (lambda d: d < -8000, lambda d: d > 8000):
                seg = [r for r in rows if r[0] == p and r[3] == oya and cond(r[11])]
                cells.append(_pct([r[5] for r in seg]))
        print(f"| {p} | " + " | ".join(cells) + " |")

    #: ── 十二、控制点差之后，局数还有没有独立作用 ──────────────
    #:
    #: 用户 2026-12-09 18:58 的假设：「**展开只和点数状况有关，局数进度仅仅是
    #: 『固定差距』**」——对应「领先更重视加速推进局数，落后需要珍惜每一把」。
    #:
    #: 如果成立，同一列（同点差档）里各 `played` 的行为应该齐平；如果局数是独立
    #: 自变量，同一列里会有随 `played` 的系统抬升。
    #:
    #: **为什么非要做这一节**：十一节的「落后>8千」在所有 `played` 档都是同一个
    #: 阈值，但**条件分布不同**——南四的 >8千 里混着更多 >2万 的极端，东二的
    #: >8千 大多在 8千~1.5万。所以十一节看到的那条「上升」可能全是点差分布造成的，
    #: 不是局数本身。
    print("\n## 十二、控制点差之后，局数还有没有独立作用（用户 18:58 的假设）")
    for name, f in (("立直率", lambda r: r[5]),
                    ("鸣过率", lambda r: 1 if r[6] else 0),
                    ("杠过率", lambda r: 1 if r[12] else 0)):
        print(f"\n【{name}】行=已打局，列=点差")
        print("| 已打局 | " + " | ".join(MEAN_LABELS) + " |")
        print("|---" * (len(MEAN_LABELS) + 1) + "|")
        for p in range(8):
            cells = []
            for b in range(len(MEAN_LABELS)):
                seg = [r for r in rows if r[0] == p
                       and _bin(r[11], MEAN_EDGES) == b]
                cells.append(_pct([f(r) for r in seg]) if len(seg) >= 300 else "—")
            print(f"| {p} | " + " | ".join(cells) + " |")

    #: 直接读「控制点差后还剩多少局数效应」：同一列里 played=7 减 played=1。
    print("\n控制点差后剩下的局数效应（同一列内 played 7 − played 1）")
    print("| 点差 | 立直 7−1 | 鸣过 7−1 | 杠 7−1 | 立直 4−1 |")
    print("|---|---|---|---|---|")
    for b in range(len(MEAN_LABELS)):
        a1 = [r for r in rows if r[0] == 1 and _bin(r[11], MEAN_EDGES) == b]
        a4 = [r for r in rows if r[0] == 4 and _bin(r[11], MEAN_EDGES) == b]
        a7 = [r for r in rows if r[0] == 7 and _bin(r[11], MEAN_EDGES) == b]
        if min(len(a1), len(a7)) < 300:
            print(f"| {MEAN_LABELS[b]} | — | — | — | — |")
            continue
        d_r = _pctv([r[5] for r in a7]) - _pctv([r[5] for r in a1])
        d_m = (_mean([1 if r[6] else 0 for r in a7])
               - _mean([1 if r[6] else 0 for r in a1])) * 100
        d_k = (_mean([1 if r[12] else 0 for r in a7])
               - _mean([1 if r[12] else 0 for r in a1])) * 100
        d_r4 = (_pctv([r[5] for r in a4]) - _pctv([r[5] for r in a1])
                if len(a4) >= 300 else float("nan"))
        print(f"| {MEAN_LABELS[b]} | {d_r:+.1f}pt | {d_m:+.1f}pt | {d_k:+.1f}pt "
              f"| {d_r4:+.1f}pt |")


def _phi(rows, fa, fb) -> float:
    """控制 `played` 之后的分层加权 Pearson。0/1 变量的 Pearson 就是 phi。"""
    num = den = 0.0
    for p in range(8):
        seg = [r for r in rows if r[0] == p]
        if len(seg) < 200:
            continue
        xs = [fa(r) for r in seg]
        ys = [fb(r) for r in seg]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        sx = sum((x - mx) ** 2 for x in xs) ** 0.5
        sy = sum((y - my) ** 2 for y in ys) ** 0.5
        if sx <= 0 or sy <= 0:
            continue
        num += sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy) * len(seg)
        den += len(seg)
    return num / den if den else 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20000)
    ap.add_argument("--workers", type=int, default=16)
    args = ap.parse_args()

    files = sorted(CORPUS.glob("*.mjlog"))[:args.n]
    if not files:
        files = sorted(CORPUS.glob("**/*.mjlog"))[:args.n]
    print(f"牌谱 {len(files)} 份，{args.workers} 进程")

    t0 = time.time()
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        parts = list(ex.map(scan_file, files))
    rows = [r for p in parts for r in p]
    print(f"提取完成，{time.time() - t0:.1f} 秒")

    report(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
