#!/usr/bin/env python3
"""两个配置各占两个座位，同一副牌直接对打。

    python tools/tune/duel.py 400 A基准 现役
    python tools/tune/duel.py 400 all off

## `n` 是半庄数，不是小局数

一个种子跑**两场**半庄（场风 E→S，约 9 小局），`play_lineup` 内部就是
`RiichiEnv(game_mode=2)`。所以 `600` = 600 半庄 = 300 种子 × 每次两场 ≈ 5,500
小局。别按「局」去换算，这个数写小了三倍。2026-12-09 实测：seed 10800/10801
分别 10 / 9 小局，场风都是 `{E, S}`。

## 为什么不用轮空那套

已退役的 `lineup_practice.py` 是「N 选 4 轮空」，每个配置的「相对 2.5」混着
**桌上坐的是谁**。
上一轮 A 和现役的差，5 配置下 0.44（t=−3.1/+4.3），6 配置下 0.17（t=−1.2/+1.3），
同样 400 半庄——差的全是对手组成。

两两对打把这件事去掉：只有两个配置，各两个座位，顺位和恒为 10，所以 X 的平均顺位
直接就是对照，配对差就是 `X − 2.5`。

## 座位怎么分：恒为对家，每种子两场（2026-12-11 改）

X 占 0/2、Y 占 1/3（**恒为对家，全程不换**），同一个种子跑**两场**：X 先占 0/2，
再占 1/3。两场取均值，作为一个种子的观测。

**为什么要两场**：0/2 与 1/3 两个座位组之间有固定组差（0 号位每半庄都是东一庄、
开局平点；2 号位总在东三；1 号位东二、3 号位东四）。只做一半会把这个常数送进
配对差，n 再大也不会被稀释。同一副牌山跑两遍、两侧对调，组差**在种子内部就
抵消**，配对差只剩配置本身的差——和 `quad.py --group 4` 是同一个思想。

**为什么对家而不是相邻**：对家布局局内对称（X 的上家是 Y 的下家，互为镜像），
且与 2v2-r（`duel_gain` / `duel_value`）同一结构。相邻布局
（X 坐 0/1，互为上下家）是另一种牌局结构，**历史 2v2 数字因此作废**（0.9.143）。

**配对单位是种子，不是半庄**：`600` 半庄 = 300 个种子 × 2 场，t 的分母是 300。

## 看什么

|值|含义|
|---|---|
|`x_rank − 2.5`|负数 = X 比 Y 打得好。一半的差值，所以 0.1 已经不小|
|`t`|同一种子两场的配对差除标准误，`|t| > 2` 才算分得开（n = 种子数）|
|一位率…四位率|**半庄级**，分母 2n（一侧两个座位 × 半庄数）。两侧顺位耦合，只看「X 比 Y 多抢到几次」|
|包办前二 / 包办后二|一侧两个座位一起进前二 / 一起掉进后二|

**小局口径的那几项（和了率、放铳率、立直率）不能拿来判显著性。** 它们的分母是
座位局，同一半庄里九个小局高度相关，当独立样本会把 t 抬得虚高。判 X 和 Y 谁强，
只认 `t`（**每种子一个观测，n = 种子数 = 半庄数 / 2**）和半庄级的顺位分布。

配置名从下面的 `CONFIGS` 里取，另外内置档位名 `all` / `meld-only`，
与 `simple.py` 的档位逐字对齐（同一套开关，两边的数字能放一起看）。所以

    python tools/tune/duel.py 400 all meld-only   # 全开 vs 只留副露

**`off` / `off+plan` 2026-12-14 已删**（0.9.231）：全关档在 `Weights.shanten`
改成可交易分数后流局率 55%（0.9.228 实测），不再是对照用的干净基线。

**`all+plan` / `all-noplan` / `all+tsumo` 三个名字 2026-12-11 全删。** `all` 自己
就含 planner 和 value，`all+plan` 只是别名、留着让人以为还差一层；`all-noplan` 是
0.9.110 前后的旧口径；`all+tsumo` 早就和 `all` 同值（`tsumo_share` 走代码默认
0.4733）。**要量 planner 的单独贡献，用 `quad.py --group 4` / `quad_scan.py`
显式给 `plan.enabled=false`。** 开发记录和测试日志里的历史命令原样保留，不再执行。

`--dump <path>` 把逐半庄的行写成 JSONL（每场一行，按 `seed` 能配成对）：跑一次贵，
落盘之后换口径、加指标、做分层都不用重跑。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
#: 默认种子走 `seeds.random_seeds`，它在 `tools/check` 里。
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "check"))

import concurrent.futures as cf
import json
import math
import os
import statistics
import time
from collections import Counter

from mjbot.meld import MeldConfig
from mjbot.scope import ScopeConfig
from mjbot.style import StyleConfig
from reward import RANK_PTS  # noqa: E402  （tools/game，顺位分和 simple.py 共用一份）


#: `tools/check/simple.py` 那三档，名字可以直接当配置名用。
#:
#: 值 = `(meld, scope, riichi, winrate, planner)` 五个开关；`style` 一律关、
#: `potential` 一律给 `None`（不碰）。**前四档的口径必须和 `baseline._init`
#: 逐字一致**——2v2 的「全开 vs 全关」和单人基线要是同一套开关，否则两个数字
#: 没法放在一起看。
#:
#: `planner` 那两档不是 baseline 的：`simple.py` 里没有它，因为它是设计里
#: 「还没验证」的一层，默认关。`all+plan` = `all` 之上只多开 planner 一个，
#: 拿来单独量它对顺位的影响。
#: ## 2026-12-10 06:20：`all` 现在**含 planner**
#:
#: 用户定：「场况层必进基线，所有除 vs 3 simple agent 之外的测试基线都是
#: `all+plan`（以后将此计为 `all`）。」
#:
#: 原来 `planner` 是「设计里还没验证的一层」，挂在 `all` 之外、默认关。那样
#: 所有效果基线测的都是一个**缺了场况**的 bot——点数、名次、剩余局数一个都不看。
#: `probe_case.py` 那次实测把这件事照出来了：三组不同点数跑出完全一样的
#: `aggr=1.00 speed=1.00 points=1.00`。
#:
#: * `all` = meld + scope + riichi + winrate + **planner** + **value(depth 1)**
#: * `all+plan` / `all-noplan` / `all+tsumo` **2026-12-11 全删**（用户定）：`all`
#:   自己就含 planner 和 value，那三个名字只制造「差一层」的错觉。量 planner 的
#:   单独贡献改用 `quad.py --group 4` 显式 `plan.enabled=false`。
#:
#: **第 6 位是 `value`（2026-12-11 补，0.9.141 的尾巴）。** 原来这里是五元组、
#: `_cfg` 返回七元组，`value` 那格靠 `apply_seat_cfg` 补 `None`；而 `None` 是
#: 「回代码默认」——0.9.141 把 `ValueConfig` 默认翻成开后，`duel.py` 的 `off`
#: 档**实际带着 value depth 1**，和 `simple.py 150 off`（显式关）不是同一个
#: 配置。现在显式给：`off` / `meld-only` / `off+plan` 关，其余开。
#: 原 `lineup_practice.py` 的陪练阵容（2026-12-14 该脚本退役，配置表迁到这里，
#: 供 `_cfg` 按名字取用；原来的 `lineup()` 轮空逻辑随脚本一起删了）。
_A_MELD = MeldConfig(enabled=False, allow_chi=False, pon_requires_yakuhai=True)
_A_SCOPE = ScopeConfig(enabled=True, enter_shanten_above=1,
                       danger_cap_defend=0.0, step_out=0.0)
_OFF_STYLE = StyleConfig(enabled=False)

CONFIGS: list[tuple[str, tuple]] = [
    ("A 基准", (_A_MELD, _A_SCOPE, _OFF_STYLE)),
    ("B 全攻", (_A_MELD, ScopeConfig(enabled=False), _OFF_STYLE)),
    ("C 早守", (_A_MELD, ScopeConfig(enabled=True, enter_shanten_above=1,
                                     enter_river_above=58,
                                     danger_cap_defend=0.0, step_out=0.0), _OFF_STYLE)),
    ("D 断幺", (_A_MELD, _A_SCOPE, StyleConfig(enabled=True, mode="tanyao"))),
    ("E 混一色", (_A_MELD, _A_SCOPE, StyleConfig(enabled=True, mode="honitsu"))),
    ("现役", (MeldConfig(enabled=True), ScopeConfig(enabled=False), _OFF_STYLE)),
    # 下面两个是「现役的调参后版本」，各按一条已有结论改一处：
    #   - 形态：leave-one-out 没测，但 A 那套形态限制是唯一显著的正面因素
    #   - 速度：leave-one-out 里去掉 `speed_weight` 顺位好 0.169（t=−4.2）
    ("现役+形态", (MeldConfig(enabled=True, allow_chi=False,
                              pon_requires_yakuhai=True),
                   ScopeConfig(enabled=False), _OFF_STYLE)),
    ("现役-速度", (MeldConfig(enabled=True, speed_weight=0.0),
                   ScopeConfig(enabled=False), _OFF_STYLE)),
    # 阈值扫描：`V >= meld_threshold` 才鸣，抬门槛是唯一能**连续**调节鸣牌量的旋钮。
    # 默认 0 等于没有刹车，实测鸣到 4.94 次/场。
    ("现役+阈值2", (MeldConfig(enabled=True, meld_threshold_by_count=(2.0, 2.0, 2.0, 2.0)),
                    ScopeConfig(enabled=False), _OFF_STYLE)),
    ("现役+阈值4", (MeldConfig(enabled=True, meld_threshold_by_count=(4.0, 4.0, 4.0, 4.0)),
                    ScopeConfig(enabled=False), _OFF_STYLE)),
    ("现役+阈值6", (MeldConfig(enabled=True, meld_threshold_by_count=(6.0, 6.0, 6.0, 6.0)),
                    ScopeConfig(enabled=False), _OFF_STYLE)),
    # A 自己的两条规矩，各放松一条，看哪条是过头的。
    ("A 出守", (_A_MELD, ScopeConfig(enabled=True, enter_shanten_above=1,
                                     danger_cap_defend=0.0), _OFF_STYLE)),
    ("A 碰对子", (MeldConfig(enabled=False, allow_chi=False,
                             pon_requires_yakuhai=False), _A_SCOPE, _OFF_STYLE)),
]

_TIER_LAYERS = {
    "all": (True, True, True, True, True, True),
    "meld-only": (True, False, False, False, False, False),
    #: A/B 专用：和 `all` 只差 `tsumo_share` 一个数——**planner 必须跟着一起开**，
    #: 否则「`all` vs `all-notsumo`」的差里会混进 planner 的贡献。
    "all-notsumo": (True, True, True, True, True, True),
}

#: 役种梯度两档（2026-12-14 从退役的 `duel_yaku.py` 并进来）：
#: `yaku-grad` = 乘性阻力版，`yaku-old` = 老门禁版。只换 `potential` 一格，
#: 其余与 `all` 逐字一致（`tsumo_share` 用代码默认 0.4733）。
#: **与 0.9.124 那批 `duel_yaku` 数字不可直接比**——那时它显式 `tsumo_share=0.0`。
_YAKU_TIERS = {"yaku-grad": True, "yaku-old": False}


def _cfg(name: str):
    for n, c in CONFIGS:
        if n == name:
            return c
    if name in _YAKU_TIERS:
        from mjbot.potential import PotentialConfig
        base = _cfg("all")
        return base[:4] + (PotentialConfig(yaku_grad=_YAKU_TIERS[name], scale=1.0),) + base[5:]
    if name in _TIER_LAYERS:
        from mjbot.meld import MeldConfig
        from mjbot.planner import PlanConfig
        from mjbot.riichi import RiichiConfig
        from mjbot.scope import ScopeConfig
        from mjbot.style import StyleConfig
        from mjbot.value import ValueConfig
        from mjbot.winrate import WinRateConfig

        m, s, r, w, pl, v = _TIER_LAYERS[name]
        #: **`tsumo_share` 一律用代码默认（0.4733），不再显式传 0。**
        #:
        #: 2026-12-10 21:0x 修的**口径分裂**：原来这里写 `tsumo_share=0.0`
        #: （`all+tsumo` 给 0.491），理由是「免得 `MJ_RIICHI_TSUMO_SHARE` 那个
        #: env 从外面改掉对照」。这个顾虑本身成立，但代价是**把已经拍板的真值
        #: 关掉了**——`RiichiConfig` 的默认 0.4733 是 2026-12-10 00:0x 用户按
        #: 16,713 份全量实测定的（立直和牌 49,512 次、自摸 23,435 次）。
        #:
        #: 而 `simple.py` / `lineup_2v2.py` / `cross.py` / `run_env` 全都走
        #: 默认值。于是 **`simple.py 150 all` 和 `quad.py` 的 `all` 跑的不是
        #: 同一个配置**——两条基线的绝对数字不能放在一起看。
        #:
        #: A/B 要关掉它用 `all-notsumo`（显式 0）。`all+tsumo` 是老档名，
        #: 保留但已与 `all` 等价。
        if name == "all-notsumo":
            rc = RiichiConfig(enabled=r, tsumo_share=0.0)
        else:
            rc = RiichiConfig(enabled=r)
        #: **`value` 显式给，不要靠 `None` 补默认**（2026-12-11，0.9.141 的尾巴）。
        #: `deep` 跟 `enabled` 同步关——`enabled=False` 时 `deep` 留着 True 会让
        #: 「关着」的档位和 `simple.py 150 off` 的 `ValueConfig(enabled=False,
        #: deep=False)` 差一格，两条基线又对不上了。
        #: 位置是 `SEAT_KEYS` 的末格，前面补一个 `None` 给 `weights`（= `rule.reset()`）。
        return (MeldConfig(enabled=m), ScopeConfig(enabled=s),
                StyleConfig(enabled=False), rc,
                None, WinRateConfig(enabled=w), PlanConfig(enabled=pl),
                None, ValueConfig(enabled=v, deep=v))
    raise SystemExit(f"没有配置 {name!r}。可选：{[n for n, _ in CONFIGS]}"
                     f" + {list(_TIER_LAYERS)} + {list(_YAKU_TIERS)}")


#: 顺位分，一位到四位。**2026-12-09 用户定**：一位 65、二位 15、三位 −25、四位 −55。
#:
#: 顺位分搬到 `tools/game/reward.py` 了（2026-12-11）——`simple.py` 和
#: 役种两档（`yaku-grad` / `yaku-old`）也用同一份。含义（点数等价、间距 50/40/30、
#: 四家和为 0）连同原来那段说明一起搬过去了，见那个模块的 docstring。


def _reward(seat: dict) -> float:
    """一个座位一场半庄的总奖励 = 顺位分 + (终局点数/1000 − 25)。

    点数那一项是**相对 25000** 的偏离：30000 点 = +5，20000 点 = −5。
    两个座位各算一次再平均（`_side`），所以一侧的 reward 是两个座位的均值。
    """
    return RANK_PTS[int(seat["rank"]) - 1] + seat["score"] / 1000.0 - 25.0


def _side(seats_list) -> dict:
    """把一侧（两个座位）的过程指标压成计数，分母留给主进程算。

    **分母是「座位局」**（座位数 × 局数），不是「局数」——一侧有两个座位，每局
    各算一次，不这样归一化两侧没法比。
    """
    out = {
        "kyokus": len(seats_list) * len(seats_list[0]["per_kyoku"]),
        "wins": sum(s["wins"] for s in seats_list),
        "tsumo": sum(s["tsumo"] for s in seats_list),
        "deals": sum(s["deals"] for s in seats_list),
        "riichis": sum(s["riichis"] for s in seats_list),
        "win_pts": sum(s["win_pts"] for s in seats_list),
        "melds": sum(s["melds"] for s in seats_list),
        "score": sum(s["score"] for s in seats_list) / len(seats_list),
        "rank": sum(s["rank"] for s in seats_list) / len(seats_list),
        #: 总奖励，两个座位各算一次再平均（见 `_reward`）。
        "reward": sum(_reward(s) for s in seats_list) / len(seats_list),
    }
    for n in (1, 2, 3):
        out[f"m{n}"] = sum(1 for s in seats_list for c in s["per_kyoku"] if c >= n)
    #: 半庄级顺位分布。分母是 **2n**（一侧两个座位 × 半庄数）——一场里一侧只占
    #: 两个座位，「一位率」天然上不去 50%，别拿它跟「四个独立 bot 的绝对一位率」
    #: 比。它只用来比 X 和 Y 两侧。
    for n in (1, 2, 3, 4):
        out[f"r{n}"] = sum(1 for s in seats_list if s["rank"] == n)
    #: 两个座位**一起**前二 / 一起后二。2v2 里两侧的顺位是耦合的（一侧占 1+2，
    #: 另一侧就只能是 3+4），这两项比单个座位的一位率更能说明「一侧压住了另一侧」。
    rs = [s["rank"] for s in seats_list]
    out["top2"] = int(max(rs) <= 2)
    out["bot2"] = int(min(rs) >= 3)
    return out


def work(task: tuple[int, int, object, object]) -> dict:
    seed, flip, x, y = task
    from run_env import play_lineup

    #: **恒为对家**（2026-12-11 改）：X 占 0/2、Y 占 1/3，或反过来。
    #:
    #: `flip` 不是「随机换边」，是**同一副牌山的第二遍**：每个种子跑两场，一场
    #: X 坐 0/2、一场坐 1/3。0/2 与 1/3 之间的固定组差（0 号位每半庄都是东一庄、
    #: 2 号位东三；1 号位东二、3 号位东四）靠这两场在**种子内部**抵消，否则它会
    #: 变成配对差里的常数项，n 再大也不会被稀释。
    if flip:
        seats = {0: x, 2: x, 1: y, 3: y}
        xs = (0, 2)
    else:
        seats = {1: x, 3: x, 0: y, 2: y}
        xs = (1, 3)

    r = play_lineup(seed, seats)
    ys = tuple(s for s in range(4) if s not in xs)
    return {
        "seed": seed,
        "x": _side([r["seats"][s] for s in xs]),
        "y": _side([r["seats"][s] for s in ys]),
        "n_ryukyoku": r["n_ryukyoku"],
        "bad": sum(v["bad"] for v in r["seats"].values()) + r["illegal"],
        #: 错误种类。`play_lineup` 里按座位存的是 ``(种类, 详情)``，这里只要种类——
        #: 数量少的时候得知道是哪一类，`illegal`（引擎判非法）和 `decide`（判据抛
        #: 异常）完全是两件事。
        "errs": [k for seat_errs in r["errors"].values() for k, _ in seat_errs],
    }


def main() -> int:
    #: GBK 控制台编不过的字符（全角减号那类）会让**整批跑完**的活死在最后一行
    #: 打印上——数据都算出来了，只差一行字。丢字符不丢批次。
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    #: `--dump <path>`：把逐半庄的行写成 JSONL。**跑一次贵**（400 半庄约半小时），
    #: 落盘之后换口径、加指标、做分层都不用重跑。参数在手算前就摘掉，免得把
    #: `<半庄数>` 的位置挤歪。
    dump = None
    if "--dump" in sys.argv:
        i = sys.argv.index("--dump")
        if i + 1 >= len(sys.argv):
            raise SystemExit("--dump 后面要跟一个文件路径")
        dump = sys.argv[i + 1]
        del sys.argv[i:i + 2]
    if len(sys.argv) < 3:
        print(f"用法：python tools/tune/duel.py <半庄数> <X> <Y>")
        print(f"可选配置：{[n for n, _ in CONFIGS]}")
        return 2
    n = int(sys.argv[1])
    name_x, name_y = sys.argv[2], sys.argv[3]
    x, y = _cfg(name_x), _cfg(name_y)

    #: 默认 12 个 worker（2026-12-16 用户定）；`MJ_WORKERS` 可覆盖。
    workers = int(os.environ.get("MJ_WORKERS") or min(12, os.cpu_count() or 1))
    #: **`n` 是半庄数，每个种子跑两场**（恒为对家、两侧对调），所以种子数 = n // 2。
    if n % 2:
        raise SystemExit(f"半庄数要能被 2 整除（每种子两场），给的是 {n}")
    n_seeds = n // 2
    # 时间戳印在输出里，好让人知道这批是几点跑的——日志里要能对上「那时候代码
    # 是哪一版」，光看文件名没戏。
    print(f"{name_x} vs {name_y}，{n} 半庄"
          f"（{n_seeds} 个种子 × 每种子 2 场，恒为对家），{workers} 个进程……"
          f"（{time.strftime('%Y-%m-%d %H:%M')} 开始）")

    #: 种子：默认 `seeds.random_seeds`（等步长，1,000~999,999 的随机质数，每次实验
    #: 换池）；第 4 个位置参数给了 base 就退回老的 `base + SEED_STRIDE×i`，
    #: 让历史命令还能复现。
    if len(sys.argv) > 4:
        from run_env import SEED_STRIDE
        base = int(sys.argv[4])
        seed_list = [base + SEED_STRIDE * i for i in range(n_seeds)]
        seed_note = f"等步长 {base}+{SEED_STRIDE}k（显式给 base）"
    else:
        from seeds import random_seeds
        seed_list, _base, _step = random_seeds(n_seeds)
        seed_note = (f"等步长 {_base}+{_step}k（随机质数步长；"
                     f"换一批就是 `random_seeds({n_seeds})`）")
    print(f"种子：{seed_note}\n")

    #: 每种子两场：`f=1` 时 X 坐 0/2，`f=0` 时 X 坐 1/3。
    jobs = [(s, f, x, y) for s in seed_list for f in (1, 0)]
    rows = []
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for part in ex.map(work, jobs):
            rows.append(part)

    #: **配对单位是种子，不是半庄**（2026-12-11）。每个种子两场（X 一次坐 0/2、
    #: 一次坐 1/3），先按种子取均值再配对——组差在种子内部抵消，t 的分母是种子数。
    #: `n` 仍是**场数**，只用来算率类指标（和了率那几行的分母是座位局）。
    by_seed: dict[int, list[dict]] = {}
    for r in rows:
        by_seed.setdefault(r["seed"], []).append(r)
    n_seeds = len(by_seed)          # 防御：万一有种子漏跑，分母跟着实际走

    d = [statistics.mean(r["x"]["rank"] for r in by_seed[s]) - 2.5
         for s in by_seed]
    m = statistics.mean(d)
    se = statistics.stdev(d) / math.sqrt(n_seeds) if n_seeds > 1 else 0.0
    t = m / se if se else 0.0

    #: **总奖励**（2026-12-09 用户定）：顺位分 `[65,15,-25,-55]` 加上
    #: 「终局点数/1000 − 25」。顺位均值把 1 和 4 当等距的，看不出「四位很伤」；
    #: 奖励分的间距是 50 / 40 / 30，把「争一」和「避四」的不对称写进去了。
    dr = [statistics.mean(r["x"]["reward"] - r["y"]["reward"] for r in by_seed[s])
          for s in by_seed]
    mr = statistics.mean(dr)
    ser = statistics.stdev(dr) / math.sqrt(n_seeds) if n_seeds > 1 else 0.0
    tr = mr / ser if ser else 0.0

    sx = {k: sum(r["x"][k] for r in rows) for k in rows[0]["x"]}
    sy = {k: sum(r["y"][k] for r in rows) for k in rows[0]["y"]}
    # 分母是「座位局」：一侧两个座位，每局各算一次。流局没有座位之分，用全局局数。
    kx, ky = sx["kyokus"], sy["kyokus"]
    kyoku_all = kx / 2
    ryukyoku = sum(r["n_ryukyoku"] for r in rows)

    print(f"\n| 指标 | {name_x} | {name_y} |")
    print("|---|---|---|")
    print(f"| 和了率 | {sx['wins'] / kx:.1%} | {sy['wins'] / ky:.1%} |")
    print(f"| 平均打点 | {sx['win_pts'] / sx['wins'] if sx['wins'] else 0:,.0f} "
          f"| {sy['win_pts'] / sy['wins'] if sy['wins'] else 0:,.0f} |")
    print(f"| 放铳率 | {sx['deals'] / kx:.1%} | {sy['deals'] / ky:.1%} |")
    print(f"| 流局率 | {ryukyoku / kyoku_all:.1%} | {ryukyoku / kyoku_all:.1%} |")
    print(f"| 立直率 | {sx['riichis'] / kx:.1%} | {sy['riichis'] / ky:.1%} |")
    print(f"| 鸣牌局均 | {sx['melds'] / kx:.3f} | {sy['melds'] / ky:.3f} |")
    for k in (1, 2, 3):
        print(f"| 满 {k} 副露率 | {sx[f'm{k}'] / kx:.1%} | {sy[f'm{k}'] / ky:.1%} |")
    print(f"| 平均顺位 | {sx['rank'] / n:.3f} | {sy['rank'] / n:.3f} |")
    print(f"| **平均奖励** | **{sx['reward'] / n:+.2f}** | **{sy['reward'] / n:+.2f}** |")
    print(f"| 终局平均点数 | {sx['score'] / n:,.0f} | {sy['score'] / n:,.0f} |")
    #: 半庄级顺位分布。**分母是 2n**，不是 n——一侧两个座位，每场各出一个顺位。
    #: 2v2 里两侧顺位耦合（一侧拿 1+2，另一侧就只能 3+4），所以这四项的用途是
    #: 「X 比 Y 多抢到几次一位/少被压到几次四位」，不是绝对水平。
    print("\n| 半庄级 | " + f"{name_x} | {name_y} |")
    print("|---|---|---|")
    for k in (1, 2, 3, 4):
        print(f"| {k} 位率 | {sx[f'r{k}'] / (2 * n):.1%} | "
              f"{sy[f'r{k}'] / (2 * n):.1%} |")
    print(f"| 包办前二 | {sx['top2'] / n:.1%} | {sy['top2'] / n:.1%} |")
    print(f"| 包办后二 | {sx['bot2'] / n:.1%} | {sy['bot2'] / n:.1%} |")

    #: **两行的方向相反，别用同一句话解读。** 顺位是 `X - 2.5`（越小越好），
    #: 奖励是 `X - Y`（越大越好）。2026-12-09 之前只印一句「负 = X 更好」，
    #: 套到奖励行上正好读反——`+5.37` 会被当成「X 更好 5.37」，而它真实的意思是
    #: 「X 的奖励比 Y 高 5.37」，也就是 Y 更差。这次差点据此把方向搞错。
    print(f"\n顺位配对差（X - 2.5，负 = X 顺位更靠前）："
          f"{m:+.3f}　标准误 {se:.3f}　t {t:+.1f}")
    print(f"奖励配对差（X - Y，正 = X 奖励更高）："
          f"{mr:+.3f}　标准误 {ser:.3f}　t {tr:+.1f}")
    print(f"得分差 {sx['score'] / n - sy['score'] / n:+,.0f}　"
          f"副露差 {sx['melds'] / kx - sy['melds'] / ky:+.2f}　"
          f"出错 {sum(r['bad'] for r in rows)}")
    kinds = Counter(k for r in rows for k in r["errs"])
    if kinds:
        print(f"  └ {dict(kinds)}")
    print("|t| > 2 才算分得开；顺位看负、奖励看正，两行方向相反。")
    if dump:
        with open(dump, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"逐半庄数据写到 {dump}（{len(rows)} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
