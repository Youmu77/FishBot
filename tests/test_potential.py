"""`yaku_value` 的分项：新增的四项判据各管什么、互斥关系对不对。

盯住五件事：

    1. 七对子只在门清时给分，且被顺子压制（「4 对子 + 两个两面」不该算它）
    2. 混全带 / 纯全带按**组数**给进度，不是按幺九张数占比
    3. 纯全带要一张字牌都没有，混全带可以有
    4. 小三元要两个役牌刻子 + 一个对子，分三档
    5. 一杯口只在门清给分

第 2 条是有来历的：早先按「幺九占比 ≥ 45%」线性给分，一手「5 对子 + 一组 789」
也能拿到混全带——那组 789 确实带幺九，可整手牌根本不在走混全带。现在加了
「幺九 + 字牌占总张数 ≥ 40%」的门禁。

    python tests/test_potential.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot.potential import (PotentialConfig, _chanta_dead, _chanta_new_dead,  # noqa: E402
                            _chanta_new_total, _honor_cost,
                            _time_ok, _yao_groups, dora_types, han_split,
                            lost_han_if_opened, open_han_if_opened, yaku_parts)
from mjbot.tiles import counts_of, to_id                  # noqa: E402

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


def near(label, got, want, tol=0.01):
    global ok, fail
    if abs(got - want) <= tol:
        ok += 1
        print(f"  ok   {label}")
    else:
        fail += 1
        print(f"  FAIL {label}\n         得到 {got:.4f}\n         期望 {want:.4f}")


#: **测试基准分值**：这个文件验的是**公式结构**，不是生产标定值。
#:
#: 2026-12-10 19:5x 起生产分值用条件 logit 重标过一次（断幺 1.0 → 1.538、
#: 混一色 6.0 → 6.926 等，见 `开发记录.md` 0.9.129）。那些是**标定参数**，
#: 会随数据变；而这里每一行断言写的都是「某条公式给多少」，两者混在一起
#: 会让「换个标定值」和「公式写错」报同一个红。
#:
#: 所以把分值钉在测试基准上，`parts()` 里 `setdefault`——单个用例想验别的
#: 分值（`suuankou=0.0` / `chiitoi_run_damp=0`）照常传，不会被覆盖。
#: **生产分值本身由 `main()` 末尾那条守卫单独钉**，不能靠这里。
_TEST_SCORES = dict(
    danyao_a=1.0, yakuhai_triplet=4.0, yakuhai_pair=2.2, yakuhai_single=0.5,
    honitsu=6.0, chinitsu_extra=12.0, toitoi=6.0, sanshoku=3.5, ittsu=3.5,
    chanta=3.5, junchan_extra=2.5, chiitoi=5.0, iipeikou=1.5, heiping=2.0,
    ankan_triplet=2.5,
)


def parts(spec: str, melds=(), n_melds: int = 0,
          seat: str = "E", rnd: str = "E", struct=None, dora=None, turn=0,
          chanta_dora=None, hand_red_kinds=None, **kw):
    c = counts_of([to_id(x) for x in spec.split()])
    flat = [to_id(x) for m in melds for x in m.split()]
    #: **测试基线钉在老路径（`yaku_grad=False`）。**
    #:
    #: 2026-12-10 18:33 `yaku_grad` 转默认之后必须显式给：这个文件里大半断言
    #: 写的是「老版 / 门禁版给多少」（`_drop` 之前的分值），默认值一动它们就
    #: 全挂，而挂的原因跟被测逻辑无关。要测 grad 的用例自己传 `yaku_grad=True`，
    #: `setdefault` 不会覆盖它。
    #:
    #: **「默认是 grad」这件事由 `main()` 里那条守卫单独钉**，不能靠这里——
    #: 这里把默认值盖掉了，等于这一层不再被这个文件覆盖。
    kw.setdefault("yaku_grad", False)
    #: **测试基线钉在老分值路径（`yaku_pph=0`）。** 理由同 `yaku_grad`：
    #: 2026-12-11 `yaku_pph` 转默认 `38.372` 之后，走新公式的 15 项分值全变，
    #: 而这个文件里大半断言写的是「这条公式给多少」，挂的原因跟被测逻辑无关。
    #: 要测新公式的用例自己传 `yaku_pph`。
    kw.setdefault("yaku_pph", 0.0)
    for _k, _v in _TEST_SCORES.items():
        kw.setdefault(_k, _v)
    return yaku_parts(c, flat, n_melds, to_id(seat), to_id(rnd),
                      cfg=PotentialConfig(**kw),
                      melds=struct, dora=dora, turn=turn,
                      chanta_dora=chanta_dora, hand_red_kinds=hand_red_kinds)


def meld_struct(kind: str, tile: str, n: int) -> dict:
    """造一条结构化副露。`n` 是张数：吃/碰 3、杠 4。"""
    return {"kind": kind, "tiles": [to_id(tile)] * n}


def main() -> int:
    # ── 七对子 ──
    print("\n【七对子：门清限定 + 顺子压制】")
    #: 5 对 + 3 张单 → 对子数 5，进度 5/6。
    #: 手里的 `7p7p8p9p` 既是一组完整顺子（+1.0），又贡献 7-8 / 8-9 搭子
    #: （各 +0.5）和 7-9 嵌张（+0.3），顺子强度 2.3。
    p = parts("1m 1m 2p 2p 3s 3s 4m 4m 7p 7p 8p 9p 9s")
    check("五对给分", p["七对子"] > 0, True)
    near("五对 5×(35/350)÷(1+0.3×2.3)", p["七对子"],
         5.0 * (35 / 350) / (1 + 0.30 * 2.3), 0.02)

    #: 同样五对，但顺子多 → 被压得更低
    p_many_runs = parts("1m 1m 2p 2p 3s 3s 2m 3m 4m 5p 6p 7p 9s")
    p_few_runs = parts("1m 1m 2p 2p 3s 3s 4m 4m 7p 7p 8p 9p 9s")
    check("顺子多时压得更低", p_many_runs["七对子"] < p_few_runs["七对子"], True)

    #: 副露之后七对子就没了——不是减弱，是根本不成役
    p = parts("1m 1m 2p 2p 3s 3s 4m 4m", melds=("7p 7p 7p",), n_melds=1)
    check("副露后不给七对子", p["七对子"], 0.0)

    #: 不到三对不给（免得「一对 + 一堆搭子」也算在路上）
    p = parts("1m 1m 2m 3m 4m 5p 6p 7p 2s 3s 4s 8p 8p")
    check("两对不给七对子", p["七对子"], 0.0)

    # ── 混全带 / 纯全带 ──
    print("\n【混全带 / 纯全带：按组数，不按张数占比】")
    #: 123m 789m 11p 99p 123s —— 四组全带幺九，一门字牌都没有
    p = parts("1m 2m 3m 7m 8m 9m 1p 1p 9p 9p 1s 2s 3s")
    near("纯全带拿满混全带", p["混全带"], 3.5, 0.01)
    near("纯全带额外分", p["纯全带"], 3.5 * (2.5 / 3.5), 0.01)

    #: 同一手换一张字牌进来 → 只能算混全带。
    #:
    #: 2026-12-12 换了手牌：原来用 `1p 1p 9p 9p`，要靠 `123m` / `789m` 各自
    #: 下面的两个子搭子（`12`/`13`、`78`/`79`，各 0.5）才凑到 `groups=5 → prog=1`。
    #: 那四个搭子是重复计数（顺子已经成形），修掉之后只剩 `groups=3 → prog=0.75`，
    #: 这条「拿满」的断言就变成在钉一个虚高的数。改成两个幺九刻子，四组各 1.0
    #: 实打实地满。
    p = parts("1m 2m 3m 7m 8m 9m 1p 1p 1p 9p 9p 9p E")
    near("有字牌就只是混全带", p["混全带"], 3.5, 0.01)
    check("有字牌不给纯全带", p["纯全带"], 0.0)

    #: **这是回归钉子**：5 对子 + 一组 789 曾经拿到混全带 3.5。
    #: 那组 789 确实带幺九，但整手牌不在走混全带。
    p = parts("1m 1m 2p 2p 3s 3s 4m 4m 7p 7p 8p 9p 9s")
    check("5 对子不该拿混全带（幺九占比不够）", p["混全带"], 0.0)

    #: 断幺手牌里的散幺九也不该拿——两条路互斥
    p = parts("2m 2m 3m 4m 5p 6p 7p 8s 8s 9s 1p 5m 5m")
    check("断幺手牌不给混全带", p["混全带"], 0.0)

    #: 断幺已经给分时就互斥（即使幺九占比够）
    p = parts("2m 2m 3m 4m 5p 6p 7p 8s 8s 9s 1p 9m 9m")
    check("断幺分高时混全带让位", p["混全带"], 0.0)

    # ── 小三元 ──
    print("\n【小三元：三档】")
    #: 發發發 中中中 白白 + 三四五万 + 四五筒
    p = parts("F F F C C C P P 1m 2m 3m 4p 5p")
    #: 2026-12-14 改「点值加和」：三张三元牌按 刻子 30 / 对子 6 / 单张 1 计点，
    #: 小三元分母 79。两刻一对 = 66 → 0.835；两刻无对 = 61；一刻一对 = 36。
    near("两刻一对 = 66/79", p["小三元"], 3.0 * 66 / 79, 0.01)

    #: 只有两刻、第三张还是单张
    p = parts("F F F C C C P 1m 2m 3m 4p 5p 6p 7s")
    near("两刻无对 = 61/79", p["小三元"], 3.0 * 61 / 79, 0.01)

    #: 一刻一对，还在路上
    p = parts("F F F C C 1m 2m 3m 4p 5p 6p 7s 8s")
    near("一刻一对 = 36/79", p["小三元"], 3.0 * 36 / 79, 0.01)

    #: 一个三元牌都没有
    p = parts("1m 1m 2m 3m 4m 5p 6p 7p 2s 3s 4s 8p 8p")
    check("无三元牌不给", p["小三元"], 0.0)

    #: 副露的役牌也要算进来——碰出来的刻子同样在往小三元走。
    #: 副露 1 组 = 手牌 10 张：發發發 碰在外面，手里 中中中 + 白白 + 一二三万一组。
    p = parts("C C C P P 1m 2m 3m 4p 5p",
              melds=("F F F",), n_melds=1)
    near("副露的两刻一对也算", p["小三元"], 3.0 * 66 / 79, 0.01)

    # ── 一杯口 ──
    print("\n【一杯口：门清限定】")
    #: 223344m —— 223344 两组 234
    p = parts("2m 2m 3m 3m 4m 4m 5p 6p 7p 9s 9s N N")
    near("一杯口给分", p["一杯口"], 1.5, 0.01)

    p = parts("2m 2m 3m 3m 4m 4m 5p 6p 7p 9s 9s",
              melds=("N N N",), n_melds=1)
    check("副露后不给一杯口", p["一杯口"], 0.0)

    #: 不同门的两组顺子不算一杯口
    p = parts("2m 3m 4m 2p 3p 4p 5s 6s 7s 9s 9s N N")
    check("跨门不算一杯口", p["一杯口"], 0.0)

    # ── 平和 ──
    print("\n【平和：门清 + 无刻子 + 非役牌雀头】")
    #: 三组顺子 + 8s8s 雀头 + 6m7m 两面。13 张放不下「四组顺子 + 雀头」，
    #: 所以平和向的 13 张长这样：三面子一雀头一搭子。
    p = parts("2m 3m 4m 5p 6p 7p 3s 4s 5s 8s 8s 6m 7m")
    near("全顺子门清 = 满", p["平和"], 2.0, 0.01)

    #: 同样门清，但手里有一组刻子——这手牌在往对对和 / 三暗刻走
    p = parts("2m 2m 2m 5p 6p 7p 3s 4s 5s 8s 8s 6m 7m")
    check("有刻子不给平和", p["平和"], 0.0)

    #: 雀头是三元牌（白发），役牌雀头把平和顶掉
    p = parts("2m 3m 4m 5p 6p 7p 3s 4s 5s 6m 7m 8m P P")
    check("役牌雀头不给平和", p["平和"], 0.0)

    #: 自风是东（seat=E），东对子作雀头一样是役牌
    p = parts("2m 3m 4m 5p 6p 7p 3s 4s 6m 7m 8m E E", seat="E")
    check("自风雀头不给平和", p["平和"], 0.0)
    #: 西对子：自风南、场风东，西是客风 → 平和照样有
    p = parts("2m 3m 4m 5p 6p 7p 3s 4s 6m 7m 8m W W", seat="S")
    check("客风雀头照样给平和", p["平和"] > 0, True)

    #: 副露之后平和就没了
    p = parts("2m 3m 4m 5p 6p 7p 3s 4s 6m 7m 8m",
              melds=("N N N",), n_melds=1)
    check("副露不给平和", p["平和"], 0.0)

    #: 五对子的手牌在走七对子。对子本身会被 `_r_of` 当成搭子算，所以必须
    #: 单独拦——不然一手七对子向的牌会白拿 1.8 分平和。
    p = parts("1m 1m 2p 2p 3s 3s 4m 4m 7p 7p 8p 9p 9s")
    check("五对子不给平和", p["平和"], 0.0)
    check("  这手牌确实在走七对子", p["七对子"] > 0, True)

    # ── 混老头 ──
    print("\n【混老头：中张越少越近，过四分之一不给】")
    #: 全幺九字，一张中张都没有
    p = parts("1m 1m 1m 9p 9p 9p 1s 1s E E E P P")
    near("零中张 = 满", p["混老头"], 3.0, 0.01)

    #: 带两张中张：2/13 ≈ 0.154，进度 0.846
    p = parts("1m 1m 1m 9p 9p 9p 1s 1s E E E 5m 6m")
    near("两张中张按占比扣", p["混老头"], 3.0 * (1 - 2 / 13), 0.01)

    #: 四张中张：4/13 ≈ 0.308，过 25% 门禁 → 一分不给
    p = parts("1m 1m 1m 9p 9p 9p E E E 4m 5m 6m 7m")
    check("中张过四分之一不给", p["混老头"], 0.0)

    #: 三张中张刚好在门槛以内：3/13 ≈ 0.231
    p = parts("1m 1m 1m 9p 9p 9p 1s E E E 5m 6m 7m")
    near("三张中张刚好过线", p["混老头"], 3.0 * (1 - 3 / 13), 0.01)

    #: 五张中张，同样不给
    p = parts("1m 1m 1m 9p 9p 2m 3m 4m 5s 6s E E E")
    check("中张更多更不给", p["混老头"], 0.0)

    # ── 三色同刻 ──
    print("\n【三色同刻：看刻子，不看顺子】")
    p = parts("2m 2m 2m 2p 2p 2p 2s 2s 2s 5m 6m 7m 9p")
    near("三门同刻 = 满", p["三色同刻"], 3.0, 0.01)

    p = parts("2m 2m 2m 2p 2p 2p 5s 6s 7s 5m 6m 7m 9p")
    #: 2026-12-14 改成「三门各自 刻子 30 / 对子 6 / 单张 1，加和除 90」。
    near("两门同刻 = 60/90", p["三色同刻"], 3.0 * 60 / 90, 0.01)

    #: 一门成形、另两门都是对子 → 0.3 档（三家都 >= 2）
    p = parts("2m 2m 2m 2p 2p 2s 2s 5m 6m 7m 5p 6p 9p")
    near("一刻两对 = (30+6+6)/90", p["三色同刻"], 3.0 * 42 / 90, 0.01)

    #: 三门同数字的**顺子**是三色同顺，不是三色同刻
    p = parts("2m 3m 4m 2p 3p 4p 2s 3s 4s 5m 6m 7m 9p")
    #: 单张也计 1 点：三门同数字各一张 → 3/90，只剩零头（不是 0）。
    near("顺子不算三色同刻（只剩单张 3 点）", p["三色同刻"], 3.0 * 3 / 90, 0.01)
    check("  但那手牌确实有三色同顺", p["三色"] > 0, True)

    # ── 三暗刻 ──
    print("\n【三暗刻：三个暗刻，碰出来的不算】")
    p = parts("2m 2m 2m 5p 5p 5p 7s 7s 7s 1m 9p 3s 5s")
    near("三个暗刻 = 满", p["三暗刻"], 2.5, 0.01)

    #: 两刻 + 一对：对子算半个 → (2 + 0.5) / 3
    p = parts("2m 2m 2m 5p 5p 5p 7s 7s 1m 9p 3s 4s 5s")
    near("两刻一对", p["三暗刻"], 2.5 * (2.5 / 3), 0.01)

    #: 全是五对子、一个成形刻子都没有 → 该走七对子，不该再被这里抬
    p = parts("1m 1m 2p 2p 3s 3s 4m 4m 7p 7p 8s 8s 9s")
    check("全是对子不给三暗刻", p["三暗刻"], 0.0)

    #: 暗杠算暗刻：手牌两刻 + 外面一组 4m 暗杠 = 三个暗刻
    p = parts("2m 2m 2m 5p 5p 5p 7s 1m 9p 3s",
              melds=("4m 4m 4m 4m",), n_melds=1,
              struct=[meld_struct("ankan", "4m", 4)])
    near("暗杠算暗刻", p["三暗刻"], 2.5, 0.01)

    #: 同样一组 4m，换成碰出来的 → 只剩手牌那两个暗刻
    p = parts("2m 2m 2m 5p 5p 5p 7s 1m 9p 3s",
              melds=("4m 4m 4m",), n_melds=1,
              struct=[meld_struct("pon", "4m", 3)])
    near("碰出来的不算暗刻", p["三暗刻"], 2.5 * (2 / 3), 0.01)

    #: 加杠不算：它根子上是从碰起来的
    p = parts("2m 2m 2m 5p 5p 5p 7s 1m 9p 3s",
              melds=("4m 4m 4m 4m",), n_melds=1,
              struct=[meld_struct("kakan", "4m", 4)])
    near("加杠不算暗刻", p["三暗刻"], 2.5 * (2 / 3), 0.01)

    #: 不传结构 → 只数手牌（下界），不误给
    p = parts("2m 2m 2m 5p 5p 5p 7s 1m 9p 3s",
              melds=("4m 4m 4m 4m",), n_melds=1)
    near("不传 melds 只数手牌", p["三暗刻"], 2.5 * (2 / 3), 0.01)

    # ── 四暗刻 ──
    print("\n【四暗刻：三个才亮，且只给三成半】")
    p = parts("2m 2m 2m 5p 5p 5p 7s 7s 7s 1m 9p 3s 4s")
    near("三个暗刻 = 三成半", p["四暗刻"], 12.0 * 0.35, 0.01)

    #: 13 张里塞得下 4 个刻子 + 1 张单
    p = parts("2m 2m 2m 5p 5p 5p 7s 7s 7s 1m 1m 1m 9p")
    near("四个暗刻 = 满", p["四暗刻"], 12.0, 0.01)

    p = parts("2m 2m 2m 5p 5p 5p 7s 7s 1m 9p 3s 4s 5s")
    check("两个暗刻不亮", p["四暗刻"], 0.0)

    #: 门清限定
    p = parts("2m 2m 2m 5p 5p 5p 7s 7s 7s 1m 9p 3s",
              melds=("N N N",), n_melds=1)
    check("副露不给四暗刻", p["四暗刻"], 0.0)

    # ── 国士 ──
    print("\n【国士：集种类，中张压进度】")
    p = parts("1m 9m 1p 9p 1s 9s E S W N P F C")
    near("十三种齐、零中张 = 满", p["国士"], 20.0, 0.01)

    #: 七种 + 六张中张：进度 (7/13) 再被 1+0.3×6 压
    p = parts("1m 9m 1p 9p 1s 9s E 2m 3m 4m 5m 6m 7m")
    near("七种六中张", p["国士"], 20.0 * (7 / 13) / (1 + 0.30 * 6), 0.01)

    #: 只有五种 → 没到门禁，那手牌只是在打孤张
    p = parts("1m 9m 1p 9p 1s 2s 3s 4s 5s 6s 7s 8s 8s")
    check("种类太少不给国士", p["国士"], 0.0)

    #: 门清限定
    p = parts("1m 9m 1p 9p 1s 9s E S W 2m 3m",
              melds=("N N N",), n_melds=1)
    check("副露不给国士", p["国士"], 0.0)

    # ── 九莲宝灯（2026-12-15 新接线；同日用户两次更正权重） ──
    import mjbot.potential as _pot
    print("\n【九莲宝灯：1/9 逐张边际 1:2:4（累计 1/3/7，第 4 张封顶 7）、2~8 每种 +1、满形 21、门槛 8】")
    #: 纯正形 1112345678999 的 13 张：1 端 7、9 端 7、中张 7 种 → 21 = 满分。
    near("纯正 1112345678999 的 13 张 = 满：20×(21/21)",
         parts("1m 1m 1m 2m 3m 4m 5m 6m 7m 8m 9m 9m 9m")["九莲宝灯"],
         20.0, 1e-9)
    #: 听牌形 1m×4（封顶 7）+ 9m×2（3）+ 中张 7 种 = 17（听 9）。
    near("听牌形 1111234567899（1m×4、9m×2）= 17 → 20×(17/21)",
         parts("1m 1m 1m 1m 2m 3m 4m 5m 6m 7m 8m 9m 9m")["九莲宝灯"],
         20.0 * (17 / 21), 1e-9)
    #: 听牌形 1m×4（7）+ 9m×3（7）+ 中张 6 种（缺 8m）= 20（听 8m）。
    near("听牌形 1111 234567 999（中张 6 种）= 20 → 20×(20/21)",
         parts("1m 1m 1m 1m 2m 3m 4m 5m 6m 7m 9m 9m 9m")["九莲宝灯"],
         20.0 * (20 / 21), 1e-9)
    #: 中张重复不计分：1m×3 + 9m×3 + 6 种中张（5m 对子）= 7+7+6 = 20（听 8m）。
    near("中张 5m 对子只算 1 种 → 20 → 20×(20/21)",
         parts("1m 1m 1m 2m 3m 4m 5m 5m 6m 7m 9m 9m 9m")["九莲宝灯"],
         20.0 * (20 / 21), 1e-9)
    #: 两张 1m：1 端 1+2=3；加 9 端 1、中张 7 → 11；门外 3 张 E → 阻尼 1+0.3×3。
    near("两张 1m：1 端累计 3 → 20×(11/21)/(1+0.3×3)",
         parts("1m 1m 2m 3m 4m 5m 6m 7m 8m 9m E E E")["九莲宝灯"],
         20.0 * (11 / 21) / (1 + 0.30 * 3), 1e-9)
    #: 三张 1m：1 端累计 7；加 9 端 1、中张 7 → 15；门外 3 张 E。
    near("三张 1m：1 端累计 7 → 20×(15/21)/(1+0.3×3)",
         parts("1m 1m 1m 2m 3m 4m 5m 6m 7m 8m 9m E E E")["九莲宝灯"],
         20.0 * (15 / 21) / (1 + 0.30 * 3), 1e-9)
    #: 第 4 张 9m 封顶 7：9 端 7，1 端 1（9m×4、1m 一张、中张 7 种 = 15）；门外 E 一张。
    near("9m 四张（9 端封顶 7）+ 1m 一张 + 中张 7 = 15 → 20×(15/21)/(1+0.3×1)",
         parts("1m 2m 3m 4m 5m 6m 7m 8m 9m 9m 9m 9m E")["九莲宝灯"],
         20.0 * (15 / 21) / (1 + 0.30 * 1), 1e-9)
    #: 权重门槛：1m×3 + 2m×1 = 7+1 = 8 → 进曲线；门外 9 张字牌 → 阻尼 1+0.3×9。
    near("权重恰 8 → 进曲线：20×(8/21)/(1+0.3×9)",
         parts("1m 1m 1m 2m E E E E E E E E E")["九莲宝灯"],
         20.0 * (8 / 21) / (1 + 0.30 * 9), 1e-9)
    #: 1m×2（3）+ 2m×3（3）+ 3m（1）= 7 → 不够 8，不给分。
    check("权重 7 < 8 → 不进曲线",
          parts("1m 1m 2m 2m 2m 3m E E E E E E E")["九莲宝灯"], 0.0)
    #: 副露 → 门清限定，不给。
    check("副露不给九莲",
          parts("1m 1m 1m 2m 3m 4m 5m 6m 7m 8m 9m 9m 9m",
                melds=("N N N",), n_melds=1)["九莲宝灯"], 0.0)
    #: 任何花色都可以。
    near("花色不限：p/s 同样满 20",
         parts("9s 9s 9s 8s 7s 6s 5s 4s 3s 2s 1s 1s 1s")["九莲宝灯"],
         20.0, 1e-9)
    #: 满分公式：与国士同番数 / 同偏好 / 同和率（曲线暂照抄国士）。
    check("九莲宝灯 _PROB_HAN = 13（单倍役满）", _pot._PROB_HAN["九莲宝灯"], 13)
    check("默认满分与国士相同（都 13 番 × 0.7 × yaku_pph × 1.4 × 0.35）",
          round(_pot._full_value("九莲宝灯", PotentialConfig()), 6),
          round(_pot._full_value("国士", PotentialConfig()), 6))

    # ── 大三元 ──
    print("\n【大三元：三刻以外一律压到四成以下】")
    p = parts("P P P F F F C C C 2m 3m 4m 9p")
    near("三个三元刻 = 满", p["大三元"], 12.0, 0.01)

    #: 两刻一对**就是小三元的完成态**，离大三元还差一个碰。这一档必须压低，
    #: 否则一手已经成小三元的牌，在潜力上会压过它自己（3 分 vs 14 分）——
    #: 那是把幻想记成资产。第一版给 0.7，被 `probe_yaku_parts` 抓了出来。
    p = parts("P P P F F F C C 2m 3m 4m 5p 6p")
    #: 2026-12-14 与大三元共用加和进度，分母 90：两刻一对 = 66/90；
    #: 两刻无对 = 61/90；一刻一对 = 36/90；两张对子 = 12/90。
    near("两刻一对 = 66/90（小三元态）", p["大三元"], 12.0 * 66 / 90, 0.01)
    check("  这一档也该同时拿到小三元的分", p["小三元"] > 0, True)
    check("  但大三元压不到满分", p["大三元"] < 12.0, True)

    p = parts("P P P F F F C 2m 3m 4m 5p 6p 9p")
    near("两刻无对 = 61/90", p["大三元"], 12.0 * 61 / 90, 0.01)

    p = parts("P P P C C 2m 3m 4m 5p 6p 7p 1s 9s")
    near("一刻一对 = 36/90", p["大三元"], 12.0 * 36 / 90, 0.01)

    p = parts("P P F F 2m 3m 4m 5p 6p 7p 1s 2s 3s")
    near("两张对子 = 12/90（单张/对子也计点）", p["大三元"], 12.0 * 12 / 90, 0.01)

    #: 副露的三元刻也算——碰出来的白白白一样是大三元的料
    p = parts("F F F C C C 2m 3m 4m 5p 6p",
              melds=("P P P",), n_melds=1)
    near("副露的三元刻也算", p["大三元"], 12.0, 0.01)

    # ── 单项能单独关 ──
    print("\n【每一项都能单独关掉（做 A/B）】")
    p = parts("1m 2m 3m 7m 8m 9m 1p 1p 9p 9p 1s 2s 3s", chanta=0.0)
    check("chanta=0 时混全带和纯全带都归零",
          (p["混全带"], p["纯全带"]), (0.0, 0.0))
    p = parts("1m 1m 2p 2p 3s 3s 4m 4m 7p 7p 8p 9p 9s", chiitoi=0.0)
    check("chiitoi=0 时七对子归零", p["七对子"], 0.0)
    p = parts("F F F C C C P P 1m 2m 3m 4p 5p", shousangen=0.0)
    check("shousangen=0 时小三元归零", p["小三元"], 0.0)
    p = parts("2m 2m 3m 3m 4m 4m 5p 6p 7p 9s 9s N N", iipeikou=0.0)
    check("iipeikou=0 时一杯口归零", p["一杯口"], 0.0)

    #: **刻子不算对子。** 三张同种在七对子里只能是「一对 + 一张废牌」，而这种
    #: 手牌通常该走面子路线。早先按 `n >= 2` 数，一手三暗刻能白拿 1.9 分。
    p = parts("2m 2m 2m 5p 5p 5p 7s 7s 7s 1m 9p 3s 4s")
    check("三个刻子不算七对子的对子", p["七对子"], 0.0)
    check("  那手牌的三暗刻照给", p["三暗刻"] > 0, True)

    #: 四张同种在七对子里**只能算一对**（要 7 种不同的牌）。2026-12-12 修口径：
    #: 原来写 `n // 2`，四张算两对，把这手 5 对子白算成 7 对（满进度）。
    p = parts("1m 1m 1m 1m 2p 2p 3s 3s 4m 4m 5p 5p 6s")
    near("四张同种只算一对（共 5 对）", p["七对子"], 5.0 * (35 / 350), 0.02)

    #: 关掉压制 → 七对子退回纯查表（3 对 = 1/350）
    p = parts("1m 1m 2p 2p 3s 3s 2m 3m 4m 5p 6p 7p 9s",
              chiitoi_run_damp=0.0)
    near("chiitoi_run_damp=0 退回纯查表（3 对）", p["七对子"],
         5.0 * (1 / 350), 0.02)

    #: 新加的七项同样要能单独关——不然做 A/B 时想摘哪一项都摘不掉
    p = parts("2m 3m 4m 5p 6p 7p 3s 4s 5s 6m 7m 8m 8s", heiping=0.0)
    check("heiping=0 时平和归零", p["平和"], 0.0)
    p = parts("1m 1m 1m 9p 9p 9p 1s 1s E E E P P", honroutou=0.0)
    check("honroutou=0 时混老头归零", p["混老头"], 0.0)
    p = parts("2m 2m 2m 2p 2p 2p 2s 2s 2s 5m 6m 7m 9p",
              sanshoku_doukou=0.0)
    check("sanshoku_doukou=0 时三色同刻归零", p["三色同刻"], 0.0)
    p = parts("2m 2m 2m 5p 5p 5p 7s 7s 7s 1m 9p 3s 5s",
              ankan_triplet=0.0)
    check("ankan_triplet=0 时三暗刻归零", p["三暗刻"], 0.0)
    p = parts("2m 2m 2m 5p 5p 5p 7s 7s 7s 1m 1m 1m 9p",
              suuankou=0.0)
    check("suuankou=0 时四暗刻归零", p["四暗刻"], 0.0)
    p = parts("1m 9m 1p 9p 1s 9s E S W N P F C", kokushi=0.0)
    check("kokushi=0 时国士归零", p["国士"], 0.0)
    p = parts("P P P F F F C C C 2m 3m 4m 9p", daisangen=0.0)
    check("daisangen=0 时大三元归零", p["大三元"], 0.0)

    # ── 鸣了丢几番 / 还剩几番 ──
    print("\n【丢番 / 剩番：一张表派生出两半】")
    #: 2026-12-09 01:20 把两张表合成 `_YAKU_HAN` 一张。**清一色和纯全带是「升级」
    #: 关系**，低档必须跳过：早先丢番表和番数表分开写，清一色同时记「混一色丢 1」
    #: 和「清一色丢 1」，等于说清一色鸣掉丢 2 番（实际 6 → 5 只丢 1）。
    def split(spec: str, seat: str = "E", rnd: str = "E", **kw):
        c = counts_of([to_id(x) for x in spec.split()])
        #: 同 `parts()`：基线钉在老路径，默认值是 grad 这件事由守卫单独钉。
        kw.setdefault("yaku_grad", False)
        return han_split(c, to_id(seat), to_id(rnd),
                         cfg=PotentialConfig(**kw))

    lh, oh, nv = split("1m 2m 3m 4m 5m 6m 7m 8m 9m 1m 2m 3m 5m")
    #: 2026-12-14 起小三元 / 三色同刻 / 四喜都按点值加和，单张也给零头，
    #: 所以 `open_han` 比老口径高一丝（7.5391 → 7.6724）。
    #: 2026-12-15 对对和换成加权枚数口径后（第二版），它对分项也变了：7.6724 → 7.9457。
    #: 同日组数系数 0.8/0.95 → 0.65/0.85 后：7.9457 → 7.8602。
    near("清一色：剩余番数含清一色那 5 番", oh, 7.8602, 0.01)
    check("  混一色没被叠加上去（叠了会是 9.54）", oh < 8.0, True)
    near("  丢番里清一色只算 1 番（6→5）", lh, 4.0058, 0.01)
    check("  那手牌同时有一杯口 / 一通 / 清一色", nv, 3)

    #: 断幺是「门清副露同番」的役：鸣了不丢番，但**剩番要算它**。
    #: 这正是只有 `lost_han` 时会出错的地方——它在丢番表里根本不出现，
    #: 于是一手「只有断幺」的牌看起来「丢了 1 番」，实际只丢立直那 1 番。
    lh, oh, nv = split("2m 3m 4m 5p 6p 7p 3s 4s 5s 6m 7m 8m 8s")
    near("断幺两面：剩余 1 番（断幺）", oh, 1.0444, 0.01)
    near("  丢番 = 立直 1 + 平和 0.8375", lh, 1.8375, 0.01)
    check("  成立役种 1 个", nv, 1)

    #: 役牌同理：碰出来 1 番，门清也有，鸣了不丢。
    _lh, oh, nv = split("P P 2m 3m 4m 5p 6p 7p 3s 4s 5s 6m 7m")
    #: 同上：对对和分项换了，2.1635 → 2.3555 → 2.2971（组数系数 0.65/0.85）。
    near("役牌对子：剩余含役牌 1 番", oh, 2.2971, 0.01)
    check("  成立役种数（役牌 + 断幺）", nv, 2)

    #: 七对子是门清限定：鸣掉**全丢**（2 番 × 进度），剩番里一点都没有。
    lh, _oh, _nv = split("1m 1m 2p 2p 3s 3s 4m 4m 7p 7p 8p 9p 9s")
    near("七对子：5 对 → 丢 2×新进度", lh, 1.1183, 0.01)

    #: **混老头成立时一定没有混全带**（天凤规，`yaku.py` 的 `all_yaochu` 同款判断）。
    #: 混老头是「全由幺九和字牌组成」，这样的手牌必然每个面子都带幺九，所以它
    #: **满足**混全带的结构——但兑付只有一份。番数层必须写互斥，否则 `lost_han` /
    #: `open_han` / `n_yaku` 三处同时多算，`route_cost` 会把混老头手牌算贵。
    #: 判据和纯全带一样走 `_YAKU_HAN` 的「被谁接管」那一列。
    HR_SPEC = "1m 1m 1m 9m 9m 9m 1p 1p 1p 9p 9p E E"
    check("混老头手牌：消融混全带不改变番数（已被接管）",
          split(HR_SPEC), split(HR_SPEC, chanta=0.0))
    #: 但**潜力分**那一层允许重叠：走混老头的手牌本来就在推进混全带的结构，
    #: 两份分表达的是「这手牌值这么多方向」。两层口径不同，不要一起改。
    _p = parts(HR_SPEC)
    check("  潜力分那层仍然重叠（在途口径）",
          _p["混老头"] > 0 and _p["混全带"] > 0, True)
    #: 反向：中张 6 张（46% > 门禁 25%）→ 混老头不成立，混全带必须正常出场，
    #: 消融它就得改变番数。注意幺九 + 字牌还得占四成以上（7/13），两道门禁都要过。
    CH_SPEC = "1m 2m 3m 7p 8p 9p 1s 1s 1s E E 5s 5m"
    _p = parts(CH_SPEC)
    check("混全带但不混老头：混老头进度为 0", _p["混老头"], 0.0)
    check("  混全带进度够高", _p["混全带"] > 2.0, True)
    check("  消融混全带会改变番数", split(CH_SPEC) != split(CH_SPEC, chanta=0.0),
          True)

    #: 消融一项 = 它两边同时消失（不许只从一边拿掉）
    lh_on, oh_on, nv_on = split("1m 2m 3m 4m 5m 6m 7m 8m 9m 2m 3m S S")
    lh_off, oh_off, nv_off = split("1m 2m 3m 4m 5m 6m 7m 8m 9m 2m 3m S S",
                                   honitsu=0.0)
    check("honitsu=0 时混一色的剩余番数消失", oh_on - oh_off > 1.5, True)
    #: 混一色门清 3 番 / 副露 2 番，所以丢番少的是剩番的一半。
    #: 这条断言同时钉住了「番数表里那两个数各自是多少」。
    check("  丢掉的正好是剩余的一半（门清 3 / 副露 2）",
          abs((oh_on - oh_off) - 2.0 * (lh_on - lh_off)) < 1e-9, True)
    check("  成立役种数也少了 1", nv_on - nv_off, 1)

    #: 两个公开函数就是 `han_split` 的两项，不许自己再算一遍
    _c = counts_of([to_id(x) for x in "2m 3m 4m 5p 6p 7p 3s 4s 5s 6m 7m 8m 8s"
                    .split()])
    check("lost_han_if_opened 就是 han_split 的第 1 项",
          lost_han_if_opened(_c) == han_split(_c)[0], True)
    check("open_han_if_opened 就是 han_split 的第 2 项",
          open_han_if_opened(_c) == han_split(_c)[1], True)

    print("\n── yaku_grad：四个「实际是常数」的项改梯度 ──")

    #: **守卫：默认值是开的**（2026-12-10 18:33 用户定，`开发记录.md` 0.9.124）。
    #:
    #: 这一条**必须单独写**：`parts()` / `split()` 都把 `yaku_grad` 钉成了 `False`，
    #: 于是整个文件再也碰不到默认值——默认值要是哪天回退成关，其余 190 多条断言
    #: 一条都不会响。这就是 `test_weights.py` 那条「`DEFAULT_WEIGHTS` 与
    #: `Weights()` 一致」的同一个教训：被测对象和测试基线不是同一个东西时，
    #: 得有一条专门钉住它的测试。
    check("默认 yaku_grad 是开的（生产口径）",
          PotentialConfig().yaku_grad, True)
    check("  默认 scale 是 1.0（归一化没进生产）",
          PotentialConfig().scale, 1.0)
    check("  默认 yaku_prob 仍是关的",
          PotentialConfig().yaku_prob, False)

    #: 依据是 `probe_yaku_calib.py` 量出来的出场率（108 万决策点、16,889 次和牌、
    #: 4 个相同 bot 自对抗）。这四项分值最高，却是最不参与真实决策的一批：
    #:
    #: | 项 | 老非零率 | 最高桶成役率 | 病 |
    #: |---|---|---|---|
    #: | 对对和 | 97.56% | 0.42% | 几乎每手都拿 6.0 分，从不促成 |
    #: | 混一色 | 0.39%  | 23.70% | 二值，只在快做成时才给分 |
    #: | 清一色 | 0.02%  | —      | 二值 + 与混一色双计 |
    #: | 一杯口 | 0.91%  | 20.11% | 二值 |
    #:
    #: 改完的非零率是 53.9% / 27.4% / 18.2% / 13.3%。
    S_CS = "1m 2m 3m 4m 5m 6m 7m 8m 9m 1m 2m 3m 4m"      # 清一色
    S_HS = "1m 2m 3m 4m 5m 6m 7m 8m 9m 1m 2m E E"        # 混一色（带 2 张字牌）
    S_EVEN = "1m 2m 3m 4p 5p 6p 7s 8s 9s E E 5m 5m"      # 三门均衡
    S_P1 = "1m 4m 7m 1p 4p 7p 1s 4s 7s 2m 5p 8s E"       # 一对都没有
    S_P4 = "1m 1m 4m 4m 7p 7p 2s 2s 3p 5p 6m 8m E"       # 4 对子
    S_R2 = "2m 2m 3m 3m 5p 6p 7p 1s 2s 3s 5m 6m E"       # 2233 连对
    S_R3 = "2m 2m 3m 3m 4m 4m 5p 6p 7p 1s 2s 3s E"       # 223344

    #: **默认关**——这四处改动会显著改变 `yaku_value` 的量级，先留着 A/B。
    _p = parts(S_CS)
    check("默认关：清一色手牌仍双计（6 + 12）",
          (_p["混一色"], _p["清一色"]), (6.0, 12.0))
    check("默认关：2233 连对不给一杯口", parts(S_R2)["一杯口"], 0.0)

    #: 清一色手牌当然也满足混一色，两条路都给引导。**这里不做「接管」**：
    #: 潜在分不是番数结算，不需要最高点法那一套。老版叠成 `6 + 12 = 18` 被
    #: 当成 bug 修掉过，那是把「分项加总」和「一手牌算几番」混为一谈了——
    #: 逐项加总本来就该让两条同方向的路叠加。
    _p = parts(S_CS, yaku_grad=True)
    check("grad：清一色手牌两条路都给（混一色 6 + 清一色 12）",
          (_p["混一色"], _p["清一色"]), (6.0, 12.0))
    check("grad：真正的混一色手牌给满 6.0",
          parts(S_HS, yaku_grad=True)["混一色"], 6.0)

    #: **水滴的底部：给分，但很少。** 老版是二值（0 或 6.0），上一版是门禁
    #: （硬切 0）。用户 2026-12-10 16:32 定的是第三条路——
    #: 「对对需要高非零率（但其中低分占比高，水滴样结构）」。
    #: 三门均衡既不是混一色、也不该被硬切：它拿到零点几分的「方向信号」。
    _low = parts(S_EVEN, yaku_grad=True)["混一色"]
    check("grad：三门均衡只拿到水滴底部的一点（>0 且 <1）",
          (0.0 < _low < 1.0), True)

    #: **清一色必须有「一张字牌都没有」这道硬条件。** 字牌对清一色不是
    #: 「离得远」，是「这条路根本不存在」。上一版把它写成
    #: `len(num) == len(tiles)` 之后**仍然**拿主花色占比当进度，于是
    #: 「无字牌 + 主花色 6 成」也拿到 `12 × prog ≈ 2.2` 分——实测 16.7% 的
    #: 决策点白拿清一色分，而清一色的真实成役率是 **0 / 2451**。
    S_HAS_Z = "1m 2m 3m 4m 5m 6m 7m 8m 9m 1m 2m 3m E"
    #: **`yaku_grad` 开着时不再硬切**（用户 2026-12-10 18:0x：「结构性门禁是和牌
    #: 的门禁，不一定是做牌的门禁」）。「一张字牌都没有」是和牌条件，做牌途中
    #: 手里留着字牌完全正常——它们只是还没被打掉。换成 `_honor_cost` 的分级阻力。
    _hz = parts(S_HAS_Z, yaku_grad=True)["清一色"]
    check("grad：同门到底带 1 张字牌 → 被压但不归零", _hz > 0.0, True)
    #: **2026-12-14 起孤张字牌不算阻力**（用户指令：清一色只对「成对」的字牌计阻力），
    #: 所以不再断言「被压到 30% 以下」——孤张那一档已经归零。
    check("  孤张字牌不计阻力", _honor_cost(counts_of([to_id("E")]), pairs_only=True), 0.0)
    check("  字牌对子计阻力 2.2", _honor_cost(counts_of([to_id("E")] * 2), pairs_only=True), 2.2)
    check("  字牌刻子计阻力 4.0", _honor_cost(counts_of([to_id("E")] * 3), pairs_only=True), 4.0)
    check("  清老头那条路仍数孤张", _honor_cost(counts_of([to_id("E")])), 1.0)
    check("  老路径仍然是 0（门禁版）", parts(S_HAS_Z)["清一色"], 0.0)
    check("  同一手走混一色，给满 6.0",
          parts(S_HAS_Z, yaku_grad=True)["混一色"], 6.0)

    check("grad：一对都没有 → 不算对对和",
          parts(S_P1, yaku_grad=True)["对对和"], 0.0)
    #: 4 对子：`yaku_grad=False` 老路是 `toitoi×prog` 线性，grad 压成平方（`prog²`）。
    #: **非零率一点不降**，变的是形状——这正是水滴和对门禁（硬切到 0）的区别。
    _p4_old = parts(S_P4)["对对和"]
    _p4_new = parts(S_P4, yaku_grad=True)["对对和"]
    check("grad：4 对子仍算对对和（非零率不降）", _p4_new > 0, True)
    check("  但被水滴压扁成进度的平方",
          round(_p4_new, 6), round(6.0 * (_p4_old / 6.0) ** 2, 6))

    #: `yaku_drop_k = 1` 退化回老版线性——这个开关不改变「有没有这一项」，
    #: 只改分布。留这条是为了 A/B 时能把「形状」和「有没有」分开。
    check("grad：k=1 退化线性，分值和老版逐位相同",
          round(parts(S_P4, yaku_grad=True, yaku_drop_k=1.0)["对对和"], 9),
          round(_p4_old, 9))

    #: **2026-12-15 第二版（用户定）：** 暗刻固定 9、明刻固定 7；对子按尚未出现的加权枚数（手里 2 张 → 2·w_t）；全手取得分最高的 5 个刻子/对子求和；组数 ≤3 ×0.65、=4 ×0.85、≥5 ×1.0；20 分满分 → `prog = min(1, 折后总分/20)`；之后的 `_drop` / `_score` 不变。测试基线 toitoi=6.0、yaku_grad=False → 6.0 × prog。（2026-12-15 用户再调系数：原 ≤3 ×0.8、=4 ×0.95。）
    from mjbot.riichi import TENPAI_KIND_WEIGHT as _W
    _m4 = [{"kind": "pon", "tiles": [to_id("5m")] * 3}]
    _m9 = _m4 + [{"kind": "pon", "tiles": [to_id("9s")] * 3}]
    #: 1 碰 + 2 对子：3 组 → ×0.65；(7 + 2·w(9m) + 2·w(5s))×0.65 / 20 × 6。
    near("第二版：1 碰 + 2 对子 = (7 + 2w + 2w)·0.65/20 × 6",
         parts("9m 9m 5s 5s 1p 4p 7p 1s 4s 7s", melds=["5m 5m 5m"],
               n_melds=1, struct=_m4)["对对和"],
         6.0 * ((7.0 + 2 * _W[9] + 2 * _W[5]) * 0.65 / 20.0), 1e-9)
    #: 同一张 5m：手牌暗刻 9 > 副露碰出的明刻 7；都只有 1 组 → ×0.65。
    near("第二版：暗刻 = 9·0.65/20 × 6",
         parts("5m 5m 5m 1p 4p 7p 1s 4s 7s 2s 5s 8s 9s")["对对和"],
         6.0 * (9.0 * 0.65 / 20.0), 1e-9)
    near("第二版：明刻 = 7·0.65/20 × 6",
         parts("1p 4p 7p 1s 4s 7s 2s 5s 8s 9s", melds=["5m 5m 5m"],
               n_melds=1, struct=_m4)["对对和"],
         6.0 * (7.0 * 0.65 / 20.0), 1e-9)
    #: 2 碰不再顶满：2 明刻 + 1 对子 = 3 组 → (14 + 2·w(9m))×0.65/20。
    near("第二版：2 碰 + 1 对子不再满（×0.65 → 11.05/20）",
         parts("9m 9m 1p 4p 7p 1s 4s", melds=["5m 5m 5m", "9s 9s 9s"],
               n_melds=2, struct=_m9)["对对和"],
         6.0 * ((14.0 + 2 * _W[9]) * 0.65 / 20.0), 1e-9)
    #: 组数 4 → ×0.85：2 碰 + 2 对子 = (14 + 2w(9m) + 2w(5s))×0.85/20。
    near("第二版：2 碰 + 2 对子（4 组 → ×0.85）",
         parts("9m 9m 5s 5s 1p 4p 7p", melds=["5m 5m 5m", "9s 9s 9s"],
               n_melds=2, struct=_m9)["对对和"],
         6.0 * ((14.0 + 2 * _W[9] + 2 * _W[5]) * 0.85 / 20.0), 1e-9)
    #: 6 对子：组数 6 → ×1.0；只取最高的 5 个（排除最低的那个对子）。
    _p6 = parts("1m 1m 4m 4m 7m 7m 1p 1p 4p 4p 7p 7p 1s")["对对和"]
    _all6 = 2 * (_W[1] + _W[4] + _W[7] + _W[1] + _W[4] + _W[7])
    _top5 = _all6 - 2 * min(_W[1], _W[4], _W[7])
    near("第二版：6 对子只取最高 5 个（组数 ≥5 → ×1.0）", _p6, 6.0 * (_top5 / 20.0), 1e-9)
    check("  比 6 个全算低", _p6 < 6.0 * (_all6 / 20.0), True)
    #: 字牌对子 > 中张对子（和率口径）：东在默认 E/E 风下是连风 1.4227，五 0.7337。
    check("第二版：字牌对子分 > 中张对子分",
          parts("E E 1p 4p 7p 1s 4s 7s 2s 5s 8s 9s 1m")["对对和"]
          > parts("5m 5m 1p 4p 7p 1s 4s 7s 2s 5s 8s 9s 1m")["对对和"], True)

    #: 一杯口按**最长连续对子段**给进度：段长 2 → 0.5，段长 3 → 1.0。
    #: 段长 2 确实只差一张（摸 1 成 112233、摸 4 成 223344），给一半不是白送。
    check("grad：2233 给半份一杯口", parts(S_R2, yaku_grad=True)["一杯口"], 0.75)
    check("grad：223344 给满份", parts(S_R3, yaku_grad=True)["一杯口"], 1.5)

    #: ── 线外的东西在拉你走另一条路 ──
    #:
    #: 用户 2026-12-10 16:42 给的反例：
    #:
    #:     3m 4m 5m 6m 7m 2p 3p E E E 1s 9s 白
    #:
    #: 「这个牌例按照经验一般不做，因为在其他花色有两面搭子」。`2p3p` 是另一条
    #: 路的好搭子，留着它就是在偏离混一色；而 `1s` `9s` 那种孤立幺九随时能打掉，
    #: 不阻碍。只看「在线上几张」分不出这两种——上一版把同一手算成 2.37
    #: （40% 满分，按「d=4 早巡可做」的锚点该判「可做」），判错了。
    S_OFF_RUN = "3m 4m 5m 6m 7m 2p 3p 1s 9s E E E P"     # 线外有个 23p 两面
    S_OFF_NONE = "3m 4m 5m 6m 7m 2p 9p 1s 9s E E E P"    # 线外全是孤立牌
    _with = parts(S_OFF_RUN, yaku_grad=True, yaku_drop_k=1.5)["混一色"]
    _without = parts(S_OFF_NONE, yaku_grad=True, yaku_drop_k=1.5)["混一色"]
    #: 进度本身：13 张里有 9 张站在这条路上（5 张 m + 4 张字牌），
    #: 除掉理论均衡点 1/3。期望值都从这个式子推，不硬编码浮点数。
    _prog = (9 / 13 - 1 / 3) / (2 / 3)
    check("线外两面搭子把混一色压到一半以下", _with < _without * 0.5, True)
    check("  线外孤立牌不压", round(_without, 6),
          round(6.0 * _prog ** 1.5, 6))
    #: 一个两面 = `_run_strength` 的 0.5，系数 2.0 → `1/(1+1.0) = 0.5`，
    #: 再套 `_drop(k=1.5)`。上面的 `0.5` 是这么来的，不是另拍的阈值。
    check("  系数 2.0 的读数：一个两面让这条路减半",
          round(_with, 6), round(6.0 * (_prog / 2.0) ** 1.5, 6))

    #: 用户 16:5x：「再加一个宝牌是否在线内，对整个判断标准的影响」，
    #: 16:53 定了刻度：「线外宝牌推荐按 3 分左右的标准惩罚」。
    #:
    #: 这是**减法**，不是乘性减半——两者给出的曲线不同：乘性永远不为 0，
    #: 减法一张就能把一手普通的混一色倾向打没。宝牌是确定落袋的番，
    #: 所以该按「先亏一番」扣，而不是按百分比打折。
    _in = parts(S_OFF_NONE, yaku_grad=True, yaku_drop_k=1.5,
                dora=frozenset({to_id("3m")}))["混一色"]
    _out = parts(S_OFF_NONE, yaku_grad=True, yaku_drop_k=1.5,
                 dora=frozenset({to_id("2p")}))["混一色"]
    _out2 = parts(S_OFF_NONE, yaku_grad=True, yaku_drop_k=1.5,
                  dora=frozenset({to_id("2p"), to_id("9p")}))["混一色"]
    check("宝牌在主门内 → 不罚", round(_in, 6), round(_without, 6))
    #: 用户 2026-12-10 17:14：「早巡 d＝4、没有线外搭子、**有一张线外宝牌的牌
    #: 也可以考虑做**」。而 `d=4` 的基础分只有 1.74/2.37，扣满 3 分就归零，
    #: 和这条经验相反。所以扣法是「扣 3 分，但每张最多扣掉一半」：
    #:
    #:     值 = max(值 − 3×张数, 值 × 0.5^张数)
    #:
    #: `honitsu = 6.0` 时两式相等，所以「3 分」是满分处的上界；低分段实际
    #: 只扣一半。这条测试钉的是「不归零」那一半。
    check("宝牌在线外 1 张 → 最多扣一半", round(_out, 6),
          round(_without * 0.5, 6))
    check("宝牌在线外 2 张 → 再减半（不是同一个半折兜住）",
          round(_out2, 6), round(_without * 0.25, 6))
    #: 值 ≤ 6 时「扣一半」永远比「扣 3 分」宽松，所以实际都停在下限上。这条
    #: 钉住的是「不是清零」——接近成品的扣完还剩一半。
    S_NEAR = "2m 3m 4m 5m 6m 7m 8m 1p 9p E E E P"       # d=2
    _near = parts(S_NEAR, yaku_grad=True, yaku_drop_k=1.5)["混一色"]
    _near1 = parts(S_NEAR, yaku_grad=True, yaku_drop_k=1.5,
                   dora=frozenset({to_id("1p")}))["混一色"]
    check("接近成品的扣完还剩一半", round(_near1, 6), round(_near * 0.5, 6))
    #: 字牌宝牌不算线外：混一色允许字牌，做混一色时它本来就在线上。
    _z = parts(S_OFF_NONE, yaku_grad=True, yaku_drop_k=1.5,
               dora=frozenset({to_id("E")}))["混一色"]
    check("字牌宝牌 → 不罚（它在混一色的线上）", round(_z, 6), round(_without, 6))
    #: 宝牌不在手里就没有「打掉它」的成本。
    _absent = parts(S_OFF_NONE, yaku_grad=True, yaku_drop_k=1.5,
                    dora=frozenset({to_id("5s")}))["混一色"]
    check("宝牌不在手上 → 不罚", round(_absent, 6), round(_without, 6))

    #: `dora_types` 把指示牌翻成宝牌种类，并带上三种赤五（赤五永远 1 番）。
    _d = dora_types([to_id("3m")])
    check("dora_types：指示牌 3m → 宝牌 4m + 三种赤五",
          sorted(_d), sorted([to_id("4m"), to_id("5m"), to_id("5p"), to_id("5s")]))

    #: ── 巡目：还剩多少巡，够不够补上那几张 ──
    #:
    #: 用户 2026-12-10 16:32 的第二个锚点：「如果搭子（特别是字牌/幺九牌等
    #: 容易碰的对子）足够的话，**早巡的 d＝4 一般会判定为『可做』**」。
    #: `d = 4` 要 `4 × 3.5 = 14` 巡，一局才 17.5 巡——早巡够、晚巡不够。
    #:
    #: 只看「差几张」的版本对同一个 `d` 在任何巡目给同样的分，那就把
    #: 「还剩 3 巡、还差 4 张」和「刚开局、还差 4 张」判成了一样。
    _cfg = PotentialConfig(yaku_grad=True, yaku_drop_k=1.5)
    check("_time_ok：已经做成（gap=0）恒为 1", _time_ok(0, 18, _cfg), 1.0)
    check("_time_ok：早巡够用 → 1", _time_ok(4, 0, _cfg), 1.0)
    check("_time_ok：一局用完了 → 0", _time_ok(4, 18, _cfg), 0.0)
    check("_time_ok：晚巡按比例打折", round(_time_ok(4, 14, _cfg), 6),
          round(3.5 / 14.0, 6))

    _t0 = parts(S_OFF_NONE, yaku_grad=True, yaku_drop_k=1.5, turn=0)["混一色"]
    _t3 = parts(S_OFF_NONE, yaku_grad=True, yaku_drop_k=1.5, turn=3)["混一色"]
    _t9 = parts(S_OFF_NONE, yaku_grad=True, yaku_drop_k=1.5, turn=9)["混一色"]
    _t15 = parts(S_OFF_NONE, yaku_grad=True, yaku_drop_k=1.5, turn=15)["混一色"]
    #: 「早巡可做」：0~3 巡时剩余巡数（17.5 / 14.5）都盖得住 14 巡，不罚。
    check("早巡（0 / 3 巡）d=4 仍算可做",
          (round(_t0, 6), round(_t3, 6)),
          (round(_without, 6), round(_without, 6)))
    check("晚巡同一个 d 一路掉下来", _t0 > _t9 > _t15, True)
    check("  15 巡时只剩不到一成", _t15 < _t0 * 0.1, True)
    #: 已经做成的牌（d=0）不受巡目影响——不需要再摸牌，时间够不够都无所谓。
    _done0 = parts(S_HS, yaku_grad=True, yaku_drop_k=1.5, turn=0)["混一色"]
    _done15 = parts(S_HS, yaku_grad=True, yaku_drop_k=1.5, turn=15)["混一色"]
    check("已经做成的混一色不受巡目影响", round(_done0, 6), round(_done15, 6))

    print("\n── yaku_grad 扩充：混全带 / 混老头 / 三色同刻 / 三暗刻 / 平和 ──")

    #: 2026-12-10 17:5x，用户：「在当前役组下的 grad 已经没有太多问题，请扩充
    #: 其他役种」。选这 5 项的依据是 `牌谱/yaku_calib.npz`（1,085,888 个决策点）
    #: 里「分值 ÷ 最高桶成役率」——虚高最严重的五个：
    #:
    #: | 项 | 分值 | 最高桶成役率 | 虚高程度 |
    #: |---|---|---|---|
    #: | 混老头 | 3.0 | **0.00%** | ∞（5,205 个样本一个没做成） |
    #: | 三色同刻 | 3.0 | 0.72% | 417 |
    #: | 混全带 | 3.5 | 1.01% | 347 |
    #: | 三暗刻 | 2.5 | 2.85% | 88 |
    #: | 平和 | 2.0 | 21.35% | 形状健康，病在进度门禁 |
    #:
    #: 断幺 / 役牌 / 三色 / 一通 / 七对子 那 5 项单调，走 `yaku_prob`，不在这里。

    # ── 混全带 / 纯全带 ──
    #: `_yao_groups` = 1（123m）+ 0.5（79p 嵌张）+ 0.5（79s 嵌张）= 2.0，进度 2/4。
    #: 2026-12-12 之前是 3.0：`123m` 下面的 `12m` / `13m` 又各算 0.5，一组已经
    #: 成形的顺子被记了两遍（修法见 `_yao_groups`）。
    S_CH = "1m 2m 3m 1p 4p 7p 1s 4s 7s 9m 9p 9s E"
    _old = parts(S_CH)["混全带"]
    _new = parts(S_CH, yaku_grad=True)["混全带"]
    near("老版混全带 = 3.5 × 2/4", _old, 3.5 * 0.5, 1e-9)
    #: **2026-12-15 新算法**：123m +3.0、79p +1.7、79s +1.7 = 6.4，没有 1/9 对子
    #: ×0.8 → 总分 5.12，prog = 5.12/12，`3.5 × prog²`。
    near("新算法混全带 = 3.5 × (5.12/12)²", _new, 3.5 * (5.12 / 12) ** 2, 1e-9)
    check("grad：非零不变、值变小（水滴，不是门禁）",
          (_new > 0) and (_new < _old), True)
    #: 纯全带是混全带的上位，按比例跟着缩——不是独立一项。
    S_CH_J = "1m 2m 3m 1p 4p 7p 1s 4s 7s 9m 9p 9s 5s"
    near("老版：纯全带 = 3.5 × 2/4 × (2.5/3.5)",
         parts(S_CH_J)["纯全带"], 2.5 * 0.5, 1e-9)
    #: 这张 S_CH_J 把 E 换成 5s，s 门多了 4s5s 搭子（0 分、×0.9）：总分 6.4×0.9×0.8=4.608。
    near("新算法：纯全带走共通项总分（含 45s 搭子 ×0.9）→ 2.5 × (4.608/12)²",
         parts(S_CH_J, yaku_grad=True)["纯全带"], 2.5 * (4.608 / 12) ** 2, 1e-9)

    #: **一处顺子只算一次**（2026-12-12）。`1p2p3p` 修复前同时命中 `12` 和
    #: `13` 两个子搭子，一组顺子被算成 2.0 组——而混全带的进度是
    #: `groups / need` 再过 `_drop` 平方，虚高的一倍直接变成分数。
    near("一段 123p 只算 1 组（子搭子不重复）",
         _yao_groups(counts_of([to_id(x) for x in
                                "1p 2p 3p 5m 5m 6s 6s 7s 7s".split()])),
         1.0, 1e-9)

    #: **中张刻子一票否决**（2026-12-12）。`555p` 占着一组面子却永远带不了
    #: 幺九，而混全带要求「每一组都带」——这手是死的，不是「进度低」。
    #: 用户在原话里点破的正是这一条：`666p` 摆在手牌里，`yaku_parts` 却仍然
    #: 按「有几组带幺九」给分，把「拆掉 555m 打 5m」顶到了第一位。
    _dead = parts("1m 2m 3m 7m 8m 9m 5p 5p 5p 1p 1p 9p 9p")
    check("5p 刻子（4~6 中张）→ 混全带 0", _dead["混全带"], 0.0)

    #: **2026-12-15 用户把「手里中张刻子判死」的范围从 2~8 收窄到 4~6**：
    #: 4/5/6 仍死；2/3/7/8 不再判死（仍不算带幺组，`_yao_groups` 不给分）。
    for _rk in ("4m", "5p", "6s"):
        check(f"{_rk} 刻子 → 死", _chanta_dead(counts_of([to_id(_rk)] * 3)), True)
    for _rk in ("2m", "3p", "7s", "8m"):
        check(f"{_rk} 刻子 → 不死", _chanta_dead(counts_of([to_id(_rk)] * 3)), False)
    #: 222s 不死，但按「2/3/7/8 暗刻 ×0.35」扣：123m/789p/123s = 9.0，
    #: 9.0×0.35 = 3.15，没有幺九对子 ×0.8 → 2.52，prog = 2.52/12。
    near("2s 刻子不再一票否决（走 ×0.35 惩罚）",
         parts("1m 2m 3m 7p 8p 9p 1s 2s 3s 2s 2s 2s 5m", yaku_grad=True)["混全带"],
         3.5 * (2.52 / 12) ** 2, 1e-9)

    #: **进度门禁被换成水滴。** 老路径那道 `_OLD_CHANTA_PROGRESS_MIN = 0.34`
    #: 把 `prog < 0.34` 的手牌硬切成 0（2026-12-11 之前它是 `PotentialConfig`
    #: 字段 `chanta_progress_min`，因默认配置下完全不参与计算而删除）；这手牌「两张孤张幺九对子 + 一张字牌对子」，
    #: 幺九占比 7/13 过得了路线门禁，但 groups 只有 1.0 → prog 0.25。
    S_CH_LOW = "1m 4m 7m 1p 4p 7p 1s 4s 9s 9s E E P"
    check("老版：prog < 0.34 直接 0", parts(S_CH_LOW)["混全带"], 0.0)
    _low = parts(S_CH_LOW, yaku_grad=True)["混全带"]
    #: 新算法：9s 对子 +1.4、E 对子 +1.0 = 2.4，有幺九对子不乘 0.8，prog = 2.4/12。
    near("新算法：同样的手牌拿到 3.5 × (2.4/12)²", _low, 3.5 * (2.4 / 12) ** 2, 1e-9)

    #: **副露的带幺组要算进进度**（2026-12-15 修，待办 0f）。此前分子只数
    #: `counts13`（手牌）、分母 `need` 却已按副露缩小：两副带幺碰 + 7 张不带幺
    #: 的手牌进度本应是 (0 + 2)/2 = 1.0，修复前拿到 0 分。
    _YAO_MELDS = [{"kind": "pon", "tiles": [to_id("1m")] * 3},
                  {"kind": "pon", "tiles": [to_id("9s")] * 3}]
    #: 新算法：两组带幺碰 = 2.2 + 2.2；手牌 79p 坎张 +1.7；没有幺九对子 ×0.8
    #: → 6.1 × 0.8 = 4.88，prog = 4.88/12。
    near("副露两组带幺碰 + 手牌不带幺 → 4.88/12 的 prog²",
         parts("1p 4p 7p 9p 5s 5s 9s", melds=["1m 1m 1m", "9s 9s 9s"],
               n_melds=2, struct=_YAO_MELDS, yaku_grad=True)["混全带"],
         3.5 * (4.88 / 12) ** 2, 1e-9)
    #: 手牌 123p +3.0、78p 两面 +0.7、5s 对子 0 → 4.4 + 3.0 + 0.7 = 8.1，
    #: 没有幺九对子 ×0.8 → 6.48，prog = 0.54。
    near("同上 + 手牌自有一组带幺（123p）+ 78p 两面 → 6.48/12",
         parts("1p 2p 3p 7p 8p 5s 5s", melds=["1m 1m 1m", "9s 9s 9s"],
               n_melds=2, struct=_YAO_MELDS, yaku_grad=True)["混全带"],
         3.5 * (6.48 / 12) ** 2, 1e-9)
    #: 旧用例的手牌 456m + 456p 命中新算法的 345/456/567 顺子否决 → 0。
    check("手牌存在 456 顺子 → 新算法 0",
          parts("4m 5m 6m 4p 5p 6p 5s", melds=["1m 1m 1m", "9s 9s 9s"],
                n_melds=2, struct=_YAO_MELDS, yaku_grad=True)["混全带"], 0.0)
    #: 反向：不带幺的副露组是定型的不合格组，整条混全带已死（待办 0f）。
    _BAD_PON = [{"kind": "pon", "tiles": [to_id("5m")] * 3},
                {"kind": "pon", "tiles": [to_id("9s")] * 3}]
    check("副露碰了中张 5m → 混全带 0（即便手牌全是带幺组）",
          parts("1m 2m 3m 7p 8p 9p 5s", melds=["5m 5m 5m", "9s 9s 9s"],
                n_melds=2, struct=_BAD_PON, yaku_grad=True)["混全带"], 0.0)
    check("副露吃了 234m → 混全带 0",
          parts("1p 2p 3p 7s 8s 9s 5s 5s 9s 9s", melds=["2m 3m 4m"],
                n_melds=1, yaku_grad=True,
                struct=[{"kind": "chi", "tiles": [to_id("2m"), to_id("3m"),
                                                   to_id("4m")]}])["混全带"], 0.0)
    check("暗杠中张 5m → 混全带 0",
          parts("1p 2p 3p 7s 8s 9s 5s 5s 9s 9s", melds=["5m 5m 5m 5m"],
                n_melds=1, struct=[meld_struct("ankan", "5m", 4)],
                yaku_grad=True)["混全带"], 0.0)
    #: 防误杀：副露顺子里的 2m/3m 若并进平铺计数，会和手牌 22m 对子拼成
    #: 222m 被当成「中张刻子」。按结构化副露逐组判，123m 带幺，路没死。
    #: 吃 123m +3.0、789p +3.0、999s 暗刻 +3.6 = 9.6；没有幺九对子 ×0.8 = 7.68。
    near("吃 123m + 手牌 22m 对子 → 不误判死（7.68/12）",
         parts("2m 2m 7p 8p 9p 5s 5s 9s 9s 9s", melds=["1m 2m 3m"],
               n_melds=1, yaku_grad=True,
               struct=[{"kind": "chi", "tiles": [to_id("1m"), to_id("2m"),
                                                  to_id("3m")]}])["混全带"],
         3.5 * (7.68 / 12) ** 2, 1e-9)

    # ── 混全带新算法（2026-12-15，用户定稿）───────────────────────────────
    print("\n【混全带新算法：互斥拆组打分 + 倍率，prog = min(1, 总分/12)】")
    _E = to_id("E")
    #: 四项 1/9 暗刻 4×3.6=14.4；没有幺九对子 ×0.8 → 11.52。
    near("四组 1/9 暗刻 → 14.4×0.8=11.52",
         parts("1m 1m 1m 9p 9p 9p 1s 1s 1s 9s 9s 9s E", yaku_grad=True)["混全带"],
         3.5 * (11.52 / 12) ** 2, 1e-9)
    #: EEE 役牌暗刻 3.0、WWW 客风暗刻 2.5、SS 客风对子 0.4、123m 3.0、78p 两面 0.7 = 9.6。
    near("字牌项：役牌暗刻/客风暗刻/客风对子 + 123m + 78p → 9.6",
         parts("E E E W W W S S 1m 2m 3m 7p 8p", yaku_grad=True)["混全带"],
         3.5 * (9.6 / 12) ** 2, 1e-9)
    #: 1122 → 两个 12 边张 3.4 > 两个对子 1.4；加 123p/789p/123s=9 → 12.4，×0.8=9.92。
    near("1122m 拆两个 12 边张（3.4）而不是两个对子",
         parts("1m 1m 2m 2m 1p 2p 3p 7p 8p 9p 1s 2s 3s", yaku_grad=True)["混全带"],
         3.5 * (9.92 / 12) ** 2, 1e-9)
    #: 11123 → 11+123（1.4+3.0=4.4）> 111+23（3.6+0.7=4.3）；123p/789p=6、99s=1.4 → 11.8。
    near("11123m 取 11+123（4.4）而不是 111+23（4.3）",
         _chanta_new_total(counts_of([to_id(x) for x in
             "1m 1m 1m 2m 3m 1p 2p 3p 7p 8p 9p 9s 9s".split()]), [], _E, _E),
         11.8, 1e-9)
    #: 234 顺子 ×0.35：234m=0 + 789m=3 + 123p=3 + 111s=3.6 → 9.6×0.8×0.35=2.688。
    near("234 顺子 ×0.35 → 9.6×0.8×0.35=2.688",
         _chanta_new_total(counts_of([to_id(x) for x in
             "2m 3m 4m 7m 8m 9m 1p 2p 3p 1s 1s 1s 5p".split()]), [], _E, _E),
         2.688, 1e-9)
    near("678 顺子 ×0.35 → 3.5×(2.688/12)²",
         parts("6m 7m 8m 1m 2m 3m 7p 8p 9p 1s 1s 1s 5p", yaku_grad=True)["混全带"],
         3.5 * (2.688 / 12) ** 2, 1e-9)
    for _spec in ("3m 4m 5m 1p 2p 3p 7p 8p 9p 1s 1s 1s 9s",
                  "4m 5m 6m 1p 2p 3p 7p 8p 9p 1s 1s 1s 9s",
                  "5m 6m 7m 1p 2p 3p 7p 8p 9p 1s 1s 1s 9s"):
        check(f"新否决：{_spec[:5]} 顺子 → 死",
              parts(_spec, yaku_grad=True)["混全带"], 0.0)
    check("新否决：手牌 4~6 暗刻 → 死",
          parts("5m 5m 5m 1p 2p 3p 7p 8p 9p 1s 1s 1s 9s", yaku_grad=True)["混全带"], 0.0)
    #: 宝牌 / 赤牌倍率：模板 T 无信息时 = 12（四组 123/789）+ 5p 单张，无对子 ×0.8 → 9.6。
    _T = "1m 2m 3m 7m 8m 9m 1p 2p 3p 7s 8s 9s 5p"
    near("无宝牌基准：12×0.8=9.6", parts(_T, yaku_grad=True)["混全带"],
         3.5 * (9.6 / 12) ** 2, 1e-9)
    near("宝牌 9m（幺九 ×1.2，且 789m 顺子含宝牌 ×1.25）→ 14.4 顶满",
         parts(_T, yaku_grad=True, chanta_dora=to_id("9m"))["混全带"], 3.5, 1e-9)
    near("宝牌 2m：只触发 123m 顺子 ×1.25 → 12 顶满",
         parts(_T, yaku_grad=True, chanta_dora=to_id("2m"))["混全带"], 3.5, 1e-9)
    near("宝牌 5p（4~6 ×0.8）→ 7.68",
         parts(_T, yaku_grad=True, chanta_dora=to_id("5p"))["混全带"],
         3.5 * (7.68 / 12) ** 2, 1e-9)
    near("宝牌 E（字牌 ×1.2）→ 11.52",
         parts(_T, yaku_grad=True, chanta_dora=to_id("E"))["混全带"],
         3.5 * (11.52 / 12) ** 2, 1e-9)
    near("手牌有赤五 ×0.8 → 7.68",
         parts(_T, yaku_grad=True, hand_red_kinds={to_id("5p")})["混全带"],
         3.5 * (7.68 / 12) ** 2, 1e-9)
    #: 45p 搭子含 4~6 → ×0.9：123m/789m/789s=9，无对子 ×0.8 → 9×0.9×0.8=6.48。
    near("45p 搭子含 4~6 → ×0.9：9×0.9×0.8=6.48",
         parts("1m 2m 3m 7m 8m 9m 1p 4p 5p 7s 8s 9s 9s", yaku_grad=True)["混全带"],
         3.5 * (6.48 / 12) ** 2, 1e-9)
    #: 暗杠 9m 算暗刻 +3.6（不是明刻 2.2）：123p/789p/123s=9，9+3.6=12.6，×0.8=10.08。
    _ANK9 = [{"kind": "ankan", "tiles": [to_id("9m")] * 4}]
    near("暗杠 9m = 暗刻 +3.6 → (9+3.6)×0.8=10.08",
         parts("1p 2p 3p 7p 8p 9p 1s 2s 3s 5s", melds=["9m 9m 9m 9m"], n_melds=1,
               struct=_ANK9, yaku_grad=True)["混全带"], 3.5 * (10.08 / 12) ** 2, 1e-9)
    #: **暗杠是特例：2~8 数牌暗杠一律否决**（用户 2026-12-15 定；不走 ×0.35）。
    for _rk in ("2m", "3m", "4m", "5m", "6p", "7p", "8s"):
        check(f"暗杠 {_rk} → 混全带 0（2~8 特例否决）",
              parts("1p 2p 3p 7p 8p 9p 1s 2s 3s 5s",
                    melds=[f"{_rk} {_rk} {_rk} {_rk}"], n_melds=1,
                    struct=[{"kind": "ankan", "tiles": [to_id(_rk)] * 4}],
                    yaku_grad=True)["混全带"], 0.0)
    check("暗杠 1m 仍按暗刻计分（不判死）",
          _chanta_new_dead(counts_of([to_id(x) for x in
              "1p 2p 3p 7p 8p 9p 1s 2s 3s 5s".split()]),
              [{"kind": "ankan", "tiles": [to_id("1m")] * 4}]), False)
    check("字牌暗杠不判死（按役牌/客风暗刻计）",
          _chanta_new_dead(counts_of([to_id(x) for x in
              "1p 2p 3p 7p 8p 9p 1s 2s 3s 5s".split()]),
              [{"kind": "ankan", "tiles": [to_id("E")] * 4}]), False)
    near("暗杠 E（役牌暗刻 +3.0）：(9+3.0)×0.8=9.6",
         parts("1p 2p 3p 7p 8p 9p 1s 2s 3s 5s", melds=["E E E E"], n_melds=1,
               struct=[{"kind": "ankan", "tiles": [to_id("E")] * 4}],
               yaku_grad=True)["混全带"], 3.5 * (9.6 / 12) ** 2, 1e-9)
    #: 1111m 取 111+单张（完整面子优先），不把第 3 张当对子；没有幺九对子 ×0.8。
    near("1111m 按 111+单张，不额外算对子 → 14.4×0.8=11.52",
         parts("1m 1m 1m 1m 9m 9m 9m 1p 1p 1p 9p 9p 9p", yaku_grad=True)["混全带"],
         3.5 * (11.52 / 12) ** 2, 1e-9)

    # ── 混老头 ──
    #: 用户 17:5x：「考虑三对起赋分，清老头同」。混老头要 4 组幺九刻子 + 1 个
    #: 雀头，手里连三组对子都没有就是另一手牌，不该拿到这条路的分数。
    #: 老版 `1 − 中张占比` 在门禁内恒 ≥ 0.75，等于过门禁就白拿三大半。
    S_HR_FULL = "1m 1m 1m 9p 9p 9p 1s 1s 9s 9s E E P"       # 幺九字牌 5 组
    S_HR_PAIR = "1m 1m 9p 9p 1s 1s 9s 9s E E P P 2m"         # 6 组 + 1 张中张
    S_HR_2 = "1m 1m 9p 9p 1s 4s 7s E P 9s 1p 2m F"           # 只有 2 组
    _full_old = parts(S_HR_FULL)["混老头"]
    _pair_old = parts(S_HR_PAIR)["混老头"]
    near("老版：三个刻子的全幺九 = 3.0（中张 0）", _full_old, 3.0, 1e-9)
    near("老版：六个对子 + 一张中张 = 3.0 × 12/13",
         _pair_old, 3.0 * 12 / 13, 1e-9)
    _full_new = parts(S_HR_FULL, yaku_grad=True)["混老头"]
    _pair_new = parts(S_HR_PAIR, yaku_grad=True)["混老头"]
    #: 进度是 `(刻子 + 0.35 × 对子) / (need + 1)`（用户 18:1x 定的公式）。
    #: `S_HR_FULL`：2 刻（1m / 9p）+ 3 对（1s / 9s / E）→ (2+1.05)/5 = 0.61。
    #: 2026-12-14 组点加和口径：2 刻 + 3 对 + 1 散张 = 40+15+1 = 56 点，
    #: 5 组 → ×1.8 = 100.8/85 = 1.19 → clamp 1.0。
    near("grad：2 刻 3 对 → 4 组以上 ×1.8 顶满", _full_new, 3.0, 1e-9)
    #: `S_HR_PAIR`：0 刻 + 6 对 → 0.35×6/5 = 0.42，再乘「无中张」12/13。
    #: `S_HR_PAIR`：6 对 × 5 = 30 点（2m 是中张、不在幺九字牌集合里），
    #: 6 组 → ×1.8 = 54/85，平方后 × 3.0；孤张 2m 不扣中张阻力。
    near("grad：6 对 → (30×1.8/85)²",
         _pair_new, 3.0 * ((6 * 5) * 1.8 / 85) ** 2, 1e-9)
    #: **三对起赋分**：2 组 < 门槛 → 0 分（老版过门禁就给了 2.31）。
    near("老版：2 组的手牌仍然拿到 3.0 × 10/13", parts(S_HR_2)["混老头"],
         3.0 * 10 / 13, 1e-9)
    check("grad：不到 3 组 → 0 分",
          parts(S_HR_2, yaku_grad=True)["混老头"], 0.0)

    # ── 清老头 / 字一色 / 绿一色（新增役种）──
    #: 用户 2026-12-10 18:0x：「绿一色、字一色加入，判定方式类似于清老头，符合
    #: 标准的 3 对或以上赋分」。三项共用「三对起 + 组数 / 5」，差别只在门禁和分子。
    S_CR = "1m 1m 1m 9m 9m 9m 1p 1p 9p 9p 1s 1s 9s"        # 清老头：全幺九
    S_CR_Z = "1m 1m 1m 9m 9m 9m 1p 1p 9p 9p 1s 1s E"        # 清老头 + 一张字牌
    near("清老头：2 刻 3 对 → 12 × 0.61",
         parts(S_CR)["清老头"], 12.0 * 0.61, 1e-9)
    #: `S_CR`：2 刻 + 3 对 + 1 张 9s = 56 点，5 组 → 100.8/85 → clamp 1.0。
    near("grad：2 刻 3 对 → 顶满", parts(S_CR, yaku_grad=True)["清老头"],
         12.0, 1e-9)
    check("老路径：带字牌 → 清老头 0（门禁版）", parts(S_CR_Z)["清老头"], 0.0)
    _crz = parts(S_CR_Z, yaku_grad=True)["清老头"]
    check("grad：带 1 张字牌被压但不归零", _crz > 0.0, True)
    #: 1 张孤张字牌 → `_honor_cost = 1.0` → `0.61 / 1.5`，再平方。
    #: `S_CR_Z`：1s 1s 是对子、E 不在 `_YAOCHU_NUM` → 55 点，5 组 → 99/85；
    #: 再除 `1 + 0.5 × _honor_cost(E 孤张)` = 1.5。
    near("  精确值 12 × (99/85/1.5)²", _crz,
         12.0 * ((55 * 1.8 / 85) / 1.5) ** 2, 1e-9)

    S_TSU = "E E E S S S W W W N N P P"                      # 字一色：全字牌
    S_TSU_N = "E E S S W W N N P P 5m 5p 7p"                 # 5 组 + 3 张数牌
    near("字一色：3 刻 2 对 = 0.74 → 12 × 0.74",
         parts(S_TSU)["字一色"], 12.0 * 0.74, 1e-9)
    #: 3 刻 + 2 对 = 70 点，5 组 → 126/85 → clamp 1.0。
    near("  grad：3 刻 2 对 → 顶满", parts(S_TSU, yaku_grad=True)["字一色"],
         12.0, 1e-9)
    check("老路径：带数牌 → 字一色 0（门禁版）", parts(S_TSU_N)["字一色"], 0.0)
    _tn = parts(S_TSU_N, yaku_grad=True)["字一色"]
    check("grad：带 3 张数牌被压但不归零", _tn > 0.0, True)
    #: 5 对 = 25 点，5 组 → 45/85；3 张数牌都是孤张，不扣中张阻力。
    near("  精确值 12 × (25×1.8/85)²", _tn,
         12.0 * ((5 * 5) * 1.8 / 85) ** 2, 1e-9)
    #: **字一色的手牌必然满足混老头**，两条路叠加（同清老头 ↔ 混老头）。
    check("  同一手同时拿到混老头（全字牌 ⊂ 全幺九字牌）",
          parts(S_TSU, yaku_grad=True)["混老头"] > 0.0, True)

    S_RYU = "2s 2s 2s 3s 3s 3s 4s 4s 4s 6s 6s 6s F"         # 绿一色：全绿
    S_RYU_N = "2s 2s 2s 3s 3s 3s 4s 4s 4s 6s 6s 6s 5s"      # 带一张 5s
    near("绿一色：全绿 4 组 → 12 × 4/5", parts(S_RYU)["绿一色"], 9.6, 1e-9)
    #: 234s 是顺子（每组 20，共 3 组 = 60）+ 666s 刻 20 + 发单张 1 = 81/85。
    near("grad：3 组顺子 + 1 刻 + 1 单 → (81/85)²",
         parts(S_RYU, yaku_grad=True)["绿一色"], 12.0 * (81 / 85) ** 2, 1e-9)
    check("老路径：带 5s → 绿一色 0（门禁版）", parts(S_RYU_N)["绿一色"], 0.0)
    _ry = parts(S_RYU_N, yaku_grad=True)["绿一色"]
    check("grad：带一张非绿牌被压但不归零", _ry > 0.0, True)

    # ── 小四喜 / 大四喜（新增，走档位）──
    S_SSS = "E E E S S S W W W N N 5m 5p"                    # 三刻一对
    S_SS3 = "E E E S S S W W W N 5m 5p 7p"                   # 三刻无对
    S_DSS = "E E E S S S W W W N N N 5m"                      # 四刻
    near("小四喜：三刻一对 → 12.0", parts(S_SSS)["小四喜"], 12.0, 1e-9)
    near("小四喜：三刻无对 → 12 × 0.7", parts(S_SS3)["小四喜"], 8.4, 1e-9)
    #: 2026-12-14 大四喜与小四喜档位共线、不新增项：四刻齐 + 四风各 ≥2 张
    #: → 小四喜满档 × 1.1（clamp 到 1.0），`大四喜` 键恒 0。
    near("大四喜：四刻 → 记在小四喜上，12.0", parts(S_DSS)["小四喜"], 12.0, 1e-9)
    check("  大四喜键不再单独给分", parts(S_DSS)["大四喜"], 0.0)
    #: **大四喜和小四喜互斥**（同一条路的上下档，不像混一色 ↔ 清一色那样叠加）。
    check("四刻时小四喜仍然给满（档位共线）", parts(S_DSS)["小四喜"] > 0, True)

    # ── 三色同刻 ──
    S_SD2 = "2m 2m 2m 2p 2p 2p 1s 4s 7s 3m 5m 8m E"
    S_SD3 = "2m 2m 2m 2p 2p 2p 2s 2s 2s 1m 5m 9m E"
    S_SD1 = "2m 2m 2m 2p 2p 2s 2s 1m 5m 9m 1p 5p 7s"
    near("两门同刻 = 60/90", parts(S_SD2)["三色同刻"], 3.0 * 60 / 90, 1e-9)
    #: **两门齐那一档不动**——它离成役只差一门，压它等于改档位语义。
    near("grad：两门同刻仍是 60/90（档位不再由 `_drop` 压）",
         parts(S_SD2, yaku_grad=True)["三色同刻"], 3.0 * 60 / 90, 1e-9)
    near("grad：三门齐拿满分 3.0",
         parts(S_SD3, yaku_grad=True)["三色同刻"], 3.0, 1e-9)
    #: **只压最远那一档**（一门刻子 + 另两门各一对）。
    #: 2026-12-14 起三档合并成一条加和：30 + 6 + 6 = 42/90，不再有 `_drop` 压档。
    near("一门刻 + 两对 = 42/90", parts(S_SD1)["三色同刻"], 3.0 * 42 / 90, 1e-9)
    near("grad：同一条加和（不再压最远档）",
         parts(S_SD1, yaku_grad=True)["三色同刻"], 3.0 * 42 / 90, 1e-9)

    # ── 三暗刻 ──
    S_AT2 = "1m 1m 1m 5p 5p 5p 2s 3s 4s 7m 8m 9m E"
    S_AT1 = "1m 1m 1m 5p 6p 7p 2s 3s 4s 7m 8m 9m E"
    near("老版：两个暗刻 = 2.5 × 2/3", parts(S_AT2)["三暗刻"],
         2.5 * 2 / 3, 1e-9)
    near("grad：两个暗刻 = 2.5 × (2/3)²", parts(S_AT2, yaku_grad=True)["三暗刻"],
         2.5 * (2 / 3) ** 2, 1e-9)
    near("grad：一个暗刻 = 2.5 × (1/3)²", parts(S_AT1, yaku_grad=True)["三暗刻"],
         2.5 * (1 / 3) ** 2, 1e-9)
    check("grad：一个暗刻被压得比两个狠",
          parts(S_AT1, yaku_grad=True)["三暗刻"]
          < parts(S_AT2, yaku_grad=True)["三暗刻"], True)

    # ── 四暗刻 ──
    #: 用户 17:5x：「三暗刻/四暗刻按进度」。老版是固定两档（三刻 0.35 / 四刻 1.0），
    #: grad 版改成 `暗刻数 / 4`——三刻 0.75、四刻 1.0。门禁 `dark >= 3` 保留：
    #: 两个暗刻离四暗刻还差两次自摸。
    S_AT_3D = "1m 1m 1m 5p 5p 5p 2s 2s 2s 7m 8m E E"
    S_AT_4D = "1m 1m 1m 5p 5p 5p 2s 2s 2s 7m 7m 7m E"
    near("老版：三个暗刻 = 12 × 0.35", parts(S_AT_3D)["四暗刻"], 4.2, 1e-9)
    near("grad：三个暗刻 = 12 × 3/4",
         parts(S_AT_3D, yaku_grad=True)["四暗刻"], 9.0, 1e-9)
    near("grad：四个暗刻 = 12（满）",
         parts(S_AT_4D, yaku_grad=True)["四暗刻"], 12.0, 1e-9)

    # ── 平和 ──
    #: `_OLD_HEIPING_PROGRESS_MIN = 0.50`（原 `PotentialConfig` 字段
    #: `heiping_progress_min`，2026-12-11 删除）把「往顺子路线走、但中张搭子还
    #: 不够一半」的手牌判 0，而那些正是两向听的正常牌。
    S_HP_LO = "2m 3m 1p 4p 7p 1s 4s 7s 9m 9p 9s 5p 8p"
    check("老版：搭子分不到 need 一半 → 0", parts(S_HP_LO)["平和"], 0.0)
    _hp = parts(S_HP_LO, yaku_grad=True)["平和"]
    #: **不压缩**，只拆门禁：值就是 `2.0 × prog`，和线性口径逐位相同。
    check("grad：同样的手牌拿到方向分（不压缩）", (0.0 < _hp < 2.0), True)
    #: **三道结构门禁也换成了乘性阻力**（用户 18:0x）。有刻子的手牌不再判 0，
    #: 而是被 `1 + 1.5 × 刻子数` 压下去——「没有刻子」是**和牌时**的条件，做牌
    #: 途中手里的刻子可以拆，不该等于「这手牌没在走顺子路线」。
    S_HP_TRI = "1m 1m 1m 2p 3p 4p 5s 6s 7s 8s 9s 2m 3m"
    _tri = parts(S_HP_TRI, yaku_grad=True)["平和"]
    check("grad：有刻子被重压（但不归零）", 0.0 < _tri < 0.6, True)
    check("  老路径仍然是 0（门禁版）", parts(S_HP_TRI)["平和"], 0.0)

    print("\n── yaku_prob：5 项按真实成役率换刻度 ──")

    #: 依据：`probe_yaku_calib.py` 里唯一**单调且有区分度**的 5 项（断幺 / 役牌 /
    #: 三色 / 一通 / 七对子）。它们的进度函数是对的，只有刻度是拍的——老算法把
    #: 「完成度 2 分」当「完成度 4 分」的一半，数据说那是 0.16% 对 24.1%。
    #:
    #: `_PROB_B` 让**新分值的均值 = 老均值**，所以量级不变、下游的
    #: `potential_pts_per_point` / `Weights.yaku` 不用跟着重调；变的是分布。
    from mjbot.potential import _prob_score

    S_DY_LO = "1m 4m 7m 1p 4p 7p 1s 4s 7s 2m 5p 8s E"      # 断幺散牌
    S_DY_HI = "2m 3m 4m 5m 6m 7m 3p 4p 5p 6s 7s 8s 8s"     # 断幺听牌
    S_YK3 = "C C C 2m 3m 4m 5p 6p 7p 3s 4s 5s E"            # 役牌刻子

    #: **这一组必须用生产分值。** `_PROB_CURVE` 的 x 轴是按生产分值 dump 的
    #: （`danyao_a=1.538` / `yakuhai_triplet=4.135` / `sanshoku=3.556` /
    #: `ittsu=3.588` / `chiitoi=4.684`，见 0.9.129），而 `_TEST_SCORES` 钉的是
    #: 0.9.129 **之前**的旧值。拿旧分值去查按新刻度生成的曲线，raw 会整体偏小
    #: 1/1.538，落点全错——2026-12-11 重拟曲线后这几条就红了，红的原因跟曲线无关。
    #: **2026-12-14 晚** x 轴又整体 ÷ `_PROB_XMAX` 变成 0~1；`_prob_pct` 入口仍收
    #: 旧分值（内部除分母），所以这组仍必须用生产分值。
    _PROD = dict(danyao_a=1.538, yakuhai_triplet=4.135, yakuhai_pair=2.274,
                 yakuhai_single=0.517, sanshoku=3.556, ittsu=3.588,
                 chiitoi=4.684)

    check("默认关：断幺还是老公式（散牌 0.84，`danyao_a=1.0`）",
          round(parts(S_DY_LO, danyao_a=1.0)["断幺"], 4), 0.84)
    check("prob：断幺散牌被压低",
          parts(S_DY_LO, yaku_prob=True, **_PROD)["断幺"]
          < parts(S_DY_LO, **_PROD)["断幺"], True)
    check("prob：断幺听牌被放大",
          parts(S_DY_HI, yaku_prob=True, **_PROD)["断幺"]
          > parts(S_DY_HI, **_PROD)["断幺"], True)
    check("prob：役牌刻子被放大",
          parts(S_YK3, yaku_prob=True, **_PROD)["役牌"]
          > parts(S_YK3, **_PROD)["役牌"], True)
    #: **进度 0 必须仍然是 0 分。** 曲线存的是 `P(x) − P(0)`，就是为了这个——
    #: 不减的话每手牌都白拿一点底分，那正是 `对对和` 原来的病。
    check("prob：没有役牌时仍然是 0",
          parts("1m 2m 3m 4p 5p 6p 7s 8s 9s 2m 3m 4s 5s",
                yaku_prob=True)["役牌"], 0.0)
    #: 曲线必须单调——概率随进度不降是硬约束，PAVA 就是为它做的。
    _pts = [i * 0.4 for i in range(11)]
    for _k in ("断幺", "役牌", "七对子"):
        _vs = [_prob_score(_k, p) for p in _pts]
        check(f"prob：`{_k}` 曲线单调",
              all(a <= b + 1e-12 for a, b in zip(_vs, _vs[1:])), True)
    #: **混全带的门禁不能跟着换刻度的量纲走。** 那条门禁原来写的是
    #: `out["断幺"] < 2.0`；断幺换刻度之后这个阈值就失去意义了（新值整体尺度
    #: 不同），所以改成用未换刻度的 `danyao_raw`。这里造一手「断幺 raw 高、
    #: 但幺九也多」的牌，验证两种配置下混全带都不给分。
    S_MIXED = "1m 1m 2m 3m 7m 8m 9m 1p 1p 2p 3p E E"
    check("换刻度不影响混全带的门禁判定",
          (parts(S_MIXED, yaku_prob=True)["混全带"] > 0)
          == (parts(S_MIXED)["混全带"] > 0), True)

    print("\n── yaku_jitter_seed：标定误差敏感度探针 ──")

    #: 这组开关**不参与任何默认路径**（`seed=0` 就是原样返回）。它存在的唯一
    #: 目的是回答「19 项役分值标定到多准才有意义」——人类牌谱只能定这些分值的
    #: 相对排序、定不了刻度，所以「整体人类标定」没有可行解；先量出「标不准会
    #: 掉多少分」，这个开放问题才可能被消解掉。
    from dataclasses import fields as _dcfields

    import mjbot.potential as _pot

    def _v(spec, **kw):
        _hand = counts_of([to_id(x) for x in spec.split()])
        #: **扰动探针必须在老分值路径下跑**（`yaku_pph = 0`）。开着新公式时
        #: 分值要过 P 曲线，低段是平台（混一色 x < 0.1077 全是 0）、上界会
        #: clamp（混一色 x 上界 6.0191 < 满分 `honitsu = 6.926`），扰动被吞掉
        #: 是曲线的性质，不是 `_JITTER_FIELDS` 漏项。
        kw.setdefault("yaku_pph", 0.0)
        return _pot.yaku_parts(_hand, cfg=PotentialConfig(**kw))

    _S1 = "1m 2m 3m 4m 5m 6m 7m 8m 9m 2m 3m S S"      # 混一色
    _S2 = "2m 3m 4m 5p 6p 7p 3s 4s 5s 6m 7m 8m 8s"    # 断幺 / 三色 / 平和

    check("seed=0 与默认逐位相同", _v(_S1, yaku_jitter_seed=0), _v(_S1))
    check("amp=0 等于不扰动", _v(_S1, yaku_jitter_seed=7, yaku_jitter_amp=0.0),
          _v(_S1))
    #: 因子必须是 seed 的**纯函数**：`yaku_parts` 一次决策要调几十次，因子每次
    #: 都变的话测到的是「每手随机噪声」，不是「一组标定偏了」。
    check("同 seed 两次逐位相同", _v(_S1, yaku_jitter_seed=7),
          _v(_S1, yaku_jitter_seed=7))
    check("不同 seed 结果不同",
          _v(_S1, yaku_jitter_seed=7) != _v(_S1, yaku_jitter_seed=8), True)
    #: 扰动不许泄漏到全局配置——`cfg=` 传进来的那份是拷贝，`current()` 得原样。
    check("扰动不污染 current()",
          _pot.current().yaku_jitter_seed, 0)

    _real = {f.name for f in _dcfields(PotentialConfig)}
    check("_JITTER_FIELDS 里全是真字段（防拼错）",
          [x for x in _pot._JITTER_FIELDS if x not in _real], [])
    #: **加新役时忘了往 `_JITTER_FIELDS` 补**，扰动实验会静悄悄漏项、结论偏乐观。
    #: 这里用「触发了的每一项都必须变」代抓：因子恒 ≠ 1，所以非零项必然变。
    for _spec, _tag in ((_S1, "混一色"), (_S2, "断幺/三色")):
        _a, _b = _v(_spec), _v(_spec, yaku_jitter_seed=7)
        _stuck = [k for k in _a if _a[k] and _b[k] == _a[k]]
        check(f"{_tag} 手牌：所有非零项都变了（漏补 _JITTER_FIELDS？）",
              _stuck, [])
    _f = dict(_pot._jitter_factors(7, 0.3))
    check("因子个数与字段数一致", len(_f), len(_pot._JITTER_FIELDS))
    check("因子落在 exp(±0.3) 内",
          all(0.74 < x < 1.36 for x in _f.values()), True)
    #: 乘性扰动要左右对称，均值该贴着 1 附近；偏得远说明写成了 `1±amp` 的加法版
    check("因子均值贴近 1（乘性对称）",
          abs(sum(_f.values()) / len(_f) - 1.0) < 0.35, True)

    # ── 三套役种数据的一致性（2026-12-10 20:5x 补）────────────────────
    #:
    #: **为什么要有这一段**：役种信息现在散在三个地方，各自服务一件事——
    #:
    #:     `YAKU_KEYS`        24 项的名字与**顺序**（`yaku_split` 元组的契约）
    #:     `_YAKU_HAN`        14 项的真实番数（`han_split` 用它算丢番 / 剩番）
    #:     `PotentialConfig`  24 项的分值（标定参数，会随数据变）
    #:
    #: 它们之间**没有代码级依赖**：加一个役、换一个顺序、拼错一个字段名，
    #: 另外两处都不会报错。而 `DiscardOption.yaku_split` 是 24 元组，
    #: `artifacts/fit_yaku_split.py` 按列对齐读它——顺序错了就是静默算错。
    print("\n── 三套役种数据的一致性 ──")

    _probe = counts_of([to_id(x) for x in
                        "1m 2m 3m 4m 5m 6m 7m 8m 9m 2m 3m S S".split()])
    _keys = list(_pot.yaku_parts(_probe).keys())
    #: `potential.py` 里 `YAKU_KEYS` 的注释写着「`tests/test_potential.py`
    #: 有一条钉住『`yaku_parts` 的键与它逐字一致』」。**那条以前并不存在**
    #: （2026-12-10 20:5x 查实），这里补上——注释承诺的东西必须能执行，
    #: 否则它只是句好话，而下一轮加役的人会相信它。
    check("`yaku_parts` 的键与 `YAKU_KEYS` 逐字同序",
          _keys, list(_pot.YAKU_KEYS))
    #: **上一条其实抓不到「顺序改了」**：`yaku_parts` 的返回值是用
    #: `dict.fromkeys(YAKU_KEYS)` 建的，改了常量两边会一起变。它只能抓
    #: 「函数体里又被改回一份硬编码字典」那一种漂。真要钉住顺序得**硬抄一遍**：
    #: `DiscardOption.yaku_split` 是 24 元组、`fit_yaku_split.py` 按列对齐读，
    #: 顺序一变，之前拟合的 npz 列就全错位——而这不会报任何错。
    check("`YAKU_KEYS` 的字面顺序（`yaku_split` 的线上契约）",
          list(_pot.YAKU_KEYS),
          ["断幺", "役牌", "混一色", "清一色",
           "对对和", "三色", "一通", "混全带",
           "纯全带", "七对子", "小三元", "一杯口",
           "平和", "混老头", "三色同刻", "三暗刻",
           "四暗刻", "国士", "大三元",
           "清老头", "小四喜", "大四喜",
           "字一色", "绿一色", "九莲宝灯"])
    check("键数是 25（`yaku_split` 元组的长度；九莲宝灯追加在末尾）", len(_keys), 25)
    check("`YAKU_KEYS` 里没有重复项",
          len(set(_pot.YAKU_KEYS)), len(_pot.YAKU_KEYS))

    _real_fields = {f.name for f in _dcfields(PotentialConfig)}
    check("`_YAKU_HAN` 引用的字段都真实存在（防改名漏改）",
          [f for _n, f, *_ in _pot._YAKU_HAN if f not in _real_fields], [])
    #: `_YAKU_HAN` 的役名必须在 `YAKU_KEYS` 里，否则 `han_split` 读不到那项、
    #: 静默按 0 算——「丢几番」凭空少一项，而且不会报任何错。
    check("`_YAKU_HAN` 的役名都在 `YAKU_KEYS` 里",
          [n for n, *_ in _pot._YAKU_HAN if n not in _pot.YAKU_KEYS], [])
    #: 番数表的单调性：副露番数不许超过门清番数（食い下がり只会降不会升）。
    check("`_YAKU_HAN` 没有副露番数大于门清的项",
          [(n, m, o) for n, _f, m, o, _b in _pot._YAKU_HAN if o > m], [])

    check("`_PROB_CURVE` 与 `_PROB_B` 的键一致",
          sorted(_pot._PROB_CURVE), sorted(_pot._PROB_B))
    check("`_PROB_CURVE` 的役名都在 `YAKU_KEYS` 里",
          [k for k in _pot._PROB_CURVE if k not in _pot.YAKU_KEYS], [])

    #: ── `yaku_pph`（番数 × P × pph）的边界（2026-12-11）──
    #:
    #: 这一组守的是「两条路别串味」：`yaku_prob` 只认 5 项、`yaku_pph` 认 10 项。
    #: 串了不会报错，只会让之前所有 `yaku_prob` 的 A/B 悄悄作废。
    check("`_PROB5` 都在 `_PROB_CURVE` 里",
          sorted(k for k in _pot._PROB5 if k not in _pot._PROB_CURVE), [])
    #: 2026-12-14 扩到 24 项（口径 B）：16 项有曲线（走 `_score`），8 项没有
    #: （走 `_score_prog`，形状 = 加和进度）。两边不许交叉，也不许有第三类。
    check("有曲线的项都在 `_PROB_HAN` 里",
          sorted(k for k in _pot._PROB_CURVE if k not in _pot._PROB_HAN), [])
    check("没曲线的 8 项 = `_PROB_HAN` − `_PROB_CURVE`",
          sorted(k for k in _pot._PROB_HAN if k not in _pot._PROB_CURVE),
          sorted(["小三元", "混老头", "三色同刻", "清老头",
                  "小四喜", "大四喜", "字一色", "绿一色"]))
    check("`_PROB5` 是 `_PROB_HAN` 的子集",
          sorted(k for k in _pot._PROB5 if k not in _pot._PROB_HAN), [])
    check("`_PROB_HAN` 有 25 项（全部 `YAKU_KEYS`）",
          len(_pot._PROB_HAN), 25)
    #: 番数要和 `_YAKU_HAN` 对得上——那张表是 `route_cost` 的口径，两处漂了就是
    #: 「潜力分按 2 番算、丢失番数按 3 番算」，两边都不报错。三暗刻 / 四暗刻
    #: 不在那张表里（它们不走 `route_cost`），按天凤规单写。
    _han_ref = {n: m for n, _f, m, _o, _b in _pot._YAKU_HAN}
    check("`_PROB_HAN` 的番数和 `_YAKU_HAN` 门清列一致（三暗刻 / 四暗刻除外）",
          [(k, v, _han_ref[k]) for k, v in _pot._PROB_HAN.items()
           if k in _han_ref and v != _han_ref[k]], [])

    #: ── 四暗刻：**唯一手写**的曲线（2026-12-11）──
    #:
    #: 它的成役只有 19 个决策点、而且全部来自同一个半庄（有效样本 = 1 局），
    #: `gen_prob_curve.py` 的 `MIN_HITS = 30` 永远标不出来。值是从「三暗刻左移
    #: 一档 + 自摸折扣」外推的。下面几条钉住这个结构——**别在重新生成整张表时
    #: 把它冲掉**，冲掉了不会报任何错，只会让四暗刻悄悄退回旧的 9 / 12。
    #: 2026-12-14 晚 x 轴统一重标成 0~1：原来的 9 / 12 除以 `_PROB_XMAX["四暗刻"]` = 12。
    check("`四暗刻` 曲线三个节点，x 是归一化后的 0 / 0.75 / 1",
          [x for x, _y in _pot._PROB_CURVE["四暗刻"]], [0.0, 0.75, 1.0])
    check("`四暗刻` 曲线单调不减（PAVA 的硬约束）",
          [i for i in range(1, 3)
           if _pot._PROB_CURVE["四暗刻"][i][1]
           < _pot._PROB_CURVE["四暗刻"][i - 1][1]], [])
    check("`四暗刻` 的番数是 13（役满，不在 `_YAKU_HAN` 里）",
          (_pot._PROB_HAN["四暗刻"], "四暗刻" in _han_ref), (13, False))
    #: 外推的两个节点必须**由三暗刻那一侧的值 × 自摸折扣**推得，不能在 `_PROB_CURVE`
    #: 里被自由改写。这里重算一遍公式而不是抄结果：三暗刻 dark=2 = 739/110,258、
    #: dark=3 = 211/685（都来自语料），折扣 0.26。
    check("`四暗刻` 的两个节点 = 三暗刻同档 × 0.26",
          [round(_pot._PROB_CURVE["四暗刻"][i][1], 4)
           for i in (1, 2)],
          [round(739 / 110258 * 100 * 0.26, 4),
           round(211 / 685 * 100 * 0.26, 4)])

    #: 默认（`yaku_pph=0`）必须**逐项原样返回 raw**，否则这个开关等于改了基线。
    _off = PotentialConfig(yaku_pph=0.0)
    check("`yaku_pph=0` 时 `_score` 原样返回 raw",
          [_pot._score(k, 1.234, _off) for k in _pot.YAKU_KEYS],
          [1.234] * len(_pot.YAKU_KEYS))
    _on = PotentialConfig(yaku_pph=38.521)
    #: 没曲线的 8 项**不走 `_score`**（`_score` 对它们返回 raw），由 `_score_prog` 接。
    check("`yaku_pph>0` 时无曲线项的 `_score` 仍原样（它们走 `_score_prog`）",
          [_pot._score(k, 1.234, _on) for k in _pot._PROB_HAN
           if k not in _pot._PROB_CURVE],
          [1.234] * len([k for k in _pot._PROB_HAN
                         if k not in _pot._PROB_CURVE]))
    check("`_score_prog`：`yaku_pph=0` 退回 fallback",
          _pot._score_prog("混老头", 0.5, PotentialConfig(yaku_pph=0.0), 1.5),
          1.5)
    check("`_score_prog`：开着时 = 满分 × 进度",
          round(_pot._score_prog("混老头", 0.5, _on, 0.0), 6),
          round(_pot._full_value("混老头", _on) * 0.5, 6))
    #: ── `yaku_pref_scale` 只整体缩放 ──
    #:
    #: 2026-12-14 晚：`_YAKU_PREF` 的项间比例是手拍粗值，接下来要微调，
    #: 原先钉住四条满分关系（三色 = 一通 × 1.4 等）的断言已删除。
    #: 这里只留「scale 只整体缩放」这一条性质——它不管各项之间该是几比几。
    _unscaled = PotentialConfig(yaku_pph=38.521, yaku_pref_scale=1.0)
    _scaled = PotentialConfig(yaku_pph=38.521, yaku_pref_scale=0.5)
    check("`yaku_pref_scale` 只整体缩放：每一项都 ×0.5",
          [round(_pot._full_value(k, _scaled)
                 / _pot._full_value(k, _unscaled), 9)
           for k in _pot._PROB_HAN], [0.5] * len(_pot._PROB_HAN))
    check("`yaku_pph>0` 时有曲线的 16 项都不再返回 raw",
          [k for k in _pot._PROB_HAN if k in _pot._PROB_CURVE
           and _pot._score(k, 1.234, _on) == 1.234], [])
    #: pph 是乘性的：同一 raw 下，`pph` 翻倍分就翻倍。
    _twice = PotentialConfig(yaku_pph=38.521 * 2)
    check("`pph` 翻倍 → 分值翻倍",
          [k for k in _pot._PROB_HAN if k in _pot._PROB_CURVE
           if abs(_pot._score(k, 1.234, _twice)
                  - 2 * _pot._score(k, 1.234, _on)) > 1e-9], [])

    #: ── 四暗刻端到端：3 暗刻手牌上，开关前后必须差得很远 ──
    #:
    #: 手牌 `2m2m2m 5p5p5p 8s8s8s 1m 4p 7s E`：dark = 3、pairs = 0，
    #: 四暗刻 progress = 3/4（`suuankou_groups_min = 0` 时**不 apply `_drop`**，
    #: 所以 raw 是 12 × 0.75 = 9，和 npz 里那个 x 坐标一致）。
    #:
    #: 这条守的是「旧行为逐字不变」：`yaku_pph` 转默认之后，四暗刻从固定 9 分
    #: 变成 0.87 分（3 暗刻时四暗刻只是远景，不该压过已经值 4.01 的三暗刻）。
    _H3 = "2m 2m 2m 5p 5p 5p 8s 8s 8s 1m 4p 7s E"
    _h_off = parts(_H3, yaku_grad=True)
    _h_on = parts(_H3, yaku_grad=True, yaku_pph=38.372)
    check("3 暗刻手牌：`yaku_pph=0` 时四暗刻还是 9（旧行为逐字不变）",
          round(_h_off["四暗刻"], 6), 9.0)
    #: 口径 B（2026-12-14）之后：满分 = 番 × 和率 × pph × 偏好 × 全局缩放，
    #: 曲线只给形状（0.1743 / 8.0088）。**期望值用 `_full_value` 现算**，不要再把
    #: 公式抄一遍——0.10.0 把默认 `yaku_pref_scale` 从 1.0 改成 0.5 时，抄的那份
    #: 和实际对不上（13 × 0.30 × 38.372 × 0.70/0.30 = 349.19 是原值，实际减半）。
    _fu = _pot._full_value("四暗刻", _pot.PotentialConfig(yaku_pph=38.372))
    check("3 暗刻手牌：开着时四暗刻 = 满分 × (0.1743/8.0088)",
          round(_h_on["四暗刻"], 4),
          round(_fu * (0.1743 / 8.0088), 4))
    #: 方向断言：3 暗刻手上，三暗刻已经值 4 分左右，四暗刻不能反超——
    #: 反超就是「给幻想记资产」，而那正是 2x2 实验里 `suuankou_groups_min >= 3`
    #: 亏掉 5.4 奖励的原因。
    check("3 暗刻手牌：四暗刻不再压过三暗刻",
          _h_on["四暗刻"] < _h_on["三暗刻"], True)

    #: ── yaku_legacy：0.10.3 旧役种表快照（2026-12-15 2×2） ──
    #: 0.10.4 手调值 A/B 用的开关；默认 False 不改变现役。
    _legacy = PotentialConfig(yaku_legacy=True)
    _current = PotentialConfig()
    #: 2026-12-15 九莲宝灯入表：legacy 表下它按默认偏好 1.0 计，+122.21 至 1,549.31。
    check("yaku_legacy 的旧满分合计 = 1,549.31（默认 scale 0.35；含九莲按 1.0 偏好）",
          round(sum(_pot._full_value(k, _legacy) for k in _pot._PROB_HAN), 2),
          1549.31)
    check("yaku_legacy 用 0.10.3 旧表：役牌 / 三色 / 三暗刻 与现役不同",
          [_pot._full_value(k, _legacy) != _pot._full_value(k, _current)
           for k in ("役牌", "三色", "三暗刻")], [True, True, True])
    check("yaku_legacy 不碰没改的表项：七对子 相同",
          _pot._full_value("七对子", _legacy),
          _pot._full_value("七对子", _current))
    check("默认 yaku_legacy=False", PotentialConfig().yaku_legacy, False)
    #: 0.10.6 基线：yaku_pref_scale 默认 0.5 → 0.35（0.10.5 第二轮 2×2 第四格）。
    check("默认 yaku_pref_scale = 0.35（0.10.6 基线）",
          PotentialConfig().yaku_pref_scale, 0.35)
    #: 2026-12-15 九莲宝灯入表：+13 番 × 0.7 × 38.372 × 1.4 × 0.35 = +171.10。
    check("默认新表满分合计 = 2,291.46（含九莲；6,547.02 × 0.35）",
          round(sum(_pot._full_value(k, _current) for k in _pot._PROB_HAN), 2),
          2291.46)

    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    return 1 if fail else 0

def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())
