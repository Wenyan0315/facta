# 验收：任务详情 Coding 外壳（P0-05 第二批）

- 日期：2026-12-12 ｜ 环境：macOS（本地）+ GitHub Actions（ubuntu-22.04 / macos-latest，py3.11–3.12）
- 关联 PRD：[prd-task-detail-coding-shell](prd-task-detail-coding-shell.md)
- 关联 ADR：[121-code-delivery-default-scenario](decisions/121-code-delivery-default-scenario.md)

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 详情加载态 | 压住 `/api/tasks` 与 `/api/tasks/events` 后打开 `/tasks?task=<任意>` | 出现「正在读取任务…」，且「返回任务列表」仍可用 | 通过 | `tests/test_browser.py::test_task_detail_loading_empty_and_failure_states` |
| 2 | 详情空态 | 打开 `/tasks?task=<不存在的 id>` | 出现「找不到该任务。它可能已被删除，或链接里的任务标识不对。」+「返回任务列表」 | 通过 | 同上 |
| 3 | 详情失败态 | 让 `/api/tasks` 返回 503 且断开 SSE | 出现「读取任务失败：<理由>。」+「重试」；放开路由后点「重试」渲染出任务详情 | 通过 | 同上 |
| 4 | 上下文与权限（只读） | 打开只读技能任务详情 | 上下文栏出现「目标分支 <branch>」「权限：只读」；说明行出现「只读任务不会修改仓库文件…」与「去发起一次可写任务」链接 | 通过 | `tests/test_browser.py::test_task_detail_coding_context_and_permission_hint` |
| 5 | 上下文与权限（可写 / 主 Agent） | 打开可写技能任务与主 Agent 任务详情 | 分别出现「权限：可写 · 逐次确认」与「写入前会逐个操作向你确认…」；技术详情里不再重复「目标分支」 | 通过 | 同上 |
| 6 | 唯一主行动 | 打开待确认、待验收、完成、失败四种任务详情 | 动作行第一个按钮分别是「去确认」「核对并确认」「查看结果」「查看问题」，href 指向对应既有区块 | 通过 | `tests/test_browser.py::test_task_detail_primary_action_targets_section` |
| 7 | 窄屏不挤压 | 390px 打开详情 | 无横向溢出，主行动不被遮挡 | 通过 | `tests/test_browser.py::test_task_auxiliary_text_is_readable`（既有用例，含 390px 断言） |

## 2. 首条任务冒烟

- [ ] 环境：干净树 / 全新数据根 / 命令：`bash scripts/start.sh --mock`
- [ ] 受试者：未读过 README 与 docs 的 ____（本批未招募）
- [ ] 起点：仓库地址 +「把第一条任务跑起来」｜终点：任务面板出现 `done` 任务且结果可打开
- [ ] 计时：____ → ____，总计 ____（上限 10:00）
- [ ] 终点是任务面板出现 `done` 任务且结果可打开，不是「服务已启动」
- [ ] 全程未接受口头指路、未打开 README / docs
- 首个卡点：____ → 问题单：____
- **未验收原因**：本批只改详情呈现，未安排新的首次用户样本；按 ADR 120 口径如实记
  「未验收」，不写成「已通过」。已自动化的部分见 §1 与 §3。

## 3. 回归

- [ ] 浏览器测试：`python -m pytest -q tests/test_browser.py -k "detail or task_list or long_goal or spacing or auxiliary"` → 读数见 PR
- [ ] 静态检查：`ruff check src/ evals/ tests/`；`mypy` → 见 PR
- [ ] 前端构建：`cd frontend && npm run build` → 产物与入库一致（CI `git diff --exit-code src/facta/server/static/fw/`）
- [ ] CI：见本 PR 的 Actions 终态（文档契约、全量测试、浏览器冒烟、构建一致性）

## 4. 结论

- 通过 / 不通过：详情四态与 Coding 外壳的自动化验收通过；十分钟首条任务人工项未验收（原因见 §2）。
- 未验收项及原因：十分钟首条任务人工验收缺新的首次用户样本；与第一批一致，待后续批次统一安排。
