# src/facta 全仓健壮性巡检报告（2026-11-01）

巡检范围：src/facta 八个子包（core / memory / tools / knowledge / orchestrator / server / github_bot / evalkit）+ 顶层四个文件（review.py / paths.py / cli.py / __main__.py），并交叉核对 tests/ 下对应测试。

判据：只收录能落到具体代码事实（文件、行号/函数、触发条件、预期 vs 实际偏差）的问题。未经代码事实支撑的疑点不收。**本报告全部结论来自静态代码阅读，未运行测试复现**；标注明细见各条「证据强度」。

---

## 一、高危问题

### H1. `RobustLLM.generate_stream` 调用方提前停止消费时，记账与熔断复位被跳过
- 位置：`src/facta/core/gateway.py`，`RobustLLM.generate_stream`
- 触发：流式调用已 yield 出第一块后，调用方 close() / 抛 GeneratorExit / 未消费完就发起下一次请求，生成器停在 yield 处。
- 预期 vs 实际：预期每次成功调用都留账；实际尾部 `record_llm` / `_on_success` 不执行，成功调用既不计成功也不复位熔断计数，`call_ledger` 也丢记录。
- 证据强度：生成器语义级可证实，未跑测试。
- **已复现并修（2026-12-03，循环第十九轮）**：复现——消费首块后 `close()`，`llm_calls` 仍为 0。修法：成功落账抽成
  `_record_pump_success`，`_pump_locked` 增加 `except GeneratorExit`——按已见 usage 记一次成功账 + 复位熔断后原样上抛；
  正常耗尽与提前 close 共用同一口径（账本恒等式不再漂移）。
  `tests/test_telemetry.py::test_stream_early_close_still_records_success_accounting` 覆盖。

### H2. 首块 `StopIteration` 破坏 PEP 479 语义，空流按可重试失败处理
- 位置：`src/facta/core/gateway.py`，`RobustLLM.generate_stream`（读首块的 `next(stream)` 处）
- 触发：空流，或候选 `generate_stream` 在 yield 之前抛 StopIteration。
- 预期 vs 实际：预期失败统一以显式异常上抛；实际 StopIteration 被 `except Exception` 捕获、因无 status_code 被判可重试，最终 `raise error` 越过生成器边界会被转成 RuntimeError 或被外层 for 当作正常结束静默吞掉。
- **已复现并修（2026-12-03，循环第二十轮）**：两种形态都复现——空流（生成器首块前 return）被 `except Exception` 判可重试、
  重试到上限；生成器体内抛 StopIteration 被 PEP 479 转成 `RuntimeError("generator raised StopIteration")` 后同样重试。
  修法：新增 `_is_empty_stream`（真 StopIteration，或 cause/context 为 StopIteration 的 RuntimeError），首块失败时统一转成
  显式 RuntimeError 且**不进重试路径**；FallbackLLM 的候选失败信息也写「空流（首块前即结束）」。
  用例：`test_robust_stream_empty_is_explicit_and_not_retried[empty|pep479]`、`test_fallback_names_empty_stream_candidates`；
  H1 的 `GeneratorExit` 分支用例同时保持通过。

### H3. `setup`：MCP 子进程只在成功路径关闭（github_bot）
- 位置：`src/facta/github_bot/worker.py`，`run_fix_issue` / `run_review_pr`
- 触发：`run_turn` 抛异常、`result != COMPLETED` 提前 return、`_verify_ci_trio` / `_stage_whitelist` / `gh pr create` 任一失败、以及 `DRY_RUN` 提前 return。
- 预期 vs 实际：预期与 `__main__.py`「无论正常退出还是异常崩掉都关掉所有工具服务器—不留孤儿进程」一致；实际这些分支都不遍历 `ctx.mcp_clients` 调 `close()`，留下孤儿子进程。
- **已修（2026-12-03，循环第十九轮）**：抽出 `_close_mcp`（逐个 client 兜异常），`run_fix_issue`/`run_review_pr` 把 assemble 之后的主体
  收进 `_fix_issue_after_assemble`/`_review_pr_after_assemble`，外层 `try/finally` 统一关闭——`run_turn` 异常、未完成早退、
  DRY_RUN 早退、无改动/白名单空早退全部覆盖。
  `tests/test_github_bot.py` 三条用例：fix 异常、fix 早退、review 异常。

### H4. 同步端点 `?timeout=` 无上限，可打满线程池致服务假死
- 位置：`src/facta/server/app.py:706`（Query 只校验 `gt=0`）、`app.py:743`（`run._settle_done.wait(timeout=timeout)`，未传时 `timeout=None`）
- 触发：外部自动化/脚本漏传 timeout 并发多次调用普通同步端点。
- 预期 vs 实际：预期有上限或默认超时；实际无限阻塞占用 FastAPI 默认线程池 worker，池满后其它 GET 全部排队。
- 测试：`test_app.py:173` 覆盖到期返回 timed_out、`:195` 覆盖 timeout≤0 → 422；「未传 timeout 无限阻塞」与「缺上限」无测试。
- 已修（2026-11-30，IR-20261130-03）：缺省 900s、硬上限 1800s，超限 422 且先于落盘；`tests/test_app.py::test_sync_run_wait_budget_is_bounded` 覆盖默认值与上限。

### H5. `resume_task` 缺幂等/准入门，可并起两个 worker
- 位置：`src/facta/server/app.py:1057–1077`（状态检查与置 QUEUED 之间无锁，`:1058–1062`）
- 触发：同一任务短时间内两次 resume（双击 / 客户端重试），或任务处于 queued 且 worker 尚未起 Run 的窗口。
- 预期 vs 实际：预期每会话单 in-flight；实际两个 `_task_worker` 同时推进同一 `Task` 与同一 session，`run_ids/billing/continuations` 互相覆盖，后一个被 `create_if_idle` 拒绝后秒级空转重试，撞全局上限后落 blocked。
- 测试：无并发 resume 用例；`test_app.py:1151` 只覆盖终态任务拒 resume。
- 已修（2026-11-30，IR-20261130-04）：resume 的状态检查与置 queued 收进 `tasks.sched_lock`，并发只入队一次，第二个请求 409（不再静默覆盖补充说明）；`tests/test_queue.py::test_concurrent_resume_queues_only_once` 覆盖。

### H6. 黑名单真值源在 files 与 sandbox 两处消费语义不一致（围栏声明与执行脱节）
- 位置：`src/facta/paths.py:116–125`（`BLACKLIST_DIRS` 含 `WORKTREES_DIR`）；`src/facta/tools/files.py:68`（`rel == banned or rel.startswith(banned + "/")` 相对比较）；`src/facta/tools/sandbox.py:158–160`（`root / d`，d 为绝对路径时 pathlib 直接返回 d）
- 触发：`FACTA_DATA_DIR` 迁出 workspace 后，围栏条目变为绝对路径，`rel.startswith("/abs/...")` 永不命中 —— files 侧黑名单空转；sandbox 侧则按绝对路径正常生效。
- 预期 vs 实际：同一份黑名单在两个消费方语义不同，声明的封锁在执行层落空。
- **已结案（2026-12-01，IR-20261201-06；2026-12-03 复核注记）**：`files.py` 的 `_blocked_reason` 已对绝对条目做
  `relative_to(root)` 归一后比较，读（`_resolve_in_workspace`）与搜（`_iter_searchable_text`）共用同一判定；
  条目在 root 外时 files 本就不可达，交给沙箱侧处理——两侧语义已按「同一真实目标」对齐。
  **本次巡检 H6 与 IR-20261201-06 是同一问题的残留台账**，不重复修复；补回归用例
  `tests/test_files.py::test_blocked_reason_normalizes_absolute_blacklist_entries` 锁住「绝对条目 + root 内」的原始空转场景。

### H7. `KnowledgeBase.search` 对空/空白 query 不短路
- 位置：`src/facta/knowledge/knowledge_base.py:225-226`（直接 `self.embedder.embed([query])[0]`）
- 触发：`query=""` 或纯空白，经 `tools/notes.py:277` 与 `:315` 的 `ctx.kb.search(query, top_k=3)` 生产链路可达。
- 预期 vs 实际：预期零成本返回空列表；实际对真实语义 embedder 发起一次网络 embedding 调用（费用 + 延迟，可能以 API 报错收场）。
- 测试：test_sync / test_graph / test_vector_store 均无空 query 用例。
- 已修（2026-12-01，IR-20261201-13）：空/空白 query 直接返回空列表，不发起 embedding；`tests/test_sync.py::test_search_short_circuits_blank_query` 覆盖。

### H8. `plan.py` 的 `update_step` 不校验状态迁移
- 位置：`src/facta/memory/plan.py`（约 168–195 行）
- 触发：步骤当前为 pending 时传入非终态值，或由 in_progress 回退到 pending。
- 预期 vs 实际：预期只允许 pending→in_progress→终态、终态不可回退；实际只校验「旧是终态则拒」「新是终态需带 note」，非终态之间的迁移不受约束，可反复改。
- 证据强度：test_plan.py（45KB）本轮未读，是否已有测试锁定未确认。
- 已修（2026-12-01，IR-20261201-07）：拒绝 `in_progress → pending`；`tests/test_plan.py::test_in_progress_cannot_revert_to_pending` 覆盖。

### H9. `__main__.py` 会话 create/load 顺序疑点【待证实，不计入已证实清单】
- 位置：`src/facta/__main__.py:62`、`:94`
- 说明：子 agent 提出 `ctx.store.latest() or ctx.store.create(Session())` 可能使 heal/settle 作用在未落盘的空会话上，但未能读完 `memory/store.py` 的 latest/create/load 实现，按纪律保留为待证实疑点，供后续复核。
- **已关闭（2026-12-01）**：不成立。`SessionStore.create` 内部 `save_session` 立即落盘（`memory/store.py:324-331`），
  `latest()` 只返回 `list_metas()` 里已有文件（`:353-356`），随后 `load()` 读的就是刚写的文件；
  不落盘的空会话无从产生，heal/settle 作用对象一定已落盘。

### H10. 任务 worker 收口窗口内可被起第二个 worker（同一 Task 双线程抢沙箱）
- 位置：`src/facta/server/app.py` 的 `_task_worker` / `_maybe_start_queued`；`src/facta/orchestrator/task.py` 的 `TaskStore`。
- 触发：worker 已由 `_task_verdict` 落 `waiting-steer`（状态对外可见），但线程还在 `finally` 里跑 `_task_sandbox_closeout`；
  此时用户对同一任务发起 `POST /api/tasks/{id}/subtasks/{sid}/resume`（或 `retry`，或普通 resume），
  端点把任务改回 `queued` 并调调度，调度只看 `status` → 起第二个 worker。
- 预期 vs 实际：预期同一任务同时只有一个 worker（ADR 117 §1「防双起」）。
  实际第二个 worker 进 `_ensure_task_worktree` 时撞上第一个 worker 正在丢弃的 worktree，
  被 `_sandbox_owned` 判归属冲突 → 任务误落 `blocked`；第一只 worker 随后按自己的旧判定收口，
  `recovery_request` 无人消费，子任务永远停在 `interrupted`。
- 证据强度：进程内外实测。60 次外部进程压测中 `test_api_resume_flow_end_to_end` 失败 8 次（两类：`recovery_pending` 窗口 6 次、
  `interrupted` 不停 2 次），线程追踪确认 `WORKER ENTER` 两次进入同一 task_id，第二次 `status=blocked`。
- 已修（2026-12-02，IR-20261202-17）：`TaskStore` 新增 `active_workers` 存活集（`sched_lock` 护读写）；
  `_task_worker` 进场登记、`finally` 里 `_release_worker` 先摘标记再调度；调度跳过仍有活 worker 的任务、并发计数也计入它们。
  - 同批修的还有 `TaskStore.save` 固定 `.tmp` 名竞态（多线程 save 互删临时文件 → `os.replace` 抛 `FileNotFoundError`，
    正在收尾的 worker 线程当场死掉、任务永久 `running`）：tmp 名改每写唯一 + `finally` 清理。
  - 覆盖：`tests/test_task.py::test_task_store_concurrent_saves_do_not_collide`；
    `tests/test_durable_retry.py::test_api_resume_flow_end_to_end` 外部进程压测 60/60 通过（修复前 8/60 失败）。

---

## 二、中危问题

### core
- **M1 `merge_stream_chunks` 的 index 归并**：`src/facta/core/llm.py` 约 70 行 `idx = frag.get("index") or 0` 把 `index=None` 与缺省都折算成 0；两个工具调用中第一个 index 缺失时参数被拼进同一 slot，拼出错误 arguments。
  - **已取证结案（2026-12-02）**：真实 provider 流式样本未复现该形态。`deepseek-chat` 两次调用分别产出 16 / 32 个 tool_call 碎片（单次 2 个与 4 个并行调用），
    **每一片都带 `index` 且取值为 0..N-1 连续整数**（`model_fields_set` 中显式存在），无缺省、无 `None`；总用量 663 入 / 201 出，费用 ¥0.001065。
    结论：现有 `or 0` 兜底在 DeepSeek 上不会被触发，按「无样本记已知限制」结案；风险保留给不返回 `index` 的中转商，
    离线反证已确认：把全部碎片置为 `index=None` 再归并，两个调用的 arguments 会被拼成 `{"city":"北京"}{"city":"上海"}`（一个 slot）。
- **M2 `ScenarioRouter.route` 未知选项被记为成功**：`src/facta/core/jev.py` 约 190 行，picked 不属任何已知选项时先 `record_jev`（计成功并复位熔断计数）再 warning 返回 None，持续异常决策会掩盖真实故障率。
  - **已修（2026-12-02，循环第四轮）**：只有 direct / complex / 已知工具三种命中才 `record_jev` + `_on_success`；
    未知选项改记 `record_jev_degradation` + `_on_failure`，计入熔断失败计数。
    `tests/test_jev.py::test_route_unknown_choice_treated_as_no_route` 断言 `jev_calls == 0`、`jev_degradations == 1`。
- **M3 `SemanticCacheLLM._entries` 无锁**：`src/facta/core/gateway.py`，进程级单例的 list 在 append/pop(0)/`_best_match` 线性扫描间无锁；同类竞态在 `RobustLLM` 已用 `_cache_lock` 防护，此处未跟进（影响限于淘汰边缘的计数偏差）。
  - **已修（2026-12-02，循环第五轮）**：`assemble.py:346` 的语义缓存挂在 `ctx.llm` 上，任务 worker 线程共享同一实例，
    属可确定的并发共享状态而非纯理论风险。新增 `_entries_lock`：写入/淘汰收进 `_remember()`，`_best_match` 先快照再离线比较。
    `tests/test_cache.py::test_semantic_cache_concurrent_writes_respect_capacity`（8 线程 × 40 次）锁住「不崩 + 不超上限」。

### memory
- **M4 `PlanState.create` 可重复创建**：`src/facta/memory/plan.py` 约 135 行，事件史会出现多个 `plan.created`，`view()` 每次遇到 created 整体覆盖旧步骤；board 层挡住了实际路径，但 PlanState 作为公开单元缺校验。
  - **登记为已知限制（2026-12-02，拍板）**：唯一变更入口 `PlanBoard.make_plan` 只在 `active is None` 时新建 `PlanState` 再 `create`，
    同一 state 上不存在第二次 `create` 的生产路径。按「理论风险不加复杂度」不加校验，`PlanState.create` docstring 已写明。
- **M5 `PlanState` 无终态闸**：`finish` 后仍可 `revise`/`update_step`（约 202 行）；终态不可改只落在 board 层（active 置 None），状态层未落实；`finish` 也不校验 summary 非空。
  - **部分已修 + 部分登记（2026-12-02）**：`finish` 空/纯空白 summary 现抛 `ValueError`（可经 `finish_plan` 生产路径触达），
    `tests/test_plan.py::test_finish_rejects_empty_summary` 覆盖。终态后仍可 revise/update_step 按「board 层收口」登记为已知限制：
    `finish_plan` 后 `active` 置 None，`update_step` 与 `revise` 都走不到归档 state。
- **M6 `TodoStore.update_text` 不校验空文本**：`src/facta/memory/todos.py` 约 100 行，空串会写入并落盘；tests/test_todos.py 无空文本用例。
  - **已修（2026-12-02）**：`add` / `update_text` 共用 `_require_text`，空/纯空白抛 `ValueError`；
    `tests/test_todos.py::test_empty_text_rejected_on_add_and_update` 覆盖（含落盘未变）。

### tools
- **M7 `_run_command` 超时只杀直接子进程**：`src/facta/tools/terminal.py:257–270` 用 `subprocess.run(..., timeout=...)`，无 `Popen` / `start_new_session` / `killpg`；`sh -c "cmd &"` 一类孙进程在超时后残留（`:273` 分支只返回超时字符串）。test_terminal.py:287 只断言输出含「超时」，不检查孙进程存活性。
  - **已修（2026-12-02，循环第七轮）**：改 `Popen` + `communicate(timeout)`，POSIX 用 `start_new_session=True` +
    超时 `os.killpg(..., SIGKILL)` 整组杀；Windows 退化为 `proc.kill()`（已知限制，按拍板只做 POSIX 用例）。
    `tests/test_terminal.py::test_run_command_timeout_kills_grandchildren` 用 `sh -c 'sleep 2; touch marker'` 验证孙进程不残留。
- **M8 `_spawn_step` 缺 try/finally 兜底**：`src/facta/tools/spawn.py:330–342`，先 `board.update_step(step_id,"in_progress")` 再调 `spawn_subagent`；后者抛非预期异常（非返回 RunResult.FAILED 的路径）时步骤永久停在 in_progress，只能靠 finish_plan 的悬空检查兜住。test_spawn_step.py 无该用例。
  - **已修（2026-12-02，循环第八轮）**：`spawn_subagent` 外包 `except Exception`，异常时 `_mark_step_failed` 落 failed
    （按拍板不回 pending：异常意味着子 agent 状态不可信，重试易重复副作用），异常类型与原因写进 note 并回执父侧。
    `tests/test_spawn_step.py::test_spawn_step_unexpected_exception_marks_failed` 覆盖。
- **M9 sandbox 的 .env 遮蔽是 wrap 时枚举**：`src/facta/tools/sandbox.py:178–192` 用 `root.glob(".env*") + root.rglob(".env")` 生成遮蔽清单，命令执行期间新建的 .env 不在围栏内（docstring 亦自述）。
  - **登记为已知限制（2026-12-02，拍板：实测可复现才修）**：本机 macOS 只有 seatbelt 后端（用正则匹配，不受影响），无 bwrap、
    无容器环境，无法实测内核行为。按 bwrap 语义，真正的暴露面只有「另一并发任务在命令执行期间写入含秘密的 .env、同一命令随即读取」
    这一窄窗口——同一命令自己创建自己读不含外部秘密，跨命令时下一次 wrap 会重新枚举。bwrap 无正则，能做的只是缩窗
    （两段式枚举再 exec），不能闭环，故不加复杂度。若将来正式支持并发任务 + Linux bwrap，再评估。
- **M10 `write_note` 不建父目录**：`src/facta/tools/notes.py` 约 265 行，`path.write_text` 前无 `mkdir(parents=True)`，notes_dir 不存在时只能返回「写入失败」，首次在空工作区使用时无法建库。
  - **已修（2026-12-02，循环第九轮）**：`write_text` 前 `path.parent.mkdir(parents=True, exist_ok=True)`，首次使用即建库；
    `tests/test_notes.py::test_write_note_creates_missing_notes_dir` 覆盖（含来源 sidecar 仍完整）。
- **M11 `read_notes` 异常暴露面过窄**：`src/facta/tools/notes.py` 只捕获 FileNotFoundError；目标为目录或非 UTF-8 时异常继续上抛（registry 兜底成「工具执行失败」，但语义上应回「没有这个笔记」）。
  - **已修（2026-12-02，循环第九轮）**：补 `UnicodeDecodeError` / `OSError` 两条分支，分别回「不是有效的 UTF-8 笔记文本」与
    「读取失败（可能不是普通文件）」——语义比统一归「没有这个笔记」更准，且都不再落「工具执行失败」。
    `tests/test_notes.py::test_read_notes_failure_paths_are_self_correctable` 覆盖。
- **M12 `search_code` 与 `read_file` 围栏不对称**：`src/facta/tools/files.py:115–134` 的 `_iter_searchable_text` 用 `rglob` 直遍历，不走 `_resolve_in_workspace`（read_file 在 `:97` 走）；仅靠 `.git`/黑名单前缀/`.env` 文件级跳过。实际泄露面收敛到「未被黑名单覆盖的敏感路径」，但仍属机制不一致。已有部分测试（test_files.py:109、test_review_round.py:41），无对称性断言。
  - **已修（2026-12-02，循环第十轮，方案 A）**：敏感判定抽成 `_blocked_reason(rel, root)` 唯一真值源，
    读侧 `_resolve_in_workspace` 抛错、搜侧 `_iter_searchable_text` 跳过，两侧共用同一份清单与绝对路径归一规则。
    `tests/test_files.py::test_read_and_search_share_one_sensitive_fence` 对称断言（读拒的搜也必须搜不到）；
    `test_search_still_finds_normal_nested_files` 钉住「搜索面未被收窄」。
- **M13 `_finish_plan` 的 confirm 异常未兜底**：`src/facta/tools/plan.py` 约 380–420 行，`_verify_delivery` 里确认通道抛异常未包 try/except，会把收官炸掉而非降级。
  - **已修（2026-12-02，循环第十一轮）**：confirm 调用包 `except Exception`，按拍板回可自纠错误串
    （「确认通道出错…计划仍然活跃…这是临时故障，不是总结不合格，请稍后重试」），计划状态不变、不写台账。
    `tests/test_plan.py::test_finish_plan_confirm_exception_keeps_plan_active` 覆盖。
- **M14 `_write_file` 父目录为 symlink 时先建外部目录**：`src/facta/tools/files.py` 约 250–290 行，`mkdir(parents=True)` 先执行，写盘阶段才失败，留下外部空目录。
  - **登记为已知限制（2026-12-02，实测不可确定性复现）**：实测三种 symlink 形态（指向外部已存在目录、指向外部不存在路径、
    指向 root 内不存在目录）——前两种在 `_resolve_in_workspace` 的 `resolve()` + `is_relative_to` 就被「路径越界」拒掉，
    `mkdir` 不执行、外部零残留；第三种落在 root 内属正常。剩余窗口只有 TOCTOU（resolve 与 mkdir 之间目录被换成 symlink），
    按原则不为理论竞态提前加复杂度（加 resolve 前置判定也关不掉这个窗）。

### knowledge
- **M15 删除安全阀分子分母口径不一致**：`src/facta/knowledge/sync.py:99–104`，`vanished` 按文件名集合计数，分母 `len(stored_hashes)` 按指纹计数，与 `SyncReport` docstring（`sync.py:41`「按内容指纹计数」）自相矛盾；同内容多文件时统计失真。test_sync.py:110–122 只覆盖内容互异的情况。
  - **已修（2026-12-02，循环第十二轮）**：`vanished` 改为指纹集合，分子分母同口径；消息改「N 份笔记内容同时消失」。
    实测：4 个文件（其中 2 个同内容）删掉后报「3 份内容」——存储每个指纹只记首个文件名，同内容副本同时删只计一份，
    这是去重的固有代价（已写入用例说明）。`tests/test_sync.py::test_mass_deletion_guard_counts_fingerprints_not_filenames` 覆盖。
- **M16 `ChromaVectorStore` 无异常降级**：`src/facta/knowledge/vector_store.py:138–199`，`upsert/delete/query/get_all/clear` 直调 `self._col` 无 try/except，底层失败直接外抛中断同步流程；`clear` 先 get_all 再 delete，大集合内存与往返放大。无并发保护。
  - **实测后登记为设计选择（2026-12-02，循环第十二轮）**：注入 upsert 失败——异常上抛（同步失败可见）、库内块数 0（无半截）、
    恢复后下次同步自愈（added=1）；笔记原文不在同步链路上，无数据丢失。按「不为理论风险提前造复杂度」不吞异常：
    降级会静默留下陈旧索引，比可见失败更糟。`tests/test_sync.py::test_vector_store_failure_surfaces_and_heals_next_sync` 钉住该语义。
    `clear` 的往返放大属性能优化项，无真实大库证据，不动。

### orchestrator
- **M17 `_stuck_check` 阈值与注释口径不一致**：`src/facta/orchestrator/loop.py`，判定用 `streak >= _STUCK_LIMIT - 1`，注释写「达上限即熔断」，实际提前一批熔断。需读 test_run_turn.py 的 stuck 用例定性。
  - **定性后按拍板只改注释（2026-12-02，循环第十三轮）**：不是缺陷。`streak` 计「与上批相同的重复次数」——第一批立基准为 0，
    默认 `_STUCK_LIMIT=3` 时 streak 依次 0/1/2，`>= LIMIT-1` 即第 3 批相同触发熔断（前两批照常执行），与注释「连续相同批次达上限即熔断」一致。
    台账原描述「提前一批」是误读（把 streak 当归零前的批次总数）。已在 `loop.py` 的 `_STUCK_LIMIT` 与 `_stuck_check` docstring 写明 streak 单位，
    **判定一行不动**（放宽熔断的风险方向不对）。既有 `test_stuck_detection_breaks_identical_tool_batches` / `test_single_repeat_does_not_trip_stuck` 锁行为。
- **M18 压缩窗口边界无显式保护**：`src/facta/memory/compressor.py` 约 180–226 行，窗口内无 user 消息时 `window_start` 向左扩展，`summarized_upto > start` 时 fresh 变空切片并静默复用缓存。
  - **复现失败，不补 guard，登记为不成立（2026-12-02，循环第十三轮）**：`summarized_upto` 只会取历史某次的 `window_start`，而 `window_start`
    随消息追加**单调不减**（起点永远落在同一个或更晚的 user 上），所以 `summarized_upto > start` 不可达。
    随机追加探测 70038 次 0 命中，且无孤儿 tool、无消息丢失；`fresh` 为空时复用缓存是「窗口外确实没有新积压」的正确零成本行为，不是漏压。
    回归用例 `tests/test_compressor.py::test_m18_extreme_tool_tail_no_empty_fresh_and_no_loss` 钉住单调性 + 无孤儿 + 不丢消息。

### server
- **M19 `cancel_task` 返回值与真实终态不一致**：`src/facta/server/app.py:1046–1049`，running 任务只置 `cancel_requested`，`_task_verdict` 之后才写 TASK_CANCELLED，响应里的 `task.status` 仍是旧值 running；Run 终态与任务终态不同步。测试无该分支断言。
  - **已修（2026-12-02，循环第十五轮）**：定性为**返回语义问题**而非时序缺陷——running/queued 的终态必须由 worker 收口（还要等沙箱 closeout 与 Run 对齐），
    就地置 cancelled 会制造双写与未收口沙箱。按拍板只改返回语义：响应补 `cancel_requested` 作为「请求已受理」真值（status 仍为受理时状态），
    终态时序一行不动。`tests/test_queue.py::test_cancel_running_task_reports_request_not_terminal` 钉住 running 分支。
- **M20 `_fuse_guard` 看守线程滞留**：`src/facta/server/app.py:496` 以 `time.sleep(30)` 轮询，任务终态后最多滞留 30 秒；resume 会再起一只，短窗口并存。
  - **实测后修实质缺陷（2026-12-02，循环第十五轮）**：滞留线程实测约 36 KB/只、最多活 30s，叠加载荷可忽略——**轮询粒度不动**。
    但探针复现了更要紧的问题：任务在看守睡眠期间落终态后，看守睡醒只算 fuse 判据、不复核状态，
    会把 `fuse_fired=True` 和「保险丝熔断：任务时长超上限」写到一只 **done** 任务上并落盘（探针实测 status=done / fuse_fired=True）。
    修法：算出 reason 后、写入前复核任务状态，已离队直接退场。`tests/test_queue.py::test_fuse_guard_leaves_task_finished_while_sleeping_alone` 覆盖。
- **M21 `RunStore._runs` 只增不删**：`src/facta/server/run_store.py`，Run 结束后无注销或上限，长跑进程 `list_runs` 线性增长。
  - **登记为已知限制（2026-12-02，循环第十五轮，先量化后拍板）**：内存大头是 `Run.events`（`text.delta` 全量常驻），
    实测每 Run ≈ 61 KB@200 事件、156 KB@500、317 KB@1000（约 0.3 KB/事件 + 基础开销）。
    本地真实落盘 15 个 Run：事件数中位 15、最大 1140 → 典型 10–350 KB/Run；按重度 100 Run/天 × ~100 KB ≈ 10 MB/天，
    短期无真实内存压力，故**不设上限、不做淘汰**（淘汰还要处理订阅者与重放一致性，复杂度需证据支撑）。
    再评估条件：常驻进程累计 Run 数达万级，或 RSS 出现可归因于 `_runs` 的增长；届时淘汰「终态且无订阅者」的 Run
    （`get`/`list_runs` 已能从盘重建元快照与事件，重放语义不受影响）。
- **M22 `_settle_done` 未在 finally 中 set**：`src/facta/server/run_store.py`，worker 在 settle 前因未捕获异常退出时，`create_run_sync` 会永久等待（与 H4 叠加放大）。
  - **已修（2026-12-03，循环第十六轮）**：先复现——把 `_billing_closeout` 换成抛异常后，Run 已 completed 但 `_settle_done` 仍 unset，同步端点只能等满等待预算。
    修法：收尾段抽成 `_worker_closeout`（顺带控 `_run_worker` 的 PLR0912 分支预算），`_run_worker` 在 `try/finally` 中调用它并保证 `_settle_done.set()` 必执行；
    收尾异常照旧上抛（线程日志可见），行为不变。`tests/test_app.py::test_run_worker_releases_sync_waiter_when_closeout_raises` 覆盖。
- **M23 SSE 断连依赖 GC close**：`src/facta/server/app.py` 的 `events`，`finally: run.unsubscribe(q)` 依赖生成器被 close，队列引用可短暂滞留（未见到硬泄漏证据）。
  - **取证后登记为已知限制（2026-12-03，循环第十六轮）**：真实 uvicorn + httpx 断连实测——1 次断连留 1 个订阅，连续 5 次留 5 个；
    30s 内不自动释放，`gc.collect()` 后立即归零。结论：**非硬泄漏，是循环 GC 依赖**——Starlette `iterate_in_threadpool` 不为同步生成器做确定性 close，
    `Run` 常驻 `_runs` 使队列一直有根，须等循环 GC 回收。每项只是空队列 + 挂起生成器帧（KB 级），循环 GC 会周期性清理。
    确定性清理需把 SSE 端点改 async + `is_disconnected` 轮询（或自定义 Response 关闭钩子），改动面在流式核心，暂无真实压力故不做。
    再评估条件：浏览器频繁重连场景下 RSS 可归因增长，或 `run._subscribers` 长期高位。

### github_bot
- **M24 CI 判定用子串匹配**：`src/facta/github_bot/worker.py` 的 `_verify_ci_trio`，ruff 判绿靠 `"All checks passed" in lint_out`；pytest 判红靠 `"failed" in out or "error" in out`，任何含 error 的用例名/日志都会误判。
  - **实测并修（2026-12-03，循环第十六轮）**：真实 CI 日志暴露了比子串更硬的问题——bot 的 pytest 命令带 `--timeout 120`，而 dev 依赖没有 `pytest-timeout`，
    pytest 直接 usage error（退出码 4）：旧实现凭 `"error" in out` 把复验**永远判红**，且测试根本没跑。
    修法：`_verify_ci_trio` 改按退出码判绿/红（文本只用于展示），并把 `pytest-timeout>=2.3` 加进 dev 依赖（复验保持有界）；
    绿跑正文出现 failed/error 不再误判，命令跑不起来则如实判红。`tests/test_github_bot.py` 两条用例覆盖两种方向。
- **M25 Progress 回调无异常隔离**：`worker.py` 的 `Progress.event`/`flush`/`post` 无 try/except，`gh api` 失败（限流、token 失效）异常会从 `on_event` 冒泡打断 `run_turn`，而进度评论本应只是旁路。
  - **确认并修（2026-12-03，循环第十七轮）**：冒泡面已确认——`loop.py` 的 `on_event(...)` 调用无保护，
    `Progress.on_event → event → flush → post → gh()` 任一失败都会抛出 `run_turn`，整轮白跑且 PR 不会创建。
    修法：隔离收在 `Progress.post`（所有外发都汇到这里），失败只记 warning、丢这一条进度；
    `event`/`flush` 因此无需各自兜。`tests/test_github_bot.py::test_progress_post_swallows_gh_failure`
    与 `::test_progress_on_event_survives_gh_failure` 覆盖两条路径。
- **M26 review 正文临时文件不删除**：`worker.py` 的 `run_review_pr` 用 `NamedTemporaryFile(delete=False)`，从不删除；`gh pr review` 失败时同样残留。
  - **已修（2026-12-03，循环第十七轮）**：抽出 `_post_review`，`finally` 里 `unlink(missing_ok=True)`——
    成功路径与 `gh pr review` 失败路径都不留正文临时文件，失败异常照旧上抛。
    `tests/test_github_bot.py` 两条用例分别覆盖成功/失败路径。

### evalkit / 顶层
- **M27 `FACTA_DATA_DIR` 相对路径按 cwd 解析**：`src/facta/paths.py:34–38` 只做 `.resolve()`，无相对路径/尾斜杠/不存在目录处理；相对路径随进程启动 cwd 漂移，与模块自述「不依赖从仓库根启动」冲突。test_paths.py 未覆盖这四种边界。
  - **定性后补文档与回归（2026-12-03，循环第十七轮）**：现状已满足拍板口径「允许相对路径 + 启动时 resolve 固定」——
    `DATA_ROOT` 在导入期 `Path(env).resolve()` 一次性结算，运行期 chdir 不再漂移；尾斜杠由 `Path` 归一。
    不改为启动报错（会挡现有配置）。已在 `paths.py` 写明契约，并补
    `tests/test_paths.py::test_relative_data_dir_resolves_against_startup_cwd`（按启动 cwd 解析 + cwd 漂移不变）。
    不存在目录不在导入期创建：各消费方按需 `mkdir`（如 notes 写入），属既有行为。
- **M28 `DATA_ROOT` 加载期结算 vs 延迟求值不一致**：`paths.py:34–38`（import 期固定）与 `:70–82`（`user_memory_path()` 每次重读 env）时机不同，已 import 的模块拿到旧值。
  - **定性为刻意设计，补文档（2026-12-03，循环第十八轮）**：全仓只有 `paths.py` 读 `FACTA_DATA_DIR`（导入期）与
    `assemble.py:271` 在启动同步时读同一 env（值不变），**不存在 import 后修改该 env 的生产路径**（只有测试 setenv + reload）。
    两种时机各有约束：`DATA_ROOT` 的消费方（围栏/seatbelt profile/相对路径推导）要求进程内处处同源，导入期固定；
    `user_memory_path()` 是单点覆写（测试/运行期替换），函数化延迟求值。不改行为，理由已写进 `paths.py` 两处注释/docstring。
- **M29 `cli.py` 的 `plan.step_updated` 直接取 key**：`src/facta/cli.py:36` 用 `data['id']`/`data['status']`（`plan.revised` 已用 `.get` 防御），事件缺字段时 KeyError 冒泡出 on_event 缝。
  - **已修（2026-12-03，循环第十八轮）**：改 `.get`，缺 `id`/`status` 任一就跳过该事件（不打印、不抛）；
    `tests/test_cli.py` 两条用例覆盖缺字段跳过与正常打印。
- **M30 `precision_at_k` 的 k<=0 除零**：`src/facta/evalkit/ranking.py:27-28`，k=0 抛 ZeroDivisionError，而同文件 `recall_at_k`/`staleness_at_k` 对 k<=0 返回 0.0，契约不一致。test_evalkit.py 未覆盖。
  - **已修（2026-12-03，循环第十八轮）**：k<=0 返回 0.0，与同文件两函数契约一致；
    `tests/test_evalkit.py::test_precision_at_k_non_positive_k_is_zero` 覆盖 k=0 / -1。

---

## 三、低危问题

> **本轮决定（2026-12-02，拍板）**：L 类不做全量清理——立项成本高于收益；只随相关模块改动顺手修。

- **L1 缓存返回浅拷贝**：`core/gateway.py` 的 `RobustLLM.generate` 缓存命中分支 `replace(cached)` 是浅拷贝，`tool_calls` 列表与缓存共享引用，调用方原地修改会污染缓存。
  - **已复现并修（2026-12-03，循环第二十一轮）**：复现——命中后改返回 Message 的 `tool_calls[0]["function"]["arguments"]`，
    再次命中拿到被污染参数。修法：新增 `_copy_cached` 只深拷贝 `tool_calls`（content/usage 无可变共享面，不整体 deepcopy）；
    精确档命中与入库返回、语义档命中都走它；两处流式伪流 chunk 的 `tool_calls` 也一并深拷贝（同源风险，同批收口）。
    `tests/test_cache.py::test_cache_hit_tool_calls_not_shared_with_cache` 覆盖。
- **L2 `_breaker_blocks` 表达含糊**：`core/jev.py` 末行 `return self._half_open and False` 恒为 False，靠副作用放行，逻辑等价但易误读。
  - **登记为已声明取舍（2026-12-03，循环第二十八轮）**：`and False` 恒假是事实，但真值语义来自上一行
    `self._half_open = True`（放行一次试探），改为 `return False` 行为完全等价，收益仅是可读性；
    按「无运行证据不造改动」保留原状。
- **L3 `audit.read()` 无坏行容错**：`core/audit.py` 逐行 `json.loads` 未捕获异常，截断行会让整个读取中断。
  - **已修（2026-12-03，循环第二十一轮）**：逐行解析，坏行 `logger.warning`（文件名:行号）后跳过，其余记录照常返回；
    `tests/test_audit.py::test_read_skips_bad_line_and_keeps_rest` 覆盖。
    不可逆边界（登记）：截断行没有换行且后续又追加时，两条会被拼成一行一起判坏——原始字节已不可解析，读侧无法还原。
- **L4 `todos._save` 固定 tmp 文件名**：`memory/todos.py:66–75` 用 `<name>.tmp` 而非 uuid，跨进程（agent 与 Web 并用）互踩；store.py 已修过同类问题（P1-6），todos 未跟进。
  - **已修（2026-12-03，循环第二十二轮）**：同类问题已第三次出现，收成统一助手 `core/atomic.py`
    （`atomic_write_text`/`atomic_write_json`：每写唯一 tmp 名 + `finally` 清理）。
    **全仓复查另发现 5 处固定 tmp 名，一并迁移**：`orchestrator/subtask.py`（record 落盘）、`projects.py`（项目清单）、
    `server/run_store.py`（审批项）、`server/run_log.py`（run 元数据）、`server/app.py`（notes 正文 + MCP 清单）。
    `todos` / `subtask` / `projects` / `approval` / `run_log` / `notes` 六处 JSON/文本写点全部改走 atomic；
    MCP 清单因需「先校验再替换」，保留自身唯一 tmp + `finally` 清理。
    `tests/test_todos.py::test_concurrent_stores_do_not_collide_on_tmp` 覆盖并发不崩且落盘可解析。
- **L5 `add/complete` 返回对象易误用**：`memory/todos.py`，返回的是落盘前的那份 Todo，继续修改不影响磁盘且无 docstring 说明。
  - **已补文档（2026-12-03，循环第二十三轮）**：`add`/`complete` docstring 写明「返回落盘前快照，继续修改不影响磁盘；
    要改走 `update_text`」。不改返回值（牵动全部调用方）。
- **L6 `load_session` 对顶层非 dict/list 无防御**：`memory/store.py:129–160`，`raw.get` 抛 AttributeError，而 `list_metas` 只捕获 JSONDecodeError/TypeError/OSError，会穿透炸掉清单。test_store.py 未覆盖。
  - **已修（2026-12-03，循环第二十二轮）**：顶层类型校验，非 dict/list 抛可读 `ValueError("会话文件格式损坏…")`；
    `list_metas` 的跳过分支补收 `ValueError`。
    `tests/test_store.py::test_load_session_rejects_non_object_top_level`、`test_list_metas_skips_non_object_file` 覆盖。
- **L7 `spawn_subagent` 的 max_rounds 类型错会抛异常**：`tools/spawn.py` 约 200–230 行，传非数字抛 ValueError 冒到 registry，与「错误也返回字符串」的惯例不一致。
  - **已修（2026-12-03，循环第二十三轮）**：参数校验抽成 `_validate_spawn_args`（顺带压住 `spawn_subagent` 的分支预算），
    `max_rounds` 非整数返回 `RunResult.FAILED` + 「max_rounds 必须是整数（收到 …）」。
    `tests/test_spawn.py::test_non_integer_max_rounds_returns_error_string` 覆盖。
- **L8 worktree 收尾措辞混淆**：`tools/spawn.py` 约 170–195 行，confirm 缺失时返回「用户未批准（或无确认通道）」，无法区分「无人审」与「被拒」。
  - **只改文案（2026-12-03，循环第二十五轮）**：`confirm is not None` 时写「用户拒绝合回」；缺失时写
    「无确认通道（当前入口不弹确认），改动已按保守默认丢弃」。裁决逻辑（两者都丢弃）不动。
- **L9 diff 措辞误导**：`tools/files.py` 约 200–240 行，新内容为空串时 `splitlines()` 为空，unified_diff 只输出头，shrink 提示把「清空」描述成「少 N 行」。
  - **已修（2026-12-03，循环第二十六轮）**：新内容为空白时 diff 摘要单独输出「已清空全部内容」，不再报行数变化；
    `tests/test_files.py::test_write_file_clearing_reports_cleared` 覆盖空串与纯空白。
- **L10 `todo.py` 的 int() 二次转换**：`tools/todo.py` 的 complete/delete/update 对 `todo_id` 再 `int()`，绕过 schema 传字符串会抛异常而不是走「不存在」提示（registry 能兜住）。
  - **已修（2026-12-03，循环第二十五轮）**：新增 `_as_id`（含 bool 拒绝——True 是 int 子类，不能静默当成 #1），
    转换失败并入「不存在」返回路径；`tests/test_todos.py::test_non_integer_todo_id_reports_missing` 覆盖三件工具。
- **L11 `registry._validate_args` 不校验 integer 边界**：`tools/registry.py`，与 history 在函数内部判越界的风格不统一。
  - **已修（2026-12-03，循环第二十六轮）**：新增 `_range_violation`，对 `integer`/`number` 按 schema 的
    `minimum`/`maximum`（闭区间）越界即拒，错误串可自纠；类型校验同步抽成 `_type_error` 压回 ruff 分支预算。
    内置工具目前未声明区间（纯类型已够），这道闸实际服务 MCP 三方 inputSchema 的全量透传。
    用例：`tests/test_schema_validation.py` 的 below/above/boundaries/number/未声明区间五条。
- **L12 `registry.register` 静默覆盖**：`tools/registry.py`，同名工具后者覆盖前者；内置名单目前无重名，MCP 与内置工具的重名策略未在本轮核实。
  - **核对结论：登记为已知取舍（2026-12-03，循环第二十六轮）**，无生产风险：
    ① 内置注册链无重名——`tests/test_files.py::test_builtin_tool_names_do_not_collide` 用记录型 registry 锁死；
    ② MCP 侧统一加前缀（默认 `mcp__`，per-server 默认 `{name}__`，空串由 `or` 回退），`register_mcp_tools`
       在注册前检查已占名并抛 `McpError`，`assemble_servers` 捕获后**整台服务器跳过 + warning**，不会覆盖内置；
    ③ `register` 的覆盖语义是 skills.py 用 `replace` 重注册 `write_note`/`write_file` 改确认标注的依赖。
    结论：同名时不会出现「后到者生效」的静默替换；启动期对 register 报错反而会破坏 ③，故保持现状。
- **L13 Chroma 与 sync 无并发保护**：`knowledge/vector_store.py` 全类无锁；`knowledge/sync.py:127–128` 自述「先增后删」非原子窗口，并发同步会扩大新旧块共存期。
  - **复现后登记为已声明取舍（2026-12-03，循环第二十七轮）**。两组真实并发脚本（临时脚本，未提交）：
    ① 双线程 ×300 轮对同一 `ChromaVectorStore` 交错 upsert/get_all/query/delete/count（chromadb 1.5.9）= **0 异常**，
    最终 516 行面单全部结构完好；② 双线程各跑 100 轮 `sync_notes` + 第三个线程持续增删笔记文件——**向量库无异常、最终
    库与磁盘指纹完全一致（收敛）**。唯一复现的异常是「扫描 glob 后、read 前文件被外力删除」→ `FileNotFoundError`，
    属读盘竞态而非 Chroma 无锁：`/api/notes/sync` 已按 503 回执，且单进程内没有删除笔记的入口（面板只有原子写保存）。
    已知代价（不改）：两个标签同时点同步会重复 embed 同一批新块（多花 embedding 费用，不损坏数据）；「先增后删」窗口
    内旧块短暂共存，下次同步自愈（sync.py 已声明）。加全局锁不解决读盘竞态，且会把检索与同步串行化，故不加。
- **L14 `related_notes` 含锚点自身笔记**：`knowledge/graph.py:283` 起，`seen = set(anchors)` 使锚点自己的笔记进入结果；与 docstring 一致属设计行为，但测试只断言 `in`，未显式锁定该语义。
  - **只补断言（2026-12-03，循环第二十五轮）**：新增 `test_related_notes_includes_anchor_note_itself`，显式锁定
    「结果包含锚点自身笔记」；行为不变。
- **L15 `executor._run_parallel` 单元素批走串行**：`orchestrator/executor.py`，`len(batch) > 1` 才并行，与 docstring「连续 spawn 段并行」在单元素批上有偏差。
  - **只对齐文档（2026-12-03，循环第二十四轮）**：`_run_parallel` docstring 写明「只有 len(batch) > 1 的批才进这里，
    单元素批由调用方按串行执行」；并行阈值不改（线程池对单任务无收益，改阈值会牵动执行语义）。
- **L16 notes 乐观锁非严格 CAS**：`server/app.py` 的 `notes_save`，「读—比—写」三段无锁，两个并发 PUT 带同一 base_hash 都会通过；`os.replace` 保证不写半截。
  - **已复现并修（2026-12-03，循环第二十三轮）**：并发用例（放大检查→落盘窗口）复现两个 200。修法：新增模块级 `_NOTES_LOCK`，
    把「存在性检查 + base_hash 比较 + 原子写」收进锁；`record_provenance` 与 GET 不在锁内。
    `tests/test_notes_panel.py::test_concurrent_save_same_base_hash_loses_update` 锁住「一个 200 + 一个 409」。
- **L17 `_require_session` 无 sid 白名单**：`server/app.py` 依赖 `store.path(sid).is_file()` 与 ValueError 兜底，无显式字符/长度校验（未构成已证实缺陷）。
  - **核对后登记为已声明取舍（2026-12-03，循环第二十七轮）**：白名单真值源在 `memory/store.py` 的
    `_ID_RE = ^\d{8}-\d{6}(-\d+)?$`，`store.path` 对非法 id 抛 ValueError；`_require_session` 已把该
    ValueError 转成 400（不是 500）。全部 HTTP 会话入口（`/api/sessions/{sid}/*`、chat/task body 的
    `session_id`）都先过 `_require_session`，因此进入 `ledger_path(sid)` 的 sid 只可能来自：① SessionStore
    产出（`create`/`latest`）；② 路由层校验后的请求参数。唯一残余面是手改 `runs/*.json` 里的 `session_id`
    直接喂给 `ledger_path`——那需要本地文件写权限，不构成提权。故不在 `ledger_path` 重复校验（避免第二真值源），
    `tests/test_sessions.py::test_path_rejects_illegal_id` 已覆盖 `../../etc/passwd` 等注入串。
- **L18 `comments[-10:]` 直接取键**：`github_bot/worker.py` 的 `run_fix_issue`，`c['user']['login']`/`c['body']` 在 GitHub ghost 用户（user 为 null）时触发 TypeError。
  - **已修（2026-12-03，循环第二十轮）**：`.get` 链 + 登录名兜底 `ghost`，`body` 也兜 None，`comments` 本身兜空列表；
    `tests/test_github_bot.py::test_fix_issue_tolerates_ghost_comment_user` 覆盖 `user=null` / 缺键 / 正常用户三种。
- **L19 缺凭据错误定位差**：`github_bot/worker.py`，`TOKEN`/`GITHUB_TOKEN` 均空时无前置校验，直到首次 `gh_json` 才以 RuntimeError 暴露。
  - **已修（2026-12-03，循环第二十一轮）**：`main()` 入口前置校验，缺失时打印「未配置 GITHUB_TOKEN（或 BOT_TOKEN）」并返回 2；
    `tests/test_github_bot.py::test_main_requires_github_token` 覆盖。
- **L20 `_stage_whitelist` 路径解析不全**：`github_bot/worker.py`，`line[3:].split(" -> ")` 只处理 rename，未处理引号转义路径与非 ASCII 路径。
  - **已取真实样本并修（2026-12-03，循环第二十二轮）**：macOS 实测 `core.quotepath=true`（CI 默认）时 v1 porcelain 输出
    `"\344\270\255\346\226\207 ..."` 转义引号串、rename 为 `"old -> new"` 整段引号；`-z` 输出原始 UTF-8 且 rename 为
    「新路径\0旧路径」两段。按 `-z` + NUL 分段重写解析（rename/copy 跳过原路径段）。
    `tests/test_github_bot.py::test_stage_whitelist_parses_nul_separated_paths` 覆盖空格/中文/引号/rename。
- **L21 `judge.py` 正则无法抠嵌套 JSON**：`evalkit/judge.py:18`，`\{[^{}]*\}` 遇到嵌套对象返回 None 或被判裁判失灵（已知取舍）。
  - **登记为已声明取舍（2026-12-03，循环第二十四轮）**：全仓无生产调用方依赖嵌套对象解析；裁判输出契约为
    「顶层扁平 JSON」。若将来引入嵌套判决结构，再换 JSON 扫描器（不是正则）——按「无证据不加复杂度」维持现状。
- **L22 `is_relevant` 空串恒真**：`evalkit/ranking.py:13`，`expected` 含空字符串时 `exp in chunk` 恒为 True；test 只覆盖空列表。
  - **已修（2026-12-03，循环第二十四轮）**：`is_relevant` 滤掉空/纯空白指纹；`recall_at_k` 分母同步只数非空指纹
    （否则空串抬分母、压低覆盖率）。**附带核查结论**：扫描 `evals/dataset.py` 与 `evals/graph_ablation.py` 全部指纹，
    **不存在空串或纯空白指纹**；仅有 4 道 absent 题 `expected=[]`（走 `form == "absent"` 分支，不进入指标计算）。
    **因此历史报出的 P@5 / R@5 / MRR 无需重算**，本次修复是防未来数据引入空串的护栏。
    `tests/test_evalkit.py` 覆盖 `[""]`、`["   "]`、`["", "命中"]` 与 recall 分母两条。
- **L23 `__main__.py` provider 无白名单**：`__main__.py:52` 直接 `sys.argv[1]` 传给 `assemble`，未知 provider 以未捕获 traceback 退出（退出码 1）。
  - **已修（2026-12-03，循环第二十轮）**：入口校验白名单（`PROVIDERS` + mock/echo/repeat），未知值打印可选清单并以 2 退出；
    `tests/test_cli.py::test_unknown_provider_prints_choices_and_exits_2` 用子进程覆盖退出码与提示。
- **L24 MCP 畸形响应在装配期崩溃**：`tools/mcp_client.py` / `tools/mcp_http.py` 的 `list_tools` 直接
  `result.get("tools", [])`，`tools/call` 直接 `join_text_content(result)`；当远程服务器返回 `result: null`、
  `tools` 非数组、工具条目非对象或 `error` 为非对象时抛 AttributeError/TypeError。这些异常**不是 McpError**，
  会逃出 `assemble_servers` 的 `except McpError`，让「单台 MCP 失败只警告不阻断」退化成整个应用起不来。
  - **已修（2026-12-03，循环第二十七轮）**：新增共享收口 `_as_result_dict`（result 非对象 → McpError），stdio 与
    HTTP 的 `_request` 都经它返回；`_request` 跳过非对象 JSON 帧；`error` 非对象时按原值展示；
    `register_mcp_tools` 校验 `tools/list` 返回数组（否则 McpError 让装配层跳过该服务器），单条坏工具仅跳过并 warning。
    用例：`tests/test_mcp.py::test_malformed_tools_list_fails_as_mcp_error` / `test_malformed_tool_entries_are_skipped`；
    `tests/test_mcp_http.py::test_request_skips_non_object_frames` / `test_malformed_result_raises_mcp_error`。
- **L25 HTTP 客户端 `close()` 的 DELETE 未带会话头**：`tools/mcp_http.py::close` 只发 `DELETE {url}`，
  不带 `mcp-session-id`；按 streamable HTTP 规范，终止会话的 DELETE 应带该头，否则服务端认不出终止哪段会话，
  只能等超时回收。
  - **已修（2026-12-03，循环第二十八轮）**：会话存在时带 `{"mcp-session-id": self._session_id}`，
    无会话时不发空头；`tests/test_mcp_http.py::test_close_sends_session_header` 用替身 `_http` 断言方法/头。
- **L26 HTTP 4xx 置 `healthy=True`（不摘牌）**：`tools/mcp_http.py::_send`，4xx（如 401）只把健康度置真，
  死菜计数器不会累计，持续 401 的服务器永远留在菜单上。
  - **登记为已声明取舍（2026-12-03，循环第二十八轮）**：4xx 是「我们这边的错」（缺 key / 路径不对），
    服务器本身活着；「不冤杀」是刻意设计——修好配置后下一次调用即恢复，摘牌反而拉长恢复路径。
    **改判所需证据**：出现「持续 4xx → 每轮对话都撞同一面墙、模型反复自纠烧轮次」的真实轨迹（audit / Run 事件可查），
    再按 4xx 类型（401/403/404）分别做计数或摘牌。

### L 类收尾总览（2026-12-03）

| 状态 | 条目 | 备注 |
|---|---|---|
| 已修（17） | L1 L3 L4 L6 L7 L8 L9 L10 L11 L16 L18 L19 L20 L22 L23 L24 L25 | 每项附回归用例 |
| 只补断言/文档（3） | L5（docstring） L14（断言） L15（docstring） | 行为不变，只锁语义 |
| 已登记（6） | L2（可读性） L12（register 覆盖） L13（Chroma 并发） L17（sid 白名单） L21（judge 嵌套） L26（4xx 不摘牌） | 均写明「改判所需证据」 |

**收尾裁定**：L 类共 26 条全部定性，此后不再逐条扫 L。仅当出现新的运行证据（如 L13 的并发损坏轨迹、
L26 的 4xx 烧轮次轨迹、L21 的嵌套判决结构）时回头处理。

---

## 四、各模块覆盖情况（含「未见可证实问题」）

| 模块 | 已读 | 结论 |
|---|---|---|
| core | __init__/types/vector_math/audit/gateway/llm/telemetry/jev 全部 8 个源文件 | H1 H2 M1 M2 M3 L1 L2 L3；types.py、vector_math.py、__init__.py 未见问题；tests 未核对 |
| memory | plan/todos/store/compressor/title/learned 全文 + consolidate 全文（第三十一轮补完） | H8 M4 M5 M6 L4 L5 L6 W15–W21；learned.py/title.py 见「七」，consolidate.py 见「八」；test_plan.py / test_compressor.py / test_learned.py 已核对（第三十一轮） |
| tools 第1部分 | files/sandbox/terminal/plan/spawn 共 5 文件 + memory/plan.py | H6 M7 M8 M9 M12 M13 M14 L7 L8 L9；`_read_file`/`_list_dir`/`_search_code` 主逻辑、白名单五道闸、`format_view`/`plan_scope_check`/`_FORBIDDEN` 等未见可证实问题 |
| tools 第2部分 | builtin/context/time/registry/todo/notes/history + mcp_client 前半 | M10 M11 L10 L11 L12；history.py（空检索与越界 start 显式返回）未见问题；unknown 工具分发与 todo「不存在」分支均正确 |
| tools 第3部分 | web.py + graph.py + worktree.py 全文（第二十九轮补完） | 第二十九轮：graph 邻接索引重复（已修）、web 重定向 SSRF / 空 query / 外部响应边界（已修）、worktree 分支删除静默（已修）；其余登记见「六」 |
| MCP 传输层 | mcp_client.py 全文 + mcp_config.py + mcp_http.py 全文（第二十七轮补完） | L24（已修）；mcp_config 的「单台失败跳过」路径正确；mcp_http 的 SSE 帧解析/会话头/健康度语义未见新缺陷，剩余取舍见 L25/L26 |
| knowledge | 7 个实现文件全部读完 | H7 M15 M16 L13 L14；loader.py（空目录抛错已有测试）未见问题；extract.py、__init__.py 未核出可落代码事实的问题 |
| orchestrator | loop/executor/projection/agent/task/checkpoint 全文（第二十九轮补完后半） | M17 M18 L15；projection.py 与 agent.py 未见问题；run_turn 未触发列表身份陷阱（原地 append，无 rebind），轮次预算有终止路径，工具异常经 registry 兜底回灌；checkpoint 的 heal 逐分支语义见「六」 |
| server | app.py 全文、__main__、sse、run_store 全文 | H4 H5 M19 M20 M21 M22 M23 L16 L17；静态资源路径安全（硬编码 FileResponse + StaticFiles 挂载，无用户路径拼接）、__main__.py、sse.py 未见问题 |
| github_bot | worker.py 366 行、prompts.py、__init__.py 全部读完 | H3 M24 M25 M26 L18 L19 L20；子包内无 webhook 接收/验签/事件分发/HTTP 重试代码（入口是 GitHub Actions），相应检查项不适用；prompts.py、__init__.py 未见问题 |
| evalkit + 顶层 | paths/cli/__main__/review 全文 + evalkit 3 文件 | M27 M28 M29 M30 L21 L22 L23；review.py（纯文本无分支）、evalkit/__init__.py 未见问题 |

---

## 五、本轮巡检的局限（如实记录）

1. **首轮为纯静态阅读**：2026-11-01 首轮结论未运行测试；后续补读与修复轮次均跑了全量 pytest / ruff / mypy，各节已记录当时的通过数。
2. **代码面覆盖**：`.github/workflows/agent.yml` 此前因敏感路径策略未读，第三十二轮复核时限制不再复现，已全文读取（见「九」）。MCP 三件在第二十七轮、web/graph/worktree 与 checkpoint 后半在第二十九轮、learned/title 在第三十轮、consolidate 在第三十一轮补读——src/facta 与工作流已无未读代码面。
3. **测试面覆盖**：test_plan.py / test_compressor.py / test_learned.py 在第三十一轮核对；test_app.py 的 cancel/resume、test_notes.py、test_tools_history.py、test_mcp.py 在第三十二轮核对。台账「五」列出的测试缺口已清零。
4. **待证实、未计入清单的疑点**：无。H9（`__main__.py` 的 latest/create/load 顺序）已于 2026-12-01 结案（不成立）。
5. 首次知识库写入因「库中已有同名笔记」被拒，改为读取原文后并入本文件（原名 `robustness_patrol.md`）。

---

## 六、第二十九轮补读：web / graph / worktree / checkpoint 后半（2026-12-03）

> 口径：只修可证实缺陷；理论风险登记，不为「读完」造改动。本节的修复均有回归用例，
> 全量 1341 passed / 7 skipped，ruff / mypy 全绿。

### 已修（可证实缺陷）

- **W1 `GraphStore.add_edge` 同 key 重复登记破坏邻接索引**：`knowledge/graph.py`，边表按 key 幂等覆盖，
> 但 `_adj` 每次 append——同一篇笔记抽出重复边时 `neighbors` 报重、`overview` 度数虚高；
> 更糟的是 `merge_note` 先 `remove_note` 再重放，`remove` 只删掉一份，**残留的邻接条目指向已不在边表里的边**
> （`query_graph` 会报出已失效的关系）。修：同 key 只更新边表；自环只在唯一端点挂一次；
> `remove_note` 按端点集合删。用例：`test_add_edge_same_key_is_idempotent_in_adjacency`、
> `test_remove_note_leaves_no_stale_adjacency_after_duplicate_add`、`test_self_loop_has_single_adjacency_entry`。
- **W2 `fetch_web` 重定向绕过私网栅栏（SSRF）**：`tools/web.py` 只在初始 URL 上跑 `_assert_public_http_url`，
> 而 `follow_redirects=True`——公开页面 302 到 `http://127.0.0.1/` 即被真实请求。
> 修：`event_hooks={"request": [_guard_request_url]}`，httpx 在重定向循环内对每一跳触发 request 钩子，
> 终点复用同一判据。用例：`test_fetch_web_rejects_private_redirect_target`（MockTransport + 302）。
- **W3 `web_search` 空/空白 query 不短路**：白花一次 Provider 调用，还换回解释不清的 HTTP 错误。
> 修：与 H7（`search_notes` 空 query）同口径，直接返回可自纠错误串。用例：`test_web_search_blank_query_short_circuits`。
- **W4 Provider 响应结构异常时抛裸异常**：Tavily `results: null`、Bocha `data/webPages: null`、条目非对象、
> 字段为 null 会让 `.get` / `.strip()` 抛 AttributeError/TypeError（registry 兜住但错误串难读）。
> 修：结构逐层类型收敛（非 dict/非 list 按空结果）+ 渲染 `str(x or "")`。
> 用例：`test_tavily_tolerates_malformed_payload`、`test_parse_bocha_empty_payload`（扩充）、
> `test_web_search_renders_null_fields_safely`。
- **W5 `discard_worktree` 分支删除失败被静默吞掉**：docstring 承诺「零残留」，实际只把
> `worktree remove` 的结果返回，`branch -D` 失败（被别处检出/权限）时目录没了、分支还在却报成功。
> 修：分支清理失败也进返回错误串。用例：`test_discard_reports_branch_delete_failure`。
- **W6 `read_ledger` 对「合法 JSON 但非对象」行崩溃**：`orchestrator/checkpoint.py` 只 catch
> `JSONDecodeError`，`null`/`[]`/字符串行会让 `record.get` 抛 AttributeError。该函数在启动恢复路径上
> （`server/app.py:1114`、`__main__.py:70`、`tools/spawn.py:557`），一次坏行直接崩会话。
> 修：非 dict 与坏行同处理（跳过），恢复退化为「一无所知」的保守档。用例：
> `test_read_ledger_skips_valid_json_non_object_lines`。

### 登记（理论风险 / 已知限制）

- **W7 `fetch_web` 无总时长上限**：`httpx.Client(timeout=15)` 只约束单次 connect/read，慢速滴流服务器可长期占用连接。
  改判所需证据：出现挂死/线程池占用轨迹；届时改为总时长预算（`httpx.Timeout` 的 read 逐块重置不解决）。
- **W8 `fetch_web` 固定 UTF-8 解码**：忽略响应 `Content-Type` 声明的 charset，声明 GBK 的中文页会乱码。
  无真实错误轨迹，先记；改判证据：真实抓取出现乱码且页面声明了非 UTF-8 charset。
- **W9 `_git` 合并 stdout+stderr**：`worktree.py` 用 `(stdout+stderr).rstrip()` 作为输出，若 git 打 warning
  （如 detached HEAD 提示）可能污染 `rev-parse --abbrev-ref HEAD` 之类的解析。本地单仓未观测到，登记。
- **W10 `cleanup_stale_worktrees` 的 `branch -D` 仍静默**：启动回收只返回清理数，分支删除失败不单独报
  （目录已清、计数照加）。属尽力而为的启动路径，不为残分支中断清理；改判证据：残留分支堆积影响 `worktree add`。
- **W11 `query_graph` 的「3 跳内」文案硬编码**：当前与 `MAX_PATH_HOPS=3` 一致；改常量时需同步文案。观察项，不改代码。

### 通读结论（未发现可证实问题）

- **`tools/graph.py` 三原语**：空图短路、别名经 `resolve` 归一到 canonical id 后再输出、未知 action / 缺参 /
  未知实体均返回可自纠错误串。hops 全为内部常量（`path` 的 `MAX_PATH_HOPS=3`、`related_notes` 的 `hops=2`），
  模型参数不可达；BFS 以 `len(trail) >= max_hops` 收口，不存在「超大 hops 漫游」入口。
- **`orchestrator/checkpoint.py::heal` 逐分支语义**：有结果 → 原样回注（不重跑）；已发起 + 只读/幂等 → 允许重做；
  已发起 + 非幂等 → 要求先核验现场；无发起记录 → 「通常没跑过」但仍对非幂等提示核验。
  `tool is None`（MCP 已摘牌）按可重做处理——重做只会得到「工具不存在」，无副作用。heal 自身幂等
  （二次调用 answered 覆盖，补 0 条），无错误分支。
- **`tools/worktree.py`**：合入四态、前置核对、冲突 abort 保主树、产物保守保留、只读检查走 `--no-optional-locks`
  均与文档承诺一致；除 W5/W9/W10 外未见新的可证实缺陷。

---

## 七、第三十轮补读：memory/learned.py + title.py（2026-12-03）

> 关注点：启动与会话开场的隐式行为，单点失败会不会把会话带崩。全量 1343 passed / 7 skipped，
> ruff / mypy 全绿。

### 已修（可证实缺陷）

- **W12 记忆文件读取失败拖垮会话开场**：`memory/learned.py::read_learned` 直接
  `read_text(encoding="utf-8")`——非 UTF-8（手改/编码错）或权限错误抛 UnicodeDecodeError/OSError。
  `read_learned` 被 `agent.build_default_agent` 直接调用，而 server / CLI / github bot 三处
  `build_agent` 调用**均无外层 try**：单个记忆文件坏掉，整场会话起不来。
  修：读取失败记 warning 并返回空列表（降级为「没有可注入记忆」）。
  用例：`tests/test_learned.py::test_read_degrades_on_undecodable_file`。
- **W13 记忆整重写非原子**：`learned.py::_rewrite` 用 `path.write_text` 直接覆盖，写一半被
  kill / 磁盘写满会截断整份记忆（不可逆数据丢失）；并发读者（agent 注入路径不带
  `LEARNED_LOCK`）也可能读到半截文件。修：改用 `core/atomic.atomic_write_text`
  （唯一 tmp 名 + `os.replace`），失败保留原文件。用例：
  `tests/test_learned.py::test_rewrite_is_atomic_and_keeps_original_on_failure`。

### 登记（理论风险 / 已知限制）

- **W14 `summarize_title` 的异常捕获窄于契约**：`memory/title.py` 只捕 `LLMUnavailableError`；
  `RobustLLM` 的 `CircuitOpenError` / `BudgetExceededError`（均为 RuntimeError）与
  `reply.content=None` 都会外抛，与 docstring「任何失败都返回 None」不符。
  唯一生产调用点 `orchestrator/assemble.py:205` 有 `except Exception` 兜底并退回
  `derive_title`，**不会带崩归档或会话**。改判所需证据：新增直接调用方且未加兜底时，
  再改为捕 `Exception`（或显式刷新契约）。

### 通读结论（未发现可证实问题）

- **title.py 的失败隔离**：归档路径的 try/except 覆盖模型异常与坏输出，标题始终落回
  `derive_title`；空会话不烧 LLM（`_transcript` 为空直接 None）。
- **learned.py 的写侧**：`ensure_ids`/`set_statuses`/`update_line*`/`delete_line*`/`sweep_tombstones`
  均在 `LEARNED_LOCK` 内单次读改写；`read_learned` 不取锁，靠 `_rewrite` 的原子替换保证读者
  不见半截文件（W13 修复后成立）。
- **行号版编辑的负索引**：`update_line`/`delete_line` 用 Python 列表下标，负数不会抛 IndexError；
  但 HTTP 面板自 ADR 089 起只走稳定 id（`update_line_by_id`/`delete_line_by_id`），行号版无生产入口，
  不做改动。

---

## 八、第三十一轮补读：memory/consolidate.py + 三份测试语义核对（2026-12-05）

> 关注点：append 落盘契约、与装配层/计划域的联动失败路径。全量 1349 passed / 7 skipped，
> ruff / mypy 全绿（71 source files）。净增 6 条用例。

### 已修（可证实缺陷）

- **W15 单个坏记忆文件永久阻断固化**：`consolidate._load_known` 直接 `read_text`，非 UTF-8
  手改/权限错误抛 UnicodeDecodeError/OSError。固化在 `settle_session` 的旁路里，异常被当成
  可重试失败（ok=False、游标不推进）——之后每次收尾都撞同一面墙，记忆一条也进不来
  （与 W12 的读侧同族，但这里是写侧入口）。修：新增 `_read_known_text`，读失败 warning +
  跳过该文件，其余对照材料照常拼装。用例：
  `tests/test_consolidate.py::test_corrupt_known_file_does_not_block_consolidation`。
- **W16 去重序号解析把散文数字当裁决**：`_parse_int_list` 旧实现「剥围栏 + 抓所有数字」，
  与 docstring 的「非法文本 → 空列表（宁漏勿误删）」相反——模型回「共 2 条，无需取代」
  会被读成 `[2]`，把一条无关旧记忆打上 `[被取代]`（不可逆污染）。修：只认显式整数数组
  （容忍围栏与数组两侧散文），其余一律空列表。用例：
  `test_parse_int_list_only_accepts_explicit_array`。
- **W17 坏行参与过期/取代产生假账**：`_expire_perishable` 与 `_supersede_duplicates` 会把
  `read_learned` 带出的手写坏行（date=None）纳入可标记池；而 `_restamp_status` 对坏行原样
  返回（没日期位置挂不上状态 tag）——结果是「报告已过期/已取代 N 条、文件一字未动」，且
  每轮固化重复报同一条。修：两条出口都只把规范行（date 非 None）交给规则/模型，坏行不参与
  计数、不白烧取代调用。用例：`test_expire_skips_unparseable_lines`、
  `test_supersede_skips_unparseable_lines`。
- **W18 「驳回」计数与「未配置位置丢弃」双计**：未配置 user_memory_path 时，用户级条目先被
  过滤出 `entries`、随后单列「另有 N 条…丢弃」，但「驳回」公式仍用过滤后的 `entries`，
  同一条被报两次（且明明是审查放行的）。修：驳回数扣掉 `dropped_unplaced`，原因分开说不混报。
  断言补在 `test_user_scope_dropped_when_unconfigured`（`驳回 0 条`）。
- **W19 计划失败台账写失败会把已归档的收官报成工具失败**：`tools/plan.py::_record_failures`
  在 `board.finish_plan` 成功（计划已不可逆转档）之后直接 `open("a")` 写台账，OSError 上抛
  → registry 兜底成「错误：工具执行失败」；模型据此重试 finish_plan 只会撞「没有活跃计划」，
  真正丢的是这次收官的结论。台账是派生索引（读侧 `_check_history` 对缺席/坏文件同款宽容），
  修：写失败 warning 不阻断收官。用例：
  `tests/test_plan.py::test_finish_plan_survives_ledger_write_failure`。

### 登记（理论风险 / 已知限制）

- **W20 append 无 fsync，与游标推进的持久化顺序未保证**：`_append` 用缓冲写追加行，随后
  `settle_session` 推进 `consolidated_upto` 并原子落盘。正常进程退出由 OS 回写兜住；但断电/
  整机崩溃窗口内可能「游标已推进、记忆行未落盘」→ 该批记忆永久丢失。全仓写点同款（无 fsync
  约定），单为此处加 fsync 会把每次收尾变成同步盘写，收益需真实证据。改判所需证据：出现
  「游标已推进但对应 learned 行缺失」的实盘（如断电后审计对不上），或用户明确要求落盘
  持久性等级。
- **W21 取代标记先于本批 append**：`_supersede_duplicates` 先给旧条目打 `[被取代]`，随后
  `_append` 才写新条目；若 append 抛 OSError，旧条目已退出召回而新内容还没落盘。本次未改
  顺序（先 append 再取代会让刚写的新行进入 active 池、可能被模型自我取代；拆成「先算后落」
  要动两次调用/两份快照）。既有兜底：异常 → ok=False、游标不推进，下次收尾重烧同一批可自愈
  （P2-7「宁可重复」取舍）。改判所需证据：出现「旧条目已被取代但新条目长期缺失」的实盘，
  或 append 失败率可观测地非零。

### 测试语义核对（只补关键缺口，不为覆盖率造用例）

- **test_plan.py**：已锁状态机、终态锁、in_progress 不可退回、skipped/failed 必带 note、
  悬空/空总结拒收官、修订需 reason、孤儿事件 fold、序列化 roundtrip、预算扩容、失败台账、
  召回/x-ray、收官回验六档。缺口两条：**修订强制显式 status**（append 修订的审计契约）与
  **台账写失败不阻断收官**（W19）——各补 1 条；tools 作用域语义在 test_plan_scope.py 已覆盖。
- **test_compressor.py**：窗口落 user、孤儿防御、M18 单调性、死区不丢消息、阈值零成本复用、
  决定节缺失/轨迹丢失 warning、文件清单成败核对、孤儿裁剪均已锁；未发现关键语义缺口，未加用例。
- **test_learned.py**：解析宽容（坏行/空行/缺文件/非 UTF-8）、原子重写失败保原文件、行号与
  稳定 id 双协议、tombstone/状态/物理回收、懒迁移幂等、并发删 id 不串行、面板四类端点与
  乐观锁 409/删后 404 均已锁；未发现关键语义缺口，未加用例。
- **consolidate 自身**：既有 30+ 条用例覆盖管线五段与各闸门；本批新增 4 条只补上述失败路径。

### 通读结论（未发现可证实问题）

- **`_append` 的落盘形状**：一行一写、`LEARNED_LOCK` 内批量完成；`format_line` 是写读两侧
  单一真值源，tag 顺序固定（[已验证] 在来源 tag 前），`sid` 空时逐字节回到 053 之前。
- **装配层联动**：`settle_session` 对 consolidate 的异常统一兜底为 ok=False、游标不推进，
  不会带崩会话；`_merge` 的「前缀共享才推进」逻辑正确（W15/W21 是其中两条失败路径的收口）。
- **`_apply_verdicts` 的对账**：keep 取萃取原文、edit 显式留痕、幻觉 id/重复裁决/未裁决/
  非法裁决/缺改稿各有独立计数与文案，未发现新的可证实缺陷。
- **`memory_footprint` / `maintain_memory`**：计量与注入同式（`len(render(e))`），预算读取
  每次求值、0 折 1；超限只清老墓碑，不碰在用条目，与 ADR 078 的权限边界一致。

---

## 九、第三十二轮收尾：剩余测试缺口 + W20/W21 取证 + agent.yml（2026-12-05）

> 口径：测试只补「真锁不住」的关键语义；W20/W21 只取证不改代码；工作流不做声明级猜测。
> 全量 1351 passed / 7 skipped，ruff / mypy 全绿（71 source files）。净增 2 条用例。

### 测试缺口核对（只补 2 条）

- **test_app.py 的 cancel/resume 分支**：核对通过，未加用例。已锁分支——
  Run 完成后再 cancel 409（`test_run_lifecycle_create_stream_complete_cancel`）、
  running Run cancel 置 `cancel_requested`（`test_cancel_interrupts_running_run`）、
  未知 Run cancel 404、`waiting_approval` Run cancel 后事件流收 `run.cancelled`
  （`test_sync_run_timeout_returns_trackable_run`）、Task 终态 cancel/resume 均 409
  （`test_task_terminal_rejects_cancel_and_resume`）。运行中取消的「请求已受理、终态归
  worker」语义在 `test_queue.py::test_cancel_running_task_reports_request_not_terminal`；
  resume 的并发准入与重跑语义在 `test_queue.py` / `test_durable_retry.py` / `test_run_store.py`——
  本文件只是入口分支，没有再补重复用例。
- **test_notes.py**：补 1 条 `test_note_tools_refuse_escape_and_bad_names`。围栏本体
  （`resolve_note_path`）已由面板用例锁定；缺的是**工具侧翻译**——把 ValueError 翻成
  「拒绝：…」自纠串而不是 registry 兜底的「工具执行失败」。越界/子目录/非 md 三档 +
  拒写不落盘。
- **test_tools_history.py**：补 1 条 `test_history_empty_query_and_out_of_range_are_self_correctable`。
  空检索词、负起点、越界起点、count 越界四个自纠分支此前无断言；这些是模型最常点错的
  路径，错误文案即提示词（M5 反馈环）。
- **test_mcp.py**：核对通过，未加用例。工具发现/调用/沙箱越界/symlink/业务错误转字符串/
  前缀冲突/close/畸形 `tools` 列表与非对象条目/is_alive/死服快速失败与两次摘牌/自愈/
  官方 SDK 互操作/复杂 schema 均已锁；传输层 HTTP 细节由 test_mcp_http.py 覆盖。

### W20/W21 取证（只取数，不改代码）

临时脚本 `/tmp/w20_evidence.py`（未入库）在真实仓库与本机文件系统上跑出：

| 观测 | 结果 | 说明 |
|---|---|---|
| 正常 append | 2000 次 / 4 线程 → **0 失败**，落盘 2000 行，0.072s | `LEARNED_LOCK` 串行化后无并发写入失败 |
| 注入只读目录 | 50 次 → **50 次 OSError（100%）** | 失败是确定性且可见的，由 `settle_session` 转 ok=False、游标不推进 |
| append 后进程硬退出 | 3 次 ×20 行 → 20/40/60 行全在 | 每行 close 后进页缓存；**进程崩溃不是丢数据窗口** |
| 真实对账 | 103 会话 / 27 个游标>0 / 16 个 sid 有落盘行 / **0 个「有行但游标=0」** | 未观察到 W21 的「写了但游标没推进」痕迹 |
| 游标>0 但零行 | 11 个会话 | 与「审查全驳回/易腐全拦」的正常零产出不可区分，不是丢记忆证据 |
| 行格式 | 75 行中 9 行为手写行（非 `- [`） | 手写宽容语义正常；W17 已确保它们不参与状态标记 |
| sid 无对应会话文件 | 0 | 来源 tag 没有孤儿 |

结论：**数据不支持引入 fsync 或两阶段落盘**。正常路径零失败；失败只在注入文件系统错误时
出现且会被游标机制转成重试；进程级崩溃不丢已关文件。剩余的「断电/整机崩溃」窗口在本机
无法复现，也没有真实故障轨迹。W20/W21 维持登记，不造复杂度；若将来出现「游标已推进但
对应 learned 行缺失」或「旧条目已取代但新条目长期缺失」的实盘，再按台账写明的改判证据回头。

### `.github/workflows/agent.yml`

- **此前「未读」的理由已不成立**：第三十二轮复核时 Read 工具可正常读取全文（86 行），
  敏感路径限制未复现。按「不做声明级猜测」的口径，本轮做的是全文读取而非声明推定。
- **触发/闸门**：`issues[labeled]` 仅 `label.name == 'agent'`；`issue_comment[created]`
  要求正文含 `@facta`、非 PR 评论、作者关联属 OWNER/MEMBER/COLLABORATOR；`pull_request[opened,
  synchronize]` 要求 `head.repo.full_name == github.repository`（fork 不触发）。
- **并发/权限/秘密**：同 issue/PR 串行（`cancel-in-progress: false`）；`contents/pull-requests/
  issues: write`；PAT `FACTA_BOT_TOKEN`（注释解释为何不用 `GITHUB_TOKEN`：防递归导致 bot PR 无 CI）
  + `DEEPSEEK_API_KEY`；`timeout-minutes: 30` 总闸。
- **结论：未见可证实缺陷**。1 条观察项（不改）：注释写「评论 `@facta fix`」，闸门实际只判
  正文含 `@facta`——但对仓库成员开放、成本可控，且更宽松的触发词可能是刻意留白（`@facta`
  后接自然语言），无证据前不动。

### 通读结论

- 测试面已无台账「五」列出的缺口；本轮只补 2 条断言，其余均为核对通过。
- W20/W21 的取证把「理论风险」压到「仅断电窗口 + 无实盘」，结论是不改。
- 代码面与工作流均已完成读取；巡检主体可进入收尾阶段（见评审「下轮三件事」）。

---

## 十、第三十三轮：零条目抽样 + 收口冻结（2026-12-05）

> 巡检到此**冻结**。收口页（一页版）见
> [docs/reviews/patrol-closeout-2026-12-05.md](reviews/patrol-closeout-2026-12-05.md)：
> 87 项全量状态、20 项未决登记与再评估条件、W20/W21 可对账口径、冻结后方向。
> 本批无代码改动、无新增用例；全量 1351 passed / 7 skipped 基线不变。

### 零条目会话抽样（11 → 抽 3，确认不是漏记）

11 个「游标>0 但该 sid 无落盘行」的会话按内容持久性归类后抽 3 个逐条复核：

- **`20261031-134725` 分批统计 .py 文件数量**：结果为「8 个 / 9 个」这类计数，被 ADR 045 易腐禁令
  明确拦截（「共 N 个/文件」）；且开场召回已注入同类记忆，去重闸也成立 → **正常零产出**。
- **`20260929-114226` 测试待办增删**：临时待办 #9/#10 的增删与 `/tmp` 清理测试，属瞬时状态
  （摘要里的「当前未完成 5 条」同样是计数）→ **正常零产出**。
- **`20260929-114434` RAG/Embedding/向量库笔记**：总结既有笔记、检索向量库、新建
  《语义检索链路.md》——持久产物已落在笔记里，无项目决定/约束/用户偏好，摘要内容属「已知记忆」
  → **正常零产出**。

其余 8 个同族（天气/时间闲聊 3、笔记问答 3、能力介绍 1、mock 1），均无「跨会话仍成立且以后
用得上」的项目事实。结论：**未发现漏记**；零条目是入口三问 + 易腐禁令 + 去重闸的正常结果。

### W20/W21 观测口径（可对账、可 grep，不加运行时代码）

- **W20（报告新增 N>0 但行数未增）**：收尾前后各跑
  `grep -ho '\[固化:[^]]*\]' data/learned/*.md | sort | uniq -c`，与收尾报告里的「新增 N 条」
  对账；增量 < N 才命中。**「游标>0 且零行」本身不是证据**（本轮 11 个全是正常零产出）。
- **W21（有被取代标记但无同日新行）**：
  `for d in $(grep -ho '\[被取代:[0-9-]*\]' data/learned/*.md | sed 's/.*://;s/]//' | sort -u); do …`
  检查事件日 D 是否至少有一条同日创建的仍在用行；当前真实资产**尚无 `[被取代]` 事件**（合法空集，
  循环 0 命中），口径已备好，首次出现取代时即可对账。

### 冻结裁定

- 代码面、测试面、工作流均已覆盖；H/M/L/W 共 87 项中 67 项已修/结案（含 M5 部分修），
  20 项按「等真实运行证据 / 已声明取舍」登记，均写明再评估条件。
- 此后不再主动扫代码；出现新运行证据（RSS 归因、MCP 4xx 烧轮次、挂死轨迹、落盘增量对账不合）
  时按收口页第 2 节的条件恢复巡检。
