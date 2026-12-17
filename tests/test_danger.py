"""危险度查表的量纲、筋状态、字牌分档与 OppView 接线。

数值来自 `danger.CURVES` / `HONOR_ALPHA`、`HONOR_TURN_MN`、`HONOR_TURN_KIND`
（2026-12-16 数牌、2026-12-17 字牌巡目全量拟合）；这里钉的是操作口径：
1.0 还是 12.8% 的锚、CAP 2.0、半筋外侧比内侧危险、字牌按 (kind, m, n, 巡目) 的 26 参数 logistic、
z = n_suji_passed + 0.3 × 已打牌数。改表不该让这些挂。
"""
from __future__ import annotations

import math
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot.danger import (CAP, HALF5, HALF_IN, HALF_OUT, HONOR_ALPHA,
                          HONOR_TURN_KIND, HONOR_TURN_MN, MN_FIX, NO_SUJI, NORM,
                          ONE_SUJI, TURN_WEIGHT, WALL_FAR, WALL_NEAR, danger_of,
                          honor_danger, raw)
from mjbot.feat import extract
from mjbot.state import GameState


def main() -> int:
    ok = fail = 0

    def check(label, got, want):
        nonlocal ok, fail
        if got == want:
            ok += 1
            print(f"  ok   {label}")
        else:
            fail += 1
            print(f"  FAIL {label}\n         得到 {got!r}\n         期望 {want!r}")

    print("【量纲：1.0 ↔ 12.8%，CAP = 2.0】")
    check("z=10 的 5 无筋 ≈ 1.00", round(danger_of(5, NO_SUJI, 10), 2), 1.01)
    check("danger_of = min(CAP, raw/NORM)",
          round(danger_of(5, NO_SUJI, 10), 3),
          round(min(CAP, raw(5, NO_SUJI, 10) / NORM), 3))
    check("CAP 还是 2.0", CAP, 2.0)
    check("4 无筋 z=20 被封顶到 CAP", danger_of(4, NO_SUJI, 20), CAP)
    check("没有曲线超过 CAP",
          max(danger_of(k, s, z) for (k, s), pts in __import__("mjbot.danger", fromlist=["CURVES"]).CURVES.items() for z, _ in pts),
          CAP)

    print("\n【牌种顺序】")
    check("中张比幺九危险",
          danger_of(5, NO_SUJI, 10) > danger_of(1, NO_SUJI, 10), True)

    print("\n【筋状态：一筋 < 半筋5 < 无筋】")
    a = danger_of(5, ONE_SUJI, 10)
    b = danger_of(5, HALF5, 10)
    c = danger_of(5, NO_SUJI, 10)
    check("一筋 < 半筋", a < b, True)
    check("半筋 < 无筋", b < c, True)
    check("一筋表里 5 比 3 安全（边张坎张只能等 3/7 那侧）",
          danger_of(5, ONE_SUJI, 12) < danger_of(3, ONE_SUJI, 12), True)
    check("4 半筋：外侧通过 > 内侧通过",
          danger_of(4, HALF_OUT, 10) > danger_of(4, HALF_IN, 10), True)
    check("6 半筋：外侧通过 > 内侧通过",
          danger_of(6, HALF_OUT, 10) > danger_of(6, HALF_IN, 10), True)

    print("\n【z = n_suji_passed + 0.3 × 巡目：单调、连续、两端封顶】")
    check("z 3 < 7 < 12 < 18 < 19",
          danger_of(5, NO_SUJI, 3) < danger_of(5, NO_SUJI, 7)
          < danger_of(5, NO_SUJI, 12) < danger_of(5, NO_SUJI, 18)
          < danger_of(5, NO_SUJI, 19), True)
    check("z 是连续的（10.5 在 10 和 11 中间）",
          round(danger_of(5, NO_SUJI, 10.5), 6),
          round((danger_of(5, NO_SUJI, 10) + danger_of(5, NO_SUJI, 11)) / 2, 6))
    check("z 小于首格 → 取首格的值",
          danger_of(5, NO_SUJI, -3), danger_of(5, NO_SUJI, 0))
    check("z 大于末格 → 取末格的值",
          danger_of(5, NO_SUJI, 99), danger_of(5, NO_SUJI, 20))
    check("TURN_WEIGHT 是 0.3", TURN_WEIGHT, 0.3)

    print("\n【数字牌 (m, n, 壁) 修正：2026-12-16 全量拟合】")
    check("带修正：m1n1,v1=v2=0 = base × MN_FIX × 两张壁表的 v=0 格",
          round(danger_of(5, NO_SUJI, 10, m=1, n=1, v1=0, v2=0), 6),
          round(min(CAP, raw(5, NO_SUJI, 10) / NORM
                    * MN_FIX[(NO_SUJI, 0, 1)]
                    * WALL_NEAR[(NO_SUJI, 5)][0]
                    * WALL_FAR[(NO_SUJI, 5)][0]), 6))
    check("场上可见多 1 张 → 更安全（无筋 5 号 @z10：m2n1 < m1n1）",
          danger_of(5, NO_SUJI, 10, m=2, n=1, v1=0, v2=0) <
          danger_of(5, NO_SUJI, 10, m=1, n=1, v1=0, v2=0), True)
    check("同 m 下自己手牌越多略危险（m=2：n=2 > n=1）",
          danger_of(5, NO_SUJI, 10, m=2, n=2, v1=0, v2=0) >
          danger_of(5, NO_SUJI, 10, m=2, n=1, v1=0, v2=0), True)
    check("m=4（四张全见 / 自己手里第 4 张）→ 0",
          danger_of(5, NO_SUJI, 10, m=4, n=1, v1=0, v2=0), 0.0)
    check("m=4 不管 n（n=4 也 0）",
          danger_of(5, NO_SUJI, 10, m=4, n=4, v1=0, v2=0), 0.0)
    check("紧邻壁 v1 越大越安全（5 号/无筋/m1n1）",
          danger_of(5, NO_SUJI, 10, m=1, n=1, v1=0, v2=0) >
          danger_of(5, NO_SUJI, 10, m=1, n=1, v1=4, v2=0) >
          danger_of(5, NO_SUJI, 10, m=1, n=1, v1=8, v2=0), True)
    check("隔一壁 v2 越大越安全（5 号/无筋/m1n1）",
          danger_of(5, NO_SUJI, 10, m=1, n=1, v1=0, v2=0) >
          danger_of(5, NO_SUJI, 10, m=1, n=1, v1=0, v2=4) >
          danger_of(5, NO_SUJI, 10, m=1, n=1, v1=0, v2=8), True)
    check("n=0（自己手里没有这张）回退旧口径",
          danger_of(5, NO_SUJI, 10, m=2, n=0, v1=4, v2=4),
          danger_of(5, NO_SUJI, 10))
    check("越界 v 夹到表的末格",
          danger_of(5, NO_SUJI, 10, m=1, n=1, v1=99, v2=99),
          danger_of(5, NO_SUJI, 10, m=1, n=1, v1=8, v2=8))
    check("所有带修正的值都不超过 CAP",
          max(danger_of(k, st, z, m=1, n=1, v1=0, v2=0)
              for k in range(1, 10) for st in (NO_SUJI, ONE_SUJI)
              for z in (0, 5, 10, 15, 20)) <= CAP, True)

    print("\n【字牌：kind 11~15 × m 已出现枚（含自己手牌）× n 自己手牌枚 × 巡目（26 参数 logistic）】")

    def _sig(z):
        return 1.0 / (1.0 + math.exp(-z))

    def _honor_formula(kind, m, n, turn):
        if m == 3:
            alpha = HONOR_ALPHA[(0, 3, n)]
            slope = HONOR_TURN_MN[(3, 0)]
        else:
            alpha = HONOR_ALPHA[(kind, m, n)]
            slope = HONOR_TURN_MN[(m, n)] + HONOR_TURN_KIND.get(kind, 0.0)
        return min(CAP, 10.0 * _sig(alpha + slope * turn) / NORM)

    check("客风 m1n1 < 场风 m1n1 < 自风 m1n1",
          honor_danger(11, 1, 1) < honor_danger(13, 1, 1) < honor_danger(12, 1, 1),
          True)
    check("m=2 时 n=2 比 n=1 危险（同一张牌自己手里拿得越多越警惕）",
          honor_danger(15, 2, 2) > honor_danger(15, 2, 1), True)
    check("可见枚越多越安全：m1 > m2 > m3 > m4",
          honor_danger(15, 1, 1) > honor_danger(15, 2, 1)
          > honor_danger(15, 3, 1) > honor_danger(15, 4, 1), True)
    check("三元 m1n1 turn=0 基线 ≈ 0.17（不再是旧边缘值 0.65）",
          round(honor_danger(15, 1, 1), 2), 0.17)
    check("同一格随巡目加深严格变危险（未封顶前）",
          honor_danger(11, 1, 1, 0) < honor_danger(11, 1, 1, 5)
          < honor_danger(11, 1, 1, 10) < honor_danger(11, 1, 1, 15)
          < honor_danger(11, 1, 1, 20), True)
    check("晚巡撞 CAP（自风 m1n1 t=30 → 2.0）", honor_danger(12, 1, 1, 30), CAP)
    check("m<3 公式 = α + (β_mn + δ_kind)·turn",
          round(honor_danger(15, 1, 1, 10), 10), round(_honor_formula(15, 1, 1, 10), 10))
    check("连风无额外斜率（δ 缺省 0）",
          round(honor_danger(14, 1, 1, 10), 10),
          round(min(CAP, 10.0 * _sig(HONOR_ALPHA[(14, 1, 1)] + HONOR_TURN_MN[(1, 1)] * 10) / NORM), 10))
    _m1n1_slopes = [HONOR_TURN_MN[(1, 1)] + HONOR_TURN_KIND.get(k, 0.0) for k in (14, 13, 15, 12, 11)]
    check("m1n1 巡目斜率排序：连风 > 场风 > 三元 > 自风 > 客风",
          _m1n1_slopes == sorted(_m1n1_slopes, reverse=True), True)
    check("m=3 只点单骑、kind 合并：同 n、同巡目下 5 kind 危险度完全相同",
          len({round(honor_danger(k, 3, 2, 9), 12) for k in (11, 12, 13, 14, 15)}), 1)
    check("m=3 n 仍分档（n=2 与 n=1 不同）",
          honor_danger(11, 3, 2, 9) != honor_danger(11, 3, 1, 9), True)
    check("m=3 公式 = α[0,3,n] + β_m3·turn（不加 kind 修正）",
          round(honor_danger(12, 3, 2, 9), 10), round(_honor_formula(12, 3, 2, 9), 10))
    check("m=4 暂记 0（含三元 m4n3）；模型不含 m=4 格",
          (max(honor_danger(k, 4, n, t) for k in (11, 12, 13, 14, 15)
               for n in (1, 2, 3, 4) for t in (0, 10, 20)),
           [c for c in HONOR_ALPHA if c[1] >= 4]),
          (0.0, []))
    check("所有字牌格（m<4）在 t=0..20 都不超过 CAP",
          max(honor_danger(k, m, n, t) for k in (11, 12, 13, 14, 15)
              for m in range(1, 4) for n in range(1, m + 1) for t in range(0, 21)) <= CAP, True)

    print("\n【OppView.danger：风位 / 可见数 / n_dahai 都接进来了】")
    s = GameState()
    s.apply({"type": "start_game", "id": 0})
    s.apply({
        "type": "start_kyoku", "bakaze": "E", "kyoku": 1, "honba": 0,
        "kyotaku": 0, "oya": 0, "dora_marker": "1p", "scores": [25000] * 4,
        "tehais": [["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s",
                    "5m", "5m", "7s", "E"] if i == 0 else ["?"] * 13
                   for i in range(4)],
    })
    s.apply({"type": "tsumo", "actor": 1, "pai": "4m"})
    s.apply({"type": "dahai", "actor": 1, "pai": "4m", "tsumogiri": True})
    o = extract(s).opps[0]
    check("打过的那张 = 0", o.danger(3), 0.0)
    check("1m 成了筋，比无筋的 2m 安全", o.danger(0) < o.danger(1), True)
    check("现物比任何筋都安全", o.danger(3) < o.danger(0), True)
    check("对手 seat_wind = 南（28）", o.seat_wind, 28)
    check("round_wind = 东（27）", o.round_wind, 27)
    check("seen 里 4m 有 1 张可见", o.seen[3], 1)
    check("见到的 1p 宝牌指示牌也进了 seen", o.seen[9], 1)
    check("n_dahai 是自己已打出的张数（此时 0）", o.n_dahai, 0)
    check("数字牌 z 曲线 × m,n,壁 修正（danger_of 同参）",
          o.danger(4),
          danger_of(5, NO_SUJI, o.n_suji_passed + TURN_WEIGHT * o.n_dahai,
                    m=o.seen[4] + o.own[4], n=o.own[4],
                    v1=o.seen[3] + o.own[3] + o.seen[5] + o.own[5],
                    v2=o.seen[2] + o.own[2] + o.seen[6] + o.own[6]))
    own4 = [0] * 34; own4[4] = 1
    seen4 = [0] * 34; seen4[4] = 3
    o_m4 = replace(o, own=tuple(own4), seen=tuple(seen4))
    check("OppView：自己手里第 4 张（m=4）→ 0", o_m4.danger(4), 0.0)

    s.n_dahai[0] = 10
    o10 = extract(s).opps[0]
    check("n_dahai 变大 → z 上移 → 更危险",
          o10.danger(4) > o.danger(4), True)
    check("turn 的权重确实是 0.3（z=2+3=5）",
          round(o10.danger(4), 6),
          round(danger_of(5, NO_SUJI, o.n_suji_passed + 3.0,
                          m=o10.seen[4] + o10.own[4], n=o10.own[4],
                          v1=o10.seen[3] + o10.own[3] + o10.seen[5] + o10.own[5],
                          v2=o10.seen[2] + o10.own[2] + o10.seen[6] + o10.own[6]), 6))

    print("  ——字牌走 kind/m/n——")
    base = replace(o, safe=frozenset(), suji_passed=frozenset(), n_dahai=0,
                   seat_wind=28, round_wind=27)
    own = [0] * 34; own[28] = 1                     # 自己 1 张南
    seen = [0] * 34                                 # 公开 0 张南 → m=1,n=1
    h1 = replace(base, own=tuple(own), seen=tuple(seen))
    check("自风 m1n1 = honor_danger(12,1,1)",
          round(h1.danger(28), 6), round(honor_danger(12, 1, 1), 6))
    seen2 = list(seen); seen2[28] = 1              # 公开 1 + 自己 1 → m=2,n=1
    h2 = replace(base, own=tuple(own), seen=tuple(seen2))
    check("m 从 1 到 2（n=1）更安全", h2.danger(28) < h1.danger(28), True)
    own2 = list(own); own2[28] = 2; seen3 = list(seen); seen3[28] = 0  # m=2,n=2
    h3 = replace(base, own=tuple(own2), seen=tuple(seen3))
    check("m=2 时 n=2 比 n=1 危险", h3.danger(28) > h2.danger(28), True)
    # 换 seat_wind 从 28（南）到 27（东）：南从自风变成客风
    h4 = replace(h1, seat_wind=27)
    check("风位一换，字牌 kind 跟着换（南：自风 → 客风）",
          h4.danger(28) == honor_danger(11, 1, 1), True)
    own_e = [0] * 34; own_e[27] = 1               # 自己 1 张东，座位/场风都是东 → 连风
    h5 = replace(h4, own=tuple(own_e), seen=tuple([0] * 34))
    check("连风走 kind 14", h5.danger(27) == honor_danger(14, 1, 1), True)
    h1_t10 = replace(h1, n_dahai=10)
    check("字牌也吃 n_dahai：h1(n_dahai=10).danger(28) == honor_danger(12,1,1,10)",
          round(h1_t10.danger(28), 6), round(honor_danger(12, 1, 1, 10), 6))
    check("n_dahai 变大 → 字牌更危险", h1_t10.danger(28) > h1.danger(28), True)

    print("\n【危险度因子表.md：每张表的列数与表头一致，数据格不为空】")
    root = Path(__file__).resolve().parents[1]
    tbl_bad = []
    ncol = 0
    for ln_no, ln in enumerate(
            (root / "危险度因子表.md").read_text(encoding="utf-8").split("\n"), 1):
        t = ln.strip()
        if not t.startswith("|"):
            ncol = 0
            continue
        cells = [c.strip() for c in t.strip("|").split("|")]
        if ncol and all(c and set(c) <= set("-:") for c in cells):
            continue                              # 分隔行
        if not ncol:
            ncol = len(cells)
        elif len(cells) != ncol:
            tbl_bad.append((ln_no, "列数", len(cells), ncol))
        elif not all(cells):
            tbl_bad.append((ln_no, "空单元格"))
    check("每张表每行列数 = 表头列数且无空单元格（半筋数据行 10 列，牌/状态已拆开）",
          tbl_bad, [])

    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    return 0 if fail == 0 else 1


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
