"""决策依据日志（工程文档 4.6 的 `meta.show`）。

默认关。打开的时候每个动作多带一个 `meta` 字段，本地调试时能肉眼核对
「我以为我在干什么」。

    MJ_META=1                    打开，meta 跟着动作走
    MJ_META_LOG=路径.jsonl       顺手把同一份内容写进文件

## 两条边界

**一、它不能是协议必需的。** 默认 off。Mortal 的 `EventExt` 里 `meta` 是
`Option<Metadata>`，`Metadata` 没有 `deny_unknown_fields`，未知键被 serde
忽略——所以带上不会炸。但真正把 `meta.show` 渲染成 HUD 卡的是 Akagi，
mjai.app 上没有这套东西，所以它只在本地调试有用。

**二、它不能影响决策。** 这个模块只读特征、只生成描述，一行都不改选牌。
坏掉的最坏后果是日志难看，不是 chombo。

## 为什么值得做

原来出了问题只能靠对局倒推：看它打了什么，猜它为什么。有了这个，理由和被选的牌
并排摆在眼前。第 5 步以后加范围、滞回、危险度，每加一层都得靠它验「按我算的
分数，确实该选这张」。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .rule import KIND_NAMES, Weights, DEFAULT_WEIGHTS, score_option
from .tiles import name_of

_ON = os.environ.get("MJ_META", "").strip().lower()
LOG_PATH = os.environ.get("MJ_META_LOG", "").strip()

#: 打开之后动作里会带 `meta.show`
_ENABLED = _ON not in ("", "0", "off", "false", "no")

#: 每张动作最多列几个候选
TOP_N = int(os.environ.get("MJ_META_TOP", "3"))


def enabled() -> bool:
    return _ENABLED


def configure(*, enable: bool | None = None, log_path: str | None = None) -> None:
    """运行时改配置。

    为什么要这个：模块在 import 的那一刻就把环境变量读成了常量，而并发测试是
    在**子进程启动之后**才决定「这一轮要不要记日志」的——那时候再设
    `os.environ` 已经晚了。所以给一个显式的入口。
    """
    global _ENABLED, LOG_PATH
    if enable is not None:
        _ENABLED = enable
    if log_path is not None:
        LOG_PATH = log_path


#: 当前这一局的上下文。日志要带上 seed 才能让两批日志按场对齐——
#: 打开范围之后 bot 打得不一样、整局走向就变了，按序号配根本配不上。
_CONTEXT: dict = {}


def begin_game(seed=None, **extra) -> None:
    """开一局。`play_one` 在开局时调一次。"""
    _CONTEXT.clear()
    if seed is not None:
        _CONTEXT["seed"] = seed
    _CONTEXT.update(extra)


def _title(f) -> str:
    """一行摘要：这手牌现在什么状况。"""
    s = f.self
    bits = [f"{s.shanten} 向听", f"有效 {s.effective}"]
    if s.closed:
        bits.append("门清")
    else:
        bits.append(f"副露 {s.n_melds}")
    if s.n_dora:
        bits.append(f"宝牌 {s.n_dora}")
    if s.yakuhai:
        bits.append("役牌 " + "/".join(s.yakuhai))
    riichi = sum(1 for o in f.opps if o.riichi)
    if riichi:
        bits.append(f"{riichi} 家立直")
    return " · ".join(bits)


def _note(o, f, weights: Weights = DEFAULT_WEIGHTS) -> str:
    """这一张打出去，好在哪、坏在哪。只写算得出来的东西。"""
    bits = [f"有效 {o.effective}"]
    if o.is_drawn:
        bits.append("摸切")
    if o.n_dora:
        bits.append("双宝" if o.n_dora >= 2 else "宝牌")
    if o.is_red:
        bits.append("赤五")
    # 牌种只写**有权重的那几档**：3/7 和空档是 0 分，牌名已经写在那儿了，
    # 再标一句「三 0.0」是噪音。
    if o.tile_kind and o.tile_kind < len(weights.kind):
        w = weights.kind[o.tile_kind]
        if w:
            bits.append(f"{KIND_NAMES.get(o.tile_kind, f'档{o.tile_kind}')} {w:+.1f}")
    if o.danger:
        worst = max(o.danger)
        if worst == 0:
            bits.append("三家现物")
        elif worst == 1:
            bits.append("有筋")
        else:
            bits.append("无筋")
    return " · ".join(bits)


def describe_discard(f, chosen: int, weights: Weights = DEFAULT_WEIGHTS,
                     top: int = TOP_N) -> dict:
    """把候选表翻成 `meta.show` 的结构。

    候选按分数从高到低排，取前 `top` 个。**选中的那张一定在里面**——
    如果不在，说明排序和选择用的不是同一个打分，那本身就是 bug，
    与其藏起来不如让它显形。
    """
    opts = sorted(f.self.options, key=lambda o: (-score_option(o, weights), o.tile))
    items = []
    for o in opts[:top]:
        items.append({
            "label": f"打 {name_of(o.tile)}",
            "pais": [name_of(o.tile)],
            "value": f"{score_option(o, weights):.2f}",
            "note": _note(o, f, weights),
        })
    if chosen not in [o.tile for o in opts[:top]]:
        o = next((x for x in opts if x.tile == chosen), None)
        if o is not None:
            items.append({
                "label": f"打 {name_of(o.tile)}（选中的）",
                "pais": [name_of(o.tile)],
                "value": f"{score_option(o, weights):.2f}",
                "note": "⚠ 不在前 %d 名，排序和选择不一致" % top,
                "color": "#ff4444",
            })
    return {"show": {"title": _title(f), "items": items}}


def describe_meld(action: dict, f=None) -> dict:
    """鸣牌那一步的说明。比打牌简单——它现在只有一条门槛，没有候选表。"""
    kind = action.get("type", "?")
    names = {"pon": "碰", "chi": "吃", "daiminkan": "大明杠"}
    items = [{
        "label": names.get(kind, kind),
        "pais": [action["pai"]] if "pai" in action else [],
        "value": kind,
        "note": "向听降够了，门清资本也够" if kind in ("pon", "chi") else "杠的软锁放行",
    }]
    return {"show": {"title": f"鸣 {action.get('pai', '?')}", "items": items}}


def attach(action: dict, meta: dict | None = None, features=None,
           chosen: int | None = None, weights: Weights = DEFAULT_WEIGHTS) -> dict:
    """把 meta 挂到动作上。关着的时候原样返回，一个字节都不加。"""
    if not _ENABLED:
        return action
    if meta is None:
        if chosen is not None and features is not None and features.self.options:
            meta = describe_discard(features, chosen, weights)
        elif action.get("type") in ("pon", "chi", "daiminkan"):
            meta = describe_meld(action)
    if meta:
        action = dict(action)
        action["meta"] = meta
    return action


def _target() -> Path | None:
    """这次该写哪个文件。

    `MJ_META_LOG` 以 `.jsonl` 结尾就当文件（单进程调试）；否则当目录，
    每个进程写自己的 `meta-<pid>.jsonl`。**并发时必须分开**——几个进程同时
    append 同一个文件，行会断在中间，读的时候 `json.loads` 直接炸。
    """
    if not LOG_PATH:
        return None
    p = Path(LOG_PATH)
    if p.suffix != ".jsonl":
        p = p / f"meta-{os.getpid()}.jsonl"
    return p


def write_log(record: dict) -> None:
    """写一行 jsonl。`MJ_META_LOG` 没给就什么都不做。"""
    p = _target()
    if p is None:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def log_discard(f, chosen: int, weights: Weights = DEFAULT_WEIGHTS,
                extra: dict | None = None, scope=None) -> None:
    """把一次选牌记下来，够做统计分析用。

    记的是**数和选择**，不是渲染后的文字——文字是给人看的，数是给脚本算的。

    `scope` 给了的话，额外记两样：选中那张的危险度，以及**被范围拦掉的高分候选**。
    少了后者，日志会显得莫名其妙——明明有个 26 分的牌，为什么打了个 22 分的？
    打开范围之后这种情况会常见，不记下来就得回头猜。
    """
    if not LOG_PATH:
        return
    opts = sorted(f.self.options, key=lambda o: (-score_option(o, weights), o.tile))

    def brief(o) -> dict:
        return {"pai": name_of(o.tile), "score": round(score_option(o, weights), 3),
                "eff": o.effective, "drawn": o.is_drawn,
                "n_dora": o.n_dora, "red": o.is_red, "kind": o.tile_kind,
                "danger": list(o.danger)}

    picked = next((o for o in opts if o.tile == chosen), None)
    blocked = []
    #: 范围放行了几张。**空池子要单独记**——`choose_option` 在一个候选都不剩时
    #: 退回全集，那等于范围这一次根本没生效。不记这个数，日志会显得「范围在起作用」
    #: （`blocked` 有内容、选中的也不是最高分），实际上它是空的。
    n_allowed = None
    fell_back = False
    if scope is not None and not scope.unlimited:
        n_allowed = sum(1 for o in opts if scope.allows(o))
        fell_back = n_allowed == 0
        blocked = [brief(o) for o in opts
                   if o.tile != chosen and not scope.allows(o)][:TOP_N]

    rec = {
        "seed": _CONTEXT.get("seed"),
        #: 局号。**没有它就没法验「横跳」**：换局时档位按设计归零，那和「同一局里
        #: 忽进忽出」是两件事，只看 level 序列会把前者当成后者（实测 24 场里
        #: 346 次「翻转」几乎全是换局）。
        "kyoku": f"{f.table.bakaze}{f.table.kyoku}",
        "me": f.me,
        "turn": f.table.turn,
        "shanten": f.self.shanten,
        "effective": f.self.effective,
        "closed": f.self.closed,
        "n_dora": f.self.n_dora,
        "n_melds": f.self.n_melds,
        "riichi": f.self.is_tenpai,
        "opp_riichi": sum(1 for o in f.opps if o.riichi),
        "chosen": name_of(chosen),
        "chosen_score": round(score_option(picked, weights), 3) if picked else None,
        "chosen_danger": list(picked.danger) if picked else None,
        "blocked": blocked,
        "n_allowed": n_allowed,
        "fell_back": fell_back,
        "top": [brief(o) for o in opts[:TOP_N]],
        "n_options": len(opts),
    }
    if extra:
        rec.update(extra)
    write_log(rec)
