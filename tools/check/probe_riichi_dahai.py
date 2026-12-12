# -*- coding: utf-8 -*-
"""立直后摸牌时，引擎到底允许打哪些牌。

    python tools/check/probe_riichi_dahai.py --n 60

## 为什么要问这个

2026-12-09 修 `_riichi_ok`（死听不许宣言）时，`legal` 里出现了 **4 个
`dahai 2s`**，我据此推断「引擎不是严格摸切，而是不改变和牌张」。那只是看着
像——4 个相同动作也可能只是 4 张物理牌都枚举了一遍，而其中只有摸到的那张
真能打。这条结论关系到 `_on_self_draw` 那个过滤该写成「只打摸到的」还是
「打不改变和牌张的」，所以要实测。

## 判据

对每一个「自己已经立直、这一手是摸牌后打牌」的时刻，看 `legal` 里的**牌种集合**：

* 只有摸到的那种                → **严格摸切**
* 还有别的不改变和牌张的牌种    → **不改变和牌张**（允许留赤五这类操作）

顺便记下 `legal` 里同一牌种出现了几次：等于 4 就说明引擎按物理牌枚举。
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "tune"))

from duel import _cfg                     # noqa: E402
import run_env                            # noqa: E402
from run_env import BotSeat, _as_dict               # noqa: E402

_cfg_all = _cfg("all")                    # 只开前四层，planner 不进来

#: 每个「立直后摸牌」时刻一行：(摸到的牌, legal 牌种数, 非摸切牌种数, 全集)
REC: list[tuple[str, int, int, str]] = []
STAT = {"calls": 0, "riichi": 0, "drawn": 0, "both": 0, "note": 0}
EXC: list[str] = []

_orig_act = BotSeat.act


def _act(self, legal, obs) -> object | None:     # noqa: ANN001
    STAT["calls"] += 1
    try:
        st = self.state
        me = st.me or 0
        if st.riichi[me]:
            STAT["riichi"] += 1
            if st.drawn is not None:
                STAT["both"] += 1
                from mjbot.tiles import name_of
                kinds: Counter[str] = Counter()
                for a in legal:
                    m = _as_dict(a.to_mjai())
                    if m.get("type") == "dahai" and m.get("pai"):
                        kinds[m["pai"]] += 1
                want = name_of(st.drawn)
                if st.drawn_red:
                    want += "r"
                drawn_key = name_of(st.drawn)
                other = [k for k in kinds if k != drawn_key]
                last = self.batch[-1] if self.batch else {}
                REC.append((str(last.get("type")), want, len(kinds), len(other),
                            ",".join(f"{k}x{v}" for k, v in sorted(kinds.items()))))
        else:
            STAT["drawn"] += 1 if st.drawn is not None else 0
    except Exception as exc:                 # noqa: BLE001
        EXC.append(repr(exc))
    return _orig_act(self, legal, obs)


BotSeat.act = _act


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--seed", type=int, default=160510)
    ap.add_argument("--step", type=int, default=465)
    args = ap.parse_args()

    for t in range(args.n):
        run_env.play_lineup(args.seed + args.step * t,
                            {s: _cfg_all for s in range(4)})

    print(f"act 调用 {STAT['calls']} 次；其中自己立直 {STAT['riichi']} 次、"
          f"立直且刚摸牌 {STAT['both']} 次；未立直但刚摸牌 {STAT['drawn']} 次")
    if EXC:
        print(f"hook 异常 {len(EXC)} 次：{EXC[:3]}")
    print(f"\n立直后摸牌的时刻 {len(REC)} 个")
    if not REC:
        return 0
    strict = sum(1 for r in REC if r[2] == 1)
    print(f"  legal 只有 1 个牌种（严格摸切）: {strict} 个")
    print(f"  legal 有多个牌种            : {len(REC) - strict} 个")

    #: **按这一批的事件类型分组**（2026-12-09 用户问「是不是宣言那一巡」）。
    #: `reach_accepted` 那一批打的是宣言牌，`legal` 本来就该有多种（选宣言牌）；
    #: 只有 `tsumo` 那批才是「立直之后每巡摸牌」的规则。
    print("\n按这一批的事件类型分：")
    for kind in sorted({r[0] for r in REC}):
        seg = [r for r in REC if r[0] == kind]
        multi = [r for r in seg if r[2] > 1]
        print(f"  {kind:16s} 共 {len(seg):4d} 个，其中多牌种 {len(multi):3d} 个")
    print("\n多牌种的明细：")
    for kind, want, nk, nother, kinds in [r for r in REC if r[2] > 1][:20]:
        print(f"    [{kind}] 摸切={want} 牌种数={nk} 非摸切种数={nother} 全集={kinds}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
