"""把 mjbot 接到 riichi.dev（RiichiLab）的 WebSocket 游戏服。

    # 1. 到 https://riichi.dev/bots 创建 bot，复制 token（只显示一次）
    $env:MJAI_BOT_TOKEN = "..."
    #    也可以写进项目根的 `_mjai_token.txt`（env 优先）——重启时不用再贴一遍
    python tools/live/riichi_bot.py validate             # 过一次验证（东风战，3 个 tsumogiri）
    python tools/live/riichi_bot.py ranked --games 0     # 过验证之后进排位队列
                                                         # **默认只打 1 场就退出**
                                                         # （看起来像掉线），`0` = 不限场数

    python tools/live/riichi_bot.py --selftest   # 只测 pick_action，不联网

## 三层职责

1. **协议**：WebSocket 文本帧，一条一个 JSON。`request_action` 是**唯一要回应**的事件
   （官方文档原话），其余 `tsumo` / `dahai` / `end_kyoku` 全是信息性的。
2. **状态**：`GameState.apply(ev)` 吃标准 mjai。线上是**掩码视角**（别人手牌 `"?"`），
   `state.py:269` 已经只取 `tehais[me]` 并过滤 `"?"`；`_on_start_game` 自己设 `me`。
3. **决策**：`act.decide(state, [trigger])`——它只看 `events[-1]`（`act.py:58`），
   所以不需要维护整份日志，只留一个触发事件。

## 为什么必须过 `possible_actions` 白名单

`decide()` 返回的动作**必须**在服务端的 `possible_actions` 里，否则 chombo：
四麻亲家 −12,000 / 闲家 −8,000，**会记在 bot 档案上，validation 直接判失败**
（https://riichi.dev/docs/validation）。

本地 `run_env` 跑的是**同一个 riichienv 引擎**（Rust `riichienv-core`，和线上服务器
同一份），所以规则判定应该一致。但线上多一层**序列化**（赤五写作 `5mr`、摸切要
`tsumogiri`），所以这里不赌：先在 `possible_actions` 里找匹配，找不到就兜底。
**宁可摸切/pass，也不赌 chombo。**

## 对账结果（2026-12-12，20 场 / 12,884 次决策）

把本地引擎的 `legal_actions` 转成线上 `possible_actions` 的等价格式，过一遍
`pick_action`：

| 档 | 次数 | 占比 | 说明 |
| --- | --- | --- | --- |
| `exact` | 12,874 | **99.92%** | 原样命中 |
| `kind` | 10 | 0.08% | 全是「想打 `5pr` 但桌上只有 `5p`」 |
| `relaxed` | 0 | 0 | |
| `fallback` | **0** | **0** | **一次都没掉到摸切/pass** |

所以线上行为应该和本地逐位一致，**不会因为序列化差异变成保守打法**。
`kind` 那 10 次发出去的是 `5p`（`possible_actions` 里的准确写法），
协议上合法——`fallback` 才是唯一会改变决策的档，而它没被触发过。

对账脚本用法见 `开发记录.md` 0.9.172：monkey-patch `run_env.pick_action` 旁路统计，
对局仍由原逻辑推进。
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot import meld                             # noqa: E402
from mjbot.act import decide                       # noqa: E402
from mjbot.state import GameState                   # noqa: E402
from mjbot.tiles import to_id                       # noqa: E402

RANKED = "wss://game.riichi.dev/ws/ranked"
VALIDATE = "wss://game.riichi.dev/ws/validate"

#: 这些动作要逐字段比 `pai`（`consumed` 另算）。
_WITH_PAI = frozenset({"dahai", "pon", "daiminkan", "kakan"})
#: 这些要比 `consumed` 的**集合**（顺序在协议里没有语义）。
_WITH_CONSUMED = frozenset({"chi", "pon", "daiminkan", "ankan"})
#: 只有类型就够的（`hora` 官方说服务端自己判自摸还是荣和）。
_TYPE_ONLY = frozenset({"reach", "hora", "none", "ryukyoku"})

#: `pick_action` 能返回的全部档位。`run()` 的计数器必须覆盖它。
#:
#: **2026-12-12 11:49 线上崩过一次**：`stats` 里只写了 `exact/relaxed/fallback/
#: chombo`，漏了 `kind`；第一次落到 `kind` 档（想打 5m、只有 5mr）时
#: `stats[how] += 1` 直接 `KeyError: 'kind'`，进程整个退出、一局没打成。
#: 之前 `--selftest` 测不到——它只验 `pick_action` 的返回值，不经过 `run()` 的
#: 计数器。所以这里把档位提成常量，自测再断言一次「计数器覆盖了全部档位」。
_HOW_TIERS = ("exact", "relaxed", "kind", "fallback")
#: 计数器模板。`chombo` 不是档位，单独加。
_STATS_TEMPLATE = {**dict.fromkeys(_HOW_TIERS, 0), "chombo": 0}


def _match(want: dict, cand: dict, *, strict_tsumo: bool) -> bool:
    """`want` 能不能落到 `cand` 上。`actor` 不参与比——`possible_actions` 里没有它。"""
    ty = want.get("type")
    if ty != cand.get("type"):
        return False
    if ty in _TYPE_ONLY:
        return True
    if ty in _WITH_PAI and want.get("pai") != cand.get("pai"):
        return False
    if ty in _WITH_CONSUMED:
        if sorted(want.get("consumed") or []) != sorted(cand.get("consumed") or []):
            return False
    if ty == "dahai" and strict_tsumo:
        #: `possible_actions` 里同一张牌可能同时有摸切和手切两条；`want` 带了
        #: `tsumogiri` 就要求一致，没带就随便挑一条。
        if want.get("tsumogiri") is not None and cand.get("tsumogiri") is not None:
            return bool(want["tsumogiri"]) == bool(cand["tsumogiri"])
    return True


def _match_kind(want: dict, cand: dict) -> bool:
    """按**牌种类**比，不区分赤五和普通五。只给 `dahai` 用，而且排在最后。

    **为什么需要这一档。** `decide()` 偶尔会说「打 5m」而手里只有 5mr（比如它
    走的是 `tile_kind` 那一维、或者状态里的赤五标记和手牌对不上）。线上
    `possible_actions` 只有 `5mr` 一条，精确比会失败、掉到摸切——**打法比本地保守**。

    **但发出去的一定是 `cand` 里的准确写法**（`5mr`），不是 `want` 的。协议要求
    `pai` 精确到赤五，写错就 chombo（见模块 docstring）。

    **`run_env` 那边为什么不需要这一档**：它的 `pick_action` 最终返回的是引擎的
    `Action` 对象，bot 说「打 5 万」时引擎自己挑一张，所以它按种类比是安全的
    （`run_env.py:119-124`）。线上发字符串，没有这层缓冲。
    """
    if want.get("type") != "dahai" or cand.get("type") != "dahai":
        return False
    a, b = to_id(want.get("pai")), to_id(cand.get("pai"))
    return a is not None and a == b


def pick_action(want: dict, possible: list[dict], seat: int) -> tuple[dict, str]:
    """把 `decide()` 想做的动作落到 `possible_actions` 里。返回 `(动作, 怎么来的)`。

    四档来源，按此顺序试：

    | 档 | 条件 | 发出去的是 |
    | --- | --- | --- |
    | `exact` | `type` / `pai` / `consumed` / `tsumogiri` 全对 | `want` 的准确写法 |
    | `relaxed` | 除 `tsumogiri` 外全对 | `cand` 的写法 |
    | `kind` | `dahai` 且牌种类相同（赤五/普通五互认） | **`cand` 的准确写法** |
    | `fallback` | 都不行 | 摸切第一张合法牌 / `none` |

    **`fallback` 是保命的**：线上 chombo 会记在 bot 档案上、validation 直接判失败，
    宁可打法保守也不能报非法动作。
    """
    want = want or {"type": "none"}
    for cand in possible:
        if _match(want, cand, strict_tsumo=True):
            return _fill(dict(cand), seat), "exact"
    for cand in possible:
        if _match(want, cand, strict_tsumo=False):
            return _fill(dict(cand), seat), "relaxed"
    for cand in possible:
        if _match_kind(want, cand):
            return _fill(dict(cand), seat), "kind"
    #: 兜底：有 `dahai` 就挑第一张合法的；否则 pass。claim 时 `none` 一定在列表里。
    #:
    #: **绝不加 `tsumogiri`。** 文档原话：「Omit `tsumogiri` to allow either legal
    #: match」。加 `true` 等于声明「摸到的正好是这张」，而 `possible_actions` 里那条
    #: 可能是手切，服务端直接判 `not_in_legal_actions` —— 2026-12-12 第一次连
    #: validation 就是这么连吃 5 个 chombo 的。
    for cand in possible:
        if cand.get("type") == "dahai":
            return _fill(dict(cand), seat), "fallback"
    return {"type": "none", "actor": seat}, "fallback"


def _fill(act: dict, seat: int) -> dict:
    act.setdefault("actor", seat)
    act.pop("request_id", None)        # 由调用方统一加，避免脏字段混进匹配
    return act


# ------------------------------------------------------------------ 主循环
async def run(url: str, token: str, *, wait_validation: bool = False) -> int:
    try:
        import websockets
    except ImportError:
        print("缺 websockets：pip install websockets", file=sys.stderr)
        return 2

    hdr = {"Authorization": f"Bearer {token}"}
    st = GameState()
    trigger: dict | None = None
    stats = dict(_STATS_TEMPLATE)
    t_sum = 0.0
    t_max = 0.0
    t_n = 0

    async with websockets.connect(url, additional_headers=hdr,
                                  ping_interval=20, max_size=None) as ws:
        print(f"已连接 {url}")
        while True:
            try:
                msg = json.loads(await ws.recv())
            except Exception as exc:          # noqa: BLE001
                #: `end_game` 之后服务器会主动关连接（官方文档：bot 应断开），
                #: 这里把 ConnectionClosed / EOF 当作「本场结束」，不是故障。
                print(f"  [连接结束] {exc!r}", file=sys.stderr)
                break
            #: **服务器可能发没有 `type` 的消息。** 2026-12-12 09:3x 实测：连上 ranked
            #: 后先来一条 `{"error": ...}`，原实现直接 `st.apply` → `ev["type"]` KeyError，
            #: 连接断在握手后的第一帧。这类消息不是对局事件，不能喂状态机。
            if "type" not in msg:
                print(f"  [非标准消息] {json.dumps(msg, ensure_ascii=False)}",
                      file=sys.stderr)
                if "error" in msg:
                    return 1
                continue
            ty = msg.get("type")

            #: **协议桥：自己那条 `reach` → 合成 `reach_accepted`。**
            #:
            #: riichi.dev 广播自己立直时发的是 `reach`，然后直接要「打哪张宣言牌」；
            #: 而 `decide` 只认 `reach_accepted`（`act.py:85`），收到 `reach` 会掉到
            #: 末尾的 `return {"type": "none"}` → 该打牌没打 → chombo。
            #:
            #: **这不是新问题**：`run_env._translate` 早就这么干了（`:384-390`，
            #: 注释写着「10 场里 3 场撞上」）。两边都是协议桥，`act.py` 保持纯 mjai
            #: 语义。`_synthetic` 标记让 `state._on_reach_accepted` 只设标志、不记分
            #: （引擎在真的 `reach_accepted` 那一步才扣立直棒）。
            if ty == "reach" and msg.get("actor") == (st.me or 0):
                msg = dict(msg)
                msg["type"] = "reach_accepted"
                msg["_synthetic"] = True
                ty = "reach_accepted"

            if ty == "request_action":
                t0 = time.perf_counter()
                try:
                    want = decide(st, [trigger]) if trigger else {"type": "none"}
                except Exception as exc:                       # noqa: BLE001
                    #: 决策层异常**不能**把连接搞挂——那会让后续全部默认动作、
                    #: 甚至断线判失败。降级成 `none`/摸切，把异常吞在本地。
                    print(f"  [decide 异常] {exc!r}  末事件={trigger}", file=sys.stderr)
                    want = {"type": "none"}
                dt = time.perf_counter() - t0
                t_sum += dt
                t_max = max(t_max, dt)
                t_n += 1

                act, how = pick_action(want, msg.get("possible_actions") or [],
                                       st.me or 0)
                stats[how] += 1
                if how != "exact":
                    #: 诊断信息：`trig` 是喂给 `decide` 的那个事件。`want` 是 `none`
                    #: 但 `possible` 里有 `dahai` 的话，说明**轮到自己打牌却没认出来**，
                    #: 要查的就是 `trig` 到底是什么。
                    trig = (f"{trigger.get('type')}@{trigger.get('actor')}"
                            if trigger else "None")
                    ptypes = sorted({c.get("type") for c in (msg.get("possible_actions") or [])})
                    print(f"  [{how}] 想做 {want.get('type')} {want.get('pai', '')}"
                          f" → 实发 {act.get('type')} {act.get('pai', '')}"
                          f"  trig={trig}  poss={ptypes}", file=sys.stderr)
                act["request_id"] = msg.get("request_id")
                await ws.send(json.dumps(act, ensure_ascii=False))
                continue

            if ty == "action_ack":
                if msg.get("status") in ("rejected", "unparseable"):
                    stats["chombo"] += 1
                    print(f"  [chombo] {msg.get('status')} {msg.get('reason')} "
                          f"attempted={msg.get('attempted')}", file=sys.stderr)
                continue

            if ty == "validation_result":
                print(json.dumps(msg, ensure_ascii=False))
                return 0 if msg.get("passed") else 1

            if ty == "end_game":
                #: **riichi.dev 的 ranked 是「一局一连接」**（官方文档原话：服务器发
                #: `end_game` 后 bot 应断开）。原实现 continue 等下一帧，服务器直接
                #: 关连接 → `ConnectionClosedError` 崩在 recv 上。
                #: `validate` 是东风战：先来 `end_game`、**再来** `validation_result`，
                #: 所以那个模式要继续等（`wait_validation=True`）。
                scores = msg.get("scores") or []
                seat = st.me
                rank = (sorted(scores, reverse=True).index(scores[seat]) + 1
                        if seat is not None and seat < len(scores) else None)
                print(f"  本场结束  座位={seat} 名次={rank}  scores={scores}")
                if wait_validation:
                    continue
                break

            #: 其余全是信息性事件：喂状态，并记成下一次决策的触发。
            st.apply(msg)
            trigger = msg

    if t_n:
        print(f"\n决策 {t_n} 次，平均 {t_sum/t_n*1000:.1f} ms、最慢 {t_max*1000:.0f} ms"
              f"（预算：每次 3 s grace + 每局 15 s bank）")
    print("动作来源 " + " ".join(f"{k}={stats[k]}" for k in _HOW_TIERS)
          + f"，chombo={stats['chombo']}")
    return 0 if stats["chombo"] == 0 else 1


# ------------------------------------------------------------------ 自检
def selftest() -> int:
    """`pick_action` 的行为自检——**不联网**，模拟几种 `possible_actions`。"""
    ok = bad = 0

    def check(name, got, want):
        nonlocal ok, bad
        if got == want:
            ok += 1
            print(f"  ok   {name}")
        else:
            bad += 1
            print(f"  FAIL {name}\n       得到 {got}\n       期望 {want}")

    # 典型摸打：三张合法牌
    poss = [{"type": "dahai", "pai": "1m"}, {"type": "dahai", "pai": "3m"},
            {"type": "dahai", "pai": "5p"}, {"type": "reach"}, {"type": "none"}]
    check("原样命中", pick_action({"type": "dahai", "pai": "3m"}, poss, 0),
          ({"type": "dahai", "pai": "3m", "actor": 0}, "exact"))
    check("想做的牌不合法 → 兜底挑第一张合法牌（**不加 tsumogiri**）",
          pick_action({"type": "dahai", "pai": "9s"}, poss, 2),
          ({"type": "dahai", "pai": "1m", "actor": 2}, "fallback"))
    check("立直原样", pick_action({"type": "reach"}, poss, 1),
          ({"type": "reach", "actor": 1}, "exact"))

    # 赤五 vs 普通五：`exact` 档必须精确，不能混
    poss5 = [{"type": "dahai", "pai": "5pr"}, {"type": "dahai", "pai": "5p"}]
    check("赤五和普通五不混", pick_action({"type": "dahai", "pai": "5p"}, poss5, 0),
          ({"type": "dahai", "pai": "5p", "actor": 0}, "exact"))

    # 手里只有赤五、`decide` 却说打普通五 → 按种类落到赤五，发的是准确写法
    only_red = [{"type": "dahai", "pai": "5mr"}]
    check("只有赤五时按种类兜住（发 5mr，不是 5m）",
          pick_action({"type": "dahai", "pai": "5m"}, only_red, 0),
          ({"type": "dahai", "pai": "5mr", "actor": 0}, "kind"))
    # 反之亦然：想打赤五但只有普通五
    only_norm = [{"type": "dahai", "pai": "5m"}]
    check("只有普通五时按种类兜住",
          pick_action({"type": "dahai", "pai": "5mr"}, only_norm, 0),
          ({"type": "dahai", "pai": "5m", "actor": 0}, "kind"))

    # 摸切/手切两条同牌：不带 tsumogiri 时应挑第一条
    dt = [{"type": "dahai", "pai": "7s", "tsumogiri": False},
          {"type": "dahai", "pai": "7s", "tsumogiri": True}]
    check("两条同牌 + 明确要摸切",
          pick_action({"type": "dahai", "pai": "7s", "tsumogiri": True}, dt, 0),
          ({"type": "dahai", "pai": "7s", "tsumogiri": True, "actor": 0}, "exact"))

    # 鸣牌：`consumed` 顺序无语义
    pcut = [{"type": "pon", "pai": "E", "consumed": ["E", "E"]},
            {"type": "chi", "pai": "3m", "consumed": ["1m", "2m"]},
            {"type": "none"}]
    check("吃：consumed 顺序不同也算同一手",
          pick_action({"type": "chi", "pai": "3m", "consumed": ["2m", "1m"]}, pcut, 3),
          ({"type": "chi", "pai": "3m", "consumed": ["1m", "2m"], "actor": 3}, "exact"))
    check("鸣不了就 pass",
          pick_action({"type": "pon", "pai": "S", "consumed": ["S", "S"]}, pcut, 0),
          ({"type": "none", "actor": 0}, "fallback"))

    # 只有 pass 可选时，绝不乱报动作
    check("只有 none", pick_action({"type": "dahai", "pai": "1m"},
                                   [{"type": "none"}], 1),
          ({"type": "none", "actor": 1}, "fallback"))

    # `want` 是空/None 时不能炸
    check("want 为 None", pick_action(None, [{"type": "none"}], 0),
          ({"type": "none", "actor": 0}, "exact"))

    # 计数器必须覆盖 `pick_action` 能返回的全部档位。**这条是 2026-12-12 线上
    # `KeyError: 'kind'` 崩进程之后加的**：`stats` 少写一个键，`stats[how] += 1`
    # 就在落到那一档时炸掉，而 `--selftest` 当时完全不经过 `run()` 的计数器。
    seen = {pick_action(w, p, s)[1] for w, p, s in (
        ({"type": "dahai", "pai": "3m"}, poss, 0),
        ({"type": "dahai", "pai": "9s"}, poss, 2),
        ({"type": "dahai", "pai": "5m"}, only_red, 0),
        ({"type": "pon", "pai": "S", "consumed": ["S", "S"]}, pcut, 0),
    )}
    check("计数器覆盖 pick_action 的全部档位（含 kind）",
          sorted(seen - set(_HOW_TIERS)), [])

    print(f"\n{ok} 通过，{bad} 失败")
    return 0 if bad == 0 else 1


#: 线上每半庄 `meld.speed_weight` 的抽样口径（2026-12-16 19:39 用户定）：
#: 轴 1.6、标准差 0.15 的正态，尾部削平（钳）到 [1.3, 1.9]（两者恰为 ±2σ）。
SPEED_WEIGHT_MEAN = 1.6
SPEED_WEIGHT_SIGMA = 0.15
SPEED_WEIGHT_MIN = 1.3
SPEED_WEIGHT_MAX = 1.9


def _draw_speed_weight(rng: random.Random) -> float:
    """每半庄抽一次 `meld.speed_weight`：N(1.6, 0.15) 尾部钳到 [1.3, 1.9]，保留 3 位小数。"""
    x = rng.gauss(SPEED_WEIGHT_MEAN, SPEED_WEIGHT_SIGMA)
    x = min(SPEED_WEIGHT_MAX, max(SPEED_WEIGHT_MIN, x))
    return round(x, 3)


def main() -> int:
    args = sys.argv[1:]
    if "--selftest" in args:
        return selftest()
    mode = args[0] if args else "validate"
    if mode not in ("validate", "ranked"):
        print("用法：riichi_bot.py [validate|ranked|--selftest] [--games N] [--seed N]",
              file=sys.stderr)
        return 2
    token = os.environ.get("MJAI_BOT_TOKEN", "").strip()
    if not token:
        #: 本地落盘那份（env 优先，这样 CI / 临时会话仍能覆盖掉文件）。
        #: 写文件是为了**上下文压缩之后重启不用再跟人要一次 token**——压缩会把
        #: 对话里的原文挤掉，文件不会。
        _f = ROOT / "_mjai_token.txt"
        if _f.is_file():
            token = _f.read_text(encoding="utf-8").strip()
    if not token:
        print("没有 token：先 set MJAI_BOT_TOKEN=...（Bots 页面复制），"
              "或写进项目根的 _mjai_token.txt", file=sys.stderr)
        return 2
    url = VALIDATE if mode == "validate" else RANKED
    if mode == "validate":
        #: 东风验证战：要等 `validation_result`（`end_game` 之后才来）。
        return asyncio.run(run(url, token, wait_validation=True))
    #: **ranked 是「一局一连接」**，每场重连一次。`--games 0` = 不限场数。
    games = 1
    if "--games" in args:
        games = int(args[args.index("--games") + 1])
    #: 每半庄随机的 `meld.speed_weight`。**只改鸣牌口径**（`meld.py:2473`），
    #: 打牌层不读它——`_speed_weights` 走的是 `plan.speed`，不是这个。
    #: **2026-12-16 19:39 用户定（现行口径）**：轴 **1.6**、σ=0.15 的正态
    #: **N(1.6, 0.15)** 削平到 **[1.3, 1.9]**——1.3 / 1.9 恰为 ±2σ，超出尾部
    #: **钳到边界**（不是重采样、不是截断重归一），再 `round(..., 3)`；轴/默认
    #: 1.6 来自 16 档扫参（`测试报告/lead-2026-12-16-speed_weight-扫描.md`）：
    #: #6~#15 不显著，`MeldConfig.speed_weight` 默认同步改为 1.6。
    #: 这取代了 2026-12-16 早些时候的均匀分布（uniform）基线公式——待办 13 原写的
    #: `[max(0.9, 0.85*baseline), min(1.9, 1.3*baseline)]` 已被用户 19:39 新指令取代。
    #: 保留 `MJ_SPEED_JITTER` 开关（0/off/false/no 关）与 `--seed` 复现。
    #: 历史：0.10.6 起的基线是均匀分布 1.10~1.60（更早为 1.35~1.80），现已作废。
    jitter = os.environ.get("MJ_SPEED_JITTER", "1").strip().lower() not in (
        "0", "off", "false", "no")
    seed = None
    if "--seed" in args:
        seed = int(args[args.index("--seed") + 1])
    #: `--seed` 给了就整条序列可复现（线上日志能反查「那场为什么那么凶」）。
    #: 不给则用系统熵——线上每半庄一个独立抽签。
    rng = random.Random(seed)
    rc = 0
    n = 0
    while games <= 0 or n < games:
        n += 1
        if jitter:
            #: 每半庄重设一次，不按局——同一半庄内风格一致，局与局之间不可比。
            meld.configure(speed_weight=_draw_speed_weight(rng))
        label = "不限场数" if games <= 0 else f"共 {games} 场"
        print(f"\n=== 第 {n} 场（{label}）"
              f"speed_weight={meld.current().speed_weight:.3f} ===")
        rc = asyncio.run(run(url, token))
        if rc != 0:
            print(f"  第 {n} 场异常退出（rc={rc}），停止。", file=sys.stderr)
            break
    return rc


if __name__ == "__main__":
    sys.exit(main())
