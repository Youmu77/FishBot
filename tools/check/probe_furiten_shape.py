"""临时诊断：振听的惩罚是减法、比例，还是更接近反比例 / 对数。用完删。

做法是把待牌张数分桶，每桶里分别看「振听」和「非振听」的立直率：

    差值恒定          → 减法（扣一个固定量）
    比值恒定          → 比例（整体打几折）
    差值 ∝ 1/张数      → 反比例
    立直率对 log(张数) 线性 → 对数
"""

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
d = np.load(ROOT / "牌谱" / "riichi_kan.npz")
X = d["liichi_x"]
y = d["liichi_y"].astype(float)
cols = [str(c) for c in d["liichi_cols"]]
i = {n: k for k, n in enumerate(cols)}

total = X[:, i["honor_left"]] + X[:, i["term_left"]] + X[:, i["mid_left"]]
furi = X[:, i["furiten"]] > 0


def bucket(lo, hi):
    return (total >= lo) & (total < hi)


print(f"总点 {len(y):,}，振听 {int(furi.sum()):,}（{furi.mean() * 100:.2f}%）")
print(f"\n{'张数桶':<10} {'非振听点':>9} {'立直率':>8} {'振听点':>7} {'立直率':>8}"
      f" {'差值':>8} {'比值':>7}")
edges = [0, 2, 4, 6, 8, 10, 12, 15, 99]
rows = []
for lo, hi in zip(edges[:-1], edges[1:]):
    m = bucket(lo, hi)
    a, b = m & ~furi, m & furi
    if a.sum() < 30 or b.sum() < 20:
        print(f"{lo:>3}~{hi:<6} {int(a.sum()):>9} {'—':>8} {int(b.sum()):>7} {'—':>8}")
        continue
    ra, rb = y[a].mean(), y[b].mean()
    rows.append((lo, hi, a.sum(), ra, b.sum(), rb, rb - ra, rb / ra if ra else float("nan")))
    print(f"{lo:>3}~{hi:<6} {int(a.sum()):>9} {ra * 100:>7.1f}% {int(b.sum()):>7}"
          f" {rb * 100:>7.1f}% {rb - ra:>8.3f} {rb / ra:>7.2f}")

print("\n各桶中位张数 vs 差值 / 比值")
for lo, hi, na, ra, nb, rb, diff, ratio in rows:
    mid = (lo + min(hi, 15)) / 2 if hi < 99 else 18
    print(f"  张数≈{mid:>4.1f}  差值 {diff:>7.3f}   差值×张数 {diff * mid:>7.2f}"
          f"   比值 {ratio:>5.2f}   非振听立直率 {ra * 100:>5.1f}%")

# 单变量逻辑回归：只用「张数」和「振听」，看两种形状哪个拟合得好
def fit(Xd, yy, iters=1500, l2=1e-4):
    w = np.zeros(Xd.shape[1])
    m = np.zeros_like(w)
    v = np.zeros_like(w)
    for it in range(1, iters + 1):
        p = 1 / (1 + np.exp(-(Xd @ w)))
        g = Xd.T @ (p - yy) / len(yy) + l2 * w
        m = 0.9 * m + 0.1 * g
        v = 0.999 * v + 0.001 * g * g
        w -= 0.1 * (m / (1 - 0.9 ** it)) / (np.sqrt(v / (1 - 0.999 ** it)) + 1e-8)
    return w


def loglik(Xd, yy, w):
    z = Xd @ w
    return float(np.sum(yy * z - np.log1p(np.exp(z))))


n = len(y)
one = np.ones((n, 1))
t = total.astype(float)
f = furi.astype(float)

shapes = {
    "张数 + 振听(0/1)": np.hstack([t[:, None], f[:, None], one]),
    "log(张数) + 振听(0/1)": np.hstack([np.log1p(t)[:, None], f[:, None], one]),
    "张数 + 振听/张数": np.hstack([t[:, None], (f / np.maximum(t, 1))[:, None], one]),
    "张数 + 振幅听×张数交互":
        np.hstack([t[:, None], f[:, None], (f * t)[:, None], one]),
}
print("\n单变量模型比较（全量拟合，看对数似然）")
for name, Xd in shapes.items():
    w = fit(Xd, y)
    print(f"  {name:<22} loglik/点 {loglik(Xd, y, w) / n:>9.5f}   系数 {np.round(w, 3)}")
