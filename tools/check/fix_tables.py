#!/usr/bin/env python3
"""把 md 里的表格按**显示宽度**重排，让源码里的竖线对得齐。

    python tools/check/fix_tables.py            # 只看，报告哪些文件要改
    python tools/check/fix_tables.py --write    # 真改

## 为什么要专门写一个

编辑器里一个中文字符占两格，但文件里按「一个字符」补空格——所以 `| 牌种 |`
和 `| 0.11 |` 的竖线差一格，整张表斜着走。VS Code 的 Markdown 格式化扩展也是按
字符数算的，管不了这个，装了也没用。

这里按 `unicodedata.east_asian_width` 判宽：`W`（宽）和 `F`（全角）记 2，其余记 1。

**只改源码外观，不改渲染结果**——渲染器本来就不看这些空格。所以改坏了最多是
难看，不会影响内容；而且 `--write` 之前会先报告，看一眼再落盘。

## 不做的事

- 不碰代码块里的内容（缩进四个空格或 ``` 围起来的）。那里可能有 shell 管道。
- 不重排单元格内容，只补空格。`**加粗**` 的星号按 4 个显示宽度算——源码里能看见，
  所以源码对齐就得算它。
"""

from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

#: 拆单元格时临时替换 `\|` 的哨兵。选正文里不会出现的字符。
_SENTINEL = "\x00"


def width(s: str) -> int:
    """显示宽度。中文 2、其余 1。"""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in s)


def pad(s: str, w: int) -> str:
    return s + " " * max(0, w - width(s))


def split_row(line: str) -> list[str]:
    """`| a | b |` → `["a", "b"]`。首尾的空格和竖线都吃掉。

    ``\\|`` 是单元格里的转义竖线（``float \\| tuple[...]`` 这种），拆之前先用哨兵
    换掉，拆完再换回来——直接 split 会把它劈成两半，把内容改坏。
    """
    body = line.strip().strip("|").replace("\\|", _SENTINEL)
    return [c.strip().replace(_SENTINEL, "\\|") for c in body.split("|")]


def is_sep(line: str) -> bool:
    body = line.strip()
    return body.startswith("|") and set(body) <= set("|-: ")


def realign(rows: list[str]) -> list[str]:
    """把一整张表重排。第一行是表头，第二行是分隔行。"""
    if len(rows) < 2:
        return rows
    head = split_row(rows[0])
    ncol = len(head)
    if not is_sep(rows[1]) or len(split_row(rows[1])) != ncol:
        return rows

    body = [split_row(r) for r in rows[2:]]
    # 列数对不上就整张表不动。宁可留着不对齐，也不能把内容吃掉——
    # 早先这里是 `body = [r for r in body if len(r) == ncol]`，那会**静默丢行**。
    if any(len(r) != ncol for r in body):
        return rows
    widths = [max([width(head[j])] + [width(r[j]) for r in body]) for j in range(ncol)]

    out = ["| " + " | ".join(pad(head[j], widths[j]) for j in range(ncol)) + " |"]

    # 分隔行：保留原来的对齐标记（`:---` / `---:` / `:---:`），长度跟列宽走。
    sep = split_row(rows[1])
    segs = []
    for j, cell in enumerate(sep):
        bar = "-" * (widths[j] + 2)
        if cell.startswith(":"):
            bar = ":" + bar[1:]
        if cell.endswith(":"):
            bar = bar[:-1] + ":"
        segs.append(bar)
    out.append("|" + "|".join(segs) + "|")

    for r in body:
        out.append("| " + " | ".join(pad(r[j], widths[j]) for j in range(ncol)) + " |")
    return out


def fix(lines: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    fence = False
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            fence = not fence
            out.append(line)
            i += 1
            continue
        # 缩进四格的也算代码块，跳过
        if not fence and stripped.startswith("|") and not line.startswith("    "):
            j = i
            block = []
            while (j < len(lines) and lines[j].strip().startswith("|")
                   and not lines[j].startswith("    ")):
                block.append(lines[j].strip())
                j += 1
            out.extend(realign(block))
            i = j
            continue
        out.append(line)
        i += 1
    return out


def main() -> int:
    write = "--write" in sys.argv
    changed = 0
    for path in sorted(ROOT.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        new = fix(lines)
        if new == lines:
            continue
        diff = sum(1 for a, b in zip(lines, new) if a != b)
        print(f"{path.name}: {diff} 行要重排")
        changed += 1
        if write:
            # 保留原来的换行符习惯
            nl = "\r\n" if "\r\n" in text else "\n"
            path.write_text(nl.join(new) + (nl if text.endswith(("\n", "\r\n")) else ""),
                            encoding="utf-8")
    print(f"\n{changed} 个文件{'已重排' if write else '需要重排（加 --write 落盘）'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
