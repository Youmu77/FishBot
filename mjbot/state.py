"""GameState：把一串 mjai 事件折叠成「此刻的局面」。

设计上有两条硬要求（工程文档 3.4）：

1. **`start_kyoku` 必须能独立冷启动。** host 出错重启后会从中间某一局继续，
   bot 收到的那一批前面什么都没有。所以不能有「依赖上一局残留」的字段。
2. **必须能从牌谱任意位置重放。** 同样的前缀喂进来，状态必须一模一样。

因此所有状态都显式存在这个对象里，不藏在闭包或者全局里；
`apply()` 只做「根据事件改状态」，不返回任何决策。
"""

from __future__ import annotations

import copy

from .tiles import counts_of, is_red, to_id


_EAST = 27
_BAKAZE = {"E": 27, "S": 28, "W": 29, "N": 30}


class GameState:
    def __init__(self) -> None:
        self.me: int | None = None
        self.num_players = 4

        # 一局之内
        self.bakaze = "E"
        self.kyoku = 1
        self.honba = 0
        self.kyotaku = 0
        self.oya = 0
        self.scores: list[int] = [25000] * 4
        self.dora_markers: list[int] = []

        self.hand: list[int] = []
        self.drawn: int | None = None
        #: 刚摸的那张是不是赤五。`drawn` 只有种类，同是 `4` 的两张分不开，
        #: 而「摸切」这件事必须落到具体那一张上——不然赤五和普通五会被同时
        #: 当成摸到的牌，摸切倾向对两者一视同仁，那就等于没有倾向。
        self.drawn_red: bool = False

        #: 本局**四家**一共摸了几张（含岭上）。每局 `start_kyoku` 清零。
        #:
        #: 这不是给自己的手牌用的——是为了算牌山还剩多少。`tsumo` 事件是
        #: 广播的，四家谁摸都看得见，所以**数事件比从牌河反推准**：牌河要扣掉
        #: 被吃碰走的牌、要分辨杠的岭上牌从哪儿来，每一处都能错，而事件数不会。
        #:
        #: 实测（`tools/check/diag_wall_formula.py`，60 场 9576 个时刻）：
        #: `70 − n_tsumo` 和引擎的 `len(wall) − 14` **100% 一致**；从牌河反推
        #: 只有 86.9%。岭上摸牌也算一个 `tsumo`，所以杠不用另外扣——杠拿走
        #: 一张岭上牌，同时多一个 `tsumo` 事件，两边自然抵平。
        self.n_tsumo: int = 0

        #: 每家**已打出的张数**（含被吃碰杠拿走的）——「打了几张牌」的计数。
        #: `river` 会被鸣牌拿走少牌，不能用它当计数。2026-12-16 起给危险度的
        #: z = n_suji_passed + TURN_WEIGHT × 巡目 当巡目用；扫描口径同 `n_disc[a]`。
        #: 每局 `start_kyoku` 清零；`_on_dahai` 里 +1。
        self.n_dahai: list[int] = [0] * 4

        #: 各家的**全部舍牌**（按时间顺序，含被鸣走的）与逐张是否摸切。
        #: threat 的公开特征（近 3 巡摸切数、中张/字牌数）要用完整顺序；
        #: `river` 被鸣走会缺牌，`all_discards` 是集合没有顺序，所以单独记。
        #: 2026-12-17 起；`start_kyoku` 清零，`_on_dahai` 追加。
        self.discard_hist: list[list[int]] = [[] for _ in range(4)]
        self.tsumogiri_hist: list[list[bool]] = [[] for _ in range(4)]
        #: 各家最近一次副露时的 `n_dahai`；threat 的「鸣牌后经过几巡」特征用。
        self.last_meld_n_dahai: list[int] = [0] * 4

        #: 这一局谁已经交过立直棒了。`reach` 被桥改写成 `reach_accepted` 之后，
        #: 引擎还会再发一条真的，靠这排标志挡住重复记账。每局重置。
        self._reach_paid: list[bool] = [False] * 4

        #: 自己手上（含副露）有几张赤五。
        #: 种类 id 里赤五和普通五是同一个数（见 tiles.py 的说明），所以这张数
        #: 只能在事件进来时按原始牌名数一遍，之后加减维护——不能事后从 hand 反推。
        self.my_red = 0

        #: **哪几个种类里有赤五。** `my_red` 只记总数，回答不了「打 5m 时打的是不是赤」。
        #: 同是 `4` 的两张牌，一张赤一张不赤，候选层面得能分开——这个集合就是那份依据。
        #:
        #: 语义是「手里 + 副露区」，和 `my_red` 一致。每种赤只有一张，所以
        #: 有就是有（1 张），不需要计数。
        self.red_kinds: set[int] = set()

        #: **手牌里**（不含副露区）哪几个种类含赤五。比 `red_kinds` 窄一层。
        #:
        #: 存在的理由是**发出去的牌名要标赤**：暗杠四张五必含赤，加杠手里那张
        #: 是不是赤，碰的两张 / 大明杠的三张里有没有赤——这些都要落到「这张牌
        #: 在手牌里还是赤的」上，而 `red_kinds` 把副露区也算进来了，答不了。
        #:
        #: 语义是「手里」，所以吃碰杠把牌从手牌挪进副露区时要记得删掉。
        self.hand_red_kinds: set[int] = set()

        #: 最近一张**别人**打出来的牌是不是赤。
        #:
        #: 吃碰大明杠的 `pai` 就是它——那张牌从别人手里来，不在 `hand_red_kinds`
        #: 里，又必须标赤（`5mr` 和 `5m` 在 136 格式里是两张不同的牌）。
        #: 记「最近一张」够用：鸣牌决策只发生在某家打牌之后，中间不会插进别的牌。
        self.last_dahai_red: bool = False

        #: 里宝牌指示牌。只在别人的 `hora` 事件里出现，也就是说**和牌之后**
        #: 才拿得到；自己报和的那一刻算不出里宝，只能等 host 给。
        self.ura_markers: list[int] = []

        self.river: list[list[int]] = [[] for _ in range(4)]
        #: 每家打出去过的牌，**只增不减**（被吃碰杠拿走的也留着）。
        #:
        #: 判「筋」靠的是「这个数字他打过」，而不是「它现在还躺在牌河里」。
        #: `river` 会因为鸣牌少牌，用它判筋会漏——早先 `genbutsu` 就是直接取
        #: `set(river)`，被碰走的那张等于从没打过。
        self.all_discards: list[set[int]] = [set() for _ in range(4)]
        #: 第 s 家立直**之后**，别人打出的牌。对第 s 家这就是「後物」，
        #: 和现物一样安全——他没能荣和，说明这张不在他的听牌里。
        #: 立直者自己打的不算（那本来就在他自己的牌河里）。
        self.after_riichi: list[set[int]] = [set() for _ in range(4)]
        #: 自己打出去过的牌，**只增不减**。被吃碰杠拿走的那张也要留着，
        #: 否则会被判成「没打过」，于是去荣一张已经振听的牌。
        self.discarded_ever: set[int] = set()

        #: 每家已经副露的组。每组是
        #:     {"tiles": [种类 id...], "open": bool, "kind": "chi"/"pon"/"daiminkan"/"ankan"/"kakan"}
        #: open 是「明暗」，不是「是不是碰」——暗杠的 tiles 也是四张同种，
        #: 但符数按暗杠算（16/32 而不是 8/16），所以必须分开存。
        self.melds: list[list[dict]] = [[] for _ in range(4)]
        self.riichi: list[bool] = [False] * 4
        self.riichi_pending = False
        #: 各家「一发」是否仍有效（2026-12-16 完整窗口，用户口径）：该家的
        #: 立直宣言牌打出时置 True；**该家下一次摸牌**或**任何吃碰杠**发生时
        #: 清 False。「破一发」加分吃这个，不再只认宣言牌那一张。
        self.ippatsu_live: list[bool] = [False] * 4
        #: 刚打出的那张**是不是某家的立直宣言牌**（`reach` 之后该家的第一张打牌）。
        #:
        #: 仍保留它给探针 / 旧测试用（「这一张是不是他的宣言牌」）。一发窗口
        #: 本身改由 `ippatsu_live` 记：`_reach_declared` 是「收到 reach 还没见到
        #: 那张打牌」的中间态，下一次任意打牌就把 `riichi_decl_actor` 清掉。
        self.riichi_decl_actor: int | None = None
        self._reach_declared: int | None = None
        # 立直宣言时就要定下打哪张。立直是唯一一个要回两次的决策点：
        # 先回 reach，等 host 广播 reach_accepted，再把这张打出去。
        # 中间跨了一批，所以必须存在状态里，不能等第二次再算——那时候
        # 局面已经变了，重算出的牌可能不听牌，那就成了 chombo。
        self.riichi_tile: int | None = None
        #: 立直宣言牌是不是赤五。种类 id 分不出赤和普通，宣言那一刻定下的
        #: 是哪一张得单独记——`reach_accepted` 之后要原样打出去。
        self.riichi_tile_red: bool = False
        #: 立直时听的牌。**立直之后暗杠要求「不改变听牌」**，判这一条得有对照。
        #: 由 act 层在打完宣言牌那一刻填好——state 不 import 和了型那一套。
        self.riichi_waits: set[int] | None = None

        self.turn = 0  # 自己摸牌的次数，别人的不算

        #: **露过面的赤五 id**（4 / 13 / 22），只认 `pai` 字段——摸到、打出、被鸣那张。
        #:
        #: `all_seen()` 里赤已经被 `to_id` 折成普通五了，所以「这张五的赤还在不在」
        #: 从那里看不出来。`riichi.remaining_tiles` 要用它区分「五·赤未见」和普通五
        #: （2026-12-09 22:3x，见 `riichi.RED_FIVE_HIDDEN`）。
        #:
        #: **起手手牌不算露面**（`tehais` 不产生 `pai` 事件），起手的赤由
        #: `hand_red_kinds` 那一边负责。这个口径和标定脚本 `fit_winrate_kind.py`
        #: 的 `red_seen` 完全一致，两边不能各自定义。
        self.red_seen: set[int] = set()

        # 振听（工程文档 4.4）。三个字段配合，语义互不相同：
        #
        #   通常振听   不设字段——听牌集合里有自己打过的牌，现算（act._furiten）
        #   同巡振听   `furiten_turn`：放过一张和牌张，锁到自己下次打牌
        #   立直见逃   `furiten_riichi`：立直中放过一张，整局锁
        self.furiten_riichi = False
        self.furiten_turn = False

        #: **这一巡**里其他家打出来的牌（种类 id，按打的顺序）。
        #:
        #: 为什么要单独存一份：`furiten_turn` 只在 `mark_passed()` 里置位，而
        #: `mark_passed()` 只有「bot 被叫去决策」时才有机会调。真引擎只在**它
        #: 认为有合法动作**时才叫 bot——无役的形听点它根本不问，于是「别人打了
        #: 我的和牌张、我没和」这件事 bot 从来不知道。2026-12-08 的 seed 12864：
        #: 上家先打 9s（形式听牌，但 9 是幺九、断幺九不成立 → 无役），引擎不给
        #: 任何动作；同巡下家再打 6s（这面有断幺九），bot 不知道 9s 已被放过，
        #: 报了荣和，引擎判非法。
        #:
        #: **这里只记事实，不判和牌型。** `act._furiten` 拿当前听牌张和它求交，
        #: 命中就是同巡振听；自己打一张牌之后清空——那正是同巡振听解除的条件。
        self.same_turn: list[int] = []

        #: 鸣牌时**一并定下**的「打完哪张」。
        #:
        #: `_try_meld` 判「值不值得鸣」的时候就已经把打牌算好了（要按打完之后的
        #: 手牌才能算准向听和有效牌），`_on_my_meld` 直接执行这一张。两处各挑一次
        #: 的话，估的是最优那张、打的是另一次按不同判据挑出来的，估算就不成立了。
        self.pending_discard: int | None = None

        self.kyoku_over = False
        self.game_over = False

        #: 上一局打完时自己算出来的四家点数。下一局 `start_kyoku.scores` 要能对上。
        self.prev_end_scores: list[int] | None = None
        #: 对账失败记录：(局号, 自己算的, host 给的)
        self.audit_errors: list[tuple[str, list[int], list[int]]] = []

    # ------------------------------------------------------------ 查询

    @property
    def need(self) -> int:
        """还差几个面子。门清 4，副露 k 组就是 4-k。"""
        return 4 - len(self.melds[self.me or 0])

    def n_open_melds(self, seat: int | None = None) -> int:
        """明副露组数：吃 / 碰 / 明杠 / 加杠，**不含暗杠**。按次数取格用这个。

        `melds` 里暗杠也占一格——`need = 4 - len(melds)` 数的是「摆了几组面子」，
        暗杠算一组。但按次数取格的判据（`route_cost_by_count` /
        `meld_threshold_by_count`）标定的是「鸣牌前已有几副露」，暗杠不破门清、
        也不算副露（正本口径 `MELD_OPEN`），所以不能拿 `len(melds)` 当 n。
        加杠是把已有的碰升级，`_on_kakan` 不增组，仍算一组明副露。
        """
        if seat is None:
            seat = self.me or 0
        return sum(1 for m in self.melds[seat] if m.get("kind") != "ankan")

    def seat_wind(self, p: int) -> int:
        """某家的自风。庄家是东，按座次往下排。"""
        return _EAST + (p - self.oya) % 4

    def round_wind(self) -> int:
        """场风。"""
        return _BAKAZE.get(self.bakaze, _EAST)

    def my_counts(self) -> list[int]:
        return counts_of(self.hand)

    def copy_with(self, **fields) -> "GameState":
        """复制一份、替换指定字段。**给「假设已经鸣了」的局面用。**

        鸣牌判据要在两份局面之间来回：真的那份（还没鸣）和假的那份（假设鸣了、
        手里 11 张、副露多一组）。假那份必须和真那份**同一套方法**——`need` /
        `my_counts` / `all_seen` / `seat_wind` 都是从字段现算的 property 或普通
        方法，拼 `SimpleNamespace` 会缺十几个字段，而缺一个就静默算错
        （`dora_markers` 少一个，宝牌就少算一番）。

        **浅拷贝，只深一层 `hand` 和 `melds`。** 其余字段（`scores` / `river` /
        `all_discards` / `dora_markers` / `turn` / `n_tsumo`）在鸣牌判定里只读，
        共享安全；`melds` 必须深一层——调用方要往里 `append` 一组副露，共享
        内层 list 会把那组写回真 state。
        """
        new = copy.copy(self)
        new.hand = list(self.hand)
        new.melds = [list(group) for group in self.melds]
        for key, value in fields.items():
            setattr(new, key, value)
        return new

    def all_seen(self) -> list[int]:
        """全场可见的牌（所有人牌河 + 副露 + 宝牌指示牌）。自己手牌不算。"""
        seen = list(self.dora_markers)
        for p in range(4):
            seen.extend(self.river[p])
            for m in self.melds[p]:
                seen.extend(m["tiles"])
        return seen

    # ------------------------------------------------------------ 事件

    def apply(self, ev: dict) -> None:
        handler = getattr(self, "_on_" + ev["type"], None)
        if handler is not None:
            handler(ev)

    def _on_start_game(self, ev: dict) -> None:
        self.me = ev.get("id", self.me)
        self.num_players = ev.get("num_players", 4)
        self.red_seen = set()

    def _on_start_kyoku(self, ev: dict) -> None:
        # 整局重置——这里不许读任何旧值（除了对账要用的 prev_end_scores）
        self.bakaze = ev["bakaze"]
        self.kyoku = ev["kyoku"]
        self.honba = ev.get("honba", 0)
        self.kyotaku = ev.get("kyotaku", 0)
        self.oya = ev["oya"]
        if "scores" in ev:
            given = list(ev["scores"])
            # 对账：上一局我自己算出来的数，和 host 这一局给的对不上，就记下来。
            # 这是工程文档 5.7 那条——最便宜的自检，不装白不装。
            if self.prev_end_scores is not None and given != self.prev_end_scores:
                # `given` 存进去时必须是拷贝：下面 `self.scores = given` 之后，
                # 立直扣分是**原地**改这个列表，不拷贝的话这条证据会被自己的动作
                # 改写——日志里就会出现「两边点数一模一样却报不一致」。
                self.audit_errors.append(
                    (f"{self.bakaze}{self.kyoku}局",
                     list(self.prev_end_scores), list(given)))
            self.scores = given
        self.dora_markers = [to_id(ev["dora_marker"])]

        me = self.me or 0
        raw = ev["tehais"][me]
        self.hand = [to_id(x) for x in raw if x != "?"]
        self.my_red = sum(1 for x in raw if is_red(x))
        self.red_kinds = {to_id(x) for x in raw if is_red(x)}
        self.hand_red_kinds = set(self.red_kinds)
        self.last_dahai_red = False
        self.ura_markers = []
        self.drawn = None
        self.n_tsumo = 0
        self._reach_paid = [False] * 4
        self.river = [[] for _ in range(4)]
        self.all_discards = [set() for _ in range(4)]
        self.after_riichi = [set() for _ in range(4)]
        self.discard_hist = [[] for _ in range(4)]
        self.tsumogiri_hist = [[] for _ in range(4)]
        self.last_meld_n_dahai = [0] * 4
        self.discarded_ever = set()
        self.melds = [[] for _ in range(4)]
        self.riichi = [False] * 4
        self.riichi_pending = False
        self.ippatsu_live = [False] * 4
        self.riichi_decl_actor = None
        self._reach_declared = None
        self.riichi_tile = None
        self.riichi_tile_red = False
        self.riichi_waits = None
        self.turn = 0
        self.red_seen = set()
        self.n_dahai = [0] * 4
        self.furiten_riichi = False
        self.furiten_turn = False
        self.same_turn = []
        self.pending_discard = None
        self.kyoku_over = False

    def _on_tsumo(self, ev: dict) -> None:
        #: 一发窗口到该立直家的**下一次摸牌**为止（2026-12-16）：别家摸牌不清。
        who = ev["actor"]
        if self.ippatsu_live[who]:
            self.ippatsu_live[who] = False
        #: 四家都数——牌山少几张跟谁摸的无关。
        self.n_tsumo += 1
        raw = ev["pai"]
        tile = to_id(raw)
        if ev["actor"] == self.me and tile is not None:
            self.hand.append(tile)
            self.drawn = tile
            self.drawn_red = is_red(raw)
            self.turn += 1
            if is_red(raw):
                self.my_red += 1
                self.red_kinds.add(tile)
                self.hand_red_kinds.add(tile)
                #: 赤只要露过面（摸到也算）就不在「未知」那一堆里了——`red_seen`。
                self.red_seen.add(tile)

    def mark_passed(self) -> None:
        """放过了一张**形式上能和的牌**。

        判据是形式和牌型，不是「有役却不和」。听 1p/4p 的手牌，1p 破断幺九
        无役、报不出来，可它仍然是和牌张；别人打出来没和，就算放过。这一条
        和「能不能报」是两件事，混在一起就会把无役的放过漏掉——而漏掉之后
        同巡里的另一张（4p）会被误判成可以荣和。

        同巡这一条锁到下次自己打牌（`_on_dahai` 里清）；立直中放过是永久的，
        `furiten_riichi` 到本局结束都不清。

        **为什么放在 state 而不是 act**：这是局面事实的记录，不是决策。
        act 只负责判断「这一张要不要报」。
        """
        self.furiten_turn = True
        if self.riichi[self.me or 0]:
            self.furiten_riichi = True

    def _on_dahai(self, ev: dict) -> None:
        tile = to_id(ev["pai"])
        if tile is None:
            return
        #: 吃碰大明杠要拿这张牌，`pai` 得照它的赤写。
        self.last_dahai_red = is_red(ev["pai"])
        if self.last_dahai_red:
            #: 打出的赤也算「露过面」——见 `red_seen`。
            self.red_seen.add(tile)
        actor = ev["actor"]
        self.n_dahai[actor] += 1
        #: threat 公开特征：完整舍牌顺序 + 逐张摸切标记。
        self.discard_hist[actor].append(tile)
        self.tsumogiri_hist[actor].append(bool(ev.get("tsumogiri", False)))
        #: 立直宣言牌：`reach` 之后该家的第一张打牌。**先清再判**——它只对紧接
        #: 着的那一张有意义，别的家打牌也不该让它留着。
        self.riichi_decl_actor = None
        if self._reach_declared == actor:
            self.riichi_decl_actor = actor
            self._reach_declared = None
            #: 立直宣言牌落下即进入一发窗口（完整窗口，不止这一张）。
            self.ippatsu_live[actor] = True
        self.river[actor].append(tile)
        # 打过的牌**按座位**另记一份，被吃碰杠拿走也不删。
        #
        # `river` 会因鸣牌少牌，但「他打过 4m」这个事实不会因此失效——判筋靠的
        # 正是「这个数字他打过」，不是「它现在还躺在牌河里」。
        self.all_discards[actor].add(tile)
        # 立直后**别人**打出的牌：对这位立直者就是「後物」，和现物一样安全。
        # 立直者自己打的牌不算（那本来就在他自己的牌河里）。
        for s in range(4):
            if s != actor and self.riichi[s]:
                self.after_riichi[s].add(tile)
        if ev["actor"] != self.me:
            #: 别人打出来的牌记进「这一巡」。自己打牌时清空（见下面那行）——
            #: 同巡振听就是「在自己下一次出牌之前，这张被放过了」。
            #:
            #: 被吃碰杠拿走的那张也留着：见逃的事实不因为它离开牌河就失效。
            self.same_turn.append(tile)
        if ev["actor"] == self.me:
            # 自己打的牌要从手牌里拿掉。
            # 早先漏了这一行，手牌只涨不减：摸几张就多几张，几轮之后会打出
            # 一张根本不在手上的牌（假 host 第一个跑通就抓到了这个）。
            if tile in self.hand:
                self.hand.remove(tile)
            if is_red(ev["pai"]):
                self.my_red -= 1
                self.red_kinds.discard(tile)
                self.hand_red_kinds.discard(tile)
            self.discarded_ever.add(tile)
            self.drawn = None
            self.drawn_red = False
            self.furiten_turn = False  # 自己打牌解除同巡振听
            self.same_turn = []        # 同巡窗口关闭：自己出牌了
            self.riichi_pending = False
            self.riichi_tile = None
            self.riichi_tile_red = False

    def _take_from_river(self, target: int, tile: int) -> None:
        """被吃碰杠拿走的那张从牌河移走，但 discarded_ever 不动。"""
        try:
            self.river[target].remove(tile)
        except ValueError:
            pass

    def _on_chi(self, ev: dict) -> None:
        self._take_meld(ev, "chi")

    def _on_pon(self, ev: dict) -> None:
        self._take_meld(ev, "pon")

    def _on_daiminkan(self, ev: dict) -> None:
        self._take_meld(ev, "daiminkan")

    def _take_meld(self, ev: dict, kind: str) -> None:
        """吃 / 碰 / 大明杠：从别人牌河拿一张，剩下的从手里出。

        赤五这条要分清**挪动**和**进出**：

            自己拿出去的那几张   从手牌挪进副露，还在自己这儿，总数不变
            别人打出来的那张     从外面进来的，是赤就 +1

        早先这里把两件事写成了同一件——`consumed` 里凡是赤五都 `+1`。
        于是碰掉自己手上的赤五时，同一张被数了两遍（摸进来时一次、碰出去时
        又一次），赤宝多算一张，多一番。2026-12-05 拿 riichienv 的 136 观测
        对账才抓到：`pon consumed=['5sr','5s']` 之后它说 1 张，我这边说 2 张。

        加杠和暗杠不走这条：那两种用的都是自己手里的牌，纯挪动，my_red 不动。
        """
        actor = ev["actor"]
        #: 任何吃 / 碰 / 大明杠都破掉所有家的一发（2026-12-16）。
        self.ippatsu_live = [False] * 4
        self.last_meld_n_dahai[actor] = self.n_dahai[actor]
        tile = to_id(ev["pai"])
        self._take_from_river(ev["target"], tile)
        consumed = [to_id(x) for x in ev["consumed"]]
        #: 这一组里有几张赤。**加杠的 `consumed`（碰的那三张）要照实标出来**，
        #: 否则发出去的 `kakan` 会把碰里那张赤写成普通五。别人打出来的那张
        #: 只能是「别人那张」，`consumed` 是从手牌出的。
        n_red = (1 if is_red(ev["pai"]) else 0) + sum(
            1 for x in ev["consumed"] if is_red(x))
        self.melds[actor].append({"tiles": [tile] + consumed,
                                  "open": True, "kind": kind,
                                  "n_red": n_red})
        if actor == self.me:
            if tile is not None and is_red(ev["pai"]):
                self.my_red += 1
                self.red_kinds.add(tile)
            for x in ev["consumed"]:
                #: 赤从**手牌**挪进副露区：`my_red` / `red_kinds` 都不动（还在
                #: 自己这儿），但 `hand_red_kinds` 是「手里」，要减掉。
                if is_red(x):
                    self.hand_red_kinds.discard(to_id(x))
                self.hand.remove(to_id(x))
            # 鸣完之后手里没有「刚摸进来的那张」了——**这条以前漏了**，
            # `drawn` 会一直留着上一巡的牌：摸切判断（`drawn_red`）因此把
            # 上一巡摸的赤五当成这一手刚摸的，`drawn` 也会一直指着一张早已
            # 打掉的牌。
            self.drawn = None
            self.drawn_red = False
            self._trim_hand_red()

    def _on_ankan(self, ev: dict) -> None:
        #: 暗杠同样破一发（2026-12-16）。
        self.ippatsu_live = [False] * 4
        self.last_meld_n_dahai[ev["actor"]] = self.n_dahai[ev["actor"]]
        tiles = [to_id(x) for x in ev["consumed"]]
        n_red = sum(1 for x in ev["consumed"] if is_red(x))
        self.melds[ev["actor"]].append({"tiles": tiles, "open": False,
                                        "kind": "ankan", "n_red": n_red})
        if ev["actor"] == self.me:
            for x in ev["consumed"]:
                if is_red(x):
                    self.hand_red_kinds.discard(to_id(x))
                self.hand.remove(to_id(x))
            self._trim_hand_red()

    def _on_kakan(self, ev: dict) -> None:
        """加杠是把**已有的碰**变成杠，不是多出一组。

        早先这里写成直接 append，一副手牌会凭空多出一组副露，need 跟着算错。

        `pai` 是**手里那一张**——它是不是赤，`hand_red_kinds` 说得清（碰的那
        三张早就不在「手里」这个集合里了，所以不会混）。这是两个集合分开维护
        换来的直接好处。
        """
        actor = ev["actor"]
        #: 加杠同样破一发（2026-12-16）。
        self.ippatsu_live = [False] * 4
        self.last_meld_n_dahai[actor] = self.n_dahai[actor]
        tile = to_id(ev["pai"])
        red = is_red(ev["pai"])
        for m in self.melds[actor]:
            if m["kind"] == "pon" and m["tiles"][0] == tile:
                m["kind"] = "kakan"
                m["tiles"] = m["tiles"] + [tile]
                m["n_red"] = m.get("n_red", 0) + (1 if red else 0)
                break
        else:
            consumed = [to_id(x) for x in ev.get("consumed", [])]
            self.melds[actor].append({"tiles": consumed + [tile],
                                      "open": True, "kind": "kakan",
                                      "n_red": (1 if red else 0) + sum(
                                          1 for x in ev.get("consumed", [])
                                          if is_red(x))})
        if actor == self.me:
            if red:
                self.hand_red_kinds.discard(tile)
            self.hand.remove(tile)
            self._trim_hand_red()

    def _trim_hand_red(self) -> None:
        """`hand_red_kinds` 是「**手牌里**含赤的种类」，手牌里没了就不能留着。

        正常路径靠 `is_red(x)` 精确删；这一条是兜底——**host 回显的
        `consumed` 可能不带赤**（2026-12-09 之前我们发出去的就是四个
        `5m`），那时 `is_red` 会说谎，只剩「手牌里还有没有这个种类」可查。
        """
        if self.hand_red_kinds:
            self.hand_red_kinds &= set(self.hand)

    def _on_dora(self, ev: dict) -> None:
        self.dora_markers.append(to_id(ev["dora_marker"]))

    def _on_reach(self, ev: dict) -> None:
        who = ev["actor"]
        #: 不论是不是自己都记——别人立直的那一张宣言牌，是我们判破一发的时机。
        self._reach_declared = who
        if who == self.me:
            self.riichi_pending = True

    def _on_reach_accepted(self, ev: dict) -> None:
        actor = ev["actor"]
        self.riichi[actor] = True
        # **合成的 `reach_accepted` 只设标志，不记分。**
        #
        # `run_env.BotSeat.sync` 会把引擎日志里自己那条 `reach` 改写成
        # `reach_accepted`（`act.py` 只认后者）。但那是**两个不同时刻**的事：
        # 引擎在 `reach` 那一步还没扣分，到真的 `reach_accepted` 才扣。
        # 在合成的那条上扣，我们的分数就比引擎**早一步**变动；实测分开统计
        # 「局中/局末」时，局中差 57 次，全是 `(−1000, 0, 0, 0)`。
        #
        # `_reach_paid` 顺带挡住「同一条被喂两遍」——`reach` 改写后，引擎
        # 接着还会再发一条真的 `reach_accepted`，两条都进来就多扣一次。
        if ev.get("_synthetic"):
            return
        if self._reach_paid[actor]:
            return
        self._reach_paid[actor] = True
        self.kyotaku += 1
        # 立直棒：引擎在这一步从立直者扣 1000 进供托，但 `reach_accepted`
        # 事件里**只有 `{type, actor}`，没有 `deltas`**——这份账得自己记。
        #
        # 不记的后果不是「局末差 1000」（局末 `_settle` 用的是引擎给的 deltas，
        # 那个是准的），而是**局中**分数一直虚高 `1000 × 立直次数`。而
        # `_riichi_ok` 的「≥1000 点才能立直」读的正是这个数——虚高就会发出
        # 一手引擎会拒的立直。
        #
        # 有的 host 会在事件里带 `deltas`，带了就以它为准，别重复扣。
        deltas = ev.get("deltas")
        if deltas:
            self.scores = [a + b for a, b in zip(self.scores, deltas)]
        else:
            self.scores[actor] -= 1000

    def _on_hora(self, ev: dict) -> None:
        # 里宝指示牌只在这里出现——自己报和的那一刻还看不到，得等 host 翻。
        # 所以它只用来事后重算，改不了「能不能和」这个判断。
        if "ura_dora_markers" in ev:
            self.ura_markers = [to_id(x) for x in ev["ura_dora_markers"]]
        self._settle(ev.get("deltas"))

    def _on_ryukyoku(self, ev: dict) -> None:
        self._settle(ev.get("deltas"))

    def _on_end_kyoku(self, ev: dict) -> None:
        self.kyoku_over = True
        # 把这一局结束时自己算出来的点数记下来，下一局 start_kyoku 拿来对账
        self.prev_end_scores = list(self.scores)
        self.furiten_riichi = False
        self.furiten_turn = False
        self.same_turn = []

    def _on_end_game(self, ev: dict) -> None:
        self.game_over = True

    def _settle(self, deltas) -> None:
        self.kyoku_over = True
        if deltas:
            self.scores = [a + b for a, b in zip(self.scores, deltas)]

    # ------------------------------------------------------------ 调试

    def __repr__(self) -> str:
        from .tiles import name_of
        return (
            f"<GameState {self.bakaze}{self.kyoku}局{self.honba}本 "
            f"me={self.me} 手牌={[name_of(t) for t in sorted(self.hand)]} "
            f"副露={len(self.melds[self.me or 0])} 巡={self.turn}>"
        )
