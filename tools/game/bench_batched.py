#!/usr/bin/env python3
"""riichienv 能不能「一个进程里批着跑 N 局」——MJX 那种批处理的等价物。

    python tools/game/bench_batched.py 8

## 为什么要单独量这一条

`bench_concurrent.py` 比的是「串行 / 线程 / 进程」，其中「串行」是一个进程
**一局接一局**跑，不是「一个进程同时拿着 N 个 env 轮着 step」。

这两件事不一样：

    进程池      N 个解释器，各自一个 env        —— 内存 ×N，但真并行
    单进程批    1 个解释器，N 个 env 交错 step  —— 内存 ×N 但只有一份代码，
                                                  而且能共用一次批量推理

后者就是 MJX / 大多数 RL 训练框架的做法（一个策略网络，同时喂 N 个环境）。
所以这条路的可行性决定了「以后要做自对抗训练，引擎这层撑不撑得住」。

## 这个测试用随机策略，不是我们的 bot

故意如此：要量的是**引擎的调度开销**，把 bot 的决策时间混进来就分不清了。
bot 一次决策 p50 约 2 ms，随机挑一张是微秒级，差两个数量级。

## 结果怎么读

如果「单进程批」的吞吐不比「进程池」差太多，说明引擎能批——
以后接训练管线时可以用「一份模型喂 N 个 env」，省掉 N 份模型加载。
反过来，如果单进程批明显更慢，说明 GIL 或者内部锁在打架，那批量只能靠进程池。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import concurrent.futures as cf
import time

from riichienv import ActionType, RiichiEnv

GAME_MODE = 2       # 半庄


def _step_once(env) -> bool:
    """推进这个 env 一步。返回 False 表示这局结束了。"""
    finished = env.done() if callable(getattr(env, "done", None)) else env.done
    if finished:
        return False
    obs_all = dict(env.get_observations())
    pid = next((p for p in sorted(obs_all) if obs_all[p].legal_actions()), None)
    if pid is None:
        return False
    acts = obs_all[pid].legal_actions()
    a = next((x for x in acts if x.action_type == ActionType.Discard), acts[0])
    env.step({pid: a})
    return True


def run_batched(seeds: list[int]) -> list[list[int]]:
    """一个进程里开 len(seeds) 个 env，交错 step 到全部结束。"""
    envs = [RiichiEnv(game_mode=GAME_MODE, seed=s) for s in seeds]
    alive = set(range(len(seeds)))
    guard = 0
    while alive and guard < 500000:
        for i in list(alive):
            if not _step_once(envs[i]):
                alive.discard(i)
            guard += 1
    return [list(e.scores()) for e in envs]


def run_one(seed: int) -> list[int]:
    env = RiichiEnv(game_mode=GAME_MODE, seed=seed)
    guard = 0
    while _step_once(env) and guard < 200000:
        guard += 1
    return list(env.scores())


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8
    seeds = [7000 + i for i in range(n)]
    print(f"{n} 局（半庄），随机策略\n")

    # 基线：一局一局来，一个进程
    t0 = time.perf_counter()
    for s in seeds:
        run_one(s)
    t_seq = time.perf_counter() - t0
    print(f"单进程串行    {t_seq:6.2f} 秒   {n / t_seq:5.2f} 局/秒")

    # 进程池
    t0 = time.perf_counter()
    with cf.ProcessPoolExecutor(max_workers=n) as ex:
        solo = list(ex.map(run_one, seeds))
    t_proc = time.perf_counter() - t0
    print(f"进程池 {n:2d}     {t_proc:6.2f} 秒   {n / t_proc:5.2f} 局/秒   "
          f"加速 {t_seq / t_proc:4.2f}×")

    # 单进程批：N 个 env 交错
    t0 = time.perf_counter()
    batched = run_batched(seeds)
    t_bat = time.perf_counter() - t0
    print(f"单进程批 {n:2d}   {t_bat:6.2f} 秒   {n / t_bat:5.2f} 局/秒   "
          f"加速 {t_seq / t_bat:4.2f}×")

    same = sum(1 for a, b in zip(solo, batched) if a == b)
    print(f"\n批着跑和单独跑结果一致 {same}/{n}")
    print(f"分数守恒 {sum(1 for x in batched if sum(x) == 100000)}/{n}")
    return 0 if same == n else 1


if __name__ == "__main__":
    sys.exit(main())
