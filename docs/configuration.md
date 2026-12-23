# Facta 配置

所有配置都通过项目根目录的 `.env` 或 shell 环境变量提供。`.env` 已被 `.gitignore` 排除，
不会被提交。优先级：**shell 环境变量 > `.env` > 代码默认值**（`load_dotenv` 不覆盖已有变量）。

## 1. 最小配置

```bash
cp .env.example .env
```

```dotenv
# 最小可用：只接对话
DEEPSEEK_API_KEY=sk-...
```

```dotenv
# 想要语义检索：再配 embedding key
DEEPSEEK_API_KEY=sk-...
SILICONFLOW_API_KEY=sk-...
```

并安装 RAG 依赖：

```bash
python -m pip install -e ".[web,rag]"
# 或
bash scripts/start.sh --with-rag
```

## 2. 模型供应商

| 供应商 | 配置前缀 | 默认 base_url | 默认模型 | 默认 key 环境变量 |
|---|---|---|---|---|
| `mock` / `echo` / `repeat` | — | — | — | 不需要 |
| `deepseek` | `DEEPSEEK_` | api.deepseek.com | deepseek-chat | `DEEPSEEK_API_KEY` |
| `deepseek-flash` | `DEEPSEEK_` | api.deepseek.com | deepseek-flash | `DEEPSEEK_API_KEY` |
| `siliconflow` | `SILICONFLOW_` | api.siliconflow.cn/v1 | DeepSeek-V3 | `SILICONFLOW_API_KEY` |
| `openai` | `OPENAI_` | api.openai.com/v1 | gpt-4o-mini | `OPENAI_API_KEY` |
| `qwen` | `DASHSCOPE_` | dashscope.aliyuncs.com/compatible-mode/v1 | qwen-plus | `DASHSCOPE_API_KEY` |
| `zhipu` | `ZHIPU_` | open.bigmodel.cn/api/paas/v4 | glm-4-flash | `ZHIPU_API_KEY` |
| `moonshot` | `MOONSHOT_` | api.moonshot.cn/v1 | moonshot-v1-8k | `MOONSHOT_API_KEY` |

每家都支持 `{PREFIX}_BASE_URL`、`{PREFIX}_MODEL` 覆盖默认值；`{PREFIX}_TIMEOUT` 控制请求超时（秒，默认 30）。
不在表里的 OpenAI 兼容中转商不必改代码，配好这三个变量即可。

入口的默认供应商不同，这是容易混淆的一点：

- CLI：`python -m facta` 默认 `deepseek-flash`，也可以显式传 `python -m facta siliconflow`。
- Web：读 `FACTA_PROVIDER`，默认 `deepseek`。旧名 `AGENT_PROVIDER` 仍兼容。
- `--mock` / `python -m facta mock` 强制教学模型，不读 key。

## 3. 配置项全表

### 3.1 模型与检索

| 变量 | 默认值 | 说明 |
|---|---|---|
| `FACTA_PROVIDER` | `deepseek` | Web 入口的模型供应商；CLI 用位置参数，不读它 |
| `{PREFIX}_API_KEY` | 空 | 对应供应商的 key；缺了会启动失败（Web/CLI 均为诚实报错） |
| `{PREFIX}_BASE_URL` | 供应商默认 | 中转商/自建网关时覆盖 |
| `{PREFIX}_MODEL` | 供应商默认 | 覆盖聊天模型名 |
| `FACTA_EMBED_PROVIDER` | `siliconflow` | embedding 供应商，可选 `siliconflow` / `openai` |
| `{PREFIX}_EMBED_MODEL` | 供应商默认 | 单独覆盖 embedding 模型（不会影响聊天模型） |
| `FACTA_SEMANTIC_CACHE` | 未设置 | 设为 `1` 开启实验性语义缓存；可能跨上下文串味，默认关闭 |

**embedding 是第二套 key。** 只配 LLM key 时，检索会自动降级为词袋（Bag-of-Words），
对话正常但检索质量下降；`facta doctor` 会明确显示「检索降级为词袋」。
降级是运行时行为，不是错误——补齐 key 和 `[rag]` 后重启即恢复语义检索，旧向量仍在。

### 3.2 Web 服务

| 变量 | 默认值 | 说明 |
|---|---|---|
| `FACTA_SERVER_PORT` | `8000` | Web 端口；服务只绑 `127.0.0.1`，不对局域网/公网开放，也没有鉴权 |
| `FACTA_ALLOWED_HOSTS` | 未设置 | Host/Origin 校验的额外白名单（逗号分隔）；默认只信 `127.0.0.1` / `localhost` / `::1`，仅测试或特殊代理需要 |

```bash
FACTA_SERVER_PORT=8001 python -m facta.server
# 或
bash scripts/start.sh --port 8001
```

### 3.3 数据位置

| 变量 | 默认值 | 说明 |
|---|---|---|
| `FACTA_DATA_DIR` | 仓库内 `data/` | 数据根。设为绝对路径后，笔记/技能/图谱/会话/向量库等全部跟着走 |
| `FACTA_USER_MEMORY` | `~/.facta/user.md` | 用户级记忆单文件；跨项目共享，不进任何 git |
| `MCP_SERVERS` | 仓库根 `mcp_servers.json` | 个人 MCP 配置路径；默认文件含一个 notes 演示服务器 |
| `FACTA_AGENT_WORKSPACE` | 仓库根（源码）/ 启动目录（wheel） | 工具与 binding-none 任务沙箱的默认工作区。一般不用设；`facta demo` 用它把工具锚点隔离到演示根，不改全局 `WORKSPACE_ROOT` |

`FACTA_DATA_DIR` 指向新目录时，仓库自带的演示语料和技能不会自动复制过去；
`facta doctor` 会提示「空数据根」，需要你从仓库 `data/notes`、`data/skills` 复制过去，
或者直接运行 `facta demo` 让它在独立演示根里自动灌入。

`facta demo` 会为子进程固定四个变量：`FACTA_DATA_DIR`、`FACTA_USER_MEMORY`、
`MCP_SERVERS`、`FACTA_AGENT_WORKSPACE`，全部指向 `~/.facta/demo`（或 `--data-dir`）。
其中 `MCP_SERVERS` 指向 demo 自带的空清单，个人 MCP 不会进入演示进程。

### 3.4 可选能力

| 变量 | 默认值 | 说明 |
|---|---|---|
| `TAVILY_API_KEY` | 空 | 联网搜索；不配则 `web_search` / `fetch_web` 不上工具菜单 |
| `BOCHA_API_KEY` | 空 | 博查搜索；与 Tavily 同时存在时博查优先 |
| `JEV_API_KEY` | 空 | M10 场景路由；不配走原生全菜单路径，mock 模式自动跳过 |
| `JEV_BASE_URL` | `https://api.typesafe.ai/v1/systemone` | Jev 服务地址 |

联网工具还需要 `[rag]` 里的 `httpx` 与 `html2text`。

### 3.5 安全与确认

| 变量 | 默认值 | 说明 |
|---|---|---|
| `FACTA_SANDBOX` | `workspace-write` | 终端命令隔离档：`none`（关围栏）/ `workspace-write`（写限项目根 + TMPDIR）/ `container`（尚未实现，按 workspace-write 探测） |
| `FACTA_APPROVAL_POLICY` | `on-request` | 确认策略：`untrusted`（全确认）/ `on-request`（按工具）/ `never`（跳过确认，仅建议无头/bot） |
| `FACTA_APPROVAL_TIMEOUT_S` | `0` | 审批等待超时（秒）；`0`=关闭，显式 `>0` 后到点自动拒绝（ADR 124） |

沙箱后端按平台探测：macOS 用系统自带 `sandbox-exec`（seatbelt），Linux 用 `bubblewrap`（bwrap）。
没有可用后端时会诚实降级为原样执行，`facta doctor` 会警告。
实际档位与后端会显示在 Web 侧栏徽章和 `/api/status` 中。

### 3.6 观测（可选，默认关闭）

观测是只读旁路：审计 jsonl 与 `CallLedger` 仍是安全/成本真值，OpenTelemetry
只做镜像。不设 `FACTA_OTEL` 时全链路 no-op，测试与 `facta demo` 零感知。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `FACTA_OTEL` | 未设置 | 设为 `1` 打开旁路；需要 `[otel]` extra（`pip install -e ".[otel]"`） |
| `FACTA_OTEL_EXPORTER` | `file` | `file`（本地 jsonl）/ `none`（只留本地告警）/ `otlp`（需另装 `opentelemetry-exporter-otlp-proto-http`，缺包回退 file） |
| `FACTA_OTEL_DIR` | `<DATA_ROOT>/otel` | trace / 指标 / 告警的落盘目录 |
| `FACTA_OTEL_ALERTS` | `1` | 设为 `0` 关闭本地阈值告警 |
| `FACTA_ALERT_TOOL_FAILURE_RATE` | `0.5` | 工具失败率告警阈值（最近 ≥10 笔） |
| `FACTA_ALERT_APPROVAL_WAIT_S` | `300` | 单次审批等待告警阈值（秒） |
| `FACTA_ALERT_LLM_FAILURES` | `3` | LLM 连续失败告警阈值 |
| `FACTA_ALERT_RUN_S` | `600` | 单 Run 时长告警阈值（秒） |

本地默认落 `data/otel/traces-*.jsonl`、`metrics-*.jsonl`、`alerts-*.jsonl`，
不需要常驻 collector。告警只写 logger 与告警文件，不取消 Run、不改任务状态。

### 3.7 高级调优（非上手必需）

以下是内部预算/并发参数，默认值适用于个人本机使用。改之前先确认你理解代价。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `FACTA_MAX_CONCURRENT_TASKS` | `3` | 同时运行的后台任务上限 |
| `FACTA_MAX_CONCURRENT_RUNS` | `5` | 会话 Run 的并发上限 |
| `FACTA_TASK_MAX_CONTINUATIONS` | `20` | 单个任务最大续跑次数 |
| `FACTA_TASK_MAX_WALL_CLOCK_S` | `7200` | 单个任务墙钟上限（秒） |
| `FACTA_TASK_MAX_COST` | 未设置 | 单个任务成本上限（元）；不设不限制 |
| `FACTA_PLAN_SKIPPED_LIMIT` | `3` | 计划步骤连续跳过上限 |
| `FACTA_STUCK_LIMIT` | `3` | 主循环连续无进展上限 |
| `FACTA_CONSOLIDATE_THRESHOLD` | `20` | 攒够多少条消息触发一次记忆固化 |
| `FACTA_MEMORY_BUDGET` | `6000` | 注入记忆的字符预算 |
| `FACTA_TOMBSTONE_KEEP_DAYS` | `7` | 记忆墓碑保留天数 |
| `FACTA_RUN_AUTO_RESUME` | `off` | Run 级自动续跑：`off` / `chat`（聊天与技能）/ `all`（含任务侧）；宿主启动时恢复被中断的轮（ADR 122） |
| `FACTA_RUN_RESUME_WINDOW_S` | `86400` | 自动续跑时效窗口（秒，默认 24 小时） |
| `FACTA_RUN_RESUME_MAX_ATTEMPTS` | `2` | 自动续跑连续尝试上限 |
| `FACTA_RUN_RESUME_QUEUE_TTL_S` | `600` | 恢复租约在队列中的存活时间（秒） |
| `FACTA_ROUND_COMMIT` | 跟随自动续跑开关 | 轮级安全点是否落账本；显式设置优先，缺省跟随 `FACTA_RUN_AUTO_RESUME` |
| `FACTA_SCHEMA_STRICT` | `0` | 运行时落盘结构严格模式：`1` 时拒绝缺 `schema_version` 的旧文件（ADR 125） |
| `FACTA_DEMO` | 未设置 | 演示模式标记，由 `facta demo` 自动置 `1`；无需手设 |

## 4. 数据布局

数据根的默认值取决于安装方式：

- 源码运行（`pip install -e .`）：仓库内 `data/`。
- wheel 安装（`pip install dist/facta-*.whl`）：`~/.facta/data`，避免写进 site-packages；
  工作区默认是启动时的当前目录。

设置 `FACTA_DATA_DIR` 后两边都整体迁移。

| 路径 | 内容 | 是否入库 |
|---|---|---|
| `data/notes/` | 知识库笔记（`.md`） | 已跟踪演示语料入库；新增/未跟踪笔记忽略 |
| `data/skills/` | 技能定义（一个技能一个 `.md`） | 入库（4 个内置技能） |
| `data/graph.json` | 知识图谱投影 | 入库 |
| `data/learned/` | 会话固化出的项目级记忆 | 仅示例文件入库，生成内容忽略 |
| `data/memory/sessions/` | 所有会话（身份=文件名） | 运行时，忽略 |
| `data/checkpoints/` | 崩溃恢复账本 | 运行时，忽略 |
| `data/bench/` | 基准测试产物（bench 脚本输出） | 运行时，忽略 |
| `data/tasks/` | 任务快照与 Run 明细 | 运行时，忽略 |
| `data/vector_db/` | ChromaDB 向量库 | 运行时，忽略 |
| `data/audit/` | 工具调用审计日志 | 运行时，忽略 |
| `data/otel/` | 观测旁路导出（trace / 指标 / 告警 jsonl，ADR 123） | 运行时，忽略 |
| `data/worktrees/` | 任务沙箱 worktree | 运行时，忽略 |
| `data/todos.json` | 个人待办 | 运行时，忽略 |
| `data/approvals.json` | 待审批与已裁决的工具写入记录 | 运行时，忽略 |
| `data/projects/projects.json` | 项目登记表 | 运行时，忽略 |
| `~/.facta/user.md` | 用户级记忆 | 仓库外，不进任何 git |

### 备份

至少要备份这些「丢了就没了」的内容：

```bash
# data/projects/projects.json 与 ~/.facta/user.md 可能尚未生成；存在才加入备份
args=(data/notes data/skills data/graph.json data/learned)
[ -f data/projects/projects.json ] && args+=(data/projects/projects.json)
[ -f "$HOME/.facta/user.md" ] && args+=(-C "$HOME" .facta/user.md)
tar czf facta-backup.tgz "${args[@]}"
```

### 重置

重置运行时数据前先停服务：

```bash
# 保留语料与技能，只清会话/向量/任务/审计/基准产物
rm -rf data/memory data/vector_db data/checkpoints data/tasks data/audit data/worktrees data/otel data/bench
rm -f data/todos.json data/approvals.json

# 彻底回到仓库初始状态（连演示语料一起还原）
git checkout -- data
```

`data/notes`、`data/skills`、`data/graph.json` 是资产，不是缓存；不要为了「清干净」直接删掉。
`data/approvals.json` 是运行态审批记录，不需要备份；曾提交过的个人笔记请从索引里移除
（`git rm --cached`），之后新笔记按「未跟踪即忽略」的约定不会进仓库。

## 5. MCP 配置

仓库根 `mcp_servers.json` 默认带一个 notes 演示服务器。个人配置（可能含 API key）
建议放在仓库外，用 `MCP_SERVERS` 指向它：

```dotenv
MCP_SERVERS=/Users/you/.facta/mcp_servers.json
```

相对路径会按仓库根解析，不跟随启动目录。单台服务器启动失败只警告、不阻断服务；
具体可用服务器以 Web「MCP」页面的运行时清单为准。

## 6. 自检

```bash
FACTA_PROVIDER=mock python -m facta doctor   # 无 key 时；有 key 可去掉环境变量
```

doctor 会检查 Python 版本、基础/可选依赖、`.env`、LLM key、embedding key 与 RAG 模式、
数据目录可写性、语料/技能/图谱数量、端口占用、沙箱后端、确认策略与联网 key。
退出码：全部无失败项为 0，存在失败项为 1。启动前先跑它，比看 traceback 快。
