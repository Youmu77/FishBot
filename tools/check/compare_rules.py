"""拿 riichienv 的规则判定器当标准答案，对拍 mjbot 的役、符、点。

`HandEvaluator` 是 Rust 实现的那套规则，和我自己写的 `score_hand` 是两条独立的
路子。两边各算一遍，逐项比。差异分三类：

    非法    我说有役、它说不能和 —— 就这么报出去，host 会判非法 hora
    漏和    我说无役、它说能和 —— 少和一次，不算违规，但白丢一手牌
    数值    番、符、役集合对不上 —— 只要不是「有役/无役」翻面，就不致命

    python compare_rules.py [样本数] [closed|open|mixed]    两个都能省，也都能单独给

    closed  门清（默认）        open  带副露        mixed  对半

没实现的役（两立直、三杠子、四杠子）单独统计，算已知缺口，不算错。
"""


import sys
from pathlib import Path

#: 让 `python tools/check/compare_rules.py` 和 `python -m tools.check.compare_rules` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import random
import sys
import time
from collections import Counter

import riichienv as R

from mjbot.tiles import name_of
from mjbot.yaku import score_hand

# ---------- 役名映射：它那边用繁体/日文写法，我这边用简体 ----------

YAKU_MAP = {
    "門前清自摸和": "门清自摸",
    "立直": "立直",
    "槍槓": "抢杠",
    "嶺上開花": "岭上开花",
    "海底摸月": "海底摸月",
    "河底撈魚": "河底捞鱼",
    "役牌 白": "役牌 白",
    "役牌 發": "役牌 发",
    "役牌 中": "役牌 中",
    "自風牌": "自风",
    "場風牌": "场风",
    "断幺九": "断幺九",
    "一盃口": "一杯口",
    "平和": "平和",
    "混全帯幺九": "混全带幺九",
    "一気通貫": "一气通贯",
    "三色同順": "三色同顺",
    "三色同刻": "三色同刻",
    "三槓子": "三杠子",
    "対々和": "对对和",
    "三暗刻": "三暗刻",
    "小三元": "小三元",
    "混老頭": "混老头",
    "七対子": "七对子",
    "純全帯幺九": "纯全带幺九",
    "混一色": "混一色",
    "二盃口": "二杯口",
    "清一色": "清一色",
    "一発": "一发",
    "天和": "天和",
    "地和": "地和",
    "大三元": "大三元",
    "四暗刻": "四暗刻",
    "四暗刻単騎": "四暗刻单骑",
    "四槓子": "四杠子",
    "字一色": "字一色",
    "緑一色": "绿一色",
    "清老頭": "清老头",
    "国士無双": "国士无双",
    "国士無双十三面待ち": "国士无双十三面",
    "小四喜": "小四喜",
    "大四喜": "大四喜",
    "九蓮宝燈": "九莲宝灯",
    "純正九蓮宝燈": "纯正九莲宝灯",
}

# 我这边根本没实现的役。它判出来、我不可能有，是已知缺口。
# 三杠子、四杠子已经补上了，只剩这两个真正的缺口。
KNOWN_GAP = {"ダブル立直": "两立直", "抜きドラ": "拔北宝牌"}

# 宝牌类：名字两边叫法不同（我「宝牌」它「赤ドラ」），但番都要算进去。
# 所以过滤只压名字，不动 han——han 里那几番两边都有，正好对着比。
DORA_NAMES = {"ドラ", "赤ドラ", "裏ドラ", "抜きドラ",
              "宝牌", "赤宝牌", "里宝牌"}

WINDS = [R.Wind.East, R.Wind.South, R.Wind.West, R.Wind.North]
YAOCHU13 = (0, 8, 9, 17, 18, 26) + tuple(range(27, 34))
FIVES = (4, 13, 22)
MELD_TYPE = {"chi": R.MeldType.Chi, "pon": R.MeldType.Pon,
             "daiminkan": R.MeldType.Daiminkan, "ankan": R.MeldType.Ankan}


# ---------- 发牌池 ----------

class Pool:
    """按种类发牌，保证每种不超过四张。

    副露和手牌共用一个池——这是唯一能保证「副露三张 + 手里一张」不会
    变成五张的办法。136 格式里每种牌有四张，池子里没了就是没了。
    """

    def __init__(self):
        self.avail = [list(range(t * 4, t * 4 + 4)) for t in range(34)]

    def shuffle(self, rng):
        for a in self.avail:
            rng.shuffle(a)

    def take(self, t, n):
        if len(self.avail[t]) < n:
            raise ValueError(f"种类 {t} 只剩 {len(self.avail[t])} 张，要 {n}")
        ids = self.avail[t][:n]
        self.avail[t] = self.avail[t][n:]
        return ids

    def take_group(self, group):
        """一组牌（可能有重复种类）按种类各取几张。"""
        ids = []
        for t, n in Counter(group).items():
            ids.extend(self.take(t, n))
        return ids


def count_red(tiles136):
    return sum(1 for i in tiles136 if i % 4 == 0 and i // 4 in FIVES)


# ---------- 造牌例 ----------

def random_ready_counts(rng, n_melds=4):
    """随机构造一个 (n_melds 组面子 + 一对雀头) 的张数表。"""

    r = rng.random()

    if n_melds == 4 and r < 0.03:                      # 国士
        counts = [0] * 34
        for t in YAOCHU13:
            counts[t] = 1
        counts[YAOCHU13[rng.randrange(13)]] += 1
        return counts

    if n_melds == 4 and r < 0.12:                      # 七对子
        counts = [0] * 34
        for t in rng.sample(range(34), 7):
            counts[t] = 2
        return counts

    for _ in range(200):
        counts = [0] * 34
        ok = True
        for _ in range(n_melds):
            if rng.random() < 0.55:
                suit = rng.randrange(3)
                start = rng.randrange(7)
                group = [suit * 9 + start + i for i in range(3)]
            else:
                t = rng.randrange(34)
                group = [t, t, t]
            for t in group:
                counts[t] += 1
                if counts[t] > 4:
                    ok = False
        if not ok:
            continue
        pair = rng.randrange(34)
        counts[pair] += 2
        if counts[pair] > 4:
            continue
        return counts

    return [0] * 34


def random_open_case(rng):
    """随机构造一个带副露的和牌型。

    返回 (手牌 13 张的 counts, 副露列表 [(tiles, open, kind)], 和牌张)。

    张数要对上：一组副露占掉 3 张（杠占 4 张但还是一条面子），
    所以剩下的手牌是 `13 - 3n - 杠数` 张。
    """
    for _ in range(400):
        # 四副露（手里只剩一对雀头）也放进来——它是最容易把张数算错的一档。
        n = rng.choice([1, 1, 2, 2, 3, 3, 4])
        used = [0] * 34
        fuuro = []
        ok = True

        for _ in range(n):
            # 杠给得比实际牌局密一些——真实对局里一副杠少见，靠随机很难撞够样本。
            kind = rng.choice(["chi", "chi", "pon", "pon", "pon",
                               "daiminkan", "daiminkan", "ankan", "ankan"])
            if kind == "chi":
                suit = rng.randrange(3)
                start = rng.randrange(7)
                group = [suit * 9 + start + i for i in range(3)]
                opened = True
            else:
                tile = rng.randrange(34)
                group = [tile] * (4 if kind in ("daiminkan", "ankan") else 3)
                opened = kind != "ankan"
            for t in group:
                used[t] += 1
                if used[t] > 4:
                    ok = False
            if not ok:
                break
            fuuro.append((group, opened, kind))
        if not ok:
            continue

        # 剩下的面子
        for _ in range(4 - n):
            for _ in range(60):
                if rng.random() < 0.55:
                    suit = rng.randrange(3)
                    start = rng.randrange(7)
                    g2 = [suit * 9 + start + i for i in range(3)]
                else:
                    t = rng.randrange(34)
                    g2 = [t, t, t]
                trial = Counter(g2)
                if all(used[x] + c <= 4 for x, c in trial.items()):
                    for x, c in trial.items():
                        used[x] += c
                    break
            else:
                ok = False
                break
        if not ok:
            continue

        pair = rng.randrange(34)
        if used[pair] + 2 > 4:
            continue
        used[pair] += 2

        hand = list(used)
        for group, _, _ in fuuro:
            for t in group:
                hand[t] -= 1
        cand = [t for t, c in enumerate(hand) if c > 0]
        if not cand:
            continue
        win = rng.choice(cand)
        hand[win] -= 1
        return hand, fuuro, win

    return [0] * 34, [], 0


# ---------- 对拍 ----------

def check_one(counts, win_tile, is_tsumo, seat_wind, round_wind, rng, fuuro=()):
    """两边各算一次，返回一份对比记录。"""
    pool = Pool()
    pool.shuffle(rng)

    # 副露先发牌，手牌用剩下的
    meld136 = []
    for group, opened, kind in fuuro:
        meld136.append((pool.take_group(group), opened, kind))
    tiles136, _ = to_136(counts, pool)

    # 从手牌里挑一张当和牌张
    win136 = None
    rest = []
    picked = False
    for i in tiles136:
        if not picked and i // 4 == win_tile:
            win136 = i
            picked = True
        else:
            rest.append(i)
    if win136 is None:
        return None
    # 赤五要数**整手**，包括和牌张那张。用 rest 数会漏掉「和的就是赤五」
    # 这种情形——挑和牌张时取的是同种类里排在最前的那张，而池子是洗过的，
    # 有四分之一的概率正好是赤的。
    red = count_red(tiles136) + sum(count_red(g) for g, _, _ in meld136)

    # 它那边。
    #
    # 手牌一律递**不含和牌张**的那一份，让它内部自己补。它有两处会补：
    # `hand.py` 在「总张数 % 3 == 1」时重建一份加了和牌张的，rust 层本身
    # 也会把 `win_tile` 算进去。所以递不含的两种情况都对，递含的会在
    # 某几档多出一张：
    #
    #     杠数 0 → 13 (1 mod 3)  触发重建       ✓
    #     杠数 1 → 14 (2 mod 3)  不触发        ✓
    #     杠数 2 → 15 (0 mod 3)  不触发        ✓
    #     杠数 3 → 16 (1 mod 3)  触发重建       ✓
    #
    # 之前按「含不含」分档递，凡是我递了含的那几档都多一张，靠拆法唯一
    # 碰巧没出事；杠一多就露馅。
    try:
        melds = [R.Meld(MELD_TYPE[kind], ids, opened,
                        -1 if kind == "ankan" else 1)
                 for ids, opened, kind in meld136]
        ev = R.HandEvaluator(sorted(rest), melds)
        cond = R.Conditions(tsumo=is_tsumo,
                            player_wind=WINDS[seat_wind - 27],
                            round_wind=WINDS[round_wind - 27])
        theirs = ev.calc(win_tile=win136, conditions=cond)
        total_no_win = len(rest) + sum(len(g) for g, _, _ in meld136)
        shape = {
            "hand": len(rest),                       # 手牌（不含和牌张）
            "meld": sum(len(g) for g, _, _ in meld136),
            "kans": sum(1 for _, _, k in fuuro if k in ("daiminkan", "ankan")),
            "gave": len(rest),                       # 实际递进去几张
            "total_no_win": total_no_win,
            "auto_add": total_no_win % 3 == 1,       # 它会不会自己补和牌张
        }
        t_names = [y.name for y in theirs.yaku_list()]
        t_win = theirs.is_win
        t_han = theirs.han
        t_fu = theirs.fu
        t_yaku = [x for x in t_names if x not in DORA_NAMES]
    except Exception as e:                                  # noqa: BLE001
        return {"error": f"riichienv: {type(e).__name__}: {e}"}

    # 我这边。注意 `score_hand` 收的是**不含和牌张**的手牌——它内部会
    # `hand[win_tile] += 1` 再加回去。所以这里要先减掉，不能把 14 张整手递进去。
    #
    # 多递一张不会立刻报错，`decompositions` 只在里面找「凑得出来的那几组」，
    # 多出来的牌它不管。门清时那 15 张里凑 14 张的组合通常唯一，所以碰巧对；
    # 副露要凑 11 张，多出来的那张就有了别的配法，一选就错成无役。
    hand = list(counts)
    hand[win_tile] -= 1
    my_fuuro = [{"tiles": g, "open": opened} for g, opened, _ in fuuro]
    t0 = time.perf_counter()
    try:
        mine = score_hand(hand, my_fuuro, win_tile, is_tsumo=is_tsumo,
                          seat_wind=seat_wind, round_wind=round_wind, dora=red)
    except Exception as e:                                  # noqa: BLE001
        return {"error": f"mjbot: {type(e).__name__}: {e}"}
    dt = (time.perf_counter() - t0) * 1000

    # 宝牌那几个名字两边叫法不同（我「宝牌」它「赤ドラ」），但番都要算进去。
    # 所以名字过滤掉、han 留着，正好对着比。
    m_names = [n for n, _ in mine["yaku"] if n not in DORA_NAMES]
    m_win = mine["han"] > 0 or mine["yakuman"] > 0
    # 役满的口径不同：我记倍数（1/2），它记 13 番/倍。归一化到「13 番」，
    # 这样同一个数能直接比。
    m_han = mine["han"] if mine["yakuman"] == 0 else mine["yakuman"] * 13

    # 役集合对齐：缺口不看
    t_set = set()
    gaps = set()
    for n in t_yaku:
        if n in KNOWN_GAP:
            gaps.add(n)
        elif n in YAKU_MAP:
            t_set.add(YAKU_MAP[n])
        else:
            t_set.add(f"?{n}")          # 映射表漏了
    m_set = set(m_names)

    return {
        "ms": dt,
        "win_mine": m_win,
        "win_theirs": t_win,
        "han_mine": m_han,
        "yakuman_mine": mine["yakuman"],
        "han_theirs": t_han,
        "fu_mine": mine["fu"],
        "fu_theirs": t_fu,
        "yaku_mine": m_set,
        "yaku_theirs": t_set,
        "gaps": gaps,
        "shape": shape,
        "counts": list(counts),
        "fuuro": [(list(g), op, k) for g, op, k in fuuro],
        "win": win_tile,
        "tsumo": is_tsumo,
        "sw": seat_wind,
        "rw": round_wind,
    }


def to_136(counts, pool):
    tiles = []
    for t, c in enumerate(counts):
        if c:
            tiles.extend(pool.take(t, c))
    return tiles, count_red(tiles)


def describe(r):
    tiles = "".join(name_of(t) for t, c in enumerate(r["counts"]) for _ in range(c))
    open_txt = ""
    if r["fuuro"]:
        parts = []
        for group, opened, kind in r["fuuro"]:
            body = "".join(name_of(t) for t in group)
            parts.append(("明" if opened else "暗") + kind + ":" + body)
        open_txt = "｜副露 " + "、".join(parts)
    return (f"手牌 {tiles}{open_txt}｜和 {name_of(r['win'])}"
            f"｜{'自摸' if r['tsumo'] else '荣和'}"
            f"｜自风 {name_of(r['sw'])} 场风 {name_of(r['rw'])}")


def pct(values, q):
    if not values:
        return 0.0
    s = sorted(values)
    i = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[i]


def main():
    # 两个参数都能省，也都能**单独**给：`compare_rules.py open` 和
    # `compare_rules.py 3000` 都成立。早先按位置读，只给 mode 就会 int("open") 崩。
    argv = sys.argv[1:]
    mode = next((a for a in argv if a in ("closed", "open", "mixed")), "closed")
    nums = [a for a in argv if a.isdigit()]
    n = int(nums[0]) if nums else 3000
    rng = random.Random(20261205)

    rows = []
    errors = []
    gap_hits = {}
    for k in range(n):
        want_open = (mode == "open") or (mode == "mixed" and k % 2 == 1)
        if want_open:
            hand13, fuuro, win = random_open_case(rng)
            if not fuuro:
                continue
            counts = list(hand13)
            counts[win] += 1
        else:
            counts = random_ready_counts(rng)
            cand = [t for t, c in enumerate(counts) if c]
            if not cand:
                continue
            fuuro = ()
            win = rng.choice(cand)

        sw = rng.choice([27, 28, 29, 30])
        rw = rng.choice([27, 28])
        r = check_one(counts, win, rng.random() < 0.5, sw, rw, rng, fuuro)
        if r is None:
            continue
        if "error" in r:
            errors.append(r["error"])
            continue
        rows.append(r)
        for g in r["gaps"]:
            gap_hits[g] = gap_hits.get(g, 0) + 1

    # 带已知缺口的样本不参与比对：它判出的那个役我根本没有，番差、漏和
    # 都是我这边缺东西，不是算错。缺口的次数单独统计在下面。
    clean = [r for r in rows if not r["gaps"]]

    illegal = [r for r in clean if r["win_mine"] and not r["win_theirs"]]
    missed = [r for r in clean if not r["win_mine"] and r["win_theirs"]]
    # 番只在两边都判「有役」时才有意义。无役那手我按定义返回 0 番，
    # 它照样把赤宝牌的番加在 `han` 上——比下去全是口径噪音。
    han_diff = [r for r in clean if r["win_mine"] and r["win_theirs"]
                and r["han_mine"] != r["han_theirs"]]
    # 符只在两边都判「有役」时才有意义。无役那手我不算符（返回 0），
    # 它照样给一个符数，比下去全是噪音。
    fu_diff = [r for r in clean if r["win_mine"] and r["win_theirs"]
               and r["han_mine"] == r["han_theirs"] and r["fu_mine"] != r["fu_theirs"]]
    yaku_diff = [r for r in clean if r["win_mine"] and r["win_theirs"]
                 and r["han_mine"] == r["han_theirs"] and r["yaku_mine"] != r["yaku_theirs"]]

    ms = [r["ms"] for r in rows]
    open_n = sum(1 for r in rows if r["fuuro"])

    print(f"\n样本 {len(rows)} 手（含副露 {open_n} 手；构造失败/异常 {len(errors)} 手）")
    print(f"耗时  p50 {pct(ms,.5):.3f}  p90 {pct(ms,.9):.3f}  "
          f"p99 {pct(ms,.99):.3f}  p99.5 {pct(ms,.995):.3f}  max {max(ms):.3f}  ms")

    print("\n== 判定一致性 ==")
    same_win = sum(1 for r in rows if r["win_mine"] == r["win_theirs"])
    print(f"  有役/无役 一致 {same_win}/{len(rows)}  "
          f"（{100*same_win/max(1,len(rows)):.2f}%）")
    print(f"  非法（我说能和、它说不能）{len(illegal)}")
    print(f"  漏和（我说无役、它说能和）{len(missed)}")
    print(f"  番差 {len(han_diff)}   符差 {len(fu_diff)}   役集合差 {len(yaku_diff)}")

    if gap_hits:
        print("\n== 已知缺口（我没实现的役，不算错）==")
        for k, v in sorted(gap_hits.items(), key=lambda x: -x[1]):
            print(f"  {KNOWN_GAP.get(k, k)}  {v} 次")

    def dump(title, items, body):
        if not items:
            return
        print(f"\n== {title}（前 8 例）==")
        for r in items[:8]:
            print("  " + describe(r))
            print("    " + body(r))

    dump("非法", illegal,
         lambda r: f"我 han={r['han_mine']} {sorted(r['yaku_mine'])} / 它 is_win=False")
    dump("漏和", missed,
         lambda r: f"我 han=0 / 它 {r['han_theirs']} 番 {sorted(r['yaku_theirs'])}")
    dump("番数不同", han_diff,
         lambda r: (f"我 {r['han_mine']} 番 {sorted(r['yaku_mine'])}"
                    f" / 它 {r['han_theirs']} 番 {sorted(r['yaku_theirs'])}"))
    dump("符数不同", fu_diff,
         lambda r: f"我 {r['fu_mine']} 符 / 它 {r['fu_theirs']} 符"
                   f"（{r['han_mine']} 番，{sorted(r['yaku_mine'])}）")
    dump("役集合不同", yaku_diff,
         lambda r: (f"我 {sorted(r['yaku_mine'])} / 它 {sorted(r['yaku_theirs'])}"
                    f"（都是 {r['han_mine']} 番）"))

    if errors:
        print("\n== 异常（前 5 例）==")
        for e in errors[:5]:
            print("  " + e)

    bad = len(illegal) + len(missed) + len(han_diff) + len(fu_diff) + len(yaku_diff)
    print(f"\n需要处理的差异 {bad} 处")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
