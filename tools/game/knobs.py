"""扫参工具的公共入口：把 `k=v` 覆盖串归位到具体的配置对象。

## 为什么有这个模块（2026-12-10 23:3x）

`simple.py --set` 和 `quad.py` 各写了一遍「字段名 → 哪个 dataclass」的
`if/elif` 链。两份迟早不同步：0.9.139 给 `quad` 加了 `winrate_names`，`baseline`
那边忘了，于是 `discard_w` 只能在同一批里扫、没法回 `baseline` 单点复核。

`tools/check/audit_knobs.py` 数出来的规模：9 个配置类、185 个字段，其中
`ScopeConfig`(20) / `StyleConfig`(6) / `ValueConfig`(14) 这 40 个字段**两个工具
都不认**，只有 `MJ_*` 环境变量。而 `ValueConfig` 还叠着另一层坑——`feat.py`
无条件调 `hand_value()`，`Weights.value` 单独设是无效的，得同时开 `value.enabled`。

三件事是同一个缺口：**加配置字段时没有东西检查出口**。这个模块只留一张表
（`_SPEC`），新加一个 Config 就加一行；`audit_knobs.py` 负责在测试里盯着它。

## 前缀语法（`模块名.字段名`）

字段名在多个类里重复时**必须**写前缀。`enabled` 在 7 个类里都有，以前
`--set enabled=false` 会静默改成 `MeldConfig.enabled`（归位表第一顺位），
不报错——这是三类腐化里唯一静默的一个。

不重复的字段照旧裸写，历史命令不用改。

## 取值语法

    `3`       → int       （先试 int 再试 float，`max_plays=3` 不会是 3.0）
    `3.3`     → float
    `1.5:0.7` → tuple[float]
    `true`    → bool      （`false` 同理）
    `tanyao`  → str       （其余原样）

## 它不做什么

- **不判断生效与否。** `Weights.eff` 这种「读得到但被上游清零」的死旋钮它识别
  不出来——那只能靠单元测试或代码审查；冒烟也查不出（0.9.229 起线上每半庄随机
  `speed_weight`，四档不再逐位相同）。这里只保证「有出口」。
- **不替调用方决定怎么塞。** `simple.py` 走模块级 `configure()`（进程内一份），
  `quad.py` 往座位配置元组里 `replace`（四个座位各一份）。所以本模块只出
  `{座位键: {字段: 值}}`，具体怎么落地由调用方定。
"""
from __future__ import annotations

import importlib
from dataclasses import fields as dc_fields
from dataclasses import replace

#: 座位键 → `mjbot` 模块名。
#:
#: **顺序必须与 `run_env.SEAT_KEYS` 一致**——`quad._build` 拿它当下标往配置
#: 元组里塞，错一位就是四个配置全串味，而且不会报错。`audit_knobs.py` 里有一条
#: 断言盯着这个顺序。`weights` 的模块叫 `rule`（历史原因，`Weights` 在 rule.py）。
_SPEC = {
    "meld": "meld",
    "scope": "scope",
    "style": "style",
    "riichi": "riichi",
    "potential": "potential",
    "winrate": "winrate",
    "planner": "planner",
    "weights": "rule",
    "value": "value",
}

#: 座位键按上面的顺序排列。
SEAT_ORDER: tuple[str, ...] = tuple(_SPEC)

#: 座位键 → 在配置元组里的下标。
_SLOT = {k: i for i, k in enumerate(SEAT_ORDER)}

#: 前缀的别名。座位键是 `planner` / `weights`，但模块叫 `planner` / `rule`，
#: 用户（连写这个文件的人）第一反应会写 `plan.` / `rule.`。报错能纠正，但
#: 「我的第一反应就是错的」这件事本身就是答案——两个都收。
_ALIAS = {"plan": "planner", "rule": "weights"}

_REG: dict[str, type] | None = None


def registry() -> dict[str, type]:
    """`{座位键: 配置类}`，惰性导入——`simple.py` 一启动就会用到，别拖重。

    `type(模块.current())` 而不是写死类名：绕过导入时点（`Weights` 在
    `rule` 里、`ValueConfig` 在 `value` 里，名字都不在模块名上）。
    """
    global _REG
    if _REG is None:
        _REG = {k: type(importlib.import_module("mjbot." + m).current())
                for k, m in _SPEC.items()}
    return _REG


def slot(key: str) -> int:
    """座位键在配置元组里的下标。"""
    return _SLOT[key]


def parse_value(s: str):
    """一个标量的类型推断。字符串是**兜底**而不是错误——`mode=tanyao` 合法。"""
    low = s.strip().lower()
    if low in ("true", "false"):
        return low == "true"
    if ":" in s:
        return tuple(float(x) for x in s.split(":"))
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


def _by_field(reg: dict[str, type]) -> dict[str, list[str]]:
    """`{字段名: [拥有它的座位键…]}`。多于一个就是歧义，必须写前缀。"""
    out: dict[str, list[str]] = {}
    for key, cls in reg.items():
        for f in dc_fields(cls):
            out.setdefault(f.name, []).append(key)
    return out


def _split_key(k: str, reg: dict[str, type],
               owner: dict[str, list[str]]) -> tuple[str, str]:
    """`"plan.enabled"` → `("planner", "enabled")`；裸名靠唯一性反查。"""
    if "." in k:
        key, field = (x.strip() for x in k.split(".", 1))
        key = _ALIAS.get(key, key)
        if key not in reg:
            raise SystemExit(
                f"没有 {key!r} 这个配置。可选：{list(reg)}")
        names = [f.name for f in dc_fields(reg[key])]
        if field not in names:
            raise SystemExit(f"{key} 没有字段 {field!r}。可选：{names}")
        return key, field
    hits = owner.get(k, [])
    if not hits:
        raise SystemExit(
            f"未知字段 {k!r}。要指定归属写成 `<配置>.<字段>`，"
            f"配置可选：{list(reg)}")
    if len(hits) > 1:
        raise SystemExit(
            f"字段 {k!r} 有歧义（{', '.join(hits)} 都有）。"
            f"写成 {hits[0]}.{k}=… 指定一个。")
    return hits[0], k


def parse_pairs(pairs: dict[str, object]) -> dict[str, dict]:
    """`{"gain_kan": 3.2}` → `{"planner": {"gain_kan": 3.2}}`。

    值已经是 Python 对象（`simple.py` 的 `--set` 那条路自己解析过）。
    """
    reg = registry()
    owner = _by_field(reg)
    out: dict[str, dict] = {}
    for k, val in pairs.items():
        key, field = _split_key(str(k).strip(), reg, owner)
        out.setdefault(key, {})[field] = val
    return out


def parse(spec: str) -> tuple[dict[str, dict], dict]:
    """`"gain_kan=3.2,safety_at=1.5:0.7"` → (`{"planner": {…}}`, 扁平原文)。

    第二个返回值是 `{k: 值}`，只用于日志标签（`quad.py` 打 `[0] {...}`）。
    """
    pairs: dict[str, object] = {}
    for part in spec.split(","):
        if not part.strip():
            continue
        if "=" not in part:
            raise SystemExit(f"覆盖串的每一项要是 k=v，给的是 {part!r}")
        k, v = part.split("=", 1)
        pairs[k.strip()] = parse_value(v.strip())
    return parse_pairs(pairs), pairs


def apply(parsed: dict[str, dict]) -> None:
    """按座位键把配置推成**进程级全局**（`simple.py --set` 这条路用）。

    统一走 `configure(cfg=replace(current(), **kw))`：九个模块的 `configure`
    签名并不齐（`style` / `riichi` / `value` 只收 `cfg=`，没有 `**kwargs`），
    但**每个都有 `current()` 和 `cfg=`**，所以这一句对九个都成立。
    """
    for key, kw in parsed.items():
        m = importlib.import_module("mjbot." + _SPEC[key])
        m.configure(cfg=replace(m.current(), **kw))
