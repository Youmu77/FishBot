"""按和牌番数分桶（含宝牌、赤宝牌、里宝，不区分是否立直）。

    python tools/check/probe_han.py 牌谱/v2_90000 牌谱/v2_90050 ...

## 为什么番数要自己算

riichienv 写出来的 `hora` 事件没有 `yaku`、没有 `han`——天凤 mjlog 里那个
`yaku` 属性在转 mjai 的时候就被丢了。所以只能拿事件流把座位 0 的手牌重放
出来，再调 `mjbot.yaku.score_hand`。

## 番数由三截组成

    han = 役番 + 宝牌张数 + 里宝张数

`score_hand` 里就是 `han = real + dora + ura`，两个参数分开传：

- `dora` = **表宝牌张数 + 赤宝牌张数**。一张赤五如果恰好也是宝牌，它同时贡献
  这两样，所以要分开数再相加。
- `ura` = 里宝张数，**只有立直才有**（`hora.ura_markers` 里翻出来的指示牌）。
  赤五不算里宝。
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot.tiles import RED_NAMES, dora_from, to_id          # noqa: E402
from mjbot.yaku import score_hand                             # noqa: E402

WIND_ID = {"E": 27, "S": 28, "W": 29, "N": 30}

#: 番数分桶。1~7 各自一档，之后合并——再往上样本太薄，单独列没意义。
BUCKETS = [(1, 1), (2, 2), (3, 3), (4, 4), (5, 5), (6, 6), (7, 7), (8, 10), (11, 99)]


def bucket_of(han: int) -> str:
    for lo, hi in BUCKETS:
        if lo <= han <= hi:
            return str(lo) if lo == hi else f"{lo}-{hi if hi < 99 else '+'}"
    return "0"


def analyze(path: Path, seat: int = 0) -> list[dict]:
    """这份牌谱里 `seat` 每一次和牌的番数与点数。"""
    out: list[dict] = []
    hand = [0] * 34
    hand_red = [0] * 34
    melds: list[dict] = []
    riichi = False
    dora_inds: list[str] = []
    oya = 0
    bakaze = 27
    honba = kyotaku = 0
    last_dahai: tuple[int, str] | None = None
    last_tsumo: str | None = None

    for line in open(path, encoding="utf-8"):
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
            hand = [0] * 34
            hand_red = [0] * 34
            melds = []
            riichi = False
            dora_inds = [e["dora_marker"]]
            last_dahai = last_tsumo = None
            for name in e["tehais"][seat]:
                tid = to_id(name)
                hand[tid] += 1
                if name in RED_NAMES:
                    hand_red[tid] += 1
            continue

        if t == "dora":
            dora_inds.append(e["dora_marker"])
            continue

        if t == "tsumo":
            if int(e["actor"]) == seat:
                name = e["pai"]
                tid = to_id(name)
                hand[tid] += 1
                if name in RED_NAMES:
                    hand_red[tid] += 1
                last_tsumo = name
            continue

        if t == "dahai":
            a = int(e["actor"])
            name = e["pai"]
            if a == seat:
                tid = to_id(name)
                hand[tid] -= 1
                if name in RED_NAMES:
                    hand_red[tid] -= 1
                last_tsumo = None
            last_dahai = (a, name)
            continue

        if t in ("chi", "pon", "daiminkan"):
            a = int(e["actor"])
            if a == seat:
                consumed = list(e.get("consumed", []))
                tiles, red = [], 0
                for nm in [e["pai"]] + consumed:
                    tid = to_id(nm)
                    tiles.append(tid)
                    if nm in RED_NAMES:
                        red += 1
                for nm in consumed:
                    tid = to_id(nm)
                    hand[tid] -= 1
                    if nm in RED_NAMES:
                        hand_red[tid] -= 1
                melds.append({"tiles": tiles, "open": True, "red": red})
                last_tsumo = None
            last_dahai = None
            continue

        if t == "ankan":
            if int(e["actor"]) == seat:
                consumed = list(e.get("consumed", []))
                tiles, red = [], 0
                for nm in consumed:
                    tid = to_id(nm)
                    tiles.append(tid)
                    if nm in RED_NAMES:
                        red += 1
                    hand[tid] -= 1
                    if nm in RED_NAMES:
                        hand_red[tid] -= 1
                melds.append({"tiles": tiles, "open": False, "red": red})
                last_tsumo = None
            continue

        if t == "kakan":
            if int(e["actor"]) == seat:
                nm = e["pai"]
                tid = to_id(nm)
                hand[tid] -= 1
                if nm in RED_NAMES:
                    hand_red[tid] -= 1
                for m in melds:
                    if len(m["tiles"]) == 3 and m["tiles"][0] == tid:
                        m["tiles"] = [tid] * 4
                        if nm in RED_NAMES:
                            m["red"] += 1
                        break
                last_tsumo = None
            continue

        if t == "reach_accepted":
            if int(e["actor"]) == seat:
                riichi = True
            kyotaku += 1
            continue

        if t == "hora":
            a = int(e["actor"])
            if a != seat:
                last_dahai = None
                continue
            tgt = int(e.get("target", a))
            is_tsumo = bool(e.get("tsumo", a == tgt))
            win_name = last_tsumo if is_tsumo else (last_dahai[1] if last_dahai else None)
            last_dahai = last_tsumo = None
            if win_name is None:
                continue
            win_tid = to_id(win_name)

            cnt = list(hand)
            if is_tsumo:
                cnt[win_tid] -= 1
            if any(x < 0 for x in cnt):
                continue

            dora_tiles = {dora_from(to_id(x)) for x in dora_inds}
            ura_tiles = {dora_from(to_id(x)) for x in e.get("ura_markers", []) or []}
            all_ids = ([tid for tid, n in enumerate(cnt) for _ in range(n)]
                       + [win_tid]
                       + [tid for m in melds for tid in m["tiles"]])
            n_dora = sum(1 for tid in all_ids if tid in dora_tiles)
            # 自摸时那张和牌已经在 hand_red 里了，荣和时不在，补一下
            n_red = sum(hand_red) + sum(m["red"] for m in melds)
            if not is_tsumo and win_name in RED_NAMES:
                n_red += 1
            n_ura = sum(1 for tid in all_ids if tid in ura_tiles) if riichi else 0

            try:
                r = score_hand(
                    cnt, [{"tiles": m["tiles"], "open": m["open"]} for m in melds],
                    win_tid, is_tsumo=is_tsumo, is_riichi=riichi,
                    seat_wind=27 + (seat - oya) % 4, round_wind=bakaze,
                    is_oya=((seat - oya) % 4 == 0),
                    dora=n_dora + n_red, ura=n_ura)
                han = r["han"]
                fu = r["fu"]
                names = tuple(n for n, _ in r["yaku"])
            except Exception:                            # noqa: BLE001
                han = -1
                fu = 0
                names = ()

            deltas = e.get("deltas") or [0, 0, 0, 0]
            pts = deltas[seat] - 300 * honba - 1000 * kyotaku
            out.append({"han": han, "pts": pts, "riichi": riichi, "tsumo": is_tsumo,
                        "dora": n_dora + n_red, "ura": n_ura, "yaku": names,
                        "fu": fu})
            continue

    return out


def report(dirs: list[Path], seat: int = 0) -> None:
    rows: list[dict] = []
    n_files = 0
    for d in dirs:
        files = sorted(d.glob("*.jsonl"))
        n_files += len(files)
        for f in files:
            rows.extend(analyze(f, seat))

    ok = [r for r in rows if r["han"] >= 0]
    bad = len(rows) - len(ok)
    if not ok:
        print("一次都没算出来")
        return
    n = len(ok)
    print(f"{n_files} 份牌谱，座位 {seat} 和牌 {n} 次" + (f"（{bad} 次算役失败）" if bad else ""))

    cnt = Counter(bucket_of(r["han"]) for r in ok)
    print("\n番数分布（含宝牌、赤、里宝）")
    print("| 番数 | 次数 | 占比 | 直方 |")
    print("|---|---|---|---|")
    order = [b[0] for b in BUCKETS]
    for lo, hi in BUCKETS:
        key = bucket_of(lo)
        c = cnt.get(key, 0)
        label = str(lo) if lo == hi else f"{lo}-{hi if hi < 99 else '+'}"
        bar = "#" * round(c / n * 40)
        print(f"| {label} | {c} | {c / n * 100:.1f}% | {bar} |")

    # ── 调整版：含「平和+自摸」或「七对子」且番数 ≤4 的，减一番再入桶 ──
    def adjusted(r: dict) -> int:
        names = r["yaku"]
        hit = ("七对子" in names) or ("平和" in names and "门清自摸" in names)
        if hit and r["han"] <= 4:
            return r["han"] - 1
        return r["han"]

    cnt2 = Counter(bucket_of(adjusted(r)) for r in ok)
    n_adj = sum(1 for r in ok if adjusted(r) != r["han"])
    print(f"\n番数分布（**平和+自摸 或 七对子，且 ≤4 番的减一番**；"
          f"命中 {n_adj} 次 = {n_adj / n * 100:.1f}%）")
    print("| 番数 | 次数 | 占比 | 直方 |")
    print("|---|---|---|---|")
    for lo, hi in BUCKETS:
        key = bucket_of(lo)
        c = cnt2.get(key, 0)
        label = str(lo) if lo == hi else f"{lo}-{hi if hi < 99 else '+'}"
        bar = "#" * round(c / n * 40)
        print(f"| {label} | {c} | {c / n * 100:.1f}% | {bar} |")

    # ── 准满贯：**按基本点判，不看亲家加成** ──
    # 基本点 = 符 × 2^(番+2)，准满贯的门是 1,920（子家 30 符 4 番、60 符 3 番都是
    # 这个数）。亲家 3 番 40 符基本点只有 1,280，虽然收 7,700 点，但那是亲家加成
    # 来的，牌型本身不够——衡量做牌能力时不算它。
    def is_qm(r: dict) -> bool:
        if r["han"] <= 0:
            return False
        return r["han"] >= 5 or r["fu"] * (2 ** r["han"]) >= 480

    keep = [r for r in ok if r["fu"] not in (20, 25)]
    all_hi = sum(1 for r in ok if is_qm(r))
    keep_hi = sum(1 for r in keep if is_qm(r))
    print("\n准满贯（基本点 ≥1,920；子 30符4番 / 60符3番，亲 40符3番不算）：")
    print(f"  全部 {len(ok)} 次：{all_hi} 次 = **{all_hi / len(ok) * 100:.1f}%**")
    print(f"  去掉 20/25 符后 {len(keep)} 次（剔除 {len(ok) - len(keep)} 次）："
          f"{keep_hi} 次 = **{keep_hi / len(keep) * 100:.1f}%**")

    hs = sorted(r["han"] for r in ok)
    mean = sum(hs) / n
    med = hs[n // 2]
    print(f"\n均值 {mean:.2f} 番，中位数 {med} 番，"
          f"3 番以上 {sum(1 for h in hs if h >= 3) / n * 100:.1f}%，"
          f"满贯(5 番)以上 {sum(1 for h in hs if h >= 5) / n * 100:.1f}%")

    # 拆开看三截各贡献了多少
    print(f"\n宝牌平均 {sum(r['dora'] for r in ok) / n:.2f} 张，"
          f"里宝平均 {sum(r['ura'] for r in ok) / n:.2f} 张"
          f"（立直和牌占 {sum(1 for r in ok if r['riichi']) / n * 100:.1f}%）")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 1
    dirs = [Path(a) if Path(a).is_absolute() else ROOT / a for a in argv[1:]]
    report(dirs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
