"""局级 planner 的激进度在真实对局里是什么数。

    python tools/check/probe_plan.py 30

要看三件事：

1. **分布**——激进度在真实场况下落在哪一段。设计稿的锚点表只给了五个点，
   真实对局东一大多是 25000 附近（aggr ≈ 1），南场才开始拉开。
2. **非中性比例**——有多少决策点 planner 真的会改权重。全是 1 就说明这条线
   白接了；全是 1.4/0.7 就说明量程给得太宽。
3. **赛制**——`run_env` 开的是 `game_mode=2`，里面到底是东风还是半庄没有文档。
   这里把出现过的局号打出来，顺便验证 `length` 该怎么配。

记录的是「打牌决策点」：`from_state` 在打牌和鸣牌判断两处都会被调，同一个
决策点会算两次（场况在这一步内不变），按 `(局号, n_tsumo, turn)` 去重。

另记一项**直接的变化量**：同一个候选池、同一个范围，分别用 planner 给的权重和
`DEFAULT_WEIGHTS` 各挑一次，数出选中的牌不一样的次数。这比「几十场统计」灵敏得多
——打牌这件事大部分时候由有效牌决定，权重只在几个候选打平时才管得住。

比较用的是 `(tile, is_red)` 而不是只比 `tile`：赤五和普通五是同一个种类 id，
「把 5m 换成赤 5m」也是真的改变了选择，只比 id 会漏掉，数出来的比例偏低。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import concurrent.futures as cf
import os
from collections import Counter


def work(seed: int) -> tuple[list[dict], list[int]]:
    import mjbot.act as act_mod
    import mjbot.planner as planner
    import mjbot.rule as rule
    import run_env

    planner.configure(enabled=True)
    orig = planner.from_state
    seen: dict[tuple, dict] = {}

    def spy(state, cfg=None):
        p = orig(state, cfg)
        key = (state.bakaze, state.kyoku, state.n_tsumo, state.turn)
        if key not in seen:
            me = state.me or 0
            seen[key] = {
                "aggr": p.aggr,
                "speed": p.speed,
                "points": p.points,
                "safety": p.safety,
                "score": state.scores[me],
                "bakaze": state.bakaze,
                "kyoku": state.kyoku,
                "honba": state.honba,
            }
        return p

    orig_choose = act_mod.choose_option
    #: [总次数, 改了选择的次数]
    changed = [0, 0]

    def spy_choose(pool, weights=rule.DEFAULT_WEIGHTS, scope=None):
        d = orig_choose(pool, weights, scope)
        changed[0] += 1
        # 同一个池、同一个范围，换回「planner 关着」那份权重再挑一次。
        # 比 `(tile, is_red)`——赤五换普通五也是真的换了张牌。
        alt = orig_choose(pool, rule.DEFAULT_WEIGHTS, scope)
        if (alt.tile, alt.is_red) != (d.tile, d.is_red):
            changed[1] += 1
        return d

    planner.from_state = spy
    act_mod.choose_option = spy_choose
    try:
        run_env.play_one(seed)
    finally:
        planner.from_state = orig
        act_mod.choose_option = orig_choose
        planner.configure(enabled=False)
    return list(seen.values()), changed


def _q(vals: list[float]) -> str:
    if not vals:
        return "-"
    v = sorted(vals)
    n = len(v)
    return (f"{v[0]:.2f} / {v[n // 4]:.2f} / {v[n // 2]:.2f} / "
            f"{v[3 * n // 4]:.2f} / {v[-1]:.2f}")


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    rows: list[dict] = []
    picked = [0, 0]
    with cf.ProcessPoolExecutor(max_workers=min(16, os.cpu_count() or 1)) as ex:
        for part, ch in ex.map(work, [10300 + i for i in range(n)]):
            rows.extend(part)
            picked[0] += ch[0]
            picked[1] += ch[1]

    print(f"{n} 场，{len(rows)} 个决策点\n")
    if not rows:
        print("一个决策点都没有——`play_one` 可能没走到打牌。")
        return 0

    print("| 项 | 分布（最小 / 25% / 中位 / 75% / 最大） |")
    print("|---|---|")
    for key, label in (("aggr", "激进度"),
                       ("speed", "速度权重"),
                       ("points", "打点权重"),
                       ("safety", "安全权重")):
        print(f"| {label} | {_q([r[key] for r in rows])} |")

    neutral = sum(1 for r in rows
                  if r["speed"] == 1.0 and r["points"] == 1.0 and r["safety"] == 1.0)
    hot = sum(1 for r in rows if r["aggr"] > 1.0)
    cold = sum(1 for r in rows if r["aggr"] < 1.0)
    print(f"\n不调权重（aggr=1）{neutral} 个（{neutral / len(rows):.1%}）")
    print(f"偏凶 {hot}（{hot / len(rows):.1%}）／偏收 {cold}（{cold / len(rows):.1%}）")
    if picked[0]:
        print(f"\n选牌被改掉：{picked[1]} / {picked[0]}（{picked[1] / picked[0]:.2%}）"
              f"——同一个候选池、同一个范围，只换权重")

    print("\n赛制与局号（出现过几局）：")
    for k, c in sorted(Counter((r["bakaze"], r["kyoku"]) for r in rows).items()):
        print(f"   {k[0]}{k[1]}  ×{c}")

    print("\n按自身点数分档：")
    print("| 点数 | 决策点 | 激进度（中位） | 安全权重（中位） |")
    print("|---|---|---|---|")
    bands = [(-10**9, 5000, "<5k"), (5000, 15000, "5k-15k"),
             (15000, 25000, "15k-25k"), (25000, 35000, "25k-35k"),
             (35000, 10**9, ">35k")]
    for lo, hi, label in bands:
        sub = [r for r in rows if lo <= r["score"] < hi]
        if not sub:
            continue
        ag = sorted(r["aggr"] for r in sub)
        sf = sorted(r["safety"] for r in sub)
        print(f"| {label} | {len(sub)} | {ag[len(ag) // 2]:.2f} | "
              f"{sf[len(sf) // 2]:.2f} |")

    print("\n按打了几成分组（w = 已打局数 / 8）：")
    print("| w | 决策点 | 激进度（中位） |")
    print("|---|---|---|")
    order = {"E": 0, "S": 4, "W": 8, "N": 12}
    for lo, hi, label in ((0, 2, "0~2 局"), (2, 4, "2~4 局"),
                          (4, 6, "4~6 局"), (6, 99, "6 局以上")):
        sub = [r for r in rows
               if lo <= order.get(r["bakaze"], 0) + r["kyoku"] - 1 < hi]
        if not sub:
            continue
        ag = sorted(r["aggr"] for r in sub)
        print(f"| {label} | {len(sub)} | {ag[len(ag) // 2]:.2f} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
