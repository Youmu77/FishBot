# 轻量化本地 bot

一个用 Python 标准库跑的日本立直麻将 bot，走 mjai 协议。

目标不是「打得好」，是**每一层都能单独关掉做对照**——所以先有可复现的基线，
再加每一层，加一层验一层。

文档分三层看：**这份**管「怎么跑起来」和「现在到哪了」；**`待办事项.md`** 管「接下来
做什么、什么算做完」；**`开发记录.md`** 是账本（每轮做了什么、跑出什么
数），只查不改。0.9.1 起的原文按阶段在 `开发记录-分卷/` 里（一字未删，引用照旧用编号）。
其余几份按最后那张索引找。

---

## 现在的状态（2026-12-15 06:08 复核）

> **本表只放「验收口径」，不放战绩。** 最后一份成体系的 600 场战绩是 0.9.195 口径（数字在
> `开发记录.md` 卷 8 查），之后默认又改过：`menzu` 1.8285 → **2.7**、
> `winrate.discard` 默认**开**、`meld.yaku_risk_pts` 默认 **4000**、**`speed_weight` 每半庄随机
> 1.10~1.60（0.10.6 起；0.9.219~0.10.5 是 1.35~1.80）、`potential.yaku_pref_scale` 默认 0.35
> （0.10.6 起；0.10.0~0.10.5 是 0.5）、0.10.4 `_WIN_RATE` / `_YAKU_PREF` 新表保留——0.10.6 基线
> = 1.10~1.60 × 0.35 × 0.10.4 新表**，即 0.10.5 第二轮 2×2 的第四格（四格最好，2.4424 / +3.188）。
> 依据：第二轮 8,000 半庄里 0.35 主效应顺位 −0.0932（t −5.55）、奖励 +5.170（t +5.74），
> 三副露局占比 −1.433pp（t −13.33）、每局鸣牌 −0.076（t −19.86）、和了 +1.354pp（t +6.30）；
> 区间 1.10~1.60 主效应顺位 −0.0306（t −2.65）、奖励 +1.807（t +3.02），交互不过线（t +0.76）。
> 第一轮里 0.10.4 手调表在 1.35~1.80 下曾判负（1−0 顺位 +0.0629，t +3.19），用户决定保留新表。
> 仍没有新的全量绝对基线，别和旧数字相减。更早的基线是样本不独立的旧口径。
> **0.10.7（2026-12-15）口径修正**：`MeldContext.n_melds` 只数明副露（`state.n_open_melds`，暗杠不算）——暗杠后下一次吃 / 碰回到正确的那一格。
> **0.10.8（2026-12-15）混全带补副露**：进度分子改 `_yao_groups(counts13) + _meld_yao_groups(melds)`（结构化副露逐组带幺算 1 组）；`_chanta_dead` 同时看副露——不带幺的副露组判死（中张碰 / 吃 234 / 中张暗杠 → 混全带 0）。
> **0.10.9（2026-12-15）对对和第二版**：暗刻固定 9、明刻固定 7；对子 = 尚未出现的加权枚数（`TENPAI_KIND_WEIGHT` 15 档）；取全手最高的 5 个刻子/对子求和，组数 ≤3 ×0.65 / =4 ×0.85 / ≥5 ×1.0，20 分满分 → `prog = min(1, 折后分/20)`；之后 `_drop` 与口径 B 曲线不变。旧 `done/want` 与 `r` 阻力移除。
> **0.10.10（2026-12-15）混全带刻子死判收窄**：手牌中张刻子一票否决的范围从 2~8 收窄到 4~6（`_chanta_dead` 与 `_whole_yaku_blocked` 同步）；2/3/7/8 刻子不再判死（仍不计带幺组）。+8 回归 → 1,728 全过、40 半庄冒烟 0 错。**未上线**（线上仍是 0.10.9）。

| 项       | 值                                                                                                                                                                                                                                                  |
| -------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 代码快照 | `开发记录.md` **0.10.10**；`all` 含 planner 和 `value` depth 1                                                                                                                                                                                      |
| 自测     | **1,728 项 / 26 文件**（`python run_tests.py`，约 20 秒）                                                                                                                                                                                           |
| 回归冒烟 | **四席全 `all` 的 40 半庄**（`quad.py --n 40 all all all all`）；引擎判非法 **0** / 决策层异常 **0**                                                                                                                                                |
| 线上     | 0.10.9 曾上线 ranked（2026-12-15 10:56~11:34，打完第 19 场后按用户要求下线；日志 `线上日志/线上-0.10.9-ranked-2026-12-15.log`）；0.10.7 曾上线（10:07 下线）；0.10.8、0.10.10 未上线；历史战绩看 [riichi.dev/bots/775](https://riichi.dev/bots/775) |

**日常验收只有两条：`run_tests.py` + 四席全 `all` 的 40 半庄冒烟。** 0.10.6 起线上每半庄随机 `speed_weight` 1.10~1.60（0.9.219 起是 1.35~1.80），「逐位不变」不再复现（0.9.229 定口径）；冒烟只回答「跑得完、非法 0、异常 0」，不判强弱——判强弱走 `duel.py` / `quad.py`。`simple.py 150` 只看崩不崩（模块档位 0.9.231 已删）。

---

## 一分钟上手

```powershell
cd D:\桌面\轻量化本地bot测试

python tools\game\fake_host.py 10       # 假 host 跑 10 场，看协议层对不对
python tests\test_feat.py               # 一个自测
python tools\game\run_env.py 6          # 真引擎跑 6 场（要 pip install riichienv）
```

**所有脚本都能从任何目录运行**（路径走 `mjbot/paths.py`，按 `__file__` 定位项目根），
也能用 `python -m tools.corpus.replay` 那种方式。

---

## 目录

```
bot.py                 入口：一行进、一行出（mjai stdio）
mjbot/                 核心包，没有这个包什么都跑不了
  tiles shape struct   牌的表示 / 和了型与听牌张 / 向听 / 结构分
  state rule feat      局面 / 执行器 Weights / 特征提取
  scope meld riichi    范围与滞回 / 副露与杠 / 立直
  winrate potential    和牌率 / 24 项役种潜力
  planner meta value   局级 planner / 决策依据日志 / 和了期望
  style danger yaku    风格层 / 危险度查表 / 役种判定
  score act mjai paths 符与点数 / 事件调度 / 事件语义 / 路径唯一出处
tools/                 可以独立跑的脚本
  game/   corpus/      对局与基准 / 牌谱转换
  tune/   check/       扫参与标定 / 探针与四道闸
  live/   train/       线上壳（riichi.dev）/ 环境检查
tests/                 自测，26 个文件 1,728 项（入口 `run_tests.py`）
牌谱/                  人类语料 + 引擎生成的 mjai
  human_new/           **16,713 份天凤半庄 .mjlog = 当前语料**（读之前要先转写）
牌谱真/                从人类语料抽 1,500 份转成的 mjai（标定、回放）
牌谱真200/             上一轮的 200 份对照（**与 `牌谱真` 不同抽样，不是子集**）
artifacts/             产物，**都能重跑**：decks/ meta-logs/ reports/ logs/
vendor/                上游代码（5 处本地改动）+ riichienv-ml/ 训练管线
```

`牌谱` / `牌谱真` 这两个中文目录名是历史遗留，没改——里面两万多个文件，改名要动路径长度，不值当。

---

## 换到别的工作区

项目可以整体搬走，没有写死的绝对路径。

| 目录 / 文件                                      | 大小                   | 要不要带                                                                   |
| ------------------------------------------------ | ---------------------- | -------------------------------------------------------------------------- |
| `mjbot/` `tests/` `tools/` `bot.py` 和所有 `.md` | ~12 MB                 | **带**，全部源码和文档                                                     |
| `vendor/`                                        | 3 MB                   | **带**，上游代码和 5 处本地改动                                            |
| `牌谱/`                                          | 310 MB / 19,441 个文件 | 不带——但重下要时间。`human_new/` 16,713 份是**当前语料**                   |
| `牌谱真/`                                        | 79 MB / 1,500 份       | **不可原样重转**（旧源已删）；文件在就能用，重抽会换一批牌                 |
| `牌谱真200/`                                     | 10 MB                  | **别删**，**不是 `牌谱真` 的子集**（2026-12-12 用 MD5 核对，同名内容不同） |
| `artifacts/`                                     | 49 MB                  | 都能重跑出来                                                               |

只带前两行也能跑起来：新工作区第一次执行 `python tools/corpus/make_corpus.py`
重新生成 `牌谱真/`。Python 环境没锁在文件里：换机器先跑
`python tools/train/check_env.py`；`riichienv` 是跑对局的硬依赖，`numpy` / `pandas`
只有标定脚本用。

---

## 怎么跑

```powershell
# ── 对局 ───────────────────────────────────────────────────
python tools\game\fake_host.py 30          # 假 host，验协议层
python tools\game\run_env.py 12            # 真引擎，座位 0 走我们自己的 bot
python tools\game\run_env.py 12 --simple   # 座位 0 换回简化代理，做对照
python tools\tune\quad.py --n 40 all all all all   # 回归冒烟：四席全 all 打 40 半庄

# ── 扫参与对比 ─────────────────────────────────────────────
python tools\tune\quad.py --n 400 --group 4 "gain_kan=3.2" "gain_kan=2.6" "gain_kan=3.8" "gain_kan=2.0"
python tools\tune\quad_scan.py --n 1200 --spread "chanta=3.0" "chanta=3.5" ...   # N 个配置（4 的倍数）随机分组粗排
python tools\tune\duel.py 600 all off           # 2v2：恒对家、每种子两场（配对单位=种子）
python tools\tune\baseline.py 400 all        # 1 个座位 vs 3 个当前版本 bot

# ── 线上（riichi.dev） ─────────────────────────────────────
python tools\live\riichi_bot.py --selftest     # 不联网自检（12 条）
python tools\live\riichi_bot.py validate       # 过验证，不进排位
python tools\live\riichi_bot.py ranked --games 0   # 排位；0 = 无限场数
                       # token：MJAI_BOT_TOKEN 优先，否则读项目根 _mjai_token.txt

# ── 牌谱与标定 ─────────────────────────────────────────────
python tools\corpus\make_corpus.py         # 从 human_new 抽 200 份转 mjai
python tools\corpus\make_corpus.py -n 16713  # human_new 全量转写
python tools\corpus\replay.py 牌谱真\ -o artifacts\decks\决策表.jsonl
python tools\tune\tune_kind.py 1500         # 牌种 15 格 + kind_n 10 格 + 七个标量（条件 logit，约 8 分钟）
python tools\check\compare_rules.py 3000 closed   # 拿引擎当标准答案对拍
python tools\check\check_hand.py "22334455m234s234p" 3m ron
python tools\check\build_table.py                 # 重建向听表（约 100 秒）

# ── 四道闸（分开跑，run_tests 不含后三道） ──
python run_tests.py                        # 自测：1,728 项 / 26 文件，约 20 秒
python tools\check\audit_docs.py           # 文档里的参数值 vs 代码默认值
python tools\check\fmt_md_tables.py --check  # md 表格按显示宽度对齐，要 0 块待修
python tools\check\audit_knobs.py --strict   # 新配置类有没有 `--set` 出口

python bot.py 0            # 真接 host 时用这个：读 stdin 写 stdout
pip install riichienv      # 真引擎，只用标准库跑不了
```

`python -m pytest tests/ -q` 是同一批断言（126 条测试函数，约 18 秒），收益是 `-k` 选单条、
失败给函数名；两条入口共用 `check()`，不会出现数不一样。

`check_hand.py` 的手牌写紧凑记法，**含和牌张**；有副露时是 `3*need+2` 张（1 组副露写 11 张）。
开关：`--riichi --oya --dora:N --ura:N --red:N`、`--fuuro:234m`、
`--fuuro:ankan:1111m` / `--fuuro:daiminkan:1111m`（暗明符不同，必须分开写）、
局信息役 `--ippatsu --haitei --houtei --rinshan --chankan --tenhou --chiihou`。

线上总战绩看 [riichi.dev/bots/775](https://riichi.dev/bots/775)（场数、顺位、rating 以页面为准）；线上是真人 / 别家 bot 的桌子，不能和四席自对抗的数字相减。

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
`mjbot/rule.py` 先用 `pool_k` 圈候选池（向听半径），再按 `shanten` / `shanten_std` / `eff` / `struct` / `menzu` / `yaku` / `safety` / `dora` / `red` / `kind` 加权求和取最高（0.9.222 起；此前向听是硬门槛、不参与打分）。

权重现值见 `mjbot/rule.py:233` 的 `Weights`；`kind` 表、标定过程和参数语义见 `麻将bot-设计稿.md`、`参数语义.md`。`winrate.discard` 默认开时 `act._speed_weights` 会把 `eff` 置 0、由 `winrate` 承担速度维。

---

## 决策依据日志（`meta.show`，默认关）

```powershell
$env:MJ_META='1'                          # 打开，动作里多一个 meta 字段
$env:MJ_META_LOG='artifacts/meta-logs/x'  # 顺手写 jsonl，并发时每进程一个文件
```

每张打出去的牌都带着 top3 候选、分数和理由（`meta.show.title` + `items[].note`）：

```json
{"type":"dahai","actor":0,"pai":"9m","tsumogiri":false,
 "meta":{"show":{"title":"2 向听 · 有效 26 · 门清",
   "items":[
     {"label":"打 9m","pais":["9m"],"value":"28.00","note":"有效 26 · 幺九 +0.65 · 无筋"},
     {"label":"打 S", "pais":["S"], "value":"27.00","note":"有效 25 · 客风 +0.74 · 无筋"}]}}}
```

两条边界：它不能是协议必需的（Mortal 的 `Metadata` 没有 `deny_unknown_fields`，带上不会炸，但渲染 HUD 的是 Akagi，mjai.app 上没有），也不能影响决策（只读特征、只生成描述，坏掉的最坏后果是日志难看，不是 chombo）。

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
| 每一步做了什么、怎么验的、踩过哪些坑 | `开发记录.md`（最近 20 条）、`开发记录-索引.md`（全量）      |
| 接下来做什么、什么算做完             | `待办事项.md`                                                |
| 换一个会话接手：要读什么、现状快照   | `HANDOFF.md`（**快照可能滞后，以本文件「现在的状态」为准**） |
| 每张牌的威胁因子怎么来的             | `危险度因子表.md`                                            |
| 每个役的进度/番数/听牌后和率怎么定的 | `役种参数.md`                                                |
| 语料从哪来、探针怎么用、批次账       | `数据管线.md`                                                |
