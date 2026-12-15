"""标定 `meld.MeldConfig().eff_to_speed` 和 `EFF_WEIGHT_BY_SHANTEN`。

    python tools/check/fit_eff_speed.py

## 为什么不用牌谱回归

「鸣不鸣」的回归确实能解出进张的斜率，但**它对应的不是模型里那一项**。
模型里进张只在**向听不变**时才进 `d_speed`（`speed_gain` 的那个分支：
降了向听，进张必然收窄，那是代价不是损失）。而牌谱里绝大多数鸣牌**会降向听**，
回归解出来的斜率混着「降向听本身的收益」，直接拿去当 `EFF_TO_SPEED` 会系统性偏高。

想干净地回归，得在每个候选上模拟「鸣完 + 挑一张打 + 再数进张」——
481k 候选 × 14 张打牌 × 34 种摸牌，量级跑不动。

## 所以用和率表算

`EFF_TO_SPEED` 的语义是「**同向听**下，多一张有效牌值多少 `d_speed`」。
而 `winrate.speed_delta` 给的是 `SPEED_SCALE × Δlogit(P)`，P 里 `eff` 已经通过
幂律生效。两条路表达的是**同一件事**——差别只在旧口径是线性近似。

那就直接问和率表：在典型点上，`eff → eff+1` 让 `d_speed` 涨多少？

    marginal(s) = SPEED_SCALE × [logit P(s, eff+1) − logit P(s, eff)]

这就是 `EFF_TO_SPEED × EFF_WEIGHT_BY_SHANTEN[s]` 应当等于的量。它零成本、
不依赖新数据、而且**和 `MJ_WINRATE_SPEED=0` 的回退口径天然自洽**：
回退的时候，行为在典型点上与和率口径重合。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot import meld, winrate                    # noqa: E402

#: 巡目代表值。每段各取一个中点，用来看边际随巡目的稳定性。
#: 2026-12-11 跟着 `winrate.TURN_EDGES` 从 4 档改成 7 档。
TURNS = (2, 5, 7, 9, 11, 13, 17)
TURN_NAME = ("1~3巡", "4~6巡", "7~8巡", "9~10巡", "11~12巡", "13~14巡", "15+巡")


def marginal(shanten: int, turn: int, step: int = 1) -> float:
    """同向听下多摸到 `step` 张有效牌，`d_speed` 涨多少。"""
    eff = winrate.TYPICAL_EFF[min(shanten, len(winrate.TYPICAL_EFF) - 1)]
    p0 = winrate.prob(shanten, eff, turn)
    p1 = winrate.prob(shanten, eff + step, turn)
    return winrate.SPEED_SCALE * (winrate.logit(p1) - winrate.logit(p0))


#: 拟合窗口：`eff` 偏离典型值多远还在拟合范围内。
#:
#: **用相对范围，不用固定张数。** 各向听的 `eff` 量级差很多（听牌典型 6 枚、
#: 四向听 34 枚），固定 ±8 会让听牌那一档伸进 `EFF_RATIO_CAP` 的封顶区
#: （eff=14 时和率已经被夹到 1.0），斜率被压平。
#:
#: 也不用「典型点上的导数」——那个数在听牌档是 0.73，直接当线性系数的话，
#: `EFF_DIFF_CAP` 处会算出一个盖过向听推进的 `d_speed`。线性近似只在**局部**
#: 成立，所以按相对范围取平均斜率。
FIT_SPAN_REL = 0.5


def _span(shanten: int) -> int:
    typical = winrate.TYPICAL_EFF[min(shanten, len(winrate.TYPICAL_EFF) - 1)]
    return max(2, round(typical * FIT_SPAN_REL))


def slope(shanten: int, turn: int) -> float:
    """在 `典型 eff ± FIT_SPAN_REL` 的窗口上，过原点最小二乘拟合斜率。

    模型那一项是 `diff × EFF_TO_SPEED × W`，`diff` 就是这里的 Δ。所以拟合
    「`y = SPEED_SCALE×Δlogit` 对 Δ」的斜率，等价于问：这段区间里平均下来，
    每多一张有效牌值多少。
    """
    eff0 = winrate.TYPICAL_EFF[min(shanten, len(winrate.TYPICAL_EFF) - 1)]
    p0 = winrate.prob(shanten, eff0, turn)
    span = _span(shanten)
    num = den = 0.0
    for d in range(-span, span + 1):
        if d == 0:
            continue
        p1 = winrate.prob(shanten, eff0 + d, turn)
        y = winrate.SPEED_SCALE * (winrate.logit(p1) - winrate.logit(p0))
        num += d * y
        den += d * d
    return num / den if den else 0.0


def main() -> None:
    print(f"## 和率表里「多一张有效牌」值多少 `d_speed`\n")
    print(f"口径：在典型 eff 的 ±{FIT_SPAN_REL:.0%} 窗口里，"
          f"对 `SPEED_SCALE × Δlogit(P)` 拟合过原点的斜率"
          f"（`SPEED_SCALE = {winrate.SPEED_SCALE}`）。\n")
    print("| 向听 | 典型 eff | " + " | ".join(TURN_NAME) + " |")
    print("|---|---|" + "---|" * len(TURNS))
    for s in range(len(winrate.WIN_TABLE)):
        cells = []
        for t in TURNS:
            p0 = winrate.prob(s, winrate.TYPICAL_EFF[s], t)
            cells.append(f"{slope(s, t):.4f}" if p0 > winrate.P_EPS else "—")
        print(f"| {s} | {winrate.TYPICAL_EFF[s]} | " + " | ".join(cells) + " |")
    print("\n`—` 表示那一格表值已经低到 `P_EPS`，`eff` 怎么变 `logit` 都不动"
          "（5 向听那行只有第一段有非零值）。\n")

    #: 取中间四段（4~12 巡）——决策最密。表值夹死的那几格跳过，不然会被算成 0。
    turns_use = (5, 7, 9, 11)
    w = meld.MeldConfig().eff_weight_by_shanten
    marg = {}
    for s in range(len(w)):
        vals = [slope(s, t) for t in turns_use
                if winrate.prob(s, winrate.TYPICAL_EFF[s], t) > winrate.P_EPS]
        marg[s] = sum(vals) / len(vals) if vals else 0.0

    print("## 建议值\n")
    print(f"模型现在用 `EFF_WEIGHT_BY_SHANTEN = {w}`、"
          f"`EFF_TO_SPEED = {meld.MeldConfig().eff_to_speed}`。\n")
    print("| 向听 | 拟合斜率 | 现在 `EFF_TO_SPEED×W` | 差 |")
    print("|---|---|---|---|")
    for s in range(len(w)):
        cur = meld.MeldConfig().eff_to_speed * w[s]
        r = f"×{marg[s] / cur:.2f}" if cur else "—"
        print(f"| {s} | {marg[s]:.4f} | {cur:.4f} | {r} |")

    #: 只标 `EFF_TO_SPEED` 一个标量、保留 W 的形状（W 还被 `kan_draw_bonus` 共用，
    #: 动它会连带改杠的行为，那是另一件事）。最小二乘意义下最贴合的缩放。
    num = sum(marg[s] * w[s] for s in range(len(w)))
    den = sum(w[s] * w[s] for s in range(len(w)))
    fitted = num / den
    print("\n**只动 `EFF_TO_SPEED`、保留 W 形状**的最小二乘解：\n")
    print(f"    EFF_TO_SPEED = Σ(斜率×W) / Σ(W²) = {num:.4f} / {den:.4f} = "
          f"**{fitted:.4f}**（现值 {meld.MeldConfig().eff_to_speed}）\n")

    ideal = ([marg[s] / marg[1] if marg.get(1) else 0.0 for s in range(len(w))])
    print("若 W 可以自由选，理想形状（归一化到 1 向听）是：\n")
    print(f"    {tuple(round(x, 2) for x in ideal)}\n")
    print("但 `EFF_WEIGHT_BY_SHANTEN` 还被 `act.py` 的 `kan_draw_bonus` 共用"
          "（杠本来就有「多摸一张」的补偿），换掉会连带改杠率。\n")

    print("## 读数\n")
    print(f"- 现在「多 1 张有效牌」在听牌档值 {meld.MeldConfig().eff_to_speed * w[0]:.3f}、"
          f"四向听值 {meld.MeldConfig().eff_to_speed * w[-1]:.3f}；和率表给的是 "
          f"{marg[0]:.3f} / {marg[len(w) - 1]:.3f}。")
    print(f"- 按 `EFF_DIFF_CAP = {meld.MeldConfig().eff_diff_cap}` 封顶算，新值下极端局面最多 "
          f"±{fitted * w[0] * meld.MeldConfig().eff_diff_cap:.1f} 分 `d_speed`"
          f"（听牌档；现在 ±{meld.MeldConfig().eff_to_speed * w[0] * meld.MeldConfig().eff_diff_cap:.1f}），"
          f"向听推进最高 {max(meld.MeldConfig().speed_by_shanten):.1f}——"
          f"{'仍在同量级以内' if fitted * w[0] * meld.MeldConfig().eff_diff_cap <= max(meld.MeldConfig().speed_by_shanten) else '会盖过向听推进，得同时收 CAP'}。")
    print("- 这个参数**默认不生效**：`winrate.meld_speed` 开着时鸣牌走和率差分，"
          "`EFF_TO_SPEED` 只在 `MJ_WINRATE=0` 或 `MJ_WINRATE_SPEED=0` 的回退路径上"
          "起作用；另有一条是**杠**（`act.py` 不传 `turn`，永远走旧口径）。")


if __name__ == "__main__":
    main()
