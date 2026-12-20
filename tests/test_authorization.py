"""ADR 117 §3/§4 授权档位 + 任务级首写授权：结构与链路钉子。

不变量：
- readonly 结构性缺席：写/终端工具不在 registry（调不到，不是拦得住）
- write 档：写两件标 WRITE_AUTH_GUARD 确认，run_command 维持 019 动态规则
- 任务级一次性写授权：write 档技能任务首次 write_file/write_note 停 L2，
  approve → 置位 Task.authorized_write（落盘）→ 后续写免停；reject 不置位
- run_command 的 approve 不置位（只有写两件算写授权）
- 覆盖规则：缺省=技能声明档；请求只能收严（write→readonly 允许，放宽 422）
- 主 agent 任务零回归（档位不作用，本文件不重复测——test_app 既有链路即钉子）
"""

import json
import subprocess
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from facta.core.audit import AuditLog
from facta.core.llm import ScriptedLLM
from facta.core.telemetry import UsageLedger
from facta.core.types import Message
from facta.memory.store import Session, SessionStore
from facta.memory.todos import TodoStore
from facta.orchestrator.acceptance import DERIVED_CRITERION_ID
from facta.orchestrator.agent import Agent, ensure_persona
from facta.orchestrator.assemble import AppContext
from facta.server.app import create_app
from facta.server.run_store import RunStore
from facta.skills import (
    AUTH_READONLY,
    AUTH_WRITE,
    SKILL_TOOLS,
    SKILL_WRITE_TOOLS,
    WRITE_AUTH_GUARD,
    SkillSpec,
    build_skill_agent,
    build_skill_registry,
    load_skill,
)
from facta.tools.context import ToolContext
from facta.tools.registry import ToolRegistry


@pytest.fixture(autouse=True)
def _isolate_disk_state(tmp_path, monkeypatch):
    monkeypatch.setattr("facta.server.app.LEARNED_DIR", tmp_path / "learned")
    monkeypatch.setattr("facta.orchestrator.assemble.LEARNED_DIR", tmp_path / "learned")
    monkeypatch.setattr("facta.orchestrator.task.TASKS_DIR", tmp_path / "tasks")
    monkeypatch.setenv("FACTA_USER_MEMORY", str(tmp_path / "user.md"))
    # P0 绑定校验波及（B1）：repo_root 现在必须是 Git 仓（rev-parse 级校验）。
    # fixture 地基补 git init + 首提交——语义不弱化：委派目标仓仍是同一目录，
    # 只是从「登记不围栏」升级为可校验的绑定三元组（baseline=首提交 HEAD）。
    (tmp_path / "base.txt").write_text("seed\n", encoding="utf-8")   # 空目录无从首提交
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
        cwd=tmp_path,
        check=True,
    )


# ---------- 技能文件 ## authorization 节（装配期校验） ----------


def _write_skill(tmp_path: Path, stem: str, body: str) -> Path:
    path = tmp_path / f"{stem}.md"
    path.write_text(f"# {stem}\n\n{body}\n", encoding="utf-8")
    return path


def test_load_skill_authorization_parsing(tmp_path):
    assert load_skill(_write_skill(tmp_path, "a", "人设。")).authorization == AUTH_READONLY   # 缺省
    spec = load_skill(_write_skill(tmp_path, "b", "人设。\n\n## authorization\nwrite"))
    assert spec.authorization == AUTH_WRITE


def test_load_skill_unknown_authorization_raises(tmp_path):
    path = _write_skill(tmp_path, "c", "人设。\n\n## authorization\nadmin")
    with pytest.raises(ValueError, match="authorization"):
        load_skill(path)


def test_load_skill_tools_validation_by_tier(tmp_path):
    # readonly 档声明写工具 = 配置错误，装配期拦（不静默少给）
    path = _write_skill(tmp_path, "d", "人设。\n\n## tools\nread_file\nwrite_file")
    with pytest.raises(ValueError, match="write_file"):
        load_skill(path)
    # write 档声明写工具合法
    spec = load_skill(_write_skill(
        tmp_path, "e", "人设。\n\n## authorization\nwrite\n\n## tools\nread_file\nwrite_file\nrun_command",
    ))
    assert spec.tools == frozenset({"read_file", "write_file", "run_command"})


# ---------- registry 两档结构 ----------


def _registry(tmp_path: Path, tier: str) -> ToolRegistry:
    ctx = ToolContext(notes_dir=tmp_path / "notes", workspace_root=tmp_path)
    return build_skill_registry(ctx, AuditLog(tmp_path / "audit"), tmp_path, tier)


def test_registry_readonly_structural_absence(tmp_path):
    reg = _registry(tmp_path, AUTH_READONLY)
    names = set(reg.names())
    assert not (names & SKILL_WRITE_TOOLS)          # 写/终端结构上缺席（调不到）
    assert "read_file" in names and "read_notes" in names


def test_registry_write_tier_guards(tmp_path):
    reg = _registry(tmp_path, AUTH_WRITE)
    assert set(reg.names()) >= SKILL_WRITE_TOOLS
    # 写两件标 WRITE_AUTH_GUARD（任务级首写授权的工具侧半边）
    for name in ("write_file", "write_note"):
        assert reg.get(name).needs_confirmation == WRITE_AUTH_GUARD
    # run_command 维持 019 动态规则（callable），不改标
    assert callable(reg.get("run_command").needs_confirmation)


def test_worktree_reanchor_keeps_write_auth_guard(tmp_path):
    """ADR 126 补丁：重锚进工作树后确认标记不丢（首写授权缝）。

    registry_in_worktree 重注册的 write_file 回落默认 False 时，可写技能
    首写会零确认直写——本测试锁住 WRITE_AUTH_GUARD 的搬移。
    """
    from facta.tools.worktree import registry_in_worktree

    reg = _registry(tmp_path, AUTH_WRITE)
    sub = registry_in_worktree(reg, tmp_path)
    assert sub.get("write_file").needs_confirmation == WRITE_AUTH_GUARD
    assert callable(sub.get("run_command").needs_confirmation)


def test_registry_unknown_tier_raises(tmp_path):
    with pytest.raises(ValueError, match="授权档位"):
        _registry(tmp_path, "admin")


# ---------- 全链路：写首停 → approve → 置位 → 免停 ----------


def _skill_ctx(tmp_path: Path, spec: SkillSpec, llm: ScriptedLLM) -> AppContext:
    """带技能工厂的最小 ctx：工厂复用生产两件（build_skill_registry +
    build_skill_agent），档位收严逻辑与 assemble._skill_agent_factory 同式。"""
    mother = ToolContext(notes_dir=tmp_path / "notes", workspace_root=tmp_path)
    audit = AuditLog(tmp_path / "audit")

    def build_agent(session: Session, repo_root=None) -> Agent:
        agent = Agent(name="test", system_prompt="测试人设", registry=ToolRegistry())
        ensure_persona(session, agent)
        return agent

    def build_skill(session: Session, name: str, repo_root: Path, authorization: str | None = None) -> Agent:
        effective = authorization or spec.authorization
        registry = build_skill_registry(mother, audit, repo_root, effective)
        return build_skill_agent(
            spec if effective == spec.authorization else replace(spec, authorization=effective),
            registry, session,
        )

    return AppContext(
        provider="mock",
        ledger=UsageLedger(),
        embedder=None,
        llm=llm,
        internal_llm=ScriptedLLM([]),
        kb=None,
        store=SessionStore(Path(tempfile.mkdtemp()) / "sessions"),
        build_agent=build_agent,
        todos=TodoStore(Path(tempfile.mkdtemp()) / "todos.json"),
        skills={spec.name: spec},
        build_skill_agent=build_skill,
    )


def _write_call(cid: str, path: str) -> Message:
    return Message(role="assistant", content="", tool_calls=[
        {"id": cid, "name": "write_file", "arguments": json.dumps({"path": path, "content": "x"})},
    ])


def _run_write_task(
    tmp_path: Path, llm: ScriptedLLM, *, approves: list[bool], store: RunStore | None = None,
) -> tuple[dict, TestClient]:
    """跑一个 write 档技能任务：按 approves 序列裁决挂起的确认，返回 (任务视图, client)。

    store 可外部注入——要看确认事件载荷（kind）时从 Run 上取，不折腾 SSE。
    ADR 126：可写技能在任务自己的工作树里写文件，repo_root 需是真 git 仓库
    才有绑定（settle 合回也依赖它）；scaffolding（notes/tasks 等）放在仓外
    tmp_path 下，保证收口前置「目标工作区干净」成立。
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "base.txt").write_text("seed\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
        cwd=repo, check=True,
    )
    spec = SkillSpec(
        name="demo", system_prompt="测试技能", authorization=AUTH_WRITE,
        tools=frozenset(SKILL_TOOLS | SKILL_WRITE_TOOLS), max_tool_rounds=5,
    )
    client = TestClient(create_app(_skill_ctx(tmp_path, spec, llm), store=store or RunStore()))
    tid = client.post("/api/tasks", json={"goal": "改文件", "skill": "demo", "repo_root": str(repo)}).json()["task_id"]

    run_id = None
    deadline = time.time() + 5
    for approve in approves:
        # 轮询到挂起确认出现（worker 是真线程，确认缝有毫秒级竞态）
        resp = None
        while time.time() < deadline:
            d = client.get(f"/api/tasks/{tid}").json()
            if d["run_ids"]:
                run_id = d["run_ids"][0]
            if run_id:
                resp = client.post(f"/api/runs/{run_id}/confirm", json={"approve": approve})
                if resp.status_code == 200:
                    break
            time.sleep(0.02)
        assert resp is not None and resp.status_code == 200, f"确认未挂起（approve={approve}）"

    while time.time() < deadline:
        d = client.get(f"/api/tasks/{tid}").json()
        # R3 补：write 档新任务先落 waiting-steer 要求人工证据；本文件只核对
        # 授权置位与确认事件，用既有验收接口替用户完成证据确认。
        if d["status"] == "waiting-steer" and (d.get("acceptance") or {}).get("derived"):
            client.post(
                f"/api/tasks/{tid}/acceptance/{DERIVED_CRITERION_ID}/confirm",
                json={"status": "passed", "detail": "测试夹具确认"},
            )
            time.sleep(0.02)
            continue
        if d["status"] in ("done", "failed", "cancelled", "blocked", "waiting-steer"):
            return d, client
        time.sleep(0.02)
    raise AssertionError(f"任务未落终态：{d['status']}")


def test_write_first_stop_approve_then_free(tmp_path):
    """首写停 L2 → approve 置位（落盘）→ 第二写免停直过（钉子②核心链）。

    ADR 126 落点：写进任务自己的工作树（exec_mode=sandbox），收口合回绑定
    仓库——合入前检出目录零写入。
    """
    llm = ScriptedLLM([
        _write_call("c1", "a.txt"),
        _write_call("c2", "b.txt"),
        Message(role="assistant", content="写完了"),
    ])
    done, client = _run_write_task(tmp_path, llm, approves=[True])

    assert done["status"] == "done"
    assert done["authorization"] == AUTH_WRITE          # 缺省=技能声明档
    assert done["authorized_write"] is True             # approve 置位（TaskStore 落盘）
    assert done["exec_mode"] == "sandbox"               # ADR 126：可写技能=沙箱任务
    wt = Path(done["worktree"])
    assert (wt / "a.txt").exists() and (wt / "b.txt").exists()   # 写进任务工作树
    assert not (tmp_path / "repo" / "a.txt").exists()            # 合入前检出零写入

    # 收口合回绑定仓库（P0-2：merge 先 GET 预览拿候选）
    preview = client.get(f"/api/tasks/{done['task_id']}/worktree").json()
    merged = client.post(
        f"/api/tasks/{done['task_id']}/worktree",
        json={"action": "merge", "candidate": preview["candidate"]},
    )
    assert merged.json()["status"] == "merged"
    assert (tmp_path / "repo" / "a.txt").exists() and (tmp_path / "repo" / "b.txt").exists()


def test_write_reject_not_authorized(tmp_path):
    """reject 不置位、零交付不进入验收门（评测 C2 / EV-1219-05）。

    拒绝写入后没有产物、没有工作树；任务应如实停在 waiting-steer，文案说
    「没有产生交付，不进入验收」，而不是「结果已生成，但验收未完成」。
    """
    llm = ScriptedLLM([
        _write_call("c1", "pwned.txt"),
        Message(role="assistant", content="好的，不写了"),
    ])
    done, client = _run_write_task(tmp_path, llm, approves=[False])

    assert done["status"] == "waiting-steer"
    assert done["authorized_write"] is False
    assert not (tmp_path / "repo" / "pwned.txt").exists()
    # 收口在 worker 退出的 finally 里，状态先落盘；等空沙箱清理完再断言
    deadline = time.time() + 5
    while time.time() < deadline and done["worktree"]:
        time.sleep(0.02)
        done = client.get(f"/api/tasks/{done['task_id']}").json()
    assert done["worktree"] == ""                       # 零产物沙箱就地清理
    assert done.get("acceptance") is None                # 不派生人工验收
    assert "写入被拒绝" in done["blocked_reason"]
    assert "不进入验收" in done["blocked_reason"]
    assert "结果已生成" not in done["blocked_reason"]


def test_run_command_approve_does_not_set_write_auth(tmp_path):
    """run_command 确认（019 动态规则）零改动：approve 不置位写授权。"""
    llm = ScriptedLLM([
        Message(role="assistant", content="", tool_calls=[
            {"id": "c1", "name": "run_command", "arguments": json.dumps({"command": "touch t.txt"})},
        ]),
        Message(role="assistant", content="跑完了"),
    ])
    done, _client = _run_write_task(tmp_path, llm, approves=[True])

    assert done["status"] == "done"
    assert done["authorized_write"] is False             # 只有写两件算写授权
    assert (Path(done["worktree"]) / "t.txt").exists()   # 命令在任务工作树里执行（ADR 126）


def test_confirm_event_kind_marks_write_auth(tmp_path):
    """ADR 118 §3 钉子：write 档首写停的 confirm.request 载荷 kind=write-auth，
    run_command 的常规确认 kind 保持空串（聊天页/面板文案零变化）。"""
    store = RunStore()
    llm = ScriptedLLM([
        _write_call("c1", "a.txt"),
        Message(role="assistant", content="", tool_calls=[
            {"id": "c2", "name": "run_command", "arguments": json.dumps({"command": "touch t.txt"})},
        ]),
        Message(role="assistant", content="完事"),
    ])
    done, _client = _run_write_task(tmp_path, llm, approves=[True, True], store=store)

    assert done["status"] == "done"
    run = store.get(done["run_ids"][0])
    kinds = [e.data["kind"] for e in run.events if e.type == "confirm.request"]
    assert kinds == [WRITE_AUTH_GUARD, ""]   # 写两件带档位语义，其余透传


# ---------- 覆盖规则：缺省=声明档，请求只收严 ----------


def test_default_workspace_task_first_write_stops_once(tmp_path, monkeypatch):
    """ADR 127：未绑定项目的主 Agent 任务首写停一次，批准后同任务免停。

    B5 实测旧行为：默认工作区任务审批 0 次（`write_file` 免确认直写），任务卡
    却写「可写 · 逐次确认」。这里钉服务端真值——第一次写挂确认、批准后置位
    `authorized_write`，第二次写不再停。
    """
    from facta.tools import worktree as wt_mod

    monkeypatch.delenv("FACTA_AGENT_WORKSPACE", raising=False)
    ws = tmp_path / "default-ws"
    ws.mkdir()
    (ws / "seed.txt").write_text("seed\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=ws, check=True)
    subprocess.run(["git", "add", "-A"], cwd=ws, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
        cwd=ws, check=True,
    )
    # 默认工作区 = 本任务的沙箱根；沙箱目录住仓外（合入前置要求目标干净）
    monkeypatch.setattr(wt_mod, "WORKSPACE_ROOT", ws)
    monkeypatch.setattr(wt_mod, "WORKTREES_DIR", tmp_path / "worktrees")

    spec = SkillSpec(
        name="demo", system_prompt="测试技能", authorization=AUTH_WRITE,
        tools=frozenset(SKILL_TOOLS | SKILL_WRITE_TOOLS), max_tool_rounds=5,
    )
    llm = ScriptedLLM([
        _write_call("c1", "a.txt"),
        _write_call("c2", "b.txt"),
        Message(role="assistant", content="写完了"),
    ])
    client = TestClient(create_app(_skill_ctx(tmp_path, spec, llm)))
    tid = client.post("/api/tasks", json={"goal": "改默认工作区"}).json()["task_id"]

    # 首写必须停一次确认（不批准就不往下走）
    deadline = time.time() + 10
    confirmed = 0
    while time.time() < deadline:
        view = client.get(f"/api/tasks/{tid}").json()
        if view["run_ids"]:
            resp = client.post(
                f"/api/runs/{view['run_ids'][0]}/confirm", json={"approve": True},
            )
            if resp.status_code == 200:
                confirmed += 1
                break
        time.sleep(0.02)
    assert confirmed == 1, "首写未停确认（ADR 127 的授权缝没接上）"

    while time.time() < deadline:
        view = client.get(f"/api/tasks/{tid}").json()
        if view["status"] == "waiting-steer" and (view.get("acceptance") or {}).get("derived"):
            client.post(
                f"/api/tasks/{tid}/acceptance/{DERIVED_CRITERION_ID}/confirm",
                json={"status": "passed", "detail": "测试夹具确认"},
            )
            time.sleep(0.02)
            continue
        if view["status"] in ("done", "failed", "cancelled", "blocked", "waiting-steer"):
            break
        time.sleep(0.02)

    assert view["status"] == "done", view
    assert view["authorized_write"] is True        # 批准后置位（同任务免确认）
    assert view["repo_root"] == ""                 # 前提：未绑定项目
    wt = Path(view["worktree"])
    # 第二次写没再停确认：单次批准后两个文件都落地（否则会卡在第二个确认上）
    assert (wt / "a.txt").exists() and (wt / "b.txt").exists()


def test_task_authorization_override_rules(tmp_path, monkeypatch):
    write_spec = SkillSpec(name="demo", system_prompt="写技能", authorization=AUTH_WRITE)
    read_spec = SkillSpec(name="lite", system_prompt="读技能", authorization=AUTH_READONLY)
    llm = ScriptedLLM([Message(role="assistant", content="好")])
    ctx = replace(_skill_ctx(tmp_path, write_spec, llm), skills={"demo": write_spec, "lite": read_spec})
    monkeypatch.setattr("facta.server.app._task_worker", lambda *a: None)   # 只验建档口径，不起真 worker
    client = TestClient(create_app(ctx))

    # 缺省 = 技能声明档（文件是声明，请求是约束）
    tid = client.post("/api/tasks", json={"goal": "g", "skill": "demo"}).json()["task_id"]
    assert client.get(f"/api/tasks/{tid}").json()["authorization"] == AUTH_WRITE
    # 收严 write→readonly 允许
    tid = client.post("/api/tasks", json={"goal": "g", "skill": "demo", "authorization": "readonly"}).json()["task_id"]
    assert client.get(f"/api/tasks/{tid}").json()["authorization"] == AUTH_READONLY
    # 放宽 readonly→write 拒 422（真值源唯一：放宽须改技能文件）
    assert client.post("/api/tasks", json={"goal": "g", "skill": "lite", "authorization": "write"}).status_code == 422
    # 无 skill 带 authorization = 400；未知档/未知 skill = 422
    assert client.post("/api/tasks", json={"goal": "g", "authorization": "write"}).status_code == 400
    assert client.post("/api/tasks", json={"goal": "g", "skill": "demo", "authorization": "admin"}).status_code == 422
    assert client.post("/api/tasks", json={"goal": "g", "skill": "nope"}).status_code == 422
