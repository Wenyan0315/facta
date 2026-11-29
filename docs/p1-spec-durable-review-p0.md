# Durable Subtask 复审 P0 修复 Spec（2026-11-29）

对应 [复审记录](durable-subtask-follow-up-review-2026-11-29.md) 的三个 P0。目标不是重做
恢复架构，而是把「回执交付、operation 识别、展示真值」三处顺序与真值源修正到位。
P1（预算、事件字段）另批处理；PR4b 仍待人在场。

## 1. 回执先持久化，再清恢复请求

**现状**：`_consume_recovery` 先 `task.recovery_request = None` 落盘，回执只作为本轮
`user_text` 交给 `run_turn`。进程死在两者之间 → 请求没了、父会话也没回执，重启无法补交付。

**修法**（[app.py](../src/facta/server/app.py)）：

1. `_consume_recovery` 返回 `bool`（是否消费了请求），不再返回回执文本。
2. 回执非空时：先 `session.messages.append(user 回执)` 并 `ctx.store.save(...)`，
   成功后才清 `task.recovery_request` 并保存 Task。
3. 回执已交付（`_delivered`）时返回空串：不重复追加，仍清理请求。
4. 调用方在消费成功时用 `run_turn(user_text=None)`（续跑语义）——回执已进底片，
   不再作为本轮 user_text 二次追加。

**崩溃窗口语义**：

| 崩溃点 | 重启后行为 |
|---|---|
| 回执尚未写父 Session | 请求仍在 → `execute_recovery_request` 走「同 op 已终态只补交付」→ 写一次回执 → 清理 |
| 回执已写、请求未清 | 请求仍在 → `_delivered` 命中 → 不重复追加 → 清理 |

已完成兄弟子任务的 attempt / Run / 事件流不被本修复触碰（只读同一批记录）。

## 2. 同 operation 识别先于 expected_attempt CAS

**现状**：`check_recovery_request` 先校验 `expected_attempt`。retry 首次把 attempt 1→2，
客户端超时重放原 body（`expected_attempt=1`）时，同 operation 也返回 422。

**修法**：

- `SubtaskRecord` 增 `recovery_kind: str`（`resume` / `retry`），与 operation 成对落盘。
- `check_recovery_request` 顺序改为：参数合法性 → **同 operation 识别** → 新操作 CAS。
  - 同 op + 同 kind：无论运行中还是终态，返回 `("", 0)`，不重复执行。
  - 同 op + kind 不一致：422，明确拒绝跨类型复用。
  - 不同 op：照旧校验 `expected_attempt`。
- API `_begin_subtask_recovery`：同 op 且记录已终态时**不再重新入队**，直接返回
  `{"replayed": true, "subtask_status": ...}`；运行中同 op 仍返回既有 pending 视图。

## 3. 展示真值：`recovery_pending` 与 `last_run_id`

**修法**：

- `SubtaskRecord` 增 `last_run_id: str`：在创建、resume、retry 三次「执行段开始」时
  写入，终态不清空；`active_run_id` 仍只表示当前活跃 Run。
- `GET /api/tasks/{id}/subtasks` 每条记录附派生字段 `recovery_pending`：
  `task.recovery_request` 指向该子任务且 operation 一致时为真。历史 operation 不算排队。
- 前端 `SubtaskPanel`：排队文案只认 `recovery_pending`；失败/中断在无 pending 时始终
  保留操作入口；技术详情用「最近 Run」展示 `last_run_id`，不再用 origin 冒充最近执行段。

## 4. 测试矩阵

| 编号 | 断言 |
|---|---|
| P0-1-a | 消费请求：回执进父 Session 且 save 先于 Task 清理；请求被清 |
| P0-1-b | 模拟「回执已写、请求未清」重启：再次消费不追加第二条，恰好一条回执 |
| P0-2-a | retry 后 attempt=2，同 op 带 `expected_attempt=1` 重放 → 通过且零执行 |
| P0-2-b | 同 op 跨 kind → 422；不同 op 旧 attempt → 422 |
| P0-2-c | API：同 op 终态重放返回 `replayed=true`，不再新建 Run |
| P0-3-a | 真实 resume 完成后列表含 `last_run_id`，`recovery_pending=false` |
| P0-3-b | 有待消费请求时该记录 `recovery_pending=true`，其他记录不受影响 |
| P0-3-c | 历史 `recovery_operation_id` 非空不产生 pending |

## 不做

- 不改 fan-out 默认范围；不宣称 R5 验收。
- P1 轮次预算与事件归属字段另批。