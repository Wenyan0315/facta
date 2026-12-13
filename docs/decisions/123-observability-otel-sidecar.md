# ADR 123：观测旁路——OpenTelemetry 指标 / 跨层 trace / 本地告警

- 状态：**已裁定**（2026-12-13）｜日期：2026-12-13
- 上游：[052](052-memory-write-fence.md)（审计与记忆写围栏）、
  [115](115-m1-controllable-long-tasks.md)（CallLedger / 任务分账）、
  [118](118-m4-host-and-release.md)（发布面与 `facta demo`）、
  [120](120-product-flow-in-dev-loop.md)（纯内部改动只登记问题单）、
  [119](119-demo-isolation-boundary.md)（demo 子进程隔离）
- 调整关系：不改执行内核与既有真值源。审计 jsonl、`UsageLedger` / `CallLedger`、
  Run 事件流仍是各自的真值；本 ADR 只加一条**只读旁路**。
- 编号说明：120–122 由并行分支占用（120 在另一分支、121/122 在工作区未提交），
  本案按 120 §4「编号顺延」取 123，避免与他人抢号。

## 背景

仓库已有三套可观测材料，但各管一段、无法聚合：

| 现有材料 | 真值范围 | 缺口 |
|---|---|---|
| `core/audit.py` append-only jsonl | 谁在何时调了什么工具、批准/拒绝、沙箱档 | 只有事件流，没有指标；不回答「失败率多少、等了多久」 |
| `UsageLedger` / `CallLedger`（`core/telemetry.py`） | 逐笔调用、token、成本、缓存、失败 | 只有账目，没有聚合与跨层关联；CLI 之外看不到 |
| Run 事件流（`RunEvent` + `on_event`） | Run 状态、流式分片、工具事件 | 无 trace 父子关系；无 Run 时长/状态迁移聚合 |

由此产生四个具体盲区：任务状态迁移只有前端刷新可见；Run/LLM/工具三层耗
时无法串成一条链；工具失败率与 LLM 连续失败只能靠翻日志；审批等待时长没有
读数（L2 确认挂住时只能看「还没动」）。目标是**不换执行内核**，只在现有
`on_event` 缝、`CallLedger` 收口与两个方法边界上做加法。

## 决定

### 1. OTel 是旁路，不是第二份真值

新增 `src/facta/core/obs.py`，对 OpenTelemetry 只做单向镜像：

- **不参与决策**：不取消 Run、不重试、不改任务状态、不写回审计或账本；
- **不存业务正文**：span 属性只放低基数标签（模型名、工具名、结果枚举、用途、
  不透明 id），**不放**消息正文、工具参数、工具结果、文件路径；
- **故障隔离**：后端初始化失败、导出失败、回调抛异常一律降级为 no-op；
  审计与账本缺观测照常工作，观测缺审计/账本则不复存在（单向依赖）。
- 账本仍是成本真值：指标里的 token/延迟来自 `CallEntry` 镜像；口径差异时以
  账本为准（并发下允许近似，与 `telemetry.py` 既有声明一致）。

### 2. 三层 span + 关键指标

| 层 | span | 挂载点 | 关键属性 |
|---|---|---|---|
| Run | `facta.run` | `orchestrator/loop.py::run_turn` 装饰器 | purpose、task/run/session id、outcome |
| LLM 调用 | `facta.llm` | `assemble` 里 `obs.instrument_llm` 包装整条链 | model、purpose、tool_count、tokens、tool_calls |
| 工具执行 | `facta.tool` | `orchestrator/agent.py::Agent.execute` 装饰器 | tool.name、outcome（ok/denied/error/exception） |

指标（全部为旁路读数，不反向影响执行）：

| 指标 | 类型 | 覆盖要求 |
|---|---|---|
| `facta.run.duration_seconds` | histogram | Run 时长（`run.started`→终态，app 层 on_run_event 缝） |
| `facta.run.status` / `facta.run_turn.outcome` | counter | Run 状态迁移 / 每轮终态 |
| `facta.task.transitions` | counter | Task 状态迁移（from/to；app 层 `task_store.on_save` 缝） |
| `facta.llm.latency_seconds` / `facta.llm.ttft_seconds` | histogram | LLM 逐笔延迟（`CallLedger.on_entry`） |
| `facta.llm.tokens` / `facta.llm.cache_hits` / `facta.llm.failures` | counter | token 与缓存/失败 |
| `facta.tool.duration_seconds` / `facta.tool.failures` / `facta.tool.invocations` | histogram / counter | 工具耗时与失败率 |
| `facta.approval.wait_seconds` / `facta.approval.decisions` | histogram / counter | 审批等待时长与批准/拒绝 |

埋点位置刻意避开并行会话正在改的 `run_store.py` / `task.py` / `checkpoint.py`：

- Run 状态与 Task 迁移在 **app 层** `on_run_event` / `on_save` 回调里观察，
  不碰 `RunStore` / `TaskStore` 本体；
- 并行工具线程用 `obs.capture_context()` + `contextvars.Context.run` 转录观测
  上下文（与既有 attribution / budget 转录同款），否则工具 span 会掉成根 span；
- 审批等待只在 `ToolRegistry` 的 `_approved()` 一个口子计时——CLI 的 `input()`、
  Web 审批项轮询、并行 spawn 的确认都从 registry 过，不另起第二套计时。

### 3. 默认关闭、零 collector、导出器可配

```text
FACTA_OTEL=1                  打开旁路（不设 = 全 no-op，不 import OTel、不建目录、不起线程）
FACTA_OTEL_EXPORTER=file      file（默认，落 data/otel/*.jsonl）| none | otlp
FACTA_OTEL_DIR=<dir>          默认 <DATA_ROOT>/otel
FACTA_OTEL_ALERTS=0           关闭本地阈值告警（默认开）
```

- **本地默认落文件**：`traces-YYYYMMDD.jsonl` / `metrics-YYYYMMDD.jsonl`，
  `BatchSpanProcessor` + 15s 周期指标导出；进程退出 `atexit` flush；
- **不需要常驻 collector**；`none` 只保留本地告警；
- `otlp` 走延迟 import：装了 `opentelemetry-exporter-otlp-proto-http` 才生效，
  缺包时 warning 并回退 file；
- OTel 本体未安装时只 warning 一次并保持 no-op——`pytest` 与 `facta demo`
  不因观测开关缺失而起不来；`tests/conftest.py` 的 autouse 夹具还会在测试里
  清空 `FACTA_OTEL*`，防止外部环境把测试带跑。

### 4. 依赖账

默认依赖不变。新增**可选** extra：

```toml
otel = ["opentelemetry-api>=1.25", "opentelemetry-sdk>=1.25"]
```

- 包名与体积：`opentelemetry-api` wheel ≈ 70 KB，`opentelemetry-sdk` ≈ 250 KB，
  连同 `opentelemetry-semantic-conventions` / `typing-extensions` 安装后约
  0.5 MB 量级；不是常驻进程，不拉 protobuf / gRPC。
- 为什么绕不过去：需求是「接 OpenTelemetry」；手写一套同名 JSONL 只能算自定义
  埋点，拿不到 OTel 的 span 语义、上下文传播与生态导出器。
- 明确**不**把 `opentelemetry-exporter-otlp-proto-http` 放进 extra：它带
  protobuf/gRPC 依赖（数 MB），而本地默认 file 已满足「无常驻 collector」；
  需要 OTLP 的用户自行安装，缺包时自动回退。

### 5. 告警是旁路里的旁路

`obs` 在记录点做阈值判定，只写 `logger.warning` 与
`data/otel/alerts-YYYYMMDD.jsonl`，**不触发任何控制动作**（处置仍归既有保险丝
与人工裁决）。规则与默认阈值：

| 规则 | 触发条件 | 阈值 env |
|---|---|---|
| `tool_failure_rate` | 最近 ≥10 笔工具调用的失败率 ≥50% | `FACTA_ALERT_TOOL_FAILURE_RATE` |
| `approval_wait` | 单次审批等待 ≥300s | `FACTA_ALERT_APPROVAL_WAIT_S` |
| `llm_failures` | LLM 连续失败 ≥3 次 | `FACTA_ALERT_LLM_FAILURES` |
| `run_duration` | 单 Run ≥600s | `FACTA_ALERT_RUN_S` |
| `task_unhealthy` | Task 迁移到 `failed` / `blocked` | 无（事件型） |

同一规则 60s 冷却，避免刷屏。

## 后果

- 默认行为逐字节不变：关闭时 `obs.span` / `run_observation` / 装饰器只做一次
  bool 判断；`instrument_llm` 直接返回原对象。
- 打开后可在本地文件里按 trace_id 串起 Run → LLM → Tool；线上接入只需装 OTLP
  导出器或让采集端读 jsonl，不改业务代码。
- 已知边界：
  - 工具成败按错误字符串前缀（`错误：`）与确认拒绝文案**启发式**归类，真值仍
    是工具返回值与审计；分类规则若随文案漂移，指标会偏。
  - 指标是进程内聚合，多进程（server + CLI）各写各的文件，不做跨进程合并。
  - 不采集成本指标（成本真值在账本；避免观测变成第二套计价）。
  - 不做采集端部署、Dashboard、样例告警路由——那是运维面，不是本仓职责。

## 证据

- `tests/test_obs.py`：默认 no-op、三层 span 嵌套、工具失败/拒绝分类、
  LLM token/延迟镜像、审批等待、Run/Task 迁移指标、告警冷却、真实 OTel
  file 导出。
- 既有回归：`tests/test_run_turn.py`、`tests/test_agent.py`、
  `tests/test_call_trace.py`、`tests/test_telemetry.py` 在默认关闭下全绿。
