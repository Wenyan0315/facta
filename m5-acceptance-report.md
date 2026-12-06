# Facta M5 验收报告（2026-12-06）

> **一句话结论**：M5 复审（2026-11-29）的 3 个 P0 与 1 个 P1 均已有自动化回归钉住并通过；P2 试用/版本固定已补齐。
> **本文的「验收」限定为代码与自动化证据**——真实仓库 + 真实模型的试用仍未执行，这仍是 M5 唯一未完成项，不作为已验收宣称。

## 验收环境与口径

- 日期：2026-12-06；代码：`main @ 99f995d`（PR #142/#143/#144 已合并）。
- 本地：macOS 15.x（arm64）+ `.venv` Python 3.14.7；全量 `pytest` **1375 passed, 7 skipped**；`ruff`、`mypy` 通过。
- CI：run `47603108631`（main）四个 job 全绿——`test (ubuntu-22.04, py3.11)`、`test (ubuntu-22.04, py3.12)`、`test (macos-latest, py3.12)`、`vscode`。
- 复审对象：[`docs/m5-follow-up-review-2026-11-29.md`](docs/m5-follow-up-review-2026-11-29.md)。
- 回归命令：

```bash
.venv/bin/python -m pytest -q tests/test_artifact_merge.py tests/test_approval_flow.py tests/test_parallel_spawn.py
# 50 passed
```

## 复审 P0/P1 逐条对账

| 复审项 | 结论 | 代码证据 | 回归证据 |
|---|---|---|---|
| P0 丢弃任务会删除独立分支 | **已覆盖，无需改码** | 归属校验收口 `_sandbox_owned`（`src/facta/server/app.py:1511`）；丢弃零删除 `_discard_sandbox`（`:1811`）；清理重试同规 `_settle_cleanup_retry`（`:1880`） | `tests/test_artifact_merge.py` R1（`:705`，冲突返回 `conflict`，独立分支/提交/worktree/记录分支全保留且幂等）、R2（`:729`，归属明确零残留+幂等）、R3（`:744`，自动清理与清理重试冲突时不清不删） |
| P0 旧预览能合入改动后的内容 | **已覆盖，无需改码** | 候选指纹 `_candidate_of`（`app.py:1533`）；merge 三道路径校验 `_preview_check`（`:1734`，缺 candidate 409 / 指纹不符 409 / 验证证据候选不符拒） | 同文件 R4（`:795`，同名未跟踪文件改内容→旧候选 409）、R5（`:820`，替换暂存内容→409）、R6（`:846`，目标分支前进→409 且 `target_moved=true`）；M9（`:440`，缺 candidate 409） |
| P0 旧的通过结果被记到新候选上 | **已覆盖，无需改码** | 执行结果/验证证据/候选分开落盘；恢复只按持久操作 ID 回填（`app.py:1064-1130`，`source=executed/restored/unknown`） | `tests/test_approval_flow.py` R7（`:528`，首次通过→改坏文件→同参重跑记录 failed）、R8（`:550`，反向记录 passed）、R9（`:569`，重启只回填同 ID 原结果，不跨 ID 回填）；A7（`:362`、`:387`，同参新操作真弹窗真执行） |
| P1 fan-out 子任务越过预算 | **已覆盖，无需改码** | 提交侧抓归因+预算闸、worker 侧成对注入：`src/facta/tools/spawn.py:1226-1244`；并行工具同为 `src/facta/orchestrator/executor.py:106-110` | `tests/test_parallel_spawn.py` R10（`:290`，父预算耗尽→下游 `LLM.generate` 0 次、零记账、结论含「预算」）、R11（`:308`，额度充足→两次调用且账单归到 `(task-a, run-1)`） |
| P2 试用手册引用与版本固定 | **已修复** | `docs/m5-trial-runbook.md` 记录表含稳定版/新版/目标仓 SHA；不再引用未入库评审文档 | 文档核对（无死链） |

**缺口结论**：四次复审项没有发现仍未覆盖的真 bug；对应测试当前全部通过。

## 未覆盖 / 未执行

- **真实仓库 + 真实模型试用未执行。** 复审要求的「从任务面板跑一次真实仓库试用，记录目标仓/候选/目标 SHA/检查结果/人工审批/合入产物」需要真实模型凭据与用户拍板，本轮未做；`docs/m5-trial-runbook.md` 的记录表保持空白，供执行后回填。
- **M5 不作为发布门禁。** 本报告只登记自动化证据；M5 真机试用结果回填后，再把本文状态改为「已完成」。
- 复审中的 P2 试用手册条目已在文档层修复，但同样需要真机试用才能完成「固定 SHA + 实际合入」的闭环。

## 验收结论

- 3 个 P0 与 1 个 P1：**自动化回归覆盖并全绿**，无新增代码缺口。
- M5 的「自动验证」部分可视为通过；「真实仓库试用」部分**未完成**，这是当前唯一剩余项。
- 与 [ISSUE_LEDGER.md](ISSUE_LEDGER.md) 同步：`M5-FU-01`～`M5-FU-05` 状态分别为已覆盖/已覆盖/已覆盖/已覆盖/已修复。
