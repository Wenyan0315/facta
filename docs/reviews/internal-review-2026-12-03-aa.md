# Facta 内部评审 · 第三十轮复核（2026-12-03，循环第三十轮）

> 角色：`data/skills/internal-review.md`。复核对象：`memory/learned.py` + `memory/title.py`
> 通读（启动与会话开场的隐式行为）。
> 证据：全量 1343 passed / 7 skipped；ruff / mypy 全绿（71 source files）。

## 1. 一句话结论

learned.py 找到两处会伤及会话开场/数据完整的可证实缺陷（单个记忆文件非 UTF-8 会让
`build_default_agent` 直接抛异常；整重写非原子，崩溃会截断整份记忆），均已修复并带用例。
title.py 的失败隔离由唯一生产调用点的 `except Exception` 兜底，不存在带崩会话的路径；
异常捕获窄于 docstring 契约一项登记待判。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 坏记忆文件不再挡住会话开场；记忆文件崩溃不再被截断 | 2 条新用例 |
| UED / 交互 | 绿 | 正常路径零变化；坏文件降级为「无记忆注入」 | 全量 1343 passed |
| 研发 | 绿 | 改动集中在读入口与写收口（各 1 处） | ruff / mypy 全绿 |
| 架构 | 绿 | 写侧复用 `core/atomic` 唯一实现，与 todos/store 等六处同源 | 同一助手函数 |
| 可靠性 / 安全 | 绿 | 会话开场单点失败、整重写截断两条主线收口 | 原子替换 + 读取降级 |
| 评测 / 可观测性 | 绿 | 读取失败留 warning（含路径与异常栈） | `logger.warning(..., exc_info=True)` |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| W12 坏记忆文件拖垮会话开场 | **已修** | `test_read_degrades_on_undecodable_file` |
| W13 整重写非原子（截断/半截读） | **已修** | `test_rewrite_is_atomic_and_keeps_original_on_failure` |
| W14 `summarize_title` 异常捕获窄于契约 | **登记** | 唯一调用点有 `except Exception` 兜底；写明改判证据 |
| title.py 失败隔离 | **核对通过** | `assemble.py:205` 兜底 + `derive_title` |
| learned.py 写侧锁域 | **核对通过** | 全部写原语在 `LEARNED_LOCK` 内单次读改写 |
| 既有断言 | **未削弱** | 全量 1343 passed（净增 2 条） |

对账结论：**2 项修复 / 1 项登记 / 2 项核对通过 / 0 回归**。

## 4. 重点结论

- **单点失败能不能把会话带崩**：能。`read_learned` 是 `build_default_agent` 的读入口，
  而 server / CLI / github bot 三处 `build_agent` 都没有外层 try——一个手改坏编码的记忆
  文件就足以让整场会话起不来。现在读取失败降级为空记忆 + warning。
- **写侧**：`_rewrite` 原先直接覆盖整份文件，崩溃/写满会截断用户记忆，且无锁读者可能读到
  半截；原子替换后读者要么见旧、要么见新。
- **title.py**：唯一调用点已有兜底，函数自身捕获范围窄只影响未来调用方，按「无生产证据
  不造改动」登记。

## 5. 新问题

无需要立即处理的项。W14 无生产影响，留待新增调用方时再判。

## 6. 下轮三件事（本批据用户要求收口，以下顺延）

1. 通读 `memory/consolidate.py`（覆盖表最后一块 memory 缺口）。
2. 核对 `tests/test_plan.py` / `test_compressor.py` / `test_learned.py` 是否存在关键语义未锁，
   再决定补哪些断言（不为覆盖率造用例）。
3. 收口后按既有流程：全量验证 → 台账/评审/规划 → 分支 PR → CI 绿 → squash 合并。

> 口径：只修可证实缺陷；理论风险登记。不为了「读完」造改动。
