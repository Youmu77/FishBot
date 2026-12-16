"""杠率**按向听分组**：验证「一向听常开、三向听不开、二向听看打点」这条分层。

    python tools/check/probe_kan_by_shanten.py 60

`probe_kan.py` 只给一个总比例，看不出分层对不对——68% 既可能是「该开的都开了」，
也可能是「全都在乱开」。这个脚本按杠之前的向听拆开，每一档单独报机会和实杠。

分母的口径和 `probe_kan.py` 一致：规则允许（海底、立直后听牌不变、立直后不加杠
都过了）的那些时刻。

向听从 `_kan_try` 返回的 `MeldContext.shanten_before` 拿——就是决定 `kan_draw_bonus`
乘几的那一个（`s_after` 在杠不改向听时等于它）。
"""
from __future__ import annotations

import os
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from seeds import seeds as seed_list  # noqa: E402  （步长 37，别改回连续种子）


def _init(_x=None) -> None:
    from mjbot import act

    orig_opt = act._kan_option
    orig_try = act._kan_try
    orig_sm = act.should_meld
    #: `(id(state), kind) -> shanten`。同一次 `_kan_option` 调用里同一 kind
    #: 通常只有一个候选（四张只有一种），所以按 kind 记就够准。
    pend: dict[tuple[int, str], int] = {}
    stats: Counter = Counter()

    def try_wrapper(state, kind, tile, *a, **kw):
        #: `*a, **kw` 而不是固定三个参数：2026-12-09 给 `_kan_try` 加了 `level`
        #: （`kakan_risk_pts` 要按守备档位缩放），写成固定签名的话包装函数当场
        #: TypeError，整份探针输出空白——静默失败比报错难查得多。
        value, ctx = orig_try(state, kind, tile, *a, **kw)
        pend[(id(state), kind)] = ctx.shanten_before if ctx.shanten_before is not None else -1
        return value, ctx

    def sm_wrapper(v, ctx, cfg=None, level=0.0):
        d = orig_sm(v, ctx, cfg, level)
        #: 记 `score` 和 `level`。**这两样是「V 明明为正却没杠」的唯一解释**——
        #: `should_meld` 里还有 `defend_penalty × level` 那一刀，V 只是它的输入。
        #:
        #: 只统计杠（`ankan` / `kakan`）：`should_meld` 也是吃碰那一路的入口，
        #: 不分种类的话三者的分数会混进同一个格子里，读出来就是一堆自相矛盾
        #: 的数（第一版就是这样：1 向听平均分 −0.74 却有 100% 的杠率）。
        if ctx.meld_kind in ("ankan", "kakan"):
            s = ctx.shanten_before if ctx.shanten_before is not None else -1
            k = ctx.meld_kind
            stats[f"score_{k}_s{s}"] += int(round(d.score * 100))
            stats[f"score_n_{k}_s{s}"] += 1
            stats[f"level_hi_{k}_s{s}"] += 1 if level >= 0.3 else 0
        return d

    def opt_wrapper(state):
        got = orig_opt(state)

        #: 分母：规则允许的机会。和 `probe_kan.py` 同一个算法。
        me = state.me or 0
        riichi = state.riichi[me] or state.riichi_pending
        counts = state.my_counts()
        kind_opp = None
        if act.wall_left(state) > 0:
            if not riichi and any(m["kind"] == "pon" and counts[m["tiles"][0]] > 0
                                  for m in state.melds[me]):
                kind_opp = "kakan"
            elif any(c == 4 and (not riichi or act._ankan_keeps_waits(state, t))
                     for t, c in enumerate(counts)):
                kind_opp = "ankan"

        if kind_opp is not None:
            s = pend.get((id(state), kind_opp), -1)
            stats[f"{kind_opp}_opp_s{s}"] += 1
            if got is not None:
                stats[f"{kind_opp}_done_s{s}"] += 1

        pend.clear()
        act._KAN_SHANTEN_PROBE = stats
        return got

    act._kan_option = opt_wrapper
    act._kan_try = try_wrapper
    act.should_meld = sm_wrapper


def work(seed: int) -> Counter:
    import run_env
    from mjbot import act

    act._KAN_SHANTEN_PROBE = Counter()
    run_env.play_one(seed)
    return Counter(act._KAN_SHANTEN_PROBE)


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    seeds = seed_list(n)
    workers = min(12, n, os.cpu_count() or 1)
    print(f"{n} 场，{workers} 进程\n")

    tot: Counter = Counter()
    with ProcessPoolExecutor(max_workers=workers, initializer=_init) as ex:
        for c in ex.map(work, seeds):
            tot.update(c)

    for kind, label in (("ankan", "暗杠"), ("kakan", "加杠")):
        print(f"## {label}\n")
        print("| 向听 | 机会 | 真杠 | 杠率 | 判定平均分 | 守备档占比 |")
        print("|---|---|---|---|---|---|")
        rows = []
        for s in range(-1, 7):
            opp = tot.get(f"{kind}_opp_s{s}", 0)
            if not opp:
                continue
            done = tot.get(f"{kind}_done_s{s}", 0)
            n_sc = tot.get(f"score_n_{kind}_s{s}", 0)
            sc = (tot.get(f"score_{kind}_s{s}", 0) / 100.0 / n_sc) if n_sc else 0.0
            lv = (tot.get(f"level_hi_{kind}_s{s}", 0) / n_sc * 100) if n_sc else 0.0
            name = "和牌" if s < 0 else ("听牌" if s == 0 else f"{s} 向听")
            rows.append((s, name, opp, done, done / opp * 100, sc, lv))
        for s, name, opp, done, rate, sc, lv in sorted(rows):
            print(f"| {name} | {opp} | {done} | **{rate:.0f}%** | {sc:+.2f} | {lv:.0f}% |")
        o = sum(r[2] for r in rows)
        d = sum(r[3] for r in rows)
        print(f"| 合计 | {o} | {d} | **{d / o * 100:.1f}%** | | |\n" if o else "")

    return 0


if __name__ == "__main__":
    sys.exit(main())
