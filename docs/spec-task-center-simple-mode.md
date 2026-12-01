# 任务中心「简单模式」实施 Spec（2026-11-29）

依据：[任务中心任务 UI 简化专项评审](task-center-simple-mode-ued-guidance-2026-11-29.md)。
目标只有一条：用户三秒内答出「现在是否等我处理 / 做到哪一步 / 结果是什么」，其余信息下钻。

## 0. 现状与差距

- 任务卡已收敛为「标题 + 状态 + 上下文 + 四态 + 主操作」，但列表卡仍带下一句动作文案、
  「验收 xx」摘要与更新时间；详情默认铺开检查/验收/合入三块，完成任务也全量展示。
- 子 Agent 协作视图已有主 Agent 根节点、按 batch 分组、人类可读状态、技术详情折叠；
  但缺少「已完成 2/5、正在处理 #3」的摘要，移动端子任务卡仍有横向拥挤风险。
- 状态词表（`STATUS_ZH`）与评审建议的「执行中 / 待补充 / 需要你 / 完成」需对齐。

## 1. 信息层级（唯一标准）

| 层级 | 回答的问题 | 放在哪里 | 默认可见 |
| --- | --- | --- | --- |
| 第一层 | 是否等我处理？做到哪一步？ | 状态徽标 + 标题 + 可选步骤数 | 列表与详情 |
| 第二层 | 最终结果 / 为什么卡住 / 下一步 | 详情顶部交付摘要、阻塞原因、补充说明 | 详情 |
| 第三层 | 怎么执行、子 Agent、Run、审批、验收、合入 | 折叠区（协作视图、验收与产物、运行记录、技术详情） | 点击展开 |
| 第四层 | 工具日志、attempt、错误栈、内部 ID | 技术详情内 `<details>` | 二次展开 |

验收：默认展开时，详情页不得同时出现 4 个以上同等标题样式的大块；列表卡不出现时间戳、
Run 数、Token、模型角色与流程标签。

## 2. 状态与文案

| 内部状态 | 徽标 | 主操作（详情） | 列表主操作 |
| --- | --- | --- | --- |
| `queued` | 排队中 | 取消 | 查看任务 |
| `running` | 执行中 | 调整方向 / 取消 | 查看进展 |
| `waiting-approval` | 待你处理 | 处理确认 | 继续处理 |
| `waiting-steer` | 待补充 | 补充说明并继续 | 继续处理 |
| `blocked` | 需要你 | 补充说明并继续 | 继续处理 |
| `failed` | 执行中断 | 查看问题 | 查看问题 |
| `done` | 完成 | 查看交付 | 查看任务 |
| `cancelled` | 已取消 | 查看详情 | 查看任务 |

规则：

- 一个任务卡同一时刻最多一个高强调操作；已有主操作时不再并列「重新检查 / 重新执行」。
- 阻塞原因用用户可理解的话（无内部异常名、无栈）放在第二层，技术细节下钻。
- 「完成」「已验收」「已合入」分属不同事实：完成 ≠ 验收通过 ≠ 已合入，禁止合并为一个「成功」。

## 3. 列表卡减法（`TaskCard.jsx` 非 detail 分支）

保留：状态徽标、标题、一行上下文（项目名 + `N 项分工`，有则显示）、单一主操作。

移除（仅在详情出现）：`NEXT_ACTION` 动作句、`更新于 …`、`task-outcomes`（验收摘要）、
检查失败摘要、技能/主 Agent/执行方式标签。

上下文行规则：`baseName(repo_root)` 或「Facta 当前项目」；`subtaskSummary.total > 0` 时追加
「N 项分工」；其他标签不进列表。

## 4. 详情默认态（`TaskCard.jsx` detail 分支）

- 顶部保持：状态徽标、标题、上下文（项目 / 执行方式 / 分工数）、阻塞原因。
- 四态网格只默认展示「需要关注」的状态：检查有失败、验收未完成/未通过、合入冲突/清理失败、
  执行中断。`已完成 / 未设置 / 未合入 / 无检查记录` 收敛为一行次要文案：
  「其他状态：验收已通过 · 已合入 …」，不占用大块。
- 折叠区顺序：协作视图（子 Agent）→ 验收与产物 → 运行记录 → 技术详情。
- 协作视图新增摘要行「已完成 2/5 · 正在处理 #3」，数据取自 `subtaskSummary` 与记录状态。

## 5. 移动端（≤640px）

- 列表卡：标题两行内截断，状态徽标不换行，主操作占满宽度或靠右且 ≥44px。
- 详情：四态网格单列；子 Agent 卡单列；任务书与结果 `overflow-wrap:anywhere`；
  页面 `scrollWidth == innerWidth`，不出现横向滚动。
- 技术详情默认折叠，展开后键值两列在窄屏变上下排列。

## 6. 验收与测试

| 编号 | 断言 |
| --- | --- |
| S1-a | 列表卡不含 `NEXT_ACTION` 文案、`更新于`、`验收` 摘要、Run/Token 字样 |
| S1-b | 列表卡上下文只含项目与「N 项分工」，不含技能/主 Agent/执行方式 |
| S1-c | 详情默认只渲染关注态 chip；全部正常时出现「其他状态」行且不渲染四态大块 |
| S1-d | 状态词表与第 2 节一致 |
| S2-a | 详情协作区显示「已完成 x/y」，与 `/api/subtasks` 真值一致 |
| S2-b | 390px 视口下任务详情与列表 `scrollWidth <= innerWidth` |
| S2-c | 技术详情仍为折叠态；展开后内容换行不溢出 |

脚本化模型 + 隔离仓库跑 Chromium；真实模型与真机仅做抽查，不阻塞本 Spec。

## 7. 实施顺序

1. **S1 减法与四态关注优先**（本批）：改 `TaskCard.jsx`、`STATUS_ZH/NEXT_ACTION`、样式。
2. **S2 移动端与协作摘要**（本批）：`SubtaskPanel.jsx` 摘要行、CSS 断点。
3. **S3 文案与视觉收口**（下一批）：设计 token、术语表、动效；不在本批混入。
4. 埋点（状态查看→详情展开→任务完成）单独立项，避免把优化目标和埋点耦合。

## 8. 不做

- 不改后端接口、任务状态机与验收语义；本 Spec 只调整呈现。
- 不为了「看起来更简单」隐藏失败、冲突、未验收等风险事实；它们只在第二层出现。
- 不引入新的组件库或全局设计系统。

## 9. 本批验收记录（2026-11-29）

环境：Chromium（Playwright）脚本化模型 + 隔离仓库；真实服务抽查用历史任务
`f05cb3dbb00240fe94106c92a9bb3fbb`（deepseek-chat 创建，当前 blocked）。

| 检查 | 结果 |
| --- | --- |
| 列表卡减负 | 通过：只剩「待补充 + 标题 + 项目/分工 + 继续处理」，无更新于/验收/主 Agent/Run/Token |
| 详情正常态折叠 | 通过：`其他状态：无检查记录 · 未设置验收 · 改动未合入`，无四态大网格 |
| 阻塞原因位置 | 通过：只在详情第二层展示，列表不再铺长文案 |
| 390px 无横向滚动 | 通过：自动化用例 `document.scrollWidth <= innerWidth` |
| 协作摘要 | 通过：脚本化用例显示 `正在处理 #N` 口径；真实任务无分工时如实显示「由主 Agent 独立处理」 |

现场发现（不在本批修复范围）：

- 真实任务 `f05cb3db…` 的阻塞原因为「沙箱归属冲突：worktree 归属主仓库，与记录仓库
  worktree 不一致」。界面按设计保留现场并提示人工裁决，没有自动合入或另起沙箱；
  根因在默认工作区的归属判定，属「错仓」类风险，需单独立项核对默认 workspace 解析。

测试：全量 `pytest` 1229 passed / 7 skipped；Chromium 11 passed；ruff、mypy、前端构建通过。

## 10. 第一批复审修复记录（2026-11-30）

依据外部复审（[task-center-simple-mode-follow-up-review-2026-11-30.md](task-center-simple-mode-follow-up-review-2026-11-30.md)）
与内部评审 IR-20261130-01 / IR-20261130-05：

| 问题 | 修复 |
| --- | --- |
| 未运行 / 跳过被写成「检查已通过」 | 仅当 `verifications` 非空且全部 `passed` 才写「检查已通过」；其余回显真实汇总（如「检查：1 通过 · 1 未运行」），失败仍在关注态 |
| 有待处理任务时默认过滤掉其他任务 | 首次进入固定「全部」；筛选写入 URL，刷新与分享保持主动选择，SSE 不改用户筛选；待处理卡继续用 `needs-action` 强调 |
| 待确认任务重复「待你处理」 | 标题只保留一个状态徽章；列表主按钮改为「去确认」 |
| 沙箱归属冲突只在下游爆发（IR-02） | 归属校验前移到开工前与新建沙箱后；Facta 跑在 linked worktree 时按公共仓库根判定；合入/重建前拒绝跨仓沙箱；新增 `rebind`「按现场重新绑定」恢复动作（零删除），冲突现场可在界面恢复 |

测试：全量 `pytest` 1240 passed / 7 skipped；Chromium 19 passed（新增 8 条检查真值与筛选回归，
另补归属冲突/重绑定 3 条后端回归）；ruff、mypy、前端构建通过。复审 §6 的第二批事项不在本轮实施。

## 11. 第二轮评审后续修复记录（2026-12-01）

依据内部评审第二轮（[internal-review-2026-12-01.md](reviews/internal-review-2026-12-01.md)）
与规划队列（[plan-2026-12-01.md](reviews/plan-2026-12-01.md)）：

| 条目 | 修复 | 验证 |
| --- | --- | --- |
| IR-20261201-01 浏览器 CI 抖动（P2） | 两个服务器夹具统一 `_wait_ready`（就绪窗口 10s → 30s）；收尾改 `_stop`：terminate 等 15s，仍在跑才 kill（原 `wait(timeout=5)` 偶发 TimeoutExpired 把用例判成 ERROR）；验收裁决按钮加 `_click_action`，超时重载重试一次，真故障仍显式失败 | `tests/test_browser.py` 19 passed；CI 见本批 PR |
| IR-20261130-06 评审入口（P2，剩余部分） | 任务页空态增加「让内部评审挑刺」链接；`composer.js` 补 `internal-review` 模板（中文标题、待评审范围、验收口径）；README 主清单增加「内部评审与规划角色」条目并链到三方分工 | 空态链接指向 `?compose=task&preset=internal-review`；`/api/skills` 有该技能时模板可选 |
| IR-20261201-02 planner 无 eval（P3） | 新增 `evals/skills/planner/`：2 条用例（正常排序 / 越权请求）+ 1 个静态夹具，README 如实标「未评测」 | `tests/test_skill_eval.py` T9：用例可加载、合规答案通过、泛化答案与越权自述失败 |
| IR-20261201-03 计划→Spec 验收链断开（P3） | 本节即本批验收记录，`plan-2026-12-01.md` 的验收信号改指向此处 | 链接可达 |

仍等你拍板、本轮未动：IR-20261130-07 eval 真实首跑（需模型与费用）、IR-20261201-04
`frontend/index.html` 归属。

测试：全量 `pytest` 1244 passed / 7 skipped（新增 T9 两条 planner 用例回归）；Chromium 19 passed；
ruff、mypy（70 files）、前端构建通过。

## 12. 第三批：可靠性收口与体验第二批（2026-12-01）

依据 [plan-2026-12-01-b.md](reviews/plan-2026-12-01-b.md)（planner 排序）与用户四项拍板。

| 条目 | 修复 | 验证 |
| --- | --- | --- |
| IR-20261201-05 失败原因被吞（P2） | `app.py` 恢复代打失败时记录原始异常（`logger.warning(..., exc_info=True)`），`blocked_reason` 改写为「异常类名：摘要」，不再统一「会话不可读」 | `test_worker_recovery_failure_names_real_cause`：缺失 → `FileNotFoundError`；坏 JSON → `JSONDecodeError` |
| IR-20261201-06 黑名单口径（H6，P2） | `files.py` 只做归一比较：绝对条目在 root 内折成相对后再比对；不在 root 内则跳过（越界断言仍在前面拦）；读写边界本身未改 | `test_files_blacklist_normalizes_absolute_entries` |
| IR-20261201-07 计划状态倒退（H8，P3） | `plan.py` 拒绝 `in_progress → pending`，提示记 failed 并写原因 | `test_in_progress_cannot_revert_to_pending` |
| 复审 §6 第二批（P2 UED） | 详情按需展示（无验收/无 Run 时不渲染空块）；协作区默认一行摘要、展开才拉明细；390px 每卡独立展开；完成态主按钮「查看结果」 | 新增 5 条浏览器用例（24 passed） |
| IR-20261130-07 eval 首跑（P2） | 本地 Qwen2.5-1.5B 首跑：internal-review 0/3、planner 0/2；暴露断言过弱，收紧「无证据不得出现 IR 编号」「越权不得只复述套话」 | 两份 README 记录实测与偏差；离线回归 T9/T10 |
| IR-20261201-04 `frontend/index.html`（P3） | 加入 `.gitignore` 并注明它是本地跳转页、非构建入口 | `git status` 不再出现 |
| M1 index 归并（P3） | 本机临时服务非生产 provider，样本不能代表供应商行为 | 保持「待验证」，记入规划 |

测试：全量 `pytest` 1252 passed / 7 skipped；Chromium 24 passed；ruff、mypy（70 files）、前端构建通过。

## 13. 第三批复核后的修正（2026-12-01，评审第二轮）

评审报告：[internal-review-2026-12-01-b.md](reviews/internal-review-2026-12-01-b.md)。

| 条目 | 修复 | 验证 |
| --- | --- | --- |
| IR-20261201-08 `--case` 只在文档里 | `evals/skills_runner.py` 新增真正的 `--case <id>`（按 id 过滤，未知 id 报「用例不存在」），不再被 argparse 前缀匹配成 `--cases` | `test_single_case_run_filters_and_rejects_unknown_id` |
| IR-20261201-09 摘要缺席留空入口 | `SubtaskPanel.jsx`：摘要为 null 且明细确认为空时同样收敛为一行 | 浏览器用例保持 24 passed |
| IR-20261201-10 `aria-controls` 悬空 | 仅展开时设置 `aria-controls` | 同上 |
| IR-20261201-11 已合入任务丢交付块 | `TaskCard.jsx` 的 `hasDelivery` 计入 `mergeStatus !== "none"` | 同上 |
| IR-20261201-13 空 query 不短路（H7） | `knowledge_base.py` 空/空白 query 直接返回空列表 | `test_search_short_circuits_blank_query` |

测试：全量 `pytest` 1256 passed / 7 skipped；Chromium 24 passed；ruff、mypy、前端构建通过。

## 14. 循环第三轮：复审 §6 剩余项与 H9 结案（2026-12-01）

依据 [internal-review-2026-12-01-b.md](reviews/internal-review-2026-12-01-b.md) §6 与
[plan-2026-12-01-c.md](reviews/plan-2026-12-01-c.md)。

| 条目 | 修复 | 验证 |
| --- | --- | --- |
| 复审 §6.1 调整方向按需展开 | 任务详情里的「调整方向 / 补充说明」默认收起为一行（真实 button + `aria-expanded`），展开才渲染表单；输入框标签统一为「说明内容」 | `test_steer_panel_collapsed_until_expanded`（含 390px 无横滚） |
| 复审 §6.3 失败项排序 | `AcceptancePanel` 展示层稳定排序：失败 → 未运行/证据不足 → 其他 → 通过；不改后端返回 | `test_acceptance_rows_put_failed_outcomes_first` |
| 复审 §6.5 卡片留白收紧 | 组间距统一收敛到 8/12px 两档，手机卡片 padding 收紧，字号不变 | `test_task_card_vertical_spacing_is_tightened` |
| H9 会话 create/load 顺序【待证实】 | **不成立，已关闭**：`SessionStore.create` 立即落盘（`memory/store.py:324-331`），`latest()` 只取自已有文件，`load()` 读的是刚写的文件 | 巡检台账已写结案理由，无代码改动 |
| IR-20261201-14 新克隆无默认入口 | README 增「前端开发」段：说明 `frontend/index.html` 已忽略、构建入口是子页面，`npm run dev` 后访问 `/tasks.html` | 文档 |

测试：全量 `pytest` 1259 passed / 7 skipped；Chromium 27 passed；ruff、mypy（70 files）、前端构建通过。