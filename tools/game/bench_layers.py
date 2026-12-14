#!/usr/bin/env python3
"""每开一层要付多少钱：单进程逐层量，顺带把「决策」和「引擎+桥接」拆开。

    python tools/game/bench_layers.py 6

## 量什么

量 `play_lineup`（四座位全 bot 的自对抗）——**这才是 `quad.py` / `duel.py`
实际跑的形态**。`bench_step.py` 量的是 `play_one`（只有一个座位是我们的人），
每场决策数只有这里的 1/4，拿它的数去估 600 半庄会低估很多。

三层数：

* **墙钟/场**：真实成本，决定 600 半庄要等多久；
* **决策占比**：`BotSeat.act` 里 `decide()` 那一段。**只有层会影响它**，引擎和
  `sync` 不受层开关影响——所以这个比值直接说明「再多跑几层还值不值」；
* **每决策毫秒**：换一台机器也能对得上，不受场数波动影响。

## 为什么单进程

多进程会抢 CPU，测出来是「N 个进程分 20 核之后」的样子——既不是单场成本、
也不是真实吞吐，两头不靠。并行度那一维由 `workers` 决定，是另一个问题
（见 `bench_concurrent.py`）。

## 座位里几个 bot 是最大的那个乘数

`play_one` 每步只 `sync` 一个 bot、只调一次 `decide`；`play_lineup` 每步
`sync` 四个 bot、四个座位全是自己人。所以同样一场半庄，这里的成本是
`bench_step.py` 口径的好几倍。
"""
from __future__ import annotations

import math
import statistics
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
ROOT = _HERE.parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "tune"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import run_env                                   # noqa: E402
from duel import _cfg                            # noqa: E402

#: 把 `BotSeat.act` 包一层计时。**不改源文件**——这里只是量，不是加功能。
_ACC = {"t": 0.0, "n": 0}
_orig_act = run_env.BotSeat.act


def _timed_act(self, legal, obs):
    t0 = time.perf_counter()
    try:
        return _orig_act(self, legal, obs)
    finally:
        _ACC["t"] += time.perf_counter() - t0
        _ACC["n"] += 1


run_env.BotSeat.act = _timed_act


#: (标签, `_cfg` 的档位名, 额外参数)。顺序按「少开 → 多开」排，
#: 这样表的相邻两行之差就是那一层的**增量**成本。
CORE = [
    ("meld-only", "meld-only", {}),
    ("all", "all", {}),
]
EXTRA = [
    ("all（东风）", "all", {"game_mode": 1}),
]


def _tstat(a: list[float], b: list[float]) -> float:
    """配对 t：`b − a` 逐项相减，看均值和它的标准误。"""
    d = [y - x for x, y in zip(a, b)]
    if len(d) < 2:
        return 0.0
    sd = statistics.stdev(d)
    return statistics.mean(d) / (sd / math.sqrt(len(d))) if sd else 0.0


def _paired(n: int) -> int:
    """交替配对：每轮 `meld-only` → `all` 各一场，用同一颗种子。

    分块跑（先 8 场 meld-only、再 8 场 all）时同一档在两轮之间能差 46%，
    比档间差还大——那是 CPU 频率和后台进程的漂移，不是层。交替之后漂移
    被平均到两端，配对差才干净。
    """
    cfg_pair = (("meld-only", _cfg("meld-only")), ("all", _cfg("all")))
    rec: dict[str, list[tuple[float, int, float, int]]] = {k: [] for k, _ in cfg_pair}
    print(f"交替配对 {n} 轮：每轮先 meld-only 再 all，同一种子\n")
    for i in range(n):
        seed = 20000 + 100 * i
        for label, cfg in cfg_pair:
            seats = {s: cfg for s in range(4)}
            _ACC["t"] = 0.0
            _ACC["n"] = 0
            t0 = time.perf_counter()
            r = run_env.play_lineup(seed, seats)
            wall = time.perf_counter() - t0
            rec[label].append((wall, r["n_kyoku"], _ACC["t"], _ACC["n"]))
        print(f"  轮 {i + 1}/{n}", flush=True)

    print("\n| 档位 | 秒/场 | 局/场 | 决策/场 | act ms | act 占墙钟 |")
    print("|---|---|---|---|---|---|")
    for label, _ in cfg_pair:
        v = rec[label]
        dec = sum(x[3] for x in v)
        tim = sum(x[2] for x in v)
        print(f"| {label} | {statistics.mean(x[0] for x in v):.2f} | "
              f"{statistics.mean(x[1] for x in v):.1f} | "
              f"{statistics.mean(x[3] for x in v):.0f} | "
              f"{tim / max(dec, 1) * 1000:.2f} | "
              f"{tim / sum(x[0] for x in v):.0%} |")

    aw = [x[0] for x in rec["meld-only"]]
    bw = [x[0] for x in rec["all"]]
    ad = [x[2] for x in rec["meld-only"]]
    bd = [x[2] for x in rec["all"]]
    print(f"\n配对差（all − meld-only），{n} 轮：")
    print(f"  墙钟 {statistics.mean(bw) - statistics.mean(aw):+.2f} 秒/场  "
          f"（t {_tstat(aw, bw):+.2f}）")
    print(f"  act  {statistics.mean(bd) - statistics.mean(ad):+.2f} 秒/场  "
          f"（t {_tstat(ad, bd):+.2f}）")
    print(f"\n「act」= `BotSeat.act` 那一段（含 decide 和动作映射）；"
          f"剩下的就是引擎 step 和四份 sync。")
    return 0


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 6
    with_meta = "--meta" in sys.argv
    full = "--full" in sys.argv

    #: 先热身一场并丢弃。**必须做**：不热身时最先跑的那一档会替后面所有档
    #: 背冷启动（dict 分配、分支预测、正则缓存），实测 `meld-only` 的每决策毫秒
    #: 反而比 `all` 高 20%——那不是层便宜，是第一档贵。
    t_warm = time.perf_counter()
    run_env.play_lineup(19900, {s: _cfg("meld-only") for s in range(4)})
    print(f"热身 {time.perf_counter() - t_warm:.1f} 秒（不计入）\n")

    cases = CORE + EXTRA if full else CORE
    if "--reverse" in sys.argv:
        #: 顺序敏感性的**对照**。如果倒过来跑就变成「后跑的快」，那说明
        #: 差异来自累积缓存（听牌/向听查表），不是层的成本——顺序无关才是层。
        cases = list(reversed(cases))
        print("（顺序已倒过来：先跑 all，最后跑 meld-only）\n")

    if "--paired" in sys.argv:
        #: **交替配对**：每一轮里依次跑 meld-only 和 all，用同一个种子。
        #:
        #: 为什么非这样不可：分块跑（先跑完 8 场 meld-only、再 8 场 all）时，
        #: 同一档在两轮之间能差 46%（off 3.43 与 2.35 ms/决策），比档间差还大。
        #: 那是 CPU 频率、缓存、后台进程的时间漂移，不是层。交替之后漂移被
        #: 平均到每一档上，配对差才干净。
        return _paired(n)

    print(f"每档 {n} 场半庄，单进程，种子 20000 起（步长 100）\n")
    rows = []
    for label, tier, extra in cases:
        cfg = _cfg(tier)
        seats = {s: cfg for s in range(4)}
        _ACC["t"] = 0.0
        _ACC["n"] = 0
        kyoku = dec = 0
        t0 = time.perf_counter()
        for i in range(n):
            r = run_env.play_lineup(20000 + 100 * i, seats, **extra)
            kyoku += r["n_kyoku"]
            dec += sum(s["decisions"] for s in r["seats"].values())
        wall = time.perf_counter() - t0
        rows.append((label, n, kyoku, wall, dec, _ACC["t"]))
        print(f"  {label:12s} {wall:6.2f} 秒  {kyoku:3d} 局  "
              f"{dec:6d} 决策", flush=True)

    if with_meta:
        from mjbot import meta
        logdir = ROOT / "artifacts" / "_bench_meta"
        logdir.mkdir(parents=True, exist_ok=True)
        for old in logdir.glob("meta-*.jsonl"):
            old.unlink()
        meta.configure(enable=True, log_path=str(logdir))
        cfg = _cfg("all")
        seats = {s: cfg for s in range(4)}
        _ACC["t"] = 0.0
        _ACC["n"] = 0
        kyoku = dec = 0
        t0 = time.perf_counter()
        for i in range(n):
            r = run_env.play_lineup(20000 + 100 * i, seats)
            kyoku += r["n_kyoku"]
            dec += sum(s["decisions"] for s in r["seats"].values())
        wall = time.perf_counter() - t0
        meta.configure(enable=False)
        rows.append(("all+MJ_META", n, kyoku, wall, dec, _ACC["t"]))
        nline = sum(len(p.read_text(encoding="utf-8").splitlines())
                    for p in logdir.glob("meta-*.jsonl"))
        print(f"  {'all+MJ_META':12s} {wall:6.2f} 秒  {kyoku:3d} 局  "
              f"{dec:6d} 决策  （日志 {nline} 行）", flush=True)

    #: 表格恒按「少开 → 多开」排，不管实际跑的顺序；基准恒是 `meld-only`。
    order = [c[0] for c in CORE + EXTRA]
    rows.sort(key=lambda r: order.index(r[0]))
    base = next((r[3] / r[1] for r in rows if r[0] == "meld-only"), 1.0)
    print("\n| 档位 | 场 | 局 | 墙钟 | 秒/场 | 相对 meld-only | 决策/场 | "
          "决策 ms | 决策占墙钟 | 引擎+桥接 秒/场 |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for label, m, ky, wall, dec, dtime in rows:
        spg = wall / m
        print(f"| {label} | {m} | {ky} | {wall:.1f} s | {spg:.2f} | "
              f"{spg / base:.2f}× | {dec / m:.0f} | "
              f"{dtime / max(dec, 1) * 1000:.2f} | "
              f"{dtime / wall:.0%} | {spg - dtime / m:.2f} |")

    print("\n「相对 meld-only」看的是场数成本倍数；「决策占墙钟」说明还剩多少空间——"
          "层之外的部分（引擎 step、四份 sync、桥接）省不掉。")
    print("东风那行是 `game_mode=1`：局数少一半左右，")
    print("所以「秒/场」不能和半庄直接比，「秒/局」可以。")
    for label, m, ky, wall, dec, dtime in rows:
        print(f"  {label:12s} {wall / max(ky, 1) * 1000:5.0f} 毫秒/局")
    return 0


if __name__ == "__main__":
    sys.exit(main())
