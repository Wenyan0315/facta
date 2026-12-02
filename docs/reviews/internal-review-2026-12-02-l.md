# Facta 内部评审 · 第十五轮复核（2026-12-02，循环第十四轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：M19 返回语义、M20 看守滞留实测、M21 内存增长量化。
> 证据：`tests/test_queue.py` 12 passed（含两条新回归）；全量 1284 passed / 7 skipped；
> M20 探针（临态落终态）与 M21 内存探针见下；ruff / mypy 全绿。

## 1. 一句话结论

M19 定性为**返回语义问题**——取消是异步受理，终态必须由 worker 收口，故只补 `cancel_requested` 真值、终态时序不动；
M20 的「滞留线程」本身可忽略（≈36 KB/只、≤30s），但实测顺带复现了**终态任务被看守补写熔断标记**的实质缺陷，已修（轮询粒度不动）；
M21 量化后属**长期低速增长**，短期无真实压力，按拍板登记为已知限制，不加 `_runs` 上限。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 取消响应不再把 running 误读成失败；终态记录不再被熔断标记污染 | `test_cancel_running_task_reports_request_not_terminal`；`test_fuse_guard_leaves_task_finished_while_sleeping_alone` |
| UED / 交互 | 绿 | 客户端可据 `cancel_requested` 显示「正在取消」；done 任务不会莫名显示「保险丝熔断」 | 同上 |
| 研发 | 绿 | M20/M21 都是先实测再动手，未提前造淘汰/唤醒机制 | 两组探针数据 |
| 架构 | 绿 | 未新增状态机字段、未改轮询、未改并发语义 | `_fuse_guard` 只加状态复核 |
| 可靠性 / 安全 | 绿 | 终态不可再被后台线程写入；取消请求有可判定的受理信号 | M20 回归用例 |
| 评测 / 可观测性 | 绿 | 台账写明实测数字、修复边界与再评估条件 | `docs/robustness-patrol.md` M19–M21 |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 M19 返回值与终态不一致 | **定性为返回语义 → 已修（不改时序）** | 响应补 `cancel_requested`；running 分支断言 `{"status": "running", "cancel_requested": true}` |
| 巡检 M20 看守线程终态后滞留 | **实测：载荷可忽略；顺带修复终态被补写** | 300 只睡线程 ≈36.4 KB/只；探针复现 done 任务被写 `fuse_fired=True` + 熔断原因；修后回归通过 |
| 巡检 M21 `_runs` 只增不删 | **量化后登记为已知限制** | 每 Run ≈61/156/317 KB @200/500/1000 事件；真实 15 Run 中位 15、最大 1140 事件 |
| 既有队列/任务断言 | **未削弱** | `tests/test_queue.py` 12 passed；全量 1284 passed |

对账结论：**1 项语义修复（M19） / 1 项实测修复（M20） / 1 项量化登记（M21） / 0 回归**。

## 4. 新问题

无新增需入台账的独立问题。M20 探针暴露的终态补写收口在既有 M20 条目内，不另立条目。

## 5. 待验证假设

1. M22（`_settle_done` 未在 finally 中 set）：`_billing_closeout` 或 `settle_session` 之外的收尾若抛异常，
   同步端点会空等到 `RUN_SYNC_DEFAULT_TIMEOUT`（900s）才返回 timed out。需确认触发面是否只在异常收尾。
2. M23（SSE 断连依赖 GC close）：断连后订阅队列的滞留时长是否可观测；无硬泄漏证据前不动。

## 6. 下轮三件事

1. 巡检 M22：把 `run._settle_done.set()` 收进最外层 `finally`（先复现一次异常收尾路径；属机械兜底，建议直接修）。
2. 巡检 M23：先取证断连后队列引用是否按预期释放；无证据则登记已知限制。
3. server 侧中危清完后转入 github_bot 段（M24 CI 子串匹配取证）。
