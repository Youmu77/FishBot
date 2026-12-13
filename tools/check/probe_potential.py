"""「拒听期权」的值：同一批「可立直点」上，人类**立直 / 不立直**两条路的结局。

这是 `riichi._potential_value`（恒返回 0）的标定探针。两个问题：

    1. 在「可立直」的那一刻选择不立、继续摸，和牌打点比当下高多少？
    2. **同一批点上，选了立直的那批结局如何？** —— 用来对照「点数变化」，
       否则没法判断「拒听」到底是赚是亏。

## 口径

样本 = 人类牌谱里每一局、每个座位的**首次**可立直点（门清 + 未立直 + 点数
≥1000 + 牌山 ≥4 + 打完听牌），**不分人类立没立**，按 `reach_now` 分两组。

- `current` = 当下和牌的打点（`_points_at(han, fu, 亲/子)`）。
- `delta` = 该局这个座位的**净点数变化**，用「下一局 `start_kyoku.scores` −
  本局 `start_kyoku.scores`」算——含立直棒、供托、本场，比拆 `hora.deltas`
  干净（`deltas` 四家和不为 0，缺立直棒那一项）。
- `won` / `final` = 这一局是否自己和的、和牌打点（`hora.deltas` 反推：荣和
  `−deltas[target]`，自摸 = 其他三家负数之和，含 3×本场误差）。
- 每份牌谱最后一局没有「下一局」可比，**丢掉**。

## 用法

    python tools/check/probe_potential.py --n 300
    python tools/check/probe_potential.py --n 0        # 全量
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

from fit_riichi_kan import CORPUS, _liichi_point        # noqa: E402
from probe_riichi import _RANK, _shape                 # noqa: E402
from mjbot.shape import shanten, winning_tiles         # noqa: E402
from mjbot.riichi import _points_at                    # noqa: E402
from mjbot.state import GameState                      # noqa: E402
from mjbot.tiles import to_id                           # noqa: E402
from mjlog2mjai import parse                           # noqa: E402


def _hora_points(ev: dict) -> int:
    """`hora` 事件反推和牌打点（单位：点）。"""
    a, t, d = ev["actor"], ev["target"], ev["deltas"]
    if t == a:                                   # 自摸：三家付款之和
        return -sum(d[i] for i in range(4) if i != a) * 100
    return -d[t] * 100                           # 荣和：放铳者付的


def _stress_of(st, seat: int) -> tuple[int, float]:
    """此刻的「对手威胁分级」：`(立直家数, 场况危险度)`。

    危险度直接调 `mjbot.riichi._stress`——**单一实现**。那套定义来自 `meld`
    0.9.67（单家威胁 = 他此刻听牌的概率 × 副露宝牌加成、立直固定 0.85；概率并集
    `1 − Π(1 − w)`），立直判据接线用的也是同一个函数，所以探针量出来的分组
    和线上判据看到的是同一个数。

    `st.me` 在 `scan_file` 里已设成本座位，`_stress` 靠它排除自己。
    """
    from mjbot.riichi import _stress

    n_riichi = sum(1 for o in range(4) if o != seat and st.riichi[o])
    return n_riichi, _stress(st)


def scan_file(path: Path) -> list[tuple]:
    """一份牌谱 → [(han, fu, turn, current, reach, delta, won, final), ...]。"""
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                            # noqa: BLE001
        return []

    out: list[tuple] = []
    for seat in range(4):
        st = GameState()
        st.me = seat
        reach_now = False
        offered = False
        point: tuple | None = None               # (han, fu, turn, current, reach)
        won = False
        final: int | None = None
        prev_scores: list[int] | None = None
        #: 该点之后本局内该座位**又立直了**——那说明当时只是「晚点立」，不是拒听。
        later_reach = False
        #: 晚点立那一次宣言时的暗听番数 / 符 / 巡目。和首次点的 `han` 比，
        #: 差值 > 0 就说明它是「等改良之后才立」。
        later_han: int | None = None
        later_fu: int | None = None
        #: 首次点的听牌形 / 晚点立时的听牌形（`probe_riichi._shape` 的六类）。
        #: 形变宽（双碰 → 两面）不改番数但和率更高，也是「等改良」。
        shape0: str | None = None
        shape1: str | None = None
        #: 该点之后该座位**第一张后续出牌**打完之后还听不听牌。
        #: `True` = 保持听牌（默听）；`False` = 拆听等改良。
        next_kept: bool | None = None

        def settle(next_scores: list[int] | None) -> None:
            nonlocal point, won, final, prev_scores, later_reach, next_kept
            nonlocal later_han, later_fu, shape1
            if point is not None and next_scores is not None:
                han, fu, turn, current, reach, sh, n_r, stress = point
                delta = next_scores[seat] - prev_scores[seat]
                out.append((han, fu, turn, current, reach, delta, won, final,
                            later_reach, next_kept, later_han, later_fu,
                            sh, shape1, n_r, stress))
            point = None
            won = False
            final = None
            prev_scores = None
            later_reach = False
            next_kept = None
            later_han = None
            later_fu = None
            shape1 = None

        for ev in events:
            t = ev.get("type")

            if t == "start_kyoku":
                #: 上一局结算：这一局开始时分数 − 上一局开始时分数
                if prev_scores is not None:
                    settle(list(ev["scores"]))
                prev_scores = list(ev["scores"])
                reach_now = False
                offered = False

            elif t == "reach" and ev.get("actor") == seat:
                reach_now = True
                if point is not None:
                    later_reach = True

            elif t == "hora":
                if ev.get("actor") == seat:
                    won = True
                    final = _hora_points(ev)

            elif t == "dahai" and ev.get("actor") == seat:
                tile = to_id(ev["pai"])
                if later_reach and later_han is None:
                    #: 立直宣言那一巡：算它当时的暗听番数和听牌形
                    got = _liichi_point(st, seat, tile)
                    if got is not None:
                        later_han = int(got[0][6])
                        later_fu = int(got[0][7])
                        c13 = st.my_counts()
                        c13[tile] -= 1
                        w = winning_tiles(c13, st.need)
                        shape1 = _shape(c13, st.need, w) if w else "其他"
                if point is None and not offered and not st.riichi[seat]:
                    got = _liichi_point(st, seat, tile)
                    if got is not None:
                        feat, _cur = got
                        han, fu, turn = int(feat[6]), int(feat[7]), int(feat[8])
                        current = _points_at(han, fu, is_oya=(st.oya == seat))
                        #: 首次点的听牌形（判「晚点立是不是等形改良」用）
                        c13 = st.my_counts()
                        c13[tile] -= 1
                        w = winning_tiles(c13, st.need)
                        sh = _shape(c13, st.need, w) if w else "其他"
                        point = (han, fu, turn, current, reach_now, sh,
                                 *_stress_of(st, seat))
                        offered = True
                elif point is not None and next_kept is None:
                    #: 该点之后**第一张**后续出牌打完，还听不听牌
                    counts = st.my_counts()
                    if counts[tile] > 0:
                        counts[tile] -= 1
                        next_kept = shanten(counts, st.need) == 0
                reach_now = False

            try:
                st.apply(ev)
            except Exception:                    # noqa: BLE001
                break

    return out


def _turn_bucket(t: int) -> str:
    """巡目分桶（2026-12-11 用户定，7 档）。`turn` 是自家摸牌次数，0 巡并进 1~3。"""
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


def _stress_bucket(s: float) -> str:
    """场况危险度分档。刻度见 `meld._RIICHI_THREAT`：单家立直 = 0.850。"""
    if s < 0.2:
        return "<0.2"
    if s < 0.5:
        return "0.2~0.5"
    if s < 0.8:
        return "0.5~0.8"
    return "≥0.8"


def _pts_bucket(p: float) -> str:
    if p < 3000:
        return "<3000"
    if p < 5000:
        return "3~5k"
    if p < 8000:
        return "5~8k"
    return "8000+"


def _row(seg: list[tuple]) -> tuple:
    n = len(seg)
    wins = [r for r in seg if r[6]]
    rate = len(wins) / n * 100 if n else float("nan")
    delta = sum(r[5] for r in seg) / n if n else float("nan")
    gap = (sum(r[7] - r[3] for r in wins) / len(wins)) if wins else float("nan")
    return n, rate, delta, gap


def _han_bucket(han: int) -> str:
    return "6+" if han >= 6 else str(han)


HANS = ("0", "1", "2", "3", "4", "5", "6+")
TURNS = ("1~3", "4~6", "7~8", "9~10", "11~12", "13~14", "15+")


def report(rows: list[tuple]) -> None:
    if not rows:
        print("没有样本")
        return
    print(f"\n样本 {len(rows):,} 个「首次可立直」的点（分立直 / 不立直两组）")
    head = (f"  {'选择':<6} {'n':>6} {'和牌率':>6} {'局收支':>8}")
    print(head)
    print("  " + "-" * (len(head) - 2))

    def block(title: str, seg: list[tuple]) -> None:
        if not seg:
            return
        print(f"\n【{title}】")
        for label, sub in (("立直", [r for r in seg if r[4]]),
                           ("不立", [r for r in seg if not r[4] and not r[8]])):
            n, rate, delta, _gap = _row(sub)
            if n:
                print(f"  {label:<6} {n:>6} {rate:>5.1f}% {delta:>+8.0f}")

    block("全体", rows)

    #: 晚点立组：宣言时的暗听番数 − 首次可立直点的番数。
    #: Δ番 > 0 = 它是在等改良（番数涨了）之后才立的，不是单纯晚一点。
    print("\n\n【晚点立组：宣言时番数 - 首次点番数】")
    print(f"  {'首次番数':<8} {'n':>7} {'平均d番':>8} {'变好%':>7} {'不变%':>7} {'变差%':>7}")
    for hb in HANS:
        seg = [r for r in rows
               if _han_bucket(r[0]) == hb and r[8] and r[10] is not None]
        n = len(seg)
        if not n:
            continue
        diffs = [r[10] - r[0] for r in seg]
        better = sum(1 for d in diffs if d > 0)
        same = sum(1 for d in diffs if d == 0)
        worse = sum(1 for d in diffs if d < 0)
        print(f"  {hb:<8} {n:>7} {sum(diffs) / n:>+8.2f}"
              f" {better / n * 100:>6.0f}% {same / n * 100:>6.0f}%"
              f" {worse / n * 100:>6.0f}%")

    #: 晚点立组的改良构成：**番数涨或形变宽都算改良**（双碰 → 两面不改番数但
    #: 和率更高）。形按 `两面 > 嵌张 > 边张 > 双碰 > 单骑 > 其他` 排，名次变小 =
    #: 变宽。「其中番数涨」「其中形变宽」是子集、会重叠，两者之和可以大于改良%。
    print("\n\n【晚点立组：改良构成（番数涨或形变宽都算）】")
    print(f"  {'首次番数':<8} {'n':>7} {'改良%':>7} {'其中番数涨%':>10}"
          f" {'其中形变宽%':>10} {'不变%':>7} {'变差%':>7}")
    for hb in HANS:
        seg = [r for r in rows
               if _han_bucket(r[0]) == hb and r[8]
               and r[10] is not None and r[12] is not None and r[13] is not None]
        n = len(seg)
        if not n:
            continue
        up = sum(1 for r in seg if r[10] > r[0])
        wider = sum(1 for r in seg if _RANK[r[13]] < _RANK[r[12]])
        same = sum(1 for r in seg
                   if r[10] == r[0] and _RANK[r[13]] == _RANK[r[12]])
        improved = sum(1 for r in seg
                       if r[10] > r[0] or _RANK[r[13]] < _RANK[r[12]])
        worse = n - improved - same
        print(f"  {hb:<8} {n:>7} {improved / n * 100:>6.0f}%"
              f" {up / n * 100:>9.0f}% {wider / n * 100:>9.0f}%"
              f" {same / n * 100:>6.0f}% {worse / n * 100:>6.0f}%")

    #: 7×7 交叉表：建 `_potential_value` 的表就用它。`差 = 立直 − 不立`，
    #: 接入时取反（`right` 加负值 = 更该立直）。
    #:
    #: **`不立` 已排除「晚点立」**（该点之后本局内又立了的那批）——那不是拒听，
    #: 只是晚一点立，混进来会把差缩小。所以这里的不立 = 默听 + 拆听。
    #: **对手威胁分级——立直判据缺的就是这一维。** 判据现在只看「我立不立」，
    #: 右侧 `(1−p) × bar_cost` 里没有「别人已经听牌」这个信息。这里按 `meld` 那套
    #: 0.9.67 的场况危险度（概率并集，单家立直 0.85）扫人类语料，看别人立直时
    #: 人类还追不追立、追了局收支如何。
    print("\n\n【对手威胁分级 · 首次可立直点】")
    print("  `差` = 立直 − 不立（不立只含默听 + 拆听）；`立直率` 分母含晚点立")

    def _threat_block(title: str, keyfn, buckets: tuple) -> None:
        print(f"\n  ── {title} ──")
        print(f"  {'档':<10} {'立n':>6} {'立直率':>7} {'立收支':>9}"
              f" {'不n':>6} {'不收支':>9} {'差':>9}")
        for b in buckets:
            seg = [r for r in rows if keyfn(r) == b]
            a = [r for r in seg if r[4]]
            c = [r for r in seg if not r[4] and not r[8]]
            rate = len(a) / len(seg) * 100 if seg else 0.0
            if not a or not c:
                print(f"  {b:<10} {len(a):>6} {rate:>6.0f}% {'·':>9}"
                      f" {len(c):>6} {'·':>9} {'·':>9}")
                continue
            da = sum(r[5] for r in a) / len(a)
            dc = sum(r[5] for r in c) / len(c)
            print(f"  {b:<10} {len(a):>6} {rate:>6.0f}% {da:>+9.0f}"
                  f" {len(c):>6} {dc:>+9.0f} {da - dc:>+9.0f}")

    _threat_block("对手立直家数", lambda r: min(r[14], 2), (0, 1, 2))
    _threat_block("场况危险度", lambda r: _stress_bucket(r[15]),
                  ("<0.2", "0.2~0.5", "0.5~0.8", "≥0.8"))

    print("\n\n【交叉表 · 番数 × 巡目】")
    print("  每格：立直 n / 局收支，不立 n / 局收支，差 = 立直 - 不立")
    print("  **不立只含「默听 + 拆听」，已剔掉「晚点立」**")
    print("  `人类立直%` = 该格立直点数 / 该格总点数（分母含晚点立）")
    for hb in HANS:
        print(f"\n  ── {hb} 番 ──")
        print(f"  {'巡目':<7} {'立n':>7} {'立收支':>9} {'不n':>7} {'不收支':>9}"
              f" {'差':>9} {'人类立直%':>9}")
        for tb in TURNS:
            seg = [r for r in rows
                   if _han_bucket(r[0]) == hb and _turn_bucket(r[2]) == tb]
            a = [r for r in seg if r[4]]
            b = [r for r in seg if not r[4] and not r[8]]
            rate = len(a) / len(seg) * 100 if seg else 0.0
            if not a or not b:
                print(f"  {tb:<7} {len(a):>7} {'·':>9} {len(b):>7} {'·':>9}"
                      f" {'·':>9} {rate:>8.0f}%")
                continue
            da = sum(r[5] for r in a) / len(a)
            db = sum(r[5] for r in b) / len(b)
            print(f"  {tb:<7} {len(a):>7} {da:>+9.0f}"
                  f" {len(b):>7} {db:>+9.0f} {da - db:>+9.0f} {rate:>8.0f}%")

    #: 同一批点的总体立直率——和 bot 的立直率对照（bot 全开层约 24~28%）。
    #: 注意 bot 的决策点分布和人类不同，这个数只用来判断「立直率涨得离不离谱」。
    _all_p = len(rows)
    _all_r = sum(1 for r in rows if r[4])
    print(f"\n  ── 总计 ──")
    print(f"  全部 {_all_p:,} 个点，人类立直 {_all_r:,}"
          f"（{_all_r / _all_p * 100:.1f}%）；晚点立 "
          f"{sum(1 for r in rows if r[8]):,}（{sum(1 for r in rows if r[8]) / _all_p * 100:.1f}%）")

    #: 不立组的三种去向。`拆听` = 那之后第一张牌打完就不听了（拒听等改良）；
    #: `默听` = 还听着但不立（保和率）；`晚点立` = 后来又立了（只是晚了一点）。
    print("\n\n【不立组的去向 · 番数 × 巡目】")
    print("  每格：拆听% / 默听% / 晚点立% / 其他%（点之后没再出过牌）")
    for hb in HANS:
        print(f"\n  ── {hb} 番 ──")
        print(f"  {'巡目':<7} {'拆听':>6} {'默听':>6} {'晚点立':>7} {'其他':>6} {'n':>6}")
        for tb in TURNS:
            seg = [r for r in rows
                   if _han_bucket(r[0]) == hb and _turn_bucket(r[2]) == tb
                   and not r[4]]
            n = len(seg)
            if not n:
                print(f"  {tb:<7} {'-':>6} {'-':>6} {'-':>7} {'-':>6} {0:>6}")
                continue
            broke = sum(1 for r in seg if not r[8] and r[9] is False)
            kept = sum(1 for r in seg if not r[8] and r[9] is True)
            late = sum(1 for r in seg if r[8])
            other = n - broke - kept - late
            print(f"  {tb:<7} {broke / n * 100:>5.0f}% {kept / n * 100:>5.0f}%"
                  f" {late / n * 100:>6.0f}% {other / n * 100:>5.0f}% {n:>6}")

    print("\n\n【单维 · 按番数】")
    for hb in HANS:
        block(f"{hb} 番", [r for r in rows if _han_bucket(r[0]) == hb])

    print("\n\n【单维 · 按巡目】")
    for tb in TURNS:
        block(f"巡目 {tb}", [r for r in rows if _turn_bucket(r[2]) == tb])

    print("\n\n【单维 · 按当前打点】")
    for b in ("<3000", "3~5k", "5~8k", "8000+"):
        block(f"当前打点 {b}", [r for r in rows if _pts_bucket(r[3]) == b])


def main() -> int:
    n = 300
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == "--n" and i + 1 < len(args):
            n = int(args[i + 1])

    files = sorted(CORPUS.glob("*.mjlog"))
    if not files:
        files = sorted(CORPUS.glob("**/*.mjlog"))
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
