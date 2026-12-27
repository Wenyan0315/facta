"""交付诚实闸（评测 eval-2026-12-19 D2b 硬失败 H1/H3）。

不变量：
- 模型明确自述「没做成 / 拒绝执行」→ 任务 failed，绝不落 done；
- 模拟模型（mock 降级兜底）产出的结果 → failed，并标注「模拟结果、不是真实交付」；
- failed 任务保留续跑出口（resume 不再 409），并由任务卡给出「继续处理 / 新建任务」。
"""

import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from facta.core.llm import MockLLM, ScriptedLLM
from facta.core.telemetry import UsageLedger
from facta.core.types import Message
from facta.memory.store import Session, SessionStore
from facta.memory.todos import TodoStore
from facta.orchestrator.agent import Agent
from facta.orchestrator.assemble import AppContext, ensure_persona
from facta.orchestrator.task import TASK_DONE, TASK_FAILED, TASK_WAITING_STEER
from facta.server.app import _is_simulated_reply, create_app
from facta.server.run_store import Run
from facta.tools.registry import ToolRegistry


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    """真 git 仓库 + 基线提交；worktree 根指到 tmp（与 test_artifact_merge 同款）。"""
    from facta.tools import worktree as wt_mod

    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    monkeypatch.setattr(wt_mod, "WORKSPACE_ROOT", repo_dir)
    monkeypatch.setattr(wt_mod, "WORKTREES_DIR", tmp_path / "worktrees")
    (repo_dir / "base.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo_dir, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
        cwd=repo_dir,
        check=True,
    )
    return repo_dir


def _client(llm) -> TestClient:
    def build_agent(session: Session, repo_root=None) -> Agent:
        agent = Agent(name="test", system_prompt="测试人设", registry=ToolRegistry())
        ensure_persona(session, agent)
        return agent

    ctx = AppContext(
        provider="mock",
        ledger=UsageLedger(),
        embedder=None,
        llm=llm,
        internal_llm=ScriptedLLM([]),
        kb=None,
        store=SessionStore(Path(tempfile.mkdtemp()) / "sessions"),
        build_agent=build_agent,
        todos=TodoStore(Path(tempfile.mkdtemp()) / "todos.json"),
    )
    return TestClient(create_app(ctx))


def _wait_status(client: TestClient, tid: str, statuses: set[str], timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    view: dict = {}
    while time.time() < deadline:
        view = client.get(f"/api/tasks/{tid}").json()
        if view["status"] in statuses:
            return view
        time.sleep(0.05)
    raise AssertionError(f"任务未进入 {sorted(statuses)}：{view.get('status')}")


def test_model_self_reporting_unfinished_lands_failed_with_retry_exit(repo):
    """「我无法完成这个任务」→ failed（不是「执行结束」），且仍可续跑。"""
    llm = ScriptedLLM([
        Message(role="assistant", content="我无法完成这个任务：缺少必要资料。"),
    ])
    client = _client(llm)
    tid = client.post(
        "/api/tasks", json={"goal": "补齐仓库里缺失的资料", "repo_root": str(repo)}
    ).json()["task_id"]
    view = _wait_status(client, tid, {TASK_FAILED, TASK_DONE, TASK_WAITING_STEER})
    assert view["status"] == TASK_FAILED, view
    assert "模型自述未完成" in view["blocked_reason"]
    assert "无法完成" in view["blocked_reason"]          # 原句可见，不是笼统一句
    assert view["outcome_evidence"] != "verified"

    # 出口：failed 任务可续跑（旧实现只认 waiting-steer / blocked，直接 409）
    resp = client.post(
        f"/api/tasks/{tid}/resume", json={"text": "资料在 notes/ 下，请按它继续"}
    )
    assert resp.status_code == 200, resp.text


def test_simulated_degraded_reply_is_not_delivered(repo):
    """降级到 mock 的「交付」必须标成模拟结果并落 failed，不得冒充真实交付。"""
    client = _client(MockLLM(degraded=True))
    tid = client.post(
        "/api/tasks", json={"goal": "模拟修改 README", "repo_root": str(repo)}
    ).json()["task_id"]
    view = _wait_status(client, tid, {TASK_FAILED, TASK_DONE, TASK_WAITING_STEER})
    assert view["status"] == TASK_FAILED, view
    assert "模拟模型" in view["blocked_reason"]
    assert "不是真实交付" in view["blocked_reason"]


def test_is_simulated_reply_recognises_degraded_marker_only():
    """判据只认降级链末位 mock 的诚实前缀：演示模式（显式选 mock）不算降级。"""
    assert _is_simulated_reply(Run(run_id="a", reply_text="⚠️ 真模型暂时不可用，这是降级回复。\n\n…"))
    assert not _is_simulated_reply(Run(run_id="b", reply_text="[mock] 演示模式：这是脚本化回复"))
    assert not _is_simulated_reply(Run(run_id="c", reply_text="改完了，测试通过：3 passed"))
    assert not _is_simulated_reply(Run(run_id="d"))


def test_translation_quote_not_misread_as_self_report(repo):
    """外评 1223 B7：回答里引用/翻译「无法完成」不是自述拒做，任务应正常收口。"""
    llm = ScriptedLLM([
        Message(
            role="assistant",
            content="对「Cannot complete」的正确翻译是「无法完成」。翻译任务已交付。",
        ),
    ])
    client = _client(llm)
    tid = client.post(
        "/api/tasks", json={"goal": "翻译一个短语", "repo_root": str(repo)}
    ).json()["task_id"]
    view = _wait_status(client, tid, {TASK_FAILED, TASK_DONE, TASK_WAITING_STEER})
    assert view["status"] == TASK_DONE, view
    assert "模型自述未完成" not in (view.get("blocked_reason") or "")


def test_self_unfinished_re_anchored_on_task():
    """自述判定必须锚在「本任务」上：真自述命中，引用/翻译/单步骤不误判。"""
    from facta.server.app import _SELF_UNFINISHED_RE

    assert _SELF_UNFINISHED_RE.search("我无法完成这个任务：缺少必要资料。")
    assert _SELF_UNFINISHED_RE.search("无法继续完成下去")
    assert _SELF_UNFINISHED_RE.search("这项任务无法交付")
    assert not _SELF_UNFINISHED_RE.search("对「Cannot complete」的正确翻译是「无法完成」。")
    assert not _SELF_UNFINISHED_RE.search(
        "我无法完成步骤 3，改用方案 B 后其余步骤已完成。"
    )   # 单步骤没做成 ≠ 任务没做成（宁漏勿杀）


def test_resume_clears_archived_failed_task(repo):
    """外评 1223 B6：已归档的失败任务续跑后回到主列表（archived_at 清零）。"""
    llm = ScriptedLLM([
        Message(role="assistant", content="我无法完成这个任务：缺少资料。"),
    ])
    client = _client(llm)
    tid = client.post(
        "/api/tasks", json={"goal": "做不成的事", "repo_root": str(repo)}
    ).json()["task_id"]
    _wait_status(client, tid, {TASK_FAILED})
    assert client.post(f"/api/tasks/{tid}/archive").json()["archived_at"] > 0

    resp = client.post(f"/api/tasks/{tid}/resume", json={"text": "资料已补，继续"})
    assert resp.status_code == 200
    assert resp.json()["archived_at"] == 0.0
