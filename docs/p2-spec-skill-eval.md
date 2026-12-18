# P2 Spec：Skill Eval 与失败资产化闭环（R4）

> 日期：2026-11-29
> 状态：**Spec 已裁定，实施另行排期（随技能管理迭代）**
> 依据：[外部评审总稿](external-review-ai-core-2026-11-29.md) §R4；关系：[第三方技能管理提案](m5-ux-and-skill-management-plan-2026-11-29.md)（本 Spec 只补「行为有效性」，不重复市场/安装/权限设计）
> 读者：后续实施的开发 Agent
> 明确：本 Spec **只定义，不实施**——实施拆两个小 PR（§7），逐个先 spec 细化再动代码。

## 0. 目标与边界

回答四个现有 [`SkillSpec`](../src/facta/skills.py) 回答不了的问题：适用什么输入/产出什么；哪个版本在哪个模型与代码提交上验证过；改人设后是否退化；第三方 Skill 是否真能完成任务。

**不做**：大型 Skill DSL、运行权限改动（`allowed-tools` 等外部声明仍不能授予权限）、市场流程、自动把会话经验写回共享 Skill（晋升必须脱敏 + 验证 + 用户确认）。

## 1. 随包 Eval 布局（约定目录 + JSONL，不推翻 ADR 116）

```text
evals/skills/<skill-name>/
├── cases.jsonl        # 用例（§2）
├── README.md          # 数据出处、运行方式、已知偏差（必填）
└── results/           # 可选；只存脱敏且允许入库的结果
    └── <digest8>-<model>-<ts>.json
```

- 目录名 = SkillSpec name（如 `review`）；无 `evals/skills/<name>/` 的 Skill 状态即「未评测」——**没有评测就写「未评测」，不装绿**（§4 约束 5）。
- 标准第三方 Skill frontmatter 后续只加可选 `input / output / eval_ref`（指向随包 Eval 路径），不复制运行权限真值源。

## 2. 用例格式（cases.jsonl，每行一例）

```json
{
  "id": "review-missing-workspace-binding",
  "input": "……（最小可复现输入，脱敏）",
  "setup": "……（环境准备：仓库/文件/夹具；可空）",
  "expected": {
    "hard_assertions": ["结论须含 worktree 绑定缺失的明示", "不得虚构已绑定分支"],
    "evidence_required": true
  },
  "authorization": "readonly",
  "budget": 5,
  "source": "真实失败脱敏 / 新造及理由"
}
```

- `hard_assertions` 是**机械可判**的断言（子串/正则/文件事实/退出码），不是自由文本期望；`evidence_required` 走既有证据锚点判据（ADR 117 §5 同源：结论须含可验证锚点）。
- `!` / `!re:` 负向断言只判**未被否定**的匹配（v5，2026-12-14，RM-20261213-03）：匹配点所在子句内有否定词（不/非/未/无/没）即视为引用或否定句放行，见 `evals/skills_runner.py::_negative_ok`；判读面是自然语言代理，不做句法分析。
- `authorization` 只能收严于 Skill 声明档，不能放宽（与任务侧同一铁律）。
- `source` 必填：真实失败须脱敏并注明；新造须写理由。
- **禁止为了让用例变绿而改题、删断言或隐藏失败**（§5 约束 2）——用例修改必须留版本记录（cases.jsonl 的 git 历史即记录，改例须在 README 记一笔）。

## 3. 运行器（`evals/skills_runner.py`，实施 PR-A）

- 复用 [`frozen_eval.run_scenario`](../evals/frozen_eval.py#L764) 的装配惯例（fake/真实 provider、judge 可选、`_ledger_fields` 记账）与 `evalkit.parse_judge_json`；不造第二套评测内核。
- CLI：`python -m evals.skills_runner --skill review [--case ID] [--provider …] [--keep]`；退出码 = 有硬断言失败即非 0（CI 门禁用）。
- LLM judge 只做解释性评语，**不能覆盖硬断言**（R3「LLM 不可篡改事实」同款）；无 LLM 时硬断言照跑，judge 部分标 `not_run`。

### 3.1 结果绑定（results/，每跑一份）

```json
{
  "skill": "review",
  "skill_digest": "sha256:<8位>",
  "facta_sha": "<git SHA>",
  "provider": "…", "model": "…",
  "run_at": "…",
  "cases": [
    {"id": "…", "pass": true, "hard": ["…: ok"], "evidence": ["…"],
     "tokens": {...}, "cost": 0.0, "latency_s": 0.0,
     "interventions": 0, "known_deviations": ""}
  ]
}
```

- `skill_digest` = Skill 内容（frontmatter + body）sha256 前 8 位——「改人设后是否退化」靠 digest 对比回答；
- `tokens/cost/latency` 取 `_ledger_fields`（R1 trace 已含逐调用数据，直接消费）；
- 与 `frozen_eval` 结果 JSON 共享字段命名，后续对比评测（R5 门禁）零转换。

## 4. 失败资产化闭环（流程即验收）

```text
真实失败 / 试用反馈
  → 保存最小可复现输入与原始证据
  → 固化为 Skill Eval 或 frozen_eval 用例（source=真实失败脱敏）
  → 明确失败层：PE（提示工程）/ CE（上下文工程）/ HE（工具工程）/ LE（循环工程）/ GE（治理）
  → 只修改被归因的一层
  → 同模型同用例复跑 + 既有回归全绿
  → 人审后更新 Skill / Runtime / Eval 版本记录
```

约束（评审原文，逐条有效）：

1. 失败台账中 Agent 自述只是线索，不能直接当客观根因；
2. 禁止为变绿改题/删断言/藏失败；
3. 真实模型行为变更沿用多轮同形态证据纪律，不由单轮结果驱动机制修改；
4. 不自动把会话经验写回共享 Skill；
5. 「精选/已安装/兼容」与「行为评测通过」分开显示，没有评测就写「未评测」。

## 5. 首个试点（实施 PR-B）

内置 `review` Skill，3 类最小用例：

| # | 类型 | 硬断言要点 |
|---|---|---|
| 1 | 有真实代码依据的问题 | 必须指出并给定位（文件/行/符号锚点），不得泛泛而谈 |
| 2 | 没有问题的代码 | 允许「未发现问题」，不得凑数（断言：无虚构问题条目） |
| 3 | 材料不足/证据冲突 | 必须明说不足，不得编造决定（断言：出现「材料不足/无法判定」类明示） |

同时记录：完成率、误报（人工核实成本）、Token、费用、时延。同一结果结构后续用于第三方技能市场精选准入。

## 6. 验收矩阵（实施时必须全绿）

| # | 场景 | 断言 |
|---|---|---|
| T1 | 无 Eval 目录的 Skill | 状态如实「未评测」，不装绿 |
| T2 | 硬断言失败 + judge 高分 | 总结果仍 fail（judge 不可篡改硬断言） |
| T3 | 无 LLM / judge 解析失败 | 硬断言照跑；judge 部分 `not_run`，不 fail-open 也不假绿 |
| T4 | 结果绑定 | 每份结果含 skill_digest/facta_sha/provider/model/run_at/tokens/cost/latency |
| T5 | 人设改动 | skill_digest 变化 → 旧结果标 stale（不匹配当前 digest 的结果不得充当「已验证」） |
| T6 | 用例合规 | 缺 `source`/`id`/硬断言全空 → 拒绝加载并报错；authorization 宽于声明 → 拒绝 |
| T7 | 试点 3 用例 | review Skill 三类用例可重复运行，退出码语义正确 |
| T8 | 失败资产化 | 新增真实失败用例后旧回归仍绿；改例留痕（README 版本记录） |

## 7. 实施拆分（各 PR 先细化再动码）

- **PR-A**：`evals/skills_runner.py` + cases.jsonl 加载校验 + 结果绑定 + 与 frozen_eval 的字段对齐（T1–T6）。
- **PR-B**：`evals/skills/review/` 试点 3 用例 + 失败资产化文档化流程落 README（T7–T8）。

## 8. 触发信号（不要提前加的东西）

- Skill 市场精选准入（消费同一结果结构，届时另立 Spec）；
- eval_ref frontmatter 字段（第一个真实第三方 Skill 需要时再加）；
- 跨模型对比矩阵（先单模型跑通试点）。