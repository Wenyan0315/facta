# Durable Subtask 复审记录与后续修复清单

复审日期为 2026 年 11 月 29 日。核验基线为 `3d167bb`（R5 PR4a）；其后 `c5359b3` 只增加验收契约展示，未改动本文涉及的恢复实现。本文是**外部复审记录，不是 ADR，也不代表修复或验收已经完成**。

关联文档：[MVP 提案](durable-subtask-mvp-proposal.md) · [PR1 Spec](p1-spec-durable-subtask.md) · [PR2 Spec](p1-spec-durable-recovery.md) · [PR3 Spec](p1-spec-durable-retry.md) · [PR4 Spec](p1-spec-durable-ui-evidence.md)

## 结论

**R5 暂不签收。** PR1 的持久子任务记录与 PR2 的启动 Reconcile 主体能力成立；PR3 的单任务恢复和 PR4a 的界面展示仍有阻断项；未看到 PR4b 所要求的真实 kill、浏览器证据与三臂对照结果，不能把“代码已合并”写成“Durable 已验收”。

建议按下列顺序推进：

1. 先修恢复回执的崩溃丢失窗口；
2. 再修 retry 同 operation 重放的幂等顺序；
3. 修正恢复排队状态与最近 Run 的展示真值；
4. 补齐轮次预算、事件字段和 PR4b 证据；
5. 上述阻断项及真实演练通过后，再决定是否扩大 fan-out 的默认使用范围。

## 已核验的测试证据

在隔离副本中：

- Durable 定向测试 **37/37 通过**；
- 相关文件 Ruff 检查通过；
- mypy 检查 **70 个源码文件通过**；
- 两次全套测试均为 **1211 通过、7 跳过、1 失败**，但失败项不同，且各自单跑通过：
  - `test_e1_full_chain_fix_verify_merge` 首次受审查副本 `.venv` 路径差异影响，修正后通过；
  - `test_b10_binding_invalid_blocks_and_reports` 第二次停在 `queued`，单跑通过，表现为时序不稳定。

因此目前只能写“定向测试通过，全套存在一个非稳定失败”，**不能写“全套稳定全绿”**。独立探针还复现了下述三个阻断问题；探针只用于证明现状，研发回归测试必须改为断言修复后的结果。

## P0：恢复请求已清除，但父 Agent 尚未收到回执

### 现象与原因

`_consume_recovery` 先把 `task.recovery_request = None` 落盘，随后才到主 Agent 的 `run_turn` 消费恢复回执。如果进程死在两者之间，父 Task 中已经没有恢复请求，父 Session 也没有回执，重启后无法自动补交付。

独立探针实际观察到：`recovery_request=None (persisted)`，同时 `parent_receipt_messages=0`。这意味着子任务可能已经完成恢复，但主 Agent 永远不知道结果。

### 修复要求

- 调整提交顺序：恢复回执进入父 Session 并持久化成功后，才能清除 Task 上的 recovery request；
- 同一 operation 已进入终态时，恢复流程只补交付缺失的回执，不再次执行子任务；
- 回执写入与请求清理需要明确崩溃恢复语义，不能依赖进程内的一次顺利调用；
- 保留 operation、attempt、Run 与回执之间的可核验关联。

### 必须新增的回归测试

- 在“回执尚未写入父 Session”与“回执已写、请求尚未清理”两个边界分别注入崩溃；
- 重启后父 Agent 恰好收到一次逻辑回执，不丢、不重复执行；
- 已完成兄弟子任务的 attempt、Run 和事件流不发生变化。

[清除恢复请求](../src/facta/server/app.py#L862) · [主 Agent 消费入口](../src/facta/server/app.py#L1067)

## P0：retry 的同 operation 重放不幂等

### 现象与原因

retry 先校验 `expected_attempt`，再识别同一个 `operation_id`。首次 retry 令 attempt 从 1 变为 2；客户端因超时或断线重放原请求时仍携带 `expected_attempt=1`，于是同 operation 也返回 422，而不是返回第一次操作的结果。

独立探针实际得到：`http=422`，错误为“expected_attempt 不符（当前 attempt 2）”。运行中重放同样受影响。这会破坏 PR3 所承诺的幂等恢复，也会让网络重试表现为新的状态冲突。

### 修复要求

- 对同一子任务的恢复入口，先识别原始 operation，再处理新操作的 CAS；
- 同 operation、同语义请求无论原始操作仍在运行或已经终态，都返回原操作结果；
- 同 operation 但参数或操作类型不一致时必须明确拒绝，不能复用结果；
- 不同 operation 仍执行 `expected_attempt` CAS，避免旧客户端误开新执行段。

### 必须新增的回归测试

- retry 运行中使用原 body 重放：不增加 attempt、不创建第二个 Run；
- retry 完成后使用原 body 重放：返回同一操作结果，不返回 422；
- 同 operation 改参数、不同 operation 使用旧 attempt：分别覆盖拒绝语义；
- resume 与 retry 的幂等行为保持一致。

[retry 入口与校验顺序](../src/facta/tools/spawn.py#L714)

## P0：终态仍显示“恢复已排队”，并回退展示旧 Run

### 现象与原因

终态记录会保留 `recovery_operation_id` 作为历史操作标识，但 PR4a 前端把任何非空值都解释为“恢复已排队”。因此：

- 子任务已完成后仍显示排队；
- retry 后再次失败时，历史 operation 会挡住新的重试按钮；
- 终态清空 `active_run_id` 后，界面回退展示 `origin_run_id`，把旧 Run 冒充最近执行段。

真实终态字段复现为：`status=completed`、`recovery_operation_id=非空`、`active_run_id=''`，界面却显示 `run-old`。现有 U3 测试手工构造了“completed 但仍带 active_run_id”的非真实状态，未经过真实 finalize 路径，所以没有捕获此问题。

### 修复要求

- 后端区分“待消费 operation”与“历史 operation”，建议提供语义明确的 `recovery_pending`，不要由前端猜历史 ID 是否仍有效；
- 增加 `last_run_id` 或等价持久字段，记录最近一次实际执行段；`active_run_id` 只表示当前活跃 Run；
- 前端只对真实待消费请求显示“恢复已排队”，终态操作历史放入技术详情；
- failed/interrupted 在没有真实待消费请求时始终可用，不能被历史 operation 挡住；
- 若给列表响应增加派生字段，同步更新“列表字段等于 dataclass 字段”的现有测试及 API 契约。

### 必须新增的回归测试

- 通过真实 resume/retry/finalize 路径生成 completed、failed、interrupted 记录，不再手工拼终态；
- completed 不显示排队，展示最近 Run；
- retry 后仍 failed 时可再次发起新 operation；
- 历史 operation 可追查，但不影响当前可用操作。

[子任务卡片状态推导](../frontend/src/tasks/SubtaskPanel.jsx#L47) · [PR4 展示契约](p1-spec-durable-ui-evidence.md#12-操作可用性由后端状态决定前端不得自行推断)

## P1：轮次耗尽后恢复仍多给一次模型调用

`spawn.py` 使用 `max(1, max_rounds-rounds_used)` 计算剩余预算。已用完 3 轮后恢复仍会获得 1 轮，独立探针已复现。这会把“至少执行一轮”的启动保护错误地用于恢复路径，突破原任务预算。

**修复与验收：** 剩余轮次小于等于零时，恢复必须产生零次模型调用，并进入明确的预算耗尽终态；剩余 1 轮时恰好调用一次；已有结果和事件仍需保留。不要用静默 clamp 掩盖预算状态。

[恢复轮次计算](../src/facta/tools/spawn.py#L503)

## P1：事件字段和 PR4b 证据尚未达到 Spec 口径

- PR4 Spec 声称每子任务已有带 `attempt/run_id/seq` 的 `events.jsonl`；实际事件主要只有 `type/ts` 和少量 `id/name/task`，不足以把事件稳定归属到具体 attempt 和 Run。
- `p1-spec-durable-ui-evidence.md` 仍标注“Spec 已裁定，实施待人在场”；未看到 D1–D6 的真实 kill / 浏览器证据包。
- 未看到单 Agent、普通 fan-out、Durable Subtask 三臂在同 provider、同任务集上的对照结果。

**修复与验收：** 先让持久事件包含 Spec 所需归属字段，再按 D1–D6 保存事件流、记录快照、费用耗时和人工操作记录。对照评测只陈述该批任务与模型上的观测；样本不足就明确写样本不足，不用 mock 数字替代结论。

[事件写入](../src/facta/orchestrator/subtask.py#L201) · [D1–D6 演练矩阵](p1-spec-durable-ui-evidence.md#2-pr4b演练矩阵需真实进程与浏览器) · [三臂对照](p1-spec-durable-ui-evidence.md#3-对照评测pr4b同-provider-同任务集)

## 任务视图信息架构评审与改造建议

### 原视图为什么没有表达 Agent 协同

旧 PR4a 视图本质上是 `SubtaskRecord` 的字段列表：状态、ordinal、attempt、Run、轮次和 operation 占据首层，所有子任务平铺，任务书还被截断。它能帮助熟悉实现的人排障，但普通开发者难以回答四个更基本的问题：**主 Agent 要做什么、把工作分给了谁、每项进展如何、最后带回了什么结果。**

主要问题如下：

- **关系缺席：** 平铺卡片没有表达“主 Agent 拆解 → 子 Agent 并行执行 → 结果返回主 Agent”的方向和归属。
- **信息优先级倒置：** Run ID、attempt 等技术标识比任务书和结果更显眼，用户必须先理解 Durable 实现才能读懂页面。
- **状态不等于行动：** “失败 / 中断”没有充分说明用户下一步能做什么，以及操作是否会影响兄弟任务。
- **空态缺少解释：** “本任务没有子任务”不能区分“主 Agent 独立处理”与“尚未拆分”，也没有说明拆分后会看到什么。
- **历史与当前混用：** `recovery_operation_id` 的生命周期问题不仅是后端契约问题，也直接造成排队状态和操作入口误导。

设计目标不是把技术信息全部删掉，而是采用渐进披露：**首层讲分工、进展、结果和下一步；技术详情用于需要排障的人。** 这里的“易读”目前是设计目标与浏览器技术验收结论，尚不代表已经通过真实用户可用性测试。

### 本轮已经实施的任务中心与协作视图改造

以下改动已写入 [App](../frontend/src/tasks/App.jsx)、[SubtaskPanel](../frontend/src/tasks/SubtaskPanel.jsx)、[TaskCard](../frontend/src/tasks/TaskCard.jsx)、[NewTaskForm](../frontend/src/tasks/NewTaskForm.jsx) 和 [style.css](../src/facta/server/static/style.css)，不是待办建议：

- 增加“主 Agent · 协调者”根节点，显示任务目标、主任务状态，以及拆解、协调、汇总的角色。
- 用自然语言汇总子任务数量及完成、执行、等待、待处理、取消状态，不生成没有依据的百分比。
- 按 `batch_id` 分组，以连线表达一批任务的并行 fan-out；保留 ordinal，但不把它当作主要内容。
- 子 Agent 卡片首层展示完整任务书、人类可读状态、交付摘要或失败原因；Run、operation、attempt、轮次、工具和引用数量收进“技术详情”。
- 底部明确“结果返回主 Agent”，说明汇总后由主 Agent 继续、补充分工或结束任务。
- 操作改为“继续执行”和“仅重试此项”，旁边说明只处理当前项，其他已完成子任务不会重跑；CAS、幂等键和 API 路径保持不变。
- 不再把终态的历史 `recovery_operation_id` 一律显示为排队；failed/interrupted 保留操作入口。彻底区分当前 pending 与历史 operation 仍依赖本文前述后端修复。
- 无子任务时显示“当前由主 Agent 独立处理”，并解释拆分后会出现的内容。
- 桌面双列分支、窄屏纵向分支；操作目标至少 44px，技术详情支持键盘，提供 focus-visible，并尊重 reduced-motion。
- 任务中心首屏改为“描述目标 → 查看协作 → 验收交付”：显示真实任务总览，提供全部、进行中、待处理、已完成筛选；委派表单按需展开，不再让 ADR、Run 存储等工程概念占据首屏。
- 任务卡首层直接回答“目标是什么、下一步是什么、协作进展如何”，并展示执行、检查、验收、合入四态。四态只展示已有记录，不把“无检查记录”或“未设置验收”包装为已通过。
- 新增批量 `GET /api/subtask-summaries`，SSE snapshot 同步携带 `subtask_summaries`。后端一次扫描按父任务聚合数量、批次、状态和更新时间；任务卡未展开即可查看摘要并直达协作区，不逐任务请求子任务接口。
- 展开后按“补充指令与审批 → Agent 协作 → 验收与产物 → 运行记录 → 技术详情与用量”渐进披露；无审批任务不再显示空审批面板，Run、账单、绑定信息继续下钻。
- Worktree 能力保留为任务级隔离执行与验收合入链路。首层使用“隔离执行 / 直接在仓库工作”等用户语言，Worktree、分支、基线和候选改动仍在技术详情中可核查；本轮没有增加自动选择策略，也没有改变后端执行语义。
- 侧栏只保留品牌和三步任务说明；移动端使用两列四态、网格任务标题和正常高度的补充指令输入框，避免首屏过长或状态徽章错位。

最终回归完成前端构建、38 项 Durable 测试、Durable 与任务接口合计 53 项测试、6 项既有真实浏览器回归、相关文件 Ruff 和 70 个源码文件的 mypy 检查。另有带混合状态的真实组件浏览器验收：375 / 768 / 1024 / 1440px 均无横向溢出；继续与重试请求中的 `expected_attempt`、`operation_id` 已核对；控制台错误、页面异常和 404 均为零。验收覆盖 completed / running / failed / interrupted、历史 operation、空审批隐藏、任务筛选、摘要直达协作、技术详情和账单。

### 后续界面建议（尚未实施）

1. **增加人类可读的活动时间线。** 将“任务拆分、子任务开始、子任务完成、结果回收、等待人工”组织成简短事件，而不是直接暴露工具 JSON。该建议依赖 PR4b 先补齐 attempt / run_id / seq 等持久事件字段；没有事件真值时不补造时间线。
2. **只在后端存在依赖语义时绘制依赖。** 当前视图按 batch 表达并行关系即可。未来若支持顺序批次或条件依赖，再增加“等待上一批”等明确标识；不要为了看起来像高级编排而虚构 DAG、汇报层级或 Agent 人设。
3. **改善在飞刷新与反馈。** SSE / 轮询更新时保持用户展开的技术详情、滚动位置和操作反馈；请求失败应在对应子任务附近给出原因，并允许用户读取新状态后主动继续，不自动重复提交写操作。
4. **为 Worktree 增加可信的自动推荐，而不是新增理解负担。** 并行修改同仓、跨文件实现和需要独立验收的任务推荐隔离执行；只读分析、文档问答和单个小任务可直接执行。推荐必须由后端真实执行模式、仓库状态和任务能力驱动，允许高级用户覆盖，不能由前端猜状态或静默切换。隔离执行也不能替代基线一致性、合入冲突与清理失败处理。
5. **做一次小型可用性测试。** 找 3–5 名不了解 Facta 内部实现的开发者，在不讲解的情况下完成三个任务：指出当前有哪些子 Agent、定位一个失败项并只重试它、说明结果返回给谁。记录完成率、误点和理解偏差，再决定是否需要进一步减少术语。不要把本轮浏览器自动化验收写成“已验证普通用户易懂”。

### 界面方向明确不做

- 不引入通用 DAG 编辑器、重型图形库或只有装饰作用的组织架构图。
- 不用虚假百分比、自动变绿、虚构依赖或“已恢复”文案制造确定感。
- 不为了简化而删除排障信息；技术字段应可展开、可复制、与 API 真值一致。
- 本轮不继续加入活动时间线或复杂编排。先观察任务中心的实际使用，再以真实事件字段和用户反馈推进后续迭代。

## 研发 Agent 接手检查单

- [ ] 为两个回执持久化边界补崩溃测试，再调整回执与请求清理顺序。
- [ ] 为 retry 运行中/完成后的同 operation 重放补 API 测试，再调整幂等与 CAS 顺序。
- [ ] 用真实 finalize 路径替换 U3 的非真实手工状态，明确 `recovery_pending` 与最近 Run 真值。
- [ ] 修复耗尽预算的恢复路径，断言零模型调用。
- [ ] 补齐事件归属字段，并更新 PR4 Spec 中与实现不符的“现状盘点”。
- [ ] 依次执行 D1、D2，再完成 D3–D6；保留可复查证据，不只写“人工已测”。
- [ ] 完成三臂对照后重新申请 R5 验收；在证据齐全前，不扩大 Durable fan-out 默认范围。
- [ ] 最后重跑 Durable 定向测试、全套 pytest、Ruff、mypy 与真实浏览器验收；全套若仍有不稳定项，应单独记录，不能忽略。
