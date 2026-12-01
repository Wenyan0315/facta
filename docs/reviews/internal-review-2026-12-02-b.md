# Facta 内部评审 · 第五轮复核（2026-12-02，循环第四轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：第五批队列四项（1440px 断言 / M1 已知限制用例 / eval `model` 字段 / 巡检 M2）。
> 证据：全量 `pytest` 1263 passed / 7 skipped；Chromium 29 passed；ruff / mypy 通过。

## 1. 一句话结论

队列四项全部落地，且都是「把小口子封住」的收口型改动——没有新功能、没有回归；
巡检 M2 修完后，路由器不再把未知选项计成成功，故障率重新可说真话。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 1440 宽屏不再横向滚动，留白档位与 1280 一致 | `test_task_card_spacing_holds_at_1440_width` |
| UED / 交互 | 绿 | 宽屏下标题字号、卡片上下留白未被拉伸或挤压 | 同上（pad 8/12、title ≥ 14px） |
| 研发 | 绿 | 1263 passed；新增用例都锁定具体失败形态而非泛断言 | `test_streaming.py`、`test_jev.py`、`test_skill_eval.py` |
| 架构 | 绿 | `configured_model` 与 LLM 装配同源读 `{PREFIX}_MODEL`，不造第二套模型名解析 | `evals/skills_runner.py:configured_model` |
| 可靠性 / 安全 | 绿 | M2 未知选项不再复位熔断、不再计成功；持续异常会按既有三态熔断 | `jev.py:route`；`test_route_unknown_choice_treated_as_no_route` |
| 评测 / 可观测性 | 绿 | 结果文件 `model` 不再依赖文件名反推；M1 退化行为有用例钉住 | `test_configured_model_fills_provider_default` |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 1440px 宽屏留白断言 | 已做 | 新增浏览器用例：无横向滚动 + 8/12 两档 + 字号下限 |
| IR-20261202-03 M1 已知限制用例 | 已做 | `test_merge_without_index_falls_back_to_single_slot_known_limitation`，注释写明「非预期行为、等真实样本再改」 |
| IR-20261202-01 eval `model` 字段 | 已修复 | `configured_model()`；不传 `--model` 时回填 provider 模型名，环境变量覆盖同源 |
| 巡检 M2 未知选项计成功 | 已修复 | 三种命中才记成功；未知选项记降级 + 失败；用例断言 `jev_calls==0`、`jev_degradations==1` |
| 上一轮 P3 全量（IR-20261202-02） | 已登记不修 | 验收顺序取舍已写入上一轮评审；按拍板等真实使用 |

对账结论：**4 项完成 / 1 项有意不修，0 复发、0 回归**。

## 4. 新问题

### IR-20261202-04｜UED｜P3｜1440 断言只覆盖任务列表卡，未覆盖详情页

- 证据：新用例只对 `tasks` 列表的 `task-card` 度量；详情页（`?task=<id>`）是另一套纵向结构
  （状态网格 + 可折叠区 + 技术详情），宽屏下留白未覆盖。
- 影响：详情页在 1440 下若出现通栏拉伸或间距漂移，现有断言发现不了。
- 建议：下轮补一条详情页 1440 用例，复用同一套度量函数；不新增 CSS，除非度量真的越界。

### IR-20261202-05｜可靠性｜P3｜M2 修复后，未知选项会累计熔断失败次数

- 证据：`_on_failure()` 在未知选项分支被调用；连续 N 次未知选项后熔断 open，路由降到原生路径。
- 影响：这是期望行为（路由器持续给出非法选择 = 已失效），但行为变化需要文档可见，
  否则运维看到 `jev_calls` 下降会误判成「路由没启用」。
- 建议：保持实现不变，只在巡检台账与本次评审写明语义；需要观测时看 `jev_degradations` 而非 `jev_calls`。

## 5. 待验证假设

1. 详情页在 1440 下的实际表现（IR-20261202-04）。
2. 真实使用中是否出现未知选项持续返回——若有，应查看 Jev 侧提示词与 criteria 稳定性。
3. 1440 宽度下长任务名与多按钮换行是否仍不挤压（当前用短目标名造数）。

## 6. 下轮三件事

1. 巡检 M3：`SemanticCacheLLM._entries` 无锁（每轮清一项，按拍板继续）。
2. 补详情页 1440 用例（IR-20261202-04）。
3. 巡检 M4：`PlanState.create` 可重复创建（M3 完成后再排）。
