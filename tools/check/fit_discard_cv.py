"""留出集验证：把选择集随机切两半，一半拟合、一半比准确率。

    python tools/check/fit_discard_cv.py 牌谱/discard_fit_full.npz

为什么这一步不能省：`fit_discard.py` 拿全部数据拟合并拿全部数据评估，拟合那边
天然占便宜，多出来的那几个点可能全是过拟合。真正要看的是**没见过的选择集上**
谁更准。

三个模型一起比：

    现役   `rule.DEFAULT_WEIGHTS`
    旧标   现役 + 只把 `yaku` 从 0.101 换成拟合值（其余不动）——判断单个改动的净效果
    拟合   条件 logit 全量重解

如果「旧标」在留出集上已经掉到现役以下，说明 `yaku` 那 5 倍是过拟合，
现役那个 0.101 反而是稳的。
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from fit_discard import DIM, fit                      # noqa: E402
from fit_discard_eval import accuracy, current_beta   # noqa: E402


def main() -> None:
    zp = sys.argv[1] if len(sys.argv) > 1 else r"牌谱/discard_fit_full.npz"
    train_frac = float(sys.argv[2]) if len(sys.argv) > 2 else 0.5
    max_sets = int(sys.argv[3]) if len(sys.argv) > 3 else 600_000

    d = np.load(zp)
    Xf, off, y = d["Xf"], d["off"].astype(np.int64), d["y"]
    n = len(y)
    print(f"{n:,} 个选择集，{Xf.shape[0]:,} 个候选")

    rng = np.random.default_rng(20261208)
    order = rng.permutation(n)
    if max_sets and n > max_sets:
        order = order[:max_sets]
        n = max_sets

    cut = int(n * train_frac)
    tr, te = order[:cut], order[cut:]
    print(f"训练 {len(tr):,} / 验证 {len(te):,}\n")

    def sub(idxs):
        """按选择集下标切出扁平数组。"""
        lens = np.diff(off)
        offs = off[:-1]
        pos = []
        yy = []
        base = 0
        newoff = [0]
        for i in idxs:
            a, b = offs[i], offs[i] + lens[i]
            pos.append(np.arange(a, b))
            yy.append(y[i])
            base += b - a
            newoff.append(base)
        pm = np.concatenate(pos)
        return Xf[pm], np.array(newoff, dtype=np.int64), np.array(yy, dtype=np.int64)

    Xtr, offtr, ytr = sub(tr)
    Xte, offte, yte = sub(te)
    print(f"训练候选 {Xtr.shape[0]:,}，验证候选 {Xte.shape[0]:,}")

    print("\n在训练集上拟合……")
    beta = fit(Xtr, offtr, ytr, iters=150, verbose=True)

    cur = current_beta()
    only_yaku = cur.copy()
    only_yaku[2] = beta[2]

    print("\n| 模型 | 训练集 | **验证集** |")
    print("|---|---|---|")
    for name, b in (("现役", cur), ("只改 yaku", only_yaku), ("全量拟合", beta)):
        a_tr, _ = accuracy(Xtr, offtr, ytr, b)
        a_te, tie = accuracy(Xte, offte, yte, b)
        print(f"| {name} | {a_tr:.2%} | **{a_te:.2%}** |")

    print("\n### 拟合值 vs 现役（β 差）\n")
    names = (["eff", "struct", "yaku", "tsumogiri", "dora", "red", "max(danger)"]
             + [f"kind[{k}]" for k in range(16)]
             + [f"kind_n[{k}]" for k in range(10)]
             + ["suit[0]", "suit[1]", "suit[2]"])
    for i, nm in enumerate(names):
        if abs(cur[i]) < 1e-9 and abs(beta[i]) < 1e-9:
            continue
        flag = "  ←" if abs(beta[i] - cur[i]) > 0.25 * max(0.1, abs(cur[i])) else ""
        print(f"  `{nm}`: {cur[i]:+.3f} → {beta[i]:+.3f}{flag}")


if __name__ == "__main__":
    main()
