# P1 Spec：Durable Subtask MVP（PR1 · 持久记录与只读执行）

> 日期：2026-11-29
> 状态：**已裁定，按外部评审推荐顺序实施**
> 依据：[Durable Subtask MVP 提案](durable-subtask-mvp-proposal.md) §3–§6、§10；[外部评审总稿](external-review-ai-core-2026-11-29.md) §R5
> 基线：main `6f38233`（R1 逐调用 trace 已合并）
> 范围：**只做提案 §10 的 PR1**。PR2（启动 reconcile 与父 Run 接管）、PR3（单任务 resume/retry）、PR4（浏览器证据与对照评测）另立 Spec，本文只给边界摘要。

## 0. 本 PR 裁定

1. 首个垂直切片只覆盖 **Task 内只读 fan-out**；普通 chat / CLI、`spawn_subagent`、`spawn_step`、worktree 路径行为不变。
2. PR1 只交付「子任务在第一次模型调用前就有稳定身份与落盘现场」。**不宣称已经能自动恢复**，不实现 reconcile、不实现 resume/retry、不碰 Task 状态机。
3. 一旦判定进入 durable 路径，落盘失败不得静默降级为内存执行；父侧必须看到 `durable_unavailable`。
4. 已完成兄弟、失败兄弟、取消兄弟的语义在 PR1 只保证「现场如实记录」，不被后续 PR 提前消费。

## 1. 现状与复用点（实施前复核）

| 位置 | 现状 | 本 PR 用法 |
|---|---|---|
| [`spawn_subagent`](../src/facta/tools/spawn.py#L260) | 子 Session 纯内存，用完即弃 | 新增可选 `origin` 参数；仅 fan-out 传入，走 durable 分支 |
| [`fan_out_subagents`](../src/facta/tools/spawn.py#L397) | 同步 barrier，线程池 + 按 ordinal 聚合 | 批次级生成 `batch_id`，为每个可运行条目构造 `SubtaskOrigin` |
| [`CheckpointWriter`](../src/facta/orchestrator/checkpoint.py#L101) | 写失败静默吞掉（旧主循环语义） | 新增 `StrictCheckpointWriter` 子类，写失败抛 `PersistenceError` |
| [`save_session` / `load_session`](../src/facta/memory/store.py#L91) | 原子写、通用路径接口 | 子 Session 存到子任务私有目录 |
| [`current_attribution`](../src/facta/core/telemetry.py#L51) | 仅 `(task_id, run_id)` | 扩为 `(task_id, run_id, session_id)`，供记录父归属 |
| [`_execute_tool_calls`](../src/facta/orchestrator/executor.py#L123) | 不向工具暴露当前 tool_call id | 执行期注入 `tool_call_scope(id)`，fan-out 读取父工具调用 id |
| [`TaskStore.list`](../src/facta/orchestrator/task.py#L326) | 只扫描根级 `*.json` | 子任务放 `tasks/subtasks/<id>/`，不会混进 Task 清单 |

不重复建设：不新增执行系统、不改 Run 准入、不改预算/取消/审批缝。

## 2. 行为契约

### 2.1 何时进入 durable 路径

`fan_out_subagents` 调用时同时满足以下三条才启用；否则完全走旧路径（零文件、零行为差异）：

1. 当前归因的 `task_id` 非空（= Task 轮，而非 chat/CLI/评测）；
2. `current_tool_call_id()` 非空（= 由主循环工具执行点注入）；
3. 至少一个可运行条目（被写工具拦截的条目不执行，不需要现场）。

进入 durable 后：

- 每次 fan-out 生成一个 `batch_id`（uuid4 hex）；
- 每个可运行条目在首次模型调用前落盘 `record.json` + 初始 `session.json` + `checkpoint-attempt-1.jsonl`；
- 被拦截条目**不建记录**，聚合行文案与顺序保持现状；
- `ordinal` 取该条目在**原始 entries 列表中的 1-based 位置**（含被拦截条目），保证聚合与恢复定位稳定。

### 2.2 数据布局

根目录 = `TASKS_DIR / "subtasks"`（生产即 `data/tasks/subtasks`；测试随 `TASKS_DIR` 隔离）。

```text
data/tasks/subtasks/<subtask_id>/
├── record.json                    # 最小状态快照（真值源之一）
├── session.json                   # 子 Agent 上下文真值源（system + user + 后续消息）
├── checkpoint-attempt-1.jsonl     # 本 attempt 的工具 intent/result 账本
└── events.jsonl                   # 审计/下钻用事件流（不含工具结果全文）
```

约束：

- `subtask_id` / `batch_id` 均由服务端 `uuid.uuid4().hex` 生成；`SubtaskStore` 入口做 `^[0-9a-f]{32}$` 白名单校验，拒绝路径穿越。
- 子 Session **不得**出现在普通会话清单 / 全局搜索 / 共享记忆；它不在 `data/memory/sessions` 下，这是结构事实，不靠额外过滤。
- `events.jsonl` 只记 `{type, ts, id?, name?, task?}`，不复制工具结果全文（全文在 ledger 与 session）。

### 2.3 `SubtaskRecord`（PR1 全字段）

```json
{
  "schema_version": 1,
  "subtask_id": "…32hex…",
  "batch_id": "…32hex…",
  "parent_task_id": "…",
  "parent_session_id": "…",
  "origin_run_id": "…",
  "parent_tool_call_id": "…",
  "ordinal": 1,
  "task_text": "…",
  "tools": ["search_code", "read_file"],
  "max_rounds": 3,
  "read_only": true,
  "status": "queued|running|completed|failed|cancelled",
  "attempt": 1,
  "active_run_id": "…",
  "recovery_operation_id": null,
  "result_summary": "",
  "error": null,
  "artifact_refs": [],
  "evidence_refs": [],
  "rounds_used": 0,
  "created_at": 0.0,
  "updated_at": 0.0,
  "started_at": 0.0,
  "finished_at": 0.0
}
```

语义：

- `tools` 存**生效后的**工具名清单（已过 `_FORBIDDEN`、`_WRITE_TOOLS`、`read_only` 过滤，排序后），恢复时据此重建子 Agent；
- `max_rounds` 存 clamp 后的生效值（`1..MAX_ROUNDS`）；
- `result_summary` 只放 `_brief` 截断后的结论，不复制工具输出；
- `error` 形如 `{"kind": "persistence|model|cancel|exception", "message": "…"}`；
- `active_run_id` 表示当前执行归属：running 时 = 本次父 Run；终态时清空；
- 时间戳用 epoch 秒（与 `Task` 一致），`updated_at` 每次落盘刷新；
- `rounds_used` = 当前子 Session 中 assistant 消息条数（确定性计数，终态落盘时刷新）。

### 2.4 状态机（PR1 范围）

```text
queued ──CAS──> running ──> completed
                    │
                    ├────> failed（模型失败 / 持久化失败 / 异常）
                    └────> cancelled（取消缝）
```

- PR1 不产生 `interrupted`；该状态由 PR2 启动 reconcile 写入。
- `attempt` 恒为 1；PR3 才允许 `failed → 新 attempt`。
- 迁移必须走 `SubtaskStore.transition(subtask_id, expect_status=..., expect_attempt=..., mutate=...)` 的 per-ID 临界区，禁止裸改后再 `save`。
- 同一 `subtask_id` 的目录只由单线程写（PR1 的 fan-out 线程），但仍需锁 + 原子写（`tmp + os.replace`），为 PR2/PR3 的并发接管打底。

### 2.5 正常执行时序（durable 分支）

1. `spawn_subagent` 计算生效工具集（`available` → 过禁止单/只读/显式清单），clamp 轮数。
2. 构造子 Agent 与子 Session；向子 Session append `system` 任务书 + `user` 任务输入（`task.strip()`）。
3. `SubtaskStore.create(record=queued, session)`：先写 `session.json`，再原子写 `record.json`。任一失败 → 清理本子任务目录并抛 `PersistenceError`。
4. `transition(queued → running, attempt=1, active_run_id=当前父 Run)`；失败同上。
5. `StrictCheckpointWriter.begin(run_id)` 创建 `checkpoint-attempt-1.jsonl` 并写 run 行；失败 → 记录 `failed(error.kind=persistence)` 后抛 `PersistenceError`。
6. `run_turn(sub_session, user_text=None, ...)`：用户输入已在第 2 步进底片，**不能再传 text**（否则重复提问，也破坏「恢复不重复任务书」验收）。
7. 每个子事件先过严格 writer，再写 `events.jsonl`，最后以 `sub.*` 转发父流（顺序见 §2.7）。
8. 终态：保存子 Session → `transition(running → 终态)`，写 `result_summary` / `error` / `rounds_used` / `finished_at`，清空 `active_run_id`。
9. 返回 `(RunResult, conclusion)`，聚合格式与现状逐字节一致。

### 2.6 严格持久化（durable 承诺）

`StrictCheckpointWriter` 复用 `CheckpointWriter` 的记录格式，但：

- `begin()` 写 run 行失败 → 抛 `PersistenceError`；
- `_append()` 追加失败 → 抛 `PersistenceError`；
- `save` 回调（`save_session`）失败 → 原样向上抛（调用方归类为 `PersistenceError`）。

失败处理：

| 时机 | 行为 |
|---|---|
| 初始化（步骤 3/4/5）失败 | **零模型调用**；清理半成品目录；返回 `FAILED` + 结论文本 `错误：durable_unavailable：…` |
| 执行中写盘失败 | 立即中止本轮（异常穿透 `run_turn`）；尽量落 `failed(error.kind=persistence)` 与最终 Session；返回同款 `durable_unavailable` |
| 终态写盘失败 | 返回 `FAILED` + `durable_unavailable`（即使 `run_turn` 本身 COMPLETED，durable 承诺已破） |

MVP 不允许「durable 名义下静默改成内存执行」。旧 `CheckpointWriter` 的宽容语义保持不动，只服务旧主循环。

### 2.7 原始事件分流（顺序不可交换）

```text
run_turn 子事件
  ├─① StrictCheckpointWriter.on_event(raw type, data)   # 先落真值源，失败即中止
  ├─② SubtaskStore.append_event(...)                    # 审计，best-effort
  └─③ _sub_emitter → 父 Run 的 sub.* 事件流             # 人类可见，最后外发
```

- 只转发 `sub.*` 而不喂子 writer：恢复看不到工具事实；
- 只写账本不转发：破坏现有可观测性；
- 顺序反了：会外发一个尚未落盘的事实。

### 2.8 隐私与安全

1. 子 Session 与 ledger 只放子任务私有目录，不进 `SessionStore` 清单。
2. 只读不等于零风险：工具授权、工作区围栏、审计、确认缝全部沿用。
3. 记录与事件不复制完整 Prompt、工具参数原文或敏感结果。
4. fan-out 只读约束不变：`_WRITE_TOOLS` 仍硬拦，拦截条目零执行。

### 2.9 兼容与不变量

- 非 durable 路径：`spawn_subagent` / `spawn_step` / chat / CLI / 评测的返回形状与事件流不变。
- fan-out 聚合：标题行、条目编号、`拦截/完成/取消/失败` 文案、`_brief` 截断全部不变。
- 确认/事件/取消三条缝继续透传。
- 归因与预算闸继续在 `_one` 线程边界转录。
- 预算、轮数、`MAX_FANOUT=8` 上限不变。

## 3. 实现落点

### 3.1 `src/facta/core/telemetry.py`

```python
def attribution(task_id: str = "", run_id: str = "", session_id: str = "") -> Iterator[None]
def current_attribution() -> tuple[str, str, str]

@contextmanager
def tool_call_scope(call_id: str) -> Iterator[None]
def current_tool_call_id() -> str
```

- 内部 `_ATTRIB` 改为三元组；`current_attribution()` 的两处旧解包（`UsageLedger` 扣费与 `CallLedger.record`）同步改成三元组解包。
- `attribution(*attr)` 的既有调用方（executor / spawn）无需改签名。
- `_run_scope` 传入 `run.session_id`。

### 3.2 `src/facta/orchestrator/executor.py`

- 串行/并行两条工具执行路径都用 `tool_call_scope(tc["id"])` 包裹 `agent.execute(...)`。
- 并行批在 `_one(tc)` 内包裹，保证各子任务拿到自己的父工具调用 id。

### 3.3 新模块 `src/facta/orchestrator/subtask.py`

- `PersistenceError(RuntimeError)`；
- `STATUS_*` 常量（与记录字段一致）；
- `@dataclass SubtaskRecord`（字段同 §2.3）；
- `SubtaskStore`：`__init__(root: Path | None = None)`（缺省 `TASKS_DIR / "subtasks"`）、`dir()`、`session_path()`、`ledger_path(subtask_id, attempt)`、`events_path()`、`create(record, session)`、`load()`、`save()`、`transition(..., expect_status, expect_attempt, mutate)`、`append_event()`；
- 写入一律 `tmp + os.replace`；per-store `threading.Lock`；ID 白名单校验。

### 3.4 `src/facta/orchestrator/checkpoint.py`

- 新增 `StrictCheckpointWriter(CheckpointWriter)`，只覆写 `begin` / `_append`（失败抛 `PersistenceError`）。
- 现有 `CheckpointWriter` 与 `heal` 不动。

### 3.5 `src/facta/tools/spawn.py`

```python
@dataclass(frozen=True)
class SubtaskOrigin:
    batch_id: str
    ordinal: int
    parent_tool_call_id: str
    store: SubtaskStore
```

- `spawn_subagent(..., read_only: bool = False, origin: SubtaskOrigin | None = None)`：`origin=None` 走现有代码；非 None 调用新函数 `_run_durable_subtask(...)`（把 durable 分支拆出，控制 `spawn_subagent` 分支预算）。
- `fan_out_subagents`：
  - 进入时取 `attr = current_attribution()`、`parent_tool = current_tool_call_id()`；
  - `durable = bool(attr[0] and parent_tool)`；`batch_id`、`store` 只在 durable 时创建；
  - `_one` 增加 `ordinal` 与 `origin` 参数；被拦截条目不提交、不建记录；
  - 聚合循环不变。
- `_sub_emitter` 不动；durable 分支自行组合事件桥（§2.7）。

### 3.6 `tests/conftest.py`

- 增加 `monkeypatch.setattr("facta.orchestrator.subtask.TASKS_DIR", tmp_path / "tasks")`，与现有 `TaskStore` 隔离同源。

## 4. 测试矩阵（PR1 必须全绿）

新建 `tests/test_durable_subtask.py`，使用既有 fake LLM 惯例，不碰真实模型。

| 编号 | 场景 | 断言 |
|---|---|---|
| T1 | Task 归因 + tool_call 作用域下 fan-out 3 件 | 每个可运行条目一目录；`record.json/session.json/checkpoint-attempt-1.jsonl/events.jsonl` 齐全；`batch_id` 相同；`ordinal` 为原始 1-based；终态 `completed`；`attempt=1`；`active_run_id=""` |
| T2 | 无 task 归因（chat/CLI） | `subtasks` 目录不存在；行为与旧版一致 |
| T3 | 有 task 归因但无 `tool_call_scope` | 同 T2（旧路径） |
| T4 | 拦截写工具条目 + 可运行条目 | 拦截条目无目录、聚合行仍为「拦截｜…」；可运行条目 `ordinal` 保留原始位置 |
| T5 | 事件顺序与内容 | 子 ledger 有 `intent` 后 `result`；父流收到 `sub.tool.started`/`sub.tool.result`；`events.jsonl` 不含结果全文 |
| T6 | 初始 Session 先于模型调用 | fake LLM 首调用前 `session.json` 已含 system+user；`run_turn` 以 `user_text=None` 续跑，不重复 user |
| T7 | 初始化落盘失败 | fake LLM 调用数为 0；结论含 `durable_unavailable`；目录被清理或不存在 running 记录 |
| T8 | 执行中严格写盘失败 | 返回 `FAILED`；记录 `failed(error.kind=persistence)`；结论含 `durable_unavailable` |
| T9 | 终态写盘失败 | 即使子任务本身完成，返回值仍 `FAILED` + `durable_unavailable` |
| T10 | 隐私 | 子 Session 不出现在 `SessionStore.list_metas()`；只在 `tasks/subtasks/<id>/` |
| T11 | 记录字段正确性 | `tools` = 生效只读清单（排序）；`max_rounds` clamp；`read_only=True`；`parent_task_id/session_id/origin_run_id/parent_tool_call_id` 与上下文一致 |
| T12 | 路径白名单 | `SubtaskStore.dir("../../etc")` 抛 `ValueError`；`checkpoint-attempt-2.jsonl` 预置内容不被 attempt-1 触碰 |
| T13 | 归因向后兼容 | `attribution("t","r")` 仍可用；`current_attribution()` 返回三元组；预算扣费不退化 |
| T14 | 旧路径回归 | 现有 `test_spawn.py` / `test_parallel_spawn.py` / `test_spawn_step.py` 全绿，且不产生 `tasks/subtasks` |

## 5. 实施顺序与验收

1. telemetry（三元组 + tool_call 作用域）→ executor 注入；
2. `subtask.py` 记录/存储；
3. `StrictCheckpointWriter`；
4. spawn durable 分支 + fan-out 批次；
5. conftest 隔离 + 新增测试；
6. 三门：

```bash
.venv/bin/python -m ruff check src/ evals/ tests
.venv/bin/python -m mypy src/
NO_PROXY='*' no_proxy='*' .venv/bin/python -m pytest -q
```

7. 提交（中文）→ 推送 → 中文 PR（标题 `feat: Durable Subtask PR1 持久记录与只读执行`）→ CI 绿后 squash 合并。

## 6. 明确不做（留给 PR2–PR4）

- 启动 reconcile、父 Run 接管、heal 子 Session、聚合回填；
- `resume_subtask` / `retry_subtask`、`recovery_request`、operation 幂等；
- `interrupted` 状态与 attempt 递增；
- 前端展示、kill -9 演练、对照评测；
- 写入子任务、worktree 恢复、嵌套委派、DAG。

## 7. 分歧与推荐裁定

| 分歧 | 推荐 | 理由 |
|---|---|---|
| 父 session_id 怎么拿 | 扩 `attribution` 为三元组 | 避免改 `build_agent`/`session_registry` 签名（会击穿大量测试 fake）|
| 父 tool_call id 怎么拿 | executor 注入 `tool_call_scope` | 不扩 `registry.execute` 参数面，不破坏工具签名 |
| 被拦截条目是否建记录 | 不建 | 没有执行单元，建了反而制造「可恢复」的假象 |
| `events.jsonl` 是否存结果全文 | 不存 | 真值源已在 ledger/session，避免敏感内容二次复制 |
| durable 是否要求 `ctx` | 不要求 | 记录只需归因 + tool_call id + 自有目录，减少装配依赖 |
| 终态 `active_run_id` | 清空 | 「当前执行归属」在终态不存在；历史归因由 `origin_run_id` 保留 |

## 8. 后续 PR 边界摘要（不在本 PR 实施）

- **PR2**：`create_app` 启动时 reconcile `queued/running → interrupted`；父 Run heal 前接 Recovery Adapter，按 `parent_tool_call_id` 找 batch，completed 兄弟读结果、interrupted 子任务原 attempt 续跑、failed 不自动重试；聚合回填原父 tool_call。
- **PR3**：结构化 `recovery_request` + per-ID CAS + operation 幂等；`failed` 新 attempt、`interrupted` 原 attempt；UI 只展示真实状态。
- **PR4**：子任务状态/attempt/所属 Run/错误/恢复操作展示；kill、重复点击、兄弟不重跑、取消、持久化故障演练与对照评测。