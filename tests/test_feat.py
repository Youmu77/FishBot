"""特征视图：数对不对，以及「打完一张之后」那个口径守得住守不住。

只测那种「不测就会悄悄算错、而且错得不明显」的东西：
14 张牌算出来的假数、暗杠算不算破门清、筋的判定方向。

    python test_feat.py
"""


import sys
from pathlib import Path

#: 让 `python tests/test_feat.py` 和 `python -m tests.test_feat` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import json
import os
import sys

sys.path.insert(0, ".")

from mjbot.feat import discard_options, extract, wall_left
from mjbot.state import GameState
from mjbot.tiles import to_id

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


def fresh(tehai, me=0):
    """开一局，手牌给定（13 张），其余三家是 ?。"""
    s = GameState()
    s.apply({"type": "start_game", "id": me})
    s.apply({
        "type": "start_kyoku", "bakaze": "E", "kyoku": 1, "honba": 0,
        "kyotaku": 0, "oya": 0, "dora_marker": "1p",
        "scores": [25000] * 4,
        "tehais": [tehai if i == me else ["?"] * 13 for i in range(4)],
    })
    return s


# ── 一、听牌时的手牌 ────────────────────────────────────────────


def test_tenpai():
    print("\n【听牌：14 张要按打完一张之后的算】")
    s = fresh(["1m", "2m", "3m", "4m", "5m", "6m",
               "7p", "8p", "9p", "2s", "3s", "4s", "5s"])
    # 摸一张 1p 进来，打掉它就是 123m 456m 789p 234s 5s，等 5s
    s.apply({"type": "tsumo", "actor": 0, "pai": "1p"})
    f = extract(s)
    check("打完之后听牌", f.self.shanten, 0)
    # 这手不是单吊 5s：234s 里的 2s 可以拿来当雀头，5s 单吊，所以**两门都能和**。
    # （第一次写的时候把期望写成了只等 5s，是样本本身想错了——见 README 踩坑第 8 条。）
    check("听 2s 和 5s 两门", f.self.waits, (to_id("2s"), to_id("5s")))
    check("两门各剩 3 张，共 6", f.self.effective, 6)
    check("is_tenpai 对上", f.self.is_tenpai, True)


def test_keep_safe():
    """留退路：`keep_safe` 数的是「打完这张后**剩在手里**的安全牌」。

    最容易算反的一处——`danger` 是「这张牌打出去有多危险」，`keep_safe` 是
    「打完以后还有没有退路」，两者互斥：打掉唯一的现物，`keep_safe` 就是 0。
    """
    print("\n【留退路：打完还剩几张安全牌】")
    from mjbot.scope import KeepRule, Scope

    # 3 面子 + 22p + 1p + 9s，摸到 5s：打 1p / 2p / 5s / 9s 都是同一向听，
    # 所以 1p 和 5s 同时在候选里——正好对照「打掉唯一的现物 vs 留着它」。
    s = fresh(["1m", "2m", "3m", "4m", "5m", "6m",
               "7m", "8m", "9m", "2p", "2p", "1p", "9s"])
    s.apply({"type": "tsumo", "actor": 0, "pai": "5s"})
    # 对家（相对座位 1 = 绝对座位 2）打过 1p → 1p 是他的现物
    s.apply({"type": "dahai", "actor": 2, "pai": "1p", "tsumogiri": True})

    # 不传 keep：全 0，接线前后逐位不变
    f0 = extract(s)
    check("不传 keep → 候选全 0",
          {o.keep_safe for o in f0.self.options}, {0})

    keep = Scope(safety_keep=(KeepRule(seats=(1,), danger_cap=0.0, n_tiles=1),))
    f1 = extract(s, keep=keep)
    by = {o.tile: o for o in f1.self.options}
    check("1p 在候选里", to_id("1p") in by, True)
    check("5s 在候选里", to_id("5s") in by, True)
    check("打 1p（把唯一的现物用掉）→ 没退路", by[to_id("1p")].keep_safe, 0)
    check("打 5s（留着 1p）→ 还剩 1 张", by[to_id("5s")].keep_safe, 1)

    # 配额封顶：要 3 张但向听只有 1 → 最多算 1
    wide = Scope(safety_keep=(KeepRule(seats=(1,), danger_cap=0.0, n_tiles=3),))
    f2 = extract(s, keep=wide)
    by2 = {o.tile: o for o in f2.self.options}
    check("向听 1 只给配额 1", by2[to_id("5s")].keep_safe, 1)

    # 多条规则取交集：再要一张「上家的现物」，上家没打过牌 → 一张都不算
    both = Scope(safety_keep=(KeepRule(seats=(1,), n_tiles=1),
                              KeepRule(seats=(2,), n_tiles=1)))
    f3 = extract(s, keep=both)
    check("两条规则交集为空 → 全 0",
          {o.keep_safe for o in f3.self.options}, {0})


def test_fourteen_not_used():
    """这条防的是原来那个错：14 张直接算，有效牌会大得离谱。"""
    print("\n【14 张不能直接算】")
    s = fresh(["4m", "6m", "6m", "7m", "6p", "8p",
               "3s", "4s", "5s", "6s", "7s", "8s", "F"],
              )
    s.apply({"type": "tsumo", "actor": 0, "pai": "F"})
    f = extract(s)
    check("有效牌不超过全牌山", f.self.effective <= 136, True)
    check("而是打完一张之后的量", f.self.effective < 50, True)


# ── 二、对手侧：现物和筋 ────────────────────────────────────────


def test_genbutsu_and_suji():
    print("\n【现物和筋】")
    s = fresh(["1m", "2m", "3m", "4m", "5m", "6m",
               "7p", "8p", "9p", "2s", "3s", "4s", "5s"])
    # 1 号位打过 4m
    s.apply({"type": "dahai", "actor": 1, "pai": "4m", "tsumogiri": True})
    f = extract(s)
    o = next(x for x in f.opps if x.seat == 1)
    check("4m 是现物", o.is_genbutsu(to_id("4m")), True)
    check("1m 算筋（他打过 4m）", o.is_suji(to_id("1m")), True)
    check("7m 也算筋", o.is_suji(to_id("7m")), True)
    check("2m 不是筋", o.is_suji(to_id("2m")), False)
    check("现物比筋更安全", o.danger(to_id("4m")) < o.danger(to_id("1m")), True)
    check("没打过的比筋危险", o.danger(to_id("2m")) > o.danger(to_id("1m")), True)
    check("字牌没有筋", o.is_suji(to_id("E")), False)


def test_river_separate():
    """三家分开存——这是设计稿「每家一个特征桶」那条的底线。"""
    print("\n【对手侧不揉在一起】")
    s = fresh(["1m", "2m", "3m", "4m", "5m", "6m",
               "7p", "8p", "9p", "2s", "3s", "4s", "5s"])
    s.apply({"type": "dahai", "actor": 1, "pai": "9p", "tsumogiri": True})
    s.apply({"type": "dahai", "actor": 2, "pai": "E", "tsumogiri": True})
    f = extract(s)
    by = {o.seat: o for o in f.opps}
    check("1 号位的牌河只有 9p", by[1].river, (to_id("9p"),))
    check("2 号位的牌河只有 E", by[2].river, (to_id("E"),))
    check("9p 对 2 号位不是现物", by[2].is_genbutsu(to_id("9p")), False)
    check("E 对 1 号位不是现物", by[1].is_genbutsu(to_id("E")), False)
    check("只给出三家", len(f.opps), 3)
    check("不含自己", any(o.seat == 0 for o in f.opps), False)


# ── 三、门清：暗杠不破 ──────────────────────────────────────────


def test_ankan_keeps_closed():
    print("\n【暗杠不破门清】")
    s = fresh(["2m", "2m", "2m", "2m", "5p", "6p",
               "7p", "3s", "4s", "5s", "7s", "8s", "9s"])
    s.apply({"type": "ankan", "actor": 0, "pai": "2m",
             "consumed": ["2m", "2m", "2m", "2m"]})
    f = extract(s)
    check("有暗杠", f.self.n_melds, 1)
    check("但门清还在", f.self.closed, True)


def test_pon_breaks_closed():
    print("\n【碰破门清】")
    s = fresh(["9m", "9m", "1p", "2p", "3p", "4s",
               "5s", "6s", "7s", "7p", "8p", "3m", "5m"])
    s.apply({"type": "dahai", "actor": 3, "pai": "9m", "tsumogiri": True})
    s.apply({"type": "pon", "actor": 0, "target": 3, "pai": "9m",
             "consumed": ["9m", "9m"]})
    f = extract(s)
    check("碰了", f.self.n_melds, 1)
    check("门清没了", f.self.closed, False)


#: **第「四、in_game 开关」一节 2026-12-10 删掉了。** 那套 `in_game` / `truth`
#: 全知监督标签是为「训练模型」设计的（工程文档 2.1 说的「训练时有、推理时没有」），
#: 而这套 bot 是规则 + 参数，生产路径从来没传过 `in_game=False`。字段和参数一起删了，
#: 见 `mjbot/feat.py` 文件头。


# ── 五、宝牌与场况 ──────────────────────────────────────────────


def test_wall_left():
    """牌山还剩几张。**这个数错过一次，错了 13 张。**

    136 张里：配牌 52、王牌 14（宝牌/里宝指示、岭上，摸不到）、可摸 70。
    早先按 83 算（只减了配牌和 1 张宝牌指示），一路偏高 13，把「牌山见底」
    算成「还剩十来张」——立直就照样发，被 host 拒。
    """
    print("\n【牌山：136 − 52 配牌 − 14 王牌 = 70】")
    tehai = ["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s",
             "1m", "4p", "7s", "E"]
    s = fresh(tehai)
    check("开局（13 张）", wall_left(s), 70)

    s.apply({"type": "tsumo", "actor": 0, "pai": "3p"})
    check("摸一张（14 张）→ 69", wall_left(s), 69)

    s.apply({"type": "dahai", "actor": 0, "pai": "E", "tsumogiri": False})
    check("打一张 → 还是 69（牌进了牌河）", wall_left(s), 69)

    print("  ——别人打一张，牌河多一张，剩的少一张——")
    s.apply({"type": "tsumo", "actor": 1, "pai": "1m"})
    s.apply({"type": "dahai", "actor": 1, "pai": "1m", "tsumogiri": True})
    check("对家打完 → 68", wall_left(s), 68)

    print("  ——鸣牌**不改**剩余：被鸣的那张从别人牌河挪进副露，总数不变——")
    before = wall_left(s)
    s.apply({"type": "pon", "actor": 0, "target": 1, "pai": "1m",
             "consumed": ["1m", "1m"]})
    check("碰完和碰之前一样", wall_left(s), before)

    print("  ——杠：杠本身不摸牌，岭上那一张才算——")
    # 一句话说清为什么杠不用另扣：开杠要抽一张岭上牌（来自王牌，不占可摸的
    # 70 张），但岭上摸牌在 mjai 里**也是一个 `tsumo` 事件**，`n_tsumo` 已经
    # 把它数进去了。再「按杠扣一张」就是重复扣，实测一致率会从 100% 掉到 89.2%。
    s2 = fresh(["9p", "9p", "9p", "9p", "1m", "2m", "3m",
                "4s", "5s", "6s", "7s", "8s", "E"])
    before2 = wall_left(s2)
    s2.apply({"type": "ankan", "actor": 0,
              "consumed": ["9p", "9p", "9p", "9p"]})
    check("暗杠完、还没摸岭上 → 不变", wall_left(s2), before2)
    s2.apply({"type": "tsumo", "actor": 0, "pai": "2p"})
    check("摸了岭上 → 少一张", wall_left(s2), before2 - 1)


def test_suji_groups():
    """每门 6 组，4~6 落在两组里——「双无筋」就是两组的筋都没通过。"""
    print("\n【筋组：1-4 / 2-5 / 3-6 / 4-7 / 5-8 / 6-9】")
    s = fresh(["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s",
               "5m", "5m", "7s", "E"])

    s.apply({"type": "tsumo", "actor": 1, "pai": "4m"})
    s.apply({"type": "dahai", "actor": 1, "pai": "4m", "tsumogiri": True})
    o = extract(s).opps[0]
    check("打过 4m → 点亮 2 组（1-4、4-7）", o.n_suji_passed, 2)
    check("1m 落 1 组、已通过", o.suji_of(0), (1, 1))
    check("4m 落 2 组、全通过", o.suji_of(3), (2, 2))
    check("7m 落 1 组、已通过", o.suji_of(6), (1, 1))
    check("2m 落 1 组、没通过", o.suji_of(1), (1, 0))

    print("  ——4 是两组的公共成员，只点亮一组时它就是双无筋——")
    s.apply({"type": "tsumo", "actor": 2, "pai": "2p"})
    s.apply({"type": "dahai", "actor": 2, "pai": "2p", "tsumogiri": True})
    o2 = extract(s).opps[1]
    check("座位 2 只点亮 1 组（2-5）", o2.n_suji_passed, 1)
    check("4p 双无筋", o2.suji_of(9 + 3), (2, 0))
    check("2p 自己落 1 组、已通过", o2.suji_of(9 + 1), (1, 1))

    print("  ——被碰走的牌仍算「他打过」——")
    before = extract(s).opps[0].n_suji_passed
    s.apply({"type": "tsumo", "actor": 1, "pai": "5m"})
    s.apply({"type": "dahai", "actor": 1, "pai": "5m", "tsumogiri": True})
    s.apply({"type": "pon", "actor": 0, "target": 1, "pai": "5m",
             "consumed": ["5m", "5m"]})
    check("5m 被碰走，筋组数不变", extract(s).opps[0].n_suji_passed, before + 2)

    print("  ——立直后别人打出的牌也算通过（後物）——")
    s.apply({"type": "reach", "actor": 3})
    s.apply({"type": "reach_accepted", "actor": 3})
    s.apply({"type": "dahai", "actor": 0, "pai": "6s", "tsumogiri": True})
    o3 = extract(s).opps[2]
    check("立直后别人打的 6s 点亮 2 组", o3.n_suji_passed, 2)
    check("6s 落 2 组、全通过", o3.suji_of(18 + 5), (2, 2))
    check("立直者自己的牌河仍是空的", len(o3.river), 0)


def test_danger_table():
    """危险度查表：牌种 × 筋状态 × 已通过筋组数。"""
    print("\n【危险度查表，锚点「中张无筋 @7.1 组 = 1.00」】")
    from mjbot.danger import HALF_SUJI, NO_SUJI, ONE_SUJI, danger_of

    check("中张无筋 @7.1 = 1.00（锚点）", round(danger_of(5, NO_SUJI, 7.1), 2), 1.00)
    check("中张无筋 @3 = 0.66", round(danger_of(5, NO_SUJI, 3), 2), 0.66)
    check("中张无筋 @12 = 1.79", round(danger_of(5, NO_SUJI, 12), 2), 1.79)
    check("幺九比中张安全", danger_of(1, NO_SUJI, 7.1) < danger_of(5, NO_SUJI, 7.1), True)
    check("字牌最安全", danger_of(11, NO_SUJI, 7.1) < danger_of(1, NO_SUJI, 7.1), True)
    check("一筋比无筋安全", danger_of(5, ONE_SUJI, 7.1) < danger_of(5, NO_SUJI, 7.1), True)
    check("半筋夹在一筋和无筋之间",
          danger_of(5, ONE_SUJI, 7.1) < danger_of(5, HALF_SUJI, 7.1)
          < danger_of(5, NO_SUJI, 7.1), True)
    check("中巡比早巡危险", danger_of(5, NO_SUJI, 12) > danger_of(5, NO_SUJI, 3), True)
    check("一筋里中张比三七安全（边张坎张听得少）",
          danger_of(5, ONE_SUJI, 12) < danger_of(3, ONE_SUJI, 12), True)
    check("无筋 18 组封顶——那时不存在无筋牌",
          danger_of(5, NO_SUJI, 18), danger_of(5, NO_SUJI, 12))

    print("  ——端到端：现物 0、别家的无筋牌 > 0——")
    s = fresh(["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s",
               "5m", "5m", "7s", "E"])
    s.apply({"type": "tsumo", "actor": 1, "pai": "4m"})
    s.apply({"type": "dahai", "actor": 1, "pai": "4m", "tsumogiri": True})
    o = extract(s).opps[0]
    check("他打过的 4m → 0", o.danger(3), 0.0)
    check("没见过的 5m → 正数", o.danger(4) > 0, True)
    check("一个筋组都没通过时按早巡算", o.n_suji_passed, 2)


def test_dora_and_table():
    print("\n【宝牌和场况】")
    s = fresh(["2p", "2p", "3m", "4m", "5m",
               "6m", "7m", "8m", "2s", "3s", "4s", "6s", "7s"])
    f = extract(s)
    # 宝牌指示牌是 1p，所以 2p 是宝牌，手上有两张
    check("手上两张宝牌", f.self.n_dora, 2)
    check("门清", f.self.closed, True)
    check("庄家（oya=0, me=0）", f.table.is_dealer, True)
    check("东一局", (f.table.bakaze, f.table.kyoku), ("E", 1))
    check("名次在 1..4", 1 <= f.table.my_rank <= 4, True)
    check("牌山没越界", 0 <= f.table.tiles_left <= 70, True)


def test_drop_pass_in():
    """政策层已经算过打哪张的话，传进来要等价——只是省一次计算。"""
    print("\n【drop 传进来和省不算，结果要一样】")
    s = fresh(["4m", "6m", "6m", "7m", "6p", "8p",
               "3s", "4s", "5s", "6s", "7s", "8s", "F"])
    s.apply({"type": "tsumo", "actor": 0, "pai": "F"})
    f1 = extract(s)
    d = f1.self.drop
    f2 = extract(s, drop=d)
    check("自己算出的 drop 不空", d is not None, True)
    check("两种方式向听一样", f2.self.shanten, f1.self.shanten)
    check("两种方式有效牌一样", f2.self.effective, f1.self.effective)
    check("两种方式听牌张一样", f2.self.waits, f1.self.waits)
    check("drop 记在特征里", f2.self.drop, d)


def _fallback_blind_spot(s):
    """兜底路径在这个状态下**结构上**做不到的事，返回原因；能做到就返回 None。

    `pick_discard` 只吃 counts / seen / 一个去重过的宝牌集合，不碰 state。
    所以有两件事它必然算不准，不是它写错了，是它没有那份材料：

    一、**赤五**。同是 `4` 的两张牌，它分不出打的是赤的那张还是普通的那张，
    于是 `is_drawn` 也只能按种类判——摸到赤五时，它会以为「打 5m」是摸切，
    而实际捏着一张普通 5m 打出去并不是。特征层展开成两个候选就没这个问题。

    二、**多重宝牌**。它拿的是 `dora_set()`，去重过的；杠后两张指示牌指着
    同一张牌（双宝）时，它只会当成单宝。

    碰上这两种情况，两条路给出不同的牌是**预期**的，不算漂移。其余决策点
    必须一张不差——那才是「打分逻辑只有一份」的证明。
    """
    reds = getattr(s, "red_kinds", None) or ()
    if reds and getattr(s, "drawn_red", False) and s.drawn is not None \
            and s.hand.count(s.drawn) > 1:
        return "赤五展开"
    markers = getattr(s, "dora_markers", None) or ()
    from mjbot.rule import next_tile
    ids = [next_tile(m) for m in markers]
    if len(ids) != len(set(ids)):
        return "多重宝牌"
    return None


def test_banned_kuikae():
    """食替（`meld.forbidden_after`）的排除**必须在向听筛之前**。

    位置错了有两层后果，第二层是会出错的：

    1. 食替那张牌会先参与决定「最优向听是多少」；
    2. 它要是**唯一**的最优，筛完再减就一个候选都不剩，只能判「不能打」——
       而规则要的是「换一张合法的打出去」。

    用例：`123m 456m 789p 11s 24s` + 摸 5p。打 5p 就听 3s（0 向听，而且是
    **唯一**的 0 向听选择）；打别的都是 1 向听。禁 5p 之后还应该能打别的，
    退到 1 向听——如果实现成「先筛后减」，候选会被清空。

    搭子用 `24s` 不用 `23s`：后者能和手里的牌凑成暗顺子（`1s2s3s`），于是
    打 1s 也变成听牌，「唯一最优」的用例就不成立了。这个坑踩过一次。
    """
    print("\n【食替：在向听筛之前排除】")
    s = fresh(["1m", "2m", "3m", "4m", "5m", "6m",
               "7p", "8p", "9p", "1s", "1s", "2s", "4s"])
    s.apply({"type": "tsumo", "actor": 0, "pai": "5p"})
    all_opts = discard_options(s)
    check("不禁时打 5p 就听牌", min(o.shanten for o in all_opts), 0)
    check("  而且只有它这一种打法", len(all_opts), 1)
    check("  候选里有 5p", any(o.tile == to_id("5p") for o in all_opts), True)

    banned = discard_options(s, banned=(to_id("5p"),))
    check("禁 5p 之后候选不为空", bool(banned), True)
    check("  5p 不在候选里", any(o.tile == to_id("5p") for o in banned), False)
    #: **这一条是关键**：不是「作废」，是「退一档换一张合法的」。
    check("  退到一档：最优向听变成 1",
          min(o.shanten for o in banned), 1)
    check("  而且把 1 向听的候选都给全了", len(banned), 12)


def test_std_layer():
    """P 层：候选池在合并向听之上，再按**面子手**向听筛一次。

    `shape.shanten()` 是 `min(标准型, 七对子, 国士)`，而 `struct.structure_score()`
    只分解面子手。两条路线并存时，向听低的那条不一定是面子手，形态分就会拿
    「面子手 2 向听的搭子分」去和「面子手 1 向听的」比——`_dfs` 给面子 0 分、
    只给搭子计分，向听高的手牌搭子位更多，分反而更高。

    用例是一场线上真打的牌（`evs[449]`，东三局 8 巡）：`1m 22m 33m 4m 55m
    11p 4p 6p 99p` + 摸 3m。打 1m 合并 1 向听（靠七对子撑），面子手 2 向听；
    打 6p 两边都是 1。P 层把打 1m 移出候选池。

    打 4m 同理被移出（合并 1 / 面子手 2）。
    """
    print("\n【P 层：候选池按面子手向听再筛】")
    from mjbot.rule import configure as rule_configure
    from mjbot.rule import current as rule_current

    s = fresh(["1m", "2m", "2m", "3m", "4m", "5m", "5m",
               "1p", "1p", "4p", "6p", "9p", "9p"])
    s.apply({"type": "tsumo", "actor": 0, "pai": "3m"})

    old = rule_current()
    try:
        rule_configure(std_layer=False)
        off = {o.tile for o in discard_options(s)}
        check("关着：1m 在候选里", to_id("1m") in off, True)
        check("  4m 也在", to_id("4m") in off, True)
        check("  第一层留 8 个", len(off), 8)
        check("  全是合并 1 向听",
              {o.shanten for o in discard_options(s)}, {1})

        rule_configure(std_layer=True)
        opts = discard_options(s)
        on = {o.tile for o in opts}
        check("开着：1m 被移出", to_id("1m") in on, False)
        check("  4m 被移出", to_id("4m") in on, False)
        check("  剩面子手 1 向听那 6 张", on,
              {to_id(x) for x in ("2m", "5m", "1p", "4p", "6p", "9p")})
        #: P 只筛候选，**不改任何特征口径**——`shanten` 字段仍是合并向听。
        check("  shanten 字段仍是合并向听", {o.shanten for o in opts}, {1})
    finally:
        rule_configure(cfg=old)


def test_std_layer_keeps_pool():
    """P 层不许把候选筛空。

    两个 `min` 各自至少命中一个候选，所以 `pool` 恒非空。这条看着像废话，
    但第一层和第二层要是写串了（比如第二层拿全局 `min` 去比），听牌局就会
    一个候选都不剩，执行器直接崩。
    """
    print("\n【P 层：候选池不许被筛空】")
    from mjbot.rule import configure as rule_configure
    from mjbot.rule import current as rule_current

    hands = [
        # 副露之后（need < 4）：两条口径恒等，P 自动不生效
        ("13 张听牌", ["1m", "2m", "3m", "4m", "5m", "6m",
                   "7p", "8p", "9p", "2s", "3s", "4s", "5s"], "1p"),
        # 六对子：七对子听牌，面子手差得远
        ("六对子", ["1m", "1m", "3m", "3m", "5p", "5p",
                "7p", "7p", "2s", "2s", "4s", "4s", "6s"], "8s"),
    ]
    old = rule_current()
    try:
        rule_configure(std_layer=True)
        for label, tehai, draw in hands:
            s = fresh(tehai)
            s.apply({"type": "tsumo", "actor": 0, "pai": draw})
            got = discard_options(s)
            check(f"{label}：候选不为空", bool(got), True)
            check(f"{label}：没有异常向听",
                  {o.shanten for o in got},
                  {min(o.shanten for o in got)})
    finally:
        rule_configure(cfg=old)


def test_two_paths_agree(path=None):
    """执行器的两条路必须给出同一张牌。

    一条走特征层（候选表由 `extract` 算好、执行器只挑），一条直接吃
    counts/seen。接线时的承诺是**换实现不换答案**——如果这两条开始分叉，
    说明打分逻辑被复制成了两份，那是最难查的一类漂移。

    例外只有 `_fallback_blind_spot` 列的那两种：那是兜底路径**没有材料**，
    不是它算错。这两处单独计数，不进断言。
    """
    print("\n【两条路必须一致】")
    if path is None:
        from mjbot.paths import mjai_corpus
        got = mjai_corpus(1)
        path = got[0] if got else None
    if not path or not os.path.exists(path):
        print(f"  跳过（没有语料）")
        return
    from mjbot.act import _pick_discard
    #: 这条验的是「底层和特征层算同一件事」。特征层多知道一维危险度，
    #: 所以要比较就得把那一维关掉——不然测的是它们**该不该**不同。
    from mjbot.rule import Weights, choose_dahai

    NO_DANGER = Weights(safety=0.0)

    #: **scope 也要关。** 特征层那条路会 `evaluate` 出 `Scope`，兜底路径没有——
    #: 闸门一收紧两条路就分叉。这条验的是「同一份打分逻辑」，不是「两条路的
    #: 输入一样」。
    from mjbot import scope as _scope
    _prev = _scope.SCOPE_DEFAULT
    _scope.configure(enabled=False)
    try:
        events = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
        s = GameState()
        s.me = 0
        n = same = skip = 0
        for e in events:
            if e.get("type") == "start_game" and "id" in e:
                s.me = int(e["id"])
            s.apply(e)
            if e.get("type") != "tsumo" or e.get("actor") != s.me:
                continue
            if _fallback_blind_spot(s):
                skip += 1
                continue
            n += 1
            if _pick_discard(s, weights=NO_DANGER) == choose_dahai(s, weights=NO_DANGER):
                same += 1
    finally:
        _scope.configure(cfg=_prev)
    check(f"{n} 个决策点全部一致", same, n)
    check("确实有样本", n > 50, True)
    print(f"  另跳过 {skip} 手（有赤五或双宝，兜底路径看不见）")


# ── 六、整份牌谱跑一遍 ──────────────────────────────────────────


def test_on_corpus(path=None):
    print("\n【整份牌谱：每个决策点都能提特征】")
    if path is None:
        from mjbot.paths import mjai_corpus
        got = mjai_corpus(1)
        path = got[0] if got else None
    if not path or not os.path.exists(path):
        print("  跳过（没有语料）")
        return
    events = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
    s = GameState()
    s.me = 0
    n = 0
    bad = []
    for e in events:
        if e.get("type") == "start_game" and "id" in e:
            s.me = int(e["id"])
        s.apply(e)
        if e.get("type") == "tsumo" and e.get("actor") == s.me:
            try:
                f = extract(s)
            except Exception as exc:              # noqa: BLE001
                bad.append(repr(exc))
                continue
            n += 1
            if not (-1 <= f.self.shanten <= 8):
                bad.append(f"向听越界 {f.self.shanten}")
            if not (0 <= f.self.effective <= 136):
                bad.append(f"有效牌越界 {f.self.effective}")
    check(f"提了 {n} 个决策点", n > 50, True)
    check("没有异常、没有越界", bad, [])


if __name__ == "__main__":
    test_tenpai()
    test_keep_safe()
    test_fourteen_not_used()
    test_genbutsu_and_suji()
    test_river_separate()
    test_ankan_keeps_closed()
    test_pon_breaks_closed()
    test_wall_left()
    test_suji_groups()
    test_dora_and_table()
    test_drop_pass_in()
    test_banned_kuikae()
    test_std_layer()
    test_std_layer_keeps_pool()
    test_two_paths_agree()
    test_on_corpus()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    sys.exit(0 if fail == 0 else 1)
