"""审计「旋钮」出口：哪些配置字段设不进去、或者设错了地方。

    python tools/check/audit_knobs.py            # 报告
    python tools/check/audit_knobs.py --strict   # 有缺陷就非零退出（run_tests 用）

## 它在盯什么

2026-12-10 晚连着撞到三件同源事故：

1. `Weights.eff` —— 字段读得到、赋值也生效，但 `act._speed_weights` 在
   `WinRateConfig.discard=True` 时把它 `replace` 成 0。四档扫参跑出**逐位相同**
   的四组数据才发现（0.9.139）。
2. `act.WINRATE_DISCARD_W` —— 根本不是配置字段，是个模块常量，扫参工具看不见。
   已提成 `WinRateConfig.discard_w`（0.9.139）。
3. `ValueConfig` —— 字段齐全、`configure()` 也有，但 `simple.py --set` 和
   `quad._build` 的归位表里都没有它，只有 `MJ_VALUE` 环境变量。

共同点不是谁写错了，是**没有东西在检查**。查的是静态可查的那部分：

- **顺序一致性**：`run_env.SEAT_KEYS`（座位级元组的顺序）必须和
  `knobs.SEAT_ORDER`（归位表的顺序）逐位相同。差一位 = 四个配置全串味，
  而且不报错、不崩，只是数据变成垃圾。
- **单一来源**：两个扫参工具都得从 `knobs` 拿归位结果，不许再各写一份
  `if/elif` 链。那份链曾经有两份（0.9.139 给了 quad 加 `winrate_names`，
  baseline 那边忘了）。
- **重名字段**：同一字段名出现在多个配置类里，裸写就有歧义。这是唯一会**静默**
  出错的形态——`enabled` 在 7 个类里都有，以前 `--set enabled=false` 会落给
  `MeldConfig` 而不报错。
- **死字段**：除 dataclass 定义外，`mjbot/` 里一次都没被读过。

## 它查不出的

**读得到 ≠ 生效。** `Weights.eff` 完全读得到、赋值也生效，但被上游清零。这一层
静态查不出来。**2026-12-14（0.9.229）起连冒烟也查不出**：线上每半庄随机
`speed_weight` 1.35~1.80，四档逐位相同已不可能复现，冒烟只能证明跑得完。所以
`--strict` 绿了**不代表**旋钮都是活的，只代表都有入口。

## 口径

「死字段」用 `ast.Attribute` 的 Load 统计，同名字段跨类合并计数（静态分不清
`w.safety` 里的 `w` 是哪个类），所以是**宽松上界**：有读取就一定不算死，
没读取则可能在 dict key 或 `getattr` 里被用到。
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MJ = ROOT / "mjbot"
BASE = ROOT / "tools" / "check" / "simple.py"
QUAD = ROOT / "tools" / "tune" / "quad.py"
RUN_ENV = ROOT / "tools" / "game" / "run_env.py"

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

import knobs  # noqa: E402  （registry 是惰性的，这里不会拉起 mjbot）


def _is_dc(node: ast.ClassDef) -> bool:
    for d in node.decorator_list:
        t = d.func if isinstance(d, ast.Call) else d
        if isinstance(t, ast.Name) and t.id == "dataclass":
            return True
    return False


def _fname(n: ast.AnnAssign) -> str | None:
    t = n.target
    return t.id if isinstance(t, ast.Name) else None


def config_classes() -> dict[str, list[str]]:
    """`{类名: [字段名…]}`，只收**配置类**。

    判据是 `configure()` 的签名注解：`def configure(*, cfg: Weights | None = None)`
    里出现过的 dataclass 才算。`TableView` / `DiscardOption` 这些运行时结构没有
    `configure()`，收进来只会稀释信号（25 个 dataclass 里有 16 个是这种）。
    """
    out: dict[str, list[str]] = {}
    for p in sorted(MJ.glob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        dcs: dict[str, list[str]] = {}
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and _is_dc(node):
                fs = [f for f in (_fname(n) for n in node.body
                                  if isinstance(n, ast.AnnAssign)) if f]
                if fs:
                    dcs[node.name] = fs
        if not dcs:
            continue
        named: set[str] = set()
        for node in tree.body:
            if not (isinstance(node, ast.FunctionDef) and node.name == "configure"):
                continue
            for sub in ast.walk(node.args):
                if isinstance(sub, ast.Name):
                    named.add(sub.id)
                elif isinstance(sub, ast.Attribute):
                    named.add(sub.attr)
        for c in dcs:
            if c in named:
                out[c] = dcs[c]
    return out


def reads(known: set[str]) -> tuple[dict[str, int], dict[str, int]]:
    """`({字段: 读取次数}, {字段: 关键字构造次数})`，只数 `mjbot/` 内部。"""
    rd: dict[str, int] = {k: 0 for k in known}
    kw: dict[str, int] = {k: 0 for k in known}
    for p in sorted(MJ.glob("*.py")):
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and node.attr in known:
                if isinstance(node.ctx, ast.Load):
                    rd[node.attr] += 1
            elif isinstance(node, ast.keyword) and node.arg in known:
                kw[node.arg] += 1
    return rd, kw


def seat_keys() -> tuple[str, ...]:
    """`run_env.SEAT_KEYS` 的字面值。用 ast 读，不 import（那会拉起整个引擎）。"""
    tree = ast.parse(RUN_ENV.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id == "SEAT_KEYS":
                return tuple(ast.literal_eval(node.value))
    raise SystemExit(f"{RUN_ENV} 里找不到 SEAT_KEYS")


def uses_knobs(path: Path) -> bool:
    """这个工具是不是从 `knobs` 取归位结果。"""
    return "knobs." in path.read_text(encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true", help="有缺陷就非零退出")
    ns = ap.parse_args()

    classes = config_classes()
    known = {f for fs in classes.values() for f in fs}
    rd, kw = reads(known)
    bad: list[str] = []

    order = knobs.SEAT_ORDER
    sk = seat_keys()

    print(f"配置类 {len(classes)} 个、字段 {sum(len(v) for v in classes.values())} 个；"
          f"归位表 {len(order)} 个座位键")
    print()

    print("## 一、出口（单一来源：`tools/game/knobs.py` 的 `_SPEC`）")
    print()
    print(f"{'座位键':<12}{'模块':<12}{'类':<20}{'字段':>5}")
    print("-" * 51)
    for key in order:
        mod = knobs._SPEC[key]
        cls = knobs.registry()[key].__name__
        n = len(classes.get(cls, ()))
        print(f"{key:<12}{mod:<12}{cls:<20}{n:>5}")
    print()
    for p in (BASE, QUAD):
        ok = uses_knobs(p)
        print(f"  {p.name:<14}{'走 knobs [OK]' if ok else '**自己一份表 [NG]**'}")
        if not ok:
            bad.append(f"{p.name} 没走 knobs")
    print()

    print("## 二、顺序一致性（`run_env.SEAT_KEYS` vs `knobs.SEAT_ORDER`）")
    print()
    if tuple(order) == sk:
        print(f"  逐位一致 [OK]（{len(sk)} 个：{', '.join(sk)}）")
    else:
        print("  **不一致 [NG]**")
        print(f"    run_env : {sk}")
        print(f"    knobs   : {tuple(order)}")
        bad.append("SEAT_KEYS 与 knobs.SEAT_ORDER 顺序不一致")
    print()

    print("## 三、跨类重名字段（裸写有歧义，要写 `配置.字段`）")
    print()
    owner: dict[str, list[str]] = {}
    for c, fs in classes.items():
        for f in fs:
            owner.setdefault(f, []).append(c)
    dup = {f: cs for f, cs in owner.items() if len(cs) > 1}
    if dup:
        print(f"{'字段':<18}出现在")
        print("-" * 51)
        for f, cs in sorted(dup.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            print(f"{f:<18}{len(cs)} 个：{', '.join(sorted(cs))}")
        print()
        print("  （这一栏不是错误——`knobs` 会要求写前缀。列出来是让人知道哪些字段名")
        print("   不能裸写，以及为什么 `--set enabled=false` 现在会报错。）")
    else:
        print("  （无）")
    print()

    print("## 四、从未被读取的字段")
    print()
    dead = [(c, f) for c, fs in sorted(classes.items()) for f in fs
            if rd[f] == 0 and kw[f] == 0]
    if dead:
        for c, f in dead:
            print(f"  {c}.{f}")
        bad.extend(f"{c}.{f} 从未被读取" for c, f in dead)
    else:
        print("  （无）")
    print()

    if ns.strict and bad:
        print(f"[strict] {len(bad)} 项：")
        for b in bad:
            print(f"  - {b}")
        return 1
    if bad:
        print(f"[注意] {len(bad)} 项，加 --strict 会非零退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
