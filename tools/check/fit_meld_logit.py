"""用 logistic 回归从人类牌谱的鸣牌候选里解出 `MeldConfig` 各项的**相对成本**。

    python tools/check/fit_meld.py --n 12702 --dump 牌谱/meld_rows.jsonl
    python tools/check/fit_meld_logit.py 牌谱/meld_rows.jsonl

## 模型

一个候选鸣不鸣，模型那边是

    V = d_speed·w_s + d_points/1000·w_p + d_safety·w_sf − cost − penalty·level ≥ 0

把它看成「Δ 要盖过 cost」，并假设同一分桶里 Δ 的分布近似 logistic（位置 μ、尺度 s），
那么

    logit p = (μ − cost) / s

对特征做线性展开，就得到**可估的形式**：

    logit p = β₀ + β_n[n_melds] + β_sh[shanten] + β_turn·turn + β_d[dora] + …

于是 **`−β / s` 就是那一格的成本**（s 是未知尺度，所以只解出相对值，
最后用 `route_cost_by_count[1]` 的绝对量级去定标）。

## 为什么要回归，不能直接用分桶率

分桶率被别的维度混着。最明显的一条：**人类晚巡更不爱鸣**（19.4% → 10.2%），
但晚巡「能鸣的牌」本身也不同（手牌已经定型，鸣了收益小）。只有控制了副露数、
向听、宝牌之后，turn 的系数才是「同样的局面，晚一巡愿不愿意鸣」。

## 特征

    n_melds   0/1/2/3（基准 0）        → route_cost_by_count
    shanten   0..5+（基准 0=听牌）      → route_cost_progress
    turn      连续                      → route_decay_per_turn
    dora      0/1/2/3+（基准 0）        → route_cost_dora_relief
    threat    0/1                       → defend_penalty
    chi       0/1（1 = 这个候选是吃）    → allow_chi / pon_requires_yakuhai
    tdora     0/1（被鸣的牌是宝牌）      → points_delta（不是成本项，作对照）

控制项（**不是成本**，加它们是为了让上面那些系数干净）：

    lost_han  门清鸣掉丢几番              → **只作假设检验**（见下）
    open_han  门清鸣掉还剩几番            → open_han_weight 的乘子
    n_yaku    副露后仍成立的役种个数
    eff       鸣之前那手牌的有效牌枚数     → 「不鸣继续摸」的期权价值
    dsh       鸣完向听降几档              → d_speed 的代理

**`lost_han` 和 `open_han` 必须一起进模型。** 只放前者时它被迫兼任收益：好牌
（混一色 / 平和）既丢得多又确实值得鸣，系数会翻正（2026-12-09 00:57，β = +0.699），
和「丢番是成本」完全相反。补上后者之后 β(lost_han) 才回到负号。

`menzen` 不进模型——它和 `n_melds == 0` 完全共线。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

NAMES = (["截距"]
         + [f"n_melds={k}" for k in (1, 2, 3)]
         + [f"shanten={k}" for k in (1, 2, 3, 4, 5)]
         + ["turn"]
         + [f"dora={k}" for k in (1, 2, 3)]
         + ["threat", "chi", "tdora"]
         + ["lost_han", "open_han", "n_yaku", "eff", "dsh"])


def feats(r: dict) -> list[float]:
    n = min(max(r["n"], 0), 3)
    sh = min(max(r["sh"], 0), 5)
    d = min(max(r["dora"], 0), 3)
    f = [1.0]
    f += [1.0 if n == k else 0.0 for k in (1, 2, 3)]
    f += [1.0 if sh == k else 0.0 for k in (1, 2, 3, 4, 5)]
    f.append(float(min(r["turn"], 18)))
    f += [1.0 if d == k else 0.0 for k in (1, 2, 3)]
    f.append(float(r["threat"]))
    f.append(1.0 if r["kind"] == "chi" else 0.0)
    f.append(float(r["tdora"]))
    #: 门清手牌鸣掉会丢几番（0~4）。只在 `n_melds=0` 时非零——它问的是
    #: 「门清内部，丢番多的手牌是不是更不爱鸣」，不是「门清 vs 副露」。
    f.append(float(min(r.get("lh", 0.0), 4.0)))
    #: 鸣掉之后**还剩**几番（0~8）。**`lost_han` 不能单独进模型。** 只有它时
    #: 它被迫兼任收益：好牌（混一色 / 平和）既丢得多又确实值得鸣，系数会翻正
    #: （2026-12-09 00:57，β = +0.699）。补上这一半后 β(lh) = −0.058、
    #: β(oh) = +1.190（2026-12-09 01:10，2.4 万候选的快检）。
    f.append(float(min(r.get("oh", 0.0), 8.0)))
    #: 副露后仍成立的**役种个数**（进度 ≥ 0.5 的项）。`open_han` 的布尔对照：
    #: 番数多不一定有役，有役才是「鸣了不会无役」的必要条件。
    f.append(float(min(r.get("nv", 0), 4)))
    #: 鸣之前那手牌的**有效牌枚数**。这是「不鸣、继续摸牌」的价值：有效牌越多，
    #: 不鸣的期权越大。少了它，`lost_han` 会替它背一部分解释力。
    #: 2026-12-09 01:04 实测：加它 R² 0.2323 → 0.2475，β = −0.032（方向对）。
    f.append(float(r.get("eff", 0)))
    #: 鸣完向听降几档。**必须和 `lost_han` 一起进模型**：丢番多的手牌往往牌型
    #: 更好、鸣下去降得多，不控制它，`lost_han` 会把 `d_speed` 的效应吸走
    #: （2026-12-09 00:57 实测：不控制时 β(lh) = +0.320）。
    f.append(float(min(max(r.get("dsh", 0), -2), 2)))
    return f


def fit(X: np.ndarray, y: np.ndarray, lam: float = 1e-6, iters: int = 60):
    """IRLS。`lam` 是 L2，只加在非常数项上。返回 `(beta, se)`。

    `se` 取最后一步的 `H⁻¹` 对角线——IRLS 收敛时它就是 logistic 回归的
    协方差矩阵（带 L2 的那版）。**必须给出来**：`lost_han` 这种系数会落在
    ±0.1 量级，没有误差棒就分不清「真的没有成本」和「样本不够」。
    """
    p = X.shape[1]
    beta = np.zeros(p)
    pen = np.full(p, lam)
    pen[0] = 0.0
    H = np.eye(p)
    for _ in range(iters):
        eta = X @ beta
        mu = 1.0 / (1.0 + np.exp(-eta))
        w = np.maximum(mu * (1.0 - mu), 1e-9)
        grad = X.T @ (y - mu) - pen * beta
        H = X.T @ (X * w[:, None]) + np.diag(pen)
        step = np.linalg.solve(H, grad)
        beta += step
        if np.max(np.abs(step)) < 1e-9:
            break
    se = np.sqrt(np.diag(np.linalg.inv(H)))
    return beta, se


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else r"牌谱/meld_rows.jsonl"
    rows = [json.loads(l) for l in Path(path).open(encoding="utf-8")]
    print(f"{len(rows):,} 条候选\n")

    X = np.array([feats(r) for r in rows], dtype=np.float64)
    y = np.array([r["y"] for r in rows], dtype=np.float64)
    print(f"鸣牌率 {y.mean():.2%}\n")

    beta, se = fit(X, y)
    eta = X @ beta
    mu = 1.0 / (1.0 + np.exp(-eta))
    # 伪 R²（McFadden）
    ll1 = float(np.sum(y * np.log(mu + 1e-12) + (1 - y) * np.log(1 - mu + 1e-12)))
    p0 = y.mean()
    ll0 = float(np.sum(y * np.log(p0) + (1 - y) * np.log(1 - p0)))
    print(f"McFadden R² = {1 - ll1 / ll0:.4f}（0.02~0.1 就算有信息，这是行为数据不是物理）\n")

    print("| 特征 | 系数 β | 标准误 | z = β/SE | 折成本 −β（相对） | 相对基准 |")
    print("|---|---|---|---|---|---|")

    # 成本 = −β；基准取「最小的 −β」归一
    costs = -beta
    base_idx = 0
    for i, nm in enumerate(NAMES):
        mark = ""
        if i == 0:
            mark = "**0**"
        if nm == "chi":
            mark = "—（形态项，不是成本）"
        elif nm == "tdora":
            mark = "—（打点项，不是成本）"
        elif nm == "lost_han":
            mark = "—（成本乘子，见下）"
        elif nm in ("open_han", "n_yaku", "eff"):
            mark = "—（控制项，不是成本）"
        elif nm == "dsh":
            mark = "—（d_speed 代理，不是成本）"
        z = beta[i] / se[i] if se[i] > 0 else 0.0
        print(f"| `{nm}` | {beta[i]:+.3f} | {se[i]:.3f} | {z:+.1f} | "
              f"{costs[i]:+.3f} | {mark} |")

    # 各维度内部归一化（把「最小那一格」当 1.0）
    print("\n### 各维度内部：成本 = −β，除以本维度最小值\n")
    groups = {
        "route_cost_by_count（基准 n_melds=0）": ([0] + list(range(1, 4)), None),
        "route_cost_progress（基准 shanten=0）": ([0] + list(range(4, 9)), None),
        "dora（基准 dora=0）": ([0] + list(range(10, 13)), None),
    }
    for title, (idxs, _) in groups.items():
        vals = [costs[i] for i in idxs]
        base = costs[idxs[0]]
        print(f"**{title}** —— 相对 n/s/d = 0 的增量成本")
        for i, v in zip(idxs, vals):
            delta = v - base
            print(f"  - `{NAMES[i]}`：{delta:+.3f}")
        print()

    print("### 绝对量级怎么定\n")
    print("`β` 只给相对值（尺度 s 未知）。定标办法：把 `route_cost_by_count[1]`")
    print("（一副露，最便宜那一格）按现有 0.5 保留，其余按比例缩放：")
    print()
    n_costs = [costs[0]] + [costs[i] for i in (1, 2, 3)]
    lo = min(n_costs)
    scaled = [(c - lo) * 0.5 / 0.0 if False else (c - lo) for c in n_costs]
    print(f"  n_melds 四格成本（−β）：{[f'{c:.3f}' for c in n_costs]}")
    print(f"  减去最小值后：{[f'{c:.3f}' for c in scaled]}")
    print()
    print("（第四格 4 副露没有候选，沿用第三格。）")


if __name__ == "__main__":
    main()
