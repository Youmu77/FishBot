"""副露事件的两种口径。**两个语义、两个名字，不许混用。**

## 为什么要有这个文件

审计 `tools/` 下的探针（2026-12-11 20:1x）发现：算「副露」的元组被抄了 **18 份**，
用的是 **4 个名字**：

| 名字 | 含 `ankan` | 出现处 |
|---|---|---|
| `MELD_ADD` | **是** | 10 处（`probe_meld_dist.py`、`probe_2meld_human.py`、`probe_meld_points.py` …） |
| `MELD_KINDS` | 否 | `probe_hora_value.py` |
| `MELD_CALL` | 否 | `probe_v_human.py` |
| `MELD_TYPES` | 否 | `probe_claim_legal.py` |

同名不同义迟早算错——`probe_meld_dist.py` 就因此和 bot 侧差了 0.011 的均值、
0.8pp 的满1（见 `测试日志.md`（已删） 2026-12-11 20:04）。所以拆成两个具名常量，
以后别在探针里现定义。

## 哪个是正本

**`MELD_OPEN` 是「副露」的正本口径。** `tools/game/run_env.py:592-610` 的
「n 副露率」只数 `pon` / `chi` / `daiminkan`：

- **暗杠不算**：它不亮牌，对手看不到，不是「副露」的字面意思；
- **加杠不算**：它是把已有的碰换掉，**组数不变**（`run_env.py:605` 把杠单独数进 `kans`）。

拿人类分布去比 `quad.py` / `quad_scan.py` 输出的 `满1 / 满2 / 满3` 时，
**必须用 `MELD_OPEN`**。

`MELD_ADD_KAN` 是「我摆了几组面子」的字面意思（含暗杠），只在明确要数暗杠时用。
"""

#: **正本口径**：明副露。和 `run_env.py:603` 一致，跨侧对比用它。
MELD_OPEN: tuple[str, ...] = ("chi", "pon", "daiminkan")

#: 含暗杠的口径。只在「摆了几组面子」那种字面统计里用。
MELD_ADD_KAN: tuple[str, ...] = ("chi", "pon", "daiminkan", "ankan")

#: 只数杠（暗杠 + 加杠）。`run_env.py` 把它单列进 `kans`，不进副露。
KAN_ONLY: tuple[str, ...] = ("ankan", "kakan")
