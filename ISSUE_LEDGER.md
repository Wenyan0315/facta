# 问题台账（ISSUE_LEDGER）

> 一页式台账：外部评审、M5 复审与巡检发现的在册问题，逐条记录**级别 / 证据 / 状态 / 再评估条件**。
> 状态口径：`已修复`（代码与回归证据齐）、`已覆盖`（有回归测试钉住，无需改码）、
> `部分`（主路径已修，残余有明确归属）、`待办`（未处理）、`搁置`（用户明确暂不处理）、`未到期`（触发信号未成立）。
>
> 维护规则：每轮评审先按 ID 对账并更新本表；本表只记录现状，不充当发布门禁。
> 历史巡检的 87 项细节仍在 [`docs/robustness-patrol.md`](docs/robustness-patrol.md)，本表只收口高优先级与跨轮次条目。

## 1. 外部评审 2026-12-05（ER-20261205）

报告是评审工作区的未入库材料（`docs/reviews/external-review-2026-12-05.md` 与 `-issues.md`），
条目状态以本表为准；轮次索引见 [`docs/reviews/README.md`](docs/reviews/README.md)。

| ID | 级别 | 问题 | 状态 | 证据 / 处置 |
|---|---|---|---|---|
| ER-01 | P1 | 未绑定项目的任务默认以 Facta 仓库为工作区，文档与界面未说明 | **部分** | 明示已做：composer 默认工作区文案 + write 档醒目警示，`docs/getting-started.md` 写明落点；测试 `tests/test_browser.py::test_default_workspace_note_*`。行为未改（ADR 117 已裁定，用户口径不推翻） |
| ER-02 | P2 | pytest 写真实 `data/checkpoints`、`data/recall_xray.jsonl` | **已修复** | PR #143：`tests/conftest.py` autouse 把 checkpoint/x-ray/失败台账/用户记忆指到 `tmp_path`；CI 增加 data 哈希闸 |
| ER-03 | P2 | 浏览器测试在真实仓库登记 worktree/分支 | **已修复** | PR #143：`FACTA_AGENT_WORKSPACE` 指向 session 级临时 Git 仓；CI 比对 worktree/分支列表 |
| ER-04 | P2 | `data/approvals.json` 与未跟踪笔记无 ignore/备份说明 | **已修复** | PR #142：`.gitignore` 纳入 `data/approvals.json`；`docs/configuration.md` 补数据表与重置命令 |
| ER-05 | P2 | Web 服务不校验 Host/Origin | **已修复** | PR #142：`TrustedHostMiddleware` + Origin/`Sec-Fetch-Site` 校验；`tests/test_app.py` 守卫用例 |
| ER-06 | P2 | `facta demo` 子进程仍读仓库 `.env`，联网工具进演示菜单 | **已修复** | PR #142：`demo.py` 启动前清空搜索/路由凭据键；`tests/test_demo.py` |
| ER-07 | P2 | 技能 Run 省略 `repo_root` 时不跟随 `FACTA_AGENT_WORKSPACE` | **已修复** | PR #142：`_resolve_repo_root` 改走 `default_repo_root()`（`app.py:2420-2423`） |
| ER-08 | P2 | 安装提示 `pip install "facta[web]"` 不可执行 | **已修复** | PR #142：提示改为 `-e ".[web]"` 或本地 wheel 路径（`docs/troubleshooting.md`） |
| ER-09 | P2 | 文档称 wheel 不带演示数据，与 #141 后事实相反 | **已修复** | PR #142：getting-started / troubleshooting 口径改为「随包示例，`facta demo` 灌入」 |
| ER-10 | P2 | 支持口径 3.11+ 但 CI 只验 3.12，macOS seatbelt 不跑 | **已修复** | PR #144：矩阵覆盖 Ubuntu 3.11/3.12 + macOS 3.12；macOS 首跑还暴露并修了 Homebrew Cellar 误判 |
| ER-11 | P2 | v2.0.0 后大量修复未发布，无 wheel 渠道 | **搁置** | 用户明确 2.1.0 发布口径本轮不碰 |
| ER-12 | P2 | 无问题台账、评审轮次索引、M5 验收报告、SECURITY | **已修复** | 本 PR：新增本文件、[`docs/reviews/README.md`](docs/reviews/README.md) 轮次索引、[`m5-acceptance-report.md`](m5-acceptance-report.md)、[`SECURITY.md`](SECURITY.md) |
| ER-13 | P2 | 语义检索降级在界面不可见 | **已修复** | PR #142：`/api/status` 增加 `rag_mode` + 原因，侧栏徽章展示（`app.py:2703-2709`） |
| ER-14 | P3 | README ADR 计数过期（118→119） | **已修复** | PR #142：README 五处改 119，architecture 索引补 119 |
| ER-15 | P3 | README 结构描述漂移（入口数/evalkit 位置/模块树） | **已修复** | PR #142：八入口、`src/facta/evalkit/`、模块树补齐 |
| ER-16 | P3 | demo 横幅在 stdout 非终端时丢失 | **已修复** | PR #142：`exec` 前 `sys.stdout.flush()`；`tests/test_demo.py` 断言 flush |
| ER-17 | P3 | 空数据根重建图谱返回 500 | **已修复** | PR #142：与 `notes/sync` 同款捕获，返回 503（`app.py:3522-3531`） |
| ER-18 | P3 | `.env` 权限 644；CI 无 permissions；actions Node 20 弃用；`graph.json` 入库 | **部分** | PR #142：CI `permissions: contents: read`、actions 升 v5/v6；`.env` 已本地 `chmod 600`。残余：`data/graph.json` 是否继续入库随 ER-01 口径未定 |
| ER-19 | P3 | 零散文档漂移（入口数/评审命名/验收数字） | **已修复** | PR #142：getting-started 改「四个入口」；评审命名含后缀；验收数字更新 |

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

- **ER-01 行为侧 / ER-18 残余**：默认工作区策略一旦拍板（或用例反馈「任务跑错目录」），连同 `data/graph.json` 入库策略一起复评；「明示」与写风险提示已落地，行为本身仍维持 ADR 117 裁定。
- **ER-11**：进入 2.1.0 发布流程时复评；发布后关闭。
- **M5-FU-01/02/03/04**：若相关代码重构触及归属校验、候选指纹或审批恢复，先跑对应 R1–R11 回归，再更新本表。
- **任何标 `已覆盖` 的条目**：只证明有回归测试钉住；真实仓库 + 真实模型试用仍按 `m5-acceptance-report.md` §未覆盖 执行。
