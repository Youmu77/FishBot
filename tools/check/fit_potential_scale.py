"""重标 `potential_pts_per_point`：新 `yaku_value` 下 1 分值多少点。

旧锚点是「断幺 1 番 ≈ 1,000 点，断幺满值 4.6 分 → 约 217」。现在
`yaku_value` 从三项扩到八项，满值从约 10 分涨到 30 分左右，同一个 220
会把打点这一维整体放大三倍——`d_points` 除以 1000 之后，能单独把 V 推上去。

这里直接量：拿一批真实手牌，比「`yaku_value` 说多少」和「这手牌真值多少点」，
线性回归过原点，斜率就是系数。

    python tools/check/fit_potential_scale.py            # 3000 手
    python tools/check/fit_potential_scale.py 8000

样本从人类牌谱里抽：每局的**和牌那一刻**，取和牌者的手牌 + 副露，
算 `yaku_value`，和实际点数（扣本场）做最小二乘。

注意这不是完美的对应——`yaku_value` 是「潜力分」，和牌时它是满分状态；
但正因为和牌时点是「潜力已经兑现」，拿它当刻度锚点比拍一个数强。

## 三处口径（2026-12-08 22:54 修，之前量出来的数作废）

1. **喂 13 张，不是 14 张。** `note()` 原来在 `tsumo` **之后**调用，`hand` 是 14 张，
   而 `_r_of` 有一条硬校验 `sum(counts) == 3*need+1`（need = `4 - n_melds`），
   13 张才对得上。喂 14 张直接返回 0，于是**平和、纯全带这些依赖搭子分解的项
   永远是 0**。改成「先算再加牌」。`probe_yaku_scale.py` 早就修过，这里照它改。
2. **传结构化 `melds=`。** 只传平铺的 `meld_tiles` 时，三暗刻 / 四暗刻分不出
   「碰」和「暗杠」（长一个样），那两项也永远是 0。
3. **风位从牌谱读。** 原来恒传 `27, 27`（东/东）。役牌那一项里自风 0.6、场风 0.8
   是有差别的，自风从 `start_kyoku.oya` 推、场风从 `bakaze` 读。

还有一个顺手修的账：`kakan` 原来会**再追加一组**副露（原来那组碰还在），
于是 `n_melds` 多算 1、`need` 少 1，那一手的 13 张校验也跟着错。现在照
`state._on_kakan` 的做法把「碰」原地改成「加杠」，不新增一组。
"""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.potential import yaku_value                 # noqa: E402
from mjbot.tiles import counts_of, to_id                # noqa: E402
from mjlog2mjai import parse                            # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

#: 场风名 → 牌 id。`tiles` 里 27~30 是东南西北。
_BAKAZE_ID = {"E": 27, "S": 28, "W": 29, "N": 30}


def scan_file(path: Path) -> list[tuple[float, int]]:
    """这份牌谱里每个和牌点的 (yaku_value, 实际点数)。"""
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                   # noqa: BLE001
        return []

    out: list[tuple[float, int]] = []
    hand: list[list[int]] = [[] for _ in range(4)]
    #: 副露存**结构**（`{"kind": ..., "tiles": [...]}`），不存平铺的牌：
    #: 三暗刻 / 四暗刻要 `kind`——碰和暗杠在平铺 id 里长得一样。
    melds: list[list[dict]] = [[] for _ in range(4)]
    #: 每个座位「最近一次打牌之前」那 13 张的 yaku_value。
    #: **不能拿和牌那一刻算**：四副露时手里只剩一张，`_r_of` 直接返回 0，
    #: 算出来的是残值不是满分。实测那样做相关系数是 0.007，等于噪声。
    #: 和牌前最后一巡才是「潜力已经兑现到顶」的状态。
    last_v: list[float] = [0.0] * 4
    honba = 0
    bakaze = 27
    oya = 0

    def note(a: int) -> None:
        """记下这家此刻（**13 张**）的潜力分。"""
        if not hand[a]:
            return
        c = counts_of(hand[a])
        if sum(c) != 13:                        # 四副露之后不满 13 张，跳过
            last_v[a] = 0.0
            return
        flat = [x for m in melds[a] for x in m["tiles"]]
        seat_wind = 27 + ((a - oya + 3) % 4)
        last_v[a] = yaku_value(c, flat, len(melds[a]), seat_wind, bakaze,
                               melds=melds[a])

    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            hand = [[] for _ in range(4)]
            melds = [[] for _ in range(4)]
            last_v = [0.0] * 4
            honba = int(ev.get("honba") or 0)
            bakaze = _BAKAZE_ID.get(ev.get("bakaze") or "E", 27)
            oya = int(ev.get("oya") or 0)
            #: 字段名是 `tehais`，不是 `tiles`。早先这里读 `tiles` 读不到，
            #: `hand` 只能靠 `tsumo` 一张张攒，13 张校验永远过不去——整批样本为 0。
            raw = ev.get("tehais") or ev.get("tiles") or []
            for p in range(4):
                row = raw[p] if p < len(raw) else []
                #: 名字里的 "?" 是缺手牌的占位，`to_id` 认不了，直接跳过。
                hand[p] = [to_id(x) for x in row if x and x != "?"]
        elif t == "tsumo":
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                #: **先算再加牌。** `yaku_value` 吃的是 13 张（还差一张的那手牌），
                #: 加了这张就变 14 张，`_r_of` 的 `3*need+1` 校验过不去。
                note(a)
                hand[a].append(to_id(ev["pai"]))
        elif t == "dahai":
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                tile = to_id(ev["pai"])
                if tile in hand[a]:
                    hand[a].remove(tile)
        elif t in ("chi", "pon", "daiminkan", "ankan", "kakan"):
            a = ev.get("actor")
            if not isinstance(a, int) or not 0 <= a < 4:
                continue
            used = [to_id(x) for x in (ev.get("consumed") or [])]
            pai = to_id(ev["pai"]) if ev.get("pai") else None
            if t == "kakan":
                #: 加杠不是新的一组：原来那组「碰」原地变「加杠」，张数 3 → 4。
                #: 照 `state._on_kakan` 的做法；早先这里 append 会多算一组副露。
                if pai is not None:
                    for m in melds[a]:
                        if m["kind"] == "pon" and m["tiles"][0] == pai:
                            m["kind"] = "kakan"
                            m["tiles"] = m["tiles"] + [pai]
                            break
                    if pai in hand[a]:
                        hand[a].remove(pai)
                continue
            tiles = list(used)
            if pai is not None:
                tiles.append(pai)
            melds[a].append({"kind": t, "tiles": tiles})
            for t2 in used:
                if t2 in hand[a]:
                    hand[a].remove(t2)
        elif t == "hora":
            a = ev.get("actor")
            if not isinstance(a, int) or not 0 <= a < 4:
                continue
            deltas = ev.get("deltas") or [0, 0, 0, 0]
            paid = -sum(d for d in deltas if d < 0)
            pts = paid * 100 - 300 * honba
            if pts <= 0:
                continue
            v = last_v[a]
            if v > 0:
                out.append((v, pts))
    return out


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
    files = sorted(CORPUS.glob("*.mjlog"))[:n]
    if not files:
        print("没找到牌谱")
        return 1
    print(f"扫 {len(files)} 份人类牌谱……")

    pairs: list[tuple[float, int]] = []
    with ProcessPoolExecutor(max_workers=8) as ex:
        for part in ex.map(scan_file, files, chunksize=32):
            pairs.extend(part)

    if not pairs:
        print("没抽到和牌样本")
        return 1
    xs = np.array([p[0] for p in pairs], dtype=float)
    ys = np.array([p[1] for p in pairs], dtype=float)

    print(f"\n{len(pairs):,} 个和牌点")
    print(f"yaku_value  中位 {np.median(xs):.2f}　均值 {xs.mean():.2f}　"
          f"90 分位 {np.percentile(xs, 90):.2f}")
    print(f"实际点数    中位 {np.median(ys):,.0f}　均值 {ys.mean():,.0f}")

    # 过原点最小二乘：k = Σ(x·y) / Σ(x²)
    k = float((xs * ys).sum() / (xs * xs).sum())
    print(f"\n**过原点回归：1 分 = {k:,.1f} 点**")
    print("（现行 `potential_pts_per_point` = 63，2026-12-16 由 126 折半；"
          "126 是 12-08 按分值放大的中位数缩出来的）")

    #: **过原点回归会被均值比主导**（`E[y]/E[x]`），y 与 x 弱相关时它估的不是
    #: 边际关系。真正对得上 `d_points` 用法的是**条件斜率**：带截距 OLS 的斜率，
    #: 也就是「同一批手牌里，分值高 1 分的那手，点数平均高多少」。
    b = float(np.cov(xs, ys)[0, 1] / np.var(xs))
    a = float(ys.mean() - b * xs.mean())
    print(f"\n**带截距回归：{a:,.0f} + {b:,.0f} × 分**")
    print(f"  → 条件斜率 {b:,.1f} 点/分。这是「Δ分 → Δ点」该用的数。")

    #: 上面是**和牌条件**下的点数，`d_points` 要的是**期望**点数（还要乘和牌率）。
    #: 默认取 0.188（`winrate.DEFAULT_P`，人类视角总体和牌率）。
    from mjbot.winrate import DEFAULT_P
    print(f"  → 再乘和牌率 {DEFAULT_P}（`winrate.DEFAULT_P`）= "
          f"**{b * DEFAULT_P:,.0f} 点/分**，这才和 `potential_pts_per_point` 同口径。")

    # 相关性
    r = float(np.corrcoef(xs, ys)[0, 1])
    print(f"\n相关系数 r = {r:.3f}（低 = 这个维度只解释了一小部分方差，"
          "别指望它单独定生死）")

    # 分桶看单调性
    order = np.argsort(xs)
    xs_s, ys_s = xs[order], ys[order]
    kq = len(xs_s) // 5
    print("\n| yaku_value 五分位 | 中位分 | 中位点数 |")
    print("|---|---|---|")
    for i in range(5):
        sl = slice(i * kq, (i + 1) * kq if i < 4 else len(xs_s))
        print(f"| 第 {i + 1} 档 | {np.median(xs_s[sl]):.2f} "
              f"| {np.median(ys_s[sl]):,.0f} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
