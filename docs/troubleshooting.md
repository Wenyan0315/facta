# Facta 故障排查

先跑一遍自检，多数问题会直接指出原因和修复命令：

```bash
python -m facta doctor
```

每条按「现象 → 原因 → 命令 → 预期」组织。命令都假设你在仓库根目录。

## 1. 启动时报「启动失败：缺少 DEEPSEEK_API_KEY」

**现象**

```text
启动失败：缺少 DEEPSEEK_API_KEY —— 在项目根目录 .env（或当前 shell）填入 DEEPSEEK_API_KEY=sk-...；没有 key 也能先看：python -m facta demo（mock，不联网不花钱）；逐项自检：python -m facta doctor
```

退出码为 2，终端里不会出现 traceback。

**原因**：Web 默认供应商是 `deepseek`，没有 key 时 `assemble` 会诚实报错；
`python -m facta.server` 本身不会自动退到 mock。入口把这类配置问题收敛成
一句话（缺什么 / 去哪儿配 / mock 出口），只有真正的代码 bug 才保留 traceback。

**命令**

```bash
# 先确认到底缺哪个 key
python -m facta doctor

# 路线 A：先用 mock 看界面
bash scripts/start.sh --mock

# 路线 B：填 key 后用真实模型
cp .env.example .env
# 编辑 .env，填入 DEEPSEEK_API_KEY=...
bash scripts/start.sh --real
```

**预期**：doctor 的 `LLM key` 一项从「失败」变为「通过」；Web 能正常启动。

## 2. 对话正常，但检索明显变差（语义检索静默降级）

**现象**：问知识库里的概念，命中的却是字面相似的无关笔记；侧栏环境徽章显示「检索 词袋（降级）」。

**原因**：只配了 LLM key，没有配 embedding key 或没装 `[rag]`。检索会降级为词袋，
同时通过 `/api/status` 的 `rag_mode`/`rag_reason` 暴露给侧栏徽章，不阻断对话。

**命令**

```bash
python -m facta doctor
```

看 `Embedding / RAG` 一项。典型输出：

```text
[警告] Embedding / RAG：siliconflow：缺 SILICONFLOW_API_KEY → 检索降级为词袋，仅影响检索质量，对话仍可用
```

**修复**

```dotenv
SILICONFLOW_API_KEY=sk-...
```

```bash
python -m pip install -e ".[rag]"
bash scripts/start.sh --real --with-rag
```

**预期**：doctor 显示「语义检索可用」；重启后检索按语义相似度命中。

## 3. 端口 8000 被占用，服务起不来

**现象**

```text
ERROR: [Errno 48] error while attempting to bind on address ('127.0.0.1', 8000)
```

**原因**：8000 已被其他进程占用。Facta 只绑 `127.0.0.1`，不会自动换端口。

**命令**

```bash
# 看谁占了
lsof -nP -iTCP:8000 -sTCP:LISTEN

# 换端口启动
bash scripts/start.sh --port 8001
# 或
FACTA_SERVER_PORT=8001 python -m facta.server
```

**预期**：doctor 的 `Web 端口` 一项显示新端口可用；服务在新端口启动。

## 4. 首次启动看起来「卡住」了很久

**现象**：终端停在知识库/图谱同步日志，或 Web 起来后第一次提问很慢。

**原因**：首次真实模型启动会为 `data/notes` 生成 embedding，并抽取知识图谱，
需要调用模型，可能花几分钟并产生少量费用。之后是增量同步。

**命令**

```bash
# 先确认模型和 embedding 是否都已就绪
python -m facta doctor

# 不想等/不想花钱：先用 mock 看界面
bash scripts/start.sh --mock
```

**预期**：同步完成后日志出现「知识库同步：新增 N / 删除 N / 不变 N」与图谱同步统计；
后续启动笔记没改就不再重复花钱。

## 5. 不知道该用 CLI、Web 还是哪个地址

**原因**：项目同时提供 CLI 和 Web，Web 又有对话页与任务页。

**对照**

| 想做的事 | 入口 |
|---|---|
| 终端聊天 | `python -m facta mock`（或真实供应商） |
| 任务工作台（默认落地） | <http://127.0.0.1:8000/>（与 `/tasks` 同一份页面） |
| 委派新任务 | <http://127.0.0.1:8000/compose> |
| 网页快速问答 | <http://127.0.0.1:8000/chat> |
| 笔记 | <http://127.0.0.1:8000/notes> |
| 记忆 / 图谱 | <http://127.0.0.1:8000/memory>、<http://127.0.0.1:8000/graph> |

**预期**：Web 未启动时浏览器显示连接失败；先运行 `bash scripts/start.sh`。

## 6. 任务状态不动，像是卡死了

**现象**：任务详情的工具调用停在某个写入/终端操作，没有后续。

**原因**：可能正在等待审批。

- 带 `write` 授权的技能，第一次文件或笔记写入会等待任务级授权；
- `FACTA_APPROVAL_POLICY=untrusted` 时所有工具都要确认；
- 终端里的高危命令也会停确认。

**命令**

- Web：打开任务详情或 <http://127.0.0.1:8000/tasks>，处理待审批项。
- CLI：终端会直接询问；没有确认通道时会按拒绝处理。

**预期**：批准后任务继续；拒绝后模型收到拒绝理由并调整方案。

## 7. 委派任务返回 400 / 422

**现象**

```text
400 仓库路径不存在 / 不是 Git 仓库 / 分支不存在
422 未知 skill：'xxx'（可用技能：[...]）
```

**原因**：任务可绑定 Git 仓库和目标分支，路径或分支不合法会在创建时直接拒绝；
技能名必须等于 `data/skills/*.md` 的 H1/文件名。

**命令**

```bash
# 确认路径是 Git 仓库根
git -C /path/to/repo rev-parse --show-toplevel

# 确认分支存在
git -C /path/to/repo branch --list

# 列出可用技能（或打开 /api/skills）
curl -s http://127.0.0.1:8000/api/skills
```

**预期**：不填项目/仓库也能跑任务；填了就必须是合法 Git 仓库与已存在分支。

## 8. 不知道数据存在哪、不敢删也不敢备份

**原因**：默认数据根在仓库内 `data/`，但会话、向量库、任务、审计等是运行时数据，
笔记、技能、图谱是资产。

**命令**

```bash
python -m facta doctor          # 会打印实际数据根
ls data                         # notes / skills / graph.json 是资产
```

备份与重置的完整清单见 [configuration.md](configuration.md#4-数据布局)。

**预期**：能分清「可删的运行时目录」与「不可删的语料资产」；`FACTA_DATA_DIR`
可以把数据整体迁到仓库外。

## 9. 技能或 MCP 配错，服务直接起不来

**现象**

```text
ValueError: 技能文件缺 H1 标题行：...
ValueError: 技能名（H1='x'）与文件名 stem（'y'）不一致：...
ValueError: 未知分节 'xxx'（可用：...）：...
```

**原因**：技能文件格式严格，坏文件会让装配直接失败（宁可不启动，也不带残缺技能表）。
MCP 单台失败只警告，不会阻断启动。

**命令**

```bash
# 技能文件第一行必须是 "# <文件名去掉 .md>"
head -5 data/skills/*.md

# 用 doctor 确认数据根与技能数量
python -m facta doctor
```

**预期**：修好技能文件后服务正常启动；MCP 失败信息出现在启动日志的警告里，
可用服务器以 Web「MCP」页面为准。

## 10. `pip install` 后和源码运行行为不一样（wheel 安装）

**现象**：wheel 安装后数据根里没有笔记、技能为空，或静态页面 404。

**原因**：

- wheel **自带**随包示例笔记/技能（`facta.demo_data`）；`facta-server` 不会自动灌入，
  用 `facta demo` 把它们放进独立演示根（默认 `~/.facta/demo`）。正式数据根
  `~/.facta/data` 首次启动为空是正常状态，日志会显示「知识库/图谱同步跳过」。
- 静态页面已打进 wheel（`facta/server/static/`）；如果仍 404，多半是装了旧 wheel
  或从源码目录之外启动了错误环境。

**命令**

```bash
# 确认安装方式、数据根与语料数量
python -m facta doctor
ls ~/.facta/data            # wheel 默认；设了 FACTA_DATA_DIR 就看那个目录

# 重新安装本地 wheel（带 Web extras）
python -m pip install --force-reinstall "dist/facta-2.0.0-py3-none-any.whl[web]"
```

**预期**：doctor 显示「安装方式：wheel」「数据目录：~/.facta/data 可写」「演示语料：
笔记 0 / 技能 0…（正常）」；把笔记放进 `~/.facta/data/notes`、技能放进
`~/.facta/data/skills` 后重启即可看到。wheel 的 mock 启动与两个入口已在
2026-12-05 验收通过（见 [验收记录](reviews/onboarding-acceptance-2026-12-05.md) 第 7 节）。

## 11. `facta demo` 的问题

**端口被占用**

现象与第 3 节相同（`Address already in use`）。demo 只绑 `127.0.0.1`，不自动换端口：

```bash
python -m facta demo --port 8001
```

**缺 Web 依赖**

```text
缺少 Web 依赖：fastapi, uvicorn
```

demo 需要 `[web]`。源码安装用 `python -m pip install -e ".[web]"`；wheel 安装用
`python -m pip install "<你的 wheel 路径>[web]"`（PyPI 上还没有 `facta` 包），再重跑
`facta demo`。

**想重置演示内容**

```bash
python -m facta demo --reset
```

`--reset` 只用随包示例覆盖同名演示文件，不删除你自己放进演示根的内容；换一个全新的
演示根用 `--data-dir /tmp/facta-demo`。

**任务建不了沙箱**

演示工作区不是 Git 仓库，无技能的自由聊天任务在创建沙箱时会落 `blocked`。这是隔离
边界的一部分，不是故障。演示里请用技能任务（如 `demo-guide`）或普通只读对话；需要
真实沙箱时，改用正式工作区并绑定一个 Git 仓库。

**数据到底写在哪**

默认 `~/.facta/demo`。`FACTA_DATA_DIR`、`FACTA_USER_MEMORY`、`MCP_SERVERS` 和
`FACTA_AGENT_WORKSPACE` 都只在这个演示根内生效，不会碰 `~/.facta/data`、
`~/.facta/user.md` 或仓库里的个人 MCP 清单。演示子进程也不会使用仓库 `.env` 里的
联网/路由凭据（`BOCHA_API_KEY`、`TAVILY_API_KEY`、`JEV_API_KEY` 会先被置空），
所以联网搜索工具不会出现在演示菜单里。

## 附：Python 版本不对

**现象**：安装依赖失败，或启动时报语法/类型错误。

**原因**：要求 Python 3.11+；CI 验证的是 3.12，3.13+ 未经验证。

**命令**

```bash
python3 -V
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[web]"
```

**预期**：`facta doctor` 的 Python 一项显示「通过」。
