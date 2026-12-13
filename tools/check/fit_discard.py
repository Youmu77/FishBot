"""用人类牌谱拟合「打哪张」的权重（`rule.Weights`）。

    python tools/check/fit_discard.py --n 100
    python tools/check/fit_discard.py --n 800 --sample 4 --out 牌谱/discard_fit.npz

## 模型：条件 logit（McFadden choice model）

一次出牌 = 一个选择集：候选是**手牌里每一张**（`feat._discard_options` 只给
「打完不升向听」的那些），标签是人类实际打出的那张。

    P(选 j) = exp(β·x_j) / Σ_k exp(β·x_k)

`score_option()` 本来就是线性的（`weights.eff*eff + … + kind[tile_kind] + …`），
所以 β 直接对应那几项，**不需要再拆**：

    [0] effective     → `Weights.eff`
    [1] shape         → `Weights.struct`
    [2] yaku          → `Weights.yaku`
    [3] is_drawn      → `Weights.tsumogiri`
    [4] n_dora        → `Weights.dora`
    [5] is_red        → `Weights.red`
    [6] max(danger)   → `-Weights.safety`（打分里是减项）
    [7..22]  tile_kind 16 档 one-hot  → `Weights.kind`（0 档是基准）
    [23..32] kind_n 10 档 one-hot     → `Weights.kind_n`（字牌 gap=-1 是基准）
    [33..35] suit 3 档 one-hot        → `Weights.suit`（字牌全 0 是基准）

## 两个口径

- **只收「打的那张在候选里」的决策点。** 人类会打升向听的牌（拆搭子防守），
  那种点标签不在候选集里，`_discard_options` 给不出来。排除率会报出来。
- `value` 那一项（`Weights.value`）先不进模型——`hand_value` 默认关，恒 0。
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import functools
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.feat import _discard_options, opp_views        # noqa: E402
from mjbot.state import GameState                         # noqa: E402
from mjbot import struct as struct_mod                    # noqa: E402
import mjbot.rule as rule                                 # noqa: E402
from mjbot.tiles import Z_START, counts_of, to_id         # noqa: E402
from mjlog2mjai import parse                              # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"
DIM = 37


def feats(o, n_menzu: int = 0) -> list[float]:
    v = [0.0] * DIM
    v[0] = float(o.effective)
    v[1] = float(getattr(o, "shape", 0.0) or 0.0)
    v[2] = float(getattr(o, "yaku", 0.0) or 0.0)
    v[3] = 1.0 if o.is_drawn else 0.0
    v[4] = float(o.n_dora)
    v[5] = 1.0 if o.is_red else 0.0
    v[6] = float(max(o.danger)) if o.danger else 0.0
    k = int(getattr(o, "tile_kind", 0) or 0)
    if 0 <= k < 16:
        v[7 + k] = 1.0
    gap = int(getattr(o, "kind_n", -1))
    if 0 <= gap < 10:
        v[23 + gap] = 1.0
    if o.tile < Z_START:
        v[33 + o.tile // 9] = 1.0
    #: 成型面子数（`_dfs` 拆出来的面子数）。**「面子 0 分」的单列检验**：
    #: `structure_score` 只把面子数用于「先比面子、再比搭子分」，本身不加分；
    #: 这一列单独拟合，系数显著不为 0 就说明「面子 0 分」在向听固定时不成立。
    v[36] = float(n_menzu)
    return v


def scan_file(path: Path, pool_k: int = 0, menzu: bool = True) -> dict:
    out = {"files": 1, "sets": [], "skip_card": 0, "skip_bad": 0, "fatal": []}
    #: 候选池按 `Weights.pool_k` 切。**2026-12-13 之前是 `std_layer` 那个 bool**：
    #: 向听从「硬筛」改成「打分项」之后，池子只剩「半径」这一个旋钮。
    #: `0` = 只留合并向听最优（和旧 P 层池相等），`2` = 当前默认。
    rule.configure(pool_k=pool_k)
    try:
        events, _w = parse(path.read_bytes())
    except Exception as exc:                              # noqa: BLE001
        out["fatal"].append(f"{path.name}: {type(exc).__name__}")
        return out

    for seat in range(4):
        st = GameState()
        st.me = seat
        for ev in events:
            t = ev.get("type")
            if t == "dahai" and ev.get("actor") == seat:
                try:
                    counts = st.my_counts()
                    seen = counts_of(st.all_seen())
                    cands = _discard_options(st, counts, seen, opp_views(st))
                except Exception:                          # noqa: BLE001
                    out["skip_bad"] += 1
                    cands = ()
                if cands:
                    chosen = to_id(ev["pai"])
                    red = ev["pai"].endswith("r")
                    idx = [i for i, o in enumerate(cands)
                           if o.tile == chosen and (not o.is_red or red or
                                                    sum(1 for c in cands if c.tile == chosen) == 1)]
                    if idx:
                        me = st.me or 0
                        need = 4 - len(st.melds[me])
                        rows = []
                        for o in cands:
                            c2 = list(counts)
                            c2[o.tile] -= 1
                            rows.append(feats(
                                o, struct_mod._cached(tuple(c2), need)[0]
                                if menzu else 0))
                        X = np.array(rows, dtype=np.float32)
                        out["sets"].append((X, idx[0]))
                    else:
                        out["skip_card"] += 1
            try:
                st.apply(ev)
            except Exception:                              # noqa: BLE001
                out["skip_bad"] += 1
                break
    return out


def fit(Xf: np.ndarray, off: np.ndarray, y: np.ndarray,
        iters: int = 400, l2: float = 1e-4, verbose: bool = True) -> np.ndarray:
    """条件 logit 的梯度上升（Adam），**全向量化**。

    每个选择集内做 softmax；梯度的第二项是 `Σ_j p_j x_j`，用 `reduceat`
    按 offset 求和，不在 Python 里循环选择集。
    """
    n = len(y)
    starts = off[:-1]
    #: 每个选择集里「被选中的那一个候选」在扁平数组里的下标
    pick = starts + y
    Xc = Xf[pick]                       # (n, DIM)

    def seg_reduce(M):
        return np.add.reduceat(M, starts, axis=0)

    beta = np.zeros(DIM)
    m = np.zeros(DIM)
    v = np.zeros(DIM)
    lr, b1, b2, eps = 0.05, 0.9, 0.999, 1e-8
    for it in range(1, iters + 1):
        s = Xf @ beta
        mx = np.maximum.reduceat(s, starts)
        e = np.exp(s - np.repeat(mx, np.diff(off)))
        seg_sum = np.add.reduceat(e, starts)
        p = e / np.repeat(seg_sum, np.diff(off))
        grad = (Xc - seg_reduce(Xf * p[:, None])).mean(axis=0) - l2 * beta
        m = b1 * m + (1 - b1) * grad
        v = b2 * v + (1 - b2) * grad * grad
        beta += lr * (m / (1 - b1 ** it)) / (np.sqrt(v / (1 - b2 ** it)) + eps)
        if verbose and it % 100 == 0:
            ll = float(np.sum(s[pick] - mx - np.log(seg_sum)) / n)
            print(f"  it {it:3d}  loglik/set = {ll:.4f}")
    return beta


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--sample", type=int, default=1, help="每 N 个选择集留 1 个")
    ap.add_argument("--iters", type=int, default=300)
    ap.add_argument("--pool-k", type=int, default=0,
                    help="候选池半径（0=只留向听最优，2=当前默认）")
    ap.add_argument("--menzu", type=int, default=1, help="1=加成型面子数列，0=不加（历史口径）")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    allf = sorted(CORPUS.glob("*.mjlog"))
    files = allf
    if args.n and args.n < len(allf):
        step = len(allf) / args.n
        files = [allf[int(i * step)] for i in range(args.n)]
    print(f"{len(files):,} 份（总 {len(allf):,}），候选池半径={args.pool_k}，menzu={'有' if args.menzu else '无'}，{args.workers} 进程……")

    t0 = time.time()
    sets, skip_card, skip_bad, fatal = [], 0, 0, 0
    scan = functools.partial(scan_file, pool_k=int(args.pool_k),
                             menzu=bool(args.menzu))
    with cf.ProcessPoolExecutor(max_workers=args.workers) as ex:
        for i, r in enumerate(ex.map(scan, files, chunksize=4), 1):
            sets.extend(r["sets"])
            skip_card += r["skip_card"]
            skip_bad += r["skip_bad"]
            fatal += len(r["fatal"])
            if i % 50 == 0:
                print(f"  {i:,}/{len(files):,}  {time.time()-t0:.0f}s  "
                      f"选择集 {len(sets):,}")
    print(f"\n提取完 {time.time()-t0:.1f}s：选择集 {len(sets):,}，"
          f"标签不在候选里 {skip_card:,}，重放异常 {skip_bad:,}，崩溃 {fatal}")

    if args.sample > 1:
        sets = sets[::args.sample]
        print(f"抽样 1/{args.sample} → {len(sets):,} 个选择集")

    Xf = np.concatenate([s[0] for s in sets]).astype(np.float64)
    off = np.zeros(len(sets) + 1, dtype=np.int64)
    off[1:] = np.cumsum([s[0].shape[0] for s in sets])
    y = np.array([s[1] for s in sets], dtype=np.int64)
    print(f"候选总数 {Xf.shape[0]:,}，平均每个选择集 {Xf.shape[0]/len(sets):.2f} 个")

    print("\n拟合……")
    beta = fit(Xf, off, y, iters=args.iters)

    names = (["eff", "struct(shape)", "yaku", "tsumogiri", "dora", "red", "safety(-)"]
             + [f"kind[{k}]" for k in range(16)]
             + [f"kind_n[{k}]" for k in range(10)]
             + ["suit[0]", "suit[1]", "suit[2]", "menzu"])
    print("\n| 项 | β |")
    print("|---|---|")
    for n, b in zip(names, beta):
        print(f"| `{n}` | {b:+.4f} |")

    print("\n### 变成 `Weights`（`kind`/`kind_n`/`suit` 是表，其余是标量）\n")
    print(f"  eff      = {beta[0]:+.4f}")
    print(f"  struct   = {beta[1]:+.4f}")
    print(f"  yaku     = {beta[2]:+.4f}")
    print(f"  tsumogiri= {beta[3]:+.4f}")
    print(f"  dora     = {beta[4]:+.4f}")
    print(f"  red      = {beta[5]:+.4f}")
    print(f"  safety   = {-beta[6]:+.4f}")
    print(f"  kind     = {[round(float(x), 3) for x in beta[7:23]]}")
    print(f"  kind_n   = {[round(float(x), 3) for x in beta[23:33]]}")
    print(f"  suit     = {[round(float(x), 3) for x in beta[33:36]]}")
    print(f"  menzu    = {beta[36]:+.4f}")

    if args.out:
        np.savez_compressed(args.out, beta=beta, off=off, y=y, Xf=Xf)
        print(f"\n数据 -> {args.out}")


if __name__ == "__main__":
    main()
