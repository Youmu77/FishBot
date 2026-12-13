#!/usr/bin/env python3
"""量「按牌型折算丢番」这条推理还值不值得标定：数据够不够、能不能分离出来。

    python tools/check/probe_lost_han_power.py 牌谱/meld_rows_oh.jsonl

## 要回答的问题

`MeldConfig.lost_han_shape` 开着时，`lost_han` 由 `potential.lost_han_if_opened`
按（立直 1 番 + 各项门清限定役 × 进度）算；关着时固定 1.0。

想标定它，得在人类牌谱里答一句：**控制了「剩几番」之后，丢番多的人还更不爱鸣吗**
（0.9.49 已经撞过一次墙：只放 `lost_han` 时 β = +0.699，方向反了）。

数据够不够，不看总行数，看**三件事**：

1. **门清候选里 `lost_han > 1` 的占比**——开关真正能改动的面。全是 1.0 的话，
   这个开关等于不存在，怎么标都是噪声。
2. **`lost_han` 和 `open_han` 的相关**——两者都反映「这手牌有几番」。
   相关到 0.9 以上，加十倍数据也分不开，只能靠更强的工具变量。
3. **按 `open_han` 分箱之后的组内离差**——这是唯一能识别 β 的信息量。
   `within/total` 越小，需要的样本越多（大约是 `1/within_ratio²` 倍）。

## 输出

前面三节是「诊断」，最后一节是「按这个口径能标到什么精度」：
组内离差 σ、每个候选对 β 的贡献（Fisher 信息）、要达到 t=2 需要的候选数。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(path: Path):
    """读 dump。返回 (门清行, 全部行数, 非门清行数)。"""
    menzen: list[dict] = []
    n_all = 0
    n_mz = 0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            n_all += 1
            if r.get("menzen"):
                n_mz += 1
                menzen.append(r)
    return menzen, n_all, n_mz


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def _var(xs, m=None):
    if len(xs) < 2:
        return 0.0
    m = _mean(xs) if m is None else m
    return sum((x - m) ** 2 for x in xs) / (len(xs) - 1)


def _pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return 0.0
    mx, my = _mean(xs), _mean(ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return 0.0
    return sxy / (sxx * syy) ** 0.5


def _quantiles(xs, qs=(0.05, 0.25, 0.5, 0.75, 0.95)):
    s = sorted(xs)
    if not s:
        return [0.0] * len(qs)
    return [s[min(len(s) - 1, int(q * (len(s) - 1) + 0.5))] for q in qs]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    paths = sys.argv[1:]
    if not paths:
        cand = ROOT / "牌谱" / "meld_rows_oh.jsonl"
        if not cand.exists():
            raise SystemExit("没给 dump 路径，默认的 牌谱/meld_rows_oh.jsonl 也不在")
        paths = [str(cand)]

    for path in paths:
        p = Path(path)
        if not p.is_absolute():
            p = ROOT / p
        print(f"\n## {p.name}")
        menzen, n_all, n_mz = _load(p)
        if not menzen:
            print("（没有门清的候选）")
            continue

        lh = [float(r["lh"]) for r in menzen]
        oh = [float(r["oh"]) for r in menzen]
        y = [int(r["y"]) for r in menzen]
        N = len(menzen)

        print(f"\n总候选 {n_all:,}，门清 {n_mz:,}（{n_mz / n_all:.1%}）")

        # ── 一、开关能改动的面 ────────────────────────────
        exactly1 = sum(1 for v in lh if v <= 1.0 + 1e-9)
        over1 = N - exactly1
        over2 = sum(1 for v in lh if v > 2.0)
        over3 = sum(1 for v in lh if v > 3.0)
        q = _quantiles(lh)
        print("\n### 一、`lost_han` 的分布（门清候选）\n")
        print(f"- 恰好 1.0（只算立直）：**{exactly1:,}**（{exactly1 / N:.1%}）")
        print(f"- > 1.0（真的会多丢）：**{over1:,}**（{over1 / N:.1%}）")
        print(f"- > 2.0：{over2:,}（{over2 / N:.1%}）　> 3.0：{over3:,}（{over3 / N:.1%}）")
        print(f"- 分位 5/25/50/75/95："
              f"{q[0]:.2f} / {q[1]:.2f} / {q[2]:.2f} / {q[3]:.2f} / {q[4]:.2f}")
        print(f"- 均值 {_mean(lh):.3f}，标准差 {_var(lh) ** 0.5:.3f}")

        # ── 二、和 open_han 的共线 ────────────────────────
        r_pearson = _pearson(lh, oh)
        print("\n### 二、和 `open_han` 的共线\n")
        print(f"- Pearson r = **{r_pearson:.3f}**（r² = {r_pearson ** 2:.3f}）")
        print("\n| `open_han` 桶 | 候选数 | `lost_han` 均值 | 标准差 |")
        print("|---|---|---|---|")
        buckets = [(0.0, 0.5), (0.5, 1.5), (1.5, 2.5), (2.5, 3.5),
                   (3.5, 5.0), (5.0, 99.0)]
        for lo, hi in buckets:
            sub = [float(r["lh"]) for r in menzen if lo <= float(r["oh"]) < hi]
            if not sub:
                continue
            print(f"| [{lo}, {hi}) | {len(sub):,} | {_mean(sub):.2f} | "
                  f"{_var(sub) ** 0.5:.2f} |")

        # ── 三、组内离差（唯一能识别 β 的信息）────────────
        #: 分箱维度取「会进模型的那几个」：副露数、向听、open_han 半档。
        #: `open_han` 用 0.5 一档——再细就每个箱子只剩几个点，组内方差估不准。
        groups: dict[tuple, list[float]] = {}
        for r in menzen:
            key = (int(r["n"]), int(r["sh"]),
                   round(float(r["oh"]) * 2) / 2.0)
            groups.setdefault(key, []).append(float(r["lh"]))

        total_var = _var(lh)
        ss_within = 0.0
        n_within = 0
        for vals in groups.values():
            if len(vals) < 2:
                continue
            ss_within += _var(vals) * (len(vals) - 1)
            n_within += len(vals) - 1
        within_var = ss_within / n_within if n_within else 0.0
        print("\n### 三、按 (副露数, 向听, `open_han` 半档) 分箱后的组内离差\n")
        print(f"- 分组数 {len(groups):,}，组内自由度 {n_within:,}")
        print(f"- 总方差 {total_var:.3f}（σ {total_var ** 0.5:.3f}），"
              f"**组内方差 {within_var:.3f}（σ {within_var ** 0.5:.3f}）**")
        print(f"- `within/total` = **{within_var / total_var:.1%}**"
              if total_var > 0 else "（总方差为 0）")

        # ── 四、按这个口径能标到什么精度 ──────────────────
        #: logistic 回归里 β 的 Fisher 信息近似 `N × Var(x) × p(1-p)`，
        #: 这里 `x` 是「组内离差化之后的 lost_han」，所以用 within_var。
        #: 要把 `lost_han` 的系数标到 t=2，需要的信息量就是 4 个 Var(β)。
        base = sum(y) / N
        pv = base * (1 - base)
        if within_var > 0 and pv > 0:
            per_row = within_var * pv
            need = 4.0 / per_row
            se_coef = 1.0 / (N * per_row) ** 0.5
            print("\n### 四、按这个口径能标到什么精度\n")
            print(f"- 门清候选的鸣牌率 {base:.1%}（`p(1-p)` = {pv:.4f}）")
            print(f"- 每个候选对 β 的 Fisher 信息 ≈ within_var × p(1-p) = {per_row:.5f}")
            print(f"- 现有 {N:,} 个候选 → β 的标准误 ≈ **{se_coef:.4f}**"
                  f"（`lost_han` 的 σ 是 {within_var ** 0.5:.2f}）")
            print(f"- 要 t=2 需要 ≈ **{need:,.0f}** 个门清候选"
                  f"（现在 {N:,}，{N / need:.1%}）")
        else:
            print("\n组内方差为 0——**这个口径标不出来**，`lost_han` 完全被分箱变量决定。")

    return 0


if __name__ == "__main__":
    sys.exit(main())
