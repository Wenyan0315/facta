# Facta 内部评审 · 第十六轮复核（2026-12-03，循环第十五轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：M22 异常收尾复现与修复、M23 断连释放取证、M24 CI 判定实测修复。
> 证据：`tests/test_app.py` / `tests/test_github_bot.py` 定向用例；全量 1287 passed / 7 skipped；
> M23 真实 uvicorn + httpx 断连探针；ruff / mypy 全绿。

## 1. 一句话结论

M22 先复现后修——收官段一抛异常 `_settle_done` 就漏 set，已收进最外层 finally，同步端点不再空等；
M23 取证为**循环 GC 依赖而非硬泄漏**（5 次断连留 5 个订阅、30s 不自动释放、`gc.collect()` 立即归零），按拍板登记；
M24 真实样本比子串误判更硬：bot 的 `--timeout` 缺插件导致复验**永远判红且测试未跑**，已改按退出码判定并补齐 dev 依赖。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 同步端点异常收尾也能及时拿回结果；bot 复验结论可信 | `test_run_worker_releases_sync_waiter_when_closeout_raises`；`test_github_bot.py` |
| UED / 交互 | 绿 | 无用户可见行为变化；SSE 断连滞留为 KB 级且可回收 | M23 探针 |
| 研发 | 绿 | 三项都先取证/复现再动手，未提前造确定性清理机制 | 探针与复现记录 |
| 架构 | 绿 | 收尾段抽函数只搬家不改语义；未改 SSE 流式核心 | `_worker_closeout` |
| 可靠性 / 安全 | 绿 | 终态释放不再依赖收尾段零异常；bot 不再把绿判红 | M22/M24 用例 |
| 评测 / 可观测性 | 绿 | CI 判定改看退出码，文本只用于展示 | `_verify_ci_trio` |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 M22 `_settle_done` 漏 set | **先复现 → 已修** | 复现：billing 抛异常时 run=completed 但 event unset；修后断言 set |
| 巡检 M23 断连依赖 GC close | **取证后登记已知限制** | 5 次断连 → 5 个订阅；30s+ 不释放；`gc.collect()` → 0 |
| 巡检 M24 CI 子串判定 | **实测后修（换判据 + 补依赖）** | bot 原命令 usage error（rc=4）被永远判红；改按退出码，绿文本含 failed/error 不再误判 |
| 既有同步端点 / 任务断言 | **未削弱** | 全量 1287 passed，新增 3 条（1 M22 + 2 M24） |

对账结论：**1 项复现修复（M22） / 1 项取证登记（M23） / 1 项实测修复（M24） / 0 回归**。

## 4. 新问题

M24 同时暴露一个依赖缺口：dev extras 从未包含 `pytest-timeout`，说明 bot 的「CI 同口径复验」自加入 `--timeout` 起就没真正跑过测试。
已随 M24 一并补进 dev 依赖；后续改 bot 复验命令时应以「本地能跑通」为准。

## 5. 待验证假设

1. M25（Progress 回调无异常隔离）：`gh api` 失败时 `progress.post` 的异常是否真的从 `on_event` 冒泡打断 `run_turn`，需读调用点确认。
2. M26（review 正文临时文件不删）：`NamedTemporaryFile(delete=False)` 的残留是否只在失败路径，正常路径可否用 `finally` 收口。

## 6. 下轮三件事

1. 巡检 M25：Progress 的 `event/flush/post` 加异常隔离——先确认异常冒泡面，再决定包在哪一层。
2. 巡检 M26：review 正文临时文件用 `finally` 删除，失败路径也不留。
3. 顶层/评测段起步：M27（`FACTA_DATA_DIR` 相对路径按 cwd 解析）先定性是设计还是缺陷。
