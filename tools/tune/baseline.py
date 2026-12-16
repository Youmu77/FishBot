#!/usr/bin/env python3
"""被测配置**一个人**，对三个当前版本（默认 `all`）的 bot。

    python tools/tune/baseline.py 400 all              # 当前版本 vs 三个自己
    python tools/tune/baseline.py 400 meld-only         # 只留副露，看其它层值多少

## 和 2v2（`duel.py`）的区别

`duel.py` 是 X 两席对 Y 两席——**你自己的 bot 占了一半桌子**。想让某一版
「一个人打三个自己」，就得有 1v3。已退役的 `lineup_practice.py` 也不是：
它是 5 个陪练配置轮空，现役只是其中一格。

## 座位怎么轮

被测坐 `i % 4`，`i` 是**序号**不是种子（种子步长 100，按 `seed % 4` 分会一直
卡在同一个座位，见 `run_env.SEED_STRIDE`）。400 半庄里被测在每个座位各坐 100 次。

## 看什么

**零假设：被测和 baseline 是同一个东西，配对差期望 0。** 所以拿 `all`
当被测跑一遍，就得到这台机器的**噪声刻度**——配对差的标准误有多大。之后
任何小于它 2 倍的差都别当真。

实测（2026-12-09 23:07，400 半庄，被测和对手都是 `all+plan`）：顺位配对差
+0.007（t +0.1）、奖励 −0.729（t −0.2）；SE **顺位 0.074 / 奖励 3.85**，
判别力约「0.15 顺位 / 7.7 奖励」。比 2v2 钝 2.3 倍（一侧只有一个座位）。

- **顺位配对差** = 被测顺位 − 三个对手的平均顺位（期望 0，负 = 被测更靠前）；
- **奖励配对差** = 被测奖励 − 三个对手的平均奖励（期望 0，正 = 被测更好）；
- 两者的配对单位都是**半庄**，n = 半庄数；
- 小局口径的画像（和了 / 放铳 / 立直 / 副露）只当画像，**不判显著**——同一
  半庄里的九个小局高度相关。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import concurrent.futures as cf
import json
import math
import os
import statistics
import time
from collections import Counter

from duel import _cfg, _reward


def work(task: tuple[int, int, object, object]) -> dict:
    seed, rot, cfg, base_cfg = task
    from run_env import play_lineup

    seats = {s: (cfg if s == rot else base_cfg) for s in range(4)}
    r = play_lineup(seed, seats)
    mine = r["seats"][rot]
    others = [r["seats"][s] for s in range(4) if s != rot]

    def _side(seat: dict) -> dict:
        return {
            "kyoku": len(seat["per_kyoku"]),
            "wins": seat["wins"],
            "tsumo": seat["tsumo"],
            "deals": seat["deals"],
            "riichis": seat["riichis"],
            "win_pts": seat["win_pts"],
            "melds": seat["melds"],
            "m1": sum(1 for c in seat["per_kyoku"] if c >= 1),
            "m2": sum(1 for c in seat["per_kyoku"] if c >= 2),
            "m3": sum(1 for c in seat["per_kyoku"] if c >= 3),
            "score": seat["score"],
            "reward": _reward(seat),
        }

    return {
        "seed": seed,
        "rot": rot,
        "my_rank": int(mine["rank"]),
        "my_reward": _reward(mine),
        "base_rank": sum(o["rank"] for o in others) / 3.0,
        "base_reward": sum(_reward(o) for o in others) / 3.0,
        "my_score": mine["score"],
        "base_score": sum(o["score"] for o in others) / 3.0,
        "mine": _side(mine),
        "base": [_side(o) for o in others],
        "n_ryukyoku": r["n_ryukyoku"],
        "bad": sum(v["bad"] for v in r["seats"].values()) + r["illegal"],
        "errs": [k for seat_errs in r["errors"].values() for k, _ in seat_errs],
    }


def _t(diffs: list[float]) -> tuple[float, float, float]:
    """配对差 → `(均值, 标准误, t)`。"""
    n = len(diffs)
    m = statistics.mean(diffs)
    se = statistics.stdev(diffs) / math.sqrt(n) if n > 1 else 0.0
    return m, se, (m / se if se else 0.0)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    argv = sys.argv[1:]
    dump = None
    baseline_name = "all"
    base_seed = 10800
    rest: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--baseline":
            baseline_name = argv[i + 1]
            i += 2
        elif a == "--seed":
            base_seed = int(argv[i + 1])
            i += 2
        elif a == "--dump":
            dump = argv[i + 1]
            i += 2
        else:
            rest.append(a)
            i += 1

    if len(rest) < 2:
        print("用法：python tools/tune/baseline.py <半庄数> <被测配置> "
              "[--baseline all] [--seed 10800] [--dump path]")
        print("配置名：all / meld-only "
              "或 duel.CONFIGS 里的名字")
        return 2
    n = int(rest[0])
    my_name = rest[1]
    cfg = _cfg(my_name)
    base_cfg = _cfg(baseline_name)

    from run_env import SEED_STRIDE

    #: 默认 12 个 worker（2026-12-16 用户定）；`MJ_WORKERS` 可覆盖。
    workers = int(os.environ.get("MJ_WORKERS") or min(12, os.cpu_count() or 1))
    print(f"{my_name} 一个座位 vs 三个 {baseline_name}，{n} 半庄，{workers} 个进程……"
          f"（{time.strftime('%Y-%m-%d %H:%M')} 开始）")

    jobs = [(base_seed + SEED_STRIDE * i, i % 4, cfg, base_cfg) for i in range(n)]
    rows: list[dict] = []
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for part in ex.map(work, jobs):
            rows.append(part)

    d_rank = [r["my_rank"] - r["base_rank"] for r in rows]
    d_reward = [r["my_reward"] - r["base_reward"] for r in rows]
    m, se, t = _t(d_rank)
    mr, ser, tr = _t(d_reward)

    mine = {k: sum(r["mine"][k] for r in rows) for k in rows[0]["mine"]}
    base = {k: sum(s[k] for r in rows for s in r["base"]) for k in rows[0]["base"][0]}
    kx, ky = mine["kyoku"], base["kyoku"]
    ryukyoku = sum(r["n_ryukyoku"] for r in rows)
    kyoku_all = kx  # 每半庄的局数对四席相同，被测侧的分母就是全桌局数

    print(f"\n| 指标 | {my_name} | 三个 {baseline_name} |")
    print("|---|---|---|")
    print(f"| 和了率 | {mine['wins'] / kx:.1%} | {base['wins'] / ky:.1%} |")
    print(f"| 平均打点 | {mine['win_pts'] / mine['wins'] if mine['wins'] else 0:,.0f} "
          f"| {base['win_pts'] / base['wins'] if base['wins'] else 0:,.0f} |")
    print(f"| 放铳率 | {mine['deals'] / kx:.1%} | {base['deals'] / ky:.1%} |")
    print(f"| 流局率 | {ryukyoku / kyoku_all:.1%} | {ryukyoku / kyoku_all:.1%} |")
    print(f"| 立直率 | {mine['riichis'] / kx:.1%} | {base['riichis'] / ky:.1%} |")
    print(f"| 鸣牌局均 | {mine['melds'] / kx:.3f} | {base['melds'] / ky:.3f} |")
    for k in (1, 2, 3):
        print(f"| 满 {k} 副露率 | {mine[f'm{k}'] / kx:.1%} | {base[f'm{k}'] / ky:.1%} |")
    #: 被测只有**一个**座位，对手是**三个**——点数不能直接除 n 比，先除 3。
    base_score = base["score"] / (3.0 * n)
    print(f"| 终局平均点数 | {mine['score'] / n:,.0f} | {base_score:,.0f} |")

    print(f"\n顺位配对差（被测 − 对手均值，负 = 被测更靠前）："
          f"{m:+.3f}　标准误 {se:.3f}　t {t:+.1f}")
    print(f"奖励配对差（被测 − 对手均值，正 = 被测更好）："
          f"{mr:+.3f}　标准误 {ser:.3f}　t {tr:+.1f}")
    print(f"得分差 {mine['score'] / n - base_score:+,.0f}　"
          f"出错 {sum(r['bad'] for r in rows)}")
    kinds = Counter(k for r in rows for k in r["errs"])
    if kinds:
        print(f"  └ {dict(kinds)}")
    print("|t| > 2 才算分得开。**拿 `all` 当被测跑一遍就是噪声刻度**：")
    print("如果一个配置的 |t| 还没超过那一遍，就别当结论。")

    if dump:
        with open(dump, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"逐半庄数据写到 {dump}（{len(rows)} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
