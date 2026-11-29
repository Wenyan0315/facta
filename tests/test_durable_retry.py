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
    recovery_operation_id: str = "",
    parent_task_id: str = TASK_ID,
    ordinal: int = 1,
    active_run_id: str = "",
) -> SubtaskRecord:
    sid = new_subtask_id()
    record = SubtaskRecord(
        subtask_id=sid, batch_id="c" * 32,
        parent_task_id=parent_task_id, parent_session_id=SESSION_ID,
        origin_run_id="run-old", parent_tool_call_id="call_old",
        ordinal=ordinal, task_text=task_text,
        tools=["read_file"], max_rounds=3, read_only=True,
        status=status, attempt=attempt,
        result_summary=result_summary, error=error,
        recovery_operation_id=recovery_operation_id,
        active_run_id=active_run_id,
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
    deadline = time.time() + 8
    while time.time() < deadline:
        if client.get(f"/api/tasks/{tid}").json()["status"] == "waiting-steer":
            break
        time.sleep(0.05)
    view = client.get(f"/api/tasks/{tid}/subtasks").json()
    assert len(view) == 1 and view[0]["status"] == "completed"
    text = "\n".join(
        m.content or "" for m in ctx.store.load(
            client.get(f"/api/tasks/{tid}").json()["session_id"],
        ).messages
    )
    assert f"operation {OP[:8]}" in text          # 回执已交付
    assert "旧聚合" not in text                    # 无旧聚合可动（现场即父会话）

    # completed 上 retry → 422；同 operation 重放 → 幂等（不重复执行）
    r3 = client.post(
        f"/api/tasks/{tid}/subtasks/{rec.subtask_id}/retry",
        json={"expected_attempt": 1, "operation_id": OP},
    )
    assert r3.status_code == 200   # 同 op 已终态：幂等返回恢复请求视图
    # 等 r3 的请求被消费掉（回执已交付 → 走普通文本），再验证纯状态矩阵
    deadline = time.time() + 8
    while time.time() < deadline:
        if client.get(f"/api/tasks/{tid}").json()["status"] == "waiting-steer":
            break
        time.sleep(0.05)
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
                 parent_task_id=task.task_id)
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
                "result_summary", "rounds_used", "max_rounds", "artifact_refs"):
        assert key in first
    assert first["active_run_id"] == "run-aaaa1111"
    assert items[2]["error"]["code"] == "E_X"
    # 恢复已排队如实可见（前端据此不给按钮，不得显示「已恢复」）
    assert items[3]["recovery_operation_id"] == "op-queued"
    # U5：列表只暴露记录字段，不含子任务会话内容
    assert set(first) == {f.name for f in fields(SubtaskRecord)}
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
