# Facta 内部评审 · 第二十二轮复核（2026-12-03，循环第二十一轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：L4 原子写统一、L6 会话文件类型防御、L20 `-z` 解析。
> 证据：`test_todos.py` / `test_store.py` / `test_github_bot.py` / `test_mcp_panel.py` 93 passed；
> 全量 1314 passed / 7 skipped；ruff / mypy 全绿（71 source files）；L20 有真实 git 样本。

## 1. 一句话结论

固定 `.tmp` 名第三次出现后收成 `core/atomic.py` 单一实现，**全仓复查另发现 5 处并全部迁移**
（subtask/projects/approval/run_log/notes；MCP 清单因需先校验再替换，保留自身唯一 tmp + finally）；
L6 顶层类型校验让坏会话文件被清单跳过；L20 用真实 `core.quotepath=true` 样本确认误判后改 `-z` 解析。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 并发写不再 FileNotFoundError；坏会话文件不拖垮列表；bot 能提交中文/空格/引号路径 | 新用例 + 实测样本 |
| UED / 交互 | 绿 | 无可观测变化 | — |
| 研发 | 绿 | L20 先取真实样本再改；atomic 助手收口防第四次 | 台账 L20 样本记录 |
| 架构 | 绿 | 六处写点统一到 `atomic.py`，不再各写一份 tmp 逻辑 | `atomic_write_json` 使用点 |
| 可靠性 / 安全 | 绿 | 并发写 + 崩溃残留 + 坏文件三个面同时收紧 | L4/L6 用例 |
| 评测 / 可观测性 | 绿 | MCP 清单校验失败仍是 400，且 tmp 一定清理 | `test_mcp_panel.py` 14 passed |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 L4 `todos._save` 固定 tmp | **已修 + 全仓复查** | `atomic.py`；另有 5 处迁移；并发用例 |
| 巡检 L6 会话顶层非对象 | **已修** | ValueError + `list_metas` 跳过；2 条用例 |
| 巡检 L20 porcelain 解析 | **先取样 → 已修** | `-z` 解析；空格/中文/引号/rename 用例 |
| 既有 todos/store/bot/mcp 断言 | **未削弱** | 全量 1314 passed（净增 4 条） |

对账结论：**3 项修复（L4/L6/L20） / 5 处同类隐患顺手收口 / 0 回归**。
L4 的教训：同类问题第二次出现时就该收成助手，而不是等第三次。

## 4. 新问题

无新增可落代码事实的问题。

## 5. 待验证假设

1. L16（notes 乐观锁非严格 CAS）：两个并发 PUT 带同一 base_hash 是否都能通过。
2. L7（`spawn_subagent` 的 max_rounds 类型错）：非数字是否真的冒成异常而非错误字符串。
3. L5（todos 返回对象语义）：docstring 补齐即可，不改行为。

## 6. 下轮三件事

1. 巡检 L16：先并发复现双 PUT 同 base_hash，再决定是否把「读—比—写」收进锁。
2. 巡检 L5：`add/complete` docstring 写明返回对象是落盘前快照，继续修改不影响磁盘。
3. 巡检 L7：`max_rounds` 非数字改为返回错误字符串，与 registry「错误也返回字符串」惯例一致。
