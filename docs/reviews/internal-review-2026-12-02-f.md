# Facta 内部评审 · 第九轮复核（2026-12-02，循环第八轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：M8 异常落 failed、M9 实测结论、Windows 不排期。
> 证据：全量 `pytest` 1271 passed / 7 skipped（一次通过；另两次出现下述偶发失败，见 IR-20261202-12）；ruff / mypy 通过。

## 1. 一句话结论

M8 已按拍板标 failed 而非回 pending，且异常原因进步骤 note；
M9 因本机无 bwrap、且真实暴露面只剩并发写秘密的窄窗口，按原则登记为已知限制，没有提前造复杂度。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 子 agent 异常不再让计划步骤永久「执行中」 | `spawn.py:_spawn_step` |
| UED / 交互 | 绿 | 回执给出异常类型与原因，父侧可直接判断 | 同上 |
| 研发 | 绿 | 1271 passed；M8 用例用 monkeypatch 稳定注入 RuntimeError | `test_spawn_step_unexpected_exception_marks_failed` |
| 架构 | 绿 | 落 failed 抽成 `_mark_step_failed`，与正常终态回写分开 | `spawn.py:365-372` |
| 可靠性 / 安全 | 绿 | M9 按证据登记；没有为理论窗口引入两段式枚举 | `docs/robustness-patrol.md` M9 段 |
| 评测 / 可观测性 | 绿 | M8/M9 台账均写明结论、依据与后续触发条件 | 同上 |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 M8 缺 try/finally | **已修** | `except Exception` → `_mark_step_failed`（failed + note），回执含 `RuntimeError` 与原因 |
| M8 语义选择：failed 而非 pending | 按拍板执行 | 异常意味着子 agent 状态不可信；待重试会把重复副作用风险带回 |
| 巡检 M9 遮蔽清单时点 | **登记为已知限制** | 本机仅 seatbelt（正则，不受影响）；无 bwrap/容器可实测；bwrap 无正则，两段式只能缩窗不能闭环 |
| Windows Job Object | **不排期** | 无真实 Windows 长任务需求；台账保留退化说明 |
| L 类 / eval CI / M4 / M5 终态 | 维持已登记 | 未重开 |

对账结论：**1 项修复 / 2 项证据性登记，0 回归**。

## 4. 新问题

### IR-20261202-12｜测试｜P3｜`test_b9_recovery_options_merge_direct_and_discard` 在全量运行时偶发 git 128

- 证据：连续两次全量运行在该用例的 `git commit -qm throw` 报 exit 128；单独运行该文件 16 passed，
  再跑全量又通过。失败点与本次 M8 改动无关（M8 不触碰 git/worktree）。
- 影响：CI 可能出现非确定性红；本地复现需要全量跑约 2 分钟。
- 建议：下轮单独排查——优先看是否有其它用例遗留 `.git/index.lock` 或改写 `GIT_*`/`HOME`，
  在用例里加 `-c core.hooksPath=/dev/null` 不解决问题根因，不应作为修复。

## 5. 待验证假设

1. IR-20261202-12 的真实根因（进程内残留状态 / 文件锁 / fd 耗尽）。
2. M9 的并发窗口在真实多任务并发下是否可触发（需要 Linux + bwrap + 并发任务）。
3. 子 agent 异常标 failed 后，用户手动 `update_plan_step` 改回 pending 重试是否安全（当前允许，靠人判断）。

## 6. 下轮三件事

1. 巡检 M10：`write_note` 不建父目录（台账原文；本节初稿误写成 `_require_confirm` cwd，已勘误——该函数不存在于代码库）。
2. IR-20261202-12：定位并修掉全量套件里的偶发 git 128。
3. 巡检 M11：截断提示与真实输出长度对齐（每轮一项）。
