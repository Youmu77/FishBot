"""绝对基线：这套代码**现在**打这么多场是什么水平。

    python tools/check/baseline.py 100      12 个进程并发，100 场约两分半

不是参数组之间的 A/B，是拿来当尺子的绝对数字。改动之前跑一次、之后跑一次，
才知道是变好还是变坏——不然「好像好点了」这种话没法验。

记的是能反映打法的那几项：和率、放铳率、立直率、鸣牌率、顺位、得点，
外加两条自检（引擎判非法、state 对账失败）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "game"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import concurrent.futures as cf
import os
from collections import Counter

from seeds import seeds  # noqa: E402  （步长 37，不能改成连续种子）

import knobs  # noqa: E402  （tools/game，字段名归位和 `quad.py` 共用一份表）
from reward import RANK_PTS  # noqa: E402  （tools/game，顺位分和 duel*.py 共用一份）

#: **六种结局的口径在 `tools/game/outcome.py`**，和 `probe_meld_outcome.py`
#: 共用一份。常量和计数函数一起 import，是为了让「结局叫什么」这里不能另起一套。
#: 2026-12-11 加：原来和成数 `hora`、放铳数 `hora`、流局数 `ryukyoku`，三套
#: 各算各的，而「别人和牌、我没参与」没有任何事件认领——副露局的流局率就是
#: 这么虚高 30 个点的。
from outcome import (DEAL_IN, DRAW, KINDS, LABELS, RON_WIN,  # noqa: E402
                     TSUMO_WIN, count_endings)


def _init(mode: str, overrides: dict | None = None) -> None:
    """按档位配一遍模块开关。**worker 是全新解释器，不配就吃不到。**

    2026-12-08 夜起 `meld` / `riichi` / `scope` 默认全是开的，所以「all」那一档
    其实和什么都不做一样；显式写出来是为了让 `meld-only` / `off` 两档有对照，
    也为了以后有人再动默认值时这里不会跟着悄悄变。

    **`winrate` 也要配。** 它默认开，而且 2026-12-08 夜之后会改三处口径
    （打牌的评分、鸣牌的速度、立直的期望）。不显式关，`off` 档里打牌那一路
    仍然走新口径，和上一轮的 `off` 基线就不是同一个东西了。

    **`overrides`（2026-12-10 05:55 补）**：`--set k=v` 的覆盖项，在按档位配完
    之后按字段名归位到具体配置类。这是 `quad.py` 给不了的口径——那边四家都是
    自己的 bot，改一个参数对手跟着一起变，测到的是相对强弱；这边对手固定是
    SimpleAgent，测到的是绝对表现。

    **2026-12-10 23:3x：归位改成和 `quad.py` 共用 `tools/game/knobs.py`。**
    以前这里维护一份 `if/elif` 链、`quad.py` 另一份，两份不同步过（0.9.139 给
    那边加了 `winrate_names`，这边忘了）。现在 9 个配置类全都认，包括原来两边
    都不认的 `ScopeConfig` / `StyleConfig` / `ValueConfig`。

    **重名字段要写前缀。** 原注释写着「`Weights` 的字段和那四个 dataclass 没有
    重名（已核）」——**那句是错的**，`enabled` 在 7 个类里都有。以前靠
    `if/elif` 的第一顺位静默落给 `MeldConfig`，现在裸写会直接报歧义。
    """
    from mjbot import meld, planner, riichi, scope, value, winrate

    if mode == "all":
        #: **2026-12-10 06:20：`all` 现在含 planner**（用户：「场况层必进基线」）。
        #: 点数是 11,900 还是 25,000、还剩几局——这些本来就该影响激进度，
        #: 当成「还没验证的一层」挂在基线之外，测的就是个不读场况的 bot。
        #: `all-noplan` 旧口径 2026-12-11 已删（`all` 就是唯一基线）。
        meld.configure(enabled=True)
        riichi.configure(enabled=True)
        scope.configure(enabled=True)
        winrate.configure(enabled=True)
        planner.configure(enabled=True)
        #: **2026-12-10 23:4x：`all` 含 value depth 1**（0.9.141 落默认）。
        #: 显式写出来而不是靠默认值——这个档的口径要能一眼看清，别让它跟着
        #: `ValueConfig` 的默认值悄悄变。
        value.reset()
    elif mode == "meld-only":
        meld.configure(enabled=True)
        riichi.configure(enabled=False)
        scope.configure(enabled=False)
        winrate.configure(enabled=False)
        #: `meld-only` 是「只留副露」的老口径，value 属于打牌层，要关。
        value.configure(cfg=value.ValueConfig(enabled=False, deep=False))
    elif mode == "off":
        meld.configure(enabled=False)
        riichi.configure(enabled=False)
        scope.configure(enabled=False)
        winrate.configure(enabled=False)
        #: **这条不能省。** `ValueConfig` 默认翻成开后，`off` 档不显式关就会
        #: 带上 value——而 `off` 是全项目的裁判（「改东西不许动它」），
        #: 默认值一变它就悄悄变了，那对验收是致命的。
        value.configure(cfg=value.ValueConfig(enabled=False, deep=False))
    else:
        raise SystemExit(
            f"未知档位 {mode!r}，可选 all / meld-only / off")

    if not overrides:
        return

    #: 归位和值解析都走 `knobs`（2026-12-10 23:3x）——和 `quad.py` 共用一份表。
    #:
    #: 原来这里自己维护一份 `if/elif` 链，只认 4 个类：`PlanConfig` /
    #: `WinRateConfig` / `ScopeConfig` / `StyleConfig` / `ValueConfig` 全都
    #: 落到「未知参数」上。`ValueConfig` 最隐蔽——报错还算好的，见 `value.py`
    #: 的「性能账单」：`Weights.value` 单独设是无效的，得同时开 `value.enabled`。
    #:
    #: 重名字段现在要写前缀（`enabled` 在 7 个类里都有），裸写会报歧义而不是
    #: 静默改 `MeldConfig`。
    knobs.apply(knobs.parse_pairs(overrides))


def _parse_override(part: str) -> tuple[str, object]:
    """`meld_threshold=4.1` → `("meld_threshold", 4.1)`。

    元组字段用冒号分隔（`tenkei_by_shanten=1.0:1.6:1.5:2.2:2.5:2.5`），和
    `quad.py` 的 `_build` 同一套写法；`true` / `false` 转 bool。
    """
    if "=" not in part:
        raise SystemExit(f"--set 的每一项要是 k=v，给的是 {part!r}")
    k, v = part.split("=", 1)
    k, v = k.strip(), v.strip()
    if ":" in v:
        return k, tuple(float(x) for x in v.split(":"))
    low = v.lower()
    if low in ("true", "false"):
        return k, low == "true"
    try:
        return k, int(v)
    except ValueError:
        return k, float(v)


def work(seed: int) -> dict:
    import run_env

    r = run_env.play_one(seed)
    ev = r["events"]

    kyoku = sum(1 for e in ev if e.get("type") == "end_kyoku")

    #: **一局对一个座位的六种结局**（2026-12-11 加）。六类互斥且穷尽，见
    #: `tools/game/outcome.py` 的模块说明；这里所有结局相关的计数都从它派生，
    #: 不再各算一份。
    #:
    #: 和成 / 自摸 / 放铳 / 流局 四个老字段全部改口径成「局数」而不是「事件数」。
    #: **单和时两者完全相等**（这个引擎和天凤语料都是头跳，不会双响），所以
    #: 历史数字不用重算；真出现双响时新口径才是对的——一个座位一局只有一种结局。
    mine = count_endings(ev, seat=0)
    my_hora = mine[TSUMO_WIN] + mine[RON_WIN]
    my_tsumo_hora = mine[TSUMO_WIN]
    my_deal_in = mine[DEAL_IN]
    my_reach = sum(1 for e in ev if e.get("type") == "reach_accepted"
                   and e.get("actor") == 0)
    my_meld = sum(1 for e in ev if e.get("type") in ("pon", "chi", "daiminkan")
                  and e.get("actor") == 0)
    #: 暗杠 / 加杠单独数：它们 2026-12-08 夜才接进 V，之前是「规则允许就杠」。
    #: 分母用「手里有四张的机会」拿不到，所以这两个是**每局绝对次数**，
    #: 跟人类那 35.3% / 43.8% 不能直接比，只看改动前后自己跟自己的差。
    my_kan = sum(1 for e in ev if e.get("type") in ("ankan", "kakan")
                 and e.get("actor") == 0)
    ryukyoku = mine[DRAW]

    #: **满 n 副露的局数**：按局统计 0 号位这一局最多做出过几个副露。
    #:
    #: 口径是标准的「副露」——吃 / 碰 / 明杠，**暗杠和加杠不算**：加杠是在
    #: 已有的碰上升级，不增加副露数；暗杠手牌不亮。
    #: 分母是总局数（`kyoku`），所以三档可以直接和「摸牌时几副露」的分布比。
    full = [0, 0, 0, 0]
    _cur = 0
    for e in ev:
        t = e.get("type")
        if t == "start_kyoku":
            _cur = 0
        elif t in ("pon", "chi", "daiminkan") and e.get("actor") == 0:
            _cur += 1
        elif t == "end_kyoku":
            for k in (1, 2, 3):
                if _cur >= k:
                    full[k] += 1

    #: 自己每次和牌的**纯和牌点数**——扣掉本场和立直棒。
    #:
    #: `hora` 事件只给 `deltas`（四家实际分数变化），不给点数本身。各家付出的
    #: 总额就是「和牌点数 + 本场」：荣和放铳者多付 300/本，自摸每家多付 100/本、
    #: 三家合计也是 300/本，所以两种和法扣的是同一个数。
    #:
    #: 立直棒不用扣——它是从供托里出的，不进 `deltas` 的负项，和牌者多拿的那部分
    #: 正好等于负项的差值。
    honba = 0
    my_hora_points = 0
    #: **和牌打点按「立直 / 默听 / 副露」拆**（2026-12-11 加）。
    #: 三档互斥，优先级 立直 > 副露 > 默听；**暗杠和加杠不算副露**（手牌不亮、
    #: 番数照算）。口径和 `tools/check/probe_hora_value.py` 的人类侧一致——
    #: 对那一侧用的是 `<AGARI ten=>` 里的纯番符点数，这里是
    #: `−Σ(负项) − 300×本场`，两边都不含本场棒和立直棒。
    hora_by = {"立直": [0, 0], "默听": [0, 0], "副露": [0, 0]}
    _riichi = False
    _melded = 0
    for e in ev:
        t = e.get("type")
        if t == "start_kyoku":
            honba = e.get("honba", 0)
            _riichi = False
            _melded = 0
        elif t == "reach_accepted" and e.get("actor") == 0:
            _riichi = True
        elif t in ("pon", "chi", "daiminkan") and e.get("actor") == 0:
            _melded += 1
        elif t == "hora" and e.get("actor") == 0:
            paid = -sum(d for d in e["deltas"] if d < 0)
            pts = paid - 300 * honba
            my_hora_points += pts
            b = "立直" if _riichi else ("副露" if _melded else "默听")
            hora_by[b][0] += 1
            hora_by[b][1] += pts

    return {
        "seed": seed,
        "score": r["scores"][0],
        "rank": r["ranks"][0],
        "kyoku": kyoku,
        "hora": my_hora,
        "hora_points": my_hora_points,
        #: 和牌打点三档，各拆成「次数 / 点数和」两个键——`main` 的 `tot()` 只认平铺标量。
        **{f"h_{name}_n": hora_by[name][0] for name in hora_by},
        **{f"h_{name}_p": hora_by[name][1] for name in hora_by},
        "tsumo": my_tsumo_hora,
        "deal_in": my_deal_in,
        #: 六类结局的原始计数，`o_` 前缀。`main` 用它们摊开「结局构成」。
        **{f"o_{k}": mine[k] for k in KINDS},
        "reach": my_reach,
        "meld": my_meld,
        "kan": my_kan,
        "ryukyoku": ryukyoku,
        "full1": full[1],
        "full2": full[2],
        "full3": full[3],
        "illegal": r["illegal"],
        "errors": len(r["errors"]),
        "steps": r["steps"],
    }


def _avg(total: float, n: int) -> str:
    """平均值。分母为 0 时给「—」——一次都没和的时候这里不该崩。"""
    return f"{total / n:.0f}" if n else "—"


#: 顺位奖励分从 `tools/game/reward.py` 来（2026-12-11 收拢）。原来这里抄了一份
#: 数字、因为 `duel.py` 在 `tools/tune/` 而本脚本 `sys.path` 只加了 `tools/game`；
#: 现在两边都从 `tools/game/reward.py` 取，漂移风险消除。


def main() -> int:
    args = sys.argv[1:]
    pos: list[str] = []
    overrides: dict = {}
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("--set", "-s"):
            if i + 1 >= len(args):
                raise SystemExit("--set 后面要跟 k=v")
            for part in args[i + 1].split(","):
                if part.strip():
                    k, v = _parse_override(part)
                    overrides[k] = v
            i += 2
        elif a.startswith("--set="):
            for part in a.split("=", 1)[1].split(","):
                if part.strip():
                    k, v = _parse_override(part)
                    overrides[k] = v
            i += 1
        elif a.startswith("-"):
            raise SystemExit(f"未知选项 {a!r}，只支持 --set k=v")
        else:
            pos.append(a)
            i += 1
    n = int(pos[0]) if pos else 100
    mode = pos[1] if len(pos) > 1 else "all"
    base = int(os.environ.get("MJ_SEED_BASE", "9700"))
    step = int(os.environ.get("MJ_SEED_STEP", "37"))
    workers = min(16, os.cpu_count() or 1)
    tail = ""
    if overrides:
        tail = "，覆盖 " + ", ".join(f"{k}={v}" for k, v in overrides.items())
    print(f"{n} 场，种子 {base}+{step}k，{workers} 个进程，模块档位 `{mode}`{tail}……")
    rows: list[dict] = []
    with cf.ProcessPoolExecutor(max_workers=workers, initializer=_init,
                                initargs=(mode, overrides or None)) as ex:
        for part in ex.map(work, seeds(n, base=base, step=step)):
            rows.append(part)

    tot = lambda k: sum(r[k] for r in rows)  # noqa: E731
    kyoku = tot("kyoku") or 1
    print(f"\n{n} 场，{kyoku} 局")
    if overrides:
        #: 把覆盖写进结果里——不然两次输出长得一模一样，事后分不清哪份是哪个配置。
        print("覆盖：" + "、".join(f"`{k}` = {v}" for k, v in overrides.items()))
    print()
    print("| 指标 | 数值 |")
    print("|---|---|")
    print(f"| 和了率 | {tot('hora') / kyoku * 100:.1f}%（{tot('hora')} 次，"
          f"里自摸 {tot('tsumo')}） |")
    print(f"| 平均打点 | {_avg(tot('hora_points'), tot('hora'))} |")
    #: 和牌构成和分档打点。人类侧的同一张表在 `artifacts/hora_value_human.txt`
    #: （`probe_hora_value.py`，16,713 份 / 127,853 次和牌）。
    _hn = sum(tot(f"h_{x}_n") for x in ("立直", "默听", "副露")) or 1
    _row = []
    for _x in ("立直", "默听", "副露"):
        _c, _p = tot(f"h_{_x}_n"), tot(f"h_{_x}_p")
        _row.append(f"{_x} {_c / _hn:.1%}"
                    + (f"（{_p / _c:,.0f} 点）" if _c else ""))
    print(f"| 和牌构成 | {' / '.join(_row)} |")
    print(f"| 放铳率 | {tot('deal_in') / kyoku * 100:.1f}%（{tot('deal_in')} 次） |")
    print(f"| 流局率 | {tot('ryukyoku') / kyoku * 100:.1f}%（{tot('ryukyoku')} 局） |")
    #: **一局对一个座位的六种结局**，互斥、合计恒等于 100%。
    #:
    #: 「横移动」这格通常是最大的（四成上下）：日麻一局只有一个和牌者，另外三家
    #: 里点炮那家是放铳、剩下两家就是横移动。**它以前没有名字**，被并进流局，
    #: 于是「别人老是和牌」被读成「牌山老是摸完」——两种病，处置完全相反。
    _o = [(LABELS[k], tot(f"o_{k}")) for k in KINDS]
    print("| 结局构成 | " + " / ".join(f"{n} {v / kyoku:.1%}" for n, v in _o) + " |")
    print(f"| 立直率 | {tot('reach') / kyoku * 100:.1f}%（{tot('reach')} 次） |")
    print(f"| 鸣牌局均 | {tot('meld') / kyoku:.3f} 次（共 {tot('meld')}） |")
    print(f"| 暗杠+加杠局均 | {tot('kan') / kyoku:.3f} 次（共 {tot('kan')}） |")
    #: 满 n 副露率：这一局做到过 ≥n 个吃/碰/明杠的局数 ÷ 总局数。
    for k in (1, 2, 3):
        print(f"| 满 {k} 副露率 | {tot(f'full{k}') / kyoku * 100:.1f}%"
              f"（{tot(f'full{k}')} 局） |")
    print(f"| 平均顺位 | {sum(r['rank'] for r in rows) / n:.2f} |")
    #: 顺位奖励分从 `tools/game/reward.py` 来（2026-12-11 收拢）——四家和为 0，
    #: 名次越靠后一个身位越便宜。和「平均顺位」是同一组数的两个说法，别各算一份。
    print(f"| 奖励 | {sum(RANK_PTS[r['rank'] - 1] + r['score'] / 1000.0 - 25.0 for r in rows) / n:+.3f} |")
    print(f"| 终局平均点数 | {tot('score') / n:.0f} |")
    print(f"| 平均局数 | {kyoku / n:.1f} |")

    print("\n自检：")
    print(f"- 引擎判非法：{tot('illegal')} 次")
    print(f"- 决策层异常：{tot('errors')} 次")
    #: 六类互斥且穷尽，合计必须等于局数。**这条不是摆设**：上一轮副露局的
    #: 流局率虚高 30 个点，就是因为有一类结局没人认领。数字对不上时先查这里。
    _o_sum = sum(v for _n, v in _o)
    print(f"- 六类结局合计：{_o_sum} 局（对局数 {kyoku}）"
          + ("，相符" if _o_sum == kyoku else "，**不符——有局没被归到任何一类**"))
    print(f"- 顺位分布：{dict(Counter(r['rank'] for r in rows))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
