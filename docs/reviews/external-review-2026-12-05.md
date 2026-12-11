# Facta 外部评审报告（2026-12-05）

## 0. 评审范围与基线

- 本机路径：`/Users/wenyan/Documents/trae_projects/my_project1`；分支 `main`，HEAD `40a615e`，与 `origin/main` 同步；`v2.0.0` 之后 68 个提交；无 open PR。
- 评审时间：2026-12-05 16:56 起约 3.5 小时（CST）。运行环境：macOS 15.6（arm64），项目 `.venv` 为 Python 3.14.7；CI 为 Ubuntu 22.04 + Python 3.12。
- **已提交 main**：本次 19 条问题里 17 条归属于此（demo 代码、测试与文档确认全部已在 `main`，工作区无源码改动）。
- **未提交工作区**：`M data/graph.json`（200 增 / 174 删，mtime 11-29，来自真实模型启动同步，评审期间哈希未变）；未跟踪 `EXTERNAL_REVIEW_PROMPT.md`、`data/approvals.json`、`data/notes/robustness_patrol.md`、`data/notes/test_suite_review.md`。ER-04 针对这些文件本身，ER-18 涉及 `graph.json` 的改动。
- GitHub 状态：最新 main run `47498137615` 成功；其前一次 #140 合并 run `47492946992` 成功；再往前的 #139 合并 run `47473556837` **失败**（`test_browser` 超时，随后由 #140 修绿）。release 只有 `v2.0.0`（2026-11-28），资产仅 `facta-2.0.0.vsix`。

**方法与限制（如实说明）**

- 批示词要求的 A–E 五个视角都有结论，但深度不均：启动路径、demo 隔离、写围栏与沙箱、审批绑定、Web 边界、测试隔离是读码加实测；记忆三桶、RAG、github bot、任务闭环内部做的是定点核查，没有全量通读。前端表现未在浏览器里逐页验证。
- 原计划并行的八个专项取证子代理**全部失败**（四个触发账户速率限制、四个触发 5 小时使用上限），没有贡献任何结论；本报告的每条证据都来自主评审直接读码或执行命令。
- 评审产生的副作用：
  1. 按项目既有行为跑全量 pytest，向真实 `data/checkpoints/` 写入 45 个账本文件、向 `data/recall_xray.jsonl` 追加 4,665 字节（这本身就是 ER-02；按规则未删除）。
  2. 功能验证时创建过一个未绑定项目的 mock 任务，产品按默认行为在 Facta 仓库自身建了 worktree 与分支，任务完成时由系统收口删除。核对：当天无新增分支（最新分支创建于 12-01），`git status` 前后一致，`.git/worktrees` 最新条目早于本次验证。评审者没有直接执行任何 git 写命令。
  3. 仓库外留下 `/tmp/facta-external-review/`（日志、快照、脚本）与若干 `/tmp/facta-review-*` 临时数据根。
- 仓库内只新建了本报告与问题清单两个文件。

## 1. 一句话结论

**亚健康**：对外承诺的启动路径都能走通、测试与静态检查全绿，但「不绑定项目的任务默认落在 Facta 自己的仓库」这个历史 P0 残余仍未向用户说明（ER-01），测试会污染真实数据与仓库 git 元数据，发布与文档口径有多处会误导用户。**不建议以当前 `main` 直接对外发布**；清掉 ER-01 并处理 ER-04、ER-08 后，建议以 2.1.0 发布。

## 2. 健康度表

| 维度 | 红/黄/绿 | 理由 | 最强证据 |
|---|---|---|---|
| 功能正确性 | 黄 | mock 启动、缺 key 报错、demo 隔离与 `blocked` 行为都与文档一致；但默认工作区落点未告知，demo 的 `.env` 隔离缝有缺口 | 临时数据根下 `/`、`/tasks`、`/api/status` 均 200，Ctrl-C 退出码 0；`--real` 缺 key 退出码 2 无 traceback；ER-01 实测未绑项目任务在 Facta 仓库建 worktree |
| 测试与 CI | 黄 | 1365 passed / 7 skipped，ruff、mypy 全过，main 连续两次绿；但测试写真实 `data/` 与真实仓库 git 元数据，macOS 沙箱路径在 CI 永不执行，无覆盖率门禁 | 测试前后快照 diff：新增 45 个 `data/checkpoints/*.jsonl`；`git worktree list` 有 35 条指向 pytest 临时目录的失效登记 |
| 文档一致性 | 黄 | 上手四步与 `start.sh` 实际输出吻合；但有会直接让用户失败的提示（PyPI 安装）和互相矛盾的说明 | `pypi.org/pypi/facta/json` 返回 404，而 troubleshooting:262 让用户 `pip install "facta[web]"`；README 五处写 118 份 ADR，实际 119 |
| 工程与发布 | 黄 | 68 个提交（34 个 fix）未发布，包版本仍 2.0.0，无 wheel 发布渠道；运行态文件未被 ignore；缺台账与轮次索引 | `gh release list` 仅 `v2.0.0`；`git check-ignore data/approvals.json` 无输出 |
| 安全与数据 | 黄 | `.env` 读写双挡、审批绑定到具体操作、子进程 env 净化都成立；但 Web 服务不校验 Host/Origin，沙箱放行网络且只对 `.env` 做读拒绝 | 伪造 Host 头请求返回 200；跨源无体 `POST /api/sessions` 返回 201；JSON 体端点对 `text/plain` 返回 422 |

## 3. 关键发现

完整的位置、证据、建议与验证方法见 [问题清单](external-review-2026-12-05-issues.md)，这里只列要点。未发现 P0。

### P1（1 条）

- **ER-01 未绑定项目的任务默认以 Facta 仓库自身为工作区，文档与界面都不说明。** `default_repo_root()`（`worktree.py:57-66`）在没有 `FACTA_AGENT_WORKSPACE` 时返回仓库根；实测未绑项目的无技能任务直接在 Facta 仓库建 worktree。上手文档只写「项目：可选；不登记项目也能跑」（`getting-started.md:171`）。这是 `docs/m5-external-review.md` P0「工作区绑定」的残余（M4 的 O1 边界），该评审当时就建议写进文档与创建界面。影响：用户误判任务在哪执行；write 档技能任务未绑项目时，首次写授权后可以改写 Facta 自身源码。

### P2（12 条）

- **测试污染真实数据与仓库（ER-02、ER-03）。** conftest 只隔离 `TASKS_DIR` 和 worktree 两个根，checkpoint 账本与召回 x-ray 仍写进仓库 `data/`；浏览器测试的子进程服务只注入 `FACTA_DATA_DIR`，未绑项目的任务在开发者真实仓库里登记 worktree，中断的运行留下 35 条失效登记与 37 个 `agent/*` 分支。两者内部巡检都没有登记。
- **运行态文件无保护（ER-04）。** `data/approvals.json`（15 条含工具参数与结果的审批记录）和两篇个人笔记未被 gitignore，也不在数据布局、备份、重置清单里。
- **Web 边界（ER-05）。** 服务端不校验 Host 与 Origin：伪造 Host 返回 200，无请求体的 POST 端点对跨源请求照常执行。JSON 体端点因要求 JSON content-type 而免疫经典 CSRF。恶意网页可触发图谱重抽（真实模型下付费），DNS rebinding 下风险更大（端到端为推测）。
- **demo 隔离缝（ER-06、ER-16）。** demo 子进程仍 `load_dotenv()` 读取仓库 `.env`，联网工具因此进入「零成本演示」菜单；交互式技能 Run 的锚点不遵守 `FACTA_AGENT_WORKSPACE`；横幅在 stdout 非终端时丢失。
- **会误导用户的文档（ER-08、ER-09）。** `pip install "facta[web]"` 类提示无法执行（PyPI 无此项目、release 无 wheel）；getting-started §5 与 troubleshooting §10 仍写「wheel 不带演示数据」，与 #141 之后的事实相反。
- **支持口径与 CI 矩阵（ER-10）。** 宣称 Python 3.11+，CI 只验 3.12；seatbelt 用例在 Linux 恒跳过，CI 显示 15 skipped。
- **发布节奏（ER-11）。** 34 个修复提交未发布，`m5-external-review.md:13` 承诺的 2.0.x 不存在。
- **治理（ER-12）。** 无独立台账、无轮次索引、M5 无验收报告、无 SECURITY/CONTRIBUTING。
- **检索降级不可见（ER-13）。** `/api/status` 只有四个字段，词袋降级只打日志。

### P3（6 条）

ADR 计数与结构描述漂移（ER-14、ER-15）；空数据根下 `POST /api/graph/rebuild` 返回 500（ER-17）；`.env` 权限 644、CI 无 `permissions` 块、actions 落在已弃用的 Node 20、被跟踪的 `graph.json` 被真实启动重写（ER-18）；零散文档漂移（ER-19）。

## 4. 材料齐全性复核

**已有材料**

- 对外文档：README、getting-started、configuration、troubleshooting 四份齐全，与 `scripts/start.sh`、`doctor` 的实际输出基本对得上。
- 评审体系：33 份内部评审 + 34 份规划（2026-11-30 至 12-05）；巡检台账 709 行 + 收口页（87 项：67 已修/结案、20 登记，各带再评估条件）；onboarding 验收记录；m1–m4 验收报告；两份历史外评；ADR 119 份。
- 历史外评 P0/P1 的闭环证据在代码与测试里基本都能找到（见第 5 节）。

**缺失或不足**

- 没有单文件、可逐条对账的问题台账；没有「轮次 → 报告 → 状态」索引；M5 没有验收报告。
- 没有覆盖率报告或阈值；没有 SECURITY.md、CONTRIBUTING.md；release 没有附带 wheel，也没有 PyPI 发布流程。
- 批示词的文件地图漏了两份 M5 文档：`docs/m5-follow-up-review-2026-11-29.md`、`docs/m5-ux-and-skill-management-plan-2026-11-29.md`。

**只存在于运行态/工作区、未落进版本控制文件的结论**

- 本地基准（1365 passed / 7 skipped / mypy 74 source files）不在任何受控文档里；onboarding 验收记录仍是 1351 / 1358 / 72。
- `data/graph.json` 的 374 行未提交改动；`data/approvals.json` 的 15 条审批记录；两篇未跟踪旧笔记（结论已过期，外评不应引用）。
- 仓库 git 元数据残留：35 条失效 worktree 登记、37 个 `agent/*` 分支；`data/checkpoints/` 5961 个文件。
- 「本机 3.14 未验证」只出现在 doctor 的终端输出里。

## 5. 历史外评 P0/P1 对账

### 5.1 `docs/m5-external-review.md`（2026-11-28）

| 原条目 | 结论 | 依据 |
|---|---|---|
| P0 固定仓库、分支和基线 | **部分修** | 绑定任务：创建期 `resolve_binding` 固定三元组（`app.py:2764-2770`），任务落 `repo_root`/`target_branch`/`baseline`/`target_moved`，spawn 继承绑定（`spawn.py:40`）。残余：未绑定项目时仍以 Facta 仓库为锚且未文档化 → ER-01 |
| P0 保留已提交产物并隔离合并冲突 | **已修** | `worktree_changes` 用 `log baseline..HEAD` + `diff baseline...HEAD` 纳入已提交改动，合并前核对 `MERGE_HEAD`（`worktree.py:198-252,260-272`）；测试 `tests/test_artifact_merge.py:194,257,705,744` |
| P1 审批绑定具体操作 | **已修** | `ApprovalStore` 持久化到 `data/approvals.json`，记录含 `tool`/`arguments`/`target`/`supersedes`（`run_store.py:588-598`）；按 ID 幂等裁决、带编辑生成新版本（`app.py:2598-2613`）。「等待时释放执行槽」未核实 |
| P1 重启后恢复任务推送 | **已修** | 游标改为 `gen:seq`，旧格式/未知代号/超前一律回全量快照（`app.py:2824-2857`） |
| P1 按任务记录模型花费 | **已修** | 逐笔归因到 `task_id`/`run_id`，在飞调用按估算暂扣（`telemetry.py:45-50,274-329`） |
| 并行工具在运行时受限为只读 | **已修** | `_WRITE_TOOLS` 硬编码禁入 fan-out 条目（`spawn.py:119,1075-1078,1204,1341`） |
| 任务卡展示实际验证范围 | **证据不足** | 字段已有（`verifications`、`outcome_evidence`、`acceptance_results`），界面呈现未验证 |
| 先用大结果做回归 | **证据不足** | 在 `registry.py`、`loop.py`、`notes.py` 未见工具结果体积上限；未复现 |
| 按完整请求验证上下文预算 | **未修** | 触发阈值仍按「窗口外积压 ≥ 6 条」计（`compressor.py:29`） |

### 5.2 `docs/external-review-ai-core-2026-11-29.md`

该文是 R1–R6 的提案式评审，没有 P0/P1 分级，此处按条目对账。

| 条目 | 结论 | 依据 |
|---|---|---|
| R1 逐调用 Context/Usage/Latency Trace | **已落地** | `CallLedger`（`telemetry.py:305`），`tests/test_call_trace.py` |
| R2 Task 可选 Acceptance Contract | **已落地** | `normalize_contract`、`evaluate_acceptance`、`acceptance_gate`（`acceptance.py:47,188,216`） |
| R3 按风险选择 Verifier | **部分落地（已补离线收益证据）** | 任务带 `risk_level`；不给契约的任务以 `done` 收尾（实测）。收益回放见 [`r3-risk-verifier-benefit-2026-12-12.md`](r3-risk-verifier-benefit-2026-12-12.md)：51 条真实快照（V0 41 / V2 10，显式契约 0），V2 回放拦下 3/3「最新检查 failed 却已 done」的已确认坏交付，3 条好交付不误伤，4 条无证据如实 pending；门自身 0 次 LLM、单任务中位 2.8µs。残余：真实记录无一使用契约，V2 无契约仍按旧语义 `done` |
| R4 Skill 成为带回归证据的能力资产 | **已修复（试点范围）** | 2026-12-12 在 `main@998592f` 用真实 `deepseek-chat` 复跑三技能：`review` 3/3、`internal-review` 3/3（技能内容已更新为 digest `26f76679`，旧 `a7ab0836` 结果按口径 stale）、`planner` 3/3；结果绑定 digest + `facta_sha` + tokens/cost/latency 落 `evals/skills/*/results/`。`review` 首轮抓到 `!严重漏洞` 子串断言误伤引用/否定句，完成「失败→归因 GE→改断言→复跑」闭环并保留失败记录。记录见 [`r4-skill-eval-first-run-2026-12-12.md`](r4-skill-eval-first-run-2026-12-12.md) | 残余：仅 3 个内置技能；judge 未接；真实模型评测仍手动，不进 CI 门禁；第三方技能准入复用同一结果结构但尚未接入 |
| R5 Durable Subtask MVP | **已落地** | `SubtaskRecord`/`SubtaskStore`（`subtask.py:60-101`），子任务 resume/retry 端点（`app.py:3041-3046`） |
| R6 触发后再改 Replan | **未到期** | 触发信号未成立，不计缺口 |

没有发现「内部文档声称已修但代码里找不到」的条目。

## 6. 测试与 CI 现状

- **本地全量**（Python 3.14.7，`NO_PROXY=127.0.0.1,localhost`）：`1365 passed, 7 skipped`，收集 1372，84.93 秒。跳过项：真网络 2 条（`test_mcp_github_live.py:39`、`test_mcp_http_live.py:24`，需 `PYTEST_LIVE_NETWORK=1`）与 bwrap 5 条（`test_sandbox.py:498-589`）。未出现批示词提到的 `blocked/queued` 偶发。
- **静态检查**：`ruff check src/ evals/ tests/` 通过；`mypy` 通过（74 source files）。`facta doctor` 退出码 0，仅 Python 3.14 未验证警告。
- **CI**：单矩阵 Ubuntu 22.04 + Python 3.12，约 3 分钟；ruff、mypy、前端重建比对、pytest、VS Code `tsc` 都真实执行。CI 上是 15 skipped，多出的 8 条是 seatbelt 专用用例（`test_sandbox.py:35`），即 macOS 沙箱路径在 CI 从不运行。
- **PR #140 的 flaky 修法**：`git show 3b6753e` 显示评审工作台用例改为先按 API 轮询等 Run 终态，再做原来的界面断言；断言文本没有放宽，界面等待由默认 30 秒改为显式 15 秒；超时时把截图、任务/Run JSON 与服务日志转储到 `artifacts/browser`，CI 在失败时上传（`ci.yml:52-58`）。main 上 #139 合并那次失败的现场（`test_review_workbench_project_template_and_human_acceptance[review]`，`Locator.wait_for` 30 秒超时）与此诊断吻合。修后 main 连续两次绿，样本仍小。
- **覆盖率**：无配置、无阈值、无报告。本次没有做量化，不评价具体百分比。
- **评测**：`evals/` 的接线测试随 pytest 执行（`tests/test_frozen_eval.py`、`test_evals_wiring.py`、`test_skill_eval.py` 等）；LLM-as-judge 是否在 CI 用真实模型打分未证实。
- **测试隔离**：见 ER-02、ER-03；`data/graph.json` 的既有改动不是测试造成的（评审前后哈希一致）。

## 7. 发布建议

- **不建议以当前 `main` 直接对外发布**。没有 P0，但有一条会让用户误判的 P1，以及两条照做即失败的文档提示。
- 发布前必须清掉：ER-01（文档与界面说明默认工作区，或对未绑项目的 write 档任务加确认）；ER-08（改掉 PyPI 安装提示）；ER-04（运行态文件 ignore）。
- 强烈建议同批处理：ER-05（Host/Origin 校验，成本很低）、ER-09（wheel 演示数据说明）、ER-02/03（测试不再碰真实数据与仓库）。
- release 口径：`main` 相对 `v2.0.0` 既有 34 个 fix 也有 21 个 feat，按语义化版本应发 **2.1.0** 而不是 2.0.x；Release 需附带 wheel（当前只有 vsix），并同步 README 的版本与 ADR 计数。

## 8. 待验证假设

1. **真模型故障时无人值守任务会落到 mock 兜底**（`llm.py:547-551`）。任务是否把这种轮次标记为降级或失败未核实。验证：用错 key 委派任务，看终态与 `outcome_evidence`。
2. **工具结果体积无上限**（m5 外评曾复现 10 万字符全链路保留）。验证：脚本模型返回 10 万字符结果，测下一轮输入、会话原文与 checkpoint 体积。
3. **上下文预算仍按条数触发**（`compressor.py:29`）。验证：构造很大的 system 与工具 schema，测摘要后是否仍超窗。
4. **等待审批是否占并发槽、重启后审批项是否恢复**。验证：让 3 个任务同时等审批，看第 4 个能否启动；等待中重启服务。
5. **DNS rebinding 的端到端可利用性取决于浏览器**。服务端已证实不校验 Host。验证：用 rebinding 域名在 Firefox 与 Chrome 实测。
6. **界面是否清楚展示 `legacy_unverified` 与 `blocked_reason`**。实测数据层是诚实的；前端呈现未看。验证：浏览器走查任务卡。
7. **demo 在真实联网 key 下的实际行为**。本次为不发起付费调用把 key 置空验证；「联网工具上菜单」来自代码与 doctor 输出。验证：有预算时启动 demo 看日志里的「全局工具」一行。
8. **Python 3.11 可安装性与 3.13/3.14 兼容**：只有 3.12 与 3.14 有运行证据。验证：补 CI 矩阵。
9. **浏览器用例是否彻底不再 flaky**。验证：慢机或重复运行 10 次。

## 9. 下一轮最该做的三件事

1. **把「任务在哪执行」讲清楚并加护栏**（ER-01、ER-07）：创建界面与上手文档明示未选项目时的工作区，未绑项目的 write 档任务要求确认；统一两条锚点解析路径。
2. **让测试与运行态彻底不碰真实仓库**（ER-02、ER-03、ER-04）：conftest 把 checkpoint、x-ray、audit、sessions 一并指到临时目录，浏览器测试子进程指定临时 Git 仓，运行态文件全部 ignore，并给 CI 加「测试后 `git status` 与 `find data -newer` 为空」的闸。
3. **切 2.1.0 并清掉误导性文档**（ER-11、ER-08、ER-09、ER-14、ER-15）：Release 附 wheel，统一版本、ADR 计数与安装说明；顺手加上 Host/Origin 校验（ER-05）。
