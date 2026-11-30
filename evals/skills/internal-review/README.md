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

## 3. 当前状态：未评测

只完成用例与夹具落盘；尚未用真实模型首跑，因此这里写「未评测」，不冒充已验证。
首跑后按 [review README §4](../review/README.md) 的失败资产化流程记录结果与偏差。