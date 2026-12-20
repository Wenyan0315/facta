# ADR 127：默认工作区任务的首写确认（对 117 §3 的窄幅修订）

- 状态：**已裁定**（2026-12-20，评测 `eval-2026-12-19` P1-3 触发）｜日期：2026-12-20
- 上游：[117](117-m3-multitask-and-authorization.md) §3「任务级一次性写授权」、
  [126](126-write-skill-worktree.md)（通用沙箱路径）、
  [121](121-code-delivery-default-scenario.md)（默认场景）
- 触发证据：[评测汇总 P1-3](../../evals/eval-2026-12-19/summary.md)、
  [b5-observation](../../evals/eval-2026-12-19/b5-observation.md)
- 关联 PRD：[prd-default-workspace-first-write](../prd-default-workspace-first-write.md)

## 背景

ADR 117 §3 明写「主 agent 任务零回归：档位只作用于技能任务；主 agent 任务维持
现状全池 + 现状确认规则（`write_file` 免确认直写）」，并把「主任务也分档」列为
触发信号制。B5 实测让该信号成立：不选项目直接发任务时

- 审批 0 次，任务卡却写「可写 · 逐次确认」；
- 「文件变更」面板只能写「暂时无法判断变更状态。」；
- 模型真写文件时没有任何一次确认（本轮恰好没写，才没落到产品仓库）。

## 裁定

**同一机制、窄范围接线**：未绑定项目（`Task.repo_root` 为空）的主 Agent 任务，
`write_file` / `write_note` 标 `WRITE_AUTH_GUARD`，首次调用停 L2；批准后置位
`Task.authorized_write`（落盘），同任务后续写入免确认；拒绝不置位，下次写再停。

### 与 117 的关系

- 沿用 117 的**任务级一次性授权原语**（`WRITE_AUTH_GUARD` + `authorized_write` +
  `on_confirm` 先置位后放行），不新增机制、不新增字段、不新增确认类型。
- 117 正文不改：§3「主 agent 任务零回归」描述的是**未绑定技能任务**的默认行为，
  本次修订把「默认工作区」这一子集从零回归里划出来。触发信号正是 117 记录的那条
  （用户主动要求主任务也有批准缝）。
- **不**把主 agent 任务整体改成技能档位；已绑定项目的（沙箱）主 Agent 任务、
  只读任务、可写技能任务的行为与文案零变化。

### 边界与负决策

- **不引入新工作树**：默认工作区任务的沙箱/收口语义按 126 原样跑，本次只加确认缝；
  用户按提示看到的仍是「默认工作区」。
- **不做逐次确认**：只在首次写入前问一次（117 已否掉逐次）。
- **获批后落 V2 风险**：`authorized_write=true` 会让验收派生按「写过的任务」走
  V2（`acceptance.py` 既有规则：`authorization == "write" or authorized_write`），
  即交付前还要人工确认一次派生契约。这与可写技能任务同款——批准写入 ≠ 批准交付。
- **不改 `run_command`**：终端仍走 019 的动态规则，批准写不置位终端。
- **不改发起面警示**：`composer.js` 的默认工作区路径警示照旧；API 建任务的警示
  另案（需新的响应契约，不在本次）。
- **文案归属**：任务卡权限行与「文件变更」面板按 PRD §3 的原文落地；文案真值源
  仍是服务端字段（`worktree` / `authorized_write` / `repo_root`），前端只转述。

## 落点

| 文件 | 改动 |
|---|---|
| `src/facta/tools/worktree.py` | `registry_in_worktree(..., write_guard="")`：沙箱重锚时可给写两件换确认标记（默认空=零变化，spawn 不受影响） |
| `src/facta/server/app.py` | `_sandbox_agent(..., write_guard="")`；`_run_worker` 对未绑定项目的主 Agent 任务传 `WRITE_AUTH_GUARD`；`on_confirm` 包装条件扩到该子集 |
| `frontend/src/tasks/TaskCard.jsx` | 默认工作区任务的权限行/说明按新行为改写（不再承诺逐次确认与合入/丢弃） |
| `frontend/src/tasks/ChangePanel.jsx` | 「暂时无法判断变更状态」按状态分三句实话（默认工作区 / 已绑项目无遗留 / 未开工） |
| `tests/test_authorization.py` / `tests/test_browser.py` | 首写批准-免停、拒绝不置位；面板与权限行原文断言 |

## 自我挑刺

| # | 质疑 | 处置 |
|---|---|---|
| 1 | 主 agent 任务本来就没有写确认，接上会不会打断正常任务？ | 只问一次，批准后同任务免确认；这正是 117 对技能任务已验证过的节奏 |
| 2 | `registry_in_worktree` 加参数会不会影响 spawn 子 agent？ | 默认值空串 = 行为逐字节不变；子 agent 只继承父 registry 已有的确认标记（ADR 126） |
| 3 | 拒绝后模型会不会卡死？ | 与技能任务同款：拒绝原因回灌模型，下次写再停，模型可换方案或如实汇报 |
| 4 | 默认工作区任务其实也有隔离工作树，文案说「没有」会不会撒谎？ | 文案只在 `task.worktree` 为空时出现（沙箱未创建或已清理），且明说「没有**可核对的**隔离工作树」；有工作树时面板照常展示 diff |

## 验收

- [x] 默认工作区任务首写停一次确认、批准后免确认、拒绝不置位（回归测试）
- [x] 变更面板三句新文案（浏览器断言），不再出现「暂时无法判断变更状态。」
- [x] 既有授权/沙箱/合入/验收测试零回归（CI 全绿）
