# vendor/riichienv-ml

上游训练管线，从 `479c1fa` 拷入。**有 5 处本地改动**（见下面「我们改了什么」），
上游原样留在同目录的 `upstream-riichienv-ml-479c1fa.zip` 里——那是唯一能回答
「这一版原本长什么样」的东西。

```
来源    https://github.com/smly/RiichiEnv
commit  479c1faeb33d082965eef8198f63261a79c0fce3
原件    upstream-riichienv-ml-479c1fa.zip（同目录，318 文件 / 解压 6.8 MB）
许可    见 ../RiichiEnv-LICENSE（MIT，README 也在本级）
版本    pyproject.toml 里写 0.4.10
拷入    2026-12-06
```

## 为什么单独放 vendor/

它**不是 pip 包**：

- `pyproject.toml` 里 `[tool.uv.sources] riichienv = { workspace = true }`，
  意思是要用同仓库 workspace 里的 riichienv 源码，配合 Rust 工具链编译，
  而不是 PyPI 上那个已经编好的 `riichienv`。
- 依赖很重：`torch>=2.9.1`、`ray[default>=2.9.0]`、`torchrl`、`tensordict`、`wandb`。

放 `vendor/` 而不是塞进 `mjbot/`，是为了（a）不被我们自己的 import 路径污染，
（b）上游更新时可以整个目录替换，不会和我们的改动纠缠。

**上游主分支现在没有这个目录了**（`RiichiEnv-main` 的 zip 里没有 `riichienv-ml`），
所以这份是从上面那个 commit 拿的。哪天要更新，去 GitHub 翻最后一个含
`riichienv-ml/` 的 commit，而不是直接拉 main。

## 它能干什么

四条路线，从便宜到贵：

| 脚本 | 干什么 | 需要 |
|---|---|---|
| `scripts/train_grp.py` | 训练全局奖励预测器（GRP），给对局打分 | 离线牌谱 |
| `scripts/train_cql.py` | 离线 CQL，从牌谱学 | 离线牌谱 |
| `scripts/train_ppo.py` | 在线 PPO 自对抗 | `ray` + 一个已训好的起点模型 |
| `scripts/train_bc.py` | 行为克隆（要在线 teacher，**仓库里没有**） | — |

`configs/4p/` 下是四麻的配置，`configs/3p/` 三麻。

## 我们改了什么

**5 处，全是为了在这台机器上跑起来和把奖赏链接通，不动算法结构。**

| 文件 | 改动 | 为什么 |
|---|---|---|
| `src/riichienv_ml/config.py` | `load_config()` 里的 `open(path)` 加了 `encoding="utf-8"` | Windows 上 `open()` 默认走 locale（简中机器是 GBK），读 UTF-8 写的 YAML 一碰中文注释就 `UnicodeDecodeError`。上游只在 Linux 跑过，Linux 的 locale 恰好是 UTF-8，所以从没暴露 |
| `src/riichienv_ml/config.py` | 新增 `pts_per_unit` / `rank_reward` 两个字段 | 下面那套奖励的参数，默认 `1000.0` 和 `[65,15,-25,-55]` |
| `src/riichienv_ml/trainers/ppo.py` | 把上面两个值放进 `worker_kwargs` | 传进 Ray worker |
| `src/riichienv_ml/trainers/_ppo_worker.py` | `_compute_kyoku_rewards()`：`reward_predictor is None` 时返回 `deltas / pts_per_unit`，不再是 `[0.0] * n_players` | 上游假设你**一定**能训出 GRP。没有 GRP 时它返回全 0 → advantage 恒 0 → 网络照样在更新（loss 会动、熵会降），但学的是噪声。冒烟时 `k_rew=0.000±0.000` 就是这个 |
| `src/riichienv_ml/trainers/_ppo_worker.py` | `collect_episodes()`：半庄终局奖励真的接进 GAE | 上游这里只有硬编码的 `{10,4,-4,-10}`，**而且只写进 `stats` 当日志指标，从来没进过 advantage**。也就是说整条奖赏链只挂在 GRP 那一份局级奖励上，半庄级是断的 |

### 改完之后奖励长什么样

两段，共用「**1000 点 = 1 单位**」这把尺：

```
单局    这一局的点数变化 / pts_per_unit
半庄    (终局点数 − 起手点数) / pts_per_unit + rank_reward[顺位]
        rank_reward 默认 [65, 15, -25, -55]（一位到四位）
```

- 半庄那笔加在该半庄**最后一局的末帧**上，只加一次。
- 半庄那笔**无条件加**（有 GRP 也加）——这是新行为，上游完全没有。
- 局级那笔：有 `grp_model` 就走 GRP（`pts - mean(pts_weight)`），没有才走点数变化。

两段共用 `pts_per_unit` 是有原因的：一手满贯是 8000 点，终局顺位是 65，
不换算就差了三个数量级，同一个 return 里放不下。

## 默认配置假设了什么

`configs/4p/ppo.yml` 里这几个数决定了「预期并发量」：

```yaml
device: cuda                  # 默认要 CUDA
worker_device: cuda
gpu_per_worker: 0.2           # Ray 按 0.2 张卡一个 worker
num_workers: 4
num_envs_per_worker: 48       # ← 每个 worker 同时跑 48 个环境
eval_episodes: 192
num_steps: 500
```

**4 × 48 = 192 个并发对局**，这是上游作者机器上的配置。路径还是
`/data/workspace/...`，明显是从 Linux 训练机拷出来的。

拿到别的机器上，头一件事是把这个数和 `device` 改掉。

## 这台机器的结论（2026-12-06 实测）

> **2026-12-08 更新**：这一节写的是 12-06 那天的状态（CPU 版 torch）。后来按下面
> 「GPU」那节把三个 ROCm 轮子装上来了，现在 `check_env.py` 报的是
> **✓ 能跑训练（有可用加速卡）**，不是 CPU 版。核对命令：
> `python -c "import torch; print(torch.__version__, torch.version.hip, torch.cuda.is_available())"`
> → `2.9.1+rocm7.13.0 7.13.99… True`。下面 CPU 的那批实测数字仍然有效，
> 只是不再是「这台机器的上限」。

### 依赖：装齐了

走华为云镜像（1.7 MB/s，比 PyPI 主站快 38 倍）：

```
torch 2.9.1+cpu   ray 2.61.0   torchrl 0.14.1   tensordict   wandb 0.31.3
polars 2.2.0      pydantic 2.14.4   yaml 6.0.3   loguru · dotenv · tqdm
```

`python tools/train/check_env.py` 判定 **◐ 只能 CPU 跑**——装的是 CPU 版 wheel。
（**已过时**：现在是 `torch 2.9.1+rocm7.13.0`，判定为 ✓，见本节顶部的更新。）

### CPU 上真能跑

20 轮冒烟（4 workers × 2 envs）通过：value 的 explained variance
**从 0.004 涨到 0.51**，熵 2.04 → 1.92，`kl` 全程 0.0005~0.014 没跑偏。
这说明奖励接对了、梯度方向是真的，不是噪声。

### 并发实测

| 配置 | 并发 | 单 worker | 每轮样本 | 每轮耗时 | learner 占比 |
|---|---|---|---|---|---|
| 4 workers × 2 envs  | 8 局  | 41 trans/s | 2 100 | 21 s | ~38% |
| 12 workers × 4 envs | 48 局 | 42 trans/s | 12 000 | 84 s | ~68% |

单 worker 吞吐**一点不掉**（41 → 42 trans/s），总吞吐 162 → 504 trans/s，接近线性。
采集端远没饱和：20 核里 12 个跑 worker，还剩 8 个。

**瓶颈在 learner**，它的绝对速度固定在 200~260 trans/s（`batch_size=128`、
`ppo_epochs=2`，12 000 样本 = 188 次更新）。worker 堆到 12 个以后，
采集 480 trans/s 对 learner 200 trans/s，多出来的全堵在队列里——再加 worker 不划算。

**这也说明 GPU 有价值**：learner 占 60~70% 的墙钟时间，正是 GPU 能吃掉的那块。
（顺带纠正一个错估：按 `config.py` 的默认值 8 blocks / 128 ch 算会得出 3.5M 参数、
进而判断「小网络，GPU 收益有限」——但 `ppo.yml` 实际用 16 blocks / 192 ch / 512 fc，
**7.06M 参数**，那个判断不成立。）

### GPU：能装，难点在下载

> **2026-12-08 更新：已经装上了。** 这一节当初是「怎么装」的方案，现在三个轮子
> 都在本机：`torch 2.9.1+rocm7.13.0`、`hip 7.13.99004`、`cuda_available=True`
> （AMD RX 6900 XT）。下面「源速 80 KB/s、curl -C - 续传」的记录留着——
> 换机器重装还会遇到。

AMD RX 6900 XT 是 RDNA2 / gfx1030。默认 `pip install torch` 装的是 CPU 版、
`torch.cuda.is_available()` 永远 False，**看起来像不支持，其实 AMD 发布了对应 wheel**：

```
https://repo.amd.com/rocm/whl/gfx103X-all/
torch-2.9.1+rocm7.13.0-cp312-cp312-win_amd64.whl        145 MB
rocm_sdk_core-7.13.0-py3-none-win_amd64.whl             689 MB
rocm_sdk_libraries_gfx103x_all-7.13.0-...win_amd64.whl  251 MB
                                                        ────────
                                                        约 940 MB
（rocm_sdk_devel 3.8 GB —— libraries 这个 extra 用不到，不装）
```

正好满足 `torch>=2.9.1`，Python 3.12 也对得上。

**但实测源速只有 80 KB/s**（CloudFront 法兰克福节点；首字节 0.68 秒，所以不是连不上），
940 MB 要 3.3 小时。而且 pip 在慢速长连接上会卡死——实测卡在 `rocm_sdk_core` 的
**0 字节**上 25 分钟没动，可 HEAD 请求 2.3 秒就返回 200。

换 GPU 的正确做法：用 `curl -C -` 断点续传把三个 whl 拖到本地，再
`pip install --force-reinstall <本地 whl>`。开代理会快得多。

> **2026-12-10 23:5x：四个安装包已归档到 `vendor/wheels/`（1,085 MB，4 个文件）。**
>
> 三个 whl 原来散在桌面的 `_wheels/`；第 4 件 `rocm-7.13.0-py3-none-any.whl`（20 KB）
> 是从 pip 缓存里捞出来补上的——**漏了它 `import torch` 会直接
> `ModuleNotFoundError: No module named 'rocm_sdk'`**（见 `开发记录.md` 第 545 行那段）。
>
> 换机器重装，`rocm` 要先装：
>
> ```bash
> pip install --force-reinstall vendor/wheels/rocm-7.13.0-py3-none-any.whl
> pip install --force-reinstall vendor/wheels/*.whl
> ```
>
> **~~别删。~~ 2026-12-12 已删。** 那 1,085 MB 是为了「换机器能重装 GPU 版 torch」留的；
> 这条训练路线暂时没有适用场景，占 1 GB 不划算。上面的安装步骤留作记录——真要重装，
> 还是得从 `repo.amd.com` 拿（AMD 专用构建，PyPI 上没有），源速 80 KB/s、约 3.3 小时。

## 和我们的 bot 是什么关系

**两条独立的路，不要混：**

```
我们的 bot       mjai stdio 协议 → riichienv 的 Python 包 → 打对局
训练管线         直接吃 riichienv 的 gym 接口 → Ray 分布式 rollout → 出模型
```

交集只有一个：**都跑在同一个 `riichienv` 引擎上**，所以训练出来的模型和线上
评测的环境不会漂。我们的 bot 是「规则 + 权重」的手写策略，不需要模型；
真要用训练出来的模型，是把它包成一个 `Agent`，在 `run_env.py` 那条链里换掉
座位 0 的实现——那是另一件事，现在没做。
