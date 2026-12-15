"""范围与滞回：默认不设限，打开之后进快出慢。

这个文件测的东西有个共同点：**错了不会报错**，只会让 bot 悄悄变保守或者
悄悄变激进。所以每条都要有正反两例。

    python tests/test_scope.py
"""

import os
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot.rule import (DEFAULT_WEIGHTS, DiscardOption, Weights,
                        choose_from_options)

#: 这篇测的是**闸门**（`scope.allows` 砍池子）。默认权重现在是评分模式
#: （`safety=3.0`，闸门让位），所以每条用例都要显式把 safety 关掉，
#: 否则测的就不是闸门了。
GATE = Weights(safety=0.0)
from mjbot.scope import (OPEN_SCOPE, KeepCapBreak, KeepRule, Scope,
                         ScopeConfig, ScopeState, evaluate)

#: 场况危险度——档位推进的输入。测试里用它算期望值，而不是写死数字：
#: 危险度本身由 `THREAT_P[副露数][巡目段]` 决定，写死会随表变。
from mjbot.meld import MeldConfig, _threat_of, stress_of

ok = 0
fail = 0


def check(label, got, want):
    global ok, fail
    _fb = fail
    if got == want:
        ok += 1
        print(f"  ok   {label}")
    else:
        fail += 1
        print(f"  FAIL {label}\n         得到 {got!r}\n         期望 {want!r}")
    if fail > _fb and "pytest" in sys.modules:
        raise AssertionError(label)


# ── 造特征用的假对象 ────────────────────────────────────────────


class FakeSelf:
    def __init__(self, effective=20, shanten=1, options=()):
        self.effective = effective
        self.shanten = shanten
        self.options = options


class FakeOpp:
    def __init__(self, riichi=False, n_melds=0, seat=1, n_discards=0,
                 dora_in_melds=0):
        self.riichi = riichi
        self.n_melds = n_melds
        self.seat = seat
        #: `_threat_of` 要这两项：巡目（该家打牌数）决定门清的听牌概率
        #: （2026-12-16 每巡表：0 巡 0.01% → 18 巡 18.73%、≥19 巡 22.95%），
        #: 副露宝牌走饱和加成。早先没给，`getattr` 兜到 0 也跑得通，但那时
        #: 档位是布尔证据，用不上它们；现在危险度是连续量，必须显式给。
        self.n_discards = n_discards
        self.dora_in_melds = dora_in_melds


class FakeTable:
    def __init__(self, turn=5, tiles_left=50, bakaze="E", kyoku=1):
        self.turn = turn
        self.tiles_left = tiles_left
        self.bakaze = bakaze
        self.kyoku = kyoku


class FakeFeatures:
    def __init__(self, effective=20, riichi=None, melds=0, turn=5, tiles_left=50,
                 bakaze="E", kyoku=1):
        self.self = FakeSelf(effective=effective)
        riichi = riichi or [False, False, False]
        #: 对手巡目跟 `turn` 走（默认 5）。2026-12-16 每巡表下 0 巡的门清听牌率
        #: 只有 0.01%，已不代表「门清基线」；用 5 巡（1.01%）才是测试想要的中间值。
        self.opps = [FakeOpp(riichi=r, n_melds=m, seat=i + 1, n_discards=turn)
                     for i, (r, m) in enumerate(zip(riichi, [melds] * 3))]
        self.table = FakeTable(turn=turn, tiles_left=tiles_left,
                               bakaze=bakaze, kyoku=kyoku)


def opt(tile, danger=(2, 2, 2), eff=10):
    # `tile_kind=0` = 不分类、不加分。范围判断不看牌种，这里不用给真的档位。
    return DiscardOption(tile=tile, shanten=1, effective=eff, is_drawn=False,
                         tile_kind=0, danger=danger)


# ── 一、默认就是「什么都不做」 ──────────────────────────────────


def test_default_is_open():
    print("\n【默认不设限】")
    # 2026-12-08 夜起默认开（环境变量层和 dataclass 字段统一了）
    check("默认是开着的", ScopeConfig().enabled, True)
    check("OPEN_SCOPE 恒不设限", OPEN_SCOPE.unlimited, True)
    check("危险牌也放行", OPEN_SCOPE.allows(opt(0, danger=(2, 2, 2))), True)

    f = FakeFeatures(riichi=[True, False, False])
    # 这条测的是「关着的时候不收紧」，所以要显式给一个关着的配置——
    # `ScopeConfig()` 自己现在也是默认开的。
    s, st = evaluate(f, cfg=ScopeConfig(enabled=False))
    check("就算有人立直，关着也不收紧", s.unlimited, True)
    check("档位不动", st.level, 0)


# ── 二、范围真的会拦 ────────────────────────────────────────────


def test_scope_blocks():
    print("\n【danger_cap 会拦人】")
    s = Scope(danger_cap=1)
    # 标量 = 三家同一个阈值，此时「逐家比」和「取最坏比」完全等价（下面这六条
    # 就是等价性的证明）。差别在给三元组的时候——见 test_danger_cap_per_opponent。
    check("三家都现物才放行", s.allows(opt(0, danger=(0, 0, 0))), True)
    check("三家都有筋也放行", s.allows(opt(0, danger=(1, 1, 1))), True)
    check("一家现物两家没筋 → 拦", s.allows(opt(0, danger=(0, 2, 2))), False)
    check("有一家没筋就拦", s.allows(opt(0, danger=(0, 0, 2))), False)
    check("三家都没筋更拦", s.allows(opt(0, danger=(2, 2, 2))), False)
    check("两筋一现物 → 拦（还有一家没筋）", s.allows(opt(0, danger=(0, 1, 2))), False)


def test_danger_cap_per_opponent():
    """危险度上限也要能按对家分开给。

    三家威胁不一样：立直那家要真现物，没立直的筋就够，完全没动静的可以不管。
    统一取最坏等于「只要有一家立直，就按最严的卡另两家」——那会白亏速度。
    """
    print("\n【danger_cap 按对家分开给】")
    # 下家立直（只许现物）/ 对家筋就够 / 上家完全不管
    s = Scope(danger_cap=(0.0, 1.0, 2.0))
    check("归一化成三家", s.cap_tuple(), (0.0, 1.0, 2.0))
    check("标量摊成三个相同值", Scope(danger_cap=1.0).cap_tuple(), (1.0, 1.0, 1.0))
    check("标量和三元组等价",
          Scope(danger_cap=1.0).allows(opt(0, danger=(1, 1, 1))),
          Scope(danger_cap=(1.0, 1.0, 1.0)).allows(opt(0, danger=(1, 1, 1))))

    # 逐家卡到底什么意思
    check("对下家是筋 → 拦", s.allows(opt(0, danger=(1, 0, 0))), False)
    check("对下家现物、另两家筋 → 放行", s.allows(opt(0, danger=(0, 1, 1))), True)
    check("对家没筋 → 拦", s.allows(opt(0, danger=(0, 2, 1))), False)
    check("对上家放到 2，这张仍放行", s.allows(opt(0, danger=(0, 1, 2))), True)

    # 这一对就是改动的价值：同一张牌，老写法卡掉，分开给放行
    old = Scope(danger_cap=0.0)          # 老写法：三家统一按最坏
    check("统一按最坏 → 卡掉", old.allows(opt(0, danger=(0, 1, 1))), False)
    check("分开给 → 放行", s.allows(opt(0, danger=(0, 1, 1))), True)

    # unlimited 要三家都到 2.0
    check("三个都 2.0 才叫不设限", Scope(danger_cap=(2.0, 2.0, 2.0)).unlimited, True)
    check("有一家小于 2 就不算", Scope(danger_cap=(2.0, 1.0, 2.0)).unlimited, False)
    check("那一家真的会卡牌",
          Scope(danger_cap=(2.0, 1.0, 2.0)).allows(opt(0, danger=(2, 2, 2))), False)

    # 长度不对必须炸，静默错位比报错难查
    try:
        Scope(danger_cap=(0.0, 1.0))
        check("长度 2 应该报错", "没报", "报了")
    except ValueError as exc:
        check("长度 2 报错", "三个" in str(exc), True)

    # 配置层带得动，evaluate 也能传下去。档位 0.85 → 按它插值，不是直接换 defend
    cfg = ScopeConfig(enabled=True, danger_cap_defend=(0.0, 1.0, 2.0))
    f = FakeFeatures(riichi=[True, False, False])
    w = stress_of(f.opps)
    s2, _ = evaluate(f, ScopeState(), cfg)
    check("守的时候用上三元的圈（按档位插值）",
          tuple(round(x, 6) for x in s2.cap_tuple()),
          (round(2.0 - 2.0 * w, 6), round(2.0 - 1.0 * w, 6), 2.0))


def test_never_empty_handed():
    """圈收紧到一个都不剩时，必须退回全集——空手就是 chombo。"""
    print("\n【绝对不空手】")
    options = [opt(0, danger=(2, 2, 2), eff=10), opt(1, danger=(2, 2, 2), eff=8)]
    s = Scope(danger_cap=0)          # 只许现物，但一个现物都没有
    tile = choose_from_options(options, weights=GATE, scope=s)
    check("仍然挑出一张", tile in (0, 1), True)
    check("挑的是分高的那张", tile, 0)

    print("\n【有得选时按范围挑】")
    options = [opt(0, danger=(2, 2, 2), eff=30),   # 分高但危险
               opt(1, danger=(0, 0, 0), eff=10)]   # 分低但现物
    tile = choose_from_options(options, weights=GATE,
                                scope=Scope(danger_cap=0))
    check("弃高分选现物", tile, 1)


# ── 三、滞回：进快出慢 ──────────────────────────────────────────


def test_hysteresis_enter_fast():
    print("\n【进守：档位就是危险度，一出现就跟上】")
    cfg = ScopeConfig(enabled=True)
    f = FakeFeatures(riichi=[True, False, False])
    w = stress_of(f.opps)
    s, st = evaluate(f, ScopeState(), cfg)
    check("档位 = 危险度", round(st.level, 6), round(w, 6))
    check("单家立直落在 0.85", round(w, 2), 0.85)
    check("理由带危险度", st.reason, f"场况危险度 {w:.2f}（他家立直）")
    # 半押（0.85 < 1）→ 对那家的 cap 插值到 0.3；另两家门清，权重极低、仍不限。
    # 三家统一收死会让候选池空掉（实测 87%），那等于范围根本没开。
    check("只对立直那家收紧", (round(s.danger_cap[0], 3), s.danger_cap[1:]),
          (round(2.0 - 2.0 * w, 3), (2.0, 2.0)))

    print("\n【三副露也能进，但推不到满档】")
    f2 = FakeFeatures(melds=3)
    w2 = stress_of(f2.opps)
    _, st2 = evaluate(f2, ScopeState(), cfg)
    check("档位 = 危险度", round(st2.level, 6), round(w2, 6))
    check("三家三副露并集约 0.94", round(w2, 2), 0.94)
    check("理由点名三副露", "他家三副露" in st2.reason, True)

    print("\n【危险度足够高才满档】")
    _, st_full = evaluate(FakeFeatures(riichi=[True, True, True]),
                          ScopeState(), cfg)
    check("三家立直并集 1−0.15³ = 0.9966", round(st_full.level, 6), 0.996625)


def test_hysteresis_exit_slow():
    print("\n【出守：目标变低，一手最多退 step_out】")
    cfg = ScopeConfig(enabled=True, step_out=0.25)
    entered = ScopeState(level=1.0, entered_at=3,
                         reason="场况危险度 0.85（他家立直）")
    # 立直还在 → 目标还是 0.85。比现档低，但 max(0.85, 1.0−0.25) = 0.85，
    # 所以是「跟到目标」，不是「退 0.25」——退的速度只在目标比它更低时才起作用。
    f = FakeFeatures(effective=10, riichi=[True, False, False])
    w = stress_of(f.opps)
    _, st = evaluate(f, entered, cfg)
    check("威胁没变就跟着降到目标", round(st.level, 6), round(w, 6))

    # 立直解除 → 目标掉到门清基线（约 0.03），一手只退 0.25
    f2 = FakeFeatures(effective=25, riichi=[False, False, False])
    w2 = stress_of(f2.opps)
    _, st2 = evaluate(f2, entered, cfg)
    check("威胁解除后一手只退 0.25", round(st2.level, 6), 0.75)

    # step_out=1.0 → 一步退到目标（门清基线不是 0，这是有意的）
    cfg_full = ScopeConfig(enabled=True, step_out=1.0)
    _, st3 = evaluate(f2, entered, cfg_full)
    check("step_out=1.0 一步到目标", round(st3.level, 6), round(w2, 6))
    check("门清基线约 0.03（5 巡，三家各 1.01%，仍有人可能听牌）",
          round(st3.level, 3), 0.03)
    check("目标为 0 才真的回全攻",
          evaluate(FakeFeatures(), ScopeState(level=1.0), cfg_full)[1].level
          < 0.05, True)


def test_kyoku_reset():
    """换局必须重置。`_policy` 挂在 state 上，`start_kyoku` 不会清它。"""
    print("\n【换局要重置，不能串味】")
    cfg = ScopeConfig(enabled=True)
    st = ScopeState(level=1, kyoku_key="E1", entered_at=3,
                    reason="场况危险度 0.85（他家立直）")
    # 同一局：威胁还在，跟到目标
    same = FakeFeatures(effective=11, riichi=[True, False, False], bakaze="E", kyoku=1)
    _, st_same = evaluate(same, st, cfg)
    check("同一局跟到目标", round(st_same.level, 6), round(stress_of(same.opps), 6))
    # 换到东二局：上一局的守势必须作废（回到门清基线，不是 0）
    nxt = FakeFeatures(effective=20, riichi=[False, False, False], bakaze="E", kyoku=2)
    _, st_nxt = evaluate(nxt, st, cfg)
    check("换局档位作废", round(st_nxt.level, 3), 0.03)
    check("局号记成新的", st_nxt.kyoku_key, "E2")


def test_state_survives():
    print("\n【状态得跨手存在】")
    class S:
        pass
    from mjbot import scope as sc
    holder = S()
    check("一开始没有", sc.load(holder), None)
    sc.save(holder, ScopeState(level=1, reason="测试"))
    got = sc.load(holder)
    check("存进去了", got.level, 1)
    check("理由还在", got.reason, "测试")


def test_keep_rule_shape():
    print("\n【留退路：得说得清「对谁」】")
    # 「安全」是相对某个对手说的，一个整数表达不了——所以 safety_keep 是元组
    check("默认是空元组", OPEN_SCOPE.safety_keep, ())
    one = Scope(danger_cap=1.0, safety_keep=(KeepRule(seats=(0,), n_tiles=2),))
    check("躲下家留 2 张", (one.safety_keep[0].seats, one.safety_keep[0].n_tiles),
          ((0,), 2))
    # seats 空 = 三家都算，最严的一档
    check("空 seats 就是三家", KeepRule().seats, ())
    check("不写张数就是 0", KeepRule().n_tiles, 0)
    check("默认只认现物", KeepRule().danger_cap, 0.0)
    # 位置参数读作：对谁 · 多安全 · 留几张
    check("读法顺序",
          KeepRule((0,), 1.0, 2),
          KeepRule(seats=(0,), danger_cap=1.0, n_tiles=2))
    # 不同的对手可以用不同的尺子——这正是 danger_cap 存在的理由
    mixed = (KeepRule(seats=(0,), danger_cap=0.0, n_tiles=2),
             KeepRule(seats=(1, 2), danger_cap=1.0, n_tiles=1))
    check("两条各用各的尺", [r.danger_cap for r in mixed], [0.0, 1.0])
    check("对谁也能不同", [r.seats for r in mixed], [(0,), (1, 2)])
    # 它和 Scope 的闸门互不影响：留下的牌是资产，不必是现在打得出去的牌
    check("闸门窄、留存宽，两回事",
          Scope(danger_cap=0.5,
                safety_keep=(KeepRule(seats=(0,), danger_cap=1.0, n_tiles=2),)
                ).danger_cap, 0.5)

    print("\n【留几张不是硬底线，封顶在向听数上】")
    q = Scope(safety_keep=(KeepRule(seats=(0,), danger_cap=0.0, n_tiles=3),))
    check("听牌时一张都不留", q.keep_quota(0), 0)
    check("一向听只留 1 张", q.keep_quota(1), 1)
    check("二向听留 2 张", q.keep_quota(2), 2)
    check("三向听才留到要的 3 张", q.keep_quota(3), 3)
    check("再宽也不会超过需求", q.keep_quota(9), 3)
    check("和了（-1）当 0 算", q.keep_quota(-1), 0)
    # 关掉封顶 = 把 tiles 当硬底线，只在宁可退向听也要留退路时才合理
    hard = Scope(safety_keep=(KeepRule(seats=(0,), n_tiles=3),),
                 keep_cap_by_shanten=False)
    check("关掉封顶：要多少给多少", hard.keep_quota(1), 3)
    # 多条规则的需求先加起来，再封顶
    many = Scope(safety_keep=(KeepRule(seats=(0,), n_tiles=2),
                              KeepRule(seats=(1, 2), n_tiles=1)))
    check("需求总和 3", many.keep_quota(9), 3)
    check("封顶时取小", many.keep_quota(1), 1)
    check("没写规则就是 0", Scope().keep_quota(3), 0)
    # 配置层能把这个开关带到 Scope 里
    check("配置层带得动开关",
          ScopeConfig(enabled=True,
                      keep_cap_by_shanten_defend=False
                      ).keep_cap_by_shanten_defend, False)

    print("\n【天花板本身也不是硬的：配牌弃和、摆大巴】")
    # 默认不破限，必须外部显式给张数
    check("默认就是没开", KeepCapBreak().active, False)
    check("extra=0 等于没开", KeepCapBreak(extra=0, reason="配牌弃和").active, False)
    b = Scope(safety_keep=(KeepRule(seats=(0,), n_tiles=5),),
              keep_cap_break=KeepCapBreak(extra=2, reason="配牌弃和"))
    check("不破限时二向听只给 2 张", q.keep_quota(2), 2)
    check("破限后二向听给 4 张", b.keep_quota(2), 4)
    check("听牌时也能硬留 2 张", b.keep_quota(0), 2)
    check("破限也还是封顶在需求 5 张", b.keep_quota(9), 5)
    check("理由留着给日志看", b.keep_cap_break.reason, "配牌弃和")
    # 跟「彻底不让向听数管」不是一回事
    check("彻底关掉：听牌也照需求给 3 张", hard.keep_quota(0), 3)
    # safety_keep 整个没实现，破限也不许让 unlimited 变成谎话
    check("破限不改变 unlimited", b.unlimited, True)
    # 配置层带得动
    check("配置层带得动破限",
          ScopeConfig(enabled=True,
                      keep_cap_break_defend=KeepCapBreak(extra=2)
                      ).keep_cap_break_defend.extra, 2)
    # 多条规则是「同时成立」，不是任选一条
    two = Scope(safety_keep=(KeepRule(seats=(), n_tiles=3),
                             KeepRule(seats=(0,), n_tiles=1)))
    check("两条都在", len(two.safety_keep), 2)
    # 关键：逻辑没写，就不许 unlimited 谎报成「有限制」
    check("没写逻辑就不算有限制",
          Scope(safety_keep=(KeepRule(seats=(), n_tiles=99),)).unlimited, True)
    # 配置层带得动
    cfg = ScopeConfig(enabled=True,
                      safety_keep_defend=(KeepRule(seats=(0, 1, 2), n_tiles=2),))
    check("配置层带得动", cfg.safety_keep_defend[0].n_tiles, 2)
    # frozen dataclass，得能比较、能当 key
    check("相同就相等", Scope(safety_keep=(KeepRule(seats=(0,), n_tiles=1),)),
          Scope(safety_keep=(KeepRule(seats=(0,), n_tiles=1),)))
    check("能当 key", len({Scope(), Scope()}), 1)


def test_keep_safe_execution():
    """「留退路」从算配额走到打分。2026-12-09 09.46 补的实现。

    三件事要钉住：
    1. `_keep_mask` 的口径——一张牌要**同时**过每一条规则认的几家；
    2. `score_option` 的 `keep` 项按张加分，`keep=0` 时完全不生效；
    3. `MJ_KEEP_DEFEND` 只是**兜底**，显式配了 `KeepRule` 就不覆盖。
    """
    print("\n【留退路执行：配额 → 候选里的安全牌数 → 打分】")
    from mjbot.feat import _keep_mask
    from mjbot.rule import score_option

    class Opp:
        """只回答「这张牌对我安全吗」的假对手。"""

        def __init__(self, safe):
            self.safe = frozenset(safe)

        def danger(self, t):
            return 0.0 if t in self.safe else 2.0

    opps = (Opp({0, 1}), Opp({1}), Opp({0, 2}))

    # 一条规则认几家，就要求这张牌对这几家都安全
    one = (KeepRule(seats=(0, 1), n_tiles=1),)
    check("对下家和対家都安全的只有 1",
          [t for t in range(34) if _keep_mask(opps, one)[t]], [1])
    check("只对下家 → 0 和 1 都算",
          [t for t in range(34) if _keep_mask(opps, (KeepRule(seats=(0,), n_tiles=1),))[t]],
          [0, 1])
    # 空 seats = 三家全算，最严
    check("三家全算 → 一张都没有",
          [t for t in range(34) if _keep_mask(opps, (KeepRule(n_tiles=1),))[t]], [])
    # 多条规则是「同时成立」，取交集而不是并集
    both = (KeepRule(seats=(0,), n_tiles=1), KeepRule(seats=(1,), n_tiles=1))
    check("两条取交集", [t for t in range(34) if _keep_mask(opps, both)[t]], [1])
    # 没写规则就不建掩码，等于这项不存在
    check("空规则 → 全 False", any(_keep_mask(opps, ())), False)

    # ── 打分 ──
    bare = opt(0)
    kept = replace(bare, keep_safe=2)
    check("keep=1.0：2 张安全牌比 0 张高 2 分",
          score_option(kept, Weights(keep=1.0)) - score_option(bare, Weights(keep=1.0)),
          2.0)
    check("keep=0（默认）：完全一样",
          score_option(kept, Weights(keep=0.0)), score_option(bare, Weights(keep=0.0)))
    check("默认权重里 keep 是关的", Weights().keep, 0.0)
    check("默认权重就是 0", DEFAULT_WEIGHTS.keep, 0.0)

    # ── 环境变量只是兜底 ──
    old = os.environ.get("MJ_KEEP_DEFEND")
    try:
        os.environ["MJ_KEEP_DEFEND"] = "2"
        cfg = ScopeConfig()
        check("env 填成 2 张", [r.n_tiles for r in cfg.safety_keep_defend], [2])
        check("env 那条只管现物", cfg.safety_keep_defend[0].danger_cap, 0.0)
        check("env 那条三家全算", cfg.safety_keep_defend[0].seats, ())
        mine = (KeepRule(seats=(0,), n_tiles=1),)
        check("显式配了就不被覆盖",
              ScopeConfig(safety_keep_defend=mine).safety_keep_defend, mine)
        check("配额照向听封顶", Scope(safety_keep=cfg.safety_keep_defend).keep_quota(1), 1)

        os.environ["MJ_KEEP_DEFEND"] = "0"
        check("给 0 就是关", ScopeConfig().safety_keep_defend, ())
    finally:
        if old is None:
            os.environ.pop("MJ_KEEP_DEFEND", None)
        else:
            os.environ["MJ_KEEP_DEFEND"] = old


def test_level_continuous():
    """档位是连续量：目标 = 证据权重 × step_in，进立刻跟上、出按 step_out 退。"""
    print("\n【档位连续：半押不是二值】")

    # ── 往上推 ──
    f = FakeFeatures(riichi=[True, False, False])
    w = stress_of(f.opps)
    cfg = ScopeConfig(enabled=True, step_in=0.5)
    s, st = evaluate(f, ScopeState(), cfg)
    check("档位 = step_in × 危险度", round(st.level, 6), round(0.5 * w, 6))
    check("半押的 cap 线性插值", round(s.danger_cap[0], 6),
          round(2.0 - 2.0 * 0.5 * w, 6))

    #: **档位不再累加**：同一局第二手还是同一个目标，所以停在原地。
    #: 早先是「每手加 push」，同一个立直看两次就到满档——那不是危险度，是次数。
    s2, st2 = evaluate(f, st, cfg)
    check("同一局面再三算也不变", round(st2.level, 6), round(st.level, 6))

    # ── 目标封顶 1.0 ──
    cfg_big = ScopeConfig(enabled=True, step_in=5.0)
    _, st_big = evaluate(f, ScopeState(), cfg_big)
    check("怎么推都不超过 1.0", st_big.level, 1.0)
    check("满档就是 defend 的 cap",
          evaluate(f, ScopeState(), cfg_big)[0].danger_cap, (0.0, 2.0, 2.0))

    # ── 牌山 / 牌河是另外两条证据，和威胁权重相加 ──
    cfg_multi = ScopeConfig(enabled=True, step_in=1.0, enter_tiles_below=60,
                            left_tiles_weight=0.3)
    _, st_t = evaluate(FakeFeatures(riichi=[True, False, False]), ScopeState(),
                       cfg_multi)
    check("威胁 + 牌山两条相加 封顶 1.0",
          round(st_t.level, 6), round(min(1.0, w + 0.3), 6))

    # ── threat_weight 能整体缩放威胁这一条 ──
    cfg_w = ScopeConfig(enabled=True, step_in=1.0, threat_weight=0.5)
    _, st_w = evaluate(f, ScopeState(), cfg_w)
    check("threat_weight=0.5 → 只推一半", round(st_w.level, 6), round(0.5 * w, 6))
    #: 连续量能区分「单家三副露」和「单家立直」的轻重，布尔证据分不出来——
    #: 那套里两条都是 1.0，推一样多。
    check("单家三副露 0.376 轻于单家立直 0.85",
          _threat_of(FakeOpp(n_melds=3), MeldConfig()) < _threat_of(FakeOpp(riichi=True), MeldConfig()), True)

    # ── 往回拉：目标变低，一手最多退 step_out ──
    entered = ScopeState(level=1.0, entered_at=5, reason="场况危险度 0.85（他家立直）")
    quiet = FakeFeatures(effective=20)          # 只剩门清基线
    wq = stress_of(quiet.opps)
    cfg_out = ScopeConfig(enabled=True, step_out=0.25)
    _, st_out = evaluate(quiet, entered, cfg_out)
    check("一次只回 0.25", round(st_out.level, 6), 0.75)
    check("理由换成当前局面", st_out.reason.startswith("场况危险度"), True)

    cfg_full = ScopeConfig(enabled=True, step_out=1.0)
    _, st_zero = evaluate(quiet, entered, cfg_full)
    check("step_out=1.0 一次退到目标", round(st_zero.level, 6), round(wq, 6))

    # ── 换局整个作废（连续档也一样）──
    _, st_ny = evaluate(FakeFeatures(effective=20, kyoku=2), st_out, cfg_out)
    check("换局档位归到门清基线", round(st_ny.level, 3), 0.03)

    # ── 三元组也能逐位插值 ──
    cfg3 = ScopeConfig(enabled=True, step_in=0.5,
                       danger_cap_attack=(2.0, 2.0, 2.0),
                       danger_cap_defend=(0.0, 1.0, 2.0))
    lv = 0.5 * w
    s3c, _ = evaluate(f, ScopeState(), cfg3)
    check("三元组逐位插值",
          tuple(round(x, 6) for x in s3c.danger_cap),
          (round(2.0 - 2.0 * lv, 6), round(2.0 - 1.0 * lv, 6), 2.0))

    # ── 未实现的字段只在档位过半时带上 ──
    cfg_half = ScopeConfig(enabled=True, step_in=0.4, step_out=0.0,
                           safety_keep_defend=(KeepRule(seats=(0,), n_tiles=2),))
    s_low, _ = evaluate(f, ScopeState(), cfg_half)          # 0.34 < 0.5
    check("档位 0.34 不带 safety_keep", s_low.safety_keep, ())
    s_high, _ = evaluate(quiet, ScopeState(level=0.6, kyoku_key="E1"), cfg_half)
    check("档位 0.6 才带上", len(s_high.safety_keep), 1)
    check("而且档位没被推走（step_out=0 守住）", s_high.keep_quota(3), 2)


def test_defend_targets():
    """守的时候**只对威胁方收紧**，不是三家一起收。

    这一节盯两件事：

    1. **对谁收**——下家 / 对家 / 上家的位置不能串。`f.opps` 是相对座位
       （下家 → 对家 → 上家），不是座位号升序；串了不报错，只是白守一家、
       漏掉真该防的那家。12-07 之前 `feat.extract` 用的正是座位号升序。
    2. **谁算威胁**——立直和三副露都算，没动静的不算。

    三家一起收死的后果实测过：守势的决策里 87% 候选池是空的，退回全集，
    等于范围没开。
    """
    print("\n【守势：只对威胁方收紧】")
    #: `step_in=2.0` 让目标封顶到 1.0——这一节测的是「对谁收」，不是插值。
    cfg = ScopeConfig(enabled=True, step_in=2.0)

    for i, name in enumerate(("下家", "对家", "上家")):
        riichi = [False, False, False]
        riichi[i] = True
        s, _ = evaluate(FakeFeatures(riichi=riichi), ScopeState(), cfg)
        want = tuple(0.0 if j == i else 2.0 for j in range(3))
        check(f"{name}立直 → 只收 {name} 那道门", s.danger_cap, want)

    print("  ——三副露也算威胁——")
    s, _ = evaluate(FakeFeatures(melds=3), ScopeState(), cfg)
    check("三家都三副露 → 三家都收", s.danger_cap, (0.0, 0.0, 0.0))

    print("  ——门清基线不构成威胁——")
    s, st = evaluate(FakeFeatures(), ScopeState(), cfg)
    check("档位只剩门清基线（0.03 × step_in 2）", round(st.level, 3), 0.06)
    check("cap 仍是不限（插值后仍是 2.0）", s.danger_cap, (2.0, 2.0, 2.0))

    print("  ——显式给三元组就不动态——")
    cfg3 = ScopeConfig(enabled=True, step_in=2.0, danger_cap_defend=(1.0, 0.0, 1.0))
    s, _ = evaluate(FakeFeatures(riichi=[True, False, False]), ScopeState(), cfg3)
    check("按座位给的不被立直改写", s.danger_cap, (1.0, 0.0, 1.0))

    print("  ——其余两家可以留余地——")
    cfg_other = ScopeConfig(enabled=True, step_in=2.0, danger_cap_defend=0.0,
                            danger_cap_defend_other=1.0)
    s, _ = evaluate(FakeFeatures(riichi=[False, True, False]), ScopeState(), cfg_other)
    check("对家 0.0、其余 1.0", s.danger_cap, (1.0, 0.0, 1.0))


if __name__ == "__main__":
    test_default_is_open()
    test_scope_blocks()
    test_danger_cap_per_opponent()
    test_keep_rule_shape()
    test_keep_safe_execution()
    test_never_empty_handed()
    test_hysteresis_enter_fast()
    test_hysteresis_exit_slow()
    test_level_continuous()
    test_defend_targets()
    test_kyoku_reset()
    test_state_survives()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    sys.exit(0 if fail == 0 else 1)
