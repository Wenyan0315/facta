# Spec A · 后台任务与首次使用

> 状态=待评审 · 日期 2026-11-29 · 依据：[UX/技能管理迭代建议](m5-ux-and-skill-management-plan-2026-11-29.md) §2（含 §6 交付包 A、浏览器场景 1/2）· 关联：[Spec B · 编排和进度可见性](p2-spec-orchestration-visibility.md)（任务详情复用）· [Spec C · 技能管理界面](p2-spec-skill-management.md)（技能用途/权限展示与安装后跳转）· [P0 Spec · 任务工作区绑定](p0-spec-workspace-binding.md)

一句话：把 `/tasks` 从「实现术语面板」改成「首次使用的委派入口」——统一入口叫「后台任务」，空状态给可填的只读示例，创建表单只问三件事，任务卡首屏就能找到「该确认什么」，一次写请求只有一组决策按钮，结果与检查证据可找。

## 一、页面状态

### 1.1 入口、空状态和创建表单（UX 计划 §2.1）

- **入口与标题。** 对话页入口和 `/tasks` 页标题必须统一为「后台任务」。页首用一句话说明「把需要多步处理的工作交给 Facta，在这里看进度、确认操作和验收结果。」页面地址（`/tasks`）与现有调用入口（对话页导航、`/memory` 页动线链接）必须保留，不做地址迁移。
- **空状态。** 空状态提供一个可以填入表单的示例「检查这个项目的说明文件，给出三条改进建议，不修改文件」。点击示例**仅预填**，等待用户确认项目并启动。示例必须绑定服务端落实的只读执行方式；可用现有只读技能作为第一版的执行基础（见二、后端契约「只读示例执行」）。
- **创建表单主路径**只有四项：「要完成什么」「在哪个项目执行」「使用哪个技能（可选）」和「启动任务」。表单须说明结果可以在哪里查看。一旦选择外部技能，同步显示该技能的一句话用途和实际权限。
- **首次创建必须确认目标项目。** 明确展示当前项目名及目录。只有可靠识别到已登记的 IDE 项目时才可提议为预选，并允许修改。无匹配项目时提供「选择项目」和「添加项目」。项目无效则指明原因，**禁止静默回落到 Facta 自己的仓库**。
- **默认动作叫「通用任务」。** `goal`、`repo_root`、Run、分支 SHA、Token 和账单放到相应的详情或调试入口，不进表单主路径。表单只展示用户需要决策的权限差异。「只读检查」「可在独立工作区修改」两个权限标签**只有在后端实际强制相应边界时才能出现**；当前通用任务和指定技能的权限范围需分别核对后如实标注（通用任务 = 主 agent 全工具池，不得标「只读检查」；技能任务按档位标注，见 ADR 117 §3 授权档位）。
- **提交结果。** 提交成功后定位到新任务，显示「排队中」或「执行中」及下一步。提交失败必须保留目标、技能和项目选择，并让错误对应到可修改的输入。

### 1.2 任务卡五态与待确认事项（UX 计划 §2.2）

页面状态、主区需要回答的问题、首选动作按下表（原文照搬，不得缩水）：

| 页面状态 | 主区需要回答的问题 | 首选动作 |
| --- | --- | --- |
| 排队中 | 任务跑在哪个项目，系统正在等什么 | 查看任务，可取消排队 |
| 执行中 | 当前步骤是什么，上一个有结果的步骤是什么 | 查看进度，需要时调整方向或暂停 |
| 等你确认 | 要执行什么、影响哪个文件或工作区、批准覆盖这次操作还是本任务后续写入 | 查看并处理待确认操作 |
| 已暂停或受阻 | 停在哪里、原因、补充什么才能继续 | 补充说明并继续，或结束任务 |
| 已结束 | 交付物在哪里，哪些验证已运行，改动是否合入目标分支 | 查看结果，有改动时查看差异和检查证据 |

页面状态与 Task 状态机的映射（显示用词按上表统一，真值源仍是 Task 状态机）：queued→排队中；running→执行中；waiting-approval 派生态或存在 pending 审批项→等你确认；waiting-steer / blocked→已暂停或受阻；done / failed / cancelled→已结束。

- **卡片首屏**必须放：任务标题、当前进展、需要用户做的事。「等你确认」直接提供确认入口，无需先展开 Run。保留任务运行结果、检查结果和合入状态各自的含义（三态分列已落，PR #79；不得合并冒充）。只有证据支持的状态才能显示「检查通过」「已合入」。
- **同一待决操作只展示一组决策按钮。** 优先使用持久化审批记录（[ApprovalStore](../src/facta/server/run_store.py#L587)，PR #80 已落）。若旧确认路径（Run 级布尔确认）仍有独立用途，**仅在没有对应审批记录且确实存在待处理旧操作时**渲染。Spec 必须明确两者对应关系、加载中行为、刷新后回放、并发点击和已经处理的状态，避免加载期间闪出第二套按钮（UX 计划 §1 复现的「两套批准和拒绝按钮」问题的收口条款）。
- **审批摘要用人的语言**写清实际动作、影响和授权范围。「允许本任务后续写入」只有在后端确实采用该语义时展示（`write-auth` 首写停 + `Task.authorized_write` 置位已采用，可展示）。参数和原始工具名放在展开项。已结束和已拒绝的记录在审批历史可找回。
- **交付区**展示结果摘要与证据入口。文件改动展示文件列表、差异和候选对应的检查记录。没有文件改动的任务展示文字结果或已有产物链接。没有验证记录显示「未运行检查」。

## 二、后端契约

### 2.1 复用（契约不动）

| 端点 | 用途 | 落点 |
| --- | --- | --- |
| `POST /api/tasks` | 创建任务（goal / repo_root / target_branch / skill / authorization）；绑定三元组校验失败 400 拒建（P0 已落） | [create_task](../src/facta/server/app.py#L2183)、[CreateTaskRequest](../src/facta/server/app.py#L340) |
| `GET /api/tasks`、`GET /api/tasks/{id}` | 任务列表/单查；`_task_view` 派生 waiting-approval、exec_mode、target_moved | [_task_view](../src/facta/server/app.py#L1685) |
| `GET /api/skills` | 技能下拉数据源（字段闭集 name/authorization/budget/settle，[契约测试](../tests/test_skills_api.py#L59) 钉死） | [list_skills](../src/facta/server/app.py#L2164) |
| `GET /api/projects`、`POST /api/projects` | 项目下拉与「添加项目」 | [list_projects](../src/facta/server/app.py#L2794)、[create_project](../src/facta/server/app.py#L2798) |
| `POST /api/tasks/{id}/cancel` / `resume` | 取消排队、协作式打断、补充说明并继续 | [cancel_task](../src/facta/server/app.py#L2299)、[resume_task](../src/facta/server/app.py#L2319) |
| `GET/POST /api/tasks/{id}/worktree` | 交付区差异与收口（merge/discard/reattach/merge_direct + candidate 钉版） | [get_task_worktree](../src/facta/server/app.py#L2349)、[settle_task_worktree](../src/facta/server/app.py#L2361) |
| `GET /api/approvals`、`POST /api/approvals/{id}/decision` | 审批项列表与按项裁决（幂等；编辑生成新待审版本） | [list_approvals](../src/facta/server/app.py#L2018)、[decide_approval](../src/facta/server/app.py#L2028) |
| `POST /api/runs/{run_id}/confirm` | 旧布尔确认（仅旧事件无 approval_id 时） | [confirm](../src/facta/server/app.py#L2003) |
| `GET /api/tasks/events` | 任务级 SSE（快照 + 增量 + 断线续传） | [task_events](../src/facta/server/app.py#L2242) |

### 2.2 新增（推荐，最小面）

- **只读示例执行。** 推荐：示例任务 = 创建时 `skill=<现有只读档技能>`、`authorization=readonly`，走既有技能通道。理由：readonly 档在 [build_skill_registry](../src/facta/skills.py#L177) 里**结构性**移除写工具（`write_file`/`write_note` 不注册，`run_command` 不进池），「只读示例无法调用写入工具」由服务端保证而非界面承诺；新增「只读通用任务模式」需另动主 agent 工具池，属条件件，本轮不做。示例目标文本固定为「检查这个项目的说明文件，给出三条改进建议，不修改文件」。
- **项目预选判定。** 「可靠识别到已登记的 IDE 项目」首版判定 = IDE 上下文信箱（`GET /api/ide/context`）里的 path 能映射到某个已登记项目的 `repo_root` 前缀时提议预选；映射不到就不预选，由用户显式选择。理由：信箱是现成的 IDE 信号通道（ADR 107），不新增识别服务。
- **表单权限标注数据。** 技能的一句话用途：`GET /api/skills` 现闭集不含 description——推荐在闭集**不动**的前提下，用途文本由技能管理页（[Spec C](p2-spec-skill-management.md)）的目录端点供给，或首版以技能名 + 档位徽章呈现、用途留待 C1 目录端点接入（见六、分歧一）。**不得**为了表单扩 `GET /api/skills` 字段（契约测试固定形状，破坏即契约变更）。

### 2.3 状态机语义（不得发明新状态）

- 「等你确认」的真值 = `_task_view` 派生态 `waiting-approval`（Run 挂 L2 确认）**或**该任务存在 pending 审批项（`GET /api/approvals?task_id=`）。两者都指向同一组决策按钮。
- 「允许本任务后续写入」语义 = `write-auth` 确认获批后置位 `Task.authorized_write`（ADR 117 §3 任务级一次性写授权），此后本任务写操作免停。该语义后端已采用，界面按此展示；除此之外不得出现「后续写入」类授权文案。
- 「检查通过」「已合入」分别以 `task.verifications`、`task.merge_status` 为唯一证据源；无记录显示「未运行检查」，不得显示通过。

## 三、兼容与错误处理

| 场景 | 表现 | 处置 |
| --- | --- | --- |
| 提交失败（400/422） | 错误原文对应到可修改的输入（goal 空、项目无效、skill 未知等） | 保留目标、技能、项目选择；后端中文理由原样显示，不改写 |
| 项目无效（非 Git / 不存在） | 后端 `resolve_binding` 400 拒建（P0 已落） | 前端指明原因；禁止静默回落 Facta 仓库，禁止预选不可靠项目 |
| 审批面板加载中（items 未到） | 只显示「加载中」 | **不得**同时渲染旧布尔确认卡——防「加载期间闪出第二套按钮」 |
| 无审批记录但 Run 事件确认悬起 | 渲染旧布尔确认卡（唯一一组按钮） | 判定顺序：审批记录优先；旧路径仅兜底 |
| 并发点击决策按钮 | 按钮 busy 态 + 裁决端点幂等（重复裁决返回原裁决，异参 409） | 双保险；409 原文显示，不改写原项 |
| 刷新后回放 | 审批项持久化（data/approvals.json）+ Run 事件断线重放 | 挂起确认必须重新弹出；已处理状态不得复弹 |
| 老任务 / 旧接口消费方 | 表单与卡片为纯前端改版，API 契约不动 | curl / CLI / github_bot 既有调用逐字节不受影响 |
| 真实写入与合入验收 | **依赖 M5 P0 验收**（[工作区绑定](p0-spec-workspace-binding.md)、[产物保留与安全合入](p0-spec-artifact-merge.md)；复审修复正在另一分支进行） | P0 验收合入前，写入类验收只跑模拟写入 + 隔离示例仓库（UX 计划 §1 同款方法），**不宣称真实写入就绪**；真实写入试用完成后在试用记录注明验证提交与权限边界 |

## 四、代码落点

| 层 | 文件 | 改动 |
| --- | --- | --- |
| 前端 | [tasks.html](../src/facta/server/static/fw/tasks.html#L6)、[index.html](../src/facta/server/static/index.html#L13) | 标题/导航「任务视图」→「后台任务」；页首一句话说明 |
| 前端 | [App.jsx](../frontend/src/tasks/App.jsx#L21) | 空状态示例（点击预填）、页首说明、错误态呈现 |
| 前端 | [NewTaskForm.jsx](../frontend/src/tasks/NewTaskForm.jsx#L24) | 表单收敛为三输入 + 启动；示例预填；项目预选/选择/添加；外部技能用途与权限同步展示；提交失败保留输入；权限标签按后端实际边界显示 |
| 前端 | [TaskCard.jsx](../frontend/src/tasks/TaskCard.jsx#L145) | 五态文案映射；首屏「需要用户做的事」+「等你确认」直达确认入口；交付区（文件列表/diff/检查记录/「未运行检查」） |
| 前端 | [ApprovalPanel.jsx](../frontend/src/tasks/ApprovalPanel.jsx#L176) | 审批摘要人话化（实际动作/影响/授权范围），参数与原始工具名入展开项；历史（含已拒绝）可找回 |
| 前端 | [ConfirmCard.jsx](../frontend/src/tasks/ConfirmCard.jsx#L27) | 降为旧路径兜底：仅「无审批记录且确认悬起」时渲染 |
| 后端 | [app.py](../src/facta/server/app.py) | 原则上零改动（复用既有端点）；仅当采纳「表单用途文本入清单」分歧一的扩展方案时才动 [list_skills](../src/facta/server/app.py#L2164) |
| 静态 | [style.css](../src/facta/server/static/style.css) | 五态徽章、首屏待办区、交付区样式 |

## 五、测试清单

浏览器场景列对应 UX 计划 §6；单元/契约测试沿 [tests/test_browser.py](../tests/test_browser.py)、[tests/test_approval_flow.py](../tests/test_approval_flow.py) 惯例。

| 编号 | 场景 | 通过条件 | 场景编号 | 测试落点 |
| --- | --- | --- | --- | --- |
| V-A1 | 入口与空状态 | 入口/标题为「后台任务」；示例点击仅预填不启动；示例任务只读（调用不到写工具） | §6-1 | tests/test_browser.py |
| V-A2 | 首次创建项目确认 | 已登记 IDE 项目才预选且可改；无匹配给「选择项目/添加项目」；无效项目拒建且原因可见，不回落 Facta 仓 | §6-1 | tests/test_browser.py + app 层用例 |
| V-A3 | 提交成功/失败 | 成功定位新任务显示「排队中/执行中」+ 下一步；失败保留目标/技能/项目选择 | §6-1 | tests/test_browser.py |
| V-A4 | 任务卡五态 | 五种状态各自的「主区问题」与「首选动作」可验证（文案 + 入口存在性） | §6-1/2 | tests/test_browser.py |
| V-A5 | 单一决策按钮 | 一次操作只有一处确认入口；加载期间不闪第二套；重复点击幂等；已处理不复弹；拒绝/批准/重启后恢复符合既有审批语义 | §6-2 | tests/test_approval_flow.py + tests/test_browser.py |
| V-A6 | 审批摘要与授权范围 | 批准范围可读（含「允许本任务后续写入」仅 write-auth 语义时出现）；参数/工具名在展开项；已拒绝记录可找回 | §6-2 | tests/test_browser.py |
| V-A7 | 交付区与证据 | 三态分列语义不合并；「未运行检查」如实；检查未运行/失败/通过但未合入分别呈现；文件列表 + diff + 候选检查记录可找 | §6-2 | tests/test_browser.py |
| V-A8 | 旧接口回归 | 老任务、归档记录、现有 API 调用可读；原生技能与通用任务不受影响 | §6-6 | tests/test_skills.py、tests/test_skills_api.py |
| V-A9 | 真实写入试用 | 真实写入与合入全链路（含试用记录注明验证提交、技能版本、权限边界） | §6-2 | **M5 P0 验收后执行**（另一分支复审修复合入后），tests/test_artifact_merge.py 先例 |

## 六、实施顺序

| 步骤 | 内容 | 依赖 | 验收 |
| --- | --- | --- | --- |
| 1 | 入口/标题/页首说明文案 | 无 | V-A1 文案部分 |
| 2 | 创建表单改造 + 只读示例 + 项目预选/添加 | 1；示例依赖现有只读技能（无后端改动） | V-A1、V-A2、V-A3 |
| 3 | 任务卡首屏（五态 + 待办直达）与单一决策组 | 2（验收链路成形）；任务详情骨架与 [Spec B](p2-spec-orchestration-visibility.md) 共用，时间线部分归 B | V-A4、V-A5 |
| 4 | 审批摘要人话化 + 历史找回 | 3 | V-A6 |
| 5 | 交付区证据（复用三态分列/差异/检查记录） | 3 | V-A7 |
| 6 | 回归 + 浏览器场景 1/2 收口 | 1–5 | V-A8 |
| 7 | 真实写入试用 | **外部依赖**：M5 P0 验收（另一分支复审修复） | V-A9 |

### 分歧与推荐

1. **表单「技能一句话用途」来源**：推荐首版不扩 `GET /api/skills` 闭集，用途文本待 [Spec C](p2-spec-skill-management.md) 的目录端点（C1）接入后同源供给；接入前以「技能名 + 档位徽章 + 实际权限」呈现。理由：清单契约测试钉死四字段形状（[test_skills_api.py](../tests/test_skills_api.py#L59)），扩字段即契约变更要连带旧消费方；C1 的目录端点本就要产出用途/权限元数据，一处真值两处消费。
2. **只读示例的执行载体**：推荐绑现有只读档技能（结构性只读，见 2.2）；不推荐「只读通用任务模式」——那要给主 agent 再造一套工具池裁剪逻辑，条件件，且与「通用任务=全工具池」的现状语义打架。
3. **「等你确认」信号真值源**：推荐「pending 审批项优先、waiting-approval 派生态兜底」。理由：审批项持久化可跨重启恢复（P1 已落），Run 层确认状态在重启后由事件重放重建，两者并存时以可持久核对者为准；任一存在即渲染同一组按钮，不双渲染。
