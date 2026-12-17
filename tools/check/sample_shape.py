#!/usr/bin/env python3
"""抽「进张并列、最后却听成愚型（或没听牌）」的样本，一项一项拆开看。

    python tools/check/sample_shape.py 牌谱/bot20000

## 抽什么

座位 0 的每一个打牌决策点，同时满足：

1. **决策时是一向听或两向听**（`before`，摸牌前那 13 张的向听）
2. **进张数并列**：打完仍是该向听的候选里，至少有两张牌的「有效牌枚数」
   并列最高。也就是说这一个点上，进张这一项拉不开差距
3. **最后没落到好型**：从这一点往后重放，这手牌第一次听牌时不是两面；
   或者整局都没听牌

第 2 条是要害。bot 的进张几乎是满分的（实测 89.5% 的点零损失），所以真正
决定形态的是「进张并列时按什么打破平局」——而现在的打分表里，能打破平局的
只有 `摸切 / 宝 / 赤 / 牌种 / 花色` 这几项，**没有一项看好型**。

## 打印什么

当时的手牌、摸的那张、宝牌、巡目，并列的候选各打多少分、分从哪几项来，
bot 选了哪张，以及这手牌最终听成了什么形、几枚。

**「最终」跨副露和立直。** 一个决策点的好坏不能只看下一巡——拆掉两面之后
可能要七八巡才显形。所以一直找到本局结束为止的第一次听牌。
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import probe_riichi as pr
from mjbot import feat
from mjbot.rule import DEFAULT_WEIGHTS, score_option
from mjbot.shape import shanten, winning_tiles
from mjbot.state import GameState
from mjbot.tiles import counts_of, to_id

_SUITS = "mps"
_HONORS = "东 南 西 北 白 发 中".split()


def tname(t: int) -> str:
    if t < 27:
        return f"{t % 9 + 1}{_SUITS[t // 9]}"
    return _HONORS[t - 27]


def hand_str(counts: list[int]) -> str:
    out = []
    for s in range(3):
        seg = "".join(str(i + 1) for i in range(9) for _ in range(counts[s * 9 + i]))
        if seg:
            out.append(seg + _SUITS[s])
    hon = "".join(_HONORS[i] for i in range(7) for _ in range(counts[27 + i]))
    if hon:
        out.append(hon)
    return " ".join(out)


def tile_str(tiles) -> str:
    return "".join(tname(t) for t in sorted(tiles))


def _parts(o, w) -> list[tuple[str, float]]:
    """把 `score_option` 拆成一项一项，单位是「分」。"""
    out = [("进张", w.eff * o.effective)]
    if getattr(w, "value", 0) and o.value:
        out.append(("和了期望", w.value * (o.value / 1000.0)))
    if o.is_drawn:
        out.append(("摸切", w.tsumogiri))
    if o.n_dora:
        out.append(("宝牌", (w.dora[o.tile_kind]
                            if 0 < o.tile_kind < len(w.dora) else 0.0)
                    * o.n_dora))
    if o.is_red:
        out.append(("赤五", w.red))
    if o.tile_kind and o.tile_kind < len(w.kind):
        out.append(("牌种", w.kind[o.tile_kind]))
    if getattr(w, "suit", None) and o.tile < 27:
        out.append(("花色", w.suit[o.tile // 9]))
    if getattr(w, "safety", 0) and o.danger:
        out.append(("危险", -w.safety * max(o.danger)))
    return out


def _segment(evs: list[dict]) -> list[list[dict]]:
    segs, cur = [], []
    for ev in evs:
        if ev.get("type") == "start_kyoku":
            if cur:
                segs.append(cur)
            cur = [ev]
        elif cur:
            cur.append(ev)
    if cur:
        segs.append(cur)
    return segs


def collect(path: Path, want: dict) -> None:
    evs = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    w = DEFAULT_WEIGHTS

    for seg in _segment(evs):
        st = GameState()
        st.me = 0
        snaps: list[tuple[list[int], int]] = []
        found: list[dict] = []

        for idx, ev in enumerate(seg):
            if (ev.get("type") == "dahai" and ev.get("actor") == 0
                    and st.drawn is not None and not st.riichi[0]):
                need = st.need
                hand = st.hand
                # **只要门清的决策点。** 副露之后 `need` 变小、进张数的含义跟着变，
                # 而且「保留好型」在副露手牌里权重本来就不一样（已经定型了）。
                # 混在一起会把门清的问题冲淡。
                if len(hand) == 3 * need + 2 and not st.melds[0]:
                    c14 = counts_of(hand)
                    c13 = list(c14)
                    c13[st.drawn] -= 1
                    before = shanten(c13, need)
                    if before in (1, 2):
                        seen = counts_of(st.all_seen())
                        opps = feat.opp_views(st)
                        opts = feat._discard_options(st, c14, seen, opps)
                        best_sh = min(o.shanten for o in opts) if opts else 99
                        pool = [o for o in opts if o.shanten == best_sh]
                        if pool:
                            top = max(o.effective for o in pool)
                            tied = [o for o in pool if o.effective == top]
                            played = to_id(ev["pai"])
                            if len(tied) >= 2 and any(o.tile == played for o in tied):
                                scored = sorted(opts, key=lambda o: -score_option(o, w))
                                found.append({
                                    "idx": idx,
                                    "turn": st.turn,
                                    "before": before,
                                    "played": played,
                                    "c14": c14,
                                    "drawn": st.drawn,
                                    "dora": list(st.dora_markers),
                                    "melds": len(st.melds[0]),
                                    "tied": [(o.tile, o.effective) for o in tied],
                                    "top_opts": scored[:4],
                                    "base": before,
                                    "n_opts": len(opts),
                                    "n_tied": len(tied),
                                })
            try:
                st.apply(ev)
            except Exception:                    # noqa: BLE001
                break
            snaps.append((counts_of(st.hand), st.need))

        if not found:
            continue

        # 把「最终听成什么」回填：从决策点往后找第一次听牌
        for p in found:
            p["result"], p["waits"], p["when"] = "未听牌", [], None
            for j in range(p["idx"] + 1, len(snaps)):
                c, need = snaps[j]
                if sum(c) != 3 * need + 1:
                    continue
                waits = winning_tiles(c, need)
                if waits:
                    p["result"] = pr._shape(c, need, waits)
                    p["waits"] = sorted(waits)
                    p["when"] = j - p["idx"]
                    break

        for p in found:
            bucket = want[p["before"]]
            if p["result"] == "两面":
                continue
            key = (tuple(sorted(p["c14"])), p["played"])
            if key in bucket["seen"]:
                continue
            bucket["seen"].add(key)
            p["file"] = path.name
            bucket["items"].append(p)


def show(p: dict, n: int) -> None:
    print(f"\n### {n}. {p['file']} · 第 {p['turn']} 巡 · {p['before']} 向听"
          f"{'（副露 ' + str(p['melds']) + ' 组）' if p['melds'] else ''}")
    c = list(p["c14"])
    drawn = p["drawn"]
    c[drawn] -= 1
    print(f"手牌 `{hand_str(c)}` 摸 `{tname(drawn)}`")
    dora = p["dora"]
    if dora:
        print(f"宝牌指示 `{tile_str(dora)}` → 宝牌 `{tile_str([d + 1 if d % 9 != 8 and d < 27 else (d - 8 if d < 27 else d) for d in dora])}`")
    else:
        print("宝牌 无")
    top = max(e for _, e in p["tied"])
    names = tile_str([t for t, e in p["tied"] if e == top])
    print(f"**进张并列**：打 {names} 都是 {top} 张，进张这一项拉不开差距")
    print("\n| 打法 | 得分 | 拆开看 |")
    print("|---|---|---|")
    w = DEFAULT_WEIGHTS
    for o in p["top_opts"]:
        parts = _parts(o, w)
        detail = " + ".join(f"{k} {v:+.1f}" for k, v in parts if abs(v) > 1e-9)
        mark = " ◀ **bot 打了这张**" if o.tile == p["played"] else ""
        print(f"| 打 {tname(o.tile)} | {score_option(o, w):.1f} | {detail}{mark} |")
    if p["result"] == "未听牌":
        print(f"\n**最终**：到本局结束都没听牌")
    else:
        print(f"\n**最终**：{p['result']} 听 {tile_str(p['waits'])}"
              f"（{p['when']} 个事件之后）")


def main() -> int:
    root = ROOT / "牌谱" / "bot20000"
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        root = Path(sys.argv[1])
        if not root.is_absolute():
            root = ROOT / root
    files = sorted(root.glob("*.jsonl"))
    if not files:
        print(f"没有牌谱：{root}")
        return 1

    want = {1: {"items": [], "seen": set()}, 2: {"items": [], "seen": set()}}
    for f in files:
        collect(f, want)

    rng = random.Random(20261207)

    # ── 分布：抽 10 个之前先看全体 ─────────────────────────────
    print("\n\n## 全体样本的分布（不是抽出来的那 10 个）\n")
    for before in (1, 2):
        items = want[before]["items"]
        n = len(items)
        if not n:
            continue
        shapes = {}
        for p in items:
            shapes[p["result"]] = shapes.get(p["result"], 0) + 1
        order = list(pr._SHAPES) + ["未听牌"]
        cells = [f"{k} **{shapes[k]}**（{shapes[k] / n:.0%}）"
                 for k in order if shapes.get(k)]
        print(f"**{before} 向听**（{n} 个）：" + " · ".join(cells))

        nopt = sorted(p["n_opts"] for p in items)
        ntie = sorted(p["n_tied"] for p in items)
        med = lambda xs: xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2
        print(f"\n- 候选总数：中位 {med(nopt):.0f}，"
              f"最小 {nopt[0]}，最大 {nopt[-1]}，"
              f"少于 5 个的占 {sum(1 for x in nopt if x < 5) / n:.0%}")
        big = sum(1 for x in ntie if x >= 4)
        print(f"- 并列的那几张：中位 {med(ntie):.0f} 张，"
              f"只有 2 张并列的占 {sum(1 for x in ntie if x == 2) / n:.0%}，"
              f"4 张以上并列的占 {big / n:.0%}")

    for before in (1, 2):
        items = want[before]["items"]
        rng.shuffle(items)
        pick = items[:10]
        bad = sum(1 for p in items if p["result"] != "未听牌")
        print(f"\n\n{'=' * 70}")
        print(f"# {before} 向听 · 进张并列 · 最后没落到两面"
              f"（可选 {len(items)} 个，其中听成愚型 {bad} 个、没听牌 {len(items) - bad} 个）")
        print(f"{'=' * 70}")
        for i, p in enumerate(pick, 1):
            show(p, i)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
