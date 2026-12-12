"""对比两批决策日志：scope 关 vs 开。

     python tools/check/meta_diff.py 12x2-base 12x2-scope

按 seed 分组的，因为打牌变了之后整局走向就不同，行号对不上。
"""
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mjbot.paths import ARTIFACTS

ROOT = ARTIFACTS / "meta-logs"


def load(name: str) -> list[dict]:
    d = ROOT / name
    if not d.is_dir():
        sys.exit(f"没有这个目录：{d}")
    rows = []
    for p in sorted(d.glob("meta-*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def summarize(name: str, rows: list[dict]) -> dict:
    n = len(rows)
    lv = Counter(round(float(r.get("scope_level") or 0), 2) for r in rows)
    blocked = sum(1 for r in rows if r.get("blocked"))
    # 选中的那张有多危险（0 现物 / 1 筋 / 2 都没）
    worst = Counter(max(r["chosen_danger"]) for r in rows if r.get("chosen_danger"))
    # 第一名的分数和选中那张的差——范围生效时会 > 0
    gaps = [r["top"][0]["score"] - r["chosen_score"]
            for r in rows
            if r.get("top") and r.get("chosen_score") is not None]
    return {
        "name": name, "n": n, "level": lv, "blocked": blocked,
        "worst": worst, "gaps": gaps,
    }


def show(s: dict) -> None:
    n = s["n"]
    print(f"\n=== {s['name']}（{n} 行）===")
    print(f"  守势档位：{dict(sorted(s['level'].items()))}")
    print(f"  被范围拦掉过候选：{s['blocked']} 行（{s['blocked'] / n * 100:.1f}%）")
    print("  选中牌的最坏危险度：")
    for k in (0, 1, 2):
        c = s["worst"].get(k, 0)
        tag = "现物" if k == 0 else "筋" if k == 1 else "都没"
        print(f"    {k} {tag}  {c:5d}  {c / n * 100:5.1f}%")
    g = s["gaps"]
    if g:
        nonz = sum(1 for x in g if x > 1e-9)
        print(f"  选中的不是最高分：{nonz} 行（{nonz / n * 100:.1f}%），"
              f"平均让出 {sum(g) / len(g):.2f} 分")


def main() -> int:
    argv = sys.argv[1:]
    if len(argv) == 1:
        # 早先写成「不够两个就整组退回默认」，于是 `meta_diff.py A` 静默拿 A 和
        # 12x2-scope 比，看的人不会发现少给了一个。宁可停在这里。
        print("要给两个目录名；都不给才用默认的 12x2-base / 12x2-scope")
        return 2
    a, b = (argv[0], argv[1]) if len(argv) >= 2 else ("12x2-base", "12x2-scope")
    ra, rb = load(a), load(b)
    sa, sb = summarize(a, ra), summarize(b, rb)
    show(sa)
    show(sb)
    print("\n=== 差 ===")
    print(f"  决策点  {sa['n']} → {sb['n']}  ({sb['n'] - sa['n']:+d})")
    for k in (0, 1, 2):
        x, y = sa["worst"].get(k, 0), sb["worst"].get(k, 0)
        tag = "现物" if k == 0 else "筋" if k == 1 else "都没"
        print(f"  选择落在 {k} {tag}：{x / sa['n'] * 100:5.1f}% → {y / sb['n'] * 100:5.1f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
