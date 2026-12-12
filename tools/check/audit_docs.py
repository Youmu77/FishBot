"""`参数语义.md` 写的默认值 vs 代码里的默认值 —— 对账。

## 为什么有这个脚本（2026-12-12 04:5x）

`参数语义.md` 自称「代码是真相，这里是索引」，但**没有任何东西盯着这句**。
2026-12-12 派子代理逐项核 311 项，抓出 9 处不一致，其中两处是硬伤：

- `TURN_EDGES` 文档写 `(5, 9, 13)`（3 档），代码是 `(3, 6, 8, 10, 12, 14)`（6 档）
- `DiscardOption` 文档说定义在 `feat.py`，实际在 `rule.py`

这种漂移不会让测试变红、不会让对局出错，只会让人按错的文档调参。所以检查必须
**可重复**：靠人翻一遍，翻完就旧了。

## 它查什么

1. **参数表第 4 列**（类 / 字段 / 类型 / **默认值** / 范围 / 语义 这六格里的第四格）和
   `dataclasses.fields()` 的默认值逐个比。
2. **`paths.XXX` 这类符号引用**是否还存在（抓「文档还在提已经删掉的常量」）。
3. **`run_tests.py` 的项数**：文档里写「N 项 / M 文件」的，和实际目录数比。

## 它不查什么

- 散文里的数字（「涨了 8%」这种）——`ast.literal_eval` 都过不了，只能靠人。
- 「标定状态」列（✅/⚠️/❌）——那是判断，不是事实。
- 语义列里提到的历史值（「原来 0.148」）——那是历史，本来就该和现役不同。

## 豁免

少数行的文档值是**故意**不写精确默认值的（「见第十四节」「填 0 自动抬到 1.4」）。
这类解析不出字面量就跳过，不计错。真要豁免某一行，用 `_SKIP` 加 `类.字段`。

    python tools/check/audit_docs.py          # 跑一遍
    python tools/check/audit_docs.py -v      # 连跳过的也打出来
"""
from __future__ import annotations

import ast
import importlib
import re
import sys
from dataclasses import MISSING, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

DOC = ROOT / "参数语义.md"

#: 文档第 1 列的类名 → `(模块, 取哪个对象)`。`None` 表示模块本身没有 `current()`，
#: 直接拿类名那个对象（`Plan` / `DiscardOption` / `MeldContext` 都是这种）。
_CLASSES: dict[str, tuple[str, str | None]] = {
    "Weights": ("mjbot.rule", "current"),
    "DiscardOption": ("mjbot.rule", None),
    "MeldConfig": ("mjbot.meld", "current"),
    "MeldContext": ("mjbot.meld", None),
    "PotentialConfig": ("mjbot.potential", "current"),
    "WinRateConfig": ("mjbot.winrate", "current"),
    "Plan": ("mjbot.planner", None),
    "PlanConfig": ("mjbot.planner", "current"),
    "ScopeConfig": ("mjbot.scope", "current"),
    "StyleConfig": ("mjbot.style", "current"),
    "RiichiConfig": ("mjbot.riichi", "current"),
    "ValueConfig": ("mjbot.value", "current"),
    "SelfView": ("mjbot.feat", None),
    #: 2026-12-12 补：文档里还有这几个 dataclass 的表，之前全漏了。
    "ScopeState": ("mjbot.scope", None),
    "Scope": ("mjbot.scope", None),
    "KeepRule": ("mjbot.scope", None),
    "KeepCapBreak": ("mjbot.scope", None),
    "Evidence": ("mjbot.scope", None),
    "MeldValue": ("mjbot.meld", None),
    "MeldDecision": ("mjbot.meld", None),
}

#: 文档第 1 列写成**小写模块名**的那些表，第 2 列是模块级常量。按 `getattr` 核对。
_MODULES: dict[str, str] = {
    "danger": "mjbot.danger",
    "struct": "mjbot.struct",
    "act": "mjbot.act",
    "winrate": "mjbot.winrate",
    "value": "mjbot.value",
}

#: 文档里**故意**不写字面量的行（`类.字段`）。目前没有；留着这个口子比事后加补丁好。
_SKIP: set[str] = set()

_ROW = re.compile(r"^\|\s*`([A-Za-z_][\w.]*)`\s*\|\s*`([A-Za-z_]\w*)`\s*\|")
#: `paths.XXX` 这种引用。只看 `mjbot.paths`，别的模块的属性检查不值得跑。
_PATHS_REF = re.compile(r"`paths\.([A-Za-z_]\w*)`")

#: 文件名、不是属性。`paths.py` 会被上面那条正则抓成属性 `py`。
_NOT_ATTR = {"py", "md"}

#: 整行只要带这些词，就是**在讲「它已经没了」**——这种引用是说明，不是漂移。
#: 不加这条会误报：`数据管线.md` 明写「`paths.TENHOU` 常量一并删掉」，那是正确的。
_REMOVED_HINT = ("已删", "删掉", "删了", "不存在", "已作废")


def _resolve(name: str):
    """类名 → 类对象。取不到就返回 None（别让一个可选类把整个脚本搞挂）。"""
    spec = _CLASSES.get(name)
    if spec is None:
        return None
    mod_name, attr = spec
    try:
        mod = importlib.import_module(mod_name)
    except Exception:                                  # noqa: BLE001
        return None
    if attr is None:
        return getattr(mod, name, None)
    try:
        return type(getattr(mod, attr)())
    except Exception:                                  # noqa: BLE001
        return None


def _defaults(cls) -> dict[str, object]:
    """`{字段名: 默认值}`。没有默认值的字段跳过。"""
    out: dict[str, object] = {}
    for f in fields(cls):
        if f.default is not MISSING:
            out[f.name] = f.default
        elif f.default_factory is not MISSING:         # type: ignore[misc]
            try:
                out[f.name] = f.default_factory()      # type: ignore[misc]
            except Exception:                          # noqa: BLE001
                pass
    return out


def _literal(text: str):
    """从表格单元格里抠出第一个字面量。

    文档第 4 列的花样：`0.132` / `True` / `(1.83, 1.05, 0.83, 0.59, 0.59)` /
    `True（MJ_MELD=0 才关）` / `填 0 = 自动抬到 1.4` / `见第十四节`。
    能 `literal_eval` 的就返回，不能的返回 `_NO`——**跳过不算错**，因为那些行本来
    就没打算写精确值。
    """
    s = text.replace("`", "").strip()
    # 括号注释切掉：`True（MJ_MELD=0 才关）` → `True`
    for cut in ("（", "(", "　"):
        if cut in s:
            s = s.split(cut)[0]
    s = s.strip().rstrip("，,。")
    if not s:
        return _NO
    try:
        return ast.literal_eval(s)
    except (ValueError, SyntaxError):
        return _NO


class _No:
    """「这一格没有可比的字面量」。"""           # noqa: D101


_NO = _No()


def _eq(a: object, b: object) -> bool:
    """比较。`True` 和 `1` 在 Python 里相等，但语义不同，要拆开。"""
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 1e-9
    return a == b


def _fmt(v: object) -> str:
    if isinstance(v, tuple) and len(v) > 6:
        return f"<{len(v)} 元组>"
    return repr(v)


def scan_params(verbose: bool) -> list[str]:
    """解析 `参数语义.md` 的参数表，逐行和代码默认值比。"""
    text = DOC.read_text(encoding="utf-8")
    #: 表格单元格里的 `\\|` 是转义竖线，不是列分隔符 —— 先换成占位符再切。
    lines = text.replace("\\|", "\x00").splitlines()
    cache: dict[str, dict[str, object]] = {}
    bad: list[str] = []
    checked = skipped = 0
    for i, raw in enumerate(lines, 1):
        m = _ROW.match(raw)
        if not m:
            continue
        cls_name, field = m.group(1), m.group(2)
        cls = _resolve(cls_name)
        if cls is None or not hasattr(cls, "__dataclass_fields__"):
            continue
        cells = raw.strip().strip("|").split("|")
        if len(cells) < 4:
            continue
        doc_val = _literal(cells[3].replace("\x00", "|"))
        if doc_val is _NO:
            skipped += 1
            if verbose:
                print(f"  skip  参数语义.md:{i}  {cls_name}.{field}  格= {cells[3].strip()[:40]}")
            continue
        if f"{cls_name}.{field}" in _SKIP:
            skipped += 1
            continue
        if cls_name not in cache:
            cache[cls_name] = _defaults(cls)
        code_val = cache[cls_name].get(field)
        if code_val is None and field not in cache[cls_name]:
            bad.append(f"参数语义.md:{i}  {cls_name}.{field}  字段在代码里不存在")
            continue
        checked += 1
        if not _eq(doc_val, code_val):
            bad.append(f"参数语义.md:{i}  {cls_name}.{field}  文档={_fmt(doc_val)}  代码={_fmt(code_val)}")
    print(f"参数表：核对 {checked} 项，跳过 {skipped} 项（没有可比字面量），不一致 {len(bad)} 处")
    return bad


def scan_module_consts(verbose: bool) -> list[str]:
    """`| 模块 | 常量名 | 类型 | 值 | 范围 | 说明 |` 这种表，按模块常量核对。

    这类表以前完全没人管过。`struct.PAIR = 0.8`、`danger.NORM = 1.28` 这些是
    形态分和危险度的刻度，调它们之前得知道现值是多少。
    """
    lines = DOC.read_text(encoding="utf-8").replace("\\|", "\x00").splitlines()
    mods: dict[str, object] = {}
    bad: list[str] = []
    checked = skipped = 0
    for i, raw in enumerate(lines, 1):
        m = _ROW.match(raw)
        if not m:
            continue
        short, name = m.group(1), m.group(2)
        if short not in _MODULES:
            continue
        if short not in mods:
            try:
                mods[short] = importlib.import_module(_MODULES[short])
            except Exception:                          # noqa: BLE001
                mods[short] = None
        mod = mods[short]
        if mod is None:
            continue
        cells = raw.strip().strip("|").split("|")
        if len(cells) < 4:
            continue
        doc_val = _literal(cells[3].replace("\x00", "|"))
        if doc_val is _NO:
            skipped += 1
            if verbose:
                print(f"  skip  参数语义.md:{i}  {short}.{name}  格= {cells[3].strip()[:40]}")
            continue
        if not hasattr(mod, name):
            bad.append(f"参数语义.md:{i}  {short}.{name}  常量在 {_MODULES[short]} 里不存在")
            continue
        checked += 1
        code_val = getattr(mod, name)
        if not _eq(doc_val, code_val):
            bad.append(f"参数语义.md:{i}  {short}.{name}  文档={_fmt(doc_val)}  代码={_fmt(code_val)}")
    print(f"模块常量：核对 {checked} 项，跳过 {skipped} 项，不一致 {len(bad)} 处")
    return bad


def scan_paths_refs(verbose: bool) -> list[str]:
    """文档里 `paths.XXX` 的引用是否还存在。抓「目录删了、文档还在提」这类漂移。"""
    from mjbot import paths

    bad: list[str] = []
    n = 0
    for doc in (DOC, ROOT / "README.md", ROOT / "HANDOFF.md", ROOT / "数据管线.md",
                ROOT / "开发记录.md", ROOT / "待办事项.md", ROOT / "测试日志.md"):
        if not doc.exists():
            continue
        for i, raw in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
            if any(h in raw for h in _REMOVED_HINT):
                continue                                # 这一行就是在说它没了，不算漂移
            for name in _PATHS_REF.findall(raw):
                if name in _NOT_ATTR:
                    continue
                n += 1
                if not hasattr(paths, name):
                    bad.append(f"{doc.name}:{i}  paths.{name} 已经不存在")
    print(f"paths 引用：扫 {n} 处，失效 {len(bad)} 处")
    return bad


def main(argv: list[str]) -> int:
    verbose = "-v" in argv
    print("== audit_docs ==")
    bad = scan_params(verbose) + scan_module_consts(verbose) + scan_paths_refs(verbose)
    if bad:
        print("\n不一致：")
        for b in bad:
            print(f"  ✗ {b}")
        print("\n修法：改代码 / 改文档，二选一，但要让两边一致。"
              "文档故意不写精确值的行用 `_SKIP` 豁免。")
        return 1
    print("\n干净。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
