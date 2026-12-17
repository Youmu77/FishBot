"""从人类牌谱拟合危险度表：数字牌 z 曲线 + 字牌 (kind, m, n, turn) 26 参数 logistic。

    python tools/check/fit_danger.py 2000      # 先小规模
    python tools/check/fit_danger.py            # 全量（牌谱/human_new 全部）
    python tools/check/fit_danger.py --from-json 测试报告/危险度-聚合-全量-2026-12-16.json

## 口径（2026-12-16）

- **采样时刻**：每次 `dahai` 之前，对打牌者以外的三家：若
  `shanten(手牌, 4 − 副露数) == 0` 就算听牌（结构听牌，不管役/振听）。
  候选 = 打牌者手里 ≥1 张、且对这家不安全（不在 `all_discards | after_riichi`）的牌。
- **标签**：候选牌 ∈ `winning_tiles(cnt, need)`。
- **巡目** `turn`：打牌者已打出的张数（`n_disc[a]`，和 THREAT_P 的 n_discards 同口径）。
- **通过筋组** `ns`：`suji_groups_of` 对 safe 的并（同 `feat.passed_suji`）。
- **数牌**：`z = ns + 0.3 × turn`（0.3 来自全量二项 logistic 的剖面似然，见
  `测试报告/危险度-数据探索-2026-12-16.md` 第六节）。按 **state × kind × 整数 z**
  聚合；weighted PAVA 单调化；样本 < 500 的尾格不纳入（超出按末格封顶）。
  23 条曲线 = 无筋 9 + 一筋 9 + 半筋外/内（4/6）+ 半筋 5（两侧合并）。
- **字牌**：**26 参数 logistic**（2026-12-17 全量重拟合）。`logit p = α_cell + β_mn × turn + δ_kind × turn`
  （m<3）；m=3 只点单骑、kind 合并为 `(0,3,n)`，斜率只用 `β_m3`、不加 `δ_kind`。
  18 个截距 = m<3 的 5 kind × 3 个 (m,n) + m=3 的 3 个 n；4 个 (m,n) 组斜率
  `(1,1)/(2,1)/(2,2)/(3,0)`；4 个 kind 额外斜率（客/自/场/三元，相对连风 0）。
  m>=4 不进模型，运行时仍暂记 0。m = 全场可见（`all_seen()`，不含自己手牌）+ 自己手牌；
  n = 自己手牌枚数；turn = 打牌者已打张数（同数牌）。字牌不进 z。
- 原始值 = 概率 × 10（1.28 对应 12.8%）；`danger = min(2.0, 原始值 / 1.28)`。
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.feat import suji_groups_of          # noqa: E402
from mjbot.rule import tile_kind               # noqa: E402
from mjbot.shape import shanten, winning_tiles  # noqa: E402
from mjbot.tiles import to_id                  # noqa: E402
from mjlog2mjai import parse                   # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"
TURN_WEIGHT = 0.3
MIN_BIN = 500

#: 与 `mjbot/danger.py` 的 state 常量一一对应（这个脚本不 import danger，
#: 免得拟合结果和常量互相绑死）。
STATE_NAMES = {0: "NO_SUJI", 1: "ONE_SUJI", 2: "HALF_OUT", 3: "HALF_IN", 4: "HALF5"}
STATE_ORDER = {"0": 0, "1": 1, "h_out": 2, "h_in": 3, "h5": 4}

BK = {"E": 0, "S": 1, "W": 2, "N": 3}


def _state_of(tile, passed):
    gs = suji_groups_of(tile)
    npass = sum(1 for g in gs if g in passed)
    if npass == 0:
        return "0"
    if npass == len(gs):
        return "1"
    r = tile % 9 + 1
    low = next(g[1] for g in gs if g in passed)
    if r == 4:
        return "h_out" if low == 1 else "h_in"
    if r == 6:
        return "h_out" if low == 6 else "h_in"
    return "h5"                     # 5 的 h5a / h5b 全量无差 → 合并


def scan_file(path):
    """一份牌谱 → Counter（键后缀 `_n` = 候选数，`_t` = 命中数）。"""
    events, _w = parse(Path(path).read_bytes())
    out = Counter()
    hands = [[] for _ in range(4)]
    n_melds = [0] * 4
    n_disc = [0] * 4
    riichi = [False] * 4
    all_disc = [set() for _ in range(4)]
    after = [set() for _ in range(4)]
    visible = [0] * 34
    rw_tile = 27
    oya = 0
    over = False
    for ev in events:
        ty = ev.get("type")
        if ty == "start_kyoku":
            hands = [[to_id(x) for x in row if x != "?"] for row in ev["tehais"]]
            n_melds = [0] * 4; n_disc = [0] * 4; riichi = [False] * 4
            all_disc = [set() for _ in range(4)]; after = [set() for _ in range(4)]
            visible = [0] * 34; over = False
            rw_tile = 27 + BK.get(ev.get("bakaze", "E"), 0)
            oya = ev.get("oya", 0)
            visible[to_id(ev["dora_marker"])] += 1
            continue
        if over:
            continue
        if ty == "dora":
            visible[to_id(ev["dora_marker"])] += 1
            continue
        if ty == "tsumo":
            hands[ev["actor"]].append(to_id(ev["pai"]))
            continue
        if ty == "reach":
            riichi[ev["actor"]] = True
            continue
        if ty == "dahai":
            a = ev["actor"]; tile = to_id(ev["pai"])
            own_hand = hands[a]
            for s in range(4):
                if s == a:
                    continue
                need = 4 - n_melds[s]
                if not 0 <= need <= 4 or len(hands[s]) != 3 * need + 1:
                    continue
                cnt = [0] * 34
                for x in hands[s]:
                    cnt[x] += 1
                if shanten(cnt, need) != 0:
                    continue
                waits = set(winning_tiles(cnt, need))
                safe = all_disc[s] | after[s]
                passed = set()
                for x in safe:
                    passed.update(suji_groups_of(x))
                ns = len(passed)
                sw = 27 + (s - oya) % 4
                for t in range(34):
                    own = own_hand.count(t)
                    if own == 0 or t in safe:
                        continue
                    if t < 27:
                        k = f"n|{n_disc[a]}|{ns}|{t % 9 + 1}|{_state_of(t, passed)}"
                    else:
                        kind = tile_kind(t, sw, rw_tile)
                        k = f"h|{n_disc[a]}|{ns}|{kind}|{visible[t] + own}|{own}"
                    out[k + "_n"] += 1
                    if t in waits:
                        out[k + "_t"] += 1
            try:
                own_hand.remove(tile)
            except ValueError:
                pass
            n_disc[a] += 1
            all_disc[a].add(tile)
            visible[tile] += 1
            for s in range(4):
                if s != a and riichi[s]:
                    after[s].add(tile)
            continue
        if ty in ("chi", "pon", "daiminkan", "ankan", "kakan"):
            a = ev["actor"]
            consumed = [to_id(x) for x in ev.get("consumed", [])]
            if ty == "kakan":
                try:
                    hands[a].remove(to_id(ev["pai"]))
                except ValueError:
                    pass
                visible[to_id(ev["pai"])] += 1
            else:
                for x in consumed:
                    try:
                        hands[a].remove(x)
                    except ValueError:
                        pass
                    visible[x] += 1
                n_melds[a] += 1
            continue
        if ty in ("hora", "ryukyoku"):
            over = True
    return out


def _job(path):
    return scan_file(path)


def scan(files, workers=12):
    tot = Counter()
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for c in ex.map(_job, [str(p) for p in files], chunksize=8):
            tot.update(c)
    return tot


def _pava(xs, ws):
    """加权保序回归：返回非降的拟合值（同权重）。"""
    blocks = []
    for i, (x, w) in enumerate(zip(xs, ws)):
        blocks.append([w, w * x, i, i])
        while (len(blocks) > 1
               and blocks[-2][1] / blocks[-2][0] > blocks[-1][1] / blocks[-1][0]):
            a = blocks.pop(); b = blocks.pop()
            blocks.append([a[0] + b[0], a[1] + b[1], b[2], a[3]])
    out = [0.0] * len(xs)
    for sw, swx, lo, hi in blocks:
        for i in range(lo, hi + 1):
            out[i] = swx / sw
    return out


def aggregate(tot):
    """原始 Counter → 数牌 (state,kind,z) 与字牌 (turn,kind,m,n) 的 n / hit。"""
    num = defaultdict(lambda: [0, 0])
    hon = defaultdict(lambda: [0, 0])
    for k, v in tot.items():
        if not k.endswith("_n"):
            continue
        base = k[:-2]
        t = tot.get(base + "_t", 0)
        f = base.split("|")
        if f[0] == "n":
            turn, ns = int(f[1]), int(f[2])
            z = int(round(ns + TURN_WEIGHT * turn))
            st = f[4]
            if st in ("h5a", "h5b"):
                st = "h5"              # 5 两侧全量无差 → 合并（旧扫描分开记的）
            a = num[(st, int(f[3]), z)]
            a[0] += v; a[1] += t
        else:
            a = hon[(int(f[1]), int(f[3]), int(f[4]), int(f[5]))]
            a[0] += v; a[1] += t
    return num, hon


def fit_curves(num):
    """→ {(state, kind): ((z, 原始值), ...)}；PAVA + 丢弃 <MIN_BIN 的尾格。"""
    out = {}
    keys = sorted({(st, k) for st, k, _z in num}, key=lambda sk: (STATE_ORDER[sk[0]], sk[1]))
    for st, kind in keys:
        pts = sorted((z, n, t) for (s, k, z), (n, t) in num.items() if s == st and k == kind)
        pts = [(z, n, t) for z, n, t in pts if n >= MIN_BIN]
        xs = [t / n for _z, n, t in pts]
        ws = [n for _z, n, _t in pts]
        iso = _pava(xs, ws)
        out[(st, kind)] = tuple((z, round(p * 10, 3)) for (z, _n, _t), p in zip(pts, iso))
    return out


#: 字牌 26 参数 logistic：18 格截距 + 4 个 (m,n) 组斜率 + 4 个 kind 额外斜率（相对连风 14）。
HONOR_KINDS = (11, 12, 13, 14, 15)
HONOR_KIND_EXTRA = (11, 12, 13, 15)
HONOR_MN = ((1, 1), (2, 1), (2, 2), (3, 0))      # (3,0) = m=3（kind 合并，任意 n）


def honor_cells():
    """18 个截距的键顺序：m<3 的 5 kind × 3 个 (m,n)，再 m=3 的 n=1/2/3（kind=0 表示合并）。"""
    out = []
    for kind in HONOR_KINDS:
        for m, n in ((1, 1), (2, 1), (2, 2)):
            out.append((kind, m, n))
    for n in (1, 2, 3):
        out.append((0, 3, n))
    return out


def honor_cell(kind, m, n):
    """m=3 时 kind 合并为 0（只点单骑，不区分是否役牌）；m<3 原样保留 kind。"""
    return (0, 3, n) if m == 3 else (kind, m, n)


def fit_honor(hon):
    """字牌 26 参数 logistic：18 截距 + 4 个 (m,n) 组斜率 + 4 个 kind 额外斜率。

    hon: {(turn, kind, m, n): [N, hits]}（aggregate 输出）。
    只用 1<=m<4、1<=n<=m 的行；m>=4 仍按运行时口径记 0，不在拟合内。
    返回 alpha / turn_mn / turn_kind 与 N、hits、k、dev、aic。
    """
    cells = honor_cells()
    ci = {c: i for i, c in enumerate(cells)}
    rows = []
    for (turn, kind, m, n), (nn, tt) in sorted(hon.items()):
        if m < 1 or m > 3 or n < 1 or n > m:
            continue
        rows.append((turn, kind, m, n, nn, tt))
    base_mn = len(cells)
    base_kind = base_mn + len(HONOR_MN)
    X = np.zeros((len(rows), base_kind + len(HONOR_KIND_EXTRA)))
    N = np.zeros(len(rows))
    Y = np.zeros(len(rows))
    for r, (turn, kind, m, n, nn, tt) in enumerate(rows):
        X[r, ci[honor_cell(kind, m, n)]] = 1.0
        X[r, base_mn + (len(HONOR_MN) - 1 if m == 3 else HONOR_MN.index((m, n)))] = turn
        if m < 3 and kind in HONOR_KIND_EXTRA:
            X[r, base_kind + HONOR_KIND_EXTRA.index(kind)] = turn
        N[r] = nn
        Y[r] = tt

    def obj(w):
        eta = X @ w
        nll = float(np.sum(N * np.logaddexp(0.0, eta) - Y * eta))
        p = 1.0 / (1.0 + np.exp(-eta))
        return nll, X.T @ (N * p - Y)

    res = minimize(obj, np.zeros(X.shape[1]), jac=True, method="L-BFGS-B",
                   options={"maxiter": 20000, "gtol": 1e-10, "ftol": 1e-15, "maxls": 50})
    if not res.success:
        raise RuntimeError(f"字牌 logistic 未收敛：{res.message}")
    w = res.x
    nll, _ = obj(w)
    k = len(w)
    out = {"alpha": {}, "turn_mn": {}, "turn_kind": {}}
    for i, c in enumerate(cells):
        out["alpha"][c] = round(float(w[i]), 6)
    for i, mn in enumerate(HONOR_MN):
        out["turn_mn"][mn] = round(float(w[base_mn + i]), 6)
    for i, kind in enumerate(HONOR_KIND_EXTRA):
        out["turn_kind"][kind] = round(float(w[base_kind + i]), 6)
    out.update({"n": int(N.sum()), "hits": int(Y.sum()), "k": k,
                "dev": round(2 * nll, 2), "aic": round(2 * nll + 2 * k, 2),
                "rows": len(rows)})
    return out


def _literal(curves, honor):
    lines = []
    for (st, kind), pts in curves.items():
        body = ", ".join(f"({z}, {v:g})" for z, v in pts)
        lines.append(f"    ({kind}, {STATE_NAMES[STATE_ORDER[st]]}): ({body}),")
    out = "CURVES = {\n" + "\n".join(lines) + "\n}"
    out += "\n\nHONOR_ALPHA = {\n"
    out += "\n".join(f"    ({kind}, {m}, {n}): {v:.6f},"
                     for (kind, m, n), v in honor["alpha"].items()) + "\n}"
    out += "\n\nHONOR_TURN_MN = {\n"
    out += "\n".join(f"    ({m}, {n}): {v:.6f},"
                     for (m, n), v in honor["turn_mn"].items()) + "\n}"
    out += "\n\nHONOR_TURN_KIND = {\n"
    out += "\n".join(f"    {kind}: {v:.6f},"
                     for kind, v in honor["turn_kind"].items()) + "\n}"
    return out


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    tot = None
    files = None
    if "--from-json" in argv:
        i = argv.index("--from-json")
        path = Path(argv[i + 1])
        if str(path).startswith("测试报告"):
            path = ROOT / path
        tot = json.loads(path.read_text(encoding="utf-8"))
    else:
        n = int(argv[0]) if argv and argv[0].isdigit() else len(list(CORPUS.glob("*.mjlog")))
        files = sorted(CORPUS.glob("*.mjlog"))[:n]
        print(f"扫描 {len(files)} 份 …", flush=True)
        tot = scan(files)
    num, hon = aggregate(tot)
    curves = fit_curves(num)
    honor = fit_honor(hon)
    print(f"# 数牌曲线 {len(curves)} 条；字牌 logistic {honor['k']} 参数"
          f"（N={honor['n']} hits={honor['hits']} dev={honor['dev']:.2f} AIC={honor['aic']:.2f}）")
    print(_literal(curves, honor))
    return 0


if __name__ == "__main__":
    sys.exit(main())
