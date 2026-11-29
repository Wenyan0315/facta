# P1 Spec：Durable Subtask PR3——单任务 resume / retry

> 日期：2026-11-29
> 状态：**已裁定，按 [Durable Subtask MVP 提案](durable-subtask-mvp-proposal.md) §7、§10 PR3 实施**
> 基线：main `1c9b7bf`（PR1 现场、PR2 接管已合并）
> 范围：**只做 PR3**。PR4（浏览器证据与对照评测）另立；父 Task `failed → queued` 重开不在本 PR。

## 0. 本 PR 裁定（提案留给实现 Spec 的分歧）

| 分歧 | 裁定 | 理由 |
|---|---|---|
| 新 attempt 是否沿用旧 Session 摘要 | **不沿用**：从原始任务书新建全新 Session（system + user） | 旧失败消息不无限复制进上下文；旧 attempt 的 session/ledger 作为只读证据原样保留 |
| 回执如何交给主 Agent | 作为**新的 user 输入**进入该 Run（替换 run_turn 的 user_text） | 复用现有执行/预算/取消/记账缝，零新缝；旧聚合消息保持不变 |
| 机器指令载体 | `Task.recovery_request`（结构化字段），不用 `next_text` | 模型不改写、不重复执行；`next_text` 继续只管自然语言 |
| 操作幂等键 | `operation_id`（客户端生成 uuid，必填） | 相同重放返回同一结果；不同操作在恢复进行中 409 |
| 动作入口 | 仅 `resume` / `retry` 两动作；父 Task 只在 `waiting-steer/blocked` 可发起 | 复用 `resume_task` 调度入口；completed/cancelled 不允许重开 |

## 1. 操作语义（提案 §7.1 状态矩阵，逐格落地）

| 子任务状态 | `resume` | `retry` |
|---|---|---|
| `interrupted` | 原 attempt heal + 续跑（复用 PR2 `_resume_interrupted_subtask`） | **拒绝**（崩溃不是失败，不建新 attempt） |
| `failed` | **拒绝** | `attempt + 1`，从原始任务书新建执行段；旧证据只读保留 |
| `completed` | 返回原结果（补交付回执），**不执行** | **拒绝** |
| `cancelled` | **拒绝** | **拒绝** |
| `queued/running` | 同 `operation_id` → 幂等返回；其余 **409** | 同左 |

- `expected_attempt` 必填：与记录 `attempt` 不符 → 拒绝（防对旧 attempt 误操作）。
- 拒绝语义 = HTTP 422（状态/组合不允许）；并发语义 = 409（另一操作进行中）。
- `retry` 新执行段：`checkpoint-attempt-<n>.jsonl` 新文件（`begin` 截断语义作用于新文件），`rounds_used` 从 0 起（新 attempt 新预算），`read_only/tools/max_rounds` 沿用记录。

## 2. 幂等与防双起（提案 §7.3）

1. **执行入口** `execute_recovery_request`（spawn.py）在 per-ID 临界区（`SubtaskStore.transition` CAS：`expect_status + expect_attempt`）内比较并落 `recovery_operation_id = operation_id` 后才执行；
2. 记录已有同 `operation_id` 且已终态 → **只补交付回执，不重跑**（「子任务已完成但父回执尚未交付」场景）；
3. 回执文本含 `operation <op8>` 标记；父 Session 已含该标记 → 不重复追加（回执已交付，本轮走普通续跑文本）；
4. 父 Task 已有未消费的 `recovery_request`：同 `operation_id` 幂等返回，不同 → 409；
5. 恢复执行产生的模型/工具调用计费归**新父 Run**（`_run_scope` 归因），绝不回写旧 Run usage；
6. 取消父 Task 照常叫停子执行（`should_cancel` 透传）并落 `cancelled`；预算/轮数保险丝照常。

## 3. 执行流（新父 Run 内）

```text
POST /api/tasks/{tid}/subtasks/{sid}/resume|retry   （waiting-steer/blocked 才收）
  → Task.recovery_request = {kind, subtask_id, expected_attempt, operation_id}
  → 复用 resume 调度：status=queued（next_text 置空，机器指令不走自然语言）
  → 新 Run：_run_worker 在 barrier 接管之后、run_turn 之前：
       receipt = execute_recovery_request(...)   # CAS + 执行/补交付
       task.recovery_request = None; save
       user_text = receipt（回执非空时）
  → run_turn(回执) 交主 Agent 继续；旧聚合消息不重写
```

回执格式（单行，含幂等标记）：

```text
[恢复回执] 子任务 <sid8>（attempt N，operation <op8>）：<completed|failed|cancelled>——<结论摘要>
```

## 4. 实现落点

| 文件 | 改动 |
|---|---|
| `orchestrator/task.py` | `Task.recovery_request: dict | None`（落盘随 asdict，不进 `to_dict`） |
| `tools/spawn.py` | `execute_recovery_request(...)`：状态矩阵校验 + 幂等 + `retry` 新 attempt 执行段（复用 `_finalize_subtask`/`_resume_interrupted_subtask`）+ 回执拼装 |
| `server/app.py` | 两个动作端点（校验状态矩阵/expected_attempt/并发 → 422/409）；`_run_worker` 消费 `recovery_request`；`GET /api/tasks/{tid}/subtasks` 最小清单（真实状态/attempt/可用动作，供 UI 与排查） |
| `tests/test_durable_retry.py`（新） | §5 矩阵 |

## 5. 测试矩阵

| # | 场景 | 断言 |
|---|---|---|
| T1 | 状态矩阵 | §1 表逐格：允许的走通、拒绝的返回明确错误且零执行 |
| T2 | resume 执行 | interrupted→completed（原 attempt）；回执作为新 user 消息进父 Session、含 operation 标记；旧聚合消息不变 |
| T3 | retry 执行 | failed→attempt=2 完成；`checkpoint-attempt-2.jsonl` 新建；attempt-1 的 session/ledger 原样保留；新 Session user=1 |
| T4 | 同 operation 重放 | 不重跑（LLM 调用数不变）；回执不重复追加（Session 扫描） |
| T5 | 并发 | 记录 running 时不同 operation → 409；父 Task 挂着 recovery_request 时不同 operation → 409 |
| T6 | expected_attempt 不符 | 拒绝，记录不变 |
| T7 | API 面 | waiting-steer 任务：POST → 202 + recovery_request 落盘 → 新 Run 后回执在会话里、recovery_request 清空；completed 任务发起 → 422（不重开） |
| T8 | 归属 | retry 执行的下游调用逐笔归新 Run（CallLedger） |

## 6. 明确不做（PR4 / 触发信号）

- 父 Task `failed → queued` 重开、多子任务批量 resume/retry、恢复中再次 kill 的专项演练（PR2 T9 已覆盖同 attempt 连续性）；
- 前端卡片与浏览器验收（PR4）；`(subtask_id, attempt, run_id, seq)` 事件去重消费面（当前恢复只转发新事件、历史走下钻，已满足语义）；
- 断电级 durability。