#!/usr/bin/env python3
"""把一手具体的牌例喂进鸣牌判据，逐个因子打印 V 的构成。

    python tools/check/probe_case.py                    # 跑下面这个默认牌例三档场况
    python tools/check/probe_case.py --scan             # 扫自家点数

**任意牌例**（不带参数时保持默认牌例，行为不变）：

    python tools/check/probe_case.py \
        --hand "1m 1m 7m 9m 5p 5pr 5p 8s 8s S S F F" \
        --tile 1m --marker 2m --kyoku 2 --turn 6 --scores "25000 25000 25000 25000"

- `--hand`：**当前门前手牌**，空格分隔；字牌用 `E S W N` + `F C P`（发中白），
  赤宝牌写 `5mr / 5pr / 5sr`。有几组副露就少几张（`13 − 3×副露数`）——
  **不用把被鸣走的牌补回手里**。
- `--tile`：别人刚打出的那张（默认 `F` = 发）。
- `--marker`：**宝牌指示牌**，不是宝牌本身（默认 `P` = 白，宝牌所以是发）。
- `--kyoku` / `--bakaze` / `--oya`：局数 / 场风（`E S W N`）/ 自亲座位。
  默认南场、自家自亲。
- `--honba` / `--kyotaku`：本场 / 供托。
- `--from`：**这张牌是谁打的**（`0~3`，默认 `2` = 对家）。自家恒为 0，所以
  上家是 3、下家是 1。
- `--turn` / `--scores` / `--no-rivers`：巡目、四家点数、清空牌河。
- `--rivers`：自定义牌河，用 `|` 切**四段**（座位 `0~3`），空段 = 空河：
  `--rivers "|1m 4p|5s|2m 7s"`。
- `--meld`：**已经鸣好的副露**，可给多次。格式 `kind:target:pai[:used+used]`，
  `kind` ∈ `chi / pon / daiminkan / ankan / kakan`；`target` 是**被鸣那家的
  座位**（暗杠 / 加杠写 `-`）；吃的第四段必须写用掉的另外两张：

      --meld "chi:3:2m:3m+4m"    # 吃上家的 2m，用掉手里 3m 4m
      --meld "pon:2:F"           # 碰对家的发
      --meld "ankan:-:5p"        # 暗杠 5p

  被鸣那张进 `all_discards[target]`、**不进** `river[target]`，和
  `GameState._take_from_river`（`state.py:385-390`）的语义一致——**现物和振听
  照常算得对**，不用另立一套。

**东场 + 上家打牌 + 已经有一组副露**的完整例子：

    python tools/check/probe_case.py \
        --hand "2p 3p 4p 6p 6p 3s 4s 4s 5m 6m" \
        --tile 2m --marker 7p --bakaze E --kyoku 4 --oya 3 --turn 11 \
        --scores "31800 23200 14900 30100" --from 3 --rivers "|||" \
        --meld "chi:3:2m:3m+4m"

## 默认牌例

南一局、自亲、4 巡、**宝牌是发**（指示牌白）：

    点数为 [11900, 30700, 28500, 28900]
    手牌   1p 1p 9p 9p 2s 2s 东 东 北 北 发 发 中      （13 张，还没摸）
    对家打发，问：碰不碰？

手牌是**六对 + 一张中**，七对子听牌（`shanten = 0`）。碰发等于从七对子路线
跳到「役牌刻子」；而且**打出去的那张发也是宝牌**，碰它等于把宝牌从 2 张凑到 3 张。

## 为什么要这个工具

`MeldDecision.reasons` 只给一行 `V=…`，看不出是哪一项在推。这里的输出把
`speed / points / safety / route_cost / penalty / tenkei` 六项分开列，
每一行都标上乘的是哪个权重——判「是不是场况把速度抬上去了」时只能这样看。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mjbot import act, meld, planner            # noqa: E402
from mjbot.state import GameState               # noqa: E402
from mjbot.tiles import is_red, name_of, to_id          # noqa: E402

#: 那 13 张。`E`/`S`/`W`/`N` 是东南西北，`F`=发、`C`=中、`P`=白。
HAND = ["1p", "1p", "9p", "9p", "2s", "2s",
        "E", "E", "N", "N", "F", "F", "C"]


def build(scores=(11900, 30700, 28500, 28900), turn: int = 4,
          rivers=((1, ["1m", "4p"]), (2, ["5s"]), (3, ["2m", "7s"])),
          hand=None, marker: str = "P", kyoku: int = 1,
          bakaze: str = "S", oya: int = 0, honba: int = 0, kyotaku: int = 0,
          melds=()):
    """摆到「`bakaze` `kyoku` 局、第 `turn` 巡、别人刚打完一张」的那一刻。

    `hand` / `marker` / `kyoku` / `bakaze` / `oya` / `honba` / `kyotaku` 都可覆盖，
    `melds` 是**已经鸣好的副露**（形如 `(被鸣那家的座位 或 None, meld dict)`，
    dict 用 `_parse_meld` 造）。默认仍是七对子牌例、南场、自家自亲。

    `melds` 把那张牌从 `river[target]` 移走、但留在 `all_discards[target]`——
    和 `GameState._take_from_river` 的语义一致（`:385-390`）。所以**被鸣的那张
    仍算被鸣那家的现物**，不用另写一套。
    """
    st = GameState()
    st.me = 0
    st.apply({
        "type": "start_kyoku",
        "bakaze": bakaze, "kyoku": kyoku, "honba": honba,
        "kyotaku": kyotaku, "oya": oya,
        "scores": list(scores),
        #: **宝牌是「发」**（用户 2026-12-10 06:20 纠正）。宝牌指示牌是**白**
        #: （`P`）——白 → 发 → 中 → 白，所以指示牌「白」的下一张是「发」。
        #: 手牌里 `发发` 是那两张宝牌，`中` 只是普通牌。
        "dora_marker": marker,
        "tehais": [hand or HAND, ["?"] * 13, ["?"] * 13, ["?"] * 13],
    })
    st.turn = turn
    #: 四家一共摸过 4 × turn 张。`wall_left` 靠它算，`_meld_prepare` 会读。
    st.n_tsumo = 4 * turn
    for seat, tiles in rivers:
        for x in tiles:
            t = to_id(x)
            st.river[seat].append(t)
            st.all_discards[seat].add(t)
    #: 已鸣的副露。语义照 `GameState._take_from_river`：牌河里移走、
    #: `all_discards` 留着——被鸣的那张**仍算那家的现物**，振听也照常。
    for target, m in melds:
        st.melds[0].append(m)
        if target is None:
            continue
        tile = m["pai"]
        st.all_discards[target].add(tile)
        try:
            st.river[target].remove(tile)
        except ValueError:
            pass
    return st


#: `--meld` 的写法说明，报错时原样打出来。
_MELD_SYNTAX = ("kind:target:pai[:used+used]，kind 五选一 "
                "（chi / pon / daiminkan / ankan / kakan）")


def _parse_meld(spec: str) -> tuple[int | None, dict]:
    """`chi:3:2m:3m+4m` → `(3, meld dict)`，交给 `build(melds=...)`。

    * `kind`：`chi` / `pon` / `daiminkan` / `ankan` / `kakan`
    * `target`：**被鸣那家的座位** `0~3`（自家恒为 0，所以上家是 3、对家 2、下家 1）；
      暗杠 / 加杠是自家操作，写 `-`
    * `pai`：**被鸣的那一张**，可写赤（`5mr`）
    * 第四段：吃必须写用掉的另外两张（`3m+4m`），碰 / 大明杠 / 暗杠可省

    造出来的 dict 和 `GameState._take_meld`（`state.py:425-427`）同构：`tiles` 的
    第一张是被鸣的那张、带 `open` / `kind` / `n_red`；另外多存 `target` / `pai`
    两个字段——**算现物要靠它们**（被鸣的牌进 `all_discards` 但不进 `river`）。

    加杠的 `n_red` 只数「新加那张」，不复核之前碰组里有没有赤：手搓牌例时那点
    差别不影响 V 的符号。
    """
    parts = spec.split(":")
    if len(parts) < 3:
        raise SystemExit(f"--meld 要 {_MELD_SYNTAX}，给的是 {spec!r}")
    kind, target_s, pai_s = (p.strip() for p in parts[:3])
    used_s = parts[3].strip() if len(parts) > 3 else ""
    used_names = [x.strip() for x in used_s.split("+") if x.strip()] if used_s else []

    tile = to_id(pai_s)
    if tile is None:
        raise SystemExit(f"--meld 的牌认不出来：{pai_s!r}")

    if target_s == "-":
        target = None
    else:
        target = int(target_s)
        if not 0 <= target <= 3:
            raise SystemExit(f"--meld 的 target 要 0~3 或 -，给的是 {target_s!r}")

    used = [to_id(x) for x in used_names]
    if kind == "chi":
        if len(used) != 2:
            raise SystemExit('吃要写清用掉的另外两张，例如 --meld "chi:3:2m:3m+4m"')
        tiles = [tile] + used
    elif kind == "pon":
        tiles = [tile, tile, tile]
    elif kind == "daiminkan":
        tiles = [tile, tile, tile, tile]
    elif kind in ("ankan", "kakan"):
        if target is not None:
            raise SystemExit(f"{kind} 是自家操作，target 要写 -")
        tiles = [tile, tile, tile, tile]
    else:
        raise SystemExit(f"不认识的 meld kind {kind!r}，只有 "
                         "chi / pon / daiminkan / ankan / kakan")

    n_red = ((1 if is_red(pai_s) else 0)
             + sum(1 for x in used_names if is_red(x)))
    return target, {"tiles": tiles, "open": kind != "ankan", "kind": kind,
                    "n_red": n_red, "target": target, "pai": tile}


def _route_breakdown(ctx, cfg) -> str:
    """把 `route_cost` 拆成因子串。**只读，不改**——和 `meld.route_cost` 同序。"""
    table = cfg.route_cost_by_count
    idx = min(max(int(ctx.n_melds), 0), len(table) - 1)
    parts = [f"by_count[{idx}]={table[idx]:.2f}"]
    prog = cfg.route_cost_progress
    if ctx.shanten_before is not None and prog:
        pi = min(max(int(ctx.shanten_before), 0), len(prog) - 1)
        parts.append(f"progress[{pi}]={prog[pi]:.2f}")
    if cfg.route_decay_per_turn != 1.0:
        parts.append(f"decay^{ctx.turn}={cfg.route_decay_per_turn ** max(0, ctx.turn):.3f}")
    #: 系数 0 时这一项恒等（`meld.route_cost` 里也是乘 1），不打——2026-12-11 起
    #: 默认就是 0，打 `(1+1.00×0.00)` 会让人以为它还在参与。那份成本已经并进
    #: `by_count[0] = 2.7`（原 2.0 × 1.35），见 `开发记录.md` 0.9.164。
    if cfg.route_cost_han_weight:
        parts.append(f"(1+{ctx.lost_han:.2f}×{cfg.route_cost_han_weight})")
    if cfg.open_han_weight and ctx.open_han > 0:
        parts.append(f"/(1+{ctx.open_han:.2f}×{cfg.open_han_weight})")
    if ctx.has_yaku_after:
        parts.append(f"/(1+{ctx.dora}×{cfg.route_cost_dora_relief})")
    return " × ".join(parts)


def show(st: GameState, tile: int, target: int) -> None:
    counts = st.my_counts()
    cap: list = []
    orig = act.should_meld

    def spy(v, ctx, cfg, level):
        d = orig(v, ctx, cfg, level)
        cap.append((v, ctx, cfg, level, d))
        return d

    act.should_meld = spy
    try:
        res = act._try_meld(st, tile, target)
    finally:
        act.should_meld = orig

    print(f"\n手牌 {' '.join(name_of(t) for t in sorted(st.hand))}")
    print(f"打出的牌 **{name_of(tile)}**（第 {target} 家），自家 turn={st.turn}、"
          f"n_melds={len(st.melds[0])}、need={st.need}")
    print(f"场况：{st.bakaze}{st.kyoku}局 自亲={st.oya == 0} "
          f"点数={st.scores}")

    if res is None:
        print("\n**不鸣**（`_try_meld` 返回 None）")
        if not cap:
            print("（连 `should_meld` 都没调到——被形态筛或打牌选择挡在前面）")
    else:
        #: 2026-12-11 18:4x 修：`res["pai"]` 是**被鸣的那张**（`act._try_meld` 三个
        #: return 都用 `tile`），不是「鸣完打的牌」——那个在 `state.pending_discard`。
        #: 原来印成「鸣完打 2m」，而 2m 正是别人刚打出来、被我们吃掉的那张。
        print(f"\n决策：**{res['type']}** 鸣 {name_of(tile)}"
              + (f"，用 {' '.join(res['consumed'])}" if res.get("consumed") else ""))
        if st.pending_discard is not None:
            print(f"鸣完打 **{name_of(st.pending_discard)}**")
        #: **食替**：吃 234 禁打 2/5、吃 345 禁打 3/6…… 这一条经常是
        #: 「吃了反而退向听」的真正原因——唯一能保住结构的弃牌被禁掉了。
        #: 2026-12-11 19:0x 加：用户看一个 `shanten 0→1` 的牌例时先想到了这个，
        #: 确实就是它（吃 2p3p4p → 禁 2p/5p，而 2p 正是那手唯一该打的孤张）。
        if res.get("type") == "chi":
            _tiles = ([to_id(res["pai"])]
                      + [to_id(x) for x in res.get("consumed") or []])
            _ban = meld.forbidden_after({"kind": "chi", "tiles": _tiles})
            if _ban:
                print(f"食替禁打：**{' '.join(sorted(name_of(x) for x in _ban))}**")

    for v, ctx, cfg, level, d in cap:
        print("\n---")
        print(f"`_MeldTry`：shanten {ctx.shanten_before}→{ctx.shanten_after}，"
              f"eff_before={ctx.eff_before}，lost_han={ctx.lost_han:.2f}，"
              f"open_han={ctx.open_han:.2f}，dora={ctx.dora}，"
              f"han_after={ctx.han_after}，target_han={ctx.target_han}")
        print(f"\n权重：speed={cfg.speed_weight:.3f}　points={cfg.points_weight:.3f}　"
              f"safety={cfg.safety_weight:.3f}（门槛 {cfg.meld_threshold_by_count[min(max(0, ctx.n_melds), len(cfg.meld_threshold_by_count) - 1)]}）")
        cost = 0.0 if ctx.route_free else meld.route_cost(
            ctx.n_melds, ctx.turn, cfg,
            dora=ctx.dora, lost_han=ctx.lost_han, open_han=ctx.open_han,
            shanten=ctx.shanten_before, has_yaku=ctx.has_yaku_after,
            stress=ctx.stress)
        pen = cfg.defend_penalty * max(0.0, min(1.0, level))
        tk = (meld.tenkei_gain(
                  ctx.shanten_before, ctx.turn, cfg,
                  stress=ctx.stress,
                  advanced=(ctx.shanten_after is None
                            or ctx.shanten_before is None
                            or ctx.shanten_after < ctx.shanten_before),
                  before_tenpai=(ctx.shanten_before is None
                                 or ctx.shanten_before > 0))
              * cfg.speed_weight
              if ctx.meld_kind in ("pon", "chi") else 0.0)
        sp = v.d_speed * cfg.speed_weight
        pt = v.d_points / cfg.points_per_unit * cfg.points_weight
        sf = v.d_safety * cfg.safety_weight
        print("\n| 项 | 原值 | 乘权重后 |")
        print("|---|---|---|")
        print(f"| `d_speed` | {v.d_speed:+.3f} | **{sp:+.3f}** |")
        print(f"| `d_points` | {v.d_points:+.0f} 点 | **{pt:+.3f}** |")
        print(f"| `d_safety` | {v.d_safety:+.3f} | **{sf:+.3f}** |")
        print(f"| `route_cost` | — | **−{cost:.3f}** |")
        if ctx.meld_kind == "chi":
            print(f"| `chi_penalty` | — | **−{cfg.chi_penalty:.3f}** |")
        print(f"| `defend_penalty`（档位 {level:.2f}） | — | **−{pen:.3f}** |")
        print(f"| `tenkei` | — | **{tk:+.3f}** |")
        print(f"\n`route_cost` = {_route_breakdown(ctx, cfg)}")
        #: 2026-12-11 18:4x 修：`chi_penalty` 原来只进了上面那张表、没进这行公式，
        #: 于是吃的牌例这里左右两边差正好一个 `chi_penalty`（0.9），看着像算错了。
        _chi = cfg.chi_penalty if ctx.meld_kind == "chi" else 0.0
        print(f"\n**V = {sp:+.3f} {pt:+.3f} {sf:+.3f} − {cost:.3f} − {pen:.3f} "
              + (f"− {_chi:.3f} " if _chi else "")
              + f"+ {tk:+.3f} = {d.score:+.3f}**"
              f"（门槛 {cfg.meld_threshold_by_count[min(max(0, ctx.n_melds), len(cfg.meld_threshold_by_count) - 1)]}）→ `take={d.take}`")
        if d.reasons:
            print(f"\nreasons：{'；'.join(d.reasons)}")


def scan_points(tile: int) -> None:
    """扫「自家点数 → V」，看场况层到底能把 V 抬多少、能不能翻过门槛。

    **总点数固定 100,000**（四家均分剩下的），所以「自家越低」= 名次越靠后。
    只看 V 和 `take`：`take=False` 在哪一档都出现，说明这个决策**根本不在
    激进度能翻的范围里**——那比「某档刚好翻过去」更值得记住。
    """
    print("\n\n=== 扫自家点数（其余三家均分剩下的）===")
    print("\n| 自家点数 | aggr | `speed_w` | `points_w` | `d_speed`×w | "
          "`d_points`×w | V | 碰 |")
    print("|---|---|---|---|---|---|---|---|")
    for mine in (2000, 5000, 8000, 11900, 15000, 20000,
                 25000, 30000, 39000, 60000):
        rest = (100000 - mine) // 3
        scores = (mine, rest, rest, rest)
        st = build(scores=scores)
        st.river[2].append(tile)
        st.all_discards[2].add(tile)
        cap: list = []
        orig = act.should_meld

        def spy(v, ctx, cfg, level):
            d = orig(v, ctx, cfg, level)
            cap.append((v, ctx, cfg, d))
            return d

        act.should_meld = spy
        try:
            act._try_meld(st, tile, 2)
        finally:
            act.should_meld = orig
        if not cap:
            continue
        v, ctx, cfg, d = cap[0]
        p = planner.from_state(st)
        print(f"| {mine:,} | {p.aggr:.2f} | {cfg.speed_weight:.3f} | "
              f"{cfg.points_weight:.3f} | "
              f"{v.d_speed * cfg.speed_weight:+.2f} | "
              f"{v.d_points / cfg.points_per_unit * cfg.points_weight:+.2f} | "
              f"**{d.score:+.3f}** | {d.take} |")


def _arg(args: list[str], name: str, default=None):
    """`--name value` 取值。值里可以有空格（要用引号包起来）。"""
    if name in args:
        i = args.index(name)
        if i + 1 < len(args):
            return args[i + 1]
    return default


def _arg_all(args: list[str], name: str) -> list[str]:
    """收集**所有** `--name value`（`--meld` 可以给好几次）。"""
    out = []
    for i, a in enumerate(args):
        if a == name and i + 1 < len(args):
            out.append(args[i + 1])
    return out


def _parse_rivers(spec: str):
    """`--rivers "|1m 4p|5s|2m 7s"` → `((1, [...]), (2, [...]), (3, [...]))`。

    用 `|` 切**四段**（座位 0~3），空段就是空牌河——自家那段通常空着。
    """
    out = []
    for seat, seg in enumerate(spec.split("|")):
        toks = seg.split()
        if toks:
            out.append((seat, toks))
    return tuple(out)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    args = sys.argv[1:]
    scan = "--scan" in args
    tile = to_id(_arg(args, "--tile", "F"))
    hand = (_arg(args, "--hand", "").split() or None)
    marker = _arg(args, "--marker", "P")
    kyoku = int(_arg(args, "--kyoku", "1"))
    turn = _arg(args, "--turn")
    no_rivers = "--no-rivers" in args
    raw_scores = _arg(args, "--scores")
    #: 2026-12-11 18:5x 加的一批：场风 / 自亲 / 本场 / 供托 / 谁打的牌 /
    #: 自定义牌河 / 已鸣副露。原来这些都死在 `build()` 里（南场、自亲、对家打），
    #: 东场和「上家打牌」的牌例只能现写临时脚本。
    bakaze = _arg(args, "--bakaze", "S").upper()
    if bakaze not in ("E", "S", "W", "N"):
        raise SystemExit(f"--bakaze 要 E/S/W/N，给的是 {bakaze!r}")
    oya = int(_arg(args, "--oya", "0"))
    honba = int(_arg(args, "--honba", "0"))
    kyotaku = int(_arg(args, "--kyotaku", "0"))
    target = int(_arg(args, "--from", "2"))
    if not 0 <= target <= 3:
        raise SystemExit(f"--from 要 0~3，给的是 {target!r}")
    raw_rivers = _arg(args, "--rivers")
    melds = tuple(_parse_meld(s) for s in _arg_all(args, "--meld"))

    #: **`PlanConfig.enabled` 默认是 False。** 不加这一句，`planner.from_state`
    #: 直接返回全 1.0 的默认 `Plan`——点数、名次、剩余局数一个都不看。
    #: 2026-12-10 起 `simple.py` 的 `all` 档也开它了（「场况层必进基线」）。
    from mjbot import planner
    planner.configure(enabled=True)

    if scan:
        scan_points(tile)
        return 0

    if raw_rivers is not None:
        rivers = _parse_rivers(raw_rivers)
    elif no_rivers:
        rivers = ()
    else:
        rivers = ((1, ["1m", "4p"]), (2, ["5s"]), (3, ["2m", "7s"]))

    if hand is not None:
        #: 给了手牌：只跑这一例，`--turn` / `--scores` 可选。
        kw = {}
        if turn is not None:
            kw["turn"] = int(turn)
        if raw_scores:
            kw["scores"] = tuple(int(x) for x in raw_scores.split())
        st = build(hand=hand, marker=marker, kyoku=kyoku, rivers=rivers,
                   bakaze=bakaze, oya=oya, honba=honba, kyotaku=kyotaku,
                   melds=melds, **kw)
        st.river[target].append(tile)
        st.all_discards[target].add(tile)
        st.last_dahai_red = False
        print(f"\n=== 自定义牌例（{bakaze}{kyoku}局{honba}本场，"
              f"宝牌指示 {marker}）===")
        show(st, tile, target)
        return 0

    cases = [
        ("落后：11,900，自亲（用户给的牌例）", (11900, 30700, 28500, 28900)),
        ("均势：25,000 × 4", (25000, 25000, 25000, 25000)),
        ("领先：39,000", (39000, 20000, 20000, 21000)),
    ]
    for label, scores in cases:
        st = build(scores=scores, bakaze=bakaze, oya=oya, honba=honba,
                   kyotaku=kyotaku, rivers=rivers, melds=melds)
        st.river[target].append(tile)
        st.all_discards[target].add(tile)
        st.last_dahai_red = False
        print(f"\n\n=== {label} ===")
        show(st, tile, target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
