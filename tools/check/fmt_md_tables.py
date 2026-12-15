"""把 md 里的表格对齐（按等宽字体下的显示宽度 padding）。

    python tools/check/fmt_md_tables.py --check          # 只报告，不改
    python tools/check/fmt_md_tables.py --write          # 改
    python tools/check/fmt_md_tables.py --check README.md 开发记录.md
    python tools/check/fmt_md_tables.py --check some_dir/*.md   # 子目录不在默认范围内

## 为什么需要这个

用户 2026-12-09 提的常驻需求：**md 表格要按等宽字体对齐**（他在 VSCode 里看，
已设等宽字体）。手写对齐的问题不是「写不好」，是「改了一格就全歪」——加
一个字的宽度，同一列下面十几行全得重排，靠肉眼补一定会漏。

## 口径

- **中文按 2 个字符宽**（`east_asian_width` 的 `W`/`F`）。等宽字体里全角字符占
  两格，不按这个算出来的列永远对不齐。
- **代码块（``` / ~~~）里的内容一个字都不动**——那里面的 `|` 不是表格。
- 只处理「至少两行、且第二行是分隔行」的块。单行 `| a | b |` 不算表格。
- 分隔行按表头宽度补 `-`，保留原有的 `:` 对齐标记（虽然本仓库一律左对齐）。

## 它不会做什么

不换行、不截断、不改单元格内容（只 strip 首尾空白）。**长单元格会撑宽整列**——
这是对的，md 表格本来就不能换行。
"""

from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _w(s: str) -> int:
    """等宽字体下的显示宽度。全角/宽字符算 2。

    `\\|`（转义竖线）渲染出来就是一个 `|`，按 1 格算——不处理的话含转义竖线的
    单元格会被算宽一格，那一列的 `|` 全歪。
    """
    s = s.replace("\\|", "\x00")
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
               for c in s)


def _pad(s: str, width: int) -> str:
    return s + " " * max(0, width - _w(s))


#: 拆分时先换成占位符，把 `\\|` 保护起来。**第一版没有这一步，直接
#: `split('|')` 把含转义竖线的单元格劈成两半，10 个 md 全被切坏**
#: （2026-12-09 01:36 撞的，用 `_repair_escaped_pipe.py` 修回来）。
_PIPE = "\x00"


def _split(line: str) -> list[str]:
    """拆表格行成单元格。首尾的 `|` 去掉，单元格 strip，`\\|` 转义受保护。"""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    s = s.replace("\\|", _PIPE)
    return [c.replace(_PIPE, "\\|").strip() for c in s.split("|")]


def _is_sep(cells: list[str]) -> bool:
    """是不是 `|---|:--:|` 那种分隔行。

    **空单元格要跳过，不能判 False。** 本仓库里有几个表格末尾多出一个空列
    （`| 状态 |          |`），分隔行对应位置就是空——第一版在这里 `return False`，
    于是那几个合法的表格被当成普通文本整块跳过，从来没被对齐过
    （2026-12-09 01:37 查块数对不上时发现的）。
    """
    if not cells:
        return False
    seen = False
    for c in cells:
        d = c.strip()
        if not d:                                 # 空列，跳过
            continue
        if set(d) - set("-: "):
            return False
        if "-" not in d:                          # 至少一个 `-`，否则 `:` 不算
            return False
        seen = True
    return seen


def _fmt_table(lines: list[str]) -> list[str]:
    rows = [_split(x) for x in lines]
    ncol = max(len(r) for r in rows)
    for r in rows:
        r.extend([""] * (ncol - len(r)))

    sep_at = [i for i, r in enumerate(rows) if _is_sep(r)]
    widths = []
    for i in range(ncol):
        #: 分隔行不参与宽度计算——它是 `---`，撑宽了会把别的列挤歪。
        body = [r[i] for j, r in enumerate(rows) if j not in sep_at]
        widths.append(max([_w(c) for c in body] + [3]))

    out = []
    for j, r in enumerate(rows):
        if j in sep_at:
            cells = []
            for i, c in enumerate(r):
                d = c.strip()
                left = d.startswith(":")
                right = d.endswith(":") and len(d) > 1
                body = "-" * max(3, widths[i] - int(left) - int(right))
                cells.append((":" if left else "") + body
                             + (":" if right else ""))
        else:
            cells = [_pad(c, widths[i]) for i, c in enumerate(r)]
        out.append("| " + " | ".join(cells) + " |")
    return out


def _is_table_line(line: str) -> bool:
    return line.strip().startswith("|")


def process(text: str) -> tuple[str, int, int]:
    """返回 `(新文本, 表格块数, 改动的块数)`。"""
    lines = text.split("\n")
    out: list[str] = []
    tables = changed = 0
    i = 0
    in_fence = False
    fence = ""
    while i < len(lines):
        ln = lines[i]
        stripped = ln.lstrip()
        if not in_fence and (stripped.startswith("```")
                             or stripped.startswith("~~~")):
            in_fence, fence = True, stripped[:3]
            out.append(ln)
            i += 1
            continue
        if in_fence and stripped.startswith(fence):
            in_fence = False
            out.append(ln)
            i += 1
            continue
        if in_fence or not _is_table_line(ln):
            out.append(ln)
            i += 1
            continue

        j = i
        while j < len(lines) and _is_table_line(lines[j]):
            j += 1
        block = lines[i:j]
        #: 至少两行、且第二行是分隔行，才是真表格。单独一行 `| x |` 是正文。
        if len(block) >= 2 and _is_sep(_split(block[1])):
            tables += 1
            fixed = _fmt_table(block)
            if fixed != block:
                changed += 1
            out.extend(fixed)
        else:
            out.extend(block)
        i = j
    return "\n".join(out), tables, changed


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    check = "--check" in sys.argv
    write = "--write" in sys.argv
    if not check and not write:
        raise SystemExit(__doc__)

    files = ([Path(a) for a in args] if args
             else sorted(p for p in ROOT.glob("*.md")))
    total_t = total_c = 0
    bad = []
    for p in files:
        if not p.exists():
            print(f"  ? {p} 不存在")
            continue
        text = p.read_text(encoding="utf-8")
        new, nt, nc = process(text)
        total_t += nt
        total_c += nc
        if nc:
            bad.append((p.name, nt, nc))
            if write:
                p.write_text(new, encoding="utf-8")
    print(f"{len(files)} 个文件，{total_t} 个表格块，{total_c} 块需要重排")
    for name, nt, nc in bad:
        print(f"  {'已修' if write else '待修'} {name}: {nc}/{nt} 块")
    if check and total_c:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
