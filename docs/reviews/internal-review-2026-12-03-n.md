# Facta 内部评审 · 第十七轮复核（2026-12-03，循环第十六轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：M25 旁路异常隔离、M26 临时文件清理、M27 相对数据根定性。
> 证据：`tests/test_github_bot.py` 6 passed、`tests/test_paths.py` 3 passed；全量 1292 passed / 7 skipped；
> loop.py 的 `on_event` 调用点核对；ruff / mypy 全绿。

## 1. 一句话结论

M25 冒泡面确认成立并修复——进度评论失败只丢进度，不再打断 `run_turn`；
M26 抽出 `_post_review` 用 `finally` 清理，成功/失败都不留正文临时文件；
M27 定性为**现状已符合拍板口径**（导入期 resolve 固定、允许相对路径），只补契约文档与回归用例，不改行为。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 进度评论限流不再让整轮 bot 白跑；review 不留垃圾文件 | 四条新用例 |
| UED / 交互 | 绿 | 用户可见行为零变化（旁路失败仅日志） | `Progress.post` 守卫 |
| 研发 | 绿 | M27 先定性，确认现状正确后只补文档/测试，未造新校验 | 台账 M27 |
| 架构 | 绿 | 异常隔离收在唯一外发点；未改动 loop.py 与调用方 | `Progress.post`；`_post_review` |
| 可靠性 / 安全 | 绿 | 旁路失败不改变主流程终态；临时文件无残留 | M25/M26 用例 |
| 评测 / 可观测性 | 绿 | 失败原因进日志（`exc_info`），不再静默吞 | 同上 |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 M25 Progress 无隔离 | **确认冒泡面 → 已修** | `loop.py` on_event 无保护；`post` 内 try/except + warning；两条用例 |
| 巡检 M26 临时文件不删 | **已修** | `_post_review` 的 `finally: unlink(missing_ok=True)`；成功/失败各一条 |
| 巡检 M27 相对数据根 | **定性：现状正确，补文档与回归** | 导入期 `Path(env).resolve()`；cwd 漂移后根不变用例 |
| 既有 bot / paths 断言 | **未削弱** | 全量 1292 passed，新增 5 条 |

对账结论：**1 项确认修复（M25） / 1 项直接修复（M26） / 1 项定性补证（M27） / 0 回归**。

## 4. 新问题

无新增可落代码事实的问题。

## 5. 待验证假设

1. M28（`DATA_ROOT` 导入期结算 vs `user_memory_path()` 每次重读 env）：两种时机是否各有刻意理由——`user_memory_path` 函数化是测试覆写点，
   需确认有无生产路径在 import 后改 `FACTA_DATA_DIR`。
2. M29（`cli.py` 的 `plan.step_updated` 直接取 key）：事件缺字段是否只可能来自外部/旧版本账本。
3. M30（`precision_at_k` k<=0 除零）：按同文件 `recall_at_k`/`staleness_at_k` 的契约对齐即可，先确认 eval 调用方不会传 0。

## 6. 下轮三件事

1. 巡检 M28：先定性两种结算时机是否都属设计；无生产改 env 证据则登记并补文档。
2. 巡检 M29：`cli.py` 改 `.get` 防御并跳过缺字段事件（直接修）。
3. 巡检 M30：`precision_at_k` 对 k<=0 返回 0.0，与同文件契约一致，补边界用例。
