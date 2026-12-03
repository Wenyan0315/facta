# Facta 内部评审 · 第二十六轮复核（2026-12-03，循环第二十五轮收尾）

> 角色：`data/skills/internal-review.md`。复核对象：L9 diff 清空措辞、L11 数值区间校验、L12 重名策略核对。
> 证据：定向 `test_files.py` / `test_schema_validation.py` 40 passed；全量 1327 passed / 7 skipped；
> ruff / mypy 全绿（71 source files）。

## 1. 一句话结论

L9 把「清空」从「少 N 行」的误导性表述里拆出来；L11 给 `integer`/`number` 补上
schema 声明的 `minimum`/`maximum` 闸（服务 MCP 透传 schema）；L12 经核对**无生产风险**，
登记为已知取舍——内置无重名、MCP 撞名整台跳过、`register` 覆盖语义被 skills 依赖。

## 2. 健康度

| 维度 | 状态 | 理由 | 最强证据 |
| --- | --- | --- | --- |
| 产品 | 绿 | 清空文件时模型/用户看到的是「已清空」而非行数差 | L9 用例 |
| UED / 交互 | 绿 | 三处提示语与真实语义对齐 | `_overwrite_notes` |
| 研发 | 绿 | 区间闸与类型闸拆成两个单职责函数，分支预算未破 | `_type_error` / `_range_violation` |
| 架构 | 绿 | 校验仍只有 registry 单一收口，未向工具函数扩散 | `registry.py` |
| 可靠性 / 安全 | 绿 | MCP 越界参数在执行前被拦，不再直通外部进程 | L11 用例 |
| 评测 / 可观测性 | 绿 | 无变化 | — |

## 3. 对账

| 条目 | 状态 | 证据 |
| --- | --- | --- |
| 巡检 L9 diff 清空误述 | **已修** | 空/纯空白输出「已清空全部内容」；1 条用例 |
| 巡检 L11 integer 边界 | **已修** | `_range_violation` 闭区间；5 条用例 |
| 巡检 L12 register 静默覆盖 | **登记（已知取舍）** | 内置无重名用例 + MCP 撞名抛错路径 |
| 既有 products/files 断言 | **未削弱** | 全量 1327 passed（净增 7 条） |

对账结论：**2 项修复（L9/L11） / 1 项登记（L12） / 0 回归**。

### L12 核对明细（谁生效 / 有无真实相撞路径）

1. **内置注册链无重名**：time 1 + notes 5 + files 4 + terminal 1 + web 2 + todo 5 + graph 2
   + history 2 + plan 3 + spawn 3，名字两两不同；`test_builtin_tool_names_do_not_collide`
   用记录型 registry 在注册期抓重名，未来新增工具若撞名会直接红。
2. **MCP 侧三重隔离**：前缀默认 `mcp__`；per-server 默认 `{name}__`（配置空串由 `or` 回退）；
   `register_mcp_tools` 注册前检查 `registry.names()`，撞名抛 `McpError`；
   `assemble_servers` 捕获后 **关闭客户端、整台服务器跳过、warning 留痕**。
   即：同名时内置赢，MCP 服务器不上菜单，不存在「后到者静默顶掉内置」。
3. **覆盖语义不能删**：`skills.py:201-205` 用 `replace(tool, needs_confirmation=...)`
   重注册同名 `write_note` / `write_file`，依赖「后者覆盖」；启动期报错会打断该路径。
   故保留语义、用测试锁定内置侧无重名，是成本最低的正确解。

## 4. 新问题

无新增可落代码事实的问题。

## 5. 待验证假设

1. L13（Chroma 与 sync 无并发保护）：并发同步样本尚未取得，暂按观察项。
2. L17（sid 白名单）：未构成已证实缺陷，需核对是否会拼进文件路径。
3. `mcp_http.py`（streamable HTTP 传输）是 tools 层唯一未完整通读的实现文件。

## 6. 下轮三件事

1. 巡检 L13：构造并发同步/写入样本；可复现则修，不可复现则登记为已声明取舍。
2. 巡检 L17：核对 sid 是否参与文件路径拼接；无风险登记，有风险补白名单。
3. 巡检修补：通读 `tools/mcp_http.py`，可证实缺陷修，其余登记。
