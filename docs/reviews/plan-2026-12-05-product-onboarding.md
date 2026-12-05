# Facta 对外可用性规划（2026-12-05）

> 只读核查，未改代码。基线：`main` @ 19d6bbc（巡检已冻结，收口页
> [patrol-closeout-2026-12-05](patrol-closeout-2026-12-05.md)）。
> 本文件是规划，不是对外文档；对外文档按第 5 节清单另起。
> 核查范围：README、pyproject、.env.example、入口/装配/路径/模型/知识库/技能/项目/Web 代码，
> 以及 `data/` 的实际入库清单。

## 1. 一句话现状

代码能跑、能力齐全，但「外部人从零到用起来」仍依赖作者口头信息：没有一键启动、没有环境自检、
没有任务式上手文档和故障排查；README 更像功能清单，不是操作手册。
第一批应补 P0 的启动路径与最小上手文档，而不是再加功能。

## 2. 现状核查

### 2.1 已有、可直接复用

| 资产 | 位置 | 结论 |
|---|---|---|
| CLI 入口 | `python -m facta [provider]` | 可选 mock/echo/repeat，默认 `deepseek-flash`；无 `--help` |
| Web 入口 | `python -m facta.server` | 默认 `deepseek`；只绑 127.0.0.1；端口可配 |
| 离线 mock | `python -m facta mock` / `FACTA_PROVIDER=mock python -m facta.server` | 不需要 key，可看完整 UI |
| 前端产物 | `src/facta/server/static/fw/`（入库） | 不改前端不需要 Node/npm |
| 内置技能 | `data/skills/*.md`（4 份，入库） | 加技能 = 加文件，零代码 |
| 演示语料 | `data/notes/*.md`（15 篇入库）+ `data/graph.json`（入库） | 新克隆即有知识库和图谱底子 |
| 配置模板 | `.env.example` | 覆盖模型、embedding、联网、Jev、沙箱、确认策略 |
| 功能说明 | `README.md` | 功能/供应商/边界写得较全，但非任务式操作手册 |

### 2.2 缺口（按「外部用户会走的路径」）

| 环节 | 现状 | 缺口 |
|---|---|---|
| 装依赖 | README 一行 `pip install -e ".[web]"` | 没有 Python 版本检查；没有 extras 选择矩阵（`web/rag/dev` 各管什么） |
| 启动 | 手动两条命令 | 没有一键脚本、没有 console script、没有 `--help` |
| 缺 key | 直接 `python -m facta.server` 会抛 `RuntimeError` | 未见友好提示与「先用 mock」的下一步 |
| 首次运行 | 自动建目录、补人设、同步知识库/图谱 | 没有自检；同步耗时/花费、RAG 降级只进日志 |
| 真正用起来 | README 有「委派长任务」三段 | 没有「第一次对话 → 第一篇笔记 → 第一次检索 → 第一个任务」的闭环 |
| 出问题 | 错误多为 traceback/日志 | 没有 troubleshooting；端口、审批、路径错误靠猜 |
| 数据 | 默认 `data/`，可 `FACTA_DATA_DIR` | 没有目录说明、备份/重置方法 |
| 高级能力 | skills/MCP/projects/VS Code 有代码与 ADR | 没有面向使用者的最小操作说明 |

### 2.3 文档与代码对账（已发现的漂移）

| 项 | 现状 | 处理建议 |
|---|---|---|
| README 测试数 | 写「实测 1009」；当前 `tests/` 静态计数 1220 个 `def test_` | 以一次真实 `pytest` 结果为准后统一，不拍脑袋改 |
| 端口 | 代码支持 `FACTA_SERVER_PORT`（`server/__main__.py`） | README/.env.example 未提；补进配置文档 |
| 数据根 | 代码支持 `FACTA_DATA_DIR`（`paths.py`） | README/.env.example 未提；补进配置文档 |
| MCP 个人配置 | 代码支持 `MCP_SERVERS`（`assemble.py`） | README/.env.example 未提；补进配置文档 |
| 并发/任务预算 | `FACTA_MAX_CONCURRENT_*`、`FACTA_TASK_MAX_*` 等 | 属高级运维项，配置文档单列「高级」 |
| 版本/ADR | `2.0.0` 与 `__init__.py` 一致；118 篇 ADR + veto 档案 | 无需改，文档引用时保持一致 |

## 3. 隐性前提（只有口头才知道的）

| # | 前提 | 代码证据 | 不满足时用户看到什么 | 对外落点 |
|---|---|---|---|---|
| 1 | Python 3.11+；CI 实测 3.12 | `pyproject.toml`、`.github/workflows/ci.yml` | 装依赖失败/行为未验证 | 上手文档「环境要求」 |
| 2 | 基础依赖只有 openai/dotenv；Web 要 `[web]`；语义 RAG/联网/HTTP MCP 要 `[rag]` | `pyproject.toml` | 起服务报缺 fastapi；检索降级；`fetch_web` 报缺 httpx/html2text | 依赖矩阵 + start.sh 选项 |
| 3 | 真模型至少一个 LLM key；Web 默认 `deepseek`，CLI 默认 `deepseek-flash`，都读 `DEEPSEEK_API_KEY` | `core/llm.py`、`server/__main__.py` | 启动 `RuntimeError: 缺少 DEEPSEEK_API_KEY` | 配置文档「最小真实配置」 |
| 4 | embedding 是另一套 key：默认 `siliconflow`，需 `SILICONFLOW_API_KEY` + `[rag]` | `knowledge/knowledge_base.py`、`assemble.py` | 检索静默降级为词袋，只有 `logger.info`，界面不提示 | 配置文档 + doctor 警告 |
| 5 | 联网工具要 `TAVILY_API_KEY`/`BOCHA_API_KEY`，且 `[rag]` 提供 httpx/html2text | `tools/web.py` | 工具不上菜单；或调用时报缺依赖 | 配置文档「可选能力」 |
| 6 | 端口默认 8000，`FACTA_SERVER_PORT` 可改；只绑 127.0.0.1、无鉴权 | `server/__main__.py` | 端口占用直接起不来；外部访问不了 | 上手文档 + troubleshooting |
| 7 | 数据根默认仓库内 `data/`；`FACTA_DATA_DIR` 可迁；运行时目录会自动建；用户级记忆在 `~/.facta/user.md` | `paths.py`、`assemble.py`、`memory/store.py` | 不知道会话/记忆/向量库在哪，不敢备份或重置 | 配置文档「数据布局」 |
| 8 | 新克隆自带 15 篇笔记、`graph.json`、4 个技能；wheel/新 `FACTA_DATA_DIR` 不自带 | `git ls-files data`、`skills.py` | 以为知识库/技能坏了；或 wheel 装完技能为空 | 上手文档「演示语料」+ wheel 验收 |
| 9 | 首次启动会同步知识库；真模型首次 embedding 会花时间和钱；新数据根/缺 `graph.json` 会全量抽取图谱 | `assemble.py::_sync_notes_and_graph` | 看起来「卡住」或产生未预期费用 | 上手文档「首次启动会做什么」 |
| 10 | 默认确认策略 `on-request`、沙箱 `workspace-write`；写/终端首次触发会停确认 | `tools/registry.py`、`tools/sandbox.py`、README 安全段 | 任务「不动了」，其实是等审批 | 上手文档 + troubleshooting |
| 11 | 任务可绑定 Git 仓库/分支；路径或分支不合法直接 400；项目登记是可选的 | `server/app.py::create_task`、`projects.py` | 委派失败，不知道是路径还是分支问题 | 使用指南「任务委派」 |
| 12 | 技能文件格式严格；坏文件会让装配直接失败 | `skills.py::load_skills` | 服务起不来，错误是 `ValueError` | 配置/技能文档 |
| 13 | 仓库根 `mcp_servers.json` 默认带 notes 演示服务器；个人配置用 `MCP_SERVERS` | `assemble.py`、`tools/mcp_config.py` | 不知道多出来的工具从哪来；或改错文件 | 配置文档「MCP」 |
| 14 | macOS/Linux；任务绑定需要 git；Node 只在重建前端时需要；Chromium 只在浏览器测试时需要 | README、CI、`frontend/package.json` | Windows 用户踩坑；误装 Node | 上手文档「平台与工具链」 |
| 15 | `.env` 放仓库根，由 `load_dotenv()` 读取；直接启动不会先做环境检查 | `server/__main__.py`、`orchestrator/assemble.py` | 配错 key/缺 key 以 traceback 结束 | doctor + 配置文档 |

## 4. 最容易卡住的步骤（按概率 × 影响排序）

### P0：不解决就无法「无口头说明跑起来」

| 顺序 | 卡点 | 用户实际看到 | 现有代码行为 | 处理方向 |
|---|---|---|---|---|
| 1 | 没有 LLM key 直接起 Web | `RuntimeError: 缺少 DEEPSEEK_API_KEY...` + traceback | `assemble` 内抛异常，入口不捕获 | doctor 预检；入口友好报错并给 mock/配置两条路 |
| 2 | 只配了 LLM key，以为 RAG 正常 | 对话正常，但检索质量差；界面无提示 | 降级词袋，仅 `logger.info` | doctor 明确 `⚠️ RAG 降级`；配置文档写清两个 key |
| 3 | 8000 端口被占 | uvicorn 绑定失败 | 无预检 | start.sh/doctor 检测；文档给 `FACTA_SERVER_PORT` |
| 4 | 首次启动同步时间长/产生费用 | 终端停在同步日志；或账单增加 | 真模型会 embedding/抽取 | 文档写「首次启动会做什么」；doctor 预告 |
| 5 | 入口混淆 | 不知道用 CLI、Web、`/` 还是 `/tasks` | 三个入口并存 | 上手文档用一张流程图固定路径 |

### P1：能跑起来，但会在「用起来」时卡住

| 顺序 | 卡点 | 用户实际看到 | 处理方向 |
|---|---|---|---|
| 6 | 写操作/终端在等审批 | 任务状态不动，以为是卡死 | 上手文档「第一次写会停」+ 截图/状态说明 |
| 7 | 任务绑定仓库/分支填错 | `400 仓库路径不存在...` / 分支不存在 | 任务使用指南给最小示例；错误文案对照 |
| 8 | 不知道数据在哪、如何重置 | 不敢删、不敢备份 | 配置文档「数据布局/备份/重置」 |
| 9 | 技能/MCP 配错导致启动失败 | `ValueError`/MCP 警告 | 配置文档给合法样例；troubleshooting 对照 |
| 10 | wheel/非 editable 安装 | 数据目录/技能/静态资源与源码布局不同 | P1 单独做 wheel 验收与说明 |

### P2：范围外或低概率

| 顺序 | 卡点 | 处理方向 |
|---|---|---|
| 11 | Windows 用户 | 明确「暂不支持」，不承诺 |
| 12 | 前端重建/浏览器测试依赖 | README 开发段保留，不放进上手主路径 |

## 5. 优先级与第一批可交付清单

### 5.1 第一批（P0，建议下一次开工就做）

| ID | 交付物 | 内容要点 | 依赖 | 验收信号 |
|---|---|---|---|---|
| O1 | `python -m facta doctor`（或 `scripts/doctor.py`） | 检查 Python 版本、基础/可选依赖、LLM key、embedding key 与 RAG 模式、数据目录可写、notes/skills/graph 数量、端口占用、沙箱后端、确认策略；输出「通过/警告/失败 + 修复命令」 | 无 | 无 key 时明确提示；只配 LLM key 时给出 RAG 降级警告；全部就绪退出 0 |
| O2 | `scripts/start.sh` | 检查 Python → 建/复用 `.venv` → 安装 `.[web]`（可选 `--with-rag`）→ 缺 `.env` 时从模板复制并提示 → 预检端口 → 启动 `python -m facta.server`；支持 `--mock`、`--port`、`--no-install` | O1 | 干净克隆执行 `bash scripts/start.sh --mock` 后，`/api/status`、`/`、`/tasks` 均 200；Ctrl-C 干净退出 |
| O3 | `docs/getting-started.md` | 两条路径：5 分钟 mock（看 UI）与 15 分钟真实模型（key → 对话 → 笔记 → 检索 → 任务）；每步给预期输出 | O2 | 非作者按文档从零走通，无需口头补充 |
| O4 | `docs/configuration.md` | 供应商/embedding/联网/路由/env 全表；`data/` 布局与 `FACTA_DATA_DIR`；端口与本地访问；确认/沙箱；高级项单列 | 无 | 代码里用户可设的 env 要么有说明，要么标「内部/勿改」 |
| O5 | `docs/troubleshooting.md` | 覆盖第 4 节 P0/P1 的 10 个症状：现象 → 原因 → 命令 → 预期 | O1/O2 | 每个症状有可复现命令与判断标准 |
| O6 | README 快速开始收敛 | 顶部改成 ≤20 行的「一键启动 + 三条文档链接」；功能/供应商细节保留；修正测试数等漂移 | O3 | 新读者从 README 能直达上手文档，不迷路 |
| O7 | 干净克隆验收记录 | 在临时目录 clone，按文档跑 mock/真实两条路径，记录命令、输出、耗时、失败点 | O1–O6 | 记录落在 `docs/reviews/`，无「只有作者知道」的步骤 |

实施顺序建议：**O1 → O2 → O3/O4/O5 → O6 → O7**。
O1 先做，start.sh 直接复用其检查逻辑；O3/O4/O5 可并行起草，但命令以 O2 的最终参数为准。

### 5.2 第二批（P1，第一批验收通过后）

| 项 | 内容 | 验收信号 |
|---|---|---|
| 使用指南：任务/审批/项目 | 从「委派一个只读任务」到「写任务首次审批」再到「项目记忆归属」 | 新用户能独立完成一次任务并解释审批卡 |
| 使用指南：笔记/知识库/图谱 | 新增/编辑笔记、同步、检索、图谱缺口 | 新用户能建笔记并命中检索 |
| 使用指南：记忆 | 会话/项目/用户级记忆的区别与位置 | 能说清三类记忆各住哪 |
| 启动错误友好化 | 入口捕获缺 key/未知 provider，退出码 2，给 doctor/mock 建议 | 不再以 traceback 结束 |
| `/api/status` 诊断字段 | 增加 provider、embedding 模式/降级原因、data root、notes/skills 计数（非破坏性） | 前端或 doctor 能显示 RAG 是否降级 |
| 数据维护 | 备份/重置说明或脚本；明确哪些目录可删、哪些是语料资产 | 用户能安全重置运行时数据 |
| wheel 安装验收 | 静态资源、data 目录、技能/语料缺失时的行为 | `pip install` 后按文档可跑，技能缺失有说明 |

### 5.3 第三批（P2，暂不承诺）

- VS Code 扩展本地安装与任务面板指南。
- Windows 支持评估（当前不做）。
- Docker/容器化（会引入沙箱与 worktree 语义，暂不做）。
- 演示视频/更多截图。

## 6. 需要你拍板

| # | 决策 | 选项 | 默认建议 | 不决定的后果 |
|---|---|---|---|---|
| 1 | 一键启动形态 | A. shell 脚本 + console script；B. Makefile；C. Docker | **A**：`scripts/start.sh` + `facta`/`facta-server` 入口；Docker 不做 | 文档与脚本二选一反复改 |
| 2 | 无 key 时 start.sh 行为 | A. 自动 mock + 显眼警告；B. 直接报错并给两条命令 | **A**（仅 start.sh；server 本身仍诚实报错） | 新用户第一步就被 traceback 劝退 |
| 3 | 第一批是否动代码 | A. doctor + start.sh + 友好错误；B. 只写文档 | **A**：不先解决启动体验，文档会写成「绕过 traceback」 | 文档无法兑现「一键」 |
| 4 | 文档组织 | A. 平铺 `docs/getting-started.md` 等三篇；B. 新建 `docs/guide/` 目录 | **A**：三篇平铺，第二批再分目录 | 目录先膨胀，链接维护成本高 |
| 5 | `/api/status` 扩展 | A. P1 做；B. 第一批做 | **A**：第一批先用 doctor 覆盖，避免产品改动干扰验收 | 界面仍看不到 RAG 降级 |
| 6 | 对外支持范围 | A. macOS/Linux + Python 3.11/3.12；B. 同时承诺 3.13/Windows | **A**：明确写入文档 | 用户按未验证环境踩坑 |
| 7 | wheel 是否进第一批 | A. 第一批只保证源码 editable；B. 同时保证 wheel | **A**：wheel 放 P1 | 第一批范围过大 |

## 7. 本轮不做

- 不重写 README 的功能/架构段，只收敛上手路径并修漂移。
- 不新增产品功能，不改巡检已冻结的代码路径。
- 不做账号体系、远程访问、多用户、公网部署。
- 不做 Docker、Windows、云托管。
- 不承诺演示视频/完整截图集。
- 不把「计划完成」写成「问题已修复」；本文件只给排序与验收口径。

## 8. 第一批完成定义（验收口径）

1. **干净克隆 mock 路径**：临时目录 clone（无 `.env`、无运行时数据），执行 `bash scripts/start.sh --mock`，无需手动建 venv/装依赖；`curl -fsS http://127.0.0.1:8000/api/status` 返回 200，`/` 与 `/tasks` 返回 200；Ctrl-C 干净退出。
2. **缺 key 路径**：`bash scripts/start.sh --real` 在无 key 时给出明确中文提示与非零退出码，不出现 traceback；提示里包含「配 `.env`」与「先用 `--mock`」两条路。
3. **真实模型路径**：配 `DEEPSEEK_API_KEY` 后可对话；同时配 `SILICONFLOW_API_KEY` + `[rag]` 时 doctor 显示语义 RAG 正常；只配 LLM key 时 doctor 明确显示「RAG 降级为词袋」，对话仍可用。
4. **端口冲突**：8000 被占时 start.sh/doctor 能识别并提示 `--port` 或 `FACTA_SERVER_PORT`。
5. **文档可执行**：非作者按 `docs/getting-started.md` 从零完成「mock 看 UI → 真实对话 → 建笔记 → 检索 → 委派任务」，不需要口头补充；所有命令可复制执行。
6. **故障可自查**：`docs/troubleshooting.md` 覆盖第 4 节 10 个症状，每个都有现象、原因、命令、预期。
7. **不回归**：若第一批动了代码，`ruff check src/ evals/ tests/`、`mypy`、`python -m pytest` 仍全绿；巡检冻结结论不被改写。

## 附录：证据索引

| 结论 | 主要证据 |
|---|---|
| 缺 key 直接抛错 | `src/facta/core/llm.py`（`OpenAICompatibleLLM.__init__`）、`src/facta/orchestrator/assemble.py` |
| Web/CLI 默认 provider 不同 | `src/facta/server/__main__.py`、`src/facta/__main__.py` |
| 端口/本地绑定 | `src/facta/server/__main__.py` |
| 数据根与目录 | `src/facta/paths.py`、`src/facta/orchestrator/assemble.py` |
| 首次启动同步 | `src/facta/orchestrator/assemble.py::_sync_notes_and_graph` |
| RAG 降级条件 | `src/facta/orchestrator/assemble.py::_rag_missing_reason` |
| 技能严格加载 | `src/facta/skills.py::load_skills` |
| 项目登记与任务绑定 | `src/facta/projects.py`、`src/facta/server/app.py::create_task` |
| 入库语料/技能/图谱 | `git ls-files data` |
| 依赖分组 | `pyproject.toml` |
| 文档现状 | `README.md`、`.env.example`、`docs/` 目录清单 |
