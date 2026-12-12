# 验收：V2 新任务自动派生证据要求（R3 补齐）

- 日期：2026-12-12 ｜ 环境：macOS + Chromium（Playwright）｜ commit：43fc346（PR #219）
- 关联 PRD：[prd-r3-auto-evidence.md](prd-r3-auto-evidence.md) ｜ 关联 PR：https://github.com/Wenyan0315/facta/pull/219

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 派生任务说明与下一步 | 打开一条 `waiting-steer`、`acceptance.derived=true` 的任务详情 | 出现「这条任务需要带证据才算完成」；徽标「需确认证据」；判据「待确认」；有「确认通过 / 标记未通过」 | 通过 | `test_derived_evidence_explains_next_step_and_confirms` |
| 2 | 确认后转 done | 在上一条点「确认通过」 | 任务卡 `data-status=done`，验收徽标「证据已确认」 | 通过 | 同上 |
| 3 | 真实委派链路 | 委派「写一个 hello.txt」→ 批准写入 → 核对证据 → 确认通过 | 写入后先 `waiting-steer` 并要求证据；确认后 `done`，文件存在 | 通过 | `test_delegate_task_confirm_approve_done`（已按新行为更新） |
| 4 | 历史任务不被回溯 | 落盘一条无 `evidence_policy` 的 write done 任务 | 仍显示「执行结束（未验收）」，不出现派生说明 | 通过 | `test_write_done_without_acceptance_is_finished_not_completed` |

浏览器全量：`python -m pytest -q tests/test_browser.py` → **79 passed**（2026-12-12，本机 Chromium）。

## 2. 首条任务冒烟

- [x] 环境：干净树 + 全新数据根；命令：`facta demo`（自动化链路由其浏览器用例覆盖）
- [ ] 受试者：未读过 README 与 docs 的真实新人 —— **本轮未验收（无真人受试者）**
- [ ] 起点 / 终点 / 计时：**未验收**
- [x] 终点是任务面板出现 `done` 任务且结果可打开（自动化用例覆盖「创建 → 批准 → 证据确认 → done」）
- [x] 全程未接受口头指路、未打开 README / docs（自动化部分）
- 首个卡点：待真人受试者记录

说明：ADR 120 的十分钟人工验收需要真实新人，本轮无受试者，如实记为「未验收」，
不以自动化冒烟替代。自动化覆盖的是同一段链路的可执行部分。

## 3. 回归

- [x] 单测 / 集成：`pytest -q tests/test_acceptance_verifier.py tests/test_task.py tests/test_authorization.py`
      → 67 passed
- [x] 非浏览器全量：CI test jobs 通过（本机同树 1513 passed；另有 2 类与本次改动无关的
      既有环境失败：E1 依赖仓库 `.venv` 的 pytest 白名单路径；MCP HTTP 用例需要外网/
      远端服务，本机 502。两者在 `origin/main` 同环境同样失败）
- [x] 浏览器全量：79 passed
- [x] 静态检查：`ruff check src tests` → All checks passed；`mypy src/facta` → Success
- [x] CI：**全部通过**（run [48947466717](https://github.com/Wenyan0315/facta/actions/runs/48947466717)）：
      test ubuntu-22.04 py3.11 / py3.12、macOS py3.12、agent、vscode、PR 描述三件套

## 4. 结论

- 通过 / 不通过：**功能与自动化验收通过；十分钟首条任务人工验收未验收（无受试者）**
- 未验收项及原因：真人十分钟首条任务冒烟（需至少 1 名未读过文档的受试者）。
