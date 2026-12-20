# 验收：任务交付面板（P0-06）

- 日期：2026-12-12 ｜ 环境：macOS（本地）+ GitHub Actions（ubuntu-22.04 / macos-latest，py3.11–3.12）
- 关联 PRD：[prd-task-delivery-panels](prd-task-delivery-panels.md)
- 关联 ADR：[121-code-delivery-default-scenario](decisions/121-code-delivery-default-scenario.md)
- 分批：本清单随两个 PR 更新——变更面板（PR1）、检查与验收面板（PR2）。

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 变更空态：已绑项目、沙箱无遗留 | 打开已绑项目但没有保留工作树的任务详情 | 「任务结束后沙箱已清理：没有留下改动，也没有可核对或合入的内容。」且全页不出现「无改动」 | 通过 | `tests/test_browser.py::test_task_change_panel_never_fakes_no_changes` |
| 2 | 变更空态：只读 | 打开只读技能任务详情 | 「只读任务不会修改仓库文件。」+「去发起一次可写任务」→ `/` | 通过 | 同上 |
| 3 | 变更空态：已收口 | 打开 `merge_status=merged` 且沙箱已清理的任务 | 「改动已合入 `<sha>`。」+「沙箱已清理，没有遗留待合内容。」 | 通过 | 同上 |
| 4 | 变更空态：默认工作区（ADR 127） | 打开 `repo_root` 为空、没有工作树的任务 | 「本任务在 Facta 默认工作区执行（未绑定项目）：没有可核对的隔离工作树…」；全页不再出现「暂时无法判断变更状态」 | 通过 | `tests/test_browser.py::test_task_change_panel_never_fakes_no_changes`、`test_task_detail_delivery_panels_show_honest_empty_facts` |
| 4b | 变更空态：未开工 | 打开 `status=running` 且尚无工作树的任务 | 「任务还没开工，还没有可核对的改动。」 | 通过 | `test_task_change_panel_never_fakes_no_changes` |
| 4c | 默认工作区任务首写确认（ADR 127） | 不带 `repo_root` 发起会写文件的任务 | 首次写入停一次确认；批准后同任务第二次写不再停；权限行由「可写 · 首次批准后免确认」变「可写 · 已授权」，说明不再承诺合入/丢弃 | 通过 | `tests/test_authorization.py::test_default_workspace_task_first_write_stops_once`、`tests/test_browser.py::test_default_workspace_permission_copy_matches_first_write_confirmation` |
| 5 | 未加载与合入门槛 | 打开有 worktree 的任务 | 「还没有加载文件变更。」+「查看文件变更」；「合并入库」在预览加载前禁用 | 通过 | `tests/test_browser.py::test_task_change_panel_loads_segments_and_warns` |
| 6 | 四段与逐文件 diff | 点「查看文件变更」 | 四段标签齐全；两处 `diff --git` 各成可展开文件块 | 通过 | 同上 |
| 7 | 基线推断警示 | 预览返回 `baseline_inferred=true` | 四段上方出现「基线为推断值」 | 通过 | 同上 |
| 8 | 合入／丢弃同上下文 | 预览加载后 | 「合并入库」「丢弃改动」与 diff 同处变更面板 | 通过 | 同上 |
| 9 | 预览失败可重试 | 首次 GET worktree 返回 503，点「重试」后成功 | 「变更预览读取失败：服务暂时不可用。」+「重试」→ 重试后渲染 diff | 通过 | `tests/test_browser.py::test_task_change_panel_retries_failed_preview_and_stale_candidate` |
| 10 | 候选失效必须重新核验 | 合入返回 409「候选内容或目标已变化」 | 「产物已变化，请重新核验」；「合并入库」换成禁用态；点「重新核验」重拉预览 | 通过 | 同上 |
| 11 | 窄屏不挤压 | 390px 打开已加载 diff 的变更面板 | 页面无横向溢出；「合并入库」「丢弃按钮」可见 | 通过 | `test_task_change_panel_loads_segments_and_warns` |
| 12 | 检查面板五种结果 | 分别打开无记录、全通过、部分失败、未运行、跳过任务 | 汇总与逐条结果如实呈现；后四种不出现「检查已通过」 | 通过 | `tests/test_browser.py::test_check_truth_never_writes_unrun_as_passed`（6 组 fixture） |
| 13 | 检查逐条读数 | 打开有检查记录的任务 | 每条给命令／名称、结果、候选短 SHA、时间；不伪造日志 | 通过 | 同上（断言「检查0」「候选 cccccccccc」与 `YYYY-MM-DD HH:MM` 时间格式，不钉时区日期） |
| 14 | 失败检查仍醒目 | 打开含 failed 与 passed 的任务 | 汇总为「1 失败 · 1 通过」，徽标保持 failed 色，不写「检查已通过」 | 通过 | `tests/test_browser.py::test_failed_check_stays_visible_in_checks_panel` |
| 14b | 只读巡检不算检查（评测 P2-1） | 任务里依次跑 `git status` / `git log` / `ls` / `grep` | 检查账本只留 grep 一条；`git status`/`git log`/`ls` 不进「N 通过」 | 通过 | `tests/test_approval_flow.py::test_r9b_inspection_commands_are_not_counted_as_checks`、`test_r9c_check_command_classifier` |
| 14c | 已验收不与检查失败矛盾 | 打开 done+verified：①当前候选有失败检查 ②失败在旧候选 | ①徽标「已验收（有检查失败）」+「检查：1 失败」 ②徽标「已验收」+「本版本未记录检查」+「旧版本检查（1 条，不代表本次交付）」 | 通过 | `tests/test_browser.py::test_verified_with_failed_check_never_claims_clean_acceptance` |
| 15 | 检查空与验收空分开 | 打开无检查、无契约任务 | 检查面板「未记录检查。…」；验收面板「未设置验收」两条独立显示 | 通过 | `test_task_detail_normal_states_live_in_delivery_panels`、`test_task_detail_delivery_panels_show_honest_empty_facts` |
| 16 | 验收空与待验收 | 打开无契约任务与待验收任务 | 无契约显示「未设置验收」；待验收不展开 Run 也能「确认通过」 | 通过 | `test_task_detail_delivery_panels_show_honest_empty_facts`、`test_delegate_task_confirm_approve_done`、`test_acceptance_rows_follow_server_order` |
| 17 | 入口→交付整链 | 从 `/` 入口选仓库、填目标、建任务；等检查记录出现后确认验收，再展开 diff 并合入 | 检查面板出现「检查已通过」与真命令；`done` 后 diff 含真实产物；合入后 `change-settled` 写「已合入 <sha>」，目标分支出现该文件、接口 `merge_status=merged` | 通过 | `tests/test_browser.py::test_coding_entry_to_merge_chain`（真沙箱任务，不用 seed／route 假数据） |

> 2026-12-13 口径更新：第 14 行与第 28 行的已收口原文已由
> [prd-task-merge-settled-copy](prd-task-merge-settled-copy.md) 取代为
> 「改动已合入 `<sha>`。／沙箱已清理，没有遗留待合内容。」（丢弃与沙箱无产出各有一句）。
> 本表保留当时（2026-12-12）的验收记录，当前口径以新 PRD 与新验收清单为准。

## 2. 首条任务冒烟

- [ ] 环境：干净树 / 全新数据根 / 命令：`bash scripts/start.sh --mock`
- [ ] 受试者：未读过 README 与 docs 的 ____（本批未招募）
- [ ] 起点：仓库地址 +「把第一条任务跑起来」｜终点：任务面板出现 `done` 任务且结果可打开
- [ ] 计时：____ → ____，总计 ____（上限 10:00）
- [ ] 终点是任务面板出现 `done` 任务且结果可打开，不是「服务已启动」
- [ ] 全程未接受口头指路、未打开 README / docs
- 首个卡点：____ → 问题单：____
- **未验收原因**：本批只改详情主列的呈现与收口上下文，未安排新的首次用户样本；
  按 ADR 120 口径如实记「未验收」，不写成「已通过」。已自动化的部分见 §1 与 §3。

## 3. 回归

- [x] 浏览器测试：`python -m pytest -q tests/test_browser.py -k "change_panel or delivery or check_truth or failed_check or detail"` → `16 passed, 74 deselected in 6.15s`；
      整链用例另跑 `python -m pytest -q tests/test_browser.py -k "coding_entry_to_merge_chain"` → `1 passed in 4.16s`
- [ ] 静态检查：`ruff check src/ evals/ tests/`；`mypy` → 见 PR
- [ ] 前端构建：`cd frontend && npm run build` → 产物与入库一致（CI `git diff --exit-code src/facta/server/static/fw/`）
- [ ] CI：见本 PR 的 Actions 终态（文档契约、全量测试、浏览器冒烟、构建一致性）

## 4. 结论

- 通过 / 不通过：变更面板四态、四段 diff、候选失效、检查五种结果、验收空态与窄屏的
  自动化验收全部通过。十分钟首条任务人工项未验收（原因见 §2）。
- 未验收项及原因：十分钟首条任务人工验收缺新的首次用户样本；与前几批一致，待后续统一安排。
