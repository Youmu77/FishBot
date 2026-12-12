"""引擎在「能报和」的那一刻，到底给不给鸣牌选项。

    python tools/check/probe_claim_legal.py 200

## 为什么要这个

2026-12-10 那批门槛 A/B 报了 9 条 `[map]`，全是「能和却想鸣」：

    want  chi 7m / pon 2m
    legal [hora, none]

我据此判断「引擎在能报和时只给 hora / none，不允许见逃 + 鸣牌」。但这个判断
**只从一个样例推出来**，没验证过。用户 03:5x 追问「理论上不应该是不允许见逃，
难道打 7m 的不是上家」——上家方向是对的（`act.py:2075` 是 `target == (me - 1) % 4`，
样例 `me=2, target=1` 符合），所以怀疑就落在「引擎到底会不会同时给这两类」。

## 量什么

把每个 claim 回合的 `legal` 按 `action_type` 分堆，数三类：

1. `hora` —— 有和牌选项的时刻
2. 同时有 `chi` / `pon` / `daiminkan` 的时刻
3. **既有 hora 又有鸣牌**的时刻 ← 这是关键的那个数

如果 (3) 恒为 0，说明「能报和时引擎不给鸣」是引擎的硬行为，`_on_opponent_discard`
里那条「见逃只能过」就是对的。如果 (3) 有值，说明我的判断错了，那些 `[map]`
另有原因（比如 bot 手里的牌根本吃不了，是 `_meld_prepare` 的形态判断漏了东西）。
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "tune"))

import run_env                                         # noqa: E402
from riichienv import ActionType                       # noqa: E402
from mjbot.feat import wall_left                       # noqa: E402
from tools.tune import quad                            # noqa: E402

MELD_TYPES = (ActionType.Chi, ActionType.Pon, ActionType.Daiminkan)
HORA_TYPES = (ActionType.Tsumo, ActionType.Ron)

ST = Counter()
#: `wall_left` → [claim 次数, 有鸣牌选项的次数]
BY_WALL: dict[int, list[int]] = defaultdict(lambda: [0, 0])

_orig = run_env.BotSeat.act


def patched(self, legal, obs):
    types = {a.action_type for a in legal}
    has_hora = any(t in types for t in HORA_TYPES)
    has_meld = any(t in types for t in MELD_TYPES)
    claim = has_hora or has_meld or ActionType.Pass in types

    if claim:
        wl = wall_left(self.state)
        b = BY_WALL[wl]
        b[0] += 1
        if has_meld:
            b[1] += 1
        ST["claim"] += 1
        if has_hora:
            ST["hora"] += 1
            if has_meld:
                ST["hora_and_meld"] += 1
        if has_meld:
            ST["meld"] += 1
    return _orig(self, legal, obs)


run_env.BotSeat.act = patched

n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
cfg, _kw = quad._build("")
for i in range(n):
    run_env.play_lineup(42100007 + 6181 * i, {s: cfg for s in range(4)})

run_env.BotSeat.act = _orig

print(f"\n{n} 场\n")
print("| 量 | 次数 |")
print("|---|---|")
print(f"| claim 回合（有和/鸣/过） | {ST['claim']} |")
print(f"| 其中**有和牌选项** | {ST['hora']} |")
print(f"| 其中**有鸣牌选项** | {ST['meld']} |")
print(f"| **既有和牌又有鸣牌** | **{ST['hora_and_meld']}** |")

print("\n### 按牌山余量分桶：引擎给不给鸣牌选项\n")
print("| `wall_left` | claim 次数 | 有鸣牌选项 | 有鸣牌的占比 |")
print("|---|---|---|---|")
for wl in sorted(BY_WALL):
    c, m = BY_WALL[wl]
    print(f"| {wl} | {c} | {m} | {100.0*m/max(1,c):.1f}% |")

