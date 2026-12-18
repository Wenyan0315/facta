# ADR 124：审批等待的持久化计时——deadline 落盘 + 事件唤醒（去 0.2s 轮询）

- 状态：**已实现（2026-12-13 合入 #238）**｜日期：2026-12-13｜实现：`0ddb314`
- 上游：[019](019-s4b-terminal-confirm.md)（L2 确认挂起）、
  [038](038-run-checkpoint.md)/[040](040-run-checkpoint-impl.md)（不引外部 runtime、
  底片唯一真值源、恢复不重放）、[054](054-confirm-approval-trace.md)（确认与审批追踪）、
  [086](086-sandbox-profile-and-approval-policy.md)（审批策略）、
  [092](092-sync-run-wait-budget.md)（同步等待预算）、
  [122](122-run-auto-resume.md)（Run 级自动续跑、审批项按 id 复用）、
  [120](120-product-flow-in-dev-loop.md)（语义变化走 ADR、用户可见变化走 PRD）
- 配套 PRD：[prd-approval-durable-timer.md](../prd-approval-durable-timer.md)
- 实现与 CI：commit `0ddb314`（PR #238）；CI run `49113010168` 的
  Ubuntu 22.04 / 3.11、Ubuntu 22.04 / 3.12、macOS / 3.12 与 vscode 四个 job 全绿。

## 背景

### 现状（读码核对，行号以 `origin/main=b6b4322` 为准）

| 路径 | 现状 | 缺口 |
|---|---|---|
| Web 审批等待 | `_ApprovalFlow._wait_for` 每 0.2s 读一次 `ApprovalStore`，直到裁决 / 编辑 / 取消（[app.py](../../src/facta/server/app.py#L892)） | 等待期间 worker 线程被轮询占住；0.2s 一次整档读盘没有信息增量 |
| Run 内存确认 | `Run.request_confirm` 用 `Event.wait(timeout=0.2)` 轮询取消（[run_store.py](../../src/facta/server/run_store.py#L292)） | 同样的空转；且没有 deadline 概念 |
| 审批真值 | `ApprovalItem` 落盘，含 `created_at/decided_at/status/...`（[run_store.py](../../src/facta/server/run_store.py#L730)） | **没有 deadline**：进程重启后「这项审批本来什么时候该超时」完全丢失 |
| 自动续跑 | 崩溃后新 Run 按 `ApprovalStore` 的 pending 项复用同一审批 id（ADR 122 §6） | 复用只认 pending；超时若发生在停机期间，没有可恢复的计时依据 |

一句话：审批的**裁决**已经持久化，但审批的**等待**仍是进程内的一次轮询循环；
deadline 只活在调用栈里，进程一死就没了。

### 已经试过、不要重复的路

- 引入 Temporal / 外部 timer service：违反 038 的「不引外部 runtime」红线。
- 为每个等待开一个计时线程：线程数随审批数线性增长，比轮询更差。
- 把 Run 改成协程/状态机以「真正释放线程」：会动 `run_turn` 同步契约与
  ADR 122 的恢复边界，收益只是省一个阻塞线程，风险与本案目标不对称（见「边界」）。

## 决定

### 1 deadline 是审批项的一个持久字段

`ApprovalItem` 增加两个加法字段（旧档缺字段按默认读）：

```jsonc
{
  "deadline_at": 1765627200.0,   // epoch 秒；0 = 没有 deadline（默认关）
  "decided_by": "user"           // "" | "user" | "timeout"；旧档空串
}
```

- `deadline_at` 由**创建审批项时**写入，随 `ApprovalStore` 整档原子落盘；
  重启、进程被杀、自动续跑都不丢。
- 它只回答「这项审批最晚等到什么时候」，**不复制裁决**：批/拒仍只在
  `status/approved/decided_at/decided_by` 里，真值仍由 `ApprovalStore` 持有。
- 编辑生成新版本时**继承原 deadline**（不因编辑延长等待）；旧项 superseded
  后不再受理裁决，新项继续用同一个到期时刻。

### 2 开关：默认 0，行为与今天逐字节等价

`FACTA_APPROVAL_TIMEOUT_S`（浮点秒；缺省 `0` = 关闭）：

| 取值 | 行为 |
|---|---|
| `0` / 未设置 / 非法值 | 不写 deadline（`deadline_at=0`），等待语义与今天完全一致：一直等到裁决或取消 |
| `> 0` | 新建 pending 项写入 `now + 值`；等待到点后按「超时拒绝」收口 |

这是**新的超时语义**，因此按 122 的灰度惯例走 env 开关并默认关。开关只影响
「等待多久之后自动拒绝」，不改变审批真值源、不改 Run 状态机、不改恢复规划器。

### 3 等待改成事件驱动，不再轮询

- `ApprovalStore` 增加按落盘路径共享的**变更唤醒面**：`subscribe(event)` /
  `unsubscribe(event)`；`decide / expire / create / 编辑 / 结果回填` 在 `_save`
  之后 `set` 所有订阅者的 `threading.Event`。事件只是「去重读」通知，不携带状态。
- `Run` 增加取消唤醒面：`request_cancel` 除了置位 `cancel_requested`，还唤醒
  该 Run 上所有审批等待者（每个等待者一个 Event，注册/注销成对）。
- `_ApprovalFlow._wait_for` 的循环变成：

```text
注册 store 变更唤醒 + run 取消唤醒
while True:
    clear 本地 Event
    读一次审批项（真值仍从 ApprovalStore 读）
    已裁决 / 已 superseded / 已取消 → 返回
    deadline > 0 且已到 → store.expire(该项) → 下一圈读 rejected
    Event.wait(timeout = deadline 剩余时间；无 deadline 则 None)
```

没有 `time.sleep(0.2)`，没有定时轮询；等待者在 Event 上被动停靠，裁决 / 取消 /
deadline 三者任一发生即被唤醒。**不新增计时线程**：deadline 的唤醒由
`Event.wait(timeout)` 自身承担，进程内没有第二套调度器。
- `Run.request_confirm` 同样改用条件变量谓词（`_confirm_decision is not None or
  cancel_requested`），不再 0.2s 轮询；事件载荷与返回值保持旧形状（测试逐字钉）。

### 4 超时语义：按「拒绝」收口，不新增状态

`ApprovalStore.expire(approval_id)`：

- 仅 `pending → rejected`；`approved=False`、`decided_at=now`、`decided_by="timeout"`，
  原子落盘并唤醒等待者；
- 已决项（approved/rejected/superseded/unknown_result）**幂等不动**——计时器
  不能覆盖人的裁决，也不能覆盖后来的编辑版本；
- 等待侧拿到 `(approved=False, 该项)`，与人工拒绝走同一条路径：工具不执行、
  `confirm.resolved` 事件照发、Run 继续跑（由模型决定换方案还是收尾）。
- **裁决入口同口径**：`decide` 遇到「pending 且已过 deadline」的项，先按超时
  拒绝落盘并返回「审批已超时，按拒绝处理」，迟到的批准不能复活过期项（编辑
  同理，不能靠改参数绕过 deadline）。
- 已决项迟到裁决按 `decide` 的既有幂等规则处理：返回原裁决「拒绝」，不执行、
  不改写。**超时不是取消 Run**，也不产生新的 Run 状态。

### 5 重启后的 deadline

- 等待者不在时（进程停机）deadline 不会「自己跑」；它留在盘上。
- 自动续跑把被中断的 Run 恢复后，模型重发同一操作时 `_reuse_pending` 先复用
  **原 pending 项**（ADR 122 §6 的既有语义），等待者挂上后用原 `deadline_at`
  计算剩余时间：
  - 停机期间已到期 → 立即 `expire`，该次调用按拒绝收口，**不再弹第二张卡**；
  - 尚未到期 → 按剩余时间继续等，不会重新起算。
- 若 Run 没有恢复（自动续跑关闭 / 用户手动继续之前），pending 项保持原样；
  下一次同一操作再现或人工打开面板时，仍按原 deadline 判定。**没有第二份
  deadline 状态**。

### 6 边界：不做什么（与 ADR 122 的接口）

| 不做 | 理由 |
|---|---|
| 不动 `checkpoint.py` 的 `round` 记录、`resume.py`、`FACTA_RUN_AUTO_RESUME` | 本案只改「等待怎么醒」，不改「崩溃后谁续跑、从哪续」 |
| 不改 `ApprovalStore` 作为裁决真值源 | deadline 只是审批项字段，裁决仍在同一 store |
| 不新增 Run 状态 / 不把等待变成终态 | `waiting_approval` 仍是活跃态；超时是审批项的结果，不是 Run 的终态 |
| 不做真正的线程释放（协程化 `run_turn`） | 同步内核是 038/114 的既有边界；本案去掉的是**轮询**与**计时线程**，Run worker 仍按同步契约停在 Event 上。真正释放线程需要重写执行内核，属于另一张账单 |
| 不做倒计时 UI / 新状态文案 | 超时按「已拒绝」呈现，沿用现有审批面板文案；倒计时是后续 UX 项 |
| 不引入外部 timer service / 消息队列 | 038 红线；个人规模单进程 JSON 快照够用 |

### 7 与既有 ADR 的关系

- **019 / 054 / 086**：确认挂起的语义、事件与审批策略不变；只是等待实现从轮询
  改为事件唤醒，并增加可选 deadline。
- **038 / 040**：不引外部 runtime、不新增状态快照、不重放；deadline 是审批项的
  加法字段，不是第二真值源。
- **092**：同步端点的等待预算仍是「等到 budget 用完返回 timed_out」，与本计时器
  无关；审批在预算内超时会提前返回拒绝，预算照旧。
- **122**：审批项按 id/会话复用、pending 重新呈现、恢复不重放全部沿用；本案只
  在「复用后多久收口」上增加一个由原 deadline 决定的确定性答案。
- **120**：语义变化由本案 ADR 承载；用户可见的「超时后显示已拒绝」由配套 PRD 承载。

## 风险登记

| # | 风险 | 处置 |
|---|---|---|
| 1 | 系统时钟回拨/前跳导致等待变长/提前 | deadline 是 wall-clock epoch（跨重启可比）；每次唤醒重新计算剩余时间；时钟异常的影响与「用户手表不准」同级，不做逻辑时钟 |
| 2 | 等待者不在时 deadline 不触发 | 如实登记：deadline 在「下一次等待者挂上」时判定；没有第二套后台扫描线程，避免为停机期间的空审批常驻线程 |
| 3 | 编辑绕过超时 | 新版本继承原 deadline，不重新起算；旧版本 superseded 后不再受理裁决 |
| 4 | 旧版本回退丢掉新字段 | 旧 `ApprovalStore` 重写快照会丢 `deadline_at/decided_by`；降级即关闭新语义（与 122 租约同款回退代价） |
| 5 | 多个实例同写一个 approvals.json | 沿用 122 的「单进程本地盘」前提；变更唤醒面按路径共享，但跨进程不广播 |
| 6 | 测试把「无 deadline」断言成「永不超时」 | 默认关的用例逐字保留；超时用例显式设 `FACTA_APPROVAL_TIMEOUT_S`，不污染其它测试 |

## 验收（2026-12-14 按当前 main 复核）

- [x] 默认 `FACTA_APPROVAL_TIMEOUT_S` 未设置：审批项 `deadline_at=0`，等待/取消/
      裁决行为与今天一致——`tests/test_approvals.py` 的
      `test_timeout_switch_defaults_off_and_writes_no_deadline`、
      `tests/test_approval_flow.py::test_timeout_switch_off_keeps_no_deadline`；
      既有审批流用例未放宽。
- [x] 设置 `FACTA_APPROVAL_TIMEOUT_S=0.2`：pending 项写出 deadline，到点自动
      `rejected`，`decided_by="timeout"`，工具未执行，Run 继续收尾——
      `tests/test_approvals.py::test_expire_only_pending_and_idempotent`、
      `tests/test_approval_flow.py::test_timeout_rejects_and_run_continues`
      （断言 `calls == []`、`confirm.resolved.timed_out is True`）。
- [x] 等待路径不再调用 `time.sleep(0.2)`：`_ApprovalFlow._wait_for` 在
      `src/facta/server/app.py:908-935` 用 `ApprovalStore` 变更唤醒 + Run 取消唤醒 +
      `Event.wait(剩余)`；`Run.request_confirm` 在
      `src/facta/server/run_store.py:322-325` 改为条件变量谓词；
      `tests/test_approval_flow.py::test_cancel_wakes_approval_wait_without_waiting_poll_interval`
      钉住取消即时唤醒。
- [x] deadline 落盘后重建 store / 重建 app 仍在；已到期的 pending 项被恢复的
      Run 复用时立即拒绝，不新建第二张审批卡——
      `tests/test_approvals.py::test_timeout_env_stamps_deadline_and_survives_restart`、
      `tests/test_approval_flow.py::test_expired_pending_reused_after_restart_rejects_without_second_card`。
- [x] 编辑审批项不延长 deadline，超时后迟到裁决返回原拒绝；停机期间已过期的
      pending 项被迟到 `decide` 命中时也按超时拒绝，不复活——
      `tests/test_approvals.py::test_edit_carries_original_deadline_and_addressability`、
      `::test_ensure_deadline_never_extends_existing`、
      `::test_late_user_decision_after_timeout_returns_original_rejection`、
      `::test_decision_entry_rejects_pending_item_past_deadline`。
- [x] `pytest` / `ruff` / `mypy` 全绿，ADR 122 的 `test_resume.py` 零回归——
      CI run `49113010168` 全量测试通过；2026-12-14 本地复核四个文件
      （`tests/test_resume.py`、`tests/test_checkpoint.py`、`tests/test_approvals.py`、
      `tests/test_approval_flow.py`）为 88 passed，`ruff` 与 `mypy` 均通过。
- [ ] **未验证**：`evals/resume_eval.py` 的 kill-resume 场景未在本轮复跑
      （需要真实模型凭据）；只确认既有审批/恢复单测与 CI 全量测试零回归。
