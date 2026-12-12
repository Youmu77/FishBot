"""`kind` 的周边修正：用**线上同一套特征**在人类语料上标定。

第一版只喂了 eff / 摸切 / 宝牌，漏了安全度、形态、役种——结果所有系数都被压小
（`eff` 估出 0.138，线上是 1.0）。不够均匀的压缩说明是漏变量，不是尺度问题。
这一版把 `feat._discard_options` 的候选原样拿来，特征和线上完全一致：

    effective / is_drawn / n_dora / is_red / shape / yaku / max(danger)
    + tile_kind 15 格
    + kind_n 10 格（0 对子 / 1~8 距离 / 9 一门空，字牌不参与）

模型是条件 logit，每个决策点的候选集里人类挑中哪张：

    P(j) = exp(U_j) / Σ_k exp(U_k)

按牌谱切训练 / 验证，比**验证集**。两个模型：

    A  只有 15 格        基线
    B  15 格 + 10 格     加 `kind_n`

用法：
    python tools/tune/tune_kind.py 400
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import json

import numpy as np
from scipy.optimize import minimize

from mjbot.feat import _discard_options, opp_views
from mjbot.paths import CORPUS_MJAI, mjai_corpus
from mjbot.rule import DEFAULT_KIND_WEIGHTS, KIND_NAMES
from mjbot.state import GameState
from mjbot.tiles import NAME_TO_ID, counts_of

N_K15 = 16          #: 档位 0~15，下标 0 空着
N_GAP = 10          #: kind_n 十种取值
N_HEAD = 7          #: eff / 摸切 / 宝 / 赤 / 形态 / 役种 / 危险
N_BASE = 6          #: 模型 C 的基础项，去掉宝牌主项（它要和牌种做交互）

DIM_A = N_HEAD + N_K15
DIM_B = N_HEAD + N_K15 + N_GAP
#: C = 基础 6 + 档位 16 + kind_n 10 + 「宝牌 × 档位」16
DIM_C = N_BASE + N_K15 + N_GAP + N_K15

GAP_LABEL = {0: "对子", 1: "紧邻", 2: "隔一", 3: "隔二", 4: "隔三",
             5: "隔四", 6: "隔五", 7: "隔六", 8: "隔七", 9: "一门空"}


def kind_n(tile: int, counts: list[int]) -> int:
    """同花色最近那张牌隔多远。0 = 对子，1~8 = 距离，9 = 这门一张别的都没有。

    字牌返回 -1（不参与，由 `tile_kind` 那 15 格管）。
    """
    if tile >= 27:
        return -1
    if counts[tile] >= 2:
        return 0
    base = tile // 9 * 9
    best = 0
    for s in range(base, base + 9):
        if s == tile or counts[s] <= 0:
            continue
        d = abs(s - tile)
        if best == 0 or d < best:
            best = d
    return best if best else 9


def collect(paths: list[Path]):
    rows_a: list[np.ndarray] = []
    rows_b: list[np.ndarray] = []
    rows_c: list[np.ndarray] = []
    chosen: list[int] = []
    start: list[int] = []
    pos = 0

    for path in paths:
        events = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
        st = GameState()
        st.me = 0
        pending = None

        for ev in events:
            t = ev.get("type")
            actor = ev.get("actor")

            if t == "start_game" and "id" in ev:
                st.me = int(ev["id"])

            st.apply(ev)

            if t == "tsumo" and actor == st.me:
                counts = st.my_counts()
                seen = counts_of(st.all_seen())
                opts = _discard_options(st, counts, seen, opp_views(st))
                pending = {"opts": opts, "counts": counts}
            elif t == "dahai" and actor == st.me and pending is not None:
                hum = NAME_TO_ID.get(ev.get("pai"))
                opts = pending["opts"]
                counts = pending["counts"]
                pending = None
                tiles = [o.tile for o in opts]
                if hum is None or hum not in tiles:
                    continue

                start.append(pos)
                for o in opts:
                    kn = kind_n(o.tile, counts)
                    k15 = o.tile_kind if 0 < o.tile_kind < N_K15 else 0
                    dang = max(o.danger) if o.danger else 0.0

                    a = np.zeros(DIM_A)
                    a[0] = o.effective
                    a[1] = 1.0 if o.is_drawn else 0.0
                    a[2] = o.n_dora
                    a[3] = 1.0 if o.is_red else 0.0
                    a[4] = o.shape
                    a[5] = o.yaku
                    a[6] = dang
                    a[N_HEAD + k15] = 1.0

                    b = np.zeros(DIM_B)
                    b[:DIM_A] = a
                    if kn >= 0:
                        b[DIM_A + kn] = 1.0

                    # C：宝牌不再是一个标量，改成「宝牌 × 档位」16 格
                    c = np.zeros(DIM_C)
                    c[0] = o.effective
                    c[1] = 1.0 if o.is_drawn else 0.0
                    c[2] = 1.0 if o.is_red else 0.0
                    c[3] = o.shape
                    c[4] = o.yaku
                    c[5] = dang
                    c[N_BASE + k15] = 1.0
                    if kn >= 0:
                        c[N_BASE + N_K15 + kn] = 1.0
                    c[N_BASE + N_K15 + N_GAP + k15] = o.n_dora

                    rows_a.append(a)
                    rows_b.append(b)
                    rows_c.append(c)
                chosen.append(pos + tiles.index(hum))
                pos += len(opts)

    if not rows_a:
        raise SystemExit("没收到样本")
    return (np.vstack(rows_a), np.vstack(rows_b), np.vstack(rows_c),
            np.array(chosen, dtype=np.int64), np.array(start, dtype=np.int64))


class CondLogit:
    def __init__(self, X: np.ndarray, chosen: np.ndarray, start: np.ndarray):
        self.X = X
        self.chosen = chosen
        self.start = start
        self.lens = np.diff(np.append(start, len(X)))
        self.group = np.repeat(np.arange(len(start)), self.lens)
        self.dim = X.shape[1]

    def _scores(self, beta):
        U = self.X @ beta
        m = np.maximum.reduceat(U, self.start)
        e = np.exp(U - np.repeat(m, self.lens))
        s = np.add.reduceat(e, self.start)
        return U, m, e, s

    def nll_grad(self, beta):
        U, m, e, s = self._scores(beta)
        nll = -(U[self.chosen] - (m + np.log(s))[self.group[self.chosen]]).sum()
        resid = e / s[self.group]
        resid[self.chosen] -= 1.0
        return nll, self.X.T @ resid

    def fit(self):
        res = minimize(self.nll_grad, np.zeros(self.dim), jac=True,
                       method="L-BFGS-B", options={"maxiter": 1500})
        return res.x

    def ll(self, beta) -> float:
        U, m, e, s = self._scores(beta)
        return float((U[self.chosen] - (m + np.log(s))[self.group[self.chosen]]).sum())

    def acc(self, beta) -> float:
        U = self.X @ beta
        order = np.lexsort((-U, self.group))
        first = order[np.searchsorted(self.group[order], np.arange(len(self.start)))]
        return float((first == self.chosen).mean())


def main() -> int:
    argv = sys.argv[1:]
    n = int(argv[0]) if argv and argv[0].isdigit() else 200

    files = mjai_corpus(n)
    if not files:
        print(f"{CORPUS_MJAI} 里没有牌谱")
        return 2
    half = len(files) // 2
    print(f"训练 {half} 份，验证 {len(files) - half} 份……")

    Xa_tr, Xb_tr, Xc_tr, ch_tr, st_tr = collect(files[:half])
    print(f"训练：{len(ch_tr):,} 个决策点 / {len(Xa_tr):,} 行候选")
    Xa_va, Xb_va, Xc_va, ch_va, st_va = collect(files[half:])
    print(f"验证：{len(ch_va):,} 个决策点 / {len(Xa_va):,} 行候选")

    print()
    print("拟合 A ……")
    ba = CondLogit(Xa_tr, ch_tr, st_tr).fit()
    print("拟合 B ……")
    bb = CondLogit(Xb_tr, ch_tr, st_tr).fit()
    print("拟合 C（宝牌 × 档位）……")
    bc = CondLogit(Xc_tr, ch_tr, st_tr).fit()
    Atr = CondLogit(Xa_tr, ch_tr, st_tr)
    Btr = CondLogit(Xb_tr, ch_tr, st_tr)
    Ctr = CondLogit(Xc_tr, ch_tr, st_tr)
    Av = CondLogit(Xa_va, ch_va, st_va)
    Bv = CondLogit(Xb_va, ch_va, st_va)
    Cv = CondLogit(Xc_va, ch_va, st_va)

    print()
    print("| 模型 | 参数 | 训练对数似然 | 验证对数似然 | 验证一致率 |")
    print("|---|---|---|---|---|")
    for nm, tr, va, b in (("A 15 格", Atr, Av, ba), ("B 加 kind_n", Btr, Bv, bb),
                          ("C 宝牌 × 档位", Ctr, Cv, bc)):
        print(f"| {nm} | {len(b)} | {tr.ll(b):,.0f} | {va.ll(b):,.0f} | "
              f"{va.acc(b) * 100:.2f}% |")
    print()
    print(f"B 比 A：{Bv.ll(bb) - Av.ll(ba):+,.0f}"
          f"（每决策点 {(Bv.ll(bb) - Av.ll(ba)) / len(ch_va):+.4f}）")
    print(f"C 比 B：{Cv.ll(bc) - Bv.ll(bb):+,.0f}"
          f"（每决策点 {(Cv.ll(bc) - Bv.ll(bb)) / len(ch_va):+.4f}）")

    print()
    print("## B 的 kind_n 十格（正数 = 更想打出去）")
    print()
    print("| n | 含义 | 权重 |")
    print("|---|---|---|")
    for i in range(N_GAP):
        print(f"| {i} | {GAP_LABEL[i]} | {bb[DIM_A + i]:+.3f} |")

    print()
    print("## B 的 15 格档位（和初值对比）")
    print()
    print("| 档 | 初值 | 拟合 |")
    print("|---|---|---|")
    for k in range(1, 16):
        if k not in KIND_NAMES:
            continue
        print(f"| {KIND_NAMES[k]} | {DEFAULT_KIND_WEIGHTS[k]:+.2f} | "
              f"{bb[N_HEAD + k]:+.3f} |")

    print()
    print("## B 的其他项（和线上默认对比）")
    print()
    names = ["eff", "摸切", "宝牌", "赤五", "形态", "役种", "危险"]
    live = [1.0, 2.0, -3.0, -3.0, 1.0, 1.0, -3.0]
    print("| 项 | 线上 | 拟合 |")
    print("|---|---|---|")
    for i, nm in enumerate(names):
        print(f"| {nm} | {live[i]:+.2f} | {bb[i]:+.3f} |")

    print()
    print("## C 的「宝牌 × 档位」（负 = 是宝牌就不想打；同一列该不该一样？）")
    print()
    print("| 档 | 宝牌权重 |")
    print("|---|---|")
    for k in range(1, 16):
        if k not in KIND_NAMES:
            continue
        print(f"| {KIND_NAMES[k]} | "
              f"{bc[N_BASE + N_K15 + N_GAP + k]:+.3f} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
