# ADR 122：Run 级自动续跑——轮级安全点 + 宿主恢复器（不动执行内核）

- 状态：**已实现（2026-12-13 合入 #236，默认 `off`；实机 kill 验收未验证）**｜日期：2026-12-13｜实现：`b6b4322`
- 上游：[038](038-run-checkpoint.md)（checkpoint/resume 语义与「不引图编排框架」）、
  [040](040-run-checkpoint-impl.md)（底片唯一真值源、heal 不重放、账本 intent/result）、
  [114](114-facta-2-roadmap.md)（2.0 路线图与「不重写内核」红线）、
  [115](115-m1-controllable-long-tasks.md)（Task 宿主循环、steering、续跑注入消息、
  保险丝）、[117](117-m3-multitask-and-authorization.md)（队列、`requeue_on_boot`、
  「任务级不做无缝续跑」的负决策）、[102](102-n07-hygiene-dispositions.md)（HTTP 边界
  表达不了 `user_text=None` 的口径修正）
- 调整关系：**改 117 §1 的一处负决策**（任务重启回落由「新 Run + 续跑注入消息」升级为
  「先恢复被中断的那一轮，再按计划续跑」），**扩 040 P5/P7 各一条**（恢复续跑改为账本
  追加不截断；新增手动 resume 端点），**不动 038 P1/P3/P4 与 114 的架构红线**
  （038 P2 的重放口径已由 040 P2 收紧为「不重放」，本案沿用收紧后的版本）。
- 编号说明：121 已占用，本案按「编号顺延」取 122。
- 配套 PRD：[prd-run-auto-resume.md](../prd-run-auto-resume.md)
- 实现与 CI：commit `b6b4322`（PR #236）；CI run `49108053637` 的
  Ubuntu 22.04 / 3.11、Ubuntu 22.04 / 3.12、macOS / 3.12 与 vscode 四个 job 全绿。

## 背景

### 现状（读码核对，行号以 main=`34a1f51` 为准）

| 能力 | 现状 | 缺口 |
|---|---|---|
| 工具级 checkpoint | `CheckpointWriter` 在 `tool_started` 先写 intent 再原子存底片，`tool_result` 写结果全文（[checkpoint.py](../../src/facta/orchestrator/checkpoint.py#L144)）；`heal()` 把尾部悬挂的 `tool_calls` 补成合法 tool 消息，已跑过的原样回注、不重放（[checkpoint.py](../../src/facta/orchestrator/checkpoint.py#L259)） | 恢复的**最小单元**是一条工具调用；恢复**动作**仍要外部触发 |
| 孤儿 Run | 服务被杀后，盘上非终态元快照在读取时按 `interrupted` 收口，不假装在跑、不误报失败（[run_store.py](../../src/facta/server/run_store.py#L399)） | 没有任何东西会**自动**接着跑；README「已知边界」第一行明写「nothing resumes them」 |
| 任务重启 | `requeue_on_boot` 把干净的 `running` 任务回落 `queued`，worker 起跑时用续跑注入消息代打（[task.py](../../src/facta/orchestrator/task.py#L535)） | 是**任务级**推进，不是**轮级**恢复：被中断的那一轮靠注入消息重新开始，不是从安全点续上 |
| 续跑入口 | 内核已有 `run_turn(user_text=None)` 续跑语义（[loop.py](../../src/facta/orchestrator/loop.py#L373)）；`_run_worker` 每次进场都先 `heal` 再 `begin`（[app.py](../../src/facta/server/app.py#L1163)） | HTTP 表达不了 `None`（[102](102-n07-hygiene-dispositions.md)），于是真实 UX 是「用户再发一条消息」——这正是本案要消掉的等待 |
| 审批 | `ApprovalStore` 持久化裁决，重启存活；启动时「已批准但未执行」标 `unknown_result`（[app.py](../../src/facta/server/app.py#L2363)）；pending 项按任务+工具+参数+目标复用（[app.py](../../src/facta/server/app.py#L820)） | 聊天 Run 的 pending 项**刻意不复用**；审批项与被中断的 `tool_call` 没有可寻址的关联，heal 无从知道「这条调用卡在审批上、根本没执行」 |
| steering | `Run.steer_pending` 是内存字段（[run_store.py](../../src/facta/server/run_store.py#L101)），检查点① drain 后进底片（[loop.py](../../src/facta/orchestrator/loop.py#L140)） | 进程一死，**未 drain 的纠偏永久丢失**；`write_meta` 不落这个字段（[run_log.py](../../src/facta/server/run_log.py#L54)） |
| 运行参数 | Run 元快照只有 `run_id/session_id/task_id/status/title/preview/reply_text/created_at`（同上） | 恢复一个技能 mode 或指定 `repo_root` 的聊天 Run 时，**重建参数不足**，只能退化成 chat 默认装配 |

### 缺口一句话

> 崩溃后「这一轮干到哪儿了」已经能算出来（底片 + 账本），
> 但「谁来决定继续、用什么参数继续、继续时人和模型的既有裁决/纠偏还在不在」
> 没有答案——本案补的是**推进者**和**恢复契约**，不是再补一层状态快照。

### 已经试过、不要重复的路

- **全量内存快照**：040 P1 已否决（第二真值源，不一致时无仲裁规则）。
- **重放 + 去重表**：040 P2 已否决（LangGraph 的公开教训），heal 的立场是「压根不重放」。
- **图编排框架**：038 P3 已否决。
- **把续跑塞进 `run_turn`**：见下「为什么不动执行内核」。

## 目标与非目标

**目标（本案承诺）**

1. 进程被清理后，**未完成的 Run 能自己继续**：不需要用户再发一条消息，也不需要人工点按钮。
2. 从**最后一次安全点**继续：已完成的副作用不重放；悬挂调用按 040 P2 的 heal 三档语义补齐。
3. **审批裁决不丢**：已落定的裁决保持可查；未决项在恢复后由模型再次请求时按原审批项 id
   复用，不重复弹窗、不重复执行。
4. **steering 不丢**：未 drain 的纠偏至少一次送达；允许窄窗口内重复一次（见 §7），不允许丢失。
5. 失败可解释、可放弃、可回退：任何一步恢复失败都落在**用户能看懂的原因**上，不制造假成功。

**非目标（本案不做）**

- 不做「进程活着但卡死」的运行时看门狗（这是另一张账单；触发信号＝实机出现长时间无事件但进程仍在）。
- 不做多实例 / 多进程共享数据目录的分布式恢复（RunStore/TaskStore 的单进程前提不变）。
- 不做子 agent（spawn）内部断点续跑的扩展：durable 子任务已有自己的 reconcile/接管
  （[p1-spec-durable-recovery.md](../p1-spec-durable-recovery.md)），本案只复用其结论。
- 不改 worktree 生命周期与合并语义；不自动合并、不自动提交。
- 不做跨机器迁移、不断点续传「进程内内存里的流式文本」。

## 概念裁定

### 1 安全点（round-level safe point）

把「一轮」定义为一个**可提交单元**，而不是把恢复粒度停在单条工具调用：

| 级别 | 持久单元 | 本案动作 |
|---|---|---|
| 工具级（既有） | 一条 `tool_call` 的 `intent` / `result` | 原样保留，是恢复的**证据层** |
| 轮级（新增） | 一轮工具批**全部回填**后的自洽边界 + 一条 `round` 记录 | 新增提交点，是恢复的**定位层** |

**定义**：一个**持久安全点**满足三件事——

1. 底片（`session.json`）尾部**没有悬挂 `tool_calls`**：最后一条 assistant 的每个
   `tool_call` 都有对应 `tool` 消息（与 `heal()` 的判据同源，抽成纯函数 `has_pending_calls`）；
2. 该底片已经**原子落盘**（`tmp + os.replace`，040 P1 既有）；
3. 账本追加了一条 `{"type":"round","run_id","n","messages","last_id","ts"}`
   （`last_id` = 最后一条被回填的 `tool_call` id，供人查与对账）。

**写入不变量（顺序不能反）**：先 `save()` 底片，再 append `round`。
反过来会出现「账本说有安全点、盘上却没有」——恢复器会拿一个不存在的现场开工，
这正是 040 P4 那条「append 早于 emit」的同款顺序约束，由测试钉死。

**为什么是「工具批结束」而不是「模型回答结束」**：模型回答结束就轮终了，终态由既有
收尾落盘兜住；真正会留下残局的是工具批执行到一半。批结束点是**唯一**能保证
「模型下一次调用看到的观察是完整的」的中间边界。

**恢复定位**：恢复器读账本最后一条 `round` 拿到 `n` 与 `messages`，与底片条数对账：

- 底片条数 `< round.messages` → 现场不一致（不该发生），**不自动续跑**，落 `interrupted`
  并写原因（§9）；
- 底片条数 `>= round.messages` → 以底片为准。`round` 之后的增量就是崩溃瞬间的
  半批工具调用，交给既有 `heal()` 三档补齐（有结果原样回注 / 发起过没结果 / 没发起过）；
- 账本里**没有** `round`（灰度前留下的孤儿轮，或 `FACTA_ROUND_COMMIT=0`）→ 跳过对账，
  以底片为准 + `heal`。没有定位信息不影响正确性，只少一句「从第几轮之后继续」。

**「安全点」不等于「零损失」**：它只保证「已提交的轮不重做」。崩溃瞬间那半批调用
仍然可能是「执行了但结果没落盘」，处理方式与今天完全一致——非幂等工具让模型先核验现场，
绝不重放。另一个可接受的损失是「模型最后一段纯文本回答还没落盘」：恢复会重新生成，
不涉及副作用。本案不宣称消除这些窗口，只把工具侧的窗口从「整轮」缩到
「崩溃时正在飞的那一批」。

**落点**：`CheckpointWriter` 构造时增加可选 `session` 句柄（或等价的
`snapshot: Callable[[], tuple[int, bool]]`）。`on_event("tool_result")` 追加结果后，
若 `has_pending_calls(session)` 为假 → `save()` → append `round`。批**未**结束时
仍然只写账本、不存底片（040 P6 的 I/O 预算不变）。**loop/executor 零改动**。

### 2 恢复租约（resume lease）

在 Run 元快照上增加一个**恢复租约**，只存底片/账本表达不了的四件事：

```jsonc
// data/tasks/runs/<run_id>.json（既有文件，字段为加法）
{
  "mode": "chat",              // 重建 agent 用（技能名或 chat）
  "repo_root": "",             // 技能 mode 的目标仓
  "steer_pending": "",         // 未 drain 的纠偏（§7）
  "resume": {
    "policy": "auto",          // auto | manual | off
    "attempt": 0,              // 已尝试自动续跑次数
    "from": "",                // 本 Run 由哪个 Run 恢复而来
    "reason": ""               // 放弃原因（人能读的一句话）
  }
}
```

**为什么放元快照而不是新存储**：元快照已经是「每 Run 一个文件、原子写、启动可枚举」
的现成面（[run_log.py](../../src/facta/server/run_log.py#L54)）；新建第三个存储只会多一份
生命周期要维护。**它不复制任何状态**——消息、计划、摘要仍在底片，安全点在账本，
裁决在 `ApprovalStore`；元快照只回答「要不要恢复、用什么参数、已经试过几次」。

**租约的写入时机**：Run 创建（落地 policy/mode/repo_root）→ 每次 `request_steer`
（写信箱）→ 恢复启动（`attempt+1`、`from`，并接收旧租约的信箱：**先写新租约、
再清旧租约**）→ 放弃（`reason`）。**不逐轮写**：安全点已经在账本里，
元快照不需要跟着每轮重写。

**归属字段必须在线程起跑前进盘**：`task_id` 现在是 Run 创建之后才补的
（`_create_run_with_backoff`，[app.py](../../src/facta/server/app.py#L1255)）——
若恰在这之后崩溃，盘上元快照的 `task_id` 是空串，恢复器会把**任务 Run 误判成聊天 Run**。
因此 `create_if_idle` 接收 `task_id/mode/repo_root` 并在 `_adopt` 的首次 `write_meta`
里一次落齐；缺省值保持旧调用逐字节不变。这是本案对既有创建路径的唯一收口。

### 3 恢复器（宿主的推进者）

新增 `src/facta/orchestrator/resume.py`，只做**纯规划**：

```python
plan_boot_resume(metas, tasks, now) -> list[ResumeDecision]
# ResumeDecision: run_id / session_id / task_id / mode / repo_root /
#                 attempt / predecessor / skip_reason
```

判定顺序（先归属、再安全、最后资源）：

1. **终态跳过**：盘上已经是 `completed/failed/cancelled` 的不碰。若元快照非终态、
   但账本里同 `run_id` 有 `done` 行 → 视为收尾元快照漏写，**按 `done` 行的状态修元快照、
   不重跑**。该对账只在账本未被后续新话题截断时有效（`begin()` 的既有截断语义）；
   对不上时按「无 `done`」保守处理。
2. **归属判定**：
   - `task_id` 非空，或该 `session_id` 被任一非终态 Task 引用 → **交给 Task 队列**，
     恢复器不直接起 Run（否则同一会话会被两套 starter 争抢，`create_if_idle`
     的会话互斥被绕过）。
   - `task_id` 非空但所属 Task 已终态或不存在 → **不恢复**，收口 `interrupted`，
     原因「所属任务已结束」。
   - 所属 Task 为 `blocked`（保险丝）→ 只收口、不恢复；等任务被人工 resume 后，
     由任务队列首轮恢复。
   - 否则归恢复器自己处理。
3. **新近性判定**：同一会话里若存在**创建时间更晚**的 Run（任意状态），放弃恢复这个
   旧孤儿轮——后来的执行进场时已经 `heal` 并 `begin` 截断了账本，现场被消费过；
   再按旧 Run 恢复会基于错误的前置条件重跑。手动端点同样拒绝（409，
   文案见 PRD §5）。
4. **策略判定**：`policy == "off"` 跳过；`manual` 只允许手动端点触发；
   `auto` 进入下一步。`/api/runs/sync`（headless）创建的 Run 默认 `manual`——
   调用方拿过 `timed_out` 后有自己的重试逻辑，服务端再起一个会成为幽灵 Run。
5. **时效判定**：`now - created_at > RUN_RESUME_WINDOW_S`（默认 24h）跳过，
   写原因「已超过自动续跑时限」。**周任务重启后突然开始烧 token 是真实事故**，
   宁可让用户手动继续。
6. **次数判定**：`attempt >= RUN_RESUME_MAX_ATTEMPTS`（默认 2）跳过，写原因
   「连续恢复失败」。
7. **资源判定**：`create_if_idle` 拒绝（同会话有在飞 Run → 用户已接管；
   全局槽满 → 排队）分别处理。前者放弃本次自动恢复并写原因；后者进恢复队列，
   由既有 60s 巡检顺带重试（挂 `_queue_tick` 一次调用，不新增常驻线程）。
   队列条目有 TTL（默认 10 分钟），超时按放弃处理（原因「启动时并发已满，未能自动恢复」）。
   启动时给聊天恢复的上限是 `max_in_flight - 队列中任务数`：**任务优先**（117 的取向），
   剩下的槽才给聊天/技能 Run。

**启动时序**（`create_app`，[app.py](../../src/facta/server/app.py#L2420)）：

```
reconcile_subtasks（既有）
→ requeue_on_boot（既有，任务侧登记 resume_from_run）
→ _maybe_start_queued（既有，任务 worker 先起跑）
→ plan + start 恢复器（新，只处理非任务归属的孤儿轮，用剩余槽位）
→ _queue_tick（既有巡检，顺带重试未起的恢复）
```

**归属即互斥**：Task 的 Run 只由 `_task_worker` 起；聊天/技能 Run 只由恢复器起；
`create_if_idle` 仍是唯一准入闸。恢复器**不**抢任务会话，任务 worker **不**抢聊天会话。

**收口写回**：规划出结论（起新 Run / 放弃 / 被更新执行取代）后，把旧 Run 的元快照
**写回终态 `interrupted` + `resume.reason`**。`interrupted` 目前只在读侧现推
（[run_store.py](../../src/facta/server/run_store.py#L399)），盘上一直是非终态；
不收口的话每次启动都会重新扫到同一条孤儿。写回失败不影响正确性（下次启动按新近性
再判一次），但会让启动日志变吵。

### 4 续跑动作：新 Run + `user_text=None` + 既有 heal

恢复不是把旧 Run「复活」，而是**同一 Session 上起一个新 Run**：

- 旧 Run 保持 `interrupted`（终态不被洗白，与 durable 子任务 PR2 的「父 Run 不假装
  跨进程存活」同一条纪律）；恢复执行、事件、账单归新 Run。
- 新 Run：`session_id/task_id/title/mode/repo_root` 从租约复制，`_final_session` 等
  运行时字段全新；`user_text=None` 走既有崩溃续跑语义（040 P2 的
  `load → heal → run_turn(None)`）——**不追加任何提问**。
- `_run_worker` 的既有顺序不动：load → heal → `writer.begin/resume` → `run_turn`。
  新 Run 的 `heal()` 会消费旧账本尾部，因此**必须在 begin 之前**（040 不变量）。
- **事件**：`run.resumed{from, attempt, healed, safe_point}` 在 heal 之后、`run_turn`
  之前发出（`run.healed` 照旧）。前端用它画系统分隔；刷新页面后改用
  `/api/runs` 的 `resume` 字段复原，不依赖事件重放。`run.resumed` 之后的
  `run.healed` 不再单独提示，避免两条系统说明叠在一起。

**与 115 的「续跑注入消息」严格分开**：

| 场景 | 输入 | 语义 |
|---|---|---|
| 崩溃恢复（本案） | `user_text=None` | 把被中断的这一轮做完；不改变用户意图 |
| 计划推进（115） | `[自动续跑] 计划尚有…` | 开新一轮推进；是任务层的决策 |

**命名**：115 已用「自动续跑」指计划推进。为避免混用，代码与事件一律用 `resume`
（`resume.py` / `run.resumed` / `POST /api/runs/{id}/resume`），对外文案统一说「继续」；
文档里出现「自动续跑」时限定为「Run 级崩溃恢复」。

任务侧的顺序因此是：**先恢复被中断的那一轮（None），再按计划续跑（注入消息）**。
`requeue_on_boot` 为干净的 `running` 任务记录 `resume_from_run = 最后一个非终态 Run`；
`_task_worker` 首轮见到它就传 `user_text=None`，成功后清空该字段，回落现有注入消息路径。
**这不增加任务级并发语义**：仍然是同一个 worker、同一时刻一个 Run。

**账本追加而非截断**：恢复起的 Run 用 `CheckpointWriter.resume(run_id)`（已有，
[checkpoint.py](../../src/facta/orchestrator/checkpoint.py#L130)）——旧 `run/intent/result`
是崩溃现场证据，一行都不能丢。普通新消息仍走 `begin()` 截断（040 P5 的 ponytail 不变）。
**这是 040 P5 的口径修正**：不是「每轮都截断」，而是「新话题截断、同一现场的续跑追加」；
P5 的前提「历史 run 的账本没有消费者」在恢复器出现后不再成立——崩溃现场就是它的输入。

**为什么不做「同一个 run_id 复活」**：Run 是进程内对象，事件 seq、订阅队列、确认槽都是
内存态；让旧 id 复活会让「旧 Run 的事件流」与「新执行」共用一个身份，审计与前端都无法
区分「中断前」和「恢复后」。新 Run + `from` 指针是更诚实的账。

### 5 payload 重建

**payload 不是持久对象，永远现推**：`build_payload(session.messages, summary,
summarized_upto)` + 轮首 stamps（[loop.py](../../src/facta/orchestrator/loop.py#L472-L475)）。
恢复只需要保证「重建所需的输入都在盘上」，不需要保存任何 prompt 文本。

| 输入 | 来源 | 恢复动作 |
|---|---|---|
| 消息史 | `session.json` | load 后 heal 补齐尾部 |
| 摘要 / `summarized_upto` | `session.json` | 原样读；heal 只在尾部追加，游标天然有效 |
| 计划板 | `session.json` 的 `plan` 段 | 原样读；不重放 `plan.*` 事件 |
| 人设 / 工具菜单 | `mode` + `repo_root` | 租约里取，走既有 `_agent_for_mode` / `_sandbox_agent` |
| workspace / worktree | 任务：`_ensure_task_worktree` 现算；聊天：无 | **不持久化路径**，避免 worktree 换代后指错；与今天每轮起跑同一来源 |
| 授权档位 | `Task.authorization` / `authorized_write` | 原样沿用，不因恢复升档（PRD §6） |
| 审批仓 | `_approval_store_for(task_store)` | 同一单例，重启同源 |
| 账单切片 | 新 Run 现算 | 旧 Run 的 `usage` 不改写 |
| 轮次预算 | 新 Run 新预算 | 恢复是新一轮，`agent.max_tool_rounds` 重新起算；总量由 Task 保险丝管 |

**一致性检查**（恢复器开工前，失败即放弃自动续跑）：

- `session.json` 不存在 / 不可解析 / 会话 id 非法 → 放弃；
- 技能 mode 已卸载、版本漂移、`repo_root` 不存在 → 放弃（技能任务另有
  `_installed_skill_block_reason` 的 `blocked` 语义，沿用）；
- 账本最后 `round.messages > len(session.messages)` → 放弃（现场不一致）。

**不重建的东西**：`RouteDecision`、`stuck_streak`、DSML 泄漏重试计数、`_close_out`
进度——这些是**轮内局部状态**，新一轮重新计算是正确语义（崩溃本来就打断了这一轮）。

### 6 与 checkpoint 账本、`ApprovalStore` 的边界

三者的职责必须一刀切开，否则会互相污染：

| 存储 | 回答的问题 | 本案怎么用 | 本案不做什么 |
|---|---|---|---|
| 底片 `session.json` | 模型看到的上下文是什么 | 唯一状态真值；load + heal | 不另存快照 |
| 账本 `{sid}.jsonl` | 这条调用发起过没有、结果是什么、这一轮到哪儿了 | 追加 `round`（定位）与 `approval`（闸门事实） | 不存消息、不存裁决、不存计划 |
| `ApprovalStore` | 这项操作人批了没有、执行了没有 | 裁决真值；恢复后重新呈现 pending 项 | 不拿它当恢复的唯一证据（账本才是）；`executed` 只服务审批幂等 |

**审批项需要两个加法字段**（旧档缺字段按默认读，向后兼容）：

- `session_id`：让聊天 Run 的 pending 项也能按「同会话 + 同工具 + 同参 + 同目标」复用
  （`_reuse_pending` 现在只对 `task_id` 非空生效，[app.py](../../src/facta/server/app.py#L820)）。
  **只复用 `pending`**：已决项绝不因为恢复而重放裁决；同参新操作仍按 `find` 的新旧次序裁定。
- `tool_call_id`：由执行侧从 `current_tool_call_id()` 取（[telemetry.py](../../src/facta/core/telemetry.py#L124)，
  executor 已为串行/并行都注入作用域），把审批项锚到具体调用上。

**账本新增 `approval` 记录**（由 `_ApprovalFlow` 通过 writer 的 journal 缝写入）：

```jsonc
{"type":"approval","id":"call_9","approval_id":"a1","state":"pending"}   // 挂起前
{"type":"approval","id":"call_9","approval_id":"a1","state":"approved"}  // 裁决后
```

**接线顺序**：`_ApprovalFlow` 在 writer 之前构造（[app.py](../../src/facta/server/app.py#L1063)），
journal 回调在 writer 就绪后、`run_turn` 之前注入；flow 只认
`Callable[[str, str, str], None]`（tool_call id / approval id / state），不认识 writer 类型。

heal 因此能把「卡在审批上的调用」和「跑到一半的调用」分开，把既有三档扩成
**四类现场**（`pending` / `approved` / `rejected` / 无审批记录）：

| 账本现场 | heal 给模型的补位结果 |
|---|---|
| 有 result | 原样回注（不重跑） |
| intent + `approval: pending` | 「上次在等待审批时被中断，**没有执行**；恢复后会重新请求确认」 |
| intent + `approval: approved`、无 result | 「审批已批准，但执行结果未知；先核验现场，再决定是否重做」 |
| intent + `approval: rejected`、无 result | 「审批被拒绝，这次调用没有执行；需要的话换个方案」 |
| intent、无 approval、无 result | 既有三档：可重做 / 先核验现场 / 账本没记录 |

**毫秒级窗口**：`tool_started` 落盘与 `approval` 记录写入之间有极短间隔，若恰好在此崩溃，
heal 只能退化为既有保守档（「先核验现场」）——不会误判成已执行，只是多一次只读核验。

**恢复开场不代执行**：恢复器不会把 pending 的调用重放一遍，也不会替用户裁决。
pending 项留在 store 里（`session_id` 让它可被同会话查到），模型恢复后重发同参调用时
命中同一项、呈现同一张卡；若模型改道，该项仍是可查/可改判的历史，不产生副作用。

**启动扫描不变**：`approved && !executed && !result` 仍标 `unknown_result`（保守方向）。
恢复时该审批项作为「已裁决、结果未知」重新呈现，用户在面板上看到的是**结果未知**，
不是「又被问了一次」。

### 7 steering 信箱不丢

- **持久化**：`request_steer` 成功后把 `steer_pending` 写进元快照；租约只在
  「纠偏已进底片并落盘」之后才清。实现落点：`steer_source` 仍只做 `take_steer()` 取件
  （清内存）；`_run_worker` 的 `_forward` 收到 `steer.applied` 时按
  「writer.on_event（save 底片）→ `run.confirm_steer()`（清租约）」顺序处理。
  **两阶段，先落底片再清信箱**。
- **恢复时**：新 Run 起跑前把旧租约里的 `steer_pending` 灌进 `Run.steer_pending`，
  检查点① 第一次 drain 就生效。
- **语义是「至少一次」，不是「恰好一次」**：崩溃若恰好发生在「底片已存、租约未清」
  之间，恢复会**再送达一次**同一条纠偏。重复一条用户指令对模型的伤害远小于丢一条；
  这条窗口如实登记，不用内容摘要去做「恰好一次」的去重（摘要碰撞会丢真指令）。
- **终态兜底不变**：交互轮收尾后仍在信箱里的 steer 仍发 `steer.dropped`（115 评审问题 7）。

### 8 幂等与审计如何不被破坏

**幂等四条不变量**（测试钉死，改一条即红）：

1. **不重放**：恢复路径只调用 `heal` + `run_turn(None)`，不存在「重新执行历史调用」的代码路径。
2. **已决结果原样回注**：有 `result` 的悬挂调用只写 tool 消息，不再进 `registry.execute`。
3. **审批未决不执行**：`pending` 的调用在 heal 里被明确标注「未执行」，恢复后重新走确认闸，
   不因为「上次点过菜」就直接跑。
4. **半批窗口如实暴露**：非幂等且结果未知的调用，模型收到的文案是「先核验现场」，
   不是「已成功」。

**边界说明**：系统从不重放。若模型在被明确告知「结果未知」后仍选择重做，那是模型依据
现场做出的新决策，不是恢复器把它重放了一遍——两者可区分：系统重放不会产生新的
`tool.started` / 审计行，模型重做会。

**审计（`data/audit/`）三条边界**：

- heal **不写审计**：它没有真实执行，写进去就是伪造「这次调用跑过」的记录；
  恢复后的第一次真实调用由 `registry.execute` 正常落审。
- 审计**不参与恢复决策**：它按天滚动、结果截断（100/500 字）、没有 `tool_call_id`，
  只适合人查；恢复证据只认账本。
- 旧 Run 的审计与账单**不改写**：新 Run 的调用是新记录，`run.resumed` 事件带
  `from` 指针供人回溯。按 Run 切分审计仍不做（与 115 §4 的 `CallLedger` 升级路径同源）。

### 9 失败、放弃与呈现

恢复不是「一定要成功」，而是「失败要说得清」：

| 情形 | 落点 | 用户看到 |
|---|---|---|
| 超过时效窗口 | `resume.reason="已超过自动续跑时限"`，Run 保持 `interrupted` | 「上次执行被中断。已超过自动续跑时限，可手动继续。」 |
| 次数耗尽 | `resume.reason="连续恢复失败（已尝试 N 次）"` | 同上 + 「继续」按钮 |
| 现场不一致 | `reason="恢复现场不一致（底片/账本对不上）"`，**不自动续跑** | 「上次执行的现场不完整，未自动继续」+ 「查看记录」 |
| 技能/仓库缺失 | 沿用任务侧 `blocked` 语义或恢复器 `reason` | 「原技能/仓库已不可用，无法自动继续」 |
| 用户已接管 | `reason="会话已有新的执行"`，静默跳过 | 无额外提示（用户正在用） |
| 恢复中再次崩溃 | `attempt+1`，下次启动再试；到顶转放弃 | 第 N 次恢复徽标；耗尽后给原因 |

**不新增 Run 状态**：旧 Run 仍是 `interrupted`，新 Run 走既有
`running → completed/failed/cancelled`。**原因不塞进 `preview`**（那是交付摘要），
放 `resume.reason` 并由接口显式暴露。

**手动继续**：新增 `POST /api/runs/{run_id}/resume`（202），只对 `interrupted`、
非任务归属、且**是该会话最后一次执行**的 Run 生效；内部起新 Run + `user_text=None`，
`policy=manual`。会话已有后续执行时 409，不做「从旧现场重跑」这种会骗人的恢复。
**这兑现 040 P7 的触发信号**（「等前端要做一键续跑时再开」）；任务 Run 继续走
`POST /api/tasks/{id}/resume`，不新增第二条任务入口。

### 10 灰度与回退

**开关**：`FACTA_RUN_AUTO_RESUME`，取值 `off | chat | all`，缺省暂定 `off`。

| 阶段 | 取值 | 行为 |
|---|---|---|
| A 合入 | `off`（缺省） | 服务端行为与今天一致：恢复器不启动、`round` 提交也不写（`FACTA_ROUND_COMMIT` 缺省跟随开关，可单独打开做诊断）；只多出代码路径，不多写文件。前端「未开启」提示随阶段 B 一起发布 |
| B 灰度 | `chat` | 只自动恢复非任务归属的 Run；任务侧仍走 117 的回落 |
| C 全量 | `all` | 任务侧首轮也走 `user_text=None` 的轮级恢复 |

**灰度看板**（验收前必须能回答）：自动恢复次数 / 放弃原因分布 / 恢复后首个 Run 的终态 /
heal 条数分布 / 重复 steer 命中次数 / 恢复产生的成本。

**回退**：

1. 把开关置 `off`（或回滚一行启动接线）→ 立即回到「孤儿轮只标 `interrupted`」。
2. 数据层无需迁移：租约字段是加法；账本 `round` / `approval` 记录对旧
   `read_ledger` 是未知类型、自动跳过；`ApprovalItem` 新字段有默认值，旧档可读。
3. 旧版本服务读到新元快照会忽略未知字段；但旧 `write_meta` 会**覆盖掉**租约
   （降级后再次写这个 Run 时）。这是可接受的回退代价：降级即关闭功能。
4. `round` 提交带来的额外 save 可单独关闭（`FACTA_ROUND_COMMIT=0`），
   只损失定位精度，不损失正确性（heal 仍在）。

## 与既有 ADR 的关系

- **038**：P1 的「最小状态」不变——本案没有新增状态快照，只新增「安全点指针」；
  P2 的重放语义在 040 已收紧为「不重放」，本案沿用收紧后的口径并扩到启动自动触发；
  P3 的「不引图编排框架、粒度只到事件边界」不变——轮级提交仍是事件边界，不是任意中点；
  P4 的「只覆盖主 loop」不变——子 agent 仍走 durable 子任务那条线。
- **040**：P1「底片唯一真值源」不变——账本字段从 `intent/result` 两件扩到
  `intent/result/round/approval` 四件，但后两件只存指针与闸门状态，不存内容；
  P4「append 早于 emit」扩展为「save 早于 round」；写入点表新增一条「工具批结束」，
  且只在批结束时 save（P6 的 I/O 预算不变）；P5 从「每轮截断」修正为「新话题截断、
  同一现场续跑追加」；P7「不开 resume 端点」因消费者出现而开（手动继续）。
- **102**：`user_text=None` 在 HTTP 边界表达不了——本案的答案不是让客户端传空串，
  而是**服务端内部**起 `None`；对外只暴露「继续」这个动作。
- **114**：五层概念与「不重写内核」红线不变；本案只落在 Harness 调度层。
- **115**：Task 宿主循环、steering、保险丝、注入消息全部沿用；新增的只是
  「崩溃后的第一步用 `None` 而不是注入消息」。115 的负决策「不用 `user_text=None`
  做计划续跑」仍然成立——两者语义不同（§4 表）。
- **117**：改其 §1 的负决策「任务级不做无缝续跑」。理由不是「重跑有成本」，
  而是：①「重跑」会丢掉被中断那一轮的**未 drain steering 与 pending 审批**；
  ②恢复粒度不对会让用户对长任务的信任打折。117 的队列、并发上限、watchdog 不动。
- **README**：实现落地时须删掉「Run 不做断点续跑」那一行边界（[README](../../README.md#L282)），
  本案只起草，不改宣称。

## 为什么不动执行内核

这是本案最重要的一条边界，四条理由：

1. **内核不该认识进程生命周期**。`run_turn` 的契约是「一轮对话」，两条 I/O 缝、
   一个取消拉缝、一个 steering 拉缝；它不知道 Session 从哪来、Run 是谁、进程会不会死
   （S2a 的分层）。恢复是**宿主**的事：谁拥有进程、谁拥有盘、谁负责重新拉起线程——
   这些答案在 CLI、Web、VS Code 壳里各不相同，塞进内核会让三条宿主路径分叉。
2. **需要的事实已经全在缝上**。工具批结束可以从 `tool_result` 事件 + 底片尾部判定；
   安全点落盘可以用 writer 已有的 `save` 回调；恢复动作是既有的 `heal` + `run_turn(None)`。
   没有一条新语义必须由内核表达。
3. **改动内核的代价不对称**。`loop.py` 被主对话、spawn、evalkit、CLI 四条路径共用；
   任何新缝都要重新论证 040 的顺序不变量与 S6b 的并行事件交错，收益却只是
   「少一次尾部检查」。用 writer 观察者模式能拿到同样的信息，风险小一个数量级。
4. **可回退性**。宿主层开关可以一键关闭；内核语义一旦写进 `run_turn`，回退就要动
   所有调用方。这与 114 的「演进只发生在编排层与数据层」逐字一致。

**唯一一处「贴着内核」的改动**是 `CheckpointWriter` 增加 `session` 句柄。它仍是
观察者（挂在既有 `on_event` 缝上），不改变 `run_turn` 的任何返回、事件或状态。

## 落点清单（供开工）

| 文件 | 改动 |
|---|---|
| `src/facta/orchestrator/resume.py` | **新**：`plan_boot_resume`（纯函数）+ `ResumeDecision` + 常量（窗口/次数/开关）+ 恢复原因词表 |
| `src/facta/orchestrator/checkpoint.py` | `CheckpointWriter` 可选 `session`；`tool_result` 后判定尾部自洽 → `save` → append `round`；`steer.applied` → `save` 底片（供租约两阶段清空）；`read_ledger` 增 `rounds` 投影；`heal` 感知 `approval` 记录（约束：审批未决不写成已执行） |
| `src/facta/server/run_store.py` | `Run` 增 `mode/repo_root/resume_policy/resume_attempt/resumed_from/resume_reason`；`create_if_idle` 增可选 `task_id/mode/repo_root/resume_policy`（缺省零变化，首次 `write_meta` 即齐归属）；steering 信箱两阶段（`take_steer` 只清内存，租约由 `confirm_steer` 清）；`request_steer` 落租约；`_from_disk` 读回 `steer_pending`/租约；`ApprovalItem` 增 `session_id/tool_call_id`（有默认值） |
| `src/facta/server/run_log.py` | `write_meta` 追加 `mode/repo_root/steer_pending/resume`（显式挑字段，线程/锁字段仍不进盘）；新增 `write_status(run_id, status, reason)`（read-modify-write，只改状态与原因，不覆盖租约）供恢复器把孤儿轮在盘上收口为 `interrupted` |
| `src/facta/server/app.py` | 启动接线：`plan_boot_resume` + 起 `_run_worker(None)`；`_run_worker` 增 `resume_from` 参数（`writer.resume()` 而非 `begin()`，并回填旧租约的 steering）；`run.resumed` 事件与 SSE 映射；`_queue_tick` 顺带重试；`/api/runs` 响应加 `resumed_from` / `resume`（加法）；`POST /api/runs/{id}/resume`；`_ApprovalFlow` 记 `approval` 与 `tool_call_id`；`_reuse_pending` 支持 `session_id`；`_task_worker` 首轮吃 `resume_from_run`（同样走 `writer.resume`，起跑后清字段） |
| `src/facta/orchestrator/task.py` | `Task.resume_from_run`；`requeue_on_boot` 为干净的 `running` 任务登记最后一个非终态 Run（`next_text` 清空的既有语义不变，worker 仍负责代打）；`POST /api/tasks/{id}/resume`（含 blocked 放行）同样登记，避免手动恢复退化成注入消息 |
| `tests/test_resume.py` | **新**：规划纯函数（归属/时效/次数/终态漏写）、round 提交顺序、账本追加不截断、payload 重建、审批四档、steering 恢复、回退开关 |
| `tests/test_checkpoint.py` / `tests/test_app.py` | 钉住 040 不变量仍绿；`/api/runs` 字段快照加法；resume 端点 202/409 |
| `evals/scenarios/` + `evals/resume_eval.py` | kill-resume 场景升级：kill 后**不手动**续跑，由恢复器自动接着跑；断言累积副作用仍恰好 N 次 |
| `docs/prd-run-auto-resume.md` / `docs/acceptance-*.md` | 用户可见面按 ADR 120 门槛配套（本案先出 PRD，验收清单随实现 PR） |
| `README.md` / `docs/architecture.md` | 实现落地时更新「已知边界」与索引摘要（本案只加索引行） |

## 风险登记

| # | 风险 | 处置 |
|---|---|---|
| 1 | **崩溃循环**：恢复动作本身把进程再次打崩，启动即崩 | 次数上限（默认 2）+ 时效窗口 + 开关可关；放弃原因落盘，不静默重试 |
| 2 | **双进程同数据目录**：两个服务实例各扫一次孤儿轮，重复起 Run | 沿用「单进程本地盘」前提（实现 PR 在 README 明写）；恢复器只信 `create_if_idle` 的原子准入；多实例是既有全局触发信号（换外置存储） |
| 3 | **元快照漏写终态**（`finish` 写盘失败）导致误判「未完成」 | 对账账本 `done` 行：有 `done:completed` 只修元快照不重跑；无 `done` 才视为孤儿 |
| 4 | **底片与账本不一致** | `round.messages > len(messages)` 即放弃自动续跑，落原因；绝不猜现场 |
| 5 | **steering 重复送达** | 接受「至少一次」；两阶段「先存底片、后清租约」把窗口压到纳秒级；不做内容去重 |
| 6 | **审批误复用** | 只复用 `pending`；已决项永不重放；同参新操作仍按 `find` 新旧次序裁定；编辑走既有版本链 |
| 7 | **恢复后参数漂移**（技能改名/卸载、仓库路径失效） | 恢复前校验；失败即放弃并说明；技能任务沿用 `blocked` 原因文案 |
| 8 | **旧 Run 身份被洗白** | 旧 Run 永远保持 `interrupted`；新 Run 用 `resumed_from` 指回去；账单/审计/事件全归新 Run |
| 9 | **额外 save 的 I/O** | 只在「批结束」写一次（不是每工具）；`FACTA_ROUND_COMMIT=0` 可关；实测超阈值再改增量落盘（040 反方 2 同款触发信号） |
| 10 | **自动恢复烧钱** | 24h 时效 + 2 次尝试 + 只在启动时触发 + 技能任务仍受 Task 成本/时长保险丝；看板可见 |
| 11 | **headless 调用方重复收到结果** | `/api/runs/sync` 的 Run 默认 `manual`，服务端不自动续跑；调用方自己的重试逻辑不变 |
| 12 | **测试面扩大导致 flaky** | 规划逻辑做成纯函数单测；端到端只用「计数累积 + 终态」断言，不依赖时序竞态 |
| 13 | **用户把「杀进程」当停止手段**，下次启动却又自动跑起来 | 明确引导用「取消」（写终态，永不恢复）；恢复后的新 Run 首屏给「停止」；是否把优雅停机（SIGTERM）标成不自动恢复，见待裁决 6 |
| 14 | **账本随恢复增长**（追加不截断） | 自动路径被 attempt=2 兜住；手动恢复可累积，触发信号＝单会话账本 > 2MB 时改为「恢复前把旧段归档到 `.1`」，本期不做 |

## 待裁决（评审时请拍板）

1. **默认值**：合入时 `FACTA_RUN_AUTO_RESUME=off`，还是直接 `chat`？（建议先 `off`，
   过 evalkit 与一轮实机后再翻。）
2. **时效窗口**：24h 是否合适？是否要按 Run 类型分档（聊天 24h / 任务不限，由任务保险丝管）？
3. **手动 resume 端点**：是否本期就开，还是先只做自动恢复、手动继续仍走「发一条消息」？
4. **任务侧首轮**：是否本期就改成 `user_text=None`（更准确，但改变 117 现状），
   还是任务侧先维持注入消息、只让聊天 Run 自动恢复？
5. **`round` 记录是否带 `plan` 摘要**：带上便于人查，但会与底片重复；
   建议不带（底片已有 plan 段），评审确认。
6. **优雅停机要不要算「不自动恢复」**：SIGTERM（关机、壳退出）与 kill -9/OOM 的意图
   不同，但系统级 SIGTERM 又常出现在「重启后希望继续」的场景。建议本期不区分
   （统一自动恢复 + 显著提示 + 可立即停止），把「停机标记」留作实机反馈后的下一刀。

## 反方意见

1. **「不如直接把 `run_turn` 做成可恢复的状态机」**——否决：见「为什么不动执行内核」；
   状态机的正确性成本远高于「安全点 + 不重放」这套最小语义，而收益只是少一次
   tail 检查。
2. **「自动续跑会让用户失去控制感」**——部分成立。处置：只在启动时触发、有时效与
   次数上限、界面显著标注「已自动恢复」、任何失败都停在可解释状态；用户随时可取消
   新 Run（既有取消端点）。
3. **「多一条 `round` 记录是不是重复造账」**——不重复：账本原本只有「单条调用」的
   粒度，没有「这一轮到哪儿」的定位；`round` 只存指针（轮号/消息数/最后 id），
   不存内容，符合 040「只存底片表达不了的东西」。
4. **「直接复用 `requeue_on_boot` 的任务回落就好了，聊天 Run 不管」**——不成立：
   聊天/技能 Run 占真实使用的大头（评审/Brief/代码交付都在 `/api/runs`），
   偏偏它们最需要「合上电脑再打开还能接着跑」。
5. **「让前端自动发一条『继续』」**——不行：那是伪造一条用户消息，会污染意图、审计
   与后续压缩摘要；HTTP 边界也不该承载恢复语义。恢复必须在服务端内部以 `None` 起跑。
6. **「审批恢复直接重新弹一个新审批项不就行了」**——不行：新项会让「同一个待审操作」
   出现两条记录，裁决历史与版本链断裂；必须复用原项 id（§6）。

## 验收（2026-12-14 按当前 main 复核）

- [x] 规划纯函数：归属/终态/新近性/时效/次数/漏写终态等分支——
      `tests/test_resume.py::test_terminal_run_is_never_touched`、
      `::test_done_line_reconciles_meta_without_rerun`、
      `::test_task_owned_run_is_handed_to_task_queue`、
      `::test_legacy_run_on_live_task_session_is_handed_over`、
      `::test_task_ended_or_missing_abandons`、`::test_task_blocked_is_only_closed`、
      `::test_newer_run_in_same_session_supersedes_old`、
      `::test_manual_policy_skipped_by_auto`、`::test_window_and_attempts`。
- [x] 顺序不变量：`save` 早于 `round` append——
      `tests/test_resume.py::test_round_committed_after_save_and_only_when_batch_closes`
      （断言 `save` 时账本里还没有 `round`）。
- [x] 恢复账本追加不截断：旧 `intent/result` 行仍在，`heal` 仍能配对——
      `tests/test_resume.py::test_resume_appends_instead_of_truncating`。
- [ ] **未验证**：端到端「kill 进程 → 重启服务 → 新 Run 自动出现 → 累积副作用恰好 N 次
      → 终态 `completed`」没有无人介入的实跑证据。
      `tests/test_resume.py::test_boot_chat_switch_resumes_into_new_run` 只覆盖启动时
      自动起新 Run、旧 Run 在盘上收口 `interrupted`、恢复事件可读；
      `evals/resume_eval.py` 仍由父进程手动起 resume 段，尚未升级为恢复器自动续跑。
- [x] 审批：pending 场景在模型重发同参调用时**同一 approval_id** 复用，批准后只执行一次——
      `tests/test_approval_flow.py::test_a6_pending_reprised_on_resume_and_decides`；
      已批准未执行场景在面板显示「结果未知」——
      `::test_a8_unknown_result_requires_verification`。
      heal 的四档现场由 `tests/test_resume.py::test_heal_uses_approval_index` 与
      `::test_heal_prefers_recorded_result_over_approval` 钉住。
- [x] steering：租约两阶段「先落底片、后清租约」——
      `tests/test_resume.py::test_steer_lease_survives_take_and_clears_on_confirm`、
      `::test_run_meta_roundtrip_restores_resume_lease`。
      **未验证**：崩溃恰好落在「底片已存、租约未清」之间导致的重复送达窗口，
      没有专门的注入用例；按本 ADR §7 接受「至少一次」，不静默。
- [x] 回退：`FACTA_RUN_AUTO_RESUME=off` 下服务端行为与今天一致（孤儿轮仍是 `interrupted`）——
      `tests/test_resume.py::test_boot_off_keeps_orphan_as_is`、
      `::test_auto_resume_switch_and_round_commit_env`。
- [x] 既有三门（pytest / ruff / mypy）全绿，040/115/117 的既有测试零回归——
      CI run `49108053637` 全量测试通过；2026-12-14 本地复核四个文件
      （`tests/test_resume.py`、`tests/test_checkpoint.py`、`tests/test_approvals.py`、
      `tests/test_approval_flow.py`）为 88 passed，`ruff check src/ evals/ tests/` 与
      `mypy` 均通过。
- [ ] **未验证**：实机一轮「真模型长任务 kill 一次，重启后无人值守跑完，事件流可见
      `run.resumed`」没有执行记录。
