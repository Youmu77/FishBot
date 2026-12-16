"""状态层：事件折叠对不对。

只测那种「不测就一定会错、错了还很难从对局里看出来」的东西：
副露的明暗、赤五的账、加杠是**替换**已有的碰而不是多出一组。

    python test_state.py
"""


import sys
from pathlib import Path

#: 让 `python tests/test_state.py` 和 `python -m tests.test_state` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sys

sys.path.insert(0, ".")

from mjbot.state import GameState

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


def fresh(tehai):
    """开一局，手牌给定（13 张），其余三家是 ?。"""
    s = GameState()
    s.apply({"type": "start_game", "id": 0})
    s.apply({
        "type": "start_kyoku", "bakaze": "E", "kyoku": 1, "honba": 0,
        "kyotaku": 0, "oya": 0, "dora_marker": "1p",
        "scores": [25000] * 4,
        "tehais": [tehai] + [["?"] * 13 for _ in range(3)],
    })
    return s


def main() -> int:
    global ok, fail
    BASE = ["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s",
            "E", "5m", "5m", "5m"]

    print("== 副露的明暗 ==")
    s = fresh(BASE)
    s.apply({"type": "pon", "actor": 0, "target": 1, "pai": "5m",
             "consumed": ["5m", "5m"]})
    check("碰记成明", s.melds[0][0]["open"], True)
    check("碰之后 need 从 4 变 3", s.need, 3)
    check("碰算一组明副露", s.n_open_melds(0), 1)

    s = fresh(["1m", "2m", "3m", "4m", "4m", "4m", "4m", "5p", "6p", "7p",
               "8s", "9s", "E"])
    s.apply({"type": "ankan", "actor": 0, "consumed": ["4m", "4m", "4m", "4m"]})
    check("暗杠记成暗", s.melds[0][0]["open"], False)
    check("暗杠也是一组", len(s.melds[0]), 1)
    check("暗杠不算明副露组数", s.n_open_melds(0), 0)

    # 暗杠 + 明副露混合：melds 两组，但按次数取格用的明副露组数只算碰那一组。
    s = fresh(["4m", "4m", "4m", "4m", "5m", "5m", "5m", "1p", "2p", "3p",
               "7s", "8s", "9s"])
    s.apply({"type": "ankan", "actor": 0, "consumed": ["4m"] * 4})
    s.apply({"type": "pon", "actor": 0, "target": 1, "pai": "5m",
             "consumed": ["5m", "5m"]})
    check("暗杠 + 碰：melds 两组、明副露只算 1 组",
          (len(s.melds[0]), s.n_open_melds(0)), (2, 1))
    check("  need 仍按摆了几组面子算（暗杠占一组）", s.need, 2)

    s = fresh(BASE)
    s.apply({"type": "daiminkan", "actor": 0, "target": 1, "pai": "5m",
             "consumed": ["5m", "5m", "5m"]})
    check("大明杠算一组明副露", s.n_open_melds(0), 1)

    print("\n== 加杠：替换已有的碰，不是多一组 ==")
    s = fresh(BASE)
    s.apply({"type": "pon", "actor": 0, "target": 1, "pai": "5m",
             "consumed": ["5m", "5m"]})
    before = len(s.hand)
    s.apply({"type": "kakan", "actor": 0, "pai": "5m",
             "consumed": ["5m", "5m", "5m"]})
    check("加杠之后还是一组副露", len(s.melds[0]), 1)
    check("  类型记成 kakan", s.melds[0][0]["kind"], "kakan")
    check("  这一组变成四张", len(s.melds[0][0]["tiles"]), 4)
    check("  手里少了一张", len(s.hand), before - 1)
    check("  加杠不改变 need", s.need, 3)
    check("  加杠仍算一组明副露", s.n_open_melds(0), 1)

    print("\n== 赤五的账 ==")
    s = fresh(["1m", "2m", "3m", "5mr", "4p", "5p", "6p", "7s", "8s", "9s",
               "E", "E", "6m"])
    check("开局数出赤五", s.my_red, 1)
    s.apply({"type": "tsumo", "actor": 0, "pai": "5pr"})
    check("摸到赤五 +1", s.my_red, 2)
    s.apply({"type": "dahai", "actor": 0, "pai": "6m", "tsumogiri": False})
    check("打普通牌不动赤五", s.my_red, 2)
    s.apply({"type": "tsumo", "actor": 0, "pai": "9s"})
    s.apply({"type": "dahai", "actor": 0, "pai": "5mr", "tsumogiri": False})
    check("打赤五 -1", s.my_red, 1)

    # 从别人那里吃进来一张赤五，也算我的
    s = fresh(["1m", "2m", "3m", "5mr", "4p", "5p", "6p", "4s", "6s", "9s",
               "E", "E", "6m"])
    s.apply({"type": "chi", "actor": 0, "target": 3, "pai": "5sr",
             "consumed": ["4s", "6s"]})
    check("吃进别人的赤五也算", s.my_red, 2)

    print("\n== 赤五：挪动不是进出 ==")
    # 2026-12-05 拿 riichienv 的 136 观测对账时抓到的真 bug。
    # 原来 `_take_meld` 对 `consumed` 里每一张赤五都 +1，于是「碰掉自己手上的
    # 赤五」时，同一张被数了两遍——摸进来时一次，碰出去时又一次。赤宝多算一张，
    # 多一番，而且不报错。真引擎跑到第 377 步才露出来。
    s = fresh(["5sr", "5s", "1m", "2m", "3m", "4p", "6p", "7s", "8s",
               "9s", "E", "S", "W"])
    check("开局数出 1 张赤五", s.my_red, 1)
    s.apply({"type": "pon", "actor": 0, "target": 1, "pai": "5s",
             "consumed": ["5sr", "5s"]})
    check("碰掉自己的赤五，总数仍是 1", s.my_red, 1)
    check("那张赤五进了副露", any(m["kind"] == "pon" and m["tiles"].count(22) == 3
                                  for m in s.melds[0]), True)

    s = fresh(["5s", "5s", "1m", "2m", "3m", "4p", "6p", "7s", "8s",
               "9s", "E", "S", "W"])
    check("这手一张赤五都没有", s.my_red, 0)
    s.apply({"type": "pon", "actor": 0, "target": 1, "pai": "5sr",
             "consumed": ["5s", "5s"]})
    check("碰来别人的赤五，+1", s.my_red, 1)

    print("\n== 里宝 ==")
    s = fresh(BASE)
    check("开局没有里宝指示牌", s.ura_markers, [])
    s.apply({"type": "hora", "actor": 1, "target": 0,
             "ura_dora_markers": ["3s"],
             "deltas": [0, 0, 0, 0]})
    check("和牌事件带来里宝指示牌", s.ura_markers, [20])  # 3s = 18+2

    print("\n== 杠翻的新宝牌 ==")
    s = fresh(BASE)
    check("开局一张宝牌指示牌", len(s.dora_markers), 1)
    s.apply({"type": "dora", "dora_marker": "4s"})
    check("杠后多一张", len(s.dora_markers), 2)

    print("\n== 立直宣言牌 ==")
    # `riichi[s]` 只能回答「这家人立直了没有」，回答不了「**这一张**是不是他的
    # 宣言牌」。而破一发（`ippatsu_break_bonus`）只对那一张成立，所以得单独记。
    s = fresh(BASE)
    s.apply({"type": "tsumo", "actor": 1, "pai": "9p"})
    s.apply({"type": "reach", "actor": 1})
    check("刚收到 reach：还没打出宣言牌", s.riichi_decl_actor, None)
    s.apply({"type": "dahai", "actor": 1, "pai": "1s", "tsumogiri": True})
    check("宣言牌认出来了", s.riichi_decl_actor, 1)
    check("宣言牌落下 → 一发窗口开启", s.ippatsu_live[1], True)
    s.apply({"type": "reach_accepted", "actor": 1})
    check("reach_accepted 之后还记着", s.riichi_decl_actor, 1)
    check("reach_accepted 之后一发仍有效", s.ippatsu_live[1], True)
    s.apply({"type": "tsumo", "actor": 2, "pai": "9p"})
    s.apply({"type": "dahai", "actor": 2, "pai": "2s", "tsumogiri": True})
    check("下一家一打牌就清掉", s.riichi_decl_actor, None)
    check("别家摸牌 / 打牌不清一发", s.ippatsu_live[1], True)
    s.apply({"type": "tsumo", "actor": 1, "pai": "9p"})
    check("立直家下一次摸牌才清一发", s.ippatsu_live[1], False)

    # 自己立直：`riichi_pending` 走的是另一条路，宣言牌同样要记下来
    s = fresh(BASE)
    s.apply({"type": "tsumo", "actor": 0, "pai": "9p"})
    s.apply({"type": "reach", "actor": 0})
    check("自己宣言时 pending 打开", s.riichi_pending, True)
    s.apply({"type": "dahai", "actor": 0, "pai": "1s", "tsumogiri": True})
    check("自己的宣言牌也记下来", s.riichi_decl_actor, 0)
    check("打完之后 pending 关掉", s.riichi_pending, False)

    # 完整一发窗口：别家打出的牌（不是宣言牌）在这一巡内被鸣，也破一发
    s = fresh(BASE)
    s.apply({"type": "tsumo", "actor": 1, "pai": "9p"})
    s.apply({"type": "reach", "actor": 1})
    s.apply({"type": "dahai", "actor": 1, "pai": "1s", "tsumogiri": True})
    s.apply({"type": "reach_accepted", "actor": 1})
    check("宣言牌之后一发仍有效", s.ippatsu_live[1], True)
    s.apply({"type": "tsumo", "actor": 2, "pai": "9p"})
    s.apply({"type": "dahai", "actor": 2, "pai": "2s", "tsumogiri": True})
    check("一发巡内、别家打出的不是宣言牌，仍有效", s.ippatsu_live[1], True)
    s.apply({"type": "pon", "actor": 3, "target": 2, "pai": "2s",
             "consumed": ["2s", "2s"]})
    check("别家鸣牌把一发破掉", s.ippatsu_live, [False] * 4)

    print("\n== 已打出的张数（危险度 z 的巡目） ==")
    s = fresh(BASE)
    s.apply({"type": "tsumo", "actor": 1, "pai": "9p"})
    s.apply({"type": "dahai", "actor": 1, "pai": "9p", "tsumogiri": True})
    check("dahai 后该家 +1", s.n_dahai, [0, 1, 0, 0])
    s.apply({"type": "dahai", "actor": 0, "pai": "1m", "tsumogiri": True})
    s.apply({"type": "pon", "actor": 1, "target": 0, "pai": "1m",
             "consumed": ["1m", "1m"]})
    check("被碰走的打牌也算（river 少牌不影响）", s.n_dahai[0], 1)
    s.apply({"type": "start_kyoku", "bakaze": "S", "kyoku": 1, "honba": 0,
             "kyotaku": 0, "oya": 1, "dora_marker": "1p",
             "scores": [25000] * 4,
             "tehais": [BASE] + [["?"] * 13 for _ in range(3)]})
    check("下一局清零", s.n_dahai, [0, 0, 0, 0])

    print(f"\n{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
