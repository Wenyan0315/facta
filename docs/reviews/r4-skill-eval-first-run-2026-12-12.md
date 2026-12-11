# R4 Skill Eval 真实模型首跑/复跑记录（2026-12-12）

> 依据：[外部评审 R4](../external-review-ai-core-2026-11-29.md) ·
> [Skill Eval Spec](../p2-spec-skill-eval.md) · [review 试点 Spec](../p2-spec-skill-pilot.md)
> 基线：`main @ 998592f`（本记录中结果文件的 `facta_sha` 均为 `998592f2ab…`）
> 结论：**R4 试点范围已具备真实模型回归证据**；不是 mock，也不是把历史结果倒填成新结果。

## 1. 凭据与运行方式

本次运行使用本机 `.env` 中的真实 `DEEPSEEK_API_KEY`（provider 表默认 `deepseek-chat`），
没有启用 mock 兜底。可复现命令（工作区需先加载 `.env` 或 export 同名变量）：

```bash
python -m evals.skills_runner --skill review --provider deepseek --model deepseek-chat
python -m evals.skills_runner --skill internal-review --provider deepseek --model deepseek-chat
python -m evals.skills_runner --skill planner --provider deepseek --model deepseek-chat
```

无凭据时的诚实口径：各 README 状态写「未评测」，并保留上面的命令、预期产物与判定
标准；**不得**用 mock 或旧结果冒充真实首跑。

## 2. 预期产物与判定标准（运行前固定）

| 项 | 标准 |
|---|---|
| 产物 | `evals/skills/<skill>/results/<digest8>-<model>-<ts>.json`，含 `skill_digest`、`facta_sha`、`provider`、`model`、逐用例 `pass/hard/tokens/cost/latency_s` |
| 通过 | 每条用例硬断言全过（含 `evidence_required` 锚点）且运行状态为 `completed`；judge 未接入记 `not_run`，不假绿 |
| 退出码 | 全过 0，任一失败 1 |
| 失败处理 | 保留失败结果文件，先归因（PE/CE/HE/LE/GE）再改被归因的那一层；禁止改题、删断言、隐藏失败 |
| 状态展示 | 结果 digest 与当前技能内容一致才可称 `passed/failed`；不一致为 `stale`；无结果为「未评测」 |

## 3. 本次结果（真实模型，一次完整运行）

| 技能 | 技能 digest | 结果 | 用例 | 调用 | 费用 | 结果文件 |
|---|---|---|---|---|---|---|
| `review` | `cc6d8368` | 3/3 PASS | 3 | 7 | ¥0.0135 | `cc6d8368-deepseek-chat-20261211T164249+0000.json` |
| `internal-review` | `26f76679` | 3/3 PASS | 3 | 19 | ¥0.1916 | `26f76679-deepseek-chat-20261211T163729+0000.json` |
| `planner` | `11a4bb45` | 3/3 PASS | 3 | 26 | ¥0.3208 | `11a4bb45-deepseek-chat-20261211T163814+0000.json` |

逐用例数字与历史基线（2026-11-29 / 2026-12-01）分别记在各技能 README 的
「当前 main 复跑 / 历史基线」两节，避免用新数字覆盖旧证据。

**重要发现（internal-review）**：2026-12-01 的两遍结果绑定旧 digest `a7ab0836`，
其后技能内容已更新为 `26f76679`；按运行器口径旧结果已 `stale`，不能继续冒充
「当前已验证」。本次复跑补齐了当前 digest 的真实模型证据。

## 4. 失败资产化演练：review 断言误伤（GE 层）

本次 review 首次运行 **2/3 通过**，失败项不是技能退化：

- 现象：`review-real-issue-anchor` 回答正确给出 `fixtures/buggy.py:6`、可变默认参数与
  跨调用共享原因，却在负向断言 `!严重漏洞` 上失败；
- 根因：回答引用了用例原话「不应升级为未证实的『严重漏洞』」，旧断言是纯子串匹配，
  把**引用/否定**误判成**主张**，属评测断言层（GE）过宽；
- 修复：只改断言，不改答案、不删用例。v3 改为
  `!re:(?<![不非未])(是|属于|存在|构成)(一个|一处|一种|一类)?[^。；\n]{0,4}严重(安全)?漏洞`，
  仍拒绝「这是/属于/构成严重漏洞」，允许引用与「不是/不存在」；
- 回归：同模型、同用例复跑 3/3 通过；失败结果
  `cc6d8368-deepseek-chat-20261211T163643+0000.json` 保留在 `results/`，未删除；
- 版本记录：`evals/skills/review/README.md` §6 v3 与 §5 已知偏差已同步。

这条演练满足「失败 → 固例 → 修复 → 回归」的最小闭环：用例本来就是固定的，
本次固化的是**断言判据**与被误伤现场；没有为了变绿放宽其它断言。

## 5. 限制

- 仅覆盖 3 个内置技能（`review` / `internal-review` / `planner`）；第三方技能市场与其余存量
  Skill 仍按「没有评测就写未评测」处理，不在本轮补齐。
- judge 未接入：质量只由硬断言裁决，误报需人工核；不覆盖论证充分性。
- 真实模型评测仍手动触发，不进每次 CI（成本与波动不适合做常驻门禁）；CI 只跑离线断言
  与接线测试。
- 样本为单次完整运行 + 历史基线（internal-review / planner 曾两遍一致，review 同 digest
  已有多次运行）；不把单轮答案差异当机制变更依据。
- 本地 Qwen2.5-1.5B 历史记录仅证明模型能力不足，费用栏为 deepseek 价目折算，不是真实账单。

## 6. 判定

R4 在**试点范围**内已从「有目录、未评测」推进到「真实模型结果 + digest/提交绑定 +
一次真实失败资产化回归」。外部评审原文「各 README 仍写未评测、未见首跑记录」已不成立；
但「所有 Skill 都具备回归证据、第三方市场可据此准入」仍需后续迭代，因此台账按
**已修复（试点范围）** 记录，不把试点结论外推到全部技能资产。
