"""和了型判定、听牌张、向听数。

这一层只回答三件事：

    这副牌能不能和          is_win
    听哪些张                winning_tiles / is_tenpai
    还差几向听              shanten

**不管役、不管符、不管点数。** 那些在 yaku.py 和 score.py。
分开的理由：和了型是纯组合问题，可测、可穷举；役和符要牵进门清、场风、宝牌，
依赖局面状态。混在一起会变成一个大函数，什么都错不起。

所有函数都接受 `need`（还差几个面子）：
门清 `need=4`，副露 k 组就是 `need=4-k`。
七对子和国士只在 `need=4` 时才可能。
"""

from functools import lru_cache

from .tiles import YAOCHU, Z_START


def _meld_search(c: list[int], i: int, melds: int, need: int) -> bool:
    """从第 i 种牌开始往后拆面子，凑够 need 个就成功。

    c 会被原地修改，但每条分支都会复原，函数结束时 c 和进来时一样。
    """
    while i < 34 and c[i] == 0:
        i += 1
    if i == 34:
        return melds == need
    # 刻子
    if c[i] >= 3:
        c[i] -= 3
        ok = _meld_search(c, i, melds + 1, need)
        c[i] += 3
        if ok:
            return True
    # 顺子（只有数牌，且三种都在同一花色内，所以 i % 9 <= 6）
    if i < Z_START and i % 9 <= 6 and c[i + 1] and c[i + 2]:
        c[i] -= 1
        c[i + 1] -= 1
        c[i + 2] -= 1
        ok = _meld_search(c, i, melds + 1, need)
        c[i] += 1
        c[i + 1] += 1
        c[i + 2] += 1
        if ok:
            return True
    return False


def _standard_win_dfs(c: list[int], need: int) -> bool:
    """老实现：整手 DFS，留着给对拍用（`_tmp_win_check.py`）。

    **不要删。** 块拆分版（`_standard_win`）的正确性全靠它当参照——这层是
    纯组合、穷举可验，但重构一次就可能漏掉「字牌没有顺子」「need 来自副露」
    这类边角，留着能一句话对拍。
    """
    for p in range(34):
        if c[p] >= 2:
            c[p] -= 2
            ok = _meld_search(c, 0, 0, need)
            c[p] += 2
            if ok:
                return True
    return False


# ── 标准型和牌：按花色拆块（2026-12-14）─────────────────────────────
#
# 标准型的面子不跨花色，所以「need 个面子 + 1 个雀头」可以拆成四块独立判断：
# 每块给出两个位掩码（能拆成 k 个面子：不带雀头 / 带雀头），跨块用一个 4 位
# DP 合并。原来是对整手跑 DFS——`_winning_cached` 每次要问 34 张，每张都把
# 整手重拆一遍。
#
# 块内结果按「9 格计数 tuple」缓存：`winning_tiles` 的 34 次里只有一张牌变，
# 其余 33 次直接命中。

#: (起点, 终点, 有没有顺子)。字牌块没有顺子——顺子只在数牌内成立。
_SUIT_BLOCKS = ((0, 9, True), (9, 18, True), (18, 27, True), (27, 34, False))
_BLOCK_RANGES = tuple((lo, hi) for lo, hi, _ in _SUIT_BLOCKS)
_BLOCK_RUNS = tuple(r for _, _, r in _SUIT_BLOCKS)
#: 每张牌属于哪一块（0 万 / 1 筒 / 2 索 / 3 字）。
_BLOCK_OF = tuple(0 if i < 9 else 1 if i < 18 else 2 if i < 27 else 3
                  for i in range(34))


@lru_cache(maxsize=1 << 15)
def _suit_win(key: tuple[int, ...], has_runs: bool) -> tuple[int, int]:
    """一块牌能拆成的 (无雀头面子数位掩码, 带雀头面子数位掩码)。

    bit k = 这块能拆成 k 个面子。两块掩码分开，是因为雀头全局只有一个，
    合并时才知道该不该用。
    """
    n = len(key)
    c = list(key)

    def walk(i: int, melds: int, acc: list[int]) -> None:
        while i < n and c[i] == 0:
            i += 1
        if i == n:
            acc[0] |= 1 << melds
            return
        if c[i] >= 3:
            c[i] -= 3
            walk(i, melds + 1, acc)
            c[i] += 3
        if has_runs and i <= n - 3 and c[i + 1] and c[i + 2]:
            c[i] -= 1
            c[i + 1] -= 1
            c[i + 2] -= 1
            walk(i, melds + 1, acc)
            c[i] += 1
            c[i + 1] += 1
            c[i + 2] += 1

    a = [0]
    walk(0, 0, a)
    no_pair = a[0]
    with_pair = 0
    for j in range(n):
        if c[j] >= 2:
            c[j] -= 2
            b = [0]
            walk(0, 0, b)
            c[j] += 2
            with_pair |= b[0]
    return no_pair, with_pair


def _combine(a: int, b: int, m_np: int, m_p: int) -> tuple[int, int]:
    """把一块的掩码并进累计：`a` = 还没用雀头，`b` = 已经用掉。"""
    na = nb = 0
    for k in range(5):
        if (m_np >> k) & 1:
            na |= a << k
            nb |= b << k
        if (m_p >> k) & 1:
            nb |= a << k
    return na, nb


def _standard_win(c: list[int], need: int) -> bool:
    """4 面子 1 雀头（去掉副露的 need 之后）。块拆分版，等价于 `_standard_win_dfs`。"""
    a, b = 1, 0          # a: 还没用雀头；b: 已经用掉雀头。bit k = 凑到 k 个面子
    for lo, hi, has_runs in _SUIT_BLOCKS:
        m_np, m_p = _suit_win(tuple(c[lo:hi]), has_runs)
        na = nb = 0
        for k in range(5):
            if (m_np >> k) & 1:
                na |= a << k
                nb |= b << k
            if (m_p >> k) & 1:
                nb |= a << k
        a, b = na, nb
    #: **只看 `b`。** `a` 是「凑够面子但没用雀头」——标准型和牌必须要一个雀头，
    #: `a` 那边的到达不能算数。张数不足 3*need+2 的输入（单花色随机手牌、
    #: `_shanten_cached` 的中间态）会出现「正好 need 个面子没雀头」，只查 `a`
    #: 会把它判成和牌——`test_table.py` 的 12 处不一致就是这么来的。
    return bool((b >> need) & 1)


def _chiitoi_win(c: list[int]) -> bool:
    """七对子：7 种不同的牌各 2 张。

    四张一样**不算**两对——日麻规则里七对子要求 7 种牌，四枚使用是不成立的。
    所以任何一个计数不是 0 也不是 2，就直接否掉。
    """
    pairs = 0
    for v in c:
        if v == 0:
            continue
        if v != 2:
            return False
        pairs += 1
    return pairs == 7


def _kokushi_win(c: list[int]) -> bool:
    """国士无双：13 种么九各一张，其中一种两张。"""
    kinds = 0
    has_pair = False
    for i in range(34):
        v = c[i]
        if i not in YAOCHU:
            if v:
                return False
            continue
        if v == 0:
            return False
        if v == 1:
            kinds += 1
        elif v == 2:
            if has_pair:
                return False
            has_pair = True
            kinds += 1
        else:
            return False
    return kinds == 13 and has_pair


def is_win(c: list[int], need: int = 4) -> bool:
    """这副牌（14 张减去副露）能不能和。c 是 34 长度的计数表。"""
    if need == 4:
        if _kokushi_win(c) or _chiitoi_win(c):
            return True
    return _standard_win(c, need)


@lru_cache(maxsize=1 << 18)
def _winning_cached_dfs(key: tuple[int, ...], need: int) -> tuple[int, ...]:
    """老的整手 DFS 版，**只留作对拍参照**（`_tmp_win_check.py`）。原说明：
    ——一次 34 种牌各判一遍和牌形，单次 1~3 ms，`value` 那一层一个决策点要问
    几十次。听牌形的重复率很高（同一手牌在「摸到 A」和「摸到 B」的两条支路里
    都会出现），命中率不会差。

    **2026-12-13：国士/七对子提到整手牌层面预判。** 这两条路都要求「加一张就
    成」，所以 13 张牌面上的必要条件可以一次算好，不必对每张候选各跑一遍
    34 次循环：

        国士   —— 手里不能有任何非么九牌（加一张不会把数牌变没）
        七对子 —— 至少 7 种牌（加一张最多让一种从 1 变 2，种类数不会增）

    `is_win` 不动，它还有别的调用方，语义要保持原样。
    """
    c = list(key)
    can_kokushi = need == 4 and not any(
        c[i] for i in range(34) if i not in YAOCHU)
    can_chiitoi = need == 4 and sum(1 for v in c if v) >= 7
    out = []
    for i in range(34):
        if c[i] >= 4:
            # 四张都在自己手上，第五张不存在
            continue
        c[i] += 1
        if can_kokushi and _kokushi_win(c):
            out.append(i)
        elif can_chiitoi and _chiitoi_win(c):
            out.append(i)
        elif _standard_win_dfs(c, need):
            out.append(i)
        c[i] -= 1
    return tuple(out)


@lru_cache(maxsize=1 << 18)
def _winning_cached(key: tuple[int, ...], need: int) -> tuple[int, ...]:
    """`winning_tiles` 的记忆化本体（**块增量版**，2026-12-14）。

    和老版（`_winning_cached_dfs`）算的是同一件事，区别只在「怎么判一张」：
    老版每张都把整手 14 张重拆一遍；这里先把四块（万/筒/索/字）拆好，
    `rest[j]` 存「除第 j 块之外三块」的合并结果——34 张里每张只改一块，
    于是每张只重算那一块，再和 `rest[j]` 拼一次。

    块内结果由 `_suit_win` 缓存（`winning_tiles` 的 34 次里只变一块，命中率
    实测 99.85%）。国士 / 七对子仍走下面那两段预判，不走标准型。
    """
    c = list(key)
    can_kokushi = need == 4 and not any(
        c[i] for i in range(34) if i not in YAOCHU)
    can_chiitoi = need == 4 and sum(1 for v in c if v) >= 7

    #: 基线四块的掩码 + `rest[j]`（除 j 外三块合并）。每张只动一块，所以
    #: 这四组预计算足够，不必每张重算四块。
    base = [_suit_win(tuple(c[lo:hi]), runs)
            for (lo, hi), runs in zip(_BLOCK_RANGES, _BLOCK_RUNS)]
    rest = []
    for j in range(4):
        a, b = 1, 0
        for t in range(4):
            if t != j:
                a, b = _combine(a, b, *base[t])
        rest.append((a, b))

    out = []
    for i in range(34):
        if c[i] >= 4:
            # 四张都在自己手上，第五张不存在
            continue
        c[i] += 1
        if can_kokushi and _kokushi_win(c):
            out.append(i)
        elif can_chiitoi and _chiitoi_win(c):
            out.append(i)
        else:
            j = _BLOCK_OF[i]
            lo, hi = _BLOCK_RANGES[j]
            m_np, m_p = _suit_win(tuple(c[lo:hi]), _BLOCK_RUNS[j])
            a, b = _combine(*rest[j], m_np, m_p)
            #: 同 `_standard_win`：只认「已经有雀头」那一侧（`b`）。
            if (b >> need) & 1:
                out.append(i)
        c[i] -= 1
    return tuple(out)


def winning_tiles(c: list[int], need: int = 4) -> list[int]:
    """听哪些张。c 是 13 张（减去副露后）的计数表。返回牌 id 列表。"""
    return list(_winning_cached(tuple(c), need))


def decompositions(c: list[int], need: int = 4):
    """枚举所有「need 个面子 + 1 个雀头」的拆法。

    判役必须看拆法，不能只看 `is_win` 的真假：一杯口要有两个一模一样的顺子，
    三色要有三条同数字的顺子，混全带要看每个面子带不带幺九——这些都不在
    「能不能和」里，在「怎么拆」里。

    面子表示成 `('shun', suit, start)` 或 `('kou', tile)`，雀头是种类 id。
    同一手牌可能有多种拆法，比如 `111222333m` 既能拆三个刻子也能拆三个顺子，
    对就对了、对对和不对——判役时要每种都试一遍，取番数最高的。

    只在和牌时调用，不在决策路径上，所以没做记忆化。
    """
    out = []
    if sum(c) != 3 * need + 2:
        return out
    for p in range(34):
        if c[p] >= 2:
            c[p] -= 2
            out.extend((melds, p) for melds in _split_melds(c, 0, need, 3 * need))
            c[p] += 2
    return out


def _split_melds(c: list[int], i: int, need: int, left: int):
    """把手牌拆成 need 个面子，yield 出所有拆法。"""
    if need == 0:
        if left == 0:
            yield []
        return
    while i < 34 and c[i] == 0:
        i += 1
    if i >= 34:
        return
    # 刻子
    if c[i] >= 3:
        c[i] -= 3
        for rest in _split_melds(c, i, need - 1, left - 3):
            yield [("kou", i)] + rest
        c[i] += 3
    # 顺子
    if i < Z_START and i % 9 <= 6 and c[i + 1] and c[i + 2]:
        c[i] -= 1
        c[i + 1] -= 1
        c[i + 2] -= 1
        for rest in _split_melds(c, i, need - 1, left - 3):
            yield [("shun", i // 9, i % 9)] + rest
        c[i] += 1
        c[i + 1] += 1
        c[i + 2] += 1


def is_tenpai(c: list[int], need: int = 4) -> bool:
    return bool(winning_tiles(c, need))


# ---------------------------------------------------------------- 向听数


def _meld_and_partial(c: list[int], i: int, melds: int, partials: int,
                      cap: int) -> tuple[int, int]:
    """枚举拆法，返回 (面子数, 搭子数) 的最优组合。

    `cap` 是「面子 + 搭子」的上限（need + 1），到了就不用再往下找——
    多出来的面子和搭子对向听数没有任何贡献，只会把搜索树撑大。
    早先没有这个剪枝，某些对子多的局面会指数爆炸，单次决策 p99 冲到 500 ms。
    """
    if melds + partials >= cap:
        return melds, partials
    while i < 34 and c[i] == 0:
        i += 1
    if i == 34:
        return melds, partials

    best = (melds, partials)

    def better(a, b):
        # 先比面子，再比搭子。
        # 早先按 2*m+t 比，会让「3 面子 2 搭子」和「4 面子 0 搭子」同分（都是 8），
        # 同分时又返回了后者之外的边，于是一手听牌被算成 1 向听。
        if a[0] != b[0]:
            return a if a[0] > b[0] else b
        return a if a[1] > b[1] else b

    # 刻子
    if c[i] >= 3:
        c[i] -= 3
        best = better(best, _meld_and_partial(c, i, melds + 1, partials, cap))
        c[i] += 3
    # 顺子
    if i < Z_START and i % 9 <= 6 and c[i + 1] and c[i + 2]:
        c[i] -= 1; c[i + 1] -= 1; c[i + 2] -= 1
        best = better(best, _meld_and_partial(c, i, melds + 1, partials, cap))
        c[i] += 1; c[i + 1] += 1; c[i + 2] += 1
    # 对子当搭子
    if c[i] >= 2:
        c[i] -= 2
        best = better(best, _meld_and_partial(c, i, melds, partials + 1, cap))
        c[i] += 2
    # 两面 / 嵌张
    if i < Z_START and i % 9 <= 7 and c[i + 1]:
        c[i] -= 1; c[i + 1] -= 1
        best = better(best, _meld_and_partial(c, i, melds, partials + 1, cap))
        c[i] += 1; c[i + 1] += 1
    if i < Z_START and i % 9 <= 6 and c[i + 2]:
        c[i] -= 1; c[i + 2] -= 1
        best = better(best, _meld_and_partial(c, i, melds, partials + 1, cap))
        c[i] += 1; c[i + 2] += 1

    # 这一组牌一张都不用：整组作废，直接跳到下一种。
    # 「用一部分、剩下的丢掉」已经由上面几个分支覆盖了（用完回到同一个 i，
    # 剩余的牌再走一次这里）。
    #
    # 早先写的是「丢掉一张，回到同一个 i」，等于把同一组牌的每种丢弃张数
    # 都展开一遍，路径数随 c[i] 线性增长。一手全是顺子的牌（1m..9m 连着）
    # 递归次数能到 7 万次，单次决策 10 ms，是当时最慢的一类局面。
    best = better(best, _meld_and_partial(c, i + 1, melds, partials, cap))
    return best


def shanten(c: list[int], need: int = 4) -> int:
    """向听数。-1 = 已经和了，0 = 听牌，越大越远。

    公式是 `8 - 2*面子 - 搭子 - 雀头`，约束 `面子 + 搭子 + 雀头 <= need + 1`。
    早先写过一版把「面子」也算进了截断里（`- min(m+t, need)`），
    结果一副听牌的四面子手会算成 -4 —— 面子被减了两遍。

    有查表文件就走表（快两个数量级），没有就退回下面的递归实现。
    两套结果必须一致，`test_table.py` 拿十万手牌对拍。

    **2026-12-13：查表路径加了 `_shanten_table_cached` 一层。** `_shanten_table`
    每次都要跑 34 次求和 + 40 次乘法再查表（实测 3.8 μs），而深度搜索里同一副
    13 张手牌会被不同支路反复问到。缓存层把 key 做成 `tuple(c)`，构造约 0.4 μs，
    命中一次就省掉整张表的开销。
    """
    if _table_ready():
        return _shanten_table_cached(tuple(c), need, False)
    return _shanten_cached(tuple(c), need)


def standard_shanten(c: list[int], need: int = 4) -> int:
    """**只看面子手**的向听数，不含七对子 / 国士。

    2026-12-12 新增。`shanten()` 是三条路线的合并口径
    （`min(标准型, 七对子, 国士)`）；形态层需要分开——七对子那条路线的价值
    由 `PotentialConfig.chiitoi` 单独承担，`struct.structure_score` 只看面子手。
    两条路分开定价，免得同一批对子在两处各记一次（见 `开发记录.md` 0.9.178）。

    和 `shanten()` 的关系：

        副露（`need < 4`）  两者恒等——七对子 / 国士都要求门清
        门清                `standard_shanten >= shanten`

    满张（`3*need+2` 张）时判**标准型**和牌；七对子 / 国士和牌在这里不算和。
    """
    if _table_ready():
        return _shanten_table_cached(tuple(c), need, True)
    return _shanten_cached(tuple(c), need, standard_only=True)


#: 某条路线在这一手牌上根本不成立时，`shanten_split` 给出的占位值。
#:
#: 用 99 而不是 `inf`：整个模块的返回值都是整数，混进浮点会让
#: `min()` 之外的地方（比较、序列化、缓存键）都要跟着改。
_NO_ROUTE = 99


@lru_cache(maxsize=1 << 19)
def _split_cached(key: tuple[int, ...], need: int) -> tuple[int, int, int]:
    """`shanten_split` 的缓存层。三条路线各算各的，互不取 min。"""
    c = list(key)
    std = standard_shanten(c, need)      # 有查表文件就走表，和 `shanten()` 同源
    if need != 4:
        # 副露之后七对子 / 国士都不成立（两者都要求门清），只剩面子手。
        return (std, _NO_ROUTE, _NO_ROUTE)
    # 下面两段和 `_shanten_cached` 里那两段**逐行同源**，改一处必须改两处。
    pairs = sum(1 for v in c if v >= 2)
    chi = 6 - pairs if sum(1 for v in c if v > 0) >= 7 else _NO_ROUTE
    kinds13 = sum(1 for i in range(34) if i in YAOCHU and c[i] > 0)
    pair13 = 1 if any(i in YAOCHU and c[i] >= 2 for i in range(34)) else 0
    return (std, chi, 13 - kinds13 - pair13)


def shanten_split(c: list[int], need: int = 4) -> tuple[int, int, int]:
    """三条路线**各自的**向听数：`(面子手, 七对子, 国士)`。

    `shanten()` 返回的是三者的 `min`，这一层不取 min——给你看「哪条路近、
    哪条路远」。不成立的路线给 `_NO_ROUTE`（99），不是 0 也不是负数。

    **恒等式：`min(shanten_split(c, need)) == shanten(c, need)`。**
    对得上的原因：`shanten()` 里七对子 / 国士那两段本来就是独立的 O(1) 公式，
    只在最后 `min` 进 `best`；而和牌（-1）那条路，合并口径判出来了就说明
    三条里至少一条是 -1，`min` 自然也取到它。

    为什么要这一层：`rule.effective_tiles` 的合并口径把「只推进七对子」的
    进张和「推进面子手」的进张加在一起数，但这两类牌的价值不同。拆开之后
    才能给七对子那一部分单独定价（`rule.effective_tiles(..., chiitoi_damp=True)`）。

    2026-12-12 新增。
    """
    return _split_cached(tuple(c), need)


@lru_cache(maxsize=1 << 19)
def _shanten_cached(key: tuple[int, ...], need: int,
                    standard_only: bool = False) -> int:
    """带缓存的那一层。

    一次出牌要评 14 张候选、每张又要试 34 种摸牌，合计几百次调用，
    而其中大量是同一个 counts 反复算。不加这层缓存，单次决策 p99 是 500 ms 量级，
    远超过工程文档 2.3 定的 300 ms 上限。

    `standard_only` 由 `standard_shanten` 传 True：跳过七对子 / 国士那两段，
    和牌判定也换成 `_standard_win`。lru_cache 会把它一起放进缓存键，
    所以合并口径和面子手口径各存一份，互不串味。
    """
    c = list(key)
    if (_standard_win(c, need) if standard_only else is_win(c, need)):
        return -1

    # 一个面子都没有时的向听数 = 2 * need（门清 need=4 就是 8）。
    # 早先这里写死成 8，副露之后 need 变成 3，算出来的向听数就整体偏大 2：
    # 一副已经听牌的 10 张手牌会被算成 2 向听。「能鸣就鸣」一开就会踩到。
    base = 2 * need
    best = base

    # 快路：is_win 已经排除 -1，所以算到 0 就是最优，后面的枚举全是白算。
    # 听牌局面在实战里占比最高，这一条比任何递归剪枝都便宜。
    if need == 4 and not standard_only:
        # 七对子：6 - 对子数
        pairs = sum(1 for v in c if v >= 2)
        if sum(1 for v in c if v > 0) >= 7:
            best = min(best, 6 - pairs)
        # 国士：13 - 已有种类 - 有没有对子
        kinds13 = sum(1 for i in range(34) if i in YAOCHU and c[i] > 0)
        pair13 = 1 if any(i in YAOCHU and c[i] >= 2 for i in range(34)) else 0
        best = min(best, 13 - kinds13 - pair13)

    # 七对子或国士已经算到听牌，标准型不可能更好（-1 已被 is_win 排除）
    if best == 0:
        return 0

    # 标准型：先枚举雀头
    for p in range(34):
        if c[p] >= 2:
            c[p] -= 2
            m, t = _meld_and_partial(c, 0, 0, 0, need + 1)
            c[p] += 2
            if m + t > need:
                t = need - m
            if t >= 0:
                best = min(best, base - 2 * m - t - 1)
                if best == 0:
                    return 0

    # 不要雀头
    m, t = _meld_and_partial(c, 0, 0, 0, need + 1)
    if m + t > need:
        t = need - m
    if t >= 0:
        best = min(best, base - 2 * m - t)

    return best


# ============================ 查表法 ============================
#
# 表由 build_table.py 离线生成。每格一个 uint16，打包 5 个 3-bit 字段：
# `best[m]` = 这个花色在恰好用 m 个面子时，最多能凑出几个搭子。
#
# 为什么能按花色拆开：标准型的面子和搭子都只在同一花色内成立
# （顺子不跨花色，刻子看同种牌）。所以四块各查一次，再合并。
#
# 七对子和国士跨花色，不在表里，还是 O(1) 的公式。
#
# 合并的代价在这一层：四块的面子分配要枚举（m 之和 <= 4，共 70 种），
# 有雀头还要按「雀头出在哪一块」各来一遍。这一步是纯整数运算，没有递归。

_P5 = (1, 5, 25, 125, 625, 3125, 15625, 78125, 390625)
_NA = 5  # best[m] 的「该面子数不可达」标记
_Y13 = tuple(YAOCHU)

# 四块的面子分配，m 之和 <= need（凑满 need 个面子就听牌了）。
# 按 need 分开存：门清 4 个面子，副露 k 组之后只剩 4-k 个要自己凑。
_COMBOS = {
    _n: tuple(
        (m1, m2, m3, m4, m1 + m2 + m3 + m4)
        for m1 in range(_n + 1)
        for m2 in range(_n + 1 - m1)
        for m3 in range(_n + 1 - m1 - m2)
        for m4 in range(_n + 1 - m1 - m2 - m3)
    )
    for _n in range(5)
}

_TABLES = None
_META = None


def _load_tables():
    global _TABLES
    if _TABLES is None:
        from pathlib import Path

        d = Path(__file__).parent
        num, hon = d / "table_num.bin", d / "table_honor.bin"
        # 存成原始字节而不是 .npy：省掉 import numpy（五六十毫秒），
        # 冷启动从 70 ms 降到 3 ms。建表还是用 numpy，运行时不用。
        if num.exists() and hon.exists():
            _TABLES = (num.read_bytes(), hon.read_bytes())
        else:
            _TABLES = (None, None)
    return _TABLES


def _table_ready() -> bool:
    return _load_tables()[0] is not None


def _meta():
    global _META
    if _META is None:
        tn, th = _load_tables()
        _META = ((0, 9, tn), (9, 9, tn), (18, 9, tn), (27, 7, th))
    return _META


def _decode(v):
    """uint16 -> 五个 best 值。"""
    return (v & 7, (v >> 3) & 7, (v >> 6) & 7, (v >> 9) & 7, (v >> 12) & 7)


def _merge4(b0, b1, b2, b3, pair, need):
    """四块合并，返回最小的 `2*need - 2m - t - pair`。"""
    base = 2 * need
    best = base + 1
    for m1, m2, m3, m4, m in _COMBOS[need]:
        t = b0[m1]
        if t == _NA:
            continue
        u = b1[m2]
        if u == _NA:
            continue
        t += u
        u = b2[m3]
        if u == _NA:
            continue
        t += u
        u = b3[m4]
        if u == _NA:
            continue
        t += u
        if m + t > need:
            t = need - m
        v = base - 2 * m - t - pair
        if v < best:
            best = v
    return best


@lru_cache(maxsize=1 << 16)
def _merge4_u16(e0: int, e1: int, e2: int, e3: int, pair: int, need: int) -> int:
    """`_merge4` 的缓存层，key 是查表取出来的**原始 uint16**，不解码。

    **命中率实测 99.0%**：一场 10 局里 331,799 次调用只有 3,154 个 distinct
    `(e0, e1, e2, e3, pair, need)`。因为每个 `e` 只由**一个花色**的 counts 决定
    （9 个位置、每格 0~4），比整手 34 张粗得多——`_shanten_table` 整体去重只有
    21%，到了这一层几乎全中。

    key 直接用 uint16 而不是 `_decode` 之后的五元组：省掉元组构造，也省掉
    `_decode` 本身（原来 3 场被调 137 万次）。`_merge4` 保持纯函数不动，方便
    单独对拍。
    """
    return _merge4(_decode(e0), _decode(e1), _decode(e2), _decode(e3),
                   pair, need)


def _shanten_table(c: list[int], need: int = 4,
                   standard_only: bool = False) -> int:
    """查表版 shanten。结果必须和 `_shanten_cached` 逐一相同。

    `standard_only=True`（由 `standard_shanten` 传）跳过七对子 / 国士，
    只留下面查表算出来的面子手向听。
    """
    tn, th = _load_tables()
    base = 2 * need

    total = 0
    for v in c:
        total += v

    best = base

    # 七对子和国士只有门清（need=4）才可能
    if need == 4 and not standard_only:
        pairs = 0
        kinds = 0
        for v in c:
            if v:
                kinds += 1
                if v >= 2:
                    pairs += 1
        if kinds >= 7:
            best = 6 - pairs
        k13 = 0
        p13 = 0
        for i in _Y13:
            v = c[i]
            if v:
                k13 += 1
                if v >= 2:
                    p13 = 1
        v13 = 13 - k13 - p13
        if v13 < best:
            best = v13

    # 和牌要 3*need + 2 张；不够这么多张时，算到 0 就可以停（0 已是下界）
    short = total != 3 * need + 2
    if best <= 0 and short:
        return best

    i0 = (c[0] + c[1] * 5 + c[2] * 25 + c[3] * 125 + c[4] * 625
          + c[5] * 3125 + c[6] * 15625 + c[7] * 78125 + c[8] * 390625)
    i1 = (c[9] + c[10] * 5 + c[11] * 25 + c[12] * 125 + c[13] * 625
          + c[14] * 3125 + c[15] * 15625 + c[16] * 78125 + c[17] * 390625)
    i2 = (c[18] + c[19] * 5 + c[20] * 25 + c[21] * 125 + c[22] * 625
          + c[23] * 3125 + c[24] * 15625 + c[25] * 78125 + c[26] * 390625)
    i3 = (c[27] + c[28] * 5 + c[29] * 25 + c[30] * 125 + c[31] * 625
          + c[32] * 3125 + c[33] * 15625)
    idxs = (i0, i1, i2, i3)

    o = i0 + i0
    e0 = tn[o] | (tn[o + 1] << 8)
    o = i1 + i1
    e1 = tn[o] | (tn[o + 1] << 8)
    o = i2 + i2
    e2 = tn[o] | (tn[o + 1] << 8)
    o = i3 + i3
    e3 = th[o] | (th[o + 1] << 8)

    v = _merge4_u16(e0, e1, e2, e3, 0, need)
    if v < best:
        best = v
        if best <= 0 and short:
            return best

    # 有雀头：对子出在哪一块，就把那一块重查一次
    for bi, (start, n, tb) in enumerate(_meta()):
        for i in range(start, start + n):
            if c[i] >= 2:
                o = 2 * (idxs[bi] - 2 * _P5[i - start])
                ne = tb[o] | (tb[o + 1] << 8)
                if bi == 0:
                    v = _merge4_u16(ne, e1, e2, e3, 1, need)
                elif bi == 1:
                    v = _merge4_u16(e0, ne, e2, e3, 1, need)
                elif bi == 2:
                    v = _merge4_u16(e0, e1, ne, e3, 1, need)
                else:
                    v = _merge4_u16(e0, e1, e2, ne, 1, need)
                if v < best:
                    best = v
                    if best <= 0 and short:
                        return best

    return best


@lru_cache(maxsize=1 << 17)
def _shanten_table_cached(key: tuple[int, ...], need: int,
                          standard_only: bool) -> int:
    """`_shanten_table` 的缓存层（2026-12-13）。

    `_shanten_table` **只读**入参（`total` 求和、`c[i]` 取值、编码），
    所以按 `(tuple(c), need, standard_only)` 缓存是安全等价。

    `standard_only` 进 key：面子手和合并口径是两个不同的值，混用会算错。
    """
    return _shanten_table(list(key), need, standard_only)
