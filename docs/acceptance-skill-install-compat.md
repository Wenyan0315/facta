# 验收：技能安装兼容（skills.sh 社区链接 + 标准 YAML frontmatter）

- 日期：2026-12-12 ｜ 环境：macOS（本地 py3.14）+ GitHub Actions（ubuntu-22.04 / macos-latest，py3.11–3.12）
- 关联 PRD：[prd-skill-install-link-and-yaml](prd-skill-install-link-and-yaml.md)
- 关联 PR：[#225](https://github.com/Wenyan0315/facta/pull/225)
- 关联外评：[product-review-2026-12-12-复核归档](reviews/product-review-2026-12-12-复核归档.md) N1、N2

## 1. 浏览器验收

| # | 场景 | 步骤 | 预期 | 结果 | 证据 |
|---|---|---|---|---|---|
| 1 | 候选目录可选（多项匹配） | `/skills` → 粘贴 skills.sh 链接 → 预览 | 出现「仓库里找到多个技能目录，请选择要预览的一个：」；选另一个目录后弹预览 | 通过 | `tests/test_browser.py::test_skills_sh_link_candidates_and_zero_match_are_actionable` |
| 2 | 零匹配可行动 | 同一入口，后端返回 400 无匹配 | 页面出现「没有找到「skill-a」技能目录…请粘贴具体技能目录的 GitHub 链接」；不弹预览 | 通过 | 同上 |
| 3 | 折叠 YAML ZIP 预览 | 上传 `description: >` 的 ZIP | 预览用途显示「检查发布说明 是否与代码一致。」；无 frontmatter 解析错误 | 通过 | `tests/test_browser.py::test_skills_zip_with_folded_yaml_description_previews` |
| 4 | 既有安装链路不回归 | 示例 ZIP → 预览 → 安装并启用 → 创建任务 | 与原路径一致：已安装、任务带技能名与版本 | 通过 | `tests/test_browser.py::test_skills_page_zip_preview_install_and_create_task` |
| 5 | 窄屏不遮挡 | 390px 打开 `/skills` | 无横向溢出、辅助文字 ≥11px | 通过 | `tests/test_browser.py::test_non_task_pages_auxiliary_text_is_readable` |
| 6 | 真实社区链接（opt-in） | 本地 `PYTEST_LIVE_NETWORK=1` 走 `https://skills.sh/anthropics/skills/skill-creator` | 预览出 `skills/skill-creator`，来源标 GitHub 固定提交 | 未执行（CI 不联网） | 见 §4；CI 由夹具覆盖三种结果，外网人工留证 |

## 2. 首条任务冒烟

- [ ] 环境：不适用本轮——改动只落在技能安装解析与预览，不触碰默认入口、任务创建与执行链路
- [ ] 受试者：沿用 ADR 120「十分钟首条任务」的既有结论；本 PR 不新增样本，如实记「未验收」
- 首个卡点：无（本轮未执行人工首条任务）

## 3. 回归

- [ ] 单测 / 集成：`python -m pytest -q tests/test_skill_install.py tests/test_skill_install_edges.py` → 65 passed
- [ ] 链接解析三种结果（唯一／多项／零匹配）与 skills.sh 解析口径：同命令内的新增用例覆盖
- [ ] HTTP 面：`/api/skills/preview` 以 skills.sh 链接返回预览（`test_http_preview_skills_sh_returns_preview`）
- [ ] 浏览器测试：见 §1；本 PR 新增 2 条，既有技能页用例照旧通过
- [ ] 静态检查：`ruff check src/ evals/ tests/` → All checks passed；`mypy` → Success: no issues found in 76 source files
- [ ] 全量：`python -m pytest -q` → 见本 PR Actions 终态（本地 py3.14 读数记录在 PR 描述）
- [ ] CI：见本 PR 的 Actions 终态（文档契约、全量测试、浏览器冒烟、构建一致性）

## 4. 未验收项与原因

- **真实社区链接预览**：CI 无外网保证，按仓库既有约定（`PYTEST_LIVE_NETWORK=1`）做成可选；
  本轮以「含嵌套目录的仓库夹具」覆盖唯一／多项／零匹配三种结果，外网可用性不在 merge 门禁内。
- **十分钟首条任务人工项**：不涉及入口与任务创建，沿用既有未验收结论，不用自动化冒烟替代。

## 5. 结论

- 通过 / 不通过：安装兼容的自动化与浏览器验收通过；真实社区链接与外网可用性按 §4 记为未执行，不写成通过。
