#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""六类结局固定住（`tools/game/outcome.py`）。

这个模块存在的理由就是「同一件事只有一个算法」，所以测试重点是**边界**：
自摸的两种写法、双响、缺结束事件的局、六类是否真的互斥且穷尽。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

from outcome import (DEAL_IN, DRAW, KINDS, LABELS, PASS, RON_WIN,  # noqa: E402
                     TSUMO_LOSS, TSUMO_WIN, count_endings, is_tsumo,
                     seat_endings)

fail = 0
ok = 0


def check(name: str, got, want) -> None:
    global fail, ok
    if got == want:
        ok += 1
        print(f"  ok  {name}")
    else:
        fail += 1
        print(f"  FAIL {name}\n    期望 {want!r}\n    得到 {got!r}")


#: 最小的一局：`start_kyoku` 之后直接接结束事件。`seat_endings` 只认这三类
#: 事件的组合，其余（`tsumo` / `dahai` / 副露）对结局没有影响，这里省掉。
def _kyoku(*tail: dict) -> list[dict]:
    return [{"type": "start_kyoku", "bakaze": "E", "kyoku": 1},
            *tail,
            {"type": "end_kyoku"}]


def test_self_draw() -> None:
    """自摸：自己 `TSUMO_WIN`，另外三家全是 `TSUMO_LOSS`。"""
    ev = _kyoku({"type": "hora", "actor": 1, "target": 1, "tsumo": True,
                 "deltas": [2000, -1000, -1000, -1000]})
    got = seat_endings(ev)[0]
    check("自摸者", got[1], TSUMO_WIN)
    check("其余三家一律被自摸", [got[0], got[2], got[3]],
          [TSUMO_LOSS] * 3)
    check("自摸没有放铳者", DEAL_IN in got.values(), False)


def test_ron() -> None:
    """荣和：和牌者 + 一个放铳者 + 两家横移动。"""
    ev = _kyoku({"type": "hora", "actor": 2, "target": 0, "tsumo": False,
                 "deltas": [1000, -4000, 4000, -1000]})
    got = seat_endings(ev)[0]
    check("荣和者", got[2], RON_WIN)
    check("放铳者", got[0], DEAL_IN)
    check("旁观两家是横移动", [got[1], got[3]], [PASS, PASS])
    check("荣和不是自摸", got[2] == TSUMO_WIN, False)


def test_human_hora_without_tsumo_flag() -> None:
    """**人类语料的写法：没有 `tsumo` 字段，靠 `target == actor` 认自摸。**

    天凤 mjlog 转出来就是这样。这一条要是挂了，人类侧的「被自摸」会整格归零，
    六类变成一个看着合理、其实是错的分母——2026-12-11 踩过一次同类的坑。
    """
    ev = _kyoku({"type": "hora", "actor": 3, "target": 3,
                 "deltas": [-1000, -1000, -1000, 3000]})
    got = seat_endings(ev)[0]
    check("没有 tsumo 字段也能认出自摸", got[3], TSUMO_WIN)
    check("其余三家被自摸（不是横移动）", [got[0], got[1], got[2]],
          [TSUMO_LOSS] * 3)


def test_draw() -> None:
    """流局：四家都是 `DRAW`。"""
    ev = _kyoku({"type": "ryukyoku", "deltas": [0, 0, 0, 0]})
    got = seat_endings(ev)[0]
    check("流局四家一致", [got[s] for s in range(4)], [DRAW] * 4)


def test_unfinished_kyoku() -> None:
    """缺结束事件的局（日志截断）也要四家齐全，不能留 `None`。"""
    got = seat_endings([{"type": "start_kyoku"}])[0]
    check("截断的局兜底成流局", [got[s] for s in range(4)], [DRAW] * 4)


def test_before_start_kyoku_ignored() -> None:
    """`start_kyoku` 之前的事件不属于任何一局，不能凭空造一局出来。"""
    check("没有 start_kyoku 就没有局",
          seat_endings([{"type": "hora", "actor": 0, "target": 0}]), [])
    check("空事件流", seat_endings([]), [])


def test_double_ron() -> None:
    """双响：两家都该是 `RON_WIN`，不能只剩第一响那一家。

    第一响时第二家还只是「横移动」，第二响事件到达后必须能改回 `RON_WIN`。
    这个引擎和天凤都是头跳、实际不会出现，但口径得对——否则一旦换了引擎，
    这个 bug 会以「和了率偏低」的样子出现，很难查。
    """
    ev = _kyoku(
        {"type": "hora", "actor": 1, "target": 0, "tsumo": False,
         "deltas": [0, 0, 0, 0]},
        {"type": "hora", "actor": 2, "target": 3, "tsumo": False,
         "deltas": [0, 0, 0, 0]},
    )
    got = seat_endings(ev)[0]
    check("第一响荣和", got[1], RON_WIN)
    check("第二响荣和（原本只是横移动）", got[2], RON_WIN)
    check("两个放铳者", [got[0], got[3]], [DEAL_IN, DEAL_IN])


def test_six_kinds_exhaustive() -> None:
    """六类互斥且穷尽：任何事件流里，每局四家的结局都必须落在六类里。"""
    ev = []
    #: 一局自摸 + 一局荣和 + 一局流局，正好能凑齐六类各至少一次。
    ev += _kyoku({"type": "hora", "actor": 0, "target": 0,
                  "deltas": [0, 0, 0, 0]})
    ev += _kyoku({"type": "hora", "actor": 1, "target": 2, "tsumo": False,
                  "deltas": [0, 0, 0, 0]})
    ev += _kyoku({"type": "ryukyoku", "deltas": [0, 0, 0, 0]})
    ends = seat_endings(ev)
    check("局数", len(ends), 3)
    allk = [k for cur in ends for k in cur.values()]
    check("每局四家齐全", len(allk), 12)
    check("都落在六类里", sorted(set(allk)), sorted(KINDS))
    check("六类合计 = 局数 × 4", count_endings(ev).total(), 12)


def test_count_by_seat() -> None:
    """`count_endings(seat=…)` 只数那一家。"""
    ev = _kyoku({"type": "hora", "actor": 0, "target": 0,
                 "deltas": [3000, -1000, -1000, -1000]})
    ev += _kyoku({"type": "hora", "actor": 0, "target": 2, "tsumo": False,
                  "deltas": [-1000, 1000, -1000, 1000]})
    c0 = count_endings(ev, seat=0)
    check("0 号位自摸一次", c0[TSUMO_WIN], 1)
    check("0 号位荣和一次", c0[RON_WIN], 1)
    check("0 号位合计 = 局数", c0.total(), 2)
    c2 = count_endings(ev, seat=2)
    check("2 号位被自摸一次", c2[TSUMO_LOSS], 1)
    check("2 号位放铳一次", c2[DEAL_IN], 1)


def test_is_tsumo() -> None:
    """`is_tsumo` 是唯一实现：别的脚本调它，不能各写一份判据。"""
    check("引擎写法（带 tsumo 字段）",
          is_tsumo({"actor": 1, "target": 1, "tsumo": True}), True)
    check("人类写法（没有 tsumo 字段）",
          is_tsumo({"actor": 1, "target": 1}), True)
    check("荣和", is_tsumo({"actor": 1, "target": 2, "tsumo": False}), False)
    check("荣和（没有 tsumo 字段）",
          is_tsumo({"actor": 1, "target": 2}), False)
    check("只有 actor，当荣和",
          is_tsumo({"actor": 1}), False)


def test_labels_cover_kinds() -> None:
    """六个常量各有中文标签，别漏一个（表头和打印都靠它）。"""
    check("标签覆盖六类", sorted(LABELS), sorted(KINDS))


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    print("六类结局（tools/game/outcome.py）：")
    for fn in (test_self_draw, test_ron, test_human_hora_without_tsumo_flag,
               test_draw, test_unfinished_kyoku, test_before_start_kyoku_ignored,
               test_double_ron, test_six_kinds_exhaustive, test_count_by_seat,
               test_is_tsumo, test_labels_cover_kinds):
        print(f"\n{fn.__name__}：{fn.__doc__.splitlines()[0]}")
        fn()
    print(f"\n合计：{ok} 项通过，{fail} 项失败")
    return 0 if fail == 0 else 1


def test_all() -> int:
    return main()


if __name__ == "__main__":
    sys.exit(main())
