"""座位级配置：`SEAT_KEYS` 里的每个键都得真的推得动全局。

    python tests/test_seat_cfg.py

## 为什么专门测这一条

2026-12-09 一天里踩了两次同一个坑：`winrate` 和 `planner` 都是「模块有
`configure`、但 `SEAT_KEYS` 里没有」，于是 `apply_seat_cfg` 推不动它们，
四个座位共用同一个进程级全局。

后果不是报错，是**静默失真**：`off` 组带着 `all` 组的和率表往下跑，2v2 的
对照组是假的，而所有指标看上去都很正常。加这个文件是为了把「表里有键」和
「真推得动」绑在一条测试上——以后再加模块，忘了加 apply 就红在这里。
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "game"))

import run_env
from mjbot import (meld, planner, potential, riichi, rule, scope, style,
                   winrate)
from mjbot.meld import MeldConfig
from mjbot.planner import PlanConfig
from mjbot.potential import PotentialConfig
from mjbot.riichi import RiichiConfig
from mjbot.rule import Weights
from mjbot.scope import ScopeConfig
from mjbot.style import StyleConfig
from mjbot.winrate import WinRateConfig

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


#: 每个带 `enabled` 的键：造配置 / 从全局读回 / 它的默认值。
#:
#: 「造配置」用的值一律是 `not 默认`。于是 apply 没接上时读回来还是默认值，
#: 和期望的 `not 默认` 不等，断言就红了——不需要额外写「应该变了」的判断。
_PROBES = {
    "meld": (lambda v: MeldConfig(enabled=v),
             lambda: meld.current().enabled, MeldConfig().enabled),
    "scope": (lambda v: ScopeConfig(enabled=v),
              lambda: scope.current().enabled, ScopeConfig().enabled),
    "style": (lambda v: StyleConfig(enabled=v),
              lambda: style.current().enabled, StyleConfig().enabled),
    "riichi": (lambda v: RiichiConfig(enabled=v),
               lambda: riichi.current().enabled, RiichiConfig().enabled),
    "winrate": (lambda v: WinRateConfig(enabled=v),
                lambda: winrate.current().enabled, WinRateConfig().enabled),
    "planner": (lambda v: PlanConfig(enabled=v),
                lambda: planner.current().enabled, PlanConfig().enabled),
}


def test_every_key_reaches_the_global():
    print("\n【SEAT_KEYS 每个键都推得动】")
    for key in _PROBES:
        check(f"{key} 在 SEAT_KEYS 里", key in run_env.SEAT_KEYS, True)

    for key, (make, read, default) in _PROBES.items():
        run_env.apply_seat_cfg({})
        check(f"{key} 空配置后回默认", read(), default)
        want = not default
        run_env.apply_seat_cfg({key: make(want)})
        check(f"{key} 推得动（改全局）", read(), want)

    # potential 没有 enabled：它是纯数值表，拿一个不会撞上默认值的数做记号。
    check("potential 在 SEAT_KEYS 里", "potential" in run_env.SEAT_KEYS, True)
    run_env.apply_seat_cfg({"potential": PotentialConfig(yakuhai_triplet=1.25)})
    check("potential 推得动", potential.current().yakuhai_triplet, 1.25)


def test_no_leak_between_seats():
    """一个座位开过的东西，下一个座位不许继承——这是「防串味」的全部意义。"""
    print("\n【座位之间不串味】")
    for key, (make, read, default) in _PROBES.items():
        run_env.apply_seat_cfg({key: make(not default)})
        check(f"{key} 先推到 {not default}", read(), not default)
        # 老写法：三元组，只写了 meld/scope/style
        run_env.apply_seat_cfg((None, None, None))
        check(f"{key} 3 元组之后回默认（不串味）", read(), default)
        # 新写法：dict，没写这个键
        run_env.apply_seat_cfg({key: make(not default)})
        run_env.apply_seat_cfg({"meld": None})
        check(f"{key} dict 缺键之后回默认（不串味）", read(), default)

    # 反过来确认「显式给的」不会被默认值盖掉
    run_env.apply_seat_cfg({"planner": PlanConfig(enabled=True),
                            "winrate": WinRateConfig(enabled=False)})
    check("同时给两个键：planner", planner.current().enabled, True)
    check("同时给两个键：winrate", winrate.current().enabled, False)


def _restore():
    """测试改的是进程级全局，跑完得还回去——不然同进程后面的测试会看到假的默认值。"""
    run_env.apply_seat_cfg({})
    potential.configure(cfg=PotentialConfig())


def teardown_function():
    """pytest 的 xunit 钩子：**每个测试函数之后**调一次 `_restore()`。

    2026-12-11 18:4x 发现：`_restore()` 原来只写在 `__main__` 的 `finally`
    里，pytest 单进程连跑 25 个文件时走不到那条路。于是
    `test_rule_defaults_are_not_frozen` 末尾留下的全零 `weights` 泄漏给同进程
    后面的 `test_style.py::test_wiring`，报「不带 state 时不动 kind」——
    而 `run_tests.py` 是每文件独立进程，永远看不到这个失败。

    `python tests/test_seat_cfg.py` 那条仍由 `__main__` 的 `finally` 收尾，
    这个钩子只在 pytest 下起作用。
    """
    _restore()


# ── weights：2026-12-10 18:5x 加进 SEAT_KEYS ──
#
# 它没有 `enabled` 那种布尔开关，所以进不了 `_PROBES`（那边靠「造 `not 默认`」
# 来验，weights 的默认是一整张表）。单独写，验四件事：
#   1. 键在表里、真推得动；
#   2. **出厂值不被改**（`DEFAULT_WEIGHTS` 和 `current()` 是两份，别合并）；
#   3. 缺键时回出厂（防串味），元组写法的第 8 位也认；
#   4. `rule` 那五个函数的默认参数是**现取 `current()`**，不是定义时的快照。

def test_weights_reaches_the_global():
    print("\n【weights：执行器权重也进座位级】")
    check("weights 在 SEAT_KEYS 里", "weights" in run_env.SEAT_KEYS, True)

    run_env.apply_seat_cfg({})
    check("空配置后 current 就是出厂值", rule.current(), rule.DEFAULT_WEIGHTS)

    run_env.apply_seat_cfg({"weights": Weights(yaku=0.140)})
    check("weights 推得动（改全局）", rule.current().yaku, 0.140)
    #: **出厂值不能跟着动。** 否则 `reset()` 就没得回，而且
    #: `test_weights.py` 那条「`DEFAULT_WEIGHTS` 与 `Weights()` 一致」会假红。
    check("  出厂值没被改", rule.DEFAULT_WEIGHTS.yaku, Weights().yaku)

    run_env.apply_seat_cfg({})
    check("缺键之后回出厂（不串味）", rule.current().yaku,
          rule.DEFAULT_WEIGHTS.yaku)

    #: 元组写法：`weights` 是第 8 格（`SEAT_KEYS` 的最后一格）。
    run_env.apply_seat_cfg(
        (None, None, None, None, None, None, None, Weights(yaku=0.150)))
    check("8 元组第 8 位也认", rule.current().yaku, 0.150)
    run_env.apply_seat_cfg((None, None, None))
    check("3 元组之后回出厂", rule.current().yaku, rule.DEFAULT_WEIGHTS.yaku)

    #: 整份换（老脚本可能直接给一份 `Weights`）。
    run_env.apply_seat_cfg({"weights": Weights(eff=1.0, yaku=0.0)})
    check("整份换：eff", rule.current().eff, 1.0)
    check("整份换：yaku", rule.current().yaku, 0.0)


def test_rule_defaults_are_not_frozen():
    """`rule` 的函数默认参数必须现取 `current()`。

    **这是这个文件里最值钱的一条。** Python 的默认参数在**定义时**求值，
    所以 `def score_option(o, weights=DEFAULT_WEIGHTS)` 那个 `DEFAULT_WEIGHTS`
    是一份快照——座位级 `configure` 之后它还在用旧的，配置静默失效，而且
    不会报错。0.9.125 那个 `_yaku_progress` 吞 `cfg` 的 bug 就是同一类。
    """
    print("\n【rule 的默认参数现取 current()，不是冻结快照】")
    o = SimpleNamespace(tile=0, shanten=0, effective=10.0, is_drawn=False,
                        n_dora=0, is_red=False, tile_kind=0, kind_n=-1,
                        shape=0.0, yaku=3.0, value=0.0, win_p=0.0,
                        danger=(), keep_safe=0.0)
    zero = dict(eff=0.0, tsumogiri=0.0, dora=(0.0,) * 16, red=0.0, safety=0.0,
                struct=0.0, value=0.0, winrate=0.0, keep=0.0,
                kind=(0.0,) * 16, kind_n=(0.0,) * 10, suit=(0.0, 0.0, 0.0))

    run_env.apply_seat_cfg({"weights": Weights(yaku=1.0, **zero)})
    s1 = rule.score_option(o)                      # 不传 weights
    check("yaku=1.0 时 score_option 不传参 = 3.0", s1, 3.0)

    run_env.apply_seat_cfg({"weights": Weights(yaku=2.0, **zero)})
    s2 = rule.score_option(o)
    check("yaku=2.0 之后跟着变（不是快照）", s2, 6.0)

    run_env.apply_seat_cfg({})
    #: 回出厂之后 `eff` 也回来了，所以这一条要把两项都算上。
    _w0 = rule.DEFAULT_WEIGHTS
    check("回出厂后跟着回去", rule.score_option(o),
          _w0.eff * 10.0 + _w0.yaku * 3.0)

    #: `choose_option` 走的是同一条路。
    run_env.apply_seat_cfg({"weights": Weights(yaku=1.0, **zero)})
    check("choose_option 不传参也认 current()",
          rule.choose_option([o]).tile, 0)
    check("  它给的分和 score_option 一致",
          rule.score_option(o, rule.current()), 3.0)


if __name__ == "__main__":
    try:
        test_every_key_reaches_the_global()
        test_no_leak_between_seats()
        test_weights_reaches_the_global()
        test_rule_defaults_are_not_frozen()
    finally:
        _restore()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    sys.exit(0 if fail == 0 else 1)
