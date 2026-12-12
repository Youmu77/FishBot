"""这一局打算做哪个役——把「风格」变成一份权重补丁。

    kind, suit = style.patch(state)   # 两份表，直接塞进 Weights

## 为什么单独一层

场况塌缩成标量（`planner`）管的是「外面」——还剩几局、差多少点。风格管的是
「手里」——这一局我打算朝哪个役做。两者都只往执行器送数：执行器不读点数，
也不读「意图」，它只拿到一份权重表。

## 断幺走 kind，混一色走 suit

`Weights.kind` 的下标是 `tile_kind`，而 `tile_kind` **只分一到九、不分万筒索**
——同样是「三」，万筒索都是一档。所以：

- **断幺**能在 `kind` 里表达（1/9 和字牌拉高、中张压低）
- **混一色**表达不了，得用 `Weights.suit`（万/筒/索三格，2026-12-07 加的）

正的都读作「更想打出去」，和 `kind` 同号。**这个符号反了会把整个策略翻过来**
——「留中张打幺九」会变成「死守幺九、赶着打中张」，而且顺位照样有变化，看不出来。
`tests/test_style.py` 里有一条拿定死的手牌盯着它。

## 触发条件是确定性的

设计里每条带一个概率（`min(1, 0.7+0.1d-0.15×向听)` 之类）。这里换成「概率过半
就触发」，因为自对抗要可复现：`play_lineup` 靠 seed 对齐，随机数一进来同一局
两次跑出来的对手就不一样了。

换算过来差别很小：那些公式在条件成立时本来就落在 0.5 以上。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace

from .rule import dora_set, is_terminal_or_honor, tile_kind
from .shape import shanten
from .tiles import counts_of

#: 断幺的牌种权重，下标同 `tile_kind`（1~9 是一~九，10~15 是字牌）。
#:
#: 以 `bias=1` 的相对值，用时整体乘 `bias`。和 `DEFAULT_KIND_WEIGHTS` 同向但更狠：
#: 默认那张表是「人的一般手感」，这张是「我这一局就奔断幺去」。
_TANYAO = (0.0,
           2.0, 0.5, -0.5, -1.0, -1.0, -1.0, -0.5, 0.5, 2.0,
           1.5, 1.5, 1.5, 1.5, 1.5, 1.5)

#: 混一色的字牌权重**不是一个常量表**，得按手牌算——见 `_honitsu_kind`。
#:
#: 只给一张常量表的话只能用「字牌一律留」或「一律打」两种口径，两边都不对：
#: 混一色靠字牌凑面子，所以对子该留；可**单张**字牌留着占位，晚打还是生张，
#: 比别的花色里的中张更该先处理掉。

#: 七对子的牌型权重，下标是 `kind_n`（同花色最近距离，见 `rule.kind_n`）。
#:
#: **这个模式必须用 `kind_n`，`kind` 表达不了。** 七对子的核心是「留对子、打孤张」，
#: 而 `kind` 只分「一~九 / 字牌」，一张 3m 是对子里的还是孤张，`kind` 分不出来；
#: `kind_n` 的 0 档正是「手里有两张以上」，这是唯一能表达的地方。
#:
#: 正数 = 更想打出去。0 档压到 −3：宁可少两张有效牌也要留住对子。1/2 档（搭子）
#: 只轻推一下——七对子确实不需要搭子，但早期拆搭子等于自断普通形那条路，
#: 而 `shanten` 取的是普通形/七对子的较小值，拆早了可能两边都亏。
_CHIITOI_KIND_N = (
    -3.0,   # 0 对子：留
    0.5,    # 1 紧邻：搭子，别急着拆
    0.5,    # 2 隔一张
    1.5,    # 3 隔两张：孤张
    1.5,    # 4
    1.5,    # 5
    1.5,    # 6
    1.5,    # 7
    1.5,    # 8
    1.5,    # 9 一门空
)

#: 支持的模式。
_MODES = ("tanyao", "honitsu", "chiitoi")


@dataclass(frozen=True)
class StyleConfig:
    """**默认关着**。关着时 `patch()` 返回 `None`，权重表一个字不动。"""

    enabled: bool = False
    #: 走哪条路。``"tanyao"`` 断幺九 / ``"honitsu"`` 混一色 / ``"chiitoi"`` 七对子。
    mode: str = "tanyao"
    #: 断幺：手上宝牌（含赤）至少几张才开始奔。
    min_dora: int = 2
    #: 混一色：某一种花色至少几张。
    min_suit_tiles: int = 5
    #: 七对子：手里至少几个对子才开始奔。
    #:
    #: 4 个对子时七对子二向听（`6 − pairs`），还剩 5 个位置凑对——早了。
    #: 但 5 个对子就已经很明确，4 是「已经开始偏」的起点。要更保守就抬到 5。
    min_pairs: int = 4
    #: 补丁强度。3.0 大约是「宁可少扔三张有效牌也要先把这张打掉」。
    bias: float = 3.0

    def __post_init__(self) -> None:
        if self.mode not in _MODES:
            raise ValueError(f"StyleConfig.mode 只能是 {_MODES}，得到 {self.mode!r}")
        if self.bias <= 0:
            raise ValueError(f"StyleConfig.bias 要大于 0，得到 {self.bias!r}")


def _on_from_env() -> bool:
    v = os.environ.get("MJ_STYLE", "").strip().lower()
    return v not in ("", "0", "off", "false", "no")


def _mode_from_env() -> str:
    """`MJ_STYLE_MODE=tanyao|honitsu|chiitoi`。不设或写错都退回 `tanyao`。

    **加这个是为了 A/B**：原来 `mode` 只能靠代码里 `configure(cfg=...)` 换，
    跑对照实验得改脚本。写错时退回默认而不是报错——环境变量那种场合，
    一个拼错的名字不该让整场跑不出来。
    """
    v = os.environ.get("MJ_STYLE_MODE", "").strip().lower()
    return v if v in _MODES else "tanyao"


STYLE_DEFAULT = StyleConfig(enabled=_on_from_env(), mode=_mode_from_env())


def configure(enabled: bool | None = None, cfg: StyleConfig | None = None) -> None:
    """运行时改配置。和 `meld` / `scope` 一个规矩：先整份换，再只改开关。"""
    global STYLE_DEFAULT
    base = cfg if cfg is not None else STYLE_DEFAULT
    STYLE_DEFAULT = base if enabled is None else replace(base, enabled=enabled)


def current() -> StyleConfig:
    return STYLE_DEFAULT


# ── 判断 ────────────────────────────────────────────────────────


def _dora_count(state, me: int) -> int:
    """手上（含副露）几张宝牌：表宝 + 赤。和 `act._dora_count` 同一个口径。"""
    counts = counts_of(state.hand)
    for m in state.melds[me]:
        for t in m["tiles"]:
            counts[t] += 1
    dora = dora_set(state.dora_markers)
    return state.my_red + sum(counts[t] for t in dora)


def _tanyao_ok(state, me: int, cfg: StyleConfig) -> bool:
    d = _dora_count(state, me)
    if d < cfg.min_dora:
        return False
    # 宝牌要是幺九，做断幺等于把宝牌当废牌扔——那就不奔了。
    dora = dora_set(state.dora_markers)
    if dora and all(is_terminal_or_honor(t) for t in dora):
        return False
    n = shanten(counts_of(state.hand), 4 - len(state.melds[me]))
    # 设计里的概率 `min(1, 0.7+0.1d-0.15s)` 过半，整理成这个式子。
    return 2 * d - 3 * n > -4


def _honitsu_suit(state, me: int, cfg: StyleConfig) -> int | None:
    counts = counts_of(state.hand)
    per = [sum(counts[i * 9:(i + 1) * 9]) for i in range(3)]
    best = per.index(max(per))
    return best if per[best] >= cfg.min_suit_tiles else None


def _honitsu_kind(state, me: int, cfg: StyleConfig):
    """混一色的字牌权重，按「对子 / 生张 / 见过」分三档：

    - **对子**（该档 ≥2 张）：留着能碰成役，`-1.5`。
    - **单张生张**：打出去有风险，**排在别的花色数牌之后**（`+0.3`，低于他色的
      `+1`）。留着等摸对，真到没牌可打的时候再说。
    - **单张且场上见过**：安全的浮牌，**比别色数牌更早打掉**（`+3.5`），腾地方。

    数目档（1~9）全留给 `Weights.suit`——`kind` 只分「一~九」不分花色，「留万打筒」
    它表达不了。这张表只填字牌那五档。

    档位是合并的（三元那档把白发中放在一起），所以「中中 + 白」会被判成对子留。
    精度到这儿为止。
    """
    counts = counts_of(state.hand)
    seen = counts_of(state.all_seen())
    seat, rnd = state.seat_wind(me), state.round_wind()
    kinds = {t: tile_kind(t, seat, rnd) for t in range(27, 34)}

    per: dict[int, dict] = {}
    for t, k in kinds.items():
        if counts[t] == 0:
            continue
        d = per.setdefault(k, {"n": 0, "live": 0})
        d["n"] += counts[t]
        if seen[t] == 0:
            d["live"] += 1

    rows = [0.0] * 16
    for k, d in per.items():
        if d["n"] >= 2:
            rows[k] = -1.5
        elif d["live"]:
            rows[k] = 0.3
        else:
            rows[k] = 3.5
    return tuple(v * cfg.bias for v in rows)


def _chiitoi_ok(state, me: int, cfg: StyleConfig) -> bool:
    """七对子：门清 + 对子数够。

    **不用 `shanten()` 判。** 它返回的是「普通形 / 七对子 / 国士」三者的最小值，
    普通形二向听的手牌会显示成 2，那样就分不清「是真的在凑七对子」还是「普通形
    刚好也两向听」。这里直接数对子。

    副露一条就不做——七对子要求门清，这是规则不是权重。
    """
    if state.melds[me]:
        return False
    counts = counts_of(state.hand)
    return sum(1 for v in counts if v >= 2) >= cfg.min_pairs


def intent(state, cfg: StyleConfig | None = None) -> str | None:
    """这一局打算做什么。``None`` = 没打算，按默认牌效打。"""
    if cfg is None:
        cfg = STYLE_DEFAULT
    if not cfg.enabled:
        return None
    me = state.me or 0
    if cfg.mode == "honitsu":
        return "honitsu" if _honitsu_suit(state, me, cfg) is not None else None
    if cfg.mode == "chiitoi":
        return "chiitoi" if _chiitoi_ok(state, me, cfg) else None
    return "tanyao" if _tanyao_ok(state, me, cfg) else None


def patch(state, cfg: StyleConfig | None = None):
    """算一份权重补丁。返回 ``(kind, suit, kind_n)``，不用的那几维给 `None`。

    **三个分量都是「未设」时返回 `None`**（不是三个 `None` 的元组）——调用方
    据此判断「这一局没有风格」，不要覆盖原表。

    三维是按「能被这张表表达」分的：

    - `kind`（下标 `tile_kind`，一~九 / 字牌）：断幺、混一色的字牌档
    - `suit`（万/筒/索三格）：混一色留哪一色
    - `kind_n`（下标 = 同花色最近距离，0 档是对子）：**七对子只能走这一维**
    """
    if cfg is None:
        cfg = STYLE_DEFAULT
    what = intent(state, cfg)
    if what is None:
        return None
    me = state.me or 0
    if what == "chiitoi":
        return (None, None,
                tuple(v * cfg.bias for v in _CHIITOI_KIND_N))
    if what == "honitsu":
        suit = _honitsu_suit(state, me, cfg)
        if suit is None:
            return None
        # 两份都给：`suit` 管「留哪一色」，`kind` 管「字牌留不留」。
        # 只给 `suit` 的话，字牌会照默认表一起被扔掉——混一色本来就要靠字牌凑
        # 面子，那样等于自己拆自己的手。
        return (_honitsu_kind(state, me, cfg),
                tuple(-2.0 * cfg.bias if i == suit else cfg.bias
                      for i in range(3)),
                None)
    return (tuple(v * cfg.bias for v in _TANYAO), None, None)
