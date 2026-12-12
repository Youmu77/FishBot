"""并行跑 `tests/` 下所有 `test_*.py`，汇总通过 / 失败。

## 两个入口并存

    python run_tests.py      并发跑 22 个文件，按文件汇总，约 16 秒
    python -m pytest tests/  90 条测试函数，约 18 秒，失败给行号

2026-12-09 之前只有前一个。那批测试是**脚本式**的：模块顶层就把所有 `test_*`
调用完，最后 `sys.exit(1 if fail else 0)`，pytest 收集时一 import 就撞上那个
`sys.exit` → `INTERNALERROR ... SystemExit`。现在每个文件都有 `main()` +
`test_all()`、顶层不执行，两边都能跑。

**`check()` 里那行 `if "pytest" in sys.modules: raise AssertionError(...)` 不能删。**
pytest 只认「函数抛没抛异常」，而 `check()` 的失败路径是 `fail += 1` + `print`，
函数照常返回——删了它 pytest 会永远绿灯，1065 条断言全错也报 90 passed。

这个脚本留着是因为它做三件 pytest 不做的事：

    并发          21 个文件顺序跑约 1 分钟，这里几秒
    统一退出码    任何一条失败，整个脚本退 1
    汇总          把各文件最后那行「X 通过 / Y 失败」拼成一张表

用法：

    python run_tests.py            # 全跑
    python run_tests.py kind dost  # 只跑文件名里带这些词头的
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TESTS = ROOT / "tests"

#: 子进程一律跑在 UTF-8 模式。Windows 中文控制台默认 GBK，而测试里有 `−`
#: （U+2212，真减号）这类 GBK 编不了的字符——一 print 就 UnicodeEncodeError，
#: 整个文件退出码 1，汇总表上看着像断言失败。`encoding="utf-8"` 只解决父进程
#: 的**解码**，**编码**那一端得靠这个环境变量。
_CHILD_ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")

#: 各文件的收尾格式不统一，按可能出现的几种抓
_PATS = (
    re.compile(r"(\d+)\s*项[：:]\s*(\d+)\s*通过[，,]\s*(\d+)\s*失败"),
    re.compile(r"(\d+)\s*项通过[，,]\s*(\d+)\s*项失败"),
    re.compile(r"(\d+)\s*通过[，,]\s*(\d+)\s*失败"),
)


def _digest(text: str) -> tuple[int, int] | None:
    """从输出里找 (通过, 失败)。找不到返回 None。"""
    for p in _PATS:
        m = None
        for m in p.finditer(text):
            pass
        if m is None:
            continue
        g = m.groups()
        if len(g) == 3:              # 项：通过，失败
            return int(g[1]), int(g[2])
        return int(g[0]), int(g[1])
    return None


def _run(path: Path) -> tuple[str, int, float, str, tuple[int, int] | None]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=ROOT, env=_CHILD_ENV,
    )
    dt = time.perf_counter() - t0
    out = proc.stdout + proc.stderr
    return path.name, proc.returncode, dt, out, _digest(out)


def main() -> int:
    #: 汇总失败信息时会把子进程输出原样打出来，里面可能有无法解码的字节被换成
    #: 替换字符；控制台是 GBK 的话，光这一句 print 就能把整个入口打崩。
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    argv = sys.argv[1:]
    files = sorted(TESTS.glob("test_*.py"))
    if argv:
        files = [f for f in files if any(a in f.stem for a in argv)]
    if not files:
        print("没找到测试文件")
        return 2

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=min(8, len(files))) as ex:
        results = list(ex.map(_run, files))
    total_dt = time.perf_counter() - t0

    ok_n = fail_n = 0
    bad: list[tuple[str, str]] = []
    for name, code, dt, out, nums in results:
        if nums:
            ok_n += nums[0]
            fail_n += nums[1]
        if code != 0:
            bad.append((name, out))

    for name, code, dt, out, nums in results:
        mark = "ok  " if code == 0 else "FAIL"
        tail = f"{nums[0]} 通过，{nums[1]} 失败" if nums else "（没报数）"
        print(f"  {mark} {name:<22} {tail:<20} {dt:5.1f}s")

    print(f"\n{len(files)} 个文件，{total_dt:.1f} 秒"
          f"（顺序跑约 {sum(r[2] for r in results):.0f} 秒）")
    print(f"合计 {ok_n} 通过，{fail_n} 失败")

    for name, out in bad:
        print(f"\n=== {name} 失败 ===")
        print("\n".join(out.strip().split("\n")[-14:]))

    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
