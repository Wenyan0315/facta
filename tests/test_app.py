"""FastAPI 壳验收：Run 生命周期三接口 + 事件流 + S8a 会话 CRUD。

S8a 起 ctx 不带 session/agent（多会话并发要求「一段对话一套 agent」），
改带 store（会话仓库）+ build_agent（工厂）——本文件的 _make_ctx 因此
从「塞一个 Session 进去」变成「造一个 tmp 目录的仓库 + 一个最小工厂」。
"""

import json
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import facta.server.app as app_mod
from facta import __version__
from facta.core.llm import ScriptedLLM
from facta.core.telemetry import UsageLedger
from facta.core.types import Message
from facta.memory.store import Session, SessionStore
from facta.memory.todos import TodoStore
from facta.orchestrator.agent import Agent
from facta.orchestrator.assemble import AppContext, ensure_persona
from facta.server.app import create_app
from facta.server.run_store import RunStore
from facta.tools.registry import ToolRegistry


@pytest.fixture(autouse=True)
def _isolate_disk_state(tmp_path, monkeypatch):
    """隔离真实磁盘状态：跑 Run 的测试会真落盘（会话 + 记忆）。

    持久状态的系统必须 fixture 隔离（M6.3「测试污染」血案的同款复发，
    那次是它第一次真烧掉用户数据）。S8a 后会话不再有 active 固定位，
    隔离对象从「app 模块的 MEMORY_PATH」变成「SessionStore 的根目录」——
    仓库由 _make_ctx 注入一次性 tmp 目录，这里补还住在模块级的路径常量
    （app.LEARNED_DIR 供记忆面板端点，assemble.LEARNED_DIR 供收官固化）。
    """
    monkeypatch.setattr("facta.server.app.LEARNED_DIR", tmp_path / "learned")
    monkeypatch.setattr("facta.orchestrator.assemble.LEARNED_DIR", tmp_path / "learned")
    # ADR 115：Task 快照落盘（TaskStore 构造时懒取 TASKS_DIR，此处置换生效）
    monkeypatch.setattr("facta.orchestrator.task.TASKS_DIR", tmp_path / "tasks")
    # ADR 078：settle 尾部的 sleep-time 整理会读 user.md（不隔离会摸真 home
    # 的隐私文件，超限时还会真 sweep 它的墓碑——测试副作用不可接受）
    monkeypatch.setenv("FACTA_USER_MEMORY", str(tmp_path / "user.md"))


def _make_ctx(reply: str = "你好！", llm=None, registry=None) -> AppContext:
    """最小 AppContext：ScriptedLLM 回纯文本（不点菜），registry 传 None 也可。

    build_agent 是工厂契约的最小实现：还一个 agent，并顺手保证会话带人设
    （与 assemble 里的真工厂同一条不变量，只是工具集换成注入的 registry）。
    todos 指到 mkdtemp（每次唯一，测试间不串）——避免 todos 端点踩 None。
    """
    tools = registry or ToolRegistry()

    def build_agent(session: Session, repo_root=None) -> Agent:
        agent = Agent(name="test", system_prompt="测试人设", registry=tools)
        ensure_persona(session, agent)
        return agent

    return AppContext(
        provider="mock",
        ledger=UsageLedger(),   # 真账本（ADR 115 分账链路要有账可查）
        embedder=None,
        llm=llm or ScriptedLLM([Message(role="assistant", content=reply)]),
        internal_llm=ScriptedLLM([]),
        kb=None,
        store=SessionStore(Path(tempfile.mkdtemp()) / "sessions"),
        build_agent=build_agent,
        todos=TodoStore(Path(tempfile.mkdtemp()) / "todos.json"),
    )


def _make_client(reply: str = "你好！") -> TestClient:
    return TestClient(create_app(_make_ctx(reply)))


def test_web_project_registration_uses_task_git_root(tmp_path, wt_git_repo, monkeypatch):
    monkeypatch.setattr("facta.projects.PROJECTS_DIR", tmp_path / "projects")
    client = _make_client()
    subdir = wt_git_repo / "docs"
    subdir.mkdir(exist_ok=True)
    outside_git = tmp_path / "plain"
    outside_git.mkdir()

    refused = client.post("/api/projects", json={
        "name": "invalid",
        "repo_root": str(outside_git),
        "require_git_workspace": True,
    })
    assert refused.status_code == 400
    assert client.get("/api/projects").json()["projects"] == []

    registered = client.post("/api/projects", json={
        "name": "文档项目",
        "repo_root": str(subdir),
        "require_git_workspace": True,
    })
    assert registered.status_code == 201
    project = registered.json()["project"]
    assert Path(project["repo_root"]) == wt_git_repo.resolve()
    assert client.get("/api/projects").json()["projects"] == [project]

    # Existing API consumers can still register a directory for memory only.
    assert client.post("/api/projects", json={
        "name": "legacy",
        "repo_root": str(outside_git),
    }).status_code == 201


def test_repo_inspect_reuses_task_binding_checks(tmp_path, wt_git_repo):
    """P0-05 第三批：入口页预检复用创建任务的绑定校验，只读返回根/分支列表。

    失败原因必须与 POST /api/tasks 拒建同一套文案——用户在入口页先看到，
    而不是建出一条跑不起来的任务再失败。预检本身不建分支、不写仓库。
    """
    client = _make_client()
    subdir = wt_git_repo / "docs"
    subdir.mkdir(exist_ok=True)

    ok = client.get("/api/repos/inspect", params={"path": str(subdir)})
    assert ok.status_code == 200
    data = ok.json()
    assert Path(data["repo_root"]) == wt_git_repo.resolve()
    current = subprocess.run(
        ["git", "-C", str(wt_git_repo), "symbolic-ref", "--short", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert data["target_branch"] == current
    assert current in data["branches"]

    subprocess.run(["git", "-C", str(wt_git_repo), "branch", "-f", "feat-inspect"], check=True)
    again = client.get("/api/repos/inspect", params={"path": str(wt_git_repo)}).json()
    assert "feat-inspect" in again["branches"]

    plain = tmp_path / "plain"
    plain.mkdir()
    bad = client.get("/api/repos/inspect", params={"path": str(plain)})
    assert bad.status_code == 400 and "不是 Git 仓库" in bad.json()["detail"]
    missing = client.get("/api/repos/inspect", params={"path": str(tmp_path / "nope")})
    assert missing.status_code == 400 and "仓库路径不存在" in missing.json()["detail"]
    assert client.get("/api/repos/inspect").status_code == 400


def test_task_can_link_source_conversation_without_reusing_it():
    client = _make_client()
    origin = client.post("/api/sessions").json()["id"]
    created = client.post("/api/tasks", json={
        "goal": "整理说明",
        "source_session_id": origin,
        "context": "仅供执行的附带材料",
    })
    assert created.status_code == 202
    task = created.json()
    assert task["session_id"] != origin
    view = client.get(f"/api/tasks/{task['task_id']}").json()
    assert view["source_session_id"] == origin
    assert view["goal"] == "整理说明"
    assert "context" not in view


def _read_events(client, run_id: str) -> list[dict]:
    events = []
    with client.stream("GET", f"/api/runs/{run_id}/events") as resp:
        for line in resp.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[len("data: "):]))
    return events


def _run_to_completion(client, text: str) -> str:
    """发一轮消息并读完事件流（= 保底已落盘、run 终态已推；ADR 076 起
    异步收官可能仍在跑——需要断言标题/游标时等 run._settle_done），
    返回 session_id。"""
    body = client.post("/api/runs", json={"text": text}).json()
    _read_events(client, body["run_id"])
    return body["session_id"]


def test_run_lifecycle_create_stream_complete_cancel():
    client = _make_client()

    # 1) 创建 Run → 202 + run_id
    resp = client.post("/api/runs", json={"text": "你好"})
    assert resp.status_code == 202
    run_id = resp.json()["run_id"]

    # 2) 订阅事件，读到完整生命周期
    events = _read_events(client, run_id)
    types = [e["type"] for e in events]
    assert types[0] == "run.started"
    assert "text.delta" in types
    assert types[-1] == "run.completed"
    assert [e["seq"] for e in events] == sorted(e["seq"] for e in events)   # seq 单调递增

    # 3) 已完成 → cancel 409
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 409

    # 4) 任务列表：title=用户消息截断、preview=最终回复（任务视图原料）
    runs = client.get("/api/runs").json()
    assert runs[0]["title"] == "你好"
    assert runs[0]["preview"] == "你好！"
    assert runs[0]["status"] == "completed"


def test_run_without_session_id_opens_a_new_session():
    # 省略 session_id = 新开一段对话：前端首次发送不必先建会话，响应带回真实
    # id，客户端从此认它；这一轮的 Run 也记在这个 id 名下
    client = _make_client()
    sid = _run_to_completion(client, "你好")

    assert sid
    assert client.get("/api/runs").json()[0]["session_id"] == sid
    assert [s["id"] for s in client.get("/api/sessions").json()] == [sid]


def test_sync_run_returns_structured_result():
    # ADR 081：headless 同步提交——一条往返拿到 {run_id, session_id, status, text}
    # 无需挂 SSE。text = 完整回复（脚本自动化的最终消费物）
    client = _make_client(reply="你好！")
    body = client.post("/api/runs/sync", json={"text": "你好"}).json()

    assert body["status"] == "completed"
    assert body["text"] == "你好！"
    assert body["timed_out"] is False   # R05/092：响应恒带 timed_out，schema 恒定
    assert body["run_id"]
    assert body["session_id"]
    # 同一轮 Run 也进异步任务视图（preview 摘要）——两套协议共享一份 Run
    runs = client.get("/api/runs").json()
    assert runs[0]["run_id"] == body["run_id"]
    assert runs[0]["preview"] == "你好！"


def test_sync_run_preserves_full_reply_not_truncated():
    # 关键验收：preview 截 300 字，但 headless 的 text 是完整回复，不截断
    long_reply = "很" * 500
    client = _make_client(reply=long_reply)
    body = client.post("/api/runs/sync", json={"text": "长回复"}).json()

    assert len(body["text"]) == 500
    assert body["text"] == long_reply


def test_sync_run_409_when_session_busy():
    # 与异步同款准入：该会话已有 in-flight Run → 409，而不是挂起排队
    from facta.server.run_store import STATUS_RUNNING, RunStore

    ctx = _make_ctx()
    sid = ctx.store.create(Session())
    rs = RunStore()
    rs.create_if_idle(sid).status = STATUS_RUNNING

    client = TestClient(create_app(ctx, store=rs))
    assert client.post("/api/runs/sync", json={"text": "再来一轮", "session_id": sid}).status_code == 409


def test_sync_run_timeout_returns_trackable_run(tmp_path):
    # R05/092：等待预算耗尽 → 200 + timed_out=true + 当时真实 status（挂起确认
    # 即 waiting_approval）；超时不取消——run_id 可追踪，cancel 后跑到终态
    from facta.tools.context import ToolContext
    from facta.tools.terminal import register_terminal_tools

    registry = ToolRegistry()
    register_terminal_tools(registry, ToolContext(notes_dir=tmp_path, workspace_root=tmp_path))
    ctx = _make_ctx(llm=_confirm_llm("touch late.txt", "已执行"), registry=registry)
    client = TestClient(create_app(ctx))

    body = client.post("/api/runs/sync?timeout=0.5", json={"text": "干活"}).json()
    assert body["timed_out"] is True
    assert body["status"] == "waiting_approval"   # 挂起确认 = 需要人工裁决的返回行为
    assert body["text"] == ""

    # 追踪链路闭环：拿 run_id 取消（确认挂起中取消视为拒绝），Run 走到终态
    run_id = body["run_id"]
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 200
    assert _read_events(client, run_id)[-1]["type"] == "run.cancelled"


def test_sync_run_timeout_must_be_positive():
    # R05/092：timeout 是等待预算（秒），零/负数无意义 → 422 边界校验
    client = _make_client()
    assert client.post("/api/runs/sync?timeout=0", json={"text": "x"}).status_code == 422
    assert client.post("/api/runs/sync?timeout=-1", json={"text": "x"}).status_code == 422


def test_sync_run_wait_budget_is_bounded(tmp_path, monkeypatch):
    # IR-20261130-03：缺省不再无限等，且超过硬上限直接 422（422 先于落盘）
    from facta.tools.context import ToolContext
    from facta.tools.terminal import register_terminal_tools

    registry = ToolRegistry()
    register_terminal_tools(registry, ToolContext(notes_dir=tmp_path, workspace_root=tmp_path))
    ctx = _make_ctx(llm=_confirm_llm("touch late.txt", "已执行"), registry=registry)
    client = TestClient(create_app(ctx))

    too_long = client.post("/api/runs/sync?timeout=1801", json={"text": "x"})
    assert too_long.status_code == 422
    assert app_mod.RUN_SYNC_DEFAULT_TIMEOUT <= app_mod.RUN_SYNC_MAX_TIMEOUT

    monkeypatch.setattr(app_mod, "RUN_SYNC_DEFAULT_TIMEOUT", 0.5)
    body = client.post("/api/runs/sync", json={"text": "干活"}).json()
    assert body["timed_out"] is True
    assert body["status"] == "waiting_approval"


def test_run_worker_releases_sync_waiter_when_closeout_raises(tmp_path, monkeypatch):
    """M22：收官段抛异常也必须 set `_settle_done`，否则同步端点空等满预算。"""
    from facta.server.run_store import ApprovalStore, RunStore

    ctx = _make_ctx()
    sid = ctx.store.create(Session())
    rs = RunStore()
    run = rs.create_if_idle(sid)
    monkeypatch.setattr(app_mod, "ledger_path", lambda sid: tmp_path / f"{sid}.jsonl")

    def boom(*args, **kwargs):
        raise RuntimeError("billing boom")

    monkeypatch.setattr(app_mod, "_billing_closeout", boom)
    with pytest.raises(RuntimeError, match="billing boom"):
        app_mod._run_worker(
            ctx, run, "你好", store=rs, approvals=ApprovalStore(tmp_path / "approvals.json"),
        )

    assert run._settle_done.is_set()


def test_messages_endpoint_filters_to_storyline():
    # 历史回放只讲故事线：system=人设、tool=中间产物、空 content 纯点菜轮都滤掉
    ctx = _make_ctx()
    session = Session()
    session.messages.append(Message(role="system", content="人设"))
    session.messages.append(Message(role="user", content="你好"))
    session.messages.append(Message(role="assistant", content="", tool_calls=[
        {"id": "c1", "name": "get_current_time", "arguments": "{}"}
    ]))
    session.messages.append(Message(role="tool", tool_call_id="c1", content="12:00"))
    session.messages.append(Message(role="assistant", content="现在 12 点"))
    sid = ctx.store.create(session)
    client = TestClient(create_app(ctx))

    assert client.get(f"/api/sessions/{sid}/messages").json() == [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "现在 12 点"},
    ]
    assert client.get("/api/sessions/20260913-101956/messages").status_code == 404


def test_runs_list_newest_first_and_filter_by_session():
    from facta.server.run_store import STATUS_COMPLETED, RunStore

    run_store = RunStore()
    old = run_store.create(title="会话A的任务", session_id="20260913-101956")
    old.finish(STATUS_COMPLETED)
    run_store.create(title="会话B的任务", session_id="20260915-230000")   # pending

    client = TestClient(create_app(_make_ctx(), store=run_store))
    runs = client.get("/api/runs").json()
    assert [r["title"] for r in runs] == ["会话B的任务", "会话A的任务"]   # 新的在前
    assert runs[1]["status"] == "completed"

    # 任务视图按会话过滤（「这段对话跑过哪些任务」）
    only_a = client.get("/api/runs", params={"session_id": "20260913-101956"}).json()
    assert [r["title"] for r in only_a] == ["会话A的任务"]


def test_tasks_page_serves_html():
    # 任务视图是真页面（曾是占位 JSON——真实使用反馈：点进去一片裸 JSON）
    resp = _make_client().get("/tasks")
    assert resp.status_code == 200
    assert "任务" in resp.text


def test_graph_page_serves_html():
    # 图谱沿用原路由，在工作台作为资料的关系视图。
    resp = _make_client().get("/graph")
    assert resp.status_code == 200
    assert "关系视图" in resp.text


def test_notes_page_serves_html():
    # 知识语料沿用原路由，在工作台由「资料」进入。
    resp = _make_client().get("/notes")
    assert resp.status_code == 200
    assert "<title>资料 · Facta</title>" in resp.text


# ---------- 会话收官（settle_session：补标题 → 增量固化 → 落盘） ----------


def test_run_persists_session_each_turn():
    # 每轮落盘：Web 壳常驻无退出钩子——worker 在 finally 里收官，且必须先于
    # 终态哨兵（读到 run.completed 时盘上必须有这轮的 user+assistant）
    ctx = _make_ctx()
    client = TestClient(create_app(ctx))
    sid = _run_to_completion(client, "记住这句")

    contents = [m.content for m in ctx.store.load(sid).messages]
    assert "记住这句" in contents and "你好！" in contents


def test_worker_seeds_persona_into_session():
    # 人设不变量（S8a 收口进 build_agent 工厂）：新会话跑一轮后，盘上第一条
    # 必须是 system 且只有一条——「有 agent 但没人设」在结构上不存在。
    # 真实复踩过：归档 clear 连 system 一起清，新会话里中文提问收到英文回复。
    ctx = _make_ctx()
    client = TestClient(create_app(ctx))
    sid = _run_to_completion(client, "你好")

    messages = ctx.store.load(sid).messages
    assert messages[0].role == "system"
    assert messages[0].content == "测试人设"
    assert sum(1 for m in messages if m.role == "system") == 1


def test_settle_sets_llm_title():
    # 收官补标题：internal_llm 第 1 次调用 = 提炼标题，写进会话文件
    #（清单读取零 LLM 调用，所以标签必须在收官时就落盘）
    # ADR 076：settle 已挪到 run.completed 之后异步跑——读完事件流不再
    # 等于收官完成，注入 RunStore 等 _settle_done 再断言
    ctx = _make_ctx()
    ctx.internal_llm = ScriptedLLM([Message(role="assistant", content="PHP 工具封装")])
    rs = RunStore()
    client = TestClient(create_app(ctx, store=rs))
    body = client.post("/api/runs", json={"text": "PHP 结合 AI Agent 可以做什么"}).json()
    _read_events(client, body["run_id"])
    assert rs.get(body["run_id"])._settle_done.wait(timeout=10)

    assert ctx.store.load(body["session_id"]).title == "PHP 工具封装"   # 不是首句截断


# ---------- 收官容错（P1-5/P2-7 评审修复：固化失败不拖死对话保存） ----------

import facta.orchestrator.assemble as asm  # noqa: E402  # settle 的 monkeypatch 靶子
from facta.memory.store import derive_title  # noqa: E402


def _dialogue(n: int = 3) -> Session:
    s = Session()
    for i in range(n):
        s.messages.append(Message(role="user", content=f"第{i}句"))
        s.messages.append(Message(role="assistant", content=f"答{i}"))
    return s


def test_settle_saves_dialog_even_if_consolidate_crashes(tmp_path, monkeypatch):
    """评审故障注入复现：固化抛异常曾把 store.save 一起拖死——已回答的
    文本在刷新后消失。ADR 076 后保底 save 归调用方（进场前落盘），
    游标不动、报告异常。
    """
    store = SessionStore(tmp_path / "sessions")
    session = _dialogue()
    sid = store.create(Session())
    store.save(sid, session)   # 调用方契约：保底落盘先于 settle
    monkeypatch.setattr(asm, "CONSOLIDATE_THRESHOLD", 1)

    def _boom(*args, **kwargs):
        raise RuntimeError("固化模型炸了")

    monkeypatch.setattr(asm, "consolidate", _boom)

    report = asm.settle_session(session, sid, store, ScriptedLLM([]))

    saved = store.load(sid)
    assert len(saved.messages) == len(session.messages)   # 对话本体没丢
    assert "异常中断" in report
    assert saved.consolidated_upto == 0                   # 游标未推进，下轮重试


def test_settle_keeps_cursor_when_consolidate_reports_failure(tmp_path, monkeypatch):
    # P2-7：consolidate 返回 (report, False)（坏 JSON）——游标不推进，
    # 否则这批对话永远不会再被复盘（记忆静默丢失）
    store = SessionStore(tmp_path / "sessions")
    session = _dialogue()
    sid = store.create(Session())
    store.save(sid, session)   # 调用方契约：保底落盘先于 settle
    monkeypatch.setattr(asm, "CONSOLIDATE_THRESHOLD", 1)
    monkeypatch.setattr(asm, "consolidate", lambda *a, **k: ("记忆固化：坏 JSON，未写入", False))

    asm.settle_session(session, sid, store, ScriptedLLM([]))

    assert store.load(sid).consolidated_upto == 0


def test_settle_advances_cursor_on_success(tmp_path, monkeypatch):
    # 正常路径（含「全驳回/无条目」这类 ok=True 的零写入结局）：游标推进并落盘
    store = SessionStore(tmp_path / "sessions")
    session = _dialogue()
    sid = store.create(Session())
    store.save(sid, session)   # 调用方契约：保底落盘先于 settle
    monkeypatch.setattr(asm, "CONSOLIDATE_THRESHOLD", 1)
    monkeypatch.setattr(asm, "consolidate", lambda *a, **k: ("记忆固化：新增 1 条", True))

    asm.settle_session(session, sid, store, ScriptedLLM([]))

    assert store.load(sid).consolidated_upto == len(session.messages)


def test_settle_title_failure_falls_back_to_first_line(tmp_path, monkeypatch):
    # 标题提炼（LLM）失败：退回首句派生，照样保存——标题是增益不是本体
    store = SessionStore(tmp_path / "sessions")
    session = _dialogue(1)
    sid = store.create(Session())
    store.save(sid, session)   # 调用方契约：保底落盘先于 settle

    def _boom(*args, **kwargs):
        raise RuntimeError("标题炸了")

    monkeypatch.setattr(asm, "summarize_title", _boom)

    asm.settle_session(session, sid, store, ScriptedLLM([]))

    assert store.load(sid).title == derive_title(session)


# ---------- ADR 076 窄写合并：异步收官不覆盖下一轮的新消息 ----------


def test_settle_narrow_write_keeps_next_round_messages(tmp_path, monkeypatch):
    # 主验收：settle 异步落盘时同会话下一轮已 append——终态写必须窄写合并。
    # 若仍全量回写本轮快照，下一轮的新消息会被盖掉（P1-5 的 lost update 变体）
    store = SessionStore(tmp_path / "sessions")
    session = _dialogue(3)   # 本轮快照：6 条
    sid = store.create(Session())
    monkeypatch.setattr(asm, "CONSOLIDATE_THRESHOLD", 1)
    monkeypatch.setattr(asm, "consolidate", lambda *a, **k: ("记忆固化：新增 1 条", True))

    # 保底落盘后模拟下一轮进场 append（worker2 的 save 先落）
    store.save(sid, session)
    nxt = store.load(sid)
    nxt.messages.append(Message(role="user", content="下一轮的新问题"))
    nxt.messages.append(Message(role="assistant", content="下一轮的新回答"))
    store.save(sid, nxt)

    asm.settle_session(session, sid, store, ScriptedLLM([]))

    saved = store.load(sid)
    contents = [m.content for m in saved.messages]
    assert "下一轮的新问题" in contents and "下一轮的新回答" in contents   # 新消息没丢
    assert len(saved.messages) == 8
    assert saved.consolidated_upto == len(session.messages)   # 游标推进到本轮快照末端（前缀共享）


def test_settle_narrow_write_keeps_renamed_title(tmp_path):
    # 用户 rename（title 非 None）后，settle 的 LLM 标题晚到也不覆盖——
    # 「自动生成用于填空，不覆盖用户主动编辑」纪律在异步时序下依然成立
    store = SessionStore(tmp_path / "sessions")
    session = _dialogue(1)
    sid = store.create(Session())
    store.save(sid, session)
    renamed = store.load(sid)
    renamed.title = "用户改的名字"
    store.save(sid, renamed)

    asm.settle_session(session, sid, store, ScriptedLLM([Message(role="assistant", content="LLM 起的名字")]))

    assert store.load(sid).title == "用户改的名字"


def test_settle_cursor_holds_when_fresh_shrank(tmp_path, monkeypatch):
    # fresh 已被下一轮压缩截短（位置语义撕裂）→ 游标不推，下轮重烧——
    # 重复优于跳过（P2-7 语义）
    store = SessionStore(tmp_path / "sessions")
    session = _dialogue(3)   # 6 条
    sid = store.create(Session())
    monkeypatch.setattr(asm, "CONSOLIDATE_THRESHOLD", 1)
    monkeypatch.setattr(asm, "consolidate", lambda *a, **k: ("记忆固化：新增 1 条", True))
    store.save(sid, session)

    # 模拟下一轮压缩：盘上 messages 比本轮快照短
    shrunk = store.load(sid)
    shrunk.messages = shrunk.messages[:4] + [Message(role="user", content="（摘要）")]
    shrunk.consolidated_upto = 0
    store.save(sid, shrunk)

    asm.settle_session(session, sid, store, ScriptedLLM([]))

    assert store.load(sid).consolidated_upto == 0   # len(fresh)=5 < 目标 6 → 不推


# ---------- ADR 078：sleep-time 整理挂点（settle 尾部，超限才跑） ----------


def test_settle_runs_memory_maintenance_when_over_budget(tmp_path, monkeypatch):
    """收官链尾接整理 pass：注入超预算时 settle 报告带「记忆整理」，
    且老墓碑被物理回收（LEARNED_DIR/user.md 均由 fixture 隔离）。"""
    store = SessionStore(tmp_path / "sessions")
    session = _dialogue(1)
    sid = store.create(Session())
    store.save(sid, session)
    monkeypatch.setattr(asm, "CONSOLIDATE_THRESHOLD", 10**9)   # 不走固化，只测整理

    monkeypatch.setenv("FACTA_MEMORY_BUDGET", "1")   # 必超限（有内容即超）
    learned = asm.LEARNED_DIR
    learned.mkdir(parents=True, exist_ok=True)
    (learned / "other.md").write_text(
        "- [2026-09-01] [已撤回:2026-09-01] 老墓碑\n- [2026-09-02] 在用条目\n",
        encoding="utf-8",
    )

    report = asm.settle_session(session, sid, store, ScriptedLLM([]))

    assert "记忆整理" in report and "物理回收 1 条" in report
    assert "在用条目" in (learned / "other.md").read_text(encoding="utf-8")
    assert "老墓碑" not in (learned / "other.md").read_text(encoding="utf-8")


# ---------- 语义 RAG 降级判定（P1-1 评审修复） ----------

def test_rag_degrades_without_siliconflow_key(monkeypatch):
    # 评审复现：只配 DEEPSEEK key 时 assemble 曾崩在 embedder 构造
    #（RuntimeError 缺少 SILICONFLOW_API_KEY）——README 承诺不装 [rag]
    # 也能跑。现在缺 key 降级词袋，主聊天不受影响。
    monkeypatch.delenv("FACTA_EMBED_PROVIDER", raising=False)
    monkeypatch.delenv("SILICONFLOW_API_KEY", raising=False)
    assert asm._rag_missing_reason("deepseek") == "缺 SILICONFLOW_API_KEY"


def test_rag_degrades_without_chromadb(monkeypatch):
    # sys.modules 里挂 None = import 必炸（CPython 语义），环境无关地模拟
    # 「没装 [rag] extra」
    import sys
    monkeypatch.delenv("FACTA_EMBED_PROVIDER", raising=False)
    monkeypatch.setenv("SILICONFLOW_API_KEY", "sk-test")
    monkeypatch.setitem(sys.modules, "chromadb", None)
    assert asm._rag_missing_reason("deepseek") == "未安装 [rag] 依赖（chromadb）"


def test_rag_teaching_providers_never_degrade_report():
    # 教学组合本来就词袋：不算「降级」，不产生误导性日志
    assert asm._rag_missing_reason("mock") is None


# ---------- 兼容多家供应商（ADR 070 开源兼容轮） ----------


def test_rag_key_follows_configured_embed_provider(monkeypatch):
    # ADR 070：FACTA_EMBED_PROVIDER=openai 时，缺 OPENAI_API_KEY 才报缺 key，
    # 不会再说「缺 SILICONFLOW_API_KEY」——硅基不再是硬编码。
    from facta.knowledge.knowledge_base import EMBED_PROVIDERS
    monkeypatch.setenv("FACTA_EMBED_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("SILICONFLOW_API_KEY", raising=False)
    reason = asm._rag_missing_reason("deepseek")
    assert reason == f"缺 {EMBED_PROVIDERS['openai']['prefix']}_API_KEY"


def test_rag_rejects_unknown_embed_provider(monkeypatch):
    # FACTA_EMBED_PROVIDER 拼错时给清晰提示（含可选清单），不静默走错路径
    monkeypatch.setenv("FACTA_EMBED_PROVIDER", "bogus-llm")
    reason = asm._rag_missing_reason("deepseek")
    assert reason is not None and "bogus-llm" in reason and "siliconflow" in reason


def test_rag_openai_key_unlocks_full_path(monkeypatch):
    # OPENAI_API_KEY 配齐 + chromadb 在 = 不再降级（回归实证：
    # embedder 装配改走 configured_embed_provider 后还能识别「已配齐」）
    import sys
    monkeypatch.setenv("FACTA_EMBED_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.delitem(sys.modules, "chromadb", raising=False)
    # 探依赖：缺 chromadb 的测试分支不能影响「key 已配齐」的判定
    try:
        import chromadb  # noqa: F401
        assert asm._rag_missing_reason("deepseek") is None
    except ImportError:
        # 测试环境没装 [rag]：降级词袋是正确行为；本断言变成「配置已识别」
        assert asm._rag_missing_reason("deepseek") == "未安装 [rag] 依赖（chromadb）"


# ---------- S8a 会话 CRUD（身份=文件名，无 active 特例） ----------


def test_new_session_endpoint_creates_placeholder():
    # 显式新建（前端「新对话」按钮）：空会话也进清单——刚点的新建不该凭空消失
    ctx = _make_ctx()
    client = TestClient(create_app(ctx))

    resp = client.post("/api/sessions")
    assert resp.status_code == 201
    sid = resp.json()["id"]

    items = client.get("/api/sessions").json()
    assert [s["id"] for s in items] == [sid]
    assert set(items[0]) == {"id", "title", "time", "collapsed", "running"}
    assert items[0]["title"] == "（空会话）"
    assert items[0]["running"] is False and items[0]["collapsed"] is False
    assert items[0]["time"]   # 身份即时间戳 → 展示时间从 id 解析，不另存字段


def test_rename_and_delete_session():
    ctx = _make_ctx()
    client = TestClient(create_app(ctx))
    sid = client.post("/api/sessions").json()["id"]

    # 重命名改的是 title 标签，身份（文件名）不动
    assert client.put(f"/api/sessions/{sid}", json={"text": "  改的名字  "}).status_code == 200
    assert client.get("/api/sessions").json()[0]["title"] == "改的名字"
    assert ctx.store.load(sid).title == "改的名字"

    assert client.delete(f"/api/sessions/{sid}").json() == {"ok": True, "deleted": sid}
    assert client.get("/api/sessions").json() == []


def test_fork_session_endpoint():
    # ADR 085：fork 只读源、建新会话——新 id 独立、内容与源一致；源不存在 404
    ctx = _make_ctx()
    client = TestClient(create_app(ctx))
    sid = client.post("/api/sessions").json()["id"]
    ctx.store.update(sid, lambda s: s.messages.append(Message(role="user", content="起点")))

    resp = client.post(f"/api/sessions/{sid}/fork")
    assert resp.status_code == 201
    new_sid = resp.json()["id"]
    assert new_sid != sid
    assert [s["id"] for s in client.get("/api/sessions").json()] == [new_sid, sid]
    assert ctx.store.load(new_sid).messages == ctx.store.load(sid).messages

    # 非法 id 400、缺席 404（与其它会话端点同款守卫）
    assert client.post("/api/sessions/abc/fork").status_code == 400
    assert client.post("/api/sessions/20260913-101956/fork").status_code == 404


def test_status_endpoint_reflects_env_levels(monkeypatch):
    # ADR 093：配置档与实际后端分开展示——level/policy 跟环境变量走，
    # backend 由探测给出；none 档下 backend 恒为 None（诚实降级可见）
    monkeypatch.setenv("FACTA_SANDBOX", "none")
    monkeypatch.setenv("FACTA_APPROVAL_POLICY", "untrusted")
    body = _make_client().get("/api/status").json()
    assert body == {
        "version": __version__,   # ADR 118 §6：跑的是哪个版本，端点上可观测
        "provider": "mock",       # 全局 mock 标识：前端据此决定是否显示演示徽章
        "sandbox_level": "none",
        "sandbox_backend": None,
        "approval_policy": "untrusted",
        "rag_mode": "bow",        # ER-13：mock 档固定词袋
        "rag_reason": None,
    }

    # 默认档：level 落 workspace-write，policy 落 on-request；
    # backend 视机器而定（seatbelt/bwrap/None），只断言字段在三值闭集内
    monkeypatch.delenv("FACTA_SANDBOX")
    monkeypatch.delenv("FACTA_APPROVAL_POLICY")
    body = _make_client().get("/api/status").json()
    assert body["sandbox_level"] == "workspace-write"
    assert body["approval_policy"] == "on-request"
    assert body["sandbox_backend"] in (None, "seatbelt", "bwrap")


def test_status_exposes_rag_degrade_reason(monkeypatch):
    # ER-13：只配 LLM key 时检索降级为词袋，/api/status 必须可见（不是只写日志）
    import dataclasses

    monkeypatch.setenv("FACTA_EMBED_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    ctx = dataclasses.replace(_make_ctx(), provider="deepseek")
    body = TestClient(create_app(ctx)).get("/api/status").json()
    assert body["rag_mode"] == "bow"
    assert body["rag_reason"] and "OPENAI_API_KEY" in body["rag_reason"]

    # 配齐后语义检索可用：reason 清空（chromadb 是否安装不影响本断言的模式判定）
    monkeypatch.setattr("facta.orchestrator.assemble._rag_missing_reason", lambda p: None)
    body = TestClient(create_app(ctx)).get("/api/status").json()
    assert body["rag_mode"] == "semantic"
    assert body["rag_reason"] is None


# ---------- ER-05：Host / Origin 边界 ----------

def test_rejects_foreign_host_header(monkeypatch):
    monkeypatch.setenv("FACTA_ALLOWED_HOSTS", "")   # 生产默认只认 loopback
    client = _make_client()
    assert client.get("/api/status").status_code == 400   # TestClient 默认 Host=testserver

    rejected = client.get("/api/status", headers={"host": "evil.example"})
    assert rejected.status_code == 400
    accepted = client.get("/api/status", headers={"host": "127.0.0.1:8000"})
    assert accepted.status_code == 200


def test_rejects_cross_origin_simple_post(monkeypatch):
    # 无请求体的 POST 不触发 CORS 预检：Origin 校验是唯一防线
    monkeypatch.setenv("FACTA_ALLOWED_HOSTS", "")
    client = _make_client()
    headers = {"host": "127.0.0.1:8000", "origin": "http://evil.example"}

    assert client.post("/api/sessions", headers=headers).status_code == 403
    # 同源来源放行
    same = client.post(
        "/api/sessions",
        headers={"host": "127.0.0.1:8000", "origin": "http://127.0.0.1:8000"},
    )
    assert same.status_code == 201


def test_graph_rebuild_returns_503_when_notes_dir_empty(tmp_path, monkeypatch):
    # ER-17：空/缺数据根点「重建图谱」应 503（此前 FileNotFoundError → 500）
    import facta.server.app as app_module

    empty = tmp_path / "notes"
    empty.mkdir()
    monkeypatch.setattr(app_module, "NOTES_DIR", empty)
    client = TestClient(create_app(_make_ctx()))

    resp = client.post("/api/graph/rebuild")
    assert resp.status_code == 503
    assert "笔记目录" in resp.json()["detail"]


def test_version_single_source_of_truth():
    """ADR 118 §6：版本号搬家后的单点化钉子——CLI / 端点 / 打包元数据同源。

    pyproject 用 dynamic version（attr = facta.__version__），故元数据与源码
    结构上不可能漂移；此前 pyproject + __main__ 双写靠行内注释人肉同步。
    """
    import importlib.metadata

    from facta.__main__ import VERSION

    assert __version__ == VERSION
    assert importlib.metadata.version("facta") == __version__


def test_session_guards():
    client = _make_client()
    assert client.put("/api/sessions/20260913-101956", json={"text": "x"}).status_code == 404
    assert client.delete("/api/sessions/20260913-101956").status_code == 404
    assert client.put("/api/sessions/20260913-101956", json={"text": "  "}).status_code == 400


def test_illegal_session_id_is_400_not_500():
    # 会话 id 是 HTTP 路径来的外部输入：格式非法必须 400——store.path 抛的
    # ValueError 是信任边界兜底，不该以 500 的形式漏给客户端
    client = _make_client()
    assert client.get("/api/sessions/abc/messages").status_code == 400
    assert client.put("/api/sessions/abc", json={"text": "x"}).status_code == 400
    assert client.delete("/api/sessions/abc").status_code == 400


def test_write_endpoints_409_while_session_running():
    # 准入策略代替锁：worker 整轮独占这段对话（load→改→save），此时任何外部
    # 写都会在 worker 落盘时被覆盖（lost update）。与其用锁把写排队到几十秒后，
    # 不如直接 409 告诉用户「这段对话正在被写」。
    from facta.server.run_store import STATUS_RUNNING, RunStore

    ctx = _make_ctx()
    sid = ctx.store.create(Session())
    run_store = RunStore()
    run_store.create_if_idle(sid).status = STATUS_RUNNING

    client = TestClient(create_app(ctx, store=run_store))
    assert client.put(f"/api/sessions/{sid}", json={"text": "x"}).status_code == 409
    assert client.delete(f"/api/sessions/{sid}").status_code == 409
    # 同一会话的第二轮也被准入挡住（create_if_idle 返回拒绝理由 → 409）
    assert client.post("/api/runs", json={"text": "再来一轮", "session_id": sid}).status_code == 409
    assert client.get("/api/sessions").json()[0]["running"] is True


# ---------- 人设保证（ensure_persona 三分支，S8a 收口进工厂） ----------


def test_ensure_persona_three_branches():
    # 装配不变量：会话必须带 agent 的 system_prompt 开工——Web 入口曾跑过无人设会话
    from facta.orchestrator.agent import DEFAULT_SYSTEM_PROMPT

    agent = Agent(name="test", system_prompt=DEFAULT_SYSTEM_PROMPT, registry=ToolRegistry())

    # 空会话：种人设
    fresh = Session()
    ensure_persona(fresh, agent)
    assert fresh.messages[0].role == "system"
    assert fresh.messages[0].content == DEFAULT_SYSTEM_PROMPT

    # 历史遗留的无 system 会话：头部补插 + 摘要游标随位移 +1
    legacy = Session()
    legacy.messages.append(Message(role="user", content="旧消息"))
    legacy.summarized_upto = 3
    ensure_persona(legacy, agent)
    assert [m.role for m in legacy.messages] == ["system", "user"]
    assert legacy.summarized_upto == 4

    # 正常会话（已有 system 且与 agent 一致）：不动
    normal = Session()
    normal.messages.append(Message(role="system", content=DEFAULT_SYSTEM_PROMPT))
    normal.messages.append(Message(role="user", content="你好"))
    ensure_persona(normal, agent)
    assert len(normal.messages) == 2
    assert normal.messages[0].content == DEFAULT_SYSTEM_PROMPT

    # system 过期（P1-4 评审修复）：就地刷新——旧会话头部的快照不是记忆真值，
    # 记忆面板改/删后旧快照必须让位，否则被删的记忆仍进 payload
    stale = Session()
    stale.messages.append(Message(role="system", content="过期人设+旧记忆快照"))
    stale.messages.append(Message(role="user", content="你好"))
    stale.summarized_upto = 2   # 替换只动 content 不动位置：游标必须原样
    ensure_persona(stale, agent)
    assert stale.messages[0].content == DEFAULT_SYSTEM_PROMPT
    assert stale.summarized_upto == 2


def test_ensure_persona_merges_duplicate_system_messages():
    # 换血 bug 时期残留自愈：头部多条 system 合并为一条，游标左移
    s = Session()
    s.messages = [Message(role="system", content="人设A"), Message(role="system", content="人设B"),
                  Message(role="system", content="人设C"), Message(role="user", content="你好")]
    s.summarized_upto = 4
    ensure_persona(s, Agent(name="test", system_prompt="人设X", registry=ToolRegistry()))
    assert [m.role for m in s.messages] == ["system", "user"]
    # P1-4：合并保留第一条是去重语义；随后照第三分支刷新为 agent 当前 prompt
    # （合并的旧快照同样是过期快照，无保留价值）
    assert s.messages[0].content == "人设X"
    assert s.summarized_upto == 2              # 4 - 2 条重复


# ---------- 个人待办 ----------


def test_todos_api_roundtrip():
    # 个人待办三端点：添加 201 → 列表 → 勾销 → 404（未知 id）
    client = TestClient(create_app(_make_ctx()))

    resp = client.post("/api/todos", json={"text": "查阳澄湖天气"})
    assert resp.status_code == 201
    todo_id = resp.json()["id"]

    assert [t["text"] for t in client.get("/api/todos").json()] == ["查阳澄湖天气"]

    done = client.post(f"/api/todos/{todo_id}/complete").json()
    assert done["done"] is True
    assert client.get("/api/todos").json()[0]["done"] is True

    assert client.post("/api/todos/99/complete").status_code == 404


def test_todos_update_and_delete_api():
    # 修改（PUT）与删除（DELETE）端点
    client = TestClient(create_app(_make_ctx()))

    todo = client.post("/api/todos", json={"text": "写错的"}).json()
    updated = client.put(f"/api/todos/{todo['id']}", json={"text": "改对的"}).json()
    assert updated["text"] == "改对的"

    assert client.delete(f"/api/todos/{todo['id']}").json()["deleted"] == todo["id"]
    assert client.get("/api/todos").json() == []
    assert client.delete("/api/todos/99").status_code == 404
    assert client.put("/api/todos/99", json={"text": "x"}).status_code == 404


# ---------- 取消与未知 run ----------


def test_cancel_interrupts_running_run():
    # 用注入的 store 造一个正在运行的 Run——避免真线程跑太快、cancel 追不上的竞态
    from facta.server.run_store import STATUS_RUNNING, RunStore

    store = RunStore()
    run = store.create_if_idle("20260913-101956")
    run.status = STATUS_RUNNING

    client = TestClient(create_app(_make_ctx(), store=store))
    assert client.post(f"/api/runs/{run.run_id}/cancel").status_code == 200
    assert run.cancel_requested is True


def test_events_unknown_run_404():
    assert _make_client().get("/api/runs/nope/events").status_code == 404


def test_cancel_unknown_run_404():
    assert _make_client().post("/api/runs/nope/cancel").status_code == 404


# ---------- S4b：L2 确认端点 ----------

def _confirm_llm(command: str, final_reply: str) -> ScriptedLLM:
    # 剧本：先点菜 run_command（非白名单命令 → 挂起弹窗），收工具结果后收尾
    return ScriptedLLM([
        Message(role="assistant", content="", tool_calls=[
            {"id": "c1", "name": "run_command",
             "arguments": json.dumps({"command": command})},
        ]),
        Message(role="assistant", content=final_reply),
    ])


def _resolve_confirm_when_pending(client, run_id: str, approve: bool):
    # worker 到确认挂起点有毫秒级竞态：轮询到端点不再是 409（无挂起）
    import time as _time

    resp = None
    for _ in range(100):   # 最多 5s
        resp = client.post(f"/api/runs/{run_id}/confirm", json={"approve": approve})
        if resp.status_code == 200:
            return resp
        _time.sleep(0.05)
    return resp


def test_confirm_endpoint_409_without_pending_404_unknown_run():
    client = _make_client()
    run_id = client.post("/api/runs", json={"text": "你好"}).json()["run_id"]
    _read_events(client, run_id)   # 读完事件流 = 已收尾，无挂起确认

    assert client.post(f"/api/runs/{run_id}/confirm", json={"approve": True}).status_code == 409
    assert client.post("/api/runs/nope/confirm", json={"approve": True}).status_code == 404


def test_confirm_approve_flow_end_to_end(tmp_path):
    # 全链路：worker 挂起 → POST confirm(approve) → 命令真执行 → run 完成
    # 副作用验证（审计佐证思路）：看文件落没落地，不看模型嘴说
    from facta.tools.context import ToolContext
    from facta.tools.terminal import register_terminal_tools

    registry = ToolRegistry()
    register_terminal_tools(registry, ToolContext(notes_dir=tmp_path, workspace_root=tmp_path))
    ctx = _make_ctx(llm=_confirm_llm("touch approved.txt", "已执行"), registry=registry)
    client = TestClient(create_app(ctx))

    run_id = client.post("/api/runs", json={"text": "建个文件"}).json()["run_id"]

    assert _resolve_confirm_when_pending(client, run_id, approve=True).status_code == 200

    events = _read_events(client, run_id)
    types = [e["type"] for e in events]
    assert "confirm.request" in types and "confirm.resolved" in types
    assert types[-1] == "run.completed"
    assert (tmp_path / "approved.txt").exists()   # 批准后命令真跑了


def test_confirm_reject_flow_end_to_end(tmp_path):
    # 拒绝不炸会话：拒绝提示作为工具结果回灌，模型收尾回答，run 正常完成
    from facta.tools.context import ToolContext
    from facta.tools.terminal import register_terminal_tools

    registry = ToolRegistry()
    register_terminal_tools(registry, ToolContext(notes_dir=tmp_path, workspace_root=tmp_path))
    ctx = _make_ctx(llm=_confirm_llm("touch pwned.txt", "好的，我换个方案"), registry=registry)
    client = TestClient(create_app(ctx))

    run_id = client.post("/api/runs", json={"text": "建个文件"}).json()["run_id"]

    assert _resolve_confirm_when_pending(client, run_id, approve=False).status_code == 200

    events = _read_events(client, run_id)
    assert [e["type"] for e in events][-1] == "run.completed"   # 拒绝后仍正常收口
    tool_results = [e["data"]["result"] for e in events if e["type"] == "tool.result"]
    assert any("确认闸门拒绝" in r for r in tool_results)
    assert not (tmp_path / "pwned.txt").exists()   # 拒绝 = 根本没执行


# ---------- S7b：知识图谱面板端点 ----------


def _graph_ctx() -> AppContext:
    """带预填图的 ctx：两个实体一条边——panels 数据返回的最小非空样本。"""
    from facta.knowledge.graph import GraphStore

    ctx = _make_ctx()
    graph = GraphStore()
    graph.add_node("Embedding")
    graph.add_node("向量数据库")
    graph.add_edge("Embedding", "向量数据库", "依赖", "RAG.md")
    ctx.graph = graph
    return ctx


def test_graph_data_endpoint_returns_nodes_edges_stats():
    # 面板一次拉全量：nodes + edges（含出处）+ overview 统计，前端不再算统计
    client = TestClient(create_app(_graph_ctx()))

    data = client.get("/api/graph").json()
    assert [n["id"] for n in data["nodes"]] == ["Embedding", "向量数据库"]
    assert len(data["edges"]) == 1
    assert data["edges"][0]["relation"] == "依赖"
    assert data["edges"][0]["source_note"] == "RAG.md"   # 出处随边透出（可溯源）
    assert data["stats"]["nodes"] == 2
    assert data["stats"]["edges"] == 1


def test_graph_rebuild_forces_full_resync(tmp_path, monkeypatch):
    # 「重建图谱」= force 全量：清空指纹 → sync_graph。internal_llm 是
    # ScriptedLLM([])（抽取输出非法 JSON → failed），但端点行为可断言：
    # 指纹被清空（force 生效）、report/stats 结构返回、失败不记指纹
    import facta.server.app as app_module
    from facta.knowledge.graph import GraphStore

    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "a.md").write_text("# 概念A\n依赖概念B", encoding="utf-8")
    monkeypatch.setattr(app_module, "NOTES_DIR", notes)
    monkeypatch.setattr(app_module, "GRAPH_PATH", tmp_path / "graph.json")

    ctx = _make_ctx()
    ctx.graph = GraphStore()
    ctx.graph.note_hashes["a.md"] = "stale-fingerprint"   # 预置指纹，验证 force 清空
    client = TestClient(create_app(ctx))

    resp = client.post("/api/graph/rebuild")
    assert resp.status_code == 200
    body = resp.json()
    assert body["report"]["failed"] == 1   # ScriptedLLM 抽取失败（非法 JSON）
    assert set(body["report"]) == {"extracted", "unchanged", "removed", "skipped", "failed"}
    # force 清空后失败篇不记指纹 → 指纹保持空（下次 rebuild 会再试）
    assert ctx.graph.note_hashes == {}


# ---------- N04（ADR 104）：服务端口可配 ----------


def test_server_port_env_overridable(monkeypatch):
    # D01 评审②裁定「支持可配端口」：FACTA_SERVER_PORT env，缺省 8000
    from facta.server.__main__ import server_port

    assert server_port() == 8000   # 缺省不变（与既有文档/README 口径一致）
    monkeypatch.setenv("FACTA_SERVER_PORT", "8123")
    assert server_port() == 8123


# ---------- ADR 107：IDE 上下文信箱（单槽投递 + 发送时界碑注入） ----------

_IDE_BEACON = "〔以下是用户此刻在 IDE 里打开的文件与选中区"


def _user_text_of(client, sid: str, needle: str) -> str:
    """从落盘会话里捞出含 needle 的那条用户消息（= worker 真收到的 user_text）。"""
    msgs = client.get(f"/api/sessions/{sid}/messages").json()
    return next(m["content"] for m in msgs if m["role"] == "user" and needle in m["content"])


def test_ide_context_mailbox_single_slot_overwriting_idempotent_delete():
    client = _make_client()
    assert client.get("/api/ide/context").json() is None   # 空槽 = null，不是 404

    resp = client.post("/api/ide/context", json={"path": "a.py", "selection": "x = 1\ny = 2"})
    assert resp.status_code == 201
    assert client.get("/api/ide/context").json() == {
        "path": "a.py", "selection": "x = 1\ny = 2", "lines": 2, "chars": 11,
    }
    # GET 不取走：前端要能在用户点「×」之前反复渲染（改主意/刷新都不丢件）
    assert client.get("/api/ide/context").json()["path"] == "a.py"

    # 覆盖式：新投递挤掉旧的，信箱深度恒 1——队列会把过期上下文送进 prompt
    client.post("/api/ide/context", json={"path": "b.py"})
    assert client.get("/api/ide/context").json() == {
        "path": "b.py", "selection": "", "lines": 0, "chars": 0,
    }

    # DELETE 幂等，形状照仓库其余 DELETE（全仓无 204 先例）
    assert client.delete("/api/ide/context").json() == {"deleted": True}
    assert client.get("/api/ide/context").json() is None
    assert client.delete("/api/ide/context").status_code == 200


def test_ide_context_400_leaves_mailbox_untouched():
    from facta.server.app import IDE_CONTEXT_MAX_CHARS

    client = _make_client()
    client.post("/api/ide/context", json={"path": "keep.py", "selection": "old"})

    # 校验先于写入 ⇒ 400 不动信箱现值（否则下一次发送会带上一份半截代码）
    assert client.post("/api/ide/context", json={"path": "   "}).status_code == 400
    too_long = {"path": "big.py", "selection": "x" * (IDE_CONTEXT_MAX_CHARS + 1)}
    assert client.post("/api/ide/context", json=too_long).status_code == 400
    assert client.get("/api/ide/context").json()["selection"] == "old"

    # 上限是闭区间；且超长选择是 400 而不是截断——半截代码会误导模型
    assert client.post(
        "/api/ide/context", json={"path": "ok.py", "selection": "x" * IDE_CONTEXT_MAX_CHARS}
    ).status_code == 201


def test_send_with_ide_context_appends_beacon_block_after_user_text():
    llm = ScriptedLLM([Message(role="assistant", content="看到了")])
    client = TestClient(create_app(_make_ctx(llm=llm)))
    client.post("/api/ide/context", json={"path": "app.py", "selection": "def f(): pass"})

    body = client.post("/api/runs", json={"text": "这段代码是干嘛的", "ide_context": True}).json()
    _read_events(client, body["run_id"])

    sent = next(m.content for m in llm.calls[0] if m.role == "user")
    # 后缀拼接：任务在前、材料在后。run_turn 轮首路由吃 route_text=user_text，
    # 代码围栏顶在前面会污染意图判断（M10 路由误判是登记在案的真实故障）
    assert sent.startswith("这段代码是干嘛的")
    assert _IDE_BEACON in sent and "〔IDE 上下文结束〕" in sent   # S3 界碑（017）
    assert "app.py" in sent and "def f(): pass" in sent
    assert sent.index("这段代码是干嘛的") < sent.index(_IDE_BEACON)
    # 免疫延伸跟着数据走（061「锁老文，加新文」）：块头自己声明「不是你的任务」
    assert "不是你的任务" in sent

    # 认领即取走：信箱空了，第二次发送哪怕仍带 ide_context=true 也不再带块
    assert client.get("/api/ide/context").json() is None
    sid = body["session_id"]
    body2 = client.post(
        "/api/runs", json={"text": "再来一轮", "session_id": sid, "ide_context": True}
    ).json()
    _read_events(client, body2["run_id"])
    second = next(
        m.content
        for call in llm.calls
        for m in call
        if m.role == "user" and "再来一轮" in (m.content or "")
    )
    assert _IDE_BEACON not in second


def test_send_without_flag_does_not_claim_mailbox():
    # ide_context 缺省 = False：既有调用方（headless、评测、旧前端）逐字节零
    # 变化，且不许偷偷认领信箱——这是「所见即所送」的服务端半边
    llm = ScriptedLLM([Message(role="assistant", content="好")])
    client = TestClient(create_app(_make_ctx(llm=llm)))
    client.post("/api/ide/context", json={"path": "a.py", "selection": "SECRET = 1"})

    body = client.post("/api/runs", json={"text": "你好"}).json()
    _read_events(client, body["run_id"])

    assert next(m.content for m in llm.calls[0] if m.role == "user") == "你好"
    assert client.get("/api/ide/context").json()["path"] == "a.py"   # 件还在


def test_sync_run_honours_ide_context():
    # 双 run 端点同形（040/081）：headless 同步入口也能带 IDE 上下文
    client = _make_client(reply="收到")
    client.post("/api/ide/context", json={"path": "b.py", "selection": "z = 3"})

    body = client.post("/api/runs/sync", json={"text": "看这个", "ide_context": True}).json()
    assert body["status"] == "completed"

    sent = _user_text_of(client, body["session_id"], "看这个")
    assert sent.startswith("看这个") and "b.py" in sent and "〔IDE 上下文结束〕" in sent
    assert client.get("/api/ide/context").json() is None


def test_busy_session_does_not_claim_mailbox():
    # 认领发生在 create_if_idle 的 409 之后：会话忙时不该把信箱里那份吃掉
    # （用户被挡下后重发，上下文还得在）
    from facta.server.run_store import STATUS_RUNNING, RunStore

    ctx = _make_ctx()
    sid = ctx.store.create(Session())
    rs = RunStore()
    rs.create_if_idle(sid).status = STATUS_RUNNING

    client = TestClient(create_app(ctx, store=rs))
    client.post("/api/ide/context", json={"path": "c.py", "selection": "w = 4"})

    resp = client.post(
        "/api/runs", json={"text": "挤不进去", "session_id": sid, "ide_context": True}
    )
    assert resp.status_code == 409
    assert client.get("/api/ide/context").json()["path"] == "c.py"


def test_concurrent_sends_only_one_claims_mailbox():
    # 先到先得：pop 与置空在同一把锁内 ⇒ 两个并发发送不会都拿到同一份。
    # 断言的是「恰好一个」而不是「哪一个」——谁赢都不该改变这个不变量，
    # 所以这条与调度时序无关，不是靠 sleep 碰运气的 flaky 测试。
    import threading
    from concurrent.futures import ThreadPoolExecutor

    ctx = _make_ctx()
    sids = [ctx.store.create(Session()), ctx.store.create(Session())]
    # 放行两个在跑（RunStore 缺省 max_in_flight=1，会让第二个先撞 409 而根本
    # 走不到认领那一步）；create_app 的生产缺省是 3
    client = TestClient(create_app(ctx, store=RunStore(max_in_flight=2)))
    client.post("/api/ide/context", json={"path": "race.py", "selection": "ONLY = 1"})

    barrier = threading.Barrier(2)

    def send(sid: str) -> dict:
        barrier.wait()   # 两个线程尽量同时撞进端点，把竞态窗口开到最大
        return client.post(
            "/api/runs", json={"text": "抢", "session_id": sid, "ide_context": True}
        ).json()

    with ThreadPoolExecutor(2) as pool:
        runs = list(pool.map(send, sids))
    for r in runs:
        _read_events(client, r["run_id"])

    assert sum("ONLY = 1" in _user_text_of(client, r["session_id"], "抢") for r in runs) == 1
    assert client.get("/api/ide/context").json() is None


# ---------- ADR 115（M1）：Task 端点 ----------

_TASK_TERMINAL_STATES = ("done", "failed", "cancelled", "blocked", "waiting-steer")


def _wait_task(client: TestClient, task_id: str, timeout: float = 5.0) -> dict:
    """轮询到任务离开 running/queued（worker 是真后台线程，用轮询不用 sleep 碰运气）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        d = client.get(f"/api/tasks/{task_id}").json()
        if d["status"] in _TASK_TERMINAL_STATES:
            return d
        time.sleep(0.02)
    raise AssertionError(f"任务未在 {timeout}s 内落等待/终态：{d['status']}")


def _make_done_task(client: TestClient) -> tuple[dict, dict]:
    """建一个一发即 done 的任务（无计划＝一发），返回（创建响应, 终态视图）。"""
    resp = client.post("/api/tasks", json={"goal": "做个一发的小事"})
    assert resp.status_code == 202
    created = resp.json()
    return created, _wait_task(client, created["task_id"])


def test_task_create_to_done_with_kickoff_hint():
    client = _make_client()
    created, done = _make_done_task(client)
    assert done["status"] == "done"
    assert done["goal"] == "做个一发的小事"
    assert len(done["run_ids"]) == 1
    # 产物=引用，不新建存储
    assert done["artifacts"] == {
        "session_id": created["session_id"],
        "run_ids": done["run_ids"],
    }
    # 首条消息 = goal + 极简 kickoff 提示
    msgs = client.get(f"/api/sessions/{created['session_id']}/messages").json()
    assert any("做个一发的小事" in m["content"] and "make_plan" in m["content"] for m in msgs)


def test_task_empty_goal_is_400():
    client = _make_client()
    assert client.post("/api/tasks", json={"goal": "   "}).status_code == 400


def test_task_list_get_and_billing_shape():
    client = _make_client()
    created, done = _make_done_task(client)
    tid = created["task_id"]

    listed = client.get("/api/tasks").json()
    assert any(t["task_id"] == tid for t in listed)
    assert client.get(f"/api/tasks/{tid}").json()["status"] == "done"

    billing = client.get(f"/api/tasks/{tid}/billing").json()
    # Spec 4 2.4 加法键：entries/spend/budget（旧消费方只读原有三键不受影响）
    assert set(billing) == {"totals", "runs", "approx_runs", "entries", "spend", "budget"}
    assert billing["runs"][0]["run_id"] == done["run_ids"][0]
    assert isinstance(billing["approx_runs"], list)
    assert isinstance(billing["entries"], list)
    assert billing["budget"] is None


def test_task_unknown_and_bad_id_are_404():
    client = _make_client()
    assert client.get("/api/tasks/nope").status_code == 404
    assert client.get("/api/tasks/../../etc").status_code in (404, 400)


def test_task_terminal_rejects_cancel_and_resume():
    client = _make_client()
    created, _ = _make_done_task(client)
    tid = created["task_id"]
    assert client.post(f"/api/tasks/{tid}/cancel").status_code == 409
    assert client.post(f"/api/tasks/{tid}/resume", json={}).status_code == 409


def test_task_archive_restore_roundtrip_and_rejects_unfinished():
    """归档/恢复（PRD prd-task-archive.md）：只加时间戳、不改状态、幂等、未结束拒绝。"""
    from facta.orchestrator.task import TASK_RUNNING, TaskStore

    client = _make_client()
    created, done = _make_done_task(client)
    tid = created["task_id"]
    assert done["archived_at"] == 0.0

    archived = client.post(f"/api/tasks/{tid}/archive")
    assert archived.status_code == 200
    body = archived.json()
    assert body["archived_at"] > 0
    assert body["status"] == "done"                 # 归档 ≠ 关闭：状态一个字不动
    assert body["outcome_evidence"] == done["outcome_evidence"]
    first_stamp = body["archived_at"]

    # 幂等：重复归档不刷新时间戳（否则「归档时间」随点击漂移）
    again = client.post(f"/api/tasks/{tid}/archive").json()
    assert again["archived_at"] == first_stamp
    assert client.get(f"/api/tasks/{tid}").json()["archived_at"] == first_stamp

    restored = client.post(f"/api/tasks/{tid}/restore")
    assert restored.status_code == 200
    assert restored.json()["archived_at"] == 0.0
    assert restored.json()["status"] == "done"
    # 恢复也是幂等的：未归档任务再恢复不出错
    assert client.post(f"/api/tasks/{tid}/restore").json()["archived_at"] == 0.0

    # 未结束任务没有归档入口；绕过 UI 直接调也明确拒绝，状态不变
    running = TaskStore().create("还在跑", session_id=created["session_id"])
    running.status = TASK_RUNNING
    TaskStore().save(running)
    refused = client.post(f"/api/tasks/{running.task_id}/archive")
    assert refused.status_code == 409
    assert "任务还没结束" in refused.json()["detail"]
    assert client.get(f"/api/tasks/{running.task_id}").json()["status"] == "running"

    assert client.post("/api/tasks/nope/archive").status_code == 404
    assert client.post("/api/tasks/nope/restore").status_code == 404


def test_steer_endpoint_validation():
    client = _make_client()
    created, done = _make_done_task(client)
    rid = done["run_ids"][0]
    # 未知 run / 空文本 / 终态 run 三档
    assert client.post("/api/runs/nope/steer", json={"text": "x"}).status_code == 404
    assert client.post(f"/api/runs/{rid}/steer", json={"text": "  "}).status_code == 400
    assert client.post(f"/api/runs/{rid}/steer", json={"text": "改方向"}).status_code == 409


def test_runs_response_fields_snapshot():
    """/api/runs 响应是显式挑字段（ADR 115 评审问题 8 的钉子）：
    Run 新增 task_id/usage 等字段不得漏进响应——形状变了先来改这条。

    ADR 122 加法两键：resumed_from（由哪次恢复而来）与 resume
    （{attempt, reason}）——刷新页面后据此复原系统说明，不依赖事件重放。
    PRD prd-task-detail-workbench 加法一键：created_at（进度流水按真实时间排序）。
    PRD prd-workbench-phase2 加法一键：last_action（首屏进度行的最近动作）。
    """
    client = _make_client()
    _, done = _make_done_task(client)
    rows = client.get("/api/runs").json()
    assert rows
    for row in rows:
        assert set(row) == {"run_id", "session_id", "status", "title", "preview",
                            "created_at", "resumed_from", "resume", "last_action"}
        assert row["resumed_from"] == ""
        assert set(row["resume"]) == {"attempt", "reason"}
        assert row["last_action"] == {}   # 无工具调用的 Run 不记最近动作


# ---------- app.py 覆盖率边界：路由错误分支 / SSE 接线 / 长任务阻塞 ----------


def test_skill_endpoints_reject_bad_input(monkeypatch):
    """技能安装端点的可修正错误统一 400；ZIP 超限 413。"""
    import facta.server.app as mod

    client = _make_client()
    monkeypatch.setattr(mod, "MAX_ZIP_BYTES", 10)
    assert client.post("/api/skills/upload", content=b"x" * 11).status_code == 413
    assert client.post("/api/skills/upload", content=b"").status_code == 400

    assert client.post("/api/skills/preview", json={"source": {"kind": "zip"}}).status_code == 400
    assert client.post("/api/skills/preview", json={"source": {"kind": "nope"}}).status_code == 400
    assert client.post(
        "/api/skills/preview", json={"source": {"kind": "curated", "id": "nope"}},
    ).status_code == 400
    assert client.post(
        "/api/skills/install", json={"preview_id": "nope", "mode": "enable"},
    ).status_code == 409

    assert client.post("/api/skills/sk_nope/enable").status_code == 400
    assert client.post("/api/skills/sk_nope/disable").status_code == 400
    assert client.delete("/api/skills/sk_nope").status_code == 400

    assert client.post(
        "/api/skills/sources", json={"id": "nope", "enabled": False},
    ).status_code == 400
    assert client.post("/api/skills/sources", json={"label": "x"}).status_code == 400
    assert client.post(
        "/api/skills/sources", json={"url": "https://example.com/x", "label": "x"},
    ).status_code == 400
    assert client.delete("/api/skills/sources/nope").status_code == 400


def test_fw_pages_and_note_errors(monkeypatch, tmp_path):
    """静态入口页可开；笔记过大 413；未启用向量库时同步 503。"""
    import facta.server.app as mod

    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "big.md").write_text("x" * 20, encoding="utf-8")
    monkeypatch.setattr(mod, "NOTES_DIR", notes)
    monkeypatch.setattr(mod, "NOTE_MAX_BYTES", 10)

    client = _make_client()
    for path in ("/tasks", "/skills", "/projects", "/memory", "/graph", "/notes", "/mcp", "/review", "/brief"):
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert "text/html" in resp.headers["content-type"]

    assert client.get("/api/notes/big.md").status_code == 413
    assert client.post("/api/notes/sync").status_code == 503


def test_notes_sync_maps_directory_error_to_503(monkeypatch):
    """sync_notes 的目录/删除安全阀异常 → 503，不漏成 500。"""
    import facta.server.app as mod

    ctx = _make_ctx()
    ctx.kb = object()

    def boom(kb, notes_dir):
        raise RuntimeError("目录异常")

    monkeypatch.setattr(mod, "sync_notes", boom)
    resp = TestClient(create_app(ctx)).post("/api/notes/sync")
    assert resp.status_code == 503
    assert "目录异常" in resp.json()["detail"]


def test_project_endpoint_error_branches(tmp_path, monkeypatch):
    """项目登记/切换的 409/400/404 分支。"""
    monkeypatch.setattr("facta.projects.PROJECTS_DIR", tmp_path / "projects")
    client = _make_client()
    root = tmp_path / "repo"
    root.mkdir()

    # 就地式记忆未确认 → 400
    assert client.post("/api/projects", json={
        "name": "p", "repo_root": str(root), "memory_mode": "in-repo",
    }).status_code == 400
    assert client.post("/api/projects", json={
        "name": "p", "repo_root": str(root),
    }).status_code == 201
    # 重名 → 409
    assert client.post("/api/projects", json={
        "name": "p", "repo_root": str(tmp_path),
    }).status_code == 409
    assert client.put("/api/projects/nope", json={"memory_mode": "centralized"}).status_code == 404
    assert client.put("/api/projects/p", json={"memory_mode": "bogus"}).status_code == 400


def test_project_remove_registration_endpoint(tmp_path, monkeypatch):
    """PROD-12：DELETE 只删登记不删数据；repo_exists 现算；路径还在 409、未登记 404。"""
    monkeypatch.setattr("facta.projects.PROJECTS_DIR", tmp_path / "projects")
    client = _make_client()
    repo = tmp_path / "repo"
    repo.mkdir()
    created = client.post("/api/projects", json={"name": "ghost", "repo_root": str(repo)})
    assert created.status_code == 201
    project = created.json()["project"]
    assert project["repo_exists"] is True
    learned = Path(project["learned_path"])
    (learned / "preferences.md").write_text("旧记忆\n", encoding="utf-8")

    listed = client.get("/api/projects").json()["projects"]
    assert [p["name"] for p in listed] == ["ghost"]
    assert listed[0]["repo_exists"] is True

    # 路径还在：拒绝移除（那种情况该做的是修正/迁移），条目保留
    refused = client.delete("/api/projects/ghost")
    assert refused.status_code == 409
    assert "项目路径仍存在" in refused.json()["detail"]
    assert client.get("/api/projects").json()["projects"][0]["name"] == "ghost"

    repo.rmdir()
    assert client.get("/api/projects").json()["projects"][0]["repo_exists"] is False
    removed = client.delete("/api/projects/ghost")
    assert removed.status_code == 200
    assert removed.json()["removed"]["name"] == "ghost"
    assert client.get("/api/projects").json()["projects"] == []
    # 只删登记：记忆桶文件仍在
    assert (learned / "preferences.md").read_text(encoding="utf-8") == "旧记忆\n"

    assert client.delete("/api/projects/ghost").status_code == 404

    # 路径恢复后同名同路径重新登记：learned_path 不变、旧记忆继续可读
    repo.mkdir()
    again = client.post("/api/projects", json={"name": "ghost", "repo_root": str(repo)})
    assert again.status_code == 201
    assert again.json()["project"]["learned_path"] == project["learned_path"]
    assert (learned / "preferences.md").read_text(encoding="utf-8") == "旧记忆\n"


def test_cancel_blocked_task_terminates_immediately():
    """挂起态取消就地落终态，不悬着等 worker。"""
    from facta.orchestrator.task import TASK_BLOCKED, TaskStore

    client = _make_client()
    sid = client.post("/api/sessions").json()["id"]
    task = TaskStore().create("等待恢复", session_id=sid)
    task.status = TASK_BLOCKED
    TaskStore().save(task)

    resp = client.post(f"/api/tasks/{task.task_id}/cancel")
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
    assert client.get(f"/api/tasks/{task.task_id}").json()["status"] == "cancelled"


def test_cancel_running_task_requests_active_run_cancel():
    """running 任务的取消是异步受理：登记 cancel_requested 并叫停在飞 Run。"""
    from facta.orchestrator.task import TASK_RUNNING, TaskStore
    from facta.server.run_store import RunStore

    rs = RunStore()
    client = TestClient(create_app(_make_ctx(), store=rs))
    sid = client.post("/api/sessions").json()["id"]
    run = rs.create_if_idle(sid)
    task = TaskStore().create("在跑", session_id=sid)
    task.status = TASK_RUNNING
    TaskStore().save(task)
    run.task_id = task.task_id

    resp = client.post(f"/api/tasks/{task.task_id}/cancel")
    assert resp.status_code == 200
    assert resp.json()["cancel_requested"] is True
    assert run.cancel_requested is True


def test_worktree_settle_error_branches(tmp_path, monkeypatch):
    """收口端点的状态/动作/无沙箱/元数据冲突/归属冲突五档拒绝。"""
    import facta.server.app as mod
    from facta.orchestrator.task import TASK_BLOCKED, TASK_RUNNING, TaskStore

    client = _make_client()
    ts = TaskStore()

    running = ts.create("在跑")
    running.status = TASK_RUNNING
    ts.save(running)
    assert client.post(
        f"/api/tasks/{running.task_id}/worktree", json={"action": "merge"},
    ).status_code == 409

    blocked = ts.create("已阻塞")
    blocked.status = TASK_BLOCKED
    ts.save(blocked)
    assert client.post(
        f"/api/tasks/{blocked.task_id}/worktree", json={"action": "bogus"},
    ).status_code == 400
    assert client.post(
        f"/api/tasks/{blocked.task_id}/worktree", json={"action": "merge"},
    ).status_code == 404

    wt = tmp_path / "wt"
    wt.mkdir()
    with_wt = ts.create("有沙箱")
    with_wt.status = TASK_BLOCKED
    with_wt.worktree = str(wt)
    ts.save(with_wt)

    monkeypatch.setattr(mod, "_metadata_conflict", lambda task, path: "元数据冲突")
    assert client.post(
        f"/api/tasks/{with_wt.task_id}/worktree", json={"action": "merge"},
    ).status_code == 409

    monkeypatch.setattr(mod, "_metadata_conflict", lambda task, path: "")
    monkeypatch.setattr(mod, "_sandbox_owned", lambda task, binding, path: "归属冲突")
    assert client.post(
        f"/api/tasks/{with_wt.task_id}/worktree", json={"action": "merge"},
    ).status_code == 409


def test_task_worker_blocks_when_installed_skill_unavailable(monkeypatch):
    """长任务启动前的技能校验失败 → blocked，不落含混 failed。"""
    import facta.server.app as mod

    monkeypatch.setattr(
        mod, "_installed_skill_block_reason", lambda ctx, task: "技能已停用",
    )
    client = _make_client()
    created = client.post("/api/tasks", json={"goal": "只读检查"}).json()
    final = _wait_task(client, created["task_id"])
    assert final["status"] == "blocked"
    assert "技能已停用" in final["blocked_reason"]


def test_run_events_stream_ends_for_finished_run():
    """Run SSE：非法 Last-Event-ID 回落到 0，终态 Run 订阅后补发哨兵正常收口。"""
    from facta.server.run_store import STATUS_COMPLETED, RunStore

    rs = RunStore()
    run = rs.create_if_idle("sid")
    run.finish(STATUS_COMPLETED)
    client = TestClient(create_app(_make_ctx(), store=rs))

    resp = client.get(
        f"/api/runs/{run.run_id}/events", headers={"Last-Event-ID": "not-a-number"},
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert "run.completed" in resp.text


def test_task_events_endpoint_passes_cursor_and_snapshot(monkeypatch):
    """任务级 SSE 的 HTTP 接线：透传 Last-Event-ID，快照含三块。"""
    import facta.server.app as mod

    seen = {}

    def fake_stream(bus, cursor, snapshot):
        seen["cursor"] = cursor
        seen["snapshot"] = snapshot()
        yield "event: snapshot\ndata: {}\n\n"

    monkeypatch.setattr(mod, "task_event_stream", fake_stream)
    client = _make_client()
    resp = client.get("/api/tasks/events", headers={"Last-Event-ID": "gen:7"})
    assert resp.status_code == 200
    assert "event: snapshot" in resp.text
    assert seen["cursor"] == "gen:7"
    assert set(seen["snapshot"]) == {"tasks", "runs", "subtask_summaries"}


def test_steer_running_run_returns_queued():
    """steering 成功路径：在飞 Run 受理后 202。"""
    from facta.server.run_store import RunStore

    rs = RunStore()
    run = rs.create_if_idle("sid")
    client = TestClient(create_app(_make_ctx(), store=rs))
    resp = client.post(f"/api/runs/{run.run_id}/steer", json={"text": "改方向"})
    assert resp.status_code == 202
    assert resp.json() == {"status": "queued"}


# ---------- app.py 错误分支：畸形输入 / 不可读状态 / 冲突重放 ----------


def test_malformed_authority_headers_fail_closed(monkeypatch):
    """畸形 Host/Origin 是外部输入：解析失败按「不可信」处理，不是 500。

    ER-05 的守卫此前只测了「解析成功但不在白名单」那条；解析本身失败
    （`[::1`、`http://[bad]` 这类）落进 except 分支——那条路径没有兜底，
    守卫会在请求入口抛 ValueError 变成 500，反而是最容易被扫的那条缝。
    """
    monkeypatch.setenv("FACTA_ALLOWED_HOSTS", "")
    client = _make_client()

    bad_host = client.get("/api/status", headers={"host": "[::1"})
    assert bad_host.status_code == 400
    assert bad_host.text == "forbidden host"

    bad_origin = client.post(
        "/api/sessions",
        headers={"host": "127.0.0.1:8000", "origin": "http://[::1"},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.text == "forbidden origin"


def test_learned_panel_returns_503_when_memory_file_unreadable(monkeypatch):
    """记忆面板不能把「不可读」伪装成「没有记忆」：503 + 指路，而不是空列表。"""
    import facta.server.app as mod

    def boom(path):
        raise OSError("permission denied")

    monkeypatch.setattr(mod, "ensure_ids", boom)
    resp = _make_client().get("/api/learned")
    assert resp.status_code == 503
    assert "记忆文件不可读" in resp.json()["detail"]


def test_create_task_rejects_unknown_session(tmp_path):
    """会话 id 是请求体来的外部输入：格式非法 400、不存在 404（不是 500）。"""
    client = _make_client()
    assert client.post(
        "/api/tasks", json={"goal": "干活", "session_id": "../../etc/passwd"},
    ).status_code == 400
    assert client.post(
        "/api/tasks", json={"goal": "干活", "session_id": "20990101-000000"},
    ).status_code == 404


def test_create_task_rejects_session_with_in_flight_run():
    """该会话正被 worker 独占（load→改→save）时不能再委派：409，不排队。"""
    rs = RunStore()
    client = TestClient(create_app(_make_ctx(), store=rs))
    sid = client.post("/api/sessions").json()["id"]
    assert not isinstance(rs.create_if_idle(sid, "占位"), str)   # 占住该会话

    resp = client.post("/api/tasks", json={"goal": "干活", "session_id": sid})
    assert resp.status_code == 409
    assert "任务在运行" in resp.json()["detail"]


def test_static_assets_carry_no_cache_header():
    """静态资源 no-cache（新 HTML 配旧 JS 的错配曾让面板静默失灵）。"""
    client = _make_client()
    for path in ("/", "/chat", "/app.js"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "no-cache"


def test_default_entry_is_task_workbench_and_chat_keeps_its_shell():
    """信息架构第二批：/ 是任务工作台（/tasks 同款），对话壳内容不动、URL 仍是 /chat。"""
    client = _make_client()
    entry = client.get("/")
    assert entry.status_code == 200
    assert "任务" in entry.text and 'id="tasks-app"' in entry.text
    assert 'id="tasks-app"' in client.get("/tasks").text
    chat = client.get("/chat")
    assert chat.status_code == 200
    assert 'id="composer"' in chat.text          # 仍是原来那份对话壳
    assert 'id="tasks-app"' not in chat.text


def test_demo_mode_keeps_chat_as_default_entry(monkeypatch):
    """演示工作区不是 Git 仓库：演示模式默认仍落对话页（ADR 121 的例外）。"""
    monkeypatch.setenv("FACTA_DEMO", "1")
    assert 'id="composer"' in _make_client().get("/").text


def test_compose_page_serves_delegation_shell():
    """独立委派页（PRD web-ia-cleanup）：/compose 复用对话壳，委派形态由前端按 pathname 切。"""
    resp = _make_client().get("/compose")
    assert resp.status_code == 200
    assert 'id="composer"' in resp.text
    assert 'id="compose-back"' in resp.text
    assert resp.headers["cache-control"] == "no-cache"


def test_old_compose_deep_links_redirect_to_compose_page():
    """旧深链 /?compose=task、/chat?compose=task 307 到 /compose，query 原样带走不烂链。"""
    client = _make_client()
    for path in ("/", "/chat"):
        resp = client.get(f"{path}?compose=task&preset=review", follow_redirects=False)
        assert resp.status_code == 307
        assert resp.headers["location"] == "/compose?compose=task&preset=review"
    assert client.get("/chat").status_code == 200  # 不带 compose 参数不受影响


def test_skill_sample_zip_is_a_downloadable_zip():
    """随包样例可直接下载：前端「下载样例」按钮背后就是这行。"""
    resp = _make_client().get("/api/skills/sample.zip")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    assert resp.content[:2] == b"PK"


def _pending_approval(client, tool: str, arguments: dict):
    """直造一条待审项（端点与 worker 同源 store：app.state.approvals）。"""
    return client.app.state.approvals.create("t1", "r1", tool, arguments)


def test_approval_decision_rejects_superseded_item():
    """编辑生成新版本后，旧项已 superseded：再裁决 → 409，不借重放执行。"""
    client = _make_client()
    item = _pending_approval(client, "write_file", {"path": "a.txt"})

    edited = client.post(
        f"/api/approvals/{item.id}/decision",
        json={"approved": True, "arguments": {"path": "b.txt"}},
    )
    assert edited.status_code == 200
    assert edited.json()["approval"]["status"] == "pending"   # 新版本重新走审

    again = client.post(f"/api/approvals/{item.id}/decision", json={"approved": True})
    assert again.status_code == 409
    assert again.json()["detail"] == "已被新版本取代"


def test_approval_decision_rejects_replay_with_other_args():
    """已决项带异参重放 = 409，且必须指明与原项的差异（不许「追认」）。"""
    client = _make_client()
    item = _pending_approval(client, "write_file", {"path": "a.txt"})
    assert client.post(
        f"/api/approvals/{item.id}/decision", json={"approved": True},
    ).status_code == 200

    replay = client.post(
        f"/api/approvals/{item.id}/decision",
        json={"approved": True, "arguments": {"path": "b.txt"}},
    )
    assert replay.status_code == 409
    detail = replay.json()["detail"]
    assert "不一致" in detail
    assert "参数：原" in detail and "请求" in detail


def test_reply_status_maps_failed_run_to_failed():
    """失败轮必须落 STATUS_FAILED：终态映射错位会把失败静默显示成完成。"""
    from facta.orchestrator.loop import RunResult
    from facta.server.app import _reply_status
    from facta.server.run_store import STATUS_FAILED

    run = RunStore().create("t", session_id="s")
    assert _reply_status(run, RunResult.FAILED, None) == STATUS_FAILED
