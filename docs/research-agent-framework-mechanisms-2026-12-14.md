# 通用 Agent 框架机制调研：LangChain / LangGraph × Facta 自研对照

> 日期：2026-12-14 · 数据截至 2026-12-14 公开信息 · 来源分级：P0 官方文档为主，社区来源单独标注
> 关联：[工作区绑定](p0-spec-workspace-binding.md) · [统一委派](spec-unified-delegation.md) · ADR 114/117/124/125
> 用途：机制对照与自研取舍分析。非竞品分析；框架以 LangChain v1 / LangGraph 为主线（现为一体一栈）。

## 1. 摘要

通用框架提供的是**状态机执行引擎上的现成原语**：agent loop、工具节点、checkpointer、
interrupt、subgraph/Send、多路流式、Store 记忆。Facta 自研的是**产品化的后台执行内核**：
Task 队列 + 工作区隔离 + 权限审批 + 业务持久化。根本差异是抽象层级——
LangGraph 把 agent 当「图上的状态转移」，Facta 把 agent 当「有工位、有审批、有账单的执行体」。

两处机制哲学差异值得记住：

1. **恢复语义**：LangGraph 靠确定性重放（determinism & consistent replay）从 checkpoint 恢复
   [cite:2]；Facta 靠轮级安全点续跑（不重放工具副作用）[E7]。工具副作用不幂等时，后者更安全。
2. **中断语义**：LangGraph 的 `interrupt()` 是任意节点可停的通用原语 [cite:2][cite:12]；
   Facta 的中断只发生在工具确认点（写操作审批），是权限域的业务流程 [E5]。

## 2. 范围与方法

- 对照对象：LangChain v1 `create_agent` + LangGraph 核心机制（二者一体：`create_agent`
  以 LangGraph 为运行时 [cite:5]），对照 Facta `src/facta/` 自研实现。
- 维度：agent loop / 工具调用与并行 / 状态持久化 / 断点恢复 / human-in-the-loop /
  子 agent / 流式 / 记忆，共 8 项，同尺度（✅ 完整 / ⚠️ 部分 / ❌ 无）。
- 时效标注：框架侧均为 2026-12-14 前后官方文档口径；LangChain/LangGraph 为快迭代项目，
  超过 6 个月需复核。

## 3. 机制对照矩阵（核心）

| 维度 | LangChain / LangGraph 现成机制 | Facta 自研对应 | 尺度对照 |
| --- | --- | --- | --- |
| Agent loop | `create_agent` 标准循环：model node → tool node → 循环至最终回答；middleware 钩子（before_model 等）可改状态或跳节点 [cite:3][cite:4] | `run_turn` 一轮决策-执行循环，I/O 经 on_text/on_event 注入 [E1]；对话=Run、委派=Task 队列后台执行 | ✅/✅ |
| 工具调用与并行 | 工具=函数+schema，ToolNode 统一执行；一轮 tool_calls 驱动执行 [cite:5] | registry 定义工具四要素与权限标记（needs_confirmation / is_readonly / 幂等 / 沙箱）[E5]；executor 把一轮 tool calls 切并行/串行批，仅 spawn 类与只读可并行（ThreadPoolExecutor）[E2] | ✅/✅ |
| 状态持久化 | checkpointer 按 thread_id 每 super-step 存 checkpoint；async/sync 两档持久化模式；InMemory/SQLite/Postgres 后端 [cite:1][cite:2] | TaskStore（data/tasks/\<id\>.json）业务真值源，落盘绑状态迁移与 Run 边界 [E6]；schema_version 版本化（ADR 125）；ApprovalStore 原子写回+版本校验 [E8] | ✅/✅ |
| 断点恢复 | durable execution：每步存进度，中断后从最后记录状态恢复；要求节点确定性与一致重放 [cite:2]；Temporal 插件可让暂停等数天不占算力 [cite:12] | resume.py：重启后扫孤儿 Run、轮级安全点续跑（只规划，执行归 app 层）[E7]；审批等待持久计时（ADR 124） | ✅/✅ |
| Human-in-the-loop | `interrupt()` 节点内持久暂停、状态浮出供人审，`Command(resume=…)` 把人的输入折回状态 [cite:2][cite:12]；任意节点可停 | 工具确认点审批：needs_confirmation 工具挂起 → /api/approvals/{id}/decision 裁决 → 恢复执行 [E5][E8]；Web 审批面板、唯一审批 ID | ⚠️/✅（见 §4.5） |
| 子 agent / 多 agent | 三种形态：subgraph（agent 作图节点）、handoff 工具（Command.PARENT 跳转、supervisor 传消息历史）、Send API 并行 fan-out [cite:6][cite:7][cite:8] | spawn_subagent（独立 worktree 沙箱）、fan_out_subagents（MAX_FANOUT=8 并行聚合）、_FORBIDDEN 禁单、结果回收主 agent；并行安全性由 executor 白名单裁决 [E2][E3] | ✅/✅ |
| 流式输出 | stream_mode 五种：values / updates / messages / custom / checkpoints [cite:9] | SSE 单一业务事件流（/api/runs/{id}/events、/api/tasks/events）：文本增量、工具事件、审批请求 | ✅/⚠️（产品够用） |
| 记忆 | 短期=state+checkpointer（thread 内）；长期=Store 跨线程 KV（偏好/知识/事实）[cite:10][cite:11]；LangMem 记忆管理库 | learned 三桶 + 项目记忆隔离 + 语义检索（RAG/embeddings）+ 知识图谱 sync_graph，带记忆面板 UI | ✅/✅ |

## 4. 逐机制展开

### 4.1 Agent loop
框架把核心循环收敛成一句可复述的机器：发模型 → 工具调用则执行并回填 → 循环，直到最终回答
[cite:5]；一切扩展（记忆、HITL、路由）都以 middleware 钩子挂进这个循环 [cite:4]。
Facta 的对应物 `run_turn` [E1] 语义相同，但外套不同：它跑在 Run/Task 双轨上（即时对话 vs
后台队列），并由服务层管审批、预算与观测。**教学点：所谓 agent loop 本质是同一个 while，
差别全在挂进循环的东西。**

### 4.2 工具调用与并行
框架侧工具是「函数+schema」，执行节点照单全收。Facta 在工具元数据层多走了两步：
每个工具带权限/确认/只读/幂等/沙箱标记 [E5]，一轮 tool calls 先过 `_split_tool_batches`
切成并行/串行批——只有「可证明安全」的 spawn 类与只读工具才并行，其余串行 [E2]。
**差异本质：框架把并行当默认（模型要什么给什么），Facta 把并行当例外（白名单裁决）。**

### 4.3 状态持久化
LangGraph 的 checkpointer 存的是**图执行状态快照流**（按 thread_id，支持 get_state 取回
[cite:9]）；Facta 的 TaskStore/ApprovalStore 存的是**业务真值**（任务状态、审批裁决），
带 schema_version 与原子写回 [E6][E8]。前者服务于「恢复图执行」，后者服务于「产品状态可信」。
框架的 checkpoint 机制不区分副作用幂等性，Facta 在工具层已有幂等标记配合 [E5]。

### 4.4 断点恢复
LangGraph 恢复=从 checkpoint **确定性重放**（文档明文要求 determinism & consistent replay）
[cite:2]；Facta 恢复=重启后扫孤儿 Run、在**轮级安全点**重新排队 [E7]，不重放中间工具副作用。
工具调用（写文件、跑命令）天然不幂等时，重放模型反而危险——这是 Facta 刻意选安全点的
理由，也是两者最大的机制哲学分叉。

### 4.5 Human-in-the-loop
`interrupt()` 是通用图原语：任意节点持久暂停、浮出状态、`Command(resume=…)` 把人的输入
折回状态继续，暂停期间不占进程（Temporal 插件甚至可等数天）[cite:2][cite:12]。
Facta 的审批是**工具权限域的业务流程**：确认点由 registry 标记决定，裁决走唯一审批 ID
的持久化接口 [E5][E8]。Facta 缺「任意点浮出状态供人审」的通用原语（当前只有确认点），
这是可借鉴项（§5）。

### 4.6 子 agent / 多 agent
框架的多 agent 是**图里的拓扑**：subgraph 嵌套、handoff 工具跳转（Command.PARENT）、
Send 并行扇出 [cite:6][cite:7]；agent 间消息传递需应用者显式裁剪（context engineering 是
公认痛点）[cite:6]。Facta 的子 agent 是**带工位的执行体**：独立 worktree 沙箱、工具禁单
（_FORBIDDEN）、结果回收主 agent [E3]。框架强在拓扑灵活，Facta 强在产物落盘与权限内建。

### 4.7 流式输出
框架给五种 stream_mode（值流/更新流/消息 token 流/自定义流/checkpoint 流）[cite:9]；
Facta 只有单一 SSE 业务事件流。产品场景（任务面板/对话）只需后者，五路流是库的通用性代价。

### 4.8 记忆
框架的记忆是原语：短期记在 state/checkpointer，长期记在跨线程 KV Store [cite:10][cite:11]，
存什么是应用的事。Facta 的记忆是产品件：learned 三桶、按项目隔离、语义检索、知识图谱
（sync_graph），且有 UI 面板。**对照结论：这一层 Facta 反而比框架「厚」，无补齐压力。**

## 5. 可借鉴清单（三档）

| 档 | 项 | 说明 |
| --- | --- | --- |
| 记为已知限制 | 子 agent 间消息/上下文裁剪没有显式策略 | 框架侧 context engineering 是公认痛点 [cite:6]，Facta 的结果回收同样受益于裁剪策略；当前规模不构成 bug，不提前造复杂度 |
| 候选原语（暂不实现） | 任意点 `interrupt` 式「状态浮出供人审」 | 当前审批只覆盖工具确认点；任务纠偏若将来要「跑到一半看状态再改」，可参考 interrupt/Command(resume) 语义 |
| 保持差异 | 确定性重放 vs 轮级安全点；五路 stream_mode；time-travel 状态回改 | 工具副作用不幂等 → 保持安全点；流式单路产品够用；状态回改与产品定位不符 |

按迭代原则：以上均非确认 bug，不进当前待办；出现对应真实需求时再立项。

## 6. 来源

- [cite:1] [Checkpointers — Docs by LangChain](https://docs.langchain.com/oss/python/langgraph/checkpointers)（P0）
- [cite:2] [Durable execution — Docs by LangChain](https://docs.langchain.com/oss/python/langgraph/durable-execution)（P0）
- [cite:3] [What's new in LangChain v1 — Docs by LangChain](https://docs.langchain.com/oss/python/releases/langchain-v1)（P0）
- [cite:4] [Agent Middleware — LangChain Blog](https://www.langchain.com/blog/agent-middleware)（P0）
- [cite:5] [LangChain and LangGraph Reach v1.0 — LangChain Blog](https://www.langchain.com/blog/langchain-langgraph-1dot0)（P0）
- [cite:6] [Handoffs — Docs by LangChain](https://docs.langchain.com/oss/python/langchain/multi-agent/handoffs)（P0）
- [cite:7] [Multi-agent systems overview — Docs by LangChain](https://docs.langchain.com/oss/python/multi-agent)（P0）
- [cite:8] [langgraph-supervisor — PyPI](https://pypi.org/project/langgraph-supervisor/0.0.27/)（P0）
- [cite:9] [Streaming — Docs by LangChain](https://docs.langchain.com/oss/python/langgraph/streaming)（P0）
- [cite:10] [Stores — Docs by LangChain](https://docs.langchain.com/oss/python/langgraph/stores)（P0）
- [cite:11] [Memory — Docs by LangChain](https://docs.langchain.com/oss/python/langgraph/add-memory)（P0）
- [cite:12] [Temporal LangGraph Plugin: Durable Execution — Temporal Blog](https://temporal.io/blog/temporal-langgraph-plugin-durable-execution)（P1）
- [cite:13] [Graph-Based Agentic AI with LangGraph — arXiv](https://arxiv.org/pdf/2607.19297)（P1，HITL 生产实践）
- [cite:14] [Introducing the LangGraph Functional API — LangChain Blog](https://www.langchain.com/blog/introducing-the-langgraph-functional-api)（P0）
- [cite:15] [LangGraph Multi-Agent Supervisor Pattern — Community](https://abstractalgorithms.hashnode.dev/langgraph-multi-agent-supervisor-pattern)（P2，仅作拓扑分类参考）

Facta 侧证据（内部）：

- [E1] src/facta/orchestrator/loop.py:1-10（run_turn 主循环）
- [E2] src/facta/orchestrator/executor.py:27-130（并行/串行批切分与 ThreadPoolExecutor）
- [E3] src/facta/tools/spawn.py:77-277（spawn_subagent / fan_out_subagents / 禁单）
- [E5] src/facta/tools/registry.py:91-140（工具元数据与确认/只读标记）
- [E6] src/facta/orchestrator/task.py:17-20（TaskStore 持久真值源）
- [E7] src/facta/orchestrator/resume.py:3-20（孤儿 Run 扫描与续跑规划）
- [E8] src/facta/server/run_store.py:771-825（ApprovalStore 持久化审批仓）

（E4 为任务队列/工作区绑定，见 [p0-spec-workspace-binding.md](p0-spec-workspace-binding.md) 与 Task 状态机。）
