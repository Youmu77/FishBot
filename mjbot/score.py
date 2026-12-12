"""符与点数。

番和符一起决定点数。同一手牌的不同拆法符数可能不同（暗刻比明刻多，
嵌张比两面多），所以调用方要把每种拆法都算一遍，取点数最高的那个。

切上的规矩：**每一笔支付各自切上到 100**，不是先求和再切。
所以同样 30 符 3 番，子家自摸 1000+1000+2000=4000，荣和 960×4=3840→3900。
自摸多出来那 100 点，就是三次切上的钱。
"""

import math

from .tiles import DRAGONS, Z_START, name_of
from .yaku import is_yaochu, win_tile_in_shun

# (暗?, 杠?, 幺九?) -> 符
_KOU_FU = {
    (True, False, False): 4,
    (True, False, True): 8,
    (False, False, False): 2,
    (False, False, True): 4,
    (True, True, False): 16,
    (True, True, True): 32,
    (False, True, False): 8,
    (False, True, True): 16,
}


def ceil100(x: float) -> int:
    return int(math.ceil(x / 100.0)) * 100


def kou_fu(is_kan: bool, is_yaochu_tile: bool, from_outside: bool = False) -> int:
    """一组刻子 / 杠的符数。`from_outside` = 那组牌从外面来（碰 / 大明杠）。

    key 是 `(暗?, 杠?, 幺九?)`，和 `_KOU_FU` 对齐。
    """
    return _KOU_FU[(not from_outside, is_kan, is_yaochu_tile)]


def kan_fu_delta(kind: str, tile: int) -> int:
    """杠比不杠**多出来的那一部分符**。

    暗杠是「手里的暗刻 → 暗杠」，加杠是「碰出去的明刻 → 明杠」，两种杠的基线
    不一样，差值也就不同：

        暗杠 幺九 32 −  8 = +24     暗杠 中张 16 −  4 = +12
        加杠 幺九 16 −  4 = +12     加杠 中张  8 −  2 = +6

    **只算这一组，不动底符和听牌形。** 那两样在杠这条路上还算不出来
    （`act._kan_try` 时手牌通常没听牌），而这一组是确定的——杠一开就落袋，
    这也是它和「役潜力」的区别。用在哪见 `MeldConfig.kan_fu_pts`。
    """
    yo = is_yaochu(tile)
    if kind == "ankan":
        return kou_fu(True, yo) - kou_fu(False, yo)
    return (kou_fu(True, yo, from_outside=True)
            - kou_fu(False, yo, from_outside=True))


def ceil10(x: int) -> int:
    return ((x + 9) // 10) * 10


def wait_fu(meld_list, pair: int, win_tile: int) -> int:
    """听牌形给的符：单骑 2、嵌张 2、边张 2、两面 0。

    和牌张可能同时落在多个顺子里（5m 既在 345m 里又在 456m 里），
    每种归因对应一种听牌形，规则取最高得点——番数一样时就是取符数高的。
    所以这里不能看到第一个顺子就 return，要把所有解释都看一遍。
    """
    if win_tile == pair:
        return 2
    for m in meld_list:
        if m[0] != "shun":
            continue
        _, suit, start = m
        off = win_tile - suit * 9 - start
        if off not in (0, 1, 2):
            continue
        if off == 1:
            return 2  # 嵌张
        if off == 2 and start == 0:
            return 2  # 12 等 3
        if off == 0 and start == 6:
            return 2  # 89 等 7
        # 这一种解释是两面（0 符），继续看还有没有嵌张/边张的解释
    return 0


def compute_fu(meld_list, fuuro, pair, win_tile, is_tsumo, closed,
               is_pinfu, is_chiitoi, seat_wind, round_wind, fuuro_open=None):
    """算符，返回已经切上到 10 的整数。

    meld_list 是手牌拆出来的面子（一定是暗的），fuuro 是副露。`fuuro_open`
    和 fuuro 一一对应，不给就一律当明——**暗杠必须传进来**，明杠 8/16
    和暗杠 16/32 差一档。
    """
    if fuuro_open is None:
        fuuro_open = [True] * len(fuuro)
    # 这两个都是固定值，不参与任何加符
    if is_chiitoi:
        return 25

    fu = 20
    # 门清荣和。这条对平和**也照加**——不是「平和固定 20」，
    # 平和只是不加刻子符、雀头符、等待符，自摸符也另有规矩，见下。
    if closed and not is_tsumo:
        fu += 10
    # 自摸符。平和自摸不加这一条，所以平和自摸正好是 20 符；
    # 平和荣和则是 20 + 10 = 30 符。
    if is_tsumo and not is_pinfu:
        fu += 2

    # 雀头符：三元牌 2 符，风牌 2 符，**连风 4 符**——自风就是场风时，
    # 同一对牌两样都占，给两份。
    #
    # 这一条跟天凤/雀魂走，不是通用规则：线下赛事多数按 2 符算。
    # 跟着天凤走是因为这份实现里役和点数的口径整套都是天凤的，
    # 只在一处换口径，符就会和番对不上。
    if pair in DRAGONS:
        fu += 2
    if pair == seat_wind:
        fu += 2
    if pair == round_wind:
        fu += 2

    absorbed = win_tile_in_shun(meld_list, win_tile)
    for m in meld_list:
        if m[0] == "kou":
            # 荣和补进刻子的那一张是从外面来的，那个刻子算**明刻**。
            # 手牌里本来就有三张才算暗刻。这条和三暗刻用的是同一个判据，
            # 只是那边在 `_ankou_count` 里做，这边各算各的，容易漏。
            #
            # 但如果那个顺子能收下这张和牌张（777p + 789p，和 7p），
            # 和牌张就归给顺子，刻子还是暗的——这一层不算会白丢 4 符。
            from_outside = ((not is_tsumo) and m[1] == win_tile
                            and not absorbed)
            fu += _KOU_FU[(not from_outside, False, is_yaochu(m[1]))]
    for m, is_open in zip(fuuro, fuuro_open):
        if m[0] == "kan":
            fu += _KOU_FU[(not is_open, True, is_yaochu(m[1]))]
        elif m[0] == "kou":
            fu += _KOU_FU[(not is_open, False, is_yaochu(m[1]))]

    # 平和已经包含「两面听」这一条，所以不再加等待符。
    #
    # 不加这个判断会出一个很隐蔽的错：同一张和牌张同时落在两个顺子里时
    # （`2p3p4p4p5p5p6p7p` 和 3p，3p 在 `234p` 里是嵌张、在 `345p` 里是两面），
    # `_is_pinfu` 看到两面就判平和，`wait_fu` 却按嵌张给了 2 符——
    # 于是「有平和的牌算出了 40 符」。对拍就是这么发现的。
    if not is_pinfu:
        fu += wait_fu(meld_list, pair, win_tile)

    # 副露和牌凑不出 20 符时按 30 算。这条要在切上之前判。
    if fu == 20 and not closed:
        fu = 30

    return ceil10(fu)


def basic_points(han: int, fu: int, yakuman: int = 0) -> int:
    """基本点。

    役满不走番数：一个役满就是 8000 基本点，双倍役满 16000。
    役满和普通番不叠加——天凤规下大三元加混一色还是役满，不是「役满 + 4 番」。
    普通牌到 13 番才叫累计役满，也按 8000 算。
    """
    if yakuman > 0:
        return 8000 * yakuman
    if han >= 13:
        return 8000  # 累计役满
    if han >= 11:
        return 6000  # 三倍满
    if han >= 8:
        return 4000  # 倍满
    if han >= 6:
        return 3000  # 跳满
    if han >= 5:
        return 2000  # 满贯
    return min(fu * (2 ** (han + 2)), 2000)


def hand_points(han: int, fu: int, is_oya: bool, is_tsumo: bool,
                yakuman: int = 0) -> dict:
    """算这一手的收支。

    返回 {'total': 总数, 'pay': [每家付多少], 'label': '满贯' 之类}。
    自摸时 pay 是四家各自付的（自己那格是 0）。
    """
    if han <= 0 and yakuman <= 0:
        return {"total": 0, "pay": [0, 0, 0, 0], "label": "无役"}

    b = basic_points(han, fu, yakuman)
    if yakuman >= 2:
        label = f"{yakuman}倍役满"
    elif yakuman == 1:
        label = "役满"
    elif han >= 13:
        label = "累计役满"
    elif han >= 11:
        label = "三倍满"
    elif han >= 8:
        label = "倍满"
    elif han >= 6:
        label = "跳满"
    elif han >= 5 or b == 2000:
        label = "满贯"
    else:
        label = f"{han}番{fu}符"

    if is_tsumo:
        if is_oya:
            each = ceil100(b * 2)
            return {"total": each * 3, "pay": [0, each, each, each], "label": label}
        child = ceil100(b)
        oya = ceil100(b * 2)
        return {"total": child * 2 + oya, "pay": [0, child, child, oya], "label": label}

    return {"total": ceil100(b * (6 if is_oya else 4)),
            "pay": [0, 0, 0, 0], "label": label}
