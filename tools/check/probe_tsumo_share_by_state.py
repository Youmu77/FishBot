#!/usr/bin/env python3
"""立直 / 默听 / 副露三种状态下的自摸占比。

    python tools/check/probe_tsumo_share_by_state.py            # 全量
    python tools/check/probe_tsumo_share_by_state.py --n 600

口径（单位是**一次和牌**）：

* **立直**：本局该座位有 `reach_accepted`。
* **副露**：本局有 `pon` / `chi` / `kan`（大明杠、加杠）。**`ankan` 不算**——
  暗杠不破门清，和牌时仍算默听。
* **默听**：门清、本局未立直、未副露。不管他「当时能不能立」——那要回放每个
  听牌时刻，这里只按和牌时的状态分。

自摸判据是 `hora.target == hora.actor`（mjai 的 `hora` 没有 `tsumo` 字段）。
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

STATES = ("riichi", "damaten", "open")
LABEL = {"riichi": "立直", "damaten": "默听", "open": "副露"}


def scan(path: str) -> tuple[dict, str | None]:
    try:
        events, _w = parse(Path(path).read_bytes())
    except Exception as exc:                              # noqa: BLE001
        return {}, f"{Path(path).name}: {type(exc).__name__}"
    out = {k: [0, 0] for k in STATES}   # [和牌数, 自摸数]
    accepted: set = set()
    opened: set = set()
    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            accepted = set()
            opened = set()
        elif t == "reach_accepted":
            accepted.add(ev.get("actor"))
        elif t in ("pon", "chi", "kan"):
            opened.add(ev.get("actor"))
        elif t == "hora":
            a = ev.get("actor")
            if a in accepted:
                key = "riichi"
            elif a in opened:
                key = "open"
            else:
                key = "damaten"
            out[key][0] += 1
            if ev.get("target") == a:
                out[key][1] += 1
    return out, None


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
    workers = min(12, os.cpu_count() or 1)
    print(f"{len(files)} 份，{workers} 个进程……", flush=True)
    total = {k: [0, 0] for k in STATES}
    bad: list[str] = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for c, err in ex.map(scan, [str(p) for p in files], chunksize=8):
            for k in STATES:
                total[k][0] += c.get(k, [0, 0])[0]
                total[k][1] += c.get(k, [0, 0])[1]
            if err:
                bad.append(err)
    whole = sum(v[0] for v in total.values())
    if not whole:
        print("一条和牌都没统计到")
        return 1
    print("\n| 状态 | 和牌数 | 自摸数 | **自摸占比** |")
    print("|---|---|---|---|")
    for k in STATES:
        w, ts = total[k]
        print(f"| {LABEL[k]} | {w:,} | {ts:,} | "
              f"**{ts / w:.2%}** |" if w else f"| {LABEL[k]} | 0 | 0 | — |")
    print(f"\n三类合计 {whole:,} 次和牌")
    if bad:
        print(f"解析失败 {len(bad)} 份，前几条：{bad[:3]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
