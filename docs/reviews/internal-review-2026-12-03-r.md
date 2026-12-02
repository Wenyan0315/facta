# Facta 内部评审 · 第二十一轮复核（2026-12-03，循环第二十轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：L1 缓存深拷贝、L3 审计坏行、L19 凭据前置校验，
> 外加 bot 延迟事件按跳过收场。
> 证据：`tests/test_cache.py` / `test_audit.py` / `test_github_bot.py` 28 passed；全量 1310 passed / 7 skipped；
> L1 修复前复现「改动命中结果污染缓存」；ruff / mypy 全绿。

## 1. 一句话结论

L1 先复现再修——新增 `_copy_cached` 只深拷贝 `tool_calls`（精确档命中/入库、语义档命中、两处伪流 chunk 全覆盖），
不整体 deepcopy；L3 逐行容错，坏行留 warning 后跳过；L19 入口前置校验 token；
另外把「延迟派发撞上已关闭 PR / 已删分支」的 bot 失败改为安静跳过（返回 0），不再每次合并留一条红。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 缓存不再被调用方污染；审计坏行不拖垮整读；bot 过期事件不再染红 | 5 条新用例 |
| UED / 交互 | 绿 | 跳过时打印原因（PR 状态 / checkout 失败），不是静默 | `run_review_pr` 分支 |
| 研发 | 绿 | L1 先复现后改；坏行不可逆边界如实登记而非过度承诺 | 台账 L3 |
| 架构 | 绿 | 缓存副本口径单点（`_copy_cached`）；bot 跳过判定在任务入口 | `gateway.py`；`worker.py` |
| 可靠性 / 安全 | 绿 | 缺 token 不再等到首个 gh 才炸；审计读取不再全有或全无 | L19/L3 用例 |
| 评测 / 可观测性 | 绿 | 坏行 warning 带文件名与行号，可定位 | `audit.read` |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 L1 缓存浅拷贝 | **先复现 → 已修** | 改动命中结果后二次命中被污染；修后参数保持原值 |
| 巡检 L3 审计坏行 | **已修** | 坏行跳过 + warning；其余记录完整返回 |
| 巡检 L19 缺凭据 | **已修** | `main()` 前置校验，缺失输出提示并返回 2 |
| 额外：bot 延迟事件红 | **已修真** | PR 非 open 或 checkout 失败 → 打印原因并返回 0；两条用例 |
| 既有 cache/audit/bot 断言 | **未削弱** | 全量 1310 passed，新增 5 条 |

对账结论：**3 项修复（L1/L3/L19） + 1 项运维收口（bot 跳过） / 0 回归**。

## 4. 新问题

暂无新增可落代码事实的问题。

## 5. 待验证假设

1. L4（`todos._save` 固定 `.tmp` 名）：与 H10 修过的 `TaskStore.save` 同类，跨进程并发是否正确性风险需确认。
2. L6（`load_session` 顶层非 dict/list）：损坏文件是否会让 `list_metas` 整表失败。
3. L20（`_stage_whitelist` 路径解析）：引号/非 ASCII/rename 路径的真实 `git status --porcelain` 样本。

## 6. 下轮三件事

1. 巡检 L4：tmp 名改每写唯一 + `finally` 清理（复用 H10 同款修法），补并发用例。
2. 巡检 L6：`load_session` 顶层类型校验，坏文件转为可读错误而不是 AttributeError。
3. 巡检 L20：改 `--porcelain -z` 解析，锁住引号/非 ASCII/rename 三种路径。
