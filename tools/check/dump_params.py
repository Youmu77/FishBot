"""把所有参数类的默认值打印一遍，用来和文档对账。

文档写的是「应该是多少」，代码写的是「实际是多少」，两边会漂——0.9.23 那次
`DEFAULT_WEIGHTS` 和 `Weights()` 手抄了两份就是例子。这个脚本只读，不改任何东西。

    python tools/check/dump_params.py
"""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot import meld, potential, riichi, rule, scope, style, value   # noqa: E402


def dump(name: str, cls, skip: tuple[str, ...] = ()) -> None:
    """打一个 dataclass 的所有字段默认值。"""
    print(f"\n── {name}（{cls.__module__}.{cls.__name__}）")
    inst = cls()
    for f in dataclasses.fields(cls):
        if f.name in skip:
            continue
        v = getattr(inst, f.name)
        if isinstance(v, tuple) and len(v) > 6:
            body = ", ".join(f"{x:g}" if isinstance(x, (int, float)) else str(x)
                             for x in v)
            print(f"  {f.name:<28} ({len(v)} 格) {body}")
        else:
            print(f"  {f.name:<28} {v!r}")


def main() -> int:
    print("=" * 78)
    print("参数对账：代码里的实际默认值")
    print("=" * 78)

    dump("Weights（切牌打分）", rule.Weights)
    print(f"\n  DEFAULT_WEIGHTS 与 Weights() 相同？ "
          f"{rule.DEFAULT_WEIGHTS == rule.Weights()}")
    print(f"\n  DEFAULT_KIND_WEIGHTS ({len(rule.DEFAULT_KIND_WEIGHTS)} 格)")
    print("   " + ", ".join(f"{x:g}" for x in rule.DEFAULT_KIND_WEIGHTS))
    print(f"\n  DEFAULT_KIND_N_WEIGHTS ({len(rule.DEFAULT_KIND_N_WEIGHTS)} 格)")
    print("   " + ", ".join(f"{x:g}" for x in rule.DEFAULT_KIND_N_WEIGHTS))
    print(f"\n  BASELINE_WEIGHTS = {rule.BASELINE_WEIGHTS}")

    dump("RiichiConfig（立直判据）", riichi.RiichiConfig)
    dump("ValueConfig（和了期望 / V 路径的 hand_value）", value.ValueConfig)
    dump("MeldConfig（副露 V 路径）", meld.MeldConfig)
    dump("PotentialConfig（役种潜力）", potential.PotentialConfig)
    dump("ScopeConfig（攻守档位）", scope.ScopeConfig)
    dump("StyleConfig（牌风）", style.StyleConfig)

    print("\n── act.py 里的大明杠常量（不是 dataclass）")
    from mjbot import act
    for k in ("_W_OPEN", "_W_SPEED", "_K_FAR"):
        print(f"  {k:<28} {getattr(act, k)}")

    print("\n── 环境变量开关（现在这个 shell 里设了哪些）")
    import os
    got = sorted(f"{k}={v}" for k, v in os.environ.items()
                 if k.startswith(("MJ_", "MJBOT_")))
    print("  " + ("\n  ".join(got) if got else "（一个都没设）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
