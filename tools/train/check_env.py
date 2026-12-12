#!/usr/bin/env python3
"""训练管线能不能在这台机器上跑：体检。

    python tools/train/check_env.py

## 为什么要有这个

`vendor/riichienv-ml/` 的默认配置是 `device: cuda` + `gpu_per_worker: 0.2`，
它假设你有 CUDA。把上游代码原样搬进来之后，第一件事应该是**确认这台机器的
前提到底成不成立**，而不是跑起来报错再猜。

这个脚本只做诊断，不装任何东西、不改任何配置。

## 三档结论

    能跑训练     torch + ray 齐全，而且有可用 GPU
    只能 CPU 跑   依赖齐全但 GPU 用不了——慢，但逻辑上能跑
    跑不了       依赖缺失，先解决安装
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import importlib.util
import os
import platform

#: 训练管线要的东西，分三档：必需 / 有更好 / 只是记录
REQUIRED = ["torch", "riichienv"]
FOR_TRAIN = ["ray", "torchrl", "wandb", "polars", "pydantic", "yaml"]
OPTIONAL = ["tqdm", "dotenv", "loguru", "numpy"]


def has(mod: str) -> bool:
    return importlib.util.find_spec(mod) is not None


def version_of(mod: str) -> str:
    try:
        m = __import__(mod)
        return getattr(m, "__version__", "?")
    except Exception:                              # noqa: BLE001
        return "?"


#: AMD 为 RDNA2（gfx103X）发布的 Windows ROCm torch wheel 索引。
#: 关键：默认 `pip install torch` 会装成 CPU 版（AMD 卡识别不到），
#: 要显式从下面这个源装才带 hip 后端。
AMD_GFX103X_INDEX = "https://repo.amd.com/rocm/whl/gfx103X-all/"


def gpu_report() -> tuple[str, bool]:
    """返回 (人读的描述, 能不能给 torch 用)。

    会先用 torch 问一遍——那是唯一有决定性的答案；没有 torch 就退回去查 WMI，
    只报事实，不猜能不能用。
    """
    if has("torch"):
        try:
            import torch
            if torch.cuda.is_available():
                names = [torch.cuda.get_device_name(i)
                         for i in range(torch.cuda.device_count())]
                return f"CUDA 可用：{', '.join(names)}", True
            hip = getattr(getattr(torch, "version", None), "hip", None)
            if hip:
                return f"torch 带 ROCm 后端（hip {hip}）", True
            return ("torch 认为没有可用加速卡（cuda 和 hip 都没有）——"
                    "很可能装的是 CPU 版 wheel"), False
        except Exception as exc:                   # noqa: BLE001
            return f"问 torch 时出错：{exc!r}", False

    # 没装 torch，只能说硬件是什么
    try:
        import subprocess
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_VideoController | "
             "Select-Object -ExpandProperty Name"],
            capture_output=True, text=True, timeout=20).stdout
        names = [x.strip() for x in out.splitlines() if x.strip()]
        return f"硬件：{'; '.join(names) or '未识别'}（没装 torch，无法判断可用性）", False
    except Exception as exc:                       # noqa: BLE001
        return f"查不到显卡：{exc!r}", False


def main() -> int:
    print("=" * 62)
    print("训练管线环境体检")
    print("=" * 62)
    print(f"Python  {platform.python_version()}  ({platform.machine()})")
    print(f"系统    {platform.system()} {platform.release()}")
    print(f"核数    {os.cpu_count()}")
    print()

    # ── 依赖 ──
    print("依赖：")
    missing_req = []
    for m in REQUIRED:
        ok = has(m)
        print(f"  {'✓' if ok else '✗'} {m:12} {version_of(m) if ok else '没装'}")
        if not ok:
            missing_req.append(m)
    missing_train = []
    for m in FOR_TRAIN:
        ok = has(m)
        print(f"  {'✓' if ok else '·'} {m:12} {version_of(m) if ok else '没装'}")
        if not ok:
            missing_train.append(m)
    for m in OPTIONAL:
        if not has(m):
            print(f"  · {m:12} 没装")
    print()

    # ── 硬件 ──
    gpu, usable = gpu_report()
    print(f"加速卡  {gpu}")
    is_amd_windows = ("AMD" in gpu or "Radeon" in gpu) and platform.system() == "Windows"
    if is_amd_windows and not usable:
        print()
        print("  AMD 卡在 Windows 上有个坑：默认 `pip install torch` 装的是 CPU 版，")
        print("  `torch.cuda.is_available()` 永远是 False，看起来像「不支持」。")
        print("  实际上 AMD 为 RDNA2（gfx103X，含 RX 6000 系列）发布了带 hip 后端的")
        print(f"  Windows wheel，要显式从下面这个源装：")
        print(f"    {AMD_GFX103X_INDEX}")
        print("  （实测可用版本：torch 2.9.1 / 2.10.0 / 2.11.0 +rocm7.13.0，cp312-win_amd64）")
    print()

    # ── 结论 ──
    print("=" * 62)
    py_ok = sys.version_info >= (3, 12)
    if not py_ok:
        print(f"✗ Python {platform.python_version()} 太旧，上游要求 >=3.12")
        return 1
    if missing_req:
        print(f"✗ 跑不了：缺 {', '.join(missing_req)}")
        return 1
    if missing_train:
        print(f"✗ 跑不了训练：还缺 {', '.join(missing_train)}")
        print("   上游用 uv 管依赖（vendor/riichienv-ml/pyproject.toml），")
        print("   但 torch + ray + torchrl 加起来是几个 GB，网慢的话先别动。")
        return 1
    if usable:
        print("✓ 能跑训练（有可用加速卡）")
        return 0
    print("◐ 只能 CPU 跑")
    print("   torch 在，但用不了加速卡。上游配置默认 device: cuda，要改成 cpu：")
    print("     device: cpu   worker_device: cpu   然后删掉 gpu_per_worker")
    print("   PPO 在 CPU 上会慢一个数量级，自对弈的局数要相应下调。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
