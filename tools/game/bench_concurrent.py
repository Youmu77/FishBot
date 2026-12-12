#!/usr/bin/env python3
"""riichienv 能不能并发跑？三种方式各量一遍。

    python bench_concurrent.py [每轮场数] [worker 数]

比的是**墙钟时间**，不是 CPU 时间。三种：

    串行      一个进程一局接一局
    线程      ThreadPoolExecutor —— 能不能并行，全看 PyO3 那层有没有放 GIL
    进程      ProcessPoolExecutor —— 各自独立解释器，一定真并行

第三个才是「能不能拿来做批量回归」的答案；第二个只是想知道 GIL 这事有没有门。

还有一项单独的检查：**同进程里两个 env 交替 step，会不会互相污染。**
做法是拿同两个 seed 分别跑「单独跑」和「交替跑」，比对结果。不一致就说明
引擎有全局状态——那多线程那条路直接作废，不管时间多少。

## 并发时要注意的一件事

`play_one` 返回的动作日志和 mjai 回复列表很大（一场上千条），跨进程要序列化，
会把并行省下来的时间吃掉。所以这里只回摘要，明细留给单进程调试。
"""

from __future__ import annotations

import sys
from pathlib import Path

#: 让 `python tools/game/bench_concurrent.py` 和 `python -m tools.game.bench_concurrent` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import concurrent.futures as cf
import json
import sys
import time

from run_env import play_one


def work(seed: int) -> dict:
    """跑一场，只回摘要。"""
    r = play_one(seed)
    return {
        "seed": seed,
        "steps": r["steps"],
        "decisions": r["decisions"],
        "errors": len(r["errors"]),
        "illegal": r["illegal"],
        "score_sum": sum(r["scores"]),
        "scores": r["scores"],
        "ranks": r["ranks"],
        "actions": len(r["actions"]),
    }


def _fingerprint(r: dict) -> str:
    """一场对局的指纹：分数 + 步数 + 动作数。状态串扰会改掉它。"""
    return json.dumps([r["steps"], r["scores"], r["ranks"], r["actions"]],
                      sort_keys=True)


def run_seq(seeds):
    t0 = time.perf_counter()
    out = [work(s) for s in seeds]
    return out, time.perf_counter() - t0


def run_threads(seeds, workers):
    t0 = time.perf_counter()
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        out = list(ex.map(work, seeds))
    return out, time.perf_counter() - t0


def run_procs(seeds, workers):
    t0 = time.perf_counter()
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        out = list(ex.map(work, seeds))
    return out, time.perf_counter() - t0


def interleave_check(seed_a: int, seed_b: int) -> tuple[bool, str]:
    """同进程里两个 env 交替 step，结果要和各自单独跑一模一样。

    这跟多线程不是一回事：多线程是「同时」，这里是「交错」。但两者都会暴露
    同一类问题——引擎要是有全局可变状态（比如一个模块级的 RNG 或计数器），
    交错跑最先露馅，而且比多线程好复现。
    """
    from riichienv import ActionType, RiichiEnv

    solo = {}
    for s in (seed_a, seed_b):
        env = RiichiEnv(game_mode=2, seed=s)
        while not (env.done() if callable(getattr(env, "done", None)) else env.done):
            obs_all = dict(env.get_observations())
            pid = next((p for p in sorted(obs_all) if obs_all[p].legal_actions()), None)
            if pid is None:
                break
            acts = obs_all[pid].legal_actions()
            a = next((x for x in acts if x.action_type == ActionType.Discard), acts[0])
            env.step({pid: a})
        solo[s] = list(env.scores())

    envs = {
        seed_a: RiichiEnv(game_mode=2, seed=seed_a),
        seed_b: RiichiEnv(game_mode=2, seed=seed_b),
    }
    alive = set(envs)
    guard = 0
    while alive and guard < 200000:
        for s in list(alive):
            env = envs[s]
            if env.done() if callable(getattr(env, "done", None)) else env.done:
                alive.discard(s)
                continue
            obs_all = dict(env.get_observations())
            pid = next((p for p in sorted(obs_all) if obs_all[p].legal_actions()), None)
            if pid is None:
                alive.discard(s)
                continue
            acts = obs_all[pid].legal_actions()
            a = next((x for x in acts if x.action_type == ActionType.Discard), acts[0])
            env.step({pid: a})
            guard += 1

    same = all(list(envs[s].scores()) == solo[s] for s in (seed_a, seed_b))
    detail = "; ".join(f"seed {s}: 单独 {solo[s]} / 交替 {list(envs[s].scores())}"
                       for s in (seed_a, seed_b))
    return same, detail


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 4
    workers = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 4
    seeds = [5000 + i for i in range(n)]

    print(f"每轮 {n} 场，worker {workers}\n")

    seq, t_seq = run_seq(seeds)
    print(f"串行   {t_seq:6.2f} 秒   {n / t_seq:5.2f} 场/秒")
    bad = [r for r in seq if r["errors"] or r["illegal"] or r["score_sum"] != 100000]
    print(f"       错误 {len(bad)} 场，分数守恒 {sum(1 for r in seq if r['score_sum'] == 100000)}/{n}")

    thr, t_thr = run_threads(seeds, workers)
    print(f"线程   {t_thr:6.2f} 秒   {n / t_thr:5.2f} 场/秒   加速 {t_seq / t_thr:4.2f}×")
    same_thr = [_fingerprint(a) == _fingerprint(b) for a, b in zip(seq, thr)]
    print(f"       和串行逐场一致 {sum(same_thr)}/{n}")

    pro, t_pro = run_procs(seeds, workers)
    print(f"进程   {t_pro:6.2f} 秒   {n / t_pro:5.2f} 场/秒   加速 {t_seq / t_pro:4.2f}×")
    same_pro = [_fingerprint(a) == _fingerprint(b) for a, b in zip(seq, pro)]
    print(f"       和串行逐场一致 {sum(same_pro)}/{n}")

    print("\n交替跑（同进程两个 env 交错 step）：")
    ok, detail = interleave_check(5000, 5001)
    print(f"   {'一致' if ok else '不一致！'}")
    print(f"   {detail}")

    ok_all = (len(bad) == 0 and all(same_thr) and all(same_pro) and ok)
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
