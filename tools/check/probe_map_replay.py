"""重放报 `[map]` 的种子，把**完整**场况打出来（`quad` 的汇总会截断）。

    python tools/check/probe_map_replay.py 1547593668 1547636873
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "tune"))

from run_env import play_lineup                        # noqa: E402
from tools.tune import quad                            # noqa: E402

seeds = [int(x) for x in sys.argv[1:]] or [1547593668]
cfg, _kw = quad._build("")

for seed in seeds:
    r = play_lineup(seed, {s: cfg for s in range(4)})
    errs = {s: e for s, e in r["errors"].items() if e}
    print(f"\n===== seed {seed}：{sum(len(v) for v in errs.values())} 条 =====")
    for seat, items in errs.items():
        for kind, detail in items:
            print(f"\n--- 座位 {seat} [{kind}] ---")
            snap = detail.get("snapshot", {})
            print("want ", json.dumps(detail.get("want"), ensure_ascii=False))
            print("legal", json.dumps(detail.get("legal"), ensure_ascii=False))
            print("last ", json.dumps(detail.get("last"), ensure_ascii=False))
            print("bakaze/kyoku/honba/oya/me:",
                  snap.get("bakaze"), snap.get("kyoku"), snap.get("honba"),
                  snap.get("oya"), snap.get("me"))
            print("turn", snap.get("turn"), "scores", snap.get("scores"))
            print("hand", snap.get("hand"))
            print("melds", json.dumps(snap.get("melds"), ensure_ascii=False))
            print("riichi", snap.get("riichi"))
            print("dora", snap.get("dora_markers"))
            print("river", json.dumps(snap.get("river"), ensure_ascii=False))
            break   # 同一个座位只打第一条，后面是重复的
