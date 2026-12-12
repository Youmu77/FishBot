"""抓 `wall_left` 和引擎不一致的现场，看是哪一步错位。

    python tools/check/diag_wall_left.py 30

不猜，只打印事实：那一刻的手牌数、`drawn`、四家牌河、四家副露、以及
**上一批新进来的 mjai 事件**（`self.batch`）——错位就藏在那一批里。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))

import riichienv


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30

    import run_env
    from mjbot.feat import wall_left

    live: dict[str, int] = {}
    orig_get = riichienv.RiichiEnv.get_observations

    def get_obs(self):
        live["wall"] = len(self.wall)
        live["rinshan"] = int(self.rinshan_draw_count)
        return orig_get(self)

    riichienv.RiichiEnv.get_observations = get_obs

    BotSeat = run_env.BotSeat
    orig_act = BotSeat.act
    hits: list[str] = []

    def act(self, legal, obs):
        if getattr(obs, "player_id", None) == 0 and "wall" in live:
            ours = wall_left(self.state)
            theirs = live["wall"] - 14
            if ours != theirs:
                st = self.state
                melds = [f"{m.get('kind')}x{len(m['tiles'])}"
                         for seat in range(4) for m in st.melds[seat]]
                evs = [e.get("type", "?") for e in self.batch]
                hits.append(
                    f"diff={ours - theirs:+d}  ours={ours} engine={theirs} "
                    f"rinshan={live['rinshan']}\n"
                    f"    hand={len(st.hand)} drawn={st.drawn!r} "
                    f"mine%3={len(st.hand) % 3}\n"
                    f"    river={[len(r) for r in st.river]} melds={melds}\n"
                    f"    batch={evs}\n"
                    f"    obs_hand={len(obs.hand)} legal={len(legal)}"
                )
        return orig_act(self, legal, obs)

    BotSeat.act = act
    try:
        for i in range(n):
            run_env.play_one(9100 + i)
            if len(hits) >= 12:
                break
    finally:
        BotSeat.act = orig_act
        riichienv.RiichiEnv.get_observations = orig_get

    print(f"{n} 场里抓到的前 {len(hits)} 个不一致现场：\n")
    for h in hits[:12]:
        print(h)
        print("-" * 70)
    return 0


if __name__ == "__main__":
    sys.exit(main())
