"""从 `human_new` 的 16,713 份天凤牌谱里均匀抽 200 份，转成 mjai jsonl 放进 `牌谱真/`。

    python make_corpus.py          抽 200 份（默认）
    python make_corpus.py -n 50    只抽 50 份
    python make_corpus.py -n 16713 全量转写（一次到位，以后不用再转）

**均匀抽样，不是取前 200。** 文件名基本是按日期排的，取前 200 就只有最早那一批，
牌风和桌次可能同质。这里 `step = 总数 / n` 跨整个语料。

源是 `牌谱/human_new/`（`mjbot.paths.HUMAN`）。旧的 `mjlog_pf4-20_n16` 那 4,011 份
内容已经并进 `human_new`，**目录 2026-12-12 已删**——原来绑着它的四个脚本
（`yaku_stats` / `meld_yaku` / `probe_human_han` / `probe_retreat`）都改成
`paths.HUMAN` 了。

文件名简化成 `tf000.jsonl` 这种——天凤原文件名里有 `&`、`=`、`-`，
虽然 Windows 允许，但拼进命令行和正则时老是出岔子，不值当。
"""


import sys
from pathlib import Path

#: 让 `python tools/corpus/make_corpus.py` 和 `python -m tools.corpus.make_corpus` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import sys
from pathlib import Path

# 让 `python tools/corpus/make_corpus.py` 和 `python -m tools.corpus.make_corpus`
# 两种跑法都能 import 到 mjbot 和同目录的 mjlog2mjai。
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parents[1]))

from mjbot.paths import CORPUS_MJAI, HUMAN
from mjlog2mjai import convert_file

SRC = HUMAN
DST = CORPUS_MJAI


def main() -> int:
    n = 200
    if "-n" in sys.argv:
        n = int(sys.argv[sys.argv.index("-n") + 1])

    files = sorted(SRC.glob("*.mjlog"))
    if not files:
        print(f"{SRC} 里没有 .mjlog")
        return 2
    print(f"源 {len(files)} 份")

    step = len(files) / n
    sample = [files[min(int(i * step), len(files) - 1)] for i in range(n)]

    DST.mkdir(parents=True, exist_ok=True)
    total_ev = 0
    total_warn = 0
    for k, p in enumerate(sample):
        dst = DST / f"tf{k:03d}.jsonl"
        ev, warn = convert_file(p, dst)
        total_ev += ev
        total_warn += len(warn)
        if warn:
            print(f"  {p.name}: {len(warn)} 警告 {warn[:2]}")

    size = sum(x.stat().st_size for x in DST.glob("*.jsonl")) / 1e6
    print(f"转了 {len(sample)} 份，{total_ev} 条事件，{total_warn} 警告，{size:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
