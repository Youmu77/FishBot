"""从 mjai 牌谱里量和牌的**打点**和**役种分布**。

    python tools/check/probe_hora.py 牌谱/bot20000r
    python tools/check/probe_hora.py 牌谱/bot20000r 牌谱/bot20000k

为什么要自己算：riichienv 写出来的 `hora` 事件只有

    {"actor": 0, "deltas": [...], "target": 0, "tsumo": true,
     "type": "hora", "ura_markers": ["8p"]}

**没有 `pai`，没有 `yaku`，没有 `han`/`fu`。** 天凤 mjlog 里那个 yaku 属性，
到 mjai 这一层已经被丢了（`tools/corpus/mjlog2mjai.py` 丢的，为了喂状态层）。
所以要役种，只能拿事件流把四家的手牌重放出来，再调 `mjbot.yaku.score_yaku`。

打点则不用算——`deltas` 是真的。但要剥掉两样不是手牌点的东西：

- **本场**：自摸每家多付 100×honba（合 300），荣和放铳者多付 300
- **立直棒**：和牌者收走场上全部供托，每根 1000

剥掉之后 `点` 才是那一手的牌点，能直接和天凤的「平均和了打点」对口径。

宝牌不参与役种统计（它是番不是役），所以这里算出来的番会比牌谱实际低；
役的**有无**不受影响。
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot.tiles import RED_NAMES, dora_from, to_id           # noqa: E402
from mjbot.yaku import score_yaku                              # noqa: E402

WIND_ID = {"E": 27, "S": 28, "W": 29, "N": 30}

#: 只统计这个座位的和了。None = 四家一起（那份数据里 1/2/3 是「能立就立」的
#: SimpleAgent，混进来会把役分布整个带偏，所以默认只看 0 号位）。
SEAT: int | None = 0

#: 打点等级 → 名字。按实际点数切，不按番符算（各家规则细节不同，点数最实）。
TIERS = [
    (32000, "三倍满以上"),
    (24000, "倍满"),
    (16000, "跳满"),
    (12000, "满贯"),
    (8000, "满贯"),
    (0, "满贯未满"),
]


def tier_of(points: int) -> str:
    """按点数落档。荣和是荣和点，自摸是自摸总收入，两者档位不同，所以分开切。"""
    if points >= 32000:
        return "三倍满+"
    if points >= 24000:
        return "倍满"
    if points >= 16000:
        return "跳满"
    if points >= 12000:
        return "满贯"
    if points >= 8000:
        return "满贯(自摸)"
    return "满贯未满"


class Seat:
    __slots__ = ("hand", "melds", "riichi", "last_tsumo")

    def __init__(self):
        self.hand = [0] * 34
        self.melds: list[dict] = []
        self.riichi = False
        self.last_tsumo: int | None = None

    def reset(self):
        self.hand = [0] * 34
        self.melds = []
        self.riichi = False
        self.last_tsumo = None


def replay_file(path: Path, stats: dict, seat_filter: int | None = None) -> None:
    seats = [Seat() for _ in range(4)]
    oya = 0
    bakaze = 27
    honba = 0
    kyotaku = 0
    last_dahai: tuple[int, int] | None = None      # (actor, tile)

    #: ── 局信息（`score_yaku` 的 `flags`）──
    #:
    #: **2026-12-11 补。** `score_yaku` 的 `flags` 注释写着「牌面看不出来的役全靠
    #: 它」，而这个重放循环原来**一个都没传**。于是「一发 / 海底摸月 / 河底捞鱼 /
    #: 岭上开花 / 抢杠 / 天和 / 地和」七项在这份统计里**必然全是 0**——那和 bot
    #: 会不会做毫无关系，全是统计侧漏记。3000 半庄那次役种诊断就是被这七项顶住的
    #: （「一发 0 次」而立直和了 3,036 次，一眼就不对劲）。
    #:
    #: 全部从事件流推，不依赖牌谱里没有的牌山剩余：
    #:
    #:     ippatsu         立直成立后一巡内，期间无人鸣牌
    #:     rinshan         杠之后**紧跟**的那一次自摸（岭上牌）
    #:     chankan         加杠之后别人荣和（`target` 指向杠的那个人）
    #:     tenhou/chiihou  本局第一次摸牌就和、期间无人鸣牌
    #:     haitei/houtei   牌山摸尽的最后一张（自摸 / 荣和）——见 `_MAX_TSUMO`
    ippatsu = [False] * 4
    rinshan_of = [False] * 4        # 这一手自摸是不是岭上
    pending_rinshan = [False] * 4   # 下一个 tsumo 是这个座位的岭上
    first_tsumo_of = [False] * 4    # 这一手摸牌是这个座位本局第一次
    moved = [False] * 4             # 本局这个座位是否已经摸过牌
    chankan_by = -1                 # 刚加杠、可能被抢杠的座位
    tsumo_n = 0                     # 本局**牌墙**摸牌次数（岭上不算，见 tsumo 分支）
    first_turn = True               # 本局还没有任何鸣牌

    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = e.get("type")

            if t == "start_kyoku":
                oya = int(e.get("oya", 0))
                bakaze = WIND_ID.get(e.get("bakaze", "E"), 27)
                honba = int(e.get("honba", 0))
                kyotaku = int(e.get("kyotaku", 0))
                last_dahai = None
                ippatsu = [False] * 4
                rinshan_of = [False] * 4
                pending_rinshan = [False] * 4
                first_tsumo_of = [False] * 4
                moved = [False] * 4
                chankan_by = -1
                tsumo_n = 0
                first_turn = True
                for i, seat in enumerate(seats):
                    seat.reset()
                    for name in e["tehais"][i]:
                        tid = to_id(name)
                        if tid is not None:
                            seat.hand[tid] += 1
                continue

            if t == "tsumo":
                a = int(e["actor"])
                rinshan_of[a] = pending_rinshan[a]
                pending_rinshan[a] = False
                #: 摸牌了，说明上一手加杠没人抢——抢杠窗口关掉。
                chankan_by = -1
                first_tsumo_of[a] = not moved[a]
                moved[a] = True
                #: **只数「牌墙」摸牌，岭上不算。** 牌墙固定 70 张
                #: （136 − 配牌 52 − 王牌 14），岭上牌从**王牌区**取，不占牌墙。
                #: 所以海底摸月 / 河底捞鱼的判据是「牌墙摸到第 70 张」，
                #: **和杠了几次无关**——早先写成 `70 + 杠数` 是把岭上算进牌墙了。
                if not rinshan_of[a]:
                    tsumo_n += 1
                tid = to_id(e["pai"])
                if tid is not None:
                    seats[a].hand[tid] += 1
                    seats[a].last_tsumo = tid
                continue

            if t == "dahai":
                a = int(e["actor"])
                tid = to_id(e["pai"])
                if tid is not None:
                    seats[a].hand[tid] -= 1
                    seats[a].last_tsumo = None
                    last_dahai = (a, tid)
                #: 打出一张，这个座位的一发窗口就关了（立直宣言那一打在
                #: `reach_accepted` 之前，那时 `ippatsu[a]` 还是 False，无影响）。
                ippatsu[a] = False
                continue

            if t == "reach_accepted":
                a = int(e["actor"])
                seats[a].riichi = True
                ippatsu[a] = True
                kyotaku += 1
                continue

            if t in ("chi", "pon", "daiminkan"):
                a = int(e["actor"])
                pai = to_id(e["pai"])
                consumed = [to_id(x) for x in e.get("consumed", [])]
                for c in consumed:
                    if c is not None:
                        seats[a].hand[c] -= 1
                tiles = ([pai] if pai is not None else []) + [c for c in consumed if c is not None]
                seats[a].melds.append({"tiles": tiles, "open": True})
                seats[a].last_tsumo = None
                last_dahai = None
                #: 鸣牌打断一切一发（含鸣牌者自己），并让天和/地和不再成立。
                ippatsu = [False] * 4
                first_turn = False
                if t == "daiminkan":
                    pending_rinshan[a] = True
                continue

            if t == "ankan":
                a = int(e["actor"])
                consumed = [to_id(x) for x in e.get("consumed", [])]
                for c in consumed:
                    if c is not None:
                        seats[a].hand[c] -= 1
                seats[a].melds.append(
                    {"tiles": [c for c in consumed if c is not None], "open": False})
                seats[a].last_tsumo = None
                ippatsu = [False] * 4
                first_turn = False
                pending_rinshan[a] = True
                continue

            if t == "kakan":
                a = int(e["actor"])
                pai = to_id(e["pai"])
                consumed = [to_id(x) for x in e.get("consumed", [])]
                pool = [c for c in ([pai] + consumed) if c is not None]
                for c in pool:
                    if seats[a].hand[c] > 0:
                        seats[a].hand[c] -= 1
                # 找那张碰，换成杠
                done = False
                for i, g in enumerate(seats[a].melds):
                    if len(g["tiles"]) == 3 and pai is not None and g["tiles"][0] == pai:
                        seats[a].melds[i] = {"tiles": [pai] * 4, "open": g["open"]}
                        done = True
                        break
                if not done and pai is not None:
                    seats[a].melds.append({"tiles": [pai] * 4, "open": True})
                #: **抢杠的「和牌张」就是这张加杠的牌。** 早先没更新
                #: `last_dahai`，抢杠者和牌时 `win` 会取到上一个人打出的牌——
                #: 手牌加上那张就凑不成面子，`score_yaku` 直接返回 0 番。
                #: 3000 半庄那次诊断里 2 次「无役」全是这个（`flags` 里
                #: `chankan=True` 是现成的线索）。
                if pai is not None:
                    last_dahai = (a, pai)
                ippatsu = [False] * 4
                first_turn = False
                pending_rinshan[a] = True
                #: 加杠那一刻开「抢杠」窗口，下一个事件若是别人荣和就是它。
                chankan_by = a
                continue

            if t == "hora":
                a = int(e["actor"])
                if seat_filter is not None and a != seat_filter:
                    continue
                tgt = int(e.get("target", a))
                is_tsumo = bool(e.get("tsumo", a == tgt))
                seat = seats[a]

                # ── 和牌张 ──
                if is_tsumo:
                    win = seat.last_tsumo
                else:
                    win = last_dahai[1] if last_dahai else None
                if win is None:
                    stats["unresolved"] += 1
                    continue

                # ── 手牌（不含和牌张）──
                cnt = list(seat.hand)
                if is_tsumo:
                    cnt[win] -= 1
                if any(x < 0 for x in cnt):
                    stats["bad_hand"] += 1
                    continue

                seat_wind = 27 + (a - oya) % 4
                #: 牌墙摸尽的判据：**固定 70 张**（136 − 配牌 52 − 王牌 14）。
                #: 岭上牌从王牌区取、不占牌墙，所以这里不加杠数。
                max_tsumo = 70
                flags = {
                    "ippatsu": ippatsu[a],
                    "rinshan": rinshan_of[a] and is_tsumo,
                    "chankan": (not is_tsumo) and tgt == chankan_by,
                    "tenhou": (is_tsumo and a == oya and first_tsumo_of[a]
                               and first_turn and tsumo_n == 1),
                    "chiihou": (is_tsumo and a != oya and first_tsumo_of[a]
                                and first_turn),
                    "haitei": is_tsumo and tsumo_n >= max_tsumo,
                    "houtei": (not is_tsumo) and tsumo_n >= max_tsumo,
                }
                try:
                    yaku, han = score_yaku(
                        cnt, seat.melds, win,
                        is_tsumo=is_tsumo, is_riichi=seat.riichi,
                        seat_wind=seat_wind, round_wind=bakaze, flags=flags)
                    # 立直和牌再算一次「不算立直有几番」。0 番 = 暗听时无役，
                    # 这些牌不立直根本不能报和——它们是立直率的**下限**，不是选择。
                    if seat.riichi:
                        _, han_open = score_yaku(
                            cnt, seat.melds, win,
                            is_tsumo=is_tsumo, is_riichi=False,
                            seat_wind=seat_wind, round_wind=bakaze)
                        stats["riichi_open_han"][han_open] += 1
                except Exception:                     # noqa: BLE001
                    stats["score_error"] += 1
                    yaku, han = [], 0

                # ── 点数：从 deltas 剥本场和立直棒 ──
                deltas = e.get("deltas") or [0, 0, 0, 0]
                # **和牌者的收入，自摸和荣和是同一条式子**：牌点 + 本场 + 场上的
                # 立直棒。早先荣和用的是 `-deltas[target]`，那是**放铳者付的钱**——
                # 他只付牌点和本场，立直棒从供托出，不经过他。拿它再减一次
                # `1000 × kyotaku`，每一把荣和都少算，几百次堆起来均值低四五百点。
                hand_pts = deltas[a] - 300 * honba - 1000 * kyotaku

                stats["n"] += 1
                stats["tsumo" if is_tsumo else "ron"] += 1
                stats["pts_sum"] += hand_pts
                stats["pts_sum_tsumo" if is_tsumo else "pts_sum_ron"] += hand_pts
                stats["tier"][tier_of(hand_pts)] += 1
                stats["pt_hist"][hand_pts] += 1
                stats["han_sum"] += han
                if not yaku:
                    stats["no_yaku"] += 1
                    stats["no_yaku_samples"].append((path.name, hand_pts))
                    #: **长期规则第 5 条：这类必须留全现场。** 引擎判和了（有点数、
                    #: 有 deltas），我们重建却算不出任何役——数字看着无害
                    #: （2/9,877），但它意味着重放路径或 `score_yaku` 有洞，而有洞
                    #: 会污染**所有**役种统计，正好是这次要在看的东西。所以不能只
                    #: 印「无役 2」，要把能定位的东西全打出来。
                    _hand = [(t, n) for t, n in enumerate(cnt) if n]
                    _fu = [g["tiles"] for g in seat.melds]
                    print(f"\n  ⚠ 无役现场 {path.name} 和牌者={a} "
                          f"点数={hand_pts} 自摸={is_tsumo} 立直={seat.riichi}")
                    print(f"     和牌张={win} 手牌(不含和牌张)={_hand}")
                    print(f"     副露={_fu} 明暗={[g.get('open') for g in seat.melds]}")
                    print(f"     局况 场风={bakaze} 本场={honba} 供托={kyotaku} "
                          f"摸牌次数={tsumo_n} flags={flags}")
                    print(f"     重算番数={han}（引擎点数 {hand_pts} 对应至少 1 番）")
                names = {name for name, _f in yaku}
                #: 副露和 = 和牌者手里有任意一组鸣牌（碰 / 吃 / 明杠，暗杠也算
                #: `melds` 里的一项，所以这里数的是「有副露」而不是「明面」，口径
                #: 和天凤 mjlog 的 `AGARI m=` 一致：那条属性有值就代表有鸣牌）。
                _opened = bool(seat.melds)
                if _opened:
                    stats["n_meld"] += 1
                for name in names:
                    stats["yaku"][name] += 1
                    if _opened:
                        stats["yaku_meld"][name] += 1
                if "七对子" in names:
                    k = "chiitoi_riichi" if seat.riichi else "chiitoi_open"
                    stats[k + "_n"] += 1
                    stats[k + "_pts"] += hand_pts
                # 立直 / 非立直的对比
                key = "riichi" if seat.riichi else "open"
                stats[key + "_n"] += 1
                stats[key + "_pts"] += hand_pts
                continue


def fmt(n: int) -> str:
    return f"{n:,}"


def report(dirs: list[Path], seat_filter: int | None = SEAT) -> None:
    for d in dirs:
        files = sorted(d.glob("*.jsonl"))
        if not files:
            print(f"[{d.name}] 没有 .jsonl")
            continue
        stats = {
            "n": 0, "tsumo": 0, "ron": 0,
            "pts_sum": 0, "pts_sum_tsumo": 0, "pts_sum_ron": 0,
            "han_sum": 0, "no_yaku": 0, "no_yaku_samples": [],
            "tier": Counter(), "pt_hist": Counter(), "yaku": Counter(),
            #: **按「副露和 / 门清和」拆役种**（2026-12-11 18:0x，用户：「对于副露
            #: 减番的役，可以按是否减番分桶扫一下自对抗和语料库里面的比例，可能是
            #: 『副露做役』的倾向不足」）。食い下がり（三色 / 一通 / 混全带 / 纯全带
            #: / 混一色 / 清一色 副露各减 1 番）如果几乎只出现在门清和里，说明 bot
            #: 是把它们当门清役在追，而不是像人类那样靠副露加快成役。
            "yaku_meld": Counter(), "n_meld": 0,
            "riichi_n": 0, "riichi_pts": 0, "open_n": 0, "open_pts": 0,
            "chiitoi_riichi_n": 0, "chiitoi_riichi_pts": 0,
            "chiitoi_open_n": 0, "chiitoi_open_pts": 0,
            "riichi_open_han": Counter(),
            "unresolved": 0, "bad_hand": 0, "score_error": 0,
        }
        for f in files:
            replay_file(f, stats, seat_filter)

        n = stats["n"]
        print(f"\n===== {d.name} —— {len(files)} 份，{n} 次和了 =====")
        if not n:
            print("  一次都没解析出来")
            continue
        print(f"  自摸 {stats['tsumo']} / 荣和 {stats['ron']}"
              f" = {stats['tsumo'] / n * 100:.1f}% / {stats['ron'] / n * 100:.1f}%")
        print(f"  **平均打点 {stats['pts_sum'] / n:,.0f} 点**"
              f"（自摸 {stats['pts_sum_tsumo'] / max(stats['tsumo'], 1):,.0f}，"
              f"荣和 {stats['pts_sum_ron'] / max(stats['ron'], 1):,.0f}）")
        print(f"  平均番数（不含宝牌）{stats['han_sum'] / n:.2f}")
        print(f"  立直和了 {stats['riichi_n']} 次均 {stats['riichi_pts'] / max(stats['riichi_n'], 1):,.0f}"
              f" ｜ 非立直 {stats['open_n']} 次均 {stats['open_pts'] / max(stats['open_n'], 1):,.0f}")
        ci, co = stats["chiitoi_riichi_n"], stats["chiitoi_open_n"]
        if ci + co:
            print(f"  七对子 {ci + co} 次：立直 {ci} 均 {stats['chiitoi_riichi_pts'] / max(ci, 1):,.0f}"
                  f" ｜ 默听 {co} 均 {stats['chiitoi_open_pts'] / max(co, 1):,.0f}")

        roh = stats["riichi_open_han"]
        rn = sum(roh.values())
        if rn:
            zero = roh.get(0, 0)
            print(f"  立直和了 {rn} 次，暗听番数分布："
                  + " ".join(f"{k}番 {v / rn * 100:.1f}%" for k, v in sorted(roh.items())))
            print(f"    **暗听无役（0 番）{zero} 次 = {zero / rn * 100:.1f}%**"
                  f" —— 这些牌不立直不能和")

        print("  -- 打点档位 --")
        for name in ["三倍满+", "倍满", "跳满", "满贯", "满贯(自摸)", "满贯未满"]:
            c = stats["tier"][name]
            if c:
                print(f"    {name:<10} {c:>5}  {c / n * 100:5.1f}%")

        print("  -- 役种 --")
        for name, c in stats["yaku"].most_common():
            print(f"    {name:<12} {c:>5}  {c / n * 100:5.1f}%")

        #: **副露占比**（用户 2026-12-11 18:0x 的诊断线索）。「副露和占比」=
        #: 带这个役的和牌里，有多少是和牌者已经有鸣牌的。食い下がり的役这一列
        #: 低，就说明 bot 只在门清时才去做它们。
        nm = stats["n_meld"]
        if nm:
            print(f"  -- 副露和占比（副露和 {nm} 次 = {nm / n * 100:.1f}%）--")
            print(f"    {'役':<12}{'总次数':>7}{'副露和':>8}{'占比':>8}")
            for name, c in stats["yaku"].most_common():
                mc = stats["yaku_meld"].get(name, 0)
                if c >= 20:                    # 太少的役这一列纯噪声
                    print(f"    {name:<12}{c:>7}{mc:>8}{mc / c * 100:>7.1f}%")

        #: **0 次的役也要列出来。** `most_common()` 只给出现过的，而「某个役一次
        #: 都没出」恰恰是要看的那个数——它要么是 bot 不会做（结构偏置），要么是
        #: 这条重放路径漏记了。清单从 `mjbot.yaku` 自己取，不在这里另抄一份，
        #: 否则加役时两边会漂。
        from mjbot.yaku import _HAN, _YAKUMAN
        known = set(_HAN) | set(_YAKUMAN) | {
            "役牌 白", "役牌 发", "役牌 中", "场风", "自风"}
        missing = sorted(known - set(stats["yaku"]))
        print(f"  -- 0 次（{len(missing)} / {len(known)} 个役种）--")
        print("    " + ("、".join(missing) if missing else "无 —— 全部役种都出现过"))

        tail = []
        if stats["no_yaku"]:
            tail.append(f"无役 {stats['no_yaku']}（重建漏役）")
        if stats["unresolved"]:
            tail.append(f"和牌张推不出 {stats['unresolved']}")
        if stats["bad_hand"]:
            tail.append(f"手牌为负 {stats['bad_hand']}")
        if stats["score_error"]:
            tail.append(f"算役异常 {stats['score_error']}")
        if tail:
            print("  ⚠ " + "；".join(tail))
            for s in stats["no_yaku_samples"][:5]:
                print(f"     {s}")


def main(argv: list[str]) -> int:
    args = argv[1:]
    seat: int | None = SEAT
    rest: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--seat":
            if i + 1 >= len(args):
                print("--seat 后面要跟座位号或 all")
                return 1
            v = args[i + 1]
            seat = None if v == "all" else int(v)
            i += 2
            continue
        rest.append(a)
        i += 1
    if not rest:
        print(__doc__)
        print("\n  --seat N|all   只统计某个座位（默认 0）；"
              "四家全是自己的 bot 时用 all")
        return 1
    dirs = [Path(a) if Path(a).is_absolute() else ROOT / a for a in rest]
    report(dirs, seat)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

