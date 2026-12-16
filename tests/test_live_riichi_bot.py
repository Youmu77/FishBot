"""线上入口 `tools/live/riichi_bot.py` 的每半庄 `speed_weight` 抽样（2026-12-16 19:39 口径）。

    python tests/test_live_riichi_bot.py

## 钉什么

1. 口径常量：轴 1.6、σ 0.15、削平区间 [1.3, 1.9]（恰为 ±2σ）。
2. `_draw_speed_weight`：N(1.6, 0.15)、尾部**钳到边界**（只抽一次，不是重采样 /
   截断重归一）、`round(..., 3)`、同 seed 可复现、值域闭区间。
3. 大样本（n=20,000，固定 seed）：均值≈1.6、两端截平点各约 2.3% 且大致对称。
4. `main()` 的 `--seed` 复现（每半庄抽一次）与 `MJ_SPEED_JITTER` 开关语义
   （0/off/false/no 关，大小写 / 首尾空白不敏感；其余值开）。
"""

import contextlib
import io
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "live"))

from mjbot import meld  # noqa: E402
import riichi_bot  # noqa: E402

ok = 0
fail = 0


def check(label, got, want):
    global ok, fail
    _fb = fail
    if got == want:
        ok += 1
        print(f"  ok   {label}")
    else:
        fail += 1
        print(f"  FAIL {label}\n         得到 {got!r}\n         期望 {want!r}")
    if fail > _fb and "pytest" in sys.modules:
        raise AssertionError(label)


class _ProbeRng:
    """固定返回一个值，并记下 `gauss` 被怎么调用。"""

    def __init__(self, value):
        self.value = value
        self.calls = []

    def gauss(self, mu, sigma):
        self.calls.append((mu, sigma))
        return self.value


def test_constants():
    print("\n【口径常量】")
    check("轴 = 1.6", riichi_bot.SPEED_WEIGHT_MEAN, 1.6)
    check("σ = 0.15", riichi_bot.SPEED_WEIGHT_SIGMA, 0.15)
    check("下界 = 1.3", riichi_bot.SPEED_WEIGHT_MIN, 1.3)
    check("上界 = 1.9", riichi_bot.SPEED_WEIGHT_MAX, 1.9)
    check("下界 = 轴 − 2σ",
          round(riichi_bot.SPEED_WEIGHT_MEAN
                - 2 * riichi_bot.SPEED_WEIGHT_SIGMA, 9),
          riichi_bot.SPEED_WEIGHT_MIN)
    check("上界 = 轴 + 2σ",
          round(riichi_bot.SPEED_WEIGHT_MEAN
                + 2 * riichi_bot.SPEED_WEIGHT_SIGMA, 9),
          riichi_bot.SPEED_WEIGHT_MAX)


def test_draw_semantics():
    print("\n【_draw_speed_weight：正态参数、钳边界、round、可复现】")
    rng = _ProbeRng(1.6)
    got = riichi_bot._draw_speed_weight(rng)
    check("传 gauss 的参数是 (1.6, 0.15)", rng.calls, [(1.6, 0.15)])
    check("轴心值 1.6 原样返回", got, 1.6)

    rng = _ProbeRng(1.56789)
    got = riichi_bot._draw_speed_weight(rng)
    check("round 到 3 位：1.56789 → 1.568", got, 1.568)

    rng = _ProbeRng(0.5)
    got = riichi_bot._draw_speed_weight(rng)
    check("下尾 0.5 钳到 1.3", got, 1.3)
    check("下尾只抽一次（不是重采样）", len(rng.calls), 1)

    rng = _ProbeRng(2.8)
    got = riichi_bot._draw_speed_weight(rng)
    check("上尾 2.8 钳到 1.9", got, 1.9)
    check("上尾只抽一次（不是重采样）", len(rng.calls), 1)

    rng = _ProbeRng(1.2999)
    check("略低于下界 1.2999 → 1.3", riichi_bot._draw_speed_weight(rng), 1.3)
    rng = _ProbeRng(1.9001)
    check("略高于上界 1.9001 → 1.9", riichi_bot._draw_speed_weight(rng), 1.9)
    rng = _ProbeRng(-1e9)
    check("极端下尾 −1e9 → 1.3", riichi_bot._draw_speed_weight(rng), 1.3)
    rng = _ProbeRng(1e9)
    check("极端上尾 1e9 → 1.9", riichi_bot._draw_speed_weight(rng), 1.9)

    def draw(seed, n=8):
        r = random.Random(seed)
        return [riichi_bot._draw_speed_weight(r) for _ in range(n)]

    check("同 seed 序列可复现", draw(20261216), draw(20261216))
    check("同 seed 值域都在 [1.3, 1.9]",
          all(1.3 <= x <= 1.9 for x in draw(20261216)), True)


def test_moments_and_clamp_mass():
    print("\n【大样本：均值、值域、round、两端截平点质量】")
    n = 20000
    rng = random.Random(20261216)
    xs = [riichi_bot._draw_speed_weight(rng) for _ in range(n)]

    check("样本数 20,000", len(xs), n)
    check("全部落在 [1.3, 1.9]", all(1.3 <= x <= 1.9 for x in xs), True)
    check("全部都是 round 到 3 位", all(x == round(x, 3) for x in xs), True)
    check("确实有 3 位小数的值（不是只 round 到 2 位）",
          any(x != round(x, 2) for x in xs), True)
    check("最小值 = 1.3（下界取到）", min(xs), 1.3)
    check("最大值 = 1.9（上界取到）", max(xs), 1.9)

    mean = sum(xs) / n
    #: 削平后 σ_eff ≈ 0.13，n=20,000 时标准误 ≈ 0.001；0.01 约 10 个标准误。
    check("大样本均值 ≈ 1.6（|误差| < 0.01）", abs(mean - 1.6) < 0.01, True)

    lo = xs.count(1.3)
    hi = xs.count(1.9)
    #: 理论 P(X ≤ 1.3) = P(X ≥ 1.9) = Φ(−2) ≈ 2.275%；n=20,000 时各约 455 个。
    #: 容差 [1.5%, 3.5%] 相对期望 ±150~245 个，约 7~11 个二项标准误，写稳。
    check("下界截平点 1.3 占比约 2.3%（1.5%~3.5%）",
          0.015 < lo / n < 0.035, True)
    check("上界截平点 1.9 占比约 2.3%（1.5%~3.5%）",
          0.015 < hi / n < 0.035, True)
    check("两端截平点质量大致对称（|lo−hi| ≤ 0.15×(lo+hi)）",
          abs(lo - hi) <= 0.15 * (lo + hi), True)
    check("两端不是只有一个孤立值（lo、hi 都 > 300）",
          lo > 300 and hi > 300, True)


def _run_main(argv, jitter=None):
    """用假 `run()` 跑 `main()`：返回 (rc, 每场 configure 后的 speed_weight)。"""
    orig_argv = sys.argv
    orig_run = riichi_bot.run
    orig_token = os.environ.get("MJAI_BOT_TOKEN")
    orig_jitter = os.environ.get("MJ_SPEED_JITTER")
    seen = []

    async def fake_run(url, token, **kwargs):
        seen.append(meld.current().speed_weight)
        return 0

    buf = io.StringIO()
    try:
        riichi_bot.run = fake_run
        os.environ["MJAI_BOT_TOKEN"] = "unit-test-token"
        if jitter is None:
            os.environ.pop("MJ_SPEED_JITTER", None)
        else:
            os.environ["MJ_SPEED_JITTER"] = jitter
        sys.argv = ["riichi_bot.py"] + list(argv)
        with contextlib.redirect_stdout(buf):
            rc = riichi_bot.main()
    finally:
        riichi_bot.run = orig_run
        sys.argv = orig_argv
        if orig_token is None:
            os.environ.pop("MJAI_BOT_TOKEN", None)
        else:
            os.environ["MJAI_BOT_TOKEN"] = orig_token
        if orig_jitter is None:
            os.environ.pop("MJ_SPEED_JITTER", None)
        else:
            os.environ["MJ_SPEED_JITTER"] = orig_jitter
    return rc, seen


def test_main_seed_and_jitter():
    print("\n【main()：--seed 复现、每半庄抽一次、MJ_SPEED_JITTER 语义】")
    orig_cfg = meld.current()
    seed = 20261216
    want = []
    rng = random.Random(seed)
    for _ in range(5):
        want.append(riichi_bot._draw_speed_weight(rng))
    try:
        rc1, seq1 = _run_main(["ranked", "--games", "5", "--seed", str(seed)])
        rc2, seq2 = _run_main(["ranked", "--games", "5", "--seed", str(seed)])
        check("main --seed 5 场都跑完（rc=0）", (rc1, rc2), (0, 0))
        check("main 每半庄 configure 一次，5 场记录 5 个值", len(seq1), 5)
        check("同 --seed 两次运行序列逐位一致", seq1, seq2)
        check("序列 = _draw_speed_weight(random.Random(seed)) 逐位",
              seq1, want)
        check("main 抽出的值全在 [1.3, 1.9]",
              all(1.3 <= x <= 1.9 for x in seq1), True)

        # 关：0/off/false/no（大小写、首尾空白都不敏感）→ 不抽样、保持原值
        for raw in ("0", "off", "OFF", "false", " False ", "no", "No"):
            meld.configure(speed_weight=1.234)
            rc, seq = _run_main(
                ["ranked", "--games", "3", "--seed", str(seed)], jitter=raw)
            check(f"MJ_SPEED_JITTER={raw!r} → 关：3 场都保持 1.234",
                  (rc, seq), (0, [1.234] * 3))

        # 开：不设置 / 1 / true / YES → 每半庄重新抽样
        for raw in (None, "1", "true", "YES"):
            meld.configure(speed_weight=1.234)
            rc, seq = _run_main(
                ["ranked", "--games", "3", "--seed", str(seed)], jitter=raw)
            check(f"MJ_SPEED_JITTER={raw!r} → 开：3 场都重抽且在值域内",
                  (rc, len(seq), all(1.3 <= x <= 1.9 for x in seq)),
                  (0, 3, True))
            check(f"MJ_SPEED_JITTER={raw!r} → 前 3 场 = 抽样序列前 3 个",
                  seq, want[:3])
    finally:
        meld.configure(cfg=orig_cfg)


def main() -> int:
    test_constants()
    test_draw_semantics()
    test_moments_and_clamp_mass()
    test_main_seed_and_jitter()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试。"""
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
