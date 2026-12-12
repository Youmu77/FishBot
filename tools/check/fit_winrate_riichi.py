"""立直后和率标定：按「巡目 × 加权枚数」实测，对照 `winrate.prob`。

    python tools/check/fit_winrate_riichi.py --n 0      # 全量 16,713 份

## 为什么要有这个

`winrate.WIN_TABLE` 的听牌行是 4 档（`≤5 / 6~9 / 10~13 / 14+`），标签是
「这个座位**这一局最终**和了没有」——样本里立直、默听、副露、弃和全混在一起。
立直判据把它当「立直后和率」用，但两边没对齐：

| 巡目 | 人类立直后实际和率 | `prob` 表 | 差 |
|---|---|---|---|
| 1~3 | 70.4% | 68.4%（≤5 那格） | 低估 2 |
| 4~6 | 61.5% | 68.4%（**同一格**） | 高估 7 |
| 7~8 | 53.1% | 52.2% | 准 |
| 9~10 | 46.9% | 52.2%（**同一格**） | 高估 5 |

根因是**分桶太粗**：实测和率每 2 巡掉约 8 个点，而表只有 4 档，1~3 巡和
4~6 巡共用一格、7~8 巡和 9~10 巡共用一格。

## 口径（用户 2026-12-11 定）

**和率只看巡目和听牌加权枚数。番数不进。** 番数是打点维度，不影响「还能不能
和」——把番数塞进和率模型会把两件事混成一个数，和 `winrate.py` 里警告过的
「别把 safety 硬塞进来」是同一类错。

样本 = 每个座位每局**首次可立直点、且当场就立直**的那个点，标签是「该局最终
自己有没有和」。`eff` 是 `_liichi_point` 返回的加权枚数（立直判据喂给
`winrate.prob` 的就是它，听牌典型值 6）。
"""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from fit_riichi_kan import CORPUS, _liichi_point         # noqa: E402
from mjlog2mjai import parse                            # noqa: E402
from mjbot import winrate                               # noqa: E402
from mjbot.state import GameState                       # noqa: E402
from mjbot.tiles import to_id                           # noqa: E402

TURNS = ("1~3", "4~6", "7~8", "9~10", "11~12", "13~14", "15+")
#: 每档的代表巡目，喂给 `winrate.prob` 用（它按 `TURN_EDGES` 落格）。
_TURN_REP = {"1~3": 2, "4~6": 5, "7~8": 8, "9~10": 10,
             "11~12": 12, "13~14": 14, "15+": 16}
EFFS = ("<3", "3~5", "6~8", "9+")


def _turn_bucket(t: int) -> str:
    if t <= 3:
        return "1~3"
    if t <= 6:
        return "4~6"
    if t <= 8:
        return "7~8"
    if t <= 10:
        return "9~10"
    if t <= 12:
        return "11~12"
    if t <= 14:
        return "13~14"
    return "15+"


def _eff_bucket(e: float) -> str:
    """加权枚数分档。听牌典型 6（`winrate.TYPICAL_EFF[0]`）。"""
    if e < 3:
        return "<3"
    if e < 6:
        return "3~5"
    if e < 9:
        return "6~8"
    return "9+"


def scan_file(path: Path) -> list[tuple]:
    """一份牌谱 → [(turn, eff, won), ...]。"""
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                # noqa: BLE001
        return []

    out: list[tuple] = []
    for seat in range(4):
        st = GameState()
        st.me = seat
        reach_now = False
        offered = False
        point: tuple | None = None                   # (turn, eff)
        won = False

        for ev in events:
            t = ev.get("type")
            if t == "start_kyoku":
                #: 上一局结算：这一局开始时才知道上局那个点最后和没和。
                if point is not None:
                    out.append((point[0], point[1], won))
                point = None
                won = False
                reach_now = False
                offered = False
            elif t == "reach" and ev.get("actor") == seat:
                reach_now = True
            elif t == "hora" and ev.get("actor") == seat:
                won = True
            elif t == "dahai" and ev.get("actor") == seat:
                if (point is None and not offered and not st.riichi[seat]
                        and reach_now):
                    #: 只取「首次可立直点 + 当场立直」——这就是「立直后」的样本。
                    got = _liichi_point(st, seat, to_id(ev["pai"]))
                    if got is not None:
                        feat, eff = got
                        point = (int(feat[8]), float(eff))
                        offered = True
                reach_now = False
            try:
                st.apply(ev)
            except Exception:                        # noqa: BLE001
                break
        if point is not None:
            out.append((point[0], point[1], won))
    return out


def _pct(a: int, n: int) -> str:
    return f"{a / n * 100:>6.1f}%" if n else "     ·"


def report(rows: list[tuple]) -> None:
    if not rows:
        print("没有样本")
        return
    print(f"\n样本 {len(rows):,} 个「首次可立直且当场立直」的点")
    print(f"总体实测和率 {sum(1 for r in rows if r[2]) / len(rows) * 100:.1f}%")

    print("\n【按巡目 · 实测 vs `winrate.prob`】")
    print(f"  {'巡目':<7} {'n':>7} {'实测':>8} {'prob(带eff)':>12}"
          f" {'prob(表基准)':>13} {'差':>7} {'eff均值':>8}")
    for tb in TURNS:
        seg = [r for r in rows if _turn_bucket(r[0]) == tb]
        n = len(seg)
        if not n:
            continue
        hit = sum(1 for r in seg if r[2])
        em = sum(r[1] for r in seg) / n
        rep = _TURN_REP[tb]
        pv = winrate.prob(0, em, rep) * 100
        pb = winrate.prob(0, 0.0, rep) * 100
        actual = hit / n * 100
        print(f"  {tb:<7} {n:>7} {actual:>7.1f}% {pv:>11.1f}% {pb:>12.1f}%"
              f" {actual - pv:>+6.1f} {em:>8.2f}")

    print("\n【巡目 × 加权枚数 · 实测和率】（格子里是「n / 实测%」）")
    head = "  " + f"{'巡目':<7}" + "".join(f"{e:>12}" for e in EFFS)
    print(head)
    for tb in TURNS:
        line = f"  {tb:<7}"
        for eb in EFFS:
            seg = [r for r in rows
                   if _turn_bucket(r[0]) == tb and _eff_bucket(r[1]) == eb]
            n = len(seg)
            if n < 30:
                line += f"{'·':>12}"
            else:
                hit = sum(1 for r in seg if r[2])
                line += f"{f'{n} / {hit / n * 100:.0f}%':>12}"
        print(line)

    print("\n【按加权枚数 · 实测 vs `winrate.prob(0, eff, 用中位巡目)`】")
    print(f"  {'枚数':<7} {'n':>7} {'实测':>8} {'prob':>8} {'差':>7} {'eff均值':>8}")
    for eb in EFFS:
        seg = [r for r in rows if _eff_bucket(r[1]) == eb]
        n = len(seg)
        if not n:
            continue
        hit = sum(1 for r in seg if r[2])
        em = sum(r[1] for r in seg) / n
        tm = sorted(r[0] for r in seg)[n // 2]
        pv = winrate.prob(0, em, tm) * 100
        print(f"  {eb:<7} {n:>7} {hit / n * 100:>7.1f}% {pv:>7.1f}%"
              f" {hit / n * 100 - pv:>+6.1f} {em:>8.2f}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    n = 0
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == "--n" and i + 1 < len(args):
            n = int(args[i + 1])

    files = sorted(CORPUS.glob("*.mjlog")) or sorted(CORPUS.glob("**/*.mjlog"))
    if n:
        files = files[:n]
    print(f"牌谱 {len(files)} 份")

    with ProcessPoolExecutor(max_workers=8) as ex:
        parts = list(ex.map(scan_file, files))
    rows = [r for part in parts for r in part]
    report(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
