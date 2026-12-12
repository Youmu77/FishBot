# -*- coding: utf-8 -*-
"""把 `mjbot/table_*.npy` 转成运行时读的 `table_*.bin`。

    python tools/check/npy2bin.py

## 为什么仓库里只存 `.npy`

`table_num` / `table_honor` 每份约 3.8 MB / 152 KB。运行时读的是 `.bin`
（原始小端 uint16，见 `mjbot/shape.py:439` 的注释：省掉 `import numpy`，
冷启动 70 ms → 3 ms），而 `.npy` 是 `build_table.py` 用 numpy 建表的产物。

两者是同一份数据的两种表示，**不用都进版本库**：存 `.npy`，clone 之后跑一次
本脚本。反过来不行——`.bin` 无法还原成 `.npy`，要重建就得跑 `build_table.py`
（5^9 格，几十分钟）。

## 什么时候需要重跑

`build_table.py` 重新生成过表之后。平时不用管，二进制表和代码一起提交在
`mjbot/table_*.npy` 里。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    try:
        import numpy as np
    except ImportError:
        print("需要 numpy：pip install numpy", file=sys.stderr)
        return 1
    d = ROOT / "mjbot"
    made = 0
    for name in ("table_num", "table_honor"):
        npy = d / f"{name}.npy"
        if not npy.exists():
            print(f"跳过 {name}：没有 {npy.name}")
            continue
        table = np.load(npy)
        binp = d / f"{name}.bin"
        binp.write_bytes(table.astype("<u2").tobytes())
        print(f"{binp.name}  {binp.stat().st_size / 1024:.0f} KB")
        made += 1
    print(f"完成，生成 {made} 个")
    return 0 if made else 1


if __name__ == "__main__":
    sys.exit(main())
