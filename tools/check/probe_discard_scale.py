#!/usr/bin/env python3
"""打牌层弃牌评分的**量纲对齐**探针：量出各权重项在同一决策点内的实际分数跨度。

    python tools/check/probe_discard_scale.py --n 100 --workers 12

## 口径（和线上一致）

重放 `牌谱/human_new/*.mjlog` 的四个座位，取每次 `dahai` 前的候选
（`feat.extract(st).self.options`），套**线上同一条权重链**：

    plan = planner.from_state(st)
    w = act._speed_weights(act._plan_weights(plan, st), plan)

再按 `rule.score_option` 的逐项口径拆开，统计「同一个决策点内 max−min」的
极差（单位：分），以及「把某一项去掉 / 乘 0.5 后选中牌变不变」的改选率。

**这是量纲测量，不是强弱证据。** 改选率只说明该项在打分表里有多常成为
分水岭；某项是否该调、调多少，要另走 2v2 / group 4 的配对 A/B。

输出到 `_tmp_logs/probe_discard_scale.txt`（非正式过程数据，不进测试报告）。
"""
from __future__ import annotations

import argparse
import multiprocessing as mp
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "corpus"))


def _items(o, w):
    """按 score_option 的逐项口径拆出每一项的贡献（分）。顺序固定。"""
    return {
        "winrate(和率)": w.winrate * getattr(o, "win_p", 0.0),
        "struct(形态分)": w.struct * getattr(o, "shape", 0.0),
        "menzu(成型面子)": w.menzu * getattr(o, "menzu", 0.0),
        "yaku(役种潜力)": w.yaku * getattr(o, "yaku", 0.0),
        "value(和了期望)": w.value * (getattr(o, "value", 0.0) / 1000.0),
        "shanten(合并向听)": -w.shanten * getattr(o, "shanten", 0),
        "shanten_std(面子手向听)": (
            -w.shanten_std * getattr(o, "shanten_std", 0)
            if w.shanten_std and getattr(o, "shanten_std", -1) >= 0 else 0.0),
        "safety(危险度)": (
            -w.safety * max(o.danger) if w.safety and o.danger else 0.0),
        "kind(牌种)": (
            w.kind[o.tile_kind] if o.tile_kind and o.tile_kind < len(w.kind) else 0.0),
        "kind_n(邻接)": (
            w.kind_n[o.kind_n] if 0 <= o.kind_n < len(w.kind_n) else 0.0),
        "dora(宝牌)": (
            w.dora[o.tile_kind] * o.n_dora
            if 0 < o.tile_kind < len(w.dora) else 0.0),
        "red(赤五)": w.red if o.is_red else 0.0,
        "tsumogiri(摸切)": w.tsumogiri if o.is_drawn else 0.0,
        "eff(有效牌)": w.eff * o.effective,
        "suit(花色)": (
            w.suit[o.tile // 9] if w.suit and o.tile < 27 else 0.0),
        "keep(留安)": w.keep * getattr(o, "keep_safe", 0),
    }


def _feats(o):
    return {
        "shape": o.shape,
        "menzu": o.menzu,
        "yaku": o.yaku,
        "win_p": o.win_p,
        "value/1000": o.value / 1000.0,
        "effective": o.effective,
        "danger": max(o.danger) if o.danger else 0.0,
        "shanten": o.shanten,
        "shanten_std": o.shanten_std,
        "n_dora": o.n_dora,
        "kind": o.tile_kind,
        "kind_n": o.kind_n,
    }


_WNAMES = ("winrate", "eff", "struct", "menzu", "yaku", "value", "shanten",
           "shanten_std", "safety", "dora", "red", "tsumogiri", "keep")


def _choose(scores, opts):
    return min(range(len(opts)),
               key=lambda i: (-scores[i], opts[i].tile, opts[i].is_red))


def scan_file(args):
    path, = args
    from mjlog2mjai import parse
    from mjbot.state import GameState
    from mjbot import feat, act, planner
    from mjbot.rule import score_option

    out = {"files": 1, "pts": 0, "errors": 0, "items": {}, "feats": {},
           "piv": {}, "alt": {}, "w": {k: [] for k in _WNAMES},
           "nopts": [], "gap": []}
    try:
        events, _ = parse(path.read_bytes())
    except Exception:
        out["errors"] += 1
        return out
    for seat in range(4):
        st = GameState()
        st.me = seat
        for ev in events:
            if ev.get("type") == "dahai" and ev.get("actor") == seat:
                try:
                    if st.drawn is not None and not st.riichi[seat]:
                        f = feat.extract(st)
                        opts = f.self.options
                        if len(opts) >= 2:
                            plan = planner.from_state(st)
                            w = act._speed_weights(
                                act._plan_weights(plan, st), plan)
                            rows = [_items(o, w) for o in opts]
                            names = list(rows[0].keys())
                            totals = [score_option(o, w) for o in opts]
                            best = _choose(totals, opts)
                            for nm in names:
                                vals = [r[nm] for r in rows]
                                rng = max(vals) - min(vals)
                                out["items"].setdefault(nm, []).append(rng)
                                sc = [totals[i] - vals[i] for i in range(len(opts))]
                                if _choose(sc, opts) != best:
                                    out["piv"][nm] = out["piv"].get(nm, 0) + 1
                            for nm in _feats(opts[0]):
                                vals = [_feats(o)[nm] for o in opts]
                                out["feats"].setdefault(nm, []).append(
                                    max(vals) - min(vals))
                            # 反事实：去掉某项 / 某几项的改选率
                            def _piv(drop):
                                sc = []
                                for i in range(len(opts)):
                                    s = totals[i]
                                    for nm in drop:
                                        s -= rows[i][nm]
                                    sc.append(s)
                                return _choose(sc, opts) != best
                            for tag, drop in (
                                ("去struct", ("struct(形态分)",)),
                                ("去menzu", ("menzu(成型面子)",)),
                                ("去struct+menzu", ("struct(形态分)", "menzu(成型面子)")),
                                ("去winrate", ("winrate(和率)",)),
                                ("去kind", ("kind(牌种)",)),
                                ("去kind_n", ("kind_n(邻接)",)),
                                ("去yaku", ("yaku(役种潜力)",)),
                                ("去safety", ("safety(危险度)",)),
                            ):
                                ch = _piv(drop)
                                out["alt"][tag] = out["alt"].get(tag, 0) + int(ch)
                            # struct 权重减半（×0.5）的反事实
                            sc = [totals[i] - 0.5 * rows[i]["struct(形态分)"]
                                  for i in range(len(opts))]
                            ch = _choose(sc, opts) != best
                            out["alt"]["struct×0.5"] = out["alt"].get("struct×0.5", 0) + int(ch)
                            for k in _WNAMES:
                                out["w"][k].append(float(getattr(w, k)))
                            out["nopts"].append(len(opts))
                            out["gap"].append(max(totals) - sorted(totals)[-2])
                            out["pts"] += 1
                except Exception:
                    out["errors"] += 1
            try:
                st.apply(ev)
            except Exception:
                break
    return out


def _q(xs, p):
    import numpy as np
    return float(np.percentile(np.asarray(xs, dtype=float), p))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--out", default=str(ROOT / "_tmp_logs" / "probe_discard_scale.txt"))
    args = ap.parse_args()
    allf = sorted((ROOT / "牌谱" / "human_new").glob("*.mjlog"))
    if not allf:
        raise SystemExit("没有牌谱")
    n = min(args.n, len(allf))
    files = [allf[int(i * len(allf) / n)] for i in range(n)]
    with mp.Pool(args.workers) as pool:
        outs = pool.map(scan_file, [(p,) for p in files])
    lines = []
    pts = sum(o["pts"] for o in outs)
    errs = sum(o["errors"] for o in outs)
    items = {}
    for o in outs:
        for k, v in o["items"].items():
            items.setdefault(k, []).extend(v)
    feats = {}
    for o in outs:
        for k, v in o["feats"].items():
            feats.setdefault(k, []).extend(v)
    piv = {}
    alt = {}
    wv = {k: [] for k in _WNAMES}
    nopts, gap = [], []
    for o in outs:
        for k, v in o["piv"].items():
            piv[k] = piv.get(k, 0) + v
        for k, v in o["alt"].items():
            alt[k] = alt.get(k, 0) + v
        for k in _WNAMES:
            wv[k].extend(o["w"][k])
        nopts.extend(o["nopts"])
        gap.extend(o["gap"])
    lines.append(f"文件 {len(files)} 份；决策点 {pts} 个；异常 {errs}；候选数 中位 {statistics.median(nopts):.0f} / "
                 f"均值 {statistics.mean(nopts):.1f} / 最大 {max(nopts)}")
    lines.append(f"决策点 top1-top2 分差：中位 {statistics.median(gap):.3f} / P75 {_q(gap,75):.3f} / "
                 f"P90 {_q(gap,90):.3f} / P99 {_q(gap,99):.3f}")
    lines.append("\n## 运行时权重（各决策点）")
    for k in _WNAMES:
        xs = wv[k]
        if not xs:
            continue
        lines.append(f"{k}: 中位 {statistics.median(xs):.4f} / 范围 [{min(xs):.4f}, {max(xs):.4f}]")
    lines.append("\n## 各项贡献的候选间极差（分）")
    lines.append("项 | 非零点% | 中位 | P75 | P90 | P99 | 最大 | 移除此项改选%")
    for k, xs in items.items():
        nz = sum(1 for x in xs if x > 1e-9) / len(xs)
        lines.append(f"{k} | {nz*100:.1f} | {statistics.median(xs):.3f} | {_q(xs,75):.3f} | "
                     f"{_q(xs,90):.3f} | {_q(xs,99):.3f} | {max(xs):.3f} | "
                     f"{piv.get(k,0)/pts*100:.2f}")
    lines.append("\n## 特征原始极差（未乘权重）")
    lines.append("特征 | 非零点% | 中位 | P90 | 最大")
    for k, xs in feats.items():
        nz = sum(1 for x in xs if x > 1e-9) / len(xs)
        lines.append(f"{k} | {nz*100:.1f} | {statistics.median(xs):.3f} | {_q(xs,90):.3f} | {max(xs):.3f}")
    lines.append("\n## 反事实改选率（占全部决策点）")
    for k, v in alt.items():
        lines.append(f"{k}: {v/pts*100:.2f}%")
    text = "\n".join(lines) + "\n"
    Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
