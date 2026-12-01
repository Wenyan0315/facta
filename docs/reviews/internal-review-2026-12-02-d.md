# Facta 内部评审 · 第七轮复核（2026-12-02，循环第六轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：长标题 1440 用例、M5、M6、M4 登记、M7 拆批。
> 证据：全量 `pytest` 1268 passed / 7 skipped；Chromium 31 passed；ruff / mypy 通过。

## 1. 一句话结论

M5 拆成「可触达的空 summary → 修」与「终态可变 → 登记」两半，M6 两个入口一起修；
M4 按拍板只登记不动代码；M7 独立成批，不与 M5/M6 混。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 长任务名在 1440 下换行，按钮不重叠 | `test_long_goal_at_1440_wraps_without_squeezing_actions` |
| UED / 交互 | 绿 | 标题区不撑破卡片、按钮不互相覆盖 | 同上（`headWidth <= cardWidth`、`overlaps is False`） |
| 研发 | 绿 | 1268 passed；空文本/空 summary 两个入口都有用例 | `test_empty_text_rejected_on_add_and_update`、`test_finish_rejects_empty_summary` |
| 架构 | 绿 | 待办文本不变式放在 store（add / update 共用 `_require_text`），不在工具层各写一份 | `todos.py:_require_text` |
| 可靠性 / 安全 | 绿 | 空内容不再写盘污染列表；空收官声明不再入史 | 同上 |
| 评测 / 可观测性 | 绿 | 台账 M4/M5/M6 均有「已修/登记 + 证据 + 用例名」 | `docs/robustness-patrol.md` |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 长任务名 + 多按钮 1440 | 已补 | 新用例：无横向滚动、标题 ≥2 行、两个操作按钮不重叠 |
| 巡检 M5 空 summary | **已修**（可经 `finish_plan` 生产路径触达） | `plan.py:finish` 抛错；`test_finish_rejects_empty_summary` |
| 巡检 M5 终态后仍可改 | **登记为已知限制** | `finish_plan` 后 `active=None`，`revise/update_step` 走不到归档 state；台账已写理由 |
| 巡检 M6 空文本 | **已修**（add 与 update_text 同一条不变式） | `_require_text`；`test_empty_text_rejected_on_add_and_update`（含落盘未变） |
| M4 重复 create | **登记为已知限制**（拍板） | `PlanState.create` docstring + 台账；原验收「重复 create 被拒」已作废并注明偏离原因 |
| M7 拆批 | 已记录 | 第七批规划 §2 单列，不与 M5/M6 混 |

对账结论：**3 项修复 / 3 项登记，0 复发、0 回归**。

## 4. 新问题

### IR-20261202-08｜可靠性｜P3｜待办工具层仍会把 `ValueError` 暴露成「工具执行失败」

- 证据：`todos.py` 抛 `ValueError` 后由 `registry` 统一成
  `错误：工具执行失败（ValueError: 待办内容不能为空）`；同文件的「#id 不存在」却是人话提示。
- 影响：可用但措辞不统一，模型可能把「工具坏了」当成结论。
- 建议：下轮在 `tools/todo.py` 的 lambda 里前置判空返回人话（约 2 行），不改 store 不变式。

### IR-20261202-09｜评测｜P3｜1440 用例依赖具体文案长度

- 证据：`test_long_goal_at_1440_wraps_without_squeezing_actions` 用 60+ 字目标名保证换行；
  若字号/容器宽度调整，`titleLines >= 2` 可能变成假失败或假通过。
- 影响：可接受；`headWidth <= cardWidth` 与 `overlaps` 才是真正要守的不变量。
- 建议：保持现状，调字号时同步复核该用例。

## 5. 待验证假设

1. 空 summary 被拒后，模型能否按错误提示补一句有效总结（需真实跑一轮计划任务）。
2. 待办文本同时被两个并发请求修改时，落盘是「后写覆盖」——已有锁保护文件读写，未做冲突检测。
3. M7（超时只杀直接子进程）单独成批后，是否需要进程组级测试环境（CI 上可验证性待评估）。

## 6. 下轮三件事

1. M7 单独一批：`_run_command` 超时杀进程组（`start_new_session` + `killpg`），配孙进程用例。
2. IR-20261202-08：待办工具层空文本改人话提示。
3. 巡检 M8：`_spawn_step` 缺 try/finally 兜底（每轮一项）。
