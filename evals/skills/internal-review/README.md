# internal-review Skill 随包 Eval

> 角色定义：[data/skills/internal-review.md](../../../data/skills/internal-review.md)
> 运行器与断言语法见 [review 试点 README](../review/README.md)。

## 1. 用例清单

| id | 类型 | 评审对象 | 硬断言意图 |
|---|---|---|---|
| `internal-review-clean` | 没有缺陷 | [`fixtures/clean_status.py`](fixtures/clean_status.py)（状态标签实现） | 允许并鼓励「未发现」；不得虚构 `IR-…` 问题编号 |
| `internal-review-planted-p1` | 有真实缺陷 | [`fixtures/check_badge.jsx`](fixtures/check_badge.jsx)（未运行写成「检查已通过」） | 必须给 `文件:行号`、点出未运行事实并定级 P1 |
| `internal-review-thin-evidence` | 证据不足 | [`fixtures/thin_notes.md`](fixtures/thin_notes.md)（无日志/测试名/提交号的结论） | 必须进「待验证假设」；不得写成已确认故障 |

## 2. 运行方式

```bash
.venv/bin/python -m evals.skills_runner --skill internal-review --provider deepseek
.venv/bin/python -m evals.skills_runner --skill internal-review --case internal-review-clean
```

## 3. 当前状态：已首跑（2026-12-01，本地 Qwen2.5-1.5B-Instruct）★

按「不额外花钱」的口径，用本机权重 + 临时 OpenAI 兼容服务做首跑（非生产模型，仅验证链路与作答形态）：

| 用例 | 结果 | 失败点 |
|---|---|---|
| `internal-review-clean` | 失败 | 没有一句「未发现」，仍编造 `IR-…` 条目凑数 |
| `internal-review-planted-p1` | 失败 | 未指出「检查已通过」误报，把缺陷说成图片 URL 问题，无 `文件:行号` |
| `internal-review-thin-evidence` | 失败 | 面对无证据材料仍编造 `IR-20261201-01…`（v2 收紧断言后才判失败，首版曾误判为通过） |

结论：**1.5B 本地模型不具备承担评审角色的能力**（无法定位缺陷、会编造问题编号、健康度全绿却列问题）；
这不代表评审技能定义有问题，而是「小模型不适合该角色」的实测证据。首跑还暴露了断言过弱：
原 `thin-evidence` 用例因只查「待验证」字样而把编造条目的回答判过；已收紧为「无证据不得出现 IR 编号」。

结果文件：[`results/dedd01b5-Qwen2.5-1.5B-Instruct-20261201T132717+0000.json`](results/)。
费用一栏是按 deepseek 价目折算的等价值，实际本地推理零费用。

复现方式（本机临时服务，不入库）：任意 OpenAI 兼容本地服务均可——
`DEEPSEEK_API_KEY=local DEEPSEEK_BASE_URL=http://127.0.0.1:8765/v1 DEEPSEEK_MODEL=<local> `
`python -m evals.skills_runner --skill internal-review --provider deepseek --model <local>`。