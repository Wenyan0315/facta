# UI 状态清单：技能安装 P0

- 日期：2026-12-06
- 关联 PRD：[prd-skill-install-p0.md](prd-skill-install-p0.md)（§2 首条路径、§3 关键文案）
- 关联 ADR：[120](decisions/120-product-flow-in-dev-loop.md)（空 / 加载 / 失败 / 阻塞四态）
- 覆盖页面/组件：`/skills`（发现技能 / 已安装 / 来源设置）、技能预览弹窗、
  任务表单的技能选择与默认工作区、聊天页侧栏环境徽章
- 说明：本清单记录**当前实现**；界面文案或状态有变化时，必须同步更新本表与 PRD §3。
  文案以代码为准（`frontend/src/skills/App.jsx`、`src/facta/server/static/composer.js`、
  `src/facta/server/static/app.js`），不在这里另造新说法。

## 1. `/skills` · 发现技能

| 状态 | 用户看到什么 | 下一步动作 | 复用的现有组件 |
|---|---|---|---|
| 空 | 精选筛选无结果时显示「没有匹配的精选条目。」和「清空筛选」按钮；上传区与链接区始终可见 | 点「清空筛选」，或去「来源设置 → 外部目录」打开 skills.sh 找链接 | `.skill-panel`、`.skill-note`、`.tp-btn` |
| 加载 | 首次进入显示「正在加载技能目录…」；动作进行中显示「正在解析 ZIP… / 正在预览链接… / 正在安装并启用…」等（`role="status"`），按钮置灰并禁用文件选择/预览/安装 | 等待当前动作结束；不重复点击 | `role="status"` 文本、`.tp-btn[disabled]`、文件选择 `disabled` |
| 失败 | 页头 `.skill-error`（`role="alert"`）：目录加载失败显示「技能目录加载失败：…。请刷新页面重试。」；坏 ZIP 显示「不是有效的 ZIP 文件：请确认选择的是 .zip，且包内有 SKILL.md，然后重新选择。」；数据目录不可写显示「技能数据目录不可写：…。请检查数据目录权限，或用 --data-dir 指向可写目录后重启。」 | 按错误里的动作修正后重试；只读目录需改数据目录后重启 | `.skill-error`、`.tp-btn-primary`、原生文件选择 |
| 阻塞 | 预览不兼容时：`不兼容：…。可以仅安装并保持停用，安装后不会运行。`；安装按钮只剩「仅安装，先停用」可用 | 点「仅安装，先停用」保留内容但不运行，或「关闭」换一个技能 | `.skill-warn`、`role="alert"`、`.tp-btn[disabled]` |

补充：
- 多技能仓库的候选目录属于「选择」而非四态：显示「仓库里找到多个技能目录，
  请选择要预览的一个：」，主行动是选中后「预览所选目录」；复用 `.skill-candidates`
  与原生 radio。
- 精选条目的可信度用徽章说明：已验证显示「离线示例已验证」，未验证显示
  「兼容性待验证」；未验证条目不给安装按钮，只给「去仓库查看」。

### 1.1 测试覆盖

| 状态 | 用例 |
|---|---|
| 已安装空态 | `tests/test_browser.py::test_skills_installed_empty_state_guides_to_discover` |
| 目录加载 / 安装中 | `tests/test_browser.py::test_skills_loading_state_announces_progress`、`test_skills_install_busy_state_announces_progress` |
| 坏 ZIP | `tests/test_browser.py::test_skills_bad_zip_error_is_actionable`；后端 `test_http_upload_bad_zip_is_actionable` |
| 只读数据目录 | 后端 `test_http_install_unwritable_data_dir_is_actionable`（HTTP 503 + 可行动文案） |
| 不兼容（阻塞） | `tests/test_browser.py::test_skills_incompatible_preview_is_blocked_with_way_out` |
| 任务路径不存在 | `tests/test_browser.py::test_task_form_missing_repo_path_error_is_actionable` |

> 无 key：非 mock provider 缺 key 时服务启动即退出（一句话首错 + 退出码 2），
> 技能页不可达，因此没有界面状态；由 `tests/test_startup_errors.py` 覆盖。

## 2. 技能预览弹窗

| 状态 | 用户看到什么 | 下一步动作 | 复用的现有组件 |
|---|---|---|---|
| 空 | 不单独出现；没有预览就没有弹窗 | 先在发现页上传 ZIP 或粘贴链接预览 | —（弹窗由预览数据触发） |
| 加载 | 安装动作进行中：两个安装按钮置灰；弹窗保持打开，不显示不确定进度 | 等待安装结果，不重复点击 | `role="dialog"`、`.tp-btn[disabled]` |
| 失败 | 弹窗内 `.skill-error`（`role="alert"`）显示安装失败原因，例如「预览已失效或内容已变化，请重新预览」 | 关闭弹窗，重新上传/重新预览后再安装 | `.skill-error`、`.tp-btn`「关闭」 |
| 阻塞 | 不兼容时显示固定文案并附具体原因；「安装并启用」禁用，「仅安装，先停用」可用 | 仅安装后保持停用，或关闭弹窗 | `.skill-warn`、`.tp-btn-primary[disabled]` |

## 3. `/skills` · 已安装

| 状态 | 用户看到什么 | 下一步动作 | 复用的现有组件 |
|---|---|---|---|
| 空 | 「还没有安装第三方技能。先去「发现技能」上传 ZIP 或从链接预览。」 | 点「去发现技能」切到发现页 | `.skill-panel`、`.tp-btn` |
| 加载 | 标签页计数不显示加载动画；切换/刷新期间沿用页头「正在加载技能目录…」 | 等待目录刷新完成 | `role="status"`、标签页 `aria-current` |
| 失败 | 启用/停用/卸载失败时页头 `.skill-error`；卸载被引用时显示「技能仍被 N 个未结束任务引用，请先结束对应任务再卸载」并列出任务号 | 先结束对应任务再卸载，或保留技能 | `.skill-error`、`.skill-note`、原生 `confirm` |
| 阻塞 | 安装文件缺失时条目带「文件缺失」徽章，并提示「技能文件缺失，当前无法启用或创建任务；请卸载后重新安装。」；此时不显示启用/停用与「用此技能创建任务」 | 卸载后重新安装该技能 | `.skill-badge.warn`、`.skill-note`、`.skill-actions` |

## 4. `/skills` · 来源设置

| 状态 | 用户看到什么 | 下一步动作 | 复用的现有组件 |
|---|---|---|---|
| 空 | 内置来源始终存在，因此不出现整页空态；列表为空时只保留「添加 GitHub 来源」表单 | 用表单添加公开 GitHub 仓库 | `.skill-panel`、`.skill-source-list` |
| 加载 | 添加/停用/删除进行中，按钮置灰 | 等待动作结束 | `.tp-btn[disabled]` |
| 失败 | 页头 `.skill-error` 显示后端拒绝原因（非 GitHub、私库、不唯一映射等） | 修正地址后重新提交 | `.skill-error`、表单 `required` |
| 阻塞 | 内置来源没有「删除」按钮，只能停用 | 停用即可；要删除只能改自定义来源 | `.skill-actions`、`.tp-btn.danger` |

## 5. 任务表单（第三方技能 / 默认工作区）

| 状态 | 用户看到什么 | 下一步动作 | 复用的现有组件 |
|---|---|---|---|
| 空 | 没有已启用技能时，技能下拉只含原生技能，不出现第三方条目；默认工作区选项显示实际路径「Facta 默认工作区（/实际/路径）」 | 去 `/skills` 安装并启用技能；或直接选项目/填仓库路径 | 任务表单原生 `select`、`.tp-btn-primary` |
| 加载 | 选项异步拉取，无独立加载文案；拉取期间表单可打开 | 等待下拉出现后选择 | `Promise.allSettled` 拉取、原生 `select` |
| 失败 | 「部分委派选项加载失败。可选择默认工作区或自填仓库后启动任务。」 | 选默认工作区或自填仓库路径后启动；或刷新页面重拉 | 表单错误区、默认工作区选项 |
| 阻塞 | 选第三方技能时显示「第三方技能 · 只读：可读目标项目与技能自带资料，不写文件、不联网、不执行脚本。」；未绑定项目时显示实际工作区警示 | 选项目/填仓库路径，或确认以默认只读工作区运行 | `.task-scope` 文案、工作区提示 |

## 6. 聊天页侧栏环境徽章（ER-13）

| 状态 | 用户看到什么 | 下一步动作 | 复用的现有组件 |
|---|---|---|---|
| 空 | 服务未起或 `/api/status` 缺席时徽章留空，不阻塞聊天 | 忽略徽章，继续聊天 | `#env-badge.muted`、静默失败 |
| 加载 | 页面打开即拉取一次；拉取完成前徽章为空 | 等待徽章出现 | 一次性 `fetch("/api/status")` |
| 失败 | 拉取失败静默（徽章留空）；不把环境信息做成聊天阻断 | 刷新页面重试 | 静默 `try/catch` |
| 阻塞 | 语义检索降级时显示「检索 词袋（降级）」并高亮，悬停 `title` 给出原因（如「缺 OPENAI_API_KEY」） | 按提示补 embedding key 与 `[rag]` 依赖，重启服务；或接受词袋检索继续用 | 现有 `#env-badge`、`.muted`、新增 `.env-badge-degraded` |
