# ADR 119：`facta demo` 的隔离边界

- 状态：**已裁定**（2026-12-05）｜日期：2026-12-05
- 上游：[118](118-m4-host-and-release.md)（M4 对外可用性）、ADR 095（`FACTA_DATA_DIR`
  覆盖 = 全新数据根）、ADR 090（写围栏随数据根推导）

## 背景

`facta demo` 用一条命令把示例笔记/技能灌入独立数据根，再以 mock 模型启动 Web。
第一版只隔离了 `FACTA_DATA_DIR`：用户级记忆仍指向 `~/.facta/user.md`，个人 MCP
清单仍从仓库根加载，工具与 binding-none 任务沙箱仍锚真实仓库——演示进程会读到
正式数据，甚至把个人 MCP（可能带 key、带真实副作用）带进来。

## 决定

demo 子进程固定四个环境变量，全部指向演示数据根（默认 `~/.facta/demo`）：

| 变量 | demo 值 | 隔离的东西 |
|---|---|---|
| `FACTA_DATA_DIR` | `<data_dir>` | 笔记/技能/图谱/会话/向量库/审计 |
| `FACTA_USER_MEMORY` | `<data_dir>/user.md` | 跨项目用户记忆 |
| `MCP_SERVERS` | `<data_dir>/mcp_servers.json` | 个人 MCP 清单（demo 写入空 `servers` 列表） |
| `FACTA_AGENT_WORKSPACE` | `<data_dir>` | file/terminal 工具锚点 + binding-none 任务沙箱默认仓库 |

`WORKSPACE_ROOT` 本身不改：数据根、写围栏、MCP 子进程 cwd 的「仓库」语义保持原样；
`FACTA_AGENT_WORKSPACE` 只替换 agent 工具与 binding-none 沙箱的默认根
（[paths.py](../../src/facta/paths.py) 的 `AGENT_WORKSPACE`，worktree 的
`default_repo_root()` 每次调用重读 env）。不设该变量时行为与旧版逐字节一致。

补充（2026-12-05 外部评审 ER-06/07）：子进程启动前把 `BOCHA_API_KEY` /
`TAVILY_API_KEY` / `JEV_API_KEY` 置空（空值不会被 `load_dotenv` 覆盖），联网工具与
Jev 路由因此不会进演示菜单；交互式技能 Run 省略 `repo_root` 时改走
`default_repo_root()`，与任务路径同锚，不再硬回落真实 `WORKSPACE_ROOT`。

演示工作区**不做 `git init`**。因此无技能的自由聊天任务会在创建沙箱时落 `blocked`；
demo 明确只支持技能任务（技能任务不套沙箱）与普通只读对话。这是隔离的代价，
写进 README/configuration/troubleshooting。

## 后果

- 演示不再读写正式数据、用户记忆或个人 MCP。
- demo 不产生 token 费用（mock 模型），也不依赖真实 Git 仓库。
- 想用真实沙箱时，改用正式工作区并绑定 Git 仓库；demo 不模拟这一能力。
