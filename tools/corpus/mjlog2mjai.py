#!/usr/bin/env python3
"""天凤牌谱（.mjlog）转 mjai 事件流。

    python mjlog2mjai.py 牌谱.mjlog                  转一份，打到 stdout
    python mjlog2mjai.py 牌谱.mjlog -o 输出.jsonl     存成文件
    python mjlog2mjai.py 目录/ -o 输出目录/           批量
    python mjlog2mjai.py 目录/ --stats                只统计，不写文件

## 天凤的格式（查准了再写）

`.mjlog` 是 **gzip 压缩的平铺 XML**，记事本打开像乱码是因为它是压缩包，不是编码问题。

牌 ID 是 **0–135**，`种类 = id >> 2`，赤五是 `id % 4 == 0` 的那张（16 / 52 / 88）。
**这跟 riichienv 的 136 格式完全一致**，所以不需要再做一层牌编码转换。

摸打标签的字母直接对应座位，不用推断（这一条我一开始猜错成「要按轮转推」）：

    T U V W   座位 0 1 2 3 的摸牌
    D E F G   座位 0 1 2 3 的打牌

那串 `TDUEVF` 只是「摸打交替」的节奏。

规格出处：
    https://kyphd.github.io/renow-docs/renow/mjlog/     字段级完整，引 kobalab 的原始解析
    https://qiita.com/ShotaYmzk/items/2e2d021f381a008577de   3000 场真实牌谱验过

## 三处没写在明处的推断

**一、`tsumogiri`（摸切）。** 天凤不直接给。靠牌 ID 推：`T` 摸到的那张和 `D` 打出去
的是同一个 ID，就是摸切。牌 ID 唯一标识实体牌，这个推断是可靠的。

**二、副露用的是哪几张实体牌。** `N` 的 `m` 是个 16 bit 的面子代码，按位解：

    顺子   bit0-1 从谁鸣 | bit2=1 | bit3-4/5-6/7-8 三张的「牌添字」| bit10-15 顺子模式
    刻子   bit0-1 从谁鸣 | bit2=0 bit3=1 | bit5-6 没用到那张的添字 | bit9-15 刻子模式
    加杠   bit0-1 从谁鸣 | bit2=0 bit4=1 | bit5-6 加进去那张的添字 | bit9-15 刻子模式
    暗杠   bit2-5 全 0 | bit8-15 牌 ID        （大明杠同形状，区别在 bit0-1 是不是 0）
    拔北   bit2-4 全 0 bit5=1 | bit8-15 牌 ID

「牌添字」是「这张牌四个副本里第几个」。赤五就是添字 0，所以**解添字才能算准赤宝**。

**三、`AGARI` 的 `sc`。** 是 `[点数A, 变动A, 点数B, 变动B, ...]`，而且点数是**变动之前**
的。变动要 ÷100 才是 mjai 的 `deltas`。
"""

from __future__ import annotations

import sys
from pathlib import Path

#: 让 `python tools/corpus/mjlog2mjai.py` 和 `python -m tools.corpus.mjlog2mjai` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import gzip
import json
import os
import re
import sys

#: 34 种的 mjai 牌名
NAMES = (
    [f"{n}m" for n in range(1, 10)]
    + [f"{n}p" for n in range(1, 10)]
    + [f"{n}s" for n in range(1, 10)]
    + ["E", "S", "W", "N", "P", "F", "C"]
)

#: 赤五落在哪几种牌上
_RED_KINDS = frozenset({4, 13, 22})

_BAKAZE = ("E", "S", "W", "N")

#: 摸牌标签 → 座位。字母直接对应，不用推。
_DRAW_TAGS = {"T": 0, "U": 1, "V": 2, "W": 3}
_DISCARD_TAGS = {"D": 0, "E": 1, "F": 2, "G": 3}

#: 流局类型 → mjai 没有对应字段，先记下来备用
_RYUUKYOKU_TYPES = {"yao9", "reach4", "ron3", "kan4", "kaze4", "nm"}


def tile_name(tid: int) -> str:
    """天凤牌 ID（0–135）→ mjai 牌名。赤五带 r 后缀。"""
    kind = tid >> 2
    name = NAMES[kind]
    if tid % 4 == 0 and kind in _RED_KINDS:
        return name + "r"
    return name


def _attrs(text: str) -> dict[str, str]:
    """`who="1" m="42059"` → {'who': '1', 'm': '42059'}"""
    return {k: v for k, v in re.findall(r'(\w+)="([^"]*)"', text)}


def _ints(text: str) -> list[int]:
    return [int(x) for x in text.split(",")] if text else []


# ── 副露的位解 ──────────────────────────────────────────────────


def decode_meld(m: int) -> dict | None:
    """解 `N` 的 `m`，返回 {'kind', 'tiles'(136 id 列表), 'which', 'from_who'}。

    解不出来返回 None——宁可让它变成一条警告，也不猜一个错的副露。
    猜错的后果是手牌对不上，后面整局都跟着错。

    **`which` 是「三张里第几张是鸣来的」。** 这个字段一开始被我漏了，于是
    `pon` 只能瞎猜第一张，牌河和手牌两边都会移错。天凤把「鸣哪张」编在模式码里：
    顺子是 `(花色*7 + 起始)*3 + which`（7×3×3 = 63，正好 6 bit），
    刻子是 `种类*3 + which`（34×3 = 102）。
    """
    from_who_raw = m & 0x3              # 0=没鸣 1=下家 2=对门 3=上家

    # 顺子：bit2 = 1
    if m & 0x4:
        code, which = divmod(m >> 10, 3)
        suit, start = divmod(code, 7)   # suit 0/1/2，start 0..6 → 数字 start+1
        if suit > 2:
            return None
        idx = [(m >> 3) & 0x3, (m >> 5) & 0x3, (m >> 7) & 0x3]
        base = suit * 9 + start
        tiles = [(base + k) * 4 + idx[k] for k in range(3)]
        return {"kind": "chi", "tiles": tiles, "which": which,
                "from_who": from_who_raw}

    # 拔北：bit2-4 全 0 且 bit5 = 1
    if (m & 0x3C) == 0x20:
        tid = m >> 8
        return {"kind": "kita", "tiles": [tid], "which": 0,
                "from_who": from_who_raw}

    # 刻子 / 加杠：bit2=0，bit3 或 bit4 有值
    if m & 0x18:
        kind, which = divmod(m >> 9, 3)
        if kind > 33:
            return None
        spare = (m >> 5) & 0x3          # 没用到的那张的添字
        others = [t for t in range(4) if t != spare]
        is_kakan = bool(m & 0x10)
        if is_kakan:
            # 加杠：手里那三张 + 补进来的那张（添字 = spare）
            tiles = [kind * 4 + t for t in others] + [kind * 4 + spare]
            return {"kind": "kakan", "tiles": tiles, "which": 3,
                    "from_who": 0}
        tiles = [kind * 4 + t for t in others]
        return {"kind": "pon", "tiles": tiles, "which": which,
                "from_who": from_who_raw}

    # 暗杠 / 大明杠：bit2-5 全 0，bit8-15 是牌 ID
    tid = m >> 8
    if tid > 135:
        return None
    kind = tid >> 2
    tiles = [kind * 4 + i for i in range(4)]
    # 暗杠：没人打给过；大明杠：从别人手里拿的
    meld_kind = "daiminkan" if from_who_raw else "ankan"
    return {"kind": meld_kind, "tiles": tiles, "which": 0,
            "from_who": from_who_raw}


# ── 转换 ────────────────────────────────────────────────────────


class Converter:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.warnings: list[str] = []
        #: 每个座位刚摸到的牌 ID，用来判摸切。打出去之后就清掉。
        self._drawn: dict[int, int] = {}
        self.oya = 0

    def emit(self, ev: dict) -> None:
        self.events.append(ev)

    def feed(self, tag: str, raw: str) -> None:
        a = _attrs(raw)

        if tag == "mjloggm":
            self.emit({"type": "start_game"})
            return

        if tag == "TAIKYOKU":
            self.oya = int(a.get("oya", 0))
            return

        if tag == "INIT":
            self._init(a)
            return

        if tag == "REACH":
            who = int(a["who"])
            if a.get("step") == "1":
                self.emit({"type": "reach", "actor": who})
            else:
                self.emit({"type": "reach_accepted", "actor": who})
            return

        if tag == "N":
            self._n(a)
            return

        if tag == "DORA":
            self.emit({"type": "dora", "dora_marker": tile_name(int(a["hai"]))})
            return

        if tag == "AGARI":
            self._agari(a)
            return

        if tag == "RYUUKYOKU":
            self._ryuukyoku(a)
            return

        # SHUFFLE / GO / UN / BYE 不产生 mjai 事件

    # ---- 各个标签 ----

    def _init(self, a: dict[str, str]) -> None:
        seed = _ints(a.get("seed", "0,0,0,0,0,0"))
        kaiju = seed[0]
        bakaze = _BAKAZE[kaiju // 4] if kaiju // 4 < 4 else "N"
        kyoku = kaiju % 4 + 1
        # hai3 在三麻里是空串，这里只处理四麻，空的话给 13 个占位
        tehais = []
        for i in range(4):
            raw = a.get(f"hai{i}", "")
            row = [tile_name(int(x)) for x in raw.split(",")] if raw else ["?"] * 13
            tehais.append(row)
        self.emit({
            "type": "start_kyoku",
            "bakaze": bakaze,
            "kyoku": kyoku,
            "honba": seed[1],
            "kyotaku": seed[2],
            "oya": int(a.get("oya", 0)),
            "dora_marker": tile_name(seed[5]),
            "scores": [v * 100 for v in _ints(a.get("ten", "250,250,250,250"))],
            "tehais": tehais,
        })
        self._drawn.clear()

    def draw(self, actor: int, tid: int) -> None:
        self._drawn[actor] = tid
        self.emit({"type": "tsumo", "actor": actor, "pai": tile_name(tid)})

    def discard(self, actor: int, tid: int) -> None:
        # 摸切：打的这张就是刚摸的那张。牌 ID 唯一，这个判断是准的。
        tsumogiri = self._drawn.get(actor) == tid
        self._drawn.pop(actor, None)
        self.emit({"type": "dahai", "actor": actor, "pai": tile_name(tid),
                   "tsumogiri": tsumogiri})

    def _n(self, a: dict[str, str]) -> None:
        who = int(a["who"])
        m = int(a["m"])
        meld = decode_meld(m)
        if meld is None:
            self.warnings.append(f"N who={who} m={m} 解不出来")
            return
        kind = meld["kind"]
        tiles = meld["tiles"]
        which = meld["which"]
        if kind == "kita":
            self.warnings.append("拔北（三麻）跳过")
            return
        if kind == "kakan":
            self.emit({"type": "kakan", "actor": who,
                       "pai": tile_name(tiles[3]),
                       "consumed": [tile_name(t) for t in tiles[:3]]})
            return
        if kind == "ankan":
            self.emit({"type": "ankan", "actor": who,
                       "consumed": [tile_name(t) for t in tiles]})
            return
        # 吃 / 碰 / 大明杠：which 那张是从牌河来的，其余是自己手里出的。
        # from_who 是天凤的「1=下家 2=对门 3=上家」，要换成绝对座位。
        pai = tiles[which]
        consumed = [t for i, t in enumerate(tiles) if i != which]
        fw = meld["from_who"]
        target = (who + fw) % 4 if fw else who
        self.emit({"type": kind, "actor": who, "target": target,
                   "pai": tile_name(pai),
                   "consumed": [tile_name(t) for t in consumed]})

    def _agari(self, a: dict[str, str]) -> None:
        who = int(a["who"])
        from_who = int(a.get("fromWho", who))
        sc = _ints(a.get("sc", ""))
        deltas = [sc[i + 1] for i in range(0, len(sc), 2)] if sc else [0, 0, 0, 0]
        ev = {
            "type": "hora",
            "actor": who,
            "target": from_who,
            "deltas": deltas,
        }
        #: `ten` 的格式是「符, 和牌点数, …」，**中间那个数就是番符算出来的点数**，
        #: 不含本场棒和立直棒。`deltas` 里含着那两笔（`sc` 的单位是百点），
        #: 混进去会让立直者的和牌系统性偏高——他自己的 1000 一定会回收。
        #: 对账关系：`deltas[who] × 100 == points + 300 × 本场 + 1000 × 立直棒`。
        ten = _ints(a.get("ten", ""))
        if len(ten) >= 2 and ten[1] > 0:
            ev["points"] = ten[1]
        #: `ba` 的格式是「**本场, 立直棒**」（不是局数）。两个数都不是打点，
        #: 但拆出来能对账上那条式子，省得以后再去数供托。
        ba = _ints(a.get("ba", ""))
        if len(ba) >= 2:
            ev["honba"], ev["sticks"] = ba[0], ba[1]
        if "doraHaiUra" in a:
            ev["ura_dora_markers"] = [tile_name(int(x))
                                      for x in a["doraHaiUra"].split(",")]
        self.emit(ev)

    def _ryuukyoku(self, a: dict[str, str]) -> None:
        sc = _ints(a.get("sc", ""))
        deltas = [sc[i + 1] for i in range(0, len(sc), 2)] if sc else [0, 0, 0, 0]
        ev = {"type": "ryukyoku", "deltas": deltas}
        if a.get("type"):
            ev["reason"] = a["type"]
        self.emit(ev)


# ── 解析整份文件 ────────────────────────────────────────────────

#: 平铺标签。天凤的 XML 没有嵌套，除了 root 和结尾，全是自闭合。
#: `<([A-Za-z]+)` 遇到数字就停，所以 `<T135/>` 会给出 tag="T"、body="135/"。
_TAG = re.compile(r"<([A-Za-z]+)([^>]*)>")
_MELD_TAGS = frozenset(set(_DRAW_TAGS) | set(_DISCARD_TAGS))


def parse(raw: bytes) -> tuple[list[dict], list[str]]:
    """一份 .mjlog（gzip 字节）→ mjai 事件列表 + 警告。"""
    text = gzip.decompress(raw).decode("utf-8")
    conv = Converter()

    for m in _TAG.finditer(text):
        tag, body = m.group(1), m.group(2).rstrip("/").strip()
        if tag in _MELD_TAGS:
            # 形如 <T135/>：标签名后面直接是牌 ID，没有属性
            try:
                tid = int(body)
            except ValueError:
                conv.warnings.append(f"<{tag}{body}> 解不出牌 ID")
                continue
            if tag in _DRAW_TAGS:
                conv.draw(_DRAW_TAGS[tag], tid)
            else:
                conv.discard(_DISCARD_TAGS[tag], tid)
            continue
        conv.feed(tag, body)

    return conv.events, conv.warnings


# ── CLI ─────────────────────────────────────────────────────────


def convert_file(src: str, dst: str | None) -> tuple[int, list[str]]:
    events, warnings = parse(open(src, "rb").read())
    if dst:
        with open(dst, "w", encoding="utf-8") as f:
            for ev in events:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    else:
        for ev in events:
            print(json.dumps(ev, ensure_ascii=False))
    return len(events), warnings


def stats(paths: list[str]) -> int:
    """只看转换结果对不对得上：事件数、和了数、警告数。"""
    from collections import Counter
    total_ev, total_warn, bad = 0, 0, []
    kinds = Counter()
    for p in paths:
        try:
            events, warnings = parse(open(p, "rb").read())
        except Exception as exc:                  # noqa: BLE001
            bad.append((os.path.basename(p), repr(exc)[:80]))
            continue
        total_ev += len(events)
        total_warn += len(warnings)
        for ev in events:
            kinds[ev["type"]] += 1
    print(f"{len(paths)} 份，{total_ev} 条事件，{total_warn} 条警告，{len(bad)} 份解析失败")
    print("事件分布：", dict(kinds.most_common()))
    for name, why in bad[:8]:
        print(f"   {name}: {why}")
    if total_warn:
        print("前 5 条警告：")
        for p in paths[:1]:
            _, w = parse(open(p, "rb").read())
            for x in w[:5]:
                print("   ", x)
    return 0 if not bad else 1


def main() -> int:
    argv = sys.argv[1:]
    if not argv:
        print(__doc__)
        return 2

    out = None
    for flag in ("-o", "--out"):
        if flag in argv:
            i = argv.index(flag)
            out = argv[i + 1]
            argv = argv[:i] + argv[i + 2:]
            break

    do_stats = "--stats" in argv
    srcs = [a for a in argv if not a.startswith("--")]

    files: list[str] = []
    for s in srcs:
        if os.path.isdir(s):
            for name in sorted(os.listdir(s)):
                if name.endswith((".mjlog", ".xml")):
                    files.append(os.path.join(s, name))
        else:
            files.append(s)
    if not files:
        print("没找到 .mjlog 文件")
        return 2

    if do_stats:
        return stats(files)

    if out and len(files) > 1:
        os.makedirs(out, exist_ok=True)
        for p in files:
            name = os.path.splitext(os.path.basename(p))[0] + ".jsonl"
            n, w = convert_file(p, os.path.join(out, name))
            print(f"  {os.path.basename(p):50s} {n:5d} 条  {len(w)} 警告")
        return 0

    if not out and len(files) > 1:
        print("多份文件要加 -o 输出目录")
        return 2

    n, warnings = convert_file(files[0], out)
    print(f"{n} 条事件，{len(warnings)} 条警告", file=sys.stderr)
    for w in warnings[:10]:
        print(f"  {w}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
