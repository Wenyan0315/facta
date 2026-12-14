# ADR 125：运行时落盘结构的版本化——`schema_version`、拒绝优先与在飞对象钉版本

- 状态：**已实现（2026-12-13 合入 #239）**｜日期：2026-12-13｜实现：`64eb0f8`
- 上游：[039](039-s8a-session-model.md)（会话文件即身份）、
  [038](038-run-checkpoint.md)/[040](040-run-checkpoint-impl.md)（底片唯一真值源、
  账本 intent/result、恢复不重放）、[115](115-m1-controllable-long-tasks.md)（Task 快照）、
  [117](117-m3-multitask-and-authorization.md)（队列与重启回落）、
  [122](122-run-auto-resume.md)（Run 元快照 / 轮级安全点 / 恢复器）、
  [124](124-approval-durable-timer.md)（审批档 `deadline_at`）、
  [120](120-product-flow-in-dev-loop.md)（内部契约变更走 ADR；改了用户可见失败提示才补 PRD）
- 调整关系：只加读取护栏与写侧字段，**不改** 122 的 `round` / `resume.py` /
  `FACTA_RUN_AUTO_RESUME`，也**不改** 124 的 `deadline_at` / `FACTA_APPROVAL_TIMEOUT_S`
  语义；`ApprovalItem` 字段一个不动（版本在档案信封上）。
- 配套 PRD：[prd-runtime-schema-version.md](../prd-runtime-schema-version.md)（只描述
  「数据比程序新」时用户会看到的那一句）
- 实现与 CI：commit `64eb0f8`（PR #239）；CI run `49116191646` 的
  Ubuntu 22.04 / 3.11、Ubuntu 22.04 / 3.12、macOS / 3.12 与 vscode 四个 job 全绿。

## 背景

### 现状（读码核对，行号以 `origin/main=0ddb314` 为准）

| 结构 | 落盘位置 | 版本字段 | 读到未来格式时的行为 |
|---|---|---|---|
| 会话 | `data/memory/sessions/<sid>.json` | `version: 1`（写出但**从不校验**） | 未知键忽略、缺键按默认，静默按当前语义解释 |
| Task | `data/tasks/<id>.json` | 无 | `Task(**raw)`：多一个未知键直接 `TypeError`（任务列表 500），少一个键按默认补 |
| Run 元快照 | `data/tasks/runs/<run_id>.json` | 无 | `meta.get()` 逐个取，未知键忽略 |
| 审批档 | `data/approvals.json` | 无（`{"items": [...]}`） | `ApprovalItem(**r)` 未知键 `TypeError` → 落进「损坏 → 重建空档」，**静默丢掉整档审批** |
| checkpoint 账本 | `data/checkpoints/<sid>.jsonl` | 无 | 未知 `type` 一律跳过；版本语义漂移无人察觉 |
| 子任务记录 | `data/tasks/subtasks/<id>/record.json` | `schema_version: 1`（写出但**从不校验**） | 未知版本照读，`TypeError` 才当「无现场」 |

三处结构已经写了版本字段却没人读，等于「记录了但没有契约」；其余三处连字段都没有。
升级后旧文件靠「代码碰巧还读得懂」兼容——这在**降级 / 回滚 / 从旧备份恢复**时
最危险：新代码会把旧格式当成当前语义解释，得出的结论（例如「这条调用没发起过」）
会直接驱动副作用。

### 已经试过、不要重复的路

- **上 pydantic / jsonschema 做校验**：新增依赖、逐结构重写解析器，收益只是版本号，
  与 ponytail「代码库里已有的够用就别引」冲突。版本判定是**一个字段 + 三条分支**。
- **读到新版就尽量读**：这正是本案要消掉的猜。旧代码读不懂新字段时会静默丢信息，
  比拒绝更糟——尤其是账本（`intent`/`result` 少一行，heal 就会把非幂等工具当没跑过）。
- **读时原地重写升级**：破坏「文件即真值源」的可审计性（谁在何时改了现场？），
  且崩溃在重写中间会造出第二个半截格式。迁移只做「读适配 + 内存回填」。
- **一次性大迁移命令**：现在只有一个版本，没有消费者；等真有 v2 再做迁移工具
  （触发信号 = 第一次提升任一 `*_VERSION`）。

## 决定

### 1 一个字段、一份当前版本表

新增 `src/facta/schema.py`，是这几类落盘结构版本的唯一真值源：

```python
FIELD = "schema_version"          # 落盘字段名；历史会话的 version 只做读取别名
LEGACY_VERSION_FIELD = "version"
STRICT_ENV = "FACTA_SCHEMA_STRICT"
SESSION_VERSION = TASK_VERSION = RUN_VERSION = 1
APPROVAL_VERSION = LEDGER_VERSION = SUBTASK_VERSION = 1
```

- **写**：所有写入点写当前版本（会话、Task、Run 元快照、审批档、账本 `run` 行、
  子任务记录）。
- **读**：`schema.check(raw, kind=..., path=..., current=...)` 是唯一判定入口。
- 版本号彼此独立演进：改哪类结构就提哪一个，不搞「全仓一个号」。

### 2 读侧三条分支：可用 / 迁移 / 拒绝（拒绝优先）

| 落盘情况 | 默认模式（`FACTA_SCHEMA_STRICT` 未设） | 严格模式 |
|---|---|---|
| 有字段且 == 当前版本 | 正常读 | 正常读 |
| **没有字段**（存量文件） | 按 v1 读（兼容优先，一个字节不改） | **拒绝**（用来数「还剩多少未版本化文件」） |
| 有字段、低于当前版本、**登记了**读迁移 | 走迁移（读适配 + 内存回填） | 同左 |
| 有字段、低于当前版本、**没有**读迁移（当前全部如此：全仓只有 v1） | 拒绝 | 拒绝 |
| 有字段、高于当前版本 | 拒绝 | 拒绝 |
| 字段不是整数 | 拒绝 | 拒绝 |

拒绝 = 抛 `schema.SchemaVersionError`（`RuntimeError` 子类，**刻意不继承
`ValueError`**：会话清单等处把 `ValueError` 当「坏文件，跳过」，那是静默，不是拒绝）。
异常消息就是恢复指引，必须带三件事：结构名、文件路径、可执行动作（升级 facta /
从升级前备份恢复 / 把文件移出数据目录）。样例：

```
任务数据的 schema_version=2，高于本程序支持的 1（data/tasks/<id>.json）。
这份数据由更新版本的 facta 写入，按旧语义猜读会得出错误结论，已拒绝读取。
处置：升级 facta 到写它的版本后重试；若必须用当前版本运行，先从升级前的备份
恢复该文件，或把它移出数据目录（本程序不会改写它）。
```

### 3 版本随对象走（在飞现场不被新代码改写）

| 结构 | 钉在哪 | 回写行为 |
|---|---|---|
| Task | `Task.schema_version` 字段（落盘即 `asdict` 的一列） | `save()` 写对象自带的版本，不写当前版本 |
| Run | `Run.schema_version` → `RunLog.write_meta` 的 `schema_version` | 同上；`_from_disk` 复原盘上版本 |
| 子任务记录 | `SubtaskRecord.schema_version` | 同上（`asdict`） |
| 账本 | 文件级：第一条 `run` 行的 `schema_version` | `begin()`（新文件）写当前版本；`resume()`（同一现场追加）**沿用文件已有版本**；文件版本读不懂则拒绝追加 |

这条的语义是：**升级后的新代码不把旧现场标注成新版本**。因此「读到旧版本」只有两条
出路——登记迁移，或者拒绝；不存在「悄悄按新语义改一遍」的第三条。

`ApprovalItem` 不在对象上钉版本：审批档是**单一档案**，版本在信封上（`{"schema_version",
"items": [...]}`），单项跟着档案走。这也保证 124 的 `deadline_at` / `decided_by` 字段
语义一字不改。

### 4 严格模式只收紧一条，默认关

`FACTA_SCHEMA_STRICT=1` 只多做一件事：**没有版本字段的文件也拒绝**。用途是运维自检
（「数据目录里还有多少未版本化文件」），不改变任何写入格式。默认关闭时：

- 存量文件（无字段）读法与今天逐字节一致；
- 所有写入多点一个字段，读侧行为不变；
- 唯一的可观察差异是「数据比程序新」时不再静默按旧语义解释，而是拒绝——这是本案
  要的护栏本身。

### 5 拒绝的呈现面：沿用各存储既有的失败通道

不新增前端组件、不改既有文案。各结构的拒绝落点：

| 结构 | 入口 | 拒绝时用户/运维看到什么 |
|---|---|---|
| 会话 | `load_session` | 单条会话读取失败（`SchemaVersionError` 上抛）；`list_metas` 跳过该条 + `logger.error` 打出恢复指引 |
| Task | `TaskStore.get` | 上抛（端点 500，服务日志有完整指引）；`TaskStore.list` 跳过该条 + `logger.error` |
| Run 元快照 | `RunLog.load` / `read_meta` | 上抛；`RunLog.list_metas` 跳过该条 + `logger.error`（启动恢复器不因一条读不懂而起不来） |
| 审批档 | `ApprovalStore._load` | 上抛（**不走**「损坏→重建空档」：重建等于静默丢审批历史并让写操作绕过已决裁决）。启动扫描随之失败，服务不带着读不懂的审批档去执行写操作 |
| 账本 | `read_ledger` | 上抛 → `_run_worker` 既有兜底把本轮落 `failed` 并 `run.emit("error")`；不做「跳过版本行继续 heal」，因为少一行 `intent` 会把非幂等调用当没跑过 |
| 子任务 | `SubtaskStore._read` | `load()` 上抛；`_iter_records`（启动 reconcile / barrier 扫描）跳过该条 + `logger.error` |

**集合扫描 vs 单条读取**是本节的唯一规则：清单/启动扫描要能「带着一条读不懂的数据
继续跑」（否则一条坏数据就能让整张列表或整个服务起不来）；单条读取必须拒绝
（不能给调用方一个用错语义解释出来的值）。审批档是例外——它是单一档案，没有
「跳过一条」的粒度，只能整体拒绝。

### 6 与既有契约的边界（明确不动的东西）

- **ADR 122**：`CheckpointWriter` 的 `round` 提交时机、`resume()` 的「追加不截断」、
  `resume.py` 的判定顺序、`FACTA_RUN_AUTO_RESUME` / `FACTA_ROUND_COMMIT` 开关语义
  全部不变。本案只在 `run` 行加一个字段、在 `read_ledger` 加一条判定。
- **ADR 124**：`ApprovalItem.deadline_at` / `decided_by`、`FACTA_APPROVAL_TIMEOUT_S`
  的「缺省 0=关」、到点 `pending→rejected` 的语义不变；版本在档案信封上，不进单项。
- **ADR 038/040**：底片仍是唯一真值源；账本仍是「底片表达不了的东西」；heal 仍不重放。
  本案不新增快照、不改恢复动作。
- **`server/run_store.SCHEMA_VERSION = "1"`（SSE 事件协议版本）** 不动：那是传输信封
  的版本护栏，与落盘格式是两件事，混用会让「事件协议升级」逼着数据迁移。

## 后果

- 降级 / 回滚 / 从旧备份恢复时，程序**不会**用错语义解释数据：要么拒绝并给动作，
  要么走登记过的迁移。
- 存量数据零迁移成本（无字段按 v1 读）；写一次即回填版本字段。
- 代价：新增一个跨模块常量模块；六个存储各加一处判定；「数据比程序新」时用户会看到
  一次明确的拒绝，而不是一个看似正常的错误结果（这是有意的取舍）。
- 提升任一 `*_VERSION` 的成本被显式化：必须同时提供读迁移，否则旧数据被拒绝——
  这正是「格式演进不许靠猜」的兑现方式。

## 风险登记

| # | 风险 | 处置 |
|---|---|---|
| 1 | 一条未来版本的 Task/会话让整张清单 500 | 清单路径改为「跳过 + `logger.error` 打完整指引」；单条读取才上抛（§5 规则） |
| 2 | 审批档整体拒绝导致服务起不来（降级后） | 有意为之：读不懂审批档还继续跑，等于让写操作绕过已决裁决。指引就是「升回去或恢复备份」 |
| 3 | 未来真的提升版本却忘了写迁移 → 旧数据全被拒 | 提升版本的 PR 必须同时改 `schema.py` 与补迁移测试；`tests/test_schema_version.py` 的「钉版本」用例按新版本重写 |
| 4 | 严格模式被误开导致存量数据全拒 | 开关默认关，且拒绝消息第一句就写「取消该环境变量即可按 v1 兼容读取」 |
| 5 | 账本版本行只在 `run` 行上，`intent/result` 行不带版本 | 有意的：版本是**文件级**属性，逐行重复只是写放大；`read_ledger` 只看 `run` 行 |
| 6 | 多进程同时写同一账本（恢复器 + CLI） | 既有「单进程本地盘」前提不变（ADR 038/122）；本案不扩大也不收窄该前提 |

## 验收（实现 PR 的证据）

- [x] 兼容：六类结构缺字段各一条读用例（`tests/test_schema_version.py::test_legacy_*`）；
- [x] 写侧：六类结构都写当前版本（`test_writers_stamp_current_version`）；
- [x] 拒绝：未来版本各一条，断言消息含结构名 + 版本号 + `处置：`；审批档拒绝后文件不被重写
  （`test_newer_*`）；
- [x] 严格模式：默认读、开启后拒（`test_strict_mode_refuses_unversioned`）；
- [x] 钉版本：Task / Run 元快照回写不升版、新对象取当前版本（`test_task_save_keeps_creation_version`、
  `test_run_meta_keeps_creation_version`）；账本 `resume` 不制造双版本
  （`test_ledger_resume_keeps_file_version`、`test_ledger_resume_refuses_unreadable_file`）；
- [x] 集合扫描：会话清单 / 子任务 reconcile 跳过读不懂的一条并继续
  （`test_session_list_skips_refused_file`、`test_subtask_reconcile_skips_unreadable_record`）；
- [x] 既有三门：`ruff check src/ evals/ tests/` 与 `mypy` 全绿；`pytest` 1714 passed
  （本机两条例外均为环境固有、在 `origin/main` 原始树同样失败：`test_version_single_source_of_truth`
  因共享 venv 的 editable 元数据是 2.0.0 而源码是 2.1.0；`test_e1_full_chain_fix_verify_merge`
  因独立 worktree 缺 `.venv`、`pytest` 不在白名单路径——终态以 CI 为准）；
- [x] 122/124 的既有测试零回归（`tests/test_resume.py`、`tests/test_checkpoint.py`、
  `tests/test_approvals.py`、`tests/test_approval_flow.py`）——2026-12-14 本地复核
  88 passed；CI run `49116191646` 全量测试同样通过；
- [x] CI 三格（Ubuntu 3.11 / 3.12、macOS 3.12）全绿——run `49116191646` 的
  `test (ubuntu-22.04, py3.11)`、`test (ubuntu-22.04, py3.12)`、
  `test (macos-latest, py3.12)` 与 `vscode` 均 success。
