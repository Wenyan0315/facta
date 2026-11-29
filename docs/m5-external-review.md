# Facta M5 外部评审与发布建议

评审日期为 2026 年 11 月 28 日。建议沿用已发布的 `v2.0.0`（`e696e21`）作为稳定版。M5 worktree 接线已随 PR #77 合入 `main`（`c7aa237`），其 Git 文件树与实测提交 `0ffad17` 一致。后续稳定发布前优先解决默认工作区绑定和产物收口问题。M5 的验收主线是从选定项目到人审交付的完整流程。 [GitHub Release](https://github.com/Wenyan0315/facta/releases/tag/v2.0.0) · [M5 路线草稿](m5-roadmap-draft.md) · [研发落地计划](m5-task-delivery-plan.md)

## 9 月底基线与 2.0 发布判断

以 9 月 30 日的 `96cae41` 近似代表首次公开版本，包版本为 `0.9.0`。9 月底架构图已画出 ReAct、计划人审和状态回写、子 Agent 并行派发和可选 worktree、工具边界恢复、RAG 和 MCP。记忆面板已展示跨会话固化的三类项目记忆和独立的用户级记忆。9 月底与 `v2.0.0` 的架构图和记忆截图在 Git 中分别是同一份文件。 [9 月底架构图](https://github.com/Wenyan0315/facta/blob/96cae41/docs/assets/architecture.png) · [9 月底记忆面板](https://github.com/Wenyan0315/facta/blob/96cae41/docs/assets/screenshots/memory.png) · [9 月底 README](https://github.com/Wenyan0315/facta/blob/96cae41/README.md)

9 月页面已有任务视图，展示本次服务进程中的 Run 记录。旧 `POST /api/runs` 已异步返回，服务也支持 Run 级确认和取消。11 月的实质变化是新增持久 `Task`，把同一目标下的多个 Run 管在一起。这让用户能从任务页直接委派，通过队列调度，运行中纠偏，在任务挂起后从同一会话启动下一轮。多项目登记和记忆读写分流建在已有记忆上，Markdown 技能和 VS Code 入口让这套流程更容易复用。 [9 月底任务视图](https://github.com/Wenyan0315/facta/blob/96cae41/docs/assets/screenshots/tasks.png) · [9 月底 Run 实现](https://github.com/Wenyan0315/facta/blob/96cae41/src/facta/server/app.py#L266) · [2.0 任务面板](https://github.com/Wenyan0315/facta/blob/e696e21/docs/assets/screenshots/tasks.jpg) · [ADR 115](decisions/115-m1-controllable-long-tasks.md) · [ADR 116](decisions/116-m2-bounding-and-skills.md)

按用户能完成的工作来衡量，这一版最适合定位为长任务委派的首个稳定产品版本。若回到发布前选正式版本号，`1.0` 更贴切。现有 `v2.0.0` 可沿原标签维护，对外重点讲「新增可持续委派的后台任务，支持排队、纠偏和恢复」。下一次主版本的候选验收，是让外部用户在真实项目上独立完成委派、暂停后恢复、审查验证结果及合入。 [M4 真机验收](../m4-acceptance-report.md)

GitHub 已于 11 月 28 日发布 `v2.0.0`，并附带 VSIX。稳定版仍有 M4 记录的 O1 边界：无技能任务的文件和终端以 Facta 工作区为锚，指定的项目路径用于记忆归属。建议在稳定版文档和任务创建界面直接说明该行为，并优先修正项目选择与执行目录的落差。已有的发布标签保留原提交。兼容修复进 2.0.x，新增的默认隔离和交付流程通过下列验收后再作为后续功能版发布。 [M4 的 O1 记录](../m4-acceptance-report.md#发现的异常与处置) · [GitHub Release](https://github.com/Wenyan0315/facta/releases/tag/v2.0.0) · [语义化版本](https://semver.org/)

本轮使用 Python 3.14 在两个独立快照中运行 pytest。发布标签为 **1024 通过、7 跳过**，M5 分支为 **1038 通过、7 跳过**。上一轮发现的测试导入和新增字段断言问题已在分支修复。下面标为复现的行为使用脚本模型、模拟账单或临时 Git 仓库验证。

## P0 工作区绑定和产物收口

### 固定仓库、分支和基线

**已复现。** 提交无技能任务时选择仓库 A，worktree 从 Facta 工作仓 B 建立。合入接口返回成功后，新文件只出现在 B。另一次验证中，父任务已重绑到 worktree，子 Agent 仍通过原注册表把文件写到原工作区。

建议在创建任务时保存经过校验的仓库根、目标分支和基线提交，执行、恢复、子任务和合入共同使用这份绑定。界面显示实际工作区和目标分支。若绑定的分支已移动或工作区发生变化，重新核验预览对应的目标。 [任务 worktree 创建](../src/facta/server/app.py#L730) · [worktree 工具重绑](../src/facta/tools/worktree.py#L82) · [子 Agent 工具注册](../src/facta/tools/spawn.py#L257)

### 保留已提交产物并隔离合并冲突

**已复现。** worktree 比基线多一个提交且工作区干净时，改动检查返回空，任务收口删除 worktree 和分支。目标分支有冲突时，合入失败后 worktree 被清理，目标工作区保留冲突和 `MERGE_HEAD`。

建议把已提交、暂存、未暂存和未跟踪改动纳入产物检查。在临时工作区验证合并，冲突时保留产物入口和原目标工作区状态。现有合并与丢弃按钮可以沿用，合并前补充完整 diff、目标分支和测试结果。收口返回结构化的成功、冲突或失败状态。 [改动检查和合并](../src/facta/tools/worktree.py#L108) · [任务收口接口](../src/facta/server/app.py#L1521) · [任务卡](../frontend/src/tasks/TaskCard.jsx#L235)

## P1 审批、续传和预算

- **审批绑定具体操作。** 源码审阅显示，审批接口以 `run_id` 定位当前等待项，收一个布尔值。旧弹窗的重复请求可能落到该 Run 的后一项审批，等待中的 worker 继续占槽。建议持久化审批项，绑定操作 ID、参数和目标。按同一 ID 幂等裁决，等待时释放执行槽，重启后恢复原审批项。 [审批接口](../src/facta/server/app.py#L1217) · [审批等待](../src/facta/server/run_store.py#L227) · [LangGraph Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)
- **重启后恢复任务推送。** 已复现。客户端带旧游标 `300` 连到序号为 `1` 的新总线，首帧是心跳，快照和新增事件都未送达。前端的重连拉取和定时轮询仍能更新列表。建议以总线启动代号及序号组成游标，遇到旧代号或超前游标时发送全量快照。 [续传判定](../src/facta/server/run_store.py#L468) · [前端兜底](../frontend/src/tasks/App.jsx#L75)
- **按任务记录模型花费。** 模拟复现中，两笔合计 `0.04` 的调用被两个重叠 Run 各记为 `0.04`。成本熔断读取这份任务账单，进行中的 Run 也要到收尾才入账。建议在现有模型网关按 `task_id` 和 `run_id` 逐笔归因，任务执行中即可读取预算消耗。 [Run 分账](../src/facta/server/app.py#L437) · [预算判定](../src/facta/orchestrator/task.py#L296)

## 外部参考与 M5 验收

- Codex 把工作区、纠偏和 diff 审查串在一起。Facta 可以从同一张任务卡显示真实仓库和分支，并打开产物、证据和接管动作。Claude Code 的细粒度权限由运行时执行，可借鉴到父子 Agent 共享的权限校验。 [Codex 工作流](https://developers.openai.com/blog/mastering-codex-remote-for-engineering) · [Claude Code 权限](https://code.claude.com/docs/en/permissions)
- Cursor 按任务隔离环境并保存产物，GitHub Copilot 通过草稿 PR 交付变更并由人合并。Facta 可以在本地用分支、diff 和验证结果提供同样可审查的交付。 [Cursor 执行隔离](https://prod.cursor.com/docs/cloud-agent/security) · [GitHub Copilot 合并控制](https://docs.github.com/en/copilot/concepts/security-governance-and-network-settings/risks-and-mitigations)
- Anthropic 的长任务实验用结构化验收条件和独立验证检查实际运行结果。Facta 可以沿用现有评测框架，把测试通过、证据保存和产物可见纳入完成判据。当前无计划任务在正常返回后一轮即可完成，建议用真实任务和同模型对照衡量新增验证的收益。 [任务完成判据](../src/facta/orchestrator/task.py#L332) · [Anthropic 长任务实验](https://www.anthropic.com/research/harness-design-long-running-apps)

建议用「修复一个失败测试并交付改动」作为第一条端到端验收。固定同一模型，在独立临时仓库运行下列场景。

1. 正常委派后，从任务卡打开 diff、验证结果和固定的合入目标。
2. 两个仓库同时执行，父子 Agent 的文件改动均留在各自任务 worktree。
3. worktree 已提交且工作区干净时，任务仍交付产物。目标分支有冲突时，原工作区状态保持可用，候选分支仍可审查和重试。
4. 审批中重启后恢复同一操作。旧审批请求重复投递时，后一项不受影响。旧推送游标立即获得新快照。

## 并行执行与工具结果治理

以下复现基于 Facta 的 `5ec3931`。下一步优先验证个人用户能否在自己的仓库完成委派、检查和合入。

1. **在运行时约束并行工具。** 新 fan-out 已有独立上下文和逐项聚合。在隔离副本中，省略工具列表时，fan-out 执行了标记为非只读的内存测试桩。Spec 1 应将默认与显式请求的列表都限制为父任务允许的只读工具，并验证并行子任务继承正确的工作区。扩展并行时，用子任务 ID 关联结果，覆盖组级并发上限、排队取消和单项失败后保留其他结果。 [Facta fan-out](../src/facta/tools/spawn.py#L277)
2. **在任务卡展示实际验证范围。** 分别显示运行状态、检查结果与合入状态。子任务汇总应说明哪些检查通过、失败、跳过或尚未覆盖，并将实际验证证据关联到待审版本。 [Facta 完成判据](../src/facta/orchestrator/task.py#L332)
3. **先用大结果做回归。** 合成工具返回 10 万字符后，下一轮模型输入、会话原文、工具事件和 checkpoint 各保留了 10 万字符，审计保留了 101 字符。用超长测试日志、结构化 MCP 结果和恢复场景验证窗口压力与回放体积。若达到 M5 条件件的触发信号，先试本地全文存储，向各消费者提供有界预览和任务归属引用，支持按需分页及重启后恢复。 [工具结果回填](../src/facta/orchestrator/executor.py#L153) · [审计裁剪](../src/facta/core/audit.py#L48) · [Checkpoint](../src/facta/orchestrator/checkpoint.py#L154)
4. **按完整请求验证上下文预算。** Facta 的滚动摘要已有轮次边界和原文回查，当前主要按窗口外积压条数触发。测试应计入实际发送的消息、system/skill 提示及工具 schema，检查摘要后是否低于模型窗口，同时观察当前轮是否重复调用工具。 [滚动摘要](../src/facta/memory/compressor.py#L180)

用固定模型和仓库基线对照同一批任务，记录完成、部分完成、失败、人工接管及耗时。本轮隔离副本的并行、任务事件、压缩与恢复相关测试共 67 条通过。 [研发落地计划](m5-task-delivery-plan.md)
