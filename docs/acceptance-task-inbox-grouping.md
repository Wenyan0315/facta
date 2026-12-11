# 验收：任务中心待办收件箱分组

- 日期：2026-12-11 ｜ 环境：macOS / Python 3.14.7 / Chromium（playwright）｜ commit：分组见 PR #194，展开/收起见本 PR
- 关联 PRD：[prd-task-inbox-grouping.md](prd-task-inbox-grouping.md) ｜ 关联 PR：[#194](https://github.com/Wenyan0315/facta/pull/194)（分组）、本 PR（展开/收起）

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 分组顺序 | 打开 `/tasks`（全部、无搜索） | 待你处理在最上、进行中居中、已结束在最后 | 通过 | `test_task_inbox_groups_pending_first_and_collapses_history` |
| 2 | 历史折叠 | 造 8 条历史 + 1 待办 + 1 进行中 | 历史只显示最近 5 条，提示「还有 3 条较早的任务未显示」 | 通过 | 同上 |
| 3 | 折叠出口 | 点「在已结束中查看」 | 进入 `?filter=done`，剩余历史可见（超过 20 条时出现分页） | 通过 | 同上 |
| 4 | 兼容口径（筛选） | 点「待你处理」 | 回单列表，无分组标题 | 通过 | 同上 |
| 5 | 兼容口径（搜索） | 搜索命中的任务 | 回单列表，仅显示命中卡片 | 通过 | 同上 |
| 6 | 分页不变 | 「已结束」筛选下 25+ 条 | 每页 20 条、页码写 URL、换筛选回第 1 页、分母仍为全量 | 通过 | `test_task_list_paginates_without_changing_counts` |
| 7 | 展开 / 收起 | 点「展开全部」，刷新，再点「收起」 | 全部历史就地展开；URL 带 `history=all` 且刷新保持；收起回 5 条并清参数；换筛选自动收起 | 通过 | `test_task_history_expands_inline_and_keeps_state_in_url` |

## 2. 首条任务冒烟

- [x] 自动冒烟：`test_delegate_task_confirm_approve_done`（全量浏览器套件 69 passed）
- [ ] 人工十分钟首条任务：未执行（本轮只改列表展示，未触碰任务创建/执行链路；按 ADR 120 如实记「未验收」）
- 首个卡点：无（未执行人工项）

## 3. 回归

- [x] 浏览器测试：`pytest -q tests/test_browser.py` → 69 passed
- [x] 前端构建：`cd frontend && npm ci && npm run build`（产物已提交 `src/facta/server/static/fw/`）
- [x] 静态检查：`ruff check tests/test_browser.py` 通过
- CI：由本 PR 的 checks 承担（Ubuntu py3.11/3.12、macOS、vscode、agent、PR 描述检查）；合并门槛为全绿。

## 4. 结论

- 通过（自动化）：分组顺序、折叠计数、展开/收起与 URL 保持、筛选/搜索兼容口径与分页回归均通过。
- 未验收项及原因：人工十分钟首条任务未执行——本轮只改 `/tasks` 列表展示，
  未改动任务创建、执行与交付路径；CI 以本 PR 的 checks 为准。
