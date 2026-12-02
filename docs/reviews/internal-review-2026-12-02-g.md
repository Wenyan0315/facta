# Facta 内部评审 · 第十轮复核（2026-12-02，循环第九轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：偶发 git 128 定位修复、巡检 M10/M11、上轮规划条目勘误。
> 证据：机制实证（两组对照实验）、`tests/test_worktree.py` 新增 2 条用例、notes 测试 17 passed；全量三连跑见 §3。

## 1. 一句话结论

偶发 git 128 找到了唯一可实证的竞锁源并修掉：任务 DONE 先落盘、closeout 的
**只读** `git status` 会刷索引（短暂持 `index.lock`），并发的 `git commit` 拿不到锁即致命 128——
只读检查改 `--no-optional-locks` 让路；M10/M11 按台账修复；上轮规划的 M10/M11 描述系起草误写，已勘误。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 任务收尾的只读检查不再干扰用户/并发进程的 git 写操作 | `worktree.py:196,265,334` 三处 `--no-optional-locks` |
| UED / 交互 | 绿 | 空工作区首次写笔记即建库；读失败回可自纠提示 | `test_write_note_creates_missing_notes_dir` |
| 研发 | 绿 | 新用例断言「只读不写 index（mtime_ns 不变）」，修复被钉死 | `test_worktree_changes_never_takes_index_lock` |
| 架构 | 绿 | 修在 git 调用点（一条旗标），不加锁、不串行化、不改收口语义 | 同上 |
| 可靠性 / 安全 | 绿 | 机制实证：status 刷索引=持锁（mtime 对照），`--no-optional-locks` 不写 | 本轮两组实验（见 §4 证据链） |
| 评测 / 可观测性 | 绿 | 测试基座 `_git` 失败带 stderr，下次再偶发可直接看到 git 原话 | `test_workspace_binding.py:_git` |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| IR-20261202-12 偶发 git 128 | **已修（机制实证）** | 竞锁源=closeout 只读 status 刷索引；三处 status 加 `--no-optional-locks`；2 条确定性用例；修复后全量三连跑（见下） |
| 巡检 M10 `write_note` 不建父目录 | **已修** | `path.parent.mkdir(parents=True, exist_ok=True)`；用例含来源 sidecar 完整性 |
| 巡检 M11 `read_notes` 异常暴露面过窄 | **已修** | 补 `UnicodeDecodeError`/`OSError` 分支，回可自纠提示；语义比台账原拟的「都归没有这个笔记」更准 |
| 规划 M10/M11 描述误写 | **已勘误** | 上轮规划/评审把 M10/M11 写成「`_require_confirm` cwd」「截断提示」——代码库无此二物，疑为起草臆造；按台账原文更正并加勘误注 |
| 全量三连跑（修复后） | **3 × 1275 passed / 7 skipped** | 三连全绿（此前 6 连跑未复现是修复前对照）；含 2 条新确定性用例 |

对账结论：**3 项修复 / 1 项勘误，0 回归**。

### 证据链（偶发 git 128）

1. 实验一：`index.lock` 在场时，普通 `git status --porcelain` 照常出结果（丢锁容忍）——
   说明死的只会是写者，与「add 成功、commit 致命 128」的现场形态吻合。
2. 实验二：改脏工作区后普通 `git status` 会**写 index**（mtime 变），`--no-optional-locks` 不写——
   竞锁窗口真实存在，且被这条旗标关掉。
3. 时序：`_task_worker` 先落 DONE 再 `finally: _task_sandbox_closeout → worktree_changes(wt)`，
   测试 `_wait_task` 一见 DONE 就在同 worktree 上 add/commit——窗口重叠。
4. 诚实边界：现场 stderr 从未捕获到（修复前 6 连跑未复现）；以上是「机制实证 + 时序吻合」
   的最强解释，修复消除了唯一可证实的竞锁源；测试侧 `_git` 已带 stderr，复发即见真章。

## 4. 新问题

### IR-20261202-13｜测试｜P3｜后台线程在测试清理后仍写盘（`os.replace` FileNotFoundError）

- 证据：全量 run 4 的 `PytestUnhandledThreadExceptionWarning`：worker 的 `tasks.save`
  往已被 pytest 清理的 tmp `tasks/` 写 `.json.tmp` 后 replace 失败。
- 影响：仅测试期可见（生产没有「删目录」方）；但说明 worker/守卫线程比测试长寿。
- 建议：登记观察，不动产品代码；若将来做成服务化部署要重新评估。

### IR-20261202-14｜可靠性｜P3｜`github_bot/worker.py` 的 `git status` 未加 `--no-optional-locks`

- 证据：`github_bot/worker.py:208,265` 仍是普通 `git status --porcelain`。
- 影响：该 worker 单线程自洽、暂无并发写者，实际风险低；但与 worktree 侧机制不一致。
- 建议：下轮顺手加同款旗标（两行），不单独立项。

## 5. 待验证假设

1. 修复后偶发 git 128 是否绝迹（需 CI 长期观察；本地三连跑全绿）。
2. `--no-optional-locks` 对 status 输出语义无影响（索引不刷新只是多做哈希比对）——已用既有 39 条 worktree/merge 用例回归。
3. 1440 等浏览器用例不受本轮影响（未触碰前端）。

## 6. 下轮三件事

1. 巡检 M12：`search_code` 与 `read_file` 围栏不对称（本轮唯一中危项）。
2. IR-20261202-14：github_bot 两处 status 补旗标（P3 顺手件）。
3. 巡检 M13：`_finish_plan` 的 confirm 异常未兜底（下下轮）。
