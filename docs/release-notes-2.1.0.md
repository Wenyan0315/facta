# Facta 2.1.0 发布说明

- 状态：**正式发布**。版本号 `2.1.0`；附注 tag `v2.1.0` 与 GitHub Release 随本文件一并发布。
- 日期：2026-12-12
- 基线：`main @ 3d6f808`（#74–#217；技能安装 P0 集中在 #152–#158）；上一版 `v2.0.0`。
- 发布载体：按 [ADR 118 §6](decisions/118-m4-host-and-release.md) 的现有流程，Release notes 即变更历史真值源，
  不新建 `CHANGELOG.md`。本文件即 GitHub Release 正文。

## 1. 本版变化

本版从 `v2.0.0` 之后累计合入 #74–#217。用户最能感知的是**第三方技能安装与只读运行边界**，
以及任务中心的归档、搜索、分页与四态补齐；内部同步收紧了可靠性、性能与发布流程。

### 1.1 用户可见：技能安装

| 变化 | 用户看到什么 | 证据 |
|---|---|---|
| 第三方技能安装（`/skills`） | 上传标准 `SKILL.md` 目录/ZIP → 预览名称、用途、来源、版本、文件清单、固定权限、兼容性结论与 `SKILL.md` 原文 → 「安装并启用」或「仅安装，先停用」；已安装条目可启用/停用/卸载，卸载被未结束任务引用时返回 409 + 任务清单 | 页面 `frontend/src/skills/App.jsx`；端点 `POST /api/skills/upload`、`POST /api/skills/preview`、`POST /api/skills/install`、`POST /api/skills/{id}/enable` 等（`src/facta/server/app.py`）；`tests/test_skill_install.py`、`tests/test_browser.py::test_skills_page_zip_preview_install_and_create_task` |
| 第三方技能只读运行边界 | 任务表单选中已安装技能后显示「第三方技能 · 只读」；运行池固定为 `get_current_time`、`read_file`、`search_code`、`list_dir`、`read_skill_resource`，不注册写、终端、联网、笔记/记忆、MCP；包内 `allowed-tools` 只展示不授权 | `src/facta/skill_install.py`；`tests/test_skill_install.py::test_third_party_registry_is_narrow_and_reads_resources`、`::test_allowed_tools_never_grant_permissions` |
| 技能版本固定与停用拦截 | 任务创建时固定技能名称、来源与内容摘要版本；启动前校验启用状态与版本漂移，停用/卸载/漂移时阻塞并给出恢复或取消路径 | `src/facta/server/app.py` 的 `_resolve_task_skill` / `_resolve_task_authorization`；`tests/test_skill_install.py::test_installed_skill_block_reason` |
| 精选市场与 GitHub 链接安装 | `/skills` 的「发现技能」含精选条目、GitHub 链接预览与来源设置；随包 `release-checklist` 标为已验证可离线安装；两条社区条目明确标「兼容性待验证」，只做发现与去仓库查看，预览安装会被拒绝；多技能仓库先返回候选目录再让用户选定 | `src/facta/skill_install.py` 的 `CURATED_SKILLS` / `market()`；端点 `/api/skills/market`、`/api/skills/preview`、`/api/skills/sources`；`tests/test_skill_install.py::test_curated_market_and_sources`、`::test_remote_preview_candidates_and_selection` |
| demo 首条任务引导 | demo 空状态不再写死可能不存在的模板名，改为从运行时技能目录取只读技能（`demo-guide` 优先）；默认工作区显示实际路径，未绑定项目时按授权档给出写明「可写」或「只读」的警示 | `frontend/src/tasks/App.jsx` 的空状态推荐；`frontend/src/tasks/TaskCard.jsx` 的工作区展示；`tests/test_browser.py::test_task_empty_state_suggestion_uses_runtime_skill`、`::test_default_workspace_note_readonly_has_no_write_warning`、`::test_default_workspace_note_write_task_warns` |
| 检索降级徽章 | 聊天页侧栏环境徽章消费 `/api/status` 的 `rag_mode`/`rag_reason`：语义检索显示「检索 语义」，真降级显示「检索 词袋（降级）」并用 `title` 给出原因、高亮告警；教学 provider（mock/echo）不冒充异常 | `src/facta/server/static/app.js`、`style.css`；`tests/test_browser.py::test_env_badge_shows_rag_degradation` |

### 1.2 用户可见：任务中心与页面体验

| 变化 | 用户看到什么 | 证据 |
|---|---|---|
| 归档与历史整理 | 任务卡可归档/恢复，支持「已归档」筛选；待办优先分组、历史默认折叠 5 条，可原地展开/收起并把状态写进 URL；筛选、搜索、归档、分页可叠加 | PR #194、#196、#200、#202、#212；`tests/test_task.py` 与任务中心浏览器用例 |
| 搜索与分页 | 任务中心可按标题、目标、仓库路径搜索，并与筛选叠加；列表每页 20 条，筛选计数保持原语义 | PR #186、#188 |
| 摘要与链接 | 任务摘要按 Markdown 渲染并清洗危险 HTML；摘要外链在新标签页打开，同时保留站内导航 | PR #190、#201 |
| 页面四态补齐 | 记忆、工具连接、项目/工作区、技能安装页补齐空态、加载态、可行动失败与磁盘阻塞提示；写仓前需确认 | PR #166、#169、#170、#171 |
| 演示模式标识与脚本化 demo | 导航栏持续展示 mock 标识；demo 提供「介绍项目 / 模拟修改预览 / 自行输入」三种脚本化演示，不调用真实模型 | PR #178、#183 |
| 移动端与可读性 | 非任务页在移动端压缩侧栏，首屏让给对话与输入；桌面委派页把表单抬为页面主体；辅助文字不小于 11px 并统一为 `#667085` | PR #191、#193、#195、#197、#199 |

### 1.3 可靠性与性能

| 变化 | 说明 | 证据 |
|---|---|---|
| 任务状态语义 | `done` 不再等同「已完成」，只读任务不计执行结束；无契约任务不再写入 `legacy_unverified`，避免新任务被标成存量 | PR #179、#181 |
| 审批与恢复 | 审批摘要改为四问先行、原始 JSON 折叠；审批持久化与 `gen:seq` 游标、断线重放语义补齐 | PR #80、#182 |
| 长任务与子任务 | Run 明细落盘可回放、任务级 SSE；Durable Subtask 持久化、启动 Reconcile、单任务 resume/retry 与子 agent fan-out 聚合 | PR #75、#78、#85–#88 |
| 预算与工作区 | 逐笔归因、成本三分类、调用前预算熔断；任务工作区绑定、产物保留与安全合入，沙箱默认隔离、显式合并 | PR #77、#79、#81 |
| 冷启动与 MCP | 冷启动逐段计时，入口重依赖延迟到子命令之后；MCP stdio 启动改用握手探活，去掉固定 100ms 沉降 | PR #172、#175、#177 |
| 任务徽章一致性 | SSE 游标守卫，慢半拍的列表刷新不再把旧徽章写回 | PR #168 |
| 可靠性巡检 | 多批次巡检修复原子写、锁与竞态、会话容错、MCP 畸形响应、工具预算/取消、任务收尾与事件归属等问题 | PR #103–#145 |

### 1.4 开发者 / 内部质量

| 变化 | 说明 | 证据 |
|---|---|---|
| PR 描述闸门 | `pr-gate` workflow 要求 PR 描述含「改了什么 / 为什么改 / 怎么验 / 坏了怎么回滚」四问与 PD/UED/架构师/开发/测试/PMO 六行视角自检，并给出 PRD 引用 | `scripts/check_pr_body.py`、`.github/workflows/pr-gate.yml`、`tests/test_pr_body_gate.py` |
| 覆盖率门禁 | 行覆盖率从 89% 基线抬到本版的 **93%**（10227 条语句 / 704 未覆盖；`server/app.py` 1962 / 151 未覆盖，92%），并在 CI 设置 ≥92% 门禁 | PR #158、#161、#187；`coverage run --source=src/facta -m pytest -q` |
| 浏览器与数据卫生 | 浏览器冒烟 CI 必跑，失败落截图与 trace；隔离运行态落盘，CI 比对 `data/` 与 worktree 基线 | PR #143、#165 |
| CI 矩阵与触发 | Ubuntu 22.04 py3.11/py3.12 + macOS py3.12 + vscode；push 触发收窄到 main，消除同 commit 双跑 | PR #144、#184 |
| 分发与发布 | wheel 分发与干净安装、`doctor` 与一键启动；本版新增 `scripts/release.sh`：版本一致性 → 测试与 lint → 构建 wheel 与 vsix → 生成 notes 副本 → 打印 `git tag` / `gh release`，真发版 fail-closed 并要求人工确认 | PR #137、#139、#173；`tests/test_release_check.py` |
| 文档与贡献 | 上手/配置/排障文档、命令与路径钉子测试、`CONTRIBUTING.md`、最小可安装技能包示例 | PR #137、#163、#174、#192 |

## 2. 升级与快速开始

从 wheel 安装：

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install "facta-2.1.0-py3-none-any.whl[web]"
facta demo            # 隔离演示数据根 + mock 模型，不调用真实模型、不产生费用
# 打开 http://127.0.0.1:8000/tasks 与 http://127.0.0.1:8000/skills
```

从源码安装：

```bash
python -m pip install -e ".[web]"
python -m facta demo
```

升级后第一次使用技能：`/skills` →「下载示例 ZIP」→ 上传 → 预览 →「安装并启用」→
「用此技能创建任务」。第三方技能只读，不写文件、不联网、不执行脚本。

## 3. 已知边界（未兑现项不宣称）

- **真实模型任务验收未执行**（本轮无可用密钥）；自动化与浏览器验收使用 ScriptedLLM / 本地服务，
  不冒充真实模型验收，整体仍按 [PRD §8](prd-skill-install-p0.md) 标未验收。
- **十分钟首条任务真人验收未执行**（需要未读过文档的真人受试者）；机器计时另记于 PRD §9，
  不得替代真人验收。
- **精选条目只验证了随包 `release-checklist`**；另外两条社区条目保持「兼容性待验证」，
  只做发现展示，不显示为可安装。
- **第三方技能只读**：不做写入档、不执行包内脚本、不安装依赖、不调用 MCP/联网工具；
  不做技能签名、供应链证明、自动更新/升级、任意 URL 抓取、私有仓库鉴权。
- **默认工作区行为未改**：只明示实际路径与写风险，仍按 ADR 117 裁定。
- **VS Code 壳不上 marketplace**：本地 `vsce package` 手工安装，沿用 2.0 口径。

## 4. 发布前检查单

状态口径：**有证据**＝本轮命令或运行读数；**未验证**＝本轮没有执行。

| # | 检查项 | 命令 / 来源 | 本轮证据 | 状态 |
|---|---|---|---|---|
| 1 | 本地 lint | `ruff check src/ evals/ tests/` | `All checks passed!`（2026-12-12，发布候选 worktree） | 有证据 |
| 2 | 本地类型检查 | `mypy` | `Success: no issues found in 76 source files` | 有证据 |
| 3 | 文档契约 | `pytest -q tests/test_docs_adr_index.py` | `6 passed in 0.36s` | 有证据 |
| 4 | 全量测试 + 覆盖率 | `coverage run --source=src/facta -m pytest -q` | `1606 passed, 7 skipped in 159.39s`；总覆盖率 93%（10227 语句 / 704 未覆盖；`server/app.py` 1962 / 151 未覆盖，92%） | 有证据 |
| 5 | CI 三平台 | GitHub Actions `CI`：Ubuntu 22.04 py3.11 / py3.12 + macOS py3.12，另含 `vscode` job | rebase 后 PR #173 全矩阵通过（2026-12-12，run 读数见 PR #173 checks） | 有证据 |
| 6 | 测试数据卫生 | CI「测试前快照 / 测试数据卫生闸」比对 `data/`、`git status`、worktree/分支基线 | rebase 后 PR #173 CI 同 run 通过 | 有证据 |
| 7 | wheel 构建与干净安装 | `python -m build --wheel`；全新 venv `pip install "facta-2.1.0-py3-none-any.whl[web]"` | 构建出 `facta-2.1.0-py3-none-any.whl`；安装后 `import facta` 读出 `2.1.0`，`facta` 可执行 | 有证据 |
| 8 | `facta demo` 冒烟 | `facta demo --data-dir <tmp> --port 8123`；请求 `/api/status`、`/skills`、`/api/skills` | `/api/status` 返回 `{"version":"2.1.0",...}`；`/skills` 200；`/api/skills` 200；`/api/skills/sample.zip` 200 | 有证据 |
| 9 | 技能安装入口 | demo 内：`sample.zip` 上传 → 预览 → 安装并启用 → 查询 catalog | 上传 200、预览得到 `release-checklist`、安装 200、catalog 中出现 `sk_*` 且 `enabled=true`；`/api/skills/market` 200 | 有证据 |
| 10 | 真实模型任务验收 | 真实 provider + 真实 key | 未执行；本轮无可用密钥 | **未验证** |
| 11 | 十分钟首条任务（真人） | 未读过文档的真人受试者，计时到任务 `done` | 未执行；机器计时不能替代 | **未验证** |
| 12 | 版本号 / tag / GitHub Release | `scripts/release.sh 2.1.0`、`git tag v2.1.0`、`gh release create` | 版本号、`vscode/package.json`、发布说明与 tag 前缀一致；附注 tag `v2.1.0`；Release 附 wheel 与 `.vsix` | 本版执行 |

发布记录：`src/facta/__init__.py` 与 `vscode/package.json` 均为 `2.1.0` → 附注 tag `v2.1.0` →
`gh release create v2.1.0`（正文用本文件）→ 附件 `facta-2.1.0-py3-none-any.whl` 与 `facta-2.1.0.vsix`。
