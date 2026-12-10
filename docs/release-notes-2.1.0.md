# Facta 2.1.0 发布说明（草案，未发布）

- 状态：**发布准备稿**。源码版本号已 bump 到 `2.1.0`；git tag、GitHub Release 均**未执行**（本轮明确不发版、不打 tag、不发布）。
- 日期：2026-12-06
- 基线：`main @ 46c4b39`（本轮 #152–#158）；上一版 `v2.0.0`。
- 发布载体：按 [ADR 118 §6](decisions/118-m4-host-and-release.md) 的现有流程，Release notes 即变更历史真值源，
  不新建 `CHANGELOG.md`。本文件是发布时粘贴到 GitHub Release 的正文草案。

## 1. 本版变化

### 1.1 用户可见

| 变化 | 用户看到什么 | 证据 |
|---|---|---|
| 第三方技能安装（`/skills`） | 上传标准 `SKILL.md` 目录/ZIP → 预览名称、用途、来源、版本、文件清单、固定权限、兼容性结论与 `SKILL.md` 原文 → 「安装并启用」或「仅安装，先停用」；已安装条目可启用/停用/卸载，卸载被未结束任务引用时返回 409 + 任务清单 | 页面 `frontend/src/skills/App.jsx`；端点 `POST /api/skills/upload`、`POST /api/skills/preview`、`POST /api/skills/install`、`POST /api/skills/{id}/enable` 等（`src/facta/server/app.py`）；`tests/test_skill_install.py`、`tests/test_browser.py::test_skills_page_zip_preview_install_and_create_task` |
| 第三方技能只读运行边界 | 任务表单选中已安装技能后显示「第三方技能 · 只读」；运行池固定为 `get_current_time`、`read_file`、`search_code`、`list_dir`、`read_skill_resource`，不注册写、终端、联网、笔记/记忆、MCP；包内 `allowed-tools` 只展示不授权 | `src/facta/skill_install.py`；`tests/test_skill_install.py::test_third_party_registry_is_narrow_and_reads_resources`、`::test_allowed_tools_never_grant_permissions` |
| 技能版本固定与停用拦截 | 任务创建时固定技能名称、来源与内容摘要版本；启动前校验启用状态与版本漂移，停用/卸载/漂移时阻塞并给出恢复或取消路径 | `src/facta/server/app.py` 的 `_resolve_task_skill` / `_resolve_task_authorization`；`tests/test_skill_install.py::test_installed_skill_block_reason` |
| 精选市场与 GitHub 链接安装 | `/skills` 的「发现技能」含精选条目、GitHub 链接预览与来源设置；随包 `release-checklist` 标为已验证可离线安装；两条社区条目明确标「兼容性待验证」，只做发现与去仓库查看，预览安装会被拒绝；多技能仓库先返回候选目录再让用户选定 | `src/facta/skill_install.py` 的 `CURATED_SKILLS` / `market()`；端点 `/api/skills/market`、`/api/skills/preview`、`/api/skills/sources`；`tests/test_skill_install.py::test_curated_market_and_sources`、`::test_remote_preview_candidates_and_selection` |
| demo 首条任务引导 | demo 空状态不再写死可能不存在的模板名，改为从运行时技能目录取只读技能（`demo-guide` 优先）；默认工作区显示实际路径，未绑定项目时按授权档给出写明「可写」或「只读」的警示 | `frontend/src/tasks/App.jsx` 的空状态推荐；`frontend/src/tasks/TaskCard.jsx` 的工作区展示；`tests/test_browser.py::test_task_empty_state_suggestion_uses_runtime_skill`、`::test_default_workspace_note_readonly_has_no_write_warning`、`::test_default_workspace_note_write_task_warns` |
| 检索降级徽章 | 聊天页侧栏环境徽章消费 `/api/status` 的 `rag_mode`/`rag_reason`：语义检索显示「检索 语义」，真降级显示「检索 词袋（降级）」并用 `title` 给出原因、高亮告警；教学 provider（mock/echo）不冒充异常 | `src/facta/server/static/app.js`、`style.css`；`tests/test_browser.py::test_env_badge_shows_rag_degradation` |

### 1.2 开发者 / 内部质量

| 变化 | 说明 | 证据 |
|---|---|---|
| PR 描述闸门 | 新增 `pr-gate` workflow：PR 描述必须含「改了什么 / 为什么改 / 怎么验 / 坏了怎么回滚」四问与 PD/UED/架构师/开发/测试/PMO 六行视角自检，并给出 PRD 引用（纯内部/CI 写「不适用（理由）」） | `scripts/check_pr_body.py`、`.github/workflows/pr-gate.yml`、`tests/test_pr_body_gate.py`（11 passed） |
| 覆盖率 | 报告口径总覆盖率从基线 89% 抬到 **92.96%**（10103 条语句 / 711 未覆盖；`server/app.py` 1913 条 / 162 未覆盖，91.53%）；PR #158 先到 92.43%，PR #161 再补路由/SSE/长任务边界；只加测试，不改生产代码 | PR #158、#161；`coverage run --source=src/facta -m pytest -q` |

## 2. 升级与快速开始

从 wheel 安装（发布后）：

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

状态口径：**有证据**＝本轮命令或运行读数；**未验证**＝本轮没有执行，发布前必须补；
**本轮不做**＝按用户要求不发版。

| # | 检查项 | 命令 / 来源 | 本轮证据 | 状态 |
|---|---|---|---|---|
| 1 | 本地 lint | `ruff check src/ evals/ tests/` | `All checks passed!`（2026-12-06，本 worktree） | 有证据 |
| 2 | 本地类型检查 | `mypy` | `Success: no issues found in 75 source files` | 有证据 |
| 3 | 文档契约 | `pytest -q tests/test_docs_adr_index.py` | `6 passed in 0.94s` | 有证据 |
| 4 | 全量测试 + 覆盖率 | `coverage run --source=src/facta -m pytest -q` | 2026-12-06 PR #161 worktree 复跑：`1508 passed, 7 skipped in 110.82s`；总覆盖率 92.96%（10103 语句 / 711 未覆盖；`server/app.py` 1913 / 162 未覆盖，91.53%）；PR #158 记录为 92.43% / 765 | 有证据 |
| 5 | CI 三平台 | GitHub Actions `CI`：Ubuntu 22.04 py3.11 / py3.12 + macOS py3.12，另含 `vscode` job | `main @ 46c4b39` run `47643301895` success；本发布文档 PR 的 CI 读数见该 PR | 有证据（发布前以候选提交的新 CI run 为准） |
| 6 | 测试数据卫生 | CI「测试前快照 / 测试数据卫生闸」比对 `data/`、`git status`、worktree/分支基线 | `main @ 46c4b39` CI 同 run 通过 | 有证据 |
| 7 | wheel 构建与干净安装 | `python -m build --wheel`；全新 venv `pip install "facta-2.0.0-py3-none-any.whl[web]"` | 构建出 `facta-2.0.0-py3-none-any.whl`；干净 venv 安装成功，`facta` 可执行 | 有证据（2.0.0 轮次；本轮已 bump 到 2.1.0 并重建 wheel，发布前以 2.1.0 干净安装为准） |
| 8 | `facta demo` 冒烟 | `facta demo --data-dir <tmp> --port 8123`；请求 `/api/status`、`/skills` | `{"version":"2.0.0",...}` 200；`/skills` 200；演示数据 3 篇笔记 / 2 个技能 | 有证据 |
| 9 | 示例技能首条任务（机器） | demo 内：下载 `sample.zip` → 上传 → 安装并启用 → `POST /api/tasks`（`skill=release-checklist`）→ 轮询 | 上传 200、安装 200、任务 `running → done`，`authorization=readonly`，`skill_name=release-checklist` | 有证据 |
| 10 | 真实模型任务验收 | 真实 provider + 真实 key | 未执行；本轮无可用密钥 | **未验证** |
| 11 | 十分钟首条任务（真人） | 未读过文档的真人受试者，计时到任务 `done` | 未执行；机器计时不能替代 | **未验证** |
| 12 | 版本号 / tag / GitHub Release | `scripts/release.sh 2.1.0 --dry-run`、`git tag v2.1.0`、`gh release create` | 版本号已 bump 到 `2.1.0`；tag 与 GitHub Release 未执行 | 本轮只排练，不发版 |

发布动作（用户确认后才执行）：版本号 bump 到 `2.1.0` → 附注 tag `v2.1.0` →
`gh release create v2.1.0`（正文用本文件 §1–§3）→ 上传 wheel 与 `.vsix` 附件。
