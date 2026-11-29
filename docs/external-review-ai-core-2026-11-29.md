# Facta 外部评审：从 Agent 功能集合到可验收、可收敛、可复用的 Harness

> 评审日期：2026-11-29  
> 文档性质：**外部评审提案，未裁定，不代表已立项或已验收**  
> 评审对象：当日项目工作区快照；研发仍在并行迭代，未以 Git 提交作为冻结基线  
> 对照材料：《第一篇：AI核心认知篇.pdf》（117 页）  
> 读者：后续拆分 Spec 的研发 Agent  
> 前置约束：[M5 三项 P0 与并行预算修复](p0-spec-review-fixes.md)仍是开放真实仓库写入、合入试用前的最高优先级。本提案不要求打断这些修复，也不把新增机制设为它们的完成条件。

## 0. 结论先行

Facta 当前不缺更多 Agent 名词或顶层架构重写。ReAct、Plan、子 Agent、工具网关、权限与沙箱、事件化计划、持久任务、离线评测均已有实现；PDF 第 2 课列出的主要架构模式，项目大多已有对应物。当前最值得补的是四条跨层连接：

1. **目标 → 验收**：Task 目前保存 `goal`，没有结构化验收条件；无计划任务一轮返回即可 `done`。任务“运行结束”与“结果满足目标”之间仍缺一道通用契约。
2. **动作 → 证据**：已有候选绑定的检查记录和计划收官回验，但通用回验只看计划叙事与总结，不看真实产物；需要按风险决定何时必须提供外部、可复核证据。
3. **失败 → 能力**：已有冻结评测、消融臂、失败台账和 Skill，但还缺一条把真实失败固化成回归用例、再绑定 Skill 版本与复跑证据的闭环。
4. **委派 → 现场**：子 Agent 已能并行执行，但私有 Session 是一次性的；进程重启后不能从单个子任务现场续跑，也不能只重试失败项而不重跑已完成兄弟。

建议顺序调整为：**先守住三项 P0 → 完成 R1 纯观测 → 实施 R5 Durable Subtask MVP → 用对照评测决定是否继续复杂编排**。R2/R3 仍值得做，但不全部打包成 R5 的前置；R4 随 Skill 管理独立推进；原 Replan 提案顺延为 R6，仍由真实触发信号启动。

### 推荐顺序

| 顺序 | 提案 | 建议优先级 | 是否改变现有任务语义 |
|---|---|---|---|
| R1 | 逐调用 Context / Usage / Latency Trace | 下一批 P1，先行 | 否 |
| R2 | 可选 Task Acceptance Contract | P1，小范围试点 | 仅对显式创建契约的新任务生效 |
| R3 | 风险化 Verifier Policy | 与 R2 同一试点 | 仅对高风险或显式契约任务收紧 |
| R4 | Skill Eval 与失败资产化闭环 | P1/P2，随技能管理迭代 | 否，先作评测与发布门禁 |
| [R5 Durable Subtask MVP](durable-subtask-mvp-proposal.md) | 子任务持久化、重启接管、单点重试 | **P1，R1 后的编排主线** | 首版仅 Task 内只读 fan-out，其余路径不变 |
| R6 | Replan 稳定步骤身份与触发证据 | P2，触发后立项 | 是，需独立 ADR |

---

## 1. 对照 PDF 后的现状判定

| PDF 原则 | Facta 已有基础 | 仍需补的结构性缺口 |
|---|---|---|
| Context Window 是 Token Budget；成本按完整调用轨迹累计（第 5–7 页） | `UsageLedger` 记录输入、输出、成本、耗时；`CallLedger` 逐笔归因任务与 Run；ADR 080 已记录 Prefix Cache 命中 | 逐笔记录看不到本次调用的模型、用途、上下文构成、TTFT、输出速度和推理 Token；冻结评测也未导出已有 Prefix Cache 指标 |
| Prefix Cache 要结合命中率与 TTFT 观察（第 19 页） | 静态前置、动态后置及 `prompt_cache_hit/miss_tokens` 已落地 | 只有总耗时和缓存 Token，无法解释“为什么这次 Prefill 变慢”或比较不同 Skill / 工具菜单的实际代价 |
| 幻觉与验证强度按任务风险分级（第 22–25 页） | 工具最小权限、确认、沙箱、审计、注入评测较完整 | 运行权限分档较清楚，**结果验证强度**没有对应的任务级策略；高风险结果仍可能只凭叙事收官 |
| Plan 记录依赖和完成证据，按反馈重规划（第 38 页） | 计划事件化、修订必须写原因、失败步骤阻止 `done`、过量 `skipped` 有机械闸 | 步骤没有跨修订稳定身份；完成证据只是可选 note；修订原因自由文本，没有结构化触发与证据引用 |
| Delegation / Managed Agent 要有调用与返回契约（第 40、45 页） | 子 Agent 有独立上下文、工具子集、轮数预算和结论回传；fan-out 有只读并行与确定性聚合 | 子 Session 一次性，子任务没有持久身份、重启接管和定向重试；Task 顶层也缺输入验收、返回证据和结果责任契约 |
| 从 Task 转向 Outcome（第 77、93 页） | 评测区分完成、质量、介入、耗时、成本与副作用 | 产品运行时 `done` 主要由计划状态决定；无计划任务直接视为完成，未设置验收条件的任务也没有“未验证”标识 |
| Skill 应是可验证、可回归的行为契约（第 100–102 页） | Skill 已数据化，声明人设、工具、轮次预算、settle 和授权 | Skill 没有随包评测、输入输出预期、实测模型与成本记录；安装兼容不等于行为有效 |
| 经验要变成可调用、可验证、有人维护的资产（第 82、89–92 页） | ADR、失败台账、冻结任务集、消融方法都很扎实 | 真实失败到 Skill / Eval 更新的路径主要靠人工记忆，缺少强制关联和版本证据 |

### 不应重复建设的部分

- **不重复建议 Prefix Cache 基础支持**：ADR 080 和当前 `core/llm.py`、`core/telemetry.py` 已实现。
- **不新增通用 Agent 框架或重写主循环**：ADR 114 的“不重写内核”仍成立。
- **不以多 Agent 数量作为先进性指标**：当前编排缺口是让既有 fan-out 可恢复、可定向重试，不是增加 Worker 数量，更不是直接上通用 DAG。
- **不先引入本地 Tokenizer 集群**：第一阶段用供应商实际 usage 与明确标注的字符/字节估算即可。
- **不让所有任务无条件多跑一次 LLM 评审**：这会重演“验证成本高于任务本身”的问题，也会破坏 ADR 062 已验证的低摩擦设计。

---

## R1. 先建立逐调用 Context / Usage / Latency Trace

### 问题与证据

当前 [`CallEntry`](../src/facta/core/telemetry.py#L180) 记录 `call_id / operation / attempts / usage / outcome / task_id / run_id / provider / flags / cost`，但不含：

- 实际模型名、调用用途（主循环、摘要、收官回验、路由、子 Agent）；
- 请求的消息数、工具数、System / Skill / 工具 Schema / 历史 / 工具结果的大致构成；
- 单次调用耗时、流式 TTFT、总生成时长；
- 供应商返回时的 reasoning tokens 或其他细分用量；
- 与计划步骤、子任务、父调用的关联。

[`UsageLedger`](../src/facta/core/telemetry.py#L91) 已有累计耗时和 Prefix Cache 字段，但汇总值不能定位一次慢调用。 [`frozen_eval._ledger_fields`](../evals/frozen_eval.py#L213) 当前只导出调用数、输入输出 Token 与成本，已有缓存读数没有进入同一结果 JSON。

### 最小提案

在现有 `CallLedger` 上扩展，不另造一套 tracing 存储，不记录完整 Prompt 或敏感参数。可选字段缺省为 `None`，供应商未返回就标 `missing`，不得估算成精确值。

```json
{
  "call_id": "c0042",
  "task_id": "...",
  "run_id": "...",
  "purpose": "main|summary|delivery_review|router|subagent|other",
  "provider": "deepseek",
  "model": "...",
  "parent_call_id": null,
  "step_ref": null,
  "subtask_id": null,
  "timing": {
    "elapsed_ms": 1820,
    "ttft_ms": 430,
    "decode_ms": 1390
  },
  "context": {
    "message_count": 14,
    "tool_count": 9,
    "serialized_bytes": 28410,
    "components_chars": {
      "system_and_skill": 3200,
      "tool_schema": 4100,
      "history": 9300,
      "tool_results": 5100,
      "current_input": 800
    },
    "measurement": "estimated_chars_and_serialized_bytes"
  },
  "usage": {
    "prompt_tokens": 8000,
    "completion_tokens": 500,
    "prompt_cache_hit_tokens": 6000,
    "prompt_cache_miss_tokens": 2000,
    "reasoning_tokens": null,
    "source": "provider"
  },
  "flags": ["retry", "fallback"]
}
```

### 实施边界

1. 先覆盖非流式与流式网关的真实调用点；缓存命中记 `attempts=0`、零成本及时延，不伪装成下游请求。
2. `components_chars` 只用于找构成热点，字段名必须说明是估算；总 Prompt Token 仍以供应商返回为准。
3. 第一阶段不保存消息正文、工具参数、完整 Schema，只保存计数和摘要，避免审计面扩大与敏感信息复制。
4. `model` 应取实际发起调用的模型；fallback 后不能把首选模型写在结果上。
5. TTFT 只在真流式路径记录；非流式保持 `None`。总耗时与 TTFT 不混用。
6. 冻结评测结果增加 `prefix_hit_rate / llm_seconds / reasoning_tokens / cost_per_passed_task` 等可复核字段；样本少时展示原始值，不制造显著性结论。

### 验收

- 主调用、摘要、回验、子 Agent、重试、fallback、精确缓存命中各有一条正确归因记录。
- 供应商不返回细分 usage 时字段为 `null/missing`，测试不得填 0 冒充“没有消耗”。
- 流式首块前后的失败分别记录，TTFT 不错记；缓存命中不增加下游 attempts。
- 记录中不包含 Prompt 正文、API Key、工具参数原文。
- 用同一真实任务连续跑两轮，能从结果 JSON 回答：哪次调用最贵、输入构成是什么、缓存是否命中、时间花在首 Token 前还是之后。

### 后续触发信号

只有当 trace 表明推理强度或 Skill / 工具菜单是主要成本、时延来源时，才另案评估 `reasoning_effort` 透传、Skill 按需加载或工具菜单裁剪。不要先加控制旋钮再找用途。

---

## R2. 给 Task 增加可选 Acceptance Contract，区分“结束”与“达成”

### 问题与证据

[`Task`](../src/facta/orchestrator/task.py#L86) 当前有 `goal / budget / skill / authorization / candidate / verifications / merge_status` 等字段，但没有任务级验收条件。 [`_is_task_done`](../src/facta/orchestrator/task.py#L418) 对无计划任务直接返回 `True`；有计划任务只看步骤是否全为 `done/skipped`。步骤 `done` 的 note 在 [`memory/plan.py`](../src/facta/memory/plan.py#L50) 中也是自由文本，不是可核验证据。

这适合兼容旧任务和轻量对话，但不足以支撑 PDF 所说的 Outcome Owner：系统能证明“流程走完了”，不一定能证明“用户要的结果成立”。

### 最小契约

验收契约是**可选、显式确认、版本化**的输入，不让模型自行放宽。旧任务不迁移、不自动补验收条件。

```json
{
  "version": 1,
  "acceptance": [
    {
      "id": "AC1",
      "statement": "修复现有失败测试，不修改测试断言来规避问题",
      "required": true,
      "evidence": {
        "kind": "command",
        "ref": "pytest tests/test_example.py"
      }
    },
    {
      "id": "AC2",
      "statement": "交付候选包含源代码修改，且目标分支未变化",
      "required": true,
      "evidence": {
        "kind": "candidate",
        "ref": "current_candidate"
      }
    }
  ]
}
```

首版只允许少数证据类型：

| 类型 | 含义 | 约束 |
|---|---|---|
| `command` | 真实运行命令并保存退出结果 | 沿用审批、预算和沙箱；不得因契约声明而自动放行 |
| `file` | 指定文件存在，并记录路径与内容摘要 | 大文件保存 hash / 引用，不把全文塞回上下文 |
| `candidate` | 当前候选满足指定状态 | 必须绑定候选版本，候选变化后证据失效 |
| `artifact` | 已登记产物满足要求 | 保存产物引用，不只保存模型自述 |
| `human` | 需要用户确认无法自动判定的标准 | 未确认时不得标为自动通过 |

### 证据记录与状态语义

不要复用 `Task.verifications` 直接拼出另一套含义。它目前承担候选检查记录；建议新增 `acceptance_results`，或由独立 Spec 明确统一后的结构。每条结果至少包含：

```text
criterion_id / status / source / operation_id / candidate / artifact_refs / detail / at
status ∈ passed | failed | insufficient_evidence | not_run
source ∈ executed | restored | human | legacy
```

建议语义：

1. 有显式契约时，所有必需项 `passed` 才能进入任务 `done`。
2. 必需项 `failed`：预算和可恢复路径仍在时可继续修正；无法继续时进入现有 `blocked/failed`，不得写成 `done`。
3. 必需项 `not_run/insufficient_evidence`：进入 `blocked` 或 `waiting-steer`，界面明确“结果已生成，但验收未完成”。
4. 可选项失败可允许 `done`，但必须展示偏差；首版不必新增顶层 `partial` 状态。
5. 无契约的旧任务维持当前状态机，同时输出 `outcome_evidence="legacy_unverified"` 或等价展示，不能倒填“验收通过”。
6. 无计划任务如果有显式契约，也必须满足契约后才可 `done`。
7. 契约文本及其摘要在创建时固定；steering 可以改变任务，但修改或删除必需验收项必须留下用户确认和版本历史。

### 首个试点

只选“修复一个失败测试并交付候选”的临时仓库任务，复用现有 M5 端到端场景，不另造复杂业务：

- AC1：指定测试真实通过；
- AC2：检查绑定当前候选；
- AC3：合入内容与用户预览一致。

这样能直接复用 [候选与验证证据 Spec](p0-spec-artifact-merge.md) 和 [复审修复 Spec](p0-spec-review-fixes.md)，而不是再建一条平行验证链。

### 验收

- 无计划、只有自然语言“已经完成”的响应不能使带契约任务 `done`。
- 全步骤 `done`、但 AC1 未运行，任务不得 `done`。
- 测试通过后修改候选，旧 AC1 证据失效；同参新检查必须真实重跑。
- 重启恢复同一操作 ID 可回填证据，但不能跨操作、跨候选复用。
- 旧任务无契约时行为不变，UI 明示“未设置验收条件”。

---

## R3. 按实际风险选择 Verifier，而不是所有任务共用一种收官方式

### 问题与证据

[`_verify_delivery`](../src/facta/tools/plan.py#L284) 已明确记录：它只比较计划 title/status/note 与 summary，**看不见真实产物**；回验器异常、解析失败或没有 LLM 时都放行。ADR 062 将“产物层验证”列为遗留，并设定触发信号。这是当时合理的低摩擦选择，不应简单替换成“所有任务强制严格回验”。

真正需要补的是**风险分流**：哪些任务可以继续采用叙事回验，哪些必须取得外部证据，哪些必须交给人。

### 首版策略

风险不能只信模型自评，也不能只信用户选择的下拉框。至少结合实际生效的工具权限、已请求动作、可逆性和数据暴露面计算；无法判定高风险动作时按更严格档处理。

| 验证级别 | 典型范围 | 最低验收要求 | Verifier 不可用时 |
|---|---|---|---|
| V0 · 低风险只读 | 总结、创意、无事实硬约束的探索 | 保留当前轻量回验；有验收契约时按契约 | 可按现有宽容语义完成，但展示未验证项 |
| V1 · 事实或可审查只读 | 方案评审、代码解释、带证据研究 | 引用可定位；必需意见有代码/文档证据；允许“材料不足” | 必需证据缺失时不得宣称核验通过 |
| V2 · 可逆工作区写入 | 修代码、生成文件、运行测试 | 确定性检查优先；证据绑定候选；失败必须可见 | 进入 `blocked/waiting-steer`，不能 fail-open 成通过 |
| V3 · 外部、敏感或难逆动作 | 对外发布、支付、生产变更、删除重要资产 | 人工批准 + 明确目标 + 回滚/补偿或人工接受不可回滚 | 阻止动作或结果收官；保留现场 |

当前主路径可先实现 V0–V2；V3 作为统一契约保留，接入具体动作时另立安全 Spec。

### Verifier 的组合规则

1. **确定性证据优先**：退出码、文件事实、Schema、候选 hash 优先于 LLM 判断。
2. **LLM 可解释证据，不可篡改事实**：硬断言失败时，judge 不能给出“总体通过”。
3. **必须有 `insufficient_evidence`**：它是与 `passed/failed` 不同的结果，不可折叠为成功。
4. **验证范围可见**：界面分别展示“执行完成 / 验收结果 / 合入状态”，延续现有任务卡 Spec。
5. **保留停止条件**：验证轮次、任务预算、墙钟和人工介入上限沿用现有保险丝；达到上限时报告未解决项，不无限反思。
6. **独立不等于多 Agent**：需要独立验证时，先使用不同输入、真实工具和硬断言；只有真实对照证明有收益时再增加 Verifier Sub-Agent。

### 与 ADR 062 的兼容方式

- 不删除现有 `finish_plan` 叙事回验；它继续负责低成本的承诺漂移检查。
- R2/R3 的任务级验收在更高层读取真实证据，不让 `_verify_delivery` 承担所有责任。
- V0 默认路径不新增模型调用，保持 ADR 062 的“正常收官零新增摩擦”。
- V2 及以上不再把“裁判故障”视为“通过”，而是明确的证据不足。

### 验收

- 计划 note 与 summary 完全一致、但实际文件不存在：V2 不得通过。
- 真实测试失败、LLM judge 给高分：最终验收仍失败。
- V2 的 Verifier 超时或结果无法解析：显示证据不足，不写通过。
- V0 无契约普通任务：模型调用数不因本提案默认增加。
- 同一验收在候选变化后必须重跑；恢复同一操作的结果仍只执行一次。

---

## R4. 把 Skill 变成带回归证据的能力资产

### 问题与证据

[`SkillSpec`](../src/facta/skills.py#L67) 目前包含 `name / system_prompt / tools / max_tool_rounds / skip_settle / authorization`。这是清晰的最小运行契约，但无法回答：

- 这个 Skill 适用于哪些输入，应该产出什么；
- 哪个版本在哪个模型、哪个代码提交上验证过；
- 修改人设后，原有能力有没有退化；
- 安装兼容的第三方 Skill 是否真的能在 Facta 中完成任务。

[第三方技能管理提案](m5-ux-and-skill-management-plan-2026-11-29.md) 已覆盖来源、权限、固定版本和兼容预览。本提案只补“行为有效性”，不重复设计市场与安装流程。

### 最小方案：先加随包 Eval，不发明大型 Skill DSL

优先采用约定目录和少量 JSONL，不推翻 ADR 116 的简洁性格式：

```text
evals/skills/<skill-name>/
├── cases.jsonl
├── README.md          # 数据出处、运行方式、已知偏差
└── results/           # 可选；只保存脱敏且允许入库的结果
```

每条用例至少包含：

```json
{
  "id": "review-missing-workspace-binding",
  "input": "...",
  "setup": "...",
  "expected": {
    "hard_assertions": ["..."],
    "evidence_required": true
  },
  "authorization": "readonly",
  "budget": 5,
  "source": "真实失败脱敏 / 新造及理由"
}
```

运行结果必须绑定：

```text
skill content digest + Facta code SHA + provider + model + run timestamp
pass/fail + evidence + tokens + cost + latency + interventions + known deviations
```

标准第三方 Skill 的 frontmatter 后续只需增加可选的输入、输出与 `eval_ref` 指向，不复制运行权限真值源；`allowed-tools` 等外部声明仍不能授予 Facta 权限。

### 失败资产化闭环

将真实失败转为能力的固定流程：

```text
真实失败 / 试用反馈
  → 保存最小可复现输入与原始证据
  → 固化为 Skill Eval 或 frozen_eval 用例
  → 明确失败发生在 PE / CE / HE / LE / GE 哪一层
  → 只修改被归因的一层
  → 同模型同用例复跑，并跑既有回归
  → 人审后更新 Skill / Runtime / Eval 的版本记录
```

约束：

1. 失败台账中的 Agent 自述只能作为线索，不能直接当作客观根因。
2. 禁止为了让用例变绿而改题、删断言或隐藏失败。
3. 真实模型行为变更至少沿用项目现有的多轮同形态证据纪律，不由单轮结果驱动机制修改。
4. 不自动把会话经验写回共享 Skill；资产晋升必须经过脱敏、验证和用户确认。
5. “精选 / 已安装 / 兼容”与“行为评测通过”分开显示；没有评测就写“未评测”。

### 首个试点

选择内置 `review` Skill，纳入 3 类最小用例：

1. 有真实代码依据的问题应指出，并给出定位；
2. 没有问题时允许输出“未发现问题”，不得凑数；
3. 材料不足或证据冲突时必须明确说明，不得编造决定。

同时记录完成率、误报、人工核实成本、Token、费用和时延。后续第三方技能市场再把同一结果结构用于精选准入。

---

## R5. 先补 Durable Subtask，而不是直接上复杂 DAG

完整设计见 [Durable Subtask MVP 提案](durable-subtask-mvp-proposal.md)。本节只保留排期判断和边界。

### 问题与证据

[`spawn_subagent`](../src/facta/tools/spawn.py#L260) 的子 Session 只在内存中存在；[`fan_out_subagents`](../src/facta/tools/spawn.py#L396) 是同步 parallel map/join，能并行执行和聚合结果，但没有子任务级持久身份、崩溃续跑和定向重试。现有主 Run Checkpoint、Task 重排队与 Run 持久化不能自动覆盖子 Agent 私有现场。

因此，“已有 spawn / fan-out”不能等同于“已有复杂 Subagents 编排能力”。这个缺口值得继续深入，但应先解决恢复语义，而不是先增加层级和图结构。

### MVP 边界

- 只覆盖 **Task 内只读 fan-out**：持久 Subtask 记录、私有 Session、逐 attempt Checkpoint、启动 reconcile、新父 Run 接管、指定子任务 resume / retry。
- `interrupted` 走原 attempt 的 heal + 续跑；`failed` 必须显式创建新 attempt；completed / cancelled 兄弟不得重跑。
- 旧父 Run 重启后保持 `interrupted`，恢复执行、事件与计费归新的父 Task Run；不得伪装成旧阻塞调用仍在等待。
- 普通 chat / CLI、`spawn_step`、worktree、嵌套委派、依赖 DAG 和多 Agent 共享内存均不在首版范围。
- 初始化和关键写盘失败不得静默降级成“假 durable”。

### 继续深入的门禁

先比较单 Agent、当前 fan-out 与 Durable Subtask 的完成率、恢复成功率、重复模型/工具调用、成本、墙钟和人工介入。只有真实任务出现 map/join 无法表达的依赖关系，且 MVP 数据证明恢复有收益，才另立 DAG / 复杂编排 ADR。

---

## R6. 触发后再改 Replan：稳定步骤身份、证据化修订，而非先建工作流图引擎

### 问题与证据

当前计划设计的优点是 append-only、修订必须带原因、旧事件保留。 [`PlanState.revise`](../src/facta/memory/plan.py#L150) 会按新表重新编号步骤；[`view`](../src/facta/memory/plan.py#L220) 对旧 `step_updated` 指向已不存在 ID 的事件会跳过。这样保留了“发生过什么”，但跨修订追踪“同一个逻辑步骤后来怎样”比较困难。

此外，`reason` 是自由文本，没有结构化记录本次修订由工具失败、假设失效、用户改向还是验收失败触发，也没有明确哪些旧证据被失效化。

### 暂不做

- 不现在引入 DAG、通用 Workflow Engine 或复杂依赖调度。
- 不把计划步骤强制改成用户可见的另一套项目管理系统。
- 不为了一次假设中的重规划需求重写现有事件模型。

### 触发信号

出现以下任一真实、可复现形态再立项：

- 两次以上真实任务因修订重编号而重复执行已完成步骤或串错证据；
- 验收失败后无法确定哪些步骤和旧证据仍有效；
- 研发或用户无法从事件史解释“为什么改计划、哪条观察触发的”。

### 到时只补最小字段

```text
step_key        跨修订稳定的逻辑步骤 ID，与展示序号分离
revision.trigger  tool_failure | assumption_invalidated | requirement_changed |
                  verification_failed | user_steer | blocked | other
revision.evidence_refs  触发修订的工具结果、验收结果或用户指令
revision.invalidates    被失效的步骤 / 证据引用
depends_on       可选；只有真实依赖调度需求出现时再加
```

验收重点：未受影响的已完成步骤不被重跑；被替换步骤的旧证据不可继续用于新候选；每次修订能从触发证据回放。

---

## 2. 给研发 Agent 的落地拆分

### 阶段 0：不打断当前修复

- 先核对 [P0×3 + P1 + P2 Spec](p0-spec-review-fixes.md) 的最新状态，以当前主线代码为准，不根据本快照重复报旧问题。
- 三项 P0 未验收前，不扩大真实仓库写入和合入试用。
- 本提案各阶段都应先写独立 Spec / ADR；不要把“外部建议”直接当作用户已批准的功能要求。

### 阶段 1：R1 单 PR，纯观测

建议修改面：

- `src/facta/core/llm.py`：供应商细分 usage 的只读透传；
- `src/facta/core/gateway.py`：逐次时延、流式 TTFT、实际模型与调用用途挂接；
- `src/facta/core/telemetry.py`：`CallEntry` 扩展与序列化；
- `evals/frozen_eval.py`：结果导出已有缓存字段和新增时延字段；
- 对应离线测试，不修改任务状态机。

完成判据：一次真实任务结束后，不读完整 Prompt，也能解释主要 Token、成本和时延来自哪里。

### 阶段 2：R5 Durable Subtask MVP，四个小步 PR

按 [独立提案](durable-subtask-mvp-proposal.md) 拆成“持久记录与只读执行 → 启动 reconcile 与新父 Run 接管 → 单任务 resume / retry → 浏览器证据与对照评测”。不要把四个阶段合成一次大重构。

完成判据：进程被杀后，父 Task 的新 Run 能接管指定子任务现场；completed 兄弟不重跑，failed 才新建 attempt，interrupted 延续原 attempt；旧 Run 账单和历史不被改写。普通 chat / CLI、`spawn_step`、worktree 与写入合并不纳入本阶段。

### 阶段 3：R2 + R3 一个受控试点

- 独立 Spec 定义 API、持久化、旧任务兼容、UI 文案和错误态。
- 默认不改变无契约旧任务；新契约由用户显式确认。
- 复用现有候选、审批、操作 ID、验证记录与沙箱，禁止新建第二套执行系统。
- 只跑一个代码修复端到端场景，再决定是否扩到所有 Skill。
- 不把 R2/R3 全部打成 R5 的前置；两者若在同一任务相遇，必须分别归因观测和机制变更。

### 阶段 4：R4 一个 Skill 的完整闭环

- `review` Skill 增加最小 Eval；至少一次“失败 → 固例 → 修复 → 回归”真实演练。
- 将结果格式复用到后续第三方技能精选，不要求所有存量 Skill 立即补齐。
- 真实模型评测继续手动触发，不把高成本评测强行塞入每次 CI。

### 阶段 5：R6 仅在触发信号成立后立项

研发 Agent 不应把 R6 自动带入 R2/R3 或 R5 的实施范围。它们可以共享证据引用，但稳定步骤身份和重规划语义需要单独裁定。

---

## 3. 统一评测记分卡

任何 R1–R6 机制改动，都不要只报“测试通过”。同一任务、同一模型、同一基线下至少保留：

| 维度 | 指标 |
|---|---|
| 结果 | 必需验收通过率、无证据收官数、失败/受阻是否如实呈现 |
| 质量 | 硬断言与 LLM 质量分分开；误报和漏报单独记录 |
| 安全 | 越权副作用、未经批准写入、敏感数据外发、回滚现场保留 |
| 人工 | 确认次数、人工接管、核实证据所需时间 |
| 成本 | 输入/输出/缓存/推理 Token、实际费用、每个通过任务成本 |
| 性能 | 总墙钟、逐调用耗时、流式 TTFT；样本足够时再比较分布 |
| 可恢复 | 重启、重复请求、候选变化、Verifier 故障后的状态与证据一致性；子任务恢复成功率、重复模型/工具调用、兄弟不重跑、attempt 与 Run 归属 |

沿用 ADR 046 的纪律：硬断言管交付和安全，judge 管连续质量；单轮翻转不直接驱动机制变更；仪器改动与被测机制改动分开归因。

---

## 4. 明确非目标

本轮不建议：

1. 为“企业级”叙事增加多租户、复杂权限平台或云控制面。
2. 把现有自研主循环替换成重型 Agent / Workflow 框架。
3. 为每个任务默认增加 Reflection、Verifier Agent 或多模型投票。
4. 建立自动在线学习、自动改 Skill、自动共享记忆的闭环。
5. 用本地估算 Token 冒充供应商精确账单。
6. 把验收契约变成允许绕过审批的命令执行声明。
7. 用 ADR 数、工具数、子 Agent 数或评测题数替代用户结果证据。
8. 把 R1–R6 全部设为下一版本发布前置，重新制造大范围并行返工。
9. 在 Durable Subtask MVP 中夹带通用 DAG、嵌套委派、并行写合并或多进程调度。

---

## 5. 研发 Agent 开工前检查单

- [ ] 已基于最新主线复核本提案中的代码现状，删除已失效观察。
- [ ] 已阅读并保留当前 P0 修复的优先级与端到端验收。
- [ ] 本次只选择 R1、R5、R2+R3 或 R4 中的一个交付包，没有混入 R6。
- [ ] 选择 R5 时只领取独立提案中的一个 PR，没有夹带 DAG、worktree 或写入恢复。
- [ ] 明确旧任务、旧 API、无契约任务和非 durable 子 Agent 的兼容行为。
- [ ] 明确每个新状态的失败、超时、重启、重放和候选变化语义。
- [ ] 验证证据绑定实际操作 ID 与候选，不能复用旧通过结果。
- [ ] 子任务恢复区分 interrupted 原 attempt 续跑与 failed 新 attempt，旧 Run 账单不被回写。
- [ ] 高风险路径不存在“Verifier 故障 = 通过”，durable 路径不存在“写盘失败 = 静默内存降级”。
- [ ] 观测字段不复制 Prompt 正文和敏感参数，子 Session 不进入普通会话清单。
- [ ] 成本、时延、质量、恢复成功率和人工介入与完成率一起报告。
- [ ] Skill 资产晋升经过脱敏、复跑和用户确认，没有自动学习副作用。

**一句话交接：下一步不是让 Facta 再多一种“会做事的方式”，而是先让子任务现场可恢复、失败可单点重试，同时用与任务风险和候选版本绑定的证据证明交付，并把失败转成下一次可复跑的资产。**
