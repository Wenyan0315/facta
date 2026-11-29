# Facta 2.0 复审修复 Spec（P0×3 + P1 + P2）

> 状态=待评审 · 2026-11-29 · 依据：[复审记录与修复清单](m5-follow-up-review-2026-11-29.md)（核验提交 `fb72c37`）· 关联：[产物合入 Spec](p0-spec-artifact-merge.md) · [审批 Spec](p1-spec-approval-recovery.md) · [预算 Spec](p1-spec-billing-budget.md) · [试用手册](m5-trial-runbook.md)

一句话：复审在隔离副本用四个独立用例复现了三处 P0（丢弃误删独立分支、旧预览合入新内容、旧通过结果记到新候选）和一处 P1（fan-out 越过预算闸），先修复才能开放真实仓库写入与合入试用。本文是修复的行为契约；对复审未定细节给出推荐并注明理由。

## 一、P0-1 丢弃只处置本任务产物（分支归属）

### 现状（已复现根因）

[_discard_sandbox](../src/facta/server/app.py#L1398) 在元数据冲突现场会把**实际检出分支一并 `branch -D`**（「显式裁决」语义是错的）：worktree 里切出独立分支并提交后，记录分支名未变 → 元数据冲突，但发起丢弃仍返回 `discarded`，独立分支连同提交被删。自动清理（worker 收口）与清理重试路径同样只信记录不核对 Git 元数据。

### 行为契约

1. **归属校验双重化**：任何删除动作（丢弃、自动清理、清理重试）的前置 = 持久记录（task.worktree / task.worktree_branch / 绑定 repo_root）与 Git 元数据（`_checked_out_branch`、`_branch_exists`、worktree 归属）**一致**。校验函数收口一处（`_sandbox_owned(task, binding, wt) -> str`，返回空=归属确认，非空=冲突原因）。
2. **不一致 = 保留现场 + 明确冲突**：`_discard_sandbox` 不得删除任何东西；settle 的 discard（含 discard 重试）返回 `status="conflict"`，detail 列出「记录分支 X / 实际检出分支 Y」，worktree 目录、记录分支、独立分支、其提交全部保留。重复调用返回同一 conflict（幂等一致）。
3. **删除面收窄**：归属确认后，丢弃只删 **worktree 目录 + 记录分支**（task.worktree_branch）。**任何情况下不得删除非记录分支**——现 [L1404-1405](../src/facta/server/app.py#L1404) 的「实际检出分支一并删」整段废除。
4. **自动清理与清理重试同规**：`_task_sandbox_closeout` 的空沙箱清理、merged 后清理重试同样先过归属校验；冲突 → 不清、报「现场保留待人工裁决」，不静默删。
5. 归属明确的任务丢弃照常零残留；元数据冲突的任务在任务卡持续呈现冲突（既有 blocked 呈现沿用）。

### 验收（回归 R1-R3）

- R1 冲突场景：worktree 切独立分支并提交 → 丢弃返回 conflict；独立分支引用、提交、worktree 内容全保留；记录分支也保留。
- R2 归属明确的丢弃正常零残留；重复丢弃返回一致结果（幂等）。
- R3 自动清理/清理重试在归属冲突时不清、不删、如实报。

## 二、P0-2 候选指纹绑定真实内容与目标版本

### 现状（已复现根因）

[_candidate_of](../src/facta/server/app.py#L1186) 指纹 = sha256(`status --porcelain` + `git diff`)：`git diff` 只看未暂存段且**不含未跟踪文件内容**——改未跟踪文件内容、替换已暂存内容都不改变指纹；目标分支版本根本不进指纹。旧预览的 candidate 因此仍能合入改动后的内容。预览接口四段主要返回状态/提交记录/diff 统计，未展示实际改动。

### 行为契约

1. **指纹覆盖最终可合入内容**：`_candidate_of(wt, binding)` 重做，指纹 = sha256 逐段喂：
   - HEAD 全 SHA（已提交段，①）；
   - `git diff HEAD` 全文（暂存+未暂存段内容，②③）；
   - 未跟踪文件**内容**：`git ls-files --others --exclude-standard` 逐文件按「路径 + 内容 sha256」入指纹（④；文件大时对内容取 sha256，不吞整文）；
   - **目标分支头**：绑定任务加 `refs/heads/<target_branch>` 头 SHA（目标移动即换指纹）；无绑定任务不加。
   - 全空 = `clean`（语义沿用）。
2. **预览展示实际改动**：GET `/api/tasks/{id}/worktree` 的 segments 从统计升级为实际改动内容——committed 段 `git diff <baseline>...HEAD` 全文、staged/unstaged 段 `git diff --cached` / `git diff` 全文、untracked 段文件清单+内容预览。单段超限截断并标注（沿 `_brief` 指针化纪律，上限 20000 字符/段），防大 diff 爆 UI。
3. **处置核验用户确认的版本**：
   - **merge / merge_direct 必须携带 body_candidate**（确认版本入口）；缺省 → 409「请先获取预览并确认版本」。迁移行为：前端自 P0 起已带 candidate（[TaskCard.jsx](../frontend/src/tasks/TaskCard.jsx) 零改动）；旧 API 调用方（脚本/测试）改先 GET 预览拿 candidate——既有测试同步迁移，不断言弱化。
   - [_preview_check](../src/facta/server/app.py#L1335) 判据升级：body_candidate ≠ 当前实时候选（指纹级，含目标分支移动）→ 409「候选内容或目标已变化，请重新生成预览并确认」；既有「验证记录绑定候选」判据保留。
4. 候选变化、目标移动后的旧预览一律拒合入；新预览批准后实际合入内容与预览一致。

### 验收（回归 R4-R6）

- R4 同名未跟踪文件改内容 / R5 替换已暂存内容 / R6 目标分支前进——旧 candidate 的 merge 请求均 409，目标与候选保持可用；重新获取预览并批准后，合入内容与新预览一致（内容级断言）。

## 三、P0-3 结果回填仅限同一操作 ID

### 现状（已复现根因）

[_AutoApplyRegistry.execute](../src/facta/server/app.py#L782) 按 (tool, arguments, target) 指纹拦截**所有**工具调用，`auto_apply`（[L676](../src/facta/server/app.py#L676)）把已决项的旧 `result` 直接回注——同参新调用不执行就返回旧退出码，[_verify_track](../src/facta/server/app.py#L912) 又把这个假结果登记到**新候选**上。审批裁决、执行结果、验证证据三者被揉在一条记录里。

### 行为契约

1. **新发起的调用一律真实执行**：删除 execute 的结果短路（`auto_apply` 的结果回注废除）。工具调用不因参数指纹命中而跳过执行。
2. **裁决复用收窄到同一持久操作 ID**：
   - 同一 ApprovalItem（同 ID）的重复裁决请求 → 原裁决（幂等，P1 spec 2.2 不变）；`_reuse_pending` 同 ID 项重启后重新呈现（不变）。
   - **同参数新操作（新 ID）不再自动套用裁决**——新建审批项、真弹窗、真执行。这是对 P1 spec 2.5「同参自动套用原裁决」的**收窄修订**（复审校正）：参数指纹无法区分「同一操作」与「同参新操作」（文件已变化场景），操作身份必须由持久操作 ID 承载。
3. **结果回填仅限同 ID 恢复**：恢复流程（resume/reconcile）中，同一操作 ID 的持久项已有已知结果 → 回填到验证证据（`source="restored"`），**不重跑工具**；已批准但结果未知 → `source="unknown"`（unknown_result 既有语义）；新执行 → `source="executed"` + 执行时候选。
4. **验证证据独立记录**（[_verification](../src/facta/server/app.py#L912) 载荷扩展）：`{name, result, time, candidate, source, approval_id}`——source ∈ executed/restored/unknown；approval_id 锚定操作 ID（无审批链的直接执行=空串）。结果、裁决、证据三处各存各的，`record_result` 只回填到**该 ID 的项**。
5. 回填不得跨 ID、不得跨候选：恢复回填的证据必须携带该操作执行时的候选（项记录里存执行时 candidate，`record_result` 增此参数）。

### 验收（回归 R7-R9）

- R7 「首次检查通过 → 改坏文件 → 同参重跑」：第二次真实执行并记录 failed（两条 source=executed，候选各异）。
- R8 反向「先失败 → 修复 → 同参重跑」：第二次真实执行记录 passed。
- R9 重启恢复同一已完成操作（同 ID）：原结果按 ID 可查、回填证据 source=restored、工具执行计数保持 1（不重跑）；跨 ID 同参不得回填。

## 四、P1 fan-out 与并行工具继承预算闸

### 现状（已复现根因）

fan-out 线程入口（[spawn.py `_one`](../src/facta/tools/spawn.py#L426)）只转录了归因（attribution），**预算闸（budget_scope）是 contextvar、线程边界丢默认放行**——父任务预算耗尽，子任务照样发下游调用。[executor._run_parallel](../src/facta/orchestrator/executor.py#L92) 的并行工具执行同理。

### 行为契约

1. **双注入**：并行执行入口（fan-out `_one`、executor `_run_parallel` 的 worker）在**提交时**捕获 `current_attribution()` 与当前预算闸（`current_budget_guard()`——telemetry 增此读数器），线程内 `attribution(*attr)` + `budget_scope(guard)` 成对注入。捕获在提交侧（父线程），注入在执行侧（子线程）。
2. 预算闸覆盖所有实际付费调用点（网关发起前判据不变）；嵌套分派（fan-out 内 spawn、spawn 内 spawn）被禁单挡住，无需额外转录。
3. 账单归因不受影响（已有的 attribution 转录沿用）。

### 验收（回归 R10-R11）

- R10 父任务预算耗尽后派发 fan-out 子任务：下游模型请求数 = 0，子任务结果如实回「预算耗尽」。
- R11 额度充足：子任务正常执行，账单归到对应 (task_id, run_id)。

## 五、P2 试用手册引用与版本固定

1. **引用文档入库**：把 `docs/m5-external-review.md`、`docs/m5-task-delivery-plan.md`、`docs/m5-follow-up-review-2026-11-29.md`、`docs/m5-ux-and-skill-management-plan-2026-11-29.md` 提交入库（干净克隆链接可开）；[试用手册](m5-trial-runbook.md)引用不动。
2. **记录表加 SHA 栏**：稳定版提交 SHA、新版提交 SHA、试用目标仓库基线 SHA 三栏必填。

## 六、测试与端到端验收

- 回归 R1-R11 落 `tests/test_artifact_merge.py`（R1-R6）、`tests/test_approval_flow.py`（R7-R9）、`tests/test_billing_budget.py`/`tests/test_parallel_spawn.py`（R10-R11）。既有断言按本 spec 语义校正（不弱化），在提交报告列清单。
- **一条任务面板端到端验收（评审要求三项 P0 合并）**：临时仓 → 委派修失败测试 → 切独立分支制造归属冲突（丢弃被拒、现场保留）→ 重新归属后走预览（改内容使旧预览失效）→ 检查通过后改坏重跑（真实失败）→ 新预览批准合入（内容与预览一致）。落 `tests/test_review_fixes_e2e.py`，编号 E-R1。
- 三门（ruff/mypy/pytest）全绿；test_mcp_* 本地代理 502 环境红以 CI 为准（既有惯例）。

## 七、实施顺序

1. **P0-1 归属校验**（`_sandbox_owned` 收口 + `_discard_sandbox` 删「实际分支一并删」+ 清理路径同规）。测试 R1-R3。
2. **P0-2 指纹与预览**（`_candidate_of` 内容级重做 + segments 真 diff + merge 必带 candidate + `_preview_check` 升级）。测试 R4-R6。
3. **P0-3 结果复用收窄**（删 execute 短路 + 裁决复用收窄 + source/approval_id + 同 ID 回填）。测试 R7-R9。
4. **P1 预算闸双注入**（telemetry `current_budget_guard` + spawn/executor 注入）。测试 R10-R11。
5. **P2 手册与 SHA**（入库四文档 + 记录表 SHA 栏）。
6. **端到端 E-R1** + 全矩阵收口。

每步一个 PR 可收口；1-3 合一条端到端验收（评审接手顺序 ②）。

## 八、设计分歧与推荐

1. **同参新操作是否复用裁决** → 推荐不复用（同 ID 才复用）。参数指纹分不清「同一操作」与「同参新操作」（文件变化场景即本次缺陷），操作身份由持久 ID 承载；代价是同参操作多一次确认点击，换审计与结果的真实性。
2. **merge 缺 candidate 的兼容行为** → 推荐直接 409 要求确认版本，不做「隐式预览放行」。隐式放行 = 用户确认的不是合入的，正是 P0-2 的病根；旧调用方迁移成本（先 GET 预览）极低。
3. **指纹目标版本的纳入方式** → 推荐直接进 candidate 指纹（而非仅比对 baseline）：一处比较同时覆盖内容与目标漂移，`_preview_check` 现有「body_candidate ≠ 当前」一条判据就够，不再叠补丁。
4. **丢弃在归属冲突下的返回形态** → 推荐 settle `status="conflict"`（沿合入四态词汇）而非 4xx 报错：冲突是可处置的事实态，幂等重放返回同一结果，前端按「可重试/待人工」呈现。
