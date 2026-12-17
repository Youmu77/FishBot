"""和牌率模型，以及它接进三个决策点的那三条线。

    python tests/test_winrate.py

钉三件事：

1. **表就是数据**。`prob()` 查的是 `fit_winrate.py` 实测的 87,109 个时刻。
   有效牌修正是幂律近似（指数 `EFF_EXPONENT` = 0.66，倍数封在 `EFF_RATIO_CAP`
   = 0.01~1.75），不是精确模型——只要求单调、方向对、不越界。
2. **`d_speed` 的两个口径不能串**。传 `turn` 走和率差分，不传 `turn` 走旧的
   向听档（`SPEED_BY_SHANTEN`）。杠那条路走的是后者，行为必须逐位不变。
3. **开关关掉要真的关掉**。`MJ_WINRATE=0` 时 `prob()` 回常数、`speed_delta()`
   回 0，调用方据此回退旧口径。

最后两条是「立直期望」的钉子：**立直不涨点就不立**——4 番 50 符（满贯）
立直还是满贯，不是 3 番 50 符那条规则的事，是期望自己算出来的。
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot import meld, riichi, winrate
from mjbot.rule import Weights, score_option
from mjbot.tiles import NAME_TO_ID as N, counts_of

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


def close(label, got, want, tol=0.02):
    global ok, fail
    if got is not None and abs(got - want) <= tol:
        ok += 1
        print(f"  ok   {label}")
    else:
        fail += 1
        print(f"  FAIL {label}\n         得到 {got!r}\n         期望 {want!r}±{tol}")


def cfg(**kw):
    return winrate.WinRateConfig(**kw)


# ── 表本身 ──────────────────────────────────────────────────────

def main() -> int:
    global ok, fail
    print("== prob：查表 + 有效牌修正 ==")
    winrate.configure(cfg=cfg())

    #: **表值直接读 `WIN_TABLE`，不写死数字。** 2026-12-11 巡目从 4 档重标到
    #: 7 档，写死的话每重标一次就要回来改一遍断言。
    _T = winrate.WIN_TABLE
    close("听牌 · 1~3 巡 = WIN_TABLE[0][0]", winrate.prob(0, 0, 3), _T[0][0])
    close("1 向听 · 7~8 巡 = WIN_TABLE[1][2]", winrate.prob(1, 0, 8), _T[1][2])
    close("2 向听 · 15+ 巡 = WIN_TABLE[2][6]", winrate.prob(2, 0, 16), _T[2][6])
    # 超过 5 向听夹到最后一格，不越界
    close("7 向听夹到 5 向听那一格", winrate.prob(7, 0, 3), _T[5][0])

    # eff 修正：典型枚数（1 向听 12）不修；翻倍 → ×2^EFF_EXPONENT；封顶 1.75
    #: 不写死指数：2026-12-08 23:15 从 0.5 标到 0.66，写死的话每改一次要回来改断言。
    _E = winrate.EFF_EXPONENT
    _base = _T[1][2]
    close("典型 12 枚不修", winrate.prob(1, 12, 8), _base)
    close(f"24 枚 ×2^{_E}", winrate.prob(1, 24, 8), _base * 2 ** _E)
    close(f"6 枚 ×0.5^{_E}", winrate.prob(1, 6, 8), _base * 0.5 ** _E)
    close("100 枚封在 1.75", winrate.prob(1, 100, 8), _base * 1.75)
    #: **2026-12-09 21:34 口径变了**：`EFF_RATIO_CAP` 下限从 0.45 降到 0.01，
    #: 所以 1 枚不再被夹，按原始幂律走——`(1/12)^0.66 ≈ 0.194`。
    #: 旧断言是 `0.230 * 0.45`（那时 0.45 顶在下面）。
    close(f"1 枚不再夹（raw (1/12)^{_E}）", winrate.prob(1, 1, 8),
          _base * (1 / 12) ** _E)
    #: 下限 0.01 现在只在 `eff` 极小时才碰得到：`eff = 0.001` 的 raw 是 0.0032。
    close("0.001 枚触到下限 0.01", winrate.prob(1, 0.001, 8), _base * 0.01)
    check("eff 传 0 = 不知道，不修", winrate.prob(1, 0, 8), _base)
    check("eff 传负数也当「不知道」", winrate.prob(1, -3.0, 8), _base)

    #: **六档 2026-12-12 02:18 改成幂平均**（0.9.170 §三 / 0.9.171）。之前这块
    #: **没有任何断言**，改错了也测不出来，所以钉三件事：
    #: ① 表值就是幂平均；② 新值处 `ratio = 1.0`；③ 旧值处按新基准打折，
    #: 且折扣**与 `eff` 无关**（`(eff/typ)^exp` 的比值里 `eff` 约掉了）。
    check("六档 = 幂平均",
          winrate.TYPICAL_EFF, (4.8, 12.7, 23.6, 41.2, 60.8, 75.9))
    close("0 向听在 4.8 枚处不修（ratio = 1）",
          winrate.prob(0, 4.8, 8), _T[0][2])
    close("3 向听在 41.2 枚处不修", winrate.prob(3, 41.2, 8), _T[3][2])
    close("5 向听在 75.9 枚处不修", winrate.prob(5, 75.9, 8), _T[5][2])
    close(f"3 向听 28 枚乘 (28/41.2)^{_E}",
          winrate.prob(3, 28, 8), _T[3][2] * (28 / 41.2) ** _E)
    close(f"0 向听 6 枚乘 (6/4.8)^{_E}（旧表口径下这里是 1.0）",
          winrate.prob(0, 6, 8), _T[0][2] * (6 / 4.8) ** _E)
    check("3 向听 60 枚与 41.2 枚之比不受基准影响",
          round(winrate.prob(3, 60, 8) / winrate.prob(3, 41.2, 8), 6),
          round((60 / 41.2) ** _E, 6))

    #: **2026-12-12 01:40 提成字段**（`WinRateConfig.typical_eff`），
    #: 为的是能在同一批种子里扫两个取值。钉住「默认值 = 模块常量」和「覆盖生效」。
    check("字段默认 = 模块常量",
          tuple(winrate.current().typical_eff), winrate.TYPICAL_EFF)
    _c_old = cfg(typical_eff=(6, 12, 20, 28, 34, 38))
    close("字段可覆盖（旧表：3 向听 28 枚不修）",
          winrate.prob(3, 28, 8, cfg=_c_old), _T[3][2])
    close("旧表下 43 枚按超基准上调",
          winrate.prob(3, 43, 8, cfg=_c_old), _T[3][2] * (43 / 28) ** _E)

    # 早巡远向听不低：4 向听 1~3 巡 13.5%，比晚巡高得多
    check("4 向听早巡 > 晚巡", winrate.prob(4, 0, 2) > winrate.prob(4, 0, 12), True)

    print("\n== 关掉 = 回常数 ==")
    winrate.configure(cfg=cfg(enabled=False))
    close("关掉后恒为 DEFAULT_P", winrate.prob(0, 0, 3), winrate.DEFAULT_P)
    check("关掉后 speed_delta 为 0",
          winrate.speed_delta(1, 12, 0, 8, 5), 0.0)
    winrate.configure(cfg=cfg())

    # ── d_speed：两个口径 ──────────────────────────────────────────

    print("\n== speed_delta：对数几率差，按 SPEED_SCALE 对齐旧刻度 ==")
    # 1 向听（典型 12 枚）→ 听牌（8 枚）在 5 巡：logit 差 × 3.6
    pb = winrate.prob(1, 12, 5)
    pa = winrate.prob(0, 8, 5)
    expect = winrate.SPEED_SCALE * (winrate.logit(pa) - winrate.logit(pb))
    close("1→0 与公式一致", winrate.speed_delta(1, 12, 0, 8, 5), expect)
    # 锚点只在「四段加权平均」那一档成立（4.00 / 1.10 ≈ 3.6）。单点值随巡目走：
    # 早巡 p 都高，logit 差被拉大；晚巡两者都接近下限，差会收窄。
    #
    # **2026-12-12 02:18 幂平均之后这个点从 6.7 涨到约 9.9**，上界跟着放宽。
    # 不是刻度坏了：`SPEED_SCALE` 的锚点用的是**典型 eff**（`ratio = 1` 的点，
    # 不随基准变），而这里是**真实 eff**（12 → 8）。0 向听基准 6 → 4.8 让
    # `prob(0, 8, ·)` 抬高 19%，「从 1 向听降到听牌」的真实收益本来就被旧表
    # 低估了 15%，抬高是修正的应有之义。副作用是 `d_speed` 整体变大 → 副露变多
    # （实测 0.331 → 0.435），见 `开发记录.md` 0.9.170/0.9.171。
    check("1→0 在 4~12 的量级（随巡目变，含早巡）",
          3.5 <= winrate.speed_delta(1, 12, 0, 8, 5) <= 12.0, True)
    check("反向（听牌 → 1 向听）为负",
          winrate.speed_delta(0, 8, 1, 12, 5) < 0, True)
    check("同向听同枚数为 0", winrate.speed_delta(2, 10, 2, 10, 5), 0.0)
    # logit 夹紧：p = 0 那一格不能炸
    check("logit(0) 有限", winrate.logit(0.0) == winrate.logit(winrate.P_EPS), True)
    check("logit(1) 有限", winrate.logit(1.0) == winrate.logit(1.0 - winrate.P_EPS), True)

    print("\n== speed_gain：turn 决定口径 ==")
    check("不传 turn → 旧向听档 4.0", meld.speed_gain(1, 0), 4.0)
    check("传 turn → 和率口径（不再是 4.0）",
          round(meld.speed_gain(1, 0, eff_before=12, eff_after=8, turn=5), 6)
          != 4.0, True)
    close("传 turn 与 speed_delta 一致",
          meld.speed_gain(1, 0, eff_before=12, eff_after=8, turn=5),
          winrate.speed_delta(1, 12, 0, 8, 5))
    winrate.configure(cfg=cfg(meld_speed=False))
    check("meld_speed=0 → 回旧口径（4.0 + 待牌质量 1.2）",
          meld.speed_gain(1, 0, eff_before=12, eff_after=8, turn=5), 5.2)
    winrate.configure(cfg=cfg())

    # ── 打牌层 ────────────────────────────────────────────────────

    print("\n== score_option：和率那一项 ==")


    def opt(**kw):
        base = dict(tile=0, shanten=1, effective=10, is_drawn=False, win_p=0.3,
                    n_dora=0, is_red=False, tile_kind=0, kind_n=-1, danger=(),
                    shape=0.0, yaku=0.0, value=0.0)
        base.update(kw)
        return SimpleNamespace(**base)


    #: `shanten` / `shanten_std` 清零：`opt()` 带 `shanten=1`，而 2026-12-13 起
    #: `Weights()` 默认 `shanten=2.0`，会把基准分扣成 −2.0，和被测的和率项混在一起。
    w0 = Weights(eff=0.0, winrate=0.0, kind=(0.0,) * 16, kind_n=(0.0,) * 10,
                 struct=0.0, yaku=0.0, safety=0.0, tsumogiri=0.0,
                 dora=(0.0,) * 16, red=0.0,
                 shanten=0.0, shanten_std=0.0)
    w8 = Weights(eff=0.0, winrate=8.0, kind=(0.0,) * 16, kind_n=(0.0,) * 10,
                 struct=0.0, yaku=0.0, safety=0.0, tsumogiri=0.0,
                 dora=(0.0,) * 16, red=0.0,
                 shanten=0.0, shanten_std=0.0)
    close("winrate 项 = 权重 × 和率", score_option(opt(), w8), 2.4)
    close("权重 0 → 不加", score_option(opt(), w0), 0.0)
    close("和率高的分更高",
          score_option(opt(win_p=0.5), w8) - score_option(opt(win_p=0.2), w8), 2.4)
    check("winrate 非零就不算纯牌效",
          Weights(kind=(0.0,) * 16, kind_n=(0.0,) * 10, eff=0.0,
                  winrate=1.0).is_pure_eff(), False)

    # ── 立直层 ────────────────────────────────────────────────────

    #: 1m2m3m 4m5m6m 7m8m9m 1p1p 2s3s + 东（宣言牌）。打东之后听 1s / 4s。
    #: 4 张一（1.601）+ 4 张四（0.913）= **10.056** 枚加权（15 档表，2026-12-09 22:1x）。
    _TWO_SIDED = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 19, 20, 27]


    def _state():
        return SimpleNamespace(
            me=0, hand=list(_TWO_SIDED), need=4,
            river=[[], [], [], []], discarded_ever=[],
            all_seen=lambda: [], my_counts=lambda: counts_of(_TWO_SIDED),
            #: `remaining_tiles` 判字牌 kind 要这两个；无宝牌。
            seat_wind=lambda p: 27, round_wind=lambda: 27, dora_markers=[],
        )


    print("\n== 立直：够宽之后算期望 ==")
    #: **2026-12-09 23:36 起 `extra_han` 默认 0.70。** 这一节钉的是「不含 extra_han
    #: 的纯荣和 EV」，所以显式传 0；新默认的行为在 `test_riichi.py` 那边钉。
    riichi.configure(cfg=riichi.RiichiConfig(enabled=True, extra_han=0.0,
                                             tsumo_share=0.0))
    check("2 番 30 符（2,000 → 3,900）放行",
          riichi.should_riichi(_state(), 27, 2, 30), True)
    check("4 番 30 符（7,700 → 8,000）放行",
          riichi.should_riichi(_state(), 27, 4, 30), True)
    # 满贯立直还是满贯：gain = 0，纯亏一根棒子
    check("4 番 50 符（满贯 → 满贯）拦下",
          riichi.should_riichi(_state(), 27, 4, 50), False)
    # 无役：不立就只能自摸，必立
    check("无役放行（不立直和不了）",
          riichi.should_riichi(_state(), 27, 0, 0), True)
    riichi.configure(cfg=riichi.RiichiConfig(enabled=True, use_winrate=False,
                                             extra_han=0.0, tsumo_share=0.0))
    check("use_winrate=False → 满贯听牌照立（旧口径）",
          riichi.should_riichi(_state(), 27, 4, 50), True)
    riichi.configure(cfg=riichi.RiichiConfig(enabled=True))

    print("\n== 打牌层速度权重：discard_w 与 eff 互斥 ==")
    #: **2026-12-10 22:5x（0.9.139）**。0.9.33 的约定是 `discard` 开着时速度维由和率
    #: 承担、`eff` 置 0。那条路原来走 `act.WINRATE_DISCARD_W` 这个模块常量，所以
    #: 「这一席 8.0、那一席 12.0」写不出来；想绕去扫 `Weights.eff` 也不行（被清零，
    #: 40 场冒烟四档逐位相同才暴露）。提成字段之后这里钉四件事。
    from mjbot import act

    _dw = winrate.WinRateConfig().discard_w
    check("出厂 discard_w = 17.6257（v1.1.2 fixed-offset 重标）", _dw, 17.6257)
    #: **2026-12-12 11:3x：用户定默认开。** 依据不是战绩——0.9.207（8,000 半场、
    #: `discard_w` 6/8/10/12）四档两两 |t| 全 < 2；0.9.208（两组 3:1）显示开关对
    #: 自身战绩无可测差异。开它的理由是「引入变量换灵活性 + 线上 winrate 更可能
    #: 是多数派」。
    check("出厂 discard = True", winrate.WinRateConfig().discard, True)
    #: 这条单独钉死：`_CFG` 是显式构造的，**只改字段默认值会静默不生效**——
    #: `_flag` 那句 `default=` 才是真正的出口。
    check("进程级默认也是 True（不是只改了字段）",
          winrate.current().discard, True)
    #: 出厂档下速度维由和率承担：`eff` 置 0、`winrate` 给 `discard_w`。
    _sw = act._speed_weights(Weights())
    check("出厂档下 eff 置 0", _sw.eff, 0.0)
    check("出厂档下 winrate = discard_w", _sw.winrate, _dw)
    #: **2026-12-12 22:5x：`plan.speed` 的调节从 `eff` 迁到 `winrate`。**
    #: 此前 `_plan_weights` 把它乘在 `eff` 上、而 `_speed_weights` 无条件把 `eff`
    #: 置 0——planner 的速度分量在默认档下**从来没生效过**。这几条钉住新行为。
    #: 用 `OPEN_PLAN` 当底：它的 `gain_dahai = 1.0`，所以期望值就是 `speed` 本身。
    from dataclasses import replace as _repl

    from mjbot import planner as _pl

    check("plan=None 时和旧行为逐位相同",
          (act._speed_weights(Weights()).eff, act._speed_weights(Weights()).winrate),
           (0.0, _dw))
    check("speed=1.0 恒等",
          act._speed_weights(Weights(), _repl(_pl.OPEN_PLAN, speed=1.0)).winrate, _dw)
    _lo = act._speed_weights(Weights(), _repl(_pl.OPEN_PLAN, speed=0.8))
    _hi = act._speed_weights(Weights(), _repl(_pl.OPEN_PLAN, speed=1.4))
    check("speed<1（落后、该凶）降低和率权重", round(_lo.winrate, 3), round(_dw * 0.8, 3))
    check("speed>1（领先、该稳）抬高和率权重", round(_hi.winrate, 3), round(_dw * 1.4, 3))
    check("两条路都把 eff 置 0（速度维由和率承担）",
          (_lo.eff, _hi.eff), (0.0, 0.0))
    #: **2026-12-12 23:5x 退回。** `eff` 恢复那条腿（`plan.speed` 乘上去、
    #: `_GOAL_HEAVY_EFF` 压档）两批 group 4（各 600 种子）测下来 |t| < 0.7、
    #: 方向还一致偏负，已撤掉，`_GOAL_HEAVY_EFF` 常量也删了。见 `_speed_weights`。
    from types import SimpleNamespace as _NS

    _gp = _repl(_pl.OPEN_PLAN, hard=True,
                goals=(_NS(place=3, ron_pass=9000),))
    check("最后一局要满贯也不碰 eff（那条腿已废弃）",
          act._speed_weights(Weights(), _gp).eff, 0.0)
    winrate.configure(cfg=winrate.WinRateConfig(discard=True,
                                                speed_from_plan=False))
    check("speed_from_plan=False 是纯 A/B 出口：winrate 恒为 discard_w",
          act._speed_weights(Weights(),
                             _repl(_pl.OPEN_PLAN, speed=0.8)).winrate, _dw)
    winrate.configure(cfg=winrate.WinRateConfig(discard=True, discard_w=12.0))
    check("discard_w=12 生效", act._speed_weights(Weights()).winrate, 12.0)
    winrate.configure(cfg=winrate.WinRateConfig(discard=False))
    check("discard=False 时 eff 原样保留",
          act._speed_weights(Weights(eff=0.2)).eff, 0.2)
    check("discard=False 时 winrate 项恒为 0",
          act._speed_weights(Weights()).winrate, 0.0)
    check("discard=False 时 plan.speed 也不碰 eff（早退在前）",
          act._speed_weights(Weights(eff=0.2),
                             _repl(_pl.OPEN_PLAN, speed=0.8)).eff, 0.2)
    #: 恢复出厂配置，别把后面的测试留在非默认档。
    winrate.configure(cfg=winrate.WinRateConfig())
    check("恢复出厂后 discard = True", winrate.current().discard, True)

    print(f"\n{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
