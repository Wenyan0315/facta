# 验收：变更面板已收口文案

- 日期：2026-12-13 ｜ 环境：macOS 本地（mock 档 + 真沙箱任务）+ GitHub Actions（ubuntu-22.04 / macos-latest，py3.11–3.12）
- 关联 PRD：[prd-task-merge-settled-copy](prd-task-merge-settled-copy.md)
- 关联 UI 设计：[ui-design-task-merge-settled-copy](ui-design-task-merge-settled-copy.md)
- 关联 ADR：[121-code-delivery-default-scenario](decisions/121-code-delivery-default-scenario.md)

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 合入成功空态 | 打开 `merge_status=merged`、`merge_commit=aaaa…`、沙箱已清理的任务详情 | 第一句逐字「改动已合入 aaaaaaaaaa。」，第二句逐字「沙箱已清理，没有遗留待合内容。」；面板无「无沙箱改动」「无改动」 | 通过 | `tests/test_browser.py::test_task_change_panel_never_fakes_no_changes` |
| 2 | 丢弃后空态 | 打开 `merge_status=discarded`、`disposition.status=discarded` 的任务详情 | 第一句逐字「改动已丢弃。」，第二句逐字「沙箱已清理，没有遗留待合内容。」 | 通过 | 同上 |
| 3 | 沙箱无产出空态 | 打开 `disposition.status=empty`（无 worktree）的任务详情 | 只有一句「沙箱里没有产生改动。」，不渲染「没有遗留待合内容」 | 通过 | 同上（`change-settled-leftover` count == 0） |
| 4 | 真实合入整链 | 从 `/` 入口建真沙箱任务 → 检查记录出现 → 人工确认验收 → 展开真实 diff → 点「合并入库」 | 第一句逐字等于服务端 `merge_commit` 前 10 位拼出的「改动已合入 `<sha>`。」，第二句逐字「沙箱已清理，没有遗留待合内容。」；目标分支出现 `feat.py`，接口 `merge_status=merged` | 通过 | `tests/test_browser.py::test_coding_entry_to_merge_chain` |
| 5 | 其他空态不回归 | 只读 / 直接写 / 无法判断三种任务 | 原文不变；只读仍给「去发起一次可写任务」→ `/` | 通过 | `test_task_change_panel_never_fakes_no_changes` |
| 6 | 构建产物一致 | `cd frontend && npm ci && npm run build`，再 `git status` | 只有 `src/facta/server/static/fw/assets/tasks.js` 变化，无其他产物漂移 | 通过 | 本地构建输出；CI「构建产物一致性闸」同口径 |

## 2. 首条任务冒烟

- [x] 自动化链路：`tests/test_browser.py::test_demo_first_task_reaches_done` 保持通过口径（本批不改首次路径）
- [ ] 环境：干净树 / 全新数据根 / 命令：`bash scripts/start.sh --mock`
- [ ] 受试者：未读过 README 与 docs 的 ____（本批未招募）
- [ ] 起点：仓库地址 +「把第一条任务跑起来」｜终点：任务面板出现 `done` 任务且结果可打开
- [ ] 计时：____ → ____，总计 ____（上限 10:00）
- **未验收原因**：本批只改已收口空态的文案与断言，不碰首次路径与入口；按 ADR 120
  口径如实记「未验收」，不写成「已通过」。

## 3. 回归

- [x] 单测 / 集成：`python -m pytest -q tests/test_docs_adr_index.py` → 6 passed（本地，py3.14）
- [x] 浏览器测试：`FACTA_REQUIRE_BROWSER=1 python -m pytest -q tests/test_browser.py::test_task_change_panel_never_fakes_no_changes tests/test_browser.py::test_coding_entry_to_merge_chain` → 2 passed
- [x] CI：PR #233 run [49073142124](https://github.com/Wenyan0315/facta/actions/runs/49073142124) 三格全绿
      （ubuntu-22.04 py3.11 3m11s／py3.12 4m29s、macos-latest py3.12 4m49s），
      `agent` 与 `vscode` 同样 pass；`PR 描述三件套` run
      [49073141995](https://github.com/Wenyan0315/facta/actions/runs/49073141995) pass

## 4. 结论

- 通过 / 不通过：通过（本地两条浏览器用例 + 文档契约；CI 六项全 pass）。
- 未验收项及原因：十分钟首条任务人工验收（本批无新首次用户样本）；服务端收口语义
  未改，不需要新的沙箱行为验收。
