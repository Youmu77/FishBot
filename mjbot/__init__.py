"""mjbot：本地麻将 bot 骨架。

模块按职责分四层：

    表示     tiles  shape  state  mjai
    判断     rule  feat  potential  danger  shape
    决策     act  meld  riichi  scope  planner  value  style  winrate
    记账     yaku  score  meta

`__all__` 只列模块名，不列符号——每个模块自己决定导出什么。加新模块时记得
补进来，否则 `from mjbot import *` 拿不到它（现在没人这么用，但清单该是全的）。
"""

__all__ = [
    "tiles", "shape", "state", "mjai",
    "rule", "feat", "potential", "danger",
    "act", "meld", "riichi", "scope", "planner", "value", "style", "winrate",
    "yaku", "score", "meta",
    "paths", "struct",
]
