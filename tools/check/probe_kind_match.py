"""`kind` 的搭子修正，让 bot 更像人了吗——在人类语料的决策点上直接量一致率。

`probe_riichi` 只看立直那一刻的听牌形状，一圈下来约 900 个样本、标准误 1.6%，
两个点的差异根本分不开。这个脚本换个更敏感的尺子：**每一个决策点**都算一次，
看 bot 选的和人类选的一不一样。

一致率为什么更敏感：它不经过「能不能立直」和「形不形成听牌」这两道筛子，
一个参数改了几百个决策就看得出来。缺点是它假设「像人 = 好」，这一步没验证；
所以它只用来**选方向**，真正的强弱还得拿 probe 或对局确认。

用法：
    python tools/check/probe_kind_match.py 200
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import json

from mjbot.paths import CORPUS_MJAI, mjai_corpus
from mjbot.rule import Weights, pick_discard
from mjbot.state import GameState
from mjbot.tiles import NAME_TO_ID, counts_of


def main() -> int:
    argv = sys.argv[1:]
    n = int(argv[0]) if argv and argv[0].isdigit() else 100

    files = mjai_corpus(n)
    if not files:
        print(f"{CORPUS_MJAI} 里没有牌谱")
        return 2
    print(f"读 {len(files)} 份牌谱……")

    #: 每个配置：(名称, Weights)
    cfgs = [
        ("near=0 mid=0（不动）", Weights(kind_near=0.0, kind_mid=0.0)),
        ("near=-1 mid=0", Weights(kind_near=-1.0, kind_mid=0.0)),
        ("near=-2 mid=0", Weights(kind_near=-2.0, kind_mid=0.0)),
        ("near=-3 mid=0", Weights(kind_near=-3.0, kind_mid=0.0)),
        ("near=-2 mid=-1.5", Weights(kind_near=-2.0, kind_mid=-1.5)),
        ("near=-2 mid=-3.0", Weights(kind_near=-2.0, kind_mid=-3.0)),
    ]
    hit = [0] * len(cfgs)
    total = 0
    #: 每个配置的选择，用来和 baseline 比「改了多少决策」
    picks: list[list[int]] = [[] for _ in cfgs]

    for path in files:
        events = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
        st = GameState()
        st.me = 0
        pending = None

        for ev in events:
            t = ev.get("type")
            actor = ev.get("actor")

            if t == "start_game" and "id" in ev:
                st.me = int(ev["id"])

            st.apply(ev)

            if t == "tsumo" and actor == st.me:
                # 14 张已经进去了（apply 之后）
                pending = {
                    "counts": st.my_counts(),
                    "drawn": st.drawn,
                    "seen": counts_of(st.all_seen()),
                    "need": st.need,
                    "cands": [x for x in set(st.hand)],
                    "seat_wind": st.seat_wind(st.me),
                    "round_wind": st.round_wind(),
                    "dora": frozenset(),   # 宝牌这里不用，`pick_discard` 只在打分时看
                }
            elif t == "dahai" and actor == st.me and pending is not None:
                hum = NAME_TO_ID.get(ev.get("pai"))
                p = pending
                pending = None
                if hum is None:
                    continue
                total += 1
                for i, (_, w) in enumerate(cfgs):
                    got = pick_discard(
                        p["counts"], p["drawn"], p["seen"], p["need"],
                        p["cands"], weights=w,
                        seat_wind=p["seat_wind"], round_wind=p["round_wind"],
                    )
                    picks[i].append(got)
                    if got == hum:
                        hit[i] += 1

    if not total:
        print("没收到样本")
        return 1

    print()
    print(f"决策点 {total:,}")
    print()
    print("| 配置 | 和人类一致 | 换手率 | 相对不动 |")
    print("|---|---|---|---|")
    base_hit = hit[0]
    base_pick = picks[0]
    for i, (name, _) in enumerate(cfgs):
        if i == 0:
            swing = "—"
            d = ""
        else:
            changed = sum(1 for a, b in zip(picks[i], base_pick) if a != b)
            swing = f"{changed / total * 100:.2f}%"
            dd = (hit[i] - base_hit) / total * 100
            d = f"{dd:+.2f} 点"
        print(f"| {name} | {hit[i] / total * 100:.2f}% ({hit[i]:,}) | "
              f"{swing} | {d} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
