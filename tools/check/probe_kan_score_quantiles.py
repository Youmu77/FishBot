"""加杠**机会**的估值分布，按向听拆开，从 P5 起每 5% 一个点。

    python tools/check/probe_kan_score_quantiles.py 120

## 为什么需要这个

`sweep_kan_threshold.py` 只能回答「门槛调到 X，杠率是多少」。但门槛是**一个数**，
而杠率要同时对上人类的分层（加杠 2 向听 28%、3 向听 24%）。要看「把门槛放在
哪个分位上，等于放行百分之多少的机会」，得先知道估值本身的分布。

**这两个向听的分位就是门槛的候选位置**：门槛落在 2 向听的 P72，就意味着 2 向听
有 72% 的机会通过。

## 口径

- 样本 = 每一次「规则允许加杠」的候选，**包括最后没杠的那些**——只看杠了的有
  幸存者偏差，门槛会标反
- 分数取 `should_meld` 的 `score`（`MeldDecision.score`），不是 `MeldValue` 的
  原始三维：`should_meld` 里还有 `defend_penalty × level` 那一刀，门槛比的是它
- **门槛不参与**：`score` 与门槛无关（门槛只决定过不过），所以固定跑默认
  配置即可，扫出来的分布对任何门槛都成立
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

#: 从 P5 起，5% 一档，到 P100。
_STEPS = tuple(range(5, 101, 5))


def _init(no_risk: bool = False) -> None:
    """包一层 `should_meld`，把杠候选的 (种类, 向听) → 分数全记下来。

    **必须包 `should_meld` 而不是 `_kan_option`**：`_kan_option` 里逐个候选算分、
    当场判门槛，外边拿不到中间值；而 `should_meld` 对每个候选都调一次，能看见
    全部分数（含被门槛挡掉的那些）。

    `should_meld` 也是吃碰的入口，所以按 `ctx.meld_kind` 过滤，只留两种杠。

    `no_risk=True` 时把 `kakan_risk_pts` 置 0——用户要看「不考虑开杠风险」时
    三种杠的原始分布。它对暗杠本来就没影响（那一项只挂在加杠上），所以这一档
    主要干净地露出加杠。
    """
    from mjbot import act, meld

    if no_risk:
        meld.configure(kakan_risk_pts=0.0)

    orig = act.should_meld

    def wrapper(v, ctx, cfg=None, level=0.0):
        d = orig(v, ctx, cfg, level)
        if ctx.meld_kind in ("ankan", "kakan"):
            #: 分数本身要留样本，不能只计数——分位数用的是值，不是直方图。
            key = ctx.shanten_before if ctx.shanten_before is not None else -1
            act._KAN_SCORES.setdefault(
                (ctx.meld_kind, key), []).append(d.score)
        return d

    act.should_meld = wrapper


def _work(seed: int) -> dict:
    import run_env

    from mjbot import act

    act._KAN_SCORES = {}
    run_env.play_one(seed)
    return {k: list(v) for k, v in act._KAN_SCORES.items()}


def _quantile(xs: list[float], p: float) -> float:
    """线性插值分位数。`statistics.quantiles` 要 n >= 2 且切成 n 段，
    这里要的是「P5、P10……」这种任意点，自己算更直接。
    """
    s = sorted(xs)
    if not s:
        return float("nan")
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * p / 100.0
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    no_risk = "no-risk" in sys.argv
    seeds = seed_list(n)
    workers = min(16, n, os.cpu_count() or 1)
    print(f"{n} 场，{workers} 进程，seed {seeds[0]}~{seeds[-1]}"
          + ("，**kakan_risk_pts 置 0**" if no_risk else "") + "\n")

    merged: dict[tuple[str, int], list[float]] = {}
    with ProcessPoolExecutor(max_workers=workers, initializer=_init,
                             initargs=(no_risk,)) as ex:
        for part in ex.map(_work, seeds):
            for k, xs in part.items():
                merged.setdefault(k, []).extend(xs)

    #: 用户要的是加杠那两个向听，暗杠一并报出来做对照——同一个分母口径，
    #: 看「为什么加杠要拆门槛」时用得上。
    rows = []
    for kind in ("kakan", "ankan"):
        for s in range(0, 5):
            xs = merged.get((kind, s), [])
            if not xs:
                continue
            name = "听牌" if s == 0 else f"{s} 向听"
            rows.append((kind, name, xs))
            print(f"{kind} {name}: {len(xs)} 个机会")
    print()

    print("| 分位 | " + " | ".join(r[1] for r in rows) + " |")
    print("|---" * (len(rows) + 1) + "|")
    for p in _STEPS:
        cells = " | ".join(f"{_quantile(r[2], p):+.3f}" for r in rows)
        print(f"| P{p} | {cells} |")

    #: **分位表会骗人，这一节是解药。** 加杠的 V 里，`kan_draw_bonus ×
    #: KAN_DRAW_BY_SHANTEN` 那一项在每个向听上是常数，所以同一向听的大量候选
    #: 分数**完全相同**。这时候「P70 = −0.008」不代表分布连续推进到那里，而是
    #: 「−0.008 这个值本身占了 70% 以上的样本」——门槛卡在它左右一格，通过率
    #: 就会从 0% 跳到 70%。`sweep` 里 −0.15 → −0.20 从 19.8% 跳到 41.7% 就是它。
    print("\n### 分布集中度（分辨率的来源）\n")
    print("| 向听 | 机会 | 不同取值 | 最常见的三个值（占比） |")
    print("|---|---|---|---|")
    for kind, name, xs in rows:
        c = Counter(round(x, 3) for x in xs)
        top = "、".join(f"{v:+.3f}×{n}（{n / len(xs):.0%}）"
                        for v, n in c.most_common(3))
        print(f"| {name} | {len(xs)} | {len(c)} | {top} |")

    print("\n负值 = V 判它不划算。门槛落在哪个分位，就等于放行到哪个分位；"
          "但「不同取值」只有个位数时，分位几乎不可用——门槛只有关卡在那一格上"
          "和卡在它上面两种可能。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
