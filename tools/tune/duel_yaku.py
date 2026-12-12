#!/usr/bin/env python3
"""役种梯度版（`yaku_grad=True`）vs 老门禁版（`yaku_grad=False`）：2v2。

    python tools/tune/duel_yaku.py 5000
    python tools/tune/duel_yaku.py 5000 123456789      # 复现某一批
    python tools/tune/duel_yaku.py 200 --dump 牌谱/x.jsonl

## 和 `duel.py` 的两处差别

**座位恒为对家。** X 坐 0/2、Y 坐 1/3，全程不换。`duel.py` 是「X 坐相邻两席、
按任务序号交替」，那边交替是为了把「起家 / 庄家顺序」这类座位偏差平均掉。
这里不交替：0/2 这一对本身在局内是**对称**的（一侧的上家是对方的对家，两侧
上下家关系互换），所以对家布局不需要交替来消除座位偏差；而 0/1 这种相邻布局
两侧就不对称，那边必须交替。

**种子用随机间距（`-r`）。** `spread_seeds`，每两个种子之间的间隔也是随机的，
只保证 ≥26（牌山区间不重叠的硬下限）。等步长是系统抽样，种子空间若有结构
偏差不会随样本量稀释；随机间距没有这个隐患。`master` 记进输出，能原样复现。

## 两边 `yaku_value` 的总量相同（归一化）

这一轮量的是**形状**（和牌条件从硬门禁换成乘性阻力之后，分值怎么重分布），
不是量级。形状一改，`yaku_value` 的均值跟着从 5.775 掉到 5.315（−8.0%），
不补回来就等于顺手把这一维削了 8%——那和形状本身的效果混在一起就分不开了。

补的方式是 `PotentialConfig.scale`（整体缩放，默认 1.0 = 恒等），不是
`rule.Weights.yaku`：后者是 `import` 时绑定的模块常量，也是 `baseline off`
逐位可复现的锚点，做一次 A/B 就动它等于拿生产口径当旋钮。

    老门禁 24 项   5.775
    grad 24 项     5.315            （−8.0%）
    系数 = 5.775 / 5.315 = 1.0865

量法：`artifacts/probe_grad_shape.py 200`（200 场自对抗重放，109,188 个弃牌
决策点，同一批手牌上同时算「19 项 / 24 项老门禁 / 24 项 grad」三套）。
**扩表本身只贡献 +0.2%**，5 项新役加起来均值不到 0.01；8% 全是 grad 那一刀。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

import concurrent.futures as cf
import json
import math
import os
import statistics
import time
from collections import Counter

from reward import RANK_PTS  # noqa: E402  （tools/game，和 duel.py / baseline.py 共用一份）

#: 顺位分从 `tools/game/reward.py` 来（2026-12-11 收拢；原来这里抄了一份，
#: 和 `duel.py` / `baseline.py` 靠注释同步）。

#: `yaku_grad` 把 `yaku_value` 的均值从 5.775 压到 5.315（−8.0%），这一项补回去。
#:
#: 用 `PotentialConfig.scale` 而不是 `rule.Weights.yaku`：后者是模块常量，
#: 两侧不能给不同的值，而且它是 `baseline off` 的锚点。`scale` 是座位级
#: 可配的，正好能把「形状」和「量级」分开测。
#:
#: **2026-12-10 19:2x 起改成 1.0。** `Weights.yaku` 已经从 0.136 落到 **0.148**
#: （= 0.136 × 1.0865），归一化落进权重本身了。这一侧再乘 1.0865 就是**重复
#: 归一化**——grad 一侧会变成 1.18 倍，两边的绝对量级反而不对齐，9.124 那个
#: 「量级已对齐，差的是形状」的前提就不成立了。
#:
#: 9.124 那次跑的时候 `Weights.yaku` 还是 0.136，所以**当时必须乘**。要复现
#: 9.124 的数字，得把 `Weights.yaku` 临时设回 0.136 并把这里改回 1.0865。
_YAKU_SCALE = 1.0


def _cfg(grad: bool) -> dict:
    """`all` 层 + 指定 `yaku_grad`。字段和 `duel.py` 的 `all` 档逐字一致。

    `all` = meld + scope + riichi + winrate + planner（2026-12-10 06:20 用户定：
    场况层进基线）。`style` 一律关、`potential` 这边给实值（这一轮要动的就是它）。
    """
    from mjbot.meld import MeldConfig
    from mjbot.planner import PlanConfig
    from mjbot.potential import PotentialConfig
    from mjbot.riichi import RiichiConfig
    from mjbot.scope import ScopeConfig
    from mjbot.style import StyleConfig
    from mjbot.winrate import WinRateConfig

    return {
        "meld": MeldConfig(enabled=True),
        "scope": ScopeConfig(enabled=True),
        "style": StyleConfig(enabled=False),
        #: 显式 0.0，不让 `MJ_RIICHI_TSUMO_SHARE` 从外面改掉对照（同 `duel.py`）。
        "riichi": RiichiConfig(enabled=True, tsumo_share=0.0),
        #: 梯度版把总量压掉 8%，`scale` 补回去，两侧对齐到同一个 5.775。
        "potential": PotentialConfig(yaku_grad=grad,
                                     scale=_YAKU_SCALE if grad else 1.0),
        "winrate": WinRateConfig(enabled=True),
        "planner": PlanConfig(enabled=True),
    }


def _reward(seat: dict) -> float:
    """一场半庄的总奖励 = 顺位分 + (终局点数/1000 − 25)。同 `duel.py`。"""
    return RANK_PTS[int(seat["rank"]) - 1] + seat["score"] / 1000.0 - 25.0


def _side(seats_list) -> dict:
    """把一侧（对家的两个座位）的过程指标压成计数，分母留给主进程算。

    分母是「座位局」（座位数 × 局数），不是局数——一侧两个座位，每局各算一次。
    """
    out = {
        "kyokus": len(seats_list) * len(seats_list[0]["per_kyoku"]),
        "wins": sum(s["wins"] for s in seats_list),
        "tsumo": sum(s["tsumo"] for s in seats_list),
        "deals": sum(s["deals"] for s in seats_list),
        "riichis": sum(s["riichis"] for s in seats_list),
        "win_pts": sum(s["win_pts"] for s in seats_list),
        "melds": sum(s["melds"] for s in seats_list),
        "score": sum(s["score"] for s in seats_list) / len(seats_list),
        "rank": sum(s["rank"] for s in seats_list) / len(seats_list),
        "reward": sum(_reward(s) for s in seats_list) / len(seats_list),
    }
    for n in (1, 2, 3):
        out[f"m{n}"] = sum(1 for s in seats_list for c in s["per_kyoku"] if c >= n)
    for n in (1, 2, 3, 4):
        out[f"r{n}"] = sum(1 for s in seats_list if s["rank"] == n)
    #: 两个座位**一起**前二 / 一起后二。2v2 里两侧顺位耦合（一侧占 1+2，另一侧
    #: 就只能 3+4），这两项比单个座位的一位率更能说明「一侧压住了另一侧」。
    rs = [s["rank"] for s in seats_list]
    out["top2"] = int(max(rs) <= 2)
    out["bot2"] = int(min(rs) >= 3)
    return out


def work(task: tuple[int, dict, dict]) -> dict:
    seed, x, y = task
    from run_env import play_lineup

    #: **恒为对家**：X 占 0/2，Y 占 1/3。
    seats = {0: x, 1: y, 2: x, 3: y}
    r = play_lineup(seed, seats)
    return {
        "seed": seed,
        "x": _side([r["seats"][0], r["seats"][2]]),
        "y": _side([r["seats"][1], r["seats"][3]]),
        "n_ryukyoku": r["n_ryukyoku"],
        "bad": sum(v["bad"] for v in r["seats"].values()) + r["illegal"],
        "errs": [k for seat_errs in r["errors"].values() for k, _ in seat_errs],
    }


def main() -> int:
    #: GBK 控制台编不过的字符（全角减号那类）会让整批跑完的活死在最后一行打印上。
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    dump = None
    if "--dump" in sys.argv:
        i = sys.argv.index("--dump")
        if i + 1 >= len(sys.argv):
            raise SystemExit("--dump 后面要跟一个文件路径")
        dump = sys.argv[i + 1]
        del sys.argv[i:i + 2]
    if len(sys.argv) < 2:
        print("用法：python tools/tune/duel_yaku.py <半庄数> [master] [--dump 路径]")
        return 2
    n = int(sys.argv[1])

    from seeds import spread_seeds
    if len(sys.argv) > 2:
        #: 给了 master 就原样复现那一批（`spread_seeds` 内部 RNG 的种子）。
        ss, master = spread_seeds(n, master=int(sys.argv[2]))
    else:
        ss, master = spread_seeds(n)

    x, y = _cfg(True), _cfg(False)
    workers = min(16, os.cpu_count() or 1)
    print(f"grad vs 老门禁，{n} 半庄，恒为对家（X 0/2，Y 1/3），{workers} 进程")
    print(f"种子 master={master}，随机间距 {ss[0]} … {ss[-1]}")
    print(f"复现：python tools/tune/duel_yaku.py {n} {master}")
    print(f"（{time.strftime('%Y-%m-%d %H:%M')} 开始）", flush=True)

    jobs = [(s, x, y) for s in ss]
    rows: list[dict] = []
    t0 = time.perf_counter()
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for k, part in enumerate(ex.map(work, jobs, chunksize=4), 1):
            rows.append(part)
            if k % 200 == 0 or k == n:
                el = time.perf_counter() - t0
                eta = el / k * (n - k)
                print(f"  {k}/{n}  {el:.0f}s  预计剩余 {eta:.0f}s", flush=True)

    d = [r["x"]["rank"] - 2.5 for r in rows]
    m = statistics.mean(d)
    se = statistics.stdev(d) / math.sqrt(n) if n > 1 else 0.0
    t = m / se if se else 0.0

    dr = [r["x"]["reward"] - r["y"]["reward"] for r in rows]
    mr = statistics.mean(dr)
    ser = statistics.stdev(dr) / math.sqrt(n) if n > 1 else 0.0
    tr = mr / ser if ser else 0.0

    sx = {k: sum(r["x"][k] for r in rows) for k in rows[0]["x"]}
    sy = {k: sum(r["y"][k] for r in rows) for k in rows[0]["y"]}
    kx, ky = sx["kyokus"], sy["kyokus"]
    kyoku_all = kx / 2
    ryukyoku = sum(r["n_ryukyoku"] for r in rows)

    print(f"\n| 指标 | grad | 老门禁 |")
    print("|---|---|---|")
    print(f"| 和了率 | {sx['wins'] / kx:.1%} | {sy['wins'] / ky:.1%} |")
    print(f"| 平均打点 | {sx['win_pts'] / sx['wins'] if sx['wins'] else 0:,.0f} "
          f"| {sy['win_pts'] / sy['wins'] if sy['wins'] else 0:,.0f} |")
    print(f"| 放铳率 | {sx['deals'] / kx:.1%} | {sy['deals'] / ky:.1%} |")
    print(f"| 流局率 | {ryukyoku / kyoku_all:.1%} | {ryukyoku / kyoku_all:.1%} |")
    print(f"| 立直率 | {sx['riichis'] / kx:.1%} | {sy['riichis'] / ky:.1%} |")
    print(f"| 鸣牌局均 | {sx['melds'] / kx:.3f} | {sy['melds'] / ky:.3f} |")
    for k in (1, 2, 3):
        print(f"| 满 {k} 副露率 | {sx[f'm{k}'] / kx:.1%} | {sy[f'm{k}'] / ky:.1%} |")
    print(f"| 平均顺位 | {sx['rank'] / n:.3f} | {sy['rank'] / n:.3f} |")
    print(f"| **平均奖励** | **{sx['reward'] / n:+.2f}** | **{sy['reward'] / n:+.2f}** |")
    print(f"| 终局平均点数 | {sx['score'] / n:,.0f} | {sy['score'] / n:,.0f} |")
    print("\n| 半庄级 | grad | 老门禁 |")
    print("|---|---|---|")
    for k in (1, 2, 3, 4):
        print(f"| {k} 位率 | {sx[f'r{k}'] / (2 * n):.1%} | "
              f"{sy[f'r{k}'] / (2 * n):.1%} |")
    print(f"| 包办前二 | {sx['top2'] / n:.1%} | {sy['top2'] / n:.1%} |")
    print(f"| 包办后二 | {sx['bot2'] / n:.1%} | {sy['bot2'] / n:.1%} |")

    #: **两行方向相反。** 顺位是 `X − 2.5`（越小越好），奖励是 `X − Y`（越大越好）。
    print(f"\n顺位配对差（X − 2.5，负 = grad 顺位更靠前）："
          f"{m:+.3f}　标准误 {se:.3f}　t {t:+.2f}")
    print(f"奖励配对差（X − Y，正 = grad 奖励更高）："
          f"{mr:+.3f}　标准误 {ser:.3f}　t {tr:+.2f}")
    print(f"得分差 {sx['score'] / n - sy['score'] / n:+,.0f}　"
          f"副露差 {sx['melds'] / kx - sy['melds'] / ky:+.2f}　"
          f"出错 {sum(r['bad'] for r in rows)}")
    kinds = Counter(k for r in rows for k in r["errs"])
    if kinds:
        print(f"  └ {dict(kinds)}")
    print("|t| > 2 才算分得开；顺位看负、奖励看正，两行方向相反。")
    if dump:
        with open(dump, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"逐半庄数据写到 {dump}（{len(rows)} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
