"""第一、二次鸣牌时，手牌处于什么向听、第几巡。bot 对 人类。

**要验证的诊断**：bot 到两副露时 82.6% 已听牌，人类只有 45.4%。如果这个差别
从**第一次**鸣牌就开始了（bot 一鸣就在一向听/听牌，人类在二三向听），那
"晚鸣"就是根子；如果第一次差不多、差别出在第二次，那就是另一回事。

    python tools/check/probe_meld_timing.py            # bot 48 场
    python tools/check/probe_meld_timing.py bot 100
    python tools/check/probe_meld_timing.py human 300

口径：
- 向听是**鸣之前**的（`GameState.apply(meld)` 之前算），所以是「这手牌当时
  离听牌还差几档」，不是鸣完之后的。
- 巡目用 `state.turn`；第 k 次鸣牌指这一局里该座位的第 k 组副露。
- 加杠不算新的一组（和别处一致）。
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.meld import MeldConfig, configure             # noqa: E402
from mjbot.shape import shanten                          # noqa: E402
from mjbot.state import GameState                        # noqa: E402

MELD_ADD = ("chi", "pon", "daiminkan", "ankan")

#: bot 侧用的门槛。跟 `MeldConfig` 默认一致；命令行改不了，要对照就改这里。
THRESHOLD = 1.35

TURN_BUCKETS = [(0, 5), (6, 9), (10, 13), (14, 99)]
TURN_HEADS = ["≤5 巡", "6~9 巡", "10~13 巡", "14 巡+"]


def bucket_turn(t: int) -> int:
    for i, (lo, hi) in enumerate(TURN_BUCKETS):
        if lo <= t <= hi:
            return i
    return 3


def scan_seat(events, seat: int) -> dict:
    """重放，收集 seat 这一家的第 1~3 次鸣牌时的（向听, 巡目）。"""
    st = GameState()
    st.me = seat
    n_meld = 0
    out: dict[int, list[tuple[int, int]]] = defaultdict(list)

    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            n_meld = 0
            st.apply(ev)
            continue
        if t == "dahai" and ev.get("actor") == seat:
            st.apply(ev)
            continue
        # 鸣牌：在 apply 之前算向听
        if t in MELD_ADD and ev.get("actor") == seat:
            need = 4 - n_meld
            hand = st.my_counts()
            #: 手牌张数要等于 13 - 3*已有副露（鸣之前）
            if need > 0 and len(st.hand) == 13 - 3 * n_meld:
                s = shanten(hand, need)
                out[n_meld + 1].append((min(s, 4), st.turn))
            n_meld += 1
        st.apply(ev)
    return dict(out)


def scan_bot(seed: int) -> dict:
    from run_env import play_one
    #: **worker 里必须自己 configure 一次。** 这个模块只在主进程 import 时
    #: configure 过，子进程是全新解释器，配置不会继承——第一版漏了这一步，
    #: 跑出来的是「副露模块关着」的老门槛行为（首鸣 100% 在 1 向听），
    #: 跟真实 V 判出来的结果差得远。
    configure(cfg=MeldConfig(enabled=True, meld_threshold_by_count=(THRESHOLD, THRESHOLD, THRESHOLD, THRESHOLD)))
    r = play_one(seed)
    return scan_seat(r["events"], 0)


def scan_human(path: Path) -> dict:
    from mjlog2mjai import parse
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                    # noqa: BLE001
        return {}
    agg: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for seat in range(4):
        for k, v in scan_seat(events, seat).items():
            agg[k].extend(v)
    return dict(agg)


def report(all_rows: list[dict], title: str, n_games: int) -> None:
    sh: dict[int, Counter] = {k: Counter() for k in (1, 2, 3, 4)}
    tn: dict[int, Counter] = {k: Counter() for k in (1, 2, 3, 4)}
    for d in all_rows:
        for k, pairs in d.items():
            for s, t in pairs:
                sh[k][s] += 1
                tn[k][bucket_turn(t)] += 1

    print(f"\n{'=' * 60}\n{title}（{n_games} 场）\n{'=' * 60}")
    for k in (1, 2, 3, 4):
        n = sum(sh[k].values())
        if not n:
            continue
        lab = f"第 {k} 次鸣牌"
        print(f"\n## {lab}　样本 {n:,}\n")
        print("| 鸣之前向听 | 次数 | 占比 |")
        print("|---|---|---|")
        for s in sorted(sh[k]):
            print(f"| {s if s < 4 else '4+'} | {sh[k][s]:,} | {sh[k][s] / n * 100:.1f}% |")
        avg = sum(s * c for s, c in sh[k].items()) / n
        print(f"\n平均向听 **{avg:.2f}**")
        print("\n| 巡目 | 次数 | 占比 |")
        print("|---|---|---|")
        for b in range(4):
            if tn[k][b]:
                print(f"| {TURN_HEADS[b]} | {tn[k][b]:,} | {tn[k][b] / n * 100:.1f}% |")
        real = 0.0
        cnt = 0
        for d in all_rows:
            for _s, t in d.get(k, ()):
                real += t
                cnt += 1
        if cnt:
            print(f"\n平均巡目 **{real / cnt:.1f}**")


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "bot"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else (48 if mode == "bot" else 300)

    if mode == "bot":
        import concurrent.futures as cf
        import os
        seeds = [6000 + i for i in range(n)]
        workers = min(12, n, os.cpu_count() or 1)
        with cf.ProcessPoolExecutor(max_workers=workers) as ex:
            rows = list(ex.map(scan_bot, seeds))
        report(rows, "bot 座位 0", n)
    else:
        from concurrent.futures import ProcessPoolExecutor
        files = sorted((ROOT / "牌谱" / "human_new").glob("*.mjlog"))[:n]
        with ProcessPoolExecutor(max_workers=8) as ex:
            rows = [r for r in ex.map(scan_human, files, chunksize=8) if r]
        report(rows, "人类（四家）", len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
