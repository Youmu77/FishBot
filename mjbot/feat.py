"""特征视图：把 `GameState` 投影成决策要看的几个数。

    from mjbot.feat import extract
    f = extract(state, keep=scope)     # 打牌：一次算出全部候选
    for o in f.self.options: ...       # 交给 score_option 打分

## 它在决策链路里的位置

`act._pick_discard_ex` 是打牌的主干，第一句就是 `extract(state)`：把「每张打完
之后的向听 / 有效牌 / 危险度 / 场况」一次算好，后面 `scope.evaluate` 划圈、
`score_option` 打分**只读这份结果**，不再回头碰 `counts` / `seen`。

所以这一层不是「可选的预处理」——它是候选表的唯一来源，改这里就是改打牌。

## 为什么不并进 `state.py`

工程文档 3.2：**状态更新必须永远正确，特征提取可以换。** 调参、加字段、换算法，
动的都是这一层，不能因为改特征去碰 `state.apply`。

## 2026-12-10：删掉「模型时代」的 `in_game` / `truth`

原来 `extract` 有 `in_game` 开关和 `truth` 全知监督标签，是给「训练一个吃特征
向量的模型」准备的（工程文档 2.1：训练时有别家手牌、推理时没有）。这套 bot 是
规则 + 参数，**生产路径从来没传过 `in_game=False`**，`Features.truth` 也从没被
读过。字段、参数、`Features.ura_markers`（和牌后才拿得到的里宝指示牌，决策时
用不上）一起删了。

`feat.py` 现在的定位只有两个：**打牌的候选表构造器**、**标定脚本的特征来源**
（`tools/check/fit_*.py` 用 `extract` 算人类决策点上的数）。

## 这一层给的是「数」，不是「判断」

危险度这里只判到「现物 / 筋 / 都不是」这三档——那是**能数出来的事实**。
再往上的「这个对手在做清一色」属于读牌，是 policy 层的事，不进特征。

同理，打点相关的东西（有没有役、几番）这一层只给原料：手上有几张宝牌、
持有哪些役牌、门清与否。真算番是 `yaku.py` 的事，那是纯函数，随用随调。
"""

from __future__ import annotations

from dataclasses import dataclass

from . import value
from . import winrate
from .danger import (HALF5 as _HALF5, HALF_IN as _HALF_IN,
                     HALF_OUT as _HALF_OUT, NO_SUJI as _NO_SUJI,
                     ONE_SUJI as _ONE_SUJI, TURN_WEIGHT, danger_of,
                     honor_danger)
from .meld import current as _meld_current, tenpai_probability
from .planner import rank_of as _rank_of
from .potential import (YAKU_KEYS, current as _potential_current,
                         dora_types, standard_beats_chiitoi,
                         yaku_parts, yaku_total)
from .rule import (DiscardOption, choose_from_options,
                   current as _rule_current, dora_set,
                   effective_tiles, kind_n, next_tile, tile_kind)
from .shape import shanten, standard_shanten, winning_tiles
from .struct import meld_equiv_for, structure_terms
from .tiles import counts_of, dora_from, is_red, name_of

#: 字牌起点。27..30 是东南西北，31..33 是白发中。
Z_START = 27
_BAKAZE_ID = {"E": 0, "S": 1, "W": 2, "N": 3}
_TRIPLET = (31, 32, 33)          # 白发中


@dataclass
class SelfView:
    """自己这一侧。全部是可以从自己手牌 + 公开信息算出来的。"""

    shanten: int
    #: 能让向听下降的牌还剩几枚（自己手上和场上可见之外）
    effective: int
    #: 听牌张；不听时是空的
    waits: tuple[int, ...]
    is_tenpai: bool

    #: 手上（含副露）有几张宝牌 / 赤五
    n_dora: int
    n_red: int

    closed: bool                 #: 门清（暗杠不破门清）
    n_melds: int
    need: int                    #: 还差几组面子

    #: 持有的役牌种类名（白发中 / 自风 / 场风里自己手上的）
    yakuhai: tuple[str, ...]
    #: 这一份特征是按「打掉哪张」算出来的。政策层已经算过就顺手传进来，
    #: 省一次 `pick_discard`；不传就由这里自己挑（口径和执行器一致）。
    drop: int | None = None
    #: 所有「打完不升向听」的候选，连同它们各自的数。**执行器就在这批里挑。**
    #: 手牌不是 3n+2 张时为空（那时没有「打哪张」这回事）。
    options: tuple[DiscardOption, ...] = ()


#: 一门花色的筋组低位：1-4 / 2-5 / 3-6 / 4-7 / 5-8 / 6-9，共 6 组；三门花色共用，
#: 所以一组可以只写 `(花色, 低位)`。判定在 `suji_groups_of` 里直接用 `r <= 6` /
#: `r >= 4` 做，不再单独存一份表。


def suji_groups_of(tile: int) -> tuple[tuple[int, int], ...]:
    """这张牌落在哪几组筋里。元素是 `(花色, 低位)`，花色 0/1/2 = 万/筒/索。

    1~3 和 7~9 只落一组，**4~6 落两组**——4 在 1-4 和 4-7 里面，所以它一次能
    证明两组。这正是「双无筋」的来处：一门里 1 和 7 都没进过牌河时，4 落的那
    两组都没通过，它就是双无筋。

    字牌没有筋，返回空。
    """
    if tile >= Z_START:
        return ()
    color = tile // 9
    r = tile % 9 + 1
    out = []
    if r <= 6:
        out.append((color, r))
    if r >= 4:
        out.append((color, r - 3))
    return tuple(out)


def passed_suji(seen) -> frozenset[tuple[int, int]]:
    """`seen` 是对这位对手**安全**的牌，返回它们证明了哪些筋组。

    一组通过的判据就是「组里有一张进过他的牌河」：4-7 通过 ⟺ 4 或 7 之一他打
    过。所以打过的 4 会同时点亮 1-4 和 4-7——组不是互斥的，一张牌能证明两组。
    """
    out = set()
    for t in seen:
        out.update(suji_groups_of(t))
    return frozenset(out)


@dataclass
class OppView:
    """某一家对手。三份分开存，**不要揉成一个「危险度」**。

    揉成一团以后就再也分不开了——设计稿第三节那条「每家一个特征桶」。
    """

    seat: int
    n_melds: int

    #: 舍牌河，按打牌顺序
    river: tuple[int, ...]
    #: 该家已打出的总张数（含被鸣走的；`state.n_dahai`）。
    #: `threat_p` 的巡目用这个，不用 `len(river)`——被鸣走的舍牌也是他打过一张。
    #: `MeldConfig.threat_n_discards_all=False` 时退回 `len(river)`（v1.1.2 A/B 旋钮）。
    n_discards: int

    riichi: bool
    riichi_tile: int | None              #: 立直宣言牌（安全牌，规则上也是现物）
    #: 已经打过、而且没被鸣走的牌（牌河里的）
    genbutsu: frozenset[int]
    #: 对这位对手**安全**的牌：他打过的全部（含被吃碰杠拿走的）+ 他立直后别人
    #: 打出的（後物）。`genbutsu` 只是「牌河里的」，窄一层——判危险度用这个。
    safe: frozenset[int]

    #: 已经通过的筋组，元素是 `(花色, 低位)`。三门最多 18 组。
    #:
    #: 「通过」有两种来路，都算：**进过他的牌河**，以及**他立直后别人打出的
    #: 牌**（後物——没能荣和，说明不在他听牌里）。
    #:
    #: 这个数不是给单张牌用的（单张看 `suji_of`），是**这家整体的信息量**：
    #: 通过组数越多，说明牌河把三门的形状压得越窄，剩下没通过的组越可疑。
    suji_passed: frozenset[tuple[int, int]] = frozenset()

    #: 这一家的自风 / 场风（牌 id 27~30）；字牌 `tile_kind` 分 11~15 档要它。
    seat_wind: int | None = None
    round_wind: int | None = None

    #: 34 维「全场可见张数」（`GameState.all_seen()`，不含自己手牌）与
    #: 自己手牌张数。字牌危险度按 (m = seen + own, n = own) 与 `n_dahai`（打牌者已打张数）
    #: 经 `danger.honor_danger(kind, m, n, n_dahai)` 的 26 参数 logistic 计算；m=4 暂记 0。
    seen: tuple[int, ...] = ()
    own: tuple[int, ...] = ()

    #: 打牌者（自己）已打出的张数。危险度的 z = n_suji_passed + 0.3 × 这个数。
    n_dahai: int = 0

    #: 该家完整舍牌序列（含被鸣走的）与逐张摸切标记；`None` = 老式手工对象，
    #: `meld.tenpai_probability` 退回只查 `threat_p` 的旧口径。
    discard_hist: tuple[int, ...] | None = None
    tsumogiri_hist: tuple[bool, ...] | None = None
    #: 最近一次副露时的 `n_dahai`（该家打牌数口径）；threat 的「鸣牌后巡数」用。
    last_meld_n_dahai: int = 0
    is_oya: bool = False

    #: 他家副露 / 暗杠里的**宝牌张数**（2026-12-09）。
    #:
    #: 这是唯一能直接读出「他这手有多大」的公开信号：宝牌全在他副露里，那手
    #: 就很值得防。`meld.danger` 只用牌种 × 筋算危险度，看不见这件事。
    dora_in_melds: int = 0

    #: 他家牌河里的宝牌张数。**牌河里的宝牌是「已经出局」的宝牌**——四张宝牌
    #: 总量固定，躺在河里的越多，还在别人手里的越少，整体威胁就该下调。
    dora_in_river: int = 0

    @property
    def n_suji_passed(self) -> int:
        """十八组里通过了几组。"""
        return len(self.suji_passed)

    def suji_of(self, tile: int) -> tuple[int, int]:
        """这张牌落进几组、其中通过几组。返回 `(总组数, 通过组数)`。

        4~6 是 2 组，其余数字 1 组，字牌 0 组。**双无筋 = `(2, 0)`**——
        两组的筋都没通过，这张牌没有任何「别人打过」的担保。
        """
        groups = suji_groups_of(tile)
        return len(groups), sum(1 for g in groups if g in self.suji_passed)

    def is_genbutsu(self, tile: int) -> bool:
        return tile in self.genbutsu

    def is_suji(self, tile: int) -> bool:
        """筋：对手打过 1/4/7 其一时，4/7 之类的那条线算筋。

        只做最粗的判定——「他打过 4m，那 1m 和 7m 对我这条线算筋」。
        真正的危险度要按牌种 × 巡目查表，那是 policy 层。
        """
        if tile >= Z_START:
            return False
        base = tile - tile % 9
        r = tile % 9
        for d in (3, -3):
            if 0 <= r + d <= 8 and (base + r + d) in self.genbutsu:
                return True
        return False

    def danger(self, tile: int) -> float:
        """这张牌对这位对手的危险度（归一化，1.0 ↔ 12.8% 放铳率）。

        数字牌：`danger.CURVES[(牌种, 筋状态)]` 的
        `z = n_suji_passed + TURN_WEIGHT × n_dahai` 曲线，再乘 2026-12-16 起的
        剩余牌修正（`danger.MN_FIX` / `WALL_NEAR` / `WALL_FAR`）：

        * `m` = `seen` + 自己手牌 `own` 的该牌合计，`n` = 自己手牌枚数；
          `m−n`（场上可见）进 `MN_FIX`；`m ≥ 4`（第 4 张在自己手里 / 四张全见）→ 0。
        * `v1` / `v2` = 同花色紧邻 x±1 / 隔一 x±2 的可见合计（`seen`+`own`，边界
          只算存在的一侧）。
        * 筋状态有无筋、一筋、半筋·外侧通过（4 的 1-4 / 6 的 6-9）、半筋·内侧通过、
          半筋 5（合并）。

        字牌：经 `danger.honor_danger(tile_kind(自风, 场风), m, n, self.n_dahai)` 计算
        （26 参数 logistic，巡目 = 打牌者已打张数 `n_dahai`），其中 m = 已出现枚
        （`seen` + 自己手牌 `own`）、n = 自己手牌枚数；不进 z 曲线；m=4 暂记 0。

        现物、或他立直后别人打过的（後物）→ 0。
        """
        if tile in self.safe:
            return 0.0
        if tile >= Z_START:
            kind = tile_kind(tile, self.seat_wind, self.round_wind)
            n = self.own[tile] if len(self.own) > tile else 0
            m = n + (self.seen[tile] if len(self.seen) > tile else 0)
            return honor_danger(kind, m, n, self.n_dahai)
        kind = tile % 9 + 1
        n_all, n_pass = self.suji_of(tile)
        if n_pass == n_all:
            state = _ONE_SUJI
        elif n_pass == 0:
            state = _NO_SUJI
        else:
            r = tile % 9 + 1
            low = next(g[1] for g in suji_groups_of(tile) if g in self.suji_passed)
            if r == 4:
                state = _HALF_OUT if low == 1 else _HALF_IN
            elif r == 6:
                state = _HALF_OUT if low == 6 else _HALF_IN
            else:
                state = _HALF5
        # 同花色邻牌可见合计（含自己手牌；边界该侧不贡献）—— v1 紧邻 x±1、v2 隔一 x±2。
        own = self.own
        seen = self.seen
        n_own = own[tile] if len(own) > tile else 0
        m = n_own + (seen[tile] if len(seen) > tile else 0)
        r0 = tile % 9
        suit_base = tile - r0
        v1 = v2 = 0
        for dr in (-1, 1):
            if 0 <= r0 + dr < 9:
                u = suit_base + r0 + dr
                v1 += ((seen[u] if len(seen) > u else 0)
                       + (own[u] if len(own) > u else 0))
        for dr in (-2, 2):
            if 0 <= r0 + dr < 9:
                u = suit_base + r0 + dr
                v2 += ((seen[u] if len(seen) > u else 0)
                       + (own[u] if len(own) > u else 0))
        return danger_of(kind, state,
                         self.n_suji_passed + TURN_WEIGHT * self.n_dahai,
                         m=m, n=n_own, v1=v1, v2=v2)


@dataclass
class TableView:
    """场况。设计稿的原则：**场况只能塌缩成标量往下渗**，各个模块自己看点数表是不行的。

    这一层先把原样摆出来，怎么塌缩是 planner 的事。
    """

    bakaze: str
    kyoku: int
    honba: int
    kyotaku: int
    oya: int
    me: int                      #: planner 要它来定位「我是哪一格」
    turn: int                    #: 自己摸牌的次数，别人的不算

    scores: tuple[int, ...]
    my_score: int
    my_rank: int                 #: 1..4
    is_dealer: bool

    #: 牌山还剩几张。**估算**：4 × 自己摸牌次数 当作四家总摸牌数，杠会让它偏大。
    tiles_left: int


@dataclass
class Features:
    me: int
    self: SelfView
    opps: tuple[OppView, ...]        #: 三家，不含自己，按座位顺序
    table: TableView


# ── 自己侧 ──────────────────────────────────────────────────────


def _seat_wind_tile(state, seat: int) -> int:
    """座位 seat 的自风牌 id。"""
    return Z_START + (seat - state.oya) % 4


def _round_wind_tile(state) -> int:
    return Z_START + _BAKAZE_ID.get(state.bakaze, 0)


def _keep_mask(opps, rules) -> list[bool]:
    """34 个牌 id：这张牌对**每一条** `KeepRule` 认的几家都安全吗。

    `KeepRule.seats` 空元组 = 三家全算（最严，见 `scope.KeepRule`）；否则按
    相对座位（0 下家 / 1 对家 / 2 上家）。`danger_cap` 是这条规则认的安全上限，
    `opps[s].danger(t) <= cap` 才算安全。

    多条规则是**同时成立**（`Scope.safety_keep` 的文档），所以取交集：
    一张牌要过每一条，才算「能当退路的安全牌」。
    """
    mask = [False] * 34
    if not rules:
        return mask
    for t in range(34):
        ok = True
        for r in rules:
            for s in (r.seats or (0, 1, 2)):
                if opps[s].danger(t) > r.danger_cap:
                    ok = False
                    break
            if not ok:
                break
        mask[t] = ok
    return mask


def _discard_options(state, counts: list[int], seen: list[int],
                     opps, keep=None,
                     banned=()) -> tuple[DiscardOption, ...]:
    """每张「打完不升向听」的候选，连同它打完之后各项的数。

    这是特征层和执行器之间的接口：执行器拿到这批之后只做打分，不再碰
    `counts` / `seen`。**算一次，两边共用。**

    手牌得是 3n+2 张（刚摸牌，或者鸣完要打一张）——否则没有「打哪张」这回事，
    调用方会直接跳过。

    **赤五会展开成两个候选。** 同是 `4` 的两张牌，打赤的和打普通的后果不同：
    赤五多一番，而且那张赤打出去就没了。一个候选表达不了这件事，所以在
    「这个种类里有赤，且手上不止一张」时给出两个。

    **`banned` 在向听筛之前就排除**（食替，`meld.forbidden_after`）。位置很要紧：
    放到筛之后去减，食替的那张牌会先参与决定「最优向听是多少」——它要是唯一
    的最优，筛完再减就一个候选都不剩，只能判「不能打」。而规则要的是「换一张
    合法的打」，不是「这一手作废」。
    """
    banned = set(banned)
    need = state.need
    dora = dora_set(state.dora_markers)
    #: 逐张指示牌（**不去重**）。杠之后可能有两张指着同一张牌，那是双宝。
    marker_ids = [next_tile(m) for m in (state.dora_markers or ())]
    #: **只能是 `hand_red_kinds`，不能是 `red_kinds`。** `red_kinds` 把副露区也算
    #: 进来了：吃/碰过一张赤五之后它一直留着那个种类，而手里可能早就没有赤了。
    #: 2026-12-12 线上就是在这里把摸到的**普通** 5p 标成赤、发了 `5pr`，服务器
    #: `possible_actions` 里只有 `5p` → 一路掉到 `kind` 档 → 进程崩掉（0.9.214）。
    hand_reds = getattr(state, "hand_red_kinds", None) or set()
    drawn_red = getattr(state, "drawn_red", False)
    # 风向要一次，候选里逐张查——自风 / 场风 / 连风的档位靠它分。
    #
    # **两个口径，别混**：`tile_kind` 要 0~3（它自己加 27），`yaku_value` 要
    # **牌 id 27~30**（它拿 `t in range(27, 34)` 去比）。早先两边共用 0~3 那个，
    # 结果役种潜力里「自风 / 场风」永远命中不了——三元牌算对了，风牌全当客风漏掉。
    seat_wind = state.seat_wind(state.me or 0)          # 0~3，给 tile_kind
    round_wind = state.round_wind()                     # 0~3，给 tile_kind
    seat_wind_id = Z_START + seat_wind                  # 27~30，给 yaku_value
    round_wind_id = Z_START + round_wind
    # `value` 那一层要牌山剩余。关着的时候 `hand_value` 立刻返回 0，不花时间。
    _wall = wall_left(state)
    # 自己已经副露出去的牌，平铺。只给役种潜力用——副露里的幺九一样挡断幺。
    _my_melds = [t for m in state.melds[state.me or 0] for t in m["tiles"]]
    #: 同一批副露的**结构**版本：三暗刻 / 四暗刻要 `kind`（碰和暗杠在平铺
    #: 的 id 里长得一样）。两个都传，各取所需。
    _my_meld_struct = list(state.melds[state.me or 0])
    #: 打牌候选的 danger 要乘「此刻听牌概率」：`fit_danger` 的样本只取
    #: `shanten == 0` 的对手，所以 `o.danger(tile)` 是**条件**危险度；
    #: 立直家按规则 1.0，未立直家按 `threat_p[副露数][该家已打牌数]`。
    #: `danger_tenpai_scale` 是 A/B 用的强度：0 = 旧口径，1 = 全乘。
    _mcfg = _meld_current()
    _tenpai_p = tuple(
        1.0 - _mcfg.danger_tenpai_scale
        * (1.0 - tenpai_probability(o, _mcfg))
        for o in opps)

    #: **2026-12-13：候选池不再按向听硬筛。** 只按 `Weights.pool_k` 取半径，
    #: 两个向听（合并 / 面子手）都进 `score_option` 罚分。原来这里先
    #: `pool = [s == best]`、再按 `best_ss` 筛一道，于是「为染手 / 全带主动
    #: 退一向听」在结构上不存在——`Weights.yaku` 再大也只能在同向听里比。
    #: `shanten_std` 为 0 时不算面子手向听（省一次 DFS，填 −1 表示没填）。
    _w = _rule_current()
    pool_k = _w.pool_k
    scored = []
    for tile in sorted(set(state.hand)):
        if tile in banned:                      # 食替：连「打完不升向听」都别算
            continue
        counts[tile] -= 1
        s = shanten(counts, need)
        #: 面子手向听，**和合并向听同一份 counts**（都是打完之后的 13 张）。
        _ss = standard_shanten(counts, need) if _w.shanten_std else -1
        counts[tile] += 1
        scored.append((s, _ss, tile))
    if not scored:
        return ()

    best = min(s for s, _, _ in scored)
    pool = [(s, _ss, t) for s, _ss, t in scored if s <= best + pool_k]
    #: 「安全牌」掩码一次算好（只依赖对手视角和规则，不依赖手牌），候选里
    #: 只做一次 34 格的点积。`keep` 为空时不建——那是最常见的路径。
    _mask = (_keep_mask(opps, keep.safety_keep)
             if keep is not None and getattr(keep, "safety_keep", ()) else None)
    out = []
    for s, _ss, tile in pool:
        n_in_hand = state.hand.count(tile)      # 这个种类在手上有几张
        has_red = tile in hand_reds            # 这个种类在**手里**有没有赤
        # 普通宝：按指示牌**逐张**数，同一张被两张指着就是双宝（不能用去重的 `dora`）
        n_dora = sum(1 for m in marker_ids if m == tile)

        # `kind_n` 要看**打之前**的 14 张（对子、刻子都要算进去），
        # 所以得在 `-= 1` 之前。和 `pick_discard` 那条路同一个口径。
        kn = kind_n(tile, counts)

        counts[tile] -= 1
        #: `chiitoi_damp=True`：七对子那条路线独有进张按实际剩余张数折价
        #: （`rule.chiitoi_decay`，参数在 `PotentialConfig.chiitoi_eff_half`）。
        #: 2026-12-12 之前是并集口径直接计数，七对子那一块被高估。
        eff = effective_tiles(counts, need, seen, base=s, chiitoi_damp=True)
        val = value.hand_value(state, counts, need, _wall)
        #: 打完这张之后这手牌的和率（`winrate.prob`）。**和 `eff` 同一个时刻算**：
        #: 都是「打完之后的 13 张」。开关关着时给 0——`score_option` 那一项
        #: 就不生效，打分逐位回到旧口径。
        wp = 0.0
        _wcfg = winrate.current()
        if _wcfg.enabled and _wcfg.discard:
            wp = winrate.prob(s, eff, getattr(state, "turn", 0), cfg=_wcfg)
        # 形态和役种都看「打完这张之后」那 13 张，和 `eff` / `value` 同一个口径。
        #: `chiitoi_shape` 是七对子那条路线在形态层的价格（默认 0 = 只有面子手）。
        #: 它和 `PotentialConfig.chiitoi` 必须联合标定，见 `struct.structure_score`。
        _pot = _potential_current()
        _struct_kw = dict(
            ryanmen=_pot.struct_ryanmen, pair=_pot.struct_pair,
            kanchan=_pot.struct_kanchan, penchan=_pot.struct_penchan,
            sixth_scale=_pot.struct_sixth_scale,
            meld_equiv=meld_equiv_for(_w.struct, _w.menzu),
            no_pair_penalty=_pot.struct_no_pair_penalty,
            few_groups_penalty=_pot.struct_few_groups_penalty,
        )
        #: **`shape` / `menzu` 都在 `counts[tile] += 1` 之前算**（打完的 13 张，
        #: 2026-12-12，0.9.203 第 16 条）；2026-12-17 起两者来自同一套统一价值
        #: 贪心 `structure_terms`：面子按 `Weights.menzu / Weights.struct` 的等价
        #: 原始分与搭子一起排序，最多 6 组、第 6 名 ×0.8。`_w` 是本决策点当时的
        #: `rule.current()`（`feat` / `rule` 两条路用同一份权重）。
        shp, _menzu = structure_terms(
            counts, need, chiitoi_pair=_pot.chiitoi_shape, **_struct_kw)
        # 断幺 / 役牌 / 混一色三项都要，役牌还得分场风自风，所以得把风位和
        # 副露组数一起传进去——只给平铺的牌列表分不出「还剩几个面子要做」。
        #:
        #: **0.9.129：一次 `yaku_parts` 同时拿总分与 24 个分项。** `yaku_value` 是
        #: `yaku_total(yaku_parts) × scale`，这里同样用 `yaku_total`（值相同、不增加
        #: 调用次数；`scale` 那一步照抄 `yaku_value` 的实现）。2026-12-16 起
        #: `yaku_total` 是国士 / 七对子 / 一般型之和三路线取高（互斥）。分项给条件
        #: logit 拆项标定用，作为旁路字段 `yaku_split` 带出去；`score_option` 只读 `yaku` 总和。
        #: 混全带 / 纯全带新算法只看**开局第一张表宝**；赤五只看手牌区（打掉这张之后）。
        _chanta_dora = (dora_from(state.dora_markers[0])
                        if state.dora_markers else None)
        _red_after = (hand_reds - {tile}
                      if tile in hand_reds and n_in_hand <= 1 else hand_reds)
        _yp = yaku_parts(counts, _my_melds,
                         n_melds=len(state.melds[state.me or 0]),
                         seat_wind=seat_wind_id, round_wind=round_wind_id,
                         melds=_my_meld_struct,
                         dora=dora_types(state.dora_markers),
                         turn=getattr(state, "turn", 0),
                         chanta_dora=_chanta_dora,
                         hand_red_kinds=_red_after)
        _total = yaku_total(_yp)
        #: 2026-12-16 用户口径：路线分走面子手（一般型之和 > 七对子）时，
        #: 超出 2 的对子从形态分里扣 `excess_pair_penalty`（`struct.excess_pairs`
        #: 吃面子手最优拆法剩下的 pair 组：顺子+搭子、成型一杯口都不算对子）。
        #: 相等或七对子更高不罚；系数默认 0 = 逐位不变。
        if _pot.excess_pair_penalty and standard_beats_chiitoi(_yp):
            shp, _menzu = structure_terms(
                counts, need, chiitoi_pair=_pot.chiitoi_shape,
                excess_pair_penalty=_pot.excess_pair_penalty, **_struct_kw)
        _pscale = _pot.scale
        yak = _total if _pscale == 1.0 else _total * _pscale
        yak_split = tuple(_yp[k] for k in YAKU_KEYS)
        #: 留退路：此刻 `counts` 正是**打完这张之后的 13 张**，数一下里面有几张
        #: 安全牌，再按 `keep_quota(打完后的向听)` 封顶。`keep` 为空时恒 0。
        keep_safe = 0
        if _mask is not None:
            quota = keep.keep_quota(s)
            if quota > 0:
                keep_safe = min(sum(1 for t in range(34)
                                    if _mask[t] and counts[t] > 0), quota)
        counts[tile] += 1

        common = dict(
            tile=tile,
            shanten=s,
            #: 面子手向听，`Weights.shanten_std > 0` 时进 `score_option`；−1 = 没填。
            shanten_std=_ss,
            effective=eff,
            value=val,
            win_p=wp,
            shape=shp,
            #: 成型面子数，和 `shape` 同一个「打完之后的 13 张」口径（`_menzu`
            #: 在 `counts[tile] += 1` 之前就算好，见上面那段说明）。
            menzu=_menzu,
            yaku=yak,
            yaku_split=yak_split,
            n_dora=n_dora,
            tile_kind=tile_kind(tile, seat_wind, round_wind),
            kind_n=kn,
            danger=tuple(o.danger(tile) * p for o, p in zip(opps, _tenpai_p)),
            keep_safe=keep_safe,
        )
        drawn_kind = tile == state.drawn

        if has_red and n_in_hand > 1:
            # 普通五和赤五都在手上：打哪张是两件事，各给一个候选
            out.append(DiscardOption(
                **common, is_red=False,
                is_drawn=drawn_kind and not drawn_red,
            ))
            out.append(DiscardOption(
                **common, is_red=True,
                is_drawn=drawn_kind and drawn_red,
            ))
        else:
            out.append(DiscardOption(
                **common, is_red=has_red,
                is_drawn=drawn_kind,
            ))
    return tuple(out)


def _self_view(state, counts: list[int], seen: list[int],
               drop: int | None = None,
               options: tuple[DiscardOption, ...] = ()) -> SelfView:
    me = state.me or 0
    need = state.need
    # 向听和有效牌能从候选表里直接拿就别重算——那张表是刚为了挑 drop 算出来的，
    # 重算一遍等于把最贵的那部分做两次。
    opt = None
    if drop is not None:
        opt = next((o for o in options if o.tile == drop), None)
    if opt is not None:
        sh = opt.shanten
        eff = opt.effective
    else:
        sh = shanten(counts, need)
        # 和候选表那条路同口径：七对子独有进张折价。两条路必须一致，
        # 否则 `test_feat` 里「两种方式有效牌一样」那条会漂。
        eff = effective_tiles(counts, need, seen, base=sh, chiitoi_damp=True)
    dora = dora_set(state.dora_markers)
    melds = state.melds[me]

    # 门清：副露里全是暗杠不算破门清
    closed = all(m["kind"] == "ankan" for m in melds) if melds else True

    n_dora = sum(c for t, c in enumerate(counts) if t in dora)
    for m in melds:
        n_dora += sum(1 for t in m["tiles"] if t in dora)

    # 役牌：白发中 + 自风 + 场风，手上有（或副露有）就算持有
    held = set(counts_nonzero(counts))
    for m in melds:
        if m["kind"] in ("pon", "daiminkan", "kakan") and len(set(m["tiles"])) == 1:
            held.add(m["tiles"][0])
    names = []
    for t, nm in zip(_TRIPLET, ("白", "發", "中")):
        if t in held:
            names.append(nm)
    sw, rw = _seat_wind_tile(state, me), _round_wind_tile(state)
    if sw in held:
        names.append("自风")
    if rw in held and rw != sw:
        names.append("场风")

    waits = tuple(winning_tiles(counts, need)) if sh == 0 else ()

    return SelfView(
        shanten=sh,
        effective=eff,
        waits=waits,
        is_tenpai=sh == 0,
        n_dora=n_dora,
        n_red=state.my_red,
        closed=closed,
        n_melds=len(melds),
        need=need,
        yakuhai=tuple(names),
        drop=drop,
        options=options,
    )


def counts_nonzero(counts: list[int]) -> list[int]:
    return [t for t in range(34) if counts[t]]


# ── 对手侧 ──────────────────────────────────────────────────────


def _opp_view(state, seat: int) -> OppView:
    river = tuple(state.river[seat])
    melds = state.melds[seat]
    n_dahai = getattr(state, "n_dahai", None)
    #: `MeldConfig.threat_n_discards_all`（2026-12-17 v1.1.2 旋钮）：True（默认）
    #: 数全部舍牌 `n_dahai`（含被鸣走的）；False 回到 v1.1.0 的 `len(river)`。
    n_discards_all = _meld_current().threat_n_discards_all
    genbutsu = set(river)
    #: 对这位对手**安全**的牌 = 他打过的全部（含被吃碰杠拿走的，所以用
    #: `all_discards` 而不是 `river`）+ 他立直后别人打出的（後物）。
    #: 判筋靠前者——「他打过 4m」这个事实不因为 4m 被碰走而失效。
    safe = state.all_discards[seat] | state.after_riichi[seat]
    #: 宝牌集要按**牌种**（34 制）比：`dora_set` 返回的就是那一套索引，和
    #: `river` / `m["tiles"]` 同一个口径（都是 34 制，不是 136 制）。
    dora = dora_set(state.dora_markers)
    return OppView(
        seat=seat,
        n_melds=len(melds),
        river=river,
        n_discards=(int(n_dahai[seat])
                    if n_dahai is not None and n_discards_all else len(river)),
        riichi=state.riichi[seat],
        # 别家的立直宣言牌 state 没单独记，但它在牌河里（立直宣言牌一定进牌河），
        # 所以 `genbutsu` 里已经包含了它，不用另外补。
        riichi_tile=river[-1] if river and state.riichi[seat] else None,
        genbutsu=frozenset(genbutsu),
        safe=frozenset(safe),
        suji_passed=passed_suji(safe),
        dora_in_melds=sum(1 for m in melds for t in m["tiles"] if t in dora),
        dora_in_river=sum(1 for t in river if t in dora),
        seat_wind=state.seat_wind(seat),
        round_wind=state.round_wind(),
        seen=tuple(counts_of(state.all_seen())),
        own=tuple(counts_of(state.hand)),
        n_dahai=getattr(state, "n_dahai", (0, 0, 0, 0))[state.me or 0],
        discard_hist=tuple(getattr(state, "discard_hist",
                                   [()] * 4)[seat]),
        tsumogiri_hist=tuple(getattr(state, "tsumogiri_hist",
                                     [()] * 4)[seat]),
        last_meld_n_dahai=int(getattr(state, "last_meld_n_dahai",
                                      [0] * 4)[seat]),
        is_oya=(seat == getattr(state, "oya", 0)),
    )


# ── 场况 ────────────────────────────────────────────────────────


def wall_left(state) -> int:
    """还剩几张能摸。**数事件，不推算。**

        牌山的账很朴素：开局 70 张可摸（136 − 52 配牌 − 14 王牌），
        每摸一张少一张。而 `tsumo` 事件是四家都广播的，所以
        「已摸几张」就是 `state.n_tsumo`。

    **以前是从牌河反推的，只有 86.9% 对。** 那条式子
    （`70 − 牌河 − 吃碰杠次数 ± 摸没摸牌`）每一步都要照顾一个特例：被吃碰的
    牌要从牌河移走、明杠算不算、加杠暗杠动不动牌河、四家手里谁多一张……
    每一处都可能错，而且错了不报错，只是差一两张。

    **杠不用额外扣。** 杠要抽一张岭上牌，那张来自王牌、不占这 70 张；但岭上
    摸牌在 mjai 里**也是一个 `tsumo` 事件**，所以 `n_tsumo` 已经把它算进去了，
    再扣一次就是重复。实测把杠补回来，一致率从 100% 掉到 89.2%。

    实测（`tools/check/diag_wall_formula.py`，60 场 9576 个时刻）：
    `70 − n_tsumo` 和引擎的 `len(env.wall) − 14` **100% 一致**。
    """
    return max(0, 70 - state.n_tsumo)


def _table_view(state) -> TableView:
    me = state.me or 0
    scores = tuple(state.scores)
    # 顺位口径只写一份，在 `planner.rank_of`：planner 要拿它解点差门槛，
    # 两处各算一遍迟早会分叉（同点谁在前、要不要算供托，这种细节最容易)。
    rank = _rank_of(scores, me)
    return TableView(
        bakaze=state.bakaze,
        kyoku=state.kyoku,
        honba=state.honba,
        kyotaku=state.kyotaku,
        oya=state.oya,
        me=me,
        turn=state.turn,
        scores=scores,
        my_score=scores[me],
        my_rank=rank,
        is_dealer=me == state.oya,
        # 可摸牌山 70 = 136 − 13×4 配牌 − 14 王牌。王牌（宝牌/里宝指示、岭上）
        # 是摸不到的，翻指示牌也不从这 70 里扣。**早先这里写成 83**，一路偏高
        # 13 张，把「牌山见底」算成「还剩十来张」。
        # 杠之后 `wall_left` 仍然准（岭上牌出自王牌，不进这 70）。
        tiles_left=max(0, wall_left(state)),
    )


# ── 入口 ────────────────────────────────────────────────────────


def opp_views(state) -> tuple["OppView", ...]:
    """三家的对手视角，**按相对座位：下家 → 对家 → 上家**。

    `Scope.cap_tuple()`、`KeepRule.seats`、`DiscardOption.danger` 都是相对座位的
    口径，三边要能直接 `zip` 起来逐家比。用座位号升序的话，`me=1` 时会是
    上家、对家、下家——三家对错人，而且不报错。

    单独拎出来是给 `act._try_meld` 用的：它只要危险度，跑一整遍 `extract` 太重
    （那要算候选表、有效牌、听牌张）。和 `Features.opps` 同一个函数造的，口径不分叉。
    """
    me = state.me or 0
    return tuple(_opp_view(state, (me + i) % 4) for i in (1, 2, 3))


def discard_options(state, banned=()) -> tuple[DiscardOption, ...]:
    """打牌候选表：每张「打完不升向听」的牌，连同打完之后各项的数。**公开入口。**

    和 `extract` 里造的是同一张表，只是**只算自己这一侧**——`extract` 那份还要
    装进 `Features`，给 `act._pick_discard_ex` 整条链路用；这里只挑牌，用不上。

    存在的理由是「鸣完打哪张」那条路（`act._post_meld_choice`）：它原来自己写了
    一套向听 / 打点 / 有效牌的三遍硬筛，看不见危险度、场况、形态分、留安牌。
    改成复用这张表之后，两条路是同一套候选、同一个打分函数，不会再漂。

    `banned` 是食替禁的张（`meld.forbidden_after`），**在向听筛之前排除**，
    理由见 `_discard_options`。

    `seen` 和 `opps` 由这里按 `extract` 的口径自己造，**不从调用方传**：少传
    一项就是少一个跟主实现走岔的机会，而这两项对错都不报错、只会算错。

    张数不是 3n+2 时返回空——那时候没有「打哪张」这回事。
    """
    counts = state.my_counts()
    if sum(counts) % 3 != 2:
        return ()
    return _discard_options(state, counts, counts_of(state.all_seen()),
                            opp_views(state), banned=banned)


def extract(state, *, drop: int | None = None, keep=None) -> Features:
    """从 GameState 提一份特征。

    `drop` 是「打掉哪张」；政策层已经用 `choose_dahai` 算过就传进来，
    省一次 `pick_discard`。不传就由这里自己挑，口径和执行器完全一致。
    `keep` 是带 `safety_keep` 的 `Scope`（鸭子类型，`feat` 不 import 它）——
    传了才填 `DiscardOption.keep_safe`，不传时恒 0、打分逐位不变。

    **自己侧的特征是「打完一张之后」的口径。** 摸完牌手上是 14 张，而向听算法
    假定 3n+1 张；直接拿 14 张算，得到的是「没打这张的话」的假数——实测同一个
    2 向听，14 张口径能给出 40 枚有效牌（占全牌山的三成）。所以先按执行器
    的口径去掉一张，后面的向听、有效牌、听牌张才是决策当下能用的数。
    """
    if state.me is None:
        raise ValueError("state.me 还没定，不能提特征")

    counts = state.my_counts()
    seen = counts_of(state.all_seen())
    me = state.me

    #: **按相对座位排：下家 → 对家 → 上家**，不是座位号升序。
    #: 理由见 `opp_views()` 的 docstring——三家对错人不会报错，只会算错。
    opps = opp_views(state)

    options: tuple[DiscardOption, ...] = ()
    if sum(counts) % 3 == 2:
        # 先算候选表（每张打完之后的数），再定打哪张。
        # 顺序不能反：挑 drop 要用表里的 effective。
        options = _discard_options(state, counts, seen, opps, keep=keep)
        if drop is None and options:
            drop = choose_from_options(options)
        if drop is not None:
            counts = list(counts)
            counts[drop] -= 1
    else:
        drop = None

    return Features(
        me=me,
        self=_self_view(state, counts, seen, drop, options),
        opps=opps,
        table=_table_view(state),
    )


def hand_names(tiles) -> list[str]:
    """调试用：把一串牌 id 变回牌名。"""
    return [name_of(t) for t in tiles]
