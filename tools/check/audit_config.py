#!/usr/bin/env python3
"""扫死参数：配置里定义了、但没有任何地方读取的字段。

    python tools/check/audit_config.py

## 为什么要这个

参数散在八层里（`meld` / `scope` / `style` / `riichi` / `potential` /
`winrate` / `planner` / `rule.Weights`），每层一个 frozen dataclass，字段名
几十上百个。删掉某段逻辑时很容易把「读它的那一行」删了、把字段留在定义里，
于是配置里看着有、调了完全没反应——这类死参数比写错的参数更难发现，因为它
**不报错、也不改变任何行为**。

判定方式：只看**读取**形式 `.字段名`。`configure(字段=...)` 这种「写」不算——
写在 `configure` 里、但没有任何地方 `cfg.字段` 读它，就是标准的死参数
（改它不改变任何行为）。字段名的定义处（`x: float = 0.0`）也不会匹配 `.x`。
"""
from __future__ import annotations

import dataclasses
import importlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main() -> int:
    src = "\n".join(p.read_text(encoding="utf-8")
                    for p in sorted((ROOT / "mjbot").glob("*.py")))
    #: 只看 `mjbot/` 内部怎么用；`tools/` 里的脚本会读配置，那不算产品路径

    mods = sorted(p.stem for p in (ROOT / "mjbot").glob("*.py")
                  if not p.stem.startswith("_"))
    total = 0
    dead_total = 0
    buckets: dict[str, list] = {"配置": [], "数据": []}
    for mod_name in mods:
        try:
            mod = importlib.import_module(f"mjbot.{mod_name}")
        except Exception as exc:                             # noqa: BLE001
            print(f"导入 mjbot.{mod_name} 失败：{exc}")
            continue
        classes = []
        for name, obj in vars(mod).items():
            if isinstance(obj, type) and dataclasses.is_dataclass(obj):
                if obj.__module__ != mod.__name__:
                    continue
                classes.append((name, obj))
        for cls_name, cls in classes:
            fields = dataclasses.fields(cls)
            dead = []
            for f in fields:
                total += 1
                #: 两种读法：`.字段名`，以及鸭子类型约定的
                #: `getattr(o, "字段名", 默认值)`（`safety_gain` 的 `opps`
                #: 就允许测试传精简过的 `SimpleNamespace`，见 `meld.py` 那处）。
                hit = re.search(rf"\.{re.escape(f.name)}\b", src) or re.search(
                    rf"getattr\([^)]*[\"']{re.escape(f.name)}[\"']", src)
                if not hit:
                    dead.append(f.name)
            if dead:
                #: **配置类和数据类要分开看。** 配置字段没人读 = 真死参数（改了
                #: 不改变行为，比写错更难发现）；`*View` / `*Context` 这类数据
                #: 结构没人读 = 冗余，但可能只是给探针或将来用的。
                if cls_name.endswith("Config") or cls_name == "Weights":
                    buckets["配置"].append(
                        (f"mjbot.{mod_name}.{cls_name}", len(fields), dead))
                else:
                    buckets["数据"].append(
                        (f"mjbot.{mod_name}.{cls_name}", len(fields), dead))

    for title in ("配置", "数据"):
        rows = buckets[title]
        n = sum(len(d) for _q, _n, d in rows)
        head = {
            "配置": "## 配置类：{n} 个字段定义了但没有任何地方读——**这是真死参数**，"
                    "改了不改变行为，比写错更难发现",
            "数据": "## 数据类：{n} 个字段填了但还没有读者——**这些是预留**"
                    "（有定义、功能尚未实现），不要删",
        }[title].format(n=n)
        print(f"\n{'=' * 60}\n{head}")
        if title == "配置" and not rows:
            print("\n（无）")
            continue
        if not rows:
            continue
        for qual, nf, dead in rows:
            print(f"\n{qual}  {nf} 个字段，{len(dead)} 个未读")
            for d in dead:
                print(f"    - {d}")
        if title == "配置":
            dead_total += n
    print(f"\n合计 {total} 个字段")
    print(f"  配置类死参数（需要修）：{dead_total}")
    print(f"  数据类预留（不要删）：{sum(len(d) for _q, _n, d in buckets['数据'])}")
    return 0 if dead_total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())


if __name__ == "__main__":
    sys.exit(main())
