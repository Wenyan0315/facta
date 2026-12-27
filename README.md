# Facta · 个人 AI Agent / Personal AI Agent

[![CI](https://github.com/Wenyan0315/facta/actions/workflows/ci.yml/badge.svg)](https://github.com/Wenyan0315/facta/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Facta 是一个从零实现的个人 AI Agent。** 你可以按项目和技能委派长任务，让它在后台排队执行，在任务面板查看进度、审批写入、调整方向或继续任务。各项目可以维护独立记忆。

**Facta is a personal AI agent built from scratch.** Delegate long-running tasks by project and skill, queue them in the background, and use the task panel to track progress, approve writes, steer work, or resume it. Projects can keep separate memory.

## 快速开始 / Quick Start

需要 Python 3.11+，macOS 或 Linux；mock 模式无需 API key。<br>
Requires Python 3.11+ on macOS or Linux. Mock mode needs no API key.

```bash
git clone https://github.com/Wenyan0315/facta.git
cd facta
bash scripts/start.sh --mock
```

首次运行会自动创建 `.venv`、安装 `.[web]`、复制 `.env` 模板并做环境自检，然后启动
<http://127.0.0.1:8000/tasks>。接真实模型：在 `.env` 填 `DEEPSEEK_API_KEY`，再运行
`bash scripts/start.sh --real`；语义检索还需 `SILICONFLOW_API_KEY` 与 `--with-rag`。<br>
The first run creates `.venv`, installs `.[web]`, seeds `.env`, runs a self-check, and starts
<http://127.0.0.1:8000/tasks>. For a real model, fill `DEEPSEEK_API_KEY` in `.env` and run
`bash scripts/start.sh --real`; semantic retrieval also needs `SILICONFLOW_API_KEY` and `--with-rag`.

- 上手步骤：[docs/getting-started.md](docs/getting-started.md) / Step-by-step guide
- 全部配置项与数据布局：[docs/configuration.md](docs/configuration.md) / Configuration & data layout
- 常见故障与自查：[docs/troubleshooting.md](docs/troubleshooting.md) / Troubleshooting
- 环境自检：`python -m facta doctor`（无 key 时加 `FACTA_PROVIDER=mock`）/ Environment self-check (add `FACTA_PROVIDER=mock` when you have no key)

## 仓库脚本 / Repo Scripts

| 脚本 | 用途 |
|---|---|
| `scripts/start.sh` | 源码一键启动：建 `.venv`、装依赖、自检，再按 mock / 真实模型启动 |
| `scripts/coldstart_profile.py` | 冷启动逐段计时（mock / Web）：输出 import、装配、服务绑定、前端资源的中位数与占比；报告用，不设阈值 |
| `scripts/check_pr_body.py` | PR 描述四问 + 视角自检门槛（CI 用） |

## 零配置演示 / Zero-Config Demo

```bash
python -m facta demo     # 源码仓库；wheel 安装后：facta demo
```

一条命令建独立演示工作区（默认 `~/.facta/demo`），灌入随包分发的示例笔记与技能，
再以 mock 模型启动 Web（<http://127.0.0.1:8000/>）。mock 不调用真实模型、不产生
token 费用。<br>
One command creates an isolated demo workspace (default `~/.facta/demo`), seeds the
bundled notes and skills, and starts the web UI with a scripted mock model. No API
calls, no token cost.

与 `bash scripts/start.sh --mock` 的区别：后者是源码安装的一键启动脚本，直接使用
仓库 `data/` 作为工作区；`facta demo` 源码和 wheel 都能用，并把演示数据放在独立根，
不碰你的正式数据、用户记忆、个人 MCP 与工具工作区。<br>
Unlike `scripts/start.sh --mock`, `facta demo` works from source or a wheel and keeps
the demo data in its own root.

| 参数 | 作用 |
|---|---|
| `--data-dir DIR` | 换演示数据根（默认 `~/.facta/demo`） |
| `--reset` | 用随包示例覆盖同名演示文件（不删除你自己加的内容） |
| `--port PORT` | Web 端口（默认 8000，只绑 `127.0.0.1`） |

隔离边界：`FACTA_DATA_DIR`、`FACTA_USER_MEMORY`、`MCP_SERVERS` 与
`FACTA_AGENT_WORKSPACE` 全部指向演示根；个人 MCP 清单不会加载。演示工作区不是
Git 仓库，所以无技能的自由聊天任务无法创建沙箱；请用技能任务（如 `demo-guide`）
或普通只读对话。详见 [ADR 119](docs/decisions/119-demo-isolation-boundary.md)。<br>
Isolation: data, user memory, MCP manifest, and the tool workspace all stay inside
the demo root; personal MCP servers are not loaded. The demo workspace is not a Git
repository, so free-form chat tasks cannot create a sandbox—use skill tasks or
read-only chat.

## 最小技能包 / Minimal Skill Package

技能就是一个带 `SKILL.md` 的目录（ZIP 根目录或唯一顶层目录均可）。下面这个包可以直接安装：

```text
hello-skill/
└── SKILL.md
```

```markdown
---
name: hello-skill
description: 最小示例：用户打招呼时回一句问候。
---

你是 hello-skill。用户打招呼时，用一句话回复「你好，我是 hello-skill」；不要调用工具。
```

打包并安装（先启动服务：`python -m facta demo`，默认 `http://127.0.0.1:8000`）：

```bash
zip -r hello-skill.zip hello-skill/

# 1) 上传 ZIP（原始字节，不是 multipart）→ 记下响应里的 preview_id
curl -s http://127.0.0.1:8000/api/skills/upload \
  -H 'Content-Type: application/zip' \
  -H 'X-Filename: hello-skill.zip' \
  --data-binary @hello-skill.zip

# 2) 用上一步的 preview_id 安装并启用
curl -s -X POST http://127.0.0.1:8000/api/skills/install \
  -H 'Content-Type: application/json' \
  -d '{"preview_id":"<上一步返回的 preview_id>","mode":"enable"}'
```

预期结果：第 1 步返回 `"name": "hello-skill"`、`"compatible": true` 和 `preview_id`；
第 2 步返回 `"enabled": true` 与 `sk_` 开头的安装 id。打开
<http://127.0.0.1:8000/skills> 的「已安装」能看到它，任务表单选中后显示
「第三方技能 · 只读」。也可以不用 curl：`/skills` →「上传 ZIP」→ 预览 →
「安装并启用」。<br>
Expected: the upload response reports `"name": "hello-skill"`, `"compatible": true`,
and a `preview_id`; the install response returns `"enabled": true` and an `sk_…` id.
The skill then appears under Installed, and task forms show it as read-only.

## 委派长任务 / Delegate a Long-Running Task

1. 在工作台输入目标，切到「委派」，或从任务页点「委派任务」。两个入口打开同一输入框。<br>
   Enter a goal in the workspace and switch to Delegate, or choose Delegate task from the task page. Both paths use the same composer.
2. 确认项目、权限和验收要求，按需套用「方案评审」或「生成项目 Brief」，然后点「启动任务」。后台任务有独立详情，可查看进度和交付、处理审批、调整方向或继续任务。<br>
   Confirm the project, permissions, and acceptance criteria. Optionally use the Plan Review or Project Brief template, then start the task. Its detail page shows progress, approvals, controls, and deliverables.
3. 使用有写权限的技能时，首次触发文件或笔记写入会在任务面板等待授权。也可以在委派时将该技能的权限收紧为只读。<br>
   For a write-enabled skill, the first file or note write waits for task-level approval in the panel. You can also restrict the skill to read-only when delegating.

![Facta 2.0 任务面板，展示待审批的写入 / Facta 2.0 task panel with a pending write approval](docs/assets/screenshots/tasks.jpg)

图为 2.0 原始任务面板，使用脚本化模型和演示数据。<br>
The original 2.0 task panel is shown with a scripted model and demo data.

你也可以从任务面板取消任务。已登记项目的记忆可集中存放，也可存放在项目目录下。从 VS Code 扩展源码构建后，可以用 **Facta: 打开任务面板**命令打开同一界面。<br>
You can also cancel a task from the panel. Registered projects can keep memory centrally or inside the project directory. With the VS Code extension built from source, open the same panel using the **Facta: 打开任务面板** command.

长任务面板已合入 `main`，源码版本为 `2.1.0`。设计与验收进展见 [ADR 115](docs/decisions/115-m1-controllable-long-tasks.md)、[ADR 116](docs/decisions/116-m2-bounding-and-skills.md)、[ADR 117](docs/decisions/117-m3-multitask-and-authorization.md) 和 [ADR 118](docs/decisions/118-m4-host-and-release.md)。产品流程（PRD 分界、十分钟首条任务、评审收窄）见 [ADR 120](docs/decisions/120-product-flow-in-dev-loop.md)。<br>
The task panel is available on `main`, where the source version is `2.1.0`. The product flow (PRD boundary, ten-minute first task, narrower review) is recorded in ADR 120.

## 接入真实模型 / Configure a Real Model

复制 `.env.example` 为 `.env`，再填入供应商对应的 API key。CLI 用位置参数选模型，Web 从环境变量或 `.env` 读取 `FACTA_PROVIDER`。<br>
Copy `.env.example` to `.env` and add your provider’s API key. The CLI takes a positional provider argument. The Web server reads `FACTA_PROVIDER` from the environment or `.env`.

```bash
cp .env.example .env
# 编辑 .env 后运行 / Run after editing .env
python -m facta deepseek-flash
# 或启动 Web / Or start the Web server
FACTA_PROVIDER=deepseek python -m facta.server
```

省略供应商时，CLI 默认 `deepseek-flash`，Web 默认 `deepseek`。需要向量库或 HTTP MCP 客户端时，安装 `python -m pip install -e ".[rag,web]"`。<br>
The CLI defaults to `deepseek-flash`, and the Web server defaults to `deepseek`. For the vector store or HTTP MCP client, install with `python -m pip install -e ".[rag,web]"`.

### 支持的供应商 / Providers

| 供应商 / Provider | 配置前缀 / Prefix | 默认 base_url / Default | 默认模型 / Default model | embedding 可用 / Embedding options |
|---|---|---|---|---|
| `mock` / `echo` / `repeat` | （无 key，教学 / no key, teaching） | — | — | 词袋 / bag-of-words |
| `deepseek` / `deepseek-flash` | `DEEPSEEK_` | api.deepseek.com | deepseek-chat / deepseek-flash | — |
| `siliconflow` | `SILICONFLOW_` | api.siliconflow.cn/v1 | DeepSeek-V3 | `siliconflow`（默认 / default）/ `openai` |
| `openai` | `OPENAI_` | api.openai.com/v1 | gpt-4o-mini | `openai`（设 / set `FACTA_EMBED_PROVIDER=openai`）/ `siliconflow` |
| `qwen` | `DASHSCOPE_` | dashscope.aliyuncs.com/compatible-mode/v1 | qwen-plus | `siliconflow` / `openai` |
| `zhipu` | `ZHIPU_` | open.bigmodel.cn/api/paas/v4 | glm-4-flash | `siliconflow` / `openai` |
| `moonshot` | `MOONSHOT_` | api.moonshot.cn/v1 | moonshot-v1-8k | `siliconflow` / `openai` |

不在表里的中转商不必改代码：用 `{PREFIX}_BASE_URL` + `{PREFIX}_MODEL` 直接覆盖默认。embedding 通过 `FACTA_EMBED_PROVIDER`（默认 `siliconflow`）切换；缺 key 或未装 `[rag]` 时自动降级词袋嵌入，对话不报错（只是检索质量变差），侧栏环境徽章会显示「检索 词袋（降级）」。详见 [ADR 070](docs/decisions/070-multi-provider-compatibility.md)。

Providers not listed need no code changes: override defaults directly with `{PREFIX}_BASE_URL` + `{PREFIX}_MODEL`. Embeddings switch via `FACTA_EMBED_PROVIDER` (default `siliconflow`); a missing key or uninstalled `[rag]` degrades to bag-of-words embeddings — chat keeps working (only retrieval quality drops), and the sidebar env badge shows "检索 词袋（降级）". See [ADR 070](docs/decisions/070-multi-provider-compatibility.md).

### 可选能力 / Optional capabilities

这两件不配置也能跑，配了多两块能力（`.env.example` 里都有现成注释行）：

- **联网搜索 / Web search**：填 `TAVILY_API_KEY`（或 `BOCHA_API_KEY`，博查优先）。不填则 `web_search`/`fetch_web` 自动不上工具菜单，其余功能不受影响。
  Set `TAVILY_API_KEY` (or `BOCHA_API_KEY`, which takes precedence). Without it the `web_search`/`fetch_web` tools simply stay off the menu — everything else works.
- **场景路由 / Scenario routing (M10)**：填 `JEV_API_KEY`（可选 `JEV_BASE_URL`）。轮首由 Jev 按 direct / single_tool / complex 决定工具菜单形状；不填走原生全菜单路径，mock 模式自动跳过。
  Set `JEV_API_KEY` (optional `JEV_BASE_URL`) for per-turn direct / single_tool / complex routing; without it the agent uses the native full-menu path (skipped automatically in mock mode).

### 测试 / Tests

```bash
python -m pip install -e ".[dev,rag,web]"
python -m pytest --collect-only -q | tail -n 1   # 当前用例数，以本次输出为准
python -m pytest
ruff check src/ evals/ tests/
mypy
```

用例数随代码演进，不在文档里手抄固定数字。<br>
The test count changes with the code; read it from the command above instead of a hard-coded number.

浏览器冒烟用例另需 Chromium，可用 `python -m playwright install chromium` 安装。<br>
The browser smoke tests also need Chromium. Install it with `python -m playwright install chromium`.

覆盖率是门禁，只在 CI 的 Linux/py3.12 那一格跑（同一份代码不重复统计）。口径是**行覆盖率**（未开 `--branch`），阈值写在 `pyproject.toml` 的 `[tool.coverage.report]`：当前 `fail_under = 92`，基线 93.1%。本地复现：

```bash
python -m coverage run --source=src/facta -m pytest -q
python -m coverage report
```

阈值只升不降：基线连续两次合并都高出阈值 ≥1pp，就把 `fail_under` 上调 1（随当次 PR 改一行）；只有分母变了（删成片死代码、缩 `--source` 范围）才允许下调，并在 PR 里写明新旧分母。测试被 skip 导致掉下来不算理由——该补环境依赖，不动阈值。<br>
Coverage is a gate, measured as **line** coverage (no `--branch`) on the Linux/py3.12 job only, with `fail_under = 92` against a 92.9% baseline. Raise it one point after two consecutive merges clear the threshold by ≥1 point; lower it only when the denominator changes, documented in the PR.

## 系统架构 / Architecture

![系统架构图 / System Architecture](docs/assets/architecture.png)

Facta 无需 Agent 框架。编排、记忆、检索、工具和模型接入分层实现，可以独立替换。<br>
Facta implements orchestration, memory, retrieval, tools, and model access without an agent framework. Each layer can be replaced independently.

完整设计见[架构文档](docs/architecture.md)与 127 份[决策记录](docs/decisions/)。<br>
See the [architecture guide](docs/architecture.md) and 127 [decision records](docs/decisions/) for the full design.

## 特性 / Features

- **ReAct 主循环 / ReAct loop**：感知 → 决策 ⇄ 工具调用 → 观察；模型掌握决策权，程序掌握执行权。<br>
  Perceive → decide ⇄ call tools → observe; the model owns decisions, the program owns execution.
- **九族内置工具 / Nine built-in tool families**：time / history / notes / files / terminal / web / todo / plan+spawn / graph；另有 stdio + HTTP 双传输的 MCP 客户端。<br>
  time / history / notes / files / terminal / web / todo / plan+spawn / graph; plus an MCP client over both stdio and HTTP transports.
- **Plan-then-act 人审掌舵 / Plan-then-act with human steering**：复杂任务先出计划等人批准，步骤派发自动回写，终态收官校验。<br>
  Complex tasks start with a plan awaiting approval; dispatched steps write back automatically, and final states are verified at close-out.
- **场景路由 / Scenario routing**：轮首一针按 direct / single_tool / complex 决定工具菜单形状（可插拔，缺席走原生路径）。<br>
  One classifier call per turn (direct / single_tool / complex) shapes the tool menu (pluggable; absent → native path).
- **多层记忆 / Layered memory**：会话内消息、滚动摘要（底片不动）、跨会话多会话、`data/learned` 三桶固化管线（萃取 → 枚举审查 → 硬校验）、用户级记忆外置。<br>
  In-session messages, rolling summaries (originals never mutated), cross-session recall, a three-bucket consolidation pipeline for `data/learned` (extract → enumerated review → hard validation), and externalized user-level memory.
- **RAG 知识层 / RAG knowledge layer**：BGE-M3 向量嵌入 + ChromaDB 增量向量库 + 知识图谱（抽取 / 增量同步 / 查询原语），检索带出处。<br>
  BGE-M3 embeddings + an incremental ChromaDB vector store + a knowledge graph (extraction / incremental sync / query primitives); retrieval always carries provenance.
- **LLM 网关 / LLM gateway**：OpenAI 兼容接口；记账、重试超时、双档缓存、熔断四件套 + FallbackLLM 降级链。<br>
  An OpenAI-compatible interface with metering, retry/timeout, two-tier caching, and circuit breaking, plus a FallbackLLM degradation chain.
- **崩溃恢复 / Crash recovery**：工具边界落盘账本，进程被 kill -9 后重启自动 heal，已记录的结果原样恢复；结果未知的副作用会提示模型先核验再继续。逐工具账本由 Web 服务维护；CLI 只在轮末落盘（ADR 040）。<br>
  A ledger is persisted at tool boundaries; after a kill -9 the process self-heals on restart — recorded results are restored as-is, and side effects with unknown outcomes prompt the model to verify before continuing. The per-tool ledger is maintained by the Web server; the CLI persists only at round end (ADR 040).
- **安全收口 / Safety gates**：L0/L1 命令白名单 + L2 确认缝、外部命令三档执行隔离（`FACTA_SANDBOX`：none / workspace-write / container；后端按平台探测 seatbelt 或 bwrap，无可用后端时诚实降级不假装有围栏）× 三档确认策略（`FACTA_APPROVAL_POLICY`：untrusted / on-request / never）、记忆写入围栏、审计 append-only；当前档位与实际后端在 Web 侧栏徽章直接可见。<br>
  L0/L1 command whitelists + an L2 confirmation gate, three-tier sandboxing for external commands (`FACTA_SANDBOX`: none / workspace-write / container; seatbelt or bwrap backend detected per platform, with honest degradation when no backend is available) × three-tier approval policy (`FACTA_APPROVAL_POLICY`: untrusted / on-request / never), a memory-write fence, and append-only audit logs; the configured level and actual backend are visible on the web sidebar badge.
- **CLI + Web 双壳 + VS Code 宿主 / CLI + Web shells + VS Code host**：FastAPI + SSE 流式（仅绑 127.0.0.1），零构建对话壳 + Preact 十一入口（任务视图（主入口）/ 任务 / 记忆 / 知识图谱 / 语料 / MCP 配置 / 方案评审 / 开工 Brief / 项目 / 代码交付 / 技能）；VS Code 壳单跳 iframe 复用同一界面，附任务面板命令（`facta.openTasks`）与状态栏只读计数。<br>
  FastAPI + SSE streaming (bound to 127.0.0.1 only): a zero-build chat shell plus eleven Preact entries — home (task view) / tasks / memory / knowledge graph / corpus / MCP config / review / brief / projects / code / skills. The VS Code host reuses the same UI via a single-hop iframe, adding a task-panel command and read-only status-bar counts.
- **离线评估 / Offline evaluation**：冻结题库 + git archive 副本剥离 + 注入金丝雀 + LLM-as-judge，CI 中与单元测试同跑。<br>
  A frozen scenario bank + git-archive copy isolation + injection canaries + LLM-as-judge, running in CI alongside unit tests.

### Facta 2.0：五跨越 / Five leaps in 2.0

- **任务委派 / Task delegation**：委派长期任务（goal + 技能 + 项目 + 授权档位），队列调度、steering 纠偏、取消 / 续跑、账单跟踪全在任务面板操作；[ADR 115](docs/decisions/115-m1-controllable-long-tasks.md)。<br>
  Delegate long-running tasks (goal + skill + project + authorization tier); queueing, steering, cancel/resume and billing all live in the tasks panel.
- **多任务队列与并发上限 / Multi-task queue**：创建即入队（202 即返），触发式调度 + 定时巡检兜底，默认最多 3 个任务并行，重启后排队任务自动回落续跑；[ADR 117](docs/decisions/117-m3-multitask-and-authorization.md)。<br>
  Tasks queue on creation with trigger-based scheduling and a periodic safety net; up to 3 run in parallel, and queued work survives restarts.
- **技能数据化 / Skills as data**：技能 = Markdown 文件（人设 / 工具池 / 预算 / 授权档位声明），加技能零代码改动，验证失败给出中文理由；[ADR 116](docs/decisions/116-m2-bounding-and-skills.md)。<br>
  A skill is a Markdown file (persona / tool pool / budget / authorization declaration) — adding one needs zero code changes.
- **内部评审与规划角色 / Internal review & planning roles**：仓库内置两个只读技能——`internal-review` 只审本轮新增产物与对外声明（每条给证据位置与否证条件，已关闭不翻，无证据清单不计轮次），`planner` 排优先级与依赖并单列需拍板项；报告归档 `docs/reviews/`。流程见 [ADR 120](docs/decisions/120-product-flow-in-dev-loop.md) 与[三方分工](docs/reviews/README.md)。<br>
  Two read-only built-in skills: `internal-review` reviews only this round's new artifacts and public claims, with evidence locations and falsification conditions, and `planner` orders the next batch and isolates decisions that need the user. Reports live in `docs/reviews/`.
- **授权档位 / Authorization tiers**：readonly / write 两档，技能文件是唯一真值源、请求只能收严；write 档任务级一次性写授权——首写停确认，批准后本任务后续写免停，确认卡明示该语义；[ADR 117](docs/decisions/117-m3-multitask-and-authorization.md)。<br>
  Two tiers (readonly / write); the skill file is the single source of truth and requests may only tighten. Write-tier tasks get one-shot write authorization: first write pauses for approval, then writes proceed; the confirm card says so explicitly.
- **项目记忆归属双模式 / Project memory ownership**：项目级记忆可集中存放或写入工作仓。在「项目」中切换，写入工作仓须显式同意。 [ADR 116](docs/decisions/116-m2-bounding-and-skills.md)<br>
  Project memory can be centralized or stored in the working repository. Manage it under Projects. In-repo writes require explicit consent.

---

## 其他界面 / More Screens

<details>
<summary>对话、记忆和知识图谱 / Chat, memory, and knowledge graph</summary>

| 对话 / Chat | 记忆 / Memory | 知识图谱 / Knowledge graph |
|---|---|---|
| ![对话面板 / Chat panel](docs/assets/screenshots/chat.png) | ![记忆面板 / Memory panel](docs/assets/screenshots/memory.png) | ![知识图谱 / Knowledge graph](docs/assets/screenshots/graph.png) |

</details>

## 竞品对照 / Competitive Comparison

[2026 年 9 月的 25 维对标图](docs/assets/competitive-comparison.png)记录了当时的能力、负面结果与失效边界。<br>
The [September 2026 comparison across 25 dimensions](docs/assets/competitive-comparison.png) records the capabilities, negative results, and failure modes observed at the time.

## 已知边界 / Known limits

诚实标注当前边界（M1–M4 挂账口径，未兑现项不在特性里宣称）：
Honest about current boundaries (M1–M4 ledger; nothing undelivered is claimed as a feature):

| 边界 / Boundary | 说明 / Notes |
|---|---|
| Run 级自动续跑默认关闭 / Run-level auto-resume is opt-in | 服务被杀留下的孤儿轮按 `interrupted` 收口；设置 `FACTA_RUN_AUTO_RESUME=chat`（聊天/技能）或 `all`（含任务侧）后，宿主启动时会在同一会话起新 Run 从轮级安全点继续（24 小时内、最多 2 次，默认关闭时行为与旧版一致）；也可手动 `POST /api/runs/{id}/resume` / orphaned runs end as `interrupted`; with `FACTA_RUN_AUTO_RESUME=chat|all` the host resumes them at startup in a new Run from the last round safe point (within 24h, max 2 attempts; off by default = unchanged), or resume manually via `POST /api/runs/{id}/resume` |
| 任务事件续传有窗口 / Task-event replay window is bounded | 断线重连超出发射端 500 条环形缓冲就退化为全量快照自愈（幂等，大列表会闪一下）；任务面事件本身不落盘 / reconnects beyond the 500-event ring fall back to an idempotent full snapshot; task events themselves are not persisted |
| 扩展不上 marketplace / Extension not on marketplace | VS Code 壳本地打包：`cd vscode && npm install && npm run compile && npx --yes @vscode/vsce package`，再手工安装 `.vsix` / build locally with that sequence, then install the `.vsix` |
| 无 CHANGELOG.md / No CHANGELOG.md | 变更历史真值源 = ADR + GitHub Release notes / change history lives in ADRs + GitHub Release notes |
| 长任务无人值守时长未验收 / Unattended long-task duration not accepted | M1 的「≥1 小时无人值守跑完」验收钉子六轮未达成，失败模式为模型在重活步骤前弃跑/跳步（调度/续跑/保险丝按设计工作），详见 [M1 验收报告](m1-acceptance-report.md) / M1's ≥1h unattended-run criterion was not met in six rounds — the model quits before heavy steps (scheduling/resume/fuses worked as designed); see the [M1 acceptance report](m1-acceptance-report.md) |

---

## 项目结构 / Layout

```
src/facta/
├── orchestrator/   # 编排层：run_turn 主循环、Agent 对象、依赖装配、崩溃账本 / orchestration: run_turn loop, Agent, DI assembly, crash ledger
├── tools/          # 工具层：ToolRegistry + 九族工具 + MCP 客户端 + 沙箱 / tools: ToolRegistry + nine families + MCP client + sandbox
├── core/           # 地基层：LLM 接口、网关四件套、场景路由 / core: LLM interface, gateway suite, scenario routing
├── evalkit/        # 评测内核：指标、指纹、归因、judge 解析 / evalkit: metrics, fingerprints, attribution, judge parsing
├── knowledge/      # 知识层：RAG 检索、向量库、知识图谱 / knowledge: RAG retrieval, vector store, knowledge graph
├── memory/         # 记忆层：会话、压缩、固化三桶、计划板 / memory: sessions, compression, three-bucket consolidation, plan board
├── server/         # Web 壳（FastAPI + SSE）与前端静态资源 / web shell (FastAPI + SSE) and frontend static assets
├── github_bot/     # GitHub bot 壳：非交互 worker、任务提示词 / GitHub bot shell: non-interactive worker, task prompts
├── cli.py / doctor.py / demo.py / demo_data/   # 对外入口：CLI、自检、演示与随包示例数据 / entry points: CLI, doctor, demo, bundled demo data
├── paths.py / skills.py / projects.py          # 路径真值源、技能表、项目登记 / path source of truth, skills, projects
evals/              # 离线评估：冻结题库、注入题库、judge / offline evals: frozen scenarios, injection bank, judge
servers/            # MCP 演示服务器 / MCP demo servers
vscode/             # VS Code 壳（单跳 iframe + 任务面板命令 + 状态栏计数 + IDE 上下文桥）/ VS Code shell (single-hop iframe, task-panel command, status-bar counts, IDE context bridge)
tests/              # pytest 测试 / pytest tests
docs/               # 架构文档与 ADR（127 份）/ architecture docs and ADRs (127)
data/               # 语料与运行时数据（notes/learned.example 入库，其余 gitignore）/ corpus & runtime data (notes + learned.example tracked; the rest gitignored)
```

装配遵循「唯一真值源」：CLI、Web 与 GitHub bot 三个壳都经 [orchestrator/assemble.py](src/facta/orchestrator/assemble.py) 依赖注入，条件装配（无 key 不挂路由、缺向量库不注册 RAG）。

Assembly follows a "single source of truth": CLI, Web and the GitHub bot all build through dependency injection in [orchestrator/assemble.py](src/facta/orchestrator/assemble.py), with conditional assembly (no key → no router; no vector store → no RAG tools).

### 前端开发 / Frontend dev

本地可自建 `frontend/index.html` 作为跳转页（meta refresh → `/fw/tasks.html`）；该文件已在
`.gitignore` 中，不是构建入口、也不随仓库分发。Vite 构建入口是
`tasks/memory/graph/notes/mcp/review/brief/projects/skills.html`，
产物落在 `src/facta/server/static/fw/`（入库）。

You can create a local `frontend/index.html` redirect page (meta refresh → `/fw/tasks.html`);
it is gitignored, not a build entry, and not shipped. Vite builds
`tasks/memory/graph/notes/mcp/review/brief/projects/skills.html`
into `src/facta/server/static/fw/` (tracked).

新克隆后跑开发服务器，根路径没有入口页——直接打开子页面即可（Vite 默认只绑 `localhost`）：

```bash
cd frontend && npm install && npm run dev     # 然后访问 http://localhost:5173/fw/tasks.html
```

On a fresh clone the dev server root has no index page — open a subpage directly at
`http://localhost:5173/fw/tasks.html` (Vite binds `localhost` by default).

---

## 文档导航 / Documentation

| 文档 / Doc | 内容 / Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | 系统架构（分层图、127 份 ADR 索引、在册触发信号）/ System architecture (layered diagram, index of 127 ADRs, registered trigger signals) |
| [统一工作入口](docs/product-unified-delegation.md) · [开发 Spec](docs/spec-unified-delegation.md) | 输入框、委派模板、任务详情与兼容契约 / Shared composer, delegation templates, task details, and compatibility |
| [docs/decisions/](docs/decisions/) | 架构决策记录（ADR 001–127，含否决档案）/ Architecture decision records (ADR 001–127, incl. rejected alternatives) |
| [ISSUE_LEDGER.md](ISSUE_LEDGER.md) | 在册问题台账（级别 / 证据 / 状态 / 再评估条件）/ Issue ledger (severity, evidence, status, re-evaluation triggers) |
| [docs/reviews/](docs/reviews/) | 评审与规划轮次索引及报告 / Review and planning round index |
| [m5-acceptance-report.md](m5-acceptance-report.md) | M5 验收报告（自动化证据与未覆盖项）/ M5 acceptance report (automated evidence and gaps) |
| [SECURITY.md](SECURITY.md) | 安全策略与私下披露渠道 / Security policy and private disclosure |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 贡献入口：本地测试与静态检查、PR 四问 + 视角自检、提交信息规范 / How to contribute: local checks, PR description gate, commit conventions |
| [docs/posts/](docs/posts/) | 对外设计文章（先仓库后外发）/ Outward design articles (repo-first) |
| [docs/manual-test-cases.md](docs/manual-test-cases.md) | 人工测试用例集 / Manual test cases |
| [docs/github-bot.md](docs/github-bot.md) | facta-bot 接入指南（issue 打 label 自动修、PR 自动审查的 GitHub 接入层配置手册）/ facta-bot integration guide (GitHub entry layer: label an issue to auto-fix, auto-review PRs) |

## 维护者发布 / Release

发布走 `scripts/release.sh`：先校验包版本 / `__version__` / 发布说明 / tag 前缀，再跑测试与 lint、构建 wheel 和 vsix、生成 release notes 副本，最后打印 `git tag` 与 `gh release` 命令。<br>
Releases go through `scripts/release.sh`: version consistency, tests and lint, wheel/vsix builds, release-notes copy, then the `git tag` / `gh release` commands.

```bash
scripts/release.sh 2.1.0 --dry-run   # 全流程排练；不创建 tag，也不创建 GitHub Release
scripts/release.sh 2.1.0             # 真发版；最后一步需要人工输入 yes 确认
```

## 许可证 / License

[MIT](LICENSE)
