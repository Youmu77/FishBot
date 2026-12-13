"""扫参入口的归位表：`tools/game/knobs.py`，以及它跑通的三个工具。

    python tests/test_knobs.py

## 为什么这个文件存在

2026-12-10 晚连着撞到三件同源事故（`Weights.eff` 被清零、`WINRATE_DISCARD_W`
是常量没有出口、`ValueConfig` 两个工具都不认）。共同点不是谁写错了，是**没有
东西在检查**。`tools/check/audit_knobs.py` 负责静态那一半，这里负责钉住它的
判决，并加一条审计本身查不出的东西：

**座位键的顺序。** `quad._build` 拿 `knobs.slot()` 当下标往配置元组里塞，
`run_env.apply_seat_cfg` 按 `SEAT_KEYS` 的顺序解包。这两处一旦错位，四个配置
全串味——不报错、不崩，只是数据变成垃圾，跑完 8,000 半庄才发现。所以
`SEAT_ORDER == SEAT_KEYS` 这条必须逐位相等。

## 钉的五件事

1. 顺序：`knobs.SEAT_ORDER` 与 `run_env.SEAT_KEYS` 逐位相同。
2. 覆盖：9 个配置类全部在归位表里，每类都能拿到类对象。
3. 歧义：`enabled` 这类重名字段裸写报错（以前静默落给 `MeldConfig`），
   `plan.` / `rule.` 两个直觉别名可用。
4. 取值：int / float / tuple / bool / str 五种推断，`3` 不能变成 `3.0`。
5. 落地：`quad._build` 的下标对得上（`value` 补第 9 格、`potential` 从 `None`
   现造、`style` 就地 replace），以及 `audit_knobs.py --strict` 是绿的——
   这一条就是「以后新加 Config 忘了接出口会直接测试红」。
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "game"))
sys.path.insert(0, str(ROOT / "tools" / "tune"))
sys.path.insert(0, str(ROOT / "tools" / "check"))

import knobs  # noqa: E402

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


def _raises(fn) -> bool:
    try:
        fn()
    except SystemExit:
        return True
    return False


def test_order():
    """顺序错位是**静默**的：不报错，只是四个配置全串味。"""
    from run_env import SEAT_KEYS

    check("knobs.SEAT_ORDER 与 run_env.SEAT_KEYS 逐位相同",
          tuple(knobs.SEAT_ORDER), tuple(SEAT_KEYS))
    check("座位键 9 个", len(knobs.SEAT_ORDER), 9)
    check("下标连续", [knobs.slot(k) for k in knobs.SEAT_ORDER], list(range(9)))


def test_registry():
    reg = knobs.registry()
    check("配置类 9 个", len(reg), 9)
    for key in knobs.SEAT_ORDER:
        check(f"{key} → {reg[key].__name__}",
              bool(reg.get(key)), True)
    #: `weights` 的模块叫 `rule`，前缀两个都收。
    check("weights 指向 Weights", reg["weights"].__name__, "Weights")


def test_ambiguity():
    check("裸写 enabled 报歧义", _raises(lambda: knobs.parse("enabled=false")), True)
    check("裸写 enabled 的报错里点名了候选",
          "meld" in _msg(lambda: knobs.parse("enabled=false")), True)
    check("plan. 别名", knobs.parse("plan.enabled=false")[0],
          {"planner": {"enabled": False}})
    check("rule. 别名", knobs.parse("rule.yaku=0.14")[0],
          {"weights": {"yaku": 0.14}})
    check("未知字段报错", _raises(lambda: knobs.parse("nope=1")), True)
    check("未知配置报错", _raises(lambda: knobs.parse("nosuch.x=1")), True)
    check("已知配置的未知字段报错", _raises(lambda: knobs.parse("plan.nope=1")), True)
    #: 不重名的字段照旧裸写，历史命令不用改。
    check("裸写 gain_kan 归 planner", knobs.parse("gain_kan=3.2")[0],
          {"planner": {"gain_kan": 3.2}})
    check("裸写 mode 归 style", knobs.parse("mode=tanyao")[0],
          {"style": {"mode": "tanyao"}})


def _msg(fn) -> str:
    try:
        fn()
    except SystemExit as e:
        return str(e)
    return ""


def test_values():
    check("int", knobs.parse_value("3"), 3)
    check("int 不是 float", isinstance(knobs.parse_value("3"), float), False)
    check("float", knobs.parse_value("3.3"), 3.3)
    check("tuple", knobs.parse_value("1.5:0.7"), (1.5, 0.7))
    check("true", knobs.parse_value("true"), True)
    check("false", knobs.parse_value("false"), False)
    check("大写 TRUE", knobs.parse_value("TRUE"), True)
    check("裸字符串", knobs.parse_value("tanyao"), "tanyao")


def test_quad_build():
    import quad

    tup, raw = quad._build("")
    #: 基座是 `_cfg("all")` 的 9 格（2026-12-11 补了 value 格，之前是 7）。
    check("空串回到基座 9 格", len(tup), 9)
    check("raw 空", raw, {})

    tup, _ = quad._build("value.enabled=false")
    check("value 就地 replace（基座第 9 格）", len(tup), 9)
    check("第 9 格是 ValueConfig", type(tup[8]).__name__, "ValueConfig")
    check("value.enabled 生效", tup[8].enabled, False)

    tup, _ = quad._build("style.enabled=true,mode=tanyao")
    check("style 就地 replace（基座第 3 格）",
          (tup[2].enabled, tup[2].mode), (True, "tanyao"))

    tup, _ = quad._build("potential.yaku_grad=1.1")
    check("potential 从 None 现造", type(tup[4]).__name__, "PotentialConfig")

    tup, _ = quad._build("weights.eff=0.2")
    check("weights 补到第 8 格", type(tup[7]).__name__, "Weights")
    check("weights.eff 生效", tup[7].eff, 0.2)

    tup, _ = quad._build("winrate.discard_w=16")
    check("winrate 就地 replace（基座第 6 格）", tup[5].discard_w, 16)

    tup, _ = quad._build("gain_kan=3.2")
    check("plan 就地 replace（基座第 7 格）", tup[6].gain_kan, 3.2)


def test_baseline_set():
    """`baseline.py --set` 走 `knobs.apply`，用模块级 `configure()` 落地。

    不跑整场，只验「从覆盖串到全局配置」这一段——那正是以前断掉的一环：
    `ValueConfig` 和 `ScopeConfig` 的字段会被判成「未知参数」。
    """
    from mjbot import scope, value

    try:
        knobs.apply(knobs.parse_pairs({"scope.danger_cap_defend": 2.5,
                                       "value.enabled": True,
                                       "value.deep": True}))
        check("scope 字段经 knobs.apply 生效", scope.current().danger_cap_defend, 2.5)
        check("value.enabled 经 knobs.apply 生效", value.current().enabled, True)
        check("value.deep 经 knobs.apply 生效", value.current().deep, True)
        #: 出厂值不能被 `--set` 改掉——`reset` 要仍然可回。
        #: **2026-12-10 23:4x 起出厂是「开 + depth 1」**（0.9.141），这条原来写的是
        #: 「仍是关着」。depth 2 没落，所以 `deep2` 仍然必须是 False。
        check("出厂 ValueConfig = 开 + depth 1",
              (value.ValueConfig().enabled, value.ValueConfig().deep), (True, True))
        check("出厂 deep2 仍关（depth 2 没落）", value.ValueConfig().deep2, False)
    finally:
        scope.configure(cfg=scope.ScopeConfig())
        value.reset()


def test_audit_strict():
    """这条就是「以后新加 Config 忘接出口会直接测试红」的那个闸。"""
    p = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "check" / "audit_knobs.py"),
         "--strict"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT),
    )
    check("audit_knobs.py --strict 退出 0", p.returncode, 0)
    if p.returncode != 0:
        print(p.stdout[-1500:])
        print(p.stderr[-800:])


def test_audit_docs():
    """`参数语义.md` 的第 4 列要和代码默认值一致。

    2026-12-12 加。和上面那条是**同一类闸**，只是守的是文档而不是配置出口：
    `TURN_EDGES` 文档写 3 档、代码 6 档，漂了很久没人发现，因为它在
    `参数语义.md` 里、不在任何测试的视野里。
    """
    p = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "check" / "audit_docs.py")],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT),
    )
    check("audit_docs.py 退出 0", p.returncode, 0)
    if p.returncode != 0:
        print(p.stdout[-1500:])
        print(p.stderr[-800:])


def main() -> int:
    print("== 顺序 ==")
    test_order()
    print("== 注册表 ==")
    test_registry()
    print("== 歧义与前缀 ==")
    test_ambiguity()
    print("== 取值 ==")
    test_values()
    print("== quad._build 下标 ==")
    test_quad_build()
    print("== baseline --set 落地 ==")
    test_baseline_set()
    print("== 审计 ==")
    test_audit_strict()
    test_audit_docs()

    print(f"\n{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试。"""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
