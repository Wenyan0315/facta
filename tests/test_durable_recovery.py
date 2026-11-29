"""R5 PR2 验收：启动 Reconcile 与父 Run 接管（p1-spec-durable-recovery）。

不变量：
- 恢复不是整批重放：completed 兄弟零新增模型调用，failed 不自动 retry；
- interrupted 原 attempt 续跑：不重复任务书、账本 append-only 不截断、
  同一 attempt 总预算不因重启归零；
- 聚合回填原 tool_call（格式与现状一致、ordinal 对位），已回答不重复回填；
- 对不上不猜：缺件即停，交人（调用方走 stuck）；
- 非 durable 未回答 fan-out 不干预（兼容铁律）。
"""

import json
import time

from facta.core.gateway import GatewayConfig, RobustLLM
from facta.core.llm import LLM
from facta.core.telemetry import CallLedger, UsageLedger, attribution
from facta.core.types import Message
from facta.memory.store import Session
from facta.orchestrator.agent import Agent
from facta.orchestrator.subtask import (
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_INTERRUPTED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    SubtaskRecord,
    SubtaskStore,
    load_subtask_session,
    new_subtask_id,
    reconcile_subtasks,
)
from facta.tools.registry import ToolRegistry
from facta.tools.spawn import (
    TASK_TEMPLATE,
    fan_out_subagents,
    format_fanout_aggregate,
    recover_fanout_barrier,
)

TASK_ID = "task-rc"
RUN_ID = "run-rc"
SESSION_ID = "20260101-000001"
CALL_ID = "call_fanout_rc"
BATCH_ID = "b" * 32


class EchoLLM(LLM):
    """计数假模型：回显最后一条 user 消息（恢复续跑用）。"""

    name = "echo-rc"

    def __init__(self) -> None:
        self.calls = 0

    def generate(self, messages, tools=None) -> Message:
        self.calls += 1
        task = next((m.content for m in reversed(messages) if m.role == "user"), "?")
        return Message(role="assistant", content=f"完成[{task}]")


def _agent() -> Agent:
    return Agent(name="main", system_prompt="sys", registry=ToolRegistry())


def _sub_session(task_text: str, extra: list[Message] | None = None) -> Session:
    s = Session()
    s.messages.append(Message(role="system", content=TASK_TEMPLATE.format(task=task_text)))
    s.messages.append(Message(role="user", content=task_text))
    for m in extra or []:
        s.messages.append(m)
    return s


def _make_record(
    store: SubtaskStore,
    *,
    ordinal: int,
    status: str,
    task_text: str = "查 X",
    extra_msgs: list[Message] | None = None,
    ledger_lines: list[dict] | None = None,
    result_summary: str = "",
    error: dict | None = None,
) -> SubtaskRecord:
    """造一个 durable 子任务现场（含指定状态/底片/账本），返回记录。"""
    sid = new_subtask_id()
    record = SubtaskRecord(
        subtask_id=sid, batch_id=BATCH_ID,
        parent_task_id=TASK_ID, parent_session_id=SESSION_ID,
        origin_run_id=RUN_ID, parent_tool_call_id=CALL_ID,
        ordinal=ordinal, task_text=task_text,
        tools=["read_file"], max_rounds=3, read_only=True,
        status=status, attempt=1,
        result_summary=result_summary, error=error,
        started_at=time.time(),
    )
    store.create(record, _sub_session(task_text, extra_msgs))
    if ledger_lines:
        store.ledger_path(sid, 1).write_text(
            "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in ledger_lines),
            encoding="utf-8",
        )
    return record


def _parent_session(tasks: list) -> Session:
    """父现场：一条未回答的 fan_out tool_call（arguments 用真实形状）。"""
    s = Session()
    s.messages.append(Message(role="system", content="sys"))
    s.messages.append(Message(role="assistant", content="", tool_calls=[{
        "id": CALL_ID, "name": "fan_out_subagents", "index": 0,
        "arguments": json.dumps({"tasks": tasks}, ensure_ascii=False),
    }]))
    return s


# ---------- T1：启动 reconcile ----------


def test_reconcile_marks_non_terminal_and_is_idempotent():
    store = SubtaskStore()
    for status in (STATUS_QUEUED, STATUS_RUNNING, STATUS_COMPLETED,
                   STATUS_FAILED, STATUS_CANCELLED):
        _make_record(store, ordinal=1, status=status)

    assert reconcile_subtasks(store) == 2   # 只动 queued/running
    for record in (store.load(r.subtask_id) for r in _iter(store)):
        if record.status == STATUS_INTERRUPTED:
            assert record.active_run_id == ""
            assert record.attempt == 1
        else:
            assert record.status in (STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELLED)

    assert reconcile_subtasks(store) == 0   # 幂等：interrupted 不重复处理


def _iter(store: SubtaskStore):
    return [
        store.load(p.name) for p in sorted(store.root.iterdir())
        if p.is_dir() and store.load(p.name) is not None
    ]


# ---------- T2：无 pending barrier 零动作 ----------


def test_no_pending_barrier_is_noop():
    store = SubtaskStore()
    _make_record(store, ordinal=1, status=STATUS_INTERRUPTED)
    s = Session()
    s.messages.append(Message(role="assistant", content="你好"))
    llm = EchoLLM()
    before = len(s.messages)

    assert recover_fanout_barrier(
        session=s, agent=_agent(), llm=llm, run_id="run-new", store=store,
    ) is None
    assert llm.calls == 0 and len(s.messages) == before


# ---------- T3：首模型调用前被杀 → 不重复任务书、续跑完成 ----------


def test_resume_before_first_model_call_does_not_duplicate_task():
    store = SubtaskStore()
    rec = _make_record(store, ordinal=1, status=STATUS_INTERRUPTED, task_text="调查甲")
    s = _parent_session(["调查甲"])
    llm = EchoLLM()

    assert recover_fanout_barrier(
        session=s, agent=_agent(), llm=llm, run_id="run-new", store=store,
    ) is None

    assert llm.calls == 1
    final = store.load(rec.subtask_id)
    assert final.status == STATUS_COMPLETED and final.attempt == 1
    sub = load_subtask_session(store, rec.subtask_id)
    assert [m.role for m in sub.messages].count("user") == 1   # 任务书不重复
    tool_msg = s.messages[-1]
    assert tool_msg.role == "tool" and tool_msg.tool_call_id == CALL_ID
    assert "1 件，1 完成、0 未完成" in tool_msg.content


# ---------- T4：intent 落、result 未落 → heal 提示、旧 intent 保留 ----------


def test_resume_with_dangling_intent_heals_and_keeps_old_ledger():
    store = SubtaskStore()
    dangling = Message(role="assistant", content="", tool_calls=[
        {"id": "tc1", "name": "read_file", "arguments": "{}"},
    ])
    rec = _make_record(
        store, ordinal=1, status=STATUS_INTERRUPTED, task_text="看文件",
        extra_msgs=[dangling],
        ledger_lines=[
            {"type": "run", "run_id": RUN_ID},
            {"type": "intent", "id": "tc1", "name": "read_file"},
        ],
    )
    s = _parent_session(["看文件"])
    llm = EchoLLM()

    assert recover_fanout_barrier(
        session=s, agent=_agent(), llm=llm, run_id="run-new", store=store,
    ) is None

    assert store.load(rec.subtask_id).status == STATUS_COMPLETED
    sub = load_subtask_session(store, rec.subtask_id)
    healed = [m for m in sub.messages if m.role == "tool"]
    assert healed and "崩溃恢复" in healed[0].content   # heal 三档提示，不静默重做
    ledger_text = store.ledger_path(rec.subtask_id, 1).read_text(encoding="utf-8")
    rows = [json.loads(line) for line in ledger_text.splitlines() if line.strip()]
    assert {"type": "run", "run_id": RUN_ID}.items() <= rows[0].items()   # 旧 run 段保留
    assert any(r.get("type") == "intent" and r.get("id") == "tc1" for r in rows)
    assert any(r.get("type") == "run" and r.get("run_id") == "run-new" for r in rows)
    assert rows[0]["run_id"] == RUN_ID          # append-only：新 Run 段在后
    assert rec.attempt == 1 and store.load(rec.subtask_id).attempt == 1


# ---------- T5：result 落、session 未带 → 原样回注、不重复执行 ----------


def test_resume_reinjects_persisted_result_without_reexecuting():
    store = SubtaskStore()
    dangling = Message(role="assistant", content="", tool_calls=[
        {"id": "tc1", "name": "read_file", "arguments": "{}"},
    ])
    _make_record(
        store, ordinal=1, status=STATUS_INTERRUPTED, task_text="看文件",
        extra_msgs=[dangling],
        ledger_lines=[
            {"type": "run", "run_id": RUN_ID},
            {"type": "intent", "id": "tc1", "name": "read_file"},
            {"type": "result", "id": "tc1", "name": "read_file", "result": "结果全文"},
        ],
    )
    s = _parent_session(["看文件"])
    llm = EchoLLM()

    assert recover_fanout_barrier(
        session=s, agent=_agent(), llm=llm, run_id="run-new", store=store,
    ) is None

    sub = load_subtask_session(store, _iter(store)[0].subtask_id)
    assert any(m.role == "tool" and m.content == "结果全文" for m in sub.messages)
    assert llm.calls == 1   # 只有收尾一次调用，工具零重复执行


# ---------- T6：仅一中断，completed 兄弟零新增调用；聚合对位 ----------


def test_partial_recovery_aggregates_with_original_ordinals():
    store = SubtaskStore()
    _make_record(store, ordinal=1, status=STATUS_COMPLETED,
                 task_text="甲", result_summary="完成[甲]")
    _make_record(store, ordinal=3, status=STATUS_INTERRUPTED, task_text="丙")
    _make_record(store, ordinal=4, status=STATUS_FAILED, task_text="丁",
                 error={"kind": "model", "message": "子任务失败：模型不可用"})
    s = _parent_session([
        "甲",
        {"task": "改文件", "tools": ["write_file"]},   # 拦截条目（无记录，正常态）
        "丙",
        "丁",
    ])
    llm = EchoLLM()

    assert recover_fanout_barrier(
        session=s, agent=_agent(), llm=llm, run_id="run-new", store=store,
    ) is None

    assert llm.calls == 1   # completed/failed 兄弟零新增模型调用，仅中断者续跑
    aggregate = s.messages[-1].content
    assert aggregate.splitlines()[0] == "〔fan-out 聚合：4 件，2 完成、2 未完成〕"
    assert "[1/4] 完成｜甲" in aggregate
    assert "[2/4] 拦截｜改文件" in aggregate          # 拦截行从 arguments 重建
    assert "[3/4] 完成｜丙" in aggregate              # ordinal 保留原始位置
    assert "[4/4] 失败｜丁" in aggregate


# ---------- T7：failed 不自动 retry ----------


def test_failed_sibling_is_not_retried():
    store = SubtaskStore()
    rec = _make_record(store, ordinal=1, status=STATUS_FAILED, task_text="查甲",
                       error={"kind": "model", "message": "子任务失败：模型不可用"})
    s = _parent_session(["查甲"])
    llm = EchoLLM()

    assert recover_fanout_barrier(
        session=s, agent=_agent(), llm=llm, run_id="run-new", store=store,
    ) is None
    assert llm.calls == 0
    after = store.load(rec.subtask_id)
    assert after.status == STATUS_FAILED and after.attempt == 1   # 不建新 attempt
    assert "失败｜查甲" in s.messages[-1].content


# ---------- T8：回填幂等 ----------


def test_backfill_is_idempotent_for_answered_call():
    store = SubtaskStore()
    _make_record(store, ordinal=1, status=STATUS_COMPLETED,
                 task_text="甲", result_summary="完成[甲]")
    s = _parent_session(["甲"])
    s.messages.append(Message(role="tool", tool_call_id=CALL_ID, content="旧聚合"))
    llm = EchoLLM()
    before = len(s.messages)

    assert recover_fanout_barrier(
        session=s, agent=_agent(), llm=llm, run_id="run-new", store=store,
    ) is None
    assert llm.calls == 0 and len(s.messages) == before   # 已回答不重复回填


# ---------- T9：恢复中再次被杀 → 同 attempt 连续证据，再恢复可完成 ----------


def test_rekill_keeps_same_attempt_and_recovers_again():
    store = SubtaskStore()
    dangling = Message(role="assistant", content="", tool_calls=[
        {"id": "tc1", "name": "read_file", "arguments": "{}"},
    ])
    rec = _make_record(
        store, ordinal=1, status=STATUS_INTERRUPTED, task_text="看文件",
        extra_msgs=[dangling],
        ledger_lines=[
            {"type": "run", "run_id": RUN_ID},
            {"type": "intent", "id": "tc1", "name": "read_file"},
        ],
    )
    # 模拟恢复中再被杀：记录被置回 running（进程死前的状态）
    def _rerun(r):
        r.status = STATUS_RUNNING
        r.active_run_id = "run-new"
    store.transition(rec.subtask_id, expect_status=STATUS_INTERRUPTED, mutate=_rerun)
    assert reconcile_subtasks(store) == 1   # 重启 reconcile 落回 interrupted

    s = _parent_session(["看文件"])
    llm = EchoLLM()
    assert recover_fanout_barrier(
        session=s, agent=_agent(), llm=llm, run_id="run-new-2", store=store,
    ) is None
    after = store.load(rec.subtask_id)
    assert after.status == STATUS_COMPLETED and after.attempt == 1   # 同 attempt 完成
    rows = [
        json.loads(line)
        for line in store.ledger_path(rec.subtask_id, 1).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    kinds = [r["type"] for r in rows]
    assert kinds.count("intent") == 1          # 旧 intent 不重复、不截断
    assert rows[0]["run_id"] == RUN_ID         # 旧现场段全保留


# ---------- T10：恢复用量归新 Run ----------


def test_recovery_usage_attributes_to_new_run():
    inner = EchoLLM()
    calls = CallLedger()
    llm = RobustLLM(inner, UsageLedger(), GatewayConfig(retries=0, cache=False),
                    call_ledger=calls)
    store = SubtaskStore()
    _make_record(store, ordinal=1, status=STATUS_INTERRUPTED, task_text="查甲")
    s = _parent_session(["查甲"])

    with attribution("task-rc", "run-new", SESSION_ID):
        assert recover_fanout_barrier(
            session=s, agent=_agent(), llm=llm, run_id="run-new", store=store,
        ) is None

    entries = calls.entries_for("task-rc")
    assert entries and all(e.run_id == "run-new" for e in entries)


# ---------- T11：对不上 → 不猜、不执行 ----------


def test_mismatch_stops_without_guessing():
    store = SubtaskStore()
    rec = _make_record(store, ordinal=1, status=STATUS_INTERRUPTED, task_text="查甲")
    # (a) 参数损坏
    s = _parent_session(["查甲"])
    s.messages[1].tool_calls[0]["arguments"] = "{broken"
    llm = EchoLLM()
    err = recover_fanout_barrier(
        session=s, agent=_agent(), llm=llm, run_id="run-new", store=store,
    )
    assert err is not None and "不可解析" in err
    assert llm.calls == 0 and store.load(rec.subtask_id).status == STATUS_INTERRUPTED

    # (b) runnable 条目缺记录
    s2 = _parent_session(["查甲", "查乙"])
    err2 = recover_fanout_barrier(
        session=s2, agent=_agent(), llm=llm, run_id="run-new", store=store,
    )
    assert err2 is not None and "对不上" in err2
    assert llm.calls == 0
    assert all(m.role != "tool" for m in s2.messages)   # 无聚合回填


# ---------- T12：非 durable 未回答 fan-out 不干预 ----------


def test_undurable_pending_call_is_left_to_plain_heal():
    s = _parent_session(["查甲"])   # 现场无任何 durable 记录
    llm = EchoLLM()
    before = len(s.messages)

    assert recover_fanout_barrier(
        session=s, agent=_agent(), llm=llm, run_id="run-new", store=SubtaskStore(),
    ) is None
    assert llm.calls == 0 and len(s.messages) == before


# ---------- 聚合格式单真值源（与现状逐字节一致） ----------


def test_aggregate_format_matches_legacy_layout():
    text = format_fanout_aggregate(
        [("甲", "完成", "完成[甲]"), ("乙", "拦截", "已拦截：…")], 1,
    )
    assert text == (
        "〔fan-out 聚合：2 件，1 完成、1 未完成〕\n"
        "[1/2] 完成｜甲\n完成[甲]\n"
        "[2/2] 拦截｜乙\n已拦截：…"
    )


def test_fanout_normal_path_format_unchanged():
    from facta.tools.context import ToolContext
    from facta.tools.spawn import register_spawn_tools

    registry = ToolRegistry()
    ctx = ToolContext(notes_dir=None, llm=EchoLLM())   # type: ignore[arg-type]
    register_spawn_tools(registry, ctx)
    out = fan_out_subagents(
        [{"task": "改文件", "tools": ["write_file"]}, "甲"],
        llm=EchoLLM(), registry=registry,
    )
    assert "〔fan-out 聚合：2 件，1 完成、1 未完成〕" in out
    assert "[1/2] 拦截｜改文件" in out and "[2/2] 完成｜甲" in out
