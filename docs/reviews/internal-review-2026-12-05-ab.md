# Facta 内部评审 · 第三十一轮复核（2026-12-05，循环第三十一轮）

> 角色：`data/skills/internal-review.md`。复核对象：`memory/consolidate.py` 全文
> （append 落盘契约 + 与装配层/计划域的联动失败路径），以及 `test_plan.py` /
> `test_compressor.py` / `test_learned.py` 的语义覆盖核对。
> 证据：全量 1349 passed / 7 skipped；ruff / mypy 全绿（71 source files）。

## 1. 一句话结论

consolidate.py 通读完成：修掉 4 处可证实缺陷（坏记忆文件永久阻断固化、散文数字被当去重
序号、坏行打状态假账、「驳回」与「未配置位置」双计）+ 1 处计划域联动缺陷（失败台账写不
进去会把已归档的收官报成工具失败），登记 2 项理论风险；三份测试文件的关键语义基本已锁，
只补了 2 条确实缺的断言（修订显式 status、台账写失败不阻断收官）。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 坏文件不再让记忆固化永久停摆；去重不再误杀无关旧条目 | W15/W16 用例 |
| UED / 交互 | 绿 | 报告原因不再混报/双计；正常路径零行为差 | 全量 1349 passed |
| 研发 | 绿 | 改动集中在读入口、解析器、两处过滤与计时 | ruff / mypy 全绿 |
| 架构 | 绿 | 读侧降级与 W12 同款；台账写失败与读侧宽容对齐（派生索引单一定位） | `_read_known_text` / `_check_history` |
| 可靠性 / 安全 | 绿 | 固化停摆、误标 [被取代]、收官假失败三条实际风险收口 | 5 条新用例 |
| 评测 / 可观测性 | 绿 | 坏文件、台账写失败均留 warning（含路径与异常栈） | `logger.warning(..., exc_info=True)` |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| W15 `_load_known` 坏记忆文件永久阻断固化 | **已修** | `test_corrupt_known_file_does_not_block_consolidation` |
| W16 `_parse_int_list` 散文数字被当去重序号 | **已修** | `test_parse_int_list_only_accepts_explicit_array` |
| W17 坏行参与过期/取代产生假账 | **已修** | `test_expire_skips_unparseable_lines` / `test_supersede_skips_unparseable_lines` |
| W18 「驳回」与「未配置位置丢弃」双计 | **已修** | `test_user_scope_dropped_when_unconfigured`（驳回 0 条） |
| W19 计划失败台账写失败回滚已归档收官 | **已修** | `test_finish_plan_survives_ledger_write_failure` |
| W20 append 无 fsync / 游标持久化顺序 | **登记** | 断电窗口理论风险，写明改判证据 |
| W21 取代标记先于本批 append | **登记** | 重试可自愈（P2-7 取舍），写明改判证据 |
| test_plan.py 语义覆盖 | **核对 + 补 2 条** | 修订显式 status、台账写失败不阻断收官 |
| test_compressor.py / test_learned.py | **核对通过** | 关键语义均已锁，未加用例 |
| 既有断言 | **未削弱** | 全量 1349 passed（净增 6 条） |

对账结论：**5 项修复 / 2 项登记 / 2 份测试核对通过（补 2 条断言） / 0 回归**。

## 4. 重点结论

- **append 落盘契约**：`_append` 在 `LEARNED_LOCK` 内一行一写，`format_line` 是写读两侧
  单一真值源；`sid` 空时逐字节回到 053 之前。真正的失败路径不在 append 本身，而在它上游的
  `_load_known`——一个非 UTF-8 记忆文件就能让每次收尾都 ok=False、游标永不推进。
- **去重裁决的信任边界**：取代是**不可逆**动作（旧条目退出召回），序号解析必须只认显式
  整数数组。旧实现的「抓所有数字」在容错方向上是错的：容忍格式 ≠ 把散文当裁决。
- **状态 tag 的可标记面**：手写坏行（date=None）在 `learned._restamp_status` 里原样返回，
  consolidate 的两条出口（过期/取代）必须先过滤，否则报告与磁盘事实背离且每轮重复。
- **计划域联动**：`finish_plan` 先归档、后写失败台账；台账是派生索引，写失败不能让已归档的
  收官反向变成「工具执行失败」（模型会重试并撞「没有活跃计划」）。读侧早已宽容，写侧补齐。
- **测试缺口**：三份文件的行为覆盖比预期完整；真正缺的是「修订强制显式 status」这条审计
  契约与「计划联动失败路径」，各补 1 条，未为覆盖率造用例。

## 5. 新问题

无需要立即处理的项。W20/W21 均无运行证据，按既定口径登记不改；W21 的既有重试语义
（ok=False 不推进游标）可自愈，故不引入两次快照/两阶段提交的复杂度。

## 6. 下轮三件事（建议）

1. **剩余测试缺口收尾**：test_app.py 的 cancel/resume 分支、test_notes / test_history /
   test_mcp（台账「五」剩余项，只核对关键语义）。
2. **W20/W21 取证而非改代码**：先采集「append 失败率 / 游标与文件行数对账」的观测数据，
   再决定是否值得引入 fsync 或两阶段落盘。
3. **`.github/workflows/agent.yml`**：唯一未读的代码面；当前被敏感路径策略拒绝，需你确认
   是否放宽读取或改为只核对 workflow 触发/权限声明。

> 口径：只修可证实缺陷；理论风险登记。不为了「读完」造改动。
