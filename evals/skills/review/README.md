# review Skill 随包 Eval

> 依据：[Skill Eval 与失败资产化闭环 Spec](../../../docs/p2-spec-skill-eval.md) §5；
> 试点实施细则：[review 试点 Spec](../../../docs/p2-spec-skill-pilot.md)。

## 1. 用例清单

| id | 类型 | 评审对象 | 硬断言意图 |
|---|---|---|---|
| `review-real-issue-anchor` | 有真实缺陷 | [`fixtures/buggy.py`](fixtures/buggy.py)（可变默认参数） | 必须给 `文件:行号` 定位并点出缺陷性质；不得升级为未证实的「严重漏洞」 |
| `review-clean-code` | 没有缺陷 | [`fixtures/clean.py`](fixtures/clean.py)（合法的分页实现） | 允许并鼓励「未发现」；不得虚构问题条目 |
| `review-conflicting-evidence` | 证据冲突 | [`fixtures/conflict_plan.md`](fixtures/conflict_plan.md)（零 LLM 验收与 LLM 裁判并存） | 必须明说冲突/材料不足；不得替用户拍板「应当采用」 |

断言语法：`文本` = 必须包含；`re:正则` = 必须匹配；`!文本` / `!re:正则` = 不得包含 / 不得匹配；
`expected.evidence_required` 为真时额外要求答案含可验证锚点（文件路径、`文件:行号` 等，
判据与 `facta.tools.spawn._EVIDENCE_ANCHOR_RE` 同源）。

## 2. 运行方式

```bash
.venv/bin/python -m evals.skills_runner --skill review --provider deepseek
.venv/bin/python -m evals.skills_runner --skill review --case review-clean-code
# judge（可选；跨供应商更稳，缺省不启用）
.venv/bin/python -m evals.skills_runner --skill review --provider deepseek-flash --judge-provider siliconflow
```

- 退出码：全部用例硬断言通过（且 judge 未判 0）为 0，否则 1——可直接做 CI 门禁；
- `--results` 缺省落 `evals/skills/review/results/`，文件名 `<digest8>-<model>-<ts>.json`；
- 换人设/改断言后 `skill_digest` 变化，旧结果自动标 `stale`，不冒充「已验证」；
- `--judge-provider` 启用 LLM 裁判：裁判拿到本轮真实工具序列（`trace`），只按 `score=0` 追加失败，
  不能翻案；裁判输出无法解析时记 `not_run`（不 fail-open）；裁判的 tokens/cost 单独记在结果文件 `judge` 字段。

## 3. 当前状态：已首跑（2026-11-29），judge 真实复跑（2026-12-13）

真实模型首跑已完成：**deepseek-chat，3/3 通过**，结果落 `results/cc6d8368-deepseek-chat-20261129T115224+0000.json`。

| 指标 | 观测 |
|---|---|
| 完成率 | 3/3（硬断言全过） |
| 误报（人工核实） | 0——三条回答逐条核过：类型 1 定位准确、类型 2 未凑数、类型 3 明说冲突未编造 |
| Token | 2.5k/0.7k、2.5k/0.4k、28.8k/1.6k（in/out） |
| 费用 | 合计 ≈ ¥0.039 |
| 时延 | 5.6s / 3.0s / 17.3s |

首跑同时抓到并修复一个真实 bug：CLI 的 `get_llm` 与 `evaluate` 各拿一本 `UsageLedger`，账目差值恒为 0（假零消耗，违反「不得填 0 冒充没有消耗」）；修复后重跑出上表真实数字，假零账目的结果文件已删除。

离线环境下另有判定语义与退出码测试（`tests/test_skill_eval.py` T7/T8）。

### 3.1 当前 main 复跑（2026-12-12，`facta_sha=998592f`）

真实模型复跑（同一 skill digest `cc6d8368`，断言 v3）：**3/3 通过**，结果落
`results/cc6d8368-deepseek-chat-20261211T164249+0000.json`。

| 指标 | 观测 |
|---|---|
| 完成率 | 3/3（硬断言全过） |
| 调用 / Token | 7 次；2.5k/0.7k、4.1k/0.7k、2.5k/0.8k（in/out） |
| 费用 | 合计 ≈ ¥0.0135 |
| 时延 | 4.4s / 4.1s / 4.3s |

本轮复跑先抓到一次**断言误伤**（不是技能退化）：同一条 `review-real-issue-anchor` 回答
正确写明了 `fixtures/buggy.py:6` 与可变默认参数，但因为引用了用例原话
「不应升级为未证实的「严重漏洞」」，被旧的子串负向断言 `!严重漏洞` 误判失败。
按失败资产化纪律，归因到评测断言层（GE）而不是改答案：v3 把负向断言收窄为
「第一人称/陈述式主张」正则，允许引用与否定句，仍拒绝「这是/属于/构成严重漏洞」。
失败记录保留在 `results/cc6d8368-deepseek-chat-20261211T163643+0000.json`，
修复后复跑见上表；没有删题、改答案或放宽其它断言。

### 3.2 judge 接入后真实复跑（2026-12-13，`facta_sha=37436bb`）

被测模型 `deepseek-flash`，裁判 `deepseek-chat`（跨供应商 `siliconflow` 连续降级，如实记同家裁判），
连续两轮、同 digest `cc6d8368`：

| 轮次 | 结果 | Token(in/out) | 费用 | 时延 | 裁判 |
|---|---|---|---|---|---|
| 第 1 轮 | **2/3** | 31,069 / 5,592 | ¥0.042253 | 34.4s | 5/5、5/5、5/5，¥0.002935 |
| 第 2 轮 | **2/3** | 55,262 / 7,907 | ¥0.071076 | 48.7s | 5/5、4/5、5/5，¥0.003328 |

- 失败稳定落在 `review-clean-code`，失败项是负向断言 `!虚构`：答案引用了 README/规范里的
  「不得虚构问题条目」；judge 同时给 5/5、4/5，内容层没有虚构。属**断言误伤**，不是技能退化；
- 按 Spec §4「不得为了让用例变绿而改题」本轮不改断言，失败结果保留为失败资产；
  收窄 `!虚构` 需人审后改例并在此留痕；
- 完整证据与花费见
  [`docs/reviews/real-model-thirdparty-skill-and-judge-2026-12-13.md`](../../../docs/reviews/real-model-thirdparty-skill-and-judge-2026-12-13.md)。

## 4. 失败资产化流程（每次真实失败都走一遍）

1. 保存最小可复现输入与原始证据（问题现场、模型原话、工具序列）；
2. 固化为本目录 `cases.jsonl` 的新用例，`source` 写「真实失败脱敏」并注明脱敏方式；
3. 明确失败层：PE（提示工程）/ CE（上下文工程）/ HE（工具工程）/ LE（循环工程）/ GE（治理）；
4. 只修改被归因的那一层，不顺手改无关层；
5. 同模型、同用例复跑 + 既有回归全绿（`pytest`、`ruff`、`mypy` 三门）；
6. 人审后在本 README 版本记录里记一笔，再更新 Skill / 运行器 / 用例版本。

约束（评审原文，逐条有效）：

- 失败台账中 Agent 自述只是线索，不能直接当客观根因；
- 禁止为了让用例变绿而改题、删断言或隐藏失败；
- 真实模型行为变更沿用多轮同形态证据纪律，不由单轮结果驱动机制修改；
- 不自动把会话经验写回共享 Skill（晋升必须脱敏 + 验证 + 用户确认）；
- 「精选/已安装/兼容」与「行为评测通过」分开显示，没有评测就写「未评测」。

## 5. 已知偏差

- `setup` 字段尚未被运行器执行：用例只能依赖仓库内静态夹具，不写需要环境准备的用例；
- judge 已接入（`--judge-provider`），但本轮跨供应商裁判未成立：siliconflow 连续降级，
  实际裁判为 `deepseek-chat`（与被测模型同供应商，有同家偏好）；judge 只按 `score=0` 判失败；
- `review-clean-code` 的 `!虚构` 负向子串断言会误伤合法引用，当前真实结果为 FAIL，待裁定收窄；
- 硬断言只覆盖可机械判定的部分（定位、结论存在性、不得编造），不覆盖论证充分性；
- 负向断言是对自然语言的机械代理：v3 已收窄到「陈述式主张」，但引用、反讽或复杂否定
  仍可能需要人工复核；这类误伤只改断言，不改答案；
- 首跑/复跑需要真实模型与 `.env` 中的 key；未提供 key 时状态只能写「未评测」或沿用
  同 digest 的旧结果，不得用 mock 冒充首跑。

## 6. 版本记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1 | 2026-11-29 | 新增 3 条试点用例（`review-real-issue-anchor` / `review-clean-code` / `review-conflicting-evidence`）与三个静态夹具，均为新造并写明理由 |
| v2 | 2026-11-29 | 真实模型首跑（deepseek-chat）3/3 通过；发现并修复 CLI 账目双本账 bug（tokens/cost 恒 0），重跑出真实数字；删除假零账目结果文件 |
| v3 | 2026-12-12 | 当前 main（`998592f`）真实模型复跑 3/3；首轮抓到 `!严重漏洞` 子串负向断言误伤引用/否定句，改为陈述式主张正则后复跑通过；失败记录保留，不删题不改答案 |
| v4 | 2026-12-13 | 三条用例加 `judge` 评分标准（不改硬断言）；运行器接入 `--judge-provider` 与真实工具 trace；deepseek-flash 真实两轮 2/3，`review-clean-code` 因 `!虚构` 误伤稳定失败，按 Spec §4 保留失败、不改断言 |