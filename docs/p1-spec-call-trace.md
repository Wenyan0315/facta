# Facta P1 Spec：逐调用 Context / Usage / Latency Trace（R1）

> 状态=待评审 · 日期 2026-11-29 · 来源：[外部评审 R1](external-review-ai-core-2026-11-29.md#r1-先建立逐调用-context--usage--latency-trace) · 依赖：无（纯观测，不改变任务语义）· 唯一落点：现有 CallLedger，不新建 tracing 存储

一句话：在既有的逐笔明细账上补齐「这次调用是谁发的、花了多少、时间花在哪、输入由什么构成」，让同一真实任务跑两轮后能从结果 JSON 回答「哪次最贵、输入构成是什么、缓存是否命中、时间在首 Token 前还是之后」。

## 一、现状

- `CallEntry`（[telemetry.py](../src/facta/core/telemetry.py#L180)）已有 `call_id / operation / attempts / usage / outcome / task_id / run_id / provider / flags / cost_class / cost`，够做归属与成本核验，但看不到：实际模型名、调用用途、消息/工具数、输入构成、单次耗时、TTFT、推理 token。
- `UsageLedger` 已有 `llm_seconds / prompt_cache_hit_tokens / prompt_cache_miss_tokens`，但只有汇总，无法定位一次慢调用；`frozen_eval._ledger_fields`（[frozen_eval.py](../evals/frozen_eval.py#L213)）也只导出了调用数、token、成本，缓存读数没有进入结果 JSON。
- 网关（[gateway.py](../src/facta/core/gateway.py#L68)）在成功/失败/重试/缓存四个出口都有记账点；`start` 目前跨重试整体计时，仅用于累计尺。

## 二、行为契约

1. **逐笔必带用途与实际模型。** 每笔 `CallEntry` 记录发起该调用的 `purpose` 与实际发起模型 `model`。用途取自执行上下文（contextvar），不要求每个调用方改 LLM 接口。
2. **时延按「本次尝试」记账。** `timing.elapsed_ms` 是本次下游尝试的墙钟时间，不含前序重试的退避等待；`UsageLedger.llm_seconds` 保持现有「含重试总耗时」口径不变。
3. **TTFT 只在真流式路径记录。** 网关流式路径在第一块到手时记 `ttft_ms`，流耗尽记 `elapsed_ms`，`decode_ms = elapsed_ms - ttft_ms`；非流式路径 `ttft_ms = None`、`decode_ms = None`，不拿总耗时冒充首 Token。
4. **缺省即缺失，不估算成精确值。** 供应商未返回的细分用量（如 `reasoning_tokens`）记为 `None`；`usage=None` 时整段保持 `None`，不填 0。字符构成一律标注为估算（`measurement` 字段），总 Prompt Token 仍以供应商 usage 为准。
5. **不复制敏感内容。** 明细只存计数、字节数与分段字符数，不存 Prompt 正文、工具参数原文、完整 Schema、API Key。
6. **缓存命中仍是零成本留痕笔。** `attempts=0`、`cost=0`、`elapsed_ms=0`；不触达网络，因此 `ttft_ms/decode_ms=None`；不增加下游 attempts，`verify_calls` 恒等式不变。
7. **失败也带现场。** 请求发出前失败与首块前后失败分别落笔：`ttft_ms` 只在首块到手后非空；已发生的时间照实记入 `elapsed_ms`，不因失败抹成 0。
8. **冻结评测可复核。** 结果 JSON 增加 `prefix_hit_rate / llm_seconds / reasoning_tokens / cost_per_passed_task` 等字段；无样本或全缺失时为 `None`，不制造显著性结论。

## 三、字段表（CallEntry 加法扩展）

```json
{
  "call_id": "c0042",
  "task_id": "...",
  "run_id": "...",
  "purpose": "main|summary|delivery_review|router|subagent|other",
  "provider": "deepseek",
  "model": "deepseek-chat",
  "parent_call_id": null,
  "step_ref": null,
  "subtask_id": null,
  "timing": {"elapsed_ms": 1820, "ttft_ms": 430, "decode_ms": 1390},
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

| 字段 | 类型 | 语义 | 缺省 |
|---|---|---|---|
| `purpose` | str | 调用用途，见 §四 | `"other"` |
| `model` | str | 实际发起调用的模型（内层 `_model`；假模型取展示名） | `""` |
| `parent_call_id` / `step_ref` / `subtask_id` | str \| None | 父子调用 / 计划步骤 / 子任务关联 | `None`（本期预留，见 §七） |
| `timing.elapsed_ms` | int \| None | 本次尝试墙钟毫秒 | `None` |
| `timing.ttft_ms` | int \| None | 首块到手毫秒；仅真流式 | `None` |
| `timing.decode_ms` | int \| None | 首块后生成毫秒；仅真流式 | `None` |
| `context.message_count` | int | 请求消息条数 | `0` |
| `context.tool_count` | int | 工具菜单条数（`tools=None` 为 0） | `0` |
| `context.serialized_bytes` | int | 请求消息 JSON 的 UTF-8 字节数（估算） | `0` |
| `context.components_chars` | dict[str, int] | 分段字符数（估算，见 §四） | 五个键全 0 |
| `context.measurement` | str | 固定 `estimated_chars_and_serialized_bytes` | 同上 |
| `usage.reasoning_tokens` | int \| None | 供应商返回才填，否则 `None` | `None` |
| `usage.source` | str | `provider`（有 usage）/ 无 usage 时整段 `None` | — |

## 四、判定与口径

### 4.1 purpose 来源

- contextvar `call_purpose`（仿 `attribution` / `extra_flags`），默认 `"other"`；`CallLedger.record` 在未显式传入时读取当前值。
- 归因点：
  - `run_turn` 新增关键字参数 `purpose: str = "main"`，函数体内设置并在 `finally` 复位；
  - 摘要 `_summarize` 内层标 `"summary"`；
  - 收官回验 `_verify_delivery` 标 `"delivery_review"`；
  - `spawn_subagent` 调用 `run_turn(..., purpose="subagent")`，fan-out 同源；
  - `router`：Jev 走独立 HTTP（`record_jev`），不经网关，本期**不伪造** CallEntry；枚举值预留。
- 线程边界：purpose 由子线程内的 `run_turn` 自行设置，不依赖 contextvar 跨线程传播。

### 4.2 components_chars 分段（估算）

按请求消息列表切分，只数字符数：

- `system_and_skill`：`role == "system"` 消息的 content 长度之和（人设、Skill、投影 stamp 均在此）；
- `tool_results`：`role == "tool"` 消息的 content 长度之和；
- `history`：user/assistant 消息中除最后一条外的 content 长度之和；
- `current_input`：最后一条消息的 content 长度；
- `tool_schema`：`tools` JSON 序列化后的字符数（`tools=None` 为 0）。

`serialized_bytes` 用与缓存键同构的 `[role, content, tool_calls, tool_call_id]` 结构序列化后计 UTF-8 字节。所有构成在同一次调用内只计算一次，重试的逐尝试笔复用同一份请求构成。

### 4.3 usage 透传

`llm.py` 的 `OpenAICompatibleLLM` 在非流式与流式两处采集 usage 时补 `reasoning_tokens`：优先 `usage.completion_tokens_details.reasoning_tokens`，缺失为 `None`（只读透传，不改价目与累计口径）。网关落笔时给有 usage 的字典补 `reasoning_tokens` 缺省与 `source="provider"`。

### 4.4 时延

- 非流式：`attempt_start` → 回复/异常为准。
- 流式：`attempt_start` → 第一块为 `ttft_ms`；流耗尽（或中途异常）为 `elapsed_ms`；`decode_ms = elapsed_ms - ttft_ms`，负值钳 0。
- 缓存命中：`elapsed_ms = 0`，`ttft_ms/decode_ms = None`。
- 毫秒取整（`round`），假模型的 0 毫秒是真实测量值，不是缺失。

## 五、落点

| 文件 | 改动 |
|---|---|
| [telemetry.py](../src/facta/core/telemetry.py) | 新增 `Timing` / `CallContext` 数据类；`CallEntry` 加法扩展；`call_purpose` contextvar 与 set/reset/current 辅助；`CallLedger.record` 增加 `purpose / model / timing / context` 关键字（缺省保持旧调用可用） |
| [llm.py](../src/facta/core/llm.py) | usage 采集补 `reasoning_tokens`（非流式 + 流式） |
| [gateway.py](../src/facta/core/gateway.py) | 成功/失败/缓存命中四个出口落 `purpose / model / timing / context`；流式测 TTFT；逐尝试计时 |
| [loop.py](../src/facta/orchestrator/loop.py) | `run_turn(..., purpose="main")` 设置并复位调用用途 |
| [compressor.py](../src/facta/memory/compressor.py) | `_summarize` 标 `summary` |
| [plan.py](../src/facta/tools/plan.py) | `_verify_delivery` 标 `delivery_review` |
| [spawn.py](../src/facta/tools/spawn.py) | 子 Agent 调 `run_turn(purpose="subagent")` |
| [frozen_eval.py](../evals/frozen_eval.py) | `_ledger_fields` 导出缓存命中率/耗时/推理 token；批次汇总导出 `cost_per_passed_task` |
| [server/app.py](../src/facta/server/app.py) | 无代码改动：`asdict(e)` 自动带出新字段（`/api/tasks/{id}/billing` 的 `entries`） |

## 六、兼容与缺省语义

- `CallEntry` 新字段全部有缺省，旧位置参数构造与 `record(...)` 调用不破坏；`verify_calls` 只读 `attempts`，恒等式不变。
- `usage` 对有值的字典做**副本**规范化，不改调用方传入对象。
- `Timing` / `CallContext` 缺席时按 `None` 序列化（`asdict` 自动），旧消费方读原有键不受影响。
- `run_turn` 新增参数有缺省 `"main"`，所有既有调用点零改动即正确归类。
- 不使用 `data/` 落盘新增文件；trace 仍只在内存账本与既有 billing 接口。

## 七、分歧与推荐（已裁定）

1. **不新增 LLM 接口参数**：用途走 contextvar，避免所有实现与调用点改签名；`purpose` 的默认值定为 `"other"` 而非 `"main"`，防止标题/笔记等内部调用被误归为主循环。
2. **`parent_call_id / step_ref / subtask_id` 本期只建字段不填值**：子任务尚无稳定身份（R5 Durable Subtask 才引入），现在填随机值等于制造不可核验的假关联。序列化为 `null`，字段名先固定。
3. **`elapsed_ms` 与 `llm_seconds` 口径分离**：明细按尝试（可定位慢调用），累计尺保持含重试（历史对比不漂移）。
4. **缓存命中的 TTFT 记 `None`**：伪流没有真实首 Token；记 0 会被读成「网络飞快」。
5. **`reasoning_tokens` 进明细 usage，不进 `UsageLedger` 累计**：累计尺不新增「可能全缺失」的 int 字段，避免把缺失伪装成 0；冻结评测从 CallLedger 汇总并保留缺失计数。
6. **Jev 不造假账**：独立 transport 已有 `record_jev` 计数，硬塞 CallEntry 会让「调用=网关一笔」的恒等式失真。
7. **不做本地 Tokenizer**：字符/字节估算足够定位构成热点；精确 token 仍以供应商 usage 为准。

## 八、测试矩阵

| 编号 | 场景 | 断言 |
|---|---|---|
| T1 | 主调用 | `purpose="main"`、`model` 为内层实际模型、`context` 计数/分段与请求一致 |
| T2 | 摘要 | `purpose="summary"`，且不污染外层主调用的用途 |
| T3 | 收官回验 | `purpose="delivery_review"` |
| T4 | 子 Agent | 经 `run_turn(purpose="subagent")` 的调用归为 `subagent`；fan-out 下同样成立 |
| T5 | 重试 | 失败/成功逐尝试成笔；每笔 `elapsed_ms` 为本次尝试，不累计退避；`flags` 含 `retry` |
| T6 | fallback | 首选失败笔与备选成功笔各一条；`model` 分别是各自实际模型，不把首选写到备选结果上 |
| T7 | 精确缓存命中 | `attempts=0`、`cost=0`、`elapsed_ms=0`、`ttft_ms/decode_ms=None`；`verify_calls` 仍通过 |
| T8 | 流式与缺失 | 首块前失败 `ttft_ms=None`；首块后失败 `ttft_ms` 非空；有 usage 时 `reasoning_tokens` 缺失为 `None`；无 usage 时整段 `None`；明细序列化不含正文/密钥/工具参数原文 |

补充（非编号）：`frozen_eval._ledger_fields` 单测覆盖 `prefix_hit_rate / llm_seconds / reasoning_tokens` 的「有值/全缺失」两态；批次汇总 `cost_per_passed_task` 在 `passed=0` 时为 `None`。

## 九、实施顺序

1. telemetry 字段与 purpose 上下文（含旧构造兼容）。
2. llm usage 透传。
3. gateway 落笔（非流式 → 流式 → 缓存命中）。
4. 四个调用点接 purpose。
5. frozen_eval 导出。
6. 测试 T1-T8 + 三门（`ruff src/evals/tests`、`mypy src/`、`pytest -q`）。

## 十、本 Spec 不做

- 不新建 tracing/span 存储、不上 OpenTelemetry、不改事件流。
- 不做逐消息 tokenizer 计数、不做 Skill 按需加载、不做工具菜单裁剪。
- 不实现 R2 验收契约、R5 子任务持久化、R4 Skill Eval、R6 Replan。
- 不记录 Prompt 正文、工具参数、完整 Schema、API Key。