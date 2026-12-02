# Facta 内部评审 · 第十八轮复核（2026-12-03，循环第十七轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：M28 时机定性、M29 CLI 字段防御、M30 evalkit 边界。
> 证据：`tests/test_cli.py` / `test_evalkit.py` / `test_paths.py` 23 passed；全量 1295 passed / 7 skipped；
> 全仓 `FACTA_DATA_DIR` 读取点核对；ruff / mypy 全绿。

## 1. 一句话结论

M28 定性为**刻意设计**——全仓无 import 后改 `FACTA_DATA_DIR` 的生产路径，两种时机各有约束，只补文档；
M29 改 `.get` 并跳过缺字段事件，CLI 不再被旧账本事件打断；
M30 的 `precision_at_k` 对 k<=0 返回 0.0，与同文件两函数边界契约对齐。
至此**中危 M1–M30 全部收口**（修 / 登记 / 定性均有台账与用例）。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | CLI 遇到缺字段事件不再崩；evalkit 边界不再抛异常 | 三条新用例 |
| UED / 交互 | 绿 | 正常事件打印文案不变（含 note 附注） | `test_cli.py` |
| 研发 | 绿 | M28 先核对全部读取点再决定不改行为 | 全仓 grep 证据 |
| 架构 | 绿 | 未改路径结算时机、未引入新配置层 | `paths.py` 注释 |
| 可靠性 / 安全 | 绿 | on_event 缝不再因字段缺失抛 KeyError | M29 用例 |
| 评测 / 可观测性 | 绿 | 指标边界契约统一，调用侧不必各自防 k<=0 | M30 用例 |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 M28 两种 env 时机 | **定性：刻意设计，补文档** | 仅 `paths.py`/`assemble.py` 读取；无运行期改 env 路径 |
| 巡检 M29 `plan.step_updated` 直取 key | **已修** | `.get` + 缺字段跳过；`tests/test_cli.py` 两条 |
| 巡检 M30 `precision_at_k` 除零 | **已修** | k<=0 → 0.0；`test_precision_at_k_non_positive_k_is_zero` |
| 既有 paths / evalkit / cli 断言 | **未削弱** | 全量 1295 passed，新增 3 条用例 |

对账结论：**1 项定性补文档（M28） / 2 项直接修复（M29/M30） / 0 回归；中危 M1–M30 收官。**

## 4. 新问题

无新增可落代码事实的问题。

## 5. 待验证假设

1. H3（MCP 子进程只在成功路径关闭）：`run_fix_issue`/`run_review_pr` 的早退与异常分支是否都漏了 `ctx.mcp_clients.close()`。
2. H6（黑名单在 files 与 sandbox 两处消费语义不一致）：围栏条目为绝对路径时 files 侧是否真的空转，需复现。
3. H1（`RobustLLM.generate_stream` 提前停止消费跳过记账）：需构造调用方 close 的流式用例确认。

## 6. 下轮三件事

1. 巡检 H3：先核对全部退出路径，再把 MCP client 关闭收进 `finally`。
2. 巡检 H6：复现「数据根迁出 workspace 后 files 侧黑名单空转」，再决定统一真值源的方向。
3. 巡检 H1：构造流式提前 close 用例，确认记账/熔断复位是否真的跳过。
