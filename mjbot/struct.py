#!/usr/bin/env python3
"""手牌的**形态分**：这一副牌里好搭子有多少，坏搭子有多少，用「分」表示。

    from mjbot.struct import structure_score
    structure_score(counts13, need=4)   # → float

## 为什么单独一项

`eff`（有效牌枚数）已经管了「几张进张」，但它不区分**进张从哪来**：
一个两面搭子和一个边张搭子，只要最后算出来的枚数一样，打分就看不出差别。
而听牌时是两面还是嵌张，取决于现在留着的是哪种搭子。

`Weights.kind` 管的是另一件事——「这张牌本身值不值得先打掉」。它的档位
（幺九 2.4 / 二八 1.2 / 四五六 −0.8）是按**孤张**定的：一张 2 摆在手里没
邻居时，先打它确实不亏。问题是它只看这张牌自己，不看旁边有没有牌：

    2s 孤零零                  → 打掉它，+1.2 是对的
    234s 里的 2s               → 打掉它拆掉一整个顺子，+1.2 就是重罚

这一项补的就是这个缺口。

## 分数的定义（2026-12-17：统一价值贪心）

对打完之后的牌（`3*need+1` 张）用**统一价值的贪心**选牌组：面子（顺子 / 刻子）
按 `Weights.menzu` 的有效分、搭子按 `原始分 × Weights.struct` 的有效分，从高到低
贪心取不重叠的牌组，最多 **6 组**（`MAX_GROUPS`）；恰好 6 组时，第 6 个牌组按
`struct_sixth_scale`（默认 0.8）计入。不再「面子数优先」：3457 可以按当前权重
拆成 345+7（面子）或 34+57（两面+嵌张），选哪条路由重标后的价值决定（复合型
加成）。`structure_terms()` 返回 `(shape, menzu)`：`shape` 是搭子**原始分**
（第 6 组若是搭子也按 0.8 折），`menzu` 是**等效面子数**（第 6 组若是面子同样
×0.8）；调用方再分别乘 `Weights.struct` / `Weights.menzu`。

搭子默认分值（模块常量只是默认；真正可扫的是 `PotentialConfig.struct_*`，
`Weights.menzu / Weights.struct` 是面子的等价原始分）：

| 结构 | 默认分 | 说明 |
|---|---|---|
| 两面（23、78…） | **1.5** | 进 8 张、必然是两面听牌 |
| 嵌张（13、68…） | **0.5** | 进 4 张，听牌必是嵌张 |
| 边张（12、89） | **0.15** | 进 4 张，但只剩一侧，且带幺九 |
| 对子 | **1.1** | 雀头 / 双碰候补 |
| 孤张 | **0** | 本来就没有结构可言 |
| 面子 | 见 `Weights.menzu` | 成形组按 `menzu / struct` 的等价原始分参与贪心排序 |

2026-12-17 用户按 group4 9600 半庄判读改默认：两面 2.0→**1.5**、对子 0.8→**1.1**、
`Weights.menzu` 2.7→**2.3**（对子维持 1.1 时略降面子、两面权重）。
2026-12-18 用户按臂3方案改默认：边张 0.3→**0.15**、第 6 组倍率 0.6→**0.8**。

**罚分（默认全关）**：选出的前 6 组里没有任何对子 → 扣 `struct_no_pair_penalty`
（原始分）；选出的总组数（面子+搭子+对子）< `need+1`（门清为 5）→ 整块结构分乘
`(1 - struct_few_groups_penalty) ** ((need+1) - n)`（缺组递进打折）。

## 不进 `eff`，也不替代 `eff`

这一项**不减去** `eff` 已经算过的进张，只补形状这一维。理由是两者的量纲虽然
都是「分」（1 分 ≈ 1 张进张），但方向不同：`eff` 说「还能进几张」，这一项说
「进的那几张是什么形状」。重复计分的风险在两面这一档最明显（8 张进张已经让
`eff` 领先 4 分），所以 `Weights.struct` 的默认值取小，让它在 `eff` 并列时
才起作用——而那正是问题发生的地方。
"""

from __future__ import annotations

from functools import lru_cache

#: 各结构的价值，单位「分」（1 分 ≈ 1 张进张）。
RYANMEN = 1.5    #: 两面搭子（23、78 → 进 1/4 或 6/9，八张）
PAIR = 1.1       #: 对子（雀头 / 双碰候补）
KANCHAN = 0.5    #: 嵌张（13、68 → 只进中间那张，四张）
PENCHAN = 0.15   #: 边张（12、89 → 只进一侧，四张，而且带幺九）

SIXTH_SCALE = 0.8          #: 第 6 个参与计分的牌组按这个倍率计入
MAX_GROUPS = 6             #: 成型面子 + 参与计分的搭子/对子 的上限
DEFAULT_MELD_EQUIV = 2.3 / 0.7122   #: 现行 Weights.menzu / Weights.struct

_Z = 27          #: 字牌的起始 id


def _dfs(c: list[int], i: int, melds: int, partials: int,
         cap: int) -> tuple[int, float, tuple]:
    """从第 i 种牌往后拆，返回 `(面子数, 搭子分, 搭子列表)`。

    `cap` = 面子 + 搭子的上限。

    **面子数必须排在分数前面比。** 成型的面子向听和 `eff` 都已经算过了，
    这里加不加分都不影响它；但如果只比分数，DFS 会把 `234m` 拆成 `23m`（两面
    2.0）+ `4m`（孤张 0），因为 2.0 > 0——一手好好的顺子被算成「有一个两面
    搭子」，结构分凭空涨两分，越会拆的牌反而越高分。所以先比面子，面子一样多
    才比搭子分。

    **搭子列表**留着给后续「四档拆项」用（0.9.203 第 4 条）：它带每组的种类和
    是哪两张牌。
    元素是 `(kind, 前一张, 后一张, 分值)`，`kind` ∈ `run` / `kan` / `pair`；
    对子的两张相同，后一张记 `-1`。
    """
    if melds + partials >= cap:
        return melds, 0.0, ()
    while i < 34 and c[i] == 0:
        i += 1
    if i == 34:
        return melds, 0.0, ()

    # 这一组一张都不用
    best = _dfs(c, i + 1, melds, partials, cap)

    def offer(m: int, s: float, g: tuple) -> None:
        nonlocal best
        if m > best[0] or (m == best[0] and s > best[1]):
            best = (m, s, g)

    # 刻子
    if c[i] >= 3:
        c[i] -= 3
        m, s, g = _dfs(c, i, melds + 1, partials, cap)
        c[i] += 3
        offer(m, s, g)
    # 顺子
    if i < _Z and i % 9 <= 6 and c[i + 1] and c[i + 2]:
        c[i] -= 1
        c[i + 1] -= 1
        c[i + 2] -= 1
        m, s, g = _dfs(c, i, melds + 1, partials, cap)
        c[i] += 1
        c[i + 1] += 1
        c[i + 2] += 1
        offer(m, s, g)
    # 对子
    if c[i] >= 2:
        c[i] -= 2
        m, s, g = _dfs(c, i, melds, partials + 1, cap)
        c[i] += 2
        offer(m, s + PAIR, g + (("pair", i, -1, PAIR),))

    if i < _Z:
        # 相邻两张：12 / 89 是边张，其余是两面
        if i % 9 <= 7 and c[i + 1]:
            w = PENCHAN if i % 9 in (0, 7) else RYANMEN
            c[i] -= 1
            c[i + 1] -= 1
            m, s, g = _dfs(c, i, melds, partials + 1, cap)
            c[i] += 1
            c[i + 1] += 1
            offer(m, s + w, g + (("run", i, i + 1, w),))
        # 隔一张：嵌张
        if i % 9 <= 6 and c[i + 2]:
            c[i] -= 1
            c[i + 2] -= 1
            m, s, g = _dfs(c, i, melds, partials + 1, cap)
            c[i] += 1
            c[i + 2] += 1
            offer(m, s + KANCHAN, g + (("kan", i, i + 2, KANCHAN),))

    return best


@lru_cache(maxsize=1 << 16)
def _cached(key: tuple[int, ...], need: int) -> tuple:
    """缓存 `(面子数, 搭子分, 搭子列表)`。

    缓存的是**拆法**不是最终分：`chiitoi_pair` 是 `structure_score` 那一层
    才用的参数，不影响同一副手牌怎么拆，所以不进这个键。
    """
    # 面子和搭子加起来超过 need + 1 就不再贡献结构了，和 `shanten` 的 `cap` 同一个道理
    return _dfs(list(key), 0, 0, 0, need + 1)


def _pair_count(counts) -> int:
    """七对子的对子数：**恰好 2 张或 4 张**算一对，刻子（3 张）不算。

    和 `potential.yaku_parts` 里七对子那一项同一个口径（`potential.py:2004`）：
    三张同种在七对子里只能是「一对 + 一张废牌」，而这种手牌通常该走面子，
    不该白拿七对子的分。
    """
    return sum(1 for c in counts if c == 2 or c == 4)


@lru_cache(maxsize=1 << 16)
def _structural_pairs(key: tuple[int, ...], need: int) -> int:
    """面子手最优拆法里剩下的 `pair` 组数（供 `excess_pairs` 用）。

    `cap = need + 2`：`_cached` 的 need+1 只够结构分用，会把 6 对子截成 5 对；
    多留两格让 13 张最多 6 对都数得到。
    """
    _melds, _score, groups = _dfs(list(key), 0, 0, 0, need + 2)
    return sum(1 for g in groups if g[0] == "pair")


def excess_pairs(counts, need: int = 4, free: int = 2) -> int:
    """结构性「多余对子」数：超过 `free` 的部分（2026-12-16 用户口径修订）。

    **不在 counts 上直接数 c==2/4**，而是吃面子手最优拆法（`_dfs`：先比面子数、
    再比搭子分）剩下的 `pair` 组数。这样「顺子 + x」的形状不再误罚：

        33445m = 345m 顺子 + 34m 两面 → 0 个对子
        6778m  = 678m 顺子 + 67m 两面 → 0 个对子
        223344m = 两组相同顺子（成型一杯口） → 0 个对子

    6 对子无顺子的手牌仍能数到 6 对（`_dfs` 的 `cap=need+2`）。四张同种由
    拆法决定：能当刻子（或顺子）用掉就不算对子，不再固定按 `c==4` 算 1 对。
    副露（`need<4`）时同样按面子手拆法数手上剩下的牌。
    """
    return max(0, _structural_pairs(tuple(counts), need) - free)


_KIND_ORDER = {"triplet": 0, "seq": 1, "ryanmen": 2, "pair": 3,
               "kanchan": 4, "penchan": 5}
_MELD_KINDS = ("seq", "triplet")


def meld_equiv_for(struct_weight: float, menzu_weight: float) -> float:
    """面子在「搭子原始分」单位下的等价价值（统一价值贪心比较用）。

    面子实际得 `menzu_weight`、每个搭子原始分还会乘 `struct_weight`，所以
    同一把尺子下 `等价 raw = menzu_weight / struct_weight`。
    `struct_weight <= 0` 而 `menzu_weight > 0` 时面子是唯一有效项，返回 +inf
    （面子优先）；两者都 <=0 时返回默认权重比（只影响不参与计分的 shape 字段）。
    """
    if struct_weight > 0:
        return menzu_weight / struct_weight
    if menzu_weight > 0:
        return float("inf")
    return DEFAULT_MELD_EQUIV


def _greedy_groups(key: tuple[int, ...], *, ryanmen: float, pair: float,
                   kanchan: float, penchan: float,
                   meld_equiv: float) -> list[tuple]:
    """统一价值贪心：每步取当前不重叠候选里有效价值最高的一组。

    返回 `[(kind, 起始牌, 有效价值, 消耗的牌元组), ...]`，按选中顺序（价值不增）。
    候选：顺子 / 刻子（价值 = `meld_equiv`）、两面、对子、嵌张、边张（价值 = 原始分）。
    排序键 `(-价值, 起始牌, 种类序)`：同分时起始牌小者优先；同起始牌同分时
    刻子先于顺子（否则 1112345 会先取 123 顺子，拆成 11 对子 + 45 两面，
    丢掉一个面子）。3457 的两面候选 34 / 45 同分，取 34 后还能取 57 嵌张，
    这就是复合型 34+57 的来源。只选有效价值 >0 的组——`meld_equiv=0`
    （`Weights.menzu=0`）时面子没有价值，贪心会把它拆成搭子（统一价值的预期）；
    最多 `MAX_GROUPS` 组；贪心不做回溯。
    """
    c = list(key)
    selected: list[tuple] = []
    while len(selected) < MAX_GROUPS:
        best = None
        best_key = None
        for i in range(34):
            n = c[i]
            if n <= 0:
                continue
            cands = []
            if n >= 3:
                cands.append(("triplet", i, meld_equiv, (i, i, i)))
            if n >= 2:
                cands.append(("pair", i, pair, (i, i)))
            if i < _Z:
                r = i % 9
                if r <= 7 and c[i + 1] > 0:
                    if r in (0, 7):
                        cands.append(("penchan", i, penchan, (i, i + 1)))
                    else:
                        cands.append(("ryanmen", i, ryanmen, (i, i + 1)))
                if r <= 6 and c[i + 2] > 0:
                    cands.append(("kanchan", i, kanchan, (i, i + 2)))
                if r <= 6 and c[i + 1] > 0 and c[i + 2] > 0:
                    cands.append(("seq", i, meld_equiv, (i, i + 1, i + 2)))
            for cand in cands:
                kind, start, value, _tiles = cand
                if value <= 0:
                    continue
                sk = (-value, start, _KIND_ORDER[kind])
                if best_key is None or sk < best_key:
                    best_key = sk
                    best = cand
        if best is None:
            break
        _kind, _start, _value, tiles = best
        for t in tiles:
            c[t] -= 1
        selected.append(best)
    return selected


def structure_terms(counts, need: int = 4, chiitoi_pair: float = 0.0,
                    excess_pair_penalty: float = 0.0, *,
                    ryanmen: float = RYANMEN, pair: float = PAIR,
                    kanchan: float = KANCHAN, penchan: float = PENCHAN,
                    sixth_scale: float = SIXTH_SCALE,
                    meld_equiv: float = DEFAULT_MELD_EQUIV,
                    no_pair_penalty: float = 0.0,
                    few_groups_penalty: float = 0.0) -> tuple[float, float]:
    """统一价值贪心下的 `(shape, menzu)`。

    `shape`：搭子原始分（已含第 6 组 0.8 折；`chiitoi_pair` 加分、`excess_pair_penalty`
    扣分仍按旧口径叠加）——之后乘 `Weights.struct`。
    `menzu`：等效面子数（第 6 组若为面子按 `sixth_scale` 折；缺组递进系数也乘它）
    ——之后乘 `Weights.menzu`。
    `no_pair_penalty`：选中的前 6 组没有对子时从 `shape` 原始分扣这么多。
    `few_groups_penalty`：总组数 n（面子+搭子+对子）< `need+1` 时，两项都乘
    `(1 - p) ** ((need+1) - n)`；0 = 关。
    """
    if sum(counts) != 3 * need + 1:
        return 0.0, 0.0
    selected = _greedy_groups(tuple(counts), ryanmen=ryanmen, pair=pair,
                              kanchan=kanchan, penchan=penchan,
                              meld_equiv=meld_equiv)
    n = len(selected)
    melds = float(sum(1 for kind, _s, _v, _t in selected
                      if kind in _MELD_KINDS))
    raw = sum(v for kind, _s, v, _t in selected if kind not in _MELD_KINDS)
    has_pair = any(kind == "pair" for kind, _s, _v, _t in selected)
    if n >= MAX_GROUPS:
        sixth_kind, _s, sixth_value, _t = selected[MAX_GROUPS - 1]
        if sixth_kind in _MELD_KINDS:
            melds -= (1.0 - sixth_scale)
        else:
            raw -= (1.0 - sixth_scale) * sixth_value
    if chiitoi_pair and need == 4:
        raw += chiitoi_pair * _pair_count(counts)
    if excess_pair_penalty:
        raw -= excess_pair_penalty * excess_pairs(counts)
    if no_pair_penalty and not has_pair:
        raw -= no_pair_penalty
    if few_groups_penalty:
        mult = (1.0 - few_groups_penalty) ** max(0, (need + 1) - n)
    else:
        mult = 1.0
    return raw * mult, melds * mult


def structure_score(counts, need: int = 4, chiitoi_pair: float = 0.0,
                    excess_pair_penalty: float = 0.0, **kwargs) -> float:
    """这一手牌（`3*need+1` 张）的形态分。越大越好。

    `chiitoi_pair`：**每个对子的七对子加分**，只对 `need == 4`（门清）生效。
    默认 0 = 完全不改变面子手那套口径。

    ## 为什么要 `chiitoi_pair`（2026-12-12，用户定「选 B」）

    `shape.shanten()` 返回 `min(标准型, 七对子)`，`rule.effective_tiles()` 按
    「min 降不降」算进张——**这两层都把两条路线合并了**。而这里的 `_dfs`
    只拆面子手，七对子一个字都没有，所以**口径不合并**。

    后果是「七对子向听 == 面子手向听」的手牌被系统性高估：面子手拆出来的
    两面搭子按 2.0 记了分，但那个搭子的进张恰好就是七对子要凑的对子——
    同一张牌在 `eff` 里记一次、在这里又按「两面」记一次，而且理由还是错的。

    实测那一手（东三局 `evs[449]`，5 对子、两条路线都是 1 向听）：
    打 1m 的 `shape = 4.40`（234m + 23m 两面 + 3 对子），打 6p 的 `shape = 2.40`
    （2 面子 + 3 对子）。但两边七对子进张**完全相同**（4m/4p + 一张单张），
    打 6p 还多 6 枚面子手进张。`Weights.struct` 0.356 把这个假差放大成 0.712 分，
    直接决定了选 1m。

    ## 为什么系数要和 `PotentialConfig.chiitoi` 联合标定

    役种层已经在给「对子数」定价了（`chiitoi` 满值 4.684，进度 = 对子数 / 6，
    再被 `chiitoi_run_damp` 按顺子强度压）。这个参数是**同一个变量的第二个
    价格**，两个系数谁大谁小会互相改写排序——单独扫一个会被另一个抵消。
    见 `开发记录.md` 0.9.178 和 `参数语义.md`。

    `excess_pair_penalty`：每个「超出的对子」从形态分里扣多少（原始分，和
    对子的 1.1 同一量纲；之后还会乘 `Weights.struct`）。按 `excess_pairs`
    （面子手最优拆法剩下的 pair 组；顺子+搭子拆掉的不算），再取超过 2 的部分。**只在一般型路线分 > 七对子分项
    时由调用方传入非零值**（2026-12-16 用户口径），本函数不碰 `yaku_parts`；
    默认 0 = 不改旧口径。扣后允许为负，不再夹下限。

    **2026-12-17 起**本函数只是 `structure_terms(...)[0]`：走统一价值贪心（最多
    6 组、第 6 名 ×0.8；新参数全部以关键字参数传给 `structure_terms`）。默认
    `meld_equiv = 2.3 / 0.7122`（现行 `Weights.menzu / Weights.struct`）；`feat` /
    `rule` 会按当时 `rule.current()` 的真实权重比值传入，并用
    `structure_terms(...)` 同时取 `(shape, menzu)`。
    """
    return structure_terms(
        counts, need, chiitoi_pair=chiitoi_pair,
        excess_pair_penalty=excess_pair_penalty, **kwargs)[0]
