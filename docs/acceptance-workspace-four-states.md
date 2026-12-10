# 验收：项目 / 工作区页四态补齐

- 日期：2026-12-10 ｜ 环境：macOS / Python 3.14.7 / Chromium（playwright）｜ commit：eccc002
- 关联 PRD：[prd-workspace-four-states.md](prd-workspace-four-states.md) ｜ 关联 PR：[#171](https://github.com/Wenyan0315/facta/pull/171)

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 加载态 | 延迟 `/api/projects` 后打开 `/projects` | 显示「正在加载项目…」 | 通过 | `test_projects_page_loading_state_announces_progress` |
| 2 | 失败 + 重试 | 首次请求返回 503，点「重试」 | 可行动文案 + 列表恢复 | 通过 | `test_projects_page_load_failure_is_actionable_and_retryable` |
| 3 | 空态 | 打开无项目的 `/projects` | 引导在下方登记并说明用途 | 通过 | `test_projects_page_empty_state_guides_registration` |
| 4 | 写工作仓阻塞 | 点「切到就地式」再确认 | 确认前不发 PUT；说明可切回 | 通过 | `test_projects_in_repo_switch_is_a_confirmed_write` |
| 5 | 登记失败 | 提交非 Git 目录 | 后端原因 +「git init」下一步 | 通过 | `test_projects_register_error_is_actionable` |

## 2. 首条任务冒烟

- [x] 自动冒烟：`test_delegate_task_confirm_approve_done`（全量浏览器套件 47 passed）
- [x] 关联回归：`test_review_workbench_project_template_and_human_acceptance`（登记 → 委派路径）
- [ ] 人工十分钟首条任务：未执行（本轮不改任务链路；按 ADR 120 如实记「未验收」）
- 首个卡点：无（未执行人工项）

## 3. 回归

- [x] 单测 / 集成：`pytest -q tests/test_app.py -k project` → 3 passed
- [x] 浏览器测试：`pytest -q tests/test_browser.py` → 47 passed
- [x] 静态检查：`ruff check tests/test_browser.py` 通过
- [x] CI：PR #171 全绿（macOS / Ubuntu py3.11 / py3.12、agent、vscode、PR 描述三件套）

## 4. 结论

- 通过（自动化）：四态界面测试与项目登记回归均通过。
- 未验收项及原因：人工十分钟首条任务未执行——本轮只改 `/projects` 的状态与文案，
  未触碰任务创建/执行路径；按 ADR 120 不把未执行写成「通过」。
