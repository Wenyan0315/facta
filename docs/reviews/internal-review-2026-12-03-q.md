# Facta 内部评审 · 第二十轮复核（2026-12-03，循环第十九轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：H2 空流语义、L18 ghost 用户、L23 provider 入口。
> 证据：`tests/test_streaming.py` / `test_github_bot.py` / `test_cli.py` 32 passed；全量 1305 passed / 7 skipped；
> H2 修复前两种形态均被重试；ruff / mypy 全绿。

## 1. 一句话结论

H2 两种空流形态（首块前 return / PEP 479 转成的 RuntimeError）都先复现为「被判可重试、重试到上限」，
修复后用 `_is_empty_stream` 统一转显式 RuntimeError 并剥离重试路径，H1 的 `GeneratorExit` 分支不受影响；
L18 补齐 ghost 用户字段兜底；L23 入口白名单化，未知 provider 给清单并以 2 退出。
**高危清单（H1–H10）至此全部收口/结案。**

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 空流不再重试三遍；bot 遇 ghost 评论不崩；CLI 用错参数有人话提示 | 5 条新用例 |
| UED / 交互 | 绿 | 报错文案明确（「空流（首块前即结束）」/「可选：…」） | 同上 |
| 研发 | 绿 | 两种空流形态都先复现，再按 cause 链归一而非字符串匹配 | `_is_empty_stream` |
| 架构 | 绿 | 空流判定单点；FallbackLLM 复用同一判定 | `gateway.py` |
| 可靠性 / 安全 | 绿 | 空流不计重试、计入失败；ghost 用户不再 TypeError | H2/L18 用例 |
| 评测 / 可观测性 | 绿 | 降级链错误信息不再出现空字符串候选原因 | `test_fallback_names_empty_stream_candidates` |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 H2 空流 StopIteration | **先复现 → 已修** | 修复前重试到上限；修后 `streams == 1`、`llm_retries == 0`、显式「空流」 |
| 巡检 L18 ghost 用户直取键 | **已修** | `.get` 链 + `ghost` 兜底；三种响应形态用例 |
| 巡检 L23 provider 无白名单 | **已修** | 白名单 + 可选清单 + 退出码 2；子进程用例 |
| 既有 streaming/bot/cli 断言 | **未削弱** | 全量 1305 passed，新增 5 条 |

对账结论：**3 项修复（H2/L18/L23） / 0 回归；高危及中危清单全部收口，进入 L 类顺手修阶段。**

## 4. 新问题

无新增可落代码事实的问题。

## 5. 待验证假设

1. L1（缓存返回浅拷贝）：`replace(cached)` 的 `tool_calls` 与缓存共享引用，需确认调用方是否有原地修改路径。
2. L3（`audit.read()` 坏行）：截断行是否只在进程崩溃后出现；按行容错是否会掩盖审计完整性问题。
3. L19（缺凭据）：`gh` CLI 自身可能已有更清晰报错，需确认前置校验的收益。

## 6. 下轮三件事

1. 巡检 L1：先复现「改返回对象的 tool_calls 污染缓存」，再决定深拷贝层级并补用例。
2. 巡检 L3：坏行跳过 + warning，锁住「不因一行截断丢失其余审计记录」。
3. 巡检 L19：入口前置校验 token，缺失给明确提示（与 L23 同款风格）。
