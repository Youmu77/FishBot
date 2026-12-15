"""反解「定型收益」的两个参数：`tenkei_bonus` 和 `tenkei_decay`。

做法：采一遍人类决策点（含 V 的分项、巡目、是否鸣了），然后**离线**给每个点
加上 `bonus × decay^turn`，扫两个参数，看：

- 召回：人类鸣了的点里，加完之后 V 过线的比例
- 误鸣：人类没鸣的点里，加完之后 V 过线的比例

用 F1 或不平衡下的「召回 - 误鸣」当目标。注意两者基数不同（鸣 17.7%），
所以看的是「召回涨了多少 vs 误鸣涨了多少」。

    python tools/check/fit_tenkei.py            # 200 份
    python tools/check/fit_tenkei.py 400
"""
from __future__ import annotations

import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

import probe_v_parts as P                                # noqa: E402
from mjlog2mjai import parse                             # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

THRESHOLD = 0.20


def _init_worker(zero_tenkei: float = 0.0) -> None:
    """子进程里也要把定型收益关成 0。

    `probe_v_parts` 导入时已经 configure 过一次（用当时的默认值），这里覆盖掉
    ——**采到的 V 必须是「不含定型收益」的基线**，否则下面再加一遍就是重复计。
    """
    P.meld.configure(cfg=P.meld.MeldConfig(
        enabled=True, meld_threshold_by_count=(THRESHOLD, THRESHOLD, THRESHOLD, THRESHOLD), tenkei_bonus=zero_tenkei,
        tenkei_decay=1.0))


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    files = sorted(CORPUS.glob("*.mjlog"))[:n]
    if not files:
        print("没找到牌谱")
        return 1
    print(f"扫 {len(files)} 份 × 4 视角（定型收益已关，采的是基线 V）……")

    rows: list[tuple] = []
    with ProcessPoolExecutor(max_workers=8, initializer=_init_worker,
                             initargs=(0.0,)) as ex:
        for part, _s in ex.map(P.scan_file, files, chunksize=8):
            rows.extend(part)
    print(f"{len(rows):,} 个决策点\n")
    if not rows:
        return 1

    # rows: (V, dspeed, dpoints, dsafety, route, penalty, k, before, turn,
    #        dora, tiles_left, is_chi, after, did)
    ys = [r[13] for r in rows]
    vs = [r[0] for r in rows]
    turns = [r[8] for r in rows]
    n_yes = sum(ys)
    n_no = len(ys) - n_yes
    print(f"人类鸣了 {n_yes:,}，没鸣 {n_no:,}\n")

    def report(bonus: float, decay: float) -> tuple[float, float, float]:
        hit = sum(1 for v, t, y in zip(vs, turns, ys)
                  if y and v + bonus * decay ** max(0, t) >= THRESHOLD)
        mis = sum(1 for v, t, y in zip(vs, turns, ys)
                  if (not y) and v + bonus * decay ** max(0, t) >= THRESHOLD)
        rec = hit / n_yes
        fpr = mis / n_no
        #: 不平衡下的目标：召回为主，误鸣按 0.5 权重罚。
        f1 = 2 * rec * (1 - fpr) / max(1e-9, rec + (1 - fpr))
        return rec, fpr, f1

    print("## 基线（不加这一项）\n")
    rec0, fpr0, f10 = report(0.0, 1.0)
    print(f"召回 {rec0 * 100:.1f}%　误鸣 {fpr0 * 100:.1f}%　F1 {f10:.4f}\n")

    print("## 网格扫描\n")
    print("| bonus | decay | 召回 | 误鸣 | F1 |")
    print("|---|---|---|---|---|")
    best = (0.0, 1.0, f10)
    for bonus in (0.5, 1.0, 1.5, 1.8, 2.0, 2.5, 3.0, 4.0):
        for decay in (1.0, 0.95, 0.92, 0.90, 0.85, 0.80, 0.70):
            rec, fpr, f1 = report(bonus, decay)
            mark = ""
            if f1 > best[2]:
                best = (bonus, decay, f1)
                mark = " ←"
            print(f"| {bonus:.1f} | {decay:.2f} | {rec * 100:.1f}% "
                  f"| {fpr * 100:.1f}% | {f1:.4f}{mark} |")

    print(f"\n**最优：bonus={best[0]:.1f}　decay={best[1]:.2f}　F1={best[2]:.4f}**")
    rec, fpr, _ = report(best[0], best[1])
    print(f"对应召回 {rec * 100:.1f}%（基线 {rec0 * 100:.1f}%）、"
          f"误鸣 {fpr * 100:.1f}%（基线 {fpr0 * 100:.1f}%）")

    # 按组数拆，看这一项是不是只在门清有用
    print("\n## 分组的召回变化（最优参数）\n")
    print("| 组数 | 点数 | 召回（基线→加完） | 误鸣（基线→加完） |")
    print("|---|---|---|---|")
    for k in (0, 1, 2):
        sel = [r for r in rows if r[6] == k]
        if not sel:
            continue
        y_k = [r[13] for r in sel]
        ny = sum(y_k)
        nn = len(y_k) - ny
        if not ny or not nn:
            continue
        h0 = sum(1 for r in sel if r[13] and r[0] >= THRESHOLD)
        m0 = sum(1 for r in sel if not r[13] and r[0] >= THRESHOLD)
        h1 = sum(1 for r in sel
                 if r[13] and r[0] + best[0] * best[1] ** max(0, r[8]) >= THRESHOLD)
        m1 = sum(1 for r in sel
                 if (not r[13])
                 and r[0] + best[0] * best[1] ** max(0, r[8]) >= THRESHOLD)
        print(f"| {k} | {len(sel):,} | {h0 / ny * 100:.0f}% → {h1 / ny * 100:.0f}% "
              f"| {m0 / nn * 100:.0f}% → {m1 / nn * 100:.0f}% |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
