# 内部评审 · 规划 · 研发：三方分工

三个角色都落成仓库内技能（`data/skills/*.md`，ADR 116 数据化），各有明确边界：

| 角色 | 技能 | 职责 | 边界 |
|---|---|---|---|
| 评审 | [`internal-review`](../../data/skills/internal-review.md) | 只审本轮新增产物与对外声明；取证、定级、给否证条件 | 只读；不改代码、不写补丁、不提 PR |
| 规划 | [`planner`](../../data/skills/planner.md) | 排优先级、依赖顺序、标出需用户拍板的事项 | 只读；不写代码，不替研发实现 |
| 研发 | 执行线程 | 按计划实施，给出测试/命令证据 | 不自行推进需要拍板的项（合并、发布） |

## 流程

1. 评审只审本轮新增或修改的产物与对外声明（README / ADR / Release notes / 界面文案 / PR 描述），产出 `docs/reviews/internal-review-YYYY-MM-DD[-后缀].md`，问题编号 `IR-YYYYMMDD-NN`，严重度 P0–P3。每条必须有证据位置与否证条件；只有清单、没有证据的评审不计轮次。
2. 规划读取报告与当前状态，产出 `docs/reviews/plan-YYYY-MM-DD[-后缀].md`：优先级队列、依赖、验收信号、需拍板项。
   （同日多轮用字母后缀区分，例如 `-ab`、`-ac`。）
3. 研发按 P0 → P1 → P2 → P3 执行并验证；改完在 Spec 或提交里留下可复核的证据。
4. 下一轮评审只核对本轮声称「已修复」的条目：已修复 / 仍未修复 / 复发 / 已失效；已关闭条目不重复翻，复发必须给出新的证据位置。

## 发起一轮

```bash
curl -s http://127.0.0.1:8000/api/tasks -H 'content-type: application/json' \
  -d '{"goal":"按技能格式评审当前仓库，输出报告","skill":"internal-review"}'
```

把 `skill` 换成 `planner` 即为规划角色。两者都是只读授权，不会写入仓库。

## 技能评测

```bash
.venv/bin/python -m evals.skills_runner --skill internal-review --provider deepseek
```

用例与夹具在 [`evals/skills/internal-review/`](../../evals/skills/internal-review/README.md)。状态以 `results/` + 各技能 README 为准：没有结果写「未评测」，digest 与当前技能内容不一致写 `stale`，不装绿。

## 轮次索引

「轮次 → 报告 → 状态」的最近入口。更早的 `internal-review-*` / `plan-*` 按文件名日期检索。
跨轮次的高优先级条目统一在 [`ISSUE_LEDGER.md`](../../ISSUE_LEDGER.md) 维护当前状态。

| 轮次 | 类型 | 报告 | 计划 / 处置 | 状态 |
|---|---|---|---|---|
| 2026-12-13 | 真实模型验收 | [`real-model-thirdparty-skill-and-judge-2026-12-13.md`](real-model-thirdparty-skill-and-judge-2026-12-13.md) | 见 [`ISSUE_LEDGER.md`](../../ISSUE_LEDGER.md) §10 | N5/N6 真实模型部分有第三方技能首任务证据；R4 judge 已接入并按真实两轮记录；`!虚构` 断言误伤记 RM-20261213-03 |
| 2026-12-12 | 产品评审 §17 | [`../product-review-and-coding-agent-restructure-2026-12-10.md`](../product-review-and-coding-agent-restructure-2026-12-10.md) §17（原文入库） | 复核归档 [`product-review-2026-12-12-复核归档.md`](product-review-2026-12-12-复核归档.md)；见 [`ISSUE_LEDGER.md`](../../ISSUE_LEDGER.md) §8 | N1–N3 已修复（PR #226／#227）；N4 随 PROD-P0-05 批次 4 落地；N5 真实模型部分已有证据（见 2026-12-13 行），N5 真人计时／N6 需资源或裁定，N7／N8 需设计裁定 |
| 2026-12-12 | AI 内核外评 R4 | [`r4-skill-eval-first-run-2026-12-12.md`](r4-skill-eval-first-run-2026-12-12.md) | 见 [`ISSUE_LEDGER.md`](../../ISSUE_LEDGER.md) §7／§10 | 已修复（试点范围：3 个内置技能有真实模型结果）；judge 已于 2026-12-13 接入（见 §10），跨供应商裁判未成立，仍未进 CI 门禁 |
| 2026-12-12 | AI 内核外评 R3 | [`r3-risk-verifier-benefit-2026-12-12.md`](r3-risk-verifier-benefit-2026-12-12.md) | 见 [`ISSUE_LEDGER.md`](../../ISSUE_LEDGER.md) §6 | 部分（接线缺口：V2 无契约仍按旧语义，关闭需真实契约任务或产品拍板） |
| 2026-12-10 | 产品评审 | [`../product-review-and-coding-agent-restructure-2026-12-10.md`](../product-review-and-coding-agent-restructure-2026-12-10.md)（12 条实测 + P0 6 项） | 见 [`ISSUE_LEDGER.md`](../../ISSUE_LEDGER.md) §5；报告 §2.2 已加「当前状态」列 | PROD-01～12 已修复；PROD-P0-01～04、06 已修复；P0-05 已由 [ADR 121](../decisions/121-code-delivery-default-scenario.md) 拍板，批次 1–4 已落地、状态 **部分**（剩余十分钟首条任务人工验收，见台账 §5.2） |
| 2026-12-05-ac | 内部巡检 | [`internal-review-2026-12-05-ac.md`](internal-review-2026-12-05-ac.md) | [`plan-2026-12-05-ac.md`](plan-2026-12-05-ac.md) | 以报告末节逐条对账为准 |
| 2026-12-05-ab | 内部巡检 | [`internal-review-2026-12-05-ab.md`](internal-review-2026-12-05-ab.md) | [`plan-2026-12-05-ab.md`](plan-2026-12-05-ab.md) | 以报告末节逐条对账为准 |
| 2026-12-05 | 外部评审 | [`external-review-2026-12-05.md`](external-review-2026-12-05.md) / [`-issues.md`](external-review-2026-12-05-issues.md)（19 条） | PR #142/#143/#144/#146/#149；见台账 §1 | 16 已修复、2 部分（ER-01/18）、1 待发布（ER-11） |
| 2026-12-05 | 上手验收 | [`onboarding-acceptance-2026-12-05.md`](onboarding-acceptance-2026-12-05.md) | [`patrol-closeout-2026-12-05.md`](patrol-closeout-2026-12-05.md) | 已完成（数字与入口口径已随 ER-19 更新） |
| 2026-11-29 | M5 复审 | [`../m5-follow-up-review-2026-11-29.md`](../m5-follow-up-review-2026-11-29.md) | [`../../m5-acceptance-report.md`](../../m5-acceptance-report.md) | 3 P0 + 1 P1 自动化覆盖；真机试用未执行 |
| 2026-11-29 | AI 内核外评 | [`../external-review-ai-core-2026-11-29.md`](../external-review-ai-core-2026-11-29.md) | 见 `external-review-2026-12-05.md` §5.2 | 5 项落地/部分落地；R6 未到期 |
| 2026-11-28 | M5 外评 | [`../m5-external-review.md`](../m5-external-review.md) | 见 `external-review-2026-12-05.md` §5.1 | P0 部分修（残余 ER-01）；上下文预算 1 项未修 |

全量巡检状态（87 项）见 [`docs/robustness-patrol.md`](../robustness-patrol.md) 与收口页 [`patrol-closeout-2026-12-05.md`](patrol-closeout-2026-12-05.md)。

## 纪律

- 报告只写证据与建议，不写「已修复」；修复由研发执行，下一轮只核对声称已修项。
- 每条问题必须有 `文件:行号` / 测试名 / 命令输出 / 文档原文之一，并写明否证条件；没有证据的结论进「待验证假设」，不得写成已确认故障。
- 固定审查面包含「对外声称的结论有没有对应的数或测试」；找不到就按问题登记。
- 流程与 PRD 分界见 [ADR 120](../decisions/120-product-flow-in-dev-loop.md)。
- 需要用户拍板的事项（分支合并、发布、权限档位、数据删除）由规划角色单列，执行者不自行推进。
