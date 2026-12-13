"""实验档位（`tools/tune/duel.py::_TIER_LAYERS`）：**只许覆盖 `enabled`**。

    python tests/test_tiers.py

## 为什么单独钉这一条

2026-12-10 21:0x 发现一处口径分裂：`duel._cfg` 把 `tsumo_share` 显式写成
`0.0`（`all+tsumo` 给 0.491），而 `RiichiConfig` 的代码默认是 **0.4733**
（用户 2026-12-10 00:0x 按 16,713 份全量实测拍板：立直和牌 49,512 次、
其中自摸 23,435 次）。与此同时 `baseline.py` / `lineup_2v2.py` /
`cross.py` / `run_env` 全都走默认值。

后果不是报错，是**两个数字不同源**：`baseline.py 150 all` 和 `quad.py` 的
`all` 跑的不是同一个配置，而两边的指标看上去都很正常。`group 4`、2v2、
扫参全都在 `all` 档上，所以那段时间里「基线」和「实验」是两个东西。

## 这一条管什么

档位存在的意义只有一个：**把哪几层的 `enabled` 翻过来**。它一旦开始覆盖
别的字段，就等于在档位里偷偷改参数——那个改动不会出现在任何一方的实验
记录里（`--log` 只记种子，不记配置）。所以除白名单外，每个档位的其余字段
必须等于 dataclass 默认值。

顺带钉住「每个档位名都真能构造」：`_TIER_LAYERS` 和 `_cfg` 之间没有代码级
的强制关系，改了一个忘了另一个只会在跑实验时才炸。
"""

import sys
from dataclasses import fields
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "tools" / "game"))
sys.path.insert(0, str(_ROOT / "tools" / "tune"))

from duel import _TIER_LAYERS, _cfg                       # noqa: E402
from mjbot.meld import MeldConfig                          # noqa: E402
from mjbot.planner import PlanConfig                       # noqa: E402
from mjbot.riichi import RiichiConfig                      # noqa: E402
from mjbot.scope import ScopeConfig                        # noqa: E402
from mjbot.style import StyleConfig                        # noqa: E402
from mjbot.value import ValueConfig                        # noqa: E402
from mjbot.winrate import WinRateConfig                    # noqa: E402

#: `_cfg` 返回的元组长度 = `run_env.SEAT_KEYS` 的格数（9）。
#:
#: 2026-12-11 从 7 改成 9：补了 `value` 格（0.9.141 把 `ValueConfig` 默认翻成开后，
#: 靠 `apply_seat_cfg` 补 `None` 等于「回默认 = 开着」，`duel` 的 `off` 就和
#: `baseline.py 150 off` 不是同一个配置了）。第 7 格仍是 `weights`（给 `None` =
#: `rule.reset()`），第 8 格（下标 8）是 `value`。
_N_TUPLE = 9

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


#: `_cfg` 返回的元组里「第几个位置对应哪个配置类」。
#:
#: 第 4 位是 `potential`，那里一律给 `None`（= 跳过，不碰），所以不参与比较；
#: 第 7 位是 `weights`，给 `None` = `rule.reset()`，同样不参与。
_PARTS = (
    (0, MeldConfig, "meld"),
    (1, ScopeConfig, "scope"),
    (2, StyleConfig, "style"),
    (3, RiichiConfig, "riichi"),
    (5, WinRateConfig, "winrate"),
    (6, PlanConfig, "planner"),
    (8, ValueConfig, "value"),
)

#: 允许覆盖 `enabled` 之外的字段，`(档位, 键, 字段)`。
#:
#: `all-notsumo` 是**唯一**该有的例外：它就是「把 `tsumo_share` 关掉」这个
#: 对照本身，不覆盖这个字段它就没有意义了。
#:
#: `value.deep` 对所有档位放行：它必须跟 `enabled` 一起翻——`baseline.py 150 off`
#: 用的是 `ValueConfig(enabled=False, deep=False)`，这里只关 `enabled` 会多出
#: 一个「deep 开着但 enabled 关」的中间态，和基线又差一格。
_ALLOWED = {
    ("all-notsumo", "riichi", "tsumo_share"),
} | {(name, "value", "deep") for name in _TIER_LAYERS}


def main() -> int:
    print("── 档位定义：每个名字都构造得出来 ──")
    for name in _TIER_LAYERS:
        try:
            cfg = _cfg(name)
        except Exception as exc:                    # noqa: BLE001
            check(f"{name} 构造成功", f"{type(exc).__name__}: {exc}", "无异常")
            continue
        check(f"{name} 构造成功且是 {_N_TUPLE} 元组",
              isinstance(cfg, tuple) and len(cfg) == _N_TUPLE, True)

    print("\n── 档位只许覆盖 `enabled`（其余字段必须等于 dataclass 默认）──")
    extra: list[tuple[str, str, str, object, object]] = []
    for name in _TIER_LAYERS:
        cfg = _cfg(name)
        for idx, cls, key in _PARTS:
            got = cfg[idx]
            if got is None:
                extra.append((name, key, "<整份配置>", None, "不该是 None"))
                continue
            ref = cls()
            for f in fields(cls):
                if f.name == "enabled":
                    continue
                if (name, key, f.name) in _ALLOWED:
                    continue
                a, b = getattr(got, f.name), getattr(ref, f.name)
                if a != b:
                    extra.append((name, key, f.name, a, b))
    check("没有档位私自覆盖非 `enabled` 字段", extra, [])

    print("\n── `tsumo_share`：`all` 必须带真值，对照档才许是 0 ──")
    _default = RiichiConfig().tsumo_share
    check("代码默认是 0.4733（16,713 份全量实测）",
          round(_default, 4), 0.4733)
    for name in _TIER_LAYERS:
        rc = _cfg(name)[3]
        want = 0.0 if name == "all-notsumo" else _default
        check(f"{name} 的 tsumo_share", round(rc.tsumo_share, 6), round(want, 6))

    print("\n── `value`：`off` 侧必须显式关，`all` 侧必须和基线同源 ──")
    #: 和 `baseline.py` 的档位逐字对齐：`all` 用 `ValueConfig()`（默认开、depth 1），
    #: `off` / `meld-only` / `off+plan` 用 `ValueConfig(enabled=False, deep=False)`。
    #: 0.9.141 翻默认时只改了 `baseline.py`，`duel` 这边靠 `None` 补默认，于是
    #: `duel` 的 `off` 实际带着 value depth 1——2026-12-11 补的正是这一格。
    for name in _TIER_LAYERS:
        vc = _cfg(name)[8]
        m, _s, _r, _w, _pl, v = _TIER_LAYERS[name]
        check(f"{name} 的 value.enabled", vc.enabled, bool(v))
        check(f"{name} 的 value.deep", vc.deep, bool(v))

    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
