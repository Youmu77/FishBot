"""标定「混全带 / 混老头」这两道门禁：分档看「这手牌最后成没成」。

判据现在的形式：

    混全带：起始手牌「幺九 + 字牌」占比 >= 0.40 才给分（`chanta_side_min`，仍在跑）
    混老头：起始手牌「中张」占比   <= 0.25 才给分

**注意混老头那一道已经不是「门禁」了。** 那个 0.25 原来是配置字段
`honroutou_mid_max`，2026-12-11 删掉了（默认配置下完全不参与计算，见
`potential._OLD_HONROUTOU_MID_MAX` 那段注释）：`yaku_grad` 开着时它换成乘
`(1 − 中张占比)`，`yaku_grad=False` 那条老路径才读这个数。本探针量的是「人类
牌谱里这手牌最后有没有成」，和 bot 用哪个公式无关，所以结论仍然有效——
它只说明「按中张占比分档，混老头没有拐点可找」。

标签来自天凤 mjlog 的 `AGARI.yaku`（`mjlog2mjai` 把 yaku 丢了，这里直接读 XML）：

    23 = 混全帯幺九、33 = 純全帯幺九（算混全带成立）、31 = 混老頭

所以这一轮回答的是：**按起始手牌的占比分档，这些役的成立率有没有一个拐点**。
拐点在哪，门禁就该在哪。

    python tools/check/probe_yaku_gates.py 2000

结论（2026-12-08 23:16，见 `开发记录.md` 0.9.38）：**混全带的 0.40 有数据支持**
（0.31~0.39 档 1.7× 基准、0.39~0.47 档 4.7×，拐点正好在 0.40）；**混老头标不了**——
人类和出混老头的样本只有 0.02%，任何一档的成立率都是 0~0.1%，没有拐点可找。
"""
from __future__ import annotations

import gzip
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CORPUS = ROOT / "牌谱" / "human_new"

ATTR = re.compile(r'(\w+)="([^"]*)"')
TAG = re.compile(r"<(INIT|AGARI)\b([^>]*?)/?>")
YAO = set(range(0, 34, 9)) | set(range(8, 34, 9)) | set(range(27, 34))
MID = set(range(34)) - YAO


def _tiles(s: str) -> list[int]:
    """天凤的牌编码 `"123..."` → 种类 id（0~33）。126 = 赤五万，以此类推。"""
    out = []
    for tok in s.split(","):
        if not tok:
            continue
        n = int(tok)
        if n < 34:
            out.append(n)
        else:                                   # 赤五：51/52/53 → 4/13/22
            out.append((n // 10) * 9 + 4)
    return out


def scan_file(path: Path) -> list[tuple[float, float, int, int]]:
    try:
        text = gzip.decompress(path.read_bytes()).decode("utf-8", "replace")
    except Exception:                                    # noqa: BLE001
        return []
    out: list[tuple[float, float, int, int]] = []
    hands: dict[int, list[int]] = {}
    for m in TAG.finditer(text):
        tag = m.group(1)
        a = dict(ATTR.findall(m.group(2)))
        if tag == "INIT":
            oya = int(a.get("oya", "0") or 0)
            for p in range(4):
                #: 天凤的标签是 `hai0`~`hai3`（庄家起算），要换回绝对座位。
                seat = (oya + p) % 4
                hands[seat] = _tiles(a.get(f"hai{p}", ""))
        elif tag == "AGARI":
            who = int(a.get("who", "-1") or -1)
            if who < 0 or who not in hands:
                continue
            yaku = {int(x) for x in (a.get("yaku") or "").split(",") if x.strip()}
            #: `yaku` 是成对的 `id,值`，但成对解析要小心值可能是 0；取偶数位。
            raw = [x for x in (a.get("yaku") or "").split(",") if x.strip()]
            yaku = {int(raw[i]) for i in range(0, len(raw) - 1, 2)}
            h = hands[who]
            if len(h) != 13:
                continue
            n_yao = sum(1 for t in h if t in YAO)
            n_mid = sum(1 for t in h if t in MID)
            out.append((n_yao / 13, n_mid / 13,
                        1 if (23 in yaku or 33 in yaku) else 0,
                        1 if 31 in yaku else 0))
    return out


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    files = sorted(CORPUS.glob("*.mjlog"))[:n]
    if not files:
        print("没找到牌谱")
        return 1
    print(f"扫 {len(files)} 份（只看和了的局，只取和牌者那一家）……")

    rows: list[tuple[float, float, int, int]] = []
    with ProcessPoolExecutor(max_workers=10) as ex:
        for part in ex.map(scan_file, files, chunksize=16):
            rows.extend(part)
    if not rows:
        print("没样本")
        return 1
    print(f"{len(rows):,} 个「和牌者 × 其起始 13 张」样本")
    base_c = sum(r[2] for r in rows) / len(rows)
    base_h = sum(r[3] for r in rows) / len(rows)
    print(f"基准：混全带（含纯全带）{base_c * 100:.1f}%，"
          f"混老头 {base_h * 100:.1f}%")

    print("\n## 混全带：闸门看「幺九 + 字牌」占比\n")
    print("| 占比 | 样本 | 成立率 | 相对基准 |")
    print("|---|---|---|---|")
    for lo, hi in ((0.0, 0.24), (0.24, 0.31), (0.31, 0.39), (0.39, 0.47),
                   (0.47, 0.55), (0.55, 1.01)):
        sub = [r for r in rows if lo <= r[0] < hi]
        if not sub:
            continue
        rate = sum(r[2] for r in sub) / len(sub)
        print(f"| {lo:.2f}~{hi:.2f} | {len(sub):,} | {rate * 100:.1f}% | "
              f"{rate / base_c:.1f}× |")

    print("\n## 混老头：闸门看「中张」占比\n")
    print("| 中张占比 | 样本 | 成立率 | 相对基准 |")
    print("|---|---|---|---|")
    for lo, hi in ((0.0, 0.10), (0.10, 0.18), (0.18, 0.26), (0.26, 0.35),
                   (0.35, 0.50), (0.50, 1.01)):
        sub = [r for r in rows if lo <= r[1] < hi]
        if not sub:
            continue
        rate = sum(r[3] for r in sub) / len(sub)
        print(f"| {lo:.2f}~{hi:.2f} | {len(sub):,} | {rate * 100:.2f}% | "
              f"{rate / base_h:.1f}× |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
