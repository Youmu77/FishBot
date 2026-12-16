#!/usr/bin/env python3
"""自对抗收集牌例：四席都用现行 `all` 配置，跑 n 个半庄，保存**完整 mjai 牌谱**。

    python -X utf8 tools/check/collect_meld_cases.py --n 1000 --out 牌谱/自对抗-all-1000

种子用 `seeds.random_seeds(n)`（每次随机、不复用）；生成日志里记 base/step，
manifest.json 里记完整种子列表，可复现。
牌谱落盘：每半庄一个 `<seed>.json`，含 `seed / config / events / scores / ranks`。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools' / 'game'))
sys.path.insert(0, str(ROOT / 'tools' / 'tune'))
sys.path.insert(0, str(ROOT / 'tools' / 'check'))

#: 上一批扫参（24000 半庄）用过的 master，新种子不许和它撞。
OLD_MASTER = 8952527778330234459


def _one(task: tuple[int, str]) -> dict:
    seed, out = task
    from duel import _cfg
    from run_env import play_lineup

    r = play_lineup(seed, {s: _cfg('all') for s in range(4)}, keep_log=True)
    payload = {
        'seed': seed,
        'config': 'all',
        'events': r['mjai_log'],
        'scores': r['scores'],
        'ranks': r['ranks'],
        'illegal': r['illegal'],
        'n_kyoku': r['n_kyoku'],
    }
    (Path(out) / f'{seed}.json').write_text(
        json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    bad = sum(s.get('bad', 0) for s in r['seats'].values())
    return {'seed': seed, 'bad': bad, 'illegal': r['illegal'],
            'n_kyoku': r['n_kyoku'], 'scores': r['scores'],
            'ranks': r['ranks'],
            'errs': [(s, k, d) for s, lst in r['errors'].items() for k, d in lst]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--n', type=int, default=1000)
    ap.add_argument('--out', default='牌谱/自对抗-all-1000')
    ap.add_argument('--workers', type=int, default=12)
    ap.add_argument('--seed', type=int, default=None,
                    help='只跑这一个种子（调试用）')
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    if a.seed is not None:
        seeds, base, step = [a.seed], a.seed, 0
    else:
        from seeds import random_seeds, spread_seeds
        seeds, base, step = random_seeds(a.n)
        old, _ = spread_seeds(6000, master=OLD_MASTER)
        assert not (set(seeds) & set(old)), '新种子和上一批扫参的种子有交集'
        print(f'random_seeds: n={a.n} base={base} step={step}', flush=True)

    print(f'四席 all，{len(seeds)} 半庄，{a.workers} 进程 → {out}', flush=True)
    done = []
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for i, res in enumerate(ex.map(_one, [(s, str(out)) for s in seeds],
                                       chunksize=1), 1):
            done.append(res)
            if i % 25 == 0 or i == len(seeds):
                print(f'{i}/{len(seeds)}  {time.time() - t0:.0f}s', flush=True)

    bad = sum(d['bad'] for d in done)
    illegal = sum(d['illegal'] for d in done)
    errs = [e for d in done for e in d['errs']]
    git = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT,
                         capture_output=True, text=True).stdout.strip()
    manifest = {
        'n': len(seeds), 'seeds': seeds, 'base': base, 'step': step,
        'seed_mode': 'single' if a.seed is not None else 'random_seeds',
        'config': 'all', 'git': git,
        'created': datetime.now().strftime('%Y-%m-%d %H:%M'),
        'seconds': round(time.time() - t0, 1),
        'bad': bad, 'illegal': illegal, 'errors': errs[:20],
        'n_kyoku': sum(d['n_kyoku'] for d in done),
    }
    (out / 'manifest.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'完成 {len(seeds)} 半庄，{time.time() - t0:.0f}s，坏/非法 {bad}/{illegal}，'
          f'总局数 {manifest["n_kyoku"]}')
    if errs:
        print('错误明细:', errs[:20])
    return 0 if (bad == 0 and illegal == 0) else 1


if __name__ == '__main__':
    raise SystemExit(main())
