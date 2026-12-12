# 轻量化本地 bot

一个用 Python 标准库跑的日本立直麻将 bot，走 mjai 协议。

目标不是「打得好」，是**每一层都能单独关掉做对照**——所以先有可复现的基线，
再加每一层，加一层验一层。

文档分三层看：**这份**管「怎么跑起来」和「现在到哪了」；**`待办事项.md`** 管「接下来
做什么、什么算做完」；**`开发记录.md` / `测试日志.md`** 是账本（每轮做了什么、跑出什么
数），只查不改。9.1 起的原文按阶段在 `开发记录-分卷/` 里（一字未删，引用照旧用编号）。
其余几份（工程文档、设计稿、参数语义、数据管线、危险度因子表）按最后
那张索引找。

---

## 现在的状态（2026-12-12 19:53 复核）

> **唯一成体系的 600 场快照是下表（9.195 口径）。** 之后默认又改了三处、**600 场没重测**：
> `menzu` 1.8285 → **2.7**、`winrate.discard` 默认**开**、`meld.yaku_risk_pts` 默认 **4000**。更早的基线是样本不独立的旧口径，**不能和这张表相减**。

| 项                      | 值                                                                                                                                                                                                                 |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 代码快照                | `开发记录.md` **9.215**；`all` 含 planner 和 `value` depth 1                                                                                                                                                       |
| 自测                    | **1,668 项 / 26 文件**（`python run_tests.py`，约 16 秒）                                                                                                                                                          |
| `600 off`（回归守门）   | **2.31 / 28,576** / 和了 24.1% / 放铳 12.6% / 立直 28.6% / 流局 16.8% / 鸣牌 0.355 / 杠 0.036 / 满1 33.8% / 奖励 **+11.326**（顺位 `{4:117, 3:134, 2:165, 1:184}`）                                                |
| `600 all`（效果基线）   | **2.22 / 29,442** / 和了 26.3% / 放铳 12.7% / **立直 24.7%** / **流局 15.3%** / 鸣牌 **0.585** / 杠 0.024 / 满1 **40.8%** / 满2 **14.3%** / **满3 3.1%** / 奖励 **+15.759**（顺位 `{4:103, 3:135, 2:154, 1:208}`） |
| `600 all` 结局构成      | 自摸 6.7% / 荣和 19.6% / 放铳 12.7% / 被自摸 19.1% / 横移动 26.6% / 流局 15.3%（六类互斥、合计 5,800 = 局数；0 号位 vs 3 SimpleAgent 口径）                                                                        |
| 引擎判非法 / 决策层异常 | **0 / 0**                                                                                                                                                                                                          |

**两行 `600` 都是 vs 3 SimpleAgent 口径——只确认没崩，不是战绩证据；判「好不好」别用这个口径。**

---

## 一分钟上手

```powershell
cd D:\桌面\轻量化本地bot测试

python tools\game\fake_host.py 10       # 假 host 跑 10 场，看协议层对不对
python tools\game\run_env.py 6          # 真引擎跑 6 场（要 pip install riichienv）
python tests\test_feat.py               # 一个自测
```

**所有脚本都能从任何目录运行**（路径走 `mjbot/paths.py`，按 `__file__` 定位项目根），
也能用 `python -m tools.corpus.replay` 那种方式。

---

## 换到别的工作区

项目可以整体搬走，没有写死的绝对路径。哪些要带：

| 目录 / 文件                                      | 大小                   | 要不要带                                                                                                         |
| ------------------------------------------------ | ---------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `mjbot/` `tests/` `tools/` `bot.py` 和所有 `.md` | ~12 MB                 | **带**，全部源码和文档                                                                                           |
| `vendor/`                                        | 3 MB                   | **带**，上游代码和 5 处本地改动（ROCm wheels 1,085 MB 于 2026-12-12 删了）                                       |
| `牌谱/`                                          | 310 MB / 19,441 个文件 | 不带——但重下要时间。`human_new/` 16,713 份是**当前语料**；旧语料和过期标定 dump 已删（2026-12-12）               |
| `牌谱真/`                                        | 79 MB / 1,500 份       | **不可原样重转**（旧源已删）；文件在就能用，重抽会换一批牌                                                       |
| `牌谱真200/`                                     | 10 MB                  | **别删**，上一轮的对照基线；**不是 `牌谱真` 的子集**（2026-12-12 用 MD5 核对，同名文件内容不同，两边是不同抽样） |
| `artifacts/`                                     | 49 MB                  | 都能重跑出来                                                                                                     |
| `__pycache__/` `.pytest_cache/`                  | —                      | 不带                                                                                                             |

只带前两行也能跑起来：新工作区第一次执行 `python tools/corpus/make_corpus.py`
重新生成 `牌谱真/`（从 `牌谱/human_new/` 抽；`make_corpus.py -n 16713` 是让 `human_new`
全量转写成 mjai 的那条路）。Python 环境没锁在文件里：换机器先跑
`python tools/train/check_env.py`；`riichienv` 是跑对局的硬依赖，`numpy` / `pandas`
只有标定脚本用。

---

## 目录

```
bot.py                入口：一行进、一行出（mjai stdio）
README.md             这份
麻将bot-工程文档.md    协议规范 + 模块划分（「接在哪」）
麻将bot-设计稿.md      从零设计的思路（「怎么想」）
参数语义.md            每个可调参数的语义、类型、取值范围（调参时查）
开发记录.md            施工台账 + 怎么验的 + 踩过的坑（分卷在 `开发记录-分卷/`）
测试日志.md            哪次跑出了什么数、结论是什么

mjbot/                核心包，没有这个包什么都跑不了
  tiles.py            牌的表示（0..33）、牌名互转、赤五
  shape.py            和了型、听牌张、向听数（查表 + 递归兜底）
  struct.py           结构分：面子/搭子档位、成型面子数
  state.py            局面：手牌、牌河、副露、宝牌、分数、巡目
  rule.py             执行器：Weights 权重、候选打分、纯牌效基线
  feat.py             特征提取：自己侧 / 对手侧×3 / 场况
  scope.py            范围与滞回：巡级状态机（默认不设限）
  meld.py             副露与杠判断（默认开）
  riichi.py           立直判断（默认开）
  winrate.py          和牌率：从此刻起自己最终和的概率
  potential.py        役种潜力：24 项役的进度、门禁、役满曲线
  planner.py          局级：激进度、三维权重、点差门槛（默认关）
  meta.py             决策依据日志（meta.show），默认关
  value.py            和了期望（depth 1 默认开，depth 2 关）
  style.py            可选风格层（默认关）
  danger.py           危险度查表
  yaku.py             役种判定、拆法枚举、高点法
  score.py            符与基本点、满贯封顶、支付与切上
  act.py              事件 → 该做什么 → mjai 动作
  mjai.py             事件语义：什么算决策点、立直两段怎么对齐
  paths.py            所有路径的唯一出处

tools/                可以独立跑的脚本
  game/               fake_host  run_env  bench_*  outcome  reward  knobs  lineup_2v2
  corpus/             mjlog2mjai  replay  yaku_stats  make_corpus
  tune/               tune_executor  tune_meld  tune_kind  quad  quad_scan
                      duel  vs_baseline  ablation_meld  lineup_practice  ab_test
  check/              标定 fit_* ／ 探针 probe_* ／ 闸门与工具：
                      baseline  sweep_*  compare_rules  check_hand  build_table
                      meta_stats  fmt_md_tables  audit_docs  audit_knobs  seeds
  live/               riichi_bot.py（riichi.dev 线上壳：validate / ranked）
  train/              check_env.py

vendor/               上游代码（5 处本地改动）+ riichienv-ml/ 训练管线
tests/                自测，26 个文件 1,668 项（入口 `run_tests.py`）
牌谱/                 人类语料 + 引擎生成的 mjai
  human_new/          **16,713 份天凤半庄 .mjlog = 当前语料**（读之前要先转写）
  *.jsonl *.npz       引擎自对抗的 mjai + 标定 dump，都能重跑
牌谱真/               从人类语料抽 1,500 份转成的 mjai（标定、回放）
牌谱真200/            上一轮的 200 份对照（**与 `牌谱真` 不同抽样，不是子集**）
artifacts/            产物，**都能重跑**：decks/ meta-logs/ reports/ logs/
```

`牌谱` / `牌谱真` 这两个中文目录名是历史遗留，没改——里面两万多个文件，改名要动路径长度，不值当。

---

## 怎么跑

```powershell
# ── 自测：1,668 项，一条命令跑完 26 个文件（2026-12-12 19:53 复核） ──
python run_tests.py            # 并行跑，约 16 秒，带逐文件汇总表
python -m pytest tests/ -q     # 同一批断言，125 条测试函数，约 18 秒
                               #   pytest 的收益：-k 选单条、失败给函数名
                               #   两条入口共用 check()，不会出现数不一样
python tests\test_shape.py        # 和了型 / 听牌张 / 向听              24
python tests\test_state.py        # 副露明暗、赤五的账、加杠            30
python tests\test_struct.py       # 结构：面子手向听分层                8
python tests\test_score.py        # 符与点数                            47
python tests\test_yaku.py         # 役种判定（含役满）                  71
python tests\test_feat.py         # 特征层：口径、筋、in_game 开关      83
python tests\test_scope.py        # 范围与滞回：拦不拦、进快出慢       121
python tests\test_bot.py          # 端到端（mjai 协议）                 22
python tests\test_act.py          # 决策层：立直、杠、鸣牌、d_points   121
python tests\test_replay.py       # replay 层                           31
python tests\test_outcome.py      # 局终结局构成六类互斥                   31
python tests\test_meld.py         # 副露判断：三维打分、路线成本、役种 169
python tests\test_danger.py       # 危险度表：筋、现物、中张            13
python tests\test_dora.py         # 赤宝牌：记在哪、打哪张              48
python tests\test_kind.py         # 牌种 15 档：三种风、连风、查表      66
python tests\test_planner.py      # 局级 planner：锚点、权重、点差门槛、接线 179
python tests\test_potential.py    # 二十四项役种潜力分：门禁与 grad    228
python tests\test_riichi.py       # 立直判据：番符、加权枚数、期望      90
python tests\test_style.py        # 风格层：kind / suit 补丁            51
python tests\test_weights.py      # 执行器权重与护栏                    21
python tests\test_winrate.py      # 和牌率表 + 接进三处的口径           53
python tests\test_value.py        # 打牌层：手牌价值、两条深度          36
python tests\test_seat_cfg.py     # 座位级配置：9 个键都推得动          54
python tests\test_tiers.py        # 实验档位：只许覆盖 enabled          22
python tests\test_knobs.py        # 扫参出口：185 字段单一来源             49
python tests\test_table.py        # 向听表 vs 递归，86,663 手对拍（不计入总数）

# ── 对局 ───────────────────────────────────────────────────
python tools\game\fake_host.py 30          # 假 host，验协议层
python tools\game\run_env.py 12            # 真引擎，座位 0 走我们自己的 bot
python tools\game\run_env.py 12 --simple   # 座位 0 换回简化代理，做对照
python tools\check\baseline.py 150 all     # 回归冒烟：vs 3 个简化代理（只确认没崩）
python tools\tune\vs_baseline.py 400 all        # 1 个座位 vs 3 个当前版本 bot
python tools\tune\duel.py 600 all off           # 2v2：恒对家、每种子两场（配对单位=种子）
python tools\tune\quad.py --n 400 --group 4 "gain_kan=3.2" "gain_kan=2.6" "gain_kan=3.8" "gain_kan=2.0"
python tools\tune\quad_scan.py --n 1200 --spread "chanta=3.0" "chanta=3.5" ...   # 扫参：N 个配置（4 的倍数）随机分组粗排
python tools\tune\quad_scan.py --n 4800 --spread "yaku=0.140" "yaku=0.142" ...  # 扫执行器权重（9.126 打通入口，9.127 跑完：全平）
python tools\game\bench_concurrent.py 12 4 # 三种并发方式比速度
python tools\game\bench_instances.py 12 2  # 12 个实例同时跑，收决策日志
python tools\game\bench_batched.py 8       # 单进程批 N 个 env（MJX 那种）
python tools\game\bench_scale.py 8 12 16 20 24   # 往上顶，看核和内存哪个先卡

# ── 线上（riichi.dev） ─────────────────────────────────────
python tools\live\riichi_bot.py --selftest     # 不联网自检（12 条）
python tools\live\riichi_bot.py validate       # 过验证，不进排位
python tools\live\riichi_bot.py ranked --games 0   # 排位；0 = 无限场数（默认 1 场）
                       # token：MJAI_BOT_TOKEN 优先，否则读项目根 _mjai_token.txt

# ── 牌谱 ───────────────────────────────────────────────────
python tools\corpus\make_corpus.py         # 从 human_new 抽 200 份转 mjai
python tools\corpus\make_corpus.py -n 16713  # human_new 全量转写（16713 份）
python tools\corpus\mjlog2mjai.py 目录\ -o 输出\   # 天凤 .mjlog → mjai
python tools\corpus\yaku_stats.py          # 役种分布 → artifacts/reports/
python tools\corpus\replay.py 牌谱真\ -o artifacts\decks\决策表.jsonl
python tools\corpus\replay.py 牌谱真\ --me 2       # 站在第 2 家视角
python tools\corpus\replay.py 牌谱真\ --verify     # 重放校验
python tools\corpus\replay.py 旧.jsonl --diff 新.jsonl

# ── 标定 ───────────────────────────────────────────────────
python tools\tune\tune_kind.py 1500         # 牌种 15 格 + kind_n 10 格 + 七个标量（条件 logit，约 8 分钟）
python tools\tune\tune_executor.py         # 打牌：一致率、偏好、天花板（牌种仍是二分，别用它标牌种）
python tools\tune\tune_meld.py             # 鸣牌：混淆矩阵、门清 vs 已副露

# ── 校验 ───────────────────────────────────────────────────
python tools\check\compare_rules.py 3000 closed   # 拿引擎当标准答案对拍
python tools\check\check_hand.py "22334455m234s234p" 3m ron
python tools\check\build_table.py                 # 重建向听表（约 100 秒）
python tools\check\probe.py                       # 性能探针
python tools\check\probe_plan.py 30               # 局级 planner：激进度分布、改了几次选牌
python tools\check\probe_gate.py 100              # 门槛：最后一局触发多少、要几番、追没追上
python tools\tune\ablation_meld.py 200            # 副露三维 leave-one-out（每种子坐四个座位）
python tools\tune\lineup_practice.py 400          # 陪练组 A/B/C/D + 现役，自对抗轮流轮空
python tools\check\fmt_md_tables.py --write      # 把 md 表格按显示宽度重排（中文占两格）
python tools\check\audit_docs.py                  # 文档里的参数值 vs 代码默认值
python tools\check\audit_knobs.py --strict        # 新配置类有没有 `--set` 出口
python tools\check\meta_stats.py                  # 读日志，看选择有多稳

python bot.py 0            # 真接 host 时用这个：读 stdin 写 stdout

pip install riichienv      # 真引擎，只用标准库跑不了
```

`check_hand.py` 的手牌写紧凑记法，**含和牌张**；有副露时是 `3*need+2` 张（1 组副露写 11 张）。
开关：`--riichi --oya --dora:N --ura:N --red:N`、`--fuuro:234m`、
`--fuuro:ankan:1111m` / `--fuuro:daiminkan:1111m`（暗明符不同，必须分开写）、
局信息役 `--ippatsu --haitei --houtei --rinshan --chankan --tenhou --chiihou`。

---

## 现在能做什么

天凤规则：17 个普通役 + 12 种役满。没实现的役种返回 `unknown`、**不发 `hora`**，在 stderr 记一条——宁可少赢一次，也不发 host 判无役的动作（4011 份真牌谱里 `unknown` 是 0）。

```
1 番   立直、一发、门清自摸、平和、一杯口、断幺九、
       海底摸月、河底捞鱼、岭上开花、抢杠、役牌
2 番   三色同顺(副1)、一气通贯(副1)、混全带(副1)、七对子、
       对对和、三暗刻、三色同刻、小三元、混老头
3 番   二杯口、混一色(副2)、纯全带(副2)      6 番   清一色(副5)

单倍   国士、四暗刻、大三元、小四喜、字一色、绿一色、清老头、九莲、天和、地和
双倍   国士十三面、四暗刻单骑、大四喜、纯正九莲
```

- **符与点数**：底符 20，七对子固定 25、平和自摸固定 20、平和荣和 30、副露和牌凑成 20 符按 30 算；支付额**每笔各自切上到 100**（30 符 3 番自摸 4000、荣和 3900）。
- **宝牌**：赤宝在状态层按原始牌名计数后加减维护；里宝只在别人的 `hora` 事件里出现，报和时传 0、只能事后重算。
- **杠**：暗杠 / 大明杠 / 加杠都通，符按明暗分四档（暗杠 幺九字牌 32 / 中张 16，明杠 16 / 8）；加杠是**替换**已有的碰、暗杠不破门清、立直后不能加杠、立直后暗杠要求听牌张不变。
- **振听**：打牌振听 / 同巡振听 / 立直见逃三种都得自己推；判据是「形式和牌」而不是「有役却不和」，打牌振听查的是听牌集合、不是正在和的这一张。
- **一手牌多种解释**：同一拆法内能归顺子就归顺子（符更多、三暗刻/四暗刻才成立），跨拆法按点数 → 番数 → 符数取高点法。

---

## 打哪张：特征 + 执行器

打牌 = **特征层排序 + 执行器打分**。`mjbot/feat.py` 把局面抽成 `SelfView`（自己侧）/ `OppView×3`（三家）/ `TableView`（场况）三块，**分开存、不揉在一起**；自己侧一律「打完一张之后」的口径，`in_game=False` 才允许把全知信息作为监督标签带进来（`Features.truth`，不进特征）。
`mjbot/rule.py` 先按向听数硬门槛筛批（向听不参与打分），再在批内按 `eff` / `struct` / `menzu` / `yaku` / `safety` / `dora` / `red` / `kind` 加权求和取最高。

权重现值见 `mjbot/rule.py:233` 的 `Weights`；`kind` 表、标定过程和参数语义见 `麻将bot-设计稿.md`、`参数语义.md`。`winrate.discard` 默认开时 `act._speed_weights` 会把 `eff` 置 0、由 `winrate` 承担速度维。

---

## 决策依据日志（`meta.show`，默认关）

```powershell
$env:MJ_META='1'                          # 打开，动作里多一个 meta 字段
$env:MJ_META_LOG='artifacts/meta-logs/x'  # 顺手写 jsonl，并发时每进程一个文件
```

每张打出去的牌都带着 top3 候选、分数和理由：

```json
{"type":"dahai","actor":0,"pai":"9m","tsumogiri":false,
 "meta":{"show":{"title":"2 向听 · 有效 26 · 门清",
   "items":[
     {"label":"打 9m","pais":["9m"],"value":"28.00","note":"有效 26 · 幺九 +0.65 · 无筋"},
     {"label":"打 S", "pais":["S"], "value":"27.00","note":"有效 25 · 客风 +0.74 · 无筋"}]}}}
```

两条边界：它不能是协议必需的（Mortal 的 `Metadata` 没有 `deny_unknown_fields`，
带上不会炸，但渲染 HUD 的是 Akagi，mjai.app 上没有），也不能影响决策（只读特征、
只生成描述，坏掉的最坏后果是日志难看，不是 chombo）。

---

## 下一步

待办见 `待办事项.md`。

---

## 其他文档

| 要回答什么                           | 看哪份                                                       |
| ------------------------------------ | ------------------------------------------------------------ |
| 协议怎么收发、进程怎么切、模块怎么分 | `麻将bot-工程文档.md`                                        |
| 当初怎么想的、为什么是三层架构       | `麻将bot-设计稿.md`                                          |
| 这个参数什么意思、取值、改过什么名   | `参数语义.md`                                                |
| 每一步做了什么、怎么验的、踩过哪些坑 | `开发记录.md`                                                |
| 接下来做什么、什么算做完             | `待办事项.md`                                                |
| 哪次跑出了什么数、结论是什么         | `测试日志.md`                                                |
| 换一个会话接手：要读什么、现状快照   | `HANDOFF.md`（**快照可能滞后，以本文件「现在的状态」为准**） |
| 每张牌的威胁因子怎么来的             | `危险度因子表.md`                                            |
| 语料从哪来、探针怎么用、批次账       | `数据管线.md`                                                |
