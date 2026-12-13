"""k / r 两套立直判据 2v2 交叉换位自对抗。

    python tools/game/lineup_2v2.py                # 1000 个种子，交叉换位，共 2000 场
    python tools/game/lineup_2v2.py --seeds 20     # 先跑几场看速度和形状
    python tools/game/lineup_2v2.py --workers 8

## 为什么是 2v2 而不是「各跑一批再相减」

两批独立对局里，差异一半来自牌山、一半来自判据。同 seed 配对能压下牌山那一半，
但**对手也不同**——上一轮 k 的对手是 SimpleAgent，r 的对手还是 SimpleAgent，
可比性靠「同样弱」，一换配置就不同步。

2v2 是：同一副牌、同一张桌子，k 坐两家、r 坐两家。差异只来自判据本身。

**换位是必须的**：座位的起手和摸牌顺序不对称（亲家先摸），固定「k 永远坐 0/2」
会把座位偏差算进判据里。所以每个种子跑两遍，第二遍把两组对调。两遍的和才是
这个种子上的干净对比。

## 两套配置的差别

    k = RiichiConfig(enabled=False)   # 整条判据关着
    r = RiichiConfig(enabled=True)    # EV 判据全开

**这不是「只改一条」的对比**，是「关掉 / 打开整条立直判据」。原来还有 `no_han` /
`no_fu` / `no_tiles` / `no_tanki` / `v2` / `w13` 六个单条变体，2026-12-10 全删了——
它们各自想关的闸早被 EV 判据接管，跑出来和 `r` 逐位相同（见下面 `CONFIGS` 的注释）。
单骑中张折扣也在其中：它是早期手拍补丁，用户 2026-12-11 定性为「删掉即可」。

## 口径

- **和牌率** = 我方和牌次数 / (局数 × 2)。两个座位合起来算，不是「每局能不能和」。
- **平均打点** = 和牌净收入 / 和牌次数。**已剥掉本场和立直棒**，是牌点本身，
  和 `probe_hora.py`、天凤的「平均和了打点」同口径。
- **立直率** = 立直成立次数 / (局数 × 2)。数 `reach_accepted`，不数 `reach`——
  宣言了但被和、被杠的不算成立。
- **立直和牌率** = 立直成立的局里自己和了的局数 / 立直成立次数。
- **自摸率** = 自摸和牌次数 / 和牌次数，不区分门清。
- **役统计**：`hora` 事件里没有 `yaku`（riichienv 不写），所以拿事件流把四家手牌
  重放出来，调 `mjbot.yaku.score_yaku` 现算。**不含宝牌**（宝牌是番不是役）。
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

from mjbot.meld import MeldConfig                      # noqa: E402
from mjbot.riichi import RiichiConfig                  # noqa: E402
from mjbot.scope import ScopeConfig                    # noqa: E402
from mjbot.style import StyleConfig                    # noqa: E402
from mjbot.tiles import to_id                          # noqa: E402
from mjbot.yaku import score_yaku                      # noqa: E402

SEED_BASE = 60000
SEED_STRIDE = 100
WIND_ID = {"E": 27, "S": 28, "W": 29, "N": 30}

#: 名字 → RiichiConfig。
#:
#: **只剩两个有效变体。** `no_han` / `no_fu` / `no_tiles` / `no_tanki` / `v2` /
#: `w13` 这六个 2026-12-10 删掉了：它们各自想关掉的那道闸早就被 EV 判据接管，
#: 对应字段也从 `RiichiConfig` 删了。留着的话跑出来和 `r` **逐位相同**，名字却
#: 说有区别——那是假实验（见 `mjbot/riichi.py` 里 `RiichiConfig` 那段记录）。
CONFIGS = {
    "k": RiichiConfig(enabled=False),
    "r": RiichiConfig(enabled=True),
}


# ── 手牌重放：只为算役，不参与决策 ────────────────────────────


class Seat:
    __slots__ = ("hand", "melds", "riichi", "last_tsumo")

    def __init__(self):
        self.hand = [0] * 34
        self.melds: list[dict] = []
        self.riichi = False
        self.last_tsumo: int | None = None


def analyze(log, mine: set[int], *, split_open: bool = False) -> dict:
    """从一局的 mjai_log 里，只统计 `mine` 这几个座位。

    `split_open=True` 时役名带 `(门清)` / `(副露)` 后缀。副露要减番的那几个役
    （混一色、清一色、一气通贯、三色同顺…）靠这个把两种成和分开——`score_yaku`
    只给役名和番数，同一役名在门清/副露下的番数不同。
    """
    seats = [Seat() for _ in range(4)]
    oya = 0
    bakaze = 27
    honba = 0
    kyotaku = 0
    last_dahai: tuple[int, int] | None = None
    riichi_now = [False] * 4          # 本局是否已立直（每局清零）
    n_kyoku = 0

    out = {s: {"wins": 0, "tsumo": 0, "pts": 0, "riichi": 0, "riichi_win": 0,
               "yaku": Counter(), "deals": 0} for s in mine}

    for e in log:
        t = e.get("type")

        if t == "start_kyoku":
            n_kyoku += 1
            oya = int(e.get("oya", 0))
            bakaze = WIND_ID.get(e.get("bakaze", "E"), 27)
            honba = int(e.get("honba", 0))
            kyotaku = int(e.get("kyotaku", 0))
            last_dahai = None
            riichi_now = [False] * 4
            for i, seat in enumerate(seats):
                seat.hand = [0] * 34
                seat.melds = []
                seat.riichi = False
                seat.last_tsumo = None
                for name in e["tehais"][i]:
                    tid = to_id(name)
                    if tid is not None:
                        seat.hand[tid] += 1
            continue

        if t == "tsumo":
            a = int(e["actor"])
            tid = to_id(e["pai"])
            if tid is not None:
                seats[a].hand[tid] += 1
                seats[a].last_tsumo = tid
            continue

        if t == "dahai":
            a = int(e["actor"])
            tid = to_id(e["pai"])
            if tid is not None:
                seats[a].hand[tid] -= 1
                seats[a].last_tsumo = None
                last_dahai = (a, tid)
            continue

        if t == "reach_accepted":
            a = int(e["actor"])
            seats[a].riichi = True
            riichi_now[a] = True
            kyotaku += 1
            if a in out:
                out[a]["riichi"] += 1
            continue

        if t in ("chi", "pon", "daiminkan"):
            a = int(e["actor"])
            pai = to_id(e["pai"])
            consumed = [to_id(x) for x in e.get("consumed", [])]
            for c in consumed:
                if c is not None:
                    seats[a].hand[c] -= 1
            tiles = ([pai] if pai is not None else []) + [c for c in consumed if c is not None]
            seats[a].melds.append({"tiles": tiles, "open": True})
            seats[a].last_tsumo = None
            last_dahai = None
            continue

        if t == "ankan":
            a = int(e["actor"])
            consumed = [c for c in (to_id(x) for x in e.get("consumed", [])) if c is not None]
            for c in consumed:
                seats[a].hand[c] -= 1
            seats[a].melds.append({"tiles": consumed, "open": False})
            seats[a].last_tsumo = None
            continue

        if t == "kakan":
            a = int(e["actor"])
            pai = to_id(e["pai"])
            pool = [c for c in ([pai] + [to_id(x) for x in e.get("consumed", [])])
                    if c is not None]
            for c in pool:
                if seats[a].hand[c] > 0:
                    seats[a].hand[c] -= 1
            for i, g in enumerate(seats[a].melds):
                if len(g["tiles"]) == 3 and pai is not None and g["tiles"][0] == pai:
                    seats[a].melds[i] = {"tiles": [pai] * 4, "open": g["open"]}
                    break
            else:
                if pai is not None:
                    seats[a].melds.append({"tiles": [pai] * 4, "open": True})
            continue

        if t == "hora":
            a = int(e["actor"])
            tgt = int(e.get("target", a))
            is_tsumo = bool(e.get("tsumo", a == tgt))

            # 放铳（自家被荣和）
            if not is_tsumo and tgt in out:
                out[tgt]["deals"] += 1

            if a not in out:
                last_dahai = None
                continue

            seat = seats[a]
            win = seat.last_tsumo if is_tsumo else (last_dahai[1] if last_dahai else None)
            if win is None:
                last_dahai = None
                continue

            cnt = list(seat.hand)
            if is_tsumo:
                cnt[win] -= 1
            menzen = not any(m["open"] for m in seat.melds)
            yaku: list = []
            if not any(x < 0 for x in cnt):
                try:
                    yaku, _han = score_yaku(
                        cnt, seat.melds, win,
                        is_tsumo=is_tsumo, is_riichi=seat.riichi,
                        seat_wind=27 + (a - oya) % 4, round_wind=bakaze)
                except Exception:                          # noqa: BLE001
                    yaku = []

            deltas = e.get("deltas") or [0, 0, 0, 0]
            # 和牌者的收入自摸、荣和同一条式子：牌点 + 本场 + 立直棒。
            # 荣和不能用 `-deltas[target]`——那只含牌点和本场，不含棒子。
            pts = deltas[a] - 300 * honba - 1000 * kyotaku

            rec = out[a]
            rec["wins"] += 1
            rec["tsumo"] += 1 if is_tsumo else 0
            rec["pts"] += pts
            if riichi_now[a]:
                rec["riichi_win"] += 1
            for name, _f in yaku:
                key = (f"{name}({'门清' if menzen else '副露'})"
                       if split_open else name)
                rec["yaku"][key] += 1
            last_dahai = None
            continue

        if t == "ryukyoku":
            last_dahai = None
            continue

    return {"n_kyoku": n_kyoku, "seats": {s: v for s, v in out.items()}}


def merge(dst: dict, src: dict) -> None:
    dst["n_kyoku"] += src["n_kyoku"]
    for s, v in src["seats"].items():
        # 换位之后同一个配置坐的座位会变（0/2 或 1/3），所以目的地可能是空的。
        d = dst["seats"].setdefault(s, {"wins": 0, "tsumo": 0, "pts": 0,
                                        "riichi": 0, "riichi_win": 0,
                                        "deals": 0, "yaku": Counter()})
        for k in ("wins", "tsumo", "pts", "riichi", "riichi_win", "deals"):
            d[k] += v[k]
        d["yaku"].update(v["yaku"])


# ── 一场：跑对局 + 当场统计 ──────────────────────────────────


def run_one(job: tuple[int, bool, tuple[str, str]]) -> dict:
    """跑一场，返回两组各自的统计。

    每个 job 都统计**全部四个座位**：一场里两组各坐两个位子，本来就是对称的，
    再按组拆开就行。换位靠 `swap`——第二遍把两组的位置对调。
    """
    seed, swap, order = job
    from tools.game.run_env import play_lineup

    first, second = (order[1], order[0]) if swap else order
    seat_cfgs = {}
    for s in (0, 2):
        seat_cfgs[s] = (MeldConfig(), ScopeConfig(), StyleConfig(), CONFIGS[first])
    for s in (1, 3):
        seat_cfgs[s] = (MeldConfig(), ScopeConfig(), StyleConfig(), CONFIGS[second])

    r = play_lineup(seed, seat_cfgs, keep_log=True)
    all_seats = analyze(r["mjai_log"], {0, 1, 2, 3})

    out = {}
    for name, seats in ((first, (0, 2)), (second, (1, 3))):
        out[name] = {
            "n_kyoku": all_seats["n_kyoku"],
            "seats": {s: dict(all_seats["seats"][s]) for s in seats},
        }
    return out


def summarize(acc: dict, n_kyoku: int) -> dict:
    """把 `by_conf[name]` 的原始计数变成用户要的那几个率。"""
    wins = sum(v["wins"] for v in acc["seats"].values())
    tsumo = sum(v["tsumo"] for v in acc["seats"].values())
    pts = sum(v["pts"] for v in acc["seats"].values())
    riichi = sum(v["riichi"] for v in acc["seats"].values())
    riichi_win = sum(v["riichi_win"] for v in acc["seats"].values())
    deals = sum(v["deals"] for v in acc["seats"].values())
    yaku = Counter()
    for v in acc["seats"].values():
        yaku.update(v["yaku"])
    return {
        "n_kyoku": n_kyoku, "wins": wins, "tsumo": tsumo, "pts": pts,
        "riichi": riichi, "riichi_win": riichi_win, "deals": deals,
        "yaku": yaku,
    }


def main() -> int:
    argv = sys.argv[1:]
    n_seeds = 1000
    workers = min(8, os.cpu_count() or 4)
    side_order = ("k", "r")
    seed_base = SEED_BASE
    vs = "r"
    ablate = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--seeds" and i + 1 < len(argv):
            n_seeds = int(argv[i + 1]); i += 2; continue
        if a == "--workers" and i + 1 < len(argv):
            workers = int(argv[i + 1]); i += 2; continue
        # 先只记名字，等整条命令行读完再组装——`--ablate X --vs Y` 里如果
        # 在 `--ablate` 那一格就把 side_order 定下来，后面的 `--vs` 就白写了。
        if a == "--ablate" and i + 1 < len(argv):
            ablate = argv[i + 1]; i += 2; continue
        if a == "--vs" and i + 1 < len(argv):
            vs = argv[i + 1]; i += 2; continue
        if a == "--seed-base" and i + 1 < len(argv):
            seed_base = int(argv[i + 1]); i += 2; continue
        i += 1

    if ablate:
        side_order = (ablate, vs)

    bases = [seed_base + SEED_STRIDE * i for i in range(n_seeds)]
    k1, k2 = side_order
    jobs = [(s, False, side_order) for s in bases] + \
           [(s, True, side_order) for s in bases]
    print(f"配置 {k1} vs {k2}；{n_seeds} 个种子 × 2 种换位 = {len(jobs)} 场；{workers} 进程")

    t0 = time.time()
    agg = {}
    done = 0
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for st in ex.map(run_one, jobs, chunksize=1):
            done += 1
            for name, acc in st.items():
                slot = agg.setdefault(name, {"n_kyoku": 0, "seats": {}})
                merge(slot, acc)
            if done % max(1, len(jobs) // 10) == 0:
                el = time.time() - t0
                print(f"  {done}/{len(jobs)}  {el:.0f}s  预计 {el / done * len(jobs):.0f}s",
                      flush=True)

    el = time.time() - t0
    # 每个 job 的 n_kyoku 被 merge 进了两组的 acc，所以全局局数 = 总和 / 2 组
    n_total = agg[k1]["n_kyoku"]

    print(f"\n跑完 {el:.1f}s，{len(jobs)} 场，{n_total} 个半庄")

    res = {name: summarize(acc, n_total) for name, acc in agg.items()}
    hdr = (f"{'':<4}{'和牌/局':>9}{'和牌/座':>9}{'平均打点':>10}"
           f"{'立直/局':>9}{'立直和牌率':>12}{'自摸率':>9}{'放铳/局':>9}")
    print("（和牌/局 = 我方两个座位合计每局和几次；和牌/座 = 摊到每个座位）")
    print(hdr)
    for name in (k1, k2):
        r = res[name]
        nk = r["n_kyoku"]
        n2 = nk * 2                # 两组各坐两个座位
        print(f"{name:<4}"
              f"{r['wins'] / nk * 100:>8.2f}%"
              f"{r['wins'] / n2 * 100:>8.2f}%"
              f"{r['pts'] / max(r['wins'], 1):>10,.0f}"
              f"{r['riichi'] / nk * 100:>8.2f}%"
              f"{r['riichi_win'] / max(r['riichi'], 1) * 100:>11.2f}%"
              f"{r['tsumo'] / max(r['wins'], 1) * 100:>8.2f}%"
              f"{r['deals'] / nk * 100:>8.2f}%")

    print("\n-- 役种（分母是该组的和牌次数）--")
    for name in (k1, k2):
        r = res[name]
        w = max(r["wins"], 1)
        top = ", ".join(f"{y} {c / w * 100:.1f}%" for y, c in r["yaku"].most_common(12))
        print(f"  {name}（{r['wins']} 次）: {top}")

    out = ROOT / "牌谱" / f"lineup_2v2_{k1}_vs_{k2}_{n_seeds}.json"
    out.write_text(json.dumps(
        {name: {**{k: v for k, v in r.items() if k != "yaku"},
                "yaku": dict(r["yaku"])} for name, r in res.items()},
        ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细 -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
