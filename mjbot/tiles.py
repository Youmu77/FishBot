"""牌的内部表示，以及和 mjai 牌名之间的互转。

内部一律用 0..33 的整数表示「牌的**种类**」：

    0..8    1m..9m
    9..17   1p..9p
    18..26  1s..9s
    27..30  E S W N   （东南西北）
    31..33  P F C     （白发中）

赤五（`5mr` / `5pr` / `5sr`）在种类上和普通五**是同一个数**，是否赤单独记。
理由是：判和了型、算向听只需要种类；赤五只在算番时才有意义。
混在一起会让整套判定多一层分支，而收益只有「算番时省一次查表」。

`"?"`（别人手里的未知牌）转出来是 `None`。
"""

#: 0..33 对应的 mjai 牌名
NAMES: tuple[str, ...] = tuple(
    [f"{n}m" for n in range(1, 10)]
    + [f"{n}p" for n in range(1, 10)]
    + [f"{n}s" for n in range(1, 10)]
    + ["E", "S", "W", "N", "P", "F", "C"]
)

NAME_TO_ID: dict[str, int] = {n: i for i, n in enumerate(NAMES)}

#: 赤宝牌的三个写法
RED_NAMES = frozenset({"5mr", "5pr", "5sr"})

#: 赤宝牌的 id → 写法（只有三种）
RED_NAME_BY_ID: dict[int, str] = {4: "5mr", 13: "5pr", 22: "5sr"}

#: 幺九牌的种类 id（数牌的 1 和 9，加全部字牌）
YAOCHU = frozenset({0, 8, 9, 17, 18, 26, 27, 28, 29, 30, 31, 32, 33})

#: 风牌
WINDS = frozenset({27, 28, 29, 30})

#: 三元牌的起点（白）
DRAGONS_MIN = 31

#: 三元牌（白发中）
DRAGONS = frozenset({31, 32, 33})

M_START, P_START, S_START, Z_START = 0, 9, 18, 27


def to_id(name: str) -> int | None:
    """mjai 牌名 → 种类 id。`"?"` 返回 None。"""
    if name == "?":
        return None
    base = name[:-1] if name in RED_NAMES else name
    return NAME_TO_ID[base]


def is_red(name: str) -> bool:
    return name in RED_NAMES


def name_of(tile_id: int) -> str:
    return NAMES[tile_id]


def counts_of(ids) -> list[int]:
    """一串种类 id → 长度 34 的计数表。"""
    c = [0] * 34
    for i in ids:
        c[i] += 1
    return c


def ids_of(counts) -> list[int]:
    """计数表 → 展开的种类 id 列表（升序）。"""
    out = []
    for i, n in enumerate(counts):
        out.extend([i] * n)
    return out


def suit_of(tile_id: int) -> str:
    """返回 'm' / 'p' / 's' / 'z'（字牌）。"""
    if tile_id < P_START:
        return "m"
    if tile_id < S_START:
        return "p"
    if tile_id < Z_START:
        return "s"
    return "z"


def is_terminal_or_honor(tile_id: int) -> bool:
    return tile_id in YAOCHU


def is_honor(tile_id: int) -> bool:
    return tile_id >= Z_START


def dora_from(indicator: int) -> int:
    """宝牌指示牌指向的那张宝牌。

    数牌在同花色里 +1，9 回到 1；风牌东南西北循环；三元牌白發中循环。
    三条循环各自成环，所以没有边界要特殊处理。
    """
    if indicator < Z_START:
        base = indicator - indicator % 9
        return base + (indicator % 9 + 1) % 9
    if indicator < DRAGONS_MIN:
        return 27 + (indicator - 27 + 1) % 4
    return 31 + (indicator - 31 + 1) % 3
