#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""副露之后到底有没有和成？按「第一次鸣牌时的向听」分层看。

## 为什么有这一个

2026-12-11 的对位发现（`测试日志.md`（已删） 同日 08:10 那条）：

    副露局占 35.4%（人类 36.1%，一样）
    副露和 6.92%/座·局（人类 10.29%）
    → 副露局的和成率 bot 19.5% / 人类 28.5%

**鸣了同样多次，和成的少三分之一。** 而副露和的平均打点是对的
（4,105 vs 4,202），所以不是「鸣了亏番」，是「鸣了没和上」。

这个探针把副露局按**第一次鸣牌时的向听**切开，看每档的和成率。
如果 bot 在 3~4 向听的和成率极低、而那几档又占大头，那问题是「不该在那儿鸣」；
如果各档都低，那是「鸣完之后不会打」。

## 口径（人类和 bot 完全同一套代码）

- 手牌从 `start_kyoku.tehais` 起，`tsumo` 加一张、`dahai` / 副露的 `consumed`
  各减，向听走 `shanten(hand, 4 − n_melds)`——和 `probe_meld_improve.py` /
  `fit_meld.py` 同口径。
- 「第一次鸣牌时的向听」= 这个座位**本局第一口**吃/碰/明杠之前的向听。
  用第一口而不是每一口，是因为它代表「这局是从多远开始副露的」。
- 分母是**该座位有副露的局数**；分子是其中「该座位自己 `hora`」的局数。
  放铳和流局各占剩余。
- **暗杠 / 加杠不算副露**（手牌不亮、番数照算），和 `probe_hora_value.py` 一致。

    python tools/check/probe_meld_outcome.py            # 人类全量
    python tools/check/probe_meld_outcome.py 2000       # 人类前 2000 份
    python tools/check/probe_meld_outcome.py --bot 400   # bot 400 场（四席都算）
"""
from __future__ import annotations

import concurrent.futures as cf
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
for _sub in ("corpus", "game", "tune", "check"):
    sys.path.insert(0, str(ROOT / "tools" / _sub))

from mjbot.shape import shanten                          # noqa: E402
from mjbot.tiles import counts_of, to_id                 # noqa: E402
from mjlog2mjai import parse                             # noqa: E402

#: 六种结局的口径和 `simple.py` 共用 `tools/game/outcome.py`。
#: 2026-12-11 之前这里自己写了一份四类（win / deal / other / draw），
#: `other` 里其实混着「被自摸」和「横移动」——现在拆开，名字也不再自己起。
from outcome import (DEAL_IN, DRAW, PASS, RON_WIN, TSUMO_LOSS,  # noqa: E402
                     TSUMO_WIN, is_tsumo)

CORPUS = ROOT / "牌谱" / "human_new"
MELD_KINDS = frozenset(("chi", "pon", "daiminkan"))
CONSUME = {"pon": 2, "chi": 2, "daiminkan": 3}


def waits(hand, need: int, seen) -> tuple[int, int, int]:
    """听牌的**待牌种类数**、**剩余枚数**、其中**容易被打出来**的张数。

    `hand` 是这一家的手牌 Counter（13 − 3n 张），`need` 是 `4 − n_melds`。
    对 34 种牌逐张试加，`shanten(hand+t, need) == -1` 就是待牌。

    剩余枚数 = `4 − 自己手里 − 已经露在外面的`（牌河 + 四家的副露 + 宝牌指示牌）。
    暗杠的四张在 `seen` 里没有——**会高估**那么一点点，但它只在最后那一栏当
    相对比较用，方向不受影响。

    第三个数是「幺九 + 字牌」的张数：这些是**别人最容易打出来**的牌。
    待牌总张数一样而这一项不一样，就是「听的方向不同」——听中张的牌别人会扣着，
    听幺九字牌的别人随手就打了。这是「待牌看起来一样宽，却和不成」的最后一个解释。
    """
    kinds = tiles = easy = 0
    _sh = shanten
    for t in range(34):
        left = 4 - hand[t] - seen[t]
        if left <= 0:
            continue
        hand[t] += 1
        if _sh(hand, need) == -1:
            kinds += 1
            tiles += left
            rank = t % 9
            if t >= 27 or rank == 0 or rank == 8:
                easy += left
        hand[t] -= 1
    return kinds, tiles, easy


def tally(events, only_seat: int | None = None) -> Counter:
    """返回 `{(第一次鸣牌向听, 结局): 局数}`，结局是 `tools/game/outcome.py`
    的六类：自摸 / 荣和 / 放铳 / 被自摸 / 横移动 / 流局。

    **「被自摸」「横移动」和「流局」必须分开。** 一局以别人和牌结束时，那个既没
    和也没放铳的座位不是流局——它只是没参与。混在一起会把「别人老是和牌」读成
    「流局多」，两者的处置完全不同（前者是自己没进攻，后者是牌山没打完）。
    2026-12-11 就是在这里混的，副露局的流局率因此虚高 30 个点。

    `draw` 另外拆成 `draw_tenpai` / `draw_noten`：真流局时这个座位听没听牌。
    那一栏才是回答「副露之后和不成，是打不到听牌，还是听牌了没人和」的关键。
    """
    out: Counter = Counter()
    hands: list = [None] * 4
    n_melds = [0] * 4
    first: list = [None] * 4          # 本局第一口鸣牌之前的向听
    done: list = [False] * 4          # 本局该座位已经有结局了吗
    _pending = DRAW                   # 上一局没结账的座位该记成哪两类之一
    seen: Counter = Counter()         # 已经露在外面的牌（牌河 + 副露 + 宝牌指示）
    turn = [0] * 4                    # 各家自己的巡目
    tp_turn: list = [None] * 4        # 第一次听牌的巡目（只在副露之后才开始追）

    def close(seat: int, how: str, tenpai: bool | None = None) -> None:
        if first[seat] is None or done[seat]:
            return
        if only_seat is not None and seat != only_seat:
            return
        done[seat] = True
        #: 只保留 1~5，6 向听以上样本太薄且和「没成型」没区别
        sh = min(first[seat], 5)
        out[(sh, how)] += 1
        if how == DRAW and tenpai is not None:
            out[(sh, "draw_tenpai" if tenpai else "draw_noten")] += 1

    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            #: **先补上一局的尾巴。** 一局结束时，没和也没放铳的座位不会被任何
            #: 事件兜底——天凤的 mjlog 没有显式的「局结束」标签。该记成什么由
            #: `_pending` 决定，那是上一局 `hora` / `ryukyoku` 时定下的。
            for s in range(4):
                close(s, _pending)
            _pending = DRAW
            seen.clear()
            _dm = ev.get("dora_marker")
            if _dm:
                seen[to_id(_dm)] += 1
            th = ev.get("tehais") or []
            hands = ([counts_of([to_id(x) for x in h]) for h in th]
                     if len(th) == 4 and all(h for h in th) else [None] * 4)
            n_melds = [0] * 4
            first = [None] * 4
            done = [False] * 4
            turn = [0] * 4
            tp_turn = [None] * 4
            continue
        if hands[0] is None:
            continue
        if t == "tsumo":
            a = int(ev["actor"])
            hands[a][to_id(ev["pai"])] += 1
            turn[a] += 1
        elif t in MELD_KINDS:
            a = int(ev["actor"])
            if n_melds[a] >= 4:
                continue
            if first[a] is None:
                first[a] = shanten(hands[a], 4 - n_melds[a])
            for x in (ev.get("consumed") or []):
                hands[a][to_id(x)] -= 1
                seen[to_id(x)] += 1
            #: 被吃/碰/杠的那张来自别人的牌河，也算「露在外面」
            if ev.get("pai"):
                seen[to_id(ev["pai"])] += 1
            n_melds[a] += 1
        elif t == "dahai":
            seen[to_id(ev["pai"])] += 1
            a = int(ev["actor"])
            hands[a][to_id(ev["pai"])] -= 1
            #: **第一次听到牌的巡目**（只在本局已经副露过之后才开始追）。
            #: 一手一手算 `shanten` 是本探针最贵的一笔，但只在 `first is not None`
            #: 且还没听到时才算——副露局平均 6 手，人类全量约 120 万次。
            if first[a] is not None and tp_turn[a] is None and \
                    0 <= n_melds[a] <= 4:
                if shanten(hands[a], 4 - n_melds[a]) == 0:
                    tp_turn[a] = turn[a]
        elif t == "hora":
            a = int(ev["actor"])
            #: 自摸判定走 `outcome.is_tsumo`——**别在这里写 `ev.get("tsumo")`**。
            #: 人类语料的 `hora` 没有 `tsumo` 字段，只写字段判据的话这一侧的自摸
            #: 会全部变成荣和（2026-12-11 就漏过一次，显示 0.0%）。
            tsumo = is_tsumo(ev)
            close(a, TSUMO_WIN if tsumo else RON_WIN)
            #: 荣和的放铳者记 `DEAL_IN`；自摸（`target == actor`）没有放铳者。
            tg = ev.get("target")
            if not tsumo and tg is not None and int(tg) != a:
                close(int(tg), DEAL_IN)
            #: 剩下没结账的：别人自摸 → 被自摸；别人荣和 → 横移动。
            _pending = TSUMO_LOSS if tsumo else PASS
        elif t == "ryukyoku":
            _pending = DRAW
            for s in range(4):
                if first[s] is None or done[s]:
                    continue
                if hands[s] is None or not 0 <= n_melds[s] <= 4:
                    close(s, "draw", None)
                    continue
                need = 4 - n_melds[s]
                tp = shanten(hands[s], need) == 0
                close(s, "draw", tp)
                if tp:
                    _k, _c, _e = waits(hands[s], need, seen)
                    out[(min(first[s], 5), "draw_kinds")] += _k
                    out[(min(first[s], 5), "draw_tiles")] += _c
                    out[(min(first[s], 5), "draw_easy")] += _e
                    #: 流局听牌的局里，他是第几巡听到的（`tp_turn` 没见过就是
                    #: 一听到就流局了，记 0 会污染均值，所以只累加非空）
                    if tp_turn[s] is not None:
                        out[(min(first[s], 5), "draw_tpturn")] += tp_turn[s]
                        out[(min(first[s], 5), "draw_tpturn_n")] += 1
        elif t == "end_kyoku":
            for s in range(4):
                close(s, _pending)
    return out


def scan_human(path_str: str) -> Counter:
    try:
        events, _warns = parse(Path(path_str).read_bytes())
    except Exception:                                     # noqa: BLE001
        return Counter()
    return tally(events)


def _bot_cfg():
    from duel import _cfg
    return _cfg("all")


def scan_bot(seed: int) -> Counter:
    from run_env import play_lineup

    cfg = _bot_cfg()
    #: `keep_log=True` 才把全量 mjai 事件带回来（字段名是 `mjai_log`，不是
    #: `events`——`events` 那是 `play_game` 那边的）。日志在本进程里用完就丢，
    #: 只有计数回传，所以 400 场也不会把内存撑爆。
    r = play_lineup(seed, {s: cfg for s in range(4)}, keep_log=True)
    return tally(r["mjai_log"])


def scan_vs_simple(seed: int) -> Counter:
    """bot 坐 0 号位、另外三家是 `SimpleAgent`，只数 0 号位。

    **这是为了把「生态差」和「bot 自己的毛病」分开。** 自对抗里四席同配置、
    互相防守水平一致；人类桌上四家强弱参差、有人会点炮。如果 0 号位在
    SimpleAgent（不防守）桌边的副露局和成率明显高于自对抗，那自对抗里那个
    18% 就有一部分是口径造成的，不是 bot 的缺陷。
    """
    import run_env

    r = run_env.play_one(seed)
    return tally(r["events"], only_seat=0)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    args = sys.argv[1:]
    bot = False
    vs_simple = False
    if "--bot" in args:
        bot = True
        args.remove("--bot")
    if "--vs-simple" in args:
        vs_simple = True
        args.remove("--vs-simple")
    n = int(args[0]) if args else (400 if (bot or vs_simple) else 0)
    workers = min(12, os.cpu_count() or 1)

    if bot or vs_simple:
        from seeds import seeds as _seeds
        seeds_ = list(_seeds(n))
        fn = scan_vs_simple if vs_simple else scan_bot
        with cf.ProcessPoolExecutor(max_workers=workers) as ex:
            parts = list(ex.map(fn, seeds_, chunksize=2))
        src = (f"bot {n} 场 vs 3 SimpleAgent（只数 0 号位，种子 9700+37k）"
               if vs_simple
               else f"bot {n} 场（四席同配置 `all`，种子 9700+37k）")
    else:
        files = sorted(CORPUS.glob("*.mjlog"))
        if n:
            files = files[:n]
        if not files:
            print(f"语料为空：{CORPUS}")
            return 1
        with cf.ProcessPoolExecutor(max_workers=workers) as ex:
            parts = list(ex.map(scan_human, [str(p) for p in files], chunksize=16))
        src = f"人类 {len(files):,} 份牌谱"

    agg: Counter = Counter()
    for p in parts:
        agg.update(p)

    shs = [1, 2, 3, 4, 5]
    print(f"\n{src}\n")
    print("## 副露局的结果分布，按「第一次鸣牌时的向听」分层\n")
    print("分母 = 该座位**有副露**的局数。四种结局互斥（由 `tools/game/outcome.py`\n"
          "的六类合并而来）：\n")
    print("- `和成` = 该座位自己 `hora`（自摸 + 荣和）")
    print("- `放铳` = 别人和牌且点炮的是他")
    print("- `旁观` = 别人和牌、他既没和也没放铳（**不是流局**；被自摸 + 横移动）")
    print("- `流局` = 这一局真的流了")
    print()
    print("最后一列是**真流局时他的听牌率**——「和不成」出在打不到听牌还是"
          "听牌了没人和，就看这一栏。后面两列是那些听牌局的**待牌宽度**。\n")
    print("| 第一口鸣牌向听 | 副露局数 | 和成率 | 放铳率 | 旁观率 | 流局率 "
          "| 流局听牌率 | 待牌种类 | 待牌剩余 | 易出张数 | 听牌巡目 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    tot = [0, 0, 0, 0]
    tot_tp = tot_draw = tot_kind = tot_tile = tot_easy = tot_tt = tot_tn = 0
    tot_wt = tot_ot = 0               # 和成里的自摸、旁观里的被自摸
    for sh in shs:
        w = agg.get((sh, TSUMO_WIN), 0) + agg.get((sh, RON_WIN), 0)
        d = agg.get((sh, DEAL_IN), 0)
        o = agg.get((sh, TSUMO_LOSS), 0) + agg.get((sh, PASS), 0)
        x = agg.get((sh, DRAW), 0)
        s_ = w + d + o + x
        if not s_:
            continue
        tp = agg.get((sh, "draw_tenpai"), 0)
        kd = agg.get((sh, "draw_kinds"), 0)
        tl = agg.get((sh, "draw_tiles"), 0)
        ea = agg.get((sh, "draw_easy"), 0)
        tt = agg.get((sh, "draw_tpturn"), 0)
        tn = agg.get((sh, "draw_tpturn_n"), 0)
        tot = [a + b for a, b in zip(tot, (w, d, o, x))]
        tot_wt += agg.get((sh, TSUMO_WIN), 0)
        tot_ot += agg.get((sh, TSUMO_LOSS), 0)
        tot_tp += tp
        tot_draw += x
        tot_kind += kd
        tot_tile += tl
        tot_easy += ea
        tot_tt += tt
        tot_tn += tn
        tp_s = f"{tp / x:.1%}" if x else "—"
        kind_s = f"{kd / tp:.2f}" if tp else "—"
        tile_s = f"{tl / tp:.1f}" if tp else "—"
        easy_s = f"{ea / tp:.1f}" if tp else "—"
        tt_s = f"{tt / tn:.1f}" if tn else "—"
        print(f"| {sh} | {s_:,} | **{w / s_:.1%}** | {d / s_:.1%} | "
              f"{o / s_:.1%} | {x / s_:.1%} | {tp_s} | {kind_s} | {tile_s} "
              f"| {easy_s} | {tt_s} |")
    if sum(tot):
        n_ = sum(tot)
        tp_all = f"{tot_tp / tot_draw:.1%}" if tot_draw else "—"
        k_all = f"{tot_kind / tot_tp:.2f}" if tot_tp else "—"
        t_all = f"{tot_tile / tot_tp:.1f}" if tot_tp else "—"
        e_all = f"{tot_easy / tot_tp:.1f}" if tot_tp else "—"
        tt_all = f"{tot_tt / tot_tn:.1f}" if tot_tn else "—"
        print(f"| **合计** | {n_:,} | **{tot[0] / n_:.1%}** | {tot[1] / n_:.1%} | "
              f"{tot[2] / n_:.1%} | {tot[3] / n_:.1%} | {tp_all} | {k_all} "
              f"| {t_all} | {e_all} | {tt_all} |")
    #: 主表把「和成」和「旁观」合并成四类是为了不让表宽到读不下；这两行把
    #: 合起来的那一格拆回去。**副露局的自摸占比普遍高于荣和**——副露之后
    #: 别人更愿意扣着牌打，荣和的机会比自摸掉得快，这是四类表看不出来的。
    if tot[0]:
        print(f"\n- 和成 {tot[0]:,} 局：自摸 {tot_wt / tot[0]:.1%} / "
              f"荣和 {1 - tot_wt / tot[0]:.1%}")
    if tot[2]:
        print(f"- 旁观 {tot[2]:,} 局：被自摸 {tot_ot / tot[2]:.1%} / "
              f"横移动 {1 - tot_ot / tot[2]:.1%}")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
