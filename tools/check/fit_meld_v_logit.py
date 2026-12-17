#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全量人类牌谱的副露候选 logistic 回归：用人类「鸣/不鸣」重估 V 各项的相对权重。

数据来自 `tools/check/meld_human_v_corpus.py`（16,713 半庄、2,037,981 个 `should_meld` 候选）。
每条候选有 `y`（人类对这个 (座位, 鸣法) 有没有鸣）和 V 的七个贡献项——**已经按
当前配置的权重和场况乘数算好**：

    xs = d_speed · speed_weight · situation_gain
    xp = d_points / 1000 · points_weight
    xf = d_safety · safety_weight
    xt = tenkei（含 tenkei_weight · situation_gain）
    cost / penalty / chi_pen

（`d_value` 全是 0：`value_weight` 默认 0，所以不进模型。）

模型：

    logit P(y=1) = a + c_s·xs + c_p·xp + c_f·xf + c_t·xt
                     − c_cost·cost − c_pen·penalty − c_chi·chi_pen

当前默认下每项系数都是 1，所以 c 之比 = 「按人类行为，这一项的权重该是现在的几倍」
（整体尺度任意，用 c_s 归一）。

    python -X utf8 tools/check/fit_meld_v_logit.py _tmp_logs/副露-人类候选V分量-全量-2026-12-15.jsonl
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / '_tmp_logs' / '副露-人类候选V分量-全量-2026-12-15.jsonl'

MAIN = ('const', 'xs', 'xp', 'xf', 'xt', 'cost', 'pen', 'chi')


def fit(X: np.ndarray, y: np.ndarray, lam: float = 1e-6, iters: int = 60):
    """带 L2 的 IRLS，返回 (beta, se, McFadden 伪 R²)。"""
    b = np.zeros(X.shape[1])
    pen = np.full(X.shape[1], lam)
    pen[0] = 0.0
    H = np.eye(X.shape[1])
    for _ in range(iters):
        eta = X @ b
        mu = 1.0 / (1.0 + np.exp(-eta))
        w = np.maximum(mu * (1.0 - mu), 1e-9)
        g = X.T @ (y - mu) - pen * b
        H = X.T @ (X * w[:, None]) + np.diag(pen)
        step = np.linalg.solve(H, g)
        b += step
        if np.max(np.abs(step)) < 1e-9:
            break
    se = np.sqrt(np.diag(np.linalg.inv(H)))
    mu = 1.0 / (1.0 + np.exp(-(X @ b)))
    ll = float(np.sum(y * np.log(mu + 1e-12) + (1 - y) * np.log(1 - mu + 1e-12)))
    p0 = float(y.mean())
    ll0 = float(np.sum(y * np.log(p0) + (1 - y) * np.log(1 - p0)))
    return b, se, 1.0 - ll / ll0


def load(path: Path) -> dict:
    a = {k: [] for k in ('y', 'xs', 'xp', 'xf', 'xt', 'cost', 'pen', 'chi',
                         'n', 'sh', 'turn', 'dora', 'V', 'take', 'ischi')}
    gid: dict = {}
    g: list[int] = []
    fmap: dict = {}
    fid: list[int] = []
    with path.open(encoding='utf-8') as f:
        for line in f:
            r = json.loads(line)
            a['y'].append(r['y'])
            a['xs'].append(r['ds'] * r['sw'] * r['sg'])
            a['xp'].append(r['dp'] / 1000.0 * r['pw'])
            a['xf'].append(r['df'] * r['sfw'])
            a['xt'].append(r['tenkei'])
            a['cost'].append(r['cost'])
            a['pen'].append(r['penalty'])
            a['chi'].append(r['chi_pen'])
            a['n'].append(r['n'])
            a['sh'].append(r['sh'])
            a['turn'].append(r['turn'])
            a['dora'].append(r['dora'])
            a['V'].append(r['V'])
            a['take'].append(1.0 if r['take'] else 0.0)
            a['ischi'].append(1.0 if r['kind'] == 'chi' else 0.0)
            fi = fmap.get(r['file'])
            if fi is None:
                fi = len(fmap)
                fmap[r['file']] = fi
            fid.append(fi)
            key = (r['file'], r['seat'], r['turn'], r['kind'])
            i = gid.get(key)
            if i is None:
                i = len(gid)
                gid[key] = i
            g.append(i)
    out = {k: np.asarray(v, dtype=np.float64) for k, v in a.items()}
    out['_g'] = np.asarray(g)
    out['_ng'] = len(gid)
    out['fid'] = np.asarray(fid)
    return out


def base_X(A: dict) -> np.ndarray:
    return np.column_stack([np.ones(len(A['y'])), A['xs'], A['xp'], A['xf'],
                            A['xt'], A['cost'], A['pen'], A['chi']])


def table(b, se) -> None:
    print('| 项 | β | SE | z | 相对 c_s（=1） |')
    print('|---|---:|---:|---:|---:|')
    for i, nm in enumerate(MAIN):
        rel = '' if i == 0 else f'{b[i] / b[1]:+.3f}'
        print(f'| `{nm}` | {b[i]:+.4f} | {se[i]:.4f} | {b[i] / se[i]:+.0f} | {rel} |')


def auc(score: np.ndarray, y: np.ndarray) -> float:
    order = np.argsort(score, kind='mergesort')
    r = np.empty(len(score))
    r[order] = np.arange(1, len(score) + 1)
    n1 = y.sum()
    n0 = len(y) - n1
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    t0 = time.time()
    A = load(path)
    y = A['y']
    n = len(y)
    print('# 副露 V 的 logistic 回归（全量人类牌谱）\n')
    print(f'- 数据：{path.name}（`tools/check/meld_human_v_corpus.py` 生成）')
    print(f'- 候选 {n:,} 条；决策点（file×seat×turn×kind 去重）{A["_ng"]:,} 个')
    print(f'- 人类鸣牌率：{y.mean():.2%}；现 bot take 率：{A["take"].mean():.2%}')
    print(f'- 现 bot 与人类一致 {((A["take"] > .5) == (y > .5)).mean():.2%}（全判不鸣 {1 - y.mean():.2%}）；AUC(V) = {auc(A["V"], y):.4f}')
    print('- V 的贡献已含当前权重与场况乘数；`d_value` 全 0（`value_weight` 默认 0），不进模型\n')

    b0, se0, r20 = fit(np.column_stack([np.ones(n), A['V']]), y)
    print('## 模型 0：只有 V 一个数\n')
    print(f'`logit = {b0[0]:+.3f} + {b0[1]:.4f}·V`，McFadden R² = {r20:.4f}；拟合的 50% 点在 V = {-b0[0] / b0[1]:.2f}\n')

    X = base_X(A)
    b, se, r2 = fit(X, y)
    print('## 主模型：七项各乘一个自由系数（已含当前权重）\n')
    table(b, se)
    print(f'\nMcFadden R² = {r2:.4f}\n')
    print('相对 `c_s` 列：1 = 当前相对比例对；>1 = 这一项现在偏轻，该加重；<1 = 偏重。\n')

    g = A['_g']
    ng = A['_ng']
    cnt = np.bincount(g, minlength=ng)
    G = np.zeros((ng, len(MAIN)))
    for j in range(1, len(MAIN)):
        G[:, j] = np.bincount(g, weights=X[:, j], minlength=ng) / cnt
    G[:, 0] = 1.0
    yg = np.bincount(g, weights=y, minlength=ng) / cnt
    bg, seg, r2g = fit(G, yg)
    print('## 组级复核（同决策点的多个吃法取均值，去重复）\n')
    table(bg, seg)
    print(f'\nMcFadden R² = {r2g:.4f}（组级 y 均值 {yg.mean():.2%}）\n')

    # 折外验证：按文件奇偶切成 50/50（同一文件的所有候选只在一边）
    tr = (A['fid'] % 2) == 0
    te = ~tr
    bt, _, _ = fit(X[tr], y[tr])
    Xv = np.column_stack([np.ones(n), A['V']])
    b0t, _, _ = fit(Xv[tr], y[tr])

    def _ll(eta):
        mu = 1.0 / (1.0 + np.exp(-eta))
        yy = y[te]
        return -float(np.mean(yy * np.log(mu + 1e-12) + (1 - yy) * np.log(1 - mu + 1e-12)))

    print('## 折外验证（按文件奇偶 50/50）\n')
    print(f'训练 {int(tr.sum()):,} 行 / 测试 {int(te.sum()):,} 行\n')
    print('| 打分 | 折外 AUC | 折外 log loss |')
    print('|---|---:|---:|')
    print(f'| 现 V（train 上重拟一个斜率） | {auc(A["V"][te], y[te]):.4f} | {_ll(b0t[0] + b0t[1] * A["V"][te]):.4f} |')
    print(f'| 主模型拟合权重 | {auc(X[te] @ bt, y[te]):.4f} | {_ll(X[te] @ bt):.4f} |')
    print()

    ctrl = ([(A['n'] == k).astype(float) for k in (1, 2, 3)]
            + [(A['sh'] == k).astype(float) for k in (1, 2, 3, 4, 5)]
            + [A['turn']] + [(A['dora'] == k).astype(float) for k in (1, 2, 3)])
    bc, sec, r2c = fit(np.column_stack([X] + ctrl), y)
    print('## 敏感性：加 n / sh / turn / dora 分类控制变量\n')
    table(bc[:8], sec[:8])
    print(f'\nMcFadden R² = {r2c:.4f}\n')
    print('（加了控制项后 `pen` 的系数落到 0 附近、`cost` 与 `tenkei` 大改：它们和 turn / sh 高度共线。这一段只作敏感性，主读还是上表。）\n')

    print('## 分副露数的主模型系数\n')
    print('| n | 候选 | 鸣率 | c_s | c_p | c_f | c_t | cost | pen | chi |')
    print('|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|')
    for k in range(4):
        m = A['n'] == k
        if m.sum() < 100:
            continue
        bk, _, _ = fit(X[m], y[m])
        print(f'| {k} | {int(m.sum()):,} | {y[m].mean():.2%} | '
              + ' | '.join(f'{bk[i]:+.3f}' for i in (1, 2, 3, 4, 5, 6, 7)) + ' |')
    print()

    print(f'\n_耗时 {time.time() - t0:.0f}s_')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
