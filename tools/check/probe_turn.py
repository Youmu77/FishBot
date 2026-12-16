#!/usr/bin/env python3
"""和牌 / 立直的巡目分布——量「谁打得快」。

    python tools/check/probe_turn.py            # 全量（16,713 份）
    python tools/check/probe_turn.py --n 600    # 等步长抽样
    python tools/check/probe_turn.py --bot 400  # 四席都是 `all` 的自对抗 400 半庄

`--bot` 走 `play_lineup`（四席同一份配置、随机种子池），拿 `keep_log=True`
的 `mjai_log` 当事件流——和语料同一个 `scan_events` 统计口径，所以两边直接可比。
bot 那一侧用**家巡目**也对：`state.turn` 就是它自己的摸牌数。

## 巡目怎么数

用**该家自己的摸牌次数**（`tsumo` 事件里的 `actor` 计数），不是全局牌山进度。
理由：这一层要和 `OppView.n_discards` / `state.turn` 对得上——那两个都是
「这家自己走了几步」。四家的摸牌数在一局里基本同步，差在杠和副露。

* **立直巡目** = `reach` 宣言那一刻，该家已经摸过几张。
* **和牌巡目** = `hora` 那一刻，和牌者已经摸过几张。自摸时刚好是这一次，
  荣和时是他上一次——差半巡，不影响均值。

`reach` 用**宣言**那个事件（不是 `reach_accepted`）：宣言后别人荣和的话这局
就结束，立直者的 `hora` 不存在，但**宣言本身仍然是一个样本**。

## 和牌分三类

* `立直`：和牌者本局宣过 `reach`
* `副露`：和牌者本局有 `chi` / `pon` / `minkan`（`ankan` 不算，门清没破）
* `门清`：其余

三类分开看，因为它们的巡目形状完全不同——副露本来就该快、立直本来就该慢。

## 按座位版

`scan_events_by_seat(events)` 用**同一口径**，返回长度 4 的列表，下标即
`actor`：`{"reach": [...], "hora": {"立直": [...], "副露": [...], "门清": [...]}}`。
`quad.py --turns` 用它把每座样本归到该座配置；`scan_events` 仍返回旧的全局
`(立直巡目, 和牌分桶)`，按事件顺序合并——两者共用同一核心，逐位一致。

## 为什么不用 `probe_hora.py`

那个统计的是**打点**口径（番数 / 符数 / 点数分布），巡目只是副产品且按
「全局第几巡」算的，和这边的家巡目不可比。要合并两边口径得先定一个，
这里先给「家巡目」——它是 `state.turn` 的定义，bot 那边直接能对上。
"""
from __future__ import annotations

import os
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjlog2mjai import parse                              # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

#: 巡目分档：和 `winrate.TURN_EDGES` 的 6 段不完全一样——这里要的是「快 / 中 / 慢」
#: 三段粗分，再细就把样本切碎了。
BUCKETS = (("1~3", 1, 3), ("4~6", 4, 6), ("7~9", 7, 9),
           ("10~12", 10, 12), ("13~15", 13, 15), ("16+", 16, 99))


def _scan_turn_core(events):
    """巡目统计的唯一核心：同时产出按座位结果与旧的全局事件顺序结果。

    `start_kyoku` 重置、`tsumo` 计数、`reach` 记巡目、`hora` 按类型分桶。
    `ankan`（暗杠）**不算破门清**，所以不记进 `open_hand`。
    `reach` 先 `riichi.add(a)` 再看 `n_tsumo[a] > 0`（旧版细节，哪怕这次没记
    样本，本局之后的和牌仍按立直归类）。
    """
    by_seat = [
        {"reach": [], "hora": {"立直": [], "副露": [], "门清": []}}
        for _ in range(4)
    ]
    reach_turns: list[int] = []
    hora: dict[str, list[int]] = {"立直": [], "副露": [], "门清": []}
    n_tsumo = [0, 0, 0, 0]
    riichi: set = set()
    open_hand: set = set()

    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            n_tsumo = [0, 0, 0, 0]
            riichi = set()
            open_hand = set()
        elif t == "tsumo":
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                n_tsumo[a] += 1
        elif t == "reach":
            a = ev.get("actor")
            riichi.add(a)
            if isinstance(a, int) and 0 <= a < 4 and n_tsumo[a] > 0:
                turn = n_tsumo[a]
                reach_turns.append(turn)
                by_seat[a]["reach"].append(turn)
        elif t in ("chi", "pon", "minkan"):
            a = ev.get("actor")
            if isinstance(a, int):
                open_hand.add(a)
        elif t == "hora":
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4 and n_tsumo[a] > 0:
                if a in riichi:
                    kind = "立直"
                elif a in open_hand:
                    kind = "副露"
                else:
                    kind = "门清"
                turn = n_tsumo[a]
                hora[kind].append(turn)
                by_seat[a]["hora"][kind].append(turn)
    return by_seat, reach_turns, hora


def scan_events_by_seat(events) -> list[dict]:
    """按座位统计巡目；口径与 `scan_events` 完全一致，只是不混在一起。

    返回长度 4 的列表，每座位形如
    `{"reach": [...], "hora": {"立直": [...], "副露": [...], "门清": [...]}}`。
    座位下标就是事件里的 `actor`；非法 `actor` 忽略。
    """
    return _scan_turn_core(events)[0]


def scan_events(events) -> tuple[list[int], dict[str, list[int]]]:
    """从 mjai 事件流统计巡目。**人类语料和 bot 自对局共用这一个口径。**

    事件流来源可以是 `mjlog2mjai.parse` 出来的语料，也可以是引擎的
    `play_lineup(..., keep_log=True)["mjai_log"]`——两者都是标准 mjai。

    `start_kyoku` 重置、`tsumo` 计数、`reach` 记巡目、`hora` 按类型分桶。
    `ankan`（暗杠）**不算破门清**，所以不记进 `open_hand`。

    与 `scan_events_by_seat` 共用核心：返回的全局列表仍按事件流顺序，
    与旧实现逐位一致。
    """
    _by_seat, reach_turns, hora = _scan_turn_core(events)
    return reach_turns, hora


def scan(path: str) -> tuple[list[int], dict[str, list[int]], str | None]:
    """(立直巡目列表, {和牌类型: 巡目列表}, 致命错误)。"""
    try:
        events, _w = parse(Path(path).read_bytes())
    except Exception as exc:                              # noqa: BLE001
        return [], {}, f"{Path(path).name}: {type(exc).__name__}"
    reach_turns, hora = scan_events(events)
    return reach_turns, hora, None


def bot_work(seed: int) -> tuple[int, list[int], dict[str, list[int]], int]:
    """跑一场四席同配置的自对抗，返回巡目统计。"""
    sys.path.insert(0, str(ROOT / "tools" / "game"))
    sys.path.insert(0, str(ROOT / "tools" / "tune"))
    from duel import _cfg                                # noqa: E402
    from run_env import play_lineup                      # noqa: E402

    cfg = _cfg("all")
    r = play_lineup(seed, {s: cfg for s in range(4)}, keep_log=True)
    log = r.pop("mjai_log", None) or []
    reach_turns, hora = scan_events(log)
    bad = r.get("illegal", 0) + sum(
        len(v) for v in (r.get("errors") or {}).values())
    return seed, reach_turns, hora, bad


def _bucket(turn: int) -> str:
    for name, lo, hi in BUCKETS:
        if lo <= turn <= hi:
            return name
    return BUCKETS[-1][0]


def summarize(name: str, turns: list[int]) -> tuple[str, dict | None]:
    """(markdown 行, 分档计数)。空样本给一行占位，分布给 `None`。"""
    if not turns:
        return f"| {name} | — | — | — | — |", None
    turns.sort()
    mean = statistics.mean(turns)
    med = statistics.median(turns)
    q1 = turns[len(turns) // 4]
    q3 = turns[len(turns) * 3 // 4]
    dist = {b[0]: sum(1 for t in turns if _bucket(t) == b[0]) for b in BUCKETS}
    line = (f"| {name} | {mean:.2f} | {med:.1f} | {q1}~{q3} | "
            f"`{len(turns):,}` |")
    return line, dist


def report(title: str, reach: list[int],
           hora: dict[str, list[int]]) -> None:
    """打印一张巡目表 + 一张分布表。"""
    all_hora = hora["立直"] + hora["副露"] + hora["门清"]
    print(f"\n## {title}\n")
    print(f"立直宣言 {len(reach):,} 次，和牌 {len(all_hora):,} 次")
    print("\n### 巡目（该家本局第几次摸牌）\n")
    print("| 口径 | 均值 | 中位 | 四分位 | 样本 |")
    print("|---|---|---|---|---|")
    rows = [("立直宣言", reach), ("和牌（全部）", all_hora),
            ("和牌·立直", hora["立直"]), ("和牌·副露", hora["副露"]),
            ("和牌·门清", hora["门清"])]
    dists = {}
    for name, turns in rows:
        line, d = summarize(name, list(turns))
        print(line)
        if d:
            dists[name] = d

    heads = [b[0] for b in BUCKETS]
    print("\n### 分布（占各自样本的百分比）\n")
    print("| 口径 | " + " | ".join(heads) + " |")
    print("|---" * (len(heads) + 1) + "|")
    for name, turns in rows:
        d = dists.get(name)
        if not turns or d is None:
            continue
        n_ = len(turns)
        print(f"| {name} | " + " | ".join(f"{d[b] / n_:.1%}" for b in heads) + " |")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    argv = sys.argv[1:]

    def _num(flag: str, default: int = 0) -> int:
        if flag in argv:
            return int(argv[argv.index(flag) + 1])
        return default

    bot_n = _num("--bot")
    n = _num("--n")
    workers = min(12, os.cpu_count() or 1)

    if bot_n:
        from seeds import random_seeds

        seed_list, base, step = random_seeds(bot_n)
        print(f"bot 自对局 {bot_n} 半庄（四席都是 `all`），"
              f"随机种子 {base}+{step}k，{workers} 个进程……", flush=True)
        reach: list[int] = []
        hora: dict[str, list[int]] = {"立直": [], "副露": [], "门清": []}
        bad = 0
        with ProcessPoolExecutor(max_workers=workers) as ex:
            for i, (_seed, rt, hd, b) in enumerate(
                    ex.map(bot_work, seed_list, chunksize=2), 1):
                reach.extend(rt)
                for k, v in hd.items():
                    hora[k].extend(v)
                bad += b
                if i % 100 == 0:
                    print(f"  {i}/{bot_n}", flush=True)
        if bad:
            print(f"出错 {bad} 次")
        report(f"bot 自对抗（{bot_n} 半庄）", reach, hora)
        return 0

    files = sorted(CORPUS.glob("*.mjlog"))
    if n and n < len(files):
        step_pick = len(files) / n
        files = [files[int(i * step_pick)] for i in range(n)]
    print(f"{len(files)} 份，{workers} 个进程……", flush=True)

    reach = []
    hora = {"立直": [], "副露": [], "门清": []}
    bad_list: list[str] = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for rt, hd, err in ex.map(scan, [str(p) for p in files], chunksize=8):
            reach.extend(rt)
            for k, v in hd.items():
                hora[k].extend(v)
            if err:
                bad_list.append(err)
    if bad_list:
        print(f"解析失败 {len(bad_list)} 份（{bad_list[0]}）")
    report(f"人类语料（{len(files)} 份）", reach, hora)

    if not reach:
        print("\n一个立直都没统计到——判据有问题")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
