"""ADR 122：Run 级自动续跑（轮级安全点 + 宿主恢复器）的离线验收。

三组不变量：
  ① 规划器只做纯判定：终态不碰、任务归属交还任务队列、新近性/时效/次数
     逐条收口，且**开关默认 off 时一条都不恢复**；
  ② 安全点写入顺序不可反（先 save 底片、再 append round）——反过来会出现
     「账本说有安全点、盘上却没有」；
  ③ 恢复动作 = 同一会话起新 Run（旧 Run 保持 interrupted），账本追加不截断，
     审批索引让 heal 分得清「卡在审批」与「执行了没结果」。
"""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import facta.server.app as app_mod
from facta.core.llm import ScriptedLLM
from facta.core.telemetry import UsageLedger
from facta.core.types import Message
from facta.memory.store import Session, SessionStore
from facta.memory.todos import TodoStore
from facta.orchestrator.agent import Agent
from facta.orchestrator.assemble import AppContext, ensure_persona
from facta.orchestrator.checkpoint import (
    CheckpointWriter,
    Ledger,
    has_pending_calls,
    heal,
    read_ledger,
)
from facta.orchestrator.resume import (
    REASON_ATTEMPTS,
    REASON_INCONSISTENT,
    REASON_MANUAL,
    REASON_SUPERSEDED,
    REASON_SWITCH_OFF,
    REASON_TASK_ENDED,
    REASON_TASK_PAUSED,
    REASON_WINDOW,
    plan_boot_resume,
)
from facta.orchestrator.task import TASK_BLOCKED, TASK_QUEUED, Task, TaskStore
from facta.server.app import create_app
from facta.server.run_log import RunLog
from facta.server.run_store import RunStore
from facta.tools.registry import Tool, ToolRegistry

_NOW = 1_800_000_000.0


def _meta(
    run_id: str = "r1",
    sid: str = "20260101-000000",
    created: float = _NOW,
    task_id: str = "",
    policy: str = "auto",
    attempt: int = 0,
    status: str = "running",
    mode: str = "chat",
) -> dict:
    return {
        "run_id": run_id,
        "session_id": sid,
        "task_id": task_id,
        "status": status,
        "title": "t",
        "created_at": created,
        "mode": mode,
        "repo_root": "",
        "steer_pending": "",
        "resume": {"policy": policy, "attempt": attempt, "from": "", "reason": ""},
    }


# ── 规划器：开关与终态 ──────────────────────────────────────


def test_switch_off_by_default_never_resumes(monkeypatch):
    monkeypatch.delenv("FACTA_RUN_AUTO_RESUME", raising=False)
    [d] = plan_boot_resume([_meta()], [], _NOW)
    assert d.resume is False
    assert d.reason == REASON_SWITCH_OFF
    assert d.write_status == "interrupted"


def test_terminal_run_is_never_touched():
    assert plan_boot_resume([_meta(status="completed")], [], _NOW, switch="all") == []
    assert plan_boot_resume([_meta(status="failed")], [], _NOW, switch="all") == []
    assert plan_boot_resume([_meta(status="cancelled")], [], _NOW, switch="all") == []


def test_chat_switch_resumes_chat_run_with_params():
    meta = _meta(attempt=1, mode="review")
    [d] = plan_boot_resume([meta], [], _NOW, switch="chat")
    assert d.resume is True
    assert (d.run_id, d.session_id, d.mode, d.attempt) == ("r1", "20260101-000000", "review", 1)
    assert d.write_status == "interrupted"


def test_done_line_reconciles_meta_without_rerun():
    ledger = Ledger(done={"r1": "completed"})
    [d] = plan_boot_resume(
        [_meta()], [], _NOW, switch="chat", ledger_of=lambda _sid: ledger
    )
    assert d.resume is False
    assert d.write_status == "completed"   # 按账本 done 行修元快照
    assert d.reason == ""


# ── 规划器：归属 ────────────────────────────────────────────


def _task(tid: str = "t1", sid: str = "20260101-000000", status: str = TASK_QUEUED) -> Task:
    return Task(task_id=tid, goal="g", session_id=sid, status=status)


def test_task_owned_run_is_handed_to_task_queue():
    [d] = plan_boot_resume(
        [_meta(task_id="t1")], [_task()], _NOW, switch="all"
    )
    assert d.resume is False
    assert d.write_status == "interrupted"
    assert d.reason == ""     # 非放弃：由 _task_worker 起新 Run


def test_legacy_run_on_live_task_session_is_handed_over():
    [d] = plan_boot_resume([_meta()], [_task()], _NOW, switch="chat")
    assert d.resume is False and d.reason == ""


def test_task_ended_or_missing_abandons():
    for tasks, reason in (
        ([], REASON_TASK_ENDED),
        ([Task(task_id="t1", goal="g", status="done")], REASON_TASK_ENDED),
        ([Task(task_id="t1", goal="g", status="cancelled")], REASON_TASK_ENDED),
    ):
        [d] = plan_boot_resume([_meta(task_id="t1")], tasks, _NOW, switch="all")
        assert d.resume is False and d.reason == reason


def test_task_blocked_is_only_closed():
    [d] = plan_boot_resume(
        [_meta(task_id="t1")],
        [Task(task_id="t1", goal="g", status=TASK_BLOCKED)],
        _NOW,
        switch="all",
    )
    assert d.resume is False and d.reason == REASON_TASK_PAUSED


# ── 规划器：新近性 / 现场 / 策略 / 时效 / 次数 ──────────────


def test_newer_run_in_same_session_supersedes_old():
    metas = [_meta(run_id="old", created=_NOW - 100), _meta(run_id="new", created=_NOW - 10,
                                                          status="completed")]
    [d] = plan_boot_resume(metas, [], _NOW, switch="chat")
    assert d.run_id == "old" and d.reason == REASON_SUPERSEDED


def test_inconsistent_ledger_round_is_not_resumed():
    ledger = Ledger(rounds=[{"type": "round", "run_id": "r1", "n": 9, "last_id": "c9"}])
    [d] = plan_boot_resume(
        [_meta()], [], _NOW, switch="chat",
        ledger_of=lambda _sid: ledger, session_len=lambda _sid: 4,
    )
    assert d.reason == REASON_INCONSISTENT


def test_consistent_round_still_resumes():
    ledger = Ledger(rounds=[{"type": "round", "run_id": "r1", "n": 4, "last_id": "c4"}])
    [d] = plan_boot_resume(
        [_meta()], [], _NOW, switch="chat",
        ledger_of=lambda _sid: ledger, session_len=lambda _sid: 6,
    )
    assert d.resume is True


def test_manual_policy_skipped_by_auto():
    [d] = plan_boot_resume([_meta(policy="manual")], [], _NOW, switch="all")
    assert d.resume is False and d.reason == REASON_MANUAL


def test_window_and_attempts():
    [old] = plan_boot_resume([_meta(created=_NOW - 25 * 3600)], [], _NOW, switch="chat")
    assert old.reason == REASON_WINDOW
    [tired] = plan_boot_resume([_meta(attempt=2)], [], _NOW, switch="chat")
    assert tired.reason == REASON_ATTEMPTS


# ── 轮级安全点（checkpoint） ────────────────────────────────


def _dangling(ids=("c1",), name: str = "tick") -> Session:
    session = Session()
    session.messages = [
        Message(role="user", content="跑一下"),
        Message(role="assistant", content="",
                tool_calls=[{"id": cid, "name": name, "arguments": "{}"} for cid in ids]),
    ]
    return session


def test_has_pending_calls_variants():
    session = Session()
    assert has_pending_calls(session.messages) is False
    session.messages = [Message(role="user", content="hi"),
                        Message(role="assistant", content="done")]
    assert has_pending_calls(session.messages) is False
    session = _dangling(("c1", "c2"))
    assert has_pending_calls(session.messages) is True
    session.messages.append(Message(role="tool", tool_call_id="c1", content="ok"))
    assert has_pending_calls(session.messages) is True     # 半批：仍不是安全点
    session.messages.append(Message(role="tool", tool_call_id="c2", content="ok"))
    assert has_pending_calls(session.messages) is False


def test_round_committed_after_save_and_only_when_batch_closes(tmp_path):
    path = tmp_path / "s.jsonl"
    session = _dangling(("c1", "c2"))
    rounds_seen_at_save: list[bool] = []

    def save() -> None:
        lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
        rounds_seen_at_save.append(any(x.get("type") == "round" for x in lines))

    writer = CheckpointWriter(path, save, session=session, round_commit=True)
    writer.begin("r-new")
    writer.on_event("tool_started", {"id": "c1", "name": "tick"})
    session.messages.append(Message(role="tool", tool_call_id="c1", content="一"))
    writer.on_event("tool_result", {"id": "c1", "name": "tick", "result": "一"})
    assert not [r for r in read_ledger(path).rounds]   # 半批：没有安全点
    session.messages.append(Message(role="tool", tool_call_id="c2", content="二"))
    writer.on_event("tool_result", {"id": "c2", "name": "tick", "result": "二"})

    ledger = read_ledger(path)
    [round_rec] = ledger.rounds
    assert round_rec["run_id"] == "r-new"
    assert round_rec["n"] == len(session.messages)
    assert round_rec["last_id"] == "c2"
    # 写入顺序：save 时账本里还没有 round（先存底片、再 append round）
    assert rounds_seen_at_save[-1] is False


def test_round_commit_disabled_by_flag(tmp_path):
    path = tmp_path / "s.jsonl"
    session = _dangling(("c1",))
    writer = CheckpointWriter(path, lambda: None, session=session, round_commit=False)
    writer.begin("r")
    session.messages.append(Message(role="tool", tool_call_id="c1", content="ok"))
    writer.on_event("tool_result", {"id": "c1", "name": "tick", "result": "ok"})
    assert read_ledger(path).rounds == []


def test_resume_appends_instead_of_truncating(tmp_path):
    path = tmp_path / "s.jsonl"
    writer = CheckpointWriter(path, lambda: None)
    writer.begin("r1")
    writer.on_event("tool_started", {"id": "c1", "name": "tick"})
    writer.resume("r2")
    lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert [x["type"] for x in lines] == ["run", "intent", "run"]
    assert [x.get("run_id") for x in lines if x["type"] == "run"] == ["r1", "r2"]
    assert read_ledger(path).intents == {"c1": "tick"}   # 崩溃现场证据一行不丢


def test_read_ledger_parses_round_approval_done(tmp_path):
    path = tmp_path / "s.jsonl"
    path.write_text(
        json.dumps({"type": "round", "run_id": "r1", "n": 3, "last_id": "c1"}) + "\n"
        + json.dumps({"type": "approval", "id": "c1", "approval_id": "a1", "status": "pending"}) + "\n"
        + json.dumps({"type": "done", "run_id": "r1", "status": "completed"}) + "\n",
        encoding="utf-8",
    )
    ledger = read_ledger(path)
    assert ledger.rounds[0]["run_id"] == "r1"
    assert ledger.approvals["c1"] == {"approval_id": "a1", "status": "pending"}
    assert ledger.done == {"r1": "completed"}


# ── heal：审批四档 ──────────────────────────────────────────


def _registry() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(Tool(name="tick", description="副作用", parameters={"type": "object", "properties": {}},
                      func=lambda: "ok"))
    return reg


@pytest.mark.parametrize(
    ("state", "needle"),
    [
        ("pending", "还在等确认"),
        ("approved", "执行结果未知"),
        ("rejected", "已被拒绝"),
        (None, "已发起"),
    ],
)
def test_heal_uses_approval_index(state, needle):
    ledger = Ledger(intents={"c1": "tick"})
    if state is not None:
        ledger.approvals["c1"] = {"approval_id": "a1", "status": state}
    session = _dangling(("c1",))
    assert heal(session, ledger, _registry()) == 1
    assert needle in session.messages[-1].content


def test_heal_prefers_recorded_result_over_approval():
    ledger = Ledger(intents={"c1": "tick"}, results={"c1": "原始结果"},
                    approvals={"c1": {"approval_id": "a1", "status": "approved"}})
    session = _dangling(("c1",))
    heal(session, ledger, _registry())
    assert session.messages[-1].content == "原始结果"


# ── steering 租约 ──────────────────────────────────────────


def test_steer_lease_survives_take_and_clears_on_confirm(tmp_path):
    log = RunLog(tmp_path)
    store = RunStore(log=log)
    run = store.create_if_idle("20260101-000000")
    assert not isinstance(run, str)
    assert run.request_steer("改方向")
    assert log.read_meta(run.run_id)["steer_pending"] == "改方向"
    assert run.take_steer() == "改方向"          # 已进上下文
    assert run.steer_lease == "改方向"           # 租约仍在（落盘成功前不丢）
    assert log.read_meta(run.run_id)["steer_pending"] == "改方向"
    run.confirm_steer()                          # 底片已落盘
    assert run.steer_lease == ""
    assert log.read_meta(run.run_id)["steer_pending"] == ""


def test_run_meta_roundtrip_restores_resume_lease(tmp_path):
    log = RunLog(tmp_path)
    store = RunStore(log=log)
    run = store.create_if_idle(
        "20260101-000000", mode="review", repo_root="/tmp/repo",
        resumed_from="old", resume_attempt=1,
    )
    assert not isinstance(run, str)
    run.request_steer("补充")
    meta = log.read_meta(run.run_id)
    assert meta["mode"] == "review" and meta["repo_root"] == "/tmp/repo"
    assert meta["resume"]["from"] == "old" and meta["resume"]["attempt"] == 1
    restored = store._from_disk(meta, [])
    assert (restored.mode, restored.repo_root, restored.resumed_from) == ("review", "/tmp/repo", "old")
    assert restored.resume_attempt == 1
    assert restored.steer_lease == "补充"


# ── 端到端：启动恢复 / 手动端点 ─────────────────────────────
def _make_ctx() -> AppContext:
    tools = ToolRegistry()

    def build_agent(session: Session, repo_root=None) -> Agent:
        agent = Agent(name="test", system_prompt="测试人设", registry=tools)
        ensure_persona(session, agent)
        return agent

    return AppContext(
        provider="mock",
        ledger=UsageLedger(),
        embedder=None,
        llm=ScriptedLLM([Message(role="assistant", content="接着做完了")]),
        internal_llm=ScriptedLLM([]),
        kb=None,
        store=SessionStore(Path(tempfile_dir()) / "sessions"),
        build_agent=build_agent,
        todos=TodoStore(Path(tempfile_dir()) / "todos.json"),
    )


def tempfile_dir() -> str:
    import tempfile

    return tempfile.mkdtemp()


@pytest.fixture()
def checkpoint_dir(tmp_path, monkeypatch) -> Path:
    """账本目录隔离：app 直接引用 ledger_path，只能换这个符号。"""
    root = tmp_path / "checkpoints"
    monkeypatch.setattr(app_mod, "ledger_path", lambda sid: root / f"{sid}.jsonl")
    return root


def _seed_run(sid: str, run_id: str = "a" * 32, status: str = "running", **kw) -> None:
    tasks = TaskStore()
    run_log = RunLog(tasks.root / "runs")
    meta = _meta(run_id=run_id, sid=sid, status=status, **kw)
    run_log.root.mkdir(parents=True, exist_ok=True)
    run_log._meta_path(run_id).write_text(json.dumps(meta), encoding="utf-8")


def _session(ctx: AppContext, text: str = "把仓库测试跑通") -> str:
    return ctx.store.create(Session(messages=[Message(role="user", content=text)]))


def _wait(predicate, timeout: float = 8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    return predicate()


def test_boot_off_keeps_orphan_as_is(checkpoint_dir):
    ctx = _make_ctx()
    sid = _session(ctx)
    _seed_run(sid)
    client = TestClient(create_app(ctx))
    rows = client.get("/api/runs", params={"session_id": sid}).json()
    assert [r["status"] for r in rows] == ["interrupted"]
    assert rows[0]["resumed_from"] == ""
    # 盘上未收口（与今天一致）：元快照仍是非终态
    meta_path = TaskStore().root / "runs" / ("a" * 32 + ".json")
    assert json.loads(meta_path.read_text(encoding="utf-8"))["status"] == "running"


def test_boot_chat_switch_resumes_into_new_run(checkpoint_dir, monkeypatch):
    monkeypatch.setenv("FACTA_RUN_AUTO_RESUME", "chat")
    ctx = _make_ctx()
    sid = _session(ctx)
    _seed_run(sid)
    client = TestClient(create_app(ctx))

    def _resumed():
        rows = client.get("/api/runs", params={"session_id": sid}).json()
        return [r for r in rows if r["resumed_from"] == "a" * 32 and r["status"] == "completed"]

    assert _wait(_resumed), client.get("/api/runs", params={"session_id": sid}).json()
    old_meta = json.loads(
        (TaskStore().root / "runs" / ("a" * 32 + ".json")).read_text(encoding="utf-8")
    )
    assert old_meta["status"] == "interrupted"     # 旧 Run 不洗白
    new_run_id = _resumed()[0]["run_id"]
    events = client.get(f"/api/runs/{new_run_id}/events")
    assert events.status_code == 200
    assert "接着做完了" in "".join(events.text.splitlines())


def test_manual_resume_endpoint_202_and_guards(checkpoint_dir, monkeypatch):
    monkeypatch.delenv("FACTA_RUN_AUTO_RESUME", raising=False)   # 手动路径不依赖灰度
    ctx = _make_ctx()
    sid = _session(ctx)
    _seed_run(sid, run_id="b" * 32, status="completed")
    _seed_run(sid, run_id="c" * 32, status="running")
    client = TestClient(create_app(ctx))

    ok = client.post(f"/api/runs/{'c' * 32}/resume")
    assert ok.status_code == 202
    body = ok.json()
    assert body["resumed_from"] == "c" * 32 and body["session_id"] == sid
    assert _wait(lambda: client.get("/api/runs", params={"session_id": sid}).json()[0]["status"]
                 in ("completed", "failed", "cancelled"))
    assert client.post(f"/api/runs/{'b' * 32}/resume").status_code == 409   # 已终态
    assert client.post("/api/runs/nope/resume").status_code == 404


def test_manual_resume_rejects_task_and_superseded(checkpoint_dir):
    ctx = _make_ctx()
    sid = _session(ctx)
    _seed_run(sid, run_id="d" * 32, status="running", task_id="t1")
    newer = _meta(run_id="e" * 32, sid=sid, created=_NOW + 10)
    older = _meta(run_id="f" * 32, sid=sid, created=_NOW)
    tasks = TaskStore()
    run_log = RunLog(tasks.root / "runs")
    run_log.root.mkdir(parents=True, exist_ok=True)
    for meta in (newer, older):
        run_log._meta_path(meta["run_id"]).write_text(json.dumps(meta), encoding="utf-8")
    client = TestClient(create_app(ctx))
    assert client.post(f"/api/runs/{'d' * 32}/resume").status_code == 409   # 任务归属
    assert client.post(f"/api/runs/{'f' * 32}/resume").status_code == 409   # 被更新执行取代


def test_manual_resume_reports_missing_skill_or_repo(checkpoint_dir):
    ctx = _make_ctx()
    sid = _session(ctx)
    _seed_run(sid, run_id="1" * 32, status="running", mode="gone-skill")
    meta = json.loads((TaskStore().root / "runs" / ("1" * 32 + ".json")).read_text("utf-8"))
    meta["repo_root"] = str(Path("/nonexistent") / "repo")
    (TaskStore().root / "runs" / ("1" * 32 + ".json")).write_text(json.dumps(meta), encoding="utf-8")
    client = TestClient(create_app(ctx))
    resp = client.post(f"/api/runs/{'1' * 32}/resume")
    assert resp.status_code == 409
    assert "原技能或仓库已不可用" in resp.json()["detail"]


# ── 开关与租约的小件 ────────────────────────────────────────


def test_auto_resume_switch_and_round_commit_env(monkeypatch):
    monkeypatch.setenv("FACTA_RUN_AUTO_RESUME", "chat")
    monkeypatch.delenv("FACTA_ROUND_COMMIT", raising=False)
    assert app_mod.auto_resume_switch() == "chat"
    assert app_mod.round_commit_enabled() is True       # 缺省跟随开关
    monkeypatch.setenv("FACTA_ROUND_COMMIT", "0")
    assert app_mod.round_commit_enabled() is False      # 单独关掉安全点写入
    monkeypatch.setenv("FACTA_RUN_AUTO_RESUME", "whatever")
    assert app_mod.auto_resume_switch() == "off"        # 未知值按 off（保守）


def test_default_candidate_policy_is_manual():
    from facta.orchestrator.resume import default_resume_policy

    assert default_resume_policy() == "auto"
    assert default_resume_policy(headless=True) == "manual"


def test_write_status_missing_meta_returns_false(tmp_path):
    assert RunLog(tmp_path).write_status("no-such-run", "interrupted", "x") is False


def test_next_resume_attempt_reads_meta(tmp_path):
    store = RunStore(log=RunLog(tmp_path))
    run = store.create_if_idle("20260101-000000", resume_attempt=1)
    assert not isinstance(run, str)
    from facta.server.app import _next_resume_attempt

    assert _next_resume_attempt(store, run.run_id) == 2
    assert _next_resume_attempt(store, "") == 1


def test_requeue_on_boot_registers_resume_from_run(tmp_path):
    tasks = TaskStore()
    task = Task(task_id="aa11", goal="g", status="running")
    task.run_ids = ["a" * 32, "b" * 32]
    tasks.save(task)
    run_log = RunLog(tasks.root / "runs")
    run_log.root.mkdir(parents=True, exist_ok=True)
    for run_id, status in (("a" * 32, "running"), ("b" * 32, "completed")):
        meta = _meta(run_id=run_id, status=status)
        run_log._meta_path(run_id).write_text(json.dumps(meta), encoding="utf-8")
    from facta.orchestrator.task import requeue_on_boot

    assert requeue_on_boot(tasks, run_log) == 1
    rolled = tasks.get("aa11")
    assert rolled is not None
    assert rolled.status == TASK_QUEUED
    assert rolled.next_text == ""
    assert rolled.resume_from_run == "a" * 32     # 最后一个非终态 Run（后者已终态）


def test_requeue_on_boot_without_run_log_keeps_old_fallback(tmp_path):
    tasks = TaskStore()
    task = Task(task_id="bb22", goal="g", status="running")
    task.run_ids = ["c" * 32]
    tasks.save(task)
    from facta.orchestrator.task import requeue_on_boot

    assert requeue_on_boot(tasks) == 1
    rolled = tasks.get("bb22")
    assert rolled is not None
    assert rolled.resume_from_run == ""   # 默认关闭：逐字沿用旧回落
