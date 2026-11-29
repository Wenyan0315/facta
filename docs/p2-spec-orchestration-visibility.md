# Spec B · 编排和进度可见性

> 状态=待评审 · 日期 2026-11-29 · 依据：[UX/技能管理迭代建议](m5-ux-and-skill-management-plan-2026-11-29.md) §3（含 §6 交付包 B、浏览器场景 3）· 关联：[Spec A · 后台任务与首次使用](p2-spec-task-ux.md)（任务详情骨架，本 spec 在其上分步上线）· [P0 Spec · 任务工作区绑定](p0-spec-workspace-binding.md)（fan-out 只读定位）

一句话：主任务详情第一屏给进度时间线——工作步骤、结果摘要、等待原因默认可见；有计划对计划、无计划对事实；并行才出子任务组，运行历史和原始工具事件可下钻；刷新、断线、重连后不重复、不串线。

## 一、页面状态

### 1.1 进度时间线（UX 计划 §3 原文语义）

- 主任务详情第一屏展示**进度时间线**。用户默认看到：工作步骤、结果摘要、等待原因。并行时才出现子任务组；运行历史和原始工具事件可下钻。第一版用时间线和折叠分组即可。目标形态（UX 计划 §3 示意图，原文照搬）：

```text
检查项目说明                          等你确认
✓ 已读 README 和安装说明              找到两处说明缺失
✓ 核对安装步骤                        2 个子任务完成
  ├ Linux 安装说明                     已完成
  └ macOS 安装说明                     已完成
● 修改安装说明                        等你确认写入范围  [查看请求]
```

- **计划与事实。** 复用 `plan.*` 和已有 Run 事件。计划有步骤时显示步骤名和状态。无计划时从已发生的动作呈现真实进展。尚无可展示动作时写「正在处理，暂无可展示步骤」。实际动作**只能在有可靠关联时**归到计划步骤；重规划后保留已发生的活动。
- **并行分支。** 现有 `sub.*` 透传工具和错误事件，并带有任务摘要。摘要可能重名——必须给每个子任务稳定 `subtask_id` 和所属批次，关联父 Run，有明确关系时再关联计划步骤。补齐启动和终态记录，覆盖无工具直答、失败、取消以及部分任务成功。关闭一个分支时**不得**把整个并行组标为成功。优先使用结构化执行结果和已有产物指针，避免从最终文本反推状态。
- **实时与历史。** 复用任务 SSE 更新列表（[task_events](../src/facta/server/app.py#L2242)），复用持久 Run 事件构建时间线（[RunLog](../src/facta/server/run_log.py#L38)）。只对当前打开的详情订阅需要的 Run 事件。重连回放应去重，新旧 Run 切换时保留各自事件。老任务只有摘要时显示已有摘要并说明进度记录不可用。
- **用户能采取的动作。** 任务级「调整方向」「暂停」「继续」沿用现有动作的真实语义（steer / cancel / resume，[TaskCard.jsx](../frontend/src/tasks/TaskCard.jsx#L352) 现有语义注记不变：打断是协作式、排队取消立即生效）。并行分支在第一版可查看状态和结论，动作名称和入口要与实际支持的粒度一致——分支级无动作端点就只给查看入口，不得摆无后端的按钮。

### 1.2 页面数据态

| 数据态 | 呈现 |
| --- | --- |
| 加载中 | 「连接事件流…」（沿 RunDetail 现语义） |
| 有计划 | 步骤名 + 状态记号 + 结果摘要 + 等待原因 |
| 无计划有动作 | 从已发生动作呈现真实进展（工具时间线摘要） |
| 无计划无动作 | 「正在处理，暂无可展示步骤」 |
| 老任务（Run 明细缺失/只有摘要） | 显示已有摘要 + 「进度记录不可用」说明 |
| 部分失败 | 失败分支可定位；并行组整体不标成功 |

## 二、后端契约

### 2.1 复用（契约不动）

| 能力 | 落点 |
| --- | --- |
| Run 事件 SSE（历史重放 + 实时；点分命名 `plan.*` / `tool.*` / `sub.*`） | [events](../src/facta/server/app.py#L1942)、[_EVENT_MAP](../src/facta/server/app.py#L122) |
| Run 明细持久化（data/tasks/runs/<run_id>.json + .jsonl，emit 即落盘） | [RunLog](../src/facta/server/run_log.py#L38) |
| 任务级 SSE（列表/状态/确认推送） | [task_events](../src/facta/server/app.py#L2242)、[TaskBus](../src/facta/server/run_store.py#L443) |
| `plan.*` 事件（created/revised/step_updated/finished）与 fold | [foldPlan](../frontend/src/tasks/RunDetail.jsx#L27)（与后端 PlanState.view 同构） |
| `sub.*` 透传（tool.started/tool.result/stuck/max_rounds/error + task 摘要）；spawn 子 agent 与 fan-out 并行派发（PR #78 已落，fan-out 只读定位见 [P0 Spec](p0-spec-workspace-binding.md) §2.5） | [_SUB_EVENT_MAP](../src/facta/tools/spawn.py#L130)、[_sub_emitter](../src/facta/tools/spawn.py#L152) |
| 任务级动作：steer / cancel / resume | [steer](../src/facta/server/app.py#L2431)、[cancel_task](../src/facta/server/app.py#L2299)、[resume_task](../src/facta/server/app.py#L2319) |

### 2.2 新增（`sub.*` 事件结构化扩展）

现状缺口：`sub.*` 事件只带 60 字符 task 摘要（[_SUB_TASK_LEN](../src/facta/tools/spawn.py#L138)），同名子任务无法区分归属；无启动/终态事件，无工具直答、失败、取消、部分成功在事件流里不可辨。新增要求：

- **稳定标识。** 每个子任务（spawn_subagent / spawn_step / fan-out 条目）必须带 `subtask_id`（uuid）与所属批次 `batch_id`（一次 fan-out 调用一个）；事件带父 `run_id`（RunEvent 信封已有）与父任务归属（已有 `task_id`）。有明确关系时（spawn_step 派发的计划步骤 id）再带 `plan_step_id` 关联计划步骤——**无明确关系不猜**。
- **终态事件。** 补齐 `sub.started` 与 `sub.finished`（名字沿 `_SUB_EVENT_MAP` 点分风格；`sub.finished` 载荷含 `status ∈ done | answered | failed | cancelled`、`conclusion`（已有截断语义 [_brief](../src/facta/tools/spawn.py#L111)）、可选 `artifacts` 产物指针数组）。`answered` = 无工具直答。聚合结果按条目标 status，部分成功如实混合（done/failed 并存）。
- **结构化优先。** 终态判定以结构化执行结果和已有产物指针为准，不得从最终文本反推状态（fan-out 聚合行已有结论/改动摘要与指针化约定，沿用）。
- **老事件兼容。** 无 `subtask_id` 的历史事件按现有 task 摘要展示，标注「旧事件无稳定标识」，不回填、不猜测归属。

### 2.3 时间线构建（推荐：前端 fold，不加聚合端点）

时间线由前端从 Run 事件 fold 而成（[foldPlan](../frontend/src/tasks/RunDetail.jsx#L27) 先例扩展为 foldTimeline：plan.* → 计划步骤行；tool.* → 事实行；sub.* → 子任务组）。理由：Run 事件已是持久真值源（RunLog），新增后端聚合端点 = 第二真值源 + 双份 fold 逻辑（漂移温床，P0 spec 同款理由）；分歧见六。

## 三、兼容与错误处理

| 场景 | 表现 | 处置 |
| --- | --- | --- |
| 重连回放 | 同一事件可能重放 | 按 RunEvent `seq` 去重；断线重连服务端重放语义已有（Last-Event-ID） |
| 新旧 Run 切换 | 各 Run 各自事件流 | 不合并、不清空重建——保留各自事件（fold 按 runId 分组） |
| 重规划（plan.revised 换表） | 旧步骤 id 不在新表 | 计划行按现 foldPlan 孤儿跳过语义；**已发生的事实行（tool.*/sub.*）必须保留** |
| 实际动作归步 | 只有可靠关联才归 | 无 `plan_step_id` 的动作放「未归步事实」分组，不得硬贴到计划步骤 |
| 并行分支关闭 | 单分支终态 | 该分支标自身 status；并行组整体状态取最差可定位项，**单分支完成不标整组成功** |
| 老任务无 Run 明细 | RunLog 缺失 / 孤儿 Run | 显示已有摘要 + 「进度记录不可用」；孤儿 Run 重建语义沿 [test_task_feed.py](../tests/test_task_feed.py#L150) 现状 |
| 分支级动作 | 第一版无动作端点 | 只给「查看状态和结论」入口；动作名不超出实际支持粒度 |
| 事件风暴 | 打开的详情才订阅 | 只对当前打开的详情订阅所需 Run 事件（展开才挂，TaskCard 现纪律）；列表页不订阅全量过程事件 |

## 四、代码落点

| 层 | 文件 | 改动 |
| --- | --- | --- |
| 前端 | [RunDetail.jsx](../frontend/src/tasks/RunDetail.jsx#L52) | foldPlan → foldTimeline（plan.*/tool.*/sub.* 三分组）；订阅类型表扩 `sub.started`/`sub.finished`；老事件降级展示 |
| 前端 | [TaskCard.jsx](../frontend/src/tasks/TaskCard.jsx#L417) | 任务详情第一屏 = 时间线（步骤/结果摘要/等待原因）；并行子任务组折叠分组；运行历史与原始工具事件下钻保留 |
| 前端 | [App.jsx](../frontend/src/tasks/App.jsx#L78) | 订阅粒度不变（任务 SSE 只推状态；过程事件归详情） |
| 后端 | [spawn.py](../src/facta/tools/spawn.py#L152) | `_sub_emitter` 载荷扩 `subtask_id`/`batch_id`/`plan_step_id`；`_SUB_EVENT_MAP` 扩 started/finished；[spawn_subagent](../src/facta/tools/spawn.py#L255)、[fan_out_subagents](../src/facta/tools/spawn.py#L391) 补启动与终态 emit（含 answered/failed/cancelled/部分成功） |
| 后端 | [run_store.py](../src/facta/server/run_store.py#L65) / [run_log.py](../src/facta/server/run_log.py#L38) | 无改动（RunEvent data 是开放 dict，加法键透传即落盘） |
| 后端 | [app.py](../src/facta/server/app.py#L122) | `_EVENT_MAP` 已对未知类型原样透传，`sub.*` 新类型零改动（核对即可） |

## 五、测试清单

| 编号 | 场景 | 通过条件 | 场景编号 | 测试落点 |
| --- | --- | --- | --- | --- |
| V-B1 | 串行时间线 | 有计划：步骤名/状态/结果摘要/等待原因可见；无计划：真实动作可见；无动作：「正在处理，暂无可展示步骤」 | §6-3 | fold 单测 + tests/test_browser.py |
| V-B2 | 重规划保留活动 | plan.revised 后旧步骤行按孤儿语义处理，已发生事实行仍在 | §6-3 | fold 单测 |
| V-B3 | 子任务稳定标识 | 同名子任务各自归属可辨（subtask_id/batch_id），关联父 Run；有 plan_step_id 才归步 | §6-3 | tests/test_parallel_spawn.py 扩 |
| V-B4 | 子任务终态覆盖 | 无工具直答（answered）、失败、取消、部分成功均如实；关闭单分支不标整组成功 | §6-3 | tests/test_parallel_spawn.py 扩 |
| V-B5 | 刷新/断线/恢复 | 刷新、断线续传、恢复新 Run 后时间线无重复、终态无串线（含子任务无串线） | §6-3 | tests/test_task_feed.py 扩 + tests/test_browser.py |
| V-B6 | 老任务兼容 | 只有摘要时显示摘要并说明进度记录不可用；旧 sub.* 事件无稳定标识标注展示 | §6-3/6 | tests/test_task_feed.py 扩 |
| V-B7 | 动作粒度 | 任务级「调整方向/暂停/继续」语义与现有动作一致；分支级只有查看入口，无虚假按钮 | §6-3 | tests/test_browser.py |

## 六、实施顺序

| 步骤 | 内容 | 依赖 | 验收 |
| --- | --- | --- | --- |
| 1 | 时间线 fold（plan.* + tool.* 事实行）与详情订阅 | [Spec A](p2-spec-task-ux.md) 步骤 3 的任务详情骨架（可独立先上：详情分步上线） | V-B1（计划/事实部分）、V-B2 |
| 2 | 无计划的过程记录（事实行呈现 + 空态文案） | 1 | V-B1 全量 |
| 3 | `sub.*` 结构化扩展（subtask_id/batch_id/started/finished，后端） | 无（与 1、2 并行开发） | V-B3、V-B4 |
| 4 | 并行子任务组 UI（折叠分组 + 终态呈现） | 1、3 | V-B4 呈现侧 |
| 5 | 刷新/断线/老任务兼容收口 | 1–4 | V-B5、V-B6 |
| 6 | 动作粒度核对 + 浏览器场景 3 | 1–5 | V-B7 |

完成标准（UX 计划 §6 交付包 B）：单任务与并行任务可读；刷新和重连后阶段一致，部分失败可定位。

### 分歧与推荐

1. **时间线数据面：前端 fold vs 后端聚合端点** → 推荐前端 fold。Run 事件（RunLog）已是持久真值源，前端 foldPlan 已有同构先例；后端聚合端点会造第二真值源和第二份 fold 逻辑。触发信号：若时间线需要跨 Run 全局排序/分页（事件量实测撑不住），再上后端聚合，届时 fold 逻辑单点搬后端。
2. **`sub.finished` 命名与 status 枚举** → 推荐 `sub.started` / `sub.finished` + `status ∈ done|answered|failed|cancelled`。沿 `_SUB_EVENT_MAP` 点分风格，`answered` 单列——「无工具直答」不是 done（没做工具动作）也不是 failed，混在一起用户读不出「这个子任务根本没干活就答了」。若评审倾向 `sub.completed`/`sub.done` 双事件，代价是事件类型翻倍，不推荐。
3. **并行组整体状态** → 推荐「最差可定位项 + 组内明细」，不设独立「组状态机」字段。组状态是投影不是真值；单分支终态不得改写兄弟分支与整组（UX 计划原文约束），给组加状态字段就会出现第二个可能漂移的判定源。
