"""R5 PR1 验收：Durable Subtask 的持久记录与只读执行。

只覆盖本 PR 承诺：Task 轮 fan-out 在首次模型调用前建立现场
（record/session/attempt 账本），严格落盘、不静默降级；不测恢复
（reconcile / resume / retry 归 PR2/PR3）。
"""

import json
import threading

import pytest

from facta.core.llm import LLM
from facta.core.telemetry import (
    attribution,
    current_attribution,
    tool_call_scope,
)
from facta.core.types import Message
from facta.memory.store import SessionStore
from facta.orchestrator.checkpoint import StrictCheckpointWriter
from facta.orchestrator.subtask import (
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_RUNNING,
    PersistenceError,
    SubtaskStore,
    new_subtask_id,
)
from facta.tools.registry import Tool, ToolRegistry
from facta.tools.spawn import fan_out_subagents, spawn_subagent

TASK_ID = "task-durable"
RUN_ID = "run-durable"
SESSION_ID = "20260101-000000"
CALL_ID = "call_fanout_1"


class EchoLLM(LLM):
    """无工具假模型：每件子任务一次调用，回显任务书。"""

    name = "echo-durable"

    def __init__(self) -> None:
        self.calls = 0
        self._lock = threading.Lock()

    def generate(self, messages, tools=None) -> Message:
        with self._lock:
            self.calls += 1
        task = next((m.content for m in reversed(messages) if m.role == "user"), "?")
        return Message(role="assistant", content=f"完成[{task}]")


class ToolLLM(LLM):
    """先点一次只读工具、拿到 tool 结果后再收尾的假模型。"""

    name = "tool-durable"

    def __init__(self) -> None:
        self.calls = 0
        self._lock = threading.Lock()

    def generate(self, messages, tools=None) -> Message:
        with self._lock:
            self.calls += 1
        task = next((m.content for m in reversed(messages) if m.role == "user"), "?")
        if any(m.role == "tool" for m in messages):
            return Message(role="assistant", content=f"完成[{task}]")
        return Message(role="assistant", content="", tool_calls=[{
            "id": f"tc_{id(messages)}", "name": "read_file", "arguments": "{}",
        }])


class ProbeLLM(LLM):
    """第一次模型调用时检查盘上现场，用于验证「先持久化、后执行」。"""

    name = "probe-durable"

    def __init__(self, root) -> None:
        self.root = root
        self.seen: list[tuple[dict, dict]] = []

    def generate(self, messages, tools=None) -> Message:
        for directory in sorted(p for p in self.root.iterdir() if p.is_dir()):
            self.seen.append((
                json.loads((directory / "record.json").read_text(encoding="utf-8")),
                json.loads((directory / "session.json").read_text(encoding="utf-8")),
            ))
        task = next((m.content for m in reversed(messages) if m.role == "user"), "?")
        return Message(role="assistant", content=f"完成[{task}]")


def _registry(*tool_names: str) -> ToolRegistry:
    registry = ToolRegistry()
    for name in tool_names:
        registry.register(Tool(
            name=name, description="", parameters={},
            func=lambda **kwargs: "内容", is_readonly=True,
        ))
    return registry


def _fanout(tasks, *, llm, registry=None, call_scope=True):
    registry = registry if registry is not None else ToolRegistry()
    with attribution(TASK_ID, RUN_ID, SESSION_ID):
        if call_scope:
            with tool_call_scope(CALL_ID):
                return fan_out_subagents(tasks, llm=llm, registry=registry)
        return fan_out_subagents(tasks, llm=llm, registry=registry)


def _records() -> list:
    store = SubtaskStore()
    if not store.root.is_dir():
        return []
    return [
        store.load(p.name) for p in sorted(store.root.iterdir())
        if p.is_dir() and store.load(p.name) is not None
    ]


# ---------- T1：正常 fan-out 现场 ----------


def test_task_fanout_creates_full_site():
    llm = EchoLLM()
    out = _fanout(["甲", "乙", "丙"], llm=llm)

    store = SubtaskStore()
    dirs = sorted(p for p in store.root.iterdir() if p.is_dir())
    assert len(dirs) == 3
    records = _records()
    assert {r.ordinal for r in records} == {1, 2, 3}
    assert len({r.batch_id for r in records}) == 1
    for directory, record in zip(dirs, records, strict=True):
        assert (directory / "record.json").is_file()
        assert (directory / "session.json").is_file()
        assert (directory / "checkpoint-attempt-1.jsonl").is_file()
        assert (directory / "events.jsonl").is_file()
        assert record.status == STATUS_COMPLETED
        assert record.attempt == 1
        assert record.active_run_id == ""
        assert record.read_only is True
        assert record.parent_task_id == TASK_ID
        assert record.parent_session_id == SESSION_ID
        assert record.origin_run_id == RUN_ID
        assert record.parent_tool_call_id == CALL_ID
        assert "完成[" in record.result_summary
    assert "3 件，3 完成、0 未完成" in out


# ---------- T2/T3：非 Task 或无父 tool_call 时保持旧路径 ----------


def test_no_task_attribution_stays_legacy():
    llm = EchoLLM()
    out = fan_out_subagents(["甲"], llm=llm, registry=ToolRegistry())
    assert "完成[甲]" in out
    assert not SubtaskStore().root.exists()


def test_no_tool_call_scope_stays_legacy():
    llm = EchoLLM()
    out = _fanout(["甲"], llm=llm, call_scope=False)
    assert "完成[甲]" in out
    assert not SubtaskStore().root.exists()


# ---------- T4：拦截条目不建记录，ordinal 保留原始位置 ----------


def test_blocked_entry_has_no_record_and_keeps_original_ordinal():
    out = _fanout(
        [{"task": "改文件", "tools": ["write_file"]}, "甲", "乙"],
        llm=EchoLLM(),
    )
    assert "已拦截：fan-out 不允许写工具" in out
    records = _records()
    assert {r.ordinal for r in records} == {2, 3}
    assert all(r.status == STATUS_COMPLETED for r in records)


# ---------- T5：原始事件先落子账本，再以 sub.* 外发 ----------


def test_raw_events_go_to_child_ledger_then_parent_stream():
    parent_events: list[tuple[str, dict]] = []
    llm = ToolLLM()
    with attribution(TASK_ID, RUN_ID, SESSION_ID), tool_call_scope(CALL_ID):
        out = fan_out_subagents(
            ["看文件"], llm=llm, registry=_registry("read_file"),
            on_event=lambda t, d: parent_events.append((t, d)),
        )
    assert "完成[看文件]" in out

    record = _records()[0]
    ledger = SubtaskStore().ledger_path(record.subtask_id, 1).read_text(encoding="utf-8")
    kinds = [json.loads(line)["type"] for line in ledger.splitlines() if line.strip()]
    assert kinds.index("intent") < kinds.index("result")

    mapped = [t for t, _ in parent_events]
    assert "sub.tool.started" in mapped and "sub.tool.result" in mapped

    events_text = SubtaskStore().events_path(record.subtask_id).read_text(encoding="utf-8")
    assert "内容" not in events_text          # 审计不复制工具结果全文


# ---------- T6：先持久化、后执行 ----------


def test_initial_session_is_persisted_before_first_model_call():
    store = SubtaskStore()
    llm = ProbeLLM(store.root)
    out = _fanout(["调查甲"], llm=llm)
    assert "完成[调查甲]" in out

    assert len(llm.seen) == 1
    record, session = llm.seen[0]
    assert record["status"] == STATUS_RUNNING
    assert [m["role"] for m in session["messages"]] == ["system", "user"]
    assert session["messages"][1]["content"] == "调查甲"

    final = json.loads(
        (store.root / record["subtask_id"] / "session.json").read_text(encoding="utf-8")
    )
    assert [m["role"] for m in final["messages"]].count("user") == 1   # 不重复任务书


# ---------- T7：初始化落盘失败 → 零模型调用 ----------


def test_initial_persistence_failure_makes_no_model_call(monkeypatch):
    def boom(self, record, session):
        raise PersistenceError("disk full")

    monkeypatch.setattr(SubtaskStore, "create", boom)
    llm = EchoLLM()
    out = _fanout(["甲"], llm=llm)
    assert "durable_unavailable" in out
    assert llm.calls == 0
    assert _records() == []


# ---------- T8：执行中写盘失败 → 立即中止并落 failed ----------


def test_midrun_persistence_failure_aborts_and_marks_failed(monkeypatch):
    import facta.tools.spawn as spawn_mod

    def boom(store, subtask_id, session):
        raise PersistenceError("write failed")

    monkeypatch.setattr(spawn_mod, "_save_sub_session", boom)
    out = _fanout(["看文件"], llm=ToolLLM(), registry=_registry("read_file"))
    assert "durable_unavailable" in out
    records = _records()
    assert len(records) == 1
    assert records[0].status == STATUS_FAILED
    assert records[0].error is not None and records[0].error["kind"] == "persistence"


# ---------- T9：终态写盘失败 → 即使子任务完成也返回失败 ----------


def test_terminal_persistence_failure_reports_unavailable(monkeypatch):
    import facta.tools.spawn as spawn_mod

    def boom(store, subtask_id, session):
        raise PersistenceError("write failed")

    monkeypatch.setattr(spawn_mod, "_save_sub_session", boom)
    out = _fanout(["甲"], llm=EchoLLM())
    assert "durable_unavailable" in out
    records = _records()
    assert records and records[0].status == STATUS_FAILED
    assert records[0].error is not None and records[0].error["kind"] == "persistence"


# ---------- T10：子 Session 不进普通会话清单 ----------


def test_sub_session_not_in_session_list(tmp_path):
    _fanout(["甲"], llm=EchoLLM())
    assert SessionStore(tmp_path / "sessions").list_metas() == []


# ---------- T11：记录字段（工具清单/轮数/只读） ----------


def test_record_fields_reflect_effective_tools_and_clamped_rounds():
    llm = EchoLLM()
    with attribution(TASK_ID, RUN_ID, SESSION_ID), tool_call_scope(CALL_ID):
        fan_out_subagents(
            [{"task": "看文件", "tools": ["read_file"]}],
            llm=llm, registry=_registry("read_file", "list_dir"), max_rounds=99,
        )
    record = _records()[0]
    assert record.tools == ["read_file"]
    assert record.max_rounds == 10
    assert record.read_only is True


# ---------- T12：路径白名单与 attempt 账本互不覆盖 ----------


def test_store_rejects_bad_id_and_attempt_ledgers_stay_separate():
    store = SubtaskStore()
    with pytest.raises(ValueError):
        store.dir("../../etc")

    sid = new_subtask_id()
    store.dir(sid).mkdir(parents=True)
    attempt2 = store.ledger_path(sid, 2)
    attempt2.write_text("keep-me\n", encoding="utf-8")

    StrictCheckpointWriter(store.ledger_path(sid, 1), lambda: None).begin("run-x")

    assert store.ledger_path(sid, 1).is_file()
    assert attempt2.read_text(encoding="utf-8") == "keep-me\n"


# ---------- T13：归因三元组向后兼容 ----------


def test_attribution_defaults_session_id():
    with attribution("t", "r"):
        assert current_attribution() == ("t", "r", "")
    with attribution("t", "r", "s"):
        assert current_attribution() == ("t", "r", "s")


# ---------- T14：普通 spawn_subagent 不产生 durable 现场 ----------


def test_plain_spawn_stays_in_memory():
    with attribution(TASK_ID, RUN_ID, SESSION_ID), tool_call_scope(CALL_ID):
        result, conclusion = spawn_subagent("查 X", llm=EchoLLM(), registry=ToolRegistry())
    assert result.value == "completed"
    assert "完成[查 X]" in conclusion
    assert not SubtaskStore().root.exists()
