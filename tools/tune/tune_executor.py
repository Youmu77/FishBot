"""标定执行器参数：拿真牌谱里人类的选择当标准答案。

    python tune_executor.py            跑 牌谱真/ 全部，打报告
    python tune_executor.py -n 50      只跑前 50 份
    python tune_executor.py --text     把报告写成 tune-report.md
    python tune_executor.py --search   牌谱对半切，一半搜权重、一半验

它回答的问题只有一个：**现在的执行器（纯牌效基线）和人类差在哪，差多少。**

为什么不能拿 replay.py 产出的决策表来分析：那张表里只有「手牌字符串」和
「我会打哪张」，没有场上的可见牌。要算「人类打的那张牌，有效牌还有几枚」
必须有 `seen`，而那东西只在跑的过程中存在。所以这个脚本自己走一遍事件流。

## 这一版只标三样东西

1. **有效牌权重** —— 人类为它让渡多少
2. **摸切偏好** —— 形状相同时人类更愿意打刚摸的那张吗
3. **鸣牌门槛** —— bot 想鸣而人类不鸣的比例

危险度和打点这一版不标：它们要对手侧特征和役种判定，属于第 5 步之后的事。
现在强行拟合，拟合出来的是噪声。

## 不是「谁更对」

真牌谱里的人是凤凰桌的（文件名带 pf4），水平是高的，但**不代表每一手都对**。
这里只统计分布差异，不定输赢。要判输赢得真跑对局。
"""

from __future__ import annotations

import sys
from pathlib import Path

#: 让 `python tools/tune/tune_executor.py` 和 `python -m tools.tune.tune_executor` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import glob
import json
import os
import sys
from collections import Counter, defaultdict

from mjbot import rule
from mjbot.paths import CORPUS_MJAI, REPORTS, ensure_artifacts, mjai_corpus
from mjbot.shape import shanten
from mjbot.state import GameState
from mjbot.tiles import NAME_TO_ID, counts_of


# ── 宝牌 ────────────────────────────────────────────────────────


def next_tile(t: int) -> int:
    """指示牌 t 对应的宝牌。数牌按圈内循环，风牌四张一循环，三元三张一循环。"""
    if t < 27:
        base, off = divmod(t, 9)
        return base * 9 + (off + 1) % 9
    if t < 31:
        return 27 + (t - 27 + 1) % 4
    return 31 + (t - 31 + 1) % 3


def dora_set(markers: list[int]) -> set[int]:
    return {next_tile(m) for m in markers}


# ── 一张牌的代价 ────────────────────────────────────────────────


def cost_of(counts: list[int], seen: list[int], need: int, tile: int) -> tuple[int, int]:
    """打掉这张之后的 (向听, 有效牌枚数)。调用方保证 counts 里这张还在。"""
    counts[tile] -= 1
    try:
        s = shanten(counts, need)
        eff = rule.effective_tiles(counts, need, seen, base=s)
    finally:
        counts[tile] += 1
    return s, eff


def is_terminal_or_honor(t: int) -> bool:
    return t >= 27 or t % 9 in (0, 8)


# ── 一遍事件流 ──────────────────────────────────────────────────


class Stats:
    def __init__(self) -> None:
        self.n_draw = 0                    # 打牌决策点
        self.same = 0                      # 和人类打同一张
        self.same_kind = 0                 # 不同张但同种（比如打两张 5m 之一）
        self.no_actual = 0                 # 牌谱在这里截断，拿不到人类选择

        # 分歧时两侧的特征
        self.bot_s = Counter()
        self.hum_s = Counter()
        self.d_s = Counter()               # 人类向听 - bot 向听
        self.d_eff = []                    # 人类有效牌 - bot 有效牌（同向听时才有意义）
        self.hum_worse_eff = 0
        self.hum_better_eff = 0
        self.hum_equal_eff = 0

        self.bot_drawn = 0
        self.hum_drawn = 0
        self.bot_th = 0                    # 打的是幺九/字牌
        self.hum_th = 0
        self.bot_dora = 0                  # 打的是宝牌
        self.hum_dora = 0

        # 分组：立直后 / 有副露 / 门清
        self.grp = defaultdict(lambda: [0, 0])   # 名 -> [n, same]

    def add_draw(self, *, bot: int, hum: int, counts: list[int], seen: list[int],
                 need: int, drawn: int | None, dora: set[int],
                 riichi: bool, melded: bool) -> None:
        self.n_draw += 1
        grp = "立直后" if riichi else ("有副露" if melded else "门清")
        self.grp[grp][0] += 1
        if bot == hum:
            self.same += 1
            self.grp[grp][1] += 1
            return

        bs, beff = cost_of(counts, seen, need, bot)
        hs, heff = cost_of(counts, seen, need, hum)
        self.bot_s[bs] += 1
        self.hum_s[hs] += 1
        self.d_s[hs - bs] += 1

        if hs == bs:
            de = heff - beff
            self.d_eff.append(de)
            if de > 0:
                self.hum_better_eff += 1
            elif de < 0:
                self.hum_worse_eff += 1
            else:
                self.hum_equal_eff += 1

        if bot == drawn:
            self.bot_drawn += 1
        if hum == drawn:
            self.hum_drawn += 1
        if is_terminal_or_honor(bot):
            self.bot_th += 1
        if is_terminal_or_honor(hum):
            self.hum_th += 1
        if bot in dora:
            self.bot_dora += 1
        if hum in dora:
            self.hum_dora += 1


def walk(events: list[dict], me: int, s: Stats) -> None:
    st = GameState()
    st.me = me
    pending = None      # 上一个 self_draw 的快照，等 actual 回填

    for ev in events:
        t = ev.get("type")
        actor = ev.get("actor")

        if pending is not None:
            if t == "dahai" and actor == me:
                hum = NAME_TO_ID.get(ev.get("pai"))
                if hum is not None:
                    s.add_draw(bot=pending["bot"], hum=hum, counts=pending["counts"],
                               seen=pending["seen"], need=pending["need"],
                               drawn=pending["drawn"], dora=pending["dora"],
                               riichi=pending["riichi"], melded=pending["melded"])
                else:
                    s.no_actual += 1
                pending = None

        if t == "start_game" and "id" in ev:
            st.me = me = int(ev["id"])
        st.apply(ev)

        # ── 打牌决策点 ──
        if t == "tsumo" and actor == me:
            counts = st.my_counts()
            seen = counts_of(st.all_seen())
            cands = list(set(st.hand))
            if not cands:
                continue
            bot = rule.pick_discard(counts, st.drawn, seen, st.need, cands,
                                    dora=dora_set(st.dora_markers))
            pending = {
                "bot": bot, "counts": counts, "seen": seen, "need": st.need,
                "drawn": st.drawn, "dora": dora_set(st.dora_markers),
                "riichi": st.riichi[me], "melded": bool(st.melds[me]),
            }


# ── 特征收集 + 权重搜索 ────────────────────────────────────────


def collect(file_list: list[str]) -> list[tuple[list[tuple], int]]:
    """每个打牌决策点：**向听最优的那批候选**各自的特征，加上人类选了哪个。

    只收「人类的选择就在向听最优集合里」的样本——那 12.4% 愿意差一向听的
    暂时不建模（那是在换打点或防守，不是这套权重管的事）。

    返回 [(cands, human), ...]，cands 里每项是
    (牌, 有效牌枚数, 是不是刚摸的, 是不是宝牌, 是不是幺九字牌)。
    """
    out: list[tuple[list[tuple], int]] = []

    for path in file_list:
        events = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
        st = GameState()
        st.me = 0
        pending = None

        for ev in events:
            t = ev.get("type")
            actor = ev.get("actor")

            if pending is not None and t == "dahai" and actor == st.me:
                hum = NAME_TO_ID.get(ev.get("pai"))
                pool = pending["pool"]
                if hum is not None and any(c[0] == hum for c in pool):
                    out.append((pool, hum))
                pending = None

            if t == "start_game" and "id" in ev:
                st.me = int(ev["id"])
            st.apply(ev)

            if t == "tsumo" and actor == st.me:
                counts = st.my_counts()
                seen = counts_of(st.all_seen())
                dora = dora_set(st.dora_markers)
                drawn = st.drawn
                need = st.need

                scored = []
                for tile in sorted(set(st.hand)):
                    counts[tile] -= 1
                    scored.append((shanten(counts, need), tile))
                    counts[tile] += 1
                best_s = min(s for s, _ in scored)
                pool = []
                for s, tile in scored:
                    if s != best_s:
                        continue
                    _, eff = cost_of(counts, seen, need, tile)
                    # 这里是**简化版**，和 `mjbot/rule.py` 现在的口径有两处不同：
                    #
                    # 1. `dora` 是去重过的集合，所以 n_dora 只会是 0/1，也看不见赤五。
                    #    标出来的 `w_dora` 只是「普通单宝」的权重，和 `Weights.red` 无关。
                    # 2. 牌种还是**二分**（幺九字牌 / 不是），而 `Weights.kind` 已经细分成
                    #    15 档（数牌 1~9、客风、自风、场风、连风、三元）。所以
                    #    `w_term` 是旧模型的遗留值，**不能直接搬进新的 15 格表**。
                    #    要标新表得把这里改成按档位取权重（15 维网格太贵，得先分组）。
                    pool.append((tile, eff, tile == drawn,
                                 1 if tile in dora else 0,
                                 is_terminal_or_honor(tile)))
                pending = {"pool": pool}

    return out


def evaluate(samples: list[tuple[list[tuple], int]],
             w_tsumo: float, w_dora: float, w_term: float) -> float:
    """这组权重下，执行器的选择和人类的一致率。"""
    hit = 0
    for pool, human in samples:
        best_sc = -1e18
        best_tile = -1
        for tile, eff, is_drawn, n_dora, is_term in pool:
            sc = eff
            if is_drawn:
                sc += w_tsumo
            if n_dora:
                sc += w_dora * n_dora
            if is_term:
                sc += w_term
            if sc > best_sc or (sc == best_sc and tile < best_tile):
                best_sc = sc
                best_tile = tile
        if best_tile == human:
            hit += 1
    return hit / max(len(samples), 1)


TSUMO_GRID = (0.0, 0.5, 1.0, 2.0, 5.0, 20.0)
DORA_GRID = (0.0, -1.0, -2.0, -3.0, -5.0, -10.0)
TERM_GRID = (-0.5, 0.0, 0.5, 1.0, 2.0)


def search(train: list[tuple[list[tuple], int]],
           valid: list[tuple[list[tuple], int]]) -> None:
    """网格搜索三组权重。训练集上调，验证集上报，防止过拟合。"""
    base = evaluate(train, 0.0, 0.0, 0.0)
    print(f"训练集 {len(train)} 样本，验证集 {len(valid)} 样本")
    print(f"参照：纯有效牌（三权重全 0）训练一致率 {base * 100:.2f}%")
    print()

    rows = []
    for wt in TSUMO_GRID:
        for wd in DORA_GRID:
            for wterm in TERM_GRID:
                a = evaluate(train, wt, wd, wterm)
                rows.append((a, wt, wd, wterm))
    rows.sort(reverse=True)

    print("训练集前 10：")
    print(f"{'一致率':>8}  {'tsumogiri':>10} {'dora':>7} {'terminal':>9}  {'验证集':>8}")
    for a, wt, wd, wterm in rows[:10]:
        v = evaluate(valid, wt, wd, wterm)
        print(f"{a * 100:7.2f}%  {wt:10.1f} {wd:7.1f} {wterm:9.1f}  {v * 100:7.2f}%")
    print()

    # 只在验证集上也会最好的那一档，用「训练+验证平均」挑，比只看训练稳。
    def both(r):
        return (evaluate(train, r[1], r[2], r[3])
                + evaluate(valid, r[1], r[2], r[3])) / 2

    best = max(rows[:40], key=both)
    print(f"挑中：tsumogiri={best[1]}, dora={best[2]}, terminal={best[3]}")
    print(f"  训练 {evaluate(train, *best[1:]) * 100:.2f}%  "
          f"验证 {evaluate(valid, *best[1:]) * 100:.2f}%  "
          f"合计 {both(best) * 100:.2f}%  （纯牌效 {base * 100:.2f}%）")



def report(s: Stats, n_files: int) -> list[str]:
    out: list[str] = []
    add = out.append

    n = max(s.n_draw, 1)
    add("# 执行器标定报告")
    add("")
    add(f"打牌决策点 **{s.n_draw}** 个（{n_files} 份牌谱，站 0 号座位）。")
    add(f"和人类打同一张：**{s.same}**（{s.same / n * 100:.2f}%）。")
    add("")
    add("这个数是用**当前 `DEFAULT_WEIGHTS`** 跑出来的，分母是全部 {n} 个决策点。".format(n=s.n_draw))
    add("")
    add("两个口径别混：")
    add("")
    add("| 口径 | 纯牌效 | 标定后 |")
    add("|---|---|---|")
    add("| 全部决策点 | — | {:.2f}% |".format(s.same / n * 100))
    add("| 只看「人类也在向听最优那批里」的样本 | 53.96% | 62.02% |")
    add("")
    add("第二行高一些，是因为它排掉了 13.5% 那种「人类愿意差一向听」的样本——"
        "那部分不是这套权重管的事（在换打点或防守），硬拟合只会拟合出噪声。")
    add("")
    add("调权重：`mjbot/rule.py` 的 `Weights`（eff / tsumogiri / dora / red / kind 表），"
        "或者改 `DEFAULT_WEIGHTS`。搜参数用 `python tune_executor.py --search`。")
    add("")
    add("**这个脚本的牌种还是二分**（幺九字牌 / 不是），而 `Weights.kind` 已经细分成 "
        "15 档。所以下面的 `terminal` 网格搜出来的是旧模型的遗留值，"
        "**不能直接搬进新表**——15 维网格太贵，要标新表得先把这里改成按档位取权重。")
    add("")
    if s.no_actual:
        add(f"拿不到人类选择（牌谱截断）：{s.no_actual} 个。")
    add("")

    add("## 按局面分组的一致率")
    add("")
    add("| 局面 | 决策点 | 一致 | 一致率 |")
    add("|---|---|---|---|")
    for name in ("门清", "有副露", "立直后"):
        n_, same_ = s.grp.get(name, (0, 0))
        if n_:
            add(f"| {name} | {n_} | {same_} | {same_ / n_ * 100:.2f}% |")
    add("")

    d = s.same and (s.n_draw - s.same)
    add("## 分歧时：人类的选择值多少")
    add("")
    add(f"分歧样本 **{s.n_draw - s.same}** 个。")
    add("")
    add("打完之后向听数，人类减 bot：")
    add("")
    add("| 差 | 次数 | 占比 |")
    add("|---|---|---|")
    tot = sum(s.d_s.values()) or 1
    for k in sorted(s.d_s):
        lbl = {0: "一样", 1: "人类差 1", 2: "人类差 2", -1: "人类好 1", -2: "人类好 2"}.get(k, str(k))
        add(f"| {k:+d}（{lbl}） | {s.d_s[k]} | {s.d_s[k] / tot * 100:.1f}% |")
    add("")

    es = s.hum_better_eff + s.hum_equal_eff + s.hum_worse_eff
    if es:
        add(f"向听相同的 {es} 个样本里，有效牌枚数：")
        add("")
        add(f"- 人类**多**：{s.hum_better_eff}（{s.hum_better_eff / es * 100:.1f}%）")
        add(f"- 一样：{s.hum_equal_eff}（{s.hum_equal_eff / es * 100:.1f}%）")
        add(f"- 人类**少**：{s.hum_worse_eff}（{s.hum_worse_eff / es * 100:.1f}%）")
        if s.d_eff:
            avg = sum(s.d_eff) / len(s.d_eff)
            add(f"- 平均差 {avg:+.2f} 枚")
        add("")

    m = s.n_draw - s.same
    if m:
        add("## 分歧时：人类在偏好什么")
        add("")
        add("| 特征 | bot 选的那张 | 人类选的那张 |")
        add("|---|---|---|")
        add(f"| 是刚摸的那张（摸切） | {s.bot_drawn / m * 100:.1f}% | {s.hum_drawn / m * 100:.1f}% |")
        add(f"| 是幺九 / 字牌 | {s.bot_th / m * 100:.1f}% | {s.hum_th / m * 100:.1f}% |")
        add(f"| 是宝牌 | {s.bot_dora / m * 100:.1f}% | {s.hum_dora / m * 100:.1f}% |")
        add("")

    add("## 鸣牌与荣和")
    add("")
    add("这一节从 `决策表真-0.jsonl` 的 `trigger=opp_discard` 那种行算，"
        "不在这里——那边已经记了 `action`（bot）和 `actual`（人类）两列。")
    add("")
    add("```")
    add("python replay.py 牌谱真/ -o 决策表真-0.jsonl   # 先有表")
    add("python tune_meld.py                          # 再比鸣牌")
    add("```")
    add("")
    return out


def main() -> int:
    argv = sys.argv[1:]
    n = 200
    if "-n" in argv:
        n = int(argv[argv.index("-n") + 1])
    write = "--text" in argv
    do_search = "--search" in argv

    files = mjai_corpus(n)
    if not files:
        print(f"{CORPUS_MJAI} 里没有牌谱")
        return 2

    if do_search:
        half = len(files) // 2
        print("收集特征……")
        train = collect(files[:half])
        valid = collect(files[half:])
        print()
        search(train, valid)
        return 0

    s = Stats()
    for path in files:
        events = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
        walk(events, 0, s)

    lines = report(s, len(files))
    text = "\n".join(lines) + "\n"
    if write:
        ensure_artifacts()
        with open(REPORTS / "tune-report.md", "w", encoding="utf-8") as f:
            f.write(text)
        print(f"written -> {REPORTS / 'tune-report.md'}")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
