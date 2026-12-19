# 验收：可写任务权限说明对齐（ER-1217-07）

- 日期：2026-12-17 ｜ 环境：macOS / Python 3.14 / 本地 mock LLM ｜ commit：待 PR 合入时回填
- 关联 PRD：[prd-task-write-permission-copy](prd-task-write-permission-copy.md) ｜ 关联 PR：待填

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 委派面板选可写技能 | 打开首页 → 切委派 → 选可写技能 | 说明含「首次批准后，本任务可继续写入」与「改动在隔离工作树中进行，可核对、合入或丢弃」 | 待跑 | `test_browser.py::test_write_skill_composer_copy_matches_first_approval_model` |
| 2 | 可写技能任务卡（未批准） | 打开该类任务详情 | 权限为「可写 · 首次批准后免确认」，说明承诺隔离工作树、可核对合入或丢弃 | 待跑 | `test_browser.py::test_task_detail_coding_context_and_permission_hint` |
| 3 | 可写技能任务卡（已批准） | 同上，`authorized_write=true` | 权限为「可写 · 已授权」，说明写明后续免确认、改动在隔离工作树中 | 待跑 | 同上 |
| 4 | 主 Agent 通用任务 | 打开该类任务详情 | 仍是「可写 · 逐次确认」，改动可合入或丢弃（不回归） | 待跑 | `test_task_detail_coding_shell_context` |

## 2. 首条任务冒烟

- [ ] 环境：干净树 / 全新数据根 / `bash scripts/start.sh --mock`
- [ ] 受试者：未读过 README 与 docs 的维护者自测
- [ ] 起点：首页委派 → 选可写技能 + 填写仓库路径 ｜ 终点：任务面板出现 `done`
- [ ] 计时：待跑（上限 10:00）
- [ ] 终点是任务面板出现 `done` 任务且结果可打开，不是「服务已启动」
- [ ] 全程未接受口头指路、未打开 README / docs
- 首个卡点：待记录 → 问题单：无

## 3. 回归

- [ ] 单测 / 集成：`pytest -q tests/test_browser.py -k "permission or coding_shell"`，读数待跑
- [ ] 浏览器测试：同上（需 `FACTA_REQUIRE_BROWSER=1`）
- [ ] CI：待 PR 提交后回填

## 4. 结论

- 通过 / 不通过：待跑
- 未验收项及原因：首条任务冒烟的计时需真实操作，PR 内记录本次读数
