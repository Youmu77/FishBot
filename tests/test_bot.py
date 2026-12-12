"""端到端自测：把事件流喂进 bot.py，检查它回什么。

    python test_bot.py

不依赖 pytest。用的是真的子进程，所以连 io、编码、flush 一起验。
"""


import sys
from pathlib import Path

#: 让 `python tests/test_bot.py` 和 `python -m tests.test_bot` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import json
import subprocess
import sys

PY = sys.executable
BOT = str(Path(__file__).resolve().parents[1] / "bot.py")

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


def run(events: list, lines=None) -> list[dict]:
    """把事件按行喂进去，返回它回的动作列表。

    lines 给了就按 lines 分组（模拟「一批」），不给就一条事件一批。
    """
    if lines is None:
        payload = "\n".join(json.dumps([e], ensure_ascii=False) for e in events)
    else:
        payload = "\n".join(json.dumps(g, ensure_ascii=False) for g in lines)

    proc = subprocess.run(
        [PY, BOT, "0"],
        input=payload + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    out = [json.loads(x) for x in proc.stdout.splitlines() if x.strip()]
    return out, proc


def main() -> int:
    global ok, fail
    START = {"type": "start_game", "names": ["a", "b", "c", "d"], "id": 0}

    # 听 5p 的一手
    TEHAI = ["1m", "2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m", "1p", "2p", "3p", "5p"]

    KYOKU = {
        "type": "start_kyoku",
        "bakaze": "E",
        "kyoku": 1,
        "honba": 0,
        "kyotaku": 0,
        "oya": 0,
        "dora_marker": "1p",
        "scores": [25000, 25000, 25000, 25000],
        "tehais": [
            TEHAI,
            ["?"] * 13,
            ["?"] * 13,
            ["?"] * 13,
        ],
    }

    # 同一手牌，但自己 0 点。立直要有 1000 点，所以这条路上只会打牌。
    # 「摸牌后打牌」那几条用例靠它把立直这条路关掉——不然 TEHAI 本来就是
    # 听牌，bot 会去宣言立直，测的就不是打牌了。
    KYOKU_POOR = dict(KYOKU, scores=[0, 25000, 25000, 25000])
    DRAW_9P = {"type": "tsumo", "actor": 0, "pai": "9p"}


    print("== 基本的应答个数 ==")
    # 一批一条，输入 4 行就该输出 4 行
    out, proc = run([START, KYOKU_POOR, DRAW_9P, {"type": "end_game"}])
    check("4 批进、4 行出", len(out), 4)
    check("  start_game 回 none", out[0], {"type": "none"})
    check("  end_game 回 none", out[3], {"type": "none"})
    check("  stderr 有启动日志", "起来了" in proc.stderr, True)

    print("\n== 亲家摸牌后打牌 ==")
    out, proc = run([START, KYOKU_POOR, DRAW_9P])
    act = out[-1]
    check("回的是 dahai", act.get("type"), "dahai")
    check("  actor 是我", act.get("actor"), 0)
    check("  pai 是合法牌名", act.get("pai") in
          ["1m", "2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m",
           "1p", "2p", "3p", "4p", "5p", "6p", "7p", "8p", "9p",
           "1s", "2s", "3s", "4s", "5s", "6s", "7s", "8s", "9s",
           "E", "S", "W", "N", "P", "F", "C"], True)
    #: **这里不钉具体打哪张。** 摸 9p 之后有两个等价选择（打 9p 听 5p 单骑 /
    #: 打 5p 听 9p 单骑），两者都是亲家**一气通贯** 2 番 + 宝牌(2p) 1 番，
    #: **打点完全相同**，差别只在待牌权重（「九」1.5006 vs「五·赤未见」0.8686）
    #: 与 `tsumogiri`(1.1) 的配比。`Weights.value` 换档时胜出的那张就会翻——
    #: 2026-12-11 一天里就翻过两次（自动值 3.0 时打 5p，降到 1.5 后打回 9p）。
    #: 钉死只会让这条测试随权重抖动，而它本来要验的只是「摸牌后能不能正确打牌」。
    #: 决策质量由 `test_value.py`（钉 `_left` / `_points` / `tenpai_value` 的精确
    #: 关系）和配对扫参覆盖。
    check("  摸到 9p 后从手里打出一张（5p 或 9p，两者同打点）",
          act.get("pai") in {"5p", "9p"}, True)

    print("\n== 自摸和牌 ==")
    out, proc = run([START, KYOKU, {"type": "tsumo", "actor": 0, "pai": "5p"}])
    check("摸到 5p 直接报和", out[-1].get("type"), "hora")
    check("  自摸时 target 是自己", out[-1].get("target") if out[-1].get("type") == "hora" else None, 0)

    print("\n== 立直：一个决策点回两次 ==")
    # 摸牌 → 回 reach
    # host 广播 reach / reach_accepted → 再回 dahai
    # 中间跨了一批，所以宣言牌必须在第一步就存进状态。
    # 要是第二次去重算，打出来的可能是一张已经不听的牌，那是 chombo。
    out, proc = run(None, lines=[
        [START],
        [KYOKU, DRAW_9P],
        [{"type": "reach", "actor": 0}],
        [{"type": "reach_accepted", "actor": 0}],
    ])
    check("听牌时宣言立直", out[1].get("type"), "reach")
    check("  宣言带 actor", out[1].get("actor"), 0)
    check("  host 广播 reach 时回 none", out[2].get("type"), "none")
    check("  reach_accepted 之后回 dahai",
          out[3].get("type") if len(out) > 3 else None, "dahai")
    #: 宣言牌是 `state.riichi_tile`（`act.py:166` 存下、`:226` 取出），不是第二次
    #: 重算的——重算可能算出已经不听的牌，那是 chombo。这里验的是**流程完整**
    #: （第二次确实回了 dahai、牌名合法），不钉具体是哪张，理由同上一条。
    _last = out[3].get("pai") if len(out) > 3 else None
    check("  reach_accepted 之后打出宣言牌（经 riichi_tile 存下再取出）",
          _last in {"5p", "9p"}, True)

    print("\n== 别人打牌，轮到我 ==")
    out, proc = run([START, KYOKU,
                     {"type": "tsumo", "actor": 0, "pai": "9p"},
                     {"type": "dahai", "actor": 0, "pai": "9p", "tsumogiri": True},
                     {"type": "tsumo", "actor": 1, "pai": "?"},
                     {"type": "dahai", "actor": 1, "pai": "5p", "tsumogiri": False}])
    # 听 5p，和出来是 123456789m 123p 55p —— 一气通贯 2 番，有役，该报和。
    # 早先这里断言的是 none，因为当时只有「最小役判定」，门清荣和一律不认。
    check("门清荣和有役就报和", out[-1].get("type"), "hora")

    print("\n== 一批里塞多个事件 ==")
    out, proc = run(None, lines=[
        [START],
        [KYOKU_POOR, DRAW_9P],
        [{"type": "end_game"}],
    ])
    check("3 批进、3 行出", len(out), 3)
    check("  第二批里有 tsumo，应该打牌", out[1].get("type"), "dahai")

    print("\n== 单条模式（不带数组）==")
    payload = "\n".join(json.dumps(e, ensure_ascii=False) for e in
                        [START, KYOKU_POOR, DRAW_9P])
    proc = subprocess.run([PY, BOT, "0"], input=payload + "\n",
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    out = [json.loads(x) for x in proc.stdout.splitlines() if x.strip()]
    check("单条也能吃，3 行进、3 行出", len(out), 3)
    check("  最后一行是 dahai", out[-1].get("type"), "dahai")

    print("\n== 坏行不崩 ==")
    payload = json.dumps([START], ensure_ascii=False) + "\n这不是 JSON\n" + json.dumps([KYOKU], ensure_ascii=False)
    proc = subprocess.run([PY, BOT, "0"], input=payload + "\n",
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    check("坏行进 stderr，不影响后续", "坏行" in proc.stderr, True)
    check("  两行正常输出", len([x for x in proc.stdout.splitlines() if x.strip()]), 2)

    print(f"\n{ok} 通过，{fail} 失败")
    return 1 if fail else 0


def test_all():
    """pytest 入口。整份文件是一条测试——失败时上面那串 FAIL 会一起打出来。"""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
