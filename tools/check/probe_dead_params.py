#!/usr/bin/env python3
"""扫 `mjbot` 里所有 `@dataclass` 配置字段，数它们在源码里被读了几次。

    python tools/check/probe_dead_params.py            # 只看 0 次 / 1 次
    python tools/check/probe_dead_params.py --all      # 全量列出

## 为什么要有它

「过渡变量」最硬的判据是**没人读**。一个字段还挂在 dataclass 上、文档里也写着，
但代码里没有任何一处 `cfg.xxx`——那它就是历史残留，删掉不影响行为（`run_tests`
+ `baseline 150 off/all` 逐位不变就是证明）。

这里数的是**属性访问**，不是字符串出现：注释里提到名字不算读，`replace(cfg, x=1)`
那种关键字构造也不算。所以它只能抓「完全没人读」的那一类，抓不到「读了但读出来
永远走同一个分支」——后者得靠人看。

## 口径

* 只统计 `mjbot/*.py`。`tools/` 与 `tests/` 单独列一栏：**只在那边读**说明它是
  标定或测试的抓手，不一定是死参数。
* 访问形态只认「点 + 字段名」后面不接标识符字符（避免 `xxx.y` 命中 `xxx.yy`）。
* 字段定义行本身（`name: int = 3`）不算。

## 输出

三档：

* `dead`：`mjbot` 里 0 次、`tools`/`tests` 也 0 次 → **删**
* `tool-only`：`mjbot` 里 0 次，但 `tools` 或 `tests` 读 → 人工判断（多半是标定抓手）
* `rare`：`mjbot` 里只有 1~2 次 → 看那两处是不是「历史分支」
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BOT = ROOT / "mjbot"
TOOLS = ROOT / "tools"
TESTS = ROOT / "tests"


def _sources(root: Path) -> dict[str, str]:
    if not root.exists():
        return {}
    out = {}
    for f in root.rglob("*.py"):
        try:
            out[str(f.relative_to(ROOT))] = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
    return out


def _config_fields(src: str, path: str) -> list[tuple[str, str, str]]:
    """`[(字段名, 类名, 定义处)]`。只收有默认值的 `AnnAssign`。"""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        #: 只认 `@dataclass`（`@dataclass(frozen=True)` 也算）。
        is_dc = any(
            (isinstance(d, ast.Name) and d.id == "dataclass")
            or (isinstance(d, ast.Attribute) and d.attr == "dataclass")
            or (isinstance(d, ast.Call)
                and ((isinstance(d.func, ast.Name) and d.func.id == "dataclass")
                     or (isinstance(d.func, ast.Attribute)
                         and d.func.attr == "dataclass")))
            for d in node.decorator_list
        )
        if not is_dc:
            continue
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                out.append((stmt.target.id, node.name, f"{path}:{stmt.lineno}"))
    return out


def _count(name: str, corpus: dict[str, str]) -> tuple[int, list[str]]:
    """`name` 被读的次数和位置。只认「点 + 字段名」且后面不接标识符字符。"""
    pat = re.compile(r"\." + re.escape(name) + r"(?![A-Za-z0-9_])")
    total = 0
    where: list[str] = []
    for path, src in corpus.items():
        for i, line in enumerate(src.splitlines(), 1):
            hits = len(pat.findall(line))
            if hits:
                total += hits
                if len(where) < 4:
                    where.append(f"{path}:{i}")
    return total, where


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    show_all = "--all" in sys.argv[1:]

    bot_src = _sources(BOT)
    tool_src = _sources(TOOLS)
    test_src = _sources(TESTS)

    rows = []
    for path, src in bot_src.items():
        for name, cls, where in _config_fields(src, path):
            n_bot, w_bot = _count(name, bot_src)
            n_tool, _ = _count(name, tool_src)
            n_test, _ = _count(name, test_src)
            rows.append((name, cls, where, n_bot, n_tool, n_test, w_bot))

    dead = [r for r in rows if r[3] == 0 and r[4] == 0 and r[5] == 0]
    tool_only = [r for r in rows if r[3] == 0 and (r[4] or r[5])]
    rare = [r for r in rows if r[3] in (1, 2)]

    def show(title: str, items, note: str) -> None:
        print(f"\n## {title}（{len(items)}）")
        print(f"\n{note}\n")
        if not items:
            print("（无）")
            return
        print("| 字段 | 类 | 定义 | mjbot | tools | tests | 读的位置 |")
        print("|---|---|---|---|---|---|---|")
        for name, cls, where, nb, nt, ns, wb in items:
            print(f"| `{name}` | {cls} | {where} | {nb} | {nt} | {ns} | "
                  f"{'、'.join(wb) if wb else '—'} |")

    show("dead：mjbot / tools / tests 全都没读", dead,
         "**可以直接删。** 删完跑 `run_tests` + `baseline 150 off` + `150 all`，"
         "三者逐位不变就是证明。")
    show("tool-only：只有 tools/tests 读", tool_only,
         "多半是标定 / 测试的抓手（`fit_*.py` 会 `replace(cfg, 参数=...)`）。"
         "**不要直接删**——先确认那个工具还需不需要。")
    show("rare：mjbot 里只读 1~2 次", rare,
         "看那两处是不是「历史分支」。只读一次、而且那一次是 `if cfg.xxx:` 的，"
         "要重点查：它可能是加了之后一直没用上的开关。")

    print(f"\n共扫 {len(rows)} 个配置字段，来自 {len(bot_src)} 个文件。")
    print("注：这里数的是**属性访问**，注释里提到不算。它抓不到「读了但永远走"
          "同一分支」，那类要人看。")
    if show_all:
        print("\n## 全量\n")
        print("| 字段 | 类 | 定义 | mjbot | tools | tests |")
        print("|---|---|---|---|---|---|")
        for name, cls, where, nb, nt, ns, _wb in sorted(rows, key=lambda r: (r[3], r[0])):
            print(f"| `{name}` | {cls} | {where} | {nb} | {nt} | {ns} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
