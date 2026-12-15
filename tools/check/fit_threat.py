"""从人类牌谱拟合「对手此刻听牌的概率」：`P(听牌 | 副露数, 巡目)`。

    python tools/check/fit_threat.py 2000        # 先小规模探路
    python tools/check/fit_threat.py             # 全量（牌谱/human_new 全部）

## 为什么需要这张表

`meld._threat_of` 现在用「立直 / 副露数」当施压程度，那是**最粗的替身**：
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
- **分母**：`(副露数, 巡目段)` 格子里**未立直**的所有样本

## 输出

一张 `(副露数, 巡目段) → 听牌率` 的表，直接能贴进 `meld`。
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

#: 巡目分段的边界，和 `winrate.TURN_EDGES` 一致——两张表将来要能对读。
TURN_EDGES = (5, 9, 13)


def _bucket(turn: int) -> int:
    for i, e in enumerate(TURN_EDGES):
        if turn <= e:
            return i
    return len(TURN_EDGES)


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
                #: 第一版用了 `13 − 2n`，于是暗杠之后永远对不上，凡是带副露的样本
                #: 全被滤掉，表里 1/2/3 格全是空的。
                if not 0 <= need <= 4 or len(h) != 3 * need + 1:
                    continue
                counts = [0] * 34
                for x in h:
                    counts[x] += 1
                tenpai = 1 if shanten(counts, need) == 0 else 0
                key = (min(n_melds[s], 3), _bucket(n_discards[s]))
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

    labels = ["≤5 巡", "6–9", "10–13", "14+"]
    print("## 听牌率（副露数 × 巡目段）\n")
    print("| 副露 | " + " | ".join(labels) + " |")
    print("|---" * (len(labels) + 1) + "|")
    total_n = total_t = 0
    for m in range(4):
        cells = []
        for b in range(len(labels)):
            nn = tot.get(f"{m}_{b}_n", 0)
            tt = tot.get(f"{m}_{b}_t", 0)
            total_n += nn
            total_t += tt
            cells.append(f"{tt / nn:.1%}" if nn else "—")
        print(f"| {m} | " + " | ".join(cells) + " |")
    print(f"\n样本 {total_n:,} 个时刻·对手，总听牌率 "
          f"{total_t / total_n:.1%}" if total_n else "没有样本")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
