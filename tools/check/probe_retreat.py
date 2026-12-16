#!/usr/bin/env python3
"""人类牌谱里「退向听」有多少。

    python tools/check/probe_retreat.py             # 全量 4011 份
    python tools/check/probe_retreat.py 200 -w 8    # 先跑 200 份看进度

## 要回答什么

「打个退向听的牌」在人类牌谱里到底有多常见，以及**退向听是大致哪些牌在退**：
是 2 向听 3 向听那种「反正也来不及了、先跑为敬」，还是听牌/一向听上的真取舍。

## 口径

每一个 `dahai` 事件算一个决策点：

    before = 摸牌前那 13 张（14 张手牌扣掉刚摸的）的 shanten
    after  = 打出那张之后的 13 张的 shanten
    after > before  →  退向听

`shanten` 的输入张数必须跟着副露走：`need = 4 - 副露组数`，手牌是
`3*need+1`（打完）/ `3*need+2`（摸牌后）。张数对不上的直接丢——那是重放
状态和牌谱对不上了，算出来的向听数是假的。

## 排除了哪些决策，为什么

| 排除 | 为什么 |
|---|---|
| `drawn is None` | 没有「摸牌前」这个状态。主要是吃碰之后的手切，也有杠后手切 |
| 立直之后 | 立直后只能摸切，向听锁死，没有选择。**这条影响很大**：那批点全是不退的，留着会把比例稀释 |
| 手牌张数对不上 | 重放错位（含暗杠/加杠的手牌比 `3*need+2` 少一张）。硬算出来的向听偏大 |
| 打出的牌不在手里 | 牌谱和重放不一致，除非前面的状态已经错了 |

**副露之后的决策保留。** 那里也有真实的取舍（拆不拆对子、跑不跑），
而且是「人类在压力下怎么打」最想看的样本。表里能按 `before` 分开，所以
混在一起也不影响读。

**不按局去重。** 一局里先退两向听再追回来是常事，按决策点算才是「有多少手
在退」，按局算会把这条信息抹掉。

## 数据

16,713 份天凤半庄（`牌谱/human_new/`，`paths.HUMAN`），
gzip 的平铺 XML，用 `tools/corpus/mjlog2mjai.parse` 转成 mjai 事件流。
转换警告按文件计数报到最后——上万份里有个别坏的正常，得知道坏了多少。

**2026-12-12 换源**：原来是 4,011 份旧语料（`牌谱/mjlog_pf4-20_n16/`，2017-04 的
pf4-20 段位牌谱），那个目录已删。历史报告的数字来自旧语料，重跑会变，
**两份不能直接比**。
"""

from __future__ import annotations

import sys
from pathlib import Path

#: 项目根 + `tools/corpus`（`mjlog2mjai` 是个脚本，不是包里的模块）。
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "corpus"))

import concurrent.futures as cf
import os
import time
from collections import Counter

from mjbot.feat import passed_suji, suji_groups_of
from mjbot.paths import HUMAN
from mjbot.shape import shanten
from mjbot.state import GameState
from mjbot.tiles import counts_of, to_id
from mjlog2mjai import parse


# ── 分档 ────────────────────────────────────────────────────────

#: 主表的行。`5+` 单独一档：向听 5 以上的牌本来就没救，拿它当「防守」看没意义。
_BEFORE = ("0", "1", "2", "3", "4", "5+")

_TURN = (
    ("1–4 巡", lambda v: v <= 4),
    ("5–6 巡", lambda v: 5 <= v <= 6),
    ("7–8 巡", lambda v: 7 <= v <= 8),
    ("9–10 巡", lambda v: 9 <= v <= 10),
    ("11–12 巡", lambda v: 11 <= v <= 12),
    ("13 巡以后", lambda v: v >= 13),
)

#: 退几向听。`3+` 并一档——再往上都是「这手牌不要了」，不必细分。
_DELTA = ("1", "2", "3+")


def _bucket_before(x: int) -> str:
    return "5+" if x >= 5 else str(x)


def _bucket_delta(d: int) -> str:
    return "3+" if d >= 3 else str(d)


# ── 一份牌谱：转换 + 四个座位各重放一遍 ──────────────────────────

def _new_agg() -> dict:
    return {
        "name": "",
        "dahai": 0,          # 四家的 dahai 事件总数（分母的参考值）
        "used": 0,           # 进入统计的决策点
        "n_events": 0,       # 这份牌谱转出的事件数（判断是不是中途断了）
        "n_kyoku": 0,        # 打了几局
        "tail": 0,           # 打的是刚摸的那张（before 和 after 是同一组牌）
        "tail_bad": 0,       # 其中竟然算出退向听的——应当恒为 0，自检用
        "by_before": Counter(),
        "has_opt": Counter(),        # 至少有一张打完会退向听的决策点
        "retreat": Counter(),        # 实际退了的（分母是全部决策点）
        "retreat_cond": Counter(),   # 有选项且实际退了（分子）
        "safety": Counter(),         # (立直家数, 现物/筋/无筋)
        "safety_n": Counter(),       # 立直家数 -> 退向听点数
        "opt_bad": 0,                # 退了却数不出选项——枚举漏了，自检用
        "by_delta": Counter(),      # (before, delta)
        "by_turn": Counter(),
        "has_opt_turn": Counter(),
        "retreat_turn": Counter(),
        "skip": Counter(),
        "warn": 0,
        "warn_sample": [],
        "fatal": None,
    }


def _safety(st: GameState, seat: int, tile: int) -> str | None:
    """这张牌对场上**立直家**来说是什么：现物 / 筋 / 无筋。

    没人立直返回 `None`——没有要防的人，谈安全性没意义。

    口径：对**每一家**立直者都要过关才算数。
        现物  每一家的牌河里都有它（含立直后别人打出的「後物」）
        筋    不是每人现物，但每人至少「现物或筋」
        无筋  存在一家，对他来说既不现物也不筋
    """
    seats = [s for s in range(4) if s != seat and st.riichi[s]]
    if not seats:
        return None
    groups = frozenset(suji_groups_of(tile))   # 这返回 tuple，`passed_suji` 是 frozenset
    all_genbutsu = True
    all_suji = True
    for s in seats:
        safe = st.all_discards[s] | st.after_riichi[s]
        if tile in safe:
            continue                      # 这家是现物，这一家不用再判
        all_genbutsu = False
        if not (groups & passed_suji(safe)):
            all_suji = False
    if all_genbutsu:
        return "现物"
    return "筋" if all_suji else "无筋"


def _measure(st: GameState, ev: dict, seat: int, agg: dict) -> None:
    """一个打牌决策点。`st` 是**还没 apply 这条 dahai** 的状态。"""
    agg["dahai"] += 1

    if st.drawn is None:
        # 没有「摸牌前」——吃碰后的手切、杠后手切都走这里
        agg["skip"]["drawn is None"] += 1
        return
    if st.riichi[seat]:
        # 立直后只能摸切，向听锁死，没有选择
        agg["skip"]["立直后"] += 1
        return

    melds = st.melds[seat]
    need = 4 - len(melds)
    hand = st.hand
    if len(hand) != 3 * need + 2:
        # 暗杠/加杠的手牌比 3*need+2 少一张（杠的第四张不占手牌），
        # 硬算出来的向听偏大。这类占比很小，直接丢，别污染数据。
        agg["skip"]["手牌张数对不上"] += 1
        return

    tile = to_id(ev["pai"])
    if tile is None or tile not in hand or st.drawn not in hand:
        agg["skip"]["牌不在手里"] += 1
        return

    counts14 = counts_of(hand)
    bc = list(counts14)
    bc[st.drawn] -= 1
    before = shanten(bc, need)

    if tile == st.drawn:
        # 打的就是刚摸的那张：before/after 是同一组 13 张，向听必然相等。
        # 数出来只是为了证实这一点，`tail_bad` 不是 0 就说明哪里算错了。
        agg["tail"] += 1

    # **逐张枚举**：手里有几种牌就有几种打法，各自算打完的向听。
    # 「有没有退向听这个选项」问的是这里——不是人退没退，是牌允不允许退。
    # 摸切那张直接用 `before`（同一组 13 张），省一次 shanten。
    after = None
    has_opt = False
    for k in range(34):
        if counts14[k] == 0:
            continue
        if k == st.drawn:
            a = before
        else:
            c = list(counts14)
            c[k] -= 1
            a = shanten(c, need)
        if k == tile:
            after = a
        if a > before:
            has_opt = True

    b = _bucket_before(before)
    turn = st.turn
    # **场景分层。** 巡目 ≥10 或场上有别人立直，这两种时候退向听是防守，
    # 不是失误——拿它算「人会不会主动放慢」会把两种东西混在一起。
    # 自己立直的点前面已经排掉了，所以 `any(st.riichi)` 此刻等价于「有别人立直」。
    scene = "进攻" if (turn < 10 and not any(st.riichi)) else "防守"
    key = (scene, b)
    agg["used"] += 1
    agg["by_before"][key] += 1
    for label, hit in _TURN:
        if hit(turn):
            agg["by_turn"][label] += 1
            break
    if has_opt:
        agg["has_opt"][key] += 1
        for label, hit in _TURN:
            if hit(turn):
                agg["has_opt_turn"][label] += 1
                break
    if after > before:
        if tile == st.drawn:
            agg["tail_bad"] += 1
        if not has_opt:
            agg["opt_bad"] += 1
        agg["retreat"][b] += 1
        agg["retreat_cond"][key] += 1
        d = _bucket_delta(after - before)
        agg["by_delta"][(b, d)] += 1
        for label, hit in _TURN:
            if hit(turn):
                agg["retreat_turn"][label] += 1
                break
        # 副表：退的那张牌对场上立直家来说安不安全
        s = _safety(st, seat, tile)
        if s is not None:
            n_riichi = sum(1 for x in range(4) if x != seat and st.riichi[x])
            bucket = "1 家" if n_riichi == 1 else "2 家以上"
            agg["safety"][(bucket, s)] += 1
            agg["safety_n"][bucket] += 1


def work(path: str) -> dict:
    agg = _new_agg()
    agg["name"] = Path(path).name
    try:
        events, warnings = parse(Path(path).read_bytes())
    except Exception as exc:                     # noqa: BLE001
        agg["fatal"] = f"{type(exc).__name__}: {exc}"
        return agg
    agg["warn"] = len(warnings)
    agg["warn_sample"] = warnings[:2]
    agg["n_events"] = len(events)
    agg["n_kyoku"] = sum(1 for ev in events if ev.get("type") == "start_kyoku")

    # 一份牌谱当四份用：`GameState` 只维护 `me` 一个人的手牌，所以四个座位
    # 各重放一遍。天凤的 mjlog 是全景（`start_kyoku.tehais` 四家都是真牌），
    # 换 `me` 就能拿到那一家的手牌。
    for seat in range(4):
        st = GameState()
        st.me = seat
        for ev in events:
            if ev.get("type") == "dahai" and ev.get("actor") == seat:
                _measure(st, ev, seat, agg)
            try:
                st.apply(ev)
            except Exception:                    # noqa: BLE001
                # 状态已经不可信，这一份从这个座位往后都不算了
                agg["skip"]["重放异常（该座位中断）"] += 1
                break
    return agg


def _merge(dst: dict, src: dict) -> None:
    dst["dahai"] += src["dahai"]
    dst["used"] += src["used"]
    dst["tail"] += src["tail"]
    dst["tail_bad"] += src["tail_bad"]
    dst["events"].append(src["n_events"])
    dst["kyoku"].append(src["n_kyoku"])
    for k in ("by_before", "has_opt", "retreat", "retreat_cond", "safety",
              "safety_n", "by_delta", "by_turn", "has_opt_turn",
              "retreat_turn", "skip"):
        dst[k].update(src[k])
    dst["opt_bad"] += src["opt_bad"]
    dst["warn"] += src["warn"]
    dst["files_warn"] += 1 if src["warn"] else 0
    dst["files_fatal"] += 1 if src["fatal"] else 0
    if src["fatal"] and len(dst["fatal_sample"]) < 3:
        dst["fatal_sample"].append((src["name"], src["fatal"]))
    if src["warn_sample"] and len(dst["warn_sample"]) < 3:
        dst["warn_sample"].append(src["warn_sample"][0])


# ── 打印 ────────────────────────────────────────────────────────

def _pct(n: int, total: int) -> str:
    return f"{n / total:.1%}" if total else "—"


def _table_before(agg: dict) -> None:
    """两层：进攻场景（巡 <10 且没人立直）/ 防守场景（巡 ≥10 或有人立直）。

    **分母只数「有退向听选项」的点。** 上一轮拿全部决策点当分母，被「打哪张
    都不退」的点稀释了——那个数低说明的是「没得选」，不是「人不想退」。
    """
    print(f"\n**表一 · 分场景的条件比例**（决策点 {agg['used']} 个）\n")
    print("| before | 进攻 · 有选项 | 进攻 · 实际退 | 进攻 · 条件比例 "
          "| 防守 · 有选项 | 防守 · 实际退 | 防守 · 条件比例 |")
    print("|---|---|---|---|---|---|---|")
    for b in _BEFORE:
        tag = "（听牌）" if b == "0" else "（一向听）" if b == "1" else ""
        cells = []
        for scene in ("进攻", "防守"):
            o = agg["has_opt"].get((scene, b), 0)
            r = agg["retreat_cond"].get((scene, b), 0)
            cells.append(f"{o} | {r} | **{_pct(r, o)}**")
        print(f"| {b}{tag} | " + " | ".join(cells) + " |")
    for label, cond in (
        ("**合计**", lambda b: True),
        ("其中 before ≤2", lambda b: b in ("0", "1", "2")),
        ("其中 2 向听以上", lambda b: b in ("2", "3", "4", "5+")),
    ):
        cells = []
        for scene in ("进攻", "防守"):
            o = sum(agg["has_opt"].get((scene, b), 0) for b in _BEFORE if cond(b))
            r = sum(agg["retreat_cond"].get((scene, b), 0)
                    for b in _BEFORE if cond(b))
            cells.append(f"{o} | {r} | **{_pct(r, o)}**")
        print(f"| {label} | " + " | ".join(cells) + " |")
    n_at = sum(agg["by_before"].get(("进攻", b), 0) for b in _BEFORE)
    n_df = sum(agg["by_before"].get(("防守", b), 0) for b in _BEFORE)
    print(f"\n进攻场景 {n_at} 个决策点（{_pct(n_at, agg['used'])}），"
          f"防守场景 {n_df} 个（{_pct(n_df, agg['used'])}）。"
          "巡目用 `state.turn`——**自己**这一局摸过几张，不是四家总巡目。")


def _table_safety(agg: dict) -> None:
    """退向听那张牌安不安全——验证「退向听 = 防守」。"""
    total = sum(agg["safety_n"].values())
    retreat_all = sum(agg["retreat"].values())
    print(f"\n**表二 · 退向听那张牌安不安全**"
          f"（有立直家的退向听点 {total} 个）\n")
    print("| 立直家 | 退向听点 | 现物 | 筋 | 无筋 |")
    print("|---|---|---|---|---|")
    for bucket in ("1 家", "2 家以上"):
        n = agg["safety_n"].get(bucket, 0)
        if not n:
            continue
        g = agg["safety"].get((bucket, "现物"), 0)
        s = agg["safety"].get((bucket, "筋"), 0)
        w = agg["safety"].get((bucket, "无筋"), 0)
        print(f"| {bucket} | {n} | {g}（{_pct(g, n)}） | {s}（{_pct(s, n)}） "
              f"| {w}（{_pct(w, n)}） |")
    print(f"\n（另有 {retreat_all - total} 个退向听发生在没人立直时，"
          f"占 {_pct(retreat_all - total, retreat_all)}——没有要防的人，安全性无从谈起）")


def _table_delta(agg: dict) -> None:
    print("\n**附表 · 退了几向听**\n")
    print("| before | 退 1 | 退 2 | 退 3+ | 退回总数 |")
    print("|---|---|---|---|---|")
    for b in _BEFORE:
        row = [agg["by_delta"].get((b, d), 0) for d in _DELTA]
        if not any(row) and not agg["by_before"].get(b, 0):
            continue
        print(f"| {b} | {row[0]} | {row[1]} | {row[2]} | {sum(row)} |")


def _table_turn(agg: dict) -> None:
    print("\n**表三 · 按巡目**（条件口径）\n")
    print("| 巡目 | 决策点 | 有退向听选项 | 实际退了 | 条件比例 |")
    print("|---|---|---|---|---|")
    for label, _ in _TURN:
        n = agg["by_turn"].get(label, 0)
        o = agg["has_opt_turn"].get(label, 0)
        r = agg["retreat_turn"].get(label, 0)
        print(f"| {label} | {n} | {o} | {r} | **{_pct(r, o)}** |")


def _table_skip(agg: dict) -> None:
    print("\n**排除的决策点**（分母 = 四家 dahai 事件总数）\n")
    print("| 排除原因 | 数量 | 占 dahai |")
    print("|---|---|---|")
    total = agg["dahai"]
    for k, v in agg["skip"].most_common():
        print(f"| {k} | {v} | {_pct(v, total)} |")
    print(f"| **进入统计** | **{agg['used']}** | **{_pct(agg['used'], total)}** |")
    print(f"\n自检：打刚摸那张的 {agg['tail']} 个点里，退向听 {agg['tail_bad']} 个"
          f"（那是同一组 13 张，恒为 0）。")


def main() -> int:
    n, workers = _args(sys.argv[1:])
    files = sorted(HUMAN.glob("*.mjlog"))
    if n:
        files = files[:n]
    print(f"{len(files)} 份牌谱，{workers} 个进程……", flush=True)

    t0 = time.perf_counter()
    agg = {"dahai": 0, "used": 0,
           "by_before": Counter(), "has_opt": Counter(),
           "retreat": Counter(), "retreat_cond": Counter(),
           "safety": Counter(), "safety_n": Counter(), "opt_bad": 0,
           "by_delta": Counter(), "by_turn": Counter(),
           "has_opt_turn": Counter(), "retreat_turn": Counter(),
           "skip": Counter(), "warn": 0,
           "tail": 0, "tail_bad": 0, "events": [], "kyoku": [],
           "files_warn": 0, "files_fatal": 0, "fatal_sample": [],
           "warn_sample": []}
    done = 0
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for part in ex.map(work, [str(p) for p in files], chunksize=4):
            _merge(agg, part)
            done += 1
            if done % max(1, len(files) // 10) == 0:
                print(f"  {done}/{len(files)}  {time.perf_counter() - t0:.0f}s",
                      flush=True)
    dt = time.perf_counter() - t0

    print(f"\n{len(files)} 份牌谱，{dt:.1f} 秒")
    print(f"四家 dahai 事件 {agg['dahai']} 个，进入统计 {agg['used']} 个"
          f"（{_pct(agg['used'], agg['dahai'])}）")

    _table_before(agg)
    _table_safety(agg)
    _table_delta(agg)
    _table_turn(agg)
    _table_skip(agg)

    print(f"\n**牌谱健康度**\n")
    print("| 项 | 数量 | 占牌谱 |")
    print("|---|---|---|")
    print(f"| 牌谱数 | {len(files)} | — |")
    print(f"| 转换有警告 | {agg['files_warn']} | {_pct(agg['files_warn'], len(files))} |")
    print(f"| 解析异常 | {agg['files_fatal']} | {_pct(agg['files_fatal'], len(files))} |")
    print(f"| 警告条数合计 | {agg['warn']} | — |")
    ns = sorted(agg["events"])
    if ns:
        short = sum(1 for n in ns if n < 600)
        few = sum(1 for k in agg["kyoku"] if k < 4)
        print(f"| 事件数（中位 / 最小） | {ns[len(ns) // 2]} / {ns[0]} | — |")
        print(f"| 事件数 < 600（中途结束） | {short} | {_pct(short, len(files))} |")
        print(f"| 局数 < 4 | {few} | {_pct(few, len(files))} |")
    for name, msg in agg["fatal_sample"]:
        print(f"\n  异常样本：{name} — {msg}")
    for msg in agg["warn_sample"]:
        print(f"  警告样本：{msg}")
    return 0


def _args(argv: list[str]) -> tuple[int, int]:
    """份数 / 进程数。份数不给就是全部。"""
    n = 0
    workers = min(12, os.cpu_count() or 1)
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-w", "--workers") and i + 1 < len(argv):
            workers = max(1, int(argv[i + 1]))
            i += 2
            continue
        if a.isdigit():
            n = int(a)
        i += 1
    return n, workers


if __name__ == "__main__":
    sys.exit(main())
