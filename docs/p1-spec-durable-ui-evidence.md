# P1 Spec：Durable Subtask 展示、演练证据与对照评测（R5 PR4）

> 日期：2026-11-29
> 状态：**PR4a 已实施；PR4b 待人在场**（复审阻断项 P0/P1 修复见 [P0](p1-spec-durable-review-p0.md) / [P1](p1-spec-durable-review-p1.md)）
> 依据：[Durable Subtask MVP 提案](durable-subtask-mvp-proposal.md) §10 PR4、§11；前序：[PR1](p1-spec-durable-subtask.md) / [PR2](p1-spec-durable-recovery.md) / [PR3](p1-spec-durable-retry.md) 已合并
> 范围：PR4 拆两段——**PR4a 展示契约与只读视图**（无浏览器也能验收）；**PR4b 浏览器证据、kill 演练与对照评测**（需真实环境与人在场）。

## 0. 现状盘点（本 Spec 的起点，不是待办）

- `GET /api/tasks/{task_id}/subtasks` 已返回 `SubtaskRecord` 全字段（`asdict`）并派生 `recovery_pending`：`subtask_id / batch_id / parent_task_id / parent_session_id / origin_run_id / parent_tool_call_id / ordinal / task_text / tools / max_rounds / read_only / status / attempt / active_run_id / last_run_id / recovery_operation_id / recovery_kind / recovery_pending / result_summary / error / artifact_refs / evidence_refs / rounds_used / created_at / started_at / finished_at / updated_at`；
- `POST .../subtasks/{id}/resume|retry` 已要求 `expected_attempt` + `operation_id`；同 operation 先于 CAS 识别，终态重放返回 `replayed=true` 且不再入队；
- 每子任务已有 `events.jsonl`，每条事件带 `attempt / run_id / seq` 归属字段（P1 已补齐），与私有 Session 落盘；
- **缺的只有一件**：一次真实演练 + 对照评测的书面证据（PR4b）。

因此 PR4 不新增存储或恢复语义，**只做呈现与证据**。任何「顺手优化恢复逻辑」的冲动都应另立 Spec。

## 1. PR4a：展示契约（前端 + 可离线验收的后端约束）

### 1.1 卡片字段（按此顺序，只读）

| 区域 | 字段 | 展示规则 |
|---|---|---|
| 标题 | `ordinal` + `task_text`（截断 60 字） | 悬停显示全文 |
| 状态 | `status` + `attempt` | 文案「第 N 次尝试」；attempt>1 时标出 |
| 归属 | `active_run_id`（空则 `last_run_id`） | 展示短 id（前 8 位），完整值放 title |
| 结果 | `result_summary` | 仅 `completed` 展示；为空显示「无摘要」 |
| 错误 | `error.code` / `error.message` | 仅 `failed` 展示；无 error 不编造 |
| 用量 | `rounds_used` / `max_rounds`、`artifact_refs` 数量 | 只显示事实计数，不折算成本 |
| 恢复 | 操作按钮 | 见 §1.2 |

### 1.2 操作可用性（由后端状态决定，前端不得自行推断）

| 子任务状态 | 可用操作 | 说明 |
|---|---|---|
| `queued` / `running` | 无 | 显示「进行中」，不给按钮 |
| `interrupted` | resume | 携带当前 `attempt` 作 `expected_attempt`；新 `operation_id` |
| `failed` | retry | 同上；成功后 attempt 变为 N+1 |
| `completed` | 无 | 终态 |
| `recovery_pending = true` | 无（显示「恢复已排队」） | 语义是「已请求」，**不得显示成「已恢复」**；历史 `recovery_operation_id` 不算排队 |

409（`expected_attempt` 过期 / 操作已消费）→ 刷新列表后重试，不自动重发。

### 1.3 文案铁律

- 「可恢复」与「已恢复」严格区分：只有新 attempt 的 `active_run_id` 出现且状态转为 `running`，才能出现「已恢复」；
- 列表为空显示「本任务没有子任务」，不显示 0 分占位卡；
- 任何字段缺失显示「—」，不猜测、不缓存上一任务的值。

### 1.4 PR4a 验收（可在无浏览器下由 API 测试覆盖）

| # | 场景 | 断言 |
|---|---|---|
| U1 | 列表字段完整 | 每个子任务记录含 `subtask_id/status/attempt/active_run_id/origin_run_id`，值为存储真值 |
| U2 | 排序稳定 | 按 `ordinal` 升序；同 ordinal 不出现（服务端保证唯一） |
| U3 | 归属正确 | `active_run_id` 与最近一次 resume/retry 的 Run 一致，旧 Run 不冒充 |
| U4 | 状态如实 | `queued/running` 不出现在 resume/retry 的可执行集合里（前端推导规则与后端 CAS 一致） |
| U5 | 隐私 | 事件流与记录不含子任务完整对话；列表响应不含会话内容 |

## 2. PR4b：演练矩阵（需真实进程与浏览器）

每条演练都要保存四类证据：事件流 `events.jsonl`、checkpoint/记录快照、费用与耗时（`_ledger_fields` 口径）、人工操作记录（点击了什么、何时、看到什么）。

| # | 演练 | 操作 | 期望 |
|---|---|---|---|
| D1 | kill 父进程 | fan-out 进行中 `SIGKILL` 服务进程，重启 | 子任务记录仍在；未完成任务被 reconcile 成 `interrupted`；恢复后新 Run 接管，已完成兄弟不重跑 |
| D2 | 重复点击 resume | 同一子任务连点两次 / 并发两请求 | 只有一个 operation 生效；另一个 409 或返回同一 operation，不产生第二个 Run |
| D3 | 重复点击 retry | `failed` 子任务连点 | 只新增一个 attempt；旧 attempt 证据只读保留 |
| D4 | 兄弟不重跑 | 3 子任务中 1 个失败、2 个完成，仅 retry 失败者 | 完成者的 `active_run_id` 与 attempt 不变，事件流无新执行段 |
| D5 | 取消 | 父任务运行中取消 | 子任务不再启动新 attempt；已落盘记录可查。取消后是否拒 resume **按现状实测记录**——本 Spec 不改语义，发现缺口另立立项 |
| D6 | 持久化故障 | 记录目录只读 / 磁盘写失败（注入） | 报 `PersistenceError` 类明确错误，不静默降级为「已恢复」；任务态与记录态一致 |

浏览器侧验收：D1–D6 后刷新页面，卡片状态/attempt/所属 Run/错误与 API 返回一致；无「自动变绿」的假象。

## 3. 对照评测（PR4b，同 provider 同任务集）

三臂：**单 Agent**（不 fan-out）/ **当前 fan-out（无 Durable）** / **Durable Subtask**。

- 任务集：从 `evals/scenarios/frozen_real.jsonl` 选取包含多子任务的任务，必要时补 3 条；
- 指标：完成率、人工介入次数、重复执行次数（兄弟重跑 = 失败）、恢复成功率、墙钟耗时、费用；
- 公平性：同 provider、同起点副本（`git archive` 导出惯例）、判分尺子同源；
- 结论只写「在这批任务与这个模型上的观测」，不外推；样本不足就写「样本不足，暂不下结论」。

## 4. 明确不做

- 不改恢复/幂等语义（PR2/PR3 已定；演练发现问题另立 Spec）；
- 不做持久化存储升级、不做事件流去重消费面（PR3 已声明）；
- 不在本 Spec 内引入新依赖（图表库等）；前端沿用现有 `app.js` 结构；
- 不以 mock 模型跑出的数字充当对照评测结论。

## 5. 交付顺序

1. **PR4a**（可先做）：前端卡片 + 列表消费 + U1–U5 测试；无浏览器时以 API 层测试为准，视觉核验留给 PR4b；
2. **PR4b**（人在场）：D1–D6 演练 + 证据包 + 对照评测报告；先跑 D1/D2（最高风险），再补其余；
3. 证据齐了再决定是否扩大 fan-out 默认范围——没有证据就不扩大。