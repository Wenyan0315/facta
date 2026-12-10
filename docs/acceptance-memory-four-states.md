# 验收：记忆页四态补齐

- 日期：2026-12-10 ｜ 环境：macOS / Python 3.14.7 / Chromium（playwright）｜ commit：5011eb6
- 关联 PRD：[prd-memory-four-states.md](prd-memory-four-states.md) ｜ 关联 PR：[#169](https://github.com/Wenyan0315/facta/pull/169)

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 加载态 | 延迟 `/api/learned` 后打开 `/memory` | 显示「正在加载记忆…」 | 通过 | `test_memory_page_loading_state_announces_progress` |
| 2 | 失败 + 重试 | 首次请求返回 503，点「重试」 | 可行动文案 + 页面恢复 | 通过 | `test_memory_page_load_failure_is_actionable_and_retryable` |
| 3 | 空态 | 打开无记忆的 `/memory` | 给出对话/任务两个入口 | 通过 | `test_memory_page_empty_state_guides_next_action` |
| 4 | 写入阻塞 | PUT 返回 503 后保存 | 可行动文案 +「重新载入」 | 通过 | `test_memory_page_write_blocked_is_actionable` |

## 2. 首条任务冒烟

- [x] 自动冒烟：`test_delegate_task_confirm_approve_done`（全量浏览器套件 46 passed）
- [ ] 人工十分钟首条任务：未执行（本轮不改任务链路；按 ADR 120 如实记「未验收」）
- 首个卡点：无（未执行人工项）

## 3. 回归

- [x] 单测 / 集成：`pytest -q tests/test_app.py tests/test_learned.py` → 119 passed
- [x] 浏览器测试：`pytest -q tests/test_browser.py` → 46 passed
- [x] 静态检查：`ruff check` 通过；`mypy src/facta/server/app.py` 通过
- [x] CI：PR #169 全绿（macOS / Ubuntu py3.11 / py3.12、agent、vscode、PR 描述三件套）

## 4. 结论

- 通过（自动化）：四态界面测试与回归均通过。
- 未验收项及原因：人工十分钟首条任务未执行——本轮只改 `/memory` 的状态与文案，
  未触碰任务创建/执行路径；按 ADR 120 不把未执行写成「通过」。
