# 验收：失效路径项目「移除登记」

- 日期：2026-12-12 ｜ 环境：macOS / Python 3.14.7 / Chromium（playwright）｜ commit：`098a451`（#212 合并后）
- 关联 PRD：[prd-project-remove-registration.md](prd-project-remove-registration.md) ｜ 关联 PR：#204（口径）、#210（接口）、#212（UI）

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 失效条目有入口 | 打开 `/projects` 项目设置（`repo_root` 已不存在） | 显示「路径不存在」+「移除登记」 | 通过 | `test_project_remove_registration_only_for_missing_path` 断言标记文案与入口数量 |
| 2 | 健康条目无入口 | 同一列表里看 `repo_root` 仍存在的项目 | 没有「移除登记」，也没有删除入口 | 通过 | 同用例断言健康条目两个 `data-testid` 均为 0 |
| 3 | 确认行文案 | 点「移除登记」 | 就地出现确认说明（只移除登记、数据保留、可重新登记）；可点「算了」收起 | 通过 | 同用例断言「只移除登记」「均保留」并点「算了」收起 |
| 4 | 移除成功 | 点「确认移除」 | 条目消失，回执「已移除登记：{名}。记忆仍保留在 {learned_path}。」 | 通过 | 同用例逐字断言回执并等条目从列表消失 |
| 5 | 记忆桶仍存在 | 移除后看磁盘 | `learned` 目录与三桶文件原样 | 通过 | 同用例读回 `preferences.md` 原文 |
| 6 | 重新登记恢复 | 路径恢复后同名同路径重新登记 | 项目回到列表，`learned_path` 不变，旧记忆可读 | 通过 | 同用例重建目录后登记，断言 `learned_path` 相同、文件仍在、入口消失 |
| 7 | 接口拒绝（防御） | `DELETE` 一个路径仍存在的项目 | 409 +「项目路径仍存在，不能只移除登记」，条目还在 | 通过 | `test_project_remove_registration_endpoint` 断言 409、文案与条目保留 |
| 8 | 未登记 | `DELETE` 不存在的名字 | 404 +「项目未登记：{名}」 | 通过 | 同用例断言第二次 DELETE 为 404 |

## 2. 首条任务冒烟

- [x] 自动冒烟：`test_delegate_task_confirm_approve_done`（本改动不碰任务链路；随 `tests/test_browser.py` 78 passed 一起通过）
- [ ] 人工十分钟首条任务：未验收（按 ADR 120 如实记录；本次只改项目登记，不碰任务链路）
- 首个卡点：—

## 3. 回归

- [x] 单测 / 集成：`pytest -q tests/test_projects.py tests/test_app.py` → `101 passed`
- [x] 浏览器测试：`pytest -q tests/test_browser.py` → `78 passed`（基线 73）
- [x] 前端构建：`cd frontend && npm run build` 后 `git status --short` 为空；CI 产物一致性闸通过
- [x] CI：ubuntu 3.11/3.12、macOS、vscode、agent、PR 描述检查全绿；macOS 首轮 runner 被取消（15m0s、无日志），按限次重跑后 `pass`
- 备注：本机全量 `pytest -q` → `1595 passed, 7 skipped, 1 failed`；唯一失败 `tests/test_artifact_merge.py::test_e1_full_chain_fix_verify_merge` 在未改动的 origin/main、同机同样复现（本机 Python 3.14 + 沙箱子进程环境），不是本次回归；CI 的 macOS py3.12 与 ubuntu 3.11/3.12 均通过

## 4. 结论

- 通过 / 不通过：通过
- 未验收项及原因：人工十分钟首条任务——本次改动不碰任务链路，按 ADR 120 如实记「未验收」
