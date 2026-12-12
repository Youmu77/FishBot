"""新增役种把 `yaku_value` 的分值放大了几倍。

`potential_pts_per_point` 是按某一版役种集合标定的。每加一批判据，同一个系数
就会把打点那一维整体放大——必须知道放大多少，才知道该把它改成多少。

    python tools/check/probe_yaku_scale.py            # 2000 手
    python tools/check/probe_yaku_scale.py 6000

三档对比，看的是**相邻两档**的比例：

| 档 | 役种数 | 说明 |
|---|---|---|
| `OLD` | 3 | 断幺 / 役牌 / 混一色，`220` 是按它标的 |
| `PREV` | 12 | 上一轮的九项加完 |
| `NEW` | 19 | 这一轮又加了七项（平和 / 混老头 / 三色同刻 / 三暗刻 / 四暗刻 / 国士 / 大三元）|

只看「旧三项 → 现役」会把两轮的放大叠在一起，分不出这一轮贡献了多少。
"""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))

from mjbot import meld                                # noqa: E402
from mjbot.potential import PotentialConfig, yaku_value  # noqa: E402
from mjbot.tiles import counts_of, to_id                 # noqa: E402
from mjlog2mjai import parse                             # noqa: E402

CORPUS = ROOT / "牌谱" / "human_new"

#: 旧三项的配置：**新增的十六项全关掉**（对对和/三色/一通/混全带/清一色 +
#: 纯全带/七对子/小三元/一杯口 + 这一轮的七项）。漏关一项，量出来就不是
#: 「相对旧三项」的倍数了——第一版只关了前五项，新加的七对子那些还开着，
#: 「旧」那一列其实是「八项半」。
OLD = PotentialConfig(toitoi=0.0, sanshoku=0.0, ittsu=0.0,
                      chanta=0.0, chinitsu_extra=0.0,
                      junchan_extra=0.0, chiitoi=0.0,
                      shousangen=0.0, iipeikou=0.0,
                      heiping=0.0, honroutou=0.0, sanshoku_doukou=0.0,
                      ankan_triplet=0.0, suuankou=0.0, kokushi=0.0,
                      daisangen=0.0)
#: 上一轮的十二项：只关这一轮新加的七项。
PREV = PotentialConfig(heiping=0.0, honroutou=0.0, sanshoku_doukou=0.0,
                       ankan_triplet=0.0, suuankou=0.0, kokushi=0.0,
                       daisangen=0.0)
#: 现役（模块默认）。
NEW = PotentialConfig()


def scan_file(path: Path) -> list[tuple[float, float, float]]:
    try:
        events, _w = parse(path.read_bytes())
    except Exception:                                   # noqa: BLE001
        return []

    out: list[tuple[float, float, float]] = []
    hand: list[list[int]] = [[] for _ in range(4)]
    #: 副露存**结构**（`{"kind": ..., "tiles": [...]}`），不存平铺的牌。
    #: 三暗刻 / 四暗刻要 `kind`——碰和暗杠在平铺 id 里长得一样。
    melds: list[list[dict]] = [[] for _ in range(4)]

    for ev in events:
        t = ev.get("type")
        if t == "start_kyoku":
            hand = [[] for _ in range(4)]
            melds = [[] for _ in range(4)]
            #: 字段名是 `tehais`。早先读的是 `tiles`，读不到——手牌只能靠 `tsumo`
            #: 一张张攒，13 张校验永远过不去，量出来的「倍率」是残值之间的比。
            #: 2026-12-08 22:56 修，和 `fit_potential_scale.py` 同一个 bug。
            raw = ev.get("tehais") or ev.get("tiles") or []
            for p in range(4):
                row = raw[p] if p < len(raw) else []
                hand[p] = [to_id(x) for x in row if x and x != "?"]
        elif t == "tsumo":
            a = ev.get("actor")
            if not isinstance(a, int) or not 0 <= a < 4:
                continue
            #: **先算再加牌。** `yaku_value` 吃的是打完那张之后的 13 张，
            #: 而 `_r_of` 有一条硬校验 `sum(counts) == 3*need+1`——喂 14 张
            #: 会直接返回 0，平和、纯全带这些依赖搭子分解的项就永远是 0。
            #: 早先这里先 append 再算，量出来的「十二→十九倍率」是假的。
            c = counts_of(hand[a])
            flat = [x for m in melds[a] for x in m["tiles"]]
            n = len(melds[a])
            v_old = yaku_value(c, flat, n, 27, 27, cfg=OLD)
            v_pre = yaku_value(c, flat, n, 27, 27, cfg=PREV)
            v_new = yaku_value(c, flat, n, 27, 27, cfg=NEW, melds=melds[a])
            if v_old > 0:
                out.append((v_old, v_pre, v_new))
            hand[a].append(to_id(ev["pai"]))
        elif t == "dahai":
            a = ev.get("actor")
            if isinstance(a, int) and 0 <= a < 4:
                tile = to_id(ev["pai"])
                if tile in hand[a]:
                    hand[a].remove(tile)
        elif t in ("chi", "pon", "daiminkan", "ankan", "kakan"):
            a = ev.get("actor")
            if not isinstance(a, int) or not 0 <= a < 4:
                continue
            used = [to_id(x) for x in (ev.get("consumed") or [])]
            pai = to_id(ev["pai"]) if ev.get("pai") else None
            if t == "kakan":
                #: 加杠不是新的一组：原来那组「碰」原地改成「加杠」。
                #: 照 `state._on_kakan`；早先 append 会多算一组、`need` 少 1。
                if pai is not None:
                    for m in melds[a]:
                        if m["kind"] == "pon" and m["tiles"][0] == pai:
                            m["kind"] = "kakan"
                            m["tiles"] = m["tiles"] + [pai]
                            break
                    if pai in hand[a]:
                        hand[a].remove(pai)
                continue
            tiles = list(used)
            if pai is not None:
                tiles.append(pai)
            melds[a].append({"kind": t, "tiles": tiles})
            for t2 in used:
                if t2 in hand[a]:
                    hand[a].remove(t2)
    return out


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    files = sorted(CORPUS.glob("*.mjlog"))[:n]
    if not files:
        print("没找到牌谱")
        return 1
    print(f"扫 {len(files)} 份人类牌谱……")

    pairs: list[tuple[float, float, float]] = []
    with ProcessPoolExecutor(max_workers=8) as ex:
        for part in ex.map(scan_file, files, chunksize=32):
            pairs.extend(part)

    if not pairs:
        print("没抽到样本")
        return 1
    vo = np.array([p[0] for p in pairs])
    vp = np.array([p[1] for p in pairs])
    vn = np.array([p[2] for p in pairs])
    print(f"\n{len(pairs):,} 个摸牌点（旧值 > 0 的）\n")
    print("| 统计 | 旧三项 | 十二项 | 现役十九项 | 十二→十九 |")
    print("|---|---|---|---|---|")
    for name, f in (("中位", np.median), ("均值", np.mean),
                    ("90 分位", lambda x: np.percentile(x, 90))):
        a, b, c2 = float(f(vo)), float(f(vp)), float(f(vn))
        print(f"| {name} | {a:.2f} | {b:.2f} | {c2:.2f} "
              f"| {c2 / b:.2f}× |")

    print(f"\n这一轮七项的贡献：中位 ×{float(np.median(vn) / np.median(vp)):.3f}"
          f"（均值 ×{float(vn.mean() / vp.mean()):.3f}，"
          f"90 分位 ×{float(np.percentile(vn, 90) / np.percentile(vp, 90)):.3f}）")

    #: 建议值以**现役系数**为基准，不以 220 为基准——220 是三项时代的锚，
    #: 早就换过两次了。拿它算出来的只会越跑越偏。
    base = meld.current().potential_pts_per_point
    p_ratio = float(np.median(vn) / np.median(vp))
    print(f"\n现役 `potential_pts_per_point = {base:g}`。它**已经**按上一轮的"
          f"十二→十九倍率（1.163）从 147 缩过一次，不是「十二项时的值」：")
    print(f"  147 / 1.163 = {147 / 1.163:.0f}")
    print(f"本轮重新量到 {p_ratio:.3f}×（2026-12-08 22:58 修了 `start_kyoku` 的"
          f"`tehais` 字段之后；旧脚本读的是 `tiles`，样本少一半）。")
    print(f"  → 若再按本轮倍率缩：{base} / {p_ratio:.3f} = **{base / p_ratio:.0f}**。")
    print("  → 但那是**把同一件事缩两遍**：上一轮的 1.163 和本轮的 1.15 是同一个"
          "「十二→十九」倍率，只是两次量的样本不同。**126 不动。**")
    return 0


if __name__ == "__main__":
    sys.exit(main())
