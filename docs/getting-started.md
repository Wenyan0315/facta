# Facta 上手

这份文档只回答一件事：**从一台干净的机器开始，怎么把 Facta 跑起来并真正用上。**
偏配置的细节在 [configuration.md](configuration.md)，出问题先查 [troubleshooting.md](troubleshooting.md)。

## 1. 环境要求

- macOS 或 Linux（Windows 暂不支持）。
- Python 3.11 或 3.12。CI 验证矩阵：Linux（Ubuntu 22.04）× Python 3.11/3.12，macOS × Python 3.12；3.13+ 可能出现依赖兼容问题。
- 首次安装依赖需要网络；真实模型调用需要对应的 API key。
- 不需要 Docker，不需要 Node.js。Node 只在你要重新构建前端时需要；Chromium 只用于浏览器冒烟测试。

## 2. 五分钟：先看到界面

### 2.1 零配置演示（最快的一条路径）

如果你只想先看看 Facta 长什么样，用演示命令。它会在独立目录里灌入示例笔记和
技能，再用 mock 模型启动 Web，不碰你的正式数据，也不花钱：

```bash
# 源码仓库
python -m facta demo

# wheel 安装后
facta demo
```

打开 <http://127.0.0.1:8000/> 即可提问；mock 回复是脚本化的，但工具调用、任务面板
和界面流程都是真实的。演示数据默认放在 `~/.facta/demo`，可用 `--data-dir` 换位置，
`--reset` 重灌示例，`--port` 换端口。

演示工作区不是 Git 仓库，因此**无技能的自由聊天任务**无法创建沙箱；请用技能任务
（例如 `demo-guide`）或普通只读对话。数据、用户记忆、MCP 清单与工具工作区都被
隔离在演示根内，详见 [README 的「零配置演示」](../README.md#零配置演示--zero-config-demo)。

### 2.2 从零一键启动（mock 模式）

从干净机器开始、想顺带把环境装好，用仓库脚本：

```bash
git clone https://github.com/Wenyan0315/facta.git
cd facta
bash scripts/start.sh --mock
```

脚本会依次做四件事，终端里能逐条看到：

1. 创建 `.venv` 并安装 `.[web]` 依赖（首次较慢；已安装过会跳过）。
2. 没有 `.env` 时从 `.env.example` 复制一份模板（不会替你填 key）。
3. 运行 `facta doctor` 环境自检。
4. 启动 Web 服务，只绑定本机 `127.0.0.1:8000`。

启动后打开：

- 任务工作台（默认落地）：<http://127.0.0.1:8000/>（与 `/tasks` 同一份页面）
- 委派新任务：<http://127.0.0.1:8000/compose>
- 快速问答：<http://127.0.0.1:8000/chat>

mock 模式的界面完整，但模型回复是脚本化的，不会调用真实模型、不花钱。
按 `Ctrl-C` 停止服务。

也可以用 CLI：

```bash
source .venv/bin/activate
python -m facta mock
```

输入一句话试试，输入 `quit` 退出。

## 3. 十五分钟：接入真实模型

### 3.1 最小配置

```bash
cp .env.example .env
```

编辑 `.env`，至少填一个 LLM key（默认主力是 DeepSeek）：

```dotenv
DEEPSEEK_API_KEY=sk-...
```

然后启动：

```bash
bash scripts/start.sh --real
```

`--real` 表示「缺 key 就直接报错，不要自动退回 mock」。`python -m facta.server`
本身同样不自动降级——缺 key 会明确报错，这是刻意保留的诚实行为。

### 3.2 想要语义检索，再配一个 embedding key

Facta 的对话和检索是两套 key：

- 对话：`DEEPSEEK_API_KEY`（Web 默认 `deepseek`，CLI 默认 `deepseek-flash`）。
- 语义检索：默认走硅基流动 embedding，需要 `SILICONFLOW_API_KEY`，并且安装 `[rag]` 依赖。

```dotenv
DEEPSEEK_API_KEY=sk-...
SILICONFLOW_API_KEY=sk-...
```

```bash
bash scripts/start.sh --real --with-rag
```

**只配 LLM key 时，对话完全可用，但检索会退化为词袋（按字面重合匹配）；
侧栏环境徽章显示「检索 词袋（降级）」。** `facta doctor` 也会把这一条单独打出来，形如：

```text
[警告] Embedding / RAG：siliconflow：缺 SILICONFLOW_API_KEY → 检索降级为词袋，仅影响检索质量，对话仍可用
```

看到这条就别误以为语义检索正常。

### 3.3 首次启动会做什么

第一次真实模型启动时，Facta 会：

- 把 `data/notes/*.md` 同步进知识库（需要为每篇笔记生成 embedding）。
- 为 `data/notes` 抽取知识图谱（需要调用模型）。

所以首次启动可能停留一段时间，并产生少量 token 费用。之后是增量同步，笔记没改就不再重复花钱。
新克隆自带 15 篇演示笔记、`graph.json` 和 4 个技能；如果你用 `FACTA_DATA_DIR` 指向一个空目录，
这些资产不会自动带过去，`doctor` 会提示「空数据根」。

## 4. 第一次真正用起来

按下面四步走，每步都有一个可以观察的结果。

### 第一步：对话

打开 <http://127.0.0.1:8000/chat>，输入：

```text
总结一下知识库里 RAG.md 的核心观点
```

预期：助手调用 `list_notes` / `read_notes` / `search_notes`，给出带出处的小结。
真实模型 + embedding key 下，检索按语义相似度命中；只有 LLM key 时按字面重合命中。

### 第二步：写第一篇笔记

继续输入：

```text
把上面的结论整理成一篇笔记，文件名 facta-quickstart.md
```

预期：助手调用 `write_note`，成功后打开 <http://127.0.0.1:8000/notes> 能看到这篇笔记。
`write_note` 不会覆盖同名文件；内容与已有笔记高度重复时会被拒绝。

### 第三步：检索自己刚写的笔记

在对话里问：

```text
facta-quickstart 这篇笔记讲了什么？
```

或在 `/notes` 页面点「同步」，再问一次。预期：检索命中刚写的内容。

### 第四步：委派一个任务

打开 <http://127.0.0.1:8000/tasks>，点「委派任务」，填写：

- 目标：例如「通读 README，列出对外文档还缺什么」。
- 技能：第一次建议选只读技能 `review` 或 `planner`。
- 项目：**未绑定项目时，任务默认以 Facta 自身仓库（启动时的当前目录）为工作区**；选「Facta 默认工作区」即落到这里。带 `write` 授权的技能会把这个目录当作可写根，可能改到 Facta 的源码与 CI 配置，建议先登记项目或填写要执行的仓库路径。
- 权限：只读。

点「启动任务」。任务在后台排队执行，详情页可以看到进度、工具调用和交付物。

**关于审批：** 只读技能不会触发写入审批。如果你选了带 `write` 授权的技能，第一次文件或笔记写入
会在任务详情里等待授权；批准后本任务后续写入不再逐次打断。也可以在委派时直接把权限收紧为只读。

Mock 模式下任务也能跑，但模型是脚本化的，主要用于看界面和流程。

## 5. 另一种安装方式：wheel

源码安装适合开发和改代码；只使用 Facta 时，也可以在干净 venv 里安装 wheel。
wheel 自带随包示例笔记/技能（用 `facta demo` 灌进独立演示根），但没有
`scripts/start.sh`；默认数据根是 `~/.facta/data`，工作区是启动时的当前目录。

### 5.1 构建 wheel

```bash
cd facta
python -m pip install build
python -m build --wheel
# 产物：dist/facta-2.1.0-py3-none-any.whl
```

不想装 `build` 也可以直接用 pip 构建：

```bash
python -m pip wheel . --no-deps -w dist/
```

### 5.2 在干净 venv 安装并启动

```bash
python3 -m venv /tmp/facta-wheel
source /tmp/facta-wheel/bin/activate

# Web 入口需要 [web]；还要语义检索就换成 [web,rag]
python -m pip install "dist/facta-2.1.0-py3-none-any.whl[web]"

# 先看界面（无需 key）
FACTA_PROVIDER=mock facta-server
# 打开 http://127.0.0.1:8000/tasks

# 真实模型：在当前目录 .env 填 DEEPSEEK_API_KEY，再运行
facta-server

# CLI 与环境自检
facta mock
FACTA_PROVIDER=mock facta doctor   # 无 key 时；有 key 可直接 facta doctor
```

pip 支持在本地 wheel 路径后带 extras，所以 `"dist/....whl[web]"` 这一条就够了；
`[web,rag]` 组合也做过依赖解析验证。

wheel 和源码运行的默认位置不同：

| 项 | 源码运行 | wheel 安装 |
|---|---|---|
| 数据根 | 仓库内 `data/` | `~/.facta/data`（`FACTA_DATA_DIR` 可覆盖） |
| 工作区 | 仓库根 | 启动时的当前目录 |
| 演示笔记/技能 | 自带 | 随包示例；`facta demo` 灌入独立演示根 |
| 一键脚本 | `scripts/start.sh` | 无，直接用 `facta-server` / `facta` |

首次启动空数据根不会报错：知识库/图谱同步会跳过。要加内容，把 `.md` 笔记放进
`~/.facta/data/notes`；技能放进 `~/.facta/data/skills`（该目录首次启动不会自动创建，
需先 `mkdir -p ~/.facta/data/skills`）。

## 6. 四个入口怎么选

| 入口 | 命令 | 适合 |
|---|---|---|
| 一键启动（推荐） | `bash scripts/start.sh` | 第一次运行；自动建环境、自检、选 mock/真实模型 |
| Web | `python -m facta.server` | 用界面聊天、看任务面板、笔记、图谱 |
| CLI | `python -m facta [provider]` | 只想要终端对话；默认 `deepseek-flash` |
| 自检 | `python -m facta doctor` | 启动前确认 key、依赖、端口、数据目录 |

## 7. 下一步

- 所有环境变量、供应商、数据目录与备份/重置：[configuration.md](configuration.md)
- 端口被占、缺 key、检索降级、审批卡住等常见问题：[troubleshooting.md](troubleshooting.md)
