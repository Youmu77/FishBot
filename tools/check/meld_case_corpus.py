#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全量副露判断用例：对自对抗 1000 半庄的每个 should_meld 候选，记录 V 与门槛。

    python -X utf8 tools/check/meld_case_corpus.py

读 `牌谱/自对抗-all-1000/manifest.json` 的 seeds，四席都用 `duel._cfg('all')` 重跑同种子
（与牌谱同源）→ patch `act._meld_ctx` + `act.should_meld`（不改行为）→ 每个候选一行 JSONL。
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools' / 'game'))
sys.path.insert(0, str(ROOT / 'tools' / 'tune'))
sys.path.insert(0, str(ROOT / 'tools' / 'check'))

_pend = {'armed': False, 't': None, 'after': None, 'has_yaku': None}
_state = {'seed': 0}
rows: list[dict] = []
_installed = False


def _install() -> None:
    global _installed
    if _installed:
        return
    from mjbot import act as act_mod
    _orig_ctx = act_mod._meld_ctx
    _orig_should = act_mod.should_meld

    def patched_ctx(t, kind, after, *args, **kwargs):
        ctx = _orig_ctx(t, kind, after, *args, **kwargs)
        _pend['armed'] = True
        _pend['t'] = t
        _pend['after'] = after
        _pend['has_yaku'] = kwargs.get('has_yaku', args[0] if args else None)
        return ctx

    def patched_should(v, ctx, cfg=None, level=0.0):
        d = _orig_should(v, ctx, cfg, level)
        armed = _pend['armed']
        _pend['armed'] = False
        if not armed:
            return d
        from mjbot import meld
        from mjbot.tiles import dora_from, ids_of, name_of
        c = cfg if cfg is not None else meld.MELD_DEFAULT
        t = _pend['t']
        st = t.state
        n = int(getattr(ctx, 'n_melds', 0))
        bar = c.meld_threshold
        if c.meld_threshold_by_count is not None and ctx.meld_kind in ('chi', 'pon', 'daiminkan'):
            i = min(max(0, n), len(c.meld_threshold_by_count) - 1)
            bar = c.meld_threshold_by_count[i]
        try:
            hand = [name_of(x) for x in ids_of(list(t.counts))]
        except Exception:
            hand = []
        try:
            tg = t.target
            claim = (name_of(st.river[tg][-1])
                     if (tg is not None and tg >= 0 and st.river[tg]) else None)
        except Exception:
            claim = None
        try:
            mel = [{'kind': m.get('kind'),
                    'tiles': [name_of(x) for x in m.get('tiles', [])],
                    'open': bool(m.get('open', True))}
                   for m in st.melds[st.me]]
        except Exception:
            mel = []
        try:
            dm = [name_of(x) for x in st.dora_markers]
            dt = [name_of(dora_from(x)) for x in st.dora_markers]
        except Exception:
            dm, dt = [], []
        rows.append({
            'seed': _state['seed'],
            'me': st.me,
            'melds': mel,
            'dora_markers': dm,
            'dora_tiles': dt,
            'bakaze': st.bakaze, 'kyoku': st.kyoku, 'honba': st.honba,
            'oya': st.oya,
            'turn': int(ctx.turn), 'left': int(ctx.tiles_left),
            'target': int(t.target) if t.target is not None else -1,
            'kind': ctx.meld_kind, 'n': n,
            'sh': ctx.shanten_before, 'sh_after': _pend['after'],
            'hand': hand, 'claim': claim,
            'dora': ctx.dora, 'lost_han': ctx.lost_han,
            'open_han': ctx.open_han,
            'ds': round(float(v.d_speed), 4),
            'dp': round(float(v.d_points), 1),
            'df': round(float(v.d_safety), 4),
            'dv': round(float(v.d_value), 2),
            'V': round(float(d.score), 4),
            'bar': round(float(bar), 4),
            'margin': round(float(d.score) - float(bar), 4),
            'take': None if d.take is None else bool(d.take),
            'reasons': list(d.reasons),
            'scores': list(st.scores),
            'riichi': [bool(x) for x in st.riichi],
        })
        return d

    act_mod._meld_ctx = patched_ctx
    act_mod.should_meld = patched_should
    _installed = True


def _run_chunk(seeds: list[int]):
    from duel import _cfg
    from run_env import play_lineup
    _install()
    cfg = _cfg('all')
    out_rows: list[dict] = []
    out_res: list[dict] = []
    for seed in seeds:
        rows.clear()
        _state['seed'] = seed
        r = play_lineup(seed, {s: cfg for s in range(4)}, keep_log=False)
        for x in rows:
            x['seed'] = seed
        out_rows.extend(rows)
        out_res.append({'seed': seed, 'ranks': list(r['ranks']),
                        'scores': list(r['scores']), 'illegal': r['illegal'],
                        'bad': sum(s.get('bad', 0) for s in r['seats'].values())})
    return out_rows, out_res


def main() -> int:
    man = json.loads((ROOT / '牌谱' / '自对抗-all-1000' / 'manifest.json').read_text(encoding='utf-8'))
    seeds = list(man['seeds'])
    n_workers = 16
    chunks = [seeds[i:i + 25] for i in range(0, len(seeds), 25)]
    t0 = time.time()
    all_rows: list[dict] = []
    all_res: list[dict] = []
    with ProcessPoolExecutor(max_workers=n_workers) as ex:
        for i, (rws, rss) in enumerate(ex.map(_run_chunk, chunks), 1):
            all_rows.extend(rws)
            all_res.extend(rss)
            if i % 4 == 0:
                print(f'{i * 25}/{len(seeds)} {time.time() - t0:.0f}s rows={len(all_rows)}', flush=True)
    out = ROOT / '测试报告' / '副露判断用例-全量-1000-2026-12-15.jsonl'
    with out.open('w', encoding='utf-8') as f:
        for x in all_rows:
            f.write(json.dumps(x, ensure_ascii=False) + '\n')
    (ROOT / '测试报告' / '副露判断用例-全量-1000-结果-2026-12-15.json').write_text(
        json.dumps(all_res, ensure_ascii=False), encoding='utf-8')
    bad = sum(x['bad'] for x in all_res)
    illegal = sum(x['illegal'] for x in all_res)
    print(f'done {len(all_res)} 半庄, rows={len(all_rows)}, {time.time() - t0:.0f}s, bad={bad}, illegal={illegal}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
