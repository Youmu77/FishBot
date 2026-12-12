# -*- coding: utf-8 -*-
"""诊断：`yaku` 这一项在人类打牌数据里有多少信息量。

做法是条件 logit 的「逐项剔除」：用拟合好的 beta，比较
    全模型 / 去掉 yaku / 只留 yaku
的 log-likelihood。差值就是那一项贡献的信息量。

人类数据只能回答「人类打牌时这一项有多重要」，**不能回答「这个量算得对不对」**
——那是另一件事，要拿实际和牌点数验。这里先把第一件说清。
"""
import numpy as np
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

NAMES = (["eff", "struct(shape)", "yaku", "tsumogiri", "dora", "red",
          "safety(-)"] + [f"kind[{k}]" for k in range(16)]
         + [f"kind_n[{k}]" for k in range(10)] + ["suit[0]", "suit[1]", "suit[2]"])
IDX_YAKU = 2


def loglik(Xf, off, y, beta):
    s = Xf @ beta
    starts = off[:-1]
    n = len(starts)
    mx = np.maximum.reduceat(s, starts)
    e = np.exp(s - np.repeat(mx, np.diff(off)))
    seg = np.add.reduceat(e, starts)
    #: `y` 是「选中项在组内的偏移」，不是 one-hot（见 `fit_discard.fit`）。
    pick = starts + y
    return float(np.sum(s[pick] - mx - np.log(seg)) / n)


def main() -> int:
    for path in ("牌谱/discard_fit_v3.npz", "牌谱/discard_fit_v2.npz"):
        with np.load(path) as z:
            Xf, off, y, beta = z["Xf"], z["off"], z["y"], z["beta"]
        n_sets = len(off) - 1
        print("=" * 66)
        print(f"{path}：{n_sets} 个决策组，{len(Xf)} 个候选")
        print("=" * 66)

        full = loglik(Xf, off, y, beta)

        b_no = beta.copy()
        b_no[IDX_YAKU] = 0.0
        no_yaku = loglik(Xf, off, y, b_no)

        b_only = np.zeros_like(beta)
        b_only[IDX_YAKU] = beta[IDX_YAKU]
        only_yaku = loglik(Xf, off, y, b_only)

        b_eff = np.zeros_like(beta)
        b_eff[0] = beta[0]
        only_eff = loglik(Xf, off, y, b_eff)

        base = float(np.mean(-np.log(np.diff(off))))
        print(f"  每组 log-likelihood（越高越好）")
        print(f"    瞎猜（1/候选数）        {base:+.4f}")
        print(f"    只留 yaku 一项          {only_yaku:+.4f}")
        print(f"    只留 eff 一项           {only_eff:+.4f}")
        print(f"    全模型                  {full:+.4f}")
        print(f"    去掉 yaku 的全模型      {no_yaku:+.4f}")
        d = full - no_yaku
        print(f"\n  yaku 的**增量**信息量    {d:+.4f}")
        print(f"    占全模型提升的          {d / (full - base) * 100:.2f}%")

        # yaku 和 struct 的共线性：同组内都是「这手牌好不好」的代理
        r = float(np.corrcoef(Xf[:, 1], Xf[:, IDX_YAKU])[0, 1])
        print(f"\n  yaku 与 struct 的相关系数 {r:+.3f}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
