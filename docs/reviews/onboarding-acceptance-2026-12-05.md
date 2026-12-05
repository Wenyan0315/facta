# 对外可用性第一批验收记录（2026-12-05）

规划：[plan-2026-12-05-product-onboarding.md](plan-2026-12-05-product-onboarding.md)
基线：`main` @ 19d6bbc（巡检已冻结）。本记录只覆盖 O1–O7 第一批。

## 1. 交付物

| ID | 交付物 | 状态 |
|---|---|---|
| O1 | `src/facta/doctor.py`；`python -m facta doctor` / `facta doctor` | 完成 |
| O2 | `scripts/start.sh`（venv、安装、`.env`、端口预检、mock/real、doctor） | 完成 |
| O3 | `docs/getting-started.md` | 完成 |
| O4 | `docs/configuration.md` | 完成 |
| O5 | `docs/troubleshooting.md` | 完成 |
| O6 | README 快速开始收敛到一键启动；测试数改为可复现命令；`.env.example` 补端口/数据根/MCP | 完成 |
| O7 | 本验收记录 | 完成 |

附带：`pyproject.toml` 新增 console script `facta` / `facta-server`。

## 2. 验收环境

- macOS（arm64），seatbelt 沙箱可用。
- 项目 venv：Python 3.14.7（doctor 如实标为「警告：CI 验证 3.12，3.13+ 未经验证」）。
- 干净树副本：`/tmp/facta-acceptance-20261205`，由 `git archive HEAD` 取出，
  再覆盖本次改动的 8 个文件/目录。**不是 `git clone`**，因为改动尚未提交。
- 合并后补跑真实 clone：见 3.6（PR #137 合并为 `3e673a6` 后执行）。

## 3. 验收结果

### 3.1 干净树 mock 路径（通过）

命令：

```bash
cd /tmp/facta-acceptance-20261205
bash scripts/start.sh --mock
```

实际结果：

- 自动创建 `.venv`（Python 3.14.7）。
- 自动执行 `pip install -e ".[web]"`，成功安装 22 个包，生成 `facta-2.0.0-0.editable`。
- 没有 `.env`，自动从 `.env.example` 创建并提示填 key。
- doctor 输出 13 项：9 项通过、1 项 Python 警告、1 项 RAG 依赖警告、1 项 CLI 默认 key 警告、1 项联网未配置（正常）；退出码 0。
- 服务启动在 `127.0.0.1:8000`。
- HTTP 探测：

```text
/        -> 200
/tasks   -> 200
/api/status -> 200
```

- `/api/status` 返回：

```json
{"version":"2.0.0","sandbox_level":"workspace-write","sandbox_backend":"seatbelt","approval_policy":"on-request"}
```

- 知识库同步：新增 15 篇；图谱同步：不变 15。数据目录可写，笔记 15 / 技能 4 / graph.json 存在。
- `Ctrl-C` 后服务干净退出（`Shutting down` → `Finished server process`）。
- console script 已生成：`.venv/bin/facta`、`.venv/bin/facta-server`。
  `FACTA_PROVIDER=mock FACTA_SERVER_PORT=8001 .venv/bin/facta doctor` 退出码 0。

### 3.2 缺 key 的 `--real` 路径（通过）

命令：

```bash
FACTA_PROVIDER=openai bash scripts/start.sh --real --no-install
```

实际结果：

```text
错误：FACTA_PROVIDER=openai 缺少 OPENAI_API_KEY，无法连接真实模型。
  1) 编辑 .env，填入 OPENAI_API_KEY
  2) 先看界面：bash scripts/start.sh --mock
```

退出码 2，无 traceback。`python -m facta.server` 本身未改，仍保持缺 key 诚实报错。

### 3.3 无 key 自动 mock + 显眼警告（通过）

命令：

```bash
FACTA_PROVIDER=openai bash scripts/start.sh --no-install
```

实际结果：脚本自动把 provider 切到 `mock`，启动前打印：

```text
!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
  警告：没有检测到 OPENAI_API_KEY（真实模型 key）
  本次以 mock 模式启动：界面完整，但模型回复是脚本化的。
  接真实模型：在 .env 填入 key，然后运行 bash scripts/start.sh --real
!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
```

随后正常启动并监听 8000；停止后干净退出。

### 3.4 doctor 单列 embedding / RAG（通过）

只配 LLM key 的等价场景（`FACTA_EMBED_PROVIDER=openai` 且无 `OPENAI_API_KEY`）：

```text
[警告] Embedding / RAG：openai：缺 OPENAI_API_KEY → 检索降级为词袋，仅影响检索质量，对话仍可用
        修复：在 .env 配 OPENAI_API_KEY 并执行 python -m pip install -e ".[rag]"
```

LLM key 同时缺失时（`FACTA_PROVIDER=openai`）：

```text
[失败] LLM key：Web（FACTA_PROVIDER）: openai；缺 OPENAI_API_KEY，Web 启动会直接报错；...
结果：1 项失败、1 项警告。
```

退出码 1。默认仓库配置（DeepSeek + SiliconFlow + chromadb）下 doctor 全通过，退出码 0。

### 3.5 端口冲突（通过）

用 Python socket 占用 8000 后：

```text
[失败] Web 端口：127.0.0.1:8000 不可用：[Errno 48] Address already in use
        修复：bash scripts/start.sh --port 8001，或设 FACTA_SERVER_PORT=8001
```

`bash scripts/start.sh --mock --no-install` 在启动前中止：

```text
错误：127.0.0.1:8000 不可用（[Errno 48] Address already in use）
  换端口：bash scripts/start.sh --port 8001
  或：FACTA_SERVER_PORT=8001 bash scripts/start.sh
```

退出码 1。

### 3.6 真实 `git clone` 复验（合并后，通过）

PR #137（`feat/onboarding-first-batch`）CI 全绿后 squash 合入 `main`，合并提交
`3e673a6`。随后用真实 clone 重跑验收记录最后一节：

```bash
rm -rf /tmp/facta-realclone-20261205
git clone --depth 1 git@github.com:Wenyan0315/facta.git /tmp/facta-realclone-20261205
cd /tmp/facta-realclone-20261205
git log --oneline -1        # 3e673a6 feat: 对外可用性第一批...
ls data/notes | wc -l       # 15
test -f .env || echo "no .env"
test -d .venv || echo "no .venv"
bash scripts/start.sh --mock
```

实际结果：

- clone 后确认：HEAD = `3e673a6`，15 篇演示笔记，无 `.env`、无 `.venv`。
- `start.sh` 自动创建 `.venv`（Python 3.14.7）并安装 `.[web]` 的 22 个包
  （openai 3.64.0、fastapi 0.165.1、uvicorn 0.55.0、starlette 1.10.0 等），构建
  editable wheel 成功。
- 自动从 `.env.example` 创建 `.env`。
- doctor：9 项通过、3 项警告（Python 3.14 未验证 / 未装 `[rag]` / CLI 默认 key 缺失），
  退出码 0；数据目录可写，笔记 15 / 技能 4 / graph.json 存在。
- 服务监听 `127.0.0.1:8000`；HTTP 探测：

```text
/        -> 200
/tasks   -> 200
/api/status -> 200
```

- `/api/status`：

```json
{"version":"2.0.0","sandbox_level":"workspace-write","sandbox_backend":"seatbelt","approval_policy":"on-request"}
```

- 知识库同步：新增 15 篇；图谱同步：不变 15、删除 1（HEAD 图谱里的陈旧条目）。
- `Ctrl-C` 后干净退出（`Shutting down` → `Finished server process`）。
- console scripts 已生成：`.venv/bin/facta`、`.venv/bin/facta-server`。
- 缺 key 路径：

```bash
bash scripts/start.sh --real --no-install
```

```text
依赖已就绪（跳过安装）。
错误：FACTA_PROVIDER=deepseek 缺少 DEEPSEEK_API_KEY，无法连接真实模型。
  1) 编辑 .env，填入 DEEPSEEK_API_KEY
  2) 先看界面：bash scripts/start.sh --mock
```

退出码 2，无 traceback。

结论：真实 clone 流程通过，无需修复。

### 3.7 静态检查与测试（通过）

```text
ruff check src/ evals/ tests/   -> All checks passed!
mypy                            -> Success: no issues found in 72 source files
python -m pytest -q             -> 1351 passed, 7 skipped, 2 warnings in 76.69s
```

README 已把「实测 1009」替换为可复现命令：

```bash
python -m pytest --collect-only -q | tail -n 1
```

当前输出：`1358 tests collected in 0.28s`（1358 = 1351 passed + 7 skipped）。

## 4. 验收中发现并修复的问题

1. `scripts/start.sh` 里 `$key_name`、`$provider` 紧贴中文标点时，bash 3.2 把多字节字符
   当成变量名的一部分，`set -u` 报 `key_name…: unbound variable`。
   已统一改成 `${key_name}` / `${provider}` / `${PYTHON}` 花括号写法，并重新验证缺 key 路径。

## 5. 未执行 / 已知边界

- **真实模型端到端**：未在验收中实际调用 DeepSeek/SiliconFlow，避免产生 token 费用；
  doctor 已确认当前 `.env` 的 key 与依赖就绪。真实对话/首次 embedding 费用需在有预算时复验。
- **干净树 `--with-rag`**：未在临时副本里再装 chromadb（下载量大）；项目 venv 已装，
  doctor 显示语义检索可用。用户按 `bash scripts/start.sh --real --with-rag` 时会安装。
- ~~**真实 `git clone`**：本次用 `git archive HEAD` + 覆盖改动模拟；提交后应重跑一次。~~
  已在合并后用真实 clone 复验，见 3.6，通过。
- **wheel 安装**：按第一批拍板不在范围内，仍放 P1。
- 未改动巡检已冻结的代码路径；`data/graph.json` 的既有未提交改动未被本批处理。

## 6. 复验命令（2026-12-05 已执行，见 3.6）

```bash
git clone https://github.com/Wenyan0315/facta.git /tmp/facta-clean
cd /tmp/facta-clean
bash scripts/start.sh --mock          # 应自动建环境并起在 8000
curl -fsS http://127.0.0.1:8000/api/status
bash scripts/start.sh --real --no-install   # 无 key 时应退出码 2 且无 traceback
```
