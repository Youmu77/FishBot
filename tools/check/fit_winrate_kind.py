#!/usr/bin/env python3
"""标定「待牌牌种权重」：一张字牌 / 幺九 / 二八 各值几张中张。

    python tools/check/fit_winrate_kind.py 1200

## 为什么要有这个

`riichi.tile_weight` 现在是三档（字牌 2.80 / 幺九 1.48 / 中张 1.00），那三个数是
2026-12-08 用**立直决策**的条件 logit 标出来的——标的是「人类立不立直」，不是
「这手牌和得了多少」。

而 `skip_max_tiles` 删掉之后，立直判据只剩 EV，`tile_weight` 唯一的作用是给
`winrate.prob` 一个「等效枚数」。所以它该对准的是**和牌率**，不是立直率。

这个脚本直接标和牌率。

## 两个必须处理的维度

**一、多面听是混合牌种，不能按「主导牌种」分桶。**
`45666s 南南 + 两个无关面子` 听 `3s / 6s / 南`：3s 剩 4 张、6s 剩 1 张（手里 3 张）、
南 剩 2 张（手里 2 张）。三张待牌的牌种不同，和率是它们**按剩余张数加权**的结果。

所以特征不是「牌种」这个离散标签，而是 **`v[k] = Σ_{t: kind(t)=k} 剩余(t)`**，
一个 15 维向量。模型的构成项是 `Σ_k (v_k/Σv)·exp(β_k)`，天然处理混合。

**二、宝牌待牌更难被打出来。**
宝牌在别人手里会被留着（立直之后更不敢打），所以「待牌含宝牌」的和率应当更低。
这一维单独估一个系数 `δ`。

赤五**不走独立的和率项，而是拆成一个牌种档**（`KIND_RED_FIVE = 16`）。用户 22:32
的判断：之前那个 `ρ > 0` 可能不是「赤待牌更容易和」，而是**选择效应**——赤还没露面
时，玩家更倾向于去听这种花色的 5（那张赤还是可能的和牌张 / 宝牌），所以 `R=1` 的
样本本身就偏「更想听五」。那就该建模成「这种五的待牌价值更高」，走构成项、按五的
占比缩放，而不是给整手听牌加一个常数。

顺带一个必须排除的：起手手牌不产生 `pai` 事件，自己手里的赤永远不进 `red_seen`，
所以「自己拿赤五在听五」要算**普通五**（占听五样本 28%，见 22:2x 那轮）。

## 模型

**形状和构成必须拆成两项。** `Σ_k v_k exp(θ_k)` 既是「待牌多少张」又是「待牌是什么牌」。
这两件事在数据里天然共线：听 1/9 几乎只能来自窄听（边张、单骑、嵌张），听 5 几乎
只来自两面。揉成一个数，`w_1` 就会把「窄听难和」整份算到自己头上。

    P(和) = sigmoid( α[巡目段]
                     + γ · log(Σv / 6)                    ← 形状：待牌总枚数
                     + log(Σ (v_k/Σv) · exp(β_k))         ← 构成：牌种占比
                     + δ · log(1 + 宝牌待牌)
                     + φ · log(1 + 自己手里宝牌) )

`β_k` 是牌种 k 的可辨识 log 权重，`β_中张(5) = 0` 当锚点（中张 = 1.00）。
`γ` 从 0.66（`EFF_EXPONENT`）出发但**自由估**：它和构成项的系数不是同一个数
（实测 0.828 vs 1.0），钉死会把这个差塞进 `β`。其余用 L-BFGS 最大化似然。

`kind` 用 `rule.tile_kind`：数牌 1~9 各一档，字牌分客风 / 自风 / 场风 / 连风 / 三元。

## 取样口径（2026-12-09 重定）

**均匀抽样，不是取前 n 份。** `牌谱/human_new/` 有 16,713 份天凤半庄，文件名按日期
排——取前 n 份只覆盖最早那一个半月（2012-11-24 ~ 2013-01-09），有时间和段位偏倚。
这里按等步长跨整个区间抽，默认抽 1/4。

**四视角。** 天凤牌谱的 `<INIT>` 带四家真实起手牌（`hai0..hai3`），所以每家都能各建
一个 `GameState` 重建手牌。原来只算视角 0（牌谱上传者本人），既有座位偏倚、样本又
只有四分之一。现在四家全用，样本 ×4，字牌那几档才够撑参数。

## 读结果

先看**似然比**：「15 档权重 + 宝牌 + 赤」相对「只有向听段 + 物理枚数」改善多少。
改善不显著就说明牌种不重要，别去细化。
"""
from __future__ import annotations

import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.rule import dora_set, tile_kind                   # noqa: E402
from mjbot.shape import shanten, winning_tiles                # noqa: E402
from mjbot.state import GameState                             # noqa: E402
from mjbot.tiles import counts_of, is_red, to_id              # noqa: E402
from mjlog2mjai import parse                                  # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

#: 中张（五）的 kind 编号，当锚点。`tile_kind` 里数牌返回 `t % 9 + 1`，五 = 5。
ANCHOR = 5

#: 赤五的牌 id：5m / 5p / 5s。用来判断「听的是不是五」。
FIVES = (4, 13, 22)

#: 「五·赤未见」单独一档的编号。数字 5 那档留给**普通五 / 赤已见的五**。
#: 10 是空位，所以 16 可以直接拿来用。
#:
#: **为什么拆这一档（用户 2026-12-09 22:32）**：`ρ > 0` 可能不是「赤待牌更容易和」，
#: 而是**选择效应**——赤还没露面时，玩家更倾向于去听这种花色的 5（那张赤还是可能的
#: 和牌张 / 宝牌），于是 `R=1` 的样本本身就偏「更想听五」。那么该建模成「这种五的
#: 待牌价值更高」，走构成项、按五的占比缩放，而不是给整手听牌加一个和率常数。
KIND_RED_FIVE = 16

#: 视角数。四家全算——天凤 `<INIT>` 带四家真实起手牌（`hai0..hai3`），
#: 每家都能独立重建手牌，样本量直接 ×4。
VIEWS = 4


def scan_file(path: Path) -> list[tuple]:
    """返回 `[(v17, dora_left, dora_hand, turn, won)]`，四家视角各一遍。"""
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                   # noqa: BLE001
        return []

    out: list[tuple] = []
    #: 四家各建一个 state。`GameState` 只维护 `me` 自己的手牌（`_on_tsumo` 里靠
    #: `actor == self.me` 判断），所以四个视角必须各吃一遍事件流，不能共享。
    sts = [GameState() for _ in range(VIEWS)]
    for me, st in enumerate(sts):
        st.me = me
    #: `cur[me]`：视角 me 这一局攒的待定样本。四家分开攒，`flush` 时各贴 `won[me]`。
    cur: list[list[tuple]] = [[] for _ in range(VIEWS)]
    won = [0] * 4
    red_seen: set[int] = set()

    def feed(ev: dict) -> None:
        """四个视角各吃一遍同一个事件。`start_game` 由调用处单独处理。"""
        for st in sts:
            st.apply(ev)

    def flush() -> None:
        for me in range(VIEWS):
            for vec, dora_left, dora_hand, turn in cur[me]:
                out.append((tuple(vec), dora_left, dora_hand, turn, won[me]))
            cur[me].clear()

    for ev in events:
        t = ev.get("type")
        #: 赤只要露过面（任何一家摸到 / 打出 / 副露），就不在牌山和暗手里了。
        pai = ev.get("pai")
        if isinstance(pai, str) and is_red(pai):
            red_seen.add(to_id(pai))

        if t == "start_game":
            #: `_on_start_game` 会拿 `ev["id"]` 覆写 `me`。`parse` 现在不 emit `id`，
            #: 但别指望它一直不 emit——吃之前钉住，吃完再钉一次。
            for me, st in enumerate(sts):
                st.me = me
                st.apply(ev)
                st.me = me
            continue
        if t == "start_kyoku":
            flush()
            won = [0] * 4
            red_seen = set()
            feed(ev)
            continue
        if t == "hora":
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                won[a] = 1
            flush()
            feed(ev)
            continue
        if t == "ryukyoku":
            flush()
            feed(ev)
            continue

        feed(ev)

        if t != "dahai":
            continue
        a = ev.get("actor")
        if not isinstance(a, int) or not (0 <= a < VIEWS):
            continue
        me = a
        st = sts[me]

        counts = st.my_counts()
        need = st.need
        if sum(counts) != 13 or need <= 0:
            continue
        if shanten(counts, need) != 0:
            continue

        waits = winning_tiles(counts, need)
        if not waits:
            continue
        seen = counts_of(st.all_seen())
        seat, rnd = st.seat_wind(me), st.round_wind()
        targets = dora_set(st.dora_markers)

        vec = [0.0] * 17
        dora_left = 0.0
        for w in waits:
            left = max(0, 4 - counts[w] - seen[w])
            if not left:
                continue
            if w in FIVES:
                #: 五拆两档：**赤既没露面、也不在自己手里** → 「五·赤未见」(16)；
                #: 否则 → 普通五 (5)。
                #:
                #: 必须排除「赤在自己手里」那种：起手手牌不产生 `pai` 事件，自己手里
                #: 的赤永远不进 `red_seen`，所以「自己拿赤五在听五」也要算普通五
                #: （占听五样本 28%，见 22:2x 那轮）。
                if w not in red_seen and w not in st.hand_red_kinds:
                    vec[KIND_RED_FIVE] += left
                else:
                    vec[5] += left
            else:
                vec[tile_kind(w, seat, rnd)] += left
            if w in targets:
                dora_left += left
        if sum(vec) <= 0:
            continue
        #: **自己手里有几张宝牌**。必须单独控制：宝牌指示牌相同的牌种，自己也会
        #: 拿到。所以「待牌含宝牌」和「手里宝牌多（牌型好）」天然共线，不控制的话
        #: `δ` 会把后者的效应整份算到前者头上（500 份那版跑出 +0.37）。
        dora_hand = float(sum(counts[t] for t in targets))
        cur[me].append((vec, dora_left, dora_hand, st.turn))

    flush()
    return out


def bucket_turn(t: int) -> int:
    if t <= 5:
        return 0
    if t <= 9:
        return 1
    if t <= 13:
        return 2
    return 3


def main() -> int:
    all_files = sorted(CORPUS.glob("*.mjlog"))
    if not all_files:
        print("没找到牌谱")
        return 1
    #: 不传 = 均匀抽 1/4；传了就按那个份数抽，**仍然等步长、不是取前 n 份**。
    #: 文件名按日期排，取前 n 只会拿到最早那一个半月（2012-11 ~ 2013-01）。
    n = (int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit()
         else max(1, len(all_files) // 4))
    #: 抽样相位。抽 1/4 时 `step = 4`，相位 0/1/2/3 恰好把 16,713 份切成互不重叠的
    #: 四折——跑四折看结论稳不稳，比在同一折里反复调模型实在。
    shift = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 0
    n = min(n, len(all_files))
    step = len(all_files) / n
    files = [all_files[min(int(k * step) + shift, len(all_files) - 1)]
             for k in range(n)]
    print(f"共 {len(all_files):,} 份，等步长抽 {len(files):,} 份"
          f"（step={step:.2f}, 相位={shift}）："
          f"{files[0].name[:14]} … {files[-1].name[:14]}")
    print(f"四视角（{VIEWS} 家全算），只听牌时刻……")

    rows: list[tuple] = []
    with ProcessPoolExecutor(max_workers=16) as ex:
        for part in ex.map(scan_file, files, chunksize=16):
            rows.extend(part)

    if not rows:
        print("没抽到样本")
        return 1
    #: `rows` 的字段是 `(vec, dora_left, dora_hand, turn, won)`，`won` 在索引 4。
    #: 取错了会打印出「和了 1117%」那种怪数，所以下面还有一道区间自检。
    n_won = sum(r[4] for r in rows)
    rate = n_won / len(rows)
    print(f"\n{len(rows):,} 个听牌时刻，和了 {n_won:,} 次（{rate * 100:.1f}%）\n")
    if not 0.2 <= rate <= 0.8:
        print(f"**和牌率 {rate:.1%} 不像话**——先查 `rows` 的字段顺序，别往下看拟合。")
        return 1

    import numpy as np
    from scipy.optimize import minimize
    from scipy.special import expit, log_expit

    V = np.array([r[0] for r in rows], dtype=float)      # (N, 17)
    D = np.array([r[1] for r in rows], dtype=float)      # 宝牌待牌张数
    H = np.array([r[2] for r in rows], dtype=float)      # 自己手里宝牌张数（控制项）
    T = np.array([bucket_turn(r[3]) for r in rows], dtype=int)
    Y = np.array([r[4] for r in rows], dtype=float)

    #: **形状和构成必须分开。** `Σ_k v_k w_k = (Σv) × (Σ_k (v_k/Σv) w_k)`——
    #: 左边这坨是 `riichi` 现在的 `eff`，它把「待牌多少张」和「待牌是什么牌」揉成
    #: 一个数、还给同一个系数。而这两件事在数据里天然共线：**听 1/9 几乎只能来自
    #: 窄听**（边张、单骑、嵌张），听 5 几乎只能来自两面。不拆开的话，`w_1` 会
    #: 把「窄听难和」整份算到自己头上——100 份牌谱那版直接跑出 `一 = 10.2 倍中张`。
    #:
    #: 所以模型拆成两项：`γ·log(Σv)` 管形状，`λ·log(平均权重)` 管构成。
    Vsum = V.sum(axis=1)
    Vn = V / Vsum[:, None]                              # 牌种占比

    #: kind 0 是「未分类」占位、10 是空位。`tile_kind` 只返回 1~9 和 11~15，
    #: 但**五拆成了两档**：5（普通五 / 赤已见）和 16（五·赤未见），所以是 15 个。
    KINDS = [k for k in range(1, 17) if k != 10]
    free = [k for k in KINDS if k != ANCHOR]
    nf = len(free)

    #: **只估可辨识的那个量。** 写 `λ·log(Σ (v/Σv) e^θ)` 时 `λ` 和 `θ` 的尺度是
    #: 共线的（`θ` 全体加常数只改截距，`θ` 放大一倍可以把 `λ` 缩一半补回来），
    #: 优化器会把 `w` 推到 100~1000 倍那种离谱值而似然几乎不变。所以直接估
    #: **`β_k = λ·θ_k`**：构成项的系数固定为 1，`β_5 = 0` 锚定中张。
    #:
    #: `exp(β_k)` 就是「这个牌种占比高时，和率的 odds 倍数」，可辨识、可直接读。
    def unpack(x):
        return (x[:4], float(np.exp(x[4])), x[5:5 + nf],
                x[5 + nf], x[5 + nf + 1])

    def eta(x):
        alpha, gam, th, delta, phi = unpack(x)
        th_all = np.zeros(17)
        th_all[free] = th
        s = np.maximum(Vsum, 1e-9)
        avg = np.maximum(Vn @ np.exp(th_all), 1e-9)
        return (alpha[T] + gam * (np.log(s) - np.log(6.0))
                + np.log(avg) + delta * np.log1p(D) + phi * np.log1p(H))

    def nll(x):
        e = eta(x)
        return -float(np.sum(Y * log_expit(e) + (1.0 - Y) * log_expit(-e)))

    #: 起点：`γ = 0.66`（现行 `EFF_EXPONENT`），权重从 0（= 无牌种效应）出发。
    #: 让数据自己决定要不要离开 0，别用旧三档当先验——那会把旧值当结论带进来。
    x0 = np.zeros(5 + nf + 2)
    x0[4] = np.log(0.66)

    #: L2：14 个参数共享同一批待牌，共线性强（每手听牌总是几个 kind 混在一起）。
    L2 = 0.05

    def obj(x):
        return nll(x) + L2 * float(np.sum(x[5:5 + nf] ** 2))

    res = minimize(obj, x0, method="L-BFGS-B")
    alpha, gam, th, delta, phi = unpack(res.x)
    th_all = np.zeros(17)
    th_all[free] = th
    w = np.exp(th_all)

    #: 基线模型：只有巡目段 + 物理枚数——「不看牌种、不区分形状构成」。
    #: `γ` 钉在 0.66（`EFF_EXPONENT`）；完整模型里它是自由参数。
    GAMMA = 0.66

    def nll_base(x):
        e = x[T] + GAMMA * (np.log(np.maximum(Vsum, 1e-9)) - np.log(6.0))
        return -float(np.sum(Y * log_expit(e) + (1.0 - Y) * log_expit(-e)))

    rb = minimize(nll_base, np.zeros(4), method="L-BFGS-B")
    ll_full = -nll(res.x)
    ll_base = -nll_base(rb.x)
    #: 多出的参数：γ + 14 个自由 kind + δ + φ = 17。
    n_extra = int(len(res.x) - len(rb.x))
    lr = 2 * (ll_full - ll_base)

    print("## 牌种效应（`exp(β_k)`，中张 = 1.00）\n")
    names = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "七",
             8: "八", 9: "九", 11: "客风", 12: "自风", 13: "场风",
             14: "连风", 15: "三元", KIND_RED_FIVE: "**五·赤未见**"}
    print("| kind | 牌 | `exp(β)` | 待牌张数 |")
    print("|---|---|---|---|")
    for k in KINDS:
        print(f"| {k} | {names[k]} | **{w[k]:.3f}** | {V[:, k].sum():,.0f} |")

    print(f"\n## 形状系数\n")
    print(f"- `γ`（物理枚数）= **{gam:.3f}**（现行 `EFF_EXPONENT` 是 0.66）")
    print("- 牌种构成项的系数固定为 1，`exp(β)` 就是可辨识的 odds 倍数——"
          "不再和 `γ` 的尺度打架")

    print(f"\n## 宝牌（已控制「自己手里宝牌数」）\n")
    print(f"- 宝牌待牌 `δ` = **{delta:+.3f}**（odds ×{np.exp(delta):.3f}，`log1p` 形式）")
    print(f"- 自己手里宝牌 `φ` = **{phi:+.3f}**（odds ×{np.exp(phi):.3f}，控制项）")
    print(f"- 巡目段截距：" + " / ".join(f"{a:+.3f}" for a in alpha))
    print("\n赤五这一项已经不在这里了——它变成了 `五·赤未见` 那一档（kind 16），"
          "走构成项、按五的占比缩放，不再给整手听牌加和率常数。")

    print(f"\n## 拟合质量\n")
    print(f"- 完整模型对数似然 **{ll_full:,.1f}**，基线 **{ll_base:,.1f}**，"
          f"改善 **{ll_full - ll_base:,.1f}**")
    print(f"- 似然比统计量 **{lr:,.1f}**（多 {n_extra} 个参数；"
          f"χ²({n_extra}) 的 99% 分位约 {34 if n_extra == 18 else 32}）")

    #: 和旧三档直接比。**按待牌张数加权**——「连风」这类样本可能为 0，
    #: 那种格子的 `w` 只由先验和 L2 决定，不能进简单平均。
    cnt = V.sum(axis=0)

    #: **归一化**：按待牌张数加权平均归到 1.000。直接拿 `exp(β)` 当权重会让 `eff`
    #: 整体放大这个倍数（约 1.35），而 `TYPICAL_EFF` / `WIN_TABLE` 是吃「未加权物理
    #: 枚数」标定的——放大 1.35 倍，`prob` 就系统性高估约 22% 的和率。
    avg_w = float(np.sum(cnt * w) / np.sum(cnt))
    print(f"\n## 归一化（除以加权平均 {avg_w:.4f}，直接搬进 `TENPAI_KIND_WEIGHT`）\n")
    print("| kind | 牌 | `w`（原始） | `w`（归一化） |")
    print("|---|---|---|---|")
    for k in KINDS:
        print(f"| {k} | {names[k]} | {w[k]:.4f} | **{w[k] / avg_w:.4f}** |")

    def wavg(ks):
        tot = sum(cnt[k] for k in ks)
        if tot <= 0:
            return float("nan")
        return sum(cnt[k] * w[k] for k in ks) / tot

    print(f"\n## 和旧三档比（字牌 2.80 / 幺九 1.48 / 中张 1.00）\n")
    print(f"- 字牌五类（按张数加权）**{wavg((11, 12, 13, 14, 15)):.3f}**（旧 2.800）")
    print(f"- 幺九（1/9）**{wavg((1, 9)):.3f}**（旧 1.480）")
    print(f"- 二八（2/8）**{wavg((2, 8)):.3f}**（旧也按中张 1.000——这一档旧版没区分）")
    print(f"- 中张三~七 **{wavg((3, 4, 6, 7)):.3f}**（旧 1.000）")
    print("\n**读法**：控制住待牌总枚数之后，如果这些数都贴着 1.00，说明旧的那三档"
          "（2.80 / 1.48）根本没有和率依据——它们之前的\"效果\"来自牌种和听牌宽窄"
          "的共线（1/9 只能来自窄听），不是牌种本身。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
