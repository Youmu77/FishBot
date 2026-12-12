"""役种判定。天凤规则。

判役必须看拆法：同一手牌能拆成三刻子也能拆成三顺子，对对和与三色差在这里。
所以走 `shape.decompositions`，每种拆法都判一遍，取**点数**最高的那种。

三类役分开走：
- 形无关的（断幺、混一色、字一色、绿一色……）只看牌面，七对子也用得上
- 形相关的（三色、一气、一杯口、对对和……）要看拆出来的面子
- 役满单独一条路，它不走番数，也不能和普通番叠加

**没实现的役不返回。** 判成无役的后果是「不和」，宁可少和一次，
不可发一个 host 判非法的 hora。
"""

from .shape import decompositions
from .tiles import DRAGONS, DRAGONS_MIN, WINDS, Z_START, name_of

# 13 种幺九牌，国士用
_YAOCHU13 = (0, 8, 9, 17, 18, 26) + tuple(range(27, 34))

# 绿一色：索的 2 3 4 6 8，加發
_GREEN = frozenset((19, 20, 21, 23, 25, 32))

# 役名 → (门清番数, 副露番数)。副露为 0 表示这一役要求门清。
_HAN = {
    # 1 番
    "立直": (1, 0),
    "一发": (1, 0),
    "门清自摸": (1, 0),
    "平和": (1, 0),
    "一杯口": (1, 0),
    "断幺九": (1, 1),
    "海底摸月": (1, 1),
    "河底捞鱼": (1, 1),
    "岭上开花": (1, 1),
    "抢杠": (1, 1),
    # 2 番
    "三色同顺": (2, 1),
    "一气通贯": (2, 1),
    "混全带幺九": (2, 1),
    "七对子": (2, 0),
    "对对和": (2, 2),
    "三暗刻": (2, 2),
    "三色同刻": (2, 2),
    "三杠子": (2, 2),
    "小三元": (2, 2),
    "混老头": (2, 2),
    # 3 番
    "二杯口": (3, 0),
    "混一色": (3, 2),
    "纯全带幺九": (3, 2),
    # 6 番
    "清一色": (6, 5),
}

# 役满名 → 倍数。双倍役满在这里就是 2。
_YAKUMAN = {
    "国士无双": 1,
    "国士无双十三面": 2,
    "四暗刻": 1,
    "四暗刻单骑": 2,
    "大三元": 1,
    "小四喜": 1,
    "大四喜": 2,
    "字一色": 1,
    "绿一色": 1,
    "清老头": 1,
    "九莲宝灯": 1,
    "纯正九莲宝灯": 2,
    "四杠子": 1,
    "天和": 1,
    "地和": 1,
}


def _han(name: str, closed: bool) -> int:
    c, o = _HAN[name]
    return c if closed else o


def is_yaochu(t: int) -> bool:
    """幺九牌：数牌的 1 和 9，以及全部字牌。"""
    if t >= Z_START:
        return True
    r = t % 9
    return r == 0 or r == 8


def meld_repr(tiles) -> tuple:
    """把一组副露转成和 decompositions 一样的表示。

    四张同种是杠，单独记成 `"kan"`：判刻子类役时它和碰算同一种东西，
    算符时暗杠比明杠贵一档（16/32 对 8/16）。
    """
    t = sorted(tiles)
    if len(t) == 4 and t[0] == t[-1]:
        return ("kan", t[0])
    if t[0] == t[-1]:
        return ("kou", t[0])
    return ("shun", t[0] // 9, t[0] % 9)


def _split_fuuro(fuuro_tiles):
    """副露 → (面子的标准表示, 是否明)。

    接受两种写法：`[牌, 牌, 牌]`（旧写法，一律当明），或者状态层给的
    `{"tiles": [...], "open": bool}`——**暗杠的明暗必须传进来**，
    否则符数会按明杠算，一副牌少 8 到 16 符。
    """
    melds, opens = [], []
    for g in fuuro_tiles:
        if isinstance(g, dict):
            melds.append(meld_repr(g["tiles"]))
            opens.append(g.get("open", True))
        else:
            melds.append(meld_repr(g))
            opens.append(True)
    return melds, opens


def _all_contain_yaochu(melds, pair: int) -> bool:
    """每个面子和雀头都带幺九牌——混全带和纯全带的共同骨架。"""
    for m in melds:
        if m[0] in ("kou", "kan"):
            if not is_yaochu(m[1]):
                return False
        # 顺子里只有 123 和 789 带幺九
        elif m[2] not in (0, 6):
            return False
    return is_yaochu(pair)


def is_ryanmen(win_tile: int, meld: tuple) -> bool:
    """和牌张补在这个顺子里，是不是两面听。

    顺子记成 (suit, start)，和牌张的偏移 off = 张数 - start：
        off=1         嵌张，等的是夹在中间那张
        off=2 且 start=0   边张：12 等 3
        off=0 且 start=6   边张：89 等 7
        其余           两面
    """
    _, suit, start = meld
    off = win_tile - suit * 9 - start
    if off not in (0, 1, 2):
        return False
    if off == 1:
        return False
    if off == 2 and start == 0:
        return False
    if off == 0 and start == 6:
        return False
    return True


def _is_pinfu(meld_list, fuuro, pair, win_tile, closed, seat_wind, round_wind):
    """平和：门清 + 全是顺子 + 雀头不是役牌 + 两面听。

    最后一条最容易漏。断幺、混一色这些只看牌面，平和还要看**怎么等的**：
    同一手牌，两面和的算平和，嵌张和的不算。
    """
    if not closed:
        return False
    melds = meld_list + fuuro
    if not melds or any(m[0] != "shun" for m in melds):
        return False
    if pair in DRAGONS or pair == seat_wind or pair == round_wind:
        return False
    if win_tile >= Z_START:
        return False  # 字牌和牌只可能是单骑或刻子
    return any(m[0] == "shun" and is_ryanmen(win_tile, m) for m in meld_list)


def win_tile_in_shun(meld_list, win_tile: int) -> bool:
    """和牌张能不能归到一个顺子里去。

    同一张牌可以既在刻子里又在顺子里——`777p` + `789p`，和的是 7p。
    规则允许把「和牌张」这个身份安给那个顺子，让刻子保持暗刻：
    符更多（暗刻 8 对明刻 4），三暗刻/四暗刻也能成立。少了这一条，
    `999m 777p 888p 789p 44s` 和 7p 会被判成两暗刻，三暗刻整个消失。

    **这一层只在同一个拆法内部比，不管跨拆法的选择。** 跨拆法是
    `score_hand` 里高点法的事（点数 → 番数 → 符数），两者不冲突，
    也不能互相替代：

        `11122233m` 和 3m
            拆成三个刻子   三暗刻 3 番 40 符 → 5200
            拆成三个 123m  一杯口+纯全带 5 番 30 符 → 8000    ← 高点法取这个

    两种拆法各自内部都按「有顺子就归顺子」处理，胜负另由点数决定。
    所以「归顺子」是**同一拆法内的局部规则**，不是全局结论——
    写成「永远取归顺子那种」就错了。
    """
    for m in meld_list:
        if m[0] != "shun":
            continue
        _, suit, start = m
        base = suit * 9 + start
        if base <= win_tile <= base + 2:
            return True
    return False


def _ankou_count(meld_list, pair, win_tile, is_tsumo,
                 fuuro=(), fuuro_open=()) -> int:
    """暗刻的个数。

    暗杠也是暗刻——那四张是自己摸齐的。明杠不是。

    荣和时，和牌张补进去的那个刻子算**明刻**：那张牌是被动来的，
    不是自己摸齐的。所以荣和四暗刻不成立，除非单骑（和牌张作雀头，
    四个刻子都是自己摸的）。三暗刻同样要吃这一条。

    但「补进刻子」要先排除「能归给顺子」的情况，见 `win_tile_in_shun`。
    """
    n = sum(1 for m in meld_list if m[0] == "kou")
    n += sum(1 for m, op in zip(fuuro, fuuro_open) if m[0] == "kan" and not op)
    if (not is_tsumo and win_tile != pair
            and not win_tile_in_shun(meld_list, win_tile)):
        if any(m[0] == "kou" and m[1] == win_tile for m in meld_list):
            n -= 1
    return n


# ---------- 形无关的役：只看这几张牌是什么 --------------------


def _suit_yaku(tiles, closed):
    """混一色 / 清一色。只有一种数牌花色（可带字牌）。"""
    suits = {t // 9 for t in tiles if t < Z_START}
    if len(suits) != 1:
        return None
    if any(t >= Z_START for t in tiles):
        return ("混一色", _han("混一色", closed))
    return ("清一色", _han("清一色", closed))


def _tile_yaku(tiles, closed):
    """形无关的役：只看这 14 张牌是什么，不看怎么拆的。

    七对子和标准型都要用这一份——两边各写一遍的话，改一处忘一处，
    就会出现「标准型认断幺、七对子不认」这种错。
    """
    y = []
    if all(not is_yaochu(t) for t in tiles):
        y.append(("断幺九", _han("断幺九", closed)))
    sy = _suit_yaku(tiles, closed)
    if sy:
        y.append(sy)
    # 混老头：全是幺九牌但是带字牌。清老头不带字牌，走役满那条路。
    if all(is_yaochu(t) for t in tiles) and any(t >= Z_START for t in tiles):
        y.append(("混老头", _han("混老头", closed)))
    return y


def _tile_yakuman(tiles, closed, n_fuuro):
    """只看牌面就能判的役满：字一色、清老头、绿一色。"""
    out = []
    if all(t >= Z_START for t in tiles):
        out.append(("字一色", 1))
    elif all(t < Z_START and is_yaochu(t) for t in tiles):
        out.append(("清老头", 1))
    if all(t in _GREEN for t in tiles):
        out.append(("绿一色", 1))
    return out


def _flag_yaku(closed, is_tsumo, flags):
    """要靠外部传进来的局信息才判得了的役。

    这些都不是牌面能看出来，得由状态层告诉：牌山还剩几张、是不是立直后
    第一巡、这一张是不是杠出来的。
    """
    out = []
    if flags.get("ippatsu"):
        out.append(("一发", _han("一发", closed)))
    if flags.get("rinshan"):
        out.append(("岭上开花", _han("岭上开花", closed)))
    if flags.get("chankan"):
        out.append(("抢杠", _han("抢杠", closed)))
    if flags.get("haitei") and is_tsumo:
        out.append(("海底摸月", _han("海底摸月", closed)))
    if flags.get("houtei") and not is_tsumo:
        out.append(("河底捞鱼", _han("河底捞鱼", closed)))
    return out


# ---------- 形相关的役：要看拆出来的面子 --------------------


def _judge_melds(meld_list, fuuro, fuuro_open, pair, tiles, win_tile, is_tsumo,
                 closed, seat_wind, round_wind):
    """对一种标准型拆法判「形相关」的役。返回 [(名字, 番)]。"""
    melds = meld_list + fuuro
    y = _tile_yaku(tiles, closed)
    kous = [m[1] for m in melds if m[0] in ("kou", "kan")]
    shuns = [(m[1], m[2]) for m in melds if m[0] == "shun"]

    # 役牌：三元牌各一番，场风、自风各一番。三条都和最容易写错的地方有关：
    #   杠也算刻子   碰完再加杠，役牌不能凭空消失
    #   连风算两番   自风就是场风时，同一个刻子两样都占，天凤规下给两份
    #   名字要分开   「自风」「场风」和三张三元牌是五样东西。混成一个
    #                「役牌 X」的话，对拍时分不清是哪一个判错了
    for m in melds:
        if m[0] not in ("kou", "kan"):
            continue
        t = m[1]
        if t == DRAGONS_MIN:
            y.append(("役牌 白", 1))
        elif t == DRAGONS_MIN + 1:
            y.append(("役牌 发", 1))
        elif t == DRAGONS_MIN + 2:
            y.append(("役牌 中", 1))
        else:
            if t == round_wind:
                y.append(("场风", 1))
            if t == seat_wind:
                y.append(("自风", 1))

    # 三杠子：开了三个杠。和手牌形状无关，只看杠的个数——三个杠已经占掉
    # 三组面子，剩下随便一组加一对雀头就成和了。
    if sum(1 for m in melds if m[0] == "kan") >= 3:
        y.append(("三杠子", _han("三杠子", closed)))

    # ---- 顺子类 ----

    if closed:
        twice = [s for s in set(shuns) if shuns.count(s) >= 2]
        if len(twice) >= 2:
            y.append(("二杯口", _han("二杯口", closed)))
        elif len(twice) == 1:
            y.append(("一杯口", _han("一杯口", closed)))

    by_start = {}
    for m in melds:
        if m[0] == "shun":
            by_start.setdefault(m[2], set()).add(m[1])
    if any(len(s) >= 3 for s in by_start.values()):
        y.append(("三色同顺", _han("三色同顺", closed)))

    by_suit = {}
    for m in melds:
        if m[0] == "shun":
            by_suit.setdefault(m[1], set()).add(m[2])
    if any({0, 3, 6} <= s for s in by_suit.values()):
        y.append(("一气通贯", _han("一气通贯", closed)))

    # ---- 刻子类 ----

    if len(melds) == 4 and all(m[0] in ("kou", "kan") for m in melds):
        y.append(("对对和", _han("对对和", closed)))

    kou_nums = {}
    for m in melds:
        if m[0] in ("kou", "kan") and m[1] < Z_START:
            kou_nums.setdefault(m[1] % 9, set()).add(m[1] // 9)
    if any(len(s) >= 3 for s in kou_nums.values()):
        y.append(("三色同刻", _han("三色同刻", closed)))

    if _ankou_count(meld_list, pair, win_tile, is_tsumo,
                    fuuro, fuuro_open) >= 3:
        y.append(("三暗刻", _han("三暗刻", closed)))

    # 大三元是役满，那条路判；这里只管小三元
    dragon_kou = [d for d in DRAGONS if d in kous]
    if len(dragon_kou) == 2 and pair in DRAGONS:
        y.append(("小三元", _han("小三元", closed)))

    # ---- 幺九类 ----

    # 混全带要求「每组面子和雀头都带幺九」。全是幺九牌的手牌必然满足它，
    # 但天凤规下这两个不复合——混老头成立时不再另算混全带。
    all_yaochu = all(is_yaochu(t) for t in tiles)
    if _all_contain_yaochu(melds, pair) and not all_yaochu:
        if any(t >= Z_START for t in tiles):
            y.append(("混全带幺九", _han("混全带幺九", closed)))
        else:
            y.append(("纯全带幺九", _han("纯全带幺九", closed)))

    return y


def _judge_yakuman(meld_list, fuuro, fuuro_open, pair, tiles, win_tile,
                   is_tsumo, closed, hand):
    """标准型的役满判定。返回 [(名字, 倍数)]。"""
    out = list(_tile_yakuman(tiles, closed, len(fuuro)))
    melds = meld_list + fuuro
    kous = [m[1] for m in melds if m[0] in ("kou", "kan")]

    dragon_kou = [d for d in DRAGONS if d in kous]
    if len(dragon_kou) == 3:
        out.append(("大三元", 1))

    wind_kou = [w for w in WINDS if w in kous]
    if len(wind_kou) == 4:
        out.append(("大四喜", 2))
    elif len(wind_kou) == 3 and pair in WINDS:
        out.append(("小四喜", 1))

    # 四杠子：开了四个杠。和手牌形状无关，只看杠的个数——四组面子全被杠占了，
    # 剩下一对雀头就成和。四暗杠时能和四暗刻复合，倍数照加。
    if sum(1 for m in melds if m[0] == "kan") >= 4:
        out.append(("四杠子", 1))

    # 四暗刻：四组刻子全是自己摸齐的，暗杠也算。
    # 单骑形态（和牌张就是雀头）是双倍——那种形态下荣和也成立四暗刻，
    # 因为和被动的牌落在雀头上，不破坏任何一组刻子的暗度。
    if len(melds) == 4 and all(m[0] in ("kou", "kan") for m in melds):
        if _ankou_count(meld_list, pair, win_tile, is_tsumo,
                        fuuro, fuuro_open) == 4:
            if win_tile == pair:
                out.append(("四暗刻单骑", 2))
            else:
                out.append(("四暗刻", 1))

    # 九莲宝灯：门清清一色，一九各三张、二到八各至少一张
    if closed and not fuuro and len(tiles) == 14:
        suits = {t // 9 for t in tiles if t < Z_START}
        if len(suits) == 1 and all(t < Z_START for t in tiles):
            s = next(iter(suits))
            base = [hand[s * 9 + i] for i in range(9)]
            if base[0] >= 3 and base[8] >= 3 and all(base[i] >= 1 for i in range(1, 8)):
                after = list(base)
                after[win_tile - s * 9] -= 1
                if after == [3, 1, 1, 1, 1, 1, 1, 1, 3]:
                    out.append(("纯正九莲宝灯", 2))
                else:
                    out.append(("九莲宝灯", 1))

    return out


# ---------- 七对子 --------------------


def _is_chiitoi(hand) -> bool:
    return sum(1 for v in hand if v) == 7 and all(v in (0, 2) for v in hand)


def _judge_chiitoi(tiles, closed):
    """七对子的役。形相关的役一个都不成立（没有面子可谈），形无关的照样算。"""
    return _tile_yaku(tiles, closed) + [("七对子", _han("七对子", closed))]


# ---------- 国士无双 --------------------


def _is_kokushi(hand) -> bool:
    return (sum(hand[t] for t in _YAOCHU13) == 14
            and all(hand[t] >= 1 for t in _YAOCHU13))


def _judge_kokushi(hand, win_tile):
    """国士无双。和牌前已经 13 种各一张的，是十三面，双倍。"""
    after = list(hand)
    after[win_tile] -= 1
    if all(after[t] == 1 for t in _YAOCHU13):
        return [("国士无双十三面", 2)]
    return [("国士无双", 1)]


# ---------- 总入口 --------------------


def score_yaku(counts, fuuro_tiles, win_tile, is_tsumo=False, is_riichi=False,
               seat_wind=27, round_wind=27, closed=None, flags=None):
    """算出这一手有哪些役，返回 ([(名字, 番)], 总番)。

    **总番为 0 就说明无役，不能报和。**

    这只是 `score_hand` 的薄包装——真正算的时候连符和点数一起算，
    按**点数**挑拆法，不是按番数挑。要符和点数就用 `score_hand`。
    """
    r = score_hand(counts, fuuro_tiles, win_tile, is_tsumo, is_riichi,
                   seat_wind, round_wind, False, closed, flags)
    return r["yaku"], r["han"]


def score_hand(counts, fuuro_tiles, win_tile, is_tsumo=False, is_riichi=False,
               seat_wind=27, round_wind=27, is_oya=False, closed=None,
               flags=None, dora=0, ura=0):
    """算这一手：役、番、符、点数。取**点数**最高的那种拆法。

    不是取番数最高：符也算钱。同一手牌不同拆法番通常一样、符不一样
    （暗刻比明刻多、嵌张比两面多），所以要按最后落袋的点数挑。

    flags 是局信息，键：ippatsu / haitei / houtei / rinshan / chankan /
    tenhou / chiihou。牌面看不出来的役全靠它。

    dora 是宝牌**张数**（含赤、含里）。宝牌不算役，只加番——一手无役的牌
    拿着四张宝牌仍然不能和，所以它是在「已经确定有役」之后才加上去的。

    返回 {'yaku', 'han', 'fu', 'points', 'pay', 'label', 'yakuman'}。
    han 为 0 且 yakuman 为 0 就是无役。
    """
    from .score import compute_fu, hand_points

    flags = flags or {}
    hand = list(counts)
    hand[win_tile] += 1
    n_fuuro = len(fuuro_tiles)
    need = 4 - n_fuuro
    fuuro, fuuro_open = _split_fuuro(fuuro_tiles)
    if closed is None:
        # **暗杠不破门清。** 门清自摸、立直这些在有暗杠时照样成立，
        # 只有吃、碰、明杠才把门清破掉。早先写成「有副露就不是门清」，
        # 结果一副暗杠四张的手牌连门清自摸都判不出来。
        closed = all(not op for op in fuuro_open)

    # 展开成牌 id 列表。注意不能写 list(hand)——那是 34 维的张数数组，
    # 每个元素是「这种牌有几张」，拿去当牌判会让所有花色/幺九判断全错。
    tiles = [t for t, n in enumerate(hand) for _ in range(n)]
    for g in fuuro_tiles:
        # 副露可能是 {"tiles": [...], "open": bool} 也可能是裸的牌组
        tiles.extend(g["tiles"] if isinstance(g, dict) else g)
    fuuro, fuuro_open = _split_fuuro(fuuro_tiles)

    best = {"yaku": [], "han": 0, "fu": 0, "points": 0, "pay": [0, 0, 0, 0],
            "label": "无役", "yakuman": 0}

    def base_yaku():
        """每一条路都要先加的：立直、门清自摸、局信息役。"""
        y = []
        if is_riichi:
            y.append(("立直", _han("立直", closed)))
        if closed and is_tsumo:
            y.append(("门清自摸", _han("门清自摸", closed)))
        y.extend(_flag_yaku(closed, is_tsumo, flags))
        return y

    def add_yakuman(y, names):
        """役满不走番数，也不能和普通番叠加。

        y 里那些普通役（三暗刻、混一色、役牌……）一律不带出来：天凤规下
        大三元加混一色还是役满，不是「役满 + 4 番」。多个役满才累加倍数。
        """
        mult = sum(_YAKUMAN[n] for n, _ in names)
        p = hand_points(0, 0, is_oya, is_tsumo, mult)
        label = ("役满" if mult == 1 else f"{mult}倍役满") + "：" + \
                "/".join(n for n, _ in names)
        return {"yaku": list(names), "han": 0, "fu": 0, "points": p["total"],
                "pay": p["pay"], "label": label, "yakuman": mult}

    def consider(y, meld_list, pair, yakuman_names):
        if yakuman_names:
            cand = add_yakuman(y, yakuman_names)
        else:
            real = sum(h for _, h in y)
            if real <= 0:
                # 无役。宝牌不能自己构成役，所以不能先加 dora 再判有没有役
                return
            han = real + dora + ura
            names = {n for n, _ in y}
            fu = compute_fu(meld_list, fuuro, pair, win_tile,
                            is_tsumo, closed,
                            "平和" in names, "七对子" in names,
                            seat_wind, round_wind, fuuro_open=fuuro_open)
            p = hand_points(han, fu, is_oya, is_tsumo)
            shown = list(y)
            if dora:
                shown.append(("宝牌", dora))
            if ura:
                shown.append(("里宝", ura))
            cand = {"yaku": shown, "han": han, "fu": fu, "points": p["total"],
                    "pay": p["pay"], "label": p["label"], "yakuman": 0}
        # 高点法，三级比较：先点数，再番数，最后符数。
        #
        # 第三级不能省。8 番 30 符和 8 番 40 符都是倍满 8000，前两级打平，
        # 可就该取 40 符那个——它是「和牌张补在嵌张上」的解释，符数才是
        # 真正该记下来的。少了这一级，胜负全看拆法的枚举顺序。
        if (cand["points"], cand["han"], cand["fu"]) > \
                (best["points"], best["han"], best["fu"]):
            best.update(cand)

    # 1. 国士无双：不是四面子一雀头，decompositions 拆不出来
    if closed and not fuuro and _is_kokushi(hand):
        names = _judge_kokushi(hand, win_tile)
        if flags.get("tenhou"):
            names.append(("天和", 1))
        if flags.get("chiihou"):
            names.append(("地和", 1))
        consider([], [], 0, names)

    # 2. 七对子：也不是标准型
    if closed and not fuuro and _is_chiitoi(hand):
        y = base_yaku() + _judge_chiitoi(tiles, closed)
        yak = _tile_yakuman(tiles, closed, 0)
        if flags.get("tenhou"):
            yak.append(("天和", 1))
        if flags.get("chiihou"):
            yak.append(("地和", 1))
        consider(y, [], 0, yak)

    # 3. 标准型
    for meld_list, pair in decompositions(hand, need):
        y = base_yaku() + _judge_melds(
            meld_list, fuuro, fuuro_open, pair, tiles, win_tile, is_tsumo,
            closed, seat_wind, round_wind)
        if closed and not fuuro and _is_pinfu(meld_list, fuuro, pair, win_tile,
                                              closed, seat_wind, round_wind):
            y.append(("平和", _han("平和", closed)))

        yak = _judge_yakuman(meld_list, fuuro, fuuro_open, pair, tiles,
                             win_tile, is_tsumo, closed, hand)
        if flags.get("tenhou"):
            yak.append(("天和", 1))
        if flags.get("chiihou"):
            yak.append(("地和", 1))
        consider(y, meld_list, pair, yak)

    return best
