# 验收：任务归档与恢复

- 日期：2026-12-11 ｜ 环境：macOS / Python 3.14.7 / Chromium（playwright）｜ commit：口径 PR #198、接口 PR #200、UI 本 PR
- 关联 PRD：[prd-task-archive.md](prd-task-archive.md) ｜ 关联 PR：[#198](https://github.com/Wenyan0315/facta/pull/198)（口径）、[#200](https://github.com/Wenyan0315/facta/pull/200)（接口）、本 PR（UI）

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 归档入口只在已结束任务上 | 打开 `/tasks`，「待你处理 / 进行中」组与「已结束」组对比 | 只有已结束卡片有「归档」；pending 卡片没有 | 通过 | `test_task_archive_leaves_inbox_and_restores` |
| 2 | 归档后离开主视图 | 点一条已结束任务的「归档」 | 卡片消失，提示「已归档，可在「已归档」中恢复。」；筛选条出现「已归档」+ 计数 | 通过 | 同上 |
| 3 | 已归档筛选可见 | 点「已归档」 | 单列表显示该任务，`?filter=archived` 写 URL，刷新保持 | 通过 | 同上 |
| 4 | 归档不改状态与内容 | 对比归档前后卡片 `data-status` 与接口字段 | status 仍 `done`；`archived_at` > 0，`outcome_evidence` / 账单不变 | 通过 | 同上；`test_task_archive_restore_roundtrip_and_rejects_unfinished` |
| 5 | 恢复回原处 | 在「已归档」点「恢复」 | 卡片离开已归档（空状态「还没有归档的任务」），`archived_at` 回 0；「已结束」原位可见 | 通过 | `test_task_archive_leaves_inbox_and_restores` |
| 6 | 空状态 | 无归档任务时点「已归档」 | 「还没有归档的任务」+「查看全部任务」 | 通过 | 同上 |
| 7 | 搜索叠加 | 「已归档」下按关键词搜索 | 只显示命中的归档任务，分页消失；主视图计数不含归档 | 通过 | `test_archived_filter_paginates_and_combines_with_search` |
| 8 | 分页 | 归档 26 条 | 每页 20 条、`page=2` 写 URL、第 2 页 6 条；切「全部」后归档任务不出现 | 通过 | 同上 |
| 9 | 未结束任务拒绝 | 直接 `POST /api/tasks/{id}/archive`（running 任务） | 409 + 「任务还没结束，结束后才能归档」，状态仍 running；未知任务 404 | 通过 | `test_task_archive_restore_roundtrip_and_rejects_unfinished` |

## 2. 首条任务冒烟

- [x] 自动冒烟：`test_delegate_task_confirm_approve_done`（全量浏览器套件 73 passed）
- [ ] 人工十分钟首条任务：未执行（本改动不碰创建/执行链路；按 ADR 120 如实记「未验收」）
- 首个卡点：无（未执行人工项）

## 3. 回归

- [x] 单测 / 集成：`pytest -q tests/test_task.py tests/test_app.py` → 123 passed
- [x] 浏览器测试：`pytest -q tests/test_browser.py` → 73 passed
- [x] 前端构建：`cd frontend && npm ci && npm run build`（产物已提交 `src/facta/server/static/fw/`）
- [x] 静态检查：`ruff check tests/test_browser.py` 通过
- CI：由本 PR 的 checks 承担（Ubuntu py3.11/3.12、macOS、vscode、agent、PR 描述检查）；合并门槛为全绿。

## 4. 结论

- 通过（自动化）：归档入口边界、归档后离场与回执、已归档筛选与 URL、状态不变、恢复回原位、
  空状态、搜索叠加、分页与主视图排除归档、未结束拒绝均通过。
- 未验收项及原因：人工十分钟首条任务未执行——本轮只加「收起/恢复」动作与筛选，
  未改动任务创建、执行与交付路径；CI 以本 PR 的 checks 为准。
