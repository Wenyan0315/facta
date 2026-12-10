# 验收：工具连接页四态补齐

- 日期：2026-12-10 ｜ 环境：macOS / Python 3.14.7 / Chromium（playwright）｜ commit：fff0535
- 关联 PRD：[prd-mcp-four-states.md](prd-mcp-four-states.md) ｜ 关联 PR：[#170](https://github.com/Wenyan0315/facta/pull/170)

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 加载态 | 延迟 `/api/mcp` 后打开 `/mcp` | 显示「正在加载 MCP 配置…」 | 通过 | `test_mcp_page_loading_state_announces_progress` |
| 2 | 失败 + 重试 | 首次请求返回 503，点「重试」 | 可行动文案 + 页面恢复 | 通过 | `test_mcp_page_load_failure_is_actionable_and_retryable` |
| 3 | 空态 | 打开无服务器的 `/mcp` | 指出「＋ 新增服务器」位置 | 通过 | `test_mcp_page_empty_state_guides_add` |
| 4 | 清单损坏阻塞 | 返回 `parse_error` | 只读保护，无新增按钮 | 通过 | `test_mcp_page_corrupt_manifest_is_read_only` |
| 5 | 磁盘写入阻塞 | PUT 返回 503 后停用 | 可行动文案 +「重新载入」 | 通过 | `test_mcp_page_write_blocked_is_actionable` |

## 2. 首条任务冒烟

- [x] 自动冒烟：`test_delegate_task_confirm_approve_done`（全量浏览器套件 47 passed）
- [ ] 人工十分钟首条任务：未执行（本轮不改任务链路；按 ADR 120 如实记「未验收」）
- 首个卡点：无（未执行人工项）

## 3. 回归

- [x] 单测 / 集成：`pytest -q tests/test_app.py tests/test_mcp_panel.py` → 99 passed
- [x] 浏览器测试：`pytest -q tests/test_browser.py` → 47 passed
- [x] 静态检查：`ruff check` 通过；`mypy src/facta/server/app.py` 通过
- [x] CI：PR #170 全绿（macOS / Ubuntu py3.11 / py3.12、agent、vscode、PR 描述三件套）

## 4. 结论

- 通过（自动化）：四态界面测试、读/写 503 映射与回归均通过。
- 未验收项及原因：人工十分钟首条任务未执行——本轮只改 `/mcp` 的状态与文案，
  未触碰任务创建/执行路径；按 ADR 120 不把未执行写成「通过」。
