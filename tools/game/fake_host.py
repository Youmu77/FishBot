#!/usr/bin/env python3
"""假 host：用 mjai 协议跟 bot 打完整对局，验的不是牌打得好不好，是协议层。

    python fake_host.py [场数] [--verbose]

验这四件事（工程文档第八节第 0 步的验收）：

    1. 每一批都在预算内回了**恰好一个**合法动作
    2. 不崩（进程活着、stderr 没 traceback）
    3. 动作形状合法（type 对、actor 是我、pai 合法、tsumogiri 是布尔）
    4. 跑完一整场不出协议错误

**它不算和、不算点、不判振听**，那些在 bot 那边。这里只负责把管子接通。

简化了两处，故意不做的：

- 别人打牌后不单独开「鸣牌窗口」问一次，只在轮到我摸牌时发一批。
  真实 host 会在我能吃的牌打出来时额外问一次；现在 bot 只回 none，
  多问一次只是多测一条已经走不通的路径。
- 其余三家是随机摸切，不防守也不做牌。
  所以对局结果毫无意义，别拿它当强度测试。
"""


import sys
from pathlib import Path

#: 让 `python tools/game/fake_host.py` 和 `python -m tools.game.fake_host` 两种跑法都能找到项目根。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import json
import random
import subprocess
import sys
import threading
import time

PY = sys.executable
BOT = str(Path(__file__).resolve().parents[2] / "bot.py")

NAMES = (
    [f"{n}m" for n in range(1, 10)]
    + [f"{n}p" for n in range(1, 10)]
    + [f"{n}s" for n in range(1, 10)]
    + ["E", "S", "W", "N", "P", "F", "C"]
)

PLAY_ACTIONS = {"dahai", "reach", "chi", "pon", "daiminkan", "ankan", "kakan", "hora"}
VALID_TYPES = PLAY_ACTIONS | {"none"}

VERBOSE = "--verbose" in sys.argv

#: `NAMES` 只有 34 种普通牌；赤五是独立牌名，协议里合法，校验和取牌都要认。
ALL_NAMES = NAMES + ["5mr", "5pr", "5sr"]


def take_from(hand: list[str], name: str) -> None:
    """从手牌里拿走一张。

    赤五和普通五在种类上是同一张（`to_id` 都转成同一个数），但牌名不同，
    所以 bot 说「打 5m」时不能直接 `remove("5m")`——它手里那张可能是 "5mr"。
    先找一模一样的，找不到再按种类找。**优先拿普通的**，等于默认玩家
    不会主动打赤五（赤是宝牌，能留就留）。
    """
    if name in hand:
        hand.remove(name)
        return
    key = name[:2]
    for i, h in enumerate(hand):
        if h[:2] == key:
            hand.pop(i)
            return
    raise ValueError(f"{name} 不在手里：{sorted(hand)}")


class Host:
    def __init__(self, seat: int):
        self.seat = seat
        args = [PY, BOT, str(seat)] + (["-v"] if VERBOSE else [])
        self.proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1,
        )
        self.stderr_lines: list[str] = []
        threading.Thread(target=self._pump, daemon=True).start()
        self.batches = 0
        self.times: list[float] = []
        self.errors: list[str] = []

    def _pump(self):
        for line in self.proc.stderr:
            self.stderr_lines.append(line.rstrip())
            if VERBOSE:
                print(f"     [bot] {line.rstrip()}", file=sys.stderr)

    def send(self, events: list[dict]) -> dict | None:
        payload = json.dumps([e for e in events if e is not None], ensure_ascii=False)
        if VERBOSE:
            print(f"  <- {payload[:200]}", file=sys.stderr)
        t0 = time.perf_counter()
        try:
            self.proc.stdin.write(payload + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError):
            self.errors.append(f"第 {self.batches+1} 批：管道断了，bot 大概退出了")
            return None

        box: list[str] = []
        th = threading.Thread(target=lambda: box.append(self.proc.stdout.readline()), daemon=True)
        th.start()
        th.join(timeout=5.0)
        dt = time.perf_counter() - t0

        self.batches += 1
        self.times.append(dt)

        if not box or not box[0].strip():
            self.errors.append(f"第 {self.batches} 批没回（{dt*1000:.0f} ms）")
            return None
        line = box[0].strip()
        if VERBOSE:
            print(f"  -> {line}", file=sys.stderr)
        try:
            act = json.loads(line)
        except json.JSONDecodeError:
            self.errors.append(f"第 {self.batches} 批回的不是 JSON：{line[:80]}")
            return None
        self._check(act)
        return act

    def _check(self, act: dict) -> None:
        n = self.batches
        kind = act.get("type")
        if kind not in VALID_TYPES:
            self.errors.append(f"第 {n} 批动作类型非法：{kind}")
            return
        if kind in PLAY_ACTIONS and act.get("actor") != self.seat:
            self.errors.append(f"第 {n} 批 actor={act.get('actor')}，不是我（{self.seat}）")
        if kind == "dahai":
            if act.get("pai") not in ALL_NAMES:
                self.errors.append(f"第 {n} 批 pai 非法：{act.get('pai')}")
            if not isinstance(act.get("tsumogiri"), bool):
                self.errors.append(f"第 {n} 批 tsumogiri 不是布尔：{act.get('tsumogiri')!r}")

    def close(self):
        try:
            self.proc.stdin.write(json.dumps([{"type": "end_game"}]) + "\n")
            self.proc.stdin.flush()
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def play_one(seat: int, rng: random.Random, verbose: bool) -> dict:
    host = Host(seat)
    stats = {"kyoku": 0, "decisions": 0, "hora": 0, "riichi": 0, "meld": 0,
             "kan": 0}
    scores = [25000] * 4
    #: 供托。bot 在 reach_accepted 里会自己从立直者扣 1000 进这里，
    #: 假 host 也得扣同一笔——否则每有一个立直，两边的账就永远差 1000（不是 bot 错）。
    kyotaku = 0

    host.send([{"type": "start_game", "names": ["H", "o", "s", "t"], "id": seat}])

    for kyoku in range(1, 5):
        # 每局重新造牌山。真实对局也是这样——一局用完就洗新的。
        # 早先几局共用一个墙，第一局就把 84 张摸光了，后面几局直接 break，
        # 于是「三场」其实只打了三局。
        wall = [n for n in NAMES for _ in range(4)]
        # 三张赤五：每种花色把一张普通五换成红的。真麻将 136 张里就是三张，
        # 换成赤的才能测出「赤宝牌加番」和 state 里那笔赤五的账。
        for red in ("5mr", "5pr", "5sr"):
            wall.remove(red[:2])
            wall.append(red)
        rng.shuffle(wall)
        for _ in range(14):  # 王牌区，正常人摸不到
            wall.pop()
        hands = [[] for _ in range(4)]
        for _ in range(13):
            for p in range(4):
                hands[p].append(wall.pop())

        oya = (kyoku - 1) % 4
        tehais = [sorted(hands[p]) if p == seat else ["?"] * 13 for p in range(4)]
        assert sorted(tehais[seat]) == sorted(hands[seat]), (
            f"发出去的和我手上的就不是一份：\n tehais={tehais[seat]}\n hands={hands[seat]}")

        pending: list[dict] = [{
            "type": "start_kyoku", "bakaze": "E", "kyoku": kyoku, "honba": 0,
            "kyotaku": kyotaku, "oya": oya, "dora_marker": wall.pop(),
            "scores": list(scores), "tehais": tehais,
        }]

        actor = oya
        ended = False
        for _ in range(400):
            if not wall:
                break
            tile = wall.pop()
            if actor == seat:
                hands[actor].append(tile)
                pending.append({"type": "tsumo", "actor": actor, "pai": tile})
                act = host.send(pending)
                pending = []
                if act is None:
                    ended = True
                    break
                stats["decisions"] += 1
                if act["type"] == "hora":
                    stats["hora"] += 1
                    ended = True
                    break
                if act["type"] == "reach":
                    # 立直要两步：宣言 → host 广播接受 → 打宣言牌。
                    # 这里必须原样模拟「中间隔一批」，否则测不出 bot 有没有
                    # 把宣言牌存进状态——它很可能第二次去重算，然后打出一张
                    # 已经不听的牌，那是 chombo。
                    stats["riichi"] += 1
                    # 立直棒：真引擎在 reach_accepted 从立直者扣 1000，假 host
                    # 以前漏了这一步，于是「凡有立直的局」对账必差 1000。
                    scores[actor] -= 1000
                    kyotaku += 1
                    pending.append({"type": "reach", "actor": actor})
                    pending.append({"type": "reach_accepted", "actor": actor})
                    act = host.send(pending)
                    pending = []
                    stats["decisions"] += 1
                    if act is None:
                        ended = True
                        break
                if act["type"] in ("ankan", "kakan"):
                    stats["kan"] += 1
                    if act["type"] == "ankan":
                        for x in act["consumed"]:
                            take_from(hands[actor], x)
                        pending.append({"type": "ankan", "actor": actor,
                                        "consumed": act["consumed"]})
                    else:
                        take_from(hands[actor], act["pai"])
                        pending.append({"type": "kakan", "actor": actor,
                                        "pai": act["pai"],
                                        "consumed": act["consumed"]})
                    # 杠完先翻新宝牌，再从牌山摸一张（岭上牌），然后要打牌
                    if len(wall) < 2:
                        ended = True
                        break
                    pending.append({"type": "dora", "dora_marker": wall.pop()})
                    rinner = wall.pop()
                    hands[actor].append(rinner)
                    pending.append({"type": "tsumo", "actor": actor,
                                    "pai": rinner})
                    act = host.send(pending)
                    pending = []
                    stats["decisions"] += 1
                    if act is None:
                        ended = True
                        break
                    if act["type"] == "hora":
                        stats["hora"] += 1
                        ended = True
                        break
                if act["type"] != "dahai":
                    host.errors.append(
                        f"第 {host.batches} 批回了 {act['type']}，现在只会打牌和立直")
                    ended = True
                    break
                played = act["pai"]
                if played not in ALL_NAMES:
                    ended = True
                    break
                try:
                    take_from(hands[actor], played)
                except ValueError:
                    print(f"DEBUG 第{kyoku}局 actor={actor} played={played}", file=sys.stderr)
                    print(f"DEBUG 假host手牌({len(hands[actor])})={sorted(hands[actor])}", file=sys.stderr)
                    raise
                pending.append({"type": "dahai", "actor": actor, "pai": played,
                                "tsumogiri": bool(act.get("tsumogiri"))})
            else:
                pending.append({"type": "tsumo", "actor": actor, "pai": "?"})
                played = hands[actor].pop()
                hands[actor].append(tile)  # 摸进来顶上，保持 13 张
                pending.append({"type": "dahai", "actor": actor, "pai": played,
                                "tsumogiri": True})
                # 这一批单独发给 bot：它可能荣和，也可能鸣。
                # 以前这里直接攒进 pending 不发，所以 _on_opponent_discard
                # 那条路一次都没被走过。
                act = host.send(pending)
                pending = []
                stats["decisions"] += 1
                if act is None:
                    ended = True
                    break
                if act["type"] == "hora":
                    stats["hora"] += 1
                    ended = True
                    break
                if act["type"] in ("pon", "chi", "daiminkan"):
                    stats["meld" if act["type"] != "daiminkan" else "kan"] += 1
                    for x in act["consumed"]:
                        take_from(hands[seat], x)
                    pending.append({"type": act["type"], "actor": seat,
                                    "target": actor, "pai": played,
                                    "consumed": act["consumed"]})
                    if act["type"] == "daiminkan":
                        # 杠要翻一张新宝牌，再从牌山摸一张顶上（岭上牌）
                        if len(wall) < 2:
                            ended = True
                            break
                        pending.append({"type": "dora",
                                        "dora_marker": wall.pop()})
                        rinner = wall.pop()
                        hands[seat].append(rinner)
                        pending.append({"type": "tsumo", "actor": seat,
                                        "pai": rinner})
                    # 广播鸣牌，然后问打哪张（和立直同构的第二段）
                    act = host.send(pending)
                    pending = []
                    stats["decisions"] += 1
                    if act is None:
                        ended = True
                        break
                    if act["type"] == "hora":
                        stats["hora"] += 1
                        ended = True
                        break
                    if act["type"] != "dahai":
                        host.errors.append(
                            f"第 {host.batches} 批鸣完回的是 {act['type']}，应该是 dahai")
                        ended = True
                        break
                    played = act["pai"]
                    take_from(hands[seat], played)
                    pending.append({"type": "dahai", "actor": seat,
                                    "pai": played, "tsumogiri": False})
                    actor = (seat + 1) % 4
                    continue

            actor = (actor + 1) % 4

        # 局末：假装有人和了一把，给一个点数守恒的 deltas。
        # 这不是为了打分，是为了让下一局 start_kyoku.scores 真的变——
        # 不变的话 bot 那边的对账永远是 25000 对 25000，测不出任何东西。
        winner = rng.randrange(4)
        loser = (winner + 1) % 4
        pts = rng.choice([1000, 2000, 3900, 8000, 12000])
        deltas = [0, 0, 0, 0]
        # 供托跟真规则一样归和牌者：立直时已经先扣了，这里把它加回给赢家。
        deltas[winner] = pts + kyotaku * 1000
        deltas[loser] = -pts
        scores = [a + b for a, b in zip(scores, deltas)]
        kyotaku = 0
        pending.append({"type": "hora", "actor": winner, "target": loser,
                        "deltas": deltas})
        pending.append({"type": "end_kyoku"})
        host.send(pending)
        stats["kyoku"] += 1

    host.close()
    traceback = [x for x in host.stderr_lines if "Traceback" in x]
    audit_bad = [x for x in host.stderr_lines if "对账失败" in x or "我自己算" in x]
    if traceback:
        print("---- bot stderr (tail) ----", file=sys.stderr)
        print("\n".join(host.stderr_lines[-40:]), file=sys.stderr)
        print("---- end ----", file=sys.stderr)
    return {
        "stats": stats,
        "batches": host.batches,
        "times": host.times,
        "errors": host.errors,
        "tracebacks": traceback,
        "audit_bad": audit_bad,
    }


def main() -> int:
    n = 3
    for a in sys.argv[1:]:
        if a.isdigit():
            n = int(a)
    rng = random.Random(20261205)

    errors: list[str] = []
    times: list[float] = []
    tot_batches = tot_dec = tot_hora = tot_riichi = tot_meld = tot_kan = 0
    tot_audit_bad = 0

    for i in range(n):
        r = play_one(0, rng, VERBOSE)
        tot_batches += r["batches"]
        tot_dec += r["stats"]["decisions"]
        tot_hora += r["stats"]["hora"]
        tot_riichi += r["stats"]["riichi"]
        tot_meld += r["stats"]["meld"]
        tot_kan += r["stats"]["kan"]
        times.extend(r["times"])
        errors.extend(f"场{i+1}: {e}" for e in r["errors"])
        errors.extend(f"场{i+1}: stderr 有 traceback" for _ in r["tracebacks"])
        errors.extend(f"场{i+1}: 对账不一致 — {e}" for e in r["audit_bad"])
        tot_audit_bad += len(r["audit_bad"])
        print(f"  场{i+1}: {r['stats']['kyoku']} 局, {r['batches']} 批, "
              f"{r['stats']['hora']} 次报和, {r['stats']['riichi']} 次立直, "
              f"{r['stats']['meld']} 次鸣牌, {r['stats']['kan']} 次杠, "
              f"{len(r['errors'])} 个错误, "
              f"对账{'有问题' if r['audit_bad'] else '一致'}")

    times.sort()
    p50 = times[len(times) // 2] * 1000 if times else 0
    p99 = times[min(int(len(times) * 0.99), len(times) - 1)] * 1000 if times else 0
    print(f"\n合计 {n} 场 {tot_batches} 批、{tot_dec} 次决策、"
          f"{tot_hora} 次报和、{tot_riichi} 次立直、{tot_meld} 次鸣牌、"
          f"{tot_kan} 次杠")
    print(f"每批耗时  p50 {p50:.1f} ms   p99 {p99:.1f} ms   max {max(times)*1000:.1f} ms")
    over = [t for t in times if t > 0.1]
    print(f"  超过 100 ms 的有 {len(over)} 批 / 共 {len(times)} 批")

    if errors:
        print(f"\n{len(errors)} 个问题：")
        for e in errors[:20]:
            print(f"  - {e}")
        return 1
    print("零错误")
    return 0


if __name__ == "__main__":
    sys.exit(main())
