# 贡献指南 / Contributing

这是一个个人项目，欢迎 issue 与 PR。合入条件不看人情看证据：**CI 全绿 + PR 描述三件套**。
本文只写「怎么做」，设计与理由在 ADR 里，使用与配置在 README 与其他 docs 里——不重复正文。

## 先读三处

- [README](README.md) 的快速开始 / 零配置演示：怎么把它跑起来。
- [ADR 120](docs/decisions/120-product-flow-in-dev-loop.md)：研发 loop 与 PR 门槛的裁定（本文的依据）。
- [ISSUE_LEDGER.md](ISSUE_LEDGER.md)：在册问题与再评估条件。动手前先看要改的东西有没有登记。

## 1. 环境

```bash
python -m pip install -e ".[dev,rag,web]"
python -m playwright install chromium   # 只有浏览器冒烟需要
python -m facta doctor                  # 环境自检
bash scripts/start.sh --mock            # 无 API key 起服务
```

配置项与数据布局见 [docs/configuration.md](docs/configuration.md)，常见故障见
[docs/troubleshooting.md](docs/troubleshooting.md)。

## 2. 本地必跑

```bash
python -m pytest
ruff check src/ evals/ tests/
mypy
```

只改文档时至少跑 `python -m pytest -q tests/test_docs_adr_index.py`（ADR 计数 / 索引 /
模板路径的契约，改 README 计数或加 ADR 都会碰到它）。

覆盖率是门禁：口径是**行覆盖率**（未开 `--branch`），阈值在
[pyproject.toml](pyproject.toml) 的 `[tool.coverage.report]`，取数与「只升不降」的提档规则
也写在同一处。

## 3. 测试纪律（CI 有闸，写了就红）

- 测试不写仓库 `data/`、不改动 git 工作区或 worktree 登记——CI 在前后各拍一次快照做比对。
- 持久状态用 tmp 目录 + `monkeypatch` 隔离；范式见
  [tests/conftest.py](tests/conftest.py) 与 [tests/test_app.py](tests/test_app.py) 的 autouse fixture。
- 本地出现疑似「环境性失败」（macOS / 新 Python 版本）：先在同一份 `origin/main` 上复现，
  再判断是不是自己的改动引入的。

## 4. PR 描述：四问 + 视角自检

- **四问**：改了什么 / 为什么改 / 怎么验 / 坏了怎么回滚。
- **视角自检六行**：PD / UED / 架构师 / 开发 / 测试 / PMO，每行写「这次有没有人看 + 证据在哪」；
  标「否」必须写不适用理由，不能留空。
- **PRD 行**：用户可见面有变化就附 [PRD 模板](docs/templates/prd.md) 的产物；纯内部或 CI
  改动写「不适用（理由）」。
- 模板：[docs/templates/pr-review.md](docs/templates/pr-review.md)。提交前自检：

```bash
python scripts/check_pr_body.py --body-file /tmp/pr-body.md
```

## 5. 提交信息

- 前缀固定：`feat` / `fix` / `test` / `ci` / `docs` / `perf`。
- 一行中文说清「做了什么、结果如何」，不加句末句号；需要解释「为什么」时正文写，
  设计取舍放 ADR 或 PR 描述。
- 一个 commit / 一个 PR 一件事：能独立合并、能独立回滚；行为改动不与重构混在一起。

## 6. 安全与数据

- 漏洞不公开讨论：走 [SECURITY.md](SECURITY.md) 的私下披露渠道。
- 不提交 `.env`、API key 或个人数据根；测试不得读写真实 `~/.facta` 下的用户记忆。

## 7. 设计与历史在哪

- 架构决策：[docs/decisions/](docs/decisions/)（编号即时间序，README 与
  [docs/architecture.md](docs/architecture.md) 是索引）。
- 评审与规划轮次：[docs/reviews/](docs/reviews/)。
- 在册问题：[ISSUE_LEDGER.md](ISSUE_LEDGER.md)。
