# Facta 内部评审 · 第二轮（2026-12-01）

> 评审角色：`data/skills/internal-review.md`（只读、多职能、证据优先）。
> 复核基线：第一轮 [internal-review-2026-11-30](internal-review-2026-11-30.md)；代码基线 `f64c330`（PR #99 squash 后的 main）。
> 证据强度：本地全量 `pytest` 1242 passed / 7 skipped；`ruff`、`mypy`（70 files）通过；PR #99 CI 全绿后合并。运行过关键回归，其余为静态阅读。

## 1. 一句话结论

上一批 P1/P2/P3 的修复**全部落地且带回归断言，未发现功能回归**；但 IR-06 只补了文档、没有界面入口，IR-07 有了用例却未真实首跑，另有 CI 浏览器抖动与两处治理缺口。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 黄 | 检查真值与待确认表达已修正；内部评审仍无任务页入口，用户不会自然想起它 | `frontend/src/tasks/App.jsx:250`；`README.md` 无对应条目 |
| UED / 交互 | 绿 | 检查真值、单徽章、主行动「去确认」均已修正，桌面与 390px 有断言 | `frontend/src/tasks/TaskCard.jsx:227,280`；`tests/test_browser.py:348,457` |
| 研发 | 黄 | 全量 1242 passed；但合并后 main 首次 CI 因浏览器用例抖动失败，绿色可信度被削弱 | CI run `46442116429`（重跑后 success） |
| 架构 | 绿 | 归属锚点改为公共仓库根，校验前移；架构文档与实现同步 | `src/facta/server/app.py:1442`；`docs/architecture.md:103` |
| 可靠性 / 安全 | 绿 | 归属冲突有前置预防 + 零删除恢复；同步等待有界；resume 原子入队 | `app.py:1784,2347,2839`；三条新回归 |
| 评测 / 可观测性 | 黄 | internal-review 有 3 条用例但未首跑；新角色 planner 完全无 eval | `evals/skills/internal-review/README.md` |

## 3. 上轮对账

| 条目 | 上轮严重度 | 状态 | 证据 |
| --- | --- | --- | --- |
| IR-20261130-01 检查真值误报 | P1 | **已修复** | `TaskCard.jsx:227` 仅全 passed 才写通过；6 种状态组合 + 失败态断言 `tests/test_browser.py:457` |
| IR-20261130-02 沙箱归属冲突 | P1 | **已修复** | 公共根归属 `app.py:1442`、开工前校验、`rebind` `app.py:1784`、界面按钮 `TaskCard.jsx:432`；用例 `tests/test_workspace_binding.py:610,628,665` |
| IR-20261130-03 同步等待无上限 | P2 | **已修复** | 默认 900s / 上限 1800s `app.py:262-265,2347`；`tests/test_app.py:254` |
| IR-20261130-04 并发 resume 覆盖说明 | P2 | **已修复** | 检查+置 queued 收进 `sched_lock` `app.py:2839`；`tests/test_queue.py:277` 断言 `[200, 409]` |
| IR-20261130-05 重复「待你处理」 | P2 | **已修复** | `pending-badge` 已移除（grep 0 处）；主按钮「去确认」`TaskCard.jsx:280`；桌面+390px 断言 `tests/test_browser.py:348` |
| IR-20261130-06 评审入口 | P2 | **部分修复** | `docs/reviews/README.md` 已写清用法；但任务页空态仍只有 `preset=review`（`App.jsx:250`），README 主入口仍未提 |
| IR-20261130-07 评审无 eval | P2 | **部分修复** | 3 条用例与夹具已落盘；未真实模型首跑，README 如实写「未评测」 |
| IR-20261130-08 架构文档滞后 | P3 | **已修复** | `docs/architecture.md:3` v0.135、`:103` 技能已落地 |

对账结论：6 修复 / 2 部分 / 0 未修 / 0 复发；未发现由这批修复引入的功能回归。

## 4. 新问题

### IR-20261201-01｜研发 / 可观测性｜P2｜浏览器用例在 CI 上抖动，main 首跑红

- **证据**：合并后 main 的 CI run `46442116429` 失败：`test_review_workbench_project_template_and_human_acceptance[review]` 等 `确认通过` 按钮 30s 超时；`test_shared_composer_preserves_draft_and_only_sends_chat` 收尾 `proc.wait(timeout=5)` 抛 `TimeoutExpired`（`tests/test_browser.py:108`，2026-12-01 更正：是收尾等待，不是启动等待）。同内容 PR 上 CI 全绿，重跑失败任务后 success。
- **影响**：main 的绿灯不可全信；每次都要人工判断「真失败还是抖动」，会掩盖真实回归。
- **建议**：测试服务器启动等待从 5s 提高（例如 15s）并对浏览器用例增加一次重试；重试后仍失败才算红。

### IR-20261201-02｜评测｜P3｜规划角色没有 eval

- **证据**：`evals/skills/` 现为 `review/` 与 `internal-review/`，`planner` 无用例。
- **影响**：新角色是否稳定输出优先级/依赖/拍板项无从比较，与 IR-07 同构。
- **建议**：复用 internal-review 的夹具与 runner，补 1–2 条（正常报告 + 证据不足）用例。

### IR-20261201-03｜文档｜P3｜计划与 Spec 的验收链断开

- **证据**：`docs/reviews/plan-2026-11-30.md` §2 指向「Spec §10」执行记录，但 `docs/spec-task-center-simple-mode.md` 中无 `IR-20261130-03/04` 记录。
- **影响**：后续评审按图索骥找不到 IR-03/04/06/07/08 的验收证据，只能重新找提交。
- **建议**：要么在 Spec 补一节本轮验收，要么把计划里的链接改指向具体提交与新报告。

### IR-20261201-04｜研发 / 仓库卫生｜P3｜`frontend/index.html` 从未跟踪，且不是构建产物

- **证据**：Vite 构建入口是 `tasks/memory/graph/notes/mcp/review/brief/projects.html`（`frontend/vite.config.mjs:17-24`），产物落 `src/facta/server/static/fw/`；`frontend/index.html` 是无历史、未被忽略的本地跳转页（meta refresh → `/fw/tasks.html`），mtime 早于所有构建。
- **影响**：每次 `git status` 都出现噪声；新人无法判断它是源码还是遗漏。
- **建议**：明确归属——作为开发便利就提交并说明，否则加入 `.gitignore` 或删除。**需要用户拍板**。

## 5. 待验证假设

1. CI 抖动是资源竞争，不是确定性失败——目前只有“重跑一次通过”的单轮证据。
2. 归属校验前移可能把「分支已删但 worktree 仍在」的旧任务判 blocked；本轮未扫描全量历史任务，建议抽样 `data/tasks/`。
3. `rebind` 对跨仓库绑定任务只返回 failed（要求重建任务）是否可接受，需产品确认。

## 6. 下轮三件事

1. 让 internal-review 的 3 条 eval 真实首跑并记录结果（未跑前继续标「未评测」）。
2. 补 IR-06 剩余入口：任务页空态增加「内部评审」预设，README 主入口提一句。
3. 加固浏览器 CI：提高测试服务器启动等待并加一次重试（IR-20261201-01）。