# P1 Spec：Durable Subtask PR2——启动 Reconcile 与父 Run 接管

> 日期：2026-11-29
> 状态：**已裁定，按 [Durable Subtask MVP 提案](durable-subtask-mvp-proposal.md) §10 PR2 实施**
> 依据：提案 §4.3（账本代数）、§6（重启后的现场接管）、§9（验收矩阵对应行）；基线 [PR1 Spec](p1-spec-durable-subtask.md)
> 基线：main `37ddb9c`（R5 PR1 与 R2+R3 已合并）
> 范围：**只做 PR2**。PR3（单任务 resume/retry、operation 幂等、failed 新 attempt）与 PR4（UI 与对照评测）另立。

## 0. 本 PR 裁定

1. 交付「进程被杀后，父 Task 的新 Run 能接管未完结 barrier」：completed 兄弟只读、interrupted 兄弟原 attempt 续跑、failed/cancelled 兄弟按原结果聚合。
2. **Batch 不建第二真值源**：fan-out 的条目清单与拦截判定从父 Session 里那条 tool_call 的 `arguments` 用 `_fanout_entries` 原样重建（同一归一化函数、同一 `_WRITE_TOOLS` 判定），record 里的 `parent_tool_call_id + ordinal` 负责对位。
3. 对不上就停：tool_call ↔ batch ↔ record ↔ 子现场任一缺件，**不猜 batch、不重跑**，走现有 `stuck` 语义把父 Task 置 `waiting-steer` 人工处理。
4. 恢复不是整批重放：completed 兄弟零新增模型/工具调用；failed 不自动 retry（那是 PR3）。
5. 旧 Run 保持 `interrupted`（RunStore 现状语义零改动）；恢复执行与计费归属新父 Run。

## 1. 现状与缺口

| 位置 | 现状 | 本 PR |
|---|---|---|
| [`SubtaskRecord`](../src/facta/orchestrator/subtask.py) | PR1 已落盘现场，`STATUS_INTERRUPTED` 常量预留 | 增 `reconcile_subtasks` 与按 `parent_tool_call_id` 检索 |
| [`CheckpointWriter.begin`](../src/facta/orchestrator/checkpoint.py#L116) | 每轮截断账本 | 增 `resume(run_id)`：append-only 追加新 Run 段，不截断 |
| [`_run_worker`](../src/facta/server/app.py#L766) | load session → heal → begin → run_turn | heal 之前插入 Durable Fanout Recovery Adapter |
| 启动装配（`create_app`） | `requeue_on_boot` 之前无子任务动作 | 之前加 reconcile（幂等、无线程） |
| [`fan_out_subagents`](../src/facta/tools/spawn.py) | 聚合格式内联在函数体 | 抽出 `format_fanout_aggregate` 供恢复复用（单真值源） |

## 2. 启动 Reconcile（提案 §6.1）

`reconcile_subtasks(store: SubtaskStore) -> int`，在 `create_app` 的 `requeue_on_boot` **之前**调用：

- 扫 `tasks/subtasks/*/record.json`：`queued/running` → `interrupted`，清 `active_run_id`，保留 attempt / session / ledger / events；
- `completed/failed/cancelled/interrupted` 不动（重启不洗白终态，interrupted 不重复处理）；
- 幂等：重复启动零新状态、零执行事件、不增 attempt；
- 启动阶段**不**起子任务线程——恢复只由父 Task 的新 Run 驱动（§3）。

## 3. 父 Run 接管：Durable Fanout Recovery Adapter（提案 §6.2）

接入点：`_run_worker` 中 session 载入与 agent 构建之后、通用 `heal` 之前。此时归因与预算闸已在 `_run_scope` 内，确认/取消缝可用。

### 3.1 定位未完结 barrier

1. 扫父 Session 消息，找 `name == "fan_out_subagents"` 且**没有**对应 `tool` 回答消息的 tool_call（按 `tool_call_id` 配对），按出现顺序逐个处理；
2. 按 `parent_tool_call_id` 找 durable 记录（`SubtaskStore` 检索，记录携带 `batch_id`）；
3. **无任何 durable 记录** = 非 durable fan-out（chat/CLI 或旧路径）→ 本次不干预，交回普通 `heal`（行为不变，兼容铁律）；
4. 有 durable 记录 → 进入接管；任何对不上（§3.4）→ 停止并等人。

### 3.2 逐子任务执行

以 tool_call 的 `arguments` 经 `_fanout_entries` 重建条目（含 1-based 原始 ordinal 与 blocked 判定），与记录按 `ordinal` 对位：

| 记录状态 | 动作 |
|---|---|
| `completed` | 只读 `result_summary`，零模型/工具调用 |
| `failed` / `cancelled` | 只读 `error.message` 作结论行，**不** retry、**不** 建新 attempt |
| `interrupted` | 原 attempt 续跑（§3.3） |
| `queued`（reconcile 后不应存在） | 按 mismatch 处理（§3.4） |
| 记录缺失（runnable 条目无 record） | mismatch（§3.4） |

blocked 条目（写工具拦截）：聚合行照抄 `已拦截：fan-out 不允许写工具…` 固定回执，无记录是正常态（PR1 裁定），**不是** mismatch。

### 3.3 interrupted 子任务原 attempt 续跑

1. CAS `interrupted → running`（`expect_attempt` 不变，`active_run_id` = 当前新父 Run）；CAS 失败 = 已被别人处理 → 跳过；
2. `load_session` 子现场 → `heal(sub_session, read_ledger(sub_ledger), sub_registry)`（三档语义复用，只读工具可重做的提示照旧）；
3. `StrictCheckpointWriter.resume(新 Run)`：在**原 attempt 账本**末尾 append `{"type":"run","run_id":新}`——不截断、不换文件（§4）；
4. `run_turn(sub_session, user_text=None, purpose="subagent")`——不追加用户任务书；子事件先落子账本再以 `sub.*` 转发**新**父 Run 事件流（PR1 顺序纪律不变）；
5. 终态落盘：`running → completed/failed/cancelled`，写 `result_summary/error/rounds_used/finished_at`，清 `active_run_id`。

**轮数预算不归零**：本轮 `max_rounds = max(1, record.max_rounds - rounds_used)`，其中 `rounds_used` 从子 Session 现状确定性计数（assistant 消息数——底片即游标）；多次重启共享同一 attempt 总预算。

**恢复中再次被杀**：记录此时是 `running` → 下次启动 reconcile 落回 `interrupted`，attempt 不变、账本 append-only 保留全部旧 run/intent/result 行，再次恢复继续同一 attempt（提案 §9「恢复过程中再次 kill -9」行）。

### 3.4 对不上（mismatch）→ 等人

以下任一：arguments 解析失败 / 条目与记录 ordinal 对不上 / runnable 条目缺记录 / 记录 `queued` 异常。处理：

- **不猜 batch、不执行任何子任务**；
- 父 Task 落 `blocked_reason="durable fan-out 现场对不上：<detail>"`；
- 父 Run 发 `stuck` 事件（现有语义：`_task_verdict` 走 stuck → `TASK_WAITING_STEER`，人工 resume 可续）；
- 本轮不进入普通 run_turn（半截 barrier 不喂给模型）。

### 3.5 聚合回填（原历史不篡改）

全部条目终态后：

1. 用 `format_fanout_aggregate`（自 `fan_out_subagents` 抽出的同一格式）重建聚合文本：`〔fan-out 聚合：N 件，X 完成、Y 未完成〕` + 按 ordinal 的 `[{i}/{N}] {完成/取消/失败/拦截}｜{task[:60]}` 行；结论文本：completed 取 `result_summary`（已过 `_brief`），failed/cancelled 取存档结论，拦截行固定回执；
2. 把聚合文本作为 `Message(role="tool", tool_call_id=原调用 id)` **追加**到父 Session（回答那条悬挂 tool_call），保存父 Session；
3. 已回答的 tool_call **不**重复回填（幂等）；已返回过的聚合结果不重写（原历史不可篡改）；
4. 回填完成后才进入普通 `heal → begin → run_turn`——主 Agent 看到完整工具轮，从现场继续。

### 3.6 归属与账单

- 恢复中的模型/工具调用逐笔归当前新父 Run（`_run_scope` 的 attribution 已注入；子线程如需转录沿用 PR1 双注入）；
- 旧 Run 保持 `interrupted`（RunStore 从盘重建的现状语义，零改动）；
- 恢复用量照常进 Run 分账与 Task `billing_add`，不回写旧 Run。

## 4. 账本代数（提案 §4.3 落地）

- `CheckpointWriter.resume(run_id)`：append `{"type":"run","run_id":…}` 行，**不**截断；`StrictCheckpointWriter` 覆写为失败抛 `PersistenceError`；
- 新子任务 / PR3 的新 attempt 仍走 `begin()`（新文件 `checkpoint-attempt-<n>.jsonl`）；
- interrupted 续跑保持 attempt 文件：heal 后 resume 追加新 Run 段，旧 run/intent/result 行一律保留；
- `read_ledger` 已天然合并多 Run 段（intent/result 按 id 配对），零改动。

## 5. 实现落点

| 文件 | 改动 |
|---|---|
| `orchestrator/checkpoint.py` | `CheckpointWriter.resume` + `StrictCheckpointWriter.resume`（失败抛） |
| `orchestrator/subtask.py` | `reconcile_subtasks(store)`；`SubtaskStore.records_for(parent_tool_call_id)`；`transition` 支持 `interrupted` 源态（通用 CAS 本就支持，补注释/常量导出） |
| `tools/spawn.py` | 抽 `format_fanout_aggregate(entries, outcomes)`（`fan_out_subagents` 与恢复共用）；新增 `recover_fanout_barrier(...)`（§3 全流程） |
| `server/app.py` | `create_app`：`reconcile_subtasks` 接在 `requeue_on_boot` 前；`_run_worker`：heal 前调 adapter（mismatch 走 stuck 收口） |
| `tests/test_durable_recovery.py`（新） | §6 矩阵 |

## 6. 测试矩阵（必须全绿，故障点可控、不用真实模型）

| # | 场景 | 断言 |
|---|---|---|
| T1 | 启动 reconcile | queued/running→interrupted、`active_run_id` 清空、attempt/session/ledger 保留；终态不动；二次 reconcile 零变化 |
| T2 | 无 pending barrier | adapter 零动作、零模型调用、session 不变 |
| T3 | 首模型调用前被杀（现场在、无工具轮） | 恢复后子 Session user 消息仍 1 条（不重复任务书）；`run_turn` 走续跑语义 |
| T4 | intent 落、result 未落被杀 | heal 补位提示、attempt 不增、旧 intent 行保留、工具不被静默重做（结果按 heal 语义回灌） |
| T5 | result 落、session 未带被杀 | heal 原样回注该结果、零重复执行 |
| T6 | 三件仅一中断 | completed 兄弟零新增 LLM 调用；仅中断者续跑；聚合回填原 tool_call、ordinal 对位、格式与现状一致 |
| T7 | 一 failed 两 completed | failed 不自动 retry（LLM 零新增、attempt 仍 1）、聚合含原失败行 |
| T8 | 回填幂等 | 已回答的 tool_call 不重复追加；重跑 adapter 零动作 |
| T9 | 恢复中再次被杀 | 同 attempt；旧账本 run/intent/result 行全保留（append-only）；再次恢复成功完成 |
| T10 | 归属 | 恢复期下游调用逐笔归新父 Run（CallLedger 断言） |
| T11 | mismatch（损坏 arguments / runnable 条目缺记录） | 不执行、父 Run 发 stuck、`blocked_reason` 落 detail、无聚合回填 |
| T12 | 兼容 | 非 durable 未回答 fan-out → 普通 heal 恢复提示，行为与改动前一致 |

## 7. 明确不做（PR3/PR4）

- `resume_subtask/retry_subtask`、`recovery_request`、operation_id 幂等键、failed 新 attempt；
- 自动重试 failed、并行恢复（PR2 恢复串行执行即可，barrier 已近尾声）、多父 Task 并发恢复同一 batch（同会话单 active Run 准入已排除）；
- UI 展示、kill -9 浏览器演练、对照评测；
- 断电级 durability（fsync/备份另定）。

## 8. 验收对照（提案 §9 → 本 PR）

| 提案 §9 行 | 落点 |
|---|---|
| 初始模型调用前 kill -9 | T3 |
| tool intent 已落、结果未落 | T4 |
| tool result 已落、Session 未带 | T5 |
| 多子任务中仅一个被中断 | T6 |
| 一个 failed，其余 completed | T7 |
| 恢复过程中再次 kill -9 | T9 |
| 事件与账单（恢复用量只归新 Run） | T10 |
| 兼容性 | T2 / T12 |
| completed/cancelled 上调用 retry 等 | PR3 |