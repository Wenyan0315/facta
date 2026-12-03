# Facta 内部评审 · 第二十九轮复核（2026-12-03，循环第二十九轮）

> 角色：`data/skills/internal-review.md`。复核对象：web.py / graph.py / worktree.py 通读，
> checkpoint.py 后半（heal 逐分支）。
> 证据：全量 1341 passed / 7 skipped；ruff / mypy 全绿（71 source files）。

## 1. 一句话结论

四个文件通读完成，修掉 6 处可证实缺陷（图谱邻接索引重复、fetch_web 重定向 SSRF、
web_search 空 query、Provider 响应结构异常、discard 分支删除静默、read_ledger 非对象行崩溃），
登记 5 项理论风险；heal 的逐分支语义核对无错，worktree 主体未见新缺陷。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 图谱查询不再报重/报幽灵边；联网抓取堵住重定向 SSRF | 3 + 1 条新用例 |
| UED / 交互 | 绿 | 错误串更可自纠（空 query / 畸形响应不再抛裸 AttributeError） | 4 条新用例 |
| 研发 | 绿 | 改动集中在数据层与工具边界，正常路径零行为差 | 全量 1341 passed |
| 架构 | 绿 | 重定向栅栏复用 `_assert_public_http_url`（单一判据）；邻接索引维持单一不变式 | 同源判据 |
| 可靠性 / 安全 | 绿 | SSRF 绕过、幽灵边、启动恢复崩溃三条实际风险收口 | `test_fetch_web_rejects_private_redirect_target` 等 |
| 评测 / 可观测性 | 绿 | 无变化 | — |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| W1 图谱邻接索引重复 / 删后幽灵边 | **已修** | 3 条 `test_graph.py` 用例 |
| W2 fetch_web 重定向绕过私网栅栏 | **已修** | `test_fetch_web_rejects_private_redirect_target` |
| W3 web_search 空 query 白花调用 | **已修** | `test_web_search_blank_query_short_circuits` |
| W4 Provider 响应结构异常 | **已修** | Tavily / Bocha / 渲染 3 条用例 |
| W5 discard_worktree 分支删除静默 | **已修** | `test_discard_reports_branch_delete_failure` |
| W6 read_ledger 非对象行崩溃 | **已修** | `test_read_ledger_skips_valid_json_non_object_lines` |
| W7–W11 理论风险 | **登记** | 台账「六」写明改判证据 |
| heal 逐分支语义 | **核对无错** | 幂等/只读重做、非幂等先核验、tool=None 安全 |
| 既有断言 | **未削弱** | 全量 1341 passed（净增 9 条） |

对账结论：**6 项修复 / 5 项登记 / 1 项核对通过 / 0 回归**。

## 4. 重点结论

- **图谱**：`add_edge` 注释承诺「同 key 幂等覆盖」，但 `_adj` 无条件 append——同篇重复边会让
  `neighbors` 报重、`overview` 度数虚高；`merge_note` 的 remove→重放会让旧邻接条目残留，
  `query_graph` 报出已失效关系。修复后邻接索引维持「每 edge 每端点一份」的不变式（自环也只一份）。
- **联网**：初始 URL 过栅栏 ≠ 重定向终点安全；httpx 的 request 钩子在重定向循环内逐跳触发，
  用它把终点也纳入同一判据，属最小改动。
- **heal**：逐分支核对结果为「正确」——有结果回注不重跑；已发起按只读/幂等分档；非幂等要求先核验；
  无发起记录仍提示核验；`tool is None` 重做只会得到「工具不存在」，无副作用。
- **hops**：`query_graph` 的跳数是内部常量，模型参数不可达，不存在超大 hops 入口。

## 5. 新问题

无新增待拍板项。W7–W11 均无运行证据，按既定口径登记不改。

## 6. 下轮三件事

1. 巡检修补：`memory/learned.py` + `title.py` 完整通读（覆盖表剩余缺口）。
2. 巡检修补：`memory/consolidate.py` 完整通读（同上）。
3. 台账「五」的测试缺口：test_plan.py（45KB）/ test_compressor.py / test_learned.py 核对。

> 口径：只修可证实缺陷；理论风险登记。不为了「读完」造改动。
