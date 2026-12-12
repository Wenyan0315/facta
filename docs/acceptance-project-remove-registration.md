# 验收：失效路径项目「移除登记」

- 日期：2026-12-11 ｜ 环境：macOS / Python 3.14.7 / Chromium（playwright）｜ commit：随实现 PR 填
- 关联 PRD：[prd-project-remove-registration.md](prd-project-remove-registration.md) ｜ 关联 PR：本 PR（口径）、实现 PR 待填

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 失效条目有入口 | 打开 `/projects` 项目设置（`repo_root` 已不存在） | 显示「路径不存在」+「移除登记」 | 待验 | — |
| 2 | 健康条目无入口 | 同一列表里看 `repo_root` 仍存在的项目 | 没有「移除登记」，也没有删除入口 | 待验 | — |
| 3 | 确认行文案 | 点「移除登记」 | 就地出现确认说明（只移除登记、数据保留、可重新登记）；可点「算了」收起 | 待验 | — |
| 4 | 移除成功 | 点「确认移除」 | 条目消失，回执「已移除登记：{名}。记忆仍保留在 {learned_path}。」 | 待验 | — |
| 5 | 记忆桶仍存在 | 移除后看磁盘 | `learned` 目录与三桶文件原样 | 待验 | — |
| 6 | 重新登记恢复 | 路径恢复后同名同路径重新登记 | 项目回到列表，`learned_path` 不变，旧记忆可读 | 待验 | — |
| 7 | 接口拒绝（防御） | `DELETE` 一个路径仍存在的项目 | 409 +「项目路径仍存在，不能只移除登记」，条目还在 | 待验 | — |
| 8 | 未登记 | `DELETE` 不存在的名字 | 404 +「项目未登记：{名}」 | 待验 | — |

## 2. 首条任务冒烟

- [ ] 自动冒烟：`test_delegate_task_confirm_approve_done`（本改动不碰任务链路）
- [ ] 人工十分钟首条任务：按 ADR 120 如实记「未验收」或执行
- 首个卡点：—

## 3. 回归

- [ ] 单测 / 集成：`pytest -q tests/test_projects.py tests/test_app.py`，读数待填
- [ ] 浏览器测试：`pytest -q tests/test_browser.py`，读数待填（当前基线 73 passed）
- [ ] 前端构建：`cd frontend && npm ci && npm run build`（产物提交 `src/facta/server/static/fw/`）
- [ ] CI：ubuntu 3.11/3.12、macOS、vscode、agent、PR 描述检查全绿后 squash 合并

## 4. 结论

- 通过 / 不通过：待实现后填
- 未验收项及原因：待填
