# Facta 内部评审 · 第二十七轮复核（2026-12-03，循环第二十六轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：L13 并发复现、L17 sid 核对、`tools/mcp_http.py` 通读。
> 证据：定向 `test_mcp.py` / `test_mcp_http.py` 26 passed；全量 1331 passed / 7 skipped；
> ruff / mypy 全绿（71 source files）。

## 1. 一句话结论

L13 两组并发脚本**未复现** Chroma 数据损坏，登记为已声明取舍（重复 embed 付费 + 先增后删窗口）；
L17 白名单真值源在 `SessionStore.path`，所有 HTTP 入口已过闸，登记；`mcp_http.py` 通读发现一处
**可证实的装配期崩溃**（畸形 `tools/list` 响应逃出 `except McpError`），已收口修复。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 畸形 MCP 服务器不再让整个应用起不来 | `_as_result_dict` + 装配层跳过 |
| UED / 交互 | 绿 | 单台失败保持「warning 跳过」的既有承诺 | `assemble_servers` 路径不变 |
| 研发 | 绿 | 响应形状收口单点（stdio/HTTP 共用） | `mcp_client._as_result_dict` |
| 架构 | 绿 | 未引入新锁/新抽象；L13 维持现状有实测依据 | 两组探针脚本结论 |
| 可靠性 / 安全 | 绿 | sid 注入面收窄到「本地写权限」级别 | `_ID_RE` + `_require_session` |
| 评测 / 可观测性 | 绿 | 无变化 | — |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 L13 Chroma/sync 无锁 | **登记（已声明取舍）** | 600 次并发读写 0 异常；并发 sync 收敛 |
| 巡检 L17 sid 白名单 | **登记（已声明取舍）** | `store.path` 白名单 + 路由层 400 |
| 巡检 L24 MCP 畸形响应 | **已修（新增条目）** | 4 条用例；装配层恢复「跳过不阻断」 |
| 既有 MCP 断言 | **未削弱** | 全量 1331 passed（净增 4 条） |

对账结论：**1 项修复（L24，新登记条目） / 2 项登记（L13/L17） / 0 回归**。

## 4. L13 复现明细（为何不加锁）

1. **纯 Chroma 并发**：双线程 ×300 轮交错 `upsert/get_all/query/delete/count`（chromadb 1.5.9）
   → 0 异常，516 行面单全部结构完好。
2. **并发 sync**：两线程各 100 轮 `sync_notes` + 第三线程持续增删笔记 → 向量库无异常，
   停写后一次同步即与磁盘指纹完全一致（收敛）。
3. **唯一复现异常**：`scan_notes` 的 glob→read 之间文件被外力删除 → `FileNotFoundError`；
   属读盘竞态，`/api/notes/sync` 已按 503 回执，单进程内无删除笔记入口（面板只有原子写保存）。
4. **不加锁的理由**：全局锁不解决第 3 类竞态；会把检索（worker 线程）与同步（HTTP 线程）串行化，
   收益为负。并发同步的代价是可能重复 embed（多花钱），已写入台账。

## 5. L17 核对明细（为何不改）

- 白名单真值源唯一：`memory/store.py::_ID_RE = ^\d{8}-\d{6}(-\d+)?$`，`store.path` 非法即 ValueError。
- `_require_session` 把 ValueError 转 400（不是 500），所有会话入口先过它。
- `ledger_path(sid)` 的 sid 只来自 store 产出或已校验参数；残余面是手改 `runs/*.json`，
  需要本地写权限，不构成提权。重复校验会造第二真值源，故不做。
- 既有 `test_path_rejects_illegal_id` 已覆盖 `../../etc/passwd`。

## 6. 新问题

L24（MCP 畸形响应）本轮发现并修复；其余 `mcp_http.py` 检查项（SSE 长连接、4xx 不摘牌、
DELETE 不带会话头）均为已声明取舍或理论风险，未造改动，详见规划文档 §4。

## 7. 下轮三件事

1. 巡检 L25（登记）：HTTP `close()` 的 DELETE 未带 `mcp-session-id`——规范偏差，
   服务端会话靠超时回收；确有必要再修。
2. 巡检 L26（登记）：4xx 置 healthy=True 导致持续 401 的服务器不会被摘牌（不冤杀的反面）。
3. 回归面收尾：确认 `docs/robustness-patrol.md` 模块覆盖表补注 `mcp_http.py` 已通读。
