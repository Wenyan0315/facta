# Facta 内部评审 · 第二十三轮复核（2026-12-03，循环第二十二轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：L16 notes 并发 CAS、L5 todos 快照语义、L7 spawn 参数类型。
> 证据：`test_notes_panel.py` / `test_todos.py` / `test_spawn.py` 57 passed；全量 1316 passed / 7 skipped；
> L16 修复前复现「两个 200」；ruff / mypy 全绿。

## 1. 一句话结论

L16 先并发复现（两个 PUT 同 base_hash 都 200）再把「存在性 + 比较 + 原子写」收进新增的 `_NOTES_LOCK`，
第二个请求改判 409；L5 只补 docstring 写明返回落盘前快照，不动返回值；L7 把 `max_rounds` 类型错
改为错误字符串（校验抽成 `_validate_spawn_args`，顺带压住分支预算）。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 并发保存不再互相盲覆盖；模型传错预算能自纠 | L16/L7 用例 |
| UED / 交互 | 绿 | 409 文案不变；错误串可读 | 同上 |
| 研发 | 绿 | L16 先复现后加锁；L7 抽校验函数而非 noqa | 台账 L16/L7 |
| 架构 | 绿 | 锁只覆盖「比较 + 写」最小段；sidecar/GET 不入锁 | `notes_save` |
| 可靠性 / 安全 | 绿 | 乐观锁真正成为 CAS；坏参数不再抛异常穿透 | 并发用例 |
| 评测 / 可观测性 | 绿 | 无变化 | — |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 L16 notes 非严格 CAS | **先复现 → 已修** | 修复前 [200,200]；修后 [200,409] |
| 巡检 L5 todos 返回快照 | **只补文档** | `add`/`complete` docstring |
| 巡检 L7 max_rounds 类型错 | **已修** | `_validate_spawn_args` + 错误串用例 |
| 既有 notes/todos/spawn 断言 | **未削弱** | 全量 1316 passed（净增 2 条） |

对账结论：**2 项修复（L16/L7） / 1 项文档（L5） / 0 回归**。

## 4. 新问题

无新增可落代码事实的问题。

## 5. 待验证假设

1. L22（`is_relevant` 空串恒真）：`expected` 含 `""` 时所有条目都被判相关，评测指标虚高。
2. L15（executor 单元素批走串行）：与 docstring 是否只是措辞差异，需确认无正确性影响。
3. L21（judge 嵌套 JSON 正则）：属已声明的取舍，确认无生产调用方依赖嵌套对象解析。

## 6. 下轮三件事

1. 巡检 L22：`is_relevant` 过滤空串 expected，补「空串不放大命中」用例。
2. 巡检 L15：只对齐 docstring（单元素批走串行），不改行为。
3. 巡检 L21：确认为已登记取舍；若有生产调用方需要嵌套解析，再评估换 JSON 扫描。
