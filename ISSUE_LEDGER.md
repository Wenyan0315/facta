# 问题台账（ISSUE_LEDGER）

> 一页式台账：外部评审、M5 复审与巡检发现的在册问题，逐条记录**级别 / 证据 / 状态 / 再评估条件**。
> 状态口径：`已修复`（代码与回归证据齐）、`已覆盖`（有回归测试钉住，无需改码）、
> `部分`（主路径已修，残余有明确归属）、`待办`（未处理）、`搁置`（用户明确暂不处理）、`未到期`（触发信号未成立）。
>
> 维护规则：每轮评审先按 ID 对账并更新本表；本表只记录现状，不充当发布门禁。
> 历史巡检的 87 项细节仍在 [`docs/robustness-patrol.md`](docs/robustness-patrol.md)，本表只收口高优先级与跨轮次条目。

## 1. 外部评审 2026-12-05（ER-20261205）处置表

复核日期 2026-12-06，基线 `main @ 1c1aedb`。状态以当前代码/测试为准，不以外评原文或旧台账为准。
外评报告是评审工作区的未入库材料（`docs/reviews/external-review-2026-12-05.md` 与 `-issues.md`），
轮次索引见 [`docs/reviews/README.md`](docs/reviews/README.md)。

| ID | 级别 | 问题（简） | 状态 | 证据位置（当前 main） | 剩余项 |
|---|---|---|---|---|---|
| ER-01 | P1 | 未绑定项目时默认以 Facta 仓库为工作区，界面/文档未说明 | **部分** | `composer.js` 默认工作区明示 + write 档警示；`tests/test_browser.py::test_default_workspace_note_*`；`docs/getting-started.md:171` | 默认工作区**行为**未改（ADR 117 裁定）；仅明示落点与写风险 |
| ER-02 | P2 | pytest 写真实 `data/checkpoints`、`data/recall_xray.jsonl` | **已修复** | `tests/conftest.py:27-74`：session 级 checkpoint sink + 逐用例隔离 checkpoint/x-ray/失败台账/用户记忆；`.github/workflows/ci.yml:79-134` data/git/worktree 卫生闸 | 无（2026-12-06 mac CI 抓到晚到 worker 写真实 checkpoint，已由 session sink 补强） |
| ER-03 | P2 | 浏览器测试在真实仓库登记 worktree/分支 | **已修复** | `tests/test_browser.py:147-159` 用 `FACTA_AGENT_WORKSPACE` 指向 session 级临时 Git 仓；CI 比对 worktree/分支基线 | 无 |
| ER-04 | P2 | `data/approvals.json` 与未跟踪笔记无 ignore/备份说明 | **已修复** | `.gitignore:28`（approvals）、`:44/:48`（笔记与 sidecar）；`docs/configuration.md:162-190` 数据表/重置/资产说明 | 无 |
| ER-05 | P2 | Web 服务不校验 Host/Origin | **已修复** | `src/facta/server/app.py:2329` 起 Host/Origin/`Sec-Fetch-Site` 中间件；`tests/test_app.py:735-760` 两条守卫用例 | 无 |
| ER-06 | P2 | `facta demo` 子进程仍读仓库 `.env`，联网工具进演示菜单 | **已修复** | `src/facta/demo.py:34-36` 隔离键、`:164-167` 写入子进程 env；`tests/test_demo.py:107-120` 断言真实 key 不泄漏 | 无 |
| ER-07 | P2 | 技能 Run 省略 `repo_root` 时不跟随 `FACTA_AGENT_WORKSPACE` | **已修复** | `src/facta/server/app.py:2420-2423` 改走 `default_repo_root()` | 无 |
| ER-08 | P2 | 安装提示 `pip install "facta[web]"` 不可执行 | **已修复** | `docs/troubleshooting.md:263` 改为本地 wheel 路径 / `-e ".[web]"` | 无 |
| ER-09 | P2 | 文档称 wheel 不带演示数据，与 #141 后事实相反 | **已修复** | `docs/getting-started.md:184`、`docs/troubleshooting.md:222-226` 改为「随包示例，`facta demo` 灌入」 | 无 |
| ER-10 | P2 | 支持口径 3.11+ 但 CI 只验 3.12，macOS seatbelt 不跑 | **已修复** | `.github/workflows/ci.yml:17-26` 覆盖 Ubuntu 3.11/3.12 + macOS 3.12；main run `47603108631` 四 job 全绿 | `macos-13` 在本账户不可用，实际用 `macos-latest` |
| ER-11 | P2 | v2.0.0 后大量修复未发布，无 wheel 渠道 | **搁置** | `README.md:85` 标注源码版本 `2.0.0` | 2.1.0 发布流程（用户口径本轮不碰） |
| ER-12 | P2 | 无问题台账、评审轮次索引、M5 验收报告、SECURITY | **已修复** | PR #145：`ISSUE_LEDGER.md`、`docs/reviews/README.md` 轮次索引、`m5-acceptance-report.md`、`SECURITY.md`、README 导航 | 无 |
| ER-13 | P2 | 语义检索降级在界面不可见 | **已修复** | `src/facta/server/static/app.js`（`loadEnvBadge`）消费 `rag_mode`/`rag_reason`：降级显示「检索 词袋（降级）」、`title` 给出原因；`tests/test_browser.py::test_env_badge_shows_rag_degradation` 用真降级服务断言；README / getting-started / troubleshooting 同步 | 无 |
| ER-14 | P3 | README ADR 计数过期（118→119） | **已修复** | `README.md:152-153`、`:245`、`:277`、`:279` 均为 119 | 无 |
| ER-15 | P3 | README 结构描述漂移（入口数/evalkit 位置/模块树） | **已修复** | `README.md:175` 八入口；`:234-241` 模块树含 `evalkit/` 与 `demo.py` | 无 |
| ER-16 | P3 | demo 横幅在 stdout 非终端时丢失 | **已修复** | `src/facta/demo.py:168-169` `exec` 前 `flush()`；`tests/test_demo.py:135-142` 断言 flush | 无 |
| ER-17 | P3 | 空数据根重建图谱返回 500 | **已修复** | `app.py:3522-3532` 捕获 `FileNotFoundError/RuntimeError` 返回 503 | 无 |
| ER-18 | P3 | `.env` 权限、CI permissions、actions 弃用、`graph.json` 入库 | **部分（设计冲突）** | `.github/workflows/ci.yml` 已有 `permissions: contents: read` 与 actions v5/v6；`.env` 本地 `chmod 600` | **`data/graph.json` 未按运行态移除**：与 ADR 035（graph.json 进 git）、ADR 052（记忆写围栏含 graph.json）、`docs/architecture.md:139`、`docs/configuration.md:153/189` 冲突；需先改设计口径 |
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
- **ER-18 graph.json 残余**：与 ADR 035（进 git）、ADR 052（写围栏）及 `docs/architecture.md` / `docs/configuration.md` 的资产口径冲突；要按运行态移除，须先改 ADR 与文档，再 `git rm --cached` + `.gitignore`。本轮只登记冲突，未动。
- **ER-11**：进入 2.1.0 发布流程时复评；发布后关闭。
- **M5-FU-01/02/03/04**：若相关代码重构触及归属校验、候选指纹或审批恢复，先跑对应 R1–R11 回归，再更新本表。
- **任何标 `已覆盖` 的条目**：只证明有回归测试钉住；真实仓库 + 真实模型试用仍按 `m5-acceptance-report.md` §未覆盖 执行。

## 4. ER-18 `data/graph.json` 专项复核（2026-12-06）

- **现状**：`data/graph.json` 仍被 Git 跟踪，`.gitignore` 未忽略；技术上可由 `POST /api/graph/rebuild`
  或 `sync_graph` 从 `data/notes` 再生（重建接口在空/缺目录时返回 503，不是 500）。
- **未按运行态移除的原因**：与现有设计冲突——
  - ADR 035 五拍板之一即「**graph.json 进 git**」，定位是 notes 的结构化投影、可审查可 diff 的知识资产；
  - ADR 052 把 `graph.json` 列入 `MEMORY_WRITE_FENCE`（notes / learned / graph.json），按记忆资产管理；
  - `docs/architecture.md:139` 与 `docs/configuration.md:153/189` 都写明「进 git」「是资产，不是缓存，不要直接删」。
- **结论**：按用户「冲突就先只报告不动手」的口径，本轮不执行 `git rm --cached` 与 `.gitignore` 变更。
  若确认要转运行态，需先改 ADR 035/052 与上述文档口径，再移除跟踪并补「可由重建接口再生」说明。
