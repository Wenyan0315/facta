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
```

- 退出码：全部用例硬断言通过（且 judge 未判 0）为 0，否则 1——可直接做 CI 门禁；
- `--results` 缺省落 `evals/skills/review/results/`，文件名 `<digest8>-<model>-<ts>.json`；
- 换人设/改断言后 `skill_digest` 变化，旧结果自动标 `stale`，不冒充「已验证」。

## 3. 当前状态：已首跑（2026-11-29）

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
- judge 未接入：答案质量只由硬断言裁决，误报需要人工核（首跑时逐条记录）；
- 硬断言只覆盖可机械判定的部分（定位、结论存在性、不得编造），不覆盖论证充分性；
- 首跑需要真实模型与 `.env` 中的 key，因此本目录交付时状态为「未评测」。

## 6. 版本记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1 | 2026-11-29 | 新增 3 条试点用例（`review-real-issue-anchor` / `review-clean-code` / `review-conflicting-evidence`）与三个静态夹具，均为新造并写明理由 |
| v2 | 2026-11-29 | 真实模型首跑（deepseek-chat）3/3 通过；发现并修复 CLI 账目双本账 bug（tokens/cost 恒 0），重跑出真实数字；删除假零账目结果文件 |