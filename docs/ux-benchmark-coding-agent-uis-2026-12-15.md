# Coding Agent 工具界面解剖对照 × Facta 目标形态草案

> 日期：2026-12-15 · 性质：UED 解剖调研 + 线框草案（评审用，不是实施 Spec）
> 对照对象：OpenAI Codex（App/云/IDE）· Claude Code（desktop/web）· Devin
> 关联：[Web 信息架构整理 PRD](prd-web-ia-cleanup.md) · [UED 指导](web-ia-ued-guidance-2026-12-14.md) · ADR 121（默认场景=代码交付）
> 来源以官方文档为主（P0），社区来源降级标注。信息截至 2026-12-15，产品迭代快，超 6 个月需复核。

## 1. 三家解剖（界面事实）

| 维度 | Codex | Claude Code | Devin |
| --- | --- | --- | --- |
| 首屏 | 项目→多线程任务并行，worktree 隔离；侧栏项目/threads/inbox/automations [1][4] | Code 标签页：会话列表，多仓库并行、按状态/项目筛选，PR 合并自动归档会话 [6][8] | 新会话页 Ask/Agent 两模式选仓库发起；Desktop 是 Agent Command Center 看板 [11][15] |
| 任务详情 | 对话流＋Git 审查面板（diff、行内评论、stage/revert、commit）＋多标签终端 [1]；云任务出分支/PR，专门代码审查体验 [4][5] | Chat/diff/浏览器/终端/文件编辑器拖拽分栏并排；diff 审查→建 PR→跟踪 CI 同一会话完成 [6][7] | Progress 标签把 shell/编辑/浏览器汇成统一进度流水，可点步骤回看；IDE diff 实时审查，产出 draft PR [9][10] |
| 纠偏 | 追加消息/follow-up；`@codex review` 带指令 [3][5] | 随时打字纠正（不打断当前动作）＋停止按钮；Side chat（⌘;）带上下文分支提问不回写主线 [6][8] | 随时发消息；stop 后接管 IDE 直接改，resume 告知改动；/btw 只读旁问 [10] |
| 概念收纳 | 项目/Skills/Automations/MCP 显性；仓库记忆=AGENTS.md [1][17] | 技能/连接器/插件收输入框旁 + 按钮；设置集中 Settings>Code [6][18] | @Macros/@Skills/@Secrets/@Files 经 @ 引用，集中 Customize 页 [10][11] |
| 审批/安全 | 三档 Chat/Agent/Full Access；云任务沙箱＋联网 allowlist [2][3] | 权限五档 Manual/Accept edits/Plan/Auto/Bypass；联网按环境 access level [6][7] | 云 Agent 全自主（沙箱 VM+Secret）；CLI 危险操作弹确认 [10][13] |

## 2. 三家共性规律（骨架层）

1. **首屏 = 工作项列表 + 并行执行感**：侧栏列表、多任务并发、分支/Worktree 级隔离。
2. **任务详情 = 对话流 + 可观测执行面 + 统一进度流水**；**diff 审查固定为独立面板**，与对话并排而非折叠。
3. **代码审查向「diff → 内联评论 → 收货」收敛**（云产品以 PR 收尾；本地产品以 commit/合入收尾）。
4. **纠偏同构**：不停机追加指令 + 随时停止/接管 + 只读 side chat 防跑题。
5. **权限做成档位**（只读→放行编辑→全自动＋沙箱/分类器兜底），危险操作单独确认。

## 3. Facta 现状差距（同尺度对照）

| 共性规律 | Facta 现状 | 差距 |
| --- | --- | --- |
| 工作项列表+并行感 | /tasks 任务卡列表；后端有队列/batches/worktree 隔离 | 后端齐、UI 无并行感：运行中任务无实时进度预览，批次/子任务藏在详情 |
| 详情=进度流水+diff 独立面板 | 详情有 Run 记录、子任务卡、审批卡、worktree 收口（merge/discard+候选核验） | **diff 不是一等面板**；进度没有「统一流水+点步骤回看」；对话纠偏与变更审查不在同一屏 |
| 审查→收货 | 本地合入 + 人工签收（不走 PR，单机定位） | 流程有，呈现弱：变更摘要不进任务卡，签收路径深 |
| 纠偏 | 受阻补充/恢复入队、取消、「转为任务」 | 缺「跑着的任务追加一句话纠偏」与只读 side chat |
| 权限档位 | registry 标记 + 表单文案预览 | 能力在，控件感弱：无档位切换器 |

**一句话诊断**：Facta 的执行内核（并行、隔离、审批、验收）已经达到三家水准，缺的是把它们**摆上台面的骨架**——目前是「能力面板」而不是「工作台围绕活儿转」。

## 4. Facta 目标形态线框草案

### 4.1 一级导航（收敛后）

```
工作（原代码交付+任务合一）  项目   知识   设置
```
- 「对话」降级：独立页保留为「快速问答」，但主轴对话进工作项详情；
  （可选项：完全并入工作项，一级导航只留三项——见 §5 待评审）
- 知识（资料/记忆/关系视图）保持能力不降，但不再是动线主轴；
  项目记忆在项目详情内增加「项目记忆」页签直达。

### 4.2 工作台首屏（/）

```
┌────────────────────────────────────────────────────┐
│ ＋ 新任务    [全部|待我处理|运行中|已完成]           │
│ ┌────────────────────────────────────────────────┐ │
│ │ ▶ 评审 xx 方案            运行中 · 步骤 2/5    │ │
│ │   仓库名 · 只读评审        进度: 修改 auth.py… │ │
│ ├────────────────────────────────────────────────┤ │
│ │ ✓ 修复登录超时            已完成 · 待签收 [→]  │ │
│ │   仓库名 · 3 个文件变更    验收: 人工确认      │ │
│ └────────────────────────────────────────────────┘ │
└────────────────────────────────────────────────────┘
```
改动点：任务卡带**实时进度行**（SSE 已有）与**变更摘要**（N 文件/待签收直达）。

### 4.3 工作项详情（核心改造）

```
┌ ← 返回工作列表 ────────────────────────────────────┐
│ 评审 xx 方案          运行中 [停止] [追加指令]      │
│ 仓库 · 分支 · 只读           验收: 人工确认          │
│ ┌─ 进度流水 ────────┬─ 面板（标签切换）──────────┐  │
│ │ ✓ 分析仓库结构    │ [变更 diff] [对话] [审批]  │  │
│ │ ▶ 修改 auth.py    │ ┌───────────────────────┐  │  │
│ │ ○ 运行测试        │ │ diff 逐行 + 行内评论   │  │  │
│ │ ○ 汇报结论        │ │ [批准合入] [丢弃]      │  │  │
│ └───────────────────┴─┴───────────────────────┴──┘  │
│ [ 追加一句话纠偏……运行中也可发，下一动作前生效 ]     │
└────────────────────────────────────────────────────┘
```
改动点（对齐共性 2/3/4）：
1. 左栏**统一进度流水**（计划/子任务/Run/工具调用汇成一条，可点步骤回看对应输出）；
2. 右栏**diff 一等面板**（复用 worktree 收口的候选 diff，行内评论→批准合入）；
3. 底部**追加纠偏输入**（对活动 Run 生效；受阻/待继续走恢复接口——spec-unified-delegation 已定义语义）；
4. 审批卡从消息流里提为面板页签（危险操作确认仍弹确认框）。

### 4.4 权限档位控件

委派表单「模板或技能」旁加档位预览（对齐共性 5）：

```
权限: (●只读 ) ( ○可写·逐条确认 ) ( ○全自动 )   ← 默认跟随技能授权，只允许收严
```

## 5. 改动分级与待评审点

| 档 | 内容 |
| --- | --- |
| 大改（骨架对齐） | 工作项详情重构（进度流水＋diff 面板＋追加纠偏）；首屏进度行/变更摘要 |
| 中改 | 权限档位控件；项目记忆页签；「对话」入口降级方案 |
| 小改 | 状态词汇对齐（运行中/待签收/受阻）；变更摘要文案 |

待评审：
1. 「对话」一级入口去留（降级为快速问答 vs 完全并入工作项）；
2. diff 面板的行内评论要做到什么深度（纯标注 vs 进入验收证据）；
3. 一期只做大改的「工作项详情」还是连首屏一起（建议：详情先做，首屏跟批）。

**不做什么**：PR 工作流（单机以本地合入+签收收尾，是差异点不是差距）；云沙箱；
@mention 全家桶（Facta 用表单+技能选择已达目的）。

## 6. 来源

- [1] Codex app — developers.openai.com/codex/app（P0）
- [2] Codex cloud — developers.openai.com/codex/cloud（P0）
- [3] Codex IDE extension — developers.openai.com/codex/ide（P0）
- [4] DevDay 2026 回顾（代码审查体验/Codex 视图）— openai.com/zh-Hans-CN/index/devday-2026-recap（P0）
- [5] GPT-5-Codex 介绍（@codex review）— openai.com/zh-Hans-CN/index/introducing-upgrades-to-codex（P0）
- [6] Claude Code Desktop — code.claude.com/docs/en/desktop（P0）
- [7] Claude Code Web — code.claude.com/docs/en/web-quickstart（P0）
- [8] Claude Code desktop 并行 agent 重设计 — claude.com/resources/articles/claude-code-desktop-redesign（P0）
- [9] Devin 介绍 — docs.devin.ai/get-started/devin-intro（P0）
- [10] Devin Session Tools — docs.devin.ai/work-with-devin/devin-session-tools（P0）
- [11] Devin First Session — docs.devin.ai/get-started/first-run（P0）
- [12] Devin Review — docs.devin.ai/work-with-devin/devin-review（P0）
- [13] Devin CLI Permissions — cli.devinenterprise.com/docs/reference/permissions（P0）
- [14] Devin 2026 Release Notes — docs.devinenterprise.com/release-notes/2026（P0）
- [15] Devin Desktop — realpython.com/ref/ai-coding-tools/devin-desktop（P2）
- [16] Codex 桌面版教程（审查面板）— aonir.com/guides/codex-desktop-app-guide（P2）
- [17] Codex 上下文工程（AGENTS.md）— codex.danielvaughan.com（P2）
- [18] Claude Code Handbook — downloads.flaviocopes.com/books/claude-code-handbook.pdf（P2）
