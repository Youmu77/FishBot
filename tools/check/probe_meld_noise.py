"""`by_count` 的形状有没有被「按钮存在但牌理上不可能按」的候选污染。

    python tools/check/probe_meld_noise.py [牌谱/meld_rows_oh.jsonl]

## 为什么查这个

用户 2026-12-10 04:1x：「拟合的时候，语料库里面可能没有去噪（有按钮但不可能
进一步副露的牌，例如两面听牌没有额外打点的情况下，一般不可能碰雀头转单骑）」。

`fit_meld.py` 的候选口径是「`legal_actions` 里出现了 chi / pon」，**只要按钮在
就记一行**，不管牌理上该不该按。这些样本 `y = 0`（人类没按），会通过
`n_melds` / `shanten` 的分布把系数往「不鸣」那一侧拉。

最可疑的一格是 `route_cost_progress[0]`（听牌）：它由「人类听牌时只有 2.2% 会鸣」
定出 1.96，而听牌时的候选里恰恰塞满了「碰雀头转单骑」这种绝无可能的选择。

## 量什么

1. 听牌候选（`sh == 0`）占多少、鸣率多少
2. 其中「鸣了不退向听（`dsh == 0`）+ 被鸣的牌不是宝牌（`tdora == 0`）」的，
   占多少、鸣率多少 —— 这就是用户说的那一类
3. 把这一类剔掉之后，`n_melds` 各格的候选数和鸣率怎么变
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "牌谱" / "meld_rows_oh.jsonl"

if not path.exists():
    raise SystemExit(f"找不到 {path}")

#: (n_melds, shanten) → [候选, 鸣了]
grid: dict[tuple[int, int], list[int]] = defaultdict(lambda: [0, 0])
#: 听牌细分：(dsh, kind, tdora) → [候选, 鸣了]
sh0: dict[tuple[int, str, int], list[int]] = defaultdict(lambda: [0, 0])
#: 剔除可疑样本后的 n_melds 分布
clean_n: dict[int, list[int]] = defaultdict(lambda: [0, 0])
raw_n: dict[int, list[int]] = defaultdict(lambda: [0, 0])
by_kind: dict[str, list[int]] = defaultdict(lambda: [0, 0])

n_rows = 0
with path.open(encoding="utf-8") as fh:
    for line in fh:
        if not line.strip():
            continue
        r = json.loads(line)
        n_rows += 1
        n, sh = int(r["n"]), int(r["sh"])
        y = int(r["y"])
        kind = r.get("kind", "?")
        dsh = int(r.get("dsh", 0))
        tdora = int(r.get("tdora", 0))

        grid[(n, sh)][0] += 1
        grid[(n, sh)][1] += y
        raw_n[n][0] += 1
        raw_n[n][1] += y
        by_kind[kind][0] += 1
        by_kind[kind][1] += y
        if sh == 0:
            sh0[(dsh, kind, tdora)][0] += 1
            sh0[(dsh, kind, tdora)][1] += y

        #: **可疑样本**：已听牌 + 鸣了不退向听 + 被鸣的牌不是宝牌。
        #: 这一手按下去既不加番、也不推进手牌，只是把听牌型换一遍。
        if not (sh == 0 and dsh >= 0 and tdora == 0):
            clean_n[n][0] += 1
            clean_n[n][1] += y


def pct(a: int, b: int) -> str:
    return f"{100.0*a/b:.2f}%" if b else "—"


print(f"\n{path.name}：{n_rows:,} 个候选\n")

print("## 一、听牌（`sh == 0`）的候选细分\n")
tot = sum(v[0] for v in sh0.values())
tak = sum(v[1] for v in sh0.values())
print(f"听牌候选 **{tot:,}**（占全部 {100.0*tot/n_rows:.1f}%），"
      f"鸣了 {tak:,}，鸣率 **{pct(tak, tot)}**\n")
print("| `dsh` | `kind` | 被鸣牌是宝牌 | 候选 | 鸣了 | 鸣率 |")
print("|---|---|---|---|---|---|")
for (dsh, kind, tdora), (c, t) in sorted(
        sh0.items(), key=lambda kv: -kv[1][0])[:12]:
    print(f"| {dsh} | {kind} | {tdora} | {c:,} | {t:,} | {pct(t, c)} |")

print("\n## 二、`n_melds` 分布：原始 vs 剔除可疑样本\n")
print("| `n_melds` | 原始候选 | 原始鸣率 | 剔除后候选 | 剔除后鸣率 | 被剔掉 |")
print("|---|---|---|---|---|---|")
for n in sorted(raw_n):
    rc, rt = raw_n[n]
    cc, ct = clean_n.get(n, [0, 0])
    print(f"| {n} | {rc:,} | {pct(rt, rc)} | {cc:,} | {pct(ct, cc)} | "
          f"{rc - cc:,}（{pct(rc-cc, rc)}）|")

print("\n## 三、按 `kind`\n")
print("| `kind` | 候选 | 鸣了 | 鸣率 |")
print("|---|---|---|---|")
for kind, (c, t) in sorted(by_kind.items(), key=lambda kv: -kv[1][0]):
    print(f"| {kind} | {c:,} | {t:,} | {pct(t, c)} |")

print("\n## 四、`(n_melds, shanten)` 候选矩阵（原始）\n")
print("| `n` \\ `sh` | 0 | 1 | 2 | 3 | 4 | 5+ |")
print("|---|---|---|---|---|---|---|")
for n in sorted(raw_n):
    cells = []
    for sh in (0, 1, 2, 3, 4, 5):
        c, t = grid.get((n, sh), [0, 0])
        cells.append(f"{c:,}（{pct(t, c)}）" if c else "—")
    print(f"| {n} | " + " | ".join(cells) + " |")
