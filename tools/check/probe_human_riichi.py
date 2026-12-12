"""人类立直时的形状分布与好型率。**这个参照值以前从没实测过。**

    python tools/check/probe_human_riichi.py 1000
    python tools/check/probe_human_riichi.py 1000 --json 牌谱/human_riichi.json

## 为什么要有这个

`probe_riichi.py` 拿 bot 的好型率去比「真人 9 巡目 65~70%」，但那个 65~70%
**没有任何实测来源**——它一直挂在 `value.py` 和待办里当靶子。靶子错的话，
「差 25 个百分点」这个判断整个是空的。

## 口径必须和 `probe_riichi.py` 完全一致

| | bot 那边 | 这里 |
|---|---|---|
| 样本 | **实际宣言立直**的那一刻 | 同 |
| 手牌 | 宣言牌**打掉之后**的 13 张 | 同 |
| 好型 | 剩余有效牌 ≥ 5 枚；字牌双碰听全字牌时 ≥3 也算 | 同 |

**注意不是「能立直点」。** `probe_riichi.py` 还有一个「能立直但没立」的分母
（`len(rows) + bad`，200 场约 598 个），那个口径拿去比人类是错的——人类牌谱里
只有「真立了」的样本。待办里那张老表用的正是能立直点，9–10 巡 27.7%，
和实际立直口径的 41% 差得很远。

## 怎么拿手牌

天凤的事件顺序是「摸牌 → `reach` 宣言 → 打牌」，所以 `reach` 事件那一刻手牌是
14 张、宣言牌还没打。等到同一个人下一个 `dahai`，在 `apply` **之前**把那张扣掉，
就是立直时的 13 张——和 bot 那边 `probe_riichi` 拿到的时刻相同。

四个座位各重放一遍（人类牌谱是全景的，但要算「这个人」的视角，`GameState.me`
得逐个设）。
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from mjbot.shape import shanten, winning_tiles              # noqa: E402
from mjbot.state import GameState                           # noqa: E402
from mjbot.tiles import Z_START, counts_of, to_id           # noqa: E402
from mjlog2mjai import parse                                # noqa: E402
from probe_riichi import _shape                             # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

TURN_BUCKETS = ((1, 4), (5, 6), (7, 8), (9, 10), (11, 12), (13, 14), (15, 99))
_MIN_N = 30


def turn_bucket(t: int) -> str:
    for lo, hi in TURN_BUCKETS:
        if lo <= t <= hi:
            return f"{lo}+" if hi == 99 else f"{lo}–{hi}"
    return "1–4"


def scan_file(path: Path) -> dict:
    out = {"files": 1, "fatal": None, "rows": []}
    try:
        events, _w = parse(path.read_bytes())
    except Exception as exc:                                # noqa: BLE001
        out["fatal"] = f"{path.name}: {type(exc).__name__}"
        return out

    for seat in range(4):
        st = GameState()
        st.me = seat
        pending = False
        for ev in events:
            t = ev.get("type")
            if t == "start_kyoku":
                st = GameState()
                st.me = seat
                pending = False
            elif t == "reach" and ev.get("actor") == seat:
                pending = True
            elif t == "dahai" and ev.get("actor") == seat and pending:
                pending = False
                tile = to_id(ev["pai"])
                counts = st.my_counts()
                if counts[tile] > 0:
                    counts[tile] -= 1
                    if shanten(counts, st.need) == 0:
                        waits = winning_tiles(counts, st.need)
                        if waits:
                            seen = counts_of(st.all_seen())
                            n_remain = sum(max(0, 4 - seen[w] - counts[w])
                                           for w in waits)
                            shape = _shape(counts, st.need, waits)
                            honors = all(w >= Z_START for w in waits)
                            good = (n_remain >= 5
                                    or (shape == "双碰" and honors
                                        and n_remain >= 3))
                            out["rows"].append({
                                "turn": st.turn, "shape": shape,
                                "n": len(waits), "remain": n_remain,
                                "good": good,
                            })
            st.apply(ev)
    return out


def _pct(a: int, b: int) -> str:
    return f"{a / b:.1%}" if b else "—"


def report(rows: list[dict], n_files: int) -> None:
    n = len(rows)
    g = sum(1 for r in rows if r["good"])
    print(f"\n{ n_files:,} 份牌谱，人类立直点 **{n:,} 个，好型 {g:,} 个 = {_pct(g, n)}**\n")

    print("## 表一 · 按巡目\n")
    print("| 巡目 | 样本 | 好型 | 好型率 |")
    print("|---|---|---|---|")
    thin = []
    for lo, hi in TURN_BUCKETS:
        sub = [r for r in rows if lo <= r["turn"] <= hi]
        name = f"{lo}+" if hi == 99 else f"{lo}–{hi}"
        gg = sum(1 for r in sub if r["good"])
        mark = "" if len(sub) >= _MIN_N else " ※"
        if len(sub) < _MIN_N:
            thin.append(name)
        print(f"| {name}{mark} | {len(sub):,} | {gg:,} | **{_pct(gg, len(sub))}** |")
    if thin:
        print(f"\n※ 样本不到 {_MIN_N} 个：{'、'.join(thin)}")

    print("\n## 表二 · 形状分布\n")
    print("| 形状 | 样本 | 占比 |")
    print("|---|---|---|")
    c = Counter(r["shape"] for r in rows)
    for s, k in c.most_common():
        print(f"| {s} | {k:,} | {_pct(k, n)} |")

    print("\n## 表三 · 各形状的剩余有效牌\n")
    print("| 形状 | 样本 | 中位 | ≤2 张 | 3 张 | 4 张 | 5–6 张 | ≥7 张 |")
    print("|---|---|---|---|---|---|---|---|")
    for s, _k in c.most_common():
        sub = sorted(r["remain"] for r in rows if r["shape"] == s)
        m = sub[len(sub) // 2]
        b = Counter(min(r["remain"], 7) for r in rows if r["shape"] == s)
        print(f"| {s} | {len(sub):,} | {m} | {b[0] + b[1] + b[2]:,} | {b[3]:,} | "
              f"{b[4]:,} | {b[5] + b[6]:,} | {b[7]:,} |")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("n", nargs="?", type=int, default=500)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    files = sorted(CORPUS.glob("*.mjlog"))[:args.n]
    print(f"{len(files):,} 份，{args.workers} 进程……")
    rows: list[dict] = []
    with cf.ProcessPoolExecutor(max_workers=args.workers) as ex:
        for part in ex.map(scan_file, files, chunksize=8):
            rows.extend(part["rows"])
    report(rows, len(files))
    if args.json:
        Path(args.json).write_text(
            json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        print(f"\n-> {args.json}")


if __name__ == "__main__":
    main()
