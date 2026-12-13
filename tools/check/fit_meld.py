"""从人类牌谱统计**副露决策点**，为 `MeldConfig` 的各参数拟合初值。

    python tools/check/fit_meld.py --n 50            # 先看几十份
    python tools/check/fit_meld.py --n 2000 --workers 8

## 一个决策点是什么

别人打出一张牌，我手上**有某种鸣法可用**（碰 / 吃 / 大明杠），这时候我面临一次
选择：鸣或不鸣。所以一个「候选」= （打牌者, 鸣法, 我）。同一张牌可能同时有碰和吃
两种候选（手里 `2m2m3m4m` 别人打 2m），两条各记一次。

`taken` = 这个候选**实际被采用**了。一场里最多只有一个候选被采用（真鸣的那一家
那一种），但分母是全部候选——这正是要估的量：给定一个可鸣机会，人类多常鸣。

## 记哪些维度

对应 `MeldConfig` 的每一项：

    n_melds         → route_cost_by_count
    shanten_before  → route_cost_progress
    turn            → route_decay_per_turn
    dora            → route_cost_dora_relief
    威胁（立直/三副露） → defend_penalty
    kind            → allow_chi / pon_requires_yakuhai
    menzen          → 门清标志（**2026-12-11 起不再用来定系数**，见下）

> **`menzen` / `lost_han` 这一维已经归零（2026-12-11 23:1x）。**
> `lost_han_shape=False` 时 `lost_han` 就是 `menzen` 的 0/1 复制，所以
> `1 + lost_han × route_cost_han_weight` 和 `route_cost_by_count[0]` **完全共线**，
> 两个数里只有乘积可识别。乘积 2.7 已经并进五格表第一格、系数归零
> （`开发记录.md` 0.9.164）。下面那张 `menzen` 表**照常输出**——它现在的作用是
> 检验「丢立直那 1 番到底值多少」这个假设，不是拿来标参数的。

## 数据

`牌谱/human_new/` 下 12,702 份天凤半庄（gzip 的平铺 XML）。四家手牌从
`start_kyoku.tehais` 起手、按 `tsumo` / `dahai` / 鸣牌事件增量维护——天凤是全景
牌谱，所以**四家都看得到**，不用像 `probe_retreat` 那样每个座位重放一遍。

## 口径

- **分母是候选，不是「有鸣牌机会的那一手」**。一手能碰也能吃时算两个候选，因为
  人类是分别决定的（吃和碰的代价不一样）。
- 向听按**鸣之前**那 13（或 10/7）张算，`need = 4 − n_melds`。
- `dora` 只数表宝（含赤）。里宝要等和牌，决策时看不到。
- 威胁 = 别人立直或已经三副露的家数。
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
from functools import partial
import gzip
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot.potential import han_split                 # noqa: E402
from mjbot.shape import shanten                      # noqa: E402
from mjbot.rule import effective_tiles               # noqa: E402
from mjbot.tiles import counts_of, dora_from, to_id  # noqa: E402
from mjlog2mjai import parse                          # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

TURN_BUCKETS = ((1, 4), (5, 6), (7, 8), (9, 10), (11, 12), (13, 99))

FIELDS = ("n_melds", "shanten", "turn", "dora", "threat", "kind",
          "tile_dora", "menzen")


def turn_bucket(t: int) -> str:
    for lo, hi in TURN_BUCKETS:
        if lo <= t <= hi:
            return f"{lo}+" if hi == 99 else f"{lo}–{hi}"
    return "1–4"


def dora_bucket(n: int) -> str:
    return str(n) if n <= 2 else "3+"


def shanten_bucket(s: int) -> str:
    return "5+" if s >= 5 else str(s)


def _bucket(c: dict) -> dict:
    return {
        "n_melds": str(c["n_melds"]),
        "shanten": shanten_bucket(c["shanten"]),
        "turn": turn_bucket(c["turn"]),
        "dora": dora_bucket(c["dora"]),
        "threat": c["threat"],
        "kind": c["kind"],
        "tile_dora": c["tile_dora"],
        "menzen": c["menzen"],
    }


def _count(agg: dict, c: dict, *, taken: bool) -> None:
    """一个候选进账：分母恒记，`taken=True` 时再记分子。"""
    b = _bucket(c)
    agg["total"] += 1
    for f in FIELDS:
        agg[f][b[f]] += 1
    agg["grid"][(c["n_melds"], c["shanten"])] += 1
    if agg["dump"]:
        agg["rows"].append({
            "n": c["n_melds"], "sh": c["shanten"], "turn": c["turn"],
            "dora": c["dora"], "threat": 1 if c["threat"] == "有" else 0,
            "kind": c["kind"], "tdora": 1 if c["tile_dora"] == "是" else 0,
            "menzen": 1 if c["menzen"] == "门清" else 0, "y": 1 if taken else 0,
            "eff": c.get("eff", 0),
            #: 门清手牌鸣掉会丢几番（`potential.lost_han_if_opened`）。已副露恒 0。
            "lh": c.get("lh", 0.0),
            #: 门清手牌鸣掉**还剩**几番（`potential.open_han_detail`）。已副露恒 0。
            #: 和 `lh` 是同一件事的两半：只有 `lh` 时它被迫兼任收益，系数会翻正。
            "oh": c.get("oh", 0.0),
            #: 副露后仍成立的役种个数（进度 ≥ 0.5 的项）。`oh` 的布尔对照。
            "nv": c.get("nv", 0),
            #: 鸣完之后向听降几档。控制它之后 `lost_han` 的系数才是「丢番的代价」，
            #: 而不是「牌型好所以爱鸣」。
            "dsh": c.get("dsh", 0),
        })
    if not taken:
        return
    agg["taken"] += 1
    for f in FIELDS:
        agg["take_" + f][b[f]] += 1
    agg["grid_take"][(c["n_melds"], c["shanten"])] += 1


def new_agg() -> dict:
    d = {"files": 0, "warn": 0, "fatal": [], "n_kyoku": 0}
    for f in FIELDS:
        d[f] = Counter()
        d["take_" + f] = Counter()
    d["grid"] = Counter()          # (n_melds, shanten) -> 候选
    d["grid_take"] = Counter()
    d["total"] = 0
    d["taken"] = 0
    d["rows"] = []                 # `--dump` 时收明细（拟合回归用）
    d["dump"] = False
    return d


def _add(dst: dict, src: dict) -> None:
    for k, v in src.items():
        if isinstance(v, Counter):
            dst[k].update(v)
        elif isinstance(v, list):
            dst[k].extend(v)
        else:
            dst[k] += v


def scan_file(path: Path, dump: bool = False) -> dict:
    agg = new_agg()
    agg["dump"] = dump
    agg["files"] = 1
    try:
        #: `parse()` 自己解压，传**原始字节**（传解压后的会报 `Not a gzipped file`）。
        events, warns = parse(path.read_bytes())
    except Exception as exc:                          # noqa: BLE001
        agg["fatal"].append(f"{path.name}: {type(exc).__name__}: {exc}")
        return agg
    agg["warn"] = 1 if warns else 0
    agg["n_kyoku"] = sum(1 for e in events if e.get("type") == "start_kyoku")

    hands: list = [None] * 4
    oya = 0
    bakaze_id = 0
    n_melds = [0] * 4
    riichi = [False] * 4
    dora_targets: list[int] = []
    turn = [0] * 4
    seen = [0] * 34          # 全场明牌（弃牌 + 副露），算进张要减掉
    #: 各家**暗杠**掉的牌。只有杠的那一家自己知道这四张再也摸不到，
    #: 别人看不到（天凤暗杠不亮牌种），所以不能并进全局 `seen`。
    concealed = [[0] * 34 for _ in range(4)]
    pending: list[dict] = []

    def flush() -> None:
        """把这一批候选记进分母。**不采用的也要记**，否则鸣率会虚高。"""
        for c in pending:
            _count(agg, c, taken=False)
        pending.clear()

    def settle(actor: int | None = None, kind: str | None = None) -> None:
        """结掉这一批：全部进分母，命中 `(actor, kind)` 的那条再进分子。

        **必须一起做。** 先 `take` 再 `flush` 的话，同一张牌上没被采用的其他候选
        会连分母都进不去——那正是第一版交叉表算出 155% 的原因。
        """
        for c in pending:
            hit = actor is not None and c["seat"] == actor and c["kind"] == kind
            _count(agg, c, taken=hit)
        pending.clear()

    for ev in events:
        t = ev.get("type")

        if pending and t not in ("pon", "chi", "daiminkan"):
            flush()

        if t == "start_kyoku":
            #: 坐次和场风。`lost_han` 要按门清口径算役种进度（平和 / 混一色那几项
            #: 看风位），所以得知道庄家是谁、这场是什么风。
            oya = int(ev.get("oya", 0))
            bakaze_id = {"E": 0, "S": 1, "W": 2, "N": 3}.get(ev.get("bakaze", "E"), 0)
            th = ev.get("tehais") or []
            #: `tehais` 是牌**名字**（"1m" / "5mr" / "E"），先转成 34 维 id。
            hands = ([counts_of([to_id(x) for x in h]) for h in th]
                     if len(th) == 4 else [None] * 4)
            n_melds = [0] * 4
            riichi = [False] * 4
            turn = [0] * 4
            seen = [0] * 34
            concealed = [[0] * 34 for _ in range(4)]
            dm = ev.get("dora_marker")
            dora_targets = [dora_from(to_id(dm))] if dm else []
            continue
        if hands[0] is None:
            continue

        if t == "tsumo":
            a = int(ev["actor"])
            hands[a][to_id(ev["pai"])] += 1
            turn[a] += 1
        elif t == "dora":
            dm = ev.get("dora_marker")
            if dm:
                dora_targets.append(dora_from(to_id(dm)))
        elif t == "reach":
            riichi[int(ev["actor"])] = True
        elif t == "dahai":
            a = int(ev["actor"])
            tile = to_id(ev["pai"])
            threats = sum(1 for s in range(4)
                          if s != a and (riichi[s] or n_melds[s] >= 3))
            for s in range(4):
                if s == a or hands[s] is None:
                    continue
                need = 4 - n_melds[s]
                if need <= 0:
                    continue
                cnt = hands[s][tile]
                kinds = []
                if cnt >= 2:
                    kinds.append("pon")
                if cnt == 3:
                    kinds.append("daiminkan")
                if s == (a + 1) % 4 and tile < 27:
                    base = tile - tile % 9
                    for lo, hi in ((tile - 2, tile - 1), (tile - 1, tile + 1),
                                   (tile + 1, tile + 2)):
                        if lo < base or hi >= base + 9:
                            continue
                        if hands[s][lo] and hands[s][hi]:
                            kinds.append("chi")
                            break
                if not kinds:
                    continue
                sh = shanten(hands[s], need)
                #: 鸣**之前**那手牌的有效牌枚数。只在 `--dump` 时算：
                #: 一张牌要试 34 种摸法，481k 候选会把它算成几十倍开销。
                eff = 0
                if agg["dump"]:
                    #: 暗杠掉的牌只有本家算「已见」。`any` 检查让它常见路径免建新表。
                    seen_s = ([seen[i] + concealed[s][i] for i in range(34)]
                              if any(concealed[s]) else seen)
                    eff = effective_tiles(hands[s], need, seen_s, base=sh)
                dcb = sum(hands[s][d] for d in dora_targets)
                #: 门清这手牌鸣掉会丢几番 / 还能剩几番。只在 `--dump` 且**门清**时算——
                #: 已副露的手牌 lost_han 恒 0（平和/一杯口早没了），`oh` 也一样按门清
                #: 口径算，两边对称，才谈得上「同一批牌丢了 k 番、剩 j 番」。
                #: 纯函数，和 `act._meld_lost_han` 共用 `potential`。
                lh = 0.0
                oh = 0.0
                nv = 0
                if agg["dump"] and n_melds[s] == 0:
                    _sw = 27 + (s - oya) % 4
                    _rw = 27 + bakaze_id
                    #: 一次算完三列：分别调 `lost_han_if_opened` 和
                    #: `open_han_detail` 会把 `yaku_parts` 跑两遍，200 万候选
                    #: 上差好几分钟。
                    lh, oh, nv = han_split(hands[s], _sw, _rw)
                #: 鸣完之后向听降几档（`dsh`）。**必须记它**：`lost_han` 高的手牌
                #: 往往牌型更好、鸣下去降得多，不控制这一项，`lost_han` 的系数会
                #: 把 `d_speed` 的效应一起吸走（实测正号，和牌理相反）。
                dsh_by_kind: dict[str, int] = {}
                if agg["dump"]:
                    _need_after = max(need - 1, 0)
                    for _k in set(kinds):
                        if _k == "pon" and hands[s][tile] >= 2:
                            h = list(hands[s])
                            h[tile] -= 2
                            dsh_by_kind[_k] = sh - shanten(h, _need_after)
                        elif _k == "daiminkan" and hands[s][tile] >= 3:
                            h = list(hands[s])
                            h[tile] -= 3
                            dsh_by_kind[_k] = sh - shanten(h, _need_after)
                        elif _k == "chi":
                            _b = tile - tile % 9
                            _best = 99
                            for _lo, _hi in ((tile - 2, tile - 1),
                                             (tile - 1, tile + 1),
                                             (tile + 1, tile + 2)):
                                if _lo < _b or _hi >= _b + 9:
                                    continue
                                if hands[s][_lo] and hands[s][_hi]:
                                    h = list(hands[s])
                                    h[_lo] -= 1
                                    h[_hi] -= 1
                                    _best = min(_best, shanten(h, _need_after))
                            if _best != 99:
                                dsh_by_kind[_k] = sh - _best
                for k in kinds:
                    pending.append({
                        "seat": s, "kind": k, "n_melds": n_melds[s],
                        "shanten": sh, "turn": turn[s], "dora": dcb,
                        "threat": "有" if threats else "无",
                        "tile_dora": "是" if tile in dora_targets else "否",
                        "menzen": "门清" if n_melds[s] == 0 else "已副露",
                        "eff": eff,
                        "lh": round(lh, 3),
                        "oh": round(oh, 3),
                        "nv": int(nv),
                        "dsh": dsh_by_kind.get(k, 0),
                    })
            hands[a][tile] -= 1
            seen[tile] += 1
        elif t in ("pon", "chi", "daiminkan"):
            a = int(ev["actor"])
            settle(a, t)
            for x in ev.get("consumed") or []:
                xi = to_id(x)
                if hands[a] is not None and hands[a][xi] > 0:
                    hands[a][xi] -= 1
                seen[xi] += 1          # 鸣出去的牌变明牌：自己手里少了，别人看得到
            n_melds[a] += 1
        elif t in ("ankan", "kakan"):
            a = int(ev["actor"])
            n_melds[a] += 1
            #: 暗杠的 `consumed` 是**全部 4 张**（`kakan` 是原有的 3 张，
            #: 第 4 张在 `pai`）。早先这里只处理 `kakan`，暗杠那 4 张一直留在
            #: `hands` 里，杠完之后该家手牌多 4 张，`shanten`/进张全部偏乐观。
            for x in ev.get("consumed") or []:
                xi = to_id(x)
                if hands[a] is not None and hands[a][xi] > 0:
                    hands[a][xi] -= 1
                if t == "kakan":
                    seen[xi] += 1     # 加杠要亮出原有的三张
                else:
                    concealed[a][xi] += 1
            if t == "kakan":
                if hands[a] is not None:
                    hands[a][to_id(ev["pai"])] -= 1
                seen[to_id(ev["pai"])] += 1

    flush()
    return agg


def _pct(n: int, d: int) -> str:
    return f"{n / d:.1%}" if d else "—"


def report(agg: dict) -> None:
    tot, tk = agg["total"], agg["taken"]
    print(f"\n## 总览\n")
    print(f"牌谱 {agg['files']:,} 份 / {agg['n_kyoku']:,} 局，"
          f"转换警告 {agg['warn']} 份，崩溃 {len(agg['fatal'])} 份")
    print(f"\n**候选 {tot:,} 个，鸣了 {tk:,}（{_pct(tk, tot)}）**\n")
    print("按鸣法：")
    for k in ("chi", "pon", "daiminkan"):
        c, t = agg["kind"].get(k, 0), agg["take_kind"].get(k, 0)
        if c:
            print(f"  {k:10s} 候选 {c:>8,}  鸣 {t:>7,}  **{_pct(t, c)}**")

    def table(title: str, field: str, order=None, note: str = "") -> None:
        print(f"\n### {title}\n")
        vals = order or sorted(agg[field].keys(),
                               key=lambda x: (len(x), x))
        print("| 分组 | 候选 | 鸣 | 鸣率 |")
        print("|---|---|---|---|")
        for v in vals:
            c = agg[field].get(v, 0)
            t = agg["take_" + field].get(v, 0)
            if not c:
                continue
            print(f"| {v} | {c:,} | {t:,} | **{_pct(t, c)}** |")
        if note:
            print(f"\n{note}")

    table("按已有副露数（→ `route_cost_by_count`）", "n_melds",
          ["0", "1", "2", "3"],
          "主表的形状：人类在这几档的鸣率比，就是那五格的比。")
    table("按鸣前向听（→ `route_cost_progress`）", "shanten",
          ["0", "1", "2", "3", "4", "5+"],
          "**注意这是条件分布**：听牌才可鸣的机会本来就少，所以 low 档样本少。")
    table("按巡目（→ `route_decay_per_turn`）", "turn",
          [turn_bucket(1), turn_bucket(5), turn_bucket(7),
           turn_bucket(9), turn_bucket(11), turn_bucket(13)],
          "鸣率随巡目的变化反过来读，就是衰减系数。")
    table("按宝牌数（→ `route_cost_dora_relief`）", "dora",
          ["0", "1", "2", "3+"])
    table("按威胁（→ `defend_penalty`）", "threat", ["无", "有"])
    table("按被鸣的牌是不是宝牌（→ `points_delta`）", "tile_dora", ["否", "是"])
    table("按门清/已副露（→ 假设检验，不再定系数）", "menzen", ["门清", "已副露"])

    print("\n### 交叉：已有副露数 × 鸣前向听\n")
    print("| n_melds \\ shanten | 0 | 1 | 2 | 3 | 4 | 5+ |")
    print("|---|---|---|---|---|---|---|")
    for nm in range(4):
        cells = []
        for sh in (0, 1, 2, 3, 4, 5):
            c = agg["grid"].get((nm, sh), 0)
            t = agg["grid_take"].get((nm, sh), 0)
            cells.append(f"{_pct(t, c)}" if c else "—")
        print(f"| **{nm}** | " + " | ".join(cells) + " |")

    if agg["fatal"]:
        print("\n### 崩溃样本")
        for f in agg["fatal"][:5]:
            print("  !", f)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--json", default=None, help="把聚合结果存成 json")
    ap.add_argument("--dump", default=None,
                    help="把候选明细存成 jsonl（拟合参数用，慢且大）")
    args = ap.parse_args()

    allf = sorted(CORPUS.glob("*.mjlog"))
    if not allf:
        raise SystemExit(f"{CORPUS} 里没有 .mjlog")
    files = allf
    if args.n and args.n < len(allf):
        step = len(allf) / args.n
        files = [allf[int(i * step)] for i in range(args.n)]
    print(f"{len(files):,} 份（总 {len(allf):,}），{args.workers} 进程……")

    t0 = time.time()
    agg = new_agg()
    with cf.ProcessPoolExecutor(max_workers=args.workers) as ex:
        fn = partial(scan_file, dump=bool(args.dump))
        for i, part in enumerate(ex.map(fn, files, chunksize=8), 1):
            _add(agg, part)
            if i % 200 == 0:
                print(f"  {i:,}/{len(files):,}  {time.time() - t0:.0f}s")
    print(f"\n跑完 {time.time() - t0:.1f}s")
    report(agg)

    if args.dump:
        rows = agg["rows"]
        print(f"\n候选明细 {len(rows):,} 条 -> {args.dump}")
        with open(args.dump, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    if args.json:
        out = {}
        for k, v in agg.items():
            if isinstance(v, Counter):
                out[k] = {"|".join(map(str, kk)) if isinstance(kk, tuple) else str(kk): vv
                          for kk, vv in v.items()}
            elif isinstance(v, list):
                out[k] = v
            else:
                out[k] = v
        Path(args.json).write_text(
            json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n聚合结果 -> {args.json}")


if __name__ == "__main__":
    main()
