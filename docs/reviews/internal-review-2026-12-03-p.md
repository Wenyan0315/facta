# Facta 内部评审 · 第十九轮复核（2026-12-03，循环第十八轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：H3 MCP 收口、H6 台账对账与回归、H1 流式提前关闭记账。
> 证据：`tests/test_github_bot.py` / `test_telemetry.py` / `test_files.py` 55 passed；全量 1300 passed / 7 skipped；
> H1 修复前复现 `llm_calls=0`；ruff / mypy 全绿。

## 1. 一句话结论

H3 把 MCP 关闭统一收进两个任务函数的外层 `finally`，异常与全部早退出口都覆盖；
H6 经台账对账确认是 **IR-20261201-06 同一问题的残留条目**（2026-12-01 已修），本轮不重复修复，只补回归用例并注记结案；
H1 先复现（首块后 `close()` → `llm_calls=0`），再把成功落账抽成 `_record_pump_success`，`GeneratorExit` 按已见 usage 记成功账并复位熔断。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | bot 异常/早退不再留 MCP 孤儿；流式提前停止也被如实记账 | 4 条新用例 |
| UED / 交互 | 绿 | 无用户可见变化 | — |
| 研发 | 绿 | H6 先对账再动手，避免重复修复；H1 先复现后改 | `plan-2026-12-01-b` / `internal-review-2026-12-01-c` |
| 架构 | 绿 | 收口逻辑单点（`_close_mcp`）；流式成功口径单函数 | `worker.py`；`_record_pump_success` |
| 可靠性 / 安全 | 绿 | 读/搜绝对条目封锁有回归；账本恒等式在提前关闭下仍成立 | `test_files.py`；`test_telemetry.py` |
| 评测 / 可观测性 | 绿 | 提前关闭不再表现为「没有调用」 | `llm_calls == 1` |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 H3 MCP 只在成功路径关闭 | **已修** | `_close_mcp` + 外层 finally；异常/早退/审查异常三条用例 |
| 巡检 H6 围栏口径分裂 | **同一问题（IR-20261201-06）已修，补注记与回归** | `_blocked_reason` 绝对条目归一；`test_blocked_reason_normalizes_absolute_blacklist_entries` |
| 巡检 H1 提前关闭跳过记账 | **先复现 → 已修** | 修复前 `llm_calls=0`；修后 `llm_calls=1` |
| 既有 bot/telemetry/files 断言 | **未削弱** | 全量 1300 passed，新增 5 条 |

对账结论：**2 项修复（H3/H1） / 1 项同一问题结案补证（H6） / 0 回归**。
H6 的教训：巡检台账与 IR 单号之间缺双向注记，后续结案条目一律在本条目内写明 IR 编号。

## 4. 新问题

H3 用例顺带暴露 L18 的真实性：`run_fix_issue` 的 `comments[-10:]` 直接取 `c['user']['login']`，
GitHub ghost 用户（`user` 为 null）会 TypeError——已列在 L 类，下批顺手修。

## 5. 待验证假设

1. H2（首块 StopIteration）：需构造「候选流在 yield 前抛 StopIteration」与空流两种输入，确认是否被
   `except Exception` 吞成可重试、以及 `raise error` 越过生成器边界后的最终表现。
2. L18：ghost 用户字段缺失的真实响应形状（`user: null` vs 键缺失）。

## 6. 下轮三件事

1. 巡检 H2：构造两种异常流复现，再把 StopIteration 从可重试路径剥离、以显式异常上抛。
2. 巡检 L18：`comments` 取值改 `.get` 链 + 兜底登录名，补用例。
3. 巡检 L23：`__main__.py` 的 provider 入口加白名单校验（未知 provider 给可用列表，而非 traceback）。
