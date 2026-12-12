"""人类立直和牌里，「不算立直」有几番。

拿它当 bot 的靶子：bot 那边 39% 的立直和牌暗听是无役的，需要知道人类是多少
才算「偏高」。

数据：`牌谱/human_new/*.mjlog`（16,713 份，`paths.HUMAN`）。**2026-12-12 换源**：
原来读 4,011 份旧语料 `mjlog_pf4-20_n16`（已删），那个目录出的数字不再可复现。

## 剔除哪些番

天凤 `AGARI` 的 `yaku` 是成对的 `id,值`。要把「立直带来的东西」剔掉，
剩下的才是这手牌本来值多少：

| id | 役 | 剔吗 |
|---|---|---|
| 1 | 立直 | 剔——它就是「立直」这个动作本身的番 |
| 2 | 一発 | 剔——立直才有的 |
| 21 | ダブル立直 | 剔——同上 |
| 53 | 裏ドラ | 剔——立直才翻里宝 |
| 52 | ドラ | **留**——手牌自身的宝牌，和立不立直无关 |
| 54 | 赤ドラ | **留**——同上 |
| 其它 | のこり | 留 |

注意「剔」的是**番数**，不是「这手牌没有这回事」。所以算出来的叫「暗听番数」：
假设这手牌一直默听到底，能拿到几番。0 就是无役——那它当初不立直根本不能报和。
"""

from __future__ import annotations

import gzip
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.paths import HUMAN                         # noqa: E402
from tools.corpus.yaku_stats import (                 # noqa: E402
    DORA_IDS, YAKU, pairs, _ATTR, _TAG)

#: 立直这个动作本身带来的番，算「暗听番数」时要剔掉
RIICHI_DERIVED = {1, 2, 21, 53}


def main() -> int:
    files = sorted(HUMAN.glob("*.mjlog"))
    if not files:
        print("没有 mjlog")
        return 1

    n_hora = n_riichi = 0
    han_dist = Counter()          # 暗听番数 -> 立直和牌次数
    bad = 0

    for path in files:
        try:
            text = gzip.decompress(path.read_bytes()).decode("utf-8")
        except Exception:                              # noqa: BLE001
            bad += 1
            continue
        for m in _TAG.finditer(text):
            if m.group(1) != "AGARI":
                continue
            a = dict(_ATTR.findall(m.group(2).rstrip("/").strip()))
            n_hora += 1
            ys = pairs(a.get("yaku", ""))
            if not any(yid == 1 for yid, _ in ys):
                continue                               # 没立直，跳过
            n_riichi += 1
            open_han = sum(v for yid, v in ys if yid not in RIICHI_DERIVED)
            han_dist[open_han] += 1

    print(f"{len(files)} 份半庄（{n_hora} 次和了），其中立直和牌 {n_riichi} 次"
          f"（{n_riichi / n_hora * 100:.1f}% 的和了是立直和牌）")
    print("\n**立直和牌的「暗听番数」分布**（剔除立直/一发/双立直/里宝）\n")
    print("| 暗听番数 | 次数 | 占比 |")
    print("|---|---|---|")
    for k in sorted(han_dist):
        c = han_dist[k]
        print(f"| {k} | {c} | {c / n_riichi * 100:.1f}% |")
    zero = han_dist.get(0, 0)
    print(f"\n**暗听无役（0 番）{zero} 次 = {zero / n_riichi * 100:.1f}%**")
    print("均值 %.2f 番" % (sum(k * v for k, v in han_dist.items()) / n_riichi))
    if bad:
        print(f"解压失败 {bad} 份")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
