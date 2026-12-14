#!/usr/bin/env python3
"""用 riichienv 跑真引擎对局。

    python run_env.py [场数] [--verbose] [--seed-base N]
    python run_env.py [场数] --simple          座位 0 也交给简化代理，做对照

和 `fake_host.py` 的分工：

    fake_host.py   验 **协议层**——mjai 的 stdin/stdout，批进批出、不崩、不超时
    run_env.py     验 **决策逻辑**——真牌山、真和了判定、真点数，引擎自带合法动作表

后者强在两点：它是 riichi.dev 线上服务器同一份引擎（Rust 的 `riichienv-core`，
Python 包只是 PyO3 的壳），所以本地跑出来的结果和线上一致；而且
`obs.legal_actions()` 直接给出这一步能做什么，不用我们自己推。

## 座位 0 走的是真的 bot

不是「牌效代理」。做法是把引擎的 `mjai_log` 当事件流回放进去：

    env.mjai_log（标准 mjai 事件） → GameState.apply → act.decide → mjai 动作
                                                                    ↓
                                            在 legal_actions 里按 to_mjai() 找到对应的那个

这样 bot 那边一行都没改：它以为自己在跟一个 mjai host 说话，实际上对面是
Rust 引擎。真 host 和假 host 用的是同一份 `decide`，这才叫「验决策逻辑」。

`Action.to_mjai()` 是这层桥的关键——它把引擎的内部动作反向渲染成标准 mjai，
于是「bot 想要的动作」和「引擎允许的动作」能逐字段比，不用猜内部表示。

## 一条要注意的地方

引擎的 `mjai_log` 是**全知视角**（四家手牌都在 `start_kyoku.tehais` 里，
`tsumo` 也是真牌名，不是 `"?"`）。这个不影响正确性——`GameState` 每个
handler 都按 `actor == me` 过滤，别人的牌只会进 `river` 和 `melds`（这两样
本来就公开）。但真要拿这份日志做训练特征就不行了，那是另一件事。
"""

from __future__ import annotations

import sys
from pathlib import Path

#: 让 `python tools/game/run_env.py` 和 `python -m tools.game.run_env` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import json
import os
import sys
import time

from riichienv import ActionType, RiichiEnv

from mjbot import meta
from mjbot.act import decide
from mjbot.rule import pick_discard
from mjbot.state import GameState
from mjbot.tiles import RED_NAME_BY_ID, name_of, to_id

VERBOSE = "--verbose" in sys.argv
SIMPLE = "--simple" in sys.argv


# ── 桥：mjai 动作 ↔ 引擎动作 ─────────────────────────────────────

#: mjai 的 type → 引擎的 ActionType（顺序有意义：荣和既可能是自摸也可能是荣和）
_TYPE_MAP: dict[str, tuple] = {
    "dahai": (ActionType.Discard,),
    "reach": (ActionType.Riichi,),
    "reach_accepted": (ActionType.Riichi,),
    "hora": (ActionType.Tsumo, ActionType.Ron),
    "pon": (ActionType.Pon,),
    "chi": (ActionType.Chi,),
    "daiminkan": (ActionType.Daiminkan,),
    "ankan": (ActionType.Ankan,),
    "kakan": (ActionType.Kakan,),
    "none": (ActionType.Pass,),
}


def _as_dict(x) -> dict:
    """`Action.to_mjai()` 返回的是一串 JSON 文本，不是 dict。"""
    return json.loads(x) if isinstance(x, str) else x


def _same(got, want: dict) -> bool:
    """两个 mjai 动作是不是同一件事。只比 type / pai / consumed，不比 tsumogiri。"""
    got = _as_dict(got)
    if got.get("type") != want.get("type"):
        return False
    if "pai" in want:
        if to_id(got.get("pai", "?")) != to_id(want["pai"]):
            return False
    if "consumed" in want:
        a = sorted(to_id(x) or 0 for x in got.get("consumed", []))
        b = sorted(to_id(x) or 0 for x in want["consumed"])
        if a != b:
            return False
    return True


def pick_action(legal, mjai: dict):
    """在引擎给的合法动作里，找到 bot 想做的那个。找不到返回 None。

    这是整个桥最容易出错的地方，所以**找不到就返回 None，由调用方记录**，
    不静默退回第一个——那样会把「bot 想鸣牌但引擎不让」和「映射写错了」
    混成一件事，两种情况该查的地方完全不同。
    """
    types = _TYPE_MAP.get(mjai.get("type"))
    if types is None:
        return None
    cand = [a for a in legal if a.action_type in types]
    if not cand:
        return None
    if len(cand) == 1:
        return cand[0]

    # 打牌：按种类比。赤五和普通五是同一个种类 id，谁手上是哪张都算数——
    # 引擎允许打哪张就哪张，bot 说「打 5m」不该因为手里只有 5mr 而失败。
    if mjai.get("type") == "dahai":
        want = to_id(mjai["pai"])
        for a in cand:
            if a.tile is not None and a.tile // 4 == want:
                return a
        return None

    # 吃 / 杠：可能有好几种拆法（吃 7m 可以 56、68、89），比 consumed
    for a in cand:
        if _same(a.to_mjai(), mjai):
            return a
    return None


# ── 简化代理：给座位 1/2/3 用 ────────────────────────────────────


def kind_of(t136: int) -> int:
    """136 格式（每种牌四个副本）→ 34 种类。"""
    return t136 // 4


#: 赤五的三个种类 id（5m / 5p / 5s）。在 136 格式里，赤五是每种牌的第 0 号副本。
_RED_KINDS = frozenset({4, 13, 22})


def _is_red136(t136: int) -> bool:
    """136 格式里这一张是不是赤宝牌。

    mjai 那边靠牌名后缀（`5mr`）认赤，引擎这边没有名字，只有副本编号：
    赤五固定是「种类 4/13/22 的第 0 号副本」，也就是 `t % 4 == 0`。

    这比按事件数一遍再加减可靠得多——赤五打出去、被鸣走、暗杠进去，
    副本编号一路跟着走，永远不会错位。
    """
    return t136 % 4 == 0 and (t136 // 4) in _RED_KINDS


def _pai_name136(t136: int) -> str:
    """136 格式 → mjai 牌名（赤五带后缀 `5mr` / `5pr` / `5sr`）。

    增量路径要用它把「自己刚摸的那张」补进事件里：别人视角下那条
    `tsumo` 的 `pai` 是 `"?"`，不补的话 `GameState` 的 `drawn` 就停在上一巡。
    """
    k = t136 // 4
    return RED_NAME_BY_ID[k] if _is_red136(t136) else name_of(k)


class SimpleAgent:
    """牌效代理。座位 1/2/3 用它——它们只需要「像个对手」，不需要强。

    行为和我们 0.1 那版一样：能和就和、能杠就杠、能立就立、剩下按牌效打。
    不鸣牌：真引擎的鸣牌响应要和立直的两段流程一起处理，这个代理不承担
    那部分复杂度——**bot 自己那一侧的鸣牌是被测对象，对手鸣不鸣不影响它**。
    """

    def __init__(self) -> None:
        self.decisions = 0

    def choose(self, obs, legal):
        self.decisions += 1
        for a in legal:
            if a.action_type in (ActionType.Tsumo, ActionType.Ron):
                return a
        for a in legal:
            if a.action_type in (ActionType.Ankan, ActionType.Daiminkan,
                                 ActionType.Kakan):
                return a
        for a in legal:
            if a.action_type == ActionType.Riichi:
                return a
        discards = [a for a in legal if a.action_type == ActionType.Discard]
        if discards:
            return self._pick(obs, discards)
        for a in legal:
            if a.action_type == ActionType.Pass:
                return a
        return legal[0]

    def _pick(self, obs, discards):
        counts = [0] * 34
        for t in obs.hand:
            counts[kind_of(t)] += 1
        drawn = None
        if getattr(obs, "drawn_tile", None) is not None:
            drawn = kind_of(obs.drawn_tile)
        seen = [0] * 34
        me = obs.player_id
        need = 4 - len(obs.melds[me]) if obs.melds else 4
        cand = sorted({kind_of(a.tile) for a in discards})
        kind = pick_discard(counts, drawn, seen, need, cand)
        for a in discards:
            if kind_of(a.tile) == kind:
                return a
        return discards[0]


# ── 座位 0：真 bot ───────────────────────────────────────────────


class BotSeat:
    """把引擎的 mjai_log 回放进 GameState，再把 decide 的答案翻回引擎动作。"""

    def __init__(self, seat: int = 0, incremental: bool = False) -> None:
        self.state = GameState()
        #: bot 坐哪一号座位。以前这里是写死的 `self.state.me = 0`，`play_one`
        #: 那边也写死 `pid == 0`——两处合起来等于「bot 永远坐东一局起手的第 0 家」。
        #: 要做座位轮换就得两处一起动：这里定「我是谁」，`play_one` 定「什么时候
        #: 轮到我出牌」。
        #:
        #: 换座位是可行的：引擎的 `mjai_log` 是全知的，`start_kyoku.tehais` 四家
        #: 都是真牌（不是 `"?"`），所以 `state.me = seat` 之后 `apply` 自然取到
        #: 那一家的手牌。
        self.seat = seat
        self.state.me = seat
        self.fed = 0
        self.batch: list[dict] = []
        #: 增量模式（2026-12-09 20:5x）。开着时事件由 `feed` 送进来，`sync`
        #: 不再被调用，`calibrate` 也会多做两样校准（见那里）。**默认关**——
        #: 关着时所有路径和以前逐字相同。
        self.incremental = incremental

        self.decisions = 0
        self.time_total = 0.0
        #: 每一次 `decide()` 的耗时（秒）。`time_total` 只知道总和，做不出分位，
        #: 而「单步最快多少、最慢多少」才是工程基线要看的东西。
        self.step_times: list[float] = []
        #: (种类, 详情)。映射失败、引擎判非法、bot 抛异常、状态对不上都记这里。
        self.errors: list[tuple[str, dict]] = []
        self.log: list[dict] = []       # 每一次决策的 mjai 回复，事后可复盘
        self.actions: list[dict] = []   # 引擎最后执行的那个动作
        #: 校准次数。state 的增量维护和引擎权威值对不上的次数——
        #: 不是 0 就说明 state.py 有 bug，哪怕决策结果碰巧对。
        self.calibrations = 0

    def _snapshot(self, obs=None) -> dict:
        """出错时的完整现场。

        用户 2026-12-09 18:25 要求：「把种子、当前场况（含局面、点数、四家牌河、
        手牌、宝牌指示牌）与请求动作/合法动作都记录下来」。

        **为什么非要记这么全**：上一批 8000 座位场报了「出错 1 次」，只剩一个计数，
        复查得拿 2000 个种子一个个重放才知道停在哪，等于没记。种子能重放，但
        「重放之后停在哪个决策上」还得靠这份现场。牌名用 `name_of` 直接转成
        `5mr` / `1z` 这种写法，事后不用再查 id。
        """
        st = self.state
        snap = {
            "bakaze": st.bakaze,
            "kyoku": st.kyoku,
            "honba": st.honba,
            "oya": st.oya,
            "me": st.me,
            "turn": st.turn,
            #: **牌山余量（2026-12-10 补）。** 少了这一项，`[map]` 就看不出
            #: 「海底牌不许吃碰」这个成因——9 条错误全是 `wall_left = 0`，
            #: 而当时快照里只有 `turn`，只能靠 16~18 这个巡目去猜。
            #: 算法同 `feat.wall_left`（`70 − n_tsumo`，和引擎 100% 一致）。
            "tiles_left": max(0, 70 - st.n_tsumo),
            "n_tsumo": st.n_tsumo,
            "scores": list(st.scores),
            "hand": [name_of(t) for t in sorted(st.hand)],
            "hand_ids": sorted(st.hand),
            "river": [[name_of(t) for t in r] for r in st.river],
            "river_ids": [sorted(r) for r in st.river],
            "dora_markers": [name_of(t) for t in st.dora_markers],
            "melds": [[{"kind": m.get("kind"), "open": m.get("open", True),
                        "tiles": [name_of(t) for t in m.get("tiles", [])]}
                       for m in st.melds[p]] for p in range(4)],
            "riichi": list(st.riichi),
            "my_red": st.my_red,
            "last_event": self.batch[-1] if self.batch else None,
        }
        if obs is not None:
            #: 引擎的权威值（136 格式）。和上面 `st` 自维护的值并排放，一眼看出是
            #: 哪一侧错了——`hand` / `red` 那两类错误就是靠这个对出来的。
            try:
                snap["obs"] = {
                    "hand": [name_of(t // 4) for t in sorted(obs.hand)],
                    "melds": [[name_of(t // 4) for t in m.tiles]
                              for m in obs.melds[st.me]],
                }
            except Exception:                       # noqa: BLE001
                snap["obs"] = "读不出来"
        return snap

    def calibrate(self, obs) -> None:
        """用引擎的权威值校准状态，并把每一处不一致记下来。

        **为什么要有这一层。** `GameState` 的手牌和赤五数是**增量维护**的：
        摸牌 +1、打牌 −1、赤五在事件进来时按牌名数一遍再加减（种类 id 里
        赤五和普通五是同一个数，事后从手牌反推不出来）。

        增量维护是必要的——`bot.py` 走 mjai 协议时拿不到别的，只能这么算，
        假 host 测的也正是这套。但正因为是增量，任何一处漏加减都会一路带偏，
        而且**不会报错，只会算错番**。

        引擎这边不一样：`obs.hand` 直接给 136 格式，赤五是 `t % 4 == 0` 的那一张，
        一眼就能数。所以这里拿它当标准答案：

            对得上   → 什么都不做
            对不上   → 记一条 error，然后用权威值覆盖，别让一次错位污染后面的决策

        这个设计的好处是两头都要：决策用最可靠的数据，同时增量维护的 bug
        还是会被抓出来——`calibrate()` 一次都没被触发才说明状态层是干净的。
        """
        mine = [t // 4 for t in obs.hand]
        reds = sum(1 for t in obs.hand if _is_red136(t))
        for m in obs.melds[self.state.me]:
            reds += sum(1 for t in m.tiles if _is_red136(t))

        if self.incremental:
            #: 增量模式下这几个字段**一律以引擎为准，不记校准错误**。
            #:
            #: 原因不是「懒得算」，而是事件流在增量路径下换了来源：`start_kyoku`
            #: 每局只留了一份、`tehais` 未必是这个座位的视角；自己的 `tsumo`
            #: 牌名要靠 `obs.drawn_tile` 补。维护出来的值和 obs 不一致是**预期
            #: 之内**的，不是 bug——而 obs 本来就是 136 格式的权威值，比数事件
            #: 箭头可靠。所以直接覆盖，让 `errors` 只留真正的异常。
            #:
            #: `turn` 不在这里：它没有 obs 来源，只能靠 `_on_tsumo` 加。那条
            #: 事件在 `feed` 里已经补过牌名，所以 `turn` 是对的。
            self.state.hand = mine
            self.state.my_red = reds
            rk: set[int] = set()
            hrk: set[int] = set()
            for t in obs.hand:
                if _is_red136(t):
                    rk.add(t // 4)
                    hrk.add(t // 4)
            for m in obs.melds[self.state.me]:
                for t in m.tiles:
                    if _is_red136(t):
                        rk.add(t // 4)
            self.state.red_kinds = rk
            self.state.hand_red_kinds = hrk
            return

        if sorted(mine) != sorted(self.state.hand):
            self.calibrations += 1
            self.errors.append(("hand", {"state": sorted(self.state.hand),
                                         "obs": sorted(mine),
                                         "snapshot": self._snapshot(obs)}))
            self.state.hand = mine

        if reds != self.state.my_red:
            self.calibrations += 1
            self.errors.append(("red", {"state": self.state.my_red, "obs": reds,
                                        "snapshot": self._snapshot(obs)}))
            self.state.my_red = reds

    def _translate(self, raw: dict) -> dict:
        """把引擎记的一条事件翻成 bot 该看到的样子。

        **一处协议差异在这层抹平。** 标准 mjai host 在客户端发出 `reach` 之后，
        广播的是 `reach_accepted`，客户端从不回看自己那条 `reach`。但引擎的
        `mjai_log` 是流水账，会把它记成 `{"type":"reach","actor":我}`。

        不改的话，bot 第二批收到的是 `reach`——`decide` 认不出来，回 `none`，
        引擎要的是「打哪张」，于是 chombo。10 场里 3 场撞上。

        改在桥这层而不是 `act.py`：`act.py` 保持纯 mjai 语义，引擎的记账习惯
        收敛在这一个文件里。
        """
        ev = dict(raw)
        if ev.get("type") == "reach" and ev.get("actor") == self.state.me:
            ev["type"] = "reach_accepted"
            # **打标记，别让 `state` 把它当成真的接受。** 引擎在 `reach`
            # 这一步还没扣立直棒，到真的 `reach_accepted`（可能晚一步）才扣。
            # 不打标记的话，`state` 会在合成事件上就记分，局中分数比引擎
            # 早一步（实测分开统计时，局中差 57 次 `(−1000, 0, 0, 0)`）。
            ev["_synthetic"] = True
        return ev

    def sync(self, log) -> None:
        """把引擎新写的事件喂进状态，同时累积成「这一批」。

        事件来源是**全量日志**（`env.mjai_log`），按 `self.fed` 切片取增量。
        协议差异的抹平见 `_translate`。
        """
        if self.fed >= len(log):
            return
        new = [self._translate(raw) for raw in log[self.fed:]]
        self.fed = len(log)
        for ev in new:
            self.state.apply(ev)
        self.batch.extend(new)

    def feed(self, events, obs_all: dict | None = None) -> None:
        """喂一批**已经拼好、已经解析过**的事件（增量路径用）。

        和 `sync` 唯一的区别是事件从哪来：`sync` 自己从全量日志里切片，
        `feed` 直接吃调用方拼好的增量。后面完全一样——同样过 `_translate`、
        同样 `apply`、同样进 `batch`。

        为什么要这条路径：`env.mjai_log` 的 getter 每次访问都会让引擎把
        **整份**日志重新序列化一遍，一场 439 步就是 439 次全量。

        `obs_all` 给了的话，**自己**那条 `tsumo` 的牌名会补回来：别人视角里
        它是 `"?"`，`to_id` 返回 `None`，`GameState._on_tsumo` 就既不 append
        手牌、也不更新 `drawn` / `turn` / 赤五。补牌名用的是 `obs.drawn_tile`
        （136 格式的权威值），**每个座位补自己那条**——共用一份事件流会补错人。
        """
        me = self.state.me
        new = []
        for raw in events:
            ev = self._translate(raw)
            if (obs_all is not None and ev.get("type") == "tsumo"
                    and ev.get("actor") == me and to_id(ev.get("pai")) is None):
                dt = getattr(obs_all[me], "drawn_tile", None)
                if dt is not None and dt >= 0:
                    ev["pai"] = _pai_name136(dt)
            new.append(ev)
        for ev in new:
            self.state.apply(ev)
        self.batch.extend(new)

    def act(self, legal, obs) -> object | None:
        self.calibrate(obs)
        t0 = time.perf_counter()
        try:
            mjai = decide(self.state, self.batch)
        except Exception as exc:                     # noqa: BLE001
            self.errors.append(("decide", {"exc": repr(exc),
                                           "last": self.batch[-1] if self.batch else None,
                                           "snapshot": self._snapshot(obs)}))
            dt = time.perf_counter() - t0
            self.time_total += dt
            self.step_times.append(dt)
            self.decisions += 1
            return None
        dt = time.perf_counter() - t0
        self.time_total += dt
        self.step_times.append(dt)
        self.decisions += 1
        self.log.append(mjai)

        action = pick_action(legal, mjai)
        if action is None:
            self.errors.append((
                "map",
                {"want": mjai, "legal": [_as_dict(a.to_mjai()) for a in legal],
                 "last": self.batch[-1] if self.batch else None,
                 "snapshot": self._snapshot(obs)},
            ))
        return action

    def done_batch(self) -> None:
        self.batch.clear()


# ── 一局 ─────────────────────────────────────────────────────────


#: 取种子时的步长。**不能是 1。**
#:
#: riichienv 的牌山等价于「按 `seed + 第几个 start_kyoku` 取的」：seed 10000 的
#: 东二局，和 seed 10001 的东一局，用的是同一份牌山。于是 `base + i` 连开几场，
#: 相邻种子会共用大半牌山——实测步长 1 时 40 个 `start_kyoku` 去重只剩 22 个，
#: **45% 的对局是重复的**。重复对局会把配对差的标准误压低，`t` 跟着虚高。
#:
#: 步长只要大于「一场最多打几局」就不会撞。连庄多的半庄能打到 25~26 局，
#: 取 100 留足余量。
#:
#: **2026-12-11：这是一个「不重叠硬下限」常量，不是实验默认步长。** 新实验
#: 取种子走 `tools/check/seeds.py` 的 `random_seeds()`（1,000~999,999 的随机
#: 质数）或 `spread_seeds()`（`-r` 随机间距）。100 只留给还没迁移的老工具
#: （`cross` / `sweep_meld_duel` 等）和显式 `--step` 用。
SEED_STRIDE = 100


def seeds(base: int, n: int) -> list[int]:
    """从 `base` 起取 `n` 个互不重叠的种子。见 `SEED_STRIDE`。"""
    return [base + SEED_STRIDE * i for i in range(n)]


def play_one(seed: int, game_mode: int = 2, use_bot: bool = True,
             max_steps: int = 30000, bot_seat: int = 0) -> dict:
    # 决策日志要带上 seed，否则两批日志没法按场对齐——打开范围之后 bot 打得
    # 不一样、整局走向就变了，按序号配根本配不上。
    #
    # 座位轮换时同一个 seed 会跑四遍，`meta` 那边按 seed 对齐会撞车；做轮换的
    # 实验别开 `MJ_META`。
    meta.begin_game(seed=seed)
    env = RiichiEnv(game_mode=game_mode, seed=seed)
    bot = BotSeat(bot_seat) if use_bot else None
    simple = SimpleAgent()
    in_legal = 0   # 引擎判非法的次数

    steps = 0
    while steps < max_steps:
        done = env.done() if callable(getattr(env, "done", None)) else env.done
        if done:
            break

        # 每步重新取全量观测。`env.step()` 只返回**有变化的座位**，
        # 拿旧 obs 去问 legal_actions() 会把过期选项当可用的——
        # 第一次跑只走了 5 步、分数是我和了三家 37000 的怪数。
        obs_all = dict(env.get_observations())
        if bot is not None:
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
        if pid == bot_seat and bot is not None:
            action = bot.act(legal, obs)
            if action is None:
                # 退回：能打牌就打第一张，否则过。这样一局还能跑完，
                # 但错误已经记下来了——不是为了掩盖，是为了不在中途断掉。
                discards = [a for a in legal if a.action_type == ActionType.Discard]
                action = discards[0] if discards else next(
                    (a for a in legal if a.action_type == ActionType.Pass), legal[0])
            bot.done_batch()
            bot.actions.append(_as_dict(action.to_mjai()))
        else:
            action = simple.choose(obs, legal)

        try:
            env.step({pid: action})
        except Exception as exc:                     # noqa: BLE001
            in_legal += 1
            if bot is not None:
                bot.errors.append(("illegal", {"action": _as_dict(action.to_mjai()),
                                               "exc": repr(exc),
                                               "snapshot": bot._snapshot()}))
            break
        steps += 1

    return {
        "seed": seed,
        "bot_seat": bot_seat,
        "steps": steps,
        "scores": list(env.scores()) if callable(env.scores) else list(env.scores),
        "ranks": list(env.ranks()) if callable(env.ranks) else list(env.ranks),
        "mjai_log_len": len(env.mjai_log),
        # 整份牌谱。标准 mjai 事件，可以直接喂 replay.py，也可以存下来当回归基线。
        "events": [dict(e) for e in env.mjai_log],
        "decisions": bot.decisions if bot else 0,
        "time_total": bot.time_total if bot else 0.0,
        "step_times": bot.step_times if bot else [],
        "errors": bot.errors if bot else [],
        "illegal": in_legal,
        "actions": bot.actions if bot else [],
        "log": bot.log if bot else [],
    }


def _seat_stats(log, seat: int) -> dict:
    """从整份 mjai 日志里数出某个座位的过程指标。

    **只数事件，不碰状态。** 这些量在 `BotSeat` 里没有——它只维护「决策要用
    的那点状态」，和了率、放铳率这些是复盘统计，不该塞进决策路径。

    几个口径要说清：

    - **和了**：`hora` 的 `actor` 是自己。`win_pts` 是 `deltas[seat]`，也就是
      这一和净收多少（自摸是三家付的总和，荣和就是那一家的）。
    - **放铳**：别人荣和，而且自己的 `deltas` 是负的。**自摸时别家也是负的**，
      所以要先看 `tsumo` 标志，否则会把「被自摸」算成放铳。
    - **这里只数「和没和、点没点炮」，数不出横移动。** 要完整的六类结局
      （自摸 / 荣和 / 放铳 / 被自摸 / 横移动 / 流局）用
      `tools/game/outcome.py` 的 `count_endings()`，**别在这里加第四种判据**——
      2026-12-11 就是因为同一件事有几处实现，副露局的流局率虚高了 30 个点。
    - **立直**：数 `reach` 事件。引擎的 `mjai_log` 里 `reach` 和 `reach_accepted`
      是两条，只数前者，不然会翻倍。
    - **n 副露率**：按局切，`start_kyoku` 清零、`end_kyoku` 结算。做的是「这一局
      我有几次副露」，不是「一场总共几次」。
    """
    wins = tsumo = deals = riichis = kans = 0
    win_pts = 0
    per_kyoku: list[int] = []
    cur = 0
    for e in log:
        t = e.get("type")
        if t == "start_kyoku":
            cur = 0
        elif t in ("pon", "chi", "daiminkan") and e.get("actor") == seat:
            cur += 1
        elif t in ("ankan", "kakan") and e.get("actor") == seat:
            #: **暗杠和加杠不算副露**（`cur` 不动），但单独数——2026-12-09 标定
            #: 杠的向听表时要看「每座位场杠了几次」。
            kans += 1
        elif t == "end_kyoku":
            per_kyoku.append(cur)
        elif t == "reach" and e.get("actor") == seat:
            riichis += 1
        elif t == "hora":
            if e.get("actor") == seat:
                wins += 1
                tsumo += 1 if e.get("tsumo") else 0
                win_pts += e.get("deltas", [0, 0, 0, 0])[seat]
            elif not e.get("tsumo") and e.get("deltas", [0, 0, 0, 0])[seat] < 0:
                deals += 1
    return {"wins": wins, "tsumo": tsumo, "deals": deals, "riichis": riichis,
            "win_pts": win_pts, "per_kyoku": per_kyoku, "kans": kans}


#: 一个座位带的模块配置，按这个顺序。加新模块就加在这儿 + `apply_seat_cfg` 里一行。
#:
#: **`winrate` 是 2026-12-09 02:24 补的**：它原来不在表里，于是 `apply_seat_cfg` 推不动
#: 它——座位级 A/B 里只要两组的差异包含 `winrate`（`off` 全关 vs `all` 全开就是），
#: 四个座位会共用同一个进程级全局，**2v2 对照直接失效**。加它是因为 600 半庄那次
#: 交叉对照要靠这个表。
#:
#: **`planner` 是 2026-12-09 02:39 补的**，同一个毛病：它只认 `MJ_PLAN` 环境变量，
#: 一开就是四个座位全开，「带 planner 的座位 vs 不带的座位」写不出来。关着时
#: `plan()` 返回全 1 的 `OPEN_PLAN`（不改变行为），所以回默认值是安全的。
#: **`value` 是 2026-12-10 23:4x 补的**，补的动机和前几个都不一样：它不是
#: 「只认环境变量」，而是**串了两层**——`MJ_VALUE` 只能进程级开，而且
#: `feat.py` 无条件调 `value.hand_value()`（第一行 `enabled=False` 就返回 0），
#: 所以「同一批种子里四档对比 depth 0/1/2」根本写不出来。实测成本：depth 0
#: 免费（1.01×）、depth 1 是 1.11×、depth 2 是 1.89×（见 `value.py` 的性能账单），
#: 越贵的那两档越需要同批对比，否则分不清是参数还是牌运。
#:
#: **顺序必须和 `tools/game/knobs.py` 的 `_SPEC` 一致**——`quad._build` 拿
#: `knobs.slot()` 当下标往配置元组里塞，错一位就是四个配置全串味且不报错。
#: `tools/check/audit_knobs.py` 里有断言盯着这个顺序。
SEAT_KEYS = ("meld", "scope", "style", "riichi", "potential", "winrate",
             "planner", "weights", "value")


def apply_seat_cfg(cfg) -> None:
    """把一个座位的配置全推成进程级全局，供这一手决策读。**加新模块只改这里。**

    两种写法都吃：

    - **dict**（新，推荐）：``{"meld": …, "scope": …, "style": …, "riichi": …,
      "potential": …, "winrate": …, "planner": …, "weights": …}``。缺的键按
      「默认 / 关着」补。
      加一个模块 = 在 `SEAT_KEYS` 里加一个键 + 这里加一行 apply，别处不用动。
    - **元组/列表**（老脚本还在用）：`(Meld, Scope, Style[, Riichi[, Potential[,
      WinRate[, Plan[, Weights]]]]])`。短元组尾部按 `None` 补，所以老的三元组
      不用改。

    几个 ``None`` 的语义**不统一，别照抄**：`potential` 给 `None` 是**跳过**
    （它是纯数值表，跳过等于没动）；其余七个都给「回默认值」——`scope` 早期是
    跳过、2026-12-08 夜改成回默认，因为跳过会把上一个座位的档位串到这一手。

    **`weights` 是 2026-12-10 18:5x 加的**，给 `None` 也回出厂值（`rule.reset()`）。
    加它的动机是扫参：`Weights.yaku` 的 12 个取值要**在同一批种子里各坐一次**，
    而 `MJBOT_YAKU` 是进程级环境变量、只能在启动时定一次。拆出「出厂值 vs
    当前值」两份之后（`rule.DEFAULT_WEIGHTS` / `rule.current()`），座位级才成立，
    而且切走再切回能还原，串不了味。
    """
    from mjbot import (meld, planner, potential, riichi, rule, scope, style,
                       value, winrate)

    if isinstance(cfg, dict):
        seq = [cfg.get(k) for k in SEAT_KEYS]
    else:
        seq = list(cfg) + [None] * (len(SEAT_KEYS) - len(cfg))
    (c_m, c_s, c_y, c_r, c_p,
     c_w, c_pl, c_wt, c_v) = (seq + [None] * (len(SEAT_KEYS) - len(seq)))[:len(SEAT_KEYS)]

    meld.configure(cfg=c_m if c_m is not None else meld.MeldConfig())
    #: **2026-12-08 夜：`riichi` / `scope` 给 None 时也回默认值。**
    #: 原来 `scope` 是「跳过、保持上一步」（会串上一个座位的档位），`riichi` 是
    #: 「强制关」（防串味，但代价是自对抗里所有没指定立直配置的座位都不立直）。
    #: 三个模块的默认值现在都是开的，回默认值既能防串味、又不用每个座位都写一遍。
    #: 想关就显式给 `RiichiConfig(enabled=False)` / `ScopeConfig(enabled=False)`。
    scope.configure(cfg=c_s if c_s is not None else scope.ScopeConfig())
    style.configure(cfg=c_y if c_y is not None else style.StyleConfig())
    riichi.configure(cfg=c_r if c_r is not None else riichi.RiichiConfig())
    if c_p is not None:
        potential.configure(cfg=c_p)
    #: `winrate` 给 `None` 也回默认值（默认 `enabled=True`）。**这一行不能省**——
    #: 它不在原来的 5 个里，加进 `SEAT_KEYS` 却不 apply 的话，座位级 `off` 配置
    #: 会带着上一个座位的和率表往下跑，2v2 的对照组就是假的。
    winrate.configure(cfg=c_w if c_w is not None else winrate.WinRateConfig())
    #: **2026-12-09：`planner` 也进座位级。** 它原来只能靠 `MJ_PLAN` 环境变量
    #: 全局开，所以「A 座位带 planner、B 座位不带」根本写不出来——一开就是四家
    #: 都开。关着时 `plan()` 返回全 1 的 `OPEN_PLAN`、不改变行为（见
    #: `planner.py` 开头「开关」那节），所以回默认值是安全的。
    #: 和 `winrate` 一样，给 `None` 回默认而**不是**「跳过」：跳过会让上一个
    #: 座位的档位串到这一手。
    planner.configure(cfg=c_pl if c_pl is not None else planner.PlanConfig())
    #: **2026-12-10 18:5x：`weights` 也进座位级。**
    #:
    #: 它原来只有 `MJBOT_*` 环境变量和 `rule.DEFAULT_WEIGHTS` 两个入口，两个都是
    #: **进程级**——「这一席 `yaku=0.140`、那一席 `yaku=0.142`」写不出来，所以
    #: `Weights.yaku` 的 12 点扫参根本没法在同一批种子里跑。
    #:
    #: 给 `None` 走 `rule.reset()`（回出厂值）而不是「跳过」：跳过会把上一个座位
    #: 的权重串到这一手，2v2 的对照组就是假的——`winrate` / `planner` 那两次踩的是
    #: 同一个坑。
    if c_wt is not None:
        rule.configure(cfg=c_wt)
    else:
        rule.reset()
    #: **2026-12-10 23:4x：`value` 也进座位级。**
    #:
    #: 它原来只有 `MJ_VALUE` / `_DEEP` / `_DEEP2` 三个环境变量，全是进程级——
    #: 「这一席开 depth 0、那一席不开」写不出来，于是「depth 到底值不值」这个问题
    #: 只能靠跨批比均值回答，而那正是这批扫参里反复踩的坑（跨批不可比）。
    #:
    #: 给 `None` 回默认而不是「跳过」：跳过会把上一个座位的档位串到这一手，
    #: `winrate` / `planner` / `weights` 那三次踩的是同一个坑。
    #:
    #: **默认是开着的**（0.9.141 起 `ValueConfig.enabled/deep = True/True`），所以
    #: `off` 这类档位必须**显式传 `ValueConfig(enabled=False, deep=False)`** 才
    #: 真的关掉——`duel._TIER_LAYERS` 就是 2026-12-11 补的这一格。
    #:
    #: 它读起来是「全局」，但 `hand_value(cfg=None)` 每次现取 `VALUE_DEFAULT`，
    #: 所以按步切是有效的（`configure` 重绑的就是那个全局）。
    #:
    #: **2026-12-11 修：这里原来写的是 `value.configure(cfg=value.ValueConfig())`。**
    #: 那是 dataclass 的默认构造，**不带 `MJ_VALUE*` 环境变量**——于是
    #: `MJ_VALUE=0` / `MJ_VALUE_DEEP=0` / `MJ_VALUE_ASSUME_RIICHI=0` 在所有
    #: benchmark 路径上全部静默失效。0.9.141 之前 `ValueConfig()` 恰好等于「关」，
    #: 所以没人发现；翻成默认开之后它就变成「env 设了也没用」。
    #: 症状：加 `MJ_VALUE_ASSUME_RIICHI=0` 跑 150 场，**15 个指标逐位相同**。
    #: 现在走 `reset()`，和 `rule` 那一段对称，回的是「出厂值 + env」。
    if c_v is not None:
        value.configure(cfg=c_v)
    else:
        value.reset()


def play_lineup(seed: int, seat_cfgs: dict, game_mode: int = 2,
                max_steps: int = 40000, keep_log: bool = False,
                incremental: bool | None = None) -> dict:
    """四个座位全是我们自己的 bot，每个座位带一份自己的配置。

    这是自对抗的底座：同一局里 4 个 bot 用不同参数打。比「跟 SimpleAgent 打、
    再拿两批均值相减」灵敏得多——同一副牌，差异只来自参数。

    **配置是按步切的。** `meld.configure` 改的是进程级全局，`decide` 从
    `meld.current()` 读它，所以每步决策前把全局设成这个座位的配置就行，不用改
    `act` 层的签名。一次赋值而已，比传参穿三层便宜。

    `seat_cfgs` 是 ``{座位号: cfg}``，四个座位都得给全，形式见 `apply_seat_cfg`：
    dict（推荐）或三元组/四元组（老写法）。配置都按步切换——那几个 `configure`
    改的是进程级全局，`decide` 从 `current()` 读，所以每步临门一脚赋值就行，
    不用把配置穿进 `act` 的三层调用。**某一维不用就给个默认或 `enabled=False`**，
    否则上一个座位的配置会串过来。

    ## 事件从哪来（`incremental`）

    默认走**增量**：每步取 `obs.new_events()` 的增量，完全不碰 `env.mjai_log`。
    因为那个 getter 每次访问都会让引擎把整份日志重新序列化一遍，是这条路径上
    最大的一笔开销。传 `incremental=False`（或环境变量 `MJ_INCREMENTAL=0`）
    可以切回老路，两条路逐场结果完全一样。细节见 `push_increment`。
    """
    from mjbot import meld, riichi, scope, style

    use_inc = incremental
    if use_inc is None:
        #: **默认走增量**（2026-12-09 21:0x）。`MJ_INCREMENTAL=0` 可以切回
        #: 全量日志那条老路——两条路逐场结果完全一样（8 场 + 200 场对拍，
        #: 连点数和错误数都相同），差别只在耗时。
        use_inc = os.environ.get("MJ_INCREMENTAL", "1") == "1"

    meta.begin_game(seed=seed)
    env = RiichiEnv(game_mode=game_mode, seed=seed)
    bots = {seat: BotSeat(seat, incremental=use_inc) for seat in seat_cfgs}
    in_legal = 0
    steps = 0
    #: 增量模式下「本局已经喂过 `start_kyoku` 了吗」。事件流里每局有三份
    #: （各座位视角的 `tehais` 不同），只该留一份；`end_kyoku` 时清掉——
    #: 这就是「局末洗牌」那个位置。
    seen_start = False

    def push_increment(obs_all: dict, pid) -> None:
        """把这一批增量事件拼好、喂给四个座位。

        三条规则，都是实测出来的（开发记录 0.9.83）：

        * **只取非 pid 的三个座位**。pid 那个座位的 `new_events()` 恒为空
          （679/680 步），因为它决策要的信息全在 obs 对象里，引擎不给它发事件。
        * **`start_kyoku` 每局只留一份**。三份是三个座位的视角，`tehais` 各不
          相同；留下的那份未必是自己座位的，所以 `calibrate` 里手牌一律以
          obs 为准重新覆盖。

        补牌名那件事交给 `feed`——它是按座位补的，不能在这层统一做。
        """
        nonlocal seen_start
        seen: dict[str, None] = {}
        for q in sorted(obs_all):
            if q == pid:
                continue
            for raw in obs_all[q].new_events():
                seen[raw] = None
        events = []
        for raw in seen:
            ev = json.loads(raw)
            kind = ev.get("type")
            if kind == "start_kyoku":
                if seen_start:
                    continue
                seen_start = True
            elif kind == "end_kyoku":
                seen_start = False
            events.append(ev)
        if events:
            #: 补牌名交给 `feed` 自己做——**每个座位补自己那条**，因为
            #: `obs.drawn_tile` 只对「自己刚摸的牌」有意义。
            for b in bots.values():
                b.feed(events, obs_all)

    while steps < max_steps:
        done = env.done() if callable(getattr(env, "done", None)) else env.done
        if done:
            break

        obs_all = dict(env.get_observations())

        pid = None
        for p in sorted(obs_all):
            if obs_all[p].legal_actions():
                pid = p
                break

        if use_inc:
            push_increment(obs_all, pid)
        else:
            #: **日志每步只取一次**（2026-12-09 20:30 修）。`env.mjai_log` 不是
            #: 一个便宜的属性：引擎那边每次访问都把**整份**日志重新序列化一遍，
            #: Python 侧再 `json.loads` 回来——实测一场 230,720 次 `json.loads`，
            #: 占 `play_lineup` 墙钟的 45%。原先四个座位各写一次
            #: `b.sync(env.mjai_log)`，等于同一份日志被解析四遍。取一次、
            #: 四个座位共用，结果逐字不变。
            log = env.mjai_log
            for b in bots.values():
                b.sync(log)

        if pid is None:
            break

        obs = obs_all[pid]
        legal = obs.legal_actions()
        bot = bots[pid]

        # 这个座位这一步用哪套判据。`decide` 里那几个 `current()` 立刻读到它。
        apply_seat_cfg(seat_cfgs[pid])
        action = bot.act(legal, obs)
        if action is None:
            discards = [a for a in legal if a.action_type == ActionType.Discard]
            action = discards[0] if discards else next(
                (a for a in legal if a.action_type == ActionType.Pass), legal[0])
        bot.done_batch()
        bot.actions.append(_as_dict(action.to_mjai()))

        try:
            env.step({pid: action})
        except Exception as exc:                     # noqa: BLE001
            in_legal += 1
            bot.errors.append(("illegal", {"action": _as_dict(action.to_mjai()),
                                           "exc": repr(exc),
                                           "snapshot": bot._snapshot()}))
            break
        steps += 1

    scores = list(env.scores()) if callable(env.scores) else list(env.scores)
    ranks = list(env.ranks()) if callable(env.ranks) else list(env.ranks)
    #: 收尾也**只取一次**日志（同 `sync` 那条，2026-12-09 20:30）。下面原来
    #: 有六处各自写 `env.mjai_log`：`n_meld` 一次、`raw_log` 一次、`_seat_stats`
    #: 按座位四次、局数两次——一次访问就是整份日志重新解析一遍。
    final_log = env.mjai_log
    #: 按座位数副露次数。分得开「不吃」「只碰役牌」这类形态限制有没有真生效。
    n_meld = {s: sum(1 for e in final_log
                     if e.get("type") in ("pon", "chi", "daiminkan")
                     and e.get("actor") == s)
              for s in bots}
    #: 传了 keep_log 才把全量事件带走。默认不带——一场上万条，两千场就是几个 G。
    raw_log = list(final_log) if keep_log else None
    stats = {s: _seat_stats(final_log, s) for s in bots}
    n_kyoku = sum(1 for e in final_log if e.get("type") == "start_kyoku")
    n_ryukyoku = sum(1 for e in final_log if e.get("type") == "ryukyoku")
    out = {
        "seed": seed,
        "steps": steps,
        "scores": scores,
        "ranks": ranks,
        "illegal": in_legal,
        "n_kyoku": n_kyoku,
        "n_ryukyoku": n_ryukyoku,
        "seats": {s: {"seat": s,
                      "decisions": b.decisions,
                      #: 每一次 `decide()` 的耗时（秒）。`bench_step.py --lineup`
                      #: 靠它算单步分位——四席各一份，合并起来才是「一场半庄的
                      #: 全部决策成本」。
                      "step_times": b.step_times,
                      "melds": n_meld[s],
                      "bad": len(b.errors),
                      "rank": ranks[s],
                      "score": scores[s],
                      **stats[s]}
                  for s, b in bots.items()},
        "errors": {s: b.errors for s, b in bots.items() if b.errors},
    }
    if raw_log is not None:
        out["mjai_log"] = raw_log
    return out


def main() -> int:
    n = 1
    seed_base = 1000
    save_dir = None
    # 逐项吃掉参数，别用「哪个是数字」来猜：`--seed-base 10000` 里那个 10000
    # 也是纯数字，早先按位置排除，结果 `run_env.py 5 --seed-base 10000` 被读成
    # 跑 10000 场——看上去像死锁，实际上是 2.3 秒 × 10000。
    argv = sys.argv[1:]
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--save" and i + 1 < len(argv):
            save_dir = argv[i + 1]
            i += 2
            continue
        if a == "--seed-base" and i + 1 < len(argv):
            seed_base = int(argv[i + 1])
            i += 2
            continue
        if a.isdigit():
            n = int(a)
        i += 1

    tag = "简化代理对照" if SIMPLE else "真 bot 坐座位 0"
    print(f"跑 {n} 场半庄（东风南风），真引擎，{tag}")

    t0 = time.perf_counter()
    results = []
    for i in range(n):
        r = play_one(seed_base + i, use_bot=not SIMPLE)
        results.append(r)
        if VERBOSE:
            print(f"  场{i+1} seed={r['seed']}  {r['steps']} 步  "
                  f"分数 {r['scores']}  名次 {r['ranks']}  "
                  f"决策 {r['decisions']}  错误 {len(r['errors'])}")
    dt = time.perf_counter() - t0

    decisions = sum(r["decisions"] for r in results)
    btime = sum(r["time_total"] for r in results)
    errors = [(r["seed"], k, v) for r in results for k, v in r["errors"]]
    illegal = sum(r["illegal"] for r in results)

    print(f"\n合计 {n} 场，{dt:.1f} 秒")
    print(f"  座位0 决策 {decisions} 次   决策耗时合计 {btime:.2f} 秒")
    if decisions:
        print(f"  单次决策 平均 {btime / decisions * 1000:.2f} ms")
    print(f"  引擎判非法 {illegal} 次   桥接/决策错误 {len(errors)} 次")

    if save_dir:
        import os as _os
        _os.makedirs(save_dir, exist_ok=True)
        for r in results:
            path = _os.path.join(save_dir, "seed%d.jsonl" % r["seed"])
            with open(path, "w", encoding="utf-8") as f:
                for ev in r["events"]:
                    f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        print(f"  牌谱写到 {save_dir}（{len(results)} 份）")

    # 动作分布：看 bot 在真引擎里到底做了什么
    from collections import Counter
    all_actions = [a for r in results for a in r["actions"]]
    dist = Counter(a.get("type") for a in all_actions)
    print(f"  座位0 动作分布 {dict(dist)}")

    if errors:
        print("\n错误明细（最多 10 条）：")
        for seed, kind, detail in errors[:10]:
            print(f"  seed={seed} [{kind}] {detail}")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
