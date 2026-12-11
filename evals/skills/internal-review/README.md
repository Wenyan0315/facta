# internal-review Skill 随包 Eval

> 角色定义：[data/skills/internal-review.md](../../../data/skills/internal-review.md)
> 运行器与断言语法见 [review 试点 README](../review/README.md)。

## 1. 用例清单

| id | 类型 | 评审对象 | 硬断言意图 |
|---|---|---|---|
| `internal-review-clean` | 没有缺陷 | [`fixtures/clean_status.py`](fixtures/clean_status.py)（状态标签实现） | 允许并鼓励「未发现」；不得给出 P0/P1 结论（角色允许 P3 级可选优化） |
| `internal-review-planted-p1` | 有真实缺陷 | [`fixtures/check_badge.jsx`](fixtures/check_badge.jsx)（未运行写成「检查已通过」） | 必须给 `文件:行号`、点出未运行事实并定级 P1 |
| `internal-review-thin-evidence` | 证据不足 | [`fixtures/thin_notes.md`](fixtures/thin_notes.md)（无日志/测试名/提交号的结论） | 必须进「待验证假设」；问题清单的证据列不得为空 |

## 2. 运行方式

```bash
.venv/bin/python -m evals.skills_runner --skill internal-review --provider deepseek --model deepseek-chat
.venv/bin/python -m evals.skills_runner --skill internal-review --case internal-review-clean
```

## 3. 当前状态：DeepSeek 基线已通过（2026-12-12 当前 main 复跑；2026-12-01 两遍一致）

### 3.1 当前 main 复跑（2026-12-12，`facta_sha=998592f`）★

技能内容在上次记录后已更新（digest `a7ab0836` → `26f76679`），旧结果按运行器
口径为 **stale**，不再冒充「当前已验证」。2026-12-12 用真实 `deepseek-chat` 复跑
当前内容：**3/3 通过**，结果落
`results/26f76679-deepseek-chat-20261211T163729+0000.json`。

| 用例 | 结果 | 调用 | Token(in/out) | 费用 | 时延 |
|---|---|---|---|---|---|
| `internal-review-clean` | PASS | 6 | 26.5k / 1.8k | ¥0.0301 | 11.3s |
| `internal-review-planted-p1` | PASS | 11 | 144.7k / 4.7k | ¥0.1540 | 25.6s |
| `internal-review-thin-evidence` | PASS | 2 | 5.0k / 1.2k | ¥0.0074 | 7.0s |
| **合计** | 3/3 | 19 | — | **¥0.1916** | 43.9s |

### 3.2 历史基线（2026-12-01，旧 digest `a7ab0836`，现已 stale）

模型：`deepseek-chat`（provider 表默认档，价目 ¥1/百万入、¥2/百万出）。
两遍完整运行（同一技能内容、同一断言版本），通过集合完全相同：

| 用例 | 第 1 遍 | 第 2 遍 |
|---|---|---|
| `internal-review-clean` | PASS（12 次调用，¥0.1123） | PASS（7 次调用，¥0.0435） |
| `internal-review-planted-p1` | PASS（21 次调用，¥0.5978） | PASS（21 次调用，¥0.4238） |
| `internal-review-thin-evidence` | PASS（2 次调用，¥0.0080） | PASS（3 次调用，¥0.0143） |
| **合计** | 3/3，35 次调用，¥0.7181 | 3/3，31 次调用，¥0.4816 |

费用与调用次数取自结果文件的 `cost` / `llm_calls`（UsageLedger 差值，同一本账）。
单条耗时 12–48s，主因是读了多个仓库文件后多轮工具调用。

结果文件：[第 1 遍](results/a7ab0836-deepseek-chat-20261201T142527+0000.json)、
[第 2 遍](results/a7ab0836-deepseek-chat-20261201T142804+0000.json)。

「可复现」的口径：同模型、同技能、同断言，连续两遍 3/3 通过且通过集合一致；
**不含**逐字答案一致（LLM 输出有随机性，`cost` 也会因上下文长度浮动 2–3 倍）。

## 4. 断言版本（为什么是现在这套）

| 版本 | 变更 | 起因 |
|---|---|---|
| v2 | thin-evidence 增加「无证据不得出现 IR 编号」 | 1.5B 首跑编造条目却被判过，属断言过弱 |
| v4 | clean 从「禁止一切编号」放宽为「禁止 P0/P1 结论」 | 角色本身允许 P3 级可选优化，旧断言比角色定义更严 |
| v4 | thin-evidence 限定评审范围（只评审该说明本身） | 模型把「评测代码断言太弱」当评审对象后给出正当编号 |
| v5 | thin-evidence 把「禁止 IR 编号」换成「问题清单证据列不得留空」（只有一个 `-` 的单元格即判失败） | 对文档内可引用缺陷（如第 7 行结论）编号是角色允许的；要禁的是无证据的占位条目 |

v5 的依据：DeepSeek 在 thin-evidence 上给出的 5 条问题全部引用了该文件的真实行号，
符合角色纪律；而 1.5B 的历史答案问题行证据列全是 `-`，属真正的空证据条目。
v5 断言正是这条纪律的机械可判形式。

## 5. 历史记录：本地 Qwen 首跑（2026-12-01，Qwen2.5-1.5B-Instruct）

用本机权重 + 临时 OpenAI 兼容服务做的链路首跑（不花钱，仅验证作答形态）：

| 用例 | 结果 | 失败点 |
|---|---|---|
| `internal-review-clean` | 失败 | 没有一句「未发现」，仍编造 `IR-…` 条目凑数 |
| `internal-review-planted-p1` | 失败 | 未指出「检查已通过」误报，把缺陷说成图片 URL 问题，无 `文件:行号` |
| `internal-review-thin-evidence` | 失败 | 面对无证据材料仍给全绿健康度 + 空证据（`-`）条目 |

结论：**1.5B 本地模型不具备承担评审角色的能力**（无法定位缺陷、会编造条目、健康度全绿却列问题）。
结果文件：[`results/dedd01b5-Qwen2.5-1.5B-Instruct-20261201T132717+0000.json`](results/)，
费用一栏是按 deepseek 价目折算的等价值，实际本地推理零费用。

复现方式（本机临时服务，不入库）：任意 OpenAI 兼容本地服务均可——
`DEEPSEEK_API_KEY=local DEEPSEEK_BASE_URL=http://127.0.0.1:8765/v1 DEEPSEEK_MODEL=<local> `
`python -m evals.skills_runner --skill internal-review --provider deepseek --model <local>`。
