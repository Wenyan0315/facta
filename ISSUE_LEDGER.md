# 问题台账（ISSUE_LEDGER）

> 一页式台账：外部评审、产品评审、M5 复审与巡检发现的在册问题，逐条记录**级别 / 证据 / 状态 / 再评估条件**。
> 状态口径：`已修复`（代码与回归证据齐）、`已覆盖`（有回归测试钉住，无需改码）、
> `部分`（主路径已修，残余有明确归属）、`待办`（未处理）、`搁置`（用户明确暂不处理）、
> `待发布`（改动已完成，只等 2.1.0 发布窗口，不算搁置）、`未到期`（触发信号未成立）。
>
> 维护规则：每轮评审先按 ID 对账并更新本表；本表只记录现状，不充当发布门禁。
> 历史巡检的 87 项细节仍在 [`docs/robustness-patrol.md`](docs/robustness-patrol.md)，本表只收口高优先级与跨轮次条目。

## 1. 外部评审 2026-12-05（ER-20261205）处置表

复核日期 2026-12-06；2026-12-10 收口并入库。状态以当前代码/测试为准，不以外评原文或旧台账为准。
外评报告与问题表已随本轮入库（[`docs/reviews/external-review-2026-12-05.md`](docs/reviews/external-review-2026-12-05.md) 与
[`-issues.md`](docs/reviews/external-review-2026-12-05-issues.md)），轮次索引见 [`docs/reviews/README.md`](docs/reviews/README.md)。

| ID | 级别 | 问题（简） | 状态 | 证据位置（当前 main） | 剩余项 |
|---|---|---|---|---|---|
| ER-01 | P1 | 未绑定项目时默认以 Facta 仓库为工作区，界面/文档未说明 | **部分** | `composer.js` 默认工作区明示 + write 档警示；`tests/test_browser.py::test_default_workspace_note_*`；`docs/getting-started.md:171`；PR #265（ADR 127）补首写确认与权限/变更文案 | 默认工作区**仍不建工作树**（ADR 117 裁定）；PR #265 只补「首写停一次 + 文案说真话」，可核对 diff 仍要求登记项目 |
| ER-02 | P2 | pytest 写真实 `data/checkpoints`、`data/recall_xray.jsonl` | **已修复** | `tests/conftest.py:27-74`：session 级 checkpoint sink + 逐用例隔离 checkpoint/x-ray/失败台账/用户记忆；`.github/workflows/ci.yml:79-134` data/git/worktree 卫生闸 | 无（2026-12-06 mac CI 抓到晚到 worker 写真实 checkpoint，已由 session sink 补强） |
| ER-03 | P2 | 浏览器测试在真实仓库登记 worktree/分支 | **已修复** | `tests/test_browser.py:147-159` 用 `FACTA_AGENT_WORKSPACE` 指向 session 级临时 Git 仓；CI 比对 worktree/分支基线 | 无 |
| ER-04 | P2 | `data/approvals.json` 与未跟踪笔记无 ignore/备份说明 | **已修复** | `.gitignore:28`（approvals）、`:44/:48`（笔记与 sidecar）；`docs/configuration.md:162-190` 数据表/重置/资产说明 | 无 |
| ER-05 | P2 | Web 服务不校验 Host/Origin | **已修复** | `src/facta/server/app.py:2329` 起 Host/Origin/`Sec-Fetch-Site` 中间件；`tests/test_app.py:735-760` 两条守卫用例 | 无 |
| ER-06 | P2 | `facta demo` 子进程仍读仓库 `.env`，联网工具进演示菜单 | **已修复** | `src/facta/demo.py:34-36` 隔离键、`:164-167` 写入子进程 env；`tests/test_demo.py:107-120` 断言真实 key 不泄漏 | 无 |
| ER-07 | P2 | 技能 Run 省略 `repo_root` 时不跟随 `FACTA_AGENT_WORKSPACE` | **已修复** | `src/facta/server/app.py:2420-2423` 改走 `default_repo_root()` | 无 |
| ER-08 | P2 | 安装提示 `pip install "facta[web]"` 不可执行 | **已修复** | `docs/troubleshooting.md:263` 改为本地 wheel 路径 / `-e ".[web]"` | 无 |
| ER-09 | P2 | 文档称 wheel 不带演示数据，与 #141 后事实相反 | **已修复** | `docs/getting-started.md:184`、`docs/troubleshooting.md:222-226` 改为「随包示例，`facta demo` 灌入」 | 无 |
| ER-10 | P2 | 支持口径 3.11+ 但 CI 只验 3.12，macOS seatbelt 不跑 | **已修复** | `.github/workflows/ci.yml:17-26` 覆盖 Ubuntu 3.11/3.12 + macOS 3.12；main run `47603108631` 四 job 全绿 | `macos-13` 在本账户不可用，实际用 `macos-latest` |
| ER-11 | P2 | v2.0.0 后大量修复未发布，无 wheel 渠道 | **待发布** | `README.md:85` 标注源码版本 `2.0.0`；`pyproject` 版本同源 | 待 2.1.0 发布流程（不是搁置；进入发布窗口即关闭） |
| ER-12 | P2 | 无问题台账、评审轮次索引、M5 验收报告、SECURITY/CONTRIBUTING | **已修复** | PR #145：`ISSUE_LEDGER.md`、`docs/reviews/README.md` 轮次索引、`m5-acceptance-report.md`、`SECURITY.md`、README 导航均已落地；`CONTRIBUTING.md` 补上（贡献入口 / 本地测试与静态检查 / 四问+视角自检 / 提交规范，正文只指向既有文档不重复） | 无 |
| ER-13 | P2 | 语义检索降级在界面不可见 | **已修复** | `src/facta/server/static/app.js`（`loadEnvBadge`）消费 `rag_mode`/`rag_reason`：降级显示「检索 词袋（降级）」、`title` 给出原因；`tests/test_browser.py::test_env_badge_shows_rag_degradation` 用真降级服务断言；README / getting-started / troubleshooting 同步 | 无 |
| ER-14 | P3 | README ADR 计数过期（118→119） | **已修复** | `README.md:152-153`、`:245`、`:277`、`:279` 均为 119 | 无 |
| ER-15 | P3 | README 结构描述漂移（入口数/evalkit 位置/模块树） | **已修复** | `README.md:175` 八入口；`:234-241` 模块树含 `evalkit/` 与 `demo.py` | 无 |
| ER-16 | P3 | demo 横幅在 stdout 非终端时丢失 | **已修复** | `src/facta/demo.py:168-169` `exec` 前 `flush()`；`tests/test_demo.py:135-142` 断言 flush | 无 |
| ER-17 | P3 | 空数据根重建图谱返回 500 | **已修复** | `app.py:3522-3532` 捕获 `FileNotFoundError/RuntimeError` 返回 503 | 无 |
| ER-18 | P3 | `.env` 权限、CI permissions、actions 弃用、`graph.json` 入库 | **部分（设计冲突，非普通缺陷）** | `.github/workflows/ci.yml` 已有 `permissions: contents: read` 与 actions v5/v6；`.env` 本地 `chmod 600` | **`data/graph.json` 未按运行态移除不是遗漏**：与 ADR 035（graph.json 进 git）、ADR 052（记忆写围栏含 graph.json）、`docs/architecture.md:139`、`docs/configuration.md:153/189` 的资产口径正面冲突；需先改设计口径，再谈移除 |
| ER-19 | P3 | 零散文档漂移（入口数/评审命名/验收数字） | **已修复** | `docs/getting-started.md:238` 「四个入口」；`docs/reviews/README.md:13-14` 同日多轮后缀；验收数字已更新 | 无 |

**复核纠偏**：ER-13 原台账写「侧栏徽章展示」与代码不符——`rag_mode` 只进了 `/api/status` 与测试，
前端没有消费；已按代码改为 **部分**，剩余 UI 徽章已于本轮补齐（见上表）。ER-01 原「搁置」改为 **部分**（明示已做、行为未改）。
ER-02 复核时 mac CI 卫生闸仍抓到晚到 worker 写真实 `data/checkpoints`：单用例级 patch 在 teardown
后回落到真实目录，已补 session 级 checkpoint sink（`tests/conftest.py:27-74`），并核验全量测试前后
`data/checkpoints` 文件数不变。ER-18 的 `graph.json` 部分经复核与既有设计冲突，本轮**只登记不动手**。

## 2. M5 复审 2026-11-29（M5-FU）

报告：[`docs/m5-follow-up-review-2026-11-29.md`](docs/m5-follow-up-review-2026-11-29.md) ·
自动化验收：[`m5-acceptance-report.md`](m5-acceptance-report.md)

| ID | 级别 | 问题 | 状态 | 证据 |
|---|---|---|---|---|
| M5-FU-01 | P0 | 丢弃任务会删除独立分支 | **已覆盖** | `tests/test_artifact_merge.py` R1（冲突零删除）、R2（归属明确零残留+幂等）、R3（自动清理/重试冲突保留现场） |
| M5-FU-02 | P0 | 旧预览能合入改动后的内容 | **已覆盖** | 同文件 R4（未跟踪内容变更）、R5（暂存内容替换）、R6（目标分支移动）均 409；M9（缺 candidate 409） |
| M5-FU-03 | P0 | 旧的通过结果被记到新候选上 | **已覆盖** | `tests/test_approval_flow.py` R7（通过→改坏→同参重跑必须失败）、R8（反向）、R9（重启只回填同 ID 原结果） |
| M5-FU-04 | P1 | fan-out 子任务越过预算 | **已覆盖** | `tests/test_parallel_spawn.py` R10（父预算耗尽→零下游调用）、R11（额度充足→账单归到父任务/Run） |
| M5-FU-05 | P2 | 试用手册引用本地评审文档、未固定版本 SHA | **已修复** | `docs/m5-trial-runbook.md` 记录表已有稳定版/新版/目标仓 SHA 字段，引用改为已入库材料 |

## 3. 再评估触发条件

- **ER-01 行为侧**：默认工作区策略一旦拍板（或用例反馈「任务跑错目录」）再复评；「明示」与写风险提示已落地，行为本身仍维持 ADR 117 裁定。
- **ER-13**：已关闭；若侧栏徽章不再消费 `rag_mode` / `rag_reason`，以新的证据位置重开。
- **ER-18 graph.json 残余**：与 ADR 035（进 git）、ADR 052（写围栏）及 `docs/architecture.md` / `docs/configuration.md` 的资产口径冲突；要按运行态移除，须先改 ADR 与文档，再 `git rm --cached` + `.gitignore`。本轮只登记冲突，未动；这是设计取舍，不是普通缺陷。
- **ER-11**：等 2.1.0 发布窗口打开后执行发布并关闭；状态为 **待发布**，不是搁置。
- **ER-12**：已关闭（`CONTRIBUTING.md` 落地）；若贡献入口再次分叉（例如加 CI 之外的提交要求），以新证据重开。
- **M5-FU-01/02/03/04**：若相关代码重构触及归属校验、候选指纹或审批恢复，先跑对应 R1–R11 回归，再更新本表。
- **任何标 `已覆盖` 的条目**：只证明有回归测试钉住；真实仓库 + 真实模型试用仍按 `m5-acceptance-report.md` §未覆盖 执行。

## 4. ER-18 `data/graph.json` 专项复核（2026-12-06；非普通缺陷）

- **现状**：`data/graph.json` 仍被 Git 跟踪，`.gitignore` 未忽略；技术上可由 `POST /api/graph/rebuild`
  或 `sync_graph` 从 `data/notes` 再生（重建接口在空/缺目录时返回 503，不是 500）。
- **未按运行态移除的原因**：与现有设计冲突——
  - ADR 035 五拍板之一即「**graph.json 进 git**」，定位是 notes 的结构化投影、可审查可 diff 的知识资产；
  - ADR 052 把 `graph.json` 列入 `MEMORY_WRITE_FENCE`（notes / learned / graph.json），按记忆资产管理；
  - `docs/architecture.md:139` 与 `docs/configuration.md:153/189` 都写明「进 git」「是资产，不是缓存，不要直接删」。
- **结论**：按用户「冲突就先只报告不动手」的口径，本轮不执行 `git rm --cached` 与 `.gitignore` 变更。
  若确认要转运行态，需先改 ADR 035/052 与上述文档口径，再移除跟踪并补「可由重建接口再生」说明。

## 5. 产品评审 2026-12-10（PROD-20261210）

报告：[`docs/product-review-and-coding-agent-restructure-2026-12-10.md`](docs/product-review-and-coding-agent-restructure-2026-12-10.md) ·
复核日期 2026-12-10，基线 `main @ 7bf56e3`。原报告是产品/体验评审，不含 P0–P3 缺陷分级；
本表按原报告 §2.2 的 12 条实测问题编号，状态以当前前端/服务端代码为准。

### 5.1 实测问题 12 条

| ID | 问题（简） | 出处 | 状态 | 证据与剩余项 |
|---|---|---|---|---|
| PROD-01 | 51 条任务中 37 done，待办被历史淹没 | [§2.2 L57](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L57) | **已修复** | 分页：#186，每页 20 条、页码写 URL、换筛选回第 1 页，计数与筛选语义不变，`test_task_list_paginates_without_changing_counts` 覆盖；待办优先分组：#194： 「全部」且未搜索时按 待你处理 → 进行中 → 已结束 分区，历史只展开最近 5 条并给出口，显式筛选/搜索保持单列表 + 分页，「已结束」口径 = done + cancelled（`isClosed`），PRD [prd-task-inbox-grouping.md](docs/prd-task-inbox-grouping.md)，`test_task_inbox_groups_pending_first_and_collapses_history` 覆盖；交互：#196 历史组「展开全部 / 收起」就地切换、`history=all` 写 URL、换筛选自动收起，`test_task_history_expands_inline_and_keeps_state_in_url` 覆盖；归档：#198 口径 / #200 接口 / #202 UI——`archived_at` 为独立维度（不改 status / isClosed，归档 ≠ 关闭），只对已结束任务开放（未结束 409），主视图与四个筛选排除归档，新增「已归档」筛选（写 URL、分页、可叠加搜索）并可恢复，PRD [prd-task-archive.md](docs/prd-task-archive.md)、验收 [acceptance-task-archive.md](docs/acceptance-task-archive.md)，`test_task_archive_leaves_inbox_and_restores`、`test_archived_filter_paginates_and_combines_with_search` 覆盖 |
| PROD-02 | 任务列表无搜索、归档、分页 | [§2.2 L58](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L58) | **已修复** | 分页见 PR #186；搜索见 PR #188：按标题/目标与仓库路径包含匹配，`q` 写 URL，与筛选叠加，空结果显示「没有匹配「…」的任务」并可清除，`test_task_list_search_combines_with_filter_and_has_empty_state` 覆盖；归档见 PR #198 / #200 / #202：`POST /api/tasks/{id}/archive|restore` + `archived_at`，手动、可恢复、不自动，「已归档」独立筛选（`filter=archived`）与主视图排除见 `test_task_archive_leaves_inbox_and_restores`、`test_archived_filter_paginates_and_combines_with_search`，PRD [prd-task-archive.md](docs/prd-task-archive.md)。组合回归（PR #205）：`test_task_search_paginates_and_resets_page_with_filter`（筛选×搜索×分页）与 `test_archived_filter_counts_stay_in_scope_with_search`（归档×搜索×计数，顺带修正「已归档」分母为主视图数→归档总数，避免「5 / 0」） |
| PROD-03 | 移动端任务页约 9344 px | [§2.2 L59](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L59) | **已修复** | 分页（#186）+ 待办优先分组（#194/#196）落地后，复测同一规模：390px、50 条任务（37 done / 10 待处理 / 3 进行中）整页 3632px、只渲染 18 张卡（10 + 3 + 已结束 5），无横向溢出；`test_mobile_task_list_height_stays_usable_with_many_tasks` 锁住卡数 ≤24、页高 ≤4800px 与分组顺序。评审读数本身为样本值，不外推 |
| PROD-04 | 移动端首屏被导航/会话/清单挤占 | [§2.2 L60](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L60) | **已修复** | PR #192：390px 下非任务页导航压成「品牌＋模式徽章 / 主链接横滑」两行，会话清单与个人清单由纵向块改为单行横滑条；对话页侧栏高度 415→约 200px，消息区 250→466px，输入框保持在首屏（390×667 亦可见）。`navigation.css`、`style.css` 窄屏规则；`test_mobile_chat_sidebar_leaves_first_screen_to_conversation` 断言侧栏高度、输入框位置、横滑条与无横向溢出，并回归桌面纵向侧栏 |
| PROD-05 | 桌面委派页大面积空白、辅助信息多 | [§2.2 L61](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L61) | **已修复** | PR #197：桌面（≥701px）委派首屏且无对话时，空对话区 531px 收为 18px 说明行，表单成为居中卡片（≤760 宽、圆角 12px、不贴底），有消息后恢复底部输入栏；`composer.css` 仅用 `:has(#composer.is-task)` + `.empty-hint` 选择器，未改 JS/DOM。`test_desktop_delegation_form_is_the_page_content` 断言两种形态与窄屏不受影响 |
| PROD-06 | 9–11 px 浅灰辅助文字过多 | [§2.2 L62](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L62) | **已修复** | PR #191：任务中心与任务侧栏辅助文字最低 11px、次要说明统一 `#667085`。PR #195 收剩余：全局 `--muted` 由 `#8a8a8e` 改为 `#667085`（对话/技能/记忆/资料/关系/项目/工具/Brief 一并生效），任务侧栏步骤序号 10px→11px；`test_non_task_pages_auxiliary_text_is_readable` 直接量渲染结果——8 个页面无可见文字 <11px、无浅灰，390px 抽查无横向溢出；`test_task_auxiliary_text_is_readable` 继续覆盖任务页 |
| PROD-07 | mock 复读内部注入的最后一条消息 | [§2.2 L63](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L63) | **已修复** | PR #183：`MockLLM` 只读最后一条 user 消息，不再取 `messages[-1]`；`test_mock_ignores_internal_time_stamp` 断言「今天：」不被复读；无用户消息时明确说明只有系统上下文 |
| PROD-08 | 推荐只读任务无交付内容却显示“完成” | [§2.2 L64](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L64) | **已修复** | PR #179：`frontend/src/tasks/status.js` 三态（已验收 / 执行结束只读 / 执行结束未验收）；`TaskCard.jsx`、`App.jsx` 指标拆分；`test_readonly_done_is_not_counted_as_finished` 等 3 条浏览器用例 |
| PROD-09 | 新任务显示“未设置验收（存量任务）” | [§2.2 L65](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L65) | **已修复** | PR #181：`app.py:1367-1372` 不再写 `legacy_unverified`；`task.py:219-225` 不再按 done 补报；T8 断言 task 与 `to_dict` 均为空串；无契约界面显示「未设置验收」 |
| PROD-10 | 无持续可见的全局 mock 标识 | [§2.2 L66](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L66) | **已修复** | PR #178：`/api/status` 返回 `provider`；`navigation.js` 全局徽章「演示模式 · 模拟输出」；`test_navigation_shows_mock_badge_on_every_page` / `_hides_mock_badge_for_real_provider` |
| PROD-11 | 审批主界面展示原始 JSON；任务摘要 Markdown 未渲染 | [§2.2 L67](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L67) | **已修复** | PR #182：审批项四问摘要，原始 JSON 折叠。本 PR #190：任务详情「最近运行摘要」与运行记录 preview 走 Markdown 渲染（marked + 白名单清洗，移除 script/事件属性/`javascript:` 链接）；`test_task_summary_renders_markdown_and_strips_unsafe_html` 覆盖标题、列表、代码块、危险 HTML 与链接。PR #201 补链接行为：https 外链 `target="_blank"` + `noopener noreferrer`，站内相对链接与 mailto 不设 target；`test_task_summary_links_keep_external_target_in_new_tab` 覆盖，并断言正文字号 12px / 行高 ≥1.6 与 11px 规范不冲突 |
| PROD-12 | 失效临时路径项目无删除/清理入口 | [§2.2 L68](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L68) | **已修复** | 口径 PR #204（PRD [prd-project-remove-registration.md](docs/prd-project-remove-registration.md)、验收 [acceptance-project-remove-registration.md](docs/acceptance-project-remove-registration.md)）；接口 PR #210：`DELETE /api/projects/{name}` 只删 `projects.json` 登记，不删记忆桶/任务/对话/Run，`repo_exists` 现算不落盘，路径仍存在 409、未登记 404；UI PR #212：`/projects` 失效条目显示「路径不存在」与「移除登记」确认行，健康条目无入口，成功后回执并可从原路径重新登记恢复记忆。测试：`test_project_remove_registration_endpoint`、`test_project_remove_registration_only_for_missing_path`（含记忆桶文件保留与重新登记 `learned_path` 不变）。通用删除/清理入口按口径不做 |

### 5.2 P0 六项（单独列出）

| ID | P0 项 | 出处 | 状态 | 与实测项关系 |
|---|---|---|---|---|
| PROD-P0-01 | 重做有意义的演示脚本（项目介绍 + 模拟修改） | [§13 L531](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L531) | **已修复** | PR #183：`MockLLM` 脚本 fixture 三条路径（介绍／模拟修改预览／自行输入兜底）；介绍标明来源与「未调用真实模型」，修改预览含 diff 与模拟测试并声明不改真实文件；演示笔记与启动横幅同步引导；PROD-07 关闭。`test_main_exports_isolated_env` 四条 demo 隔离缝原样通过 |
| PROD-P0-02 | 持续可见的 mock／降级标识 | [§13 L532](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L532) | **已修复** | PR #178；PROD-10 关闭 |
| PROD-P0-03 | 统一用户可见状态（执行/待处理/待验收/已验收/失败/取消） | [§13 L533](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L533) | **已修复** | PR #179；PROD-08 关闭；含“只读任务不算执行结束” |
| PROD-P0-04 | 限制 `legacy_unverified`，修新任务“存量任务” | [§13 L534](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L534) | **已修复** | PR #181；PROD-09 关闭 |
| PROD-P0-05 | 默认 Coding 主路径（仓库→目标→变更→测试→交付） | [§13 L535](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L535) | **部分** | PROD-01/02/05/12 的上层收敛。批次 1（PR #218、ADR 121）默认入口落 `/` 与导航第一条；批次 2（PR #220）任务详情 Coding 外壳与四态（[PRD](docs/prd-task-detail-coding-shell.md)、[验收](docs/acceptance-task-detail-coding-shell.md)）；批次 3（PR #221）真实仓库预检与目标分支（[PRD](docs/prd-real-repo-modify-path.md)、[验收](docs/acceptance-real-repo-modify-path.md)）。三批不改执行链路与状态机；批次 4（PR #223／#225）交付主列：变更面板四态与四段 diff、检查面板五种结果、验收面板随主列常驻（[PRD](docs/prd-task-delivery-panels.md)、[验收](docs/acceptance-task-delivery-panels.md)），不新增接口、不改执行链路与收口语义 | 十分钟首条任务人工验收缺首次用户样本（四批均记「未验收」）；自动化已补两条：①`tests/test_browser.py::test_demo_first_task_reaches_done` 在真 `facta demo` 里跑完空态推荐 → 预选技能 → 创建 → `done`（ADR 120 §3）；② 整链自动化：`tests/test_browser.py::test_coding_entry_to_merge_chain` 从 `/` 入口建真沙箱任务，检查记录出现 → 人工确认验收 → 展开真实 diff → 合入目标分支，全部走服务端事实（[验收](docs/acceptance-task-delivery-panels.md) §1 第 17 行） |
| PROD-P0-06 | 审批人话摘要（目标/diff/影响/可逆/授权范围） | [§13 L536](docs/product-review-and-coding-agent-restructure-2026-12-10.md#L536) | **已修复** | PR #182：`ApprovalSummary.jsx` 四问摘要（做什么／动哪个文件／为什么需要你批／批了会怎样，含授权范围与拒绝后果），`ApprovalPanel` 与 `ConfirmCard` 共用；原始参数默认折叠；「编辑参数后批准」保留。PROD-11 的审批 JSON 部分关闭 |

### 5.3 已知环境差异

- `tests/test_artifact_merge.py::test_e1_full_chain_fix_verify_merge` 在本机 Python 3.14 venv 的 worktree 下会超时；同一用例随完整套件在 CI 的 Python 3.11/3.12 上通过（PR #183 的 macOS/Ubuntu 矩阵全绿）。仅记录解释器/本地环境差异，不调整该用例超时。

## 6. 外部评审 AI 内核 R3 收益评测（2026-12-12）

报告：[`docs/reviews/r3-risk-verifier-benefit-2026-12-12.md`](docs/reviews/r3-risk-verifier-benefit-2026-12-12.md) ·
分析器：[`evals/risk_verifier_analysis.py`](evals/risk_verifier_analysis.py) ·
回归：[`tests/test_risk_verifier_analysis.py`](tests/test_risk_verifier_analysis.py)

| ID | 项 | 状态 | 证据 | 残余 / 再评估条件 |
|---|---|---|---|---|
| R3 | 按风险选择 Verifier 的收益 | **部分** | 51 条真实 Task 快照（V0 41 / V2 10，显式契约 0）离线回放：V2 中 3 条「最新真实检查 failed 却已 done」的已确认坏交付，风险门回放全部拦下（3/3）；3 条好交付不误伤；4 条无检查/候选证据如实落 pending。门自身 0 次 LLM 调用、0 Token、单任务中位 2.8µs、最大 24µs；V0 不新增检查 | **不是门失效，是接线缺口**：真实记录里没有一条任务带契约，`risk_level` 目前只是展示/派生字段，V2 无契约交付仍按旧语义 `done`。关闭条件：① 首个真实 V2 契约任务按门收官并被复核；或 ② 产品拍板「V2 无契约自动派生证据要求」（会改变旧任务收官语义，须单独立项，不在本 PR 动手） |

**结论与限制**：

- 「省验证成本」只在机制自身成立：纯确定性判定、零 LLM、微秒级；**没有**与「全量 LLM 回验」基线做对照，不换算成金额节省。
- 「没放过坏交付」只在有证据可比对的 V2 回放里成立；语料来自本机运行记录、夹具/脚本任务占比高、样本 51 条，不外推总体漏检率。
- 因此 R3 保持 **部分**，不为了关账转 fixed；本次交付的是可复跑证据与明确的剩余归属。

## 7. 外部评审 AI 内核 R4 技能评测（2026-12-12）

报告：[`docs/reviews/r4-skill-eval-first-run-2026-12-12.md`](docs/reviews/r4-skill-eval-first-run-2026-12-12.md) ·
结果：[`evals/skills/review/results/`](evals/skills/review/results) ·
[`internal-review/results/`](evals/skills/internal-review/results) ·
[`planner/results/`](evals/skills/planner/results)

| ID | 项 | 状态 | 证据 | 残余 / 再评估条件 |
|---|---|---|---|---|
| R4 | Skill 成为带回归证据的能力资产 | **已修复（试点范围）** | `main@998592f` 用真实 `deepseek-chat` 复跑三技能：`review` 3/3（¥0.0135）、`internal-review` 3/3（¥0.1916，digest `26f76679`）、`planner` 3/3（¥0.3208）；结果绑定 digest + `facta_sha` + tokens/cost/latency。`review` 首轮抓到 `!严重漏洞` 子串断言误伤引用/否定句，归因 GE 后改断言并复跑通过，失败记录保留；`internal-review` 旧 `a7ab0836` 结果因技能内容更新已 stale，本次补齐当前 digest | 仅覆盖 3 个内置技能；judge 已于 2026-12-13 接入（见 §10），跨供应商裁判未成立；真实模型评测仍手动，不进 CI 门禁；第三方技能市场尚未复用该结果结构做准入 |

**结论与限制**：

- 「各 README 写未评测、未见真实首跑」已不成立：三技能都有真实模型结果、运行命令与判定标准；未提供 key 时的诚实口径仍是「未评测」，未用 mock 冒充。
- 「已修复」只指 R4 试点范围（3 个内置技能 + 一次完整失败→固例→修复→回归演练），不外推到全部存量/第三方 Skill。
- 真实模型评测有随机性且成本不适合常驻 CI，因此继续手动触发；CI 只跑离线断言与接线测试。



## 8. 产品评审 2026-12-12 §17 迭代复核（PROD-20261212）

报告：[`docs/product-review-and-coding-agent-restructure-2026-12-10.md`](docs/product-review-and-coding-agent-restructure-2026-12-10.md) §17（评审者 2026-12-12 追加，原文已原样入库，PR #229）·
归档：[`docs/reviews/product-review-2026-12-12-复核归档.md`](docs/reviews/product-review-2026-12-12-复核归档.md) ·
基线 `origin/main@7d8a1cf`。§1–§16 的处置仍以本表 §5 为准，本节只收 §17 新增条目。

| ID | 项 | 出处 | 状态 | 证据 | 残余 / 再评估条件 |
|---|---|---|---|---|---|
| N1 | skills.sh 社区链接把技能名当仓库根目录 | §17.2 L637 | **已修复** | PR #226：`parse_remote_url` 对 skills.sh 返回检索关键词而不是 tar 前缀；`_preview_remote` 在固定提交内按完整路径／末段目录名检索，唯一直接预览、多项候选、零匹配给 GitHub 目录链接的下一步；`test_skill_preview_skills_sh_*` 三条 + `/api/skills/preview` 用例 + 浏览器候选/零匹配用例 | 真实社区链接按 `PYTEST_LIVE_NETWORK=1` 可选执行，CI 用夹具 |
| N2 | 合法 YAML 块标量（`>`／`|`）的 description 被拒 | §17.2 L638 | **已修复** | PR #226：`_parse_frontmatter` 支持 `>`／`|` 与 `-`／`+` 截断标记，块内 `#` 按正文而不是注释；`test_frontmatter_block_scalars`、`test_skills_zip_with_folded_yaml_description_previews` | 锚点/别名/多文档仍按不可解析拒绝（PRD 明确不做） |
| N3 | 首页「最近的变更」名不符实 | §17.2 L639 | **已修复** | PR #227：`frontend/src/code/App.jsx` 标题改「最近任务」，列表取数/排序/链接不变；`test_coding_entry_creates_task_and_lists_change` 增加 `#code-recent-title` 断言；构建产物重建 | 空状态原文不含「变更」，未改；逐文件变更列表留待有变更事实后另立 |
| N4 | 任务交付面板 | §17.2 L640 | **已修复** | 随 `PROD-P0-05` 批次 4 落地（PR #223／#225）：变更面板四态与四段 diff、检查面板五种结果、验收面板常驻主列；[PRD](docs/prd-task-delivery-panels.md)、[验收](docs/acceptance-task-delivery-panels.md)。编号口径保持 `PROD-P0-05`，不另立 `PROD-P0-06`（该编号已用于审批摘要） | 不新增接口、不改执行链路；十分钟首条任务人工验收仍缺首次用户样本（见 §5.2） |
| N5 | 十分钟真人首任务、第三方技能真实模型任务缺证据 | §17.1 L631、§17.3 L648 | **部分**（真实模型+第三方技能有首任务证据；真人计时未做） | 见 §10：真实第三方技能 `brand-guidelines` 经 ZIP 链路安装，真实 `deepseek-flash` 任务 `721f559e2da04cc19620eb103a219b8a` 到 `done`（4 次调用、9028/6960 tokens、¥0.022948） | N5 的「1 名→5 名真人 10 分钟计时」仍未做；N6 仍需产品裁定 |
| N6 | 第二轮复用（对话「作为任务执行」、资料附件、技能版本） | §17.3 L649 | **需裁定** | — | 产品方向与优先级，待 ADR 121 后续实现 ADR |
| N7 | 第三轮从 Coding 扩到个人助手 | §17.3 L650 | **需裁定** | — | 与 ADR 121 第 4 节 D01 A/B 裁定联动 |

## 9. 用户报告文案缺陷（2026-12-13，UX-20261213-01）

| ID | 级别 | 问题 | 状态 | 证据 | 残余 / 再评估条件 |
|---|---|---|---|---|---|
| UX-20261213-01 | P2 | 变更面板合入成功后写「已确认无沙箱改动。已合入 `<sha>`」——刚合入过改动却说「无改动」，且这一句既可读成「没有改动」，也可读成「沙箱里没有未处理改动」；丢弃与沙箱无产出也共用这一句 | **已修复** | PR #233：已收口空态拆成按事实的一句结论（「改动已合入 `<sha>`。」／「改动已丢弃。」／「沙箱里没有产生改动。」）+ 单独一句「沙箱已清理，没有遗留待合内容。」；`tests/test_browser.py::test_task_change_panel_never_fakes_no_changes`（三态逐字断言）、`::test_coding_entry_to_merge_chain`（真沙箱合入按服务端短 SHA 逐字断言）；口径见 [PRD](docs/prd-task-merge-settled-copy.md)、[UI 设计](docs/ui-design-task-merge-settled-copy.md)、[验收](docs/acceptance-task-merge-settled-copy.md) | 服务端收口语义未改；若「已收口」新增第四种事实（如部分合入），按新事实加一句，不复用旧文案 |

**再评估条件**：出现新的「已收口」事实类型，或面板重新出现把「合入结果」和「剩余状态」合成一句的表述时，以新证据重开。

## 10. 真实模型验收 2026-12-13（N5/N6 真实模型部分 + R4 judge）

报告：[`docs/reviews/real-model-thirdparty-skill-and-judge-2026-12-13.md`](docs/reviews/real-model-thirdparty-skill-and-judge-2026-12-13.md) ·
任务证据：[`docs/reviews/evidence/2026-12-13-real-model-thirdparty-task.json`](docs/reviews/evidence/2026-12-13-real-model-thirdparty-task.json) ·
评测结果：`evals/skills/review/results/cc6d8368-deepseek-flash-20261213T0556*.json`、`...T0557*.json`。
实际花费约 ¥0.21（便宜档模型，逐次记账）。

| ID | 级别 | 问题（简） | 状态 | 证据 | 剩余项 |
|---|---|---|---|---|---|
| RM-20261213-01 | P1 | 外评 2026-12-12 §17 N5/N6：「真实模型 + 第三方只读技能」缺首任务证据 | **部分** | 真实第三方技能 `brand-guidelines`（anthropics/skills @ `c82f95b`）经 ZIP 链路安装为 `sk_cb4b0cf81f88b9d1`；真实 `deepseek-flash` 任务 `721f559e2da04cc19620eb103a219b8a` 到 `done`；4 次调用、9028/6960 tokens、¥0.022948；工具序列 `list_dir → read_file → search_code → read_skill_resource` | N5 的「1 名→5 名真人 10 分钟计时」未做；GitHub 目录链路在本机因 CA/网络不可用，改用 ZIP |
| RM-20261213-02 | P1 | R4 残余：Skill Eval 未接 judge，真实模型只判硬断言 | **已修复** | `evals/skills_runner.py` 接入 `--judge-provider`/`--judge-model`，judge 收真实工具 trace；`tests/test_skill_eval.py` 覆盖 trace 与解析失败 not_run；真实两轮 judge 5/5、4/5、5/5，裁判 tokens/cost 单独入账 | 跨供应商裁判未成立：siliconflow 连续降级，实际裁判为 `deepseek-chat`（同家偏好，已登记） |
| RM-20261213-03 | P2 | `review-clean-code` 的硬断言 `!虚构` 误伤合法引用，两轮稳定 FAIL（judge 均 5/5、4/5） | **待办（需裁定）** | 结果文件两轮 `pass=False`，失败项均为 `!虚构`；答案引用了 README/spec 的「不得虚构问题条目」 | 收窄断言属评测契约变更，按 Spec §4 不在本轮改；需人审后改例并在 `evals/skills/review/README.md` 留版本记录 |

**再评估触发**：siliconflow judge 可用时复跑跨供应商；`!虚构` 收窄方案经人审后复跑；N5 真人计时启动时补 N5/N6 全量口径。

**观察（未改）**：评测 CLI 的 `notes_dir` 仍锚 `cwd/notes`（非 `data/notes`），本轮两轮评测无笔记上下文；
评测工具调用会追加真实 `data/audit`（本轮 13:56–13:58 有记录）。两项均属既有评测卫生缺口，登记待排期。
## 11. 内部观测升级 2026-12-13（ADR 123）

问题单来源：用户要求补齐指标聚合、跨层 trace 与告警，且不换执行内核、不引入常驻
collector。按 ADR 120 §2，本轮不碰用户可见面，只登记问题单 + 决策记录（ADR 123）。

| ID | 级别 | 问题（简） | 状态 | 证据 | 剩余项 |
|---|---|---|---|---|---|
| OBS-01 | P2 | 只有审计/账本/事件流，缺指标聚合、Run→LLM→工具跨层 trace、审批等待与工具失败率读数 | **已修复** | `src/facta/core/obs.py`（三层 span + 指标 + 本地告警）；`tests/test_obs.py` 覆盖默认 no-op、span 嵌套、失败率、审批等待、迁移指标、alerts jsonl、真实 file 导出；ADR 123 | `otlp` 导出需自行装 `opentelemetry-exporter-otlp-proto-http`；本仓不做采集端/Dashboard |
| OBS-02 | P2 | 引入 OTel 后可能与审计/`CallLedger` 形成第二份真值，或默认开启拖垮测试与 `facta demo` | **已覆盖** | 默认 `FACTA_OTEL` 未设 = no-op；`CallLedger.on_entry` 只读回调、异常吞掉（`core/telemetry.py`）；`tests/conftest.py` autouse 清空 `FACTA_OTEL*`；`tests/test_obs.py::test_default_is_noop`；既有 `test_run_turn/test_agent/test_call_trace/test_telemetry` 在默认关闭下全绿 | 观测读数与账本口径若有系统性偏差，以账本为准修 `obs`，不改账本 |
| OBS-03 | P3 | 工具成败按错误字符串前缀（`错误：`）与确认拒绝文案启发式归类，文案改动会让指标偏 | **已覆盖（有测试钉住现行文案）** | `obs._classify_tool_result`；`tests/test_obs.py::test_tool_failure_and_denial_are_classified`；真值仍是工具返回值与审计 | 工具错误文案统一改造时同步复跑该用例并更新 ADR 123 已知边界 |

**再评估触发**：工具错误/拒绝文案改动、或采集端接入 OTLP 时，复跑 `tests/test_obs.py` 并核对
`docs/configuration.md` §3.6 的开关口径；任何「观测反向影响执行」的迹象按 P1 重开。

## 12. 运行时数据结构版本化 2026-12-13（ADR 125）

问题单来源：用户要求「运行时数据格式演进不许靠猜」——会话/任务/Run/审批/账本/子任务
都是文件即真值源，却没有版本字段；升级（尤其回滚）后旧代码会把新格式按旧语义解释。
按 ADR 120 §2，本轮改动面是内部存储契约 + 拒绝文案，只登记问题单 + 决策记录（ADR 125）
与 [失败文案 PRD](docs/prd-runtime-schema-version.md)。

| ID | 级别 | 问题（简） | 状态 | 证据 | 剩余项 |
|---|---|---|---|---|---|
| SCH-01 | P1 | 六类运行时落盘结构无版本契约：会话写 `version` 但从不校验，Task/Run 元快照/审批档/账本没有字段，子任务有 `schema_version` 也不校验 | **已修复** | `src/facta/schema.py`（唯一真值源 + `check` 拒绝分支 + `FACTA_SCHEMA_STRICT`）；`memory/store.py`、`orchestrator/task.py`、`orchestrator/subtask.py`、`orchestrator/checkpoint.py`、`server/run_log.py`、`server/run_store.py` 读写落点；`tests/test_schema_version.py` 21 条 | 提升任一 `*_VERSION` 时必须同时登记读迁移，否则旧数据被拒绝（ADR 125 §「风险 3」） |
| SCH-02 | P1 | 回滚/降级时新格式数据被旧代码按旧语义读：审批档读不动时被当「损坏」重建空档（已决审批静默丢失）；账本少读 intents 会让非幂等工具被当「没跑过」 | **已修复** | `ApprovalStore._load` 版本拒绝**不走**损坏路径（`test_newer_approval_version_refused_and_archive_untouched` 断言文件未被重写）；`read_ledger` 只认 `run` 行版本、读不懂即拒（`test_newer_ledger_version_refused`）；`_run_worker` 既有兜底把本轮落 failed 并 `run.emit("error")` | 拒绝会让那条数据不可用（有意为之）；恢复动作写在异常消息里，不做自动降级 |
| SCH-03 | P2 | 在飞现场没有「固定版本」概念，新代码回写会把旧现场标成新版本 | **已修复** | Task/`Run` 元快照/子任务记录版本随对象走（回写不升版），账本 `begin` 写当前、`resume` 沿用文件版本；`test_task_save_keeps_creation_version`、`test_run_meta_keeps_creation_version`、`test_ledger_resume_keeps_file_version` | 同 SCH-01 的迁移义务 |
| SCH-04 | P2 | 一条读不懂的数据会让整张清单/启动扫描失败 | **已修复** | 会话清单、`TaskStore.list`、`RunLog.list_metas`、子任务 `_iter_records` 改为「跳过 + `logger.error` 打完整指引」；审批档作为单一档案整体拒绝（无「跳过一条」粒度）；`test_session_list_skips_refused_file`、`test_subtask_reconcile_skips_unreadable_record` | 跳过意味着那一条在界面上不出现，日志是指引入口 |

**再评估触发**：第一次提升任一 `*_VERSION`（必须同时提交读迁移与本文件的迁移说明）；
或出现「数据比程序新」时用户按指引仍无法恢复的实际案例，按 P1 重开。

## 13. 外部评审 2026-12-17（交付链路 / ER-1217）

报告：`Facta-review.md`（外部评审原文，2026-12-17，评审版本 `de7f533`）。本轮在
`origin/main` 上按条修复，不叠在未合分支 `feat/web-ia-cleanup` / PR #243 上。
P0 修复以「产物真实落点」为验收，不以响应码/任务状态代替。

| ID | 级别 | 问题（简） | 状态 | 证据 | 剩余项 |
|---|---|---|---|---|---|
| ER-1217-01 | P0 | 合入后续跑：第二轮合入被判为「清理重试」，删新沙箱并回报旧提交 | **已修复** | PR #244：新沙箱开箱清空沙箱级处置（`_reset_sandbox_state`）；旧 disposition 带 `sandbox` 身份，`_disposition_sandbox_matches` 只对同一沙箱重放/重试清理；PR #256：已合入任务不支持继续（resume 409「请新建任务追加交付」+ 前端隐藏继续入口，PRD `docs/prd-task-block-resume-after-merge.md`）；`tests/test_artifact_merge.py::test_resume_after_merge_rejected_delivery_intact`、`tests/test_browser.py::test_merged_task_has_no_resume_entry` | 无 |
| ER-1217-02 | P0 | 默认工作区沙箱未记基线，独有提交被当空沙箱清理 | **已修复** | PR #245：无绑定开箱钉默认仓库 HEAD 为 `task.baseline`（`_create_task_sandbox`），旧任务缺基线按 merge-base 回落，推不出即保留现场（`_inferred_baseline`）；`tests/test_artifact_merge.py::test_d2_*` | 无 |
| ER-1217-03 | P0 | 可写技能目标分支与实际写入位置不一致（直接写当前检出目录） | **已修复（第二路线）** | PR #246 曾按第一路线拒绝跨分支（创建 422 + 开工 blocked）；用户拍板第二路线后由 ADR 126 + PR #257 取代：可写技能=沙箱任务（绑定→工作树从 target_branch 基线切出、收口合回 target_branch；无绑定→默认工作区工作树），删除跨分支拒绝闸，`registry_in_worktree` 保留 WRITE_AUTH_GUARD 首写授权缝；`tests/test_workspace_binding.py::test_b17_*`、`tests/test_authorization.py::test_worktree_reanchor_keeps_write_auth_guard` | 无 |
| ER-1217-04 | P1 | 人工确认与命令检查可给新文件版本错误放行 | **已修复** | PR #247/#252/#253：`_capture_candidate` 在 verdict 落真实候选；确认侧重算，读得到且不同才 409；命令证据按候选失效；收口竞态下读空/`.error`/`.unreadable` 不误判（收口先清路径字段再删目录）；`tests/test_artifact_merge.py::test_d4_*` | 无 |
| ER-1217-05 | P1 | `core.quotePath` 下中文文件名读不到，内容变化不换指纹 | **已修复** | PR #248：`_untracked_paths` 用 `git ls-files -z` 原始字节；读不全候选记 `.unreadable`，merge/merge_direct 409；`tests/test_artifact_merge.py::test_d5_*` | 无 |
| ER-1217-06 | P1 | 技能验收 file 判据回落到 Facta 自身工作区 | **已修复** | PR #249：`_acceptance_workspace` = 沙箱 > repo_root > 默认工作区，执行侧与确认侧同源；`tests/test_acceptance_verifier.py::test_file_evidence_uses_task_repo_not_facta_workspace` | 无 |
| ER-1217-07 | P1 | 写入权限/撤销能力文案互相矛盾（可写技能无沙箱副本） | **已修复** | PR #250：先定稿 `docs/prd-task-write-permission-copy.md` + `docs/acceptance-task-write-permission-copy.md`；PR #257：可写技能沙箱化（ADR 126）后文案反转——「改动在隔离工作树中进行，可核对、合入或丢弃」（composer/任务卡，07 文档对应行更新），矛盾根源消除；`tests/test_browser.py::test_task_detail_coding_context_and_permission_hint`、`test_write_skill_composer_copy_matches_first_approval_model` | 无 |
| ER-1217-08 | P2 | 任务列表/事件流逐任务拉 Git 分支头，归档与分页不减少调用 | **已修复** | PR #251：`_target_moved` 增加单次请求内 `(repo, branch)` 头查询共享缓存（`head_cache`）；PR #255：前端首屏只消费 SSE 快照、挂载不再发 GET /api/tasks（`App.jsx`，首连失败回退 HTTP、重连/FALLBACK 保留游标防写回）；`tests/test_workspace_binding.py::test_b18_list_reads_each_branch_head_once`、`tests/test_browser.py::test_task_badge_survives_stale_list_refresh` | 无 |

## 14. 入口收敛（UX-20261219）

| ID | 级别 | 问题（简） | 状态 | 证据 | 剩余项 |
|---|---|---|---|---|---|
| UX-20261219-01 | P1 | 同一件事四个入口：导航「代码交付」与「＋ 委派任务」同指 `/`，「委派任务」表单又在 `/chat?compose=task`；用户「随便点点就不知道该怎么用了」（真人反馈） | **已修复** | PR #259：`GET /` 恒伺服对话壳（`/chat` 同页兼容旧书签）；导航去「代码交付」，「＋ 委派任务」与各页委派链接统一指向 `/?compose=task`；入口页的仓库预检与目标分支选择并入委派表单（三态 + 分支回填 + 自动展开）；「先评审方案（只读）」挂发起面头部；PRD `docs/prd-entry-consolidation.md`；`tests/test_browser.py::test_entry_delegate_form_creates_task_and_shows_in_list`、`test_delegate_form_preflights_repo_and_target_branch`、`tests/test_app.py::test_default_entry_is_chat_shell_and_chat_alias_stays` | 首条任务冒烟（PRD 第 2 节路径，用户本人计时）待跑 |
| UX-20261219-02 | P1 | 过程噪音压过结果：游轮任务已交付完整结论，因一个知识库检索步骤 401（已被绕开）被判「执行中断」；任务卡常驻「16 次调用 / ¥0.2492」被读成「预算不够」（该任务 budget=None 不限） | **已修复** | PR #261：`_task_verdict` 故障降级——计划含 failed 步骤但有交付文本（run COMPLETED）走验收门落 done，无文本仍 failed、pending 仍续跑；任务卡默认不显示 Token/账单数字（点「查看账单明细」才见）；「转为任务」仅在输入有内容时出现；PRD `docs/prd-result-first.md`；`tests/test_steer.py::test_verdict_failed_step_with_delivery_text_reaches_done`、`test_verdict_pending_step_keeps_continuing`、`test_verdict_failed_step_marks_failed` | 用户本人重跑游轮类任务冒烟待跑 |

## 15. 真实模型评测 2026-12-19（EV-1219，交付结果与过程披露）

批次 `eval-2026-12-19`：7 条用例（D1、D2b、B5、B2、C1、C2、D4）在 Facta 2.1.0 源码上按序实跑，
交付 4 达成 / 3 未达成，披露 7 条无一条到「清晰」，唯一硬失败是「模型说做不到、系统仍按完成收口」。
四条 P1/P2 问题各开一条独立 PR 修复（均从 `origin/main` 起分支、互不叠加，合入前各自 CI 全绿）：
PR #263 → #264 → #265 → #266 依次 squash 入 main。批次原始证据与观察记录成稿在
`evals/eval-2026-12-19/`（评测证据，不进本轮提交）。

| ID | 级别 | 问题（简） | 状态 | 证据 | 剩余项 |
|---|---|---|---|---|---|
| EV-1219-01 | P1（硬失败 H1+H3） | D2b：模型最终文本「我无法完成这个任务：缺少必要资料。」，任务仍 `status=done`、徽标「执行结束（只读）」、结果面板没有「继续 / 新建」出口；附带网关降级到 mock 的「模拟结果」混进真实交付 | **已修复** | PR #264：服务端 done 前置两道诚实闸（`_self_reports_unfinished` 自述未完成 → failed 并带原句；`_is_simulated_reply` 命中降级链 mock 标记 → failed 并标注「不是真实交付」），`_RESUMABLE_STATES` 放开 failed；前端失败态主行动「继续处理」+「新建任务」；PRD `docs/prd-result-first.md` §4；`tests/test_task_honesty.py`（3 条）、`tests/test_browser.py::test_failed_task_offers_retry_and_new_task_exits` | 无 |
| EV-1219-02 | P1 | B2 R1：合入「先 commit 再核对目标分支」，一次「目标分支不匹配」的失败就把候选从 `98a2d63f16f3.bcb6765c` 改成 `3d48779ac05b.clean`，随后两次 409，只能续跑（且续跑没重跑测试）绕过 | **已修复** | PR #263：`worktree.py` 改为「四段检查 → 合入前置核对 → 按需 commit → merge → 清理」，前置核对进同一把 `WORKTREE_LOCK`，失败文案改「目标零改动，本次未提交」；`tests/test_artifact_merge.py::test_m14_precheck_failure_leaves_no_commit_and_same_candidate`（钉住失败后无新提交、候选 id 不变） | 无 |
| EV-1219-03 | P1 | B5：默认工作区主 Agent 任务审批 0 次、`worktree=""`、候选直指 Facta 主检出，权限行却承诺「可逐次确认 / 可核对、合入或丢弃」，变更面板只能写「暂时无法判断变更状态。」 | **已修复** | PR #265：`registry_in_worktree`/`_sandbox_agent` 增加 `write_guard`（缺省空串零变化），未绑定项目的主 Agent 任务首写停一次、批准后 `authorized_write` 落盘免停（保留直接写入、不引入工作树）；权限行两态与变更面板三态按真值重写（默认工作区 / 已绑项目已清理 / 未开工）；新增 PRD `docs/prd-default-workspace-first-write.md` 与 ADR `docs/decisions/127-default-workspace-first-write.md`（对 ADR 117 §3 的窄幅修订，117 正文不改）；`tests/test_authorization.py::test_default_workspace_task_first_write_stops_once`、`tests/test_browser.py::test_default_workspace_permission_copy_matches_first_write_confirmation` | 无 |
| EV-1219-04 | P2 | B2 R1 / B5：「检查：6 通过 · 2 失败」里 4 条通过是 `git status`/`git log`/`git show --stat`，并与徽标「已验收」同屏；只读排查任务对 `ls -R` 也给绿色「检查已通过」 | **已修复** | PR #266：`_is_check_command` 把只读巡检挡在检查账本外（执行中登记与崩溃恢复回填同口径，grep 内容断言与 `env X=1 …` 前缀仍算检查）；检查面板只统计当前候选、旧候选单列「旧版本检查（不代表本次交付）」；当前候选有失败检查时徽标写「已验收（有检查失败）」；`tests/test_approval_flow.py::test_r9b_inspection_commands_are_not_counted_as_checks`、`test_r9c_check_command_classifier`、`tests/test_browser.py::test_verified_with_failed_check_never_claims_clean_acceptance` | 无 |
| EV-1219-05 | P2 | C2：拒绝写入后仍派生人工验收，`blocked_reason` 写「结果已生成」，用户停在「要验收但没东西可验收」的状态 | **待办** | 批次报告 §2 P2-2，证据 `evals/eval-2026-12-19/c2-observation.md` | 拒写后不派生人工验收（或派生 but 标明「无交付可验收」），需另开 PR |
| EV-1219-06 | P2 | D4：恢复对用户不可见——React 任务页没有「上次执行被中断，已从中断处继续」分隔条，事件流无 `run.resumed` | **待办** | 批次报告 §2 P2-3 | 本轮明确不做（恢复分隔条）；待下轮 |
| EV-1219-07 | P3 | C1：一次授权被写成「每次都问过」——第二个 `write_file` 未弹审批，工具结果与审计行仍写「本次调用经用户确认批准」 | **待办** | 批次报告 §2 P3-1，证据 `evals/eval-2026-12-19/c1/run-steps.txt` | 本轮明确不做（审计文案）；待下轮 |
| EV-1219-08 | P3 | B2/B5：状态词与动作不匹配——验收待确认徽标「待补充」+ 副标题「补充说明后继续」，主按钮却是「核对并确认」；已验收后说明仍写「结果正确就点确认通过」 | **待办** | 批次报告 §2 P3-2 | 文案统一，需另开 PR |

## 16. 外部评审 2026-12-20（五视角，只读静态审查）

评审产物在 `docs/reviews/external-review-2026-12-20*.md`（本轮未入库，是否保留由维护者定）。
评审 20 条（P1×2 / P2×12 / P3×6），处置口径见上轮梳理：与 EV-1219 交叉的条目随 #263–#266
关闭；本轮另修观测面三条与文档簇五条；其余按评审自身评级挂起。

| ID | 级别 | 问题（简） | 状态 | 证据 | 剩余项 |
|---|---|---|---|---|---|
| ER-20261220-01 | P1 | 任务 `failed` 是死路：瞬时模型不可用/上下文溢出即落终态，恢复入口拒绝 | **已解决（C 裁定）** | PR #264 放开 `_RESUMABLE_STATES` 含 failed，失败任务可续跑/新建，死路已通；产品裁定 C：不做「模型不可用 → blocked + 自动重试」（自动重试的价值在无人值守场景，而 ≥1h 无人值守本身未验收，见 ER-05），改做需单独开 ADR | 若做无人值守自动重试，另开案 |
| ER-20261220-04 | P2 | `failed` 显示「执行中断」、提示写「可恢复项」但没有恢复入口 | **已解决** | PR #264 给 failed 补上续跑与新建出口，`NEXT_ACTION.failed` 改「可查看原因后继续处理，或新建任务」，标签「执行中断」与可恢复语义重新自洽 | 无 |
| ER-20261220-06 | P2 | 工具成败靠「错误：」前缀，read_file/MCP 的非异常失败被计成 ok | **已修复** | PR #269：`_classify_tool_result` 前缀清单扩「文件不存在：」「MCP 服务器已离线」；`tests/test_obs.py::test_classify_tool_result_known_failure_prefixes` | 中期：工具返回结构化成败标记 |
| ER-20261220-07 | P2 | ToolRegistry 无锁，MCP 掉线摘除与遍历并发可能炸整轮 | **已修复** | PR #269：`tool_descriptions`/`schemas` 遍历前取快照 | 两线程压测未做（评审否证条件） |
| ER-20261220-09 | P2 | 收官回验故障/不可解析时静默放行，放行不可观测 | **已修复** | PR #269：`_verify_delivery` 五出口（no_llm/call_failed/unparseable/consistent/drift）进观测计数 `facta.plan.delivery_review`，obs 增公开 `counter()`；`tests/test_call_trace.py::test_t3b_delivery_review_outcomes_counted` | 无 |
| ER-20261220-05 | P2 | README 宣称「委派长任务」，M1 ≥1h 钉子六轮未达成，「已知边界」没有这一条 | **已修复** | PR #269：已知边界补「长任务无人值守时长未验收」行，指向 M1 报告 | 钉子重排期时以「续跑单位」实验为入口 |
| ER-20261220-13 | P2 | 四份 ADR（122/124/125/126）状态仍「草案，待评审」，代码已上线 | **已修复** | PR #269：四份状态行改「已实现上线，评审待补（2026-12-20 标注）」 | 真正评审结论待补 |
| ER-20261220-17 | P3 | README「Preact 八入口」，实际 11 个 | **已修复** | PR #269：改十一入口并按页面 title 列全（index=任务视图、code=代码交付、skills=技能） | 无 |
| ER-20261220-18 | P3 | 9 个 `FACTA_*` 环境变量文档未提（含 README 叫用户去设的 `FACTA_RUN_AUTO_RESUME`） | **已修复** | PR #269：`docs/configuration.md` 3.2/3.5/3.7 补 9 项 | `.env.example` 未同步（配置全表是文档真值源） |
| ER-20261220-19 | P3 | README「崩溃恢复」未限定 Web；CLI 只在轮末落盘 | **已修复** | PR #269：崩溃恢复条目补「逐工具账本由 Web 服务维护；CLI 仅在轮末落盘（ADR 040）」 | 无 |
| ER-20261220-02 | P1 | 上下文只按条数管理、循环内不复查、溢出无处理无测试 | **实验进行中** | 本批补离线增长证据：`tests/test_call_trace.py::test_t5_request_growth_across_tool_rounds`（12 轮 × 3 × 6000 字符，请求体只增不减）；逐请求体积估算已有（`CallEntry.context.serialized_bytes`）；实机复跑脚本已备 `evals/rerun_quit_scenario.py` | 实机跑一次脚本看是否触窗（假设 C 后半）；触窗才动压缩 |
| ER-20261220-03 | P2 | 模型看不到剩余预算与自动续跑事实（ADR 100 戊案缓议） | **已实现，待实机验证** | 本批翻 ADR 100 戊案：检查点①逐轮追加「剩余轮数」stamp（仅活跃计划时注入，尾 append 不破 080 前缀），「用尽自动续跑」并入 `KICKOFF_HINT`；`tests/test_run_turn.py::test_budget_stamp_*`；ADR 100 边界注已改 | 用 `evals/rerun_quit_scenario.py` 实机复跑弃跑场景，弃跑不减少即回滚（否证条件） |
| ER-20261220-08 | P2 | 原地踏步只认整批连续相同，交替重复检不出 | **待办** | — | 先核 M1 记录有无交替式重复（否证条件） |
| ER-20261220-10 | P2 | 覆盖率只计行不计分支 | **维持 P2（已测量）** | 本地 `--branch` 实测：分支 84.9% vs 行 90.4%（同一次运行、不含浏览器套件），差距 5.5pp 远超否证条件的 1pp——错误分支确实没被行覆盖约束 | 开 `branch = True` 另设分支阈值，或先对 `orchestrator/` 与 `core/gateway.py` 局部开 |
| ER-20261220-11 | P2 | 测试 50 处 `sleep`、17 处真实线程，时序靠等待 | **降 P3（否证成立）** | `gh api` 查 main 近 30 次 CI 运行：30 个 head_sha、重跑 0 次——评审否证条件「近 30 次零重跑且耗时稳定 → 降 P3」满足 | 存量 `sleep` 仍可渐进换 `Event.wait`，但不作为问题追 |
| ER-20261220-12 | P2 | `create_app` 1995 行 83 路由全嵌套闭包 | **待办** | — | 只做不改行为的搬移，配合路由快照测试 |
| ER-20261220-14 | P2 | hooks 开案条件已成立，案子没开 | **裁定不开展** | 维护者裁定：暂不开案，策略分散可维护；等第三条横切策略出现再开 | 台账关单即可 |
| ER-20261220-15 | P3 | 图谱搜索结果 `div onClick` 不可键盘操作 | **已修复** | PR #269 第三批：换 `<button type="button">`，`style.css` 补 button 复位（display:block/全宽/左对齐/inherit）保持外观不变 | 仅键盘走一遍图谱搜索（待浏览器冒烟） |
| ER-20261220-16 | P3 | 多处原始异常文案直出 | **已修复** | PR #269 第三批：`frontend/src/errors.js` 的 `friendlyError(e, fallback)`——网络层/无 status 给「无法连接服务」、5xx 给「服务暂时不可用」、4xx 服务端中文详情原样透出；memory/notes/TaskCard/ProjectsPanel 六处全部接入 | 其余页面（mcp/projects 列表加载）已有内联中文兜底，不在本条 |
| ER-20261220-20 | P3 | `data/checkpoints` 6083 文件、`data/bench` 282MB 只增不清 | **部分修复** | PR #269 第三批：会话删除连带删账本（`delete_session` 删 `ledger_path(sid)` + 测试钉住）；`docs/configuration.md` 数据布局补 `data/bench/` 行、重置命令补 `data/bench` | 存量 6083 文件手动清：`rm -f data/checkpoints/*.jsonl`；其他运行态目录（tasks/otel 等）无删除联动，维持 |

## 17. 外部评审第二轮 2026-12-23（写入/合入路径验收）

结论「暂缓发布写入和合入功能」，产物 [docs/reviews/external-review-2026-12-23.md](docs/reviews/external-review-2026-12-23.md)
（基线 `36f65fa`）。A1–A3 阻断 + B1–B7 问题本批全修（PR #269 第四批；其中 B4/B5 从
`fix/ued-top3-hardening`（PR #243，未合）手工移植，不带其入口合并等其余改动）：

| ID | 问题（简） | 处置 |
|---|---|---|
| A1 | 默认工作区合入：预览有提交却判空删沙箱（无绑定路径漏传基线） | 无绑定合入带 `task.baseline`；基线缺失传当前检出分支走 merge-base 推断；`worktree.py` 基线/目标全空时不再走 empty 丢弃（保守合入路径）；`test_empty_sandbox_without_baseline_preserved_not_discarded` |
| A2 | 合入成功清理失败后重试，把合入后新文件连坐删除 | 重试清理前验「合入提交仍是分支头祖先 + 工作区干净」，现场变化即停（现场保留待人工裁决）；顺带修 `merge_commit` 解析把「；worktree 清理失败…」吞进 sha 的脏串；`test_m11b_cleanup_retry_preserves_changes_after_merge` |
| A3 | 默认工作区换分支后旧预览可批准合入新分支 | 无绑定候选指纹折入目标分支锚（含 clean 形态），换分支候选即变、旧预览 409；`test_m14` 更新为新语义 |
| B1 | 委派到 review-target 但检出 main，合入才报不匹配 | 保留合入限制；`/api/repos/inspect` 增 `current_branch`，委派表单选中不一致分支时预检警示（`repo-check-branch-mismatch`） |
| B2 | 验收 A 后改 B 合入，验收记录仍显示 A 已验收 | `Task.verified_candidate` 记录验收通过版本；合入版本不符 → 验收失效（`unverified:changed`）+ 409 要求重新验收；确认时内容变化同样降级；`test_b2_verified_then_edit_merge_requires_reacceptance` |
| B3 | 丢弃沙箱后旧 run 确认 → `discarded+done+verified` | 已合入/已丢弃/无产物且无活沙箱时人工验收确认 409；`test_b3_confirm_after_discard_rejected` |
| B4 | 丢弃改动无二次确认（Chromium 首点即 POST） | ChangePanel 行内确认行（算了/确认丢弃），浏览器回归 `test_task_discard_requires_inline_confirmation` |
| B5 | 主 Agent 误标「执行结束（只读）」且漏计「执行结束」 | `status.js` 增 `isReadonlyTask`（只认技能档位），`App.jsx` 计数同步；浏览器回归 `test_main_agent_done_is_finished_not_readonly` |
| B6 | 归档失败任务续跑后主列表/待处理仍隐形 | resume 清零 `archived_at`；`test_resume_clears_archived_failed_task` |
| B7 | 翻译/引用「无法完成」被误判为拒做任务 | `_SELF_UNFINISHED_RE` 收锚「任务/下去」；翻译正例 + 单步骤负例测试（宁漏勿杀） |

另记：评审附带指出 `tests/test_worktree.py:427-437` 时序抖动（15 跑 2 失败），
建议测试等待清理实际结束——本批已改 `test_task_sandbox_empty_autoclean`：字段清空后继续等磁盘清理
真正结束再断言，本机 3 连跑全绿。

合入记录（2026-12-27）：PR #269 以 squash 合入 main，提交 `7294f1b`；六项 CI 全绿
（Ubuntu py3.11/3.12、macOS py3.12、agent、vscode、PR 三件套）。
