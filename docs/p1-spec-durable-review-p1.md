# Durable Subtask 复审 P1 修复 Spec（2026-11-29）

对应 [复审记录](durable-subtask-follow-up-review-2026-11-29.md) 的两个 P1。P0 已由
[p1-spec-durable-review-p0.md](p1-spec-durable-review-p0.md) 修复并合并。

## 1. 恢复预算不得突破原任务

**现状**：`_resume_interrupted_subtask` 用 `max(1, max_rounds - rounds_used)`，把
「至少执行一轮」的启动保护错误地用于恢复路径——3 轮用完后再恢复仍会有 1 次模型调用。

**修法**（[spawn.py](../src/facta/tools/spawn.py)）：

- 剩余轮次 = `max_rounds - rounds_used`，不再 clamp。
- 剩余 ≤ 0：直接 CAS `interrupted → failed`，`error.kind = "budget"`，零模型调用；
  保留已有底片、rounds_used 与事件流。
- 剩余 ≥ 1：子 Agent 预算取精确剩余值；剩余 1 轮时恰好一次模型调用。

**不做**：不静默把 0 改成 1，不用「已完成」掩盖预算耗尽。

## 2. 事件归属字段

**现状**：`events.jsonl` 主要只有 `type/ts` 与少量 `id/name/task`，无法稳定归属到
attempt 与 Run，PR4 的演练证据口径不成立。

**修法**（[subtask.py](../src/facta/orchestrator/subtask.py)）：

- 每条事件追加 `attempt`、`run_id`（`active_run_id` 优先，终态回落到 `last_run_id`）、
  `seq`（该子任务事件文件内从 1 递增）。
- 仍保持 best-effort：写失败不中止任务，不复制工具参数/结果全文。
- 单写入者假设；并发写时 `seq` 可能重复，审计不是恢复真值源。

## 3. 测试

| 编号 | 断言 |
|---|---|
| P1-1-a | 轮次用满后 resume：零模型调用、`failed(kind=budget)`、rounds_used 保留 |
| P1-1-b | 剩 1 轮：恰好一次模型调用并正常完成 |
| P1-2-a | 事件含 attempt/run_id/seq，序号连续；不抄 arguments/result |
| P1-2-b | 终态 active 清空后，新事件仍归属 last_run_id |

## 不做

- PR4b 的真实 kill、浏览器证据与三臂对照：需真实进程与人在场。
- 在证据齐全前不扩大 Durable fan-out 默认范围，不宣称 R5 验收。