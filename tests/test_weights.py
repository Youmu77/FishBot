"""权重表本身的规矩：默认值只有一份来源，赤宝和宝牌同量级。

盯住三件事：

    1. `DEFAULT_WEIGHTS` 和 `Weights()` 一致——两份手抄的数字必然漂
    2. 赤五和普通宝牌**同量级**（都是一番），赤五允许略微靠 0，不该成倍
    3. `Weights` 是 frozen，调一份不会动到默认

第 1 条是有来历的：2026-12-08 把 `Weights.yaku` 从 0.101 改成 0.515，`DEFAULT_WEIGHTS`
里那份手抄的副本没跟，于是 bot 实际用的还是 0.101，而 784 项测试全绿——因为测试
拿的是 `Weights()`，碰不到那份副本。现在 `DEFAULT_WEIGHTS` 从 `Weights()` 派生，
这条断言就是钉子。

    python tests/test_weights.py
"""

import os
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from types import SimpleNamespace

from mjbot import rule
from mjbot.rule import DEFAULT_WEIGHTS, Weights, score_option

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


def skip(label, why):
    print(f"  --   {label}（跳过：{why}）")


# ── 一、默认值只有一份来源 ==

#: `MJBOT_*` 一旦设了，`DEFAULT_WEIGHTS` 本来就该和 dataclass 默认值不同
_ENV = sorted(k for k in os.environ if k.startswith("MJBOT_"))


def test_single_source():
    print("\n【默认值：dataclass 的字段默认值就是唯一来源】")
    if _ENV:
        skip("DEFAULT_WEIGHTS == Weights()", f"本机设了 {_ENV}")
        return
    check("DEFAULT_WEIGHTS == Weights()", DEFAULT_WEIGHTS, Weights())
    check("派生用的底稿也是 Weights()", rule._BASE_WEIGHTS, Weights())
    check("Weights.menzu 默认 1.1880（v1.1.2 fixed-offset E+sum 重标）",
          Weights().menzu, 1.1880)

    # 逐个字段点名，失败时能直接看出是哪一项漂了
    for name in ("eff", "struct", "yaku", "tsumogiri", "red",
                 "safety", "value"):
        check(f"{name} 一致",
              getattr(DEFAULT_WEIGHTS, name), getattr(Weights(), name))
    for name in ("kind", "kind_n", "suit", "dora"):
        check(f"{name} 一致",
              getattr(DEFAULT_WEIGHTS, name), getattr(Weights(), name))


# ── 二、赤宝和宝牌同量级 ==


def test_red_near_dora():
    print("\n【赤五 vs 宝牌：同是一番，量级该挨着】")
    w = Weights()
    check("`red` 是负的（惜赤）", w.red < 0, True)
    ds = [v for v in w.dora if v]
    check("`dora` 生效的 14 档都是负的（惜宝）", all(v < 0 for v in ds), True)
    check("dora 表实际用到 14 档", len(ds), 14)
    adv = sum(abs(v) for v in ds) / len(ds)

    # 赤五每种只有一张，攒不成对子也做不成本门面子，所以允许比宝牌靠 0 一点；
    # 但「一张赤顶三张宝」那种量级差已经被数据否掉了，这里把上限钉在 2 倍。
    check("|red| 不超过平均 |dora| 的两倍", abs(w.red) <= adv * 2, True)
    check("|red| 不低于平均 |dora| 的三分之一", abs(w.red) >= adv / 3, True)


# ── 三、frozen：调一份不动默认 ==


def test_frozen():
    print("\n【改一份不会动到默认】")
    tweaked = replace(Weights(), red=-9.0, yaku=8.0)
    check("tweaked.red 改到了", tweaked.red, -9.0)
    check("DEFAULT_WEIGHTS.red 没动", DEFAULT_WEIGHTS.red, Weights().red)
    check("DEFAULT_WEIGHTS.yaku 没动", DEFAULT_WEIGHTS.yaku, Weights().yaku)
    try:
        DEFAULT_WEIGHTS.red = 0.0          # type: ignore[misc]
    except Exception:
        check("frozen：赋值抛异常", True, True)
    else:
        check("frozen：赋值抛异常", False, True)


def test_danger_sum():
    """2026-12-17 v1.1.2：多对手 danger 聚合从 max 改 sum。"""
    print("\n【三家 danger 求和】")
    w = Weights(safety=1.0, eff=0.0, value=0.0, struct=0.0, menzu=0.0,
                yaku=0.0, shanten=0.0, shanten_std=0.0, winrate=0.0,
                tsumogiri=0.0, dora=(0.0,) * 16, red=0.0,
                kind=(0.0,) * 16,
                kind_n=(0.0,) * 10, suit=(0.0, 0.0, 0.0))
    o = SimpleNamespace(
        effective=0.0, value=0.0, win_p=0.0, shape=0.0, menzu=0.0,
        yaku=0.0, is_drawn=False, n_dora=0, is_red=False, tile_kind=0,
        kind_n=-1, suit=0, tile=0, danger=(1.0, 2.0, 3.0))
    check("三家 danger 求和（不再取 max）", round(score_option(o, w), 6), -6.0)


if __name__ == "__main__":
    test_single_source()
    test_red_near_dora()
    test_frozen()
    test_danger_sum()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    sys.exit(0 if fail == 0 else 1)
