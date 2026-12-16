# -*- coding: utf-8 -*-
"""标定 `yaku_parts` 的「进度」：现在的进度值和真实的「成役且和牌」概率是什么关系。

    python tools/check/probe_yaku_calib.py --n 50 --debug
    python tools/check/probe_yaku_calib.py --n 2000 --out 牌谱/yaku_calib.npz
    python tools/check/probe_yaku_calib.py --replay 牌谱/_tmp_yaku_reach --out 牌谱/yaku_calib_replay.npz

`--replay` 那条快在只重放不重打：现成牌谱 3,000 份 **31 秒**，而重新打 3,000
半庄要 **13.5 分钟**（四座全 bot、12 worker 满载）——决策点不用重新产生，`牌谱/`
里已经有完整的 mjai 记录，两边产出的是同一个 `(X, Y)`。

## 为什么这么做

`potential.yaku_parts` 的 19 项分值（`honitsu=6.0` / `toitoi=6.0` / …）是项目
**早期**拍的：开发记录里查不到来历，代码注释里有三处自己写着「没有实测锚点」。
而且这些值把两个维度混进了一个标量——番数（规则给定）和达成难度（由牌局决定）：

    toitoi        2 番 → 6.0 分（3.00 分/番）
    ankan_triplet 2 番 → 2.5 分（1.25 分/番）

同样 2 番差 2.4 倍。所以任何「标定」都在用一个数同时拟合两个维度，必然过拟合
——这也解释了它为什么在人类数据里边际信息量只有 2%。

拆维度的形式是 `value = 番数(规则) × 进度(手牌) × pph`。番数表 `_YAKU_HAN`
已经有；**进度和 pph 都得重标**。这个探针量的是进度。

## 进度的定义

    进度(役) = P(最终成这个役 **且和牌** | 当前手牌)

用户 2026-12-10 定的口径：**只统计和牌**（奖励函数只认落袋点数，做成但没和出来
不算成功），**不限定巡目**，用**现有版本**、**4 个相同 bot 自对抗**。

标签从 `yaku.score_yaku` 算，不看引擎给什么（`hora` 事件里没有役种字段）。

## 三个已知的偏差

1. **条件于当前策略**：进度影响决策，决策影响成役率。这里标出来的是「按现在
   这套打法，这个手牌形态的成役率」。改进度之后要重跑一轮才收敛。
2. **同局四家互相排斥**：一局只有一个和牌者，所以「没和」的样本里混着「被别家
   先和了」。这是对的——它正是实际概率的一部分，但别把它读成「这手牌不行」。
3. **`yaku_pph` 必须关**（2026-12-11 发现，`_init_pool` 已经钉死）。`_vec` 不传
   cfg、读 `current()`，而 `yaku_pph` 转默认 `38.372` 之后 `yaku_parts` 返回的是
   **过完 `_PROB_CURVE` 之后的分值**。拿它当 x 轴去拟曲线就是循环依赖：曲线拟合
   自己的输出。旧 npz 是 `yaku_pph` 还关着的时候 dump 的，所以它对；但之后重跑
   会静默错，而且错得看不出来（分值量级和 raw 不同，分桶照样出表）。
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

from mjbot.potential import yaku_parts                     # noqa: E402
from mjbot.state import GameState                          # noqa: E402
from mjbot.tiles import Z_START, to_id                     # noqa: E402
from mjbot.yaku import score_yaku                          # noqa: E402

#: `yaku_parts` 输出的 24 个键，顺序照它自己的初始化（dict 保序）。
KEYS = ("断幺", "役牌", "混一色", "清一色", "对对和", "三色", "一通",
        "混全带", "纯全带", "七对子", "小三元", "一杯口", "平和", "混老头",
        "三色同刻", "三暗刻", "四暗刻", "国士", "大三元",
        "清老头", "小四喜", "大四喜", "字一色", "绿一色")

#: `score_yaku` 返回的中文役名 → `yaku_parts` 的键。
#:
#: 有两处是**刻意合并**的：二杯口并入一杯口（同一条路的上位），四暗刻单骑并入
#: 四暗刻，国士十三面并入国士。另外五样役牌名（白/发/中/场风/自风）并进「役牌」，
#: 因为 `yaku_parts` 只给一项。
_NAME2KEY = {
    "断幺九": "断幺",
    "混一色": "混一色",
    "清一色": "清一色",
    "对对和": "对对和",
    "三色同顺": "三色",
    "一气通贯": "一通",
    "混全带幺九": "混全带",
    "纯全带幺九": "纯全带",
    "七对子": "七对子",
    "小三元": "小三元",
    "一杯口": "一杯口",
    "二杯口": "一杯口",
    "平和": "平和",
    "混老头": "混老头",
    "三色同刻": "三色同刻",
    "三暗刻": "三暗刻",
    "四暗刻": "四暗刻",
    "四暗刻单骑": "四暗刻",
    "国士无双": "国士",
    "国士无双十三面": "国士",
    "大三元": "大三元",
    "清老头": "清老头",
    "小四喜": "小四喜",
    "大四喜": "大四喜",
    "字一色": "字一色",
    "绿一色": "绿一色",
}
for _n in ("役牌 白", "役牌 发", "役牌 中", "场风", "自风"):
    _NAME2KEY[_n] = "役牌"

_KIDX = {k: i for i, k in enumerate(KEYS)}


def _vec(st, seat: int, tile: int) -> list[float]:
    """打掉 `tile` 之后那 13 张的 19 项进度值。口径和 `feat._discard_options` 一致。"""
    counts = list(st.my_counts())
    counts[tile] -= 1
    melds = list(st.melds[seat])
    meld_tiles = [t for m in melds for t in m["tiles"]]
    parts = yaku_parts(counts, meld_tiles, len(melds),
                       Z_START + st.seat_wind(seat), Z_START + st.round_wind(),
                       melds=melds)
    return [float(parts[k]) for k in KEYS]


def _hora_label(st, seat: int, win_tile: int, is_tsumo: bool,
                riichi: bool) -> list[int]:
    """和牌时的 19 位标签。算不出役就全 0（立直/宝牌这类不在这 19 项里）。

    **自摸要先把和牌张从手里减掉。** `score_hand` 自己会 `hand[win_tile] += 1`
    再算，它要的是**和牌前那 13 张**；自摸时 `my_counts()` 已经是 14 张（含刚摸
    的那张），不先减就是 15 张，`_split_hand` 拆不出合法形态、直接返回空。
    荣和时 `my_counts()` 本来就是 13 张，不要动。
    """
    y = [0] * len(KEYS)
    counts = list(st.my_counts())
    if is_tsumo:
        counts[win_tile] -= 1
    fuuro = list(st.melds[seat])
    try:
        pairs, _han = score_yaku(
            counts, fuuro, win_tile, is_tsumo=is_tsumo, is_riichi=riichi,
            seat_wind=Z_START + st.seat_wind(seat),
            round_wind=Z_START + st.round_wind())
    except Exception:                                    # noqa: BLE001
        return y
    for name, _h in pairs:
        k = _NAME2KEY.get(name)
        if k is not None:
            y[_KIDX[k]] = 1
    return y


def scan_game(events: list[dict], debug: bool = False) -> dict:
    """一场对局 → 每个座位每个弃牌决策点的 (进度向量, 终局标签)。"""
    rows = {"X": [], "Y": [], "kyoku": [], "seat": [], "turn": [], "n_kyoku": 0,
            "hora": [], "flag": [], "n_hora_ev": 0, "label_fail": 0}
    #: 该场 hora 事件总数。和「按座位记下来的 `won` 条数」对账用——每局只有一家
    #: 和牌，所以四个座位合起来应该正好等于这个数。对不上就是提取漏了。
    rows["n_hora_ev"] = sum(1 for e in events if e.get("type") == "hora")
    for seat in range(4):
        st = GameState()
        st.me = seat
        ky = -1
        last_dahai = None
        last_dahai_seat = None
        riichi = {s: False for s in range(4)}
        local: list[tuple[int, int, list[float]]] = []
        won: dict[int, list[int]] = {}
        dead = False
        for ev in events:
            t = ev.get("type")
            if t == "start_kyoku":
                ky += 1
            elif t == "dahai":
                if not dead and ev.get("actor") == seat:
                    try:
                        local.append((ky, int(getattr(st, "turn", 0)),
                                      _vec(st, seat, to_id(ev["pai"]))))
                    except Exception:                    # noqa: BLE001
                        pass
                last_dahai = to_id(ev["pai"])
                last_dahai_seat = ev.get("actor")
            elif t == "reach_accepted":
                riichi[ev.get("actor")] = True
            elif t == "hora":
                if ev.get("actor") == seat:
                    win = st.drawn if ev.get("tsumo") else last_dahai
                    if win is None:
                        rows["label_fail"] += 1
                    else:
                        won[ky] = _hora_label(st, seat, win,
                                              bool(ev.get("tsumo")), riichi[seat])
            if not dead:
                try:
                    st.apply(ev)
                except Exception:                        # noqa: BLE001
                    dead = True
        for ky2, turn, vec in local:
            rows["X"].append(vec)
            rows["Y"].append(won.get(ky2, [0] * len(KEYS)))
            rows["kyoku"].append(ky2)
            rows["seat"].append(seat)
            rows["turn"].append(turn)
        #: **每局每座位一条**的终局标签。`flag` 单独记「这局这座位和牌了没有」——
        #: 标签全 0 **不代表没和牌**：立直 / 宝牌 / 门清自摸这些役都不在这 19 项里，
        #: 一手纯立直宝牌的和牌就是 19 个 0。早先拿 `any(axis=1)` 当和牌标志，
        #: 和牌率被算成 31.8%（真实应在 75% 上下），三暗刻占比也跟着被稀释。
        for ky2 in range(max(0, ky + 1)):
            rows["hora"].append(won.get(ky2, [0] * len(KEYS)))
            rows["flag"].append(1 if ky2 in won else 0)
        rows["n_kyoku"] = max(rows["n_kyoku"], ky + 1)
        if debug and seat == 0:
            print(f"  seat0：决策点 {len(local)}，和牌局 {len(won)} / 共 {ky + 1} 局")
    return rows


def work(seed: int) -> dict:
    from run_env import play_lineup

    r = play_lineup(seed, {0: {}, 1: {}, 2: {}, 3: {}}, keep_log=True)
    return scan_game(r["mjai_log"])


def work_file(path: str) -> dict:
    """**重放一份现成牌谱**，不走打牌。`--replay DIR` 那条路用这个。

    2026-12-11 18:0x 加。动机是改判据之后必须重标曲线，而重标要的只是
    「同一批决策点在新算法下的 raw」——决策点本身不用重新打，`牌谱/` 里已经有
    完整 mjai 记录。实测 3,000 份牌谱重放只要 **31 秒**，而重新打 3,000 半庄要
    **13.5 分钟**（四座全 bot、12 worker 满载），`--n 2000` 那种打牌 + 当场 dump
    更是小时级。**三者的产出是同一个 `(X, Y)`。**

    条件于旧策略这一点不因重放而改变（见模块 docstring 第 1 条）：牌谱是旧打法
    打出来的，所以重放进来的手牌分布反映旧策略。
    """
    with open(path, encoding="utf-8") as f:
        events = [json.loads(line) for line in f]
    return scan_game(events)


def _init_pool(grad: bool) -> None:
    """worker 启动时钉死配置。

    **必须在进程里配**：`potential.DEFAULT_POTENTIAL` 是进程级全局，父进程改了
    不会带到 worker（和 `baseline._init` 同一个道理）。`_vec` 不显式传 `cfg`，
    读的就是这里的值。

    **`yaku_pph=0` 是硬要求，不是选项**（见模块 docstring 第 3 条）：
    `_vec` 要的是曲线的 **x 轴（raw）**，而 `yaku_pph > 0` 时 `yaku_parts` 返回的
    是过完曲线之后的分值。开着它再生成曲线，就是在拟合自己的输出。
    """
    from mjbot import potential

    kw = {"yaku_pph": 0.0}
    if grad:
        kw["yaku_grad"] = True
    potential.configure(**kw)

def _bucket_table(X, Y) -> str:
    """每项一行：进度 0 的成役率 + 非零段按分位分 5 桶的成役率。"""
    out = ["| 役 | 非零样本 | 进度0成役率 | q1 | q2 | q3 | q4 | q5 | 单调 |",
           "|---|---|---|---|---|---|---|---|---|"]
    for j, k in enumerate(KEYS):
        x, y = X[:, j], Y[:, j]
        pos = x > 0
        n_pos = int(pos.sum())
        if n_pos < 200:
            out.append(f"| `{k}` | {n_pos} | — | — | — | — | — | — | 样本太少 |")
            continue
        r0 = float(y[~pos].mean()) if (~pos).sum() else float("nan")
        xp, yp = x[pos], y[pos]
        qs = np.quantile(xp, [0.2, 0.4, 0.6, 0.8])
        cells = []
        edges = [-np.inf, *qs, np.inf]
        for a, b in zip(edges, edges[1:]):
            m = (xp > a) & (xp <= b) if a != -np.inf else (xp <= b)
            cells.append(f"{float(yp[m].mean()) * 100:.2f}%" if m.any() else "—")
        mono = all(float(yp[(xp > a) & (xp <= b)].mean())
                   >= float(yp[(xp > c) & (xp <= d)].mean()) - 1e-9
                   for (a, b), (c, d) in zip(zip(edges, edges[1:]),
                                             zip(edges[1:], edges[2:]))
                   if ((xp > a) & (xp <= b)).any() and ((xp > c) & (xp <= d)).any())
        out.append(f"| `{k}` | {n_pos} | {r0 * 100:.2f}% | " + " | ".join(cells)
                   + f" | {'是' if mono else '**否**'} |")
    return "\n".join(out)


def _hora_table(H: np.ndarray, F: np.ndarray, n_kyoku: int) -> str:
    """和牌时的役种出现率。**这是唯一的外部校验**：三暗刻约 0.5%。

    两处口径容易写错，都踩过：

    * 分母是**和牌局-座位数**，不是决策点数（同一局十几个决策点共用同一个终局
      标签，拿决策点算会把长局算重），也不是 `H.any(axis=1)`——立直 / 宝牌 /
      门清自摸都不在这 19 项里，纯立直宝牌的和牌标签是 19 个 0。
    * 流局率的分母是**局数**，不是局-座位数。`hora` 事件数和局数之比才是
      「有和牌的局占比」，1650/2046 = 80.6%，和 `150 all` 的 20.2% 对得上。
    """
    n_all = len(H)
    n_hora = int(F.sum())
    all0 = int(((H.sum(axis=1) == 0) & (F == 1)).sum())
    out = [f"和牌 局-座位 {n_hora:,} / 全 {n_all:,} = {n_hora / max(1, n_all) * 100:.1f}%"
           f"（= 每家和牌率，`150 all` 基线是 20.2%）",
           f"有和牌的局 {n_hora:,} / {n_kyoku:,} = {n_hora / max(1, n_kyoku) * 100:.1f}%"
           f"，流局 {100 - n_hora / max(1, n_kyoku) * 100:.1f}%", "",
           "| 役 | 次数 | 占和牌 | 备注 |", "|---|---|---|---|"]
    for j, k in enumerate(KEYS):
        c = int(H[:, j].sum())
        note = "三暗刻理论约 0.5% ← 校验点" if k == "三暗刻" else ""
        out.append(f"| `{k}` | {c} | {c / max(1, n_hora) * 100:.2f}% | {note} |")
    out.append(f"| **19 项全 0 的和牌** | {all0} | "
               f"{all0 / max(1, n_hora) * 100:.2f}% | 纯立直 / 宝牌 / 门清自摸 |")
    return "\n".join(out)


def main() -> int:
    args = sys.argv[1:]
    n, workers, out, debug, grad = 50, min(12, os.cpu_count() or 1), None, False, False
    replay: str | None = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--n":
            n = int(args[i + 1]); i += 2
        elif a == "--workers":
            workers = int(args[i + 1]); i += 2
        elif a == "--out":
            out = args[i + 1]; i += 2
        elif a == "--debug":
            debug = True; i += 1
        elif a == "--grad":
            grad = True; i += 1
        elif a == "--replay":
            #: **重放现成牌谱，不打牌。** 改判据后重标曲线走这条：3,000 份牌谱
            #: 只要 31 秒，而重新打 3,000 半庄要 13.5 分钟。产出格式完全相同。
            replay = args[i + 1]; i += 2
        else:
            raise SystemExit(f"不认识 {a!r}")

    from mjbot import potential as _pot
    _grad_now = _pot.current().yaku_grad

    if replay:
        files = sorted(Path(replay).glob("*.jsonl"))
        if not files:
            raise SystemExit(f"{replay} 里没有 .jsonl")
        n = len(files)
        print(f"{n} 份牌谱（{replay}），{workers} 个进程，**重放，不打牌**，"
              f"`yaku_grad`={'开' if _grad_now else '关'}", flush=True)
        jobs = [str(p) for p in files]
        fn = work_file
    else:
        from seeds import random_seeds
        _, base, step = random_seeds(n)
        seeds = [base + step * i for i in range(n)]
        #: **`--grad` 现在是空操作。** `PotentialConfig.yaku_grad` 默认已经翻成
        #: `True`，而 `_init_pool` 只在 `grad=True` 时显式配置——不传也是默认值。
        #: 所以这里打印的必须是**实际配置**，不是那个开关：2026-12-11 差点把它
        #: 读成「标定时 `yaku_grad` 是关的」，而它其实是开的。
        print(f"{n} 场，种子 {base}+{step}k（本轮随机），{workers} 个进程，"
              f"4 个相同 bot 自对抗，"
              f"`yaku_grad`={'开' if _grad_now else '关'}", flush=True)
        jobs = seeds
        fn = work

    allr = {"X": [], "Y": [], "kyoku": [], "seat": [], "turn": [], "n_kyoku": 0,
            "hora": [], "flag": [], "n_hora_ev": 0, "label_fail": 0}
    with cf.ProcessPoolExecutor(max_workers=workers,
                                initializer=_init_pool,
                                initargs=(grad,)) as ex:
        for k, r in enumerate(ex.map(fn, jobs, chunksize=2), 1):
            if debug and k == 1:
                print("第一场：", flush=True)
            for key in allr:
                if key in ("n_kyoku", "n_hora_ev", "label_fail"):
                    allr[key] += r[key]
                else:
                    allr[key].extend(r[key])
            if k % 20 == 0:
                print(f"  {k}/{n}  样本 {len(allr['X']):,}", flush=True)

    X = np.asarray(allr["X"], dtype=np.float32)
    Y = np.asarray(allr["Y"], dtype=np.uint8)
    H = np.asarray(allr["hora"], dtype=np.uint8)
    F = np.asarray(allr["flag"], dtype=np.uint8)
    print(f"\n样本 {len(X):,}，局 {allr['n_kyoku']:,}，"
          f"和牌决策点 {int(Y.any(axis=1).sum()):,}"
          f"（{Y.any(axis=1).mean() * 100:.1f}%）")
    print(f"巡目范围 {min(allr['turn'])}~{max(allr['turn'])}")
    #: 对账：每局只有一家和牌，所以「四个座位记下来的和牌条数」必须等于
    #: 「hora 事件总数」。对不上就是提取漏了，下面的表全部作废。
    print(f"对账：hora 事件 {allr['n_hora_ev']:,}，按座位记下 {int(F.sum()):,}，"
          f"拿不到和牌张 {allr['label_fail']:,}")

    print()
    print(_hora_table(H, F, allr["n_kyoku"]))

    print()
    print(_bucket_table(X, Y))

    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(out, X=X, Y=Y, H=H, F=F,
                            kyoku=np.array(allr["kyoku"], dtype=np.int32),
                            seat=np.array(allr["seat"], dtype=np.int8),
                            turn=np.array(allr["turn"], dtype=np.int16),
                            keys=np.array(KEYS))
        print(f"\n已写入 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
