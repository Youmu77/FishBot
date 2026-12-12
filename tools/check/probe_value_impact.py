#!/usr/bin/env python3
"""量 `Weights.value` 改变决策的频率，以及被改掉的那些局最后怎么了。

    python tools/check/probe_value_impact.py 300 0.1 4.5 --master 7367963612941065295

**只动座位 0，其余三席走默认**——四家同时换会把「谁引起的」搅混。座位 0 的
打牌序列变了，就一定是参数在起作用。

## 为什么能逐局比较

同种子下每一局的**牌山和起手是确定的**，所以「该局座位 0 打出的牌序列」可以
逐项比。一旦某局出现第一次分歧，该局后面的走向就分叉了——所以只报两层：
「该局有没有分歧」和「首次分歧在第几手」，**不报**"分叉后第几次也不同"
（那是同一处分歧的余波，没有信息）。

## 输出的三层

1. **频率**：多少局有分歧 / 总局数；首次分歧落在第几手。
2. **结局**：有分歧的局，两档各自净分、和牌、放铳，以及**结局有没有变**
   （和牌↔放铳↔流局互换）。
3. **对照**：无分歧的局，两档净分必须**逐局相同**。不同就是探针本身有问题，
   那时候下面的结局统计不能引用。

## `--master` 是干什么的

复现另一批实验的**种子池**：`spread_seeds(pool, master=M)` 取前 n 个。
扫参那批（`quad_scan --n 4800`）的 master 是 `7367963612941065295`，用它
就能保证探针和扫参落在同一个抽样框架里。
"""

from __future__ import annotations

import statistics
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from run_env import play_lineup          # noqa: E402
from mjbot.rule import Weights           # noqa: E402

VA = 0.1
VB = 4.5

#: 一局结束后「座位 0 是什么角色」。六类互斥且完备：
#: 自己自摸 / 自己荣和 / 荒牌流局 / 被别人自摸 / 自己放铳 / 别人之间荣和（横移动）。
KINDS = ("自摸", "荣和", "流局", "被自摸", "放铳", "横移动")


def kyoku_list(log: list[dict], seat: int) -> list[dict]:
    """把整份 mjai 事件切成局，每局带座位 `seat` 的**决策序列**与净分。

    **决策序列不只含打牌**：立直、吃碰杠同样改手牌、同样受打分影响，而且它们
    根本不产生 `dahai` 事件。第一版只比 `dahai`，于是出现「打出的牌逐张相同、
    净分却不同」——那正是座位 0 立直或鸣牌变了。现在把五类事件都记进来：

        d:<pai>  dahai        reach  立直宣言
        chi/pon/daiminkan/ankan/kakan   副露与杠
    """
    out: list[dict] = []
    cur: dict | None = None
    for e in log:
        t = e.get("type")
        if t == "start_kyoku":
            cur = {"seq": [], "pts": 0, "kind": None}
        elif cur is None:
            continue
        elif e.get("actor") == seat:
            if t == "dahai":
                cur["seq"].append(("d", e.get("pai")))
            elif t in ("chi", "pon", "daiminkan", "ankan", "kakan"):
                cur["seq"].append((t, e.get("pai")))
            elif t == "reach":
                cur["seq"].append(("reach", None))
        if t == "hora":
            d = e.get("deltas", [0, 0, 0, 0])
            cur["pts"] += d[seat]
            actor = e.get("actor")
            tsumo = bool(e.get("tsumo"))
            target = e.get("target")
            if actor == seat:
                cur["kind"] = "自摸" if tsumo else "荣和"
            elif tsumo:
                cur["kind"] = "被自摸"
            elif target == seat:
                cur["kind"] = "放铳"
            else:
                #: 别人荣和、自己既没放铳也没和——分数只在别人之间横移，
                #: 自己这一局净分 0（立直棒另有账，不在这里）。
                cur["kind"] = "横移动"
        elif t == "ryukyoku":
            cur["pts"] += e.get("deltas", [0, 0, 0, 0])[seat]
            cur["kind"] = "流局"
        elif t == "end_kyoku":
            out.append(cur)
            cur = None
    return out


def run_one(seed: int, value: float) -> dict:
    """座位 0 用 value 档、其余三席默认，跑一场。"""
    r = play_lineup(seed,
                    {0: {"weights": Weights(value=value)},
                     1: {}, 2: {}, 3: {}},
                    keep_log=True)
    if r["illegal"] or any(v["bad"] for v in r["seats"].values()):
        raise RuntimeError(f"seed {seed} 出错：illegal={r['illegal']} "
                           f"errors={r['errors']}")
    return {"kyoku": kyoku_list(r["mjai_log"], 0),
            "score": r["seats"][0]["score"]}


def job(args: tuple[int, float, float]) -> tuple[int, dict, dict]:
    seed, va, vb = args
    return seed, run_one(seed, va), run_one(seed, vb)


def main() -> int:
    argv = sys.argv[1:]
    pos = [a for a in argv if not a.startswith("-")]
    n_seeds = int(pos[0]) if pos else 30
    global VA, VB
    VA = float(pos[1]) if len(pos) > 1 else 0.1
    VB = float(pos[2]) if len(pos) > 2 else 4.5
    master = None
    workers = 16
    for i, a in enumerate(argv):
        if a == "--master" and i + 1 < len(argv):
            master = int(argv[i + 1])
        elif a == "--workers" and i + 1 < len(argv):
            workers = int(argv[i + 1])

    from seeds import SPREAD_GAP_HI, spread_seeds

    pool = max(1200, n_seeds)
    seed_list, got = spread_seeds(pool, master=master)
    seed_list = seed_list[:n_seeds]
    print(f"座位 0：{VA} 对 {VB}（其余三席固定默认）；{n_seeds} 个种子 × 2 场")
    print(f"种子池 `spread_seeds({pool}, master={got})` 的前 {n_seeds} 个"
          f"（master 打出来才能复现）\n")

    total_dec = 0
    results = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for k, got_row in enumerate(ex.map(job, [(s, VA, VB) for s in seed_list]), 1):
            results.append(got_row)
            if k % 50 == 0 or k == n_seeds:
                print(f"  {k}/{n_seeds}", flush=True)

    n_kyoku = n_diff = n_same = 0
    n_short = n_broken = 0
    rows = []
    broken_ex = []
    score_diff = 0
    for _seed, a, b in results:
        ka, kb = a["kyoku"], b["kyoku"]
        if a["score"] != b["score"]:
            score_diff += 1
        n = min(len(ka), len(kb))
        if len(ka) != len(kb):
            n_short += 1
        for i in range(n):
            x, y = ka[i], kb[i]
            total_dec += max(len(x["seq"]), len(y["seq"]))
            n_kyoku += 1
            first = None
            for j in range(min(len(x["seq"]), len(y["seq"]))):
                if x["seq"][j] != y["seq"][j]:
                    first = j
                    break
            if first is None and len(x["seq"]) != len(y["seq"]):
                first = min(len(x["seq"]), len(y["seq"]))
            if first is None:
                n_same += 1
                if x["pts"] != y["pts"]:
                    n_broken += 1
                    if len(broken_ex) < 3:
                        broken_ex.append((x["kind"], y["kind"], x["pts"],
                                          y["pts"], len(x["seq"])))
            else:
                n_diff += 1
                rows.append((first, x["pts"], y["pts"], x["kind"], y["kind"]))

    if not n_kyoku:
        print("没有可比的局")
        return 1

    print(f"\n{'=' * 64}")
    print(f"局总数 {n_kyoku}（{n_seeds} 个种子，每种子两档各一场）")
    print(f"  有分歧 {n_diff} 局（{n_diff / n_kyoku:.1%}）")
    print(f"  无分歧 {n_same} 局（{n_same / n_kyoku:.1%}）")
    print(f"  整场得分不同 {score_diff} / {n_seeds} 场（{score_diff / n_seeds:.0%}）")
    if n_short:
        print(f"  两档局数不同的种子 {n_short} 个（有一方提前结束，"
              f"只比共同的前几局）")
    if n_broken:
        print(f"  !! 无分歧却净分不同 {n_broken} 局 —— 探针有问题，"
              f"下面的结局统计不能引用")
        for kind_a, kind_b, pa_, pb_, ln in broken_ex:
            print(f"     {kind_a}/{kind_b}  {pa_:+d}/{pb_:+d}  决策数 {ln}")

    if rows:
        hands = sorted(r[0] for r in rows)
        pick = lambda p: hands[min(len(hands) - 1, int(len(hands) * p))]  # noqa: E731
        print(f"\n首次分歧在第几手：中位 {pick(0.5) + 1}，"
              f"p10 {pick(0.1) + 1} / p90 {pick(0.9) + 1}")
        for lo, hi in ((0, 2), (3, 5), (6, 9), (10, 99)):
            c = sum(1 for h in hands if lo <= h <= hi)
            label = f"{lo + 1}~{hi + 1} 手" if hi < 99 else f"{lo + 1} 手以后"
            print(f"  {label:<12} {c:4d} 局（{c / n_diff:5.0%}）")

        pa = sum(r[1] for r in rows) / n_diff
        pb = sum(r[2] for r in rows) / n_diff
        print(f"\n有分歧的局，座位 0 平均净分：{VA} = {pa:+,.0f} / {VB} = {pb:+,.0f}"
              f"（差 {pb - pa:+,.0f}）")
        changed = sum(1 for r in rows if r[3] != r[4])
        print(f"  结局类型变了 {changed} 局（{changed / n_diff:.0%}），"
              f"其余 {n_diff - changed} 局类型不变")
        better = sum(1 for r in rows if r[2] > r[1])
        worse = sum(1 for r in rows if r[2] < r[1])
        print(f"  逐局净分：{VB} 更好 {better} 局 / 更差 {worse} 局 / "
              f"相同 {n_diff - better - worse} 局")

        print(f"\n有分歧的局，按结局拆（净分是座位 0 该局收支）：\n")
        print(f"| 结局 | {VA} 局数 | {VA} 均分 | {VB} 局数 | {VB} 均分 |")
        print("| --- | --- | --- | --- | --- |")
        for k in KINDS:
            ra = [r[1] for r in rows if r[3] == k]
            rb = [r[2] for r in rows if r[4] == k]
            fa = f"{statistics.mean(ra):+,.0f}" if ra else "—"
            fb = f"{statistics.mean(rb):+,.0f}" if rb else "—"
            print(f"| {k} | {len(ra)} | {fa} | {len(rb)} | {fb} |")

        trans = Counter((r[3], r[4]) for r in rows if r[3] != r[4])
        if trans:
            print(f"\n类型怎么变的（{VA} → {VB}）：")
            for (ka_, kb_), c in trans.most_common():
                print(f"  {ka_} → {kb_}：{c} 局")

        print(f"\n受影响决策的下界：{n_diff} 个决策点（每局至少 1 个），"
              f"占总决策 {total_dec} 的 {n_diff / max(1, total_dec):.2%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
