"""`value_weight` 的行为探针：看这一维改变了哪些鸣牌动作。

    python tools/check/probe_meld_value.py [种子数]

对每个 `meld.value_weight` 档（0 / 0.15 / 0.3）跑**同一批种子、四席同配置**，统计：
`should_meld` 的调用与采纳、`d_value` 的正负分布、采纳时打中张 / 幺九字的比例、
副露率与和牌 / 放铳 / 立直率。用途是「役种参数重标前只看行为」的阶段。

**不要拿它的顺位当强弱证据**——种子少、四席同配置，它只回答「动作变没变」。
另：`value_weight > 0` 时每场约 2.4 s（默认档 0.5 s），50 种子 × 3 档要 6 分钟。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "tune"))
sys.path.insert(0, str(ROOT / "tools" / "game"))

import quad  # noqa: E402
from run_env import play_lineup  # noqa: E402

import mjbot.act as act  # noqa: E402
import mjbot.meld as meld  # noqa: E402


def run(n_seeds: int, tiers=(0.0, 0.15, 0.3)) -> None:
    stats = {}

    def reset():
        stats.clear()
        stats.update(calls=0, take=0, take_pon=0, dv_pos=0, take_pos=0,
                     accept_calls=0, accept_ok=0, discard_mid=0, discard_yao=0,
                     melds=0, kyoku=0, wins=0, deals=0, riichis=0)

    orig_should = meld.should_meld
    orig_accept = act._meld_accept

    def should_patch(v, ctx, cfg=None, level=0.0):
        d = orig_should(v, ctx, cfg, level)
        stats["calls"] += 1
        if v.d_value > 0:
            stats["dv_pos"] += 1
        if d.take:
            stats["take"] += 1
            if ctx.meld_kind == "pon":
                stats["take_pon"] += 1
            if v.d_value > 0:
                stats["take_pos"] += 1
        return d

    def accept_patch(t, kind, win_tile, after_counts, banned, consumed):
        ok, discard = orig_accept(t, kind, win_tile, after_counts, banned, consumed)
        stats["accept_calls"] += 1
        if ok:
            stats["accept_ok"] += 1
            if discard is not None:
                if 9 <= discard < 27:
                    stats["discard_mid"] += 1
                elif discard >= 27 or discard % 9 in (0, 8):
                    stats["discard_yao"] += 1
        return ok, discard

    act._meld_accept = accept_patch
    act.should_meld = should_patch
    try:
        for vw in tiers:
            cfg, _ = quad._build(f"meld.value_weight={vw}")
            reset()
            for seed in range(n_seeds):
                r = play_lineup(seed, {s: cfg for s in range(4)})
                for seat in range(4):
                    st = r["seats"][seat]
                    stats["melds"] += st["melds"]
                    stats["kyoku"] += len(st["per_kyoku"])
                    stats["wins"] += st["wins"]
                    stats["deals"] += st["deals"]
                    stats["riichis"] += st["riichis"]
            k = max(1, stats["kyoku"])
            print(f"vw={vw:<4}  should_meld={stats['calls']:5d}  take={stats['take']:4d}"
                  f" (pon {stats['take_pon']:4d})  dv>0={stats['dv_pos']:5d}"
                  f"  take&dv>0={stats['take_pos']:4d}")
            print(f"          accept={stats['accept_calls']:5d} ok={stats['accept_ok']:4d}"
                  f"  打中张={stats['discard_mid']:4d} 打幺九字={stats['discard_yao']:4d}")
            print(f"          melds/kyoku={stats['melds']/k:.4f}  wins/kyoku={stats['wins']/k:.4f}"
                  f"  deals/kyoku={stats['deals']/k:.4f}  riichi/kyoku={stats['riichis']/k:.4f}"
                  f"  kyoku={stats['kyoku']}")
    finally:
        act._meld_accept = orig_accept
        act.should_meld = orig_should


if __name__ == "__main__":
    run(int(sys.argv[1]) if len(sys.argv) > 1 else 50)
