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

## 分数的定义

对打完之后的牌做一次「面子 + 搭子」的分解，取最优的拆法，按搭子种类给分：

| 结构 | 分 | 说明 |
|---|---|---|
| 两面（23、78…） | **2.0** | 进 8 张、必然是两面听牌 |
| 嵌张（13、68…） | **0.5** | 进 4 张，听牌必是嵌张 |
| 边张（12、89） | **0.3** | 进 4 张，但只剩一侧，且带幺九 |
| 对子 | **0.8** | 雀头 / 双碰候补 |
| 孤张 | **0** | 本来就没有结构可言 |
| 面子 | **0** | 已经成型，向听和 `eff` 都算过了 |

**孤张给 0，边张只给 0.3**，是照着实测标定的：4 巡两向听、拆边张能做出断平
的那种局面，人类打浮牌和拆边张的权重是相近的。也就是说

    打掉浮牌（孤张 0 → 少了 0）≈ 拆掉边张（0.3 → 少了 0.3）

两者在形态分上差 0.3，落在噪声里，不会一边倒。边张要是给成和两面一个量级，
bot 就会宁可留着一手孤张也不肯碰边张，那是另一种偏。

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
RYANMEN = 2.0    #: 两面搭子（23、78 → 进 1/4 或 6/9，八张）
PAIR = 0.8       #: 对子（雀头 / 双碰候补）
KANCHAN = 0.5    #: 嵌张（13、68 → 只进中间那张，四张）
PENCHAN = 0.3    #: 边张（12、89 → 只进一侧，四张，而且带幺九）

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


def structure_score(counts, need: int = 4, chiitoi_pair: float = 0.0,
                    excess_pair_penalty: float = 0.0) -> float:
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
    对子的 0.8 同一量纲；之后还会乘 `Weights.struct`）。按 `excess_pairs`
    （面子手最优拆法剩下的 pair 组；顺子+搭子拆掉的不算），再取超过 2 的部分。**只在一般型路线分 > 七对子分项
    时由调用方传入非零值**（2026-12-16 用户口径），本函数不碰 `yaku_parts`；
    默认 0 = 不改旧口径。扣后允许为负，不再夹下限。
    """
    if sum(counts) != 3 * need + 1:
        return 0.0
    _melds, base, _groups = _cached(tuple(counts), need)
    if chiitoi_pair and need == 4:
        base += chiitoi_pair * _pair_count(counts)
    if excess_pair_penalty:
        base -= excess_pair_penalty * excess_pairs(counts)
    return base
