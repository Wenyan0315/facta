# 验收：真实仓库改造路径（P0-05 第三批）

- 日期：2026-12-12 ｜ 环境：macOS（本地）+ GitHub Actions（ubuntu-22.04 / macos-latest，py3.11–3.12）
- 关联 PRD：[prd-real-repo-modify-path](prd-real-repo-modify-path.md)
- 关联 ADR：[121-code-delivery-default-scenario](decisions/121-code-delivery-default-scenario.md)

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 空态给下一步 | 打开 `/` | 「还没选择仓库。选一个仓库或填写路径后会自动检查。」 | 通过 | `tests/test_browser.py::test_coding_entry_preflights_repo_and_target_branch` |
| 2 | 检查中 | 压住 `/api/repos/inspect` 后选仓库 | 「正在检查仓库…」，表单不空白 | 通过 | 同上 |
| 3 | 检查成功 | 选已登记仓库 | 出现「目标分支」下拉（缺省当前检出分支）与「只读优先…」说明 | 通过 | 同上 |
| 4 | 分支进入任务 | 选 `alt-branch` → 填目标 → 开始任务 | 任务详情 `target_branch == alt-branch` | 通过 | 同上 |
| 5 | 检查失败可行动 | 自定义路径填非 Git 目录并离开输入框 | 「仓库检查未通过：不是 Git 仓库…」+「重试检查」 | 通过 | 同上 |
| 6 | 失败时提交被拦 | 失败态直接点「开始任务」 | 「仓库检查未通过：<理由>。修正后重试。」 | 通过 | 同上 |
| 7 | 既有入口链路不回归 | 选仓库 → 目标 → 开始 → 回 `/` | 仍然跳任务详情、「最近的变更」出现该任务 | 通过 | `tests/test_browser.py::test_coding_entry_creates_task_and_lists_change` |

## 2. 首条任务冒烟

- [ ] 环境：干净树 / 全新数据根 / 命令：`bash scripts/start.sh --mock`
- [ ] 受试者：未读过 README 与 docs 的 ____（本批未招募）
- [ ] 起点：仓库地址 +「把第一条任务跑起来」｜终点：任务面板出现 `done` 任务且结果可打开
- [ ] 计时：____ → ____，总计 ____（上限 10:00）
- [ ] 终点是任务面板出现 `done` 任务且结果可打开，不是「服务已启动」
- [ ] 全程未接受口头指路、未打开 README / docs
- 首个卡点：____ → 问题单：____
- **未验收原因**：本批只把仓库预检与分支选择提前到入口页，未安排新的首次用户样本；
  按 ADR 120 口径如实记「未验收」，不写成「已通过」。已自动化的部分见 §1 与 §3。

## 3. 回归

- [ ] 单测 / 集成：`python -m pytest -q tests/test_app.py -k "repos_inspect or project"` → 读数见 PR
- [ ] 浏览器测试：`python -m pytest -q tests/test_browser.py -k "coding_entry"` → 读数见 PR
- [ ] 静态检查：`ruff check src/ evals/ tests/`；`mypy` → 见 PR
- [ ] 前端构建：`cd frontend && npm run build` → 产物与入库一致（CI `git diff --exit-code src/facta/server/static/fw/`）
- [ ] CI：见本 PR 的 Actions 终态（文档契约、全量测试、浏览器冒烟、构建一致性）

## 4. 结论

- 通过 / 不通过：仓库预检、分支选择与失败态的自动化验收通过；十分钟首条任务人工项未验收（原因见 §2）。
- 未验收项及原因：十分钟首条任务人工验收缺新的首次用户样本；与前两批一致，待后续批次统一安排。
