"""牌种分档：`tile_kind` 的 15 档怎么分、`Weights.kind` 怎么用。

要盯住的三件事：

    1. 分档对不对——尤其是**自风 / 场风 / 连风**，这三种要靠风向才分得开，
       算错了不会报错，只会让 bot 把该留的牌推出去
    2. 权重表是一张**定长表**，短了会在打分时被悄悄跳过
    3. 赤五**不占独立档**：它和普通五是同一个种类 id，值不值钱归 `is_red` 管

    python tests/test_kind.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjbot.feat import extract
from mjbot.rule import (DEFAULT_KIND_WEIGHTS, KIND_NAMES, N_GAPS, N_KINDS,
                        DiscardOption, Weights, is_terminal_or_honor,
                        score_option, tile_kind)
from mjbot.state import GameState
from mjbot.tiles import to_id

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


def raises(fn):
    """跑一下，返回异常类型名；没抛就返回 None。"""
    try:
        fn()
    except Exception as e:                      # noqa: BLE001 - 测试要的是类型
        return type(e).__name__
    return None


def fresh(tehai, bakaze="E", oya=0, me=0, dora_marker="1p"):
    s = GameState()
    s.apply({"type": "start_game", "id": me})
    s.apply({
        "type": "start_kyoku", "bakaze": bakaze, "kyoku": 1, "honba": 0,
        "kyotaku": 0, "oya": oya, "dora_marker": dora_marker,
        "scores": [25000] * 4,
        "tehais": [tehai if i == me else ["?"] * 13 for i in range(4)],
    })
    return s


def opt(tile, kind=0, eff=10, drawn=False, is_red=False):
    return DiscardOption(tile=tile, shanten=1, effective=eff,
                         is_drawn=drawn, tile_kind=kind, is_red=is_red)


# ── 一、数牌：1~9 ────────────────────────────────────────────────


def test_number_tiles():
    print("\n【数牌：id 决定档位，和花色无关】")
    for base, name in ((0, "万"), (9, "筒"), (18, "索")):
        got = [tile_kind(base + i) for i in range(9)]
        check(f"{name}子 1~9", got, [1, 2, 3, 4, 5, 6, 7, 8, 9])
    check("9 万是 9 档", tile_kind(to_id("9m")), 9)
    check("1 索是 1 档", tile_kind(to_id("1s")), 1)
    check("5 筒是 5 档", tile_kind(to_id("5p")), 5)


# ── 二、风牌：靠风向才分得开 ────────────────────────────────────


def test_winds():
    print("\n【风牌：客风 11 / 自风 12 / 场风 13 / 连风 14】")
    E, S, W, N = (to_id(x) for x in ("E", "S", "W", "N"))
    # 东一局，自己坐南家：自风 = 南，场风 = 东
    seat, rnd = S, E
    check("东（场风）→ 13", tile_kind(E, seat, rnd), 13)
    check("南（自风）→ 12", tile_kind(S, seat, rnd), 12)
    check("西（都不是）→ 11", tile_kind(W, seat, rnd), 11)
    check("北（都不是）→ 11", tile_kind(N, seat, rnd), 11)

    # 东一局，自己坐东家：自风 == 场风 == 东 → 连风
    check("东坐东一（连风）→ 14", tile_kind(E, E, E), 14)
    check("连风时南仍是客风", tile_kind(S, E, E), 11)

    # 南风局，自己坐东家：自风 = 东，场风 = 南
    E2, S2 = E, S
    check("南风局东家：东（自风）→ 12", tile_kind(E2, E2, S2), 12)
    check("南风局东家：南（场风）→ 13", tile_kind(S2, E2, S2), 13)

    print("  ——不给风向时一律按客风，那是兜底路径的降级——")
    check("不给风向：东 → 11", tile_kind(E), 11)
    check("只给自风：南 → 12", tile_kind(S, S, None), 12)
    check("只给场风：东 → 13", tile_kind(E, None, E), 13)


# ── 三、三元牌 ──────────────────────────────────────────────────


def test_triplets():
    print("\n【三元牌一律 15】")
    for name in ("P", "F", "C"):
        check(f"{name} → 15", tile_kind(to_id(name)), 15)


# ── 四、赤五不占独立档 ──────────────────────────────────────────


def test_red_shares_kind():
    print("\n【赤五和普通五是同一档】")
    check("5m 是 5 档", tile_kind(to_id("5m")), 5)
    check("赤五的 tile id 也是 5m 的", to_id("5mr"), to_id("5m"))
    check("所以档位一样", tile_kind(to_id("5mr")), tile_kind(to_id("5m")))
    # 值和不好扔是两件事，各走各的权重
    plain = opt(to_id("5m"), kind=5)
    red = opt(to_id("5m"), kind=5, is_red=True)
    check("赤五比普通五更该留（red 那一项）",
          round(score_option(red) - score_option(plain), 6), Weights().red)


# ── 五、权重表 ──────────────────────────────────────────────────


def test_weight_table():
    print("\n【权重表：定长 16 格，1~9 / 11~15 有值】")
    check("长度", len(DEFAULT_KIND_WEIGHTS), N_KINDS)
    check("N_KINDS", N_KINDS, 16)
    check("下标 0（未分类）是 0", DEFAULT_KIND_WEIGHTS[0], 0.0)
    check("下标 10 空着", DEFAULT_KIND_WEIGHTS[10], 0.0)

    print("  ——标定后的形状（不钉具体数字，重标一次不会挂）——")
    w = DEFAULT_KIND_WEIGHTS
    check("客风是数牌字牌里最高的一档", max(w), w[11])
    check("一和九都在 0.5 以上", all(w[k] >= 0.5 for k in (1, 9)), True)
    check("中张（四五六）都是负的", all(w[k] < 0 for k in (4, 5, 6)), True)
    check("连风是负的（有役，且四喜/混一色潜力）", w[14] < 0, True)
    check("三元低于一（役牌该留）", w[15] < w[1], True)

    print("  ——档名覆盖所有有值的档——")
    used = [k for k in range(N_KINDS) if k not in (0, 10)]
    check("档名数量和实际档位一致", sorted(KIND_NAMES), used)


def test_weight_validation():
    print("\n【权重表挡错】")
    check("表短了",
          raises(lambda: Weights(kind=(0.0,) * 15)), "ValueError")
    check("表长了",
          raises(lambda: Weights(kind=(0.0,) * 17)), "ValueError")
    bad = list(DEFAULT_KIND_WEIGHTS)
    bad[11] = float("nan")
    check("表里有 nan", raises(lambda: Weights(kind=tuple(bad))), "ValueError")
    bad2 = list(DEFAULT_KIND_WEIGHTS)
    bad2[3] = "2.0"
    check("表里有非数字", raises(lambda: Weights(kind=tuple(bad2))), "TypeError")
    check("默认表本身合法", Weights().kind, DEFAULT_KIND_WEIGHTS)


# ── 六、打分 ────────────────────────────────────────────────────


def test_scoring():
    print("\n【打分：查表，查不到就不加分】")
    #: `shanten` / `shanten_std` 清零：这一节只测牌种表，而 2026-12-13 起
    #: `Weights()` 默认带 `shanten=2.0`，会把 `opt()` 的 `shanten=1` 扣成 −2.0。
    w = Weights(shanten=0.0, shanten_std=0.0)
    check("客风比幺九更该扔", w.kind[11] > w.kind[1], True)
    check("幺九比中张更该扔", w.kind[1] > w.kind[5], True)
    check("中张是负的（宁可留）", w.kind[4] < 0, True)

    base = w.eff * 10
    check("档 0 不加分", score_option(opt(0, kind=0), w), base)
    check("档 11 加自己那一格", score_option(opt(27, kind=11), w), base + w.kind[11])
    check("档 5 加自己那一格", score_option(opt(4, kind=5), w), base + w.kind[5])
    check("越界档跳过不炸", score_option(opt(0, kind=99), w), base)

    print("  ——同一手牌，档位不同分数就不同——")
    a = opt(to_id("1m"), kind=1, eff=10)
    b = opt(to_id("5m"), kind=5, eff=10)
    check("幺九比中张就高这么些",
          round(score_option(a) - score_option(b), 6),
          round(w.kind[1] - w.kind[5], 6))


def test_pure_eff():
    print("\n【is_pure_eff：表全 0 才算纯牌效】")
    #: `menzu=0.0` 显式写：它默认 1.8285，是 2026-12-12 才补进 `is_pure_eff`
    #: 的第三项（0.9.203 第 1 条）。少写它，「全零」其实不纯。
    #: `shanten` / `shanten_std` / `pool_k` 同理（2026-12-13）——前两项默认
    #: 2.0 / 0.3，漏写会让「全零」当场变不纯。
    zero = dict(eff=1.0, tsumogiri=0.0, dora=(0.0,) * N_KINDS, red=0.0,
                safety=0.0,
                struct=0.0, yaku=0.0, menzu=0.0, kind=(0.0,) * N_KINDS,
                kind_n=(0.0,) * N_GAPS, shanten=0.0, shanten_std=0.0, pool_k=0)
    check("全零 → 纯", Weights(**zero).is_pure_eff(), True)
    one = dict(zero)
    table = list(zero["kind"])
    table[11] = 0.5
    one["kind"] = tuple(table)
    check("有一格非零 → 不纯", Weights(**one).is_pure_eff(), False)
    check("只开了 red 也不算纯",
          Weights(eff=1.0, tsumogiri=0.0, dora=(0.0,) * N_KINDS,
                  red=-3.0, safety=0.0,
                  menzu=0.0, kind=(0.0,) * N_KINDS,
                  kind_n=(0.0,) * N_GAPS).is_pure_eff(), False)
    check("开了 safety 也不算纯（危险度也是分数的一部分）",
          Weights(eff=1.0, tsumogiri=0.0, dora=(0.0,) * N_KINDS,
                  red=0.0, safety=3.0,
                  menzu=0.0, kind=(0.0,) * N_KINDS,
                  kind_n=(0.0,) * N_GAPS).is_pure_eff(), False)
    #: 0.9.203 第 1 条：`menzu` / `value` / `keep` 原来漏在 `is_pure_eff` 外面。
    check("menzu 非 0 → 不纯",
          Weights(**{**zero, "menzu": 1.8285}).is_pure_eff(), False)
    check("value 非 0 → 不纯",
          Weights(**{**zero, "value": 1.4}).is_pure_eff(), False)
    check("keep 非 0 → 不纯",
          Weights(**{**zero, "keep": 1.0}).is_pure_eff(), False)


# ── 七、端到端：特征层填的档位对不对 ────────────────────────────


def test_options_carry_kind():
    print("\n【特征层：候选上带的档位要看风向】")
    # 东一局，自己坐南家：东是场风（13），南是自风（12），西是客风（11）
    s = fresh(["E", "S", "W", "1m", "2m", "3m", "4p", "5p", "6p",
               "2s", "3s", "4s", "9s"], bakaze="E", oya=0, me=1)
    s.apply({"type": "tsumo", "actor": 1, "pai": "3p"})
    f = extract(s)
    by_tile = {}
    for o in f.self.options:
        by_tile.setdefault(o.tile, o.tile_kind)
    check("东（场风）", by_tile.get(to_id("E")), 13)
    check("南（自风）", by_tile.get(to_id("S")), 12)
    check("西（客风）", by_tile.get(to_id("W")), 11)
    check("9s 是 9 档", by_tile.get(to_id("9s")), 9)

    print("  ——坐东家打东一局：自风场风重合，是连风——")
    s2 = fresh(["E", "S", "W", "1m", "2m", "3m", "4p", "5p", "6p",
                "2s", "3s", "4s", "9s"], bakaze="E", oya=0, me=0)
    s2.apply({"type": "tsumo", "actor": 0, "pai": "3p"})
    f2 = extract(s2)
    kinds2 = {o.tile: o.tile_kind for o in f2.self.options}
    check("东（连风）", kinds2.get(to_id("E")), 14)
    check("南（客风）", kinds2.get(to_id("S")), 11)


def test_kind_still_flags_terminal():
    print("\n【旧的二分没有消失，只是不再驱动权重】")
    check("1m 仍是幺九", is_terminal_or_honor(to_id("1m")), True)
    check("9s 仍是幺九", is_terminal_or_honor(to_id("9s")), True)
    check("5p 不是", is_terminal_or_honor(to_id("5p")), False)
    check("东仍是字牌", is_terminal_or_honor(to_id("E")), True)
    check("中仍是字牌", is_terminal_or_honor(to_id("C")), True)
    print("  ——但 4/5/6 有负权重，这是新的：幺九字牌的二分装不下它——")
    check("5p 的档位有权重", Weights().kind[5] != 0, True)


if __name__ == "__main__":
    test_number_tiles()
    test_winds()
    test_triplets()
    test_red_shares_kind()
    test_weight_table()
    test_weight_validation()
    test_scoring()
    test_pure_eff()
    test_options_carry_kind()
    test_kind_still_flags_terminal()
    print(f"\n{ok + fail} 项：{ok} 通过，{fail} 失败")
    sys.exit(0 if fail == 0 else 1)
