"""立直与杠：把 `fit_riichi_kan.py` 抽出来的决策点做 logistic 回归。

## 为什么用二元 logistic 而不是条件 logit

立直不是「从一堆牌里挑一张」，是「这一巡立不立」——一个二选一。所以模型是

    P(立直) = σ(β·x + b)

`β` 直接就是各特征在决策里的分量。待牌那几项的单位是「张」，所以
`β_honor / β_mid` 就是 `honor_weight / middle_weight` 的比值——现役参数里
那几个拍出来的权重，能直接和它比。

## 输出三样东西

1. **系数和标准误**，看哪一项真的显著
2. **留出验证**（对半切，不重叠）：AUC + 准确率，和现役判据比
3. **等效参数**：把系数换算成 `RiichiConfig` 里那几个名字

    python tools/check/fit_riichi_kan_logit.py
    python tools/check/fit_riichi_kan_logit.py --npz 牌谱/riichi_kan.npz
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot.riichi import RiichiConfig                       # noqa: E402


def fit_logit(X: np.ndarray, y: np.ndarray, iters: int = 900,
              l2: float = 1e-3, lr: float = 0.15) -> np.ndarray:
    """带 L2 的 logistic 回归，Adam 上升。`X` 最后一列是截距。"""
    n = len(y)
    w = np.zeros(X.shape[1])
    m = np.zeros_like(w)
    v = np.zeros_like(w)
    b1, b2, eps = 0.9, 0.999, 1e-8
    for it in range(1, iters + 1):
        p = 1.0 / (1.0 + np.exp(-(X @ w)))
        g = X.T @ (p - y) / n + l2 * w
        m = b1 * m + (1 - b1) * g
        v = b2 * v + (1 - b2) * g * g
        w -= lr * (m / (1 - b1 ** it)) / (np.sqrt(v / (1 - b2 ** it)) + eps)
    return w


def std_err(X: np.ndarray, y: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Fisher 信息矩阵的逆对角线。"""
    p = 1.0 / (1.0 + np.exp(-(X @ w)))
    W = p * (1 - p)
    H = (X * W[:, None]).T @ X / len(y)
    H += 1e-6 * np.eye(X.shape[1])
    return np.sqrt(np.diag(np.linalg.inv(H)) / len(y))


def auc(scores: np.ndarray, y: np.ndarray) -> float:
    """秩和法算 AUC。"""
    order = np.argsort(scores)
    ranks = np.empty(len(scores), dtype=np.float64)
    ranks[order] = np.arange(1, len(scores) + 1)
    n1 = int(y.sum())
    n0 = len(y) - n1
    if not n1 or not n0:
        return float("nan")
    return float((ranks[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def show(title: str, cols, beta, se, base: int = 0) -> None:
    print(f"\n{title}")
    print(f"  {'特征':<16} {'β':>9} {'SE':>8} {'β/SE':>7}")
    for i, name in enumerate(cols):
        j = base + i
        z = beta[j] / se[j] if se[j] else 0.0
        star = "  ***" if abs(z) > 3.3 else ("  **" if abs(z) > 2.6 else "")
        print(f"  {name:<16} {beta[j]:>9.3f} {se[j]:>8.3f} {z:>7.1f}{star}")
    print(f"  {'截距':<16} {beta[base + len(cols)]:>9.3f}"
          f" {se[base + len(cols)]:>8.3f}")


def liichi_report(npz: dict) -> None:
    X = npz["liichi_x"]
    y = npz["liichi_y"].astype(np.float64)
    cur = npz["liichi_cur"]
    cols = [str(c) for c in npz["liichi_cols"]]
    idx = {name: i for i, name in enumerate(cols)}
    n = len(y)
    print(f"\n立直决策点 {n:,}，立直 {int(y.sum()):,}（{y.mean() * 100:.1f}%）")

    rng = np.random.default_rng(0)
    perm = rng.permutation(n)
    half = n // 2
    tr, te = perm[:half], perm[half:]
    Xa = np.hstack([X, np.ones((n, 1), dtype=np.float32)])

    beta = fit_logit(Xa[tr], y[tr])
    se = std_err(Xa[tr], y[tr], beta)
    show("系数（训练集一半）", cols, beta, se)

    # 留出验证
    p_te = 1.0 / (1.0 + np.exp(-(Xa[te] @ beta)))
    pred = (p_te > 0.5).astype(np.float64)
    base_rate = max(y[te].mean(), 1 - y[te].mean())
    print(f"\n留出验证（{len(te):,} 点）")
    print(f"  拟合判据：AUC {auc(p_te, y[te]):.4f}，准确率 {np.mean(pred == y[te]) * 100:.2f}%")
    print(f"  全判最大类：{base_rate * 100:.2f}%")

    # 历史判据（六道软闸）
    han = X[:, idx["han"]]
    fu = X[:, idx["fu"]]
    #: **这些数已经不在 `RiichiConfig` 里了**——2026-12-10 连同字段一起删的，
    #: 理由见 `mjbot/riichi.py` 里 `RiichiConfig` 那段。抄成局部常量只是为了让
    #: 当年那批拟合结果还能复现；**不要再按这个脚本的结论去调立直**，现在是 EV 判据。
    SKIP_MAX_TILES, SKIP_HAN, SKIP_FU, SKIP_FU_HAN = 0.0, 6, 50, 3
    live = ((cur >= SKIP_MAX_TILES)
            & (han < SKIP_HAN)
            & ~((fu >= SKIP_FU) & (han == SKIP_FU_HAN)))
    print(f"  现役判据：准确率 {np.mean(live[te] == y[te]) * 100:.2f}%，"
          f"立直率 {live[te].mean() * 100:.1f}%（人类 {y[te].mean() * 100:.1f}%）")

    # 只调阈值：把「加权枚数」这一个数当判据扫一遍
    print("\n只扫 `skip_max_tiles`（其余两条不动）")
    print(f"  {'阈值':>6} {'训练一致率':>10} {'留出一致率':>10} {'立直率':>8}")
    for th in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0):
        m = ((cur >= th) & (han < SKIP_HAN)
             & ~((fu >= SKIP_FU) & (han == SKIP_FU_HAN)))
        print(f"  {th:>6.1f} {np.mean(m[tr] == y[tr]) * 100:>9.2f}%"
              f" {np.mean(m[te] == y[te]) * 100:>9.2f}%"
              f" {m[te].mean() * 100:>7.1f}%")

    # 二维：`skip_max_tiles` × `skip_han`
    print("\n二维扫（`skip_max_tiles` × `skip_han`，`skip_fu` 那条不动）")
    print(f"  {'枚数门槛':>8} {'番门槛':>7} {'训练一致率':>10} {'留出一致率':>10} {'立直率':>8}")
    rows = []
    for th in np.arange(1.0, 6.01, 0.25):
        for sh in (99, 8, 7, 6, 5, 4, 3):
            m = ((cur >= th) & (han < sh)
                 & ~((fu >= SKIP_FU) & (han == SKIP_FU_HAN)))
            rows.append((np.mean(m[te] == y[te]), th, sh,
                         np.mean(m[tr] == y[tr]), m[te].mean()))
    rows.sort(reverse=True)
    for acc, th, sh, tra, rate in rows[:12]:
        lab = "不限" if sh == 99 else str(sh)
        print(f"  {th:>8.2f} {lab:>7} {tra * 100:>9.2f}%"
              f" {acc * 100:>9.2f}% {rate * 100:>7.1f}%")

    # 按「要落下去的那组参数」重算加权枚数，再扫阈值
    # 振听是固定扣分（减数近似），不是乘数：常规区间里差值恒定，见 `_diag_furiten`
    #: `ts`（`tanki_middle_scale`）已经不起作用：`tanki_mid_left` 那一列
    #: 2026-12-11 起恒 0（`is_tanki` 停用），所以 `mid - tanki` 就是 `mid`。
    hw, tw, mw, ts, fp = 2.88, 1.54, 1.00, 0.03, 4.0
    cur2 = (hw * X[:, idx["honor_left"]] + tw * X[:, idx["term_left"]]
            + mw * (X[:, idx["mid_left"]] - X[:, idx["tanki_mid_left"]])
            + mw * ts * X[:, idx["tanki_mid_left"]]
            - fp * X[:, idx["furiten"]])
    rows = []
    for th in np.arange(0.5, 8.01, 0.25):
        for sh in (99, 8, 7, 6, 5, 4, 3):
            m = ((cur2 >= th) & (han < sh)
                 & ~((fu >= SKIP_FU) & (han == SKIP_FU_HAN)))
            rows.append((np.mean(m[te] == y[te]), th, sh, m[te].mean()))
    rows.sort(reverse=True)
    print(f"\n用目标参数（honor {hw} / term {tw} / tanki {ts} / 振听扣 {fp}）算加权枚数")
    print(f"  {'枚数门槛':>8} {'番门槛':>7} {'留出一致率':>10} {'立直率':>8}")
    for acc, th, sh, rate in rows[:10]:
        lab = "不限" if sh == 99 else str(sh)
        print(f"  {th:>8.2f} {lab:>7} {acc * 100:>9.2f}% {rate * 100:>7.1f}%")

    # 等效参数
    b = beta
    bmid = b[idx["mid_left"]]
    if bmid > 1e-3:
        print("\n等效参数（以 `middle_weight` 为基准）")
        #: 右边是这套数据拟合出来的比值，左边是当年进判据的常数——那些常数
        #: 2026-12-10 已从 `RiichiConfig` 删掉，这里只是历史对照。
        print(f"  honor_weight        {2.80:.2f}  →  {b[idx['honor_left']] / bmid:.2f}")
        print(f"  terminal_weight     {1.48:.2f}  →  {b[idx['term_left']] / bmid:.2f}")
        print(f"  middle_weight       {1.00:.2f}  →  1.00（基准）")
        #: 这一格恒 1.00：`tanki_mid_left` 列全是 0，那一项不再有任何信息。
        print(f"  tanki_middle_scale  {0.11:.2f}  →  "
              f"{(bmid + b[idx['tanki_mid_left']]) / bmid:.2f}"
              f"（已停用，恒 1.00）")
        print(f"  furiten_penalty     —     →  "
              f"{-b[idx['furiten']] / bmid:.2f} 张中张（振听固定扣，不含比例折扣）")


def kan_report(npz: dict, kinds=("daiminkan", "ankan", "kakan")) -> None:
    X = npz["kan_x"]
    y = npz["kan_y"].astype(np.float64)
    kind = npz["kan_kind"]
    cols = [str(c) for c in npz["kan_cols"]]
    print(f"\n\n杠点合计 {len(y):,}，杠 {int(y.sum()):,}")
    for k, name in enumerate(kinds):
        m = kind == k
        if m.sum() < 50:
            print(f"\n{name}：样本 {int(m.sum())}，太少，跳过")
            continue
        Xa = np.hstack([X[m], np.ones((int(m.sum()), 1), dtype=np.float32)])
        yy = y[m]
        beta = fit_logit(Xa, yy, l2=3e-3)
        se = std_err(Xa, yy, beta)
        print(f"\n{name}：{int(m.sum()):,} 点，杠率 {yy.mean() * 100:.1f}%")
        show(name, cols, beta, se)
        p = 1.0 / (1.0 + np.exp(-(Xa @ beta)))
        print(f"  训练内 AUC {auc(p, yy):.4f}，准确率 {np.mean((p > 0.5) == yy) * 100:.2f}%"
              f"（全判最大类 {max(yy.mean(), 1 - yy.mean()) * 100:.2f}%）")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--npz", default="牌谱/riichi_kan.npz")
    ap.add_argument("--only", default="", help="liichi / kan")
    args = ap.parse_args()

    path = Path(args.npz)
    if not path.is_absolute():
        path = ROOT / path
    npz = dict(np.load(path))
    print(f"读 {path}（{path.stat().st_size / 1e6:.1f} MB）")

    if args.only != "kan":
        liichi_report(npz)
    if args.only != "liichi":
        kan_report(npz)
    return 0


if __name__ == "__main__":
    sys.exit(main())
