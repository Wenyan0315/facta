# Durable Subtask MVP：可恢复、可定向重试的只读 Fan-out

> 日期：2026-11-29  
> 性质：**外部评审提案，未裁定，不代表已经立项或验收**  
> 读者：后续拆实现 Spec 的研发 Agent  
> 评审基线：当日项目快照；研发仍在并行迭代，实施前必须复核最新主线  
> 关系文档：[Facta 外部评审总稿](external-review-ai-core-2026-11-29.md)  
> 前置约束：现有三项 P0 仍是最高优先级；本提案不要求打断修复，也不为它们新增完成条件

## 0. 建议裁定

建议继续深入 Subagents，但**不要直接做通用 DAG、层级委派或多 Agent 工作流平台**。

下一项有独立价值的编排能力应是 **Durable Subtask MVP**：

1. 子任务在第一次模型调用前就有稳定身份和落盘现场；
2. 进程被杀后，能恢复指定子任务，而不是重跑整个 fan-out；
3. 失败子任务能单独开启新 attempt，已完成兄弟任务不重跑；
4. 恢复执行归属于父 Task 的新 Run，保留预算、取消、事件和账单归属；
5. 首个垂直切片只覆盖 **Task 内只读 fan-out**，其余路径保持现状。

这不是增加 Worker 数量，而是把现有“并行 map/join 执行员”升级为“有持久现场的子任务”。是否继续做依赖 DAG，应由本 MVP 的对照评测和真实失败证据决定。

## 1. 当前缺口与可复用基础

### 1.1 当前行为

- [`spawn_subagent`](../src/facta/tools/spawn.py#L260) 为子 Agent 直接创建内存 [`Session()`](../src/facta/tools/spawn.py#L339)，任务书、消息和摘要游标没有独立持久文件；函数返回后现场即不可恢复。
- [`fan_out_subagents`](../src/facta/tools/spawn.py#L396) 是同步 barrier：线程池提交后按序读取所有 future，再聚合一条父工具结果。它支持并行、隔离和确定性聚合，但不支持子任务级重启恢复与定向重试。
- 子 Agent 禁止继续 spawn / plan，层级固定；fan-out 全部 `read_only=True`，显式写工具请求会被拦截。这些约束应在 MVP 保留。
- [Checkpoint 模块](../src/facta/orchestrator/checkpoint.py#L25) 明确只覆盖主 loop；子事件转为 `sub.*` 后，也不会被只认原始 `tool_started/tool_result` 的父 CheckpointWriter 入账。
- 服务重启后，盘上非终态 Run 会由 [`RunStore._from_disk`](../src/facta/server/run_store.py#L399) 标成 `interrupted`；Task 则由 [`requeue_on_boot`](../src/facta/orchestrator/task.py#L464) 重新排队。这说明现有机制会“给父 Task 新一轮机会”，但不会恢复旧 fan-out 的阻塞调用。

### 1.2 可直接复用的件

- [`save_session(session, path)` / `load_session(path)`](../src/facta/memory/store.py#L91)：通用路径接口，可保存子 Session，无需注册进普通 SessionStore 清单。
- [`CheckpointWriter`](../src/facta/orchestrator/checkpoint.py#L101)：接受任意 ledger Path 与 save callback，可复用 intent/result 机制。
- [`heal`](../src/facta/orchestrator/checkpoint.py#L210) 与 [`run_turn(user_text=None)`](../src/facta/orchestrator/loop.py#L361)：分别补齐悬挂工具轮、从既有底片续跑。
- Task 快照、RunLog、调度锁、审批流、取消缝、逐 Run billing 和预算闸均已存在，应扩展归属，不另造执行系统。

结论：缺口不是“完全不会恢复”，而是**现有恢复能力尚未接到子 Agent 的私有 Session 与 fan-out 聚合边界**。

## 2. MVP 范围

### 2.1 首个切片

仅覆盖：

```text
Web Task
  → 父 Agent 调用 fan_out_subagents
  → 最多 8 个互不依赖、只读、无 worktree 的子任务
  → 每个子任务有稳定 Subtask 记录、Session 与 Checkpoint
  → 支持崩溃后续跑和指定失败子任务重试
  → 父 Task 的新 Run 接管恢复并完成聚合
```

沿用现有限制：同批并发上限、只读工具集、取消/确认透传、预算闸、结果摘要闸和按 ordinal 聚合。

### 2.2 明确不做

- 普通 chat / CLI 的 spawn 持久化；
- `spawn_step`、`worktree=True`、自动写入合并和 worktree 崩溃回滚；
- 嵌套委派、动态层级、条件分支、依赖 DAG、通用 Workflow Engine；
- 多 Agent 共享内存、自动在线学习、多用户控制面；
- 已完成或已取消父 Task 的历史结果改写；
- 多进程 / 多实例调度与分布式锁。

写入子任务不是本 MVP 的“下一步自动延伸”。只读恢复成立之后，仍须另立副作用幂等、候选绑定和沙箱处置 Spec。

## 3. 不可破坏的语义

1. **先持久化，后执行**：首次模型调用前，`record.json`、初始 `session.json` 和首本 attempt ledger 必须可恢复地建立。
2. **父 Run 不假装跨进程存活**：崩溃前的 Run 保持 `interrupted`；任何新执行都归新的 Run。
3. **恢复不是整批重放**：已完成兄弟只读结果，失败兄弟不被隐式重试，取消兄弟保持取消。
4. **中断与失败不同**：`interrupted` 走 heal + 原 attempt 续跑；`failed` 必须显式 retry 并新建 attempt。
5. **原历史不可篡改**：恢复正常 fan-out 可回填尚未完成的父工具结果；已返回的聚合结果不重写，后续重试以新恢复消息追加。
6. **无 Run 不执行**：HTTP 请求只登记恢复请求并入队，不偷偷创建无归属后台线程。
7. **持久化故障不静默降级**：不能以 durable 名义继续跑一个实际不可恢复的子任务。
8. **默认兼容**：非 Task、非 fan-out、worktree 与现有普通子 Agent 行为不变。

## 4. 数据布局与最小记录

### 4.1 私有目录

建议以 `TaskStore.root / "subtasks"` 为根，测试继续随 `TASKS_DIR` 隔离：

```text
data/tasks/subtasks/<subtask_id>/
├── record.json
├── session.json
├── checkpoint-attempt-1.jsonl
├── checkpoint-attempt-2.jsonl
└── events.jsonl
```

TaskStore 当前只扫描根级 [`*.json`](../src/facta/orchestrator/task.py#L328)，因此该子目录不会被误认成 Task。`subtask_id` 必须由服务端生成并做路径白名单校验，不能由模型拼接。

`session.json` 是子任务上下文真值源；attempt ledger 保存工具 intent/result；`events.jsonl` 用于审计和 UI 下钻，不能替代前两者。普通会话清单不得列出这些私有 Session。

### 4.2 `SubtaskRecord` 最少字段

```text
schema_version / subtask_id / batch_id
parent_task_id / parent_session_id / origin_run_id / parent_tool_call_id
ordinal / task_text / tools / max_rounds / read_only
status / attempt / active_run_id / recovery_operation_id
result_summary / error / artifact_refs / evidence_refs
rounds_used / created_at / updated_at / started_at / finished_at
```

状态至少固定为：

```text
queued | running | completed | failed | cancelled | interrupted
```

约束：

- `parent_tool_call_id + ordinal` 在正常 fan-out 中唯一，供重启后定位同一 barrier；
- `subtask_id` 跨 attempt 稳定，`attempt` 从 1 开始；
- `active_run_id` 表示当前执行归属，不拿 `origin_run_id` 冒充恢复 Run；
- 结果正文和工具结果全文留在 Session / ledger，记录快照只放摘要与引用；
- 状态迁移、attempt、owner Run 与 recovery operation 必须在同一 per-ID 临界区更新。

### 4.3 账本代数

现有 [`CheckpointWriter.begin`](../src/facta/orchestrator/checkpoint.py#L116) 会截断账本，不能直接用于每次恢复：

- 新子任务、新 failed retry attempt：调用 `begin(new_run_id)`，创建对应 `checkpoint-attempt-<n>.jsonl`；
- interrupted 续跑：保持原 attempt，先读旧账本并 heal，再以**新增 append-only `resume(run_id)` 接口**追加新 Run 段，不能截断旧现场；
- 不同 attempt 永不共用账本，旧失败证据不能被新尝试覆盖。

如果研发选择“每个执行 Run 一本 ledger”的实现，也必须保留 `attempt` 与 Run 段的父子索引；不允许为了复用 `begin` 而丢掉中断前账本。

## 5. 正常执行路径

1. 父 fan-out 开始时创建 `batch_id`，把父 Task、Run、tool_call、ordinal 写入每个 Subtask。
2. 校验只读工具集，生成子 Agent 与私有 Session；初始 Session 含 system 任务书和 user 任务输入。
3. 持久化 `queued` 记录与初始 Session；CAS 到 `running / attempt=1 / active_run_id=当前父 Run` 后才允许模型调用。
4. 子 `run_turn` 的原始事件先同时喂给严格 CheckpointWriter，再经 `_sub_emitter` 转为 `sub.*` 转发父 Run：

```text
raw tool_started/tool_result
  ├── Subtask CheckpointWriter（带 subtask_id / attempt 的私有账本）
  └── _sub_emitter → 父 Run 事件流（人类可见，不进父工具账本）
```

顺序不能反过来。只转发 `sub.*` 会让子 CheckpointWriter 看不到工具事实；只写账本不转发则破坏现有可观测性。

5. 正常结束保存 Session、结果摘要和终态记录；父 fan-out 仍按原 ordinal 聚合，旧输出格式尽量不变。
6. 子任务轮数、Task 费用和墙钟预算继续受父预算闸约束；线程边界必须像当前实现一样转录 attribution 与 budget guard。

### 严格持久化

现有 CheckpointWriter 为旧主循环选择“写失败也继续”，不适合直接充当 durable 承诺。MVP 需要严格适配器：

- 初始化写盘失败：拒绝本次 durable 调用，在父工具结果中明确报告 `durable_unavailable`，不得先跑模型；
- 执行中关键写盘失败：停止继续产生新动作，父 Run 显示恢复能力降级/失败；能写记录时落 `failed(error.kind=persistence)`，不能写时保留错误事件供启动 reconcile；
- MVP 默认不允许静默回退到内存执行。若未来增加显式非 durable fallback，必须在记录、UI 和评测中标记。

## 6. 重启后的现场接管

### 6.1 启动只做 reconcile

在现有 `_maybe_start_queued` 首拍之前增加 Subtask reconcile：

- 将盘上 `queued/running` 的子任务标为 `interrupted`，清空失效的 `active_run_id`，保留 attempt、Session、ledger 与事件；
- `completed/failed/cancelled` 不被重启洗白；
- reconcile 必须幂等，重复启动不新增 attempt、不重复发执行事件；
- 启动阶段不直接起子任务线程。父 Task 继续走现有 `requeue_on_boot → queued → scheduler`。

### 6.2 新父 Run 接管未完结 barrier

父 Task 的下一次 Run 仍是现有 `_task_worker → _run_worker` 路径，但在父 Session 通用 heal 之前增加 **Durable Fanout Recovery Adapter**：

1. 检查父 Session 尾部未回答的 fan-out tool_call 和旧父 ledger，按 `parent_tool_call_id` 找 batch；
2. 已完成子任务直接读取结果；
3. `interrupted` 子任务在当前新父 Run 内恢复：load Session → heal 原 attempt → `writer.resume(new_run_id)` → `run_turn(user_text=None)`；
4. `failed` 子任务不自动 retry，按原失败结果参与聚合；
5. 全部子任务终态后，把确定性聚合结果回填给**原父 tool_call**，保存父 Session，再进入普通 heal / begin / run_turn；
6. 恢复所用模型与工具调用记在当前新父 Run，旧 Run 只保留 interrupted 历史。

这解决了“旧阻塞调用已经随进程消失，但新 Run 如何交付那条工具结果”的断点。适配器不能藏在普通 HTTP GET/POST 中执行，也不能绕过全局 Run 准入和 Task 调度。

若父 Session、batch 记录和 tool_call 对不上，停止自动恢复并把父 Task 置为现有可人工处理的 `blocked/waiting-steer`，不得猜一个 batch 重跑。

## 7. 单个子任务定向恢复与重试

### 7.1 操作语义

建议提供内部统一入口，再由工具或 API 调用：

```text
resume_subtask(subtask_id, expected_attempt, operation_id)
retry_subtask(subtask_id, expected_attempt, operation_id)
```

| 当前状态 | resume | retry |
|---|---|---|
| `interrupted` | 原 attempt heal + 续跑 | 拒绝，避免把崩溃当成失败重试 |
| `failed` | 拒绝 | `attempt + 1`，从原始任务书新建执行段；旧证据保留 |
| `completed` | 返回原结果，不执行 | 拒绝 |
| `cancelled` | 拒绝 | 拒绝 |
| `queued/running` | 同 operation 可返回原恢复句柄；其余 409 | 同左 |

定向操作只装载指定 ID，禁止通过 batch 扫描把 completed 兄弟重新提交线程池。新 attempt 是否沿用旧 Session 摘要，可在实现 Spec 中裁定，但必须保留原始任务书、旧 attempt 只读证据和明确的新输入，不能把旧失败消息无限复制进上下文。

### 7.2 经父 Task 排队，不另起隐形执行体

- 自动崩溃恢复由第 6 节的新父 Run 驱动；
- 显式 resume / retry 先在父 Task 上持久化结构化 `recovery_request={kind, subtask_id, expected_attempt, operation_id}`，再复用现有 Task resume / queue 创建新 Run；
- 不用自然语言 `next_text` 充当机器指令，避免模型改写或重复执行；
- 新 Run 在归属、预算和取消上下文就位后执行指定子任务，再把恢复回执作为**新的父会话输入**交给主 Agent；旧聚合消息保持不变；
- 回执带唯一 `operation_id`。父 Session 已存在该回执时不得重复追加；子任务已完成但父回执尚未交付时，只补交付，不重跑子任务。

MVP 的显式 UI 操作先限制在父 Task 现有可恢复的 `waiting-steer/blocked` 状态，复用 [`resume_task`](../src/facta/server/app.py#L2468) 的调度入口。父 Task `completed/cancelled` 不允许重开；`failed → queued` 是否开放须单独裁定，不能顺手扩大现有状态机。

### 7.3 防双起与重放

- per-`subtask_id` 锁内比较 `status + expected_attempt + active_run_id`，再原子保存；
- Task `sched_lock`、RunStore 的同会话单 active Run 与全局准入继续生效；
- 相同 `operation_id` 重放返回同一恢复结果；不同 operation 在已有恢复进行时返回 409；
- 子事件使用 `(subtask_id, attempt, run_id, seq)` 去重；恢复时只转发新事件，历史通过下钻读取，不向父流整段重播；
- 计费归新 Run / 当前 attempt，禁止回写旧 interrupted Run 的 usage；Task 总账仍按现有 `billing_add` 累加。

## 8. 安全、预算与隐私边界

1. 首版只读不等于“零风险”：敏感文件读取、网络检索仍按现有工具授权、工作区围栏与审计执行。
2. 子 Session 含任务书和工具结果，继承父 Task 的可见性；不得进入普通会话清单、全局搜索或共享记忆。
3. 恢复的 `max_rounds` 是同一 attempt 的总预算，不能因多次重启归零；需持久化 `rounds_used` 或等价游标。
4. 新 attempt 也不能无限续命；父 Task 的续跑次数、成本、墙钟保险丝和人工介入上限仍然有效。
5. 取消父 Task 必须叫停当前子任务并落 `cancelled`；重启不得把取消改成 interrupted 后续跑。
6. R1 trace 增加 `subtask_id / batch_id / attempt / parent_tool_call_id`，但不记录完整 Prompt 和敏感工具参数。
7. 崩溃恢复只保证进程级语义；若产品要承诺断电 durability，需另定 fsync、磁盘故障与备份标准，不在本 MVP 偷换概念。

## 9. 验收矩阵

以下均为必须自动化或可重复执行的验收，不以一次手工演示替代：

| 场景 | 必须观察到的结果 |
|---|---|
| 初始模型调用前 `kill -9` | 记录与初始 Session 存在；恢复不重复 user 任务书，不产生旧模型调用假象 |
| tool intent 已落、结果未落后被杀 | 只读工具按 heal 提示决定是否重做；attempt 不增加，旧 intent 保留 |
| tool result 已落、Session 尚未带上时被杀 | heal 原样回注结果，不重复执行该工具 |
| 多子任务中仅一个被中断 | completed 兄弟零新增模型/工具调用，仅指定子任务续跑 |
| 一个 failed，其余 completed | 仅指定 failed 创建新 attempt；兄弟结果和 ordinal 不变 |
| completed/cancelled 上调用 retry | 409 或明确拒绝，无执行、无新账单 |
| 重复 resume / retry 请求 | 同 operation 幂等返回；不同并发 operation 最多一个获得执行权 |
| 恢复过程中再次 `kill -9` | 仍保持同一 interrupted attempt 的连续证据，不截断旧 ledger，不重复已回注结果 |
| 父回执已生成、Task 请求尚未清理时崩溃 | 重启只补状态或复用回执，不重复执行、不重复追加同 operation 回执 |
| 父 Task 取消 / 保险丝熔断 | 子任务遵循取消与预算，不因重启恢复绕过 |
| 持久化初始化失败 | 首次模型调用数为 0，父侧明确 `durable_unavailable`，无静默内存执行 |
| 敏感子 Session 检查 | 不出现在普通会话清单；仅通过父 Task 授权下钻 |
| 事件与账单 | 原始工具事实先落子账本再外发；历史事件不重复，恢复用量只归新 Run |
| 兼容性 | 普通 chat / CLI、`spawn_step`、worktree 与非 durable 路径回归行为不变 |

测试应能控制故障点，不用真实模型碰运气；另保留至少一次真实模型端到端恢复演练。

## 10. 小步交付顺序

### PR 1：持久记录与只读执行

- SubtaskRecord / Store、私有 Session、严格 CheckpointWriter、raw event 分流；
- 只保证正常 fan-out 行为兼容和现场可读取，不宣称已经能自动恢复；
- 初始化故障、Session 隐私、attempt 账本不覆盖测试先行。

### PR 2：启动 reconcile 与父 Run 接管

- reconcile 幂等；Recovery Adapter 接在父 heal 之前；
- 完成 killed barrier 的新 Run 聚合，completed 兄弟不重跑；
- 旧 Run 状态、预算、取消和账单归属验收。

### PR 3：单任务 resume / retry

- 结构化 recovery_request、per-ID CAS/锁、operation 幂等；
- failed 新 attempt 与 interrupted 原 attempt 分流；
- UI 只展示真实状态和可用动作，不把“可恢复”写成“已恢复”。

### PR 4：浏览器证据与对照评测

- 展示子任务状态、attempt、所属 Run、错误、结果与恢复操作；
- 执行 kill、重复点击、兄弟不重跑、取消和持久化故障场景；
- 保存事件、trace、费用与人工操作证据，再决定是否扩大范围。

每个 PR 都应独立可回滚；不要把 PR 1 的“有落盘文件”提前宣称为完整 Durable Subtask。

## 11. 对照评测与继续深入的门禁

同一批只读研究/审查任务、同一模型与预算下比较：

| 方案 | 要回答的问题 |
|---|---|
| 单 Agent 串行 | 并行是否真带来质量或墙钟收益 |
| 当前 fan-out | 正常路径基线，以及故障后整批重试的代价 |
| Durable Subtask | 恢复成功率、重复调用降低和人工接管是否改善 |

至少记录：任务完成率、硬断言通过率、恢复成功率、重复模型/工具调用数、输入输出 Token、费用、总墙钟、恢复耗时、人工介入次数、错误归因和敏感副作用。

继续投入 DAG / 更复杂编排的触发信号应是：

- 多个真实任务存在明确依赖关系，map/join 已无法表达；
- Durable Subtask 的对照数据证明恢复与定向重试有实际收益；
- 新需求能说明为何不能由现有 Plan + fan-out + Task 续跑表达。

如果主要失败来自上下文质量、工具可靠性或验收证据，应先修对应层，而不是用更复杂图结构掩盖根因。

## 12. 给研发 Agent 的开工检查单

- [ ] 已基于最新主线复核本提案，删除已被并行研发解决的观察。
- [ ] 三项 P0 与 R1 观测优先级未被本提案挤占。
- [ ] 本次只选择一个小步 PR，没有夹带 DAG、worktree 或写入恢复。
- [ ] 明确定义 Subtask 状态机、attempt、owner Run 和 operation 幂等。
- [ ] raw event 先进入子 Checkpoint，再以 `sub.*` 转发父 Run。
- [ ] interrupted 恢复不截断旧 attempt 账本；failed retry 不覆盖旧证据。
- [ ] 旧父 Run 保持 interrupted，恢复执行与计费归新父 Run。
- [ ] 已完成兄弟、失败兄弟和取消兄弟不会被隐式重跑。
- [ ] 初始化和关键写盘失败不会静默降级为“假 durable”。
- [ ] 重启、重复请求、并发恢复、再次崩溃、取消和预算耗尽均有验收。
- [ ] 子 Session 不进入普通会话清单，trace 不复制敏感正文。
- [ ] 对照评测同时报告完成率、恢复、成本、时延和人工介入。

**交接结论：先把现有 fan-out 做成“每个子任务都有现场、恢复有 Run 归属、失败能单点重试”的最小闭环；用数据证明价值后，再决定是否值得继续深入复杂 Subagents 编排。**
