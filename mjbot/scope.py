"""范围与滞回：巡级状态机给手级执行器划的那道圈（工程文档第 5 步）。

**这一版只搭接口，不做判断。** 默认值 `SCOPE_DEFAULT` 里 `enabled=False`，
`evaluate()` 恒返回「不设限」，所以接上之后行为和接上之前完全一样——
这是能安全接线的条件。要试新逻辑就传 `ScopeConfig(enabled=True)`。

## 状态机只干一件事：划范围

设计稿第六节那条：状态机不输出「档位」，只输出 `Scope`。档位（全攻/半押/全守）
是给人看日志用的刻度，不是给执行器的输入。执行器收到的永远是「这一手允许打
多危险的牌 / 至少几番 / 手上还得留几张安全牌」。

## 滞回的全部意思：进的门比出的门低

- **进守：一条证据就够**——他家立直、他家杠后翻新宝牌、他家三副露落地、
  剩余牌数低于阈值。这四条都是公开、不可争议、瞬间完成的事实。
- **出守：要两条**。为啥不对称：进守晚了是放铳，出守早了是白亏速度。
  代价不对等，门槛就不该对称。

出守也有**实际成本**，不只是门槛：安全牌打掉一张就没了，形拆掉一个就没了。
想回头时手上已经没有牌可以往回走。所以真出守靠的往往不是「证据凑够」，
是「已经没什么可守的」——这一层现在没建模，`exit_*` 那几个参数先摆着。
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from .rule import DiscardOption


def _threat_weights_cached(opps):
    """`meld._threat_weights` 的延迟导入包装。

    放在函数里而不是模块顶部是因为 `meld` 会 `from .feat import ...`，而
    `feat` 在类型上又依赖 `rule.DiscardOption`——顶层互相 import 会踩到半初始
    化的模块。这里只是把「同一份权重只算一次」的调用点收拢，不做缓存。
    """
    from .meld import _threat_weights

    return _threat_weights(opps)


def stress_of(opps) -> float:
    """场况危险度（0~1）。直接转发 `meld.stress_of`，见那里的锚点。"""
    from .meld import stress_of as _s

    return _s(opps)


def _on_from_env() -> bool:
    """`MJ_SCOPE=0` 就关掉，默认**开**。

    早先默认关，理由是「接上之后行为和接上之前完全一样」，方便对照。但在
    `Weights.safety` 接进打分之后这条理由不成立了：闸门让位给评分，`Scope` 的
    `danger_cap` 不再砍候选池，打开它只会多做一件事——把 `level`（攻守档位）
    算出来，给副露判据的 `defend_penalty` 和将来的留牌用。

    也就是说：`MJ_SCOPE=0` 的表现是「档位恒 0，副露判据的防守侧不工作」，
    不是「打牌行为不同」。
    """
    v = os.environ.get("MJ_SCOPE", "").strip().lower()
    return v not in ("0", "off", "false", "no")


def _keep_defend_from_env() -> int:
    """`MJ_KEEP_DEFEND=n`：守的时候至少留几张现物。`0` / 不设 = 关（默认）。

    这是 `safety_keep_defend` 的第一条默认值的来源（2026-12-09 09.46 加的）。
    留默认空是有意的：`keep_safe` 一旦非零，防守档的打分就会变，而 150 场的
    裁判是 `baseline.py`——新行为要先有一组 A/B 数据才配当默认值。

    **只认「留几张」，不认「对谁、多安全」**：那两个维度留给 `KeepRule` 手工配，
    环境变量只做「最保守的那条」——三家全算、只要现物。
    """
    try:
        return max(0, int(os.environ.get("MJ_KEEP_DEFEND", "0") or 0))
    except ValueError:
        return 0


# ── 留退路的要求 ────────────────────────────────────────────────


@dataclass(frozen=True)
class KeepRule:
    """一条「留退路」：对 `seats` 这几家，打完这张之后手上至少还剩 `tiles` 张
    危险度不超过 `danger_cap` 的牌。

    一句话读法：**对谁 · 多安全 · 留几张**。

    ## 为什么不能是一个整数

    「安全」是相对某个对手说的。同一张牌对下家是现物、对另外两家是生张。
    只写一个数字的话，「留 2 张安全牌」这句话没法执行——**对谁安全？**
    所以这里把「留几张」和「对谁」拆开，一个 `KeepRule` 就是一句能落地的话。

    ## seats 是相对座位

    - `()`：三家都算，**三家都过的才算数**——最严的一档。
    - `(0,)`：只躲下家。下家立直、别家没动静时，躲他就够。
    - `(0, 2)`：下家和上家；对家听牌了再改成 `(0, 1, 2)`。

    `0/1/2` 是相对座位（下家 / 对家 / 上家），不是绝对座次。自己换风位之后
    相对关系不变，所以规则不用跟着改。

    多家时是**同一批牌**要同时满足这几家（取这几家里最坏的那一档比），不是各家
    分别凑数。想「对下家留 2 张、另外两家各留 1 张」，就写两条规则——多条是 AND，
    两种语义都表达得出来。

    ## danger_cap 是自己的，不跟 Scope 共用

    「这一手允许打多危险」和「手上得留多安全的」是两件事，阈值不该绑死：

    - 立直那家：要真现物，`danger_cap=0.0`
    - 没动静的那两家：筋就够了，`danger_cap≈0.35`

    **量纲是「中张无筋 = 1.0」**（见 `rule.DANGER_KIND`），不再是 0/1/2 三档编号。
    常用位置：

       0.00   只有现物和後物
       0.35   加上筋（中张筋的上限），也捎带字牌无筋
       0.40   再加上幺九无筋
       1.00   不限

    早先这里是「0 现物 / 1 筋 / 2 都没有」的档位编号，`1.0` 表示「许筋」。
    改成连续值以后 `1.0` 已经是**上限**，等于不限——旧的 `1.0` 要写成 `0.35`。

    所以 `KeepRule.danger_cap` 默认 `0.0`（现物），各条规则自己定。它跟
    `Scope.danger_cap`（当下一手的闸门）互不影响——留下来的牌是**资产**，
    不必是现在就能打出去的牌。

    边界情况值得留意：`KeepRule.danger_cap` 比 `Scope.danger_cap` 还宽的时候，
    留下的牌在下一手仍然过不了闸门。这只有在闸门会放宽时才有意义，否则等于白留。

    ## tiles 是「希望留几张」，不是硬底线

    留安全牌是要花浮牌的：每留一张不参与牌型的牌，就少一张推进。而手上能拿出
    几张浮牌，由**向听数**决定——听牌时一张都不能拆，二向听就富余出两张。
    所以实际能留的总数，默认封顶在 `f.self.shanten`（见 `Scope.keep_cap_by_shanten`）：

        tiles 写 3，向听 1  -> 只留 1 张。留 3 张要拆两个搭子，那不是防守，是自杀
        tiles 写 3，向听 3  -> 留 3 张。手牌本来就散，浮牌够用

    这条不用调参，是从牌理推出来的：**手牌越散越有余裕留退路，越接近听牌越不能
    为了防守破坏牌型。** 硬下界会在听牌时逼着拆听，所以 `tiles` 只是需求，不是承诺。

    ## 多条规则是「同时成立」

    `Scope.safety_keep` 是一个元组，里面每条都得满足——不是任选一条。
    想表达「优先躲立直那家，躲不了再退一步」这种分层，是以后加 `weight` 的事，
    现在只留位置。

    ## 一张牌同时对几家安全，比只对一家值钱

    同样是浮牌，「对三家全安全」比「只对下家安全」的防守价值高——前者一张顶三张，
    后者下家一听牌就废。所以筛选时应该**优先留多面安全的牌**，而不是按家分别凑数。
    `seats` 取最坏那一档比，就是这个意思的准入版。

    真正实现时 `DiscardOption.safe_left` 不该是一个整数，得是按覆盖面分档的计数：

        safe_left: tuple[int, int, int, int]   # 对 3 家 / 2 家 / 1 家 / 0 家安全的牌各有几张

    这样「先尽量用对三家的，不够再用对两家的」才有地方写。
    """

    #: 对哪几家都要安全。空元组 = 三家全算（最严）。
    seats: tuple[int, ...] = ()
    #: 这条规则认的「安全」到什么程度。0.0 = 现物，1.0 = 筋也算，2.0 = 什么都算（等于不要求）。
    danger_cap: float = 0.0
    #: 希望留几张。**不是硬底线**——总数会封顶在向听数上（见类文档）。
    n_tiles: int = 0


# ── 战术性破限 ──────────────────────────────────────────────────


@dataclass(frozen=True)
class KeepCapBreak:
    """战术上故意不留退路：把「保留安全牌总数 ≤ 向听数」这道天花板顶开。

    ## 为什么天花板本身也不是硬的

    `keep_quota()` 用向听数封顶，前提是**这一局还打算做牌**——浮牌的额度就那么多，
    留安牌不能伤到推进。但有两种场况下「离和牌多远」这个距离本身失去了意义：

    - **配牌弃和（摆大巴）**：开局手牌烂到没有做牌价值，这局的目标从「和牌」变成
      「不放铳、少丢分、消化掉这一局」。这时候手牌构造根本不重要，能留几张安牌就
      留几张，宁可从一向听退到三向听。
    - **场况压着打**：终盘保顺位、或者大比分落后必须避免放铳，同理。

    这两种情况下硬守 `shanten` 反而是错的。所以天花板得留个能顶开的口子。

    ## 现在只是接口

    **判断逻辑没写**：什么时候算「配牌烂到该弃和」、场况阈值定在哪，那是局级 planner
    的活（工程文档第 8 步）。在这里先定死就是拍脑袋，所以 `extra` 默认 0 ——
    等于没打开。要破限必须由调用方显式给张数，本模块不替它拿主意。

    `extra` 生效只表示「允许留得更多」，不表示「已经判定该破限」。判定那一层空着。
    """

    #: 允许超出向听数几张。0 = 不破限（默认）。
    extra: int = 0
    #: 为什么破限。**只进日志，不参与判断**——写「配牌弃和」「保顺位」之类。
    reason: str = ""

    @property
    def active(self) -> bool:
        """这一项有没有真的顶开天花板。`extra=0` 就是没开。"""
        return self.extra > 0


# ── 范围 ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Scope:
    """这一手允许打什么。**执行器只在这个圈里挑。**

    `danger_cap` 的口径和 `OppView.danger()` 一致——**按对家分别比**。一家读不透
    不影响其他两家：立直那家要真现物，没立直的筋就够。统一取最坏等于「只要有一家
    立直就按最严的卡另两家」，那是白亏速度。

    ## 为什么是浮点

    现在 `danger()` 只会给出 0 / 1 / 2 三档（现物 / 筋 / 都没），所以实际能用的
    切点只有这三个。但类型留成 float，是为了以后能往中间插值：

        0.0  现物
        0.5  两筋一现物、壁、或者「只对一家有筋」
        1.0  筋
        2.0  都没

    真插值得先把 `OppView.danger()` 改成分档更细的浮点（牌种 × 巡目 × 壁 × 筋的
    张数），那是读牌那一层的事。这里先把**闸门**做成连续的，改的时候不用动执行器。
    """

    #: 允许的危险度上限。**可以按对家分别给。**
    #:
    #: - `float`：三家统一（老行为，等价于三元组三个值相同）
    #: - `(下家, 对家, 上家)`：分别卡。比如 `(0.0, 1.0, 2.0)` = 躲下家躲到现物，
    #:   对家筋就够，上家完全不管
    #:
    #: 座位是**相对座位**（0 下家 / 1 对家 / 2 上家），不是绝对座次，换风位不用改。
    #:
    #: **闸门是唯一走 `allows()` 的字段**（`safety_keep` 走的是打分，见下）。
    danger_cap: float | tuple[float, ...] = 2.0
    #: 打完这一张之后，还要留几张安全牌。**按对手分开要求**，每条 `KeepRule` 都得满足。
    #:
    #: **为什么要有这条**：防守时不能把安全牌一次用光。假如打完这张手里就再没有
    #: 现物了，下一巡摸到什么打什么——那时只能打生张。所以「留退路」本身是个约束，
    #: 不是打完这张就完事。
    #:
    #: **形态**：空元组 = 不启用（默认）。要启用就写能落地的话，比如
    #: `(KeepRule(seats=(0,), danger_cap=0.0, n_tiles=2),)`——躲下家，打完这张对他
    #: 还得剩 2 张现物。一个裸整数表达不了「对谁、多安全」，所以这里不是 `int`。
    #:
    #: **2026-12-09 09.46 起已执行**，不在 `allows()` 里——它进的是打分：
    #: `feat._keep_mask` 按每条规则算 34 格安全掩码，`feat._discard_options`
    #: 把它折成 `DiscardOption.keep_safe`（上限是 `keep_quota(打完后的向听)`），
    #: `Weights.keep` 再按张计分。`allows()` / `unlimited` 仍然不看它：
    #: 留退路是「换一张牌打」，不是「这张牌不许打」。
    #:
    #: **实盘覆盖率很低**（20 场里 `keep_safe` 非零占 3.5%、能改变选择 1.1%，
    #: 见 `开发记录.md` 0.9.46），所以 `safety_keep_defend` 默认空。
    safety_keep: tuple[KeepRule, ...] = ()
    #: 保留的安全牌总数要不要封顶在向听数上。默认开。
    #:
    #: **为什么封顶**：留一张安全牌就等于多一张浮牌，而浮牌的额度就是向听数——
    #: 听牌时拆任何一张都是退向听。不封顶就会出现「需求 3 张、向听 1」时硬拆两个
    #: 搭子去留牌，那不是防守。**这条不是调参，是从牌理推出来的**，所以默认开。
    #:
    #: 关掉就是把 `KeepRule.n_tiles` 当硬底线用，只在「宁可退向听也要留退路」的
    #: 极端场况下才合理。
    keep_cap_by_shanten: bool = True
    #: 战术性破限：把上面那道天花板再顶开几张。默认 `None` = 不破限。
    #:
    #: **和 `keep_cap_by_shanten=False` 的区别**：那个是「彻底不让向听数管」，
    #: 这个是「照常封顶，但这一次多给几张」——配牌弃和（摆大巴）那种场况用的。
    #: 判定逻辑空着，见 `KeepCapBreak`。
    keep_cap_break: KeepCapBreak | None = None

    def __post_init__(self):
        caps = self.danger_cap
        if isinstance(caps, (tuple, list)) and len(caps) != 3:
            raise ValueError(
                f"danger_cap 给多个值时必须是三个（下家/对家/上家），"
                f"收到 {len(caps)} 个：{caps!r}")

    def cap_tuple(self) -> tuple[float, float, float]:
        """把 `danger_cap` 归一化成三家各自的阈值。标量摊成三个相同的值。"""
        c = self.danger_cap
        if isinstance(c, (tuple, list)):
            return tuple(c)
        return (c, c, c)

    @property
    def unlimited(self) -> bool:
        """是不是「什么都不限」。三个阈值都到 2.0 才算。

        只按**已经实现**的那条算。`safety_keep` 不参与——
        把它们算进来会让「有限制」变成谎话：明明设了 `safety_keep=(KeepRule((), 99),)`，
        执行器这边却照样放行危险牌，因为判断根本没写。
        """
        return all(c >= 2.0 for c in self.cap_tuple())

    def allows(self, o: DiscardOption) -> bool:
        """这张牌在不在圈里。

        `o.danger` 是三家各一档，`cap_tuple()` 也是三家各一个阈值，**逐家比**。
        任何一家过不了这张就不合格——但过不了的只是那一家，不牵连另外两家。
        取 `max` 的老写法会让「下家立直」把对家、上家的额度也一起压到 0，白亏速度。
        """
        if not o.danger:
            return True
        return all(d <= c for d, c in zip(o.danger, self.cap_tuple()))

    def keep_quota(self, shanten: int) -> int:
        """这一手允许留几张安全牌。**需求总和封顶在向听数上，天花板可被战术顶开。**

        这个数是 `safety_keep` 的**执行口径**：真做起筛选来，照这个数留，
        别把各条 `tiles` 直接加起来当底线下死手。

            keep_quota(shanten=0) -> 0   听牌，一张都不许拆
            keep_quota(shanten=2) -> 2   二向听，富余两张

        **天花板不是硬的。** 配牌弃和（摆大巴）那种局里，这局的目标已经不是和牌，
        从一向听退到三向听去留安牌是对的。所以 `keep_cap_break` 能再顶开 `extra` 张
        ——但给不给、给几张由调用方显式决定，这里不替它判断（判定逻辑还空着）。

        注意需求总和是**上界**不是精确值：两条规则要的可能是同一批牌
        （一张同时对下家和对家安全的牌，两边都算数），加起来会高估。
        高估只会让配额更早撞上向听数的天花板，不会逼着多留，所以先这么算。
        """
        want = sum(r.n_tiles for r in self.safety_keep if r.n_tiles > 0)
        if not self.keep_cap_by_shanten:
            return want
        cap = max(0, shanten)
        brk = self.keep_cap_break
        if brk is not None and brk.active:
            cap += brk.extra
        return min(want, cap)


#: 恒不设限。接线用的默认值，也是「关掉」这一层的方式。
OPEN_SCOPE = Scope()


# ── 滞回 ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ScopeConfig:
    """范围与滞回的全部可调参数。**默认开着。**

    要关：`ScopeConfig(enabled=False)` 或 `MJ_SCOPE=0`。

    **12-08 夜统一了：** 环境变量这一层早就默认开了（模块级 `SCOPE_DEFAULT`
    是开的），但 dataclass 的字段默认还是 False——于是 `ScopeConfig()`
    （`run_env` 里就这么用）会把它关掉，而 `MJ_SCOPE` 那层又管不到。
    两个默认值不一致，是这次翻的时候才发现的。
    """

    enabled: bool = True

    # ── 全攻时给的圈 ──
    #: 标量 = 三家统一；三元组 = 按 (下家, 对家, 上家) 分别给。见 `Scope.danger_cap`。
    danger_cap_attack: float | tuple[float, ...] = 2.0    # 2.0 = 不限
    # ── 守的时候给的圈 ──
    #: 对**有威胁的那几家**（立直中，或已经三副露）的阈值。默认 `0.0` = 只许现物。
    #:
    #: 谁是威胁方是**每手现算的**（见 `_defend_cap`），不用在这里填座位。
    #: 要按座位静态指定就写成三元组，那时动态逻辑让位——`(0.0, 1.0, 2.0)` 读作
    #: 「对下家只许现物、对家许筋、上家不限」。
    danger_cap_defend: float | tuple[float, ...] = 0.0
    #: 对**没威胁的那几家**的阈值。默认 `2.0` = 不限。
    #:
    #: 这条是「别让一家立直把另外两家的额度一起压掉」的落地：守的是立直那家，
    #: 对没动静的两家没必要也收死。收死会让候选池空掉，而空池子会退回全集——
    #: 实测过三家统一给 1.0，守势的决策里 **87% 池子是空的**，等于范围根本没开。
    #: `danger_cap_defend` 给元组时这条不生效（那边已经逐家给过了）。
    danger_cap_defend_other: float = 2.0
    #: 守的时候手上还要留几张安全牌（未实现）。形态是 `KeepRule` 元组，见 `KeepRule`。
    #: 空 = 不要求。想「只躲立直那家、留 2 张现物」就写
    #: `(KeepRule(seats=(0,), danger_cap=0.0, n_tiles=2),)`。
    safety_keep_defend: tuple[KeepRule, ...] = ()
    #: 守的时候，保留的安全牌总数要不要封顶在向听数上。默认开（从牌理推出来的，
    #: 不是调参——见 `Scope.keep_cap_by_shanten`）。
    keep_cap_by_shanten_defend: bool = True
    #: 战术性破限（配牌弃和 / 摆大巴那种）。默认 `None` = 不破限。
    #: **判定逻辑空着**，要真用必须外部显式给张数，见 `KeepCapBreak`。
    keep_cap_break_defend: KeepCapBreak | None = None

    # ── 档位推进速度（滞回的手感就在这两个数上）──
    #: 一条证据把档位往守推多少。**1.0 = 一条就满档**，也是默认，等于老的二值行为。
    #: 调小就是渐变：0.5 要两条到顶，0.34 要三条。
    step_in: float = 1.0
    # ── 出守 ──
    #: 一手最多往回退多少档。`1.0` = 一步退到目标；`0.25` = 要退四手。
    #:
    #: **2026-12-11 起出守不再攒证据。** 早先是 `exit_need`（凑够 2 条才允许
    #: 往回拉）+ `exit_improve_ratio`（有效牌翻倍算一条）——那套在连续威胁下
    #: 是坏的：门清家 3% 的危险度就让「进守证据」恒非空，于是永远走不到出守
    #: 分支，档位被钉死在 1.0。现在出守只有一件事：「目标档比现档低」，
    #: 每手退 `step_out`。
    #:
    #: 要「守了就守到底」（老 `exit_need=99` 的用法）就把这个设 **0**。
    step_out: float = 1.0

    # ── 进守的证据 ──
    #: **场况危险度 → 档位推进量**的倍率。
    #:
    #: 危险度是 0~1 的连续量（`meld.stress_of`：各家听牌概率的概率并集，
    #: 单家立直 0.850 / 两家立直 0.978 / 全家门清终局 0.760），乘这个倍率后
    #: 直接进 `step_in × Σweight`。默认 1.0 = 危险度 0.85 推 0.85 档。
    #:
    #: **2026-12-11 替掉了两条布尔证据**（`enter_on_riichi` + `enter_on_third_meld`，
    #: 各带一个 `*_weight`）。那套只看「立直 or 三副露」，两副露（0.45）和
    #: 晚巡门清（0.38）完全进不来——而同一时刻 `meld.safety_gain` 那边已经在用
    #: 连续权重算安牌损失了，同一个「危险」在两层是两种粒度。
    #:
    #: 想复原老行为（一条立直就推满档）：设成 `1 / 0.85 ≈ 1.176`。
    threat_weight: float = 1.0
    #: 谁算「威胁方」（收 `danger_cap_defend` 那一档）的危险度阈值。
    #:
    #: 默认 0.5：立直（0.85）、三副露（0.58~0.85）、两副露带宝牌能过线；
    #: 晚巡门清（0.38 以下）和一副露基本不过。用连续量过阈值，而不是
    #: 早先那个「立直 or 三副露」的布尔。
    threat_cap_below: float = 0.5
    enter_tiles_below: int = 0         # 剩余牌数低于此进守，0 = 不启用
    #: 四家牌河总张数（含副露）到这个数就进守，0 = 不启用。
    #:
    #: 和 `enter_tiles_below` 是一个轴的两头：那个数「牌山还剩多少」，这个数
    #: 「已经打出去多少」。同一局里两者互补（`牌河 + 牌山 ≈ 常数`），但**看的是
    #: 不同的东西**——牌山管「快没牌了」，牌河管「别人快成了」。想提前收就配这个。
    enter_river_above: int = 0
    #: 向听数低于这个就不进守——手牌已经很快，值得继续做。
    #:
    #: `0` = 关（任何向听都守，也就是老行为）。`1` = 只在**没听牌**时守
    #: （听牌了就硬做）；`2` = 两向听及以上才守。这是「进攻优先」的总闸，
    #: 比给每条证据调权重直观。
    enter_shanten_above: int = 0
    #: 牌山 / 牌河两条证据各自的权重。
    #:
    #: **威胁不再各占一个权重**（已合并进 `threat_weight × 危险度`），这两条留着：
    #: 它们不是威胁，是「余裕」——牌山将尽会率和下降，和「谁在进攻」是两件事。
    left_tiles_weight: float = 1.0
    river_weight: float = 1.0

    def __post_init__(self):
        """`safety_keep_defend` 留空时，用 `MJ_KEEP_DEFEND` 兜个底。

        字段是 `()`（默认）才填，显式传了 `KeepRule` 就不覆盖——手配的
        「对谁、多安全」优先于环境变量那条「三家、只要现物」。
        """
        if not self.safety_keep_defend:
            _n = _keep_defend_from_env()
            if _n > 0:
                object.__setattr__(
                    self, "safety_keep_defend",
                    (KeepRule(seats=(), danger_cap=0.0, n_tiles=_n),))


SCOPE_DEFAULT = ScopeConfig(enabled=_on_from_env())


def configure(enabled: bool | None = None,
              cfg: ScopeConfig | None = None) -> None:
    """运行时改配置。

    和 `meta.configure` 一个道理：模块在 import 那一刻就把环境变量读成了常量，
    而 A/B 实验是在子进程起来之后才决定「这一轮开不开」的。
    """
    global SCOPE_DEFAULT
    if cfg is not None:
        SCOPE_DEFAULT = cfg
    elif enabled is not None:
        SCOPE_DEFAULT = ScopeConfig(enabled=enabled)


def current() -> ScopeConfig:
    return SCOPE_DEFAULT


@dataclass(frozen=True)
class ScopeState:
    """状态机记着的东西。**必须跨手存在**——这就是「跨手记忆」。

    但**不能跨局**。状态挂在 `state._policy` 上，而 `state.apply(start_kyoku)`
    只重置手牌、牌河那些明面上的字段，动态属性不会被清。所以这里自己记一个
    局号，换局就整个作废——不然上一局的守势会被带到下一局，那不是滞回，是串味。
    """

    #: 档位。**连续量**：0.0 全攻 → 1.0 全守，中间是半押。
    #:
    #: 设计稿第六节那句「中间全是连续的」指的就是这个字段。它不进执行器——
    #: 执行器拿到的是由它插值出来的 `Scope`。档位是给人看日志、给参数找位置的刻度。
    level: float = 0.0
    kyoku_key: str = ""               # 局号，换局就重置
    entered_at: int = -1              # 第几巡进的守（第一次离开 0 的那一手）
    reason: str = ""


# ── 证据 ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Evidence:
    """一条「该进守」或「该出守」的证据，带强度。

    ## 为什么要带权重

    证据不等重。「他家立直」和「牌山只剩 20 张」都算公开事实，但前者是马上要放铳，
    后者只是余裕变少。一条权重 1.0、一条 0.5，档位推的速度就该不一样。

    ## 多条同时成立是累加

    他家立直 + 三副露 + 牌山将尽，比只有立直更该守，所以权重相加再推进档位
    （最后 clamp 在 1.0）。这是「进守一条就够」的连续版：一条就能推，三条推得满。

    ## 权重从哪来

    `ScopeConfig` 的 `riichi_weight` / `third_meld_weight` / `left_tiles_weight`。
    **默认全 1.0，也就是先不区分轻重**——占位值，等有数据再分。
    """

    #: 给人看的理由，会拼进 `ScopeState.reason`。
    reason: str
    #: 强度。超出 0~1 也能用，只影响推多少。
    weight: float = 1.0


def _kyoku_key(f) -> str:
    """这一局的标识。半庄里 `bakaze`+`kyoku` 唯一。"""
    return f"{f.table.bakaze}{f.table.kyoku}"


#: 挂在 `state._policy` 上的键名。policy 层的东西不进 `GameState`——
#: 状态层只负责「局面是什么」，不负责「打算怎么办」。
POLICY_ATTR = "_policy"


# ── 判据 ────────────────────────────────────────────────────────


def _river_len(f) -> int:
    """四家牌河总张数（副露也算一组）。

    「已经打出去多少」和「牌山还剩多少」是同一局的两种读数，但问的不是一件事：
    前者问「别人快成了没」，后者问「还剩几张可摸」。想提前收用这个。

    自己那侧用 `table.turn`（自己摸了几次）乘 4 估算——四家摸牌数基本同步，
    早先 `wall_left` 就是这么估的，误差在杠上。
    """
    return 4 * f.table.turn + f.self.n_melds + sum(o.n_melds for o in f.opps)


def _stress_reason(opps, w: float) -> str:
    """给日志看的「谁在施压」。

    **必须保留「他家立直」这个子串**：`_exit_evidence` 靠 `"他家立直" in st.reason`
    判「立直已经不在场了」。改文案时别把这四个字改掉。
    """
    parts = []
    for _w, o in _threat_weights_cached(opps):
        if getattr(o, "riichi", False):
            parts.append("他家立直")
        elif getattr(o, "n_melds", 0) >= 3:
            parts.append("他家三副露")
        elif getattr(o, "n_melds", 0):
            parts.append(f"他家{o.n_melds}副露")
    tail = f"（{'、'.join(parts)}）" if parts else ""
    return f"场况危险度 {w:.2f}{tail}"


def _enter_evidence(f, cfg: ScopeConfig) -> list[Evidence]:
    """够不够进守。返回成立的证据，空列表表示不够。

    只收**公开、不可争议、瞬间完成**的事实。三副露和剩余牌数是能数出来的，
    所以能进；「他家在做染手」是判断，不能进。

    **几条同时成立就都收下**——权重累加着推进档位，比只认第一条更该守。

    **2026-12-11：威胁这条从两条布尔证据并成一条连续证据。** 早先是
    「他家立直」+「他家三副露」各带一个权重，等于把 0.85（立直）和 0.58~0.85
    （三副露）都拍成 1.0，而两副露（0.45）、晚巡门清（0.38）完全进不来。
    现在权重就是 `threat_weight × 危险度`，连续量直接进档位。
    """
    # 手牌已经很快就不守。`enter_shanten_above=1` 读作「只在没听牌时守」，
    # 是 A 那条基准的核心；放宽到 2 就是「两向听起才守」。
    if cfg.enter_shanten_above and f.self.shanten < cfg.enter_shanten_above:
        return []

    out = []
    w = stress_of(f.opps)
    if w > 0.0:
        out.append(Evidence(_stress_reason(f.opps, w), cfg.threat_weight * w))
    if cfg.enter_tiles_below and f.table.tiles_left < cfg.enter_tiles_below:
        out.append(Evidence(f"牌山只剩 {f.table.tiles_left}", cfg.left_tiles_weight))
    if cfg.enter_river_above and _river_len(f) >= cfg.enter_river_above:
        out.append(Evidence(f"牌河 {_river_len(f)} 张", cfg.river_weight))
    return out


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _lerp_cap(a, b, t: float):
    """把 `danger_cap` 从 a 过渡到 b。标量和三元组都吃得下。"""
    a_seq = isinstance(a, (tuple, list))
    b_seq = isinstance(b, (tuple, list))
    if not a_seq and not b_seq:
        return _lerp(a, b, t)
    aa = a if a_seq else (a, a, a)
    bb = b if b_seq else (b, b, b)
    return tuple(_lerp(x, y, t) for x, y in zip(aa, bb))


def _defend_cap(cfg: ScopeConfig, opps=None):
    """守的时候，对三家的阈值。

    `opps` 是 `Features.opps`（**相对座位**：下家 → 对家 → 上家）。给了就按各家
    **连续危险度**逐家算：过 `threat_cap_below` 的收 `danger_cap_defend`，
    其余放 `danger_cap_defend_other`。

    **2026-12-11 起判据是连续量**（早先是 `_threat(o)`：立直 or 三副露）。
    差别落在两副露（0.45）和晚巡门清（0.38）那一档——布尔一律放过。

    `opps` 不给或 `danger_cap_defend` 本身是元组时退回静态值：三元组的含义是
    「按座位静态指定」，那时动态逻辑让位。
    """
    if opps is None or isinstance(cfg.danger_cap_defend, (tuple, list)):
        return cfg.danger_cap_defend
    return tuple(cfg.danger_cap_defend if w >= cfg.threat_cap_below
                 else cfg.danger_cap_defend_other
                 for w, _o in _threat_weights_cached(opps))


def _scope_from_level(level: float, cfg: ScopeConfig, opps=None) -> Scope:
    """档位 → 这一手的范围。

    **只有 `danger_cap` 是连续插值的**——闸门是可以插的。`safety_keep` /
    `keep_cap_*` 是「留几张」的配额，按「档位过半」二选一（留给那一档的绝对值，
    插值会造出一个「看起来连续、其实没人看」的假象）。

    `opps` 只影响守势那边：谁在立直，谁的门就收紧（见 `_defend_cap`）。
    """
    defend = _defend_cap(cfg, opps)
    if level <= 0.0:
        return Scope(danger_cap=cfg.danger_cap_attack)
    if level >= 1.0:
        return Scope(danger_cap=defend,
                     safety_keep=cfg.safety_keep_defend,
                     keep_cap_by_shanten=cfg.keep_cap_by_shanten_defend,
                     keep_cap_break=cfg.keep_cap_break_defend)
    cap = _lerp_cap(cfg.danger_cap_attack, defend, level)
    if level < 0.5:
        return Scope(danger_cap=cap)
    return Scope(danger_cap=cap,
                 safety_keep=cfg.safety_keep_defend,
                 keep_cap_by_shanten=cfg.keep_cap_by_shanten_defend,
                 keep_cap_break=cfg.keep_cap_break_defend)


def _target_level(f, cfg: ScopeConfig) -> tuple[float, str]:
    """这一手应当处在的档位，以及给日志的理由。**不进不出，纯函数。**

    档位 = `step_in × Σ(证据权重)`，封顶 1.0。证据只有三条：场况危险度
    （连续量，权重 `threat_weight × 危险度`）、牌山将尽、牌河已深。
    """
    incoming = _enter_evidence(f, cfg)
    target = min(1.0, cfg.step_in * sum(e.weight for e in incoming))
    reason = "、".join(e.reason for e in incoming) if target > 0 else ""
    return target, reason


def evaluate(f, prev: ScopeState | None = None,
             cfg: ScopeConfig | None = None) -> tuple[Scope, ScopeState]:
    """巡级状态机：从特征算这一手允许的范围。

    现在默认关闭，恒返回 `(OPEN_SCOPE, 原状态)`。打开之后：

    **档位是连续量**，由「目标档位」和「一手最多退多少」两个量决定——

        0.0          全攻，范围 = `danger_cap_attack`
        1.0          全守，范围 = `danger_cap_defend`
        0 < x < 1    半押，两者线性插值

    ## 进快出慢

    每手先算**目标档位**（`_target_level`：证据权重 × `step_in`），然后：

    * 目标 ≥ 现档 → **立刻跟到目标**（进得快，危险一出现就收）；
    * 目标 < 现档 → `max(目标, 现档 − step_out)`（出得慢，一手最多退一截）。

    2026-12-11 之前出守是「凑够 `exit_need` 条证据才允许往回拉」。那套在
    威胁连续化之后是**错的**：门清家 3% 的危险度就让 `incoming` 恒非空，
    于是永远走不到出守分支，档位被钉死在 1.0。现在只看「目标比现档低多少」。

    `cfg` 不传就读模块当前的配置（`configure()` 改的就是它）——不能用默认参数
    绑定，那样运行时改配置不生效。
    """
    if cfg is None:
        cfg = SCOPE_DEFAULT
    st = prev or ScopeState()

    if not cfg.enabled:
        return OPEN_SCOPE, st

    # 换局就整个作废。不加这条，上一局进的守会平移到下一局——
    # 因为 `_policy` 是挂在 state 上的动态属性，`start_kyoku` 不会清它。
    key = _kyoku_key(f)
    if st.kyoku_key and st.kyoku_key != key:
        st = ScopeState(kyoku_key=key)

    target, reason = _target_level(f, cfg)
    if target >= st.level:
        level = target
    else:
        level = max(target, st.level - cfg.step_out)

    first = st.level == 0.0 and level > 0.0
    st = ScopeState(
        level=level,
        kyoku_key=key,
        entered_at=f.table.turn if first else st.entered_at,
        reason=reason,
    )
    return _scope_from_level(level, cfg, f.opps), st


def advance(state, prev: ScopeState | None = None,
            cfg: ScopeConfig | None = None) -> ScopeState:
    """只看公开事实，把档位更新到当前局面。**给鸣牌判断用。**

    `evaluate(f)` 走的是打牌那条路：它要 `Features`（有效牌、牌种、对手危险度），
    顺便算出 `Scope`（候选范围）。鸣牌不需要范围，只需要档位，而且**必须在别人
    打牌的那一刻重算**——读完 `level` 就去判鸣，中间不能隔一手。

    早先鸣牌读的是 `scope.load(state)`，那是**我上一手打牌时**存下的值。中间隔了
    别人整一圈，他那一巡才立直的话，这次鸣牌看到的还是立直前的 0。

    判据和 `_enter_evidence` 同一套：场况危险度（连续）+ 牌山将尽 + 牌河已深。
    数据全从 `GameState` 拿——这三条都是公开事实，不依赖特征层。

    **2026-12-11 起这里也进出都算**（早先是「只进不出」，出守留给打牌那条路）。
    危险度本身只依赖公开信息，所以鸣牌这条路能算出和打牌一致的档位；以前
    「只进不出」会让鸣牌看到偏高的档位。
    """
    if cfg is None:
        cfg = SCOPE_DEFAULT
    st = prev or ScopeState()
    if not cfg.enabled:
        return st

    key = f"{state.bakaze}{state.kyoku}"
    if st.kyoku_key and st.kyoku_key != key:
        st = ScopeState(kyoku_key=key)

    me = state.me or 0

    incoming: list[Evidence] = []
    #: 和 `_enter_evidence` 同一套判据，只是这里没有 `Features`：向听和牌河当场
    #: 从 `GameState` 算。两条路要是分叉，鸣牌和打牌会对同一局面给出不同档位。
    fast = False
    if cfg.enter_shanten_above:
        from .shape import shanten
        from .tiles import counts_of
        if shanten(counts_of(state.hand), 4 - len(state.melds[me])) < cfg.enter_shanten_above:
            fast = True

    if not fast:
        from .meld import opps_from_state

        opps_view = opps_from_state(state)
        w = stress_of(opps_view)
        if w > 0.0:
            incoming.append(Evidence(_stress_reason(opps_view, w),
                                     cfg.threat_weight * w))
        left = max(0, 70 - state.n_tsumo)
        if cfg.enter_tiles_below and left < cfg.enter_tiles_below:
            incoming.append(Evidence(f"牌山只剩 {left}", cfg.left_tiles_weight))
        if cfg.enter_river_above:
            river = 4 * state.n_tsumo + sum(len(m) for m in state.melds)
            if river >= cfg.enter_river_above:
                incoming.append(Evidence(f"牌河 {river} 张", cfg.river_weight))

    target = min(1.0, cfg.step_in * sum(e.weight for e in incoming))
    if target >= st.level:
        level = target
    else:
        level = max(target, st.level - cfg.step_out)

    return ScopeState(
        level=level,
        kyoku_key=key,
        entered_at=(state.turn if (st.level == 0.0 and level > 0.0)
                    else st.entered_at),
        reason="、".join(e.reason for e in incoming) if level > 0 else "",
    )


def load(state) -> ScopeState | None:
    """从 state 上取下上一手留下的状态机状态。"""
    return getattr(state, POLICY_ATTR, None)


def save(state, st: ScopeState) -> None:
    """存回去。挂在 state 上而不是模块全局——同一进程里可能有好几桌在打。"""
    setattr(state, POLICY_ATTR, st)
