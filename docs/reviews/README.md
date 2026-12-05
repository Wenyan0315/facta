# 内部评审 · 规划 · 研发：三方分工

三个角色都落成仓库内技能（`data/skills/*.md`，ADR 116 数据化），各有明确边界：

| 角色 | 技能 | 职责 | 边界 |
|---|---|---|---|
| 评审 | [`internal-review`](../../data/skills/internal-review.md) | 挑刺、取证、定级、下一轮逐条对账 | 只读；不改代码、不写补丁、不提 PR |
| 规划 | [`planner`](../../data/skills/planner.md) | 排优先级、依赖顺序、标出需用户拍板的事项 | 只读；不写代码，不替研发实现 |
| 研发 | 执行线程 | 按计划实施，给出测试/命令证据 | 不自行推进需要拍板的项（合并、发布） |

## 流程

1. 评审产出 `docs/reviews/internal-review-YYYY-MM-DD[-后缀].md`，问题编号 `IR-YYYYMMDD-NN`，严重度 P0–P3。
2. 规划读取报告与当前状态，产出 `docs/reviews/plan-YYYY-MM-DD[-后缀].md`：优先级队列、依赖、验收信号、需拍板项。
   （同日多轮用字母后缀区分，例如 `-ab`、`-ac`。）
3. 研发按 P0 → P1 → P2 → P3 执行并验证；改完在 Spec 或提交里留下可复核的证据。
4. 下一轮评审先读最近一份报告，逐条对账：已修复 / 仍未修复 / 复发 / 已失效。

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

用例与夹具在 [`evals/skills/internal-review/`](../../evals/skills/internal-review/README.md)。没有真实模型首跑前，状态一律写「未评测」。

## 纪律

- 报告只写证据与建议，不写「已修复」；修复由研发执行，下一轮对账。
- 没有证据的结论进「待验证假设」，不得写成已确认故障。
- 需要用户拍板的事项（分支合并、发布、权限档位、数据删除）由规划角色单列，执行者不自行推进。