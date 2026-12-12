#!/usr/bin/env python3
"""复盘 seed=10900 那次 `map` 异常：bot 想荣和，引擎不给。

    python tools/game/probe_10900.py [seed]

**对局逻辑原样复用 `run_env.play_one`**，只在出错那一刻插进来 dump 现场。
自己另写一套循环是不行的——对手代理打法一变，牌局走向全变，异常也就不复现了。

打出来的东西：

    手牌 / 副露 / 四家牌河 / 我们算的役和番 / 引擎的 legal / 最近 40 条事件
    以及「我上次打牌之后别人打了什么」——专门用来判同巡振听
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json

from riichienv import ActionType, RiichiEnv

import run_env as R
from mjbot.act import _can_win, _furiten, _score_win
from mjbot.shape import is_win
from mjbot.tiles import name_of, to_id


def _ns(ids) -> str:
    return " ".join(name_of(i) for i in ids)


def dump(state, legal, obs, err, log) -> None:
    me = state.me
    want = to_id(err["want"].get("pai", "?"))
    print("=" * 74)
    print("出事的这一手")
    print("=" * 74)

    print(f"\n引擎给的最后一条事件：{err['last']}")
    print(f"bot 想做的：{err['want']}")

    print("\n── 我的手牌 ──")
    if state.drawn is not None:
        print(f"  刚摸：{name_of(state.drawn)}")
    print(f"  手牌：{_ns(sorted(state.hand))}")
    for m in state.melds[me]:
        print(f"  副露：{m['kind']} {[name_of(t) for t in m['tiles']]}")
    print(f"  引擎 obs.hand（136）：{list(obs.hand)}")
    print(f"  立直：{state.riichi}  need={state.need}")

    print("\n── 四家牌河 ──")
    for p in range(4):
        print(f"  座位{p}{' ← 我' if p == me else ''}：{_ns(state.river[p])}")

    print("\n── 引擎的 legal ──")
    for a in legal:
        print(f"  {R._as_dict(a.to_mjai())}")

    print("\n── 引擎 obs 上有哪些字段（看有没有振听）──")
    print(f"  {[x for x in dir(obs) if not x.startswith('_')]}")

    print("\n── bot 怎么判的 ──")
    if want is None:
        print("  想和的牌读不出来")
    else:
        counts = state.my_counts()
        counts[want] += 1
        r = _score_win(state, want, False)
        print(f"  想和：{name_of(want)}")
        print(f"  和了型 is_win           ：{is_win(counts, state.need)}")
        print(f"  通常振听 _furiten       ：{_furiten(state)}")
        print(f"  discarded_ever 有这一张 ：{want in state.discarded_ever}")
        print(f"  我打过的牌：{_ns(sorted(state.discarded_ever))}")
        print(f"  我打过它吗：{name_of(want) in [_ns([t]) for t in state.discarded_ever]}")
        print(f"  _score_win              ：han={r['han']} yakuman={r['yakuman']} "
              f"fu={r.get('fu')}")
        print(f"  役种                    ：{r.get('yaku')}")
        print(f"  有役？                  ：{_can_win(r)}")
        print(f"  furiten_turn={state.furiten_turn} "
              f"furiten_riichi={state.furiten_riichi} "
              f"riichi_waits={state.riichi_waits}")

    print("\n── 我上次打牌之后别人打过什么（同巡振听）──")
    since = None
    for i in range(len(log) - 1, -1, -1):
        ev = log[i]
        if ev.get("actor") == me and ev.get("type") == "dahai":
            since = i
            break
    if since is None:
        print("  （我还没打过牌）")
    else:
        print(f"  从 log[{since}] {json.dumps(log[since], ensure_ascii=False)} 之后：")
        for ev in log[since + 1:]:
            if ev.get("type") == "dahai":
                hit = " ★ 同巡打过这张" if to_id(ev.get("pai", "?")) == want else ""
                print(f"    座位{ev.get('actor')} 打 {ev.get('pai')}{hit}")

    print("\n── 最近 30 条事件 ──")
    for i, ev in enumerate(log[-30:]):
        print(f"  {len(log) - 30 + i:4d}  {json.dumps(ev, ensure_ascii=False)}")


def run(seed: int) -> int:
    R.meta.begin_game(seed=seed)
    env = RiichiEnv(game_mode=2, seed=seed)
    bot = R.BotSeat()
    simple = R.SimpleAgent()
    steps = 0
    dumped = False

    while steps < 30000:
        done = env.done() if callable(getattr(env, "done", None)) else env.done
        if done:
            break
        obs_all = dict(env.get_observations())
        bot.sync(env.mjai_log)

        pid = None
        for p in sorted(obs_all):
            if obs_all[p].legal_actions():
                pid = p
                break
        if pid is None:
            break

        obs = obs_all[pid]
        legal = obs.legal_actions()

        if pid == 0:
            n_before = len(bot.errors)
            action = bot.act(legal, obs)
            if len(bot.errors) > n_before:
                kind, detail = bot.errors[-1]
                if kind == "map" and not dumped:
                    dumped = True
                    dump(bot.state, legal, obs, detail, env.mjai_log)
            if action is None:
                discards = [a for a in legal if a.action_type == ActionType.Discard]
                action = discards[0] if discards else next(
                    (a for a in legal if a.action_type == ActionType.Pass), legal[0])
            bot.done_batch()
        else:
            action = simple.choose(obs, legal)

        env.step({pid: action})
        steps += 1

    print(f"\n跑完 {steps} 步，" + ("已抓到现场" if dumped else "没复现"))
    return 0 if dumped else 1


if __name__ == "__main__":
    sys.exit(run(int(sys.argv[1]) if len(sys.argv) > 1 else 10900))
