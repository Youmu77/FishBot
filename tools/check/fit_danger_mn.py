"""从全量人类牌谱拟合数牌危险度的 (m, n, 壁) 修正系数。

    python tools/check/fit_danger_mn.py                 # 全量，打印三张表的 Python 字面量
    python tools/check/fit_danger_mn.py 2000            # 只扫前 N 份（粗看）
    python tools/check/fit_danger_mn.py --workers 12

口径与 `fit_danger.py` 完全一致：每次 `dahai` 之前，对另外三家；`shanten(手牌, 4−副露数)==0`
算听牌；候选 = 打牌者手里 ≥1 张、且对这家不安全的牌；标签 = 候选 ∈ `winning_tiles`。
`m` = `visible`（全场可见，不含自己手牌）+ 自己手牌；`n` = 自己手牌枚数；
`k = m − n` = 场上可见；`z = round(n_suji + 0.3 × 巡目)`（同 `danger.CURVES`）。
壁：`v1 = x±1 可见合计`（紧邻），`v2 = x±2 可见合计`（隔一）；同花色、含自己手牌，边界只算存在的一侧。

两步：
1. `MN_FIX[(state, k, n)] = ΣT / Σ(N·p0)`，p0 = `danger.raw(kind, state, z) / 10`
   （只收 m < 4 的样本；m ≥ 4 在 `danger_of` 里直接返回 0）。
2. 壁：对每个 `(state, kind)` 用迭代比例拟合（IPF）估两个一维乘性表
   `WALL_NEAR[v1]`、`WALL_FAR[v2]`，使 `p0 × MN_FIX × WALL_NEAR × WALL_FAR` 的期望命中
   与实测在 `(v1, v2)` 联合格上一致。归一固定 `WALL_NEAR[0]=1`（尺度落到 `WALL_FAR[0]`，
   所以 WALL_FAR 的第 0 格不一定是 1）。
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from mjbot.danger import (HALF5, HALF_IN, HALF_OUT, NO_SUJI, ONE_SUJI,  # noqa: E402
                          raw)
from mjbot.feat import suji_groups_of          # noqa: E402
from mjbot.shape import shanten, winning_tiles  # noqa: E402
from mjbot.tiles import to_id                  # noqa: E402
from mjlog2mjai import parse                   # noqa: E402
from fit_danger import _state_of, BK           # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"
STATE = {"0": NO_SUJI, "1": ONE_SUJI, "h_out": HALF_OUT, "h_in": HALF_IN, "h5": HALF5}
STATE_NAME = {v: k for k, v in STATE.items()}
STATE_CONST = {NO_SUJI: "NO_SUJI", ONE_SUJI: "ONE_SUJI", HALF_OUT: "HALF_OUT",
               HALF_IN: "HALF_IN", HALF5: "HALF5"}


def scan_file(path):
    """一份牌谱 → Counter：`mn|kind|state|z|m|n` 与 `v12|kind|state|z|m|n|v1sum|v2sum`。"""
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
            ownc = [0] * 34
            for x in own_hand:
                ownc[x] += 1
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
                z = int(round(ns + 0.3 * n_disc[a]))
                for t in range(27):
                    own = ownc[t]
                    if own == 0 or t in safe:
                        continue
                    stt = _state_of(t, passed)
                    hit = 1 if t in waits else 0
                    m = visible[t] + own
                    r = t % 9
                    sb = t - r
                    v1L = (visible[sb + r - 1] + ownc[sb + r - 1]) if r >= 1 else 0
                    v1R = (visible[sb + r + 1] + ownc[sb + r + 1]) if r <= 7 else 0
                    v2L = (visible[sb + r - 2] + ownc[sb + r - 2]) if r >= 2 else 0
                    v2R = (visible[sb + r + 2] + ownc[sb + r + 2]) if r <= 6 else 0
                    for key in (
                        f"mn|{t % 9 + 1}|{stt}|{z}|{m}|{own}",
                        f"v12|{t % 9 + 1}|{stt}|{z}|{m}|{own}|{v1L + v1R}|{v2L + v2R}",
                    ):
                        out[key + "_n"] += 1
                        if hit:
                            out[key + "_t"] += 1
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
        for i, c in enumerate(ex.map(_job, [str(p) for p in files], chunksize=4)):
            tot.update(c)
            if (i + 1) % 4000 == 0:
                print(f"  {i + 1}/{len(files)}", flush=True)
    return tot


def fit(tot):
    """Counter → (corr_mn, wall1, wall2) 三张表。"""
    agg = defaultdict(lambda: [0, 0, 0.0])
    for key, n in tot.items():
        if not key.endswith("_n") or not key.startswith("mn|"):
            continue
        f = key[:-2].split("|")
        kind, st, z, m, own = int(f[1]), f[2], int(f[3]), int(f[4]), int(f[5])
        if m >= 4:
            continue
        p0 = raw(kind, STATE[st], z) / 10.0
        a = agg[(STATE[st], m - own, own)]
        a[0] += n; a[1] += tot.get(key[:-2] + "_t", 0); a[2] += n * p0
    corr_mn = {k: (v[1] / v[2] if v[2] > 0 else 1.0) for k, v in agg.items()}

    cells = defaultdict(lambda: defaultdict(lambda: [0, 0, 0.0]))
    for key, n in tot.items():
        if not key.endswith("_n") or not key.startswith("v12|"):
            continue
        f = key[:-2].split("|")
        kind, st, z, m, own = int(f[1]), f[2], int(f[3]), int(f[4]), int(f[5])
        if m >= 4:
            continue
        v1s, v2s = int(f[6]), int(f[7])
        p0 = raw(kind, STATE[st], z) / 10.0
        c = corr_mn.get((STATE[st], m - own, own), 1.0)
        a = cells[(STATE[st], kind)][(v1s, v2s)]
        a[0] += n; a[1] += tot.get(key[:-2] + "_t", 0); a[2] += n * p0 * c

    wall1, wall2 = {}, {}
    for (state, kind), cell in sorted(cells.items()):
        m1 = 4 if kind in (1, 9) else 8
        m2 = 4 if kind in (1, 2, 8, 9) else 8
        w1 = [1.0] * (m1 + 1)
        w2 = [1.0] * (m2 + 1)
        for _ in range(200):
            num1 = [0.0] * (m1 + 1); den1 = [0.0] * (m1 + 1)
            for (v1, v2), (_n, t, e0) in cell.items():
                num1[v1] += t; den1[v1] += e0 * w2[v2]
            chg = 0.0
            for v in range(m1 + 1):
                nw = num1[v] / den1[v] if den1[v] > 0 else w1[v]
                chg = max(chg, abs(nw - w1[v])); w1[v] = nw
            s = w1[0]
            w1 = [x / s for x in w1]
            w2 = [x * s for x in w2]
            num2 = [0.0] * (m2 + 1); den2 = [0.0] * (m2 + 1)
            for (v1, v2), (_n, t, e0) in cell.items():
                num2[v2] += t; den2[v2] += e0 * w1[v1]
            for v in range(m2 + 1):
                nw = num2[v] / den2[v] if den2[v] > 0 else w2[v]
                chg = max(chg, abs(nw - w2[v])); w2[v] = nw
            if chg < 1e-10:
                break
        wall1[(state, kind)] = tuple(round(x, 3) for x in w1)
        wall2[(state, kind)] = tuple(round(x, 3) for x in w2)
    return corr_mn, wall1, wall2


def literal(corr_mn, wall1, wall2):
    """三张表 → 可贴进 mjbot/danger.py 的 Python 字面量。"""
    lines = ["MN_FIX: dict[tuple[int, int, int], float] = {"]
    for st, k, n in sorted(corr_mn, key=lambda z: (z[0], z[1], z[2])):
        nm = STATE_CONST[st]
        lines.append(f"    ({nm}, {k}, {n}): {corr_mn[(st, k, n)]:.4f},")
    lines.append("}")
    for name, wall in (("WALL_NEAR", wall1), ("WALL_FAR", wall2)):
        lines.append("")
        lines.append(f"{name}: dict[tuple[int, int], tuple[float, ...]] = {{")
        for (st, kind), vals in sorted(wall.items()):
            nm = STATE_CONST[st]
            body = ", ".join(f"{x:g}" for x in vals)
            lines.append(f"    ({nm}, {kind}): ({body}),")
        lines.append("}")
    return "\n".join(lines)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    workers = 12
    if "--workers" in argv:
        i = argv.index("--workers")
        workers = int(argv[i + 1])
        del argv[i:i + 2]
    n = int(argv[0]) if argv and argv[0].isdigit() else 0
    files = sorted(CORPUS.glob("*.mjlog"))
    if n:
        files = files[:n]
    print(f"扫描 {len(files)} 份 …", flush=True)
    tot = scan(files, workers)
    corr_mn, wall1, wall2 = fit(tot)
    print(literal(corr_mn, wall1, wall2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
