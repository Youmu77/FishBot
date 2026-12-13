"""局级 planner：五个锚点、两侧不对称、以 1 为原点。

    python tests/test_planner.py
"""

import sys
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot import planner
from mjbot.planner import (OPEN_PLAN, PlanConfig, aggressiveness, current, demand,
                           plan, progress, rounds_played, rounds_total)
from mjbot.score import hand_points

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


# ── 一、关着时什么都不表态 ──────────────────────────────────────


def test_default_silent():
    print("\n【默认不表态】")
    #: 2026-12-12 起 PlanConfig 默认**开**，所以「关着时什么都不表态」
    #: 这一节必须显式关（AGENTS.md 判参规矩第 9 条：A/B 必须显式关）。
    cfg = PlanConfig(enabled=False)
    check("默认是开的", PlanConfig().enabled, True)
    check("显式关得掉", cfg.enabled, False)
    check("关着时 plan 恒为 OPEN_PLAN", plan(_table(25000, "E", 1), cfg), OPEN_PLAN)
    check("OPEN_PLAN 三维权重全 1",
          (OPEN_PLAN.speed, OPEN_PLAN.points, OPEN_PLAN.safety), (1.0, 1.0, 1.0))
    check("OPEN_PLAN 门槛全 0",
          (OPEN_PLAN.target_han, OPEN_PLAN.hard, OPEN_PLAN.chase, OPEN_PLAN.gap),
          (0, False, -1, 0))
    # 关着时不读场况：大落后也还是没意见
    check("大落后照样不表态", plan(_table(2000, "S", 4), cfg), OPEN_PLAN)


# ── 二、设计稿 10.2 那五个锚点 ──────────────────────────────────


def test_anchors():
    print("\n【五个锚点】")
    cfg = PlanConfig(enabled=True)           # 半庄 8 局，基准 25000
    # played / total：东一 = 0，南一 = 4/8
    check("东一 25000 → 1.0", round(aggressiveness(25000, 0, 8, cfg), 6), 1.0)
    check("东一 5000 → 1.5", round(aggressiveness(5000, 0, 8, cfg), 6), 1.5)
    check("东一 50000 → 0.8", round(aggressiveness(50000, 0, 8, cfg), 6), 0.8)
    #: **2026-12-09 18:58 改**：`up_widen` / `down_widen` 从 4.0 / 2.0 降到
    #: 0.16 / 0.16（语料实测，`开发记录.md` 0.9.76）。南一的两个锚点因此从
    #: 2.5 / 0.6 变成 1.54 / 0.784——人类从东二到南四的**跨度**只放大 12%，
    #: 不是 200%。东一的两个锚点不变（`w = 0`，放大项不参与）。
    check("南一 5000 → 1.54", round(aggressiveness(5000, 4, 8, cfg), 6), 1.54)
    check("南一 50000 → 0.784", round(aggressiveness(50000, 4, 8, cfg), 6), 0.784)
    # 这一条是那个公式最容易写错的地方：只按「局数」放大，中性点数会跟着变凶。
    # 设计稿那张表里没有它，但从「激进度 = 偏离基准多少」的定义出发，必须是 1。
    check("南一 25000 还是 1.0（局数只放大偏离）",
          round(aggressiveness(25000, 4, 8, cfg), 6), 1.0)


# ── 三、单调性与不对称 ──────────────────────────────────────────


def test_monotone():
    print("\n【单调性、两侧不对称】")
    cfg = PlanConfig(enabled=True)
    pts = [0, 5000, 10000, 20000, 25000, 30000, 40000, 50000, 60000]
    vals = [aggressiveness(p, 0, 8, cfg) for p in pts]
    check("点数越低越凶", all(a > b for a, b in zip(vals, vals[1:])), True)

    # 同样的点数，局数越后偏离越大（**但只大一点点**：人类跨度从东二到南四
    # 只放大 12%，见 `开发记录.md` 0.9.76）
    check("5000 点：东一 1.5 → 南一 1.54",
          (round(aggressiveness(5000, 0, 8, cfg), 6),
           round(aggressiveness(5000, 4, 8, cfg), 6)), (1.5, 1.54))
    check("50000 点：东一 0.8 → 南一 0.784",
          (round(aggressiveness(50000, 0, 8, cfg), 6),
           round(aggressiveness(50000, 4, 8, cfg), 6)), (0.8, 0.784))
    # 落后方的放大倍数仍比领先方大（0.04 对 0.016，2.5 倍），但两者都只有
    # 百分之几——局数不是「放大差距」的旋钮，见 0.9.76
    up = aggressiveness(5000, 4, 8, cfg) - aggressiveness(5000, 0, 8, cfg)
    down = aggressiveness(50000, 0, 8, cfg) - aggressiveness(50000, 4, 8, cfg)
    check("落后放大 0.04 > 领先放大 0.016", (round(up, 6), round(down, 6)),
          (0.04, 0.016))


# ── 四、定义域外取边界 ──────────────────────────────────────────


def test_bounds():
    print("\n【定义域 [-10000, 60000] 外取边界】")
    cfg = PlanConfig(enabled=True)
    # 偏离比例封顶 1.4，也就是 -10000 和 60000
    check("0 点", round(aggressiveness(0, 0, 8, cfg), 6),
          round(1 + 0.625 * 1.0, 6))          # dev = 25000/25000 = 1.0
    check("-10000 点 = -50000 点（封顶）",
          round(aggressiveness(-10000, 0, 8, cfg), 6),
          round(aggressiveness(-50000, 0, 8, cfg), 6))
    check("60000 点 = 200000 点（封顶）",
          round(aggressiveness(60000, 0, 8, cfg), 6),
          round(aggressiveness(200000, 0, 8, cfg), 6))
    # 封顶值算一遍：1 + 0.625×1.4 = 1.875，1 − 0.2×1.4 = 0.72
    check("-10000 点 → 1.875", round(aggressiveness(-10000, 0, 8, cfg), 6), 1.875)
    check("60000 点 → 0.72", round(aggressiveness(60000, 0, 8, cfg), 6), 0.72)


# ── 五、局数 ────────────────────────────────────────────────────


def test_rounds():
    print("\n【局数与赛制】")
    check("东风 0", rounds_played("E", 1), 0)
    check("东四 3", rounds_played("E", 4), 3)
    check("南一 4", rounds_played("S", 1), 4)
    check("南四 7", rounds_played("S", 4), 7)
    # 延长战不封顶：南四和西一是两种压力，不能算成同一局
    check("西一 8", rounds_played("W", 1), 8)
    check("半庄 8 局", rounds_total(PlanConfig(length="hanchan")), 8)
    check("东风 4 局", rounds_total(PlanConfig(length="tonpu")), 4)
    check("配错赛制退回 8 局", rounds_total(PlanConfig(length="??")), 8)

    cfg = PlanConfig(enabled=True, length="tonpu")
    # 东风战第 3 局 = 打了一半，和半庄的南一同一个 w
    check("东风战 E3 的 w 也是 0.5",
          round(aggressiveness(5000, rounds_played("E", 3), 4, cfg), 6), 1.54)

    check("progress 两端夹住", (progress(-3, 8), progress(99, 8)), (0.0, 1.0))
    check("总局数 0 不炸", progress(3, 0), 0.0)


# ── 六、三维权重：以 1 为原点 ──────────────────────────────────


def test_weights():
    print("\n【三维权重】")
    cfg = PlanConfig(enabled=True)
    base = planner._weights(1.0, cfg)
    check("aggr=1 → 三个都精确是 1", base, (1.0, 1.0, 1.0))

    # 这是「开 planner 不改变基准场况」的根据：东一 25000 的权重就是开关关掉那份
    p = planner.plan(_table(25000, "E", 1), PlanConfig(enabled=True))
    check("东一 25000 → aggr 1.0，权重全 1",
          (round(p.aggr, 6), p.speed, p.points, p.safety), (1.0, 1.0, 1.0, 1.0))

    hot = planner._weights(2.5, cfg)
    #: 方向（2026-12-09 用户拍定）：越凶越重视打点，速度和安全让路；越收越重视
    #: 速度与安全。`speed` 早先是反的（凶 → 快），见 `PlanConfig.speed_at`。
    check("最凶 → 速度 0.8 / 打点 1.4 / 安全 0.7", tuple(round(v, 6) for v in hot),
          (0.8, 1.4, 0.7))
    cold = planner._weights(0.6, cfg)
    check("最收 → 速度 1.4 / 打点 0.75 / 安全 1.5",
          tuple(round(v, 6) for v in cold), (1.4, 0.75, 1.5))

    # 中间值应当是单调过渡，不是跳变
    mid = planner._weights(1.5, cfg)
    check("1.5 的速度在两端之间", 0.8 < mid[0] < 1.4, True)
    check("1.5 的安全在两端之间", 0.7 < mid[2] < 1.0, True)
    check("速度随 aggr 单调减（越凶越不要快）",
          [round(planner._weights(a, cfg)[0], 6) for a in (0.6, 1.0, 1.5, 2.5)],
          sorted((round(planner._weights(a, cfg)[0], 6) for a in (0.6, 1.0, 1.5, 2.5)),
                 reverse=True))
    check("打点随 aggr 单调增（越凶越要打点）",
          [round(planner._weights(a, cfg)[1], 6) for a in (0.6, 1.0, 1.5, 2.5)],
          sorted(round(planner._weights(a, cfg)[1], 6) for a in (0.6, 1.0, 1.5, 2.5)))
    check("安全随 aggr 单调减",
          [round(planner._weights(a, cfg)[2], 6) for a in (0.6, 1.0, 1.5, 2.5)],
          sorted((round(planner._weights(a, cfg)[2], 6) for a in (0.6, 1.0, 1.5, 2.5)),
                 reverse=True))

    # 超出两端的截断：不能给出负权重
    check("比最凶还凶的按最凶算", planner._weights(9.0, cfg), hot)
    check("比最收还收的按最收算", planner._weights(0.0, cfg), cold)

    #: 立直意愿**单开一条** = `1 / 截断后的 aggr`，不复用 `points`：
    #: 「想做大牌」和「此刻该不该宣告立直」不是同一件事（立直会锁死手牌）。
    check("中性场况 riichi_bias = 1",
          planner.plan(_table(25000, "E", 1), PlanConfig(enabled=True)).riichi_bias,
          1.0)
    check("大落后 → riichi_bias < 1（更爱立）",
          planner.plan(_table(5000, "S", 4), PlanConfig(enabled=True)).riichi_bias
          < 1.0, True)
    check("大领先 → riichi_bias > 1（更不愿意立）",
          planner.plan(_table(60000, "S", 4), PlanConfig(enabled=True)).riichi_bias
          > 1.0, True)
    #: **2026-12-09 18:58 之后不再触发截断**：`widen` 降到 0.16，南一 0 点也只到
    #: 1.675，离 `aggr_hi = 2.5` 还远。截断本身仍然有效（`_clamp` 没动），只是
    #: 正常场况到不了那个边界了。
    _p0 = planner.plan(_table(0, "S", 4), PlanConfig(enabled=True))
    check(f"极端落后（南四 0 点）aggr={_p0.aggr:.3f}，到不了 aggr_hi=2.5",
          (_p0.aggr < 2.5, round(_p0.riichi_bias, 6)),
          (True, round(1 / _p0.aggr, 6)))
    #: 把 `widen` 抬回去，截断仍然生效——证明这条护栏没被拆掉。
    _p = planner.plan(_table(0, "S", 4), PlanConfig(enabled=True, up_widen=40.0))
    check("widen 抬到 40 时 aggr 超过 2.5，bias 按 aggr_hi 截断",
          (round(_p.aggr, 3) > 2.5, round(_p.riichi_bias, 6)),
          (True, round(1 / 2.5, 6)))


# ── 七、两条入口给同一个答案 ────────────────────────────────────


def test_entry_points():
    print("\n【TableView / GameState 两条入口】")
    cfg = PlanConfig(enabled=True)
    t = _table(8000, "S", 3, others=(30000, 25000, 37000), me=2)
    p1 = plan(t, cfg)
    check("plan 用三字段就够", (round(p1.aggr, 6), p1.speed, p1.points),
          (round(aggressiveness(8000, 6, 8, cfg), 6),
           planner._weights(aggressiveness(8000, 6, 8, cfg), cfg)[0],
           planner._weights(aggressiveness(8000, 6, 8, cfg), cfg)[1]))

    st = SimpleNamespace(bakaze="S", kyoku=3, me=2, oya=0,
                         scores=[30000, 25000, 8000, 37000])
    p2 = planner.from_state(st, cfg)
    check("from_state 和 plan 一致", p2, p1)

    check("reason 带上点数和局号", "8000" in p1.reason and "S3" in p1.reason, True)

    # 关着的时候两条入口都短路
    off = PlanConfig(enabled=False)
    check("from_state 关着时短路", planner.from_state(st, off), OPEN_PLAN)


# ── 八、configure ───────────────────────────────────────────────


def test_configure():
    print("\n【运行时改配置】")
    old = current()
    try:
        planner.configure(enabled=True)
        check("能开", current().enabled, True)
        planner.configure(enabled=False)
        check("能关", current().enabled, False)
        # 整份换的时候不能把显式的 enabled 盖掉
        planner.configure(cfg=PlanConfig(enabled=False), enabled=True)
        check("cfg 不盖掉显式 enabled", current().enabled, True)
        planner.configure(cfg=PlanConfig(length="tonpu", enabled=False))
        check("整份换时保留里面的 enabled", current().enabled, False)
        check("整份换时带上别的字段", current().length, "tonpu")
    finally:
        planner.configure(cfg=old)


def _table(score, bakaze, kyoku, others=(25000, 25000, 25000), me=0, oya=0):
    """造一个 `plan()` 认的桌况。默认三家都是 25000。"""
    scores = list(others)
    scores.insert(me, score)
    return SimpleNamespace(bakaze=bakaze, kyoku=kyoku, my_score=score,
                           scores=tuple(scores), me=me, oya=oya)


def test_wiring():
    """接线的对照前提：关掉时和接线之前逐位相同。"""
    print("\n【接线：关掉时逐位不变】")
    from mjbot import act, rule, value

    #: **value 层要临时关掉。** 它 2026-12-10 23:4x 落默认（0.9.141）之后，
    #: `_plan_weights` 的配对逻辑会把 `Weights.value` 自动填成 3.0，于是
    #: `_plan_weights(OPEN_PLAN)` 不再逐字段等于 `DEFAULT_WEIGHTS`。那不是
    #: planner 接线改了行为，是另一层在起作用——这个函数只测 planner。
    value.configure(cfg=value.ValueConfig(enabled=False))
    try:
        # 这一条是整个「能不能做对照」的地基。`Weights` 是 frozen dataclass，
        # `==` 逐字段比，所以相等就是真的什么都没变。
        check("_plan_weights(OPEN_PLAN) == DEFAULT_WEIGHTS",
              act._plan_weights(OPEN_PLAN) == rule.DEFAULT_WEIGHTS, True)

        # 场况中性（东一 25000）时开着也该一样——不然「开/关」两批日志没法 diff
        p = plan(_table(25000, "E", 1), PlanConfig(enabled=True))
        check("中性场况下，开的和关的逐位相同",
              act._plan_weights(p) == rule.DEFAULT_WEIGHTS, True)

        # 真的偏离基准才会变，而且方向对：落后 → 更不怕危险
        p = plan(_table(5000, "S", 4), PlanConfig(enabled=True))
        check("大落后时 safety 权重变小",
              act._plan_weights(p).safety < rule.DEFAULT_WEIGHTS.safety, True)
        p = plan(_table(50000, "S", 4), PlanConfig(enabled=True))
        check("大领先时 safety 权重变大",
              act._plan_weights(p).safety > rule.DEFAULT_WEIGHTS.safety, True)

        # eff **不再**跟着 speed 走（2026-12-12 23:5x 退回，见 `_speed_weights`），
        # 其余不动
        p = plan(_table(2000, "E", 1), PlanConfig(enabled=True))
        w = act._speed_weights(act._plan_weights(p), p)
        check("eff 恒置 0（复原那条腿两批都无收益，已退回）", w.eff, 0.0)
    finally:
        value.reset()
    check("tsumogiri / dora / red / kind 都不动",
          (w.tsumogiri, w.dora, w.red, w.kind),
          (rule.DEFAULT_WEIGHTS.tsumogiri, rule.DEFAULT_WEIGHTS.dora,
           rule.DEFAULT_WEIGHTS.red, rule.DEFAULT_WEIGHTS.kind))


# ── 九、点差解算（设计稿 8.1 / 8.2 / 8.3） ─────────────────────


def test_rank():
    print("\n【顺位】")
    s = [7600, 26800, 31500, 34100]
    check("最低 → 4", planner.rank_of(s, 0), 4)
    check("最高 → 1", planner.rank_of(s, 3), 1)
    check("中间两家", (planner.rank_of(s, 1), planner.rank_of(s, 2)), (3, 2))
    # 同点算我领先：v > mine 才算在我前面。规则里同点按起家顺序排，那个顺序
    # 场上拿不到；两种取法对门槛的影响都是 0（同点 gap = 0），只要两处同口径。
    check("同点算我领先", planner.rank_of([25000] * 4, 2), 1)
    check("第 3 名那家", planner.seat_at_rank(s, 0, 3), 1)
    check("第 1 名那家", planner.seat_at_rank(s, 0, 1), 3)
    check("同点时排位把我放前面", planner.seat_at_rank([25000] * 4, 2, 1), 2)


def test_demand():
    print("\n【点差解算】")
    s = [7600, 26800, 31500, 34100]
    d = planner.demand(s, 0, "auto")
    check("升一个身位 → 追 1 号家", d.seat, 1)
    check("差 19200", d.gap, 19200)
    check("自摸每家 4900", d.tsumo, 4900)
    check("直击他 9700", d.ron_pass, 9700)
    check("直击别人 19300", d.ron_other, 19300)

    # 严格大于：4800 只把点差打平，没超过
    check("整除时也往上取一格", planner._just_over(19200 / 4), 4900)
    check("一般的严格大于", planner._just_over(5000), 5100)
    check("零门槛", planner._just_over(0), 100)

    check("已经第一就没有要追的",
          planner.demand([30000, 28000, 26000, 25000], 0), None)
    check("避四时已经不在最后就没事",
          planner.demand(s, 1, "avoid_last"), None)

    d = planner.demand(s, 0, "top")
    check("钉死争一 → 追 3 号家", d.seat, 3)
    check("争一差 26500", (d.gap, d.tsumo, d.ron_pass), (26500, 6700, 13300))

    check("钉死避四和默认一致", planner.demand(s, 0, "avoid_last"), planner.demand(s, 0))


def test_hold():
    """保位估值：守一个名次值多少点，以及 `plan()` 给出的三个输入。"""
    print("\n【保位估值】")
    #: 奖励函数是 `RANK_PTS[65, 15, -25, -55] + (score/1000 - 25)`，点数项系数
    #: 1/1000 → 1 分 = 1000 点，顺位分差直接就是点数。这里是用户 2026-12-09 定的
    #: 语义：「同样点数的一位和二位，相当于差了 50000 点」。
    check("守一位 = 50000 点", planner.hold_value(1), 50_000)
    check("守二位 = 40000 点", planner.hold_value(2), 40_000)
    check("守三位 = 30000 点", planner.hold_value(3), 30_000)
    check("四位没有可守的", planner.hold_value(4), 0)
    check("越界给 0", (planner.hold_value(0), planner.hold_value(9)), (0, 0))
    # 相邻两档的分差（分）× 1000 = 守位价值（点）：一位↔二位 50、二位↔三位 40、
    # 三位↔四位 30。左边从奖励表算，右边从 `hold_value` 算，两边对上才叫同口径。
    check("相邻分差 × 1000 = 守位价值",
          tuple((a - b) * 1000 for a, b in zip((65, 15, -25), (15, -25, -55))),
          (planner.hold_value(1), planner.hold_value(2), planner.hold_value(3)))

    cfg = PlanConfig(enabled=True)
    #: 一位领先 2 号 2000 点。**一位也有保位估值**（守 50000），只是没有 `goals`
    #: 可追——见逃那一层不走保位分支，早期听牌闸门也不砍（`_goal_push` 为 0）。
    p = plan(_table(30000, "S", 4, others=(28000, 20000, 26000), me=0), cfg)
    check("一位：hold 50000", p.hold, 50_000)
    check("一位：领先 2 号 2000", p.hold_gap, 2000)
    check("一位：南四剩 1 局", p.left, 1)
    check("一位没有 goals", p.goals, ())

    #: 三位领先 4 号 2000 点。**领先的是身后那家**，不是 `goals[0].seat` 那家
    #: （2 号，差 13000）——保位看身后，追分看身前。
    p = plan(_table(22000, "S", 4, others=(30000, 35000, 20000), me=0), cfg)
    check("三位：hold 30000", p.hold, 30_000)
    check("三位：领先第 4 名 2000（不是追 2 号的 8000）", p.hold_gap, 2000)
    check("  追分那家仍是 1 号", (p.chase, p.gap), (1, 8000))

    #: 四位：没有可守的名次，三个字段全部退化成 0，下游「保位危险」永远不生效。
    p = plan(_table(10000, "S", 4, others=(30000, 35000, 40000), me=0), cfg)
    check("四位：hold / hold_gap 都是 0", (p.hold, p.hold_gap), (0, 0))
    check("  但 gates 照旧是硬的", p.hard, True)

    #: `left` 跟着局号走：东一 8 局、南四 1 局。中局风险的分母就是它。
    check("东一剩 8 局", plan(_table(25000, "E", 1), cfg).left, 8)
    check("东四剩 5 局", plan(_table(25000, "E", 4), cfg).left, 5)
    check("南四剩 1 局", plan(_table(25000, "S", 4), cfg).left, 1)

    #: 关着时三个字段都是 0 —— 和 `OPEN_PLAN` 一致，接线不改变行为。
    off = plan(_table(22000, "S", 4), PlanConfig(enabled=False))
    check("关掉时 hold / hold_gap / left 全 0",
          (off.hold, off.hold_gap, off.left), (0, 0, 0))
    check("OPEN_PLAN 同口径", (OPEN_PLAN.hold, OPEN_PLAN.hold_gap, OPEN_PLAN.left),
          (0, 0, 0))


def test_min_han():
    print("\n【点数反查番数】")
    check("0 点门槛 → 0 番", planner.min_han(0, True, False), 0)
    # 满贯以上基本点被截断到 2000，再加符也没用：4900 只能跳满
    check("自摸 4900 → 6 番", planner.min_han(4900, True, True), 6)
    check("满贯以上符数无效",
          (planner._total(5, 30, True, False), planner._total(5, 70, True, False)),
          (12000, 12000))
    # 70 符封顶：3 番 70 符正好是满贯 12000，所以「3 番就有戏」
    check("荣和 9700（亲）→ 3 番", planner.min_han(9700, True, False), 3)
    check("封顶降到 30 符就要 4 番", planner.min_han(9700, True, False, 30), 4)
    check("荣和 19300（亲）→ 8 番", planner.min_han(19300, True, False), 8)
    check("子家 9700 要 6 番", planner.min_han(9700, False, False), 6)


def _settle(scores, me, seat, points, tsumo):
    """按 8.1 结算一次和牌：自摸三家一起掉，荣和只掉放铳那家。"""
    new = list(scores)
    if tsumo:
        for i in range(4):
            new[i] += points * 3 if i == me else -points
    else:
        new[me] += points
        new[seat] -= points
    return new


def test_design_table():
    """设计稿 8.2 那六行：同一手牌六种走法各到第几。"""
    print("\n【设计稿 8.2 那张表】")
    base = [7600, 26800, 31500, 34100]

    def tsumo(han):
        return hand_points(han, 30, is_oya=True, is_tsumo=True)["pay"][1]

    def ron(han):
        return hand_points(han, 30, is_oya=True, is_tsumo=False)["total"]

    rows = [
        ("满贯自摸 4000 all", 5, None, 4),
        ("跳满自摸 6000 all", 6, None, 2),
        ("倍满自摸 8000 all", 8, None, 1),
        ("满贯直击 26800", 5, 1, 3),
        ("跳满直击 34100", 6, 3, 3),
        ("倍满直击 34100", 8, 3, 1),
    ]
    for label, han, seat, want in rows:
        if seat is None:
            after = _settle(base, 0, 0, tsumo(han), True)
        else:
            after = _settle(base, 0, seat, ron(han), False)
        check(f"{label} → {want}", (after, planner.rank_of(after, 0)),
              (after, want))

    d = planner.demand(base, 0, "auto")
    check("跳满自摸够", tsumo(6) >= d.tsumo, True)
    check("满贯自摸不够", tsumo(5) >= d.tsumo, False)
    check("满贯直击够", ron(5) >= d.ron_pass, True)
    check("3 番 30 符直击不够", ron(3) >= d.ron_pass, False)
    # 这两条要并排看：`min_han` 说 3 番，3 番 30 符却只有 5800。
    # 前者是「有戏」（70 符真能凑出满贯），后者是「典型值」。`target_han`
    # 走的是前一个口径——它筛「够不够得着」，不筛「大概成不成」。
    check("3 番够不够取决于符数", (ron(3), planner.min_han(9700, True, False)),
          (5800, 3))


def test_gate_only_last_round():
    print("\n【门槛只在最后一局】")
    cfg = PlanConfig(enabled=True)
    other = (26800, 31500, 34100)
    # 南三 = 已打 6/8，不是最后一局。设计稿 8.3：一般场况门槛全 0。
    p = plan(_table(7600, "S", 3, others=other, me=0, oya=0), cfg)
    check("南三门槛全 0",
          (p.target_han, p.hard, p.chase, p.gap), (0, False, -1, 0))

    p = plan(_table(7600, "S", 4, others=other, me=0, oya=0), cfg)
    check("南四是硬的", p.hard, True)
    check("南四追 1 号家", p.chase, 1)
    check("南四差 19200 点", p.gap, 19200)
    # 三条门槛留在 `Demand` 里（`Plan` 只带 `gap`，执行器自己乘——见 `Plan.gap`
    # 的注释：`need_tsumo = gap/4` 在庄家付双倍时不可靠）
    d = demand((7600, 26800, 31500, 34100), 0, "auto")
    check("三条门槛（Demand 里）", (d.tsumo, d.ron_pass, d.ron_other),
          (4900, 9700, 19300))
    check("南四要 3 番", p.target_han, 3)
    check("reason 写了差多少", "19200" in p.reason, True)

    # 东风战只有 4 局
    tonpu = PlanConfig(enabled=True, length="tonpu")
    check("东四是最后一局", plan(_table(7600, "E", 4, others=other, me=0), tonpu).hard, True)
    check("东三不是", plan(_table(7600, "E", 3, others=other, me=0), tonpu).hard, False)

    # 延长战：西一已经打满 8 局，仍按最后一局算
    check("西一按最后一局算", plan(_table(7600, "W", 1, others=other, me=0), cfg).hard, True)

    # 第一名没有要追的人
    p = plan(_table(40000, "S", 4, others=(30000, 25000, 20000), me=0), cfg)
    check("已经第一就没有硬门槛",
          (p.hard, p.chase, p.target_han), (False, -1, 0))

    # 亲家收得多，同样的点差少要一番
    p_oya = plan(_table(7600, "S", 4, others=other, me=0, oya=0), cfg)
    p_child = plan(_table(7600, "S", 4, others=other, me=0, oya=1), cfg)
    check("子家要的番数更多", p_child.target_han > p_oya.target_han, True)
    check("点数门槛和亲家无关（是我收多少）", p_child.gap, p_oya.gap)


def test_gate_warn_on_abort():
    """别人快被飞：门槛算出来，但不当硬门槛。"""
    print("\n【被飞提醒】")
    cfg = PlanConfig(enabled=True)
    other = (30000, 6000, 60000)         # 2 号家只剩 6000，一发满贯就飞
    p = plan(_table(4000, "E", 2, others=other, me=0), cfg)
    check("局号还没到最后也算门槛", p.gap, 2000)
    check("追 2 号家", p.chase, 2)
    check("但只作提醒，不是硬的", p.hard, False)
    check("reason 说清这是提醒", "可能结束" in p.reason, True)

    # 判据是「严格低于」，正好 8000 不算
    p = plan(_table(4000, "E", 2, others=(30000, 8000, 60000), me=0), cfg)
    check("正好 8000 不触发", (p.gap, p.hard), (0, False))

    p = plan(_table(4000, "E", 2, others=(30000, 12000, 60000), me=0), cfg)
    check("没人接近被飞就不吭声", (p.gap, p.target_han), (0, 0))

    # 最后一局碰上别人也低，还是硬的
    p = plan(_table(4000, "E", 4, others=other, me=0),
             PlanConfig(enabled=True, length="tonpu"))
    check("最后一局照样是硬的", p.hard, True)

    # 已经第一就没有要追的人，提醒也不响
    p = plan(_table(90000, "E", 2, others=(30000, 6000, 20000), me=0), cfg)
    check("第一就不提醒", (p.hard, p.gap, p.chase), (False, 0, -1))

    p = plan(_table(4000, "E", 2, others=other, me=0),
             PlanConfig(enabled=True, warn_below=0))
    check("warn_below=0 关掉提醒", (p.gap, p.hard), (0, False))


def test_guards():
    """配置写错了要当场报，不能算出个「看着正常」的数。"""
    print("\n【参数护栏】")

    def raises(fn) -> bool:
        try:
            fn()
        except (TypeError, ValueError):
            return True
        return False

    # base_score = 0 会让 aggressiveness 除零
    check("base_score=0 要报错", raises(lambda: PlanConfig(base_score=0)), True)
    check("base_score 负数要报错", raises(lambda: PlanConfig(base_score=-1)), True)
    check("base_score 是字符串要报错",
          raises(lambda: PlanConfig(base_score="25000")), True)
    # 端点给短了会让 _weights 在 [1] 上 IndexError
    check("speed_at 只给一格要报错",
          raises(lambda: PlanConfig(speed_at=(1.0,))), True)
    check("正常配置不报错", raises(lambda: PlanConfig()), False)


def test_tier_bias():
    print("\n`tier_bias`：aggr 高时大牌更该立、小牌更该拒")

    #: 用户 2026-12-10 要的形状。tier 按打点归一化：1,000 → 0、8,000 → 1。
    _small = planner.tier_bias(1.0, 1.5, 1, 30, False, 0.3)
    _big = planner.tier_bias(1.0, 1.5, 5, 30, False, 0.3)
    check("aggr>1：小牌 bias 变大（更难立）", _small > 1.0, True)
    check("aggr>1：大牌 bias 变小（更该立）", _big < 1.0, True)
    check("  小牌 1.15 / 大牌 0.85", (round(_small, 2), round(_big, 2)),
          (1.15, 0.85))
    #: aggr<1（该收）方向相反：大牌收缩得更多。
    _small2 = planner.tier_bias(1.0, 0.7, 1, 30, False, 0.3)
    _big2 = planner.tier_bias(1.0, 0.7, 5, 30, False, 0.3)
    check("aggr<1：小牌 bias 变小", _small2 < 1.0, True)
    check("aggr<1：大牌 bias 变大", _big2 > 1.0, True)
    #: 2026-12-10：`tier` 上限不封在 1，按档位外延（满贯 1.0 / 跳满 1.25 /
    #: 倍满 1.5 / 三倍满 2.0 / 役满 3.0）。
    check("档位 满贯 1.0", planner._tier_of({"label": "满贯", "total": 8000}), 1.0)
    check("档位 跳满 1.25", planner._tier_of({"label": "跳满", "total": 12000}), 1.25)
    check("档位 倍满 1.5", planner._tier_of({"label": "倍满", "total": 16000}), 1.5)
    check("档位 三倍满 2.0", planner._tier_of({"label": "三倍满", "total": 24000}), 2.0)
    check("档位 役满 3.0", planner._tier_of({"label": "役满", "total": 32000}), 3.0)
    check("档位 累计役满 3.0",
          planner._tier_of({"label": "累计役满", "total": 32000}), 3.0)
    check("档位 双倍役满也是 3.0",
          planner._tier_of({"label": "2倍役满", "total": 64000}), 3.0)
    #: **庄家满贯 12,000 不能被读成跳满 1.25** —— 所以按 label 取，不按点数。
    check("庄家满贯仍 1.0（按 label）",
          planner._tier_of({"label": "满贯", "total": 12000}), 1.0)
    check("庄家满贯经 tier_bias 与子家同值",
          planner.tier_bias(1.0, 1.5, 5, 30, True, 0.5),
          planner.tier_bias(1.0, 1.5, 5, 30, False, 0.5))
    #: 满贯以下仍按点数插值。
    check("4番30符 7700 插值 0.957",
          round(planner._tier_of({"label": "4番30符", "total": 7700}), 3), 0.957)
    check("1番30符 1000 是 0",
          planner._tier_of({"label": "1番30符", "total": 1000}), 0.0)
    #: 斜率随档位递增：同样的 aggr / strength，大牌倾斜更多。
    _mg = planner.tier_bias(1.0, 1.5, 5, 30, False, 0.5)
    _hm = planner.tier_bias(1.0, 1.5, 6, 30, False, 0.5)
    check("跳满比满贯更该立", _hm < _mg, True)
    check("  满贯 0.75 / 跳满 0.625", (round(_mg, 3), round(_hm, 3)), (0.75, 0.625))
    #: 役满会撞下限夹子：tilt = 1.25 → factor −0.25 夹到 0.2。
    check("役满撞下限夹子 0.2",
          planner.tier_bias(1.0, 1.5, 13, 30, False, 0.5), 0.2)
    check("bias' 永不为负",
          planner.tier_bias(1.0, 1.71, 13, 30, False, 3.0) > 0.0, True)
    #: 「三倍满以上超越场况」：领先时不再收缩（tilt 钳平到 0），落后时照常更凶。
    check("领先 + 三倍满 不收缩",
          planner.tier_bias(1.0, 0.7, 11, 30, False, 0.5), 1.0)
    check("领先 + 役满 不收缩",
          planner.tier_bias(1.0, 0.7, 13, 30, False, 0.5), 1.0)
    check("落后 + 三倍满 更该立 0.25",
          planner.tier_bias(1.0, 1.5, 11, 30, False, 0.5), 0.25)
    #: 倍满（tier 1.5）**还在场况内**，领先照样收缩。
    check("领先 + 倍满 仍收缩 1.3",
          round(planner.tier_bias(1.0, 0.7, 8, 30, False, 0.5), 3), 1.3)
    check("平场 + 三倍满 恒等",
          planner.tier_bias(1.0, 1.0, 11, 30, False, 0.5), 1.0)
    #: 三个早退：strength=0（默认）、aggr=1。
    check("strength=0 恒等", planner.tier_bias(1.0, 1.5, 1, 30, False, 0.0), 1.0)
    check("aggr=1 恒等", planner.tier_bias(1.0, 1.0, 1, 30, False, 0.3), 1.0)
    #: **`han = 0`（无役）2026-12-10 起参与分档**：没有暗听打点，用立直后的番数
    #: （1 番立直 + 宝牌张数）当打点。原来这里有一条「han=0 恒等」。
    check("无役 0 宝 = 立直后 1 番，按小牌 1.15",
          round(planner.tier_bias(1.0, 1.5, 0, 30, False, 0.3), 3), 1.15)
    check("无役 3 宝 = 立直后 4 番，7,700 点 → 0.863",
          round(planner.tier_bias(1.0, 1.5, 0, 30, False, 0.3, 3), 3), 0.863)
    check("无役 5 宝 = 立直后 6 番（跳满档），0.775",
          round(planner.tier_bias(1.0, 1.5, 0, 30, False, 0.3, 5), 3), 0.775)
    check("无役多宝比无役 0 宝更该立",
          planner.tier_bias(1.0, 1.5, 0, 30, False, 0.3, 3)
          < planner.tier_bias(1.0, 1.5, 0, 30, False, 0.3), True)


if __name__ == "__main__":
    test_default_silent()
    test_anchors()
    test_monotone()
    test_bounds()
    test_rounds()
    test_weights()
    test_entry_points()
    test_configure()
    test_wiring()
    test_rank()
    test_demand()
    test_hold()
    test_min_han()
    test_design_table()
    test_gate_only_last_round()
    test_gate_warn_on_abort()
    test_guards()
    test_tier_bias()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    sys.exit(0 if fail == 0 else 1)
