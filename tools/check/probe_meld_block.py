"""已有副露时，鸣牌候选卡在哪儿。

门槛降到 0 也几乎不变（2 组 → 3 组只有 14~19 次），说明不是门槛的事：
要么候选在 V 之前就被挡了，要么 V 本身是负的。这个脚本把两条路都数出来。

    python tools/check/probe_meld_block.py           # 40 场
    python tools/check/probe_meld_block.py 100

分三类记：
- **听牌早退**：`_meld_prepare` 里 `before <= 0 and not meld_when_tenpai` 直接返回 None
- **形态筛**：`_meld_shape_blocked`（吃禁 / 碰要役牌）
- **V 不过线**：进到 `_meld_accept` 之后 V < 门槛；同时记 V 的三维分解

按「鸣之前手里已有几组」分桶输出。副露 2 组（need=2）那桶是重点——
人类从 2 组走到 3 组是 20.6%，bot 只有 7.1%。
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

import mjbot.act as act                                # noqa: E402
from mjbot.meld import MeldConfig, configure           # noqa: E402

configure(cfg=MeldConfig(enabled=True, meld_threshold_by_count=(0.20, 0.20, 0.20, 0.20)))

#: 桶 = 鸣之前已有几组副露
tenpai_block: Counter = Counter()
shape_block: Counter = Counter()
accept_called: Counter = Counter()
accept_ok: Counter = Counter()
#: 每桶的 V 分解累加（dspeed, dpoints, dsafety, v, route, defend）
vsum: dict[int, list[float]] = defaultdict(lambda: [0.0] * 6)
vcnt: Counter = Counter()
#: V 不过线时的分项
rej_sum: dict[int, list[float]] = defaultdict(lambda: [0.0] * 6)

_orig_prepare = act._meld_prepare
_orig_accept = act._meld_accept
_orig_value = act._meld_value
_orig_yaku = act._meld_yaku_gain

#: 已有 1 组时，役潜力分的前后值（只看 after > 0 那条路）
pot: dict[int, list[float]] = defaultdict(lambda: [0.0] * 6)
potn: Counter = Counter()


def yaku_gain(t, kind, win_tile, after_counts, discard, after, consumed):
    has_yaku, yaku_pts, yaku_prog = _orig_yaku(
        t, kind, win_tile, after_counts, discard, after, consumed)
    k = len(t.state.melds[t.me])
    if after > 0 and t.cfg.potential_pts_per_point:
        from mjbot.potential import yaku_value as _yv
        melds_now = list(t.state.melds[t.me])
        flat_now = [x for m in melds_now for x in m["tiles"]]
        flat_after = flat_now + [win_tile] + list(consumed)
        b13 = list(t.counts)
        if t.state.drawn is not None and b13[t.state.drawn] > 0:
            b13[t.state.drawn] -= 1
        after_hand = list(after_counts)
        after_hand[discard] -= 1
        sw = t.state.seat_wind(t.me)
        rw = t.state.round_wind()
        vb = _yv(b13, flat_now, len(melds_now), sw, rw)
        va = _yv(after_hand, flat_after, len(melds_now) + 1, sw, rw)
        cells = pot[k]
        cells[0] += vb
        cells[1] += va
        cells[2] += (va - vb) * t.cfg.potential_pts_per_point
        cells[3] += after
        cells[4] += t.before
        #: 归一化版：除以「还差几个面子」，把「块数变少」这个机械下降除掉
        nb = max(1, 4 - len(melds_now))
        na = max(1, 4 - (len(melds_now) + 1))
        cells[5] += (va / na - vb / nb) * t.cfg.potential_pts_per_point
        potn[k] += 1
    return has_yaku, yaku_pts, yaku_prog


def prepare(state, tile, counts):
    r = _orig_prepare(state, tile, counts)
    k = len(state.melds[state.me or 0])
    if r is None:
        tenpai_block[k] += 1
    return r


def accept(t, kind, win_tile, after_counts, banned, consumed):
    k = len(t.state.melds[t.me])
    accept_called[k] += 1
    ok, discard = _orig_accept(t, kind, win_tile, after_counts, banned, consumed)
    if ok:
        accept_ok[k] += 1
    return ok, discard


def value(t, kind, win_tile, after_counts, discard, after, eff, consumed):
    v, has_yaku, yaku_prog = _orig_value(t, kind, win_tile, after_counts,
                                          discard, after, eff, consumed)
    k = len(t.state.melds[t.me])
    cells = vsum[k]
    cells[0] += v.d_speed
    cells[1] += v.d_points
    cells[2] += v.d_safety
    vcnt[k] += 1
    return v, has_yaku, yaku_prog


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    act._meld_prepare = prepare
    act._meld_accept = accept
    act._meld_value = value
    act._meld_yaku_gain = yaku_gain
    from run_env import play_one

    for i in range(n):
        try:
            play_one(9000 + i)
        except Exception as exc:                        # noqa: BLE001
            print("  场次出错：", exc)

    print(f"\n{n} 场\n")
    print("| 已有组数 | 听牌早退 | 形态筛后进 accept | 鸣了 |")
    print("|---|---|---|---|")
    for k in sorted(set(list(tenpai_block) + list(accept_called))):
        print(f"| {k} | {tenpai_block[k]:,} | {accept_called[k]:,} "
              f"| {accept_ok[k]:,} |")

    print("\n**进到 accept 的候选，三维增量均值**（V 平摊前的原始量）\n")
    print("| 已有组数 | 样本 | Δspeed | Δpoints | Δsafety |")
    print("|---|---|---|---|---|")
    for k in sorted(vcnt):
        c = vcnt[k]
        if not c:
            continue
        cells = vsum[k]
        print(f"| {k} | {c:,} | {cells[0] / c:.3f} | {cells[1] / c:.3f} "
              f"| {cells[2] / c:.3f} |")

    print("\n**役潜力分：鸣之前 vs 鸣之后**（`potential_pts_per_point=220` 那条）\n")
    print("| 已有组数 | 样本 | 平均向听 前→后 | yaku_value 前 | 后 "
          "| 换算点数（直接差） | 归一化后 |")
    print("|---|---|---|---|---|---|---|")
    for k in sorted(potn):
        c = potn[k]
        cells = pot[k]
        print(f"| {k} | {c:,} | {cells[4] / c:.2f} → {cells[3] / c:.2f} "
              f"| {cells[0] / c:.3f} | {cells[1] / c:.3f} "
              f"| {cells[2] / c:+.0f} | {cells[5] / c:+.0f} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
