"""从人类牌谱拟合「对手此刻听牌的概率」：`P(听牌 | 副露数, 该家已打牌数)`。

    python tools/check/fit_threat.py 2000        # 先小规模探路
    python tools/check/fit_threat.py             # 全量（牌谱/human_new 全部）

## 为什么需要这张表

`meld._threat_of` 原来用「立直 / 副露数」当施压程度，那是**最粗的替身**：
两副露的对手可能已经听牌、也可能离听牌还远，而 `danger()` 给的是「**假设**他已
听牌」的条件危险度。把「假设听」变成「按概率听」，才能把「他会不会荣我这手牌」
算进去。

## 口径

- **全知回放**：语料里 `start_kyoku` 带四家 `tehais`，逐事件维护四家手牌，
  所以「他此刻听没听」是**确定值**，不是猜的
- **采样时刻**：每次 `dahai` 之后，对**打牌者以外**的三家各记一个样本
- **标签**：`shanten(手牌, 4 − 副露数) == 0`
- **只统计未立直的家**：已立直家由 `_threat_of` 的 `_RIICHI_THREAT = 0.85` 单独给，不查表。
  2026-12-15 之前没跟踪 `reach`，把 100% 听牌的立直家混进了表里，门清 14+ 的
  听牌率被抬到 0.379（未立直真的只有 0.128）
- **巡目**：该家自己的打牌数 `n_discards`，和 `OppView.n_discards` 同口径

## 出表（2026-12-16 逐巡细化）

- 列 0–18 = 该家 n_discards 精确到每巡；最后一列 = **>= 19 巡合并**（样本还够，
  再往后每巡只剩几十个；除 m2 的 2 巡 2,635、m3 的 3–6 巡 242–6,928 外，
  0–18 的格样本 8,142–1,735,583；>=19 的格 2,941–9,120）
- 早巡空格（n_discards < 副露数，正常打不到）= 首个可达格的值（n 记 1，不参与加权）
- 每行做**加权保序回归（PAVA）**：把相邻倒挂的格并成加权平均。全量下只并了
  m2 的 15–16 巡、m3 的 12–18 巡两处
- 统计量：16,713 半庄 / 19,823,951 个时刻·对手

## 输出

一张 `4 × 20` 的 `(副露数, 该家已打牌数) → 听牌率` 表（+ 可直接贴的字面量）。
"""
from __future__ import annotations

import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.shape import shanten          # noqa: E402
from mjbot.tiles import to_id            # noqa: E402
from mjlog2mjai import parse             # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

#: 2026-12-16 起逐巡出表：0–18 巡各一格，19 巡以后并成一格。
TAIL_FROM = 19


def scan_file(path: Path) -> Counter:
    """一局一局地维护四家手牌，返回 `Counter(格子 → 计数)`。"""
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                       # noqa: BLE001
        return Counter()

    out: Counter = Counter()
    hands: list[list[int]] = [[] for _ in range(4)]
    n_melds = [0] * 4
    #: **巡目用「该家打出的牌数」，和 `OppView.n_discards` 同一个口径。**
    #: 不取摸牌数：`GameState.n_tsumo` 是四家合计的计数，拿不到每一家各摸了几张，
    #: 而 `OppView` 里现成的只有 `n_discards`。两边口径不一致的话，表查出来会
    #: 系统性偏早。
    n_discards = [0] * 4
    #: 本局是否已经结束（和牌 / 流局）。结束之后不再采样——那之后的「听牌」
    #: 没有决策意义，而且手牌也不再更新。
    over = False

    def _take(seat: int, tiles) -> None:
        """从该家手牌里拿走这些牌。拿不到的（来自别人的那张）跳过。"""
        for t in tiles:
            try:
                hands[seat].remove(t)
            except ValueError:
                pass

    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            hands = [[to_id(x) for x in row if x != "?"]
                     for row in ev["tehais"]]
            n_melds = [0] * 4
            n_discards = [0] * 4
            riichi = [False] * 4
            over = False
            continue
        if over:
            continue

        if t == "reach":
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                riichi[a] = True
            continue
        if t == "tsumo":
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                hands[a].append(to_id(ev["pai"]))
            continue
        if t == "dahai":
            a = ev.get("actor")
            if not isinstance(a, int) or not 0 <= a < 4:
                continue
            _take(a, [to_id(ev["pai"])])
            n_discards[a] += 1
            #: 打牌之后，**其余三家**各一个样本。
            for s in range(4):
                if s == a:
                    continue
                if riichi[s]:
                    # 立直家由 `_RIICHI_THREAT = 0.85` 单独给，不查表；别混进未立直的表。
                    continue
                h = hands[s]
                need = 4 - n_melds[s]
                #: **张数校验按 `3×need + 1`，不是 `13 − 2×副露`。** 吃碰净少 2 张、
                #: 暗杠净少 3 张，两种副露的账不一样；而「need 个面子待做 + 一张
                #: 将牌」这个关系对两者都成立（13 张 → need 4、10 张 → need 3）。
                if not 0 <= need <= 4 or len(h) != 3 * need + 1:
                    continue
                counts = [0] * 34
                for x in h:
                    counts[x] += 1
                tenpai = 1 if shanten(counts, need) == 0 else 0
                key = (min(n_melds[s], 3), n_discards[s])
                out[f"{key[0]}_{key[1]}_n"] += 1
                out[f"{key[0]}_{key[1]}_t"] += tenpai
            continue
        if t in ("chi", "pon", "daiminkan", "ankan", "kakan"):
            a = ev.get("actor")
            if not isinstance(a, int) or not 0 <= a < 4:
                continue
            consumed = [to_id(x) for x in ev.get("consumed", [])]
            if t == "kakan":
                #: 加杠：副露里那 3 张不动，手牌只减刚摸的那 1 张。
                _take(a, [to_id(ev["pai"])])
            else:
                _take(a, consumed)
            if t != "kakan":
                n_melds[a] += 1
            continue
        if t in ("hora", "ryukyoku"):
            over = True
            continue
    return out


def _job(path: str) -> Counter:
    return scan_file(Path(path))


def pava(xs: list[float], ws: list[float]) -> list[float]:
    """加权保序回归（非降）：把相邻倒挂的格并成加权平均。"""
    blocks: list[list[float]] = []          # [权重和, 加权和, 左, 右]
    for i, (x, w) in enumerate(zip(xs, ws)):
        blocks.append([w, w * x, i, i])
        while (len(blocks) > 1
               and blocks[-2][1] / blocks[-2][0] > blocks[-1][1] / blocks[-1][0]):
            a = blocks.pop()
            b = blocks.pop()
            blocks.append([a[0] + b[0], a[1] + b[1], b[2], a[3]])
    out = [0.0] * len(xs)
    for sw, swx, lo, hi in blocks:
        for i in range(lo, hi + 1):
            out[i] = swx / sw
    return out


def make_table(tot: Counter) -> list[list[float]]:
    """Counter → 4 行 × (TAIL_FROM+1) 列：每巡、空格填首格、PAVA、尾部合并。"""
    max_turn = max(int(k.split("_")[1]) for k in tot if k.endswith("_n"))
    table: list[list[float]] = []
    for m in range(4):
        xs: list[float] = []
        ws: list[float] = []
        for t in range(TAIL_FROM):
            n = tot.get(f"{m}_{t}_n", 0)
            xs.append(tot.get(f"{m}_{t}_t", 0) / n if n else None)  # type: ignore[arg-type]
            ws.append(n)
        nt = sum(tot.get(f"{m}_{t}_n", 0) for t in range(TAIL_FROM, max_turn + 1))
        tt = sum(tot.get(f"{m}_{t}_t", 0) for t in range(TAIL_FROM, max_turn + 1))
        xs.append(tt / nt if nt else None)  # type: ignore[arg-type]
        ws.append(nt)
        first = next(i for i, x in enumerate(xs) if x is not None)
        for i in range(first):
            xs[i] = xs[first]
            ws[i] = 1               # 填的格不参与加权
        table.append(pava(xs, ws))  # type: ignore[arg-type]
    return table


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    files = sorted(CORPUS.glob("*.mjlog"))
    if not files:
        raise SystemExit(f"{CORPUS} 里没有 .mjlog")
    if n:
        files = files[:n]
    workers = min(16, len(files))
    print(f"{len(files)} 份牌谱，{workers} 进程\n")

    tot: Counter = Counter()
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for c in ex.map(_job, [str(p) for p in files], chunksize=8):
            tot.update(c)

    table = make_table(tot)
    labels = [str(t) for t in range(TAIL_FROM)] + [f"≥{TAIL_FROM}"]
    print("## 听牌率（副露数 × 该家已打牌数）\n")
    print("| 副露 | " + " | ".join(labels) + " |")
    print("|---" * (len(labels) + 1) + "|")
    for m in range(4):
        print(f"| {m} | " + " | ".join(f"{x:.2%}" for x in table[m]) + " |")
    total_n = sum(tot.get(f"{m}_{t}_n", 0) for m in range(4) for t in range(0, 64))
    total_t = sum(tot.get(f"{m}_{t}_t", 0) for m in range(4) for t in range(0, 64))
    print(f"\n样本 {total_n:,} 个时刻·对手，总听牌率 {total_t / total_n:.1%}")
    print("\n# 可直接贴进 MeldConfig.threat_p 的字面量（4 位小数）\n")
    for m in range(4):
        print("        (" + ", ".join(f"{x:.4f}" for x in table[m]) + "),")
    print("\n# threat_turn_edges = (0, 1, …, TAIL_FROM − 1) 再配第 20 列 ≥19")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
