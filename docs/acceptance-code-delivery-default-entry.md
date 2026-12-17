# 验收：Coding 默认入口（P0-05 第一批）

- 日期：2026-12-12 ｜ 环境：macOS（本地）+ GitHub Actions（ubuntu-22.04 / macos-latest，py3.11–3.12）
- 关联 PRD：[prd-code-delivery-default-entry](prd-code-delivery-default-entry.md)
- 关联 ADR：[121-code-delivery-default-scenario](decisions/121-code-delivery-default-scenario.md)
- 2026-12-17 补记：代码交付入口页随[信息架构整理第二批](prd-web-ia-cleanup.md)并入任务工作台
  （`/` 即 `/tasks`，委派统一走 `/compose`）；本清单中入口页的用例已下线，对应能力由
  `test_workbench_entry_delegates_through_compose` / `test_workbench_to_merge_chain` 与 `/compose` 用例承接。

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 默认落地 Coding 入口 | 打开 `/` | 页面标题「代码交付」，出现仓库下拉、目标输入、「开始任务」 | 通过 | `tests/test_app.py::test_default_entry_is_coding_and_chat_keeps_its_shell`；`tests/test_browser.py::test_coding_entry_creates_task_and_lists_change` |
| 2 | 仓库 → 目标 → 变更 | 登记项目 → `/` 选仓库 → 填目标 → 点「开始任务」→ 回 `/` | 跳转 `/tasks?task=<id>`；「最近任务」出现该任务、仓库名与既有状态口径 | 通过 | 同上浏览器用例 |
| 3 | 失败态文案可行动 | 不选仓库直接提交；选仓库后空目标提交 | 分别出现「先选择本次要改的仓库…」「说说这次要交付什么…」 | 通过 | 同上浏览器用例 |
| 4 | 对话页内容不变、URL 平移 | 打开 `/chat` | 原对话壳（`#composer`、会话清单、环境徽章）可用；`/?compose=task` 深链改由 `/chat` 承担 | 通过 | `tests/test_app.py::test_default_entry_is_coding_and_chat_keeps_its_shell`；`tests/test_browser.py` 对话/委派/IDE 上下文各用例 |
| 5 | 演示模式例外 | `facta demo` 启动后打开 `/` | 仍落对话页（演示工作区不是 Git 仓库） | 通过 | `tests/test_app.py::test_demo_mode_keeps_chat_as_default_entry`；`tests/test_demo.py::test_main_exports_isolated_env` |
| 6 | 窄屏与辅助文字 | 390px 打开 `/`、`/chat`、`/tasks` 等 | 无横向溢出；无小于 11px／过浅的辅助文字 | 通过 | `tests/test_browser.py::test_non_task_pages_auxiliary_text_is_readable` |

| 7 | 列表标题名实一致 | 打开 `/`，有未归档任务时看列表标题 | 标题为「最近任务」（不再承诺逐文件变更）；列表内容、取数前 5 条与链接不变 | 通过 | `tests/test_browser.py::test_coding_entry_creates_task_and_lists_change`（断言 `#code-recent-title`） |

## 2. 首条任务冒烟

- [ ] 环境：干净树 / 全新数据根 / 命令：`bash scripts/start.sh --mock`
- [ ] 受试者：未读过 README 与 docs 的 ____（本批未招募）
- [ ] 起点：仓库地址 +「把第一条任务跑起来」｜终点：任务面板出现 `done` 任务且结果可打开
- [ ] 计时：____ → ____，总计 ____（上限 10:00）
- [ ] 终点是任务面板出现 `done` 任务且结果可打开，不是「服务已启动」
- [ ] 全程未接受口头指路、未打开 README / docs
- 首个卡点：____ → 问题单：____
- **未验收原因**：本批是导航与入口的第一批，未安排新的首次用户样本；按 ADR 120 口径
  如实记「未验收」，不写成「已通过」。已自动化的部分见 §1 与 §3。

## 3. 回归

- [ ] 单测 / 集成：`python -m pytest -q tests/test_app.py tests/test_docs_adr_index.py` → 101 passed；`python -m pytest -q tests/test_demo.py` → 23 passed
- [ ] 全量（非浏览器）：`python -m pytest -q --ignore=tests/test_browser.py` → 1520 passed, 7 skipped, 1 failed
      （`tests/test_artifact_merge.py::test_e1_full_chain_fix_verify_merge`：本地 py3.14 上
      `status == ""`；已在干净 `origin/main` 同环境复现，非本批引入，CI 的 py3.11/3.12 矩阵为准）
- [ ] 浏览器测试：`python -m pytest -q tests/test_browser.py` → 79 passed
- [ ] 静态检查：`ruff check src/ evals/ tests/` → All checks passed；`mypy` → Success: no issues found in 76 source files
- [ ] 前端构建：`cd frontend && npm run build` → 产物与入库一致（CI `git diff --exit-code src/facta/server/static/fw/`）
- [ ] CI：见本 PR 的 Actions 终态（文档契约、全量测试、浏览器冒烟、构建一致性）

## 4. 结论

- 通过 / 不通过：第一批导航与入口的自动化验收通过；十分钟首条任务人工项未验收（原因见 §2）。
- 未验收项及原因：十分钟首条任务人工验收缺新的首次用户样本；后续批次（真实仓库改造、
  任务详情外壳）完成后统一安排。
