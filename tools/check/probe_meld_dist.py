"""一次「局 × 座」最终有几组副露，人类牌谱里的分布。

**比「每局鸣牌次数」干净在哪**：次数把「几局」和「谁鸣的」混在一起，而且吃碰杠
权重不同（杠只加一组、加杠根本不加）。分布直接回答「这一局这一家最后摆了几组」。

    python tools/check/probe_meld_dist.py                    # 2000 份
    python tools/check/probe_meld_dist.py 5000
    python tools/check/probe_meld_dist.py 5000 --no-ankan    # 和 bot 侧同口径

副露组数有**两种口径，选哪个取决于跟谁比**：

* **默认（含暗杠）**：`chi` / `pon` / `daiminkan` / `ankan` 各 +1，`kakan` +0
  （加杠是把已有的碰换掉，组数不变）。这是「我摆了几组副露」的字面意思。
* **`--no-ankan`（不含暗杠）**：只数 `chi` / `pon` / `daiminkan`。**和 bot 侧同口径**——
  `tools/game/run_env.py:603` 的「n 副露率」只数这三种，暗杠和加杠都不进。
  要拿人类分布去比 `quad_scan` 输出的 `满1/满2/满3`，**必须加这个开关**，否则会偏高
  0.011 的均值、0.8pp 的满1（实测 2026-12-11 20:04，`测试日志.md`（已删） 同日条）。

bot 那一侧的同一指标由 `sweep_threshold.py` 出（只统计座位 0），正本口径见
`run_env.py:592-610`。
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjlog2mjai import parse                                  # noqa: E402
from meld_kinds import MELD_ADD_KAN, MELD_OPEN                # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

#: 算作「新增一组副露」的事件。**默认含暗杠**，见模块 docstring 的两种口径。
#: 两个常量都来自 `tools/corpus/meld_kinds.py`——那里写清了哪个是正本，
#: 别再在这里现定义（18 份探针各定义一份就是这个坑的来处）。
MELD_ADD = MELD_ADD_KAN


def scan_file(path: Path, meld_set: tuple[str, ...] = MELD_ADD) -> list[int]:
    """这份牌谱里每个「局 × 座」的最终副露组数。"""
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                        # noqa: BLE001
        return []
    out: list[int] = []
    cnt = [0, 0, 0, 0]
    started = False
    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            if started:
                out.extend(cnt)
            started = True
            cnt = [0, 0, 0, 0]
        elif t in meld_set:
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                cnt[a] += 1
    if started:
        out.extend(cnt)
    return out


def main() -> int:
    #: `--no-ankan` 是开关，别被当成份数（`int("--no-ankan")` 会炸）。
    argv = [a for a in sys.argv[1:] if not a.startswith("--")]
    n = int(argv[0]) if argv else 2000
    no_ankan = "--no-ankan" in sys.argv
    meld_set = MELD_OPEN if no_ankan else MELD_ADD

    files = sorted(CORPUS.glob("*.mjlog"))[:n]
    if not files:
        print("没找到牌谱")
        return 1
    print(f"扫 {len(files)} 份人类牌谱……（口径："
          f"{'不含暗杠，和 bot 侧一致' if no_ankan else '含暗杠'}）")

    all_counts: list[int] = []
    with ProcessPoolExecutor(max_workers=8) as ex:
        #: `partial` 是为了把 `meld_set` 带进子进程——Windows 下是 spawn，
        #: 光靠模块级全局变量传不过去。
        for part in ex.map(partial(scan_file, meld_set=meld_set), files,
                           chunksize=32):
            all_counts.extend(part)

    total = len(all_counts)
    if not total:
        print("一个座位都没抽到")
        return 1

    dist = [0, 0, 0, 0, 0]
    for c in all_counts:
        dist[min(c, 4)] += 1

    print(f"\n局 × 座 {total:,} 个（{total // 4:,} 局）")
    print(f"平均每组座位 {sum(all_counts) / total:.3f} 组副露\n")
    print("| 副露组数 | 座位数 | 占比 |")
    print("|---|---|---|")
    labels = ["0 组（门清）", "1 组", "2 组", "3 组", "4 组及以上"]
    for i, lab in enumerate(labels):
        print(f"| {lab} | {dist[i]:,} | {dist[i] / total * 100:.2f}% |")

    print(f"\n至少一副露 {100 - dist[0] / total * 100:.2f}%"
          f"　两副露以上 {100 - (dist[0] + dist[1]) / total * 100:.2f}%"
          f"　三副露以上 {100 - (dist[0] + dist[1] + dist[2]) / total * 100:.2f}%")

    p1 = 1 - dist[0] / total
    p2 = 1 - (dist[0] + dist[1]) / total
    p3 = 1 - (dist[0] + dist[1] + dist[2]) / total
    if p1 and p2:
        print(f"\n衰减比 满1→满2 **{p2 / p1:.3f}**、满2→满3 **{p3 / p2:.3f}**")
    return 0


if __name__ == "__main__":
    sys.exit(main())
