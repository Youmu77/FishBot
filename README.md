# 轻量化本地 bot

一个用 Python 标准库跑的日本立直麻将 bot，走 mjai 协议。

目标是**每一层都能单独关掉做对照**：先有可复现的基线，再加一层、验一层。历史细节看
`开发记录.md` 和 git；这里只留当前状态、常用命令和入口。

## 现在的状态（2026-12-18）

**代码快照 v1.1.3，已发版并上线 ranked。** v1.1.3 包含此前未发布的 v1.1.1、v1.1.2：

- **v1.1.3**：按用户选定的臂3方案改 struct 默认值——`struct_penchan` 0.3→**0.15**、
  `struct_sixth_scale` 0.6→**0.8**；模块常量 `PENCHAN` / `SIXTH_SCALE` 同步。
- **v1.1.2**：threat 公开行动特征；打牌 danger 多对手 `max→sum`；fixed-offset 后
  safety / 牌效联合重标，`dora` 改 14 档。2×2 group4（3,000 种子×4）：主判
  Arm3−Arm0 顺位 −0.0613（t −3.38）、奖励 +3.141（t +3.24），保留默认。
- **v1.1.1**：打牌 danger 乘听牌概率（按巡目）。

**证据边界**：v1.1.3 是用户决定落默认，不是新对局验证出的强度提升。臂3旧配置的 OOF
ΔLL 为 +0.001189，但上一轮 4,000 种子 group4 主判未检出；OOF 是选择似然，不是对局强度。

| 验收项       | 2026-12-18 结果                                                                                               |
| ------------ | ------------------------------------------------------------------------------------------------------------- |
| 自测         | `run_tests.py`：2,490 项 / 31 文件全过                                                                        |
| 文档与参数闸 | `audit_docs.py` 0 不一致；`fmt_md_tables.py --check` 0 待修；`audit_knobs.py --strict` 通过                   |
| 回归冒烟     | 四席全 `all` 40 半庄，出错 0                                                                                  |
| 线上         | 自检 12/12；`validate` 通过；v1.1.3 于 07:57 启动 ranked，日志见 `线上日志/线上-v1.1.3-ranked-2026-12-18.log` |

线上总战绩看 [riichi.dev/bots/775](https://riichi.dev/bots/775)。线上对手是真人 / 别家
bot，不要和四席自对抗的数字直接相减。

## 怎么跑

```powershell
# 日常验收
python run_tests.py                          # 自测，约 20 秒
python tools\tune\quad.py --n 40 all all all all   # 四席全 all 的 40 半庄冒烟

# 文档 / 参数闸（run_tests.py 不含这三道）
python tools\check\audit_docs.py
python tools\check\fmt_md_tables.py --check
python tools\check\audit_knobs.py --strict

# 本地对局
python tools\train\check_env.py              # 环境自检
python tools\game\fake_host.py 30            # 假 host，验协议层
python tools\game\run_env.py 12              # 真引擎，座位 0 走本 bot
python bot.py 0                              # 真接 host：stdin / stdout

# 线上（riichi.dev）；token 优先读 MJAI_BOT_TOKEN，否则读项目根 _mjai_token.txt
python tools\live\riichi_bot.py --selftest
python tools\live\riichi_bot.py validate
python tools\live\riichi_bot.py ranked --games 0
```

扫参用 `tools\tune\quad.py`（四个配置）或 `tools\tune\quad_scan.py`（N 个配置）；
详细口径、判参规矩和各脚本用法见 `AGENTS.md` 及脚本头部说明。改动默认值后必须同步
`参数语义.md`、`开发记录.md` 和本文件的「现在的状态」。

## 目录

```
bot.py                 入口：一行进、一行出（mjai stdio）
mjbot/                 核心包：状态 / 规则 / 特征 / 执行器 / 各决策模块
tools/                 game 对局、tune 扫参、check 标定与闸门、live 线上、corpus 牌谱
tests/                 31 个自测文件
牌谱/                  语料（human_new 为当前源）；牌谱真/ 为转好的 mjai
artifacts/             可重跑的产物、报告和日志
vendor/                上游代码与 riichi-env 训练管线
```

Python 环境未锁定；换机器先跑 `python tools\train\check_env.py`。跑真实对局需要
`riichienv`，标定脚本另需 numpy / pandas。

## 实现要点

- 天凤规则：17 个普通役 + 12 种役满；未实现的役返回 `unknown`、不发 `hora`。
- 打牌：`feat.py` 抽特征，`rule.py` 按 `shanten / eff / struct / menzu / yaku /
  safety / dora / red / kind` 等加权求最高。权重现值看 `mjbot/rule.py` 的 `Weights`，
  参数含义看 `参数语义.md`；`winrate.discard` 默认开时速度维由 `winrate` 承担。
- 调试：`MJ_META=1` 让动作带 top3 候选和分数；`MJ_META_LOG=路径` 另写 jsonl。
  `meta.show` 不影响决策，坏掉也只是日志难看。
- 更多规则边界、模块设计和协议细节见 `麻将bot-工程文档.md` / `麻将bot-设计稿.md`。

## 文档索引

| 要回答什么                   | 看哪份                                     |
| ---------------------------- | ------------------------------------------ |
| 当前验收状态、怎么跑         | 本文件                                     |
| 参数含义、现值、改名         | `参数语义.md`                              |
| 每个役的进度 / 番数 / 满值   | `役种参数.md`                              |
| 危险度因子怎么来             | `危险度因子表.md`                          |
| 做了什么、怎么验、踩过哪些坑 | `开发记录.md`                              |
| 接下来做什么、什么算做完     | `待办事项.md`                              |
| 换会话接手、旧快照细节       | `HANDOFF.md`（可能滞后，以本文件为准）     |
| 协议、进程、模块设计         | `麻将bot-工程文档.md`、`麻将bot-设计稿.md` |
| 语料来源、探针、数据批次     | `数据管线.md`                              |
