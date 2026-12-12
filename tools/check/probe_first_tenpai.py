"""**每局每座位首次听牌时的形状**——用来分开「打牌层」和「立直层」的责任。

    python tools/check/probe_first_tenpai.py --human 1000
    python tools/check/probe_first_tenpai.py --bot 200

## 为什么要这个

好型率（`probe_riichi` / `probe_human_riichi`）的分母是「**立直时**的形状」，
它把两层混在一起：

- **打牌层**决定「手里听着什么形状」；
- **立直层**决定「这种形状立不立」。

2026-12-08 23:50 实测：人类立直好型率 58.0%，bot 36%。人类单骑只占 5.3%，
bot 占 15%。两种可能：

1. 人类**根本不常打出单骑**（打牌层更好）；
2. 人类**听着单骑就不立直**，暗听等改良（立直层更严）。

这两种在「立直时形状」里长得一样。**换成「首次听牌时形状」就能分开**：那一刻
还没涉及「立不立」，纯是打牌层的结果。

- 两边一样 → 问题在立直判据；
- 两边不一样 → 在打牌层。

## 口径

「首次听牌」= 这名玩家**打完牌之后**那 13（或副露后 10/7/4）张第一次满足向听 0。
每局只记一次（后续巡不再记）。手牌从 `start_kyoku` 起手、按事件流增量维护，
和 `fit_meld.py` 那套一样。

**四个座位都扫**（人类牌谱是全景的）。bot 那边只有 `bot_seat` 一个座位有样本。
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

from seeds import seeds as seed_list  # noqa: E402  （步长 37，别改回连续种子）
sys.path.insert(0, str(ROOT / "tools" / "game"))

from mjbot.shape import shanten, winning_tiles              # noqa: E402
from mjbot.state import GameState                           # noqa: E402
from mjbot.tiles import Z_START, counts_of                  # noqa: E402
from mjlog2mjai import parse                                # noqa: E402
from probe_riichi import _shape                             # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

TURN_BUCKETS = ((1, 4), (5, 6), (7, 8), (9, 10), (11, 12), (13, 14), (15, 99))
_MIN_N = 30


def first_tenpai(events, seat: int) -> tuple[list[dict], int, int]:
    """这名玩家每局的情况。

    返回 `(rows, n_tenpai_kyoku, n_reach_kyoku)`：

    - `rows`：每局第一次听牌那一刻 `[{turn, shape, n, remain, good}]`
    - `n_tenpai_kyoku`：有过「听完牌就听牌」的局×座数
    - `n_reach_kyoku`：**在这之后真的立直了**的局×座数

    后两个用来算**转化率**（听牌之后多常立直）——人类和 bot 在这上面差得很远，
    而它比「立直时形状」更接近根因。
    """
    rows: list[dict] = []
    st = GameState()
    st.me = seat
    done = False
    had = False          # 这一局这一座出现过听牌
    reached = False      # 这一局这一座立直了
    pending = False      # 这一巡宣言了立直（reach 事件在 dahai 之前）
    n_tenpai = 0
    n_reach = 0
    kyoku_start = 0      # 这一局的 rows 从哪开始（用来回填 `reached`）
    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            if had:
                n_tenpai += 1
                if reached:
                    n_reach += 1
            #: **回填这一局的 `reached`。** 立直发生在听牌之后，写行的时候还不知道，
            #: 必须整局过完再补——否则「立了没有」永远是 False。
            for r in rows[kyoku_start:]:
                r["reached"] = reached
            st = GameState()
            st.me = seat
            done = False
            had = False
            reached = False
            pending = False
            kyoku_start = len(rows)
            st.apply(ev)
            continue
        if t == "reach" and ev.get("actor") == seat:
            reached = True
            pending = True
        st.apply(ev)
        if t != "dahai" or ev.get("actor") != seat:
            continue
        #: **这一巡立直了吗。** 天凤的事件顺序是「摸牌 → reach → dahai」，所以在
        #: `dahai` 这一刻看 `pending` 就是「听牌的这一巡就立了」。
        #:
        #: 不区分这个的话，`reached` 那个粗口径会把「首次听两面、后来改听单骑才立」
        #: 也算成「听两面时立了」，两种行为混在一起。
        immediate = pending
        pending = False
        if done:
            continue
        #: `apply` 之后手牌已经是打完的 13（或 10/7/4）张，正好是「听牌形」的定义。
        counts = st.my_counts()
        if shanten(counts, st.need) != 0:
            continue
        waits = winning_tiles(counts, st.need)
        if not waits:
            continue
        seen = counts_of(st.all_seen())
        remain = sum(max(0, 4 - seen[w] - counts[w]) for w in waits)
        shape = _shape(counts, st.need, waits)
        honors = all(w >= Z_START for w in waits)
        rows.append({
            "turn": st.turn, "shape": shape, "n": len(waits),
            "remain": remain, "immediate": immediate,
            #: **那一刻还是门清吗。** 副露之后不能立直（规则），所以「立即立直率」
            #: 的分母必须是门清点——不然副露多的那一边会被系统性稀释。
            #: 这一条是 2026-12-09 00:02 补的，之前那个 20.2% 是混了副露点的。
            "menzen": not st.melds[seat],
            "good": remain >= 5 or (shape == "双碰" and honors and remain >= 3),
        })
        done = True
        had = True
    if had:
        n_tenpai += 1
        if reached:
            n_reach += 1
    for r in rows[kyoku_start:]:
        r["reached"] = reached
    return rows, n_tenpai, n_reach


# ── 人类侧 ──────────────────────────────────────────────────────


def scan_human(path: Path) -> dict:
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                          # noqa: BLE001
        return {"rows": [], "nt": 0, "nr": 0}
    out: dict = {"rows": [], "nt": 0, "nr": 0}
    for seat in range(4):
        rows, nt, nr = first_tenpai(events, seat)
        out["rows"].extend(rows)
        out["nt"] += nt
        out["nr"] += nr
    return out


# ── bot 侧 ──────────────────────────────────────────────────────


def scan_bot(seed: int) -> dict:
    import run_env
    r = run_env.play_one(seed)
    rows, nt, nr = first_tenpai(r["events"], r["bot_seat"])
    return {"rows": rows, "nt": nt, "nr": nr}


# ── 报告 ────────────────────────────────────────────────────────


def _pct(a: int, b: int) -> str:
    return f"{a / b:.1%}" if b else "—"


def report(title: str, rows: list[dict], nt: int, nr: int, *,
           base: list[dict] | None = None, base_nt: int = 0,
           base_nr: int = 0) -> None:
    n = len(rows)
    g = sum(1 for r in rows if r["good"])
    print(f"\n**{title}**（样本 {n:,} 个，好型 {g:,} = {_pct(g, n)}）\n")
    line = f"**听牌过的局×座 {nt:,}，其中立直 {nr:,} = 转化率 {_pct(nr, nt)}**"
    if base is not None:
        line += (f"；对照侧 {base_nt:,} / {base_nr:,} = "
                 f"**{_pct(base_nr, base_nt)}**")
    print(line + "\n")

    print("| 形状 | 样本 | 占比 |" + (" 对照侧 |" if base else ""))
    print("|---|---|---|" + ("---|" if base else ""))
    c = Counter(r["shape"] for r in rows)
    cb = Counter(r["shape"] for r in base) if base else None
    nb = len(base) if base else 0
    order = [s for s, _ in c.most_common()]
    if base:
        for s in ("两面", "嵌张", "双碰", "单骑", "边张", "其他"):
            if s not in order and cb.get(s):
                order.append(s)
    for s in order:
        line = f"| {s} | {c[s]:,} | {_pct(c[s], n)} |"
        if base:
            line += f" {_pct(cb[s], nb)} |"
        print(line)

    print("\n| 巡目 | 样本 | 好型 | 好型率 |" + (" 对照侧 |" if base else ""))
    print("|---|---|---|---|" + ("---|" if base else ""))
    for lo, hi in TURN_BUCKETS:
        sub = [r for r in rows if lo <= r["turn"] <= hi]
        name = f"{lo}+" if hi == 99 else f"{lo}–{hi}"
        gg = sum(1 for r in sub if r["good"])
        line = f"| {name} | {len(sub):,} | {gg:,} | {_pct(gg, len(sub))} |"
        if base:
            sb = [r for r in base if lo <= r["turn"] <= hi]
            gb = sum(1 for r in sb if r["good"])
            line += f" {_pct(gb, len(sb))} |"
        print(line)

    # ── 转化率的形状分解：听牌之后到底立没立 ──
    tot_r = sum(1 for r in rows if r.get("reached"))
    #: **只看门清点**。副露之后不能立直（规则），混进来会把「立直率」稀释掉，
    #: 而两边的副露率不同（bot 0.84 次/局），稀释程度不一样，比出来的差就是假的。
    mz = [r for r in rows if r.get("menzen", True)]
    n_mz = len(mz)
    print(f"\n**门清点 {n_mz:,} / 全部 {n:,}（{_pct(n_mz, n)}）**"
          f"——下面只看门清点\n")
    print("**听牌时的形状 × 后来立没立**（这是「转化率」的分解）\n")
    print("| 形状 | 门清听牌 | 立即立直 | **立即立直率** | 后来才立 |")
    print("|---|---|---|---|---|")
    for s in order:
        g = [r for r in mz if r["shape"] == s]
        if not g:
            continue
        gi = sum(1 for r in g if r.get("immediate"))
        gl = sum(1 for r in g if r.get("reached"))
        print(f"| {s} | {len(g):,} | {gi:,} | **{_pct(gi, len(g))}** | "
              f"{_pct(gl - gi, len(g))} |")
    gi_all = sum(1 for r in mz if r.get("immediate"))
    print(f"\n合计：立即立直 {gi_all:,} / {n_mz:,} = **{_pct(gi_all, n_mz)}**"
          f"；后来才立 {_pct(tot_r - gi_all, n_mz)}。\n")
    print("**「后来才立」那列是关键**：它大说明听牌时没立、等了几巡才立——"
          "而等的过程里形状会变（这正是 `probe_riichi` 里 bot 立直时单骑偏多的来源）。")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--human", type=int, default=0)
    ap.add_argument("--bot", type=int, default=0)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--json", default=None)
    args = ap.parse_args()
    if not args.human and not args.bot:
        ap.error("至少给 --human 或 --bot")

    human_rows: list[dict] = []
    bot_rows: list[dict] = []
    human_nt = human_nr = bot_nt = bot_nr = 0
    with cf.ProcessPoolExecutor(max_workers=args.workers) as ex:
        if args.human:
            files = sorted(CORPUS.glob("*.mjlog"))[:args.human]
            print(f"人类：{len(files):,} 份……")
            for part in ex.map(scan_human, files, chunksize=8):
                human_rows.extend(part["rows"])
                human_nt += part["nt"]
                human_nr += part["nr"]
        if args.bot:
            print(f"bot：{args.bot:,} 场……")
            for part in ex.map(scan_bot, seed_list(args.bot),
                               chunksize=4):
                bot_rows.extend(part["rows"])
                bot_nt += part["nt"]
                bot_nr += part["nr"]

    if human_rows:
        report("人类 · 首次听牌", human_rows, human_nt, human_nr,
               base=bot_rows or None, base_nt=bot_nt, base_nr=bot_nr)
        if bot_rows:
            print("\n（上面「对照侧」是 bot，下面反过来看。）")
    if bot_rows:
        report("bot · 首次听牌", bot_rows, bot_nt, bot_nr,
               base=human_rows or None, base_nt=human_nt, base_nr=human_nr)

    if args.json:
        Path(args.json).write_text(json.dumps(
            {"human": human_rows, "bot": bot_rows,
             "human_nt": human_nt, "human_nr": human_nr,
             "bot_nt": bot_nt, "bot_nr": bot_nr}, ensure_ascii=False),
            encoding="utf-8")
        print(f"\n-> {args.json}")

    if args.json:
        Path(args.json).write_text(json.dumps(
            {"human": human_rows, "bot": bot_rows}, ensure_ascii=False),
            encoding="utf-8")
        print(f"\n-> {args.json}")


if __name__ == "__main__":
    main()
