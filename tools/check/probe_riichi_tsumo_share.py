#!/usr/bin/env python3
"""立直和牌里自摸占多少——全量核对 49.1%。

    python tools/check/probe_riichi_tsumo_share.py            # 全量（16,713 份）
    python tools/check/probe_riichi_tsumo_share.py --n 600    # 等步长抽样

判据（见 `开发记录.md` 0.9.90）：

* **立直和牌**：这一局的 `hora`，actor 在本局有过 `reach`。
* **自摸**：`hora.target == hora.actor`。mjai 的 `hora` 没有 `tsumo` 字段，
  自摸和荣和靠对家区分——这是 0.9.90 那次踩过的坑（第一版按字段判，自摸率
  统计出来是 0.0%）。

`reach` 用的是**宣言**那一刻，不是 `reach_accepted`：宣言后别人荣和的话这局
就结束了，立直者的 `hora` 根本不存在，所以不影响。
"""
from __future__ import annotations

import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjlog2mjai import parse                              # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"


def scan(path: str) -> tuple[int, int, str | None]:
    """(立直和牌数, 其中自摸数, 致命错误)。"""
    try:
        events, _w = parse(Path(path).read_bytes())
    except Exception as exc:                              # noqa: BLE001
        return 0, 0, f"{Path(path).name}: {type(exc).__name__}"
    riichi: set = set()
    total = tsumo = 0
    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            riichi = set()
        elif t == "reach":
            riichi.add(ev.get("actor"))
        elif t == "hora":
            a = ev.get("actor")
            if a in riichi:
                total += 1
                if ev.get("target") == a:
                    tsumo += 1
    return total, tsumo, None


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    n = 0
    if "--n" in sys.argv:
        n = int(sys.argv[sys.argv.index("--n") + 1])
    files = sorted(CORPUS.glob("*.mjlog"))
    if n and n < len(files):
        step = len(files) / n
        files = [files[int(i * step)] for i in range(n)]
    workers = min(16, os.cpu_count() or 1)
    print(f"{len(files)} 份，{workers} 个进程……", flush=True)
    total = tsumo = 0
    bad: list[str] = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for ts, tn, err in ex.map(scan, [str(p) for p in files], chunksize=8):
            total += ts
            tsumo += tn
            if err:
                bad.append(err)
    if not total:
        print("一个立直和牌都没统计到——判据有问题")
        return 1
    print(f"立直和牌 {total:,} 次，其中自摸 {tsumo:,} 次")
    print(f"**自摸占比 {tsumo / total:.4f}**（{tsumo / total:.2%}）")
    if bad:
        print(f"解析失败 {len(bad)} 份，前几条：{bad[:3]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
