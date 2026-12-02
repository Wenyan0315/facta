# Facta 内部评审 · 第八轮复核（2026-12-02，循环第七轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：M7 进程组超时、IR-20261202-08 空文本提示。
> 证据：全量 `pytest` 1270 passed / 7 skipped；ruff / mypy 通过；Chromium 用例未受本次改动影响。

## 1. 一句话结论

M7 已在 POSIX 上整组杀并补了孙进程用例；同时发现并修掉了它带来的副作用——
独立进程组收不到终端 Ctrl-C，用户中断时会留下后台命令。
M8 按「中危每轮一项」留到下一轮，没有夹带。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 超时提示不变；空文本回可自纠提示，模型知道下一步做什么 | `todo.py:add/update` |
| UED / 交互 | 绿 | 提示语给出具体动作（补一句内容 / 用 delete_todo），不再是一句「工具执行失败」 | `test_empty_text_tool_reply_is_self_correctable` |
| 研发 | 绿 | 1270 passed；超时/中断两条清理路径共用 `_kill_group` | `terminal.py:254-265,282-296` |
| 架构 | 绿 | 杀进程组收在一个小函数里，不散落在分支里 | 同上 |
| 可靠性 / 安全 | 绿 | 超时与 Ctrl-C 都不再留孙进程；Windows 退化如实登记 | `test_run_command_timeout_kills_grandchildren` |
| 评测 / 可观测性 | 绿 | 台账 M7 段写清修复方式、平台差异与用例名 | `docs/robustness-patrol.md` M7 |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 M7 超时只杀直接子进程 | **已修（POSIX）** | `Popen` + `communicate(timeout)` + `start_new_session` + `killpg(SIGKILL)`；孙进程用例通过 |
| M7 副作用：Ctrl-C 不再进子进程组 | **已修** | `except KeyboardInterrupt` 分支整组杀掉后重抛；与超时分支共用 `_kill_group` |
| IR-20261202-08 空文本「工具执行失败」 | **已修** | add/update 前置判空返回可自纠提示（update 附 `delete_todo` 指引）；用例断言不含「工具执行失败」 |
| 巡检 M8 `_spawn_step` 缺 try/finally | **未动（按每轮一项）** | 第八批规划第 3 项，留待下轮 |
| L 类 / eval CI / M4 / M5 终态可变 | 维持已登记状态 | 前几轮拍板与台账未变 |

对账结论：**3 项修复 / 0 项夹带，0 回归**。

## 4. 新问题

### IR-20261202-10｜可靠性｜P3｜Windows 无进程组语义，孙进程仍可能残留

- 证据：`_run_command` 的 `start_new_session` 仅 POSIX；Windows 分支退化为 `proc.kill()`。
- 影响：Windows 上 `sh`/`cmd` 拉起的后台进程在超时后仍可能活着；按拍板只做 POSIX 用例、不引入 Job Object。
- 建议：保持现状并在台账写明；如果将来正式支持 Windows 长任务，再评估 Job Object。

### IR-20261202-11｜测试｜P3｜Ctrl-C 清理路径没有自动化用例

- 证据：`KeyboardInterrupt` 分支靠代码阅读保证，单测难以稳定注入信号。
- 影响：可接受；若有人删掉该分支，现有用例不会红。
- 建议：不为此引入信号注入脚手架；在评审与台账留痕，人工改动 `_run_command` 时复核该分支。

## 5. 待验证假设

1. 超时后 `communicate(timeout=5)` 仍不返回的极端场景（孙进程忽略 SIGKILL 的 D 状态）——当前放弃等待直接返回，属实。
2. 沙箱 argv 形式 + `start_new_session` 同时开启时，seatbelt 是否对进程组有额外约束（本地未开沙箱验证）。
3. 空文本提示是否真的能引导模型自纠（需要一次真实任务里模型传空串的样本）。

## 6. 下轮三件事

1. 巡检 M8：`_spawn_step` 补 try/finally，异常时把步骤回滚到 pending 或标 failed。
2. 巡检 M9：sandbox 遮蔽清单在 wrap 时枚举，评估「命令执行期间新建 .env」能否实测复现。
3. IR-20261202-10 维持登记，不排开发。
