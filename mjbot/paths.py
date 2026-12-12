"""项目的路径。**所有脚本都从这里取，别在自己文件里写相对路径。**

相对路径依赖「从哪个目录启动」，换一个 cwd 就坏。这个项目今晚就因为这种事
费过功夫——所以按 `__file__` 定位项目根，跟 cwd 完全无关。

## 目录约定

```
ROOT/
  bot.py              入口：mjai stdio
  mjbot/              核心包（tiles shape state rule yaku score feat act mjai）
  tools/              可以独立跑的脚本，按功能分四组
    game/             跑对局：假 host、真引擎、并发基准
    corpus/           跑牌谱：转换、回放、统计、抽样
    tune/             标定：拿真牌谱里人类的选择当标准答案
    check/            校验：对拍、手工算牌、建表、性能探针
  tests/              自测，`python tests/test_xxx.py` 或 `python -m tests.test_xxx`
  牌谱/               语料根
    human_new/        **当前语料**：16,713 份天凤 .mjlog（读之前要 mjlog2mjai 转写）
  牌谱真/             从人类语料抽 1500 份转成的 mjai，标定和回放都用它（重转源是 human_new）
  artifacts/          产物：决策表、报告。**都能重跑出来，删了不可惜**
```

`牌谱` 和 `牌谱真` 这两个中文目录名是历史遗留，没改——里面两万多个文件，
改名要动路径长度，不值当。知道它们是什么就行。

**`TENHOU` 常量已删（2026-12-12）。** 它指的是 `牌谱/mjlog_pf4-20_n16/`（4,011 份
2017-04 的旧语料）。那批内容早就并进 `HUMAN` 了，只剩四个脚本还绑着它——
`yaku_stats` / `meld_yaku` / `probe_human_han` / `probe_retreat`（`paths.py` 早先的
注释写「三个」，漏了 `meld_yaku`）。四个都改成 `HUMAN` 之后，目录可以删，常量也就
没有存在理由了。**两批语料的统计数字不可直接比**，见各脚本 docstring 里的换源说明。
"""

from __future__ import annotations

from pathlib import Path

#: 项目根。`mjbot/paths.py` 往上两级。
ROOT = Path(__file__).resolve().parent.parent

#: 天凤原始牌谱（.mjlog，gzip 包）根目录
CORPUS = ROOT / "牌谱"

#: **当前语料**：16,713 份天凤半庄（.mjlog，gzip 包）。标定脚本直接读它；
#: 读之前要先 `tools/corpus/mjlog2mjai.py` 转写（`make_corpus.py` 默认从这里抽）。
HUMAN = CORPUS / "human_new"

#: 转换好的 mjai 牌谱，1,500 份
CORPUS_MJAI = ROOT / "牌谱真"

#: 引擎自己生成的 mjai 牌谱，5 份，回归基线
CORPUS_ENGINE = CORPUS

#: 产物
ARTIFACTS = ROOT / "artifacts"
DECKS = ARTIFACTS / "decks"
REPORTS = ARTIFACTS / "reports"


def ensure_artifacts() -> None:
    """建好产物目录。写报告和决策表之前调一次。"""
    DECKS.mkdir(parents=True, exist_ok=True)
    REPORTS.mkdir(parents=True, exist_ok=True)


def mjai_corpus(n: int | None = None) -> list[Path]:
    """`牌谱真/` 里的 mjai 牌谱，按文件名排序。`n` 给了就取前 n 份。"""
    files = sorted(CORPUS_MJAI.glob("*.jsonl"))
    return files[:n] if n else files
