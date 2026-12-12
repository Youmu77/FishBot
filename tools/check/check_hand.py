"""拿一行牌例直接验证役种判定。

    python check_hand.py "123m456m789p234s99s" 4s ron
    python check_hand.py "123m456m789p234s99s" 4s tsumo --riichi

手牌写成紧凑记法：数牌 `123m`，字牌 `E/S/W/N/P/F/C` 或 `1234567z`
（1-7 是东南西北白发中）。空格和逗号会被忽略。

第三个别写 ron / tsumo（或者 荣和 / 自摸），不写按荣和算。
"""


import sys
from pathlib import Path

#: 让 `python tools/check/check_hand.py` 和 `python -m tools.check.check_hand` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import sys

sys.path.insert(0, ".")

from mjbot.tiles import name_of
from mjbot.yaku import score_hand

_SUIT = {"m": 0, "p": 9, "s": 18}
_HONOR = {"E": 27, "S": 28, "W": 29, "N": 30, "P": 31, "F": 32, "C": 33,
          "东": 27, "南": 28, "西": 29, "北": 30,
          "白": 31, "发": 32, "中": 33}

# 要靠局信息才判得了的役，命令行上用 --ippatsu 这种开关打开
_FLAG_NAMES = ("ippatsu", "haitei", "houtei", "rinshan", "chankan",
               "tenhou", "chiihou")


def parse(s: str) -> list[int]:
    out = []
    buf = ""
    for ch in s:
        if ch.isdigit():
            buf += ch
            continue
        if ch in _HONOR:
            if buf:
                raise ValueError(f"数字 {buf} 后面跟着字牌 {ch}")
            out.append(_HONOR[ch])
        elif ch in _SUIT:
            for d in buf:
                out.append(_SUIT[ch] + int(d) - 1)
            buf = ""
        elif ch == "z":
            for d in buf:
                out.append(27 + int(d) - 1)
            buf = ""
        elif ch in " ,|":
            continue
        else:
            raise ValueError(f"看不懂的字符 {ch!r}")
    if buf:
        raise ValueError(f"结尾有没跟花色的数字 {buf}")
    return out


def _int_flag(argv, prefix: str, default: int) -> int:
    """取形如 --dora:3 这类带整数的参数。"""
    for a in argv:
        if a.startswith(prefix):
            try:
                return int(a[len(prefix):])
            except ValueError:
                return default
    return default


def show(tiles: list[int]) -> str:
    s = ""
    for base, mark in ((0, "m"), (9, "p"), (18, "s")):
        ds = "".join(str(t - base + 1) for t in sorted(tiles) if base <= t < base + 9)
        if ds:
            s += ds + mark
    hz = "".join("ESWN PFC"[t - 27] for t in sorted(tiles) if t >= 27)
    if hz:
        s += hz
    return s


def main() -> int:
    argv = sys.argv[1:]
    flags = {a for a in argv if a.startswith("--")}
    args = [a for a in argv if not a.startswith("--")]

    if len(args) < 2:
        print(__doc__)
        return 2

    try:
        tiles = parse(args[0])
        win = parse(args[1])[0]
    except (ValueError, IndexError) as e:
        print(f"解析失败：{e}")
        return 2

    fuuro_tiles = []
    for a in argv:
        if a.startswith("--fuuro:"):
            spec = a[len("--fuuro:"):]
            kind = "pon"
            if ":" in spec:
                kind, spec = spec.split(":", 1)
            g = parse(spec)
            # 暗杠 16/32 符，明杠 8/16——同一个四张，符差一档，所以要分开写
            fuuro_tiles.append({"tiles": g,
                                "open": kind not in ("ankan",),
                                "kind": kind})

    need = 4 - len(fuuro_tiles)
    want = 3 * need + 2
    if len(tiles) != want:
        print(f"手牌是 {len(tiles)} 张；{len(fuuro_tiles)} 组副露时应该是 {want} 张")
        return 2
    if win not in tiles:
        print(f"和牌张 {name_of(win)} 不在手牌里")
        return 2

    is_tsumo = len(args) > 2 and args[2].lower() in ("tsumo", "自摸", "t", "zimo")
    counts = [0] * 34
    for t in tiles:
        counts[t] += 1
    counts[win] -= 1

    r = score_hand(counts, fuuro_tiles, win,
                   is_tsumo=is_tsumo,
                   is_riichi="--riichi" in flags,
                   is_oya="--oya" in flags,
                   flags={k: True for k in _FLAG_NAMES if "--" + k in flags},
                   dora=_int_flag(argv, "--dora:", 0) + _int_flag(argv, "--red:", 0),
                   ura=_int_flag(argv, "--ura:", 0))

    print(f"手牌   {show(tiles)}")
    if fuuro_tiles:
        parts = []
        for g in fuuro_tiles:
            ts = g["tiles"] if isinstance(g, dict) else g
            kind = g.get("kind", "") if isinstance(g, dict) else ""
            mark = "暗杠 " if kind == "ankan" else (
                "明杠 " if kind in ("daiminkan", "kakan") else "")
            parts.append(mark + show(ts))
        print("副露   " + " / ".join(parts))
    print(f"和牌   {name_of(win)}（{'自摸' if is_tsumo else '荣和'}）")
    if r["yakuman"] > 0:
        print("役满   " + "、".join(f"{n}×{m}" for n, m in r["yaku"])
              + f"   = {r['yakuman']} 倍")
        print(f"点数   {r['points']} 点（{r['label']}）")
    elif r["han"] == 0:
        print("结果   无役（不能报和）")
    else:
        print("役     " + "、".join(f"{n}{h}" for n, h in r["yaku"])
              + f"   = {r['han']} 番")
        print(f"符     {r['fu']} 符")
        print(f"点数   {r['points']} 点（{r['label']}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
