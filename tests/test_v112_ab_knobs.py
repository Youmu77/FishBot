"""v1.1.2 2×2 A/B 的两个可控旋钮：`Weights.danger_agg` 与
`MeldConfig.threat_n_discards_all`。

    python tests/test_v112_ab_knobs.py

盯住五件事：
1. 默认值：`danger_agg="sum"`、`threat_n_discards_all=True`（行为与现行一致）；
2. 非法 `danger_agg` 在构造时当场炸；
3. 三种聚合公式：max / sum / union（union = 1−Π(1−clamp(v,0,1))）；
4. `threat_n_discards_all` 两态：`feat._opp_view` 与 `meld.opps_from_state` 的
   `n_discards` 都接这个开关（True→n_dahai，False→len(river)）；
5. knobs 出口：`weights.danger_agg` 与 `meld.threat_n_discards_all` 都能
   `parse` 归位并 `apply` 落地。
"""

import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))

import knobs  # noqa: E402

from mjbot import feat, meld, rule  # noqa: E402
from mjbot.meld import MeldConfig  # noqa: E402
from mjbot.rule import Weights, score_option  # noqa: E402
from mjbot.state import GameState  # noqa: E402

ok = 0
fail = 0


def check(label, got, want):
    global ok, fail
    _fb = fail
    if got == want:
        ok += 1
        print(f"  ok   {label}")
    else:
        fail += 1
        print(f"  FAIL {label}\n         得到 {got!r}\n         期望 {want!r}")
    if fail > _fb and "pytest" in sys.modules:
        raise AssertionError(label)


def _raises(fn, exc=ValueError) -> bool:
    try:
        fn()
    except exc:
        return True
    except Exception:  # noqa: BLE001
        return False
    return False


def _msg(fn) -> str:
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        return str(e)
    return ""


# ── 一、默认值 ──────────────────────────────────────────────────


def test_defaults():
    print("\n【默认值】")
    check("Weights().danger_agg 默认 sum", Weights().danger_agg, "sum")
    check("MeldConfig().threat_n_discards_all 默认 True",
          MeldConfig().threat_n_discards_all, True)
    for agg in ("max", "sum", "union"):
        check(f"danger_agg={agg} 可构造", Weights(danger_agg=agg).danger_agg, agg)
    check("replace 不传 danger_agg 保持 sum",
          replace(Weights(), safety=1.0).danger_agg, "sum")
    check("replace 改 danger_agg 生效",
          replace(Weights(), danger_agg="max").danger_agg, "max")
    check("threat_n_discards_all 可 replace 成 False",
          replace(MeldConfig(), threat_n_discards_all=False).threat_n_discards_all,
          False)


# ── 二、非法 danger_agg 当场炸 ─────────────────────────────────


def test_invalid_danger_agg():
    print("\n【非法 danger_agg】")
    for bad in ("median", "SUM", "", None, 1):
        check(f"Weights(danger_agg={bad!r}) 抛 ValueError",
              _raises(lambda bad=bad: Weights(danger_agg=bad)), True)
    check("replace 写入非法值也炸",
          _raises(lambda: replace(Weights(), danger_agg="mean")), True)
    check("报错信息里点名 danger_agg",
          "danger_agg" in _msg(lambda: Weights(danger_agg="median")), True)
    check("非法构造后默认值仍是 sum", Weights().danger_agg, "sum")


# ── 三、三聚合公式 ─────────────────────────────────────────────


def _score_weights(agg: str) -> Weights:
    """打分测试用的权重：只有 safety=1 生效（其余全部清零）。"""
    return Weights(safety=1.0, eff=0.0, value=0.0, struct=0.0, menzu=0.0,
                   yaku=0.0, shanten=0.0, shanten_std=0.0, winrate=0.0,
                   tsumogiri=0.0, keep=0.0, dora=(0.0,) * 16, red=0.0,
                   kind=(0.0,) * 16, kind_n=(0.0,) * 10,
                   suit=(0.0, 0.0, 0.0), danger_agg=agg)


def _option(danger) -> SimpleNamespace:
    return SimpleNamespace(
        effective=0.0, value=0.0, win_p=0.0, shape=0.0, menzu=0.0,
        yaku=0.0, is_drawn=False, n_dora=0, is_red=False, tile_kind=0,
        kind_n=-1, suit=0, tile=0, danger=tuple(danger))


def test_three_aggs():
    print("\n【三聚合公式】")
    o = _option((0.2, 0.4, 0.5))
    check("max：0.2 / 0.4 / 0.5 → max = 0.5",
          round(score_option(o, _score_weights("max")), 12), -0.5)
    check("sum：0.2 + 0.4 + 0.5 = 1.1",
          round(score_option(o, _score_weights("sum")), 12), -1.1)
    want_union = 1.0 - (1.0 - 0.2) * (1.0 - 0.4) * (1.0 - 0.5)
    check("union：1 − (1−0.2)(1−0.4)(1−0.5) = 0.76",
          round(score_option(o, _score_weights("union")), 12),
          round(-want_union, 12))
    w2 = replace(_score_weights("union"), safety=2.0)
    check("union × safety=2 → 扣 1.52",
          round(score_option(o, w2), 12), round(-2.0 * want_union, 12))
    # 默认的 Weights(safety=1 且其它清零)（不传 danger_agg）= sum 口径
    w_def = Weights(safety=1.0, eff=0.0, value=0.0, struct=0.0, menzu=0.0,
                    yaku=0.0, shanten=0.0, shanten_std=0.0, winrate=0.0,
                    tsumogiri=0.0, keep=0.0, dora=(0.0,) * 16, red=0.0,
                    kind=(0.0,) * 16, kind_n=(0.0,) * 10,
                    suit=(0.0, 0.0, 0.0))
    check("默认 danger_agg 走 sum（与显式 sum 同分）",
          round(score_option(o, w_def), 12),
          round(score_option(o, _score_weights("sum")), 12))
    # 单对手：三者相等
    single = (0.3,)
    check("单对手：max / sum / union 三者一致",
          [round(rule._agg_danger(single, a), 12) for a in ("max", "sum", "union")],
          [0.3, 0.3, 0.3])
    # union 的 clamp(v, 0, 1)：上界与下界
    check("union clamp 上界：(1.5, 0.2) → 1.0",
          round(score_option(_option((1.5, 0.2)), _score_weights("union")), 12), -1.0)
    check("union clamp 下界：(−0.2, 0.2) → 0.2",
          round(score_option(_option((-0.2, 0.2)), _score_weights("union")), 12), -0.2)
    check("sum 不 clamp：(1.5, 0.2) → 1.7",
          round(score_option(_option((1.5, 0.2)), _score_weights("sum")), 12), -1.7)
    check("max 不 clamp：(1.5, 0.2) → 1.5",
          round(score_option(_option((1.5, 0.2)), _score_weights("max")), 12), -1.5)
    check("空 danger：三种 agg 都不扣分（得 0.0）",
          [round(score_option(_option(()), _score_weights(a)), 12)
           for a in ("max", "sum", "union")], [0.0, 0.0, 0.0])


# ── 四、threat_n_discards_all 两态 ─────────────────────────────


def _state(n_dahai, river_len):
    """真实 `GameState` 的轻量场景：1 号位打过 n_dahai 张，牌河里只剩 river_len 张。"""
    s = GameState()
    s.me = 0
    s.n_dahai = list(n_dahai)
    for p, k in enumerate(river_len):
        s.river[p] = list(range(1, 1 + k))
    s.discard_hist[1] = [1, 2, 3][:n_dahai[1]]
    s.tsumogiri_hist[1] = [False, False, True][:n_dahai[1]]
    return s


def test_threat_n_discards_all_switch():
    print("\n【threat_n_discards_all：n_discards 两处都接】")
    s = _state(n_dahai=(0, 3, 2, 0), river_len=(0, 1, 0, 0))
    old = meld.current()
    try:
        meld.configure(cfg=replace(old, threat_n_discards_all=True))
        o = feat._opp_view(s, 1)
        check("True：feat._opp_view 的 n_discards = n_dahai = 3（river 只有 1）",
              (o.n_discards, len(o.river)), (3, 1))
        ops = meld.opps_from_state(s)
        check("True：meld.opps_from_state 1 号位 n_discards = 3",
              ops[0].n_discards, 3)
        check("True：meld.opps_from_state 2 号位 n_discards = 2（river 空）",
              ops[1].n_discards, 2)

        meld.configure(cfg=replace(old, threat_n_discards_all=False))
        o2 = feat._opp_view(s, 1)
        check("False：feat._opp_view 的 n_discards = len(river) = 1",
              (o2.n_discards, len(o2.river)), (1, 1))
        ops2 = meld.opps_from_state(s)
        check("False：meld.opps_from_state 1 号位 n_discards = len(river) = 1",
              ops2[0].n_discards, 1)
        check("False：meld.opps_from_state 2 号位 n_discards = len(river) = 0",
              ops2[1].n_discards, 0)

        # 没有 n_dahai 的老式 state：两态都退回 len(river)
        del s.n_dahai
        meld.configure(cfg=replace(old, threat_n_discards_all=True))
        check("无 n_dahai：True 时 feat._opp_view → len(river)=1",
              feat._opp_view(s, 1).n_discards, 1)
        check("无 n_dahai：True 时 meld.opps_from_state → len(river)=1",
              meld.opps_from_state(s)[0].n_discards, 1)
        meld.configure(cfg=replace(old, threat_n_discards_all=False))
        check("无 n_dahai：False 时 feat._opp_view → len(river)=1",
              feat._opp_view(s, 1).n_discards, 1)
        check("无 n_dahai：False 时 meld.opps_from_state → len(river)=1",
              meld.opps_from_state(s)[0].n_discards, 1)
    finally:
        meld.configure(cfg=old)
    check("测试后 meld.current() 恢复原值", meld.current(), old)


# ── 五、knobs 出口 ─────────────────────────────────────────────


def test_knobs_ports():
    print("\n【knobs 出口】")
    check("weights.danger_agg=max 归位",
          knobs.parse("weights.danger_agg=max")[0],
          {"weights": {"danger_agg": "max"}})
    check("rule.danger_agg=union 别名可用",
          knobs.parse("rule.danger_agg=union")[0],
          {"weights": {"danger_agg": "union"}})
    check("裸写 danger_agg=union 归 weights",
          knobs.parse("danger_agg=union")[0],
          {"weights": {"danger_agg": "union"}})
    check("meld.threat_n_discards_all=false 归位",
          knobs.parse("meld.threat_n_discards_all=false")[0],
          {"meld": {"threat_n_discards_all": False}})
    check("裸写 threat_n_discards_all=false 归 meld",
          knobs.parse("threat_n_discards_all=false")[0],
          {"meld": {"threat_n_discards_all": False}})
    check("meld.threat_n_discards_all=true 解析为 True",
          knobs.parse("meld.threat_n_discards_all=true")[0],
          {"meld": {"threat_n_discards_all": True}})
    check("rule.danger_agg=sum 归位",
          knobs.parse("rule.danger_agg=sum")[0],
          {"weights": {"danger_agg": "sum"}})

    old_w, old_m = rule.current(), meld.current()
    try:
        parsed, _raw = knobs.parse(
            "weights.danger_agg=union,meld.threat_n_discards_all=false")
        knobs.apply(parsed)
        check("apply 后 rule.current().danger_agg = union",
              rule.current().danger_agg, "union")
        check("apply 后 meld.current().threat_n_discards_all = False",
              meld.current().threat_n_discards_all, False)
        check("出口写非法值（median）当场炸",
              _raises(lambda: knobs.apply(
                  knobs.parse("weights.danger_agg=median")[0])), True)
        check("非法值不污染当前权重", rule.current().danger_agg, "union")
    finally:
        rule.configure(cfg=old_w)
        meld.configure(cfg=old_m)
    check("测试后 rule.current() 恢复原值", rule.current(), old_w)
    check("测试后 meld.current() 恢复原值", meld.current(), old_m)


def main() -> int:
    test_defaults()
    test_invalid_danger_agg()
    test_three_aggs()
    test_threat_n_discards_all_switch()
    test_knobs_ports()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
