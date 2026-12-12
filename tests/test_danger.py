"""危险度查表的量纲和顺序。**这些断言是钉住量纲的，不是钉住数值的。**

数值会随统计标定改（`danger.CURVES`），所以这里只钉三件事：
锚点在哪、谁比谁危险、`n` 变大时往哪边走。改数据不该让这些挂。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot.danger import (HALF_SUJI, NO_SUJI, ONE_SUJI, NORM, danger_of,
                          raw)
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

    print("【量纲：中张无筋 @ 7.1 组 = 1.00】")
    check("锚点", round(danger_of(5, NO_SUJI, 7.1), 2), 1.00)
    check("锚点的原始值 = NORM", raw(5, NO_SUJI, 7.1), NORM)

    print("\n【牌种顺序】")
    check("中张比幺九危险",
          danger_of(5, NO_SUJI, 7.1) > danger_of(1, NO_SUJI, 7.1), True)
    check("字牌比幺九安全",
          danger_of(11, NO_SUJI, 7.1) < danger_of(1, NO_SUJI, 7.1), True)
    check("四六比五不低（实测数据如此）",
          danger_of(4, NO_SUJI, 7.1) >= danger_of(5, NO_SUJI, 7.1), True)

    print("\n【筋状态：一筋 < 半筋 < 无筋】")
    a = danger_of(5, ONE_SUJI, 7.1)
    b = danger_of(5, HALF_SUJI, 7.1)
    c = danger_of(5, NO_SUJI, 7.1)
    check("一筋 < 半筋", a < b, True)
    check("半筋 < 无筋", b < c, True)
    check("一筋表里 4~6 比 3、7 安全（边张坎张只能等 3/7 那侧）",
          danger_of(5, ONE_SUJI, 12) < danger_of(3, ONE_SUJI, 12), True)

    print("\n【n 变大 → 无筋牌更危险】")
    check("3 < 7.1 < 12",
          danger_of(5, NO_SUJI, 3) < danger_of(5, NO_SUJI, 7.1)
          < danger_of(5, NO_SUJI, 12), True)
    check("无筋曲线 12 组以上封顶（18 组时不存在无筋牌）",
          raw(5, NO_SUJI, 18), raw(5, NO_SUJI, 12))

    print("\n【OppView.danger】")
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

    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    return 0 if fail == 0 else 1


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
