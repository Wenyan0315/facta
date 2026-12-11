# P1 Spec：Task Acceptance Contract（R2）与风险化 Verifier Policy（R3）

> 日期：2026-11-29
> 状态：**已裁定，按外部评审推荐顺序实施（R5 PR1 后的下一批）**
> 依据：[外部评审总稿](external-review-ai-core-2026-11-29.md) §R2、§R3
> 基线：main `a8b8f48`（R5 PR1 已合并）
> 关系：复用[候选与验证证据 Spec](p0-spec-artifact-merge.md)与[复审修复 Spec](p0-spec-review-fixes.md)的 `Task.verifications` 证据链，不建平行验证链。

## 0. 本批裁定

1. R2 与 R3 **同一试点、同一交付**：验收契约是证据的载体，风险分级决定证据的强制力，拆开谁都不成立。
2. 契约**可选、创建时显式给定、首版不可修改**（修改路径留待触发信号；不可改 = 版本历史要求天然满足，`version=1` 与 `acceptance_history` 字段预留）。
3. 验收判定**纯确定性**：退出码、文件事实、候选绑定、人工确认。全程零新增 LLM 调用（含 V0——评审明确「V0 默认路径不新增模型调用」）。
4. 叙事回验 [`_verify_delivery`](../src/facta/tools/plan.py#L285) **不动**（ADR 062 兼容）：它继续做低成本承诺漂移检查并保持宽容语义；任务级验收在更高层用真实证据关门，硬断言失败时叙事层无法翻案。
5. 无契约任务行为不变，`outcome_evidence` 保持空串，界面显示「未设置验收」，绝不倒填「验收通过」。

## 1. 契约格式（R2 §最小契约）

`CreateTaskRequest` 增加可选 `acceptance`（判据清单，创建即固定）：

```json
[
  {
    "id": "AC1",
    "statement": "修复现有失败测试，不修改测试断言来规避问题",
    "required": true,
    "evidence": {"kind": "command", "ref": "pytest tests/test_example.py"}
  },
  {
    "id": "AC2",
    "statement": "交付候选包含源代码修改，且目标分支未变化",
    "required": true,
    "evidence": {"kind": "candidate", "ref": "current_candidate"}
  }
]
```

校验（`normalize_contract`，违者创建时 422 拒建）：

- `id` 非空唯一；`statement` 非空；`required` 布尔（缺省 true 不猜——必须显式）；
- `evidence.kind ∈ command|file|candidate|artifact|human`；`ref` 非空；
- 存储形状：`Task.acceptance = {"version": 1, "items": [...]}`。

证据类型语义（评审 R2 表 + 本批落地口径）：

| 类型 | ref 含义 | 判定（纯确定性，判定时点=任务裁决） |
|---|---|---|
| `command` | 命令串 | 在 `Task.verifications` 找 `name == ref` 且 `source ∈ executed/restored` 的**最新**记录：`passed/failed` 原样采信（带 source、operation_id=approval_id）；`result=not_run`（拒绝/超时/中断）→ `insufficient_evidence`；无记录 → `not_run` |
| `file` | 工作区相对路径 | 判定时真实 stat：存在 → `passed`（detail 记 size + sha256，不存全文）；不存在 → `failed`（硬事实） |
| `candidate` | `current_candidate` | `task.candidate` 非空**且**存在至少一条 `candidate == task.candidate` 的检查记录 → `passed`；无候选 → `insufficient_evidence`；有候选无绑定检查 → `not_run` |
| `human` | 说明文字 | 只认 `acceptance_results` 中 `source=human` 的用户确认（专门端点写入）；未确认 → `not_run`，**不得自动通过** |
| `artifact` | 产物引用 | **保留类型**：产物登记面未接线，一律 `insufficient_evidence`（诚实空缺，不装绿；触发信号=首个真实 artifact 契约出现） |

**候选失效铁律**：`command`/`human` 证据记录的 `candidate` 与判定时 `task.candidate` 不一致 → 该证据作废（`not_run`，detail「候选已变化，证据失效，需重跑/重确认」）。同参新检查必须真实重跑，不复用旧结果。

## 2. 证据记录与结果形状（R2 §证据记录）

`Task.acceptance_results: list[dict]`，每条：

```text
criterion_id / status / source / operation_id / candidate / artifact_refs / detail / at
status ∈ passed | failed | insufficient_evidence | not_run
source ∈ executed | restored | human | legacy
```

- `acceptance_results` 是**判定记录**：由 `evaluate_acceptance` 在任务裁决时从 `Task.verifications`（真实执行/恢复回填）+ 文件/候选现场 + 人工确认**推导并落盘**，不在执行链另埋第二套收集点——`verifications` 仍是运行事实唯一真值源。
- `source=executed/restored` 从底层证据记录透传；`operation_id` 取 `approval_id`（恢复回填只认同一操作 ID，不跨操作、不跨候选复用——既有 `_restore_verifications` 契约）；`human` 的 `operation_id` 为确认时生成的 uuid。
- 推导时保留既有 `source=human` 行（人工确认不被机器判定覆盖），其余行整批重算（候选变化后自动失效）。

## 3. done 语义（R2 §语义，映射 `_task_verdict`）

`_task_verdict` 收尾段改为（先计划、后验收）：

1. 计划层：`_is_task_done(session)` 不满足 → `TASK_FAILED`（现状不变）。
2. 无契约 → `TASK_DONE`，`outcome_evidence` 留空（界面显示未设置验收，不冒充存量迁移标记）。
3. 有契约 → `evaluate_acceptance` + `acceptance_gate`：
   - **pass**（全部 `required` 行 `passed`）→ `TASK_DONE`，`outcome_evidence="verified"`。可选项失败不拦 done，但偏差行照实展示。
   - **fail**（任一 required `failed`）→ 预算/续跑还有余量（`fuse_expired(task) is None`）→ **继续修正**：`continuations += 1`，返回 `[验收未通过]` 续跑消息（列出失败判据与详情），复用现有保险丝防无限循环；无余量 → `TASK_BLOCKED`（`blocked_reason` 列失败判据），人工 resume 可继续。
   - **pending**（required 存在 `not_run`/`insufficient_evidence`）→ `TASK_WAITING_STEER`，`blocked_reason="结果已生成，但验收未完成：<ids>"`（评审语义 3，不自动续跑）。
4. 无计划任务有契约同样走 3（评审语义 6）；无计划无契约仍一轮即 done（兼容）。
5. `skipped` 超闸的现有机械约束保持在前，不被验收门绕过。

`outcome_evidence` 取值：`verified` / `unverified:failed` / `unverified:incomplete`。无契约任务与存量任务保持空串，`to_dict` 不补报；`legacy_unverified` 仅保留给显式历史迁移标记，绝不写给新任务。

## 4. 风险分级与 Verifier Policy（R3）

`risk_level(task) ∈ V0|V1|V2`（V3 是统一契约保留，接入外部/敏感动作时另立安全 Spec）。判定从严，无法判定按更严档：

| 级别 | 机械判据（满足其一） | 验收行为 |
|---|---|---|
| **V2** | `authorization=="write"` 或 `authorized_write` 或存在 `verifications` 记录（真实命令执行）或存在 `command` 判据或已合入（`merge_status != "none"`） | 证据必须绑定候选；`failed/insufficient/not_run` 一律不得折成通过（fail-closed）；verdict 天然不 fail-open |
| **V1** | 有契约但不满足 V2 | 同 V2（契约即硬约束），只是无写动作面 |
| **V0** | 其余（低风险只读/叙事） | 无契约=现状零变化、零新增模型调用；有契约按契约（评审表 V0 行） |

组合规则落地：

1. **确定性证据优先**：验收门只读退出码/文件事实/候选绑定/人工确认，无 LLM 判断环节。
2. **LLM 不可篡改事实**：叙事回验（`_verify_delivery`）不参与 done 判定，真实测试失败时 judge 高分不能翻案。
3. **`insufficient_evidence` 与 `passed/failed` 三分**：拒绝/超时/解析失败→ `insufficient_evidence`，不折叠成成功（V2 fail-closed 的机械面）。
4. **验证范围可见**：`to_dict` 同时给出 `verifications`（执行事实）、`acceptance_results`（验收结果）、`merge_status`（合入状态）、`risk_level`、`outcome_evidence`。
5. **停止条件保留**：失败续跑受 `fuse_expired`（续跑次数/墙钟/成本）约束，不无限反思。
6. **独立不等于多 Agent**：不新增 Verifier 子 Agent。

## 5. 人工确认（human 证据）

`POST /api/tasks/{task_id}/acceptance/{criterion_id}/confirm`，body `{"status": "passed|failed", "detail": ""}`：

- 仅允许 `kind=human` 的判据（其余 422）；`status` 只认 `passed/failed`；
- 落 `acceptance_results` 行 `source=human`，`operation_id=uuid`，`candidate=task.candidate`（候选变化后确认同样失效，需重确认）；
- 确认后重算门：若任务处于 `waiting-steer` 且门转 pass（计划层在落 waiting-steer 时已判完）→ 直接落 `TASK_DONE`/`verified`；不满足则状态不变。

## 6. 实现落点

| 文件 | 改动 |
|---|---|
| `src/facta/orchestrator/acceptance.py`（新） | `normalize_contract` / `evaluate_acceptance` / `acceptance_gate` / `risk_level` / `record_human_confirm` / `acceptance_continue_message`；纯确定性，不 import task.py（鸭子类型，与 `should_continue` 同款分层） |
| `src/facta/orchestrator/task.py` | `Task` 增 `acceptance / acceptance_history / acceptance_results / outcome_evidence`；`TaskStore.create` 增 `acceptance` 关键字；`to_dict` 增五字段（`acceptance/risk_level/acceptance_results/outcome_evidence`，`acceptance_history` 不进响应） |
| `src/facta/server/app.py` | `CreateTaskRequest.acceptance` + 创建时 `normalize_contract` 校验（违者 422）；`_task_verdict` 增 `workspace` 关键字参数与验收门（§3）；human confirm 端点（§5） |
| `tests/test_acceptance_verifier.py`（新） | 测试矩阵 §7 |

## 7. 测试矩阵（必须全绿）

| # | 场景 | 断言 |
|---|---|---|
| T1 | 契约校验 | 非法 kind/重复 id/缺 required/空 ref → 拒绝；合法清单归一化为 `{version:1, items:[…]}` |
| T2 | 无计划 + 契约 + 零证据 | 判定 ≠ done（waiting-steer，`unverified:incomplete`）——「自然语言已完成」不能使带契约任务 done |
| T3 | 计划全 done + AC command 未运行 | 不得 done（pending） |
| T4 | command 证据 passed 且候选一致（required） | done，`outcome_evidence=verified`，结果行 `source=executed` |
| T5 | 候选变化后旧证据失效 | 旧 passed 行作废（not_run，detail 注明需重跑）；同参新检查重跑后新行生效 |
| T6 | required 全 passed + optional failed | done 通过，偏差行照实保留 |
| T7 | human 判据 | 未确认不得 done；confirm 后门转 pass，waiting-steer → done；confirm 绑定候选，候选变化后失效 |
| T8 | 无契约任务 | 行为与现状一致，`outcome_evidence` 保持空串（不再写 `legacy_unverified`） |
| T9 | required `failed`（真实测试失败、叙事再漂亮） | 不 done：有余量 → 续跑消息列失败判据且 `continuations+1`；无余量（fuse）→ `blocked` |
| T10 | 拒绝/超时的检查（verifications 结果 `not_run`） | `insufficient_evidence`，不写通过（V2 fail-closed） |
| T11 | restored 证据 | 结果行 `source=restored`、`operation_id=approval_id`；跨候选同 T5 失效 |
| T12 | file 判据 | 文件存在 → passed（detail 含 sha256）；不存在 → failed（「叙事一致但文件不存在」不得通过） |
| T13 | artifact 判据 | `insufficient_evidence`（诚实空缺，不装绿） |
| T14 | risk_level | 无契约只读→V0；有契约无命令→V1；有 verifications/command 判据/write 档→V2 |
| T15 | V0 零新增模型调用 | 无契约任务裁决路径不触任何 LLM（现有回归全绿即证，附加断言） |
| T16 | 无计划 + 契约且全 passed | done（契约满足即可收官） |

## 8. 明确不做（触发信号驱动）

- 契约的修改/删除端点（version/`acceptance_history` 字段预留；不可改=最严版本纪律）；
- `artifact` 证据登记面、V3 动作接入、Verifier 子 Agent、`reasoning_effort` 类旋钮；
- 前端验收卡片：~~推迟到 UX 批次~~ **2026-11-29 已补**（`frontend/src/tasks/AcceptancePanel.jsx`，视觉核验归 R5 PR4b）；
- 为验收新增任何 LLM 调用。

## 9. 验收对照（评审原文 → 本批）

| 评审验收条目 | 落点 |
|---|---|
| 无计划、只有自然语言「已经完成」不能使带契约任务 done | T2 |
| 全步骤 done、AC1 未运行不得 done | T3 |
| 测试通过后修改候选，旧证据失效；同参新检查真实重跑 | T5 |
| 重启恢复同一操作 ID 可回填，不跨操作/跨候选复用 | T11 + 既有 `_restore_verifications` 契约 |
| 旧任务无契约行为不变，UI 明示未设置验收 | T8 + to_dict + AcceptancePanel（无契约不显示「存量任务」） |
| 计划叙事一致但文件不存在：V2 不得通过 | T12 |
| 真实测试失败、judge 高分：最终仍失败 | T9（验收门与叙事回验解耦） |
| V2 Verifier 超时/不可解析：证据不足，不写通过 | T10 |
| V0 无契约：模型调用数不因提案默认增加 | T15 |
| 同一验收候选变化后必须重跑；恢复同操作只执行一次 | T5 / T11 |

## 10. 收益评测（2026-12-12）

R3 的残余不是结构，而是「分级是否真的省验证成本、又没放过坏交付」。离线回放报告见
[`reviews/r3-risk-verifier-benefit-2026-12-12.md`](reviews/r3-risk-verifier-benefit-2026-12-12.md)，
分析器为 [`evals/risk_verifier_analysis.py`](../evals/risk_verifier_analysis.py)（只读真实
`data/tasks` 快照 + 复用本 Spec 的 `risk_level` / `evaluate_acceptance` / `acceptance_gate`，
不接 LLM、不改运行时）。

结论（同报告）：

- 风险门在可回放的 V2 任务上按预期工作：3 条已确认坏交付（最新真实检查 failed）全部拦下，
  3 条好交付不误伤，4 条无证据落 pending；门自身 0 次 LLM 调用、单任务中位 2.8µs。
- **残余缺口**：51 条真实记录中显式契约数为 0，风险档目前只是展示/派生字段，V2 无契约交付
  仍按旧语义 `done`。因此 R3 维持「部分」，不转 fixed；要对 V2 无契约自动派生契约属于
  行为变更，需单独立项拍板（见台账 R3 条）。