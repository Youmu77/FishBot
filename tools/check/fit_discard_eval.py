"""对比「现役 `Weights`」和「拟合 β」在人类弃牌上的准确率。

    python tools/check/fit_discard_eval.py 牌谱/discard_fit_full.npz

数据是 `fit_discard.py --out` 存的 npz（`Xf` 扁平候选、`off` 选择集边界、`y` 标签）。
**这是拟合用的同一批数据，所以数字偏乐观**——真正的验证要留出集，见文末。

两个模型：

    现役   `rule.DEFAULT_WEIGHTS`：eff 0.132 / struct 0.356 / yaku 0.101 /
           tsumogiri 1.100 / dora −1.645 / red −4.857 / safety 1.773 + 三张表
    拟合   条件 logit 解出来的 β

口径：每个选择集里取打分最高的一行，和人类实际打的那张比。
**并列算对**——`score_option` 常有并列（两张牌 eff 一样），取第一个会低估。
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot.rule import DEFAULT_WEIGHTS as W          # noqa: E402

DIM = 36


def current_beta() -> np.ndarray:
    v = np.zeros(DIM)
    v[0] = W.eff
    v[1] = W.struct
    v[2] = W.yaku
    v[3] = W.tsumogiri
    # 旧 36 维格式只有一个 dora 槽；这里放 14 档表的均值，仅供老工具对照。
    v[4] = float(np.mean([x for x in W.dora if x]))
    v[5] = W.red
    v[6] = -W.safety                     # 打分里是 `score -= safety * max(danger)`
    v[7:23] = list(W.kind)[:16]
    v[23:33] = list(W.kind_n)[:10]
    v[33:36] = list(W.suit)[:3]
    return v


def accuracy(Xf, off, y, beta, *, tie_ok: bool = True):
    """每个选择集取打分最高的一行，看人类那张在不在里面。

    **并列判据用相对容差**：`score_option` 常有精确并列（两张牌 eff 一样），
    但浮点加法之后差几个 ulp。原来写成 `seg == mx - 1e-12` 是错的——`mx - 1e-12`
    比 `mx` 小一大截（1e-12 早超出 5.8 这个量级的 ulp），一个都匹配不上，
    准确率直接算成 0%。
    """
    s = Xf @ beta
    starts = off[:-1]
    n = len(y)
    hit = 0
    ties = 0
    for i in range(n):
        a, b = off[i], off[i + 1]
        seg = s[a:b]
        mx = seg.max()
        tol = 1e-9 * max(1.0, abs(float(mx)))
        best = np.flatnonzero(seg >= mx - tol)
        if len(best) > 1:
            ties += 1
        if y[i] in best:
            hit += 1
    return hit / n, ties / n


def main() -> None:
    zp = sys.argv[1] if len(sys.argv) > 1 else r"牌谱/discard_fit_full.npz"
    d = np.load(zp)
    Xf, off, y, beta = d["Xf"], d["off"], d["y"], d["beta"]
    n = len(y)
    print(f"{zp}\n选择集 {n:,}，候选 {Xf.shape[0]:,}，"
          f"平均 {Xf.shape[0] / n:.2f} 个/集\n")

    cur = current_beta()

    def show(name, b):
        acc, ties = accuracy(Xf, off, y, b)
        print(f"  {name:8s} 准确率 **{acc:.2%}**   并列集 {ties:.1%}")
        return acc

    print("| 模型 | 准确率 | 并列 |")
    print("|---|---|---|")
    for name, b in (("现役", cur), ("拟合", beta)):
        acc, ties = accuracy(Xf, off, y, b)
        print(f"| {name} | **{acc:.2%}** | {ties:.1%} |")

    print("\n上界参考：随机猜基线 = "
          f"{-1 / 0:.0f}" if False else "")
    u = 1.0 / (Xf.shape[0] / n)
    print(f"随机猜约 {u:.1%}。")

    print("\n### 逐项对比（拟合 − 现役）\n")
    names = (["eff", "struct", "yaku", "tsumogiri", "dora", "red", "max(danger)"]
             + [f"kind[{k}]" for k in range(16)]
             + [f"kind_n[{k}]" for k in range(10)]
             + ["suit[0]", "suit[1]", "suit[2]"])
    print("| 项 | 现役 | 拟合 | 差 |")
    print("|---|---|---|---|")
    for i, nm in enumerate(names):
        if abs(cur[i]) < 1e-9 and abs(beta[i]) < 1e-9:
            continue
        print(f"| `{nm}` | {cur[i]:+.4f} | {beta[i]:+.4f} | {beta[i]-cur[i]:+.4f} |")

    print("\n**注意**：这是在同一批拟合数据上算的，拟合那边天然占便宜。")
    print("要判断「换上去会不会更好」，得留出验证集——`fit_discard.py` 目前")
    print("没做 train/holdout 拆分，这是下一步。")


if __name__ == "__main__":
    main()
