"""立直与杠：从人类牌谱里抽决策点，做交叉表，给参数找锚点。

## 为什么两件事放在一个脚本里

提取是瓶颈（5,000 份半庄约二十分钟），而两者要的都是同一条事件流上的「这一手
能不能这么干」。扫一遍抽两份数据，比扫两遍省一半时间。

## 立直：决策点怎么定义

**只看「本来就在听牌、且打出去还听得成」的那一次出牌。** 具体是同时满足：

    门清（没有副露）     立直硬条件
    还没立过             已经立直的不算新决策
    点数 ≥ 1000          立直棒出不起就不能立
    牌山 ≥ 4             引擎的合法动作里没有立直
    打完听牌             宣言牌打出去之后 shanten == 0

满足之后，人类这一巡立了（`reach` 事件在 `dahai` 之前）就是正样本，没立就是负样本。

**故意不收「能听牌却打了一张不听牌」的点**：那是弃牌选择的题，0.9.22 已经做过了。
硬塞进来会让「不立直」这一类的分布变味——它混着「这手根本不打算听」。

## 杠：三类分别抽

    大明杠   别人打出的牌，自己手里正好三张
    暗杠     自己摸到第四张
    加杠     自己碰过一门，又摸到第四张

**负样本的取法**：记下这个点，然后看该家在下一次出牌之前有没有出现对应的杠事件
（暗杠之后要先摸岭上再打牌，所以 pending 能活到那一刻）。没出现就是「能杠没杠」。

## 用法

    python tools/check/fit_riichi_kan.py --n 200            # 小样本看数
    python tools/check/fit_riichi_kan.py --n 5000 --dump 牌谱/riichi_kan.npz

`--dump` 存下来给 `fit_riichi_kan_logit.py` 用，免得重复提取。
"""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.act import _open_score                             # noqa: E402
from mjbot.feat import wall_left                              # noqa: E402
from mjbot.riichi import remaining_tiles                      # noqa: E402
from mjbot.rule import dora_set                                # noqa: E402
from mjbot.shape import shanten, winning_tiles                # noqa: E402
from mjbot.state import GameState                             # noqa: E402
from mjbot.tiles import Z_START, counts_of, to_id             # noqa: E402
from mjlog2mjai import parse                                  # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

#: 立直点的特征列。**顺序就是 dump 出来的列序**，改名前先看文档。
LIICHI_COLS = (
    "honor_left",      # 字牌待牌，物理剩余张数（不加权、不含振听）
    "term_left",       # 幺九数牌待牌
    "mid_left",        # 中张待牌
    "tanki_mid_left",  # 其中「单骑吊中张」那部分（3~7 且手里的孤张）
    "furiten",         # 待牌里有落在自己牌河的（1/0）——二元，整手听牌都荣不了
    "n_wait_kinds",    # 待牌有几种
    "han",             # 暗听番数（无役是 0——立直本身可以给役）
    "fu",              # 符
    "turn",            # 第几巡
    "wall_left",       # 牌山还剩几张
    "n_dora_marker",   # 宝牌指示牌几张（杠过就多，里宝也跟它走）
    "kyotaku",         # 供托
    "score",           # 自己点数 / 1000
    "is_dealer",       # 是不是亲家
    "n_riichi",        # 场上已经有几家立直
)

#: 杠点的特征列。
KAN_COLS = (
    "is_open",         # 已经副露过
    "n_melds",
    "shanten",         # 杠完（手牌少三张）之后的向听
    "turn",
    "wall_left",
    "n_dora_marker",
    "kyotaku",
    "tile_honor",
    "tile_terminal",
    "is_riichi",
    "hand_dora",       # 手上普通宝牌张数
    "hand_red",        # 手上赤五张数
)

KAN_KINDS = ("daiminkan", "ankan", "kakan")


def _wait_split(state, counts13, waits, seen):
    """把待牌拆成「字牌 / 幺九 / 中张」，外加一个振听标记、一个恒 0 的占位列。

    `tanki_mid`（单骑吊中张）**2026-12-11 起恒 0**：`is_tanki` 已停用
    （`mjbot/rule.py` 里那块注释掉了），这一列只为保持旧 npz 的列序而留着。

    不乘权重——权重正是要拟合的东西，这里给原始张数，由回归自己定系数。

    **振听是二元的，不逐张剔。** 日麻的振听按整个听牌形判：自己舍牌里只要有
    任意一张待牌，所有待牌都不能荣和（听 3m/6m、3m 在河里，6m 也荣不了，
    只能自摸）。所以牌种分类照收全部待牌——自摸那条路还在——单独给一个 0/1。

    这样模型是

        价值 = 加权张数 − furiten_penalty × [振听]

    惩罚是固定量而非比例：15 张的振听照样可能比 8 张的非振听强，但 8 张的
    振听比 4 张的非振听差。按比例折做不出这个——要 15s > 8 就得 s > 0.53，
    要 8s < 4 就得 s < 0.5，不能同时成立。
    """
    #: 用 `discarded_ever`（自己打过的所有牌，含被碰走/吃走的），和 `act._furiten`
    #: 同一口径。只看 `state.river` 会漏掉「打出去被鸣走的那张」，而那张照样算振听。
    mine = set(state.discarded_ever)
    acc = {"honor": 0, "term": 0, "mid": 0, "tanki_mid": 0,
           "furiten": 0.0, "total": 0}
    for t in waits:
        left = max(0, 4 - seen[t] - counts13[t])
        acc["total"] += left
        if t >= Z_START:
            acc["honor"] += left
        elif t % 9 in (0, 8):
            acc["term"] += left
        else:
            acc["mid"] += left
            #: **不再拆「单骑吊中张」**（2026-12-11）：`is_tanki` 已停用。
            #: `acc["tanki_mid"]` 保持 0，`LIICHI_COLS` 和已 dump 的 npz 列序不动。
        if t in mine:
            acc["furiten"] = 1.0
    return acc


def _liichi_point(st, seat: int, tile: int) -> tuple[list[float], float] | None:
    """这一个出牌点算不算立直决策点；算就算出特征。"""
    me = st.me or 0
    #: **只看 `riichi`，不看 `riichi_pending`。** 宣言那一巡 `reach` 事件已经被
    #: `apply` 过、`pending` 正好是 True——拿它当「已经立过了」会把**所有正样本
    #: 全跳掉**，只剩下一堆「能立没立」的点，立直率算出来是 0%。这个坑踩过一次。
    if st.riichi[me]:
        return None
    if st.melds[me]:
        return None
    if st.scores[me] < 1000:
        return None
    if wall_left(st) < 4:
        return None

    counts = st.my_counts()
    if counts[tile] <= 0:
        return None
    counts[tile] -= 1
    if shanten(counts, st.need) != 0:
        return None
    waits = winning_tiles(counts, st.need)
    if not waits:
        return None

    seen = counts_of(st.all_seen())
    split = _wait_split(st, counts, waits, seen)
    try:
        han, fu = _open_score(st, tile)
    except Exception:                                        # noqa: BLE001
        han, fu = 0, 0

    feat = [
        float(split["honor"]),
        float(split["term"]),
        float(split["mid"]),
        float(split["tanki_mid"]),
        float(split["furiten"]),
        float(len(waits)),
        float(min(han, 20)),
        float(fu),
        float(st.turn),
        float(wall_left(st)),
        float(len(st.dora_markers)),
        float(st.kyotaku),
        float(st.scores[me]) / 1000.0,
        1.0 if st.oya == me else 0.0,
        float(sum(1 for r in st.riichi if r)),
    ]
    #: 现役判据算出来的加权枚数，只用来画交叉表，不进回归
    current = sum(remaining_tiles(st, counts, waits).values())
    return feat, current


def _kan_point(st, seat: int, tile: int, kind: str) -> list[float] | None:
    """杠点的特征。`kind` 是这三种里我们希望它成为的那一类。"""
    me = st.me or 0
    if wall_left(st) <= 0:
        return None
    counts = st.my_counts()
    if counts[tile] <= 0:
        return None

    probe = counts.copy()
    if kind == "daiminkan":
        probe[tile] -= 3
        need_after = st.need - 1
    elif kind == "ankan":
        probe[tile] -= 4
        need_after = st.need - 1
    else:
        probe[tile] -= 1
        need_after = st.need

    try:
        sh = shanten(probe, need_after)
    except Exception:                                        # noqa: BLE001
        return None

    dora = dora_set(st.dora_markers)
    hand_dora = sum(c for i, c in enumerate(counts) if i in dora)
    hand_red = st.my_red or 0

    return [
        1.0 if st.melds[me] else 0.0,
        float(len(st.melds[me])),
        float(sh),
        float(st.turn),
        float(wall_left(st)),
        float(len(st.dora_markers)),
        float(st.kyotaku),
        1.0 if tile >= Z_START else 0.0,
        1.0 if (tile < Z_START and tile % 9 in (0, 8)) else 0.0,
        1.0 if st.riichi[me] else 0.0,
        float(hand_dora),
        float(hand_red),
    ]


def scan_file(path: Path, max_points: int = 0) -> dict:
    """一份牌谱 → 立直点与杠点。四个座位都扫。"""
    out = {"files": 1, "fatal": None, "skip": 0,
           "liichi": [], "kan": [], "seats": [], "counts": {}}
    try:
        events, _w = parse(path.read_bytes())
    except Exception as exc:                                 # noqa: BLE001
        out["fatal"] = f"{path.name}: {type(exc).__name__}"
        return out

    #: 这一份里有几局（用来把「决策点数」换算成「每局几次」）
    out["counts"]["kyoku"] = sum(1 for e in events if e.get("type") == "start_kyoku")

    for seat in range(4):
        st = GameState()
        st.me = seat
        reach_now = False
        #: 这一段连续听牌里，立直机会已经给过一次了。
        #:
        #: **不设这个标志，立直率会被系统性低估。** 一手牌一旦听牌，之后每一巡
        #: 摸打（只要还听着、还没立）都会算出一个新点，而人类立直只发生一次——
        #: 于是「默听三巡再立直」记成 1 正 2 负，「一直默听到流局」记成 5 个负样本。
        #: 分母就这么胀起来了。真正的决策时刻是**首次能立直的那一巡**。
        offered = False
        #: 「局 × 座」这个单位的两个标记：这一局这一座**出现过**可立直机会吗、
        #: 最后**立了吗**。和上面的点口径是两回事：一局里先听牌没立、后来再听牌
        #: 立了，点口径只记第一次（负），这里记正。
        chance_this = False
        riichi_this = False
        started = False
        #: [(kind, feats)] — 还没结算的杠点
        pending: list[tuple[str, list[float]]] = []

        for ev in events:
            t = ev.get("type")
            if out["fatal"]:
                break

            # ── 换局：先把上一局的座单位结算掉 ──
            if t == "start_kyoku":
                if started:
                    out["seats"].append((chance_this, riichi_this))
                started = True
                reach_now = False
                offered = False
                chance_this = False
                riichi_this = False
                pending.clear()

            # ── 事件之前：这一刻的决策点 ──
            if t == "reach" and ev.get("actor") == seat:
                reach_now = True
                riichi_this = True

            elif t in KAN_KINDS and ev.get("actor") == seat:
                for i, (kind, feat) in enumerate(pending):
                    if kind == t:
                        out["kan"].append((feat, 1, KAN_KINDS.index(t)))
                        pending.pop(i)
                        break

            elif t == "dahai" and ev.get("actor") == seat:
                # 一、立直点（14 张，还没打）
                if not max_points or len(out["liichi"]) < max_points:
                    got = _liichi_point(st, seat, to_id(ev["pai"]))
                    if got is None:
                        # 这一打之后不听牌了（或压根不能听）→ 下一段听牌重新算
                        offered = False
                        out["skip"] += 1
                    else:
                        chance_this = True
                        if not offered:
                            feat, current = got
                            out["liichi"].append(
                                (feat, 1 if reach_now else 0, current))
                            offered = True
                        else:
                            out["skip"] += 1
                reach_now = False

                # 二、这一家的杠点结算：没杠的都算 0
                for kind, feat in pending:
                    out["kan"].append((feat, 0, KAN_KINDS.index(kind)))
                pending.clear()

            # 三、攒新的大明杠点：别人打的牌，自己手里三张
            elif t == "dahai" and ev.get("actor") != seat:
                tile = to_id(ev["pai"])
                if st.my_counts()[tile] == 3:
                    feat = _kan_point(st, seat, tile, "daiminkan")
                    if feat is not None:
                        pending.append(("daiminkan", feat))

            try:
                st.apply(ev)
            except Exception:                                # noqa: BLE001
                out["skip"] += 1
                break

            # ── 事件之后：刚摸完牌，这才是暗杠 / 加杠的决策时刻 ──
            #
            # **必须在 `apply` 之后看**：`tsumo` 之前手里是 13 张，"四张同种"
            # 这个条件压根不成立。而且只认「摸到的就是这门牌」——手里四张
            # 一直满足 `counts == 4`，不卡这一条的话每一巡摸牌都会重复记一个点。
            if t == "tsumo" and ev.get("actor") == seat:
                drawn = to_id(ev["pai"])
                counts = st.my_counts()
                if counts[drawn] == 4:
                    feat = _kan_point(st, seat, drawn, "ankan")
                    if feat is not None:
                        pending.append(("ankan", feat))
                for m in st.melds[seat]:
                    if m["kind"] == "pon" and m["tiles"][0] == drawn:
                        feat = _kan_point(st, seat, drawn, "kakan")
                        if feat is not None:
                            pending.append(("kakan", feat))
                        break

        if started:
            out["seats"].append((chance_this, riichi_this))

    return out


def _q(vals, pct: float):
    if not len(vals):
        return float("nan")
    return float(np.percentile(vals, pct))


def _bucket_table(rows: list[tuple[float, float]], edges, title: str,
                  xlabel: str) -> None:
    """一列数分桶，看每桶的立直率。"""
    print(f"\n【{title}】")
    print(f"  {xlabel:<14} {'点数':>7} {'立直率':>7}")
    for lo, hi in zip(edges[:-1], edges[1:]):
        seg = [y for x, y in rows if lo <= x < hi]
        if not seg:
            print(f"  {lo:>5.1f}~{hi:<7.1f} {0:>7} {'—':>7}")
            continue
        print(f"  {lo:>5.1f}~{hi:<7.1f} {len(seg):>7} "
              f"{sum(seg) / len(seg) * 100:>6.1f}%")


def report(res: list[dict]) -> None:
    lii = [r for d in res for r in d["liichi"]]
    kan = [r for d in res for r in d["kan"]]
    files = sum(d["files"] for d in res)
    fatal = [d["fatal"] for d in res if d["fatal"]]

    print(f"\n文件 {files} 份，解析失败 {len(fatal)}")
    if fatal:
        print("  " + "、".join(fatal[:5]))
    kyoku = sum(d["counts"].get("kyoku", 0) for d in res)
    n_lii = sum(r[1] for r in lii)
    print(f"局数 {kyoku:,}")
    print(f"立直决策点 {len(lii):,}（每局 {len(lii) / max(1, kyoku):.2f} 个），"
          f"其中立直 {n_lii:,}（决策点口径 {n_lii / max(1, len(lii)) * 100:.1f}%，"
          f"每局 {n_lii / max(1, kyoku):.2f} 次）")

    seats = [s for d in res for s in d["seats"]]
    if seats:
        n_chance = sum(1 for c, _r in seats if c)
        n_reach = sum(1 for _c, r in seats if r)
        print(f"\n「局 × 座」单位 {len(seats):,}")
        print(f"  出现过可立直机会 {n_chance:,}"
              f"（占所有座位的 {n_chance / len(seats) * 100:.1f}%）")
        print(f"  最后立直了 {n_reach:,}"
              f"（在有机会的座位里 {n_reach / max(1, n_chance) * 100:.1f}%，"
              f"占所有座位 {n_reach / len(seats) * 100:.1f}%）")
    print(f"杠点 {len(kan):,}，其中杠 {sum(r[1] for r in kan):,}"
          f"（{sum(r[1] for r in kan) / max(1, len(kan)) * 100:.1f}%）")

    if not lii:
        return
    print("\n杠按种类（杠点数 / 杠了）")
    for i, name in enumerate(KAN_KINDS):
        seg = [r for r in kan if r[2] == i]
        if seg:
            print(f"  {name:<10} {len(seg):>7}  杠 {sum(r[1] for r in seg):>6}"
                  f"  {sum(r[1] for r in seg) / len(seg) * 100:>5.1f}%")

    idx = {name: i for i, name in enumerate(LIICHI_COLS)}
    rows = [(r[2], r[1]) for r in lii]           # (现役加权枚数, 立直?)
    _bucket_table(rows, [0, 0.5, 1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 12, 99],
                  "现役判据的加权枚数 → 人类立直率", "加权枚数")
    _bucket_table([(r[0][idx["han"]], r[1]) for r in lii],
                  [0, 1, 2, 3, 4, 5, 6, 7, 8, 20], "暗听番数 → 立直率", "番数")
    _bucket_table([(r[0][idx["turn"]], r[1]) for r in lii],
                  [0, 2, 4, 6, 8, 10, 12, 14, 16, 99], "巡目 → 立直率", "巡目")
    _bucket_table([(r[0][idx["n_dora_marker"]], r[1]) for r in lii],
                  [0, 1, 2, 3, 4, 9], "宝牌指示牌张数 → 立直率", "张数")
    _bucket_table([(r[0][idx["wall_left"]], r[1]) for r in lii],
                  [0, 8, 16, 24, 32, 40, 48, 56, 70], "牌山剩余 → 立直率", "张数")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--dump", type=str, default="")
    ap.add_argument("--max-points", type=int, default=0,
                    help="每份牌谱最多收这么多立直点（0 = 不限）")
    args = ap.parse_args()

    files = sorted(CORPUS.glob("*.mjlog"))[:args.n]
    if not files:
        files = sorted(CORPUS.glob("**/*.mjlog"))[:args.n]
    print(f"牌谱 {len(files)} 份，{args.workers} 进程")

    t0 = time.time()
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        res = list(ex.map(scan_file, files, [args.max_points] * len(files)))
    print(f"提取完成，{time.time() - t0:.1f} 秒")

    report(res)

    if args.dump:
        lii = [(r[0], r[1], r[2]) for d in res for r in d["liichi"]]
        kan = [r for d in res for r in d["kan"]]
        np.savez_compressed(
            args.dump,
            liichi_x=np.array([r[0] for r in lii], dtype=np.float32),
            liichi_y=np.array([r[1] for r in lii], dtype=np.int8),
            liichi_cur=np.array([r[2] for r in lii], dtype=np.float32),
            kan_x=np.array([r[0] for r in kan], dtype=np.float32),
            kan_y=np.array([r[1] for r in kan], dtype=np.int8),
            kan_kind=np.array([r[2] for r in kan], dtype=np.int8),
            liichi_cols=np.array(LIICHI_COLS),
            kan_cols=np.array(KAN_COLS),
        )
        print(f"\n存到 {args.dump}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
