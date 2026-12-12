#!/usr/bin/env python3
"""入口：一行进、一行出。

    python bot.py <player_id>

读到的每一行可能是：

    一个 JSON 数组   一批事件（mjai.app / Akagi / Mortal 系都是这种）
    一个 JSON 对象   单条事件（gimite 原版）

两种都吃，判据是一行的第一个非空字符是不是 `[`。

三条铁律（工程文档 3.3）：

1. 整批事件**先全部**喂给状态层，再决定动作。少喂一个，手牌数就会错。
2. 只看 `events[-1]` 决定做什么——前面的是背景，不是指令。
3. **stdout 只放协议 JSON。** 日志一律走 stderr。多打一行 stdout 就会让
   host 的解析错位，后面全乱。
"""

import json
import sys
import traceback

from mjbot.act import decide
from mjbot.state import GameState
from mjbot.tiles import name_of

VERBOSE = "--verbose" in sys.argv or "-v" in sys.argv


def log(*args):
    print(*args, file=sys.stderr, flush=True)


def read_batch(line: str) -> list[dict]:
    s = line.strip()
    if not s:
        return []
    if s[0] == "[":
        return json.loads(s)
    return [json.loads(s)]


def safe_action(state, events) -> dict:
    """决策层炸了之后的兜底。

    只有一种情况**不能**回 `none`：自己刚摸完牌，必须打一张出去。
    回 `none` 会被判 chombo（罚满贯），打一张烂牌最多是打得差。
    这个区别在工程文档 6.2 里写过——「宁可 none 不可猜」有个例外，
    就是轮到你出牌的时候。
    """
    last = events[-1]
    if last.get("type") == "tsumo" and last.get("actor") == state.me and state.hand:
        tile = state.hand[0]
        return {
            "type": "dahai",
            "actor": state.me,
            "pai": name_of(tile),
            "tsumogiri": state.drawn is not None and tile == state.drawn,
        }
    return {"type": "none"}


def main() -> int:
    #: 子进程的 stdout/stderr 一律 UTF-8。不设的话在 GBK 系统上日志就是 GBK，
    #: 而 `tests/test_bot.py` 和 `run_tests.py` 都按 UTF-8 解码——几行中文日志就
    #: 能把整份测试判成失败（实测 `UnicodeDecodeError: byte 0xc6`，位置正好是
    #: 「起来了」的「起」）。mjai 那边本来就是 UTF-8，这里对齐它。
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8")

    raw = [a for a in sys.argv[1:] if not a.startswith("-")]
    seat = int(raw[0]) if raw else None
    if seat is None:
        log("警告：命令里没给座位号，等 start_game.id 来定")

    state = GameState()
    state.me = seat
    log(f"[mjbot] 起来了，座位={seat}")

    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            events = read_batch(line)
        except json.JSONDecodeError as exc:
            log(f"坏行，跳过：{exc}")
            continue

        for ev in events:
            state.apply(ev)
        if VERBOSE:
            log(f"  <- {len(events)} 个事件，最后是 {events[-1]['type']} | {state}")

        try:
            action = decide(state, events)
        except Exception:
            # 决策层炸了不能把整个进程带走，也不能一律回 none——那在摸牌后是 chombo。
            log("决策抛异常，走兜底：")
            traceback.print_exc(file=sys.stderr)
            action = safe_action(state, events)

        out = json.dumps(action, separators=(",", ":"), ensure_ascii=False)
        sys.stdout.write(out + "\n")
        sys.stdout.flush()
        if VERBOSE:
            log(f"  -> {out}")

        if any(e.get("type") == "end_game" for e in events):
            log("[mjbot] end_game，退出")
            break

    # 收尾报告：对账是整场唯一的自检，一定要说出来
    if state.audit_errors:
        log(f"[mjbot] 对账失败 {len(state.audit_errors)} 处")
        for where, mine, given in state.audit_errors:
            log(f"  [{where}] 我自己算 {mine} / host 给 {given}")
    else:
        log("[mjbot] 对账一致")

    return 0


if __name__ == "__main__":
    sys.exit(main())
