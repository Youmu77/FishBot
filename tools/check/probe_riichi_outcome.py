#!/usr/bin/env python3
"""立直后的结局构成：自摸 / 荣和 / 放铳 / 被自摸 / 别家荣和 / 流局。

    python tools/check/probe_riichi_outcome.py            # 全量（16,713 份）
    python tools/check/probe_riichi_outcome.py --n 600    # 等步长抽样

统计单位是**一次立直成立**（`reach_accepted` 事件），不是局：

* 宣言牌放铳的立直**不算**——那时 `reach` 已经发了、却没有 `reach_accepted`，
  立直根本没成立，立直棒也不用交。用 `reach` 当标记会把这批算进「立直后放铳」。
* 一局里可能有多个立直（不同座位），每个各记一次。
* `hora.target == hora.actor` 是自摸；否则 `target` 是放铳者（mjai 的 `hora`
  没有 `tsumo` 字段，见 `开发记录.md` 0.9.90）。
"""
from __future__ import annotations

import os
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjlog2mjai import parse                              # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

KEYS = ("tsumo", "ron", "deal_in", "tsumo_by_other", "ron_by_other", "ryukyoku")


def scan(path: str) -> tuple[Counter, Counter, str | None]:
    """(结局计数, 流局原因计数, 致命错误)。"""
    try:
        events, _w = parse(Path(path).read_bytes())
    except Exception as exc:                              # noqa: BLE001
        return Counter(), Counter(), f"{Path(path).name}: {type(exc).__name__}"
    out = Counter()
    ry_reason = Counter()
    accepted: set = set()
    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            accepted = set()
        elif t == "reach_accepted":
            accepted.add(ev.get("actor"))
        elif t == "hora":
            a = ev.get("actor")
            tgt = ev.get("target")
            if a in accepted:
                out["tsumo" if tgt == a else "ron"] += 1
            else:
                for L in accepted:
                    if tgt == L:
                        out["deal_in"] += 1
                    elif tgt == a:
                        out["tsumo_by_other"] += 1
                    else:
                        out["ron_by_other"] += 1
            accepted = set()
        elif t == "ryukyoku":
            for _L in accepted:
                out["ryukyoku"] += 1
            ry_reason[str(ev.get("reason", "?"))[:12]] += 1
            accepted = set()
    return out, ry_reason, None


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
    total = Counter()
    reason = Counter()
    bad: list[str] = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for c, r, err in ex.map(scan, [str(p) for p in files], chunksize=8):
            total.update(c)
            reason.update(r)
            if err:
                bad.append(err)
    whole = sum(total[k] for k in KEYS)
    if not whole:
        print("一条立直成立都没统计到——判据有问题")
        return 1
    label = {
        "tsumo": "自摸（自己摸到）",
        "ron": "荣和（自己荣和）",
        "deal_in": "放铳（自己点炮）",
        "tsumo_by_other": "被自摸（别家自摸，自己付）",
        "ron_by_other": "别家荣和（第三家点炮，自己旁观）",
        "ryukyoku": "流局",
    }
    print(f"\n立直成立 {whole:,} 次\n")
    print("| 结局 | 次数 | 占比 |")
    print("|---|---|---|")
    for k in KEYS:
        print(f"| {label[k]} | {total[k]:,} | {total[k] / whole:.2%} |")
    win = total["tsumo"] + total["ron"]
    print(f"\n**立直后和率 {(win) / whole:.2%}**（自摸 {total['tsumo'] / whole:.2%}"
          f" + 荣和 {total['ron'] / whole:.2%}）")
    print(f"**和牌里自摸占比 {total['tsumo'] / win:.2%}**"
          f"（分母只算和牌：{win:,}）")
    lose = total["deal_in"] + total["tsumo_by_other"] + total["ron_by_other"]
    print(f"**立直后失点 {lose / whole:.2%}**（放铳 + 被自摸 + 别家和）")
    if reason:
        print(f"\n流局原因：{dict(reason.most_common(5))}")
    if bad:
        print(f"解析失败 {len(bad)} 份，前几条：{bad[:3]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
