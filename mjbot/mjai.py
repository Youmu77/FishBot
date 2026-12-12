"""mjai 事件的语义：什么算决策点、立直那两段怎么对齐。

这两个函数原来长在 `replay.py` 里，是私有名（`_trigger_of` / `_normalize`）。
后来 `tune_meld.py` 要跨文件用它们，`run_env.py` 里也有同一份逻辑的副本——
私有名被别的模块引用，说明它本来就不是私有的。提到这里之后，
回放、标定、真引擎三条路用的是同一套判定。

## 「什么算一个决策点」这件事有分歧，别混

在线的时候，引擎只在「你确实有合法动作」时才问你。牌谱里没有这个约束：
「别人打了一张牌」这个位置对任何策略都存在，只是对它多半答案是「过」。

`trigger_of` 用的是**牌谱口径**（只要走到那个位置就算一次）。选它的理由是
同一份牌谱对任何策略都能跑，回归基线不会因为策略变了就作废。代价是决策
次数比在线多——实测同一场半庄，在线问 119 次，牌谱口径 381 次。
"""

from __future__ import annotations

#: 触发我决策的事件。注意 `dahai` 分两种：别人打的要问（能不能荣和/鸣牌），
#: 自己打的是上一步的结果，不是决策点。
TRIGGERS = {
    "self_draw": "我摸牌",
    "opp_discard": "别人打牌",
    "reach_2nd": "立直第二段（打宣言牌）",
    "my_meld": "我鸣完牌（打一张）",
}


def trigger_of(ev: dict, me: int) -> str | None:
    """这一条事件算不算一个决策点，算的话是哪一类。"""
    t = ev.get("type")
    actor = ev.get("actor")
    if t == "tsumo" and actor == me:
        return "self_draw"
    if t == "dahai" and actor != me:
        return "opp_discard"
    if t in ("reach", "reach_accepted") and actor == me:
        return "reach_2nd"
    if t in ("pon", "chi", "daiminkan") and actor == me:
        return "my_meld"
    return None


def normalize_reach(events: list[dict], me: int) -> list[dict]:
    """把牌谱里「我宣言立直」那条改写成 `reach_accepted`。

    标准 mjai host 的做法是：客户端发 `reach`，host 广播 `reach_accepted`，
    客户端从不回看自己那条 `reach`。但引擎的日志是流水账，会记成
    `{"type":"reach","actor":我}`。

    不改的话，`decide` 收到 `reach` 认不出来、回 `none`，而这一步要的是
    「打哪张」——那是 chombo。`run_env.py` 在桥那层改的是同一件事。

    如果牌谱里 `reach` 后面紧跟一条 `reach_accepted`（标准 host 出的牌谱），
    就只改写前一条，后一条原样留着但不会再触发决策。
    """
    out = []
    n = len(events)
    for i, raw in enumerate(events):
        ev = dict(raw)
        if ev.get("type") == "reach" and ev.get("actor") == me:
            nxt = events[i + 1] if i + 1 < n else {}
            if not (nxt.get("type") == "reach_accepted"
                    and nxt.get("actor") == me):
                ev["type"] = "reach_accepted"
        out.append(ev)
    return out
