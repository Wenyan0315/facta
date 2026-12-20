# ADR 126：可写技能任务沙箱化——独立工作树执行，合回目标分支

- 状态：**已实现上线，评审待补**（2026-12-20 标注；代码已合入 main）｜日期：2026-12-18
- 上游：[030](030-s6a-worktree-isolation.md)（worktree 沙箱原语）、
  [117](117-m3-multitask-and-authorization.md)（技能授权档：首次批准后本任务免再确认）、
  [121](121-code-delivery-default-scenario.md)（默认交付场景）、
  [120](120-product-flow-in-dev-loop.md)（内部契约变更走 ADR；用户可见变化配 PRD）
- 调整关系：不动 117 的授权档语义（首批准后免确认照旧）；不动 worktree 收口
  四态（merged/empty/conflict/failed）；**取代**外评 03 修复 #246 的「只支持当前
  检出分支」方案——跨分支目标重新合法，落点从「当前检出目录」改为「目标分支
  的独立工作树」。
- 配套 PRD：[prd-write-skill-worktree.md](../prd-write-skill-worktree.md)（文案反转
  「无沙箱可丢弃」→「隔离工作树，可核对、合入或丢弃」）；07 的
  [prd-task-write-permission-copy.md](../prd-task-write-permission-copy.md) 相关表述
  随本 ADR 一并更新。

## 背景

外评 03 实测：仓库检出 `main`，委派可写技能到分支 `review-target`，第一次写入
获批准后文件出现在**检出 main 的工作目录**，任务卡却显示目标是 `review-target`。
#246 按评审的第一路线（「直接执行只支持当前检出分支」）在创建/开工两处拒绝
跨分支目标——保住「不写错位置」，代价是砍掉「选择目标分支」这个产品能力。

评审的第二路线是「若保留分支选择，使用对应分支的独立工作树」。用户拍板走这条：
可写技能与主 Agent 任务共用同一套沙箱模型——工作树从目标分支头切出、产物收口
时合回目标分支。顺带消掉外评 07 的文案矛盾根源：可写技能从此**有**沙箱、**可**
丢弃，委派说明不再需要「不保留可供丢弃的沙箱副本」这类行为差异解释。

## 决定

### 1 可写技能任务 = 沙箱任务（与主 Agent 任务同一模型）

`_ensure_task_worktree` 的技能分支只保留一条豁免：**只读**技能任务不套沙箱
（不写文件，直接读 `repo_root` 当前检出目录，现状不变）。可写技能任务掉进
通用沙箱路径：

- 绑定仓库：工作树从钉死基线切出（基线 = 创建时 `target_branch` 头，合回
  也是 `target_branch`）——「写哪条分支」与「落点在哪」从此同源。
- 无绑定仓库：默认工作区开箱（沿用 ER-1217-02 的基线逻辑，防「全部提交 +
  工作区干净」被当空沙箱）。
- 开箱即清沙箱级处置/候选（`_reset_sandbox_state`，ER-1217-01），收口走
  既有四段判定与 settle 端点——技能任务的产物同样「核对、合入或丢弃」。

### 2 文件根与记忆根分离

技能 agent 的记忆归属在构造时按 `task.repo_root` 解析（`_agent_for_mode`
传绑定仓库），随后 `_sandbox_agent` 把 file/terminal 五件重锚进工作树——
「文件根=工作树、记忆根=绑定仓库」由既有装配顺序天然成立，不改工厂签名。
唯一的新补丁：`registry_in_worktree` 重锚时保留原工具的 `needs_confirmation`
（技能 registry 的 write_file 标 WRITE_AUTH_GUARD，重注册回落默认 False
会关掉首写授权缝——实测复现后补齐）。chat 与第三方只读技能不受影响。

### 3 删除跨分支拒绝闸

`_skill_write_branch_conflict` 及创建 422 / 开工 blocked 两处调用删除——
跨分支目标合法，安全由工作树落点保证。开工兜底场景（创建后检出被切走）不再
需要：写入发生在自己的工作树里，与用户当前检出无关。

### 4 授权与验收语义不变

- 首次批准后本任务免再确认（117 §1）照旧；
- 验收 file 判据根 = 工作树（`_acceptance_workspace` 已按沙箱优先）；
- 候选/预览/合入校验（外评 04/05 机制）对技能任务自动生效。

## 已经试过、不要重复的路

- **只改委派文案不改行为**：#246 之后的现状——跨分支能力被砍，产品损失大于
  文案收益。
- **给技能任务单独做一套收口 UI**：工作树收口端点与任务卡「文件变更」面板
  已按 `task.worktree` 渲染，技能任务开箱后免费获得，不新造。
- **把工作树建在用户仓库内**：会顶着 untracked 噪声挡合入前置（S6a 实踩），
  目录仍住 `data/worktrees`。

## 后果

- `exec_mode`：可写技能任务从 `direct` 变 `sandbox`（视图按 `task.worktree`
  现推，无迁移）。
- 文案反转：composer 委派说明与任务卡权限说明按配套 PRD 更新；07 的
  acceptance 文档对应行改为新断言。
- 回归更新：`tests/test_workspace_binding.py::test_b17_*`（跨分支创建改断言
  202 + 落点=工作树 + 收口合回 target_branch）、`tests/test_authorization.py`
  （写落点改工作树 + 收口断言 + 重锚保留授权缝）、
  `tests/test_browser.py::test_write_skill_composer_copy_*`（新文案）。
- 依赖观察：技能任务等待验收（waiting-steer）时工作树保留；done 且产物非空
  时保留待显式合入——与主 Agent 任务一致，无新增状态。
