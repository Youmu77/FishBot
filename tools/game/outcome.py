#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一局对一个座位的**六种结局**，全项目唯一一套口径。

    自摸    `tsumo_win`   该座位自己自摸和牌
    荣和    `ron_win`     该座位自己荣和
    放铳    `deal_in`     别人荣和，点炮的是他
    被自摸  `tsumo_loss`  别人自摸，他付点
    横移动  `pass`        别人荣和，他既没和也没放铳
    流局    `draw`        这一局真的流了（牌山摸完 / 九种九牌 / 四风连打 …）

六类**互斥且穷尽**：一局必然以「某人和牌」或「流局」收尾，和牌的四家分工又
只有这四种。所以任何座位的「局数」都等于六类之和——这是这条口径的自检点。

## 为什么单列一份

2026-12-11 出过一次口径事故：`probe_meld_outcome.py` 把「别人和牌、他既没和
也没放铳」算进了流局，副露局的流局率因此虚高到 44~74%（真值 10~16%），
「副露之后和不成」的结论差一点建在一个错的分母上。

根子是 **`pass` 这一类没有任何事件显式认领**：它只会从「别人和牌」这件事里
推出来。于是每个统计脚本都得自己补一次尾巴，补法一漂移就错——`baseline.py`
当初就是按事件数数 `ryukyoku`，副露局那套按「上一局是不是和牌结束」补，
两份数长得像但含义不同。

把六类固化成常量加一个函数，比在四处各写一遍 `if t == "hora"` 可靠。

## 口径细节

- **按局记一次，不按事件记。** 万一同局双响（mjai 允许 double ron），一个座位
  仍然只有一种结局，取那局的第一条和牌事件。
- **自摸时 `hora.target == actor`**，不是 `None`。按 `target is None` 判会永远判错。
- `pass` / `tsumo_loss` 是**在同一件事里**认出来的（别人和牌那一刻，没结账的
  座位就该是这两种之一），不依赖「上一局是什么结束的」这种跨局状态。
"""
from __future__ import annotations

import collections

TSUMO_WIN = "tsumo_win"
RON_WIN = "ron_win"
DEAL_IN = "deal_in"
TSUMO_LOSS = "tsumo_loss"
PASS = "pass"
DRAW = "draw"

#: 打印顺序故意按「我参与 → 别人参与 → 没人」排，读起来是从自己往外看。
KINDS = (TSUMO_WIN, RON_WIN, DEAL_IN, TSUMO_LOSS, PASS, DRAW)

LABELS = {
    TSUMO_WIN: "自摸",
    RON_WIN: "荣和",
    DEAL_IN: "放铳",
    TSUMO_LOSS: "被自摸",
    PASS: "横移动",
    DRAW: "流局",
}

#: 被和牌波及、还没定案的那两类。同局第二响和牌到来时，它们可以被改成真结局。
_TENTATIVE = (TSUMO_LOSS, PASS)


def is_tsumo(ev) -> bool:
    """这条 `hora` 事件是不是自摸。**两种写法都认。**

    - 引擎的 `mjai_log`：`tsumo: true` 且 `target == actor`；
    - 天凤语料转出来的 `hora`：**没有 `tsumo` 字段**，只有 `target == actor`
      （`mjlog2mjai._agari` 里 `fromWho` 缺省成 `who`）。

    只认字段的话，人类侧每一局和牌都会被判成荣和——「被自摸」整格归零、
    「横移动」虚高，六类变成一个看着合理其实是错的分母。

    **这个判断只能有一处实现。** `seat_endings` 和 `probe_meld_outcome.tally`
    都调它。2026-12-11 第一次修的时候只改了前者、后者没改，人类侧自摸率
    直接显示 **0.0%**——数字干净得像真的，错得很安静。
    """
    if ev.get("tsumo") is True:
        return True
    actor, target = ev.get("actor"), ev.get("target")
    return (target is not None and actor is not None
            and int(target) == int(actor))


def seat_endings(events):
    """每局四个座位的结局，`[{0: 自摸, 1: 横移动, …}, …]`，按对局顺序。

    `events` 是 mjai 事件序列。`play_one` 返回的 `events` 和 `play_lineup` 的
    `mjai_log` 格式一样，两边都能直接用。

    **返回的每一局都四个座位齐全**：没见到结束事件的局（日志截断）会把剩下的
    座位填成流局。完整对局里这部分恒为 0。
    """
    out: list[dict[int, str | None]] = []
    cur: dict[int, str | None] | None = None

    for ev in events:
        t = ev.get("type")

        if t == "start_kyoku":
            cur = {s: None for s in range(4)}
            out.append(cur)
            continue
        if cur is None:
            continue

        if t == "hora":
            actor = int(ev.get("actor", -1))
            if not 0 <= actor <= 3:
                continue
            target = ev.get("target")
            #: 自摸的判定走 `is_tsumo`，两种写法都在那里认（别在这里另写一份）。
            tsumo = is_tsumo(ev)
            #: 防御：`target` 缺失时当自己（自摸）。
            tg = actor if target is None else int(target)

            #: 和牌者在第一响里可能被填成 `pass`（当时还不知道他要和），
            #: 所以「还没定案」的格子允许改写，已经定成真结局的不许。
            if cur[actor] is None or cur[actor] in _TENTATIVE:
                cur[actor] = TSUMO_WIN if tsumo else RON_WIN
            if not tsumo and 0 <= tg <= 3 and tg != actor:
                if cur[tg] is None or cur[tg] in _TENTATIVE:
                    cur[tg] = DEAL_IN
            #: 剩下没结账的：别人自摸就是被自摸，别人荣和就是横移动。
            fallback = TSUMO_LOSS if tsumo else PASS
            for s in range(4):
                if cur[s] is None:
                    cur[s] = fallback

        elif t == "ryukyoku":
            for s in range(4):
                if cur[s] is None:
                    cur[s] = DRAW

    for cur_ in out:
        for s in range(4):
            if cur_[s] is None:
                cur_[s] = DRAW
    return out


def count_endings(events, seat: int | None = None) -> collections.Counter:
    """六类结局的计数，`seat=None` 时四席全算，否则只数那一家。"""
    c: collections.Counter = collections.Counter()
    for cur in seat_endings(events):
        if seat is None:
            c.update(cur.values())
        else:
            c[cur[seat]] += 1
    return c
