#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全量人类牌谱的副露候选 + V 分量导出（logistic 回归的输入）。

对 `牌谱/human_new` 的每一份天凤半庄，四座位各重放一遍（同 `probe_v_human.py`），
在 `act.should_meld` 处记录**每一个**候选（不是只记最后一次）：

    y        人类对这个 (座位, 鸣法) 有没有鸣（和 `fit_meld.py` 同一口径）
    ds/dp/df/dv   `MeldValue` 的四个分量原值
    cost / penalty / tenkei / chi / bonus   should_meld 里逐项算出来的 V 组成
    n / sh / sh_after / turn / dora / ...   控制量

配置用 `duel._cfg('all')`（和线上基线一致），所以记录的就是 bot 当前看到的数。

    python -X utf8 tools/check/meld_human_v_corpus.py --limit 50   # 试跑
    python -X utf8 tools/check/meld_human_v_corpus.py              # 全量 12,702 份
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools' / 'corpus'))
sys.path.insert(0, str(ROOT / 'tools' / 'game'))
sys.path.insert(0, str(ROOT / 'tools' / 'tune'))

CORPUS = ROOT / '牌谱' / 'human_new'
MELD_CALL = ('chi', 'pon', 'daiminkan')

#: 每个 worker 里、每个 seat 的当前批次（由 scan_seat 填）。
_cur = {'did_kind': None}
_rows: list[dict] = []
_orig_should = None
_installed = False


def _install() -> None:
    global _orig_should, _installed
    if _installed:
        return
    import mjbot.act as act_mod
    import mjbot.meld as meld_mod
    _orig_should = meld_mod.should_meld
    _act_should = act_mod.should_meld

    def patched(v, ctx, cfg=None, level=0.0):
        d = _act_should(v, ctx, cfg, level)
        c = cfg if cfg is not None else meld_mod.MELD_DEFAULT
        cost = 0.0 if ctx.route_free else meld_mod.route_cost(
            ctx.n_melds, ctx.turn, c, dora=ctx.dora, lost_han=ctx.lost_han,
            open_han=ctx.open_han, shanten=ctx.shanten_before,
            has_yaku=ctx.has_yaku_after, stress=ctx.stress)
        penalty = c.defend_penalty * max(0.0, min(1.0, level))
        tenkei = 0.0
        if ctx.meld_kind in ('pon', 'chi'):
            _sa = ctx.shanten_after
            tenkei = meld_mod.tenkei_gain(
                ctx.shanten_before, ctx.turn, c, stress=ctx.stress,
                advanced=(_sa is None or ctx.shanten_before is None
                          or _sa < ctx.shanten_before),
                before_tenpai=(ctx.shanten_before is None
                               or ctx.shanten_before > 0),
            ) * c.tenkei_weight * c.situation_gain
        raw = (v.d_speed * c.speed_weight * c.situation_gain
               + v.d_points / meld_mod.POINTS_PER_UNIT * c.points_weight
               + v.d_value / meld_mod.POINTS_PER_UNIT * c.value_weight
               + v.d_safety * c.safety_weight
               - cost - penalty + tenkei)
        chi_pen = 0.0
        if ctx.meld_kind == 'chi':
            chi_pen = c.chi_penalty
            raw -= chi_pen
        bonus = sum(e.weight for e in meld_mod._triggers(ctx, c))
        y = 1 if _cur['did_kind'] == ctx.meld_kind else 0
        _rows.append({
            'file': _cur.get('file'), 'seat': _cur.get('seat'),
            'y': y,
            'kind': ctx.meld_kind,
            'n': int(ctx.n_melds), 'sh': ctx.shanten_before,
            'sh_after': ctx.shanten_after, 'turn': int(ctx.turn),
            'dora': int(ctx.dora), 'left': int(ctx.tiles_left),
            'lost_han': float(ctx.lost_han), 'open_han': float(ctx.open_han),
            'has_yaku': bool(ctx.has_yaku_after),
            'target_han': int(ctx.target_han), 'han_after': int(ctx.han_after),
            'eff_before': int(getattr(ctx, 'eff_before', 0)),
            'eff_after': int(getattr(ctx, 'eff_after', 0)),
            'n_safe_after': int(ctx.n_safe_after),
            'stress': round(float(ctx.stress), 4),
            'level': round(float(level), 4),
            'ds': round(float(v.d_speed), 4),
            'dp': round(float(v.d_points), 1),
            'df': round(float(v.d_safety), 4),
            'dv': round(float(v.d_value), 2),
            'cost': round(float(cost), 4),
            'penalty': round(float(penalty), 4),
            'tenkei': round(float(tenkei), 4),
            'chi_pen': round(float(chi_pen), 4),
            'bonus': round(float(bonus), 4),
            'V': round(float(d.score), 4),
            'take': None if d.take is None else bool(d.take),
            'sw': c.speed_weight, 'sg': c.situation_gain, 'pw': c.points_weight,
            'sfw': c.safety_weight, 'tw': c.tenkei_weight, 'vww': c.value_weight,
        })
        return d

    act_mod.should_meld = patched
    _installed = True


def _init_worker() -> None:
    from duel import _cfg
    from run_env import apply_seat_cfg
    apply_seat_cfg(_cfg('all'))
    _install()


def scan_seat(events, p: int, fname: str) -> Counter:
    from mjbot.state import GameState
    from mjbot.tiles import to_id
    import mjbot.act as act_mod

    stats: Counter = Counter()
    st = GameState()
    st.me = p
    _cur['file'] = fname
    _cur['seat'] = p
    for i, ev in enumerate(events):
        t = ev.get('type')
        if t != 'dahai':
            st.apply(ev)
            continue
        st.apply(ev)
        actor = ev.get('actor')
        if not isinstance(actor, int) or actor == p:
            continue
        if st.riichi[p]:
            stats['自己立直中'] += 1
            continue
        tile = to_id(ev['pai'])
        nxt = events[i + 1] if i + 1 < len(events) else None
        did_kind = None
        if (nxt is not None and nxt.get('type') in MELD_CALL
                and nxt.get('actor') == p):
            did_kind = nxt.get('type')
        counts = st.my_counts()
        n_have = counts[tile]
        can_pon = n_have >= 2
        can_kan = n_have >= 3
        can_chi = False
        if tile < 27 and actor == (p - 1) % 4:
            lo0 = tile - tile % 9
            for lo, hi in ((tile - 2, tile - 1), (tile - 1, tile + 1),
                           (tile + 1, tile + 2)):
                if lo < lo0 or hi >= lo0 + 9:
                    continue
                if counts[lo] and counts[hi]:
                    can_chi = True
                    break
        if not (can_pon or can_kan or can_chi):
            continue
        stats['有鸣牌机会'] += 1
        _cur['did_kind'] = did_kind
        before = len(_rows)
        try:
            got = act_mod._try_meld(st, tile, actor)
        except Exception as exc:  # noqa: BLE001
            stats[f'异常:{type(exc).__name__}'] += 1
            st.pending_discard = None
            continue
        st.pending_discard = None
        if len(_rows) > before:
            stats['进V'] += 1
        elif got is not None:
            stats['没走V(快路)'] += 1
        else:
            stats['有牌但被挡在V前'] += 1
    return stats


def scan_file(path: Path) -> dict:
    from mjlog2mjai import parse
    try:
        events, _w = parse(path.read_bytes())
    except Exception:  # noqa: BLE001
        return {'rows': [], 'stats': Counter({'parse异常': 1}), 'file': path.name}
    tot: Counter = Counter()
    n0 = len(_rows)
    for p in range(4):
        tot.update(scan_seat(events, p, path.name))
    out = _rows[n0:]
    del _rows[n0:]
    tot['rows'] = len(out)
    return {'rows': out, 'stats': tot, 'file': path.name}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--workers', type=int, default=16)
    ap.add_argument('--out', default=str(ROOT / '测试报告' / '副露-人类候选V分量-全量-2026-12-15.jsonl'))
    ap.add_argument('--stats', default=str(ROOT / '测试报告' / '副露-人类候选V分量-全量-2026-12-15-统计.json'))
    a = ap.parse_args()
    files = sorted(CORPUS.glob('*.mjlog'))
    if a.limit:
        files = files[:a.limit]
    print(f'扫 {len(files)} 份人类牌谱 x 4 视角，{a.workers} worker……', flush=True)
    t0 = time.time()
    agg: Counter = Counter()
    nrow = 0
    with ProcessPoolExecutor(max_workers=a.workers, initializer=_init_worker) as ex:
        with open(a.out, 'w', encoding='utf-8') as f:
            for i, res in enumerate(ex.map(scan_file, files, chunksize=16), 1):
                for r in res['rows']:
                    f.write(json.dumps(r, ensure_ascii=False) + '\n')
                nrow += len(res['rows'])
                agg.update(res['stats'])
                if i % 200 == 0:
                    print(f'  {i}/{len(files)} {time.time() - t0:.0f}s rows={nrow}', flush=True)
    Path(a.stats).write_text(json.dumps({
        'files': len(files), 'rows': nrow, 'seconds': round(time.time() - t0, 1),
        'stats': dict(agg), 'config': 'all',
    }, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'done files={len(files)} rows={nrow} {time.time() - t0:.0f}s stats={dict(agg)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
