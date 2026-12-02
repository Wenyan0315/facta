"""R5 PR3 验收：单任务 resume / retry（p1-spec-durable-retry）。

不变量（提案 §7）：
- 状态矩阵逐格：interrupted 只 resume、failed 只 retry（新 attempt）、
  completed resume 只补交付、cancelled 全拒；
- 机器指令走 Task.recovery_request，不走自然语言 next_text；
- operation 幂等：同操作重放不重跑、回执不重复追加；并发不同操作 409；
- retry 新 attempt 旧证据只读保留（session-attempt-<n>.json + 分文件账本）；
- 回执作为新 user 输入交主 Agent，含 operation 幂等标记。
"""

import json
import time

from facta.core.gateway import GatewayConfig, RobustLLM
from facta.core.llm import LLM
from facta.core.telemetry import CallLedger, UsageLedger, attribution
from facta.core.types import Message
from facta.memory.store import Session, save_session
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
    new_subtask_id,
)
from facta.tools.registry import ToolRegistry
from facta.tools.spawn import (
    TASK_TEMPLATE,
    check_recovery_request,
    execute_recovery_request,
)

TASK_ID = "task-rr"
SESSION_ID = "20260101-000002"
OP = "op-00000001"


class EchoLLM(LLM):
    name = "echo-rr"

    def __init__(self) -> None:
        self.calls = 0

    def generate(self, messages, tools=None) -> Message:
        self.calls += 1
        task = next((m.content for m in reversed(messages) if m.role == "user"), "?")
        return Message(role="assistant", content=f"完成[{task}]")


def _agent() -> Agent:
    return Agent(name="main", system_prompt="sys", registry=ToolRegistry())


def _make_record(
    store: SubtaskStore,
    *,
    status: str,
    attempt: int = 1,
    task_text: str = "查甲",
    result_summary: str = "",
    error: dict | None = None,
    max_rounds: int = 3,
    recovery_operation_id: str = "",
    recovery_kind: str = "",
    parent_task_id: str = TASK_ID,
    ordinal: int = 1,
    active_run_id: str = "",
    last_run_id: str = "",
) -> SubtaskRecord:
    sid = new_subtask_id()
    record = SubtaskRecord(
        subtask_id=sid, batch_id="c" * 32,
        parent_task_id=parent_task_id, parent_session_id=SESSION_ID,
        origin_run_id="run-old", parent_tool_call_id="call_old",
        ordinal=ordinal, task_text=task_text,
        tools=["read_file"], max_rounds=max_rounds, read_only=True,
        status=status, attempt=attempt,
        result_summary=result_summary, error=error,
        recovery_operation_id=recovery_operation_id,
        recovery_kind=recovery_kind,
        active_run_id=active_run_id,
        last_run_id=last_run_id,
        started_at=time.time(),
    )
    sub = Session()
    sub.messages.append(Message(role="system", content=TASK_TEMPLATE.format(task=task_text)))
    sub.messages.append(Message(role="user", content=task_text))
    store.create(record, sub)
    return record


def _parent_session() -> Session:
    s = Session()
    s.messages.append(Message(role="tool", tool_call_id="call_old", content="旧聚合"))
    return s


def _execute(store, rec, session, kind, *, op=OP, expected=None, llm=None,
             run_id="run-new"):
    llm = llm or EchoLLM()
    receipt = execute_recovery_request(
        session=session, agent=_agent(), llm=llm, run_id=run_id,
        request={
            "kind": kind,
            "subtask_id": rec.subtask_id,
            "expected_attempt": rec.attempt if expected is None else expected,
            "operation_id": op,
        },
        store=store,
    )
    return receipt, llm


# ---------- T1：状态矩阵（Spec §1 表逐格） ----------


def test_state_matrix():
    store = SubtaskStore()
    cases = {
        "interrupted": _make_record(store, status=STATUS_INTERRUPTED),
        "failed": _make_record(store, status=STATUS_FAILED),
        "completed": _make_record(store, status=STATUS_COMPLETED),
        "cancelled": _make_record(store, status=STATUS_CANCELLED),
    }
    ok = ("", 0)

    def check(rec, kind, op=OP):
        return check_recovery_request(kind, rec, rec.attempt, op)

    assert check(cases["interrupted"], "resume") == ok
    assert check(cases["interrupted"], "retry")[1] == 422   # 崩溃不是失败
    assert check(cases["failed"], "retry") == ok
    assert check(cases["failed"], "resume")[1] == 422
    assert check(cases["completed"], "resume") == ok        # 只补交付
    assert check(cases["completed"], "retry")[1] == 422
    assert check(cases["cancelled"], "resume")[1] == 422
    assert check(cases["cancelled"], "retry")[1] == 422

    # queued/running：同 operation 幂等，不同 operation 409
    running = _make_record(store, status=STATUS_RUNNING, recovery_operation_id="op-a")
    assert check_recovery_request("resume", running, 1, "op-a") == ok
    assert check_recovery_request("resume", running, 1, "op-b")[1] == 409

    # expected_attempt 不符 / 未知操作 / 空 op → 422
    assert check_recovery_request("resume", cases["interrupted"], 99, OP)[1] == 422
    assert check_recovery_request("delete", cases["interrupted"], 1, OP)[1] == 422
    assert check_recovery_request("resume", cases["interrupted"], 1, "")[1] == 422


# ---------- T2：resume 执行（原 attempt，回执带幂等标记） ----------


def test_resume_executes_and_returns_receipt():
    store = SubtaskStore()
    rec = _make_record(store, status=STATUS_INTERRUPTED, task_text="调查甲")
    s = _parent_session()
    receipt, llm = _execute(store, rec, s, "resume")

    assert llm.calls == 1
    assert receipt.startswith("[恢复回执]") and "completed" in receipt
    assert f"operation {OP[:8]}" in receipt        # 幂等标记
    after = store.load(rec.subtask_id)
    assert after.status == STATUS_COMPLETED and after.attempt == 1   # 原 attempt
    assert s.messages[0].content == "旧聚合"       # 旧聚合消息不变


# ---------- T3：retry 执行（新 attempt，旧证据只读保留） ----------


def test_retry_starts_new_attempt_and_preserves_old_evidence():
    store = SubtaskStore()
    rec = _make_record(store, status=STATUS_FAILED, error={"kind": "model", "message": "失败了"})
    old_session = store.session_path(rec.subtask_id).read_text(encoding="utf-8")
    receipt, llm = _execute(store, rec, _parent_session(), "retry")

    assert llm.calls == 1
    assert "attempt 2" in receipt and "completed" in receipt
    after = store.load(rec.subtask_id)
    assert after.attempt == 2 and after.status == STATUS_COMPLETED
    # 旧证据只读保留：旧底片归档、旧账本文件原样、新账本新文件
    archived = store.archived_session_path(rec.subtask_id, 1)
    assert archived.is_file() and archived.read_text(encoding="utf-8") == old_session
    assert store.ledger_path(rec.subtask_id, 2).is_file()
    # 新 Session 从原始任务书重建（user 恰 1 条，旧失败消息不复制）
    new_session = json.loads(store.session_path(rec.subtask_id).read_text(encoding="utf-8"))
    assert [m["role"] for m in new_session["messages"]].count("user") == 1


# ---------- T4：同 operation 重放不重跑、回执不重复追加 ----------


def test_same_operation_replay_is_idempotent():
    store = SubtaskStore()
    rec = _make_record(store, status=STATUS_INTERRUPTED)
    s = _parent_session()
    receipt, llm = _execute(store, rec, s, "resume")
    calls_after_first = llm.calls

    # 已交付（回执在会话里）→ 空串，走普通文本；LLM 零新增
    s.messages.append(Message(role="user", content=receipt))
    replay, _ = _execute(store, rec, s, "resume", llm=llm)
    assert replay == "" and llm.calls == calls_after_first

    # 未交付时重放 → 补交回执，但仍不重跑（只交付不执行）
    s2 = _parent_session()
    rec2 = _make_record(store, status=STATUS_INTERRUPTED)
    receipt2, llm2 = _execute(store, rec2, s2, "resume")
    redeliver, _ = _execute(store, rec2, Session(), "resume", llm=llm2)
    assert redeliver == receipt2 and llm2.calls == 1   # 第二次只交付不执行（LLM 零新增）


# ---------- T5：并发不同 operation → 409（API 层同判据） ----------


def test_concurrent_different_operation_rejected():
    store = SubtaskStore()
    rec = _make_record(store, status=STATUS_RUNNING, recovery_operation_id="op-a")
    err, code = check_recovery_request("resume", rec, 1, "op-b")
    assert code == 409 and "op-a" in err


# ---------- T6：expected_attempt 不符 → 拒绝且零执行 ----------


def test_expected_attempt_mismatch_rejected():
    store = SubtaskStore()
    rec = _make_record(store, status=STATUS_INTERRUPTED)
    receipt, llm = _execute(store, rec, _parent_session(), "resume", expected=99)
    assert "failed——" in receipt and "expected_attempt" in receipt
    assert llm.calls == 0
    assert store.load(rec.subtask_id).status == STATUS_INTERRUPTED   # 记录不变


# ---------- T8：恢复执行用量归新 Run ----------


def test_retry_usage_attributes_to_new_run():
    inner = EchoLLM()
    calls = CallLedger()
    llm = RobustLLM(inner, UsageLedger(), GatewayConfig(retries=0, cache=False),
                    call_ledger=calls)
    store = SubtaskStore()
    rec = _make_record(store, status=STATUS_FAILED)

    with attribution("task-rr", "run-new", SESSION_ID):
        execute_recovery_request(
            session=_parent_session(), agent=_agent(), llm=llm, run_id="run-new",
            request={"kind": "retry", "subtask_id": rec.subtask_id,
                     "expected_attempt": 1, "operation_id": OP},
            store=store,
        )
    entries = calls.entries_for("task-rr")
    assert entries and all(e.run_id == "run-new" for e in entries)


# ---------- T7：API 面（waiting-steer 任务发起 → 新 Run 消费 → 回执进会话） ----------


def test_api_resume_flow_end_to_end(tmp_path):
    from fastapi.testclient import TestClient

    from facta.core.llm import ScriptedLLM
    from facta.core.telemetry import UsageLedger
    from facta.memory.store import SessionStore
    from facta.memory.todos import TodoStore
    from facta.orchestrator.assemble import AppContext, ensure_persona
    from facta.server.app import create_app

    tools = ToolRegistry()

    def build_agent(session: Session, repo_root=None) -> Agent:
        agent = Agent(name="test", system_prompt="测试人设", registry=tools)
        ensure_persona(session, agent)
        return agent

    ctx = AppContext(
        provider="mock", ledger=UsageLedger(), embedder=None,
        llm=ScriptedLLM([Message(role="assistant", content="干完了") for _ in range(8)]),
        internal_llm=ScriptedLLM([]), kb=None,
        store=SessionStore(tmp_path / "sessions"),
        build_agent=build_agent,
        todos=TodoStore(tmp_path / "todos.json"),
    )
    client = TestClient(create_app(ctx))
    # 带 human 契约的任务 → 一轮后 waiting-steer（同 R2 验收路径）
    r = client.post("/api/tasks", json={
        "goal": "修测试",
        "acceptance": [{
            "id": "AC3", "statement": "预览一致", "required": True,
            "evidence": {"kind": "human", "ref": "确认"},
        }],
    })
    assert r.status_code == 202
    tid = r.json()["task_id"]

    deadline = time.time() + 8
    while time.time() < deadline:
        if client.get(f"/api/tasks/{tid}").json()["status"] == "waiting-steer":
            break
        time.sleep(0.05)

    # 造一个 interrupted 子任务现场（parent=本任务），再发起 resume
    store = SubtaskStore()
    rec = _make_record(store, status=STATUS_INTERRUPTED, parent_task_id=tid)
    r = client.post(
        f"/api/tasks/{tid}/subtasks/{rec.subtask_id}/resume",
        json={"expected_attempt": 1, "operation_id": OP},
    )
    assert r.status_code == 200
    assert r.json()["recovery_request"]["kind"] == "resume"

    # 不同 operation 并发 → 409（recovery_request 未消费）
    r2 = client.post(
        f"/api/tasks/{tid}/subtasks/{rec.subtask_id}/resume",
        json={"expected_attempt": 1, "operation_id": "op-other"},
    )
    assert r2.status_code == 409

    # 新 Run 消费请求：回执进会话、记录完成、recovery_request 清空
    # 等「resume 被完整消费」这件事本身——不能只等任务状态回到 waiting-steer：
    # 任务在 resume 之前就已经是 waiting-steer，条件立即为真，后台还没消费请求
    # 时会读到中断现场（IR-20261202-17 的偶发红就是这个窗口）。
    # 也不能只等 record 落 completed：_consume_recovery 先落记录终态、后清
    # Task.recovery_request（durable 契约要求回执先持久化再清请求），两者之间有
    # 一个微秒级窗口，recovery_pending 仍为 True。等「两者都就位」才是消费完成。
    deadline = time.time() + 8
    view = client.get(f"/api/tasks/{tid}/subtasks").json()
    while time.time() < deadline and not (
        view and view[0]["status"] == "completed" and view[0]["recovery_pending"] is False
    ):
        time.sleep(0.05)
        view = client.get(f"/api/tasks/{tid}/subtasks").json()
    assert len(view) == 1 and view[0]["status"] == "completed"
    # P0-3：最近执行段与排队真值来自服务端字段，不靠前端猜
    assert view[0]["last_run_id"] and view[0]["active_run_id"] == ""
    assert view[0]["recovery_pending"] is False
    text = "\n".join(
        m.content or "" for m in ctx.store.load(
            client.get(f"/api/tasks/{tid}").json()["session_id"],
        ).messages
    )
    assert f"operation {OP[:8]}" in text          # 回执已交付
    assert "旧聚合" not in text                    # 无旧聚合可动（现场即父会话）

    # 同 op 跨类型（resume 落下的 operation 拿去 retry）→ 422，明确拒绝复用
    r3 = client.post(
        f"/api/tasks/{tid}/subtasks/{rec.subtask_id}/retry",
        json={"expected_attempt": 1, "operation_id": OP},
    )
    assert r3.status_code == 422
    # 同 op 同类型终态重放 → 200 replayed，返回原结果、不再新建 Run
    r3b = client.post(
        f"/api/tasks/{tid}/subtasks/{rec.subtask_id}/resume",
        json={"expected_attempt": 1, "operation_id": OP},
    )
    assert r3b.status_code == 200
    assert r3b.json()["replayed"] is True
    assert r3b.json()["subtask_status"] == "completed"
    r4 = client.post(
        f"/api/tasks/{tid}/subtasks/{rec.subtask_id}/retry",
        json={"expected_attempt": 1, "operation_id": "op-new"},
    )
    assert r4.status_code == 422   # completed 上 retry 拒绝


# ---------- PR4a：子任务列表视图契约（p1-spec-durable-ui-evidence §1.4） ----------


def _view_app(tmp_path):
    """最小 App：任务预置 waiting-steer，不起 worker，只测列表与操作预检。"""
    from fastapi.testclient import TestClient

    from facta.core.llm import ScriptedLLM
    from facta.memory.store import SessionStore
    from facta.memory.todos import TodoStore
    from facta.orchestrator.assemble import AppContext, ensure_persona
    from facta.server.app import create_app

    tools = ToolRegistry()

    def build_agent(session: Session, repo_root=None) -> Agent:
        agent = Agent(name="test", system_prompt="测试人设", registry=tools)
        ensure_persona(session, agent)
        return agent

    ctx = AppContext(
        provider="mock", ledger=UsageLedger(), embedder=None,
        llm=ScriptedLLM([]), internal_llm=ScriptedLLM([]), kb=None,
        store=SessionStore(tmp_path / "sessions"),
        build_agent=build_agent, todos=TodoStore(tmp_path / "todos.json"),
    )
    return TestClient(create_app(ctx))


def test_subtask_view_contract(tmp_path):
    from dataclasses import fields

    from facta.orchestrator.task import TaskStore

    task_store = TaskStore()
    task = task_store.create("fan-out 任务")
    task.status = "waiting-steer"   # PR3 恢复入口只在此态开放（操作预检要先过这关）
    task_store.save(task)

    store = SubtaskStore()
    # 先起 App 再落记录：启动 reconcile 会把存量 queued/running 迁成 interrupted，
    # 本用例要验证的正是 queued/running 的原始状态矩阵，不能被启动期改写
    client = _view_app(tmp_path)
    # 故意乱序创建：排序由服务端负责（U2）
    _make_record(store, status=STATUS_COMPLETED, task_text="甲", ordinal=1,
                 result_summary="查到 3 条", active_run_id="run-aaaa1111",
                 last_run_id="run-aaaa1111", parent_task_id=task.task_id)
    _make_record(store, status=STATUS_INTERRUPTED, task_text="乙", ordinal=2,
                 parent_task_id=task.task_id)
    _make_record(store, status=STATUS_FAILED, task_text="丙", ordinal=3,
                 error={"code": "E_X", "message": "命令退出码 2"},
                 parent_task_id=task.task_id)
    _make_record(store, status=STATUS_QUEUED, task_text="丁", ordinal=4,
                 recovery_operation_id="op-queued", parent_task_id=task.task_id)

    items = client.get(f"/api/tasks/{task.task_id}/subtasks").json()

    # U2：ordinal 升序，顺序由服务端定（前端不自行排序）
    assert [i["ordinal"] for i in items] == [1, 2, 3, 4]
    # U1 + U3：记录字段完整；所属 Run 是记录真值
    first = items[0]
    for key in ("subtask_id", "status", "attempt", "active_run_id",
                "origin_run_id", "recovery_operation_id", "error",
                "result_summary", "rounds_used", "max_rounds", "artifact_refs",
                "last_run_id", "recovery_pending"):
        assert key in first
    assert first["active_run_id"] == "run-aaaa1111"
    assert first["last_run_id"] == "run-aaaa1111"
    assert items[2]["error"]["code"] == "E_X"
    # 历史 operation 不冒充排队（复审 P0-3）：只有真实待消费请求才置 pending
    assert items[3]["recovery_operation_id"] == "op-queued"
    assert all(i["recovery_pending"] is False for i in items)
    # U5：列表只暴露记录字段 + 派生 pending，不含子任务会话内容
    assert set(first) == {f.name for f in fields(SubtaskRecord)} | {"recovery_pending"}
    assert "messages" not in first
    # U4：queued 上的 resume 由后端 CAS 拒绝（前端矩阵与后端判据一致，不依赖前端自觉）
    r = client.post(
        f"/api/tasks/{task.task_id}/subtasks/{items[3]['subtask_id']}/resume",
        json={"expected_attempt": items[3]["attempt"], "operation_id": "op-new"},
    )
    assert r.status_code == 409
    # 终态 completed 上 retry 同样拒绝（只有 failed 可 retry）
    r2 = client.post(
        f"/api/tasks/{task.task_id}/subtasks/{items[0]['subtask_id']}/retry",
        json={"expected_attempt": items[0]["attempt"], "operation_id": "op-new"},
    )
    assert r2.status_code == 422


def test_subtask_recovery_pending_is_derived_from_task_request(tmp_path):
    """P0-3：pending 只认「当前待消费请求」，历史 operation 不算排队。"""
    from facta.orchestrator.task import TaskStore

    task_store = TaskStore()
    task = task_store.create("待恢复任务")
    task.status = "waiting-steer"
    store = SubtaskStore()
    done = _make_record(store, status=STATUS_COMPLETED, ordinal=1,
                        parent_task_id=task.task_id,
                        recovery_operation_id="op-history", recovery_kind="resume")
    failed = _make_record(store, status=STATUS_FAILED, ordinal=2,
                          parent_task_id=task.task_id)
    task.recovery_request = {
        "kind": "retry", "subtask_id": failed.subtask_id,
        "expected_attempt": 1, "operation_id": "op-pending",
    }
    task_store.save(task)

    client = _view_app(tmp_path)
    items = client.get(f"/api/tasks/{task.task_id}/subtasks").json()
    assert items[0]["subtask_id"] == done.subtask_id
    assert items[0]["recovery_pending"] is False   # 历史 operation 不冒充排队
    assert items[1]["recovery_pending"] is True



def test_subtask_summaries_are_batched_and_scoped_to_parent(tmp_path):
    """任务列表只读聚合：一次请求返回各父任务计数，不泄露任务书或 Session。"""
    from facta.orchestrator.task import TaskStore

    task_store = TaskStore()
    first = task_store.create("多子任务")
    second = task_store.create("独立子任务")
    client = _view_app(tmp_path)
    store = SubtaskStore()
    # 在 App 启动后造记录，避免 running 被启动 reconcile 改成 interrupted。
    _make_record(store, status=STATUS_COMPLETED, parent_task_id=first.task_id, ordinal=1)
    _make_record(store, status=STATUS_FAILED, parent_task_id=first.task_id, ordinal=2)
    _make_record(store, status=STATUS_INTERRUPTED, parent_task_id=first.task_id, ordinal=3)
    _make_record(store, status=STATUS_RUNNING, parent_task_id=first.task_id, ordinal=4)
    _make_record(store, status=STATUS_COMPLETED, parent_task_id=second.task_id, ordinal=1)

    response = client.get("/api/subtask-summaries")
    assert response.status_code == 200
    rows = response.json()
    assert rows[first.task_id]["total"] == 4
    assert rows[first.task_id]["completed"] == 1
    assert rows[first.task_id]["running"] == 1
    assert rows[first.task_id]["attention"] == 2
    assert rows[first.task_id]["batches"] == 1
    assert rows[first.task_id]["updated_at"] > 0
    assert rows[second.task_id]["total"] == 1
    assert rows[second.task_id]["attention"] == 0
    assert "task_text" not in response.text and "messages" not in response.text


# ---------- 复审 P0-2：同 operation 识别先于 expected_attempt CAS ----------


def test_same_operation_replay_precedes_attempt_cas():
    """retry 把 attempt 1→2 后，原 body 重放仍是同一操作：通过且零执行。"""
    store = SubtaskStore()
    running = _make_record(
        store, status=STATUS_RUNNING, attempt=2,
        recovery_operation_id=OP, recovery_kind="retry",
    )
    # 原 body（expected_attempt=1）重放：不能因 CAS 判 422
    assert check_recovery_request("retry", running, 1, OP) == ("", 0)
    # 同 op 跨类型 → 明确拒绝
    assert check_recovery_request("resume", running, 1, OP)[1] == 422
    # 不同 op + 旧 attempt → 仍走 CAS 拒绝
    assert check_recovery_request("retry", running, 1, "op-other")[1] == 422

    terminal = _make_record(
        store, status=STATUS_FAILED, attempt=2,
        recovery_operation_id=OP, recovery_kind="retry",
    )
    assert check_recovery_request("retry", terminal, 1, OP) == ("", 0)


# ---------- 复审 P0-1：回执先持久化，再清恢复请求 ----------


def test_consume_recovery_persists_receipt_before_clearing_request():
    """两个崩溃边界：回执未写 → 补交付一次；已写 → 不重复追加。"""
    from types import SimpleNamespace

    from facta.server.app import _consume_recovery

    store = SubtaskStore()
    rec = _make_record(
        store, status=STATUS_COMPLETED, result_summary="已归档",
        recovery_operation_id=OP, recovery_kind="resume",
    )
    request = {
        "kind": "resume",
        "subtask_id": rec.subtask_id,
        "expected_attempt": 1,
        "operation_id": OP,
    }
    session = Session()
    order: list[str] = []

    class _Store:
        def save(self, session_id, target):
            order.append("session")

    class _Tasks:
        def save(self, target):
            order.append("task")

    task = SimpleNamespace(recovery_request=dict(request))
    run = SimpleNamespace(
        run_id="run-parent", session_id=SESSION_ID,
        cancel_requested=False, emit=lambda *a, **k: None,
    )
    ctx = SimpleNamespace(llm=None, store=_Store())
    agent = _agent()

    def count_receipts():
        return sum(1 for m in session.messages if "恢复回执" in (m.content or ""))

    assert _consume_recovery(ctx, run, session, agent, None, task, _Tasks()) is True
    assert count_receipts() == 1
    assert order == ["session", "task"]        # 回执先落盘，才清请求
    assert task.recovery_request is None

    # 崩溃边界 2：回执已写、请求尚未清理 → 重启再消费不重复追加
    task.recovery_request = dict(request)
    order.clear()
    assert _consume_recovery(ctx, run, session, agent, None, task, _Tasks()) is True
    assert count_receipts() == 1
    assert order == ["task"]                   # 无需再写父会话
    assert task.recovery_request is None


# ---------- 复审 P1：恢复预算与事件归属 ----------


def _write_rounds(store, rec, assistant_rounds):
    s = Session()
    s.messages.append(Message(role="system", content="sys"))
    s.messages.append(Message(role="user", content=rec.task_text))
    for i in range(assistant_rounds):
        s.messages.append(Message(role="assistant", content=f"第 {i + 1} 轮"))
    save_session(s, store.session_path(rec.subtask_id))


def test_resume_budget_exhausted_makes_zero_model_calls():
    """轮次用完的恢复必须零模型调用，并落 failed(kind=budget)。"""
    store = SubtaskStore()
    rec = _make_record(store, status=STATUS_INTERRUPTED, max_rounds=2)
    _write_rounds(store, rec, 2)
    llm = EchoLLM()
    receipt, llm = _execute(store, rec, _parent_session(), "resume", llm=llm)
    assert llm.calls == 0
    assert "预算已耗尽" in receipt
    final = store.load(rec.subtask_id)
    assert final.status == STATUS_FAILED
    assert final.error["kind"] == "budget"
    assert final.rounds_used == 2


def test_resume_with_one_round_left_calls_model_once():
    store = SubtaskStore()
    rec = _make_record(store, status=STATUS_INTERRUPTED, max_rounds=2)
    _write_rounds(store, rec, 1)
    llm = EchoLLM()
    _receipt, llm = _execute(store, rec, _parent_session(), "resume", llm=llm)
    assert llm.calls == 1
    assert store.load(rec.subtask_id).status == STATUS_COMPLETED


def test_events_carry_attempt_run_and_seq():
    """事件必须能归属到执行段：attempt/run_id/seq 齐全，且不抄工具全文。"""
    store = SubtaskStore()
    rec = _make_record(
        store, status=STATUS_RUNNING,
        active_run_id="run-x", last_run_id="run-x",
    )
    store.append_event(rec.subtask_id, "tool_started", {
        "id": "c1", "name": "read_file", "arguments": '{"secret": 1}',
    })
    store.append_event(rec.subtask_id, "tool_result", {
        "id": "c1", "name": "read_file", "result": "长" * 400,
    })
    lines = [
        json.loads(x)
        for x in store.events_path(rec.subtask_id).read_text(encoding="utf-8").splitlines()
    ]
    assert [e["seq"] for e in lines] == [1, 2]
    assert all(e["attempt"] == 1 and e["run_id"] == "run-x" for e in lines)
    assert "arguments" not in lines[0] and "result" not in lines[1]

    # 终态 active 清空后，事件仍归属最近执行段
    store.transition(
        rec.subtask_id, expect_status=STATUS_RUNNING,
        mutate=lambda r: (setattr(r, "status", STATUS_COMPLETED), setattr(r, "active_run_id", "")),
    )
    store.append_event(rec.subtask_id, "recovered", {})
    last = json.loads(
        store.events_path(rec.subtask_id).read_text(encoding="utf-8").splitlines()[-1]
    )
    assert last["run_id"] == "run-x" and last["seq"] == 3
