# Facta 内部评审 · 第一轮（2026-11-30）

> 评审角色：`data/skills/internal-review.md`（内部评审专家，只读、多职能、证据优先）。
> 评审范围：Facta 自身——任务闭环、状态真值、恢复、权限、产品可用性、工程质量与演进治理。
> 证据强度：本轮以静态代码/文档阅读为主，另验证了新技能可被 `load_skills` 加载、
> `tests/test_skills.py` 7 passed；未运行全量测试或浏览器复现，涉及运行时行为的条目已注明。
> 上轮基线：`docs/robustness-patrol.md`（2026-11-01）与 `docs/spec-task-center-simple-mode.md`
> §9 验收记录（2026-11-29）。

## 1. 结论

**亚健康。** 最致命的一条：检查结果只按「有没有 failed」二分，verifs 存在但全部
`not_run` / `skipped` 时会显示「检查已通过」，用户可能在没有真实验证的情况下放行交付。
其次是沙箱归属冲突只在清理阶段暴露，任务能跑完却卡成「需要你」，且界面没有恢复动作。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 黄 | 简单模式第一批已把列表减到状态/目标/上下文/单一主操作；但等待确认的主行动与徽标仍重复，内部评审能力没有用户可达入口 | `frontend/src/tasks/TaskCard.jsx:259-284`；`frontend/src/tasks/App.jsx:236-241` |
| UED / 交互 | 黄 | 390px 无横向滚动、44px 目标、focus-visible、reduced-motion 均有实现；但「检查已通过」误报会直接误导判断 | `src/facta/server/static/style.css:634-753, 916-920`；见 IR-01 |
| 研发 | 黄 | 全量 1229 passed / 7 skipped、ruff/mypy/构建通过；仍有并发串行化与超时上限缺口 | `docs/spec-task-center-simple-mode.md:117`；见 IR-03/IR-04 |
| 架构 | 黄 | 分层、单一真值源、SkillSpec 装配校验都较克制；沙箱归属的校验点偏后 | `src/facta/skills.py:118-151`；`src/facta/server/app.py:1438-1451` |
| 可靠性 / 安全 | 黄 | 审批持久化、写授权、归属冲突「零删除保留现场」都已落地；但冲突本身没有前置预防，也没有恢复入口 | `src/facta/server/app.py:1608-1616`、`1729-1744` |
| 评测 / 可观测性 | 黄 | 有 eval 框架与 11 条浏览器用例；内部评审专家自身没有 eval，检查真值也没有回归断言 | `evals/skills/` 仅有 review；`tests/test_browser.py:383-416` |

## 3. 问题清单

### IR-20261130-01｜研发（前端）｜P1｜「检查已通过」会把未运行/跳过说成通过

- **证据**：`frontend/src/tasks/TaskCard.jsx:231-237`。只有 `failedChecks` 走风险 chip，
  其余一律 `otherStates.push(verifs.length ? "检查已通过" : "无检查记录")`；
  `verifs.length` 只说明有记录，不说明结果。
- **影响**：verifs 全是 `not_run` / `skipped`（例如验证器根本没跑）时，详情显示
  「其他状态：检查已通过」，与「无检查记录不得写成已通过」的产品原则冲突，
  用户可能据此合入或结束任务。
- **建议**：按 `result` 统计 passed / failed / not_run / skipped；仅当
  `passed > 0 && failed == 0 && not_run == 0 && skipped == 0` 才写「检查已通过」，
  否则如实写「N 项未运行 / N 项跳过」。补一条浏览器或组件断言：构造全 not_run 任务，
  断言页面不出现「检查已通过」。

### IR-20261130-02｜可靠性 / 架构｜P1｜沙箱归属冲突只在下游爆发，任务卡成「需要你」且无恢复动作

- **证据**：`src/facta/server/app.py:1438-1451`（`_sandbox_owned` 在删除/清理前置才比对
  `_worktree_repo_root(wt)` 与记录 `repo_root`）；`:1608-1616`（冲突只写
  `blocked_reason` 并保留现场，不提供重绑/放弃动作）。Spec §9
  （`docs/spec-task-center-simple-mode.md:111-115`）已记录真实任务
  `f05cb3db…` 因此 blocked，但作为「现场发现」未立项。
- **影响**：任务已经执行完、产物也在，却停在人工裁决；普通用户无法在界面内修复，
  只能改数据或手工处理 worktree。属于「错仓」类风险，可能让产物长期不落地。
- **建议**：把归属校验前移到 worktree 创建/项目绑定成功时（记录 repo_root、实际
  归属仓库、分支三者一次校验）；对已冲突任务提供「重新绑定到当前项目」或
  「放弃沙箱（零删除预览）」动作。加集成测试：伪造不同仓库的 worktree 元数据，
  断言创建期拒绝或收口期给出可执行恢复。

### IR-20261130-03｜可靠性｜P2｜`/api/runs/sync` 的 timeout 无上限，默认无限等待

- **证据**：`src/facta/server/app.py:2265`
  （`timeout: float | None = Query(default=None, gt=0)`）与 `:2301`
  （`run._settle_done.wait(timeout=timeout)`）。`docs/robustness-patrol.md` H4
  已记录，本轮仍成立。
- **影响**：外部脚本漏传 timeout 时，请求线程无限占用 FastAPI 线程池；并发几次后
  其他 GET 一起排队，表现为服务假死。
- **建议**：服务端设默认值与硬上限（例如默认 900s、上限 1800s），超出 422；
  补「缺省 timeout」与「超上限」两条测试。

### IR-20261130-04｜研发 / 并发｜P2｜并发 resume 不丢任务，但会丢补充说明

- **证据**：`src/facta/server/app.py:2757-2774`。状态检查与置 `TASK_QUEUED`
  之间无锁/CAS，`task.next_text = text` 后写覆盖先写；`:1939-1951` 的
  `sched_lock` 已保证调度器不会对同一任务双起 worker。
- **影响**：H5 的「双 worker」已被调度锁兜住，风险降级；但双击「继续处理」或
  客户端重试时，前一条补充说明会被静默覆盖，两个请求都会重置
  `continuations/cost_base`。
- **建议**：resume 走任务级锁或原子状态迁移（仅 `waiting-steer/blocked → queued`
  成功一次）；或把待续跑说明放进 pending 队列合并。补并发 resume 测试，断言
  只入队一次、两条说明不丢或明确提示后者覆盖。

### IR-20261130-05｜UED｜P2｜待确认任务重复两次「待你处理」，主行动不叫「去确认」

- **证据**：`frontend/src/tasks/TaskCard.jsx:273-284`：状态徽章已显示「待你处理」，
  头部又因 `waitingApproval` 再插一个 `pending-badge`；`:259-264`
  把 `waiting-approval` 的主操作文案定为「继续处理」。
  产品指导 §5 建议首层表达「需要你确认」、主行动「去确认」。
- **影响**：同一事实表达两次；用户看到「继续处理」不确定是否已进入确认流程，
  增加了误点与犹豫。
- **建议**：头部只保留一个状态表达；`waiting-approval` 的列表主按钮改为
  「去确认」，详情打开后让审批卡成为第一块内容并聚焦。

### IR-20261130-06｜产品 / 可发现性｜P2｜内部评审专家没有入口，实际不会「持续」

- **证据**：`frontend/src/tasks/App.jsx:236-241` 空态只提供 `preset=review`；
  `frontend/src/review/api.js:26`、`brief/api.js:26` 的 mode 均硬编码；
  `CreateTaskRequest.skill`（`src/facta/server/app.py:380`）可以传
  `internal-review`，但 README 的入口清单（`README.md:139`）没有它，界面也没有
  预设入口。
- **影响**：技能可以被 API 调用，但用户和后续 Agent 都不会自然想起它；
  「持续审视」退化为一次性手工调用。
- **建议**：在 README 或 `docs/reviews/README.md` 写清
  `POST /api/tasks {"goal": "...", "skill": "internal-review"}` 的用法；任务页空态
  增加一个「内部评审」预设入口（可复用 compose 的 `preset` 机制，不新建页面）。

### IR-20261130-07｜评测｜P2｜评审专家自身没有 eval，无法判断它是否稳定挑刺

- **证据**：`evals/skills/` 只有 `review/`（fixtures + cases.jsonl + results）；
  新增 `data/skills/internal-review.md` 后没有对应用例。
- **影响**：角色 prompt 是否稳定输出证据、是否漏掉 P0、是否编造行号，全靠人工
  抽查；下一轮无法比较「有没有变好」。
- **建议**：加 3 条最小用例：干净仓库（应报「无 P0」且不硬凑）、含已知 P1 的
  仓库（必须报出指定问题）、证据不足的仓库（应进「待验证假设」而不是编造）。
  断言可用「必须包含/禁止包含」关键词，沿用 review 的 runner。

### IR-20261130-08｜架构 / 文档｜P3｜架构文档仍把技能写成「以后」

- **证据**：`docs/architecture.md:103` 仍写「以后：skills/（技能包格式，S6 触发信号
  在案）」，而 `README.md:149` 与 `src/facta/skills.py` 已经把技能数据化落地；
  文档版本停留在 v0.134（2026-11-22，`docs/architecture.md:4`）。
- **影响**：新人和评审以架构文档为准，会误判技能能力尚未实现，也会低估
  `data/skills/*.md` 作为扩展点的成熟度。
- **建议**：更新技能行与版本号，标注「已落地（ADR 116）」；不改结构，只改事实。

## 4. 上轮对比

| 上轮条目 | 当前状态 | 说明 |
| --- | --- | --- |
| H4 `/api/runs/sync` timeout 无上限 | 仍未修复 | 见 IR-03，参数仍为 `default=None, gt=0` |
| H5 resume 缺幂等/准入门、可双起 worker | 部分修复 | `sched_lock` 已防双起；请求侧仍无 CAS/合并，降级为 IR-04（丢说明，不丢任务） |
| H1–H3、H6–H8 | 本轮未逐条复核 | 不假装已修或未修；下轮按需抽查 |
| Spec §9 沙箱归属冲突现场 | 仍存在 | 本报告升格为系统性 P1（IR-02），并补了恢复动作建议 |

## 5. 待验证假设

1. **归属冲突可复现**：用两个不同 `repo_root` 交替创建/收口任务，是否稳定触发
   `_worktree_repo_root(wt) != repo_root`。验证方法：临时仓库 + 两次任务，
   读 `blocked_reason`。
2. **全 skipped/not_run 的 verifs 是否真实出现**：需要查历史任务数据中
   `verifications` 的结果分布；本轮未读 `data/` 本地运行数据。
3. **并发 resume 窗口**：浏览器双击「继续处理」是否能在状态检查与置 queued
   之间插入第二次请求；需线程时序或注入延迟验证。

## 6. 下一轮最该做的三件事

1. **修 IR-01 并加断言**：检查真值误报直接伤判断，改动小、收益最大。
2. **立项 IR-02**：归属校验前移 + 冲突恢复动作；这是已经真实阻断任务的错仓风险。
3. **让内部评审可运行**：补 3 条 eval + 入口/文档（IR-06/IR-07），否则「持续审视」
   仍是口头承诺。