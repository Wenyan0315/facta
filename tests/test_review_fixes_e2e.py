"""E-R1：三项 P0 合并的任务面板端到端验收（复审修复 Spec §六）。

一条任务走完：临时仓里修失败测试（真实失败 → 修复通过 → 改坏重跑真实失败
→ 再修通过）→ 预览绑定候选与目标 → 沙箱切独立分支制造归属冲突（丢弃被拒、
现场保留）→ 重新归属 → 旧预览因内容变化失效（409）→ 新预览批准合入，且
合入内容与预览一致。

对应回归：P0-1（归属校验）、P0-2（候选指纹/预览失效）、P0-3（同参重跑真执行）。
"""

import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from facta.core.llm import ScriptedLLM
from facta.core.telemetry import UsageLedger
from facta.core.types import Message
from facta.memory.store import Session, SessionStore
from facta.memory.todos import TodoStore
from facta.orchestrator.acceptance import DERIVED_CRITERION_ID
from facta.orchestrator.agent import Agent
from facta.orchestrator.assemble import AppContext, ensure_persona
from facta.orchestrator.task import TASK_DONE
from facta.server.app import create_app
from facta.tools.registry import ToolRegistry

BASE_CALC = "def add(a, b):\n    return a + b + 1\n"
FIXED_CALC = "def add(a, b):\n    return a + b\n"


def _out(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, f"git {' '.join(args)} 失败：{proc.stdout}{proc.stderr}"
    return (proc.stdout + proc.stderr).strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text(BASE_CALC, encoding="utf-8")
    (repo / "test_calc.py").write_text(
        "from calc import add\n\n\ndef test_add():\n    assert add(1, 1) == 2\n",
        encoding="utf-8",
    )
    _out(repo, "init", "-q", "-b", "main")
    _out(repo, "add", "-A")
    _out(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    return repo


def _call(name: str, args: dict) -> dict:
    return {"id": uuid.uuid4().hex[:8], "name": name, "arguments": json.dumps(args)}


def _ctx(llm: ScriptedLLM, sessions_root: Path) -> AppContext:
    """最小 AppContext：registry 恒裸，沙箱重锚自带五件。"""

    def build_agent(session: Session, repo_root=None) -> Agent:
        agent = Agent(
            name="test", system_prompt="测试人设", registry=ToolRegistry(),
            max_tool_rounds=12,   # E-R1 剧本有 7 次工具轮（默认 5 会提前收官）
        )
        ensure_persona(session, agent)
        return agent

    return AppContext(
        provider="mock",
        ledger=UsageLedger(),
        embedder=None,
        llm=llm,
        internal_llm=ScriptedLLM([]),
        kb=None,
        store=SessionStore(sessions_root / "sessions"),
        build_agent=build_agent,
        todos=TodoStore(sessions_root / "todos.json"),
    )


def _wait_task(client: TestClient, tid: str, timeout: float = 90.0) -> str:
    """等任务终态；途中出现的确认（run_command 非只读命令）一律批准。"""
    deadline = time.time() + timeout
    status = ""
    while time.time() < deadline:
        view = client.get(f"/api/tasks/{tid}").json()
        status = view["status"]
        if status in (TASK_DONE, "failed"):
            return status
        # R3 补：跑过命令的新任务先落 waiting-steer 要求人工证据；本用例只核对
        # P0-1/2/3 证据链，用既有确认接口替用户完成证据确认。
        if status == "waiting-steer" and (view.get("acceptance") or {}).get("derived"):
            client.post(
                f"/api/tasks/{tid}/acceptance/{DERIVED_CRITERION_ID}/confirm",
                json={"status": "passed", "detail": "测试夹具确认"},
            )
        pending = [
            it for it in client.get("/api/approvals", params={"task_id": tid}).json()["approvals"]
            if it["status"] == "pending"
        ]
        if pending:
            client.post(f"/api/approvals/{pending[-1]['id']}/decision", json={"approved": True})
        time.sleep(0.05)
    return status


def test_e_r1_review_p0s_end_to_end(tmp_path, monkeypatch):
    from facta.tools import worktree as wt_mod

    monkeypatch.setattr(wt_mod, "WORKSPACE_ROOT", tmp_path / "repo")
    monkeypatch.setattr(wt_mod, "WORKTREES_DIR", tmp_path / "worktrees")
    repo = _repo(tmp_path)

    py = sys.executable
    # 不落 .pytest_cache / __pycache__：它们会成为未跟踪产物，让候选指纹每次漂移
    cmd = f"env PYTHONDONTWRITEBYTECODE=1 {py} -m pytest -q -p no:cacheprovider test_calc.py"
    # 剧本：失败 → 修复 → 通过 → 改坏 → 同参重跑真实失败 → 再修 → 通过
    llm = ScriptedLLM([
        Message(role="assistant", content="", tool_calls=[_call("run_command", {"command": cmd})]),
        Message(role="assistant", content="",
                tool_calls=[_call("write_file", {"path": "calc.py", "content": FIXED_CALC})]),
        Message(role="assistant", content="", tool_calls=[_call("run_command", {"command": cmd})]),
        Message(role="assistant", content="",
                tool_calls=[_call("write_file", {"path": "calc.py", "content": BASE_CALC})]),
        Message(role="assistant", content="", tool_calls=[_call("run_command", {"command": cmd})]),
        Message(role="assistant", content="",
                tool_calls=[_call("write_file", {"path": "calc.py", "content": FIXED_CALC})]),
        Message(role="assistant", content="", tool_calls=[_call("run_command", {"command": cmd})]),
        Message(role="assistant", content="修好了"),
    ])
    client = TestClient(create_app(_ctx(llm, tmp_path)))
    tid = client.post("/api/tasks", json={"goal": "修失败测试", "repo_root": str(repo)}).json()["task_id"]
    assert _wait_task(client, tid) == TASK_DONE

    task = client.get(f"/api/tasks/{tid}").json()
    # P0-3：同参检查四次都真实执行（passed/failed 交替），证据绑定各自候选
    verifications = task["verifications"]
    assert [v["result"] for v in verifications] == ["failed", "passed", "failed", "passed"]
    assert all(v["source"] == "executed" for v in verifications)
    assert len({v["candidate"] for v in verifications[:4]}) == 2   # 修好 / 改坏 两个状态

    wt = Path(task["worktree"])
    branch = task["worktree_branch"]
    assert wt.is_dir() and branch

    # P0-2：预览展示实际改动（单段真 diff），候选绑定当前内容
    preview = client.get(f"/api/tasks/{tid}/worktree").json()
    c1 = preview["candidate"]
    assert c1 and "diff --git" in json.dumps(preview["segments"], ensure_ascii=False)
    assert (wt / "calc.py").read_text(encoding="utf-8") == FIXED_CALC

    # P0-1：沙箱内切独立分支并提交 → 丢弃被拒、现场全保留
    _out(wt, "checkout", "-q", "-b", "agent/rogue")
    _out(wt, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "rogue")
    conflict = client.post(f"/api/tasks/{tid}/worktree", json={"action": "discard"}).json()
    assert conflict["status"] == "conflict" and "agent/rogue" in conflict["detail"]
    assert wt.is_dir()                                        # 目录保留
    assert _out(repo, "branch", "--list", "agent/rogue")      # 独立分支与提交保留
    assert _out(repo, "branch", "--list", branch)

    # 重新归属：切回任务分支并恢复修复内容（记录分支未变）
    _out(wt, "checkout", "-q", branch)
    (wt / "calc.py").write_text(FIXED_CALC, encoding="utf-8")
    assert client.get(f"/api/tasks/{tid}/worktree").json()["candidate"] == c1

    # P0-2：内容变化（未跟踪文件）→ 旧候选失效；恢复后旧候选仍可确认
    (wt / "extra.txt").write_text("drift\n", encoding="utf-8")
    c2 = client.get(f"/api/tasks/{tid}/worktree").json()["candidate"]
    assert c2 != c1
    stale = client.post(f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": c1})
    assert stale.status_code == 409 and "候选内容或目标已变化" in stale.json()["detail"]
    (wt / "extra.txt").unlink()
    assert client.get(f"/api/tasks/{tid}/worktree").json()["candidate"] == c1

    # 新预览批准合入：合入内容与预览一致
    merged = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": c1}
    ).json()
    assert merged["status"] == "merged"
    assert (repo / "calc.py").read_text(encoding="utf-8") == FIXED_CALC
    assert client.get(f"/api/tasks/{tid}").json()["merge_status"] == "merged"
