"""扫一个配置字段的几个值，同种子对照。

    python tools/check/sweep_meld.py 150 open_han_weight 0 0.15 0.23 0.35
    python tools/check/sweep_meld.py 300 route_cost_han_weight 0 0.35
    python tools/check/sweep_meld.py 150 meld_threshold 2.4 2.65 2.9
    python tools/check/sweep_meld.py 150 tanki_middle_scale 0 0.11 --mod value

和 `baseline.py` **同一把尺子**：同样的种子 9700+、同样 12 进程、同样的指标。
报告里那几项是顺位 / 终局点数 / 和率 / 放铳率 / 立直率 / 鸣牌局均。

## `--mod`：能扫两个配置层

- **`--mod meld`**（默认）：`mjbot/meld.py` 的 `MeldConfig`，老用法一字不改。
- **`--mod value`**：`mjbot/value.py` 的 `ValueConfig`。这一层默认是**关的**
  （`MJ_VALUE=1` 才打开），所以 worker 里先设环境变量、再 `configure(enabled=True)`。

  读法要小心：**每一档都带着「value 层已打开」这个前提**，它不是「value 开 vs
  关」的对照，而是「value 开着时，这个字段取这几档」。`deep` / `deep2` 仍按
  import 时的默认值（关），除非外面已经设了 `MJ_VALUE_DEEP=1`。布尔字段传
  `0` / `1` 即可（`dataclass` 不做类型校验，用的是真值）。

  例外：`enabled` 本身不能扫——这个工具固定把它打开，扫它没有意义。

## 什么时候该用它，什么时候不该

**该用**：参数已经有一个「有依据的初值」，想看它在真实对局里往哪边偏、有没有极值。
`open_han_weight` 就是这样定的——人类回归给 0.23，扫出来 0.35 反而回落，
说明这个极值不是「越多越好」的伪效应。

**不该用**：拿它去「找最好的数」。这个对手不防守（`开发记录.md` 0.9.38 第五节），
在它身上扫出来的最优点换对手就未必成立。它的用途是**证伪**（「这个值明显更差」
或「这个方向有极值」），不是**寻优**。

## 噪声

150 场顺位噪声约 ±0.08、300 场约 ±0.06。**单看顺位不够**——四项指标要同向
才算有点东西。150 场那次的 −0.19 在 300 场上只剩 −0.07，就是教训。
"""

from __future__ import annotations

import concurrent.futures as cf
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

import run_env                                             # noqa: E402
from seeds import SEED_BASE, SEED_STEP                     # noqa: E402

WORKERS = 16


def _one(seed: int) -> dict:
    r = run_env.play_one(seed)
    ev = r["events"]
    return {
        "rank": r["ranks"][0],
        "score": r["scores"][0],
        "hora": sum(1 for e in ev if e.get("type") == "hora"
                    and e.get("actor") == 0),
        "deal_in": sum(1 for e in ev if e.get("type") == "hora"
                       and e.get("actor") != 0 and e.get("target") == 0
                       and e.get("tsumo") is not True),
        "reach": sum(1 for e in ev if e.get("type") == "reach_accepted"
                     and e.get("actor") == 0),
        "meld": sum(1 for e in ev if e.get("type") in ("pon", "chi", "daiminkan")
                    and e.get("actor") == 0),
        "kan": sum(1 for e in ev if e.get("type") in ("ankan", "kakan")
                   and e.get("actor") == 0),
        "kyoku": sum(1 for e in ev if e.get("type") == "end_kyoku"),
        "illegal": r["illegal"],
        "errors": len(r["errors"]),
    }


def _init(mod: str, field: str, v) -> None:
    """worker 是全新解释器，配置必须在这里再设一次，否则吃不到父进程的改动。

    Windows 下 `ProcessPoolExecutor` 是 **spawn**：子进程重新 import 一遍主模块，
    父进程里 `configure` 过的全局对象根本不在。所以每一档都得由 initializer 在
    子进程内部自己配。`value` 层还多一步——它默认关着，`VALUE_DEFAULT` 是
    import `mjbot.value` 那一刻按 `MJ_VALUE` 算出来的，环境变量必须在 import 前设好
    （即使 import 链已经把它带进来，后面那次 `configure` 也会覆盖掉，行为和预期一致）。
    """
    if mod == "value":
        from dataclasses import replace

        os.environ["MJ_VALUE"] = "1"
        from mjbot import value

        value.configure(enabled=True, cfg=replace(value.current(), **{field: v}))
    else:
        from mjbot import meld

        meld.configure(**{field: v})


def run(n: int, mod: str, field: str, value) -> dict:
    with cf.ProcessPoolExecutor(max_workers=WORKERS, initializer=_init,
                                initargs=(mod, field, value)) as ex:
        rows = list(ex.map(_one, (SEED_BASE + SEED_STEP * i for i in range(n)),
                           chunksize=2))
    ky = sum(r["kyoku"] for r in rows) or 1
    return {
        "value": value,
        "rank": sum(r["rank"] for r in rows) / n,
        "score": sum(r["score"] for r in rows) / n,
        "hora": sum(r["hora"] for r in rows) / ky,
        "deal_in": sum(r["deal_in"] for r in rows) / ky,
        "reach": sum(r["reach"] for r in rows) / ky,
        "meld": sum(r["meld"] for r in rows) / ky,
        "kan": sum(r["kan"] for r in rows) / ky,
        "illegal": sum(r["illegal"] for r in rows),
        "errors": sum(r["errors"] for r in rows),
    }


def _num(s: str):
    try:
        return int(s)
    except ValueError:
        return float(s)


def _split_mod(argv: list[str]) -> tuple[str, list[str]]:
    """把 `--mod X` / `--mod=X` 摘出来，剩下的按原来的位置参数解析。

    不换 argparse 是为了让老用法的参数错误信息、输出逐字不变。
    """
    mod = "meld"
    rest: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--mod":
            if i + 1 >= len(argv):
                raise SystemExit("--mod 后面要跟 meld 或 value")
            mod = argv[i + 1]
            i += 2
        elif a.startswith("--mod="):
            mod = a.split("=", 1)[1]
            i += 1
        else:
            rest.append(a)
            i += 1
    return mod, rest


def _has_field(mod: str, field: str) -> bool:
    if mod == "value":
        from mjbot.value import ValueConfig

        return hasattr(ValueConfig(), field)
    from mjbot.meld import MeldConfig

    return hasattr(MeldConfig(), field)


def main() -> None:
    mod, argv = _split_mod(sys.argv[1:])
    if mod not in ("meld", "value"):
        raise SystemExit(f"--mod 只能是 meld 或 value，收到 {mod!r}")
    if len(argv) < 3:
        raise SystemExit(__doc__)
    n = int(argv[0])
    field = argv[1]
    if not _has_field(mod, field):
        name = "ValueConfig" if mod == "value" else "MeldConfig"
        raise SystemExit(f"{name} 没有字段 {field!r}")
    if mod == "value" and field == "enabled":
        raise SystemExit("value 的 `enabled` 不能扫：这个工具固定把它打开")
    values = [_num(x) for x in argv[2:]]
    target = f"`{field}`" if mod == "meld" else f"`{field}`（value 层）"
    print(f"{n} 场/档，种子 {SEED_BASE}+{SEED_STEP}k，{WORKERS} 进程，扫 {target}\n")
    print(f"| {field} | 顺位 | 终局点数 | 和率 | 放铳率 | 立直率 | 鸣牌局均 | 杠局均 |")
    print("|---|---|---|---|---|---|---|---|")
    for v in values:
        r = run(n, mod, field, v)
        print(f"| **{v}** | {r['rank']:.2f} | {r['score']:,.0f} | "
              f"{r['hora']:.1%} | {r['deal_in']:.1%} | {r['reach']:.1%} | "
              f"{r['meld']:.3f} | {r['kan']:.3f} |")
        if r["illegal"] or r["errors"]:
            print(f"  ! 非法 {r['illegal']} 次、异常 {r['errors']} 次")


if __name__ == "__main__":
    main()
