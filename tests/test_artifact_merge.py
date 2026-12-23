"""P0 Spec 2 产物保留与安全合入：worktree 原语层验收（M1-M7 + 原语层补充）。

不变量：
- 产物识别覆盖四段（已提交未合入/已暂存/未暂存/未跟踪）——「已提交但工作区
  干净」不得判为无产物（P0-2 根因回归：曾被当空沙箱 branch -D 丢提交）
- 合入四态 merged/empty/conflict/failed；冲突 abort 保主树干净，冲突/失败都
  保留 worktree 与候选分支可抢救（P0-3 根因回归：曾撞冲突即 remove worktree、
  主树留 MERGE_HEAD 半合并态）
- 合入前置：目标分支不匹配 / 工作区脏 / 合并中 → 拒绝且目标零改动
- 按需 commit：已提交产物不补空提交（nothing-to-commit 防御）

M8-M12（settle 幂等/验证关联/清理重试/重启恢复）落 app 层归后续拆单；
M13 在此只写原语层的 merge-base 回落部分。测试在真 git 仓库上跑（tmp
init + commit）——worktree 原语是 git 封装，mock git 无意义（协议面就是
命令行）。
"""

import json
import os
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from facta.core.llm import ScriptedLLM
from facta.core.telemetry import UsageLedger
from facta.core.types import Message
from facta.memory.store import Session, SessionStore
from facta.memory.todos import TodoStore
from facta.orchestrator.acceptance import DERIVED_CRITERION_ID
from facta.orchestrator.agent import Agent
from facta.orchestrator.assemble import AppContext, ensure_persona
from facta.orchestrator.task import (
    TASK_BLOCKED,
    TASK_DONE,
    TASK_FAILED,
    TASK_WAITING_STEER,
    TaskStore,
)
from facta.paths import WORKSPACE_ROOT
from facta.server import app as app_mod
from facta.server.app import create_app
from facta.tools.registry import ToolRegistry
from facta.tools.worktree import (
    commit_and_merge_back,
    create_worktree,
    worktree_changes,
)


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    """真 git 仓库（tmp_path/repo）+ 一份基线提交；把 worktree 模块的根指过来。

    仓库与 WORKTREES_DIR 分家（tmp_path/worktrees，沙箱住仓库外）：合入
    前置要求目标工作区干净，沙箱目录住进仓库会顶着 untracked 噪声把一切
    合入挡在前置门外——生产拓扑同款（沙箱住 Facta data/，用户仓库另在别处）。
    patch 目标是 facta.tools.worktree（from-import 后名字绑定在消费模块，
    只 patch paths 不生效——S6a 实踩纪律）。
    """
    from facta.tools import worktree as wt_mod

    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    monkeypatch.setattr(wt_mod, "WORKSPACE_ROOT", repo_dir)
    monkeypatch.setattr(wt_mod, "WORKTREES_DIR", tmp_path / "worktrees")
    (repo_dir / "base.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
        cwd=repo_dir,
        check=True,
    )
    return repo_dir


def _run(cwd: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False,
    )
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def _out(cwd: Path, *args: str) -> str:
    code, out = _run(cwd, *args)
    assert code == 0, f"git {' '.join(args)} 失败：{out}"
    return out


def _commit_in(wt: Path, message: str) -> None:
    _out(wt, "add", "-A")
    _out(wt, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", message)


# ---------- M1-M4：四段产物识别与收口合入 ----------


def test_m1_committed_only_detected_and_merged(repo):
    # M1 已提交且工作区干净：①段识别出产物，收口不丢提交，合入后产物在目标分支
    baseline = _out(repo, "rev-parse", "HEAD")
    target = _out(repo, "branch", "--show-current")
    wt, err = create_worktree(repo_root=repo, branch="agent/m1", baseline=baseline)
    assert err == ""
    (wt / "feat.py").write_text("y = 1\n", encoding="utf-8")
    _commit_in(wt, "feat: 已提交产物")
    assert _out(wt, "status", "--porcelain") == ""   # 前提：工作区干净，产物全在①段

    cs = worktree_changes(wt, baseline, target)
    assert cs.any() and bool(cs)                     # ①段识别出产物（__bool__ = any）
    assert not cs.error
    assert not cs.staged and not cs.unstaged and not cs.untracked
    assert "feat.py" in cs.committed
    assert "已提交未合入" in cs.summary()
    assert not cs.baseline_inferred                  # 绑定 baseline 给定，非推断

    status, detail = commit_and_merge_back(
        wt, "merge-back", merge_into=repo, branch="agent/m1",
        target_branch=target, baseline=baseline,
    )
    assert status == "merged"
    assert (repo / "feat.py").read_text(encoding="utf-8") == "y = 1\n"
    # 收口不丢提交：候选提交真实落在目标分支历史里
    assert "feat: 已提交产物" in _out(repo, "log", "--oneline")
    assert not wt.exists()                           # 成功才清理
    assert _out(repo, "branch", "--list", "agent/m1") == ""


def test_m2_staged_detected_and_merged(repo):
    # M2 已暂存：②段识别非空，收口合入含该改动
    baseline = _out(repo, "rev-parse", "HEAD")
    target = _out(repo, "branch", "--show-current")
    wt, err = create_worktree(repo_root=repo, branch="agent/m2", baseline=baseline)
    assert err == ""
    (wt / "base.py").write_text("x = 2\n", encoding="utf-8")
    _out(wt, "add", "base.py")                       # 只暂存不提交

    cs = worktree_changes(wt, baseline, target)
    assert "base.py" in cs.staged
    assert not cs.committed and not cs.unstaged and not cs.untracked
    assert "已暂存" in cs.summary()

    status, _ = commit_and_merge_back(
        wt, "merge-back", merge_into=repo, branch="agent/m2",
        target_branch=target, baseline=baseline,
    )
    assert status == "merged"
    assert (repo / "base.py").read_text(encoding="utf-8") == "x = 2\n"


def test_m3_unstaged_detected_and_merged(repo):
    # M3 未暂存：③段识别非空，收口合入含该改动
    baseline = _out(repo, "rev-parse", "HEAD")
    target = _out(repo, "branch", "--show-current")
    wt, err = create_worktree(repo_root=repo, branch="agent/m3", baseline=baseline)
    assert err == ""
    (wt / "base.py").write_text("x = 3\n", encoding="utf-8")   # 不 add

    cs = worktree_changes(wt, baseline, target)
    assert "base.py" in cs.unstaged
    assert not cs.committed and not cs.staged and not cs.untracked
    assert "未暂存" in cs.summary()

    status, _ = commit_and_merge_back(
        wt, "merge-back", merge_into=repo, branch="agent/m3",
        target_branch=target, baseline=baseline,
    )
    assert status == "merged"
    assert (repo / "base.py").read_text(encoding="utf-8") == "x = 3\n"


def test_m4_untracked_detected_and_merged(repo):
    # M4 未跟踪：④段识别非空，收口合入含该文件
    baseline = _out(repo, "rev-parse", "HEAD")
    target = _out(repo, "branch", "--show-current")
    wt, err = create_worktree(repo_root=repo, branch="agent/m4", baseline=baseline)
    assert err == ""
    (wt / "new.py").write_text("y = 1\n", encoding="utf-8")   # 未跟踪

    cs = worktree_changes(wt, baseline, target)
    assert "new.py" in cs.untracked
    assert not cs.committed and not cs.staged and not cs.unstaged
    assert "未跟踪" in cs.summary()

    status, _ = commit_and_merge_back(
        wt, "merge-back", merge_into=repo, branch="agent/m4",
        target_branch=target, baseline=baseline,
    )
    assert status == "merged"
    assert (repo / "new.py").read_text(encoding="utf-8") == "y = 1\n"


# ---------- M5-M7：合入四态与前置拒绝 ----------


def test_m5_merge_conflict_keeps_candidate(repo):
    # M5 merge 冲突：conflict 态 + 冲突文件清单，主树无 MERGE_HEAD 且干净，
    # worktree 与候选分支保留可重试
    baseline = _out(repo, "rev-parse", "HEAD")
    target = _out(repo, "branch", "--show-current")
    wt, err = create_worktree(repo_root=repo, branch="agent/m5", baseline=baseline)
    assert err == ""
    (wt / "base.py").write_text("x = 2\n", encoding="utf-8")
    _commit_in(wt, "feat: wt 改 base")
    # 目标分支前进且改同一文件 → merge 必冲突
    (repo / "base.py").write_text("x = 3\n", encoding="utf-8")
    _commit_in(repo, "main: 目标改 base")

    status, detail = commit_and_merge_back(
        wt, "merge-back", merge_into=repo, branch="agent/m5",
        target_branch=target, baseline=baseline,
    )
    assert status == "conflict", f"期望冲突态，实得 {status}：{detail}"
    assert "base.py" in detail                        # 冲突文件清单
    # 主树无 MERGE_HEAD 且干净（abort 恢复），目标内容零变化
    code, _ = _run(repo, "rev-parse", "--verify", "-q", "MERGE_HEAD")
    assert code != 0
    assert _out(repo, "status", "--porcelain") == ""
    assert (repo / "base.py").read_text(encoding="utf-8") == "x = 3\n"
    # worktree 与候选分支保留，候选未丢
    assert wt.exists()
    assert _out(repo, "branch", "--list", "agent/m5") != ""
    assert "feat: wt 改 base" in _out(wt, "log", "--oneline")
    # 可重试：目标回到基线后同一候选直接合入成功
    _out(repo, "reset", "--hard", baseline)
    status2, _ = commit_and_merge_back(
        wt, "merge-back 重试", merge_into=repo, branch="agent/m5",
        target_branch=target, baseline=baseline,
    )
    assert status2 == "merged"
    assert (repo / "base.py").read_text(encoding="utf-8") == "x = 2\n"


def test_m6_dirty_target_rejected(repo):
    # M6 目标工作区脏：前置拒绝（明确报错列出脏文件），目标状态零变化，候选保留
    baseline = _out(repo, "rev-parse", "HEAD")
    target = _out(repo, "branch", "--show-current")
    wt, err = create_worktree(repo_root=repo, branch="agent/m6", baseline=baseline)
    assert err == ""
    (wt / "feat.py").write_text("y = 1\n", encoding="utf-8")
    _commit_in(wt, "feat: 候选")
    (repo / "base.py").write_text("x = 999\n", encoding="utf-8")   # 目标脏（未提交）

    status, detail = commit_and_merge_back(
        wt, "merge-back", merge_into=repo, branch="agent/m6",
        target_branch=target, baseline=baseline,
    )
    assert status == "failed"
    assert "base.py" in detail                        # 脏文件清单
    # 目标状态零变化：脏改动原样、候选没进目标
    assert (repo / "base.py").read_text(encoding="utf-8") == "x = 999\n"
    assert _out(repo, "status", "--porcelain") != ""
    assert not (repo / "feat.py").exists()
    # 候选保留
    assert wt.exists()
    assert _out(repo, "branch", "--list", "agent/m6") != ""


def test_m7_merging_target_rejected(repo):
    # M7 目标合并中（有 MERGE_HEAD）：前置拒绝，目标半合并态零变化，候选保留
    baseline = _out(repo, "rev-parse", "HEAD")
    target = _out(repo, "branch", "--show-current")
    wt, err = create_worktree(repo_root=repo, branch="agent/m7", baseline=baseline)
    assert err == ""
    (wt / "feat.py").write_text("y = 1\n", encoding="utf-8")
    _commit_in(wt, "feat: 候选")
    # 目标进入「合并中」：--no-commit 合入候选（无冲突、停在提交前），
    # MERGE_HEAD 挂起——真实半合并态，不是伪造元数据。
    # 身份显式带：无 git 身份环境（CI runner）里 merge 前置校验身份会直接失败
    _run(repo, "-c", "user.name=t", "-c", "user.email=t@t",
         "merge", "--no-commit", "--no-ff", "agent/m7")
    code, out = _run(repo, "rev-parse", "--verify", "-q", "MERGE_HEAD")
    assert code == 0, f"前提：目标确实合并中（merge 前置失败：{out}）"
    before = _out(repo, "status", "--porcelain")

    status, detail = commit_and_merge_back(
        wt, "merge-back", merge_into=repo, branch="agent/m7",
        target_branch=target, baseline=baseline,
    )
    assert status == "failed"
    assert "合并中" in detail
    # 目标状态零变化：半合并态原样留给用户裁决
    code, _ = _run(repo, "rev-parse", "--verify", "-q", "MERGE_HEAD")
    assert code == 0
    assert _out(repo, "status", "--porcelain") == before
    # 候选保留
    assert wt.exists()
    assert _out(repo, "branch", "--list", "agent/m7") != ""
    _run(repo, "merge", "--abort")


# ---------- 原语层补充：M13 回落 / empty 态 / 按需 commit ----------


def test_m14_precheck_failure_leaves_no_commit_and_same_candidate(repo):
    """合入前置失败不得产生提交：沙箱 HEAD/提交数不变，候选指纹原样（B2 R1 回归）。

    旧顺序先 add+commit 再核对目标分支：一次「目标分支不匹配」就把候选从
    xxx.bcb6765c 改成 xxx.clean（沙箱多出提交 3d48779），用户按提示切好分支
    后旧预览已失效，只能续跑一轮绕过。现在前置核对在 commit 之前——失败零
    提交、候选 id 不变，修好环境后同一候选可直接合入。
    """
    baseline = _out(repo, "rev-parse", "HEAD")
    target = _out(repo, "branch", "--show-current")
    wt, err = create_worktree(repo_root=repo, branch="agent/m14", baseline=baseline)
    assert err == ""
    (wt / "feat.py").write_text("y = 1\n", encoding="utf-8")   # 只有未提交改动
    head_before = _out(wt, "rev-parse", "HEAD")
    count_before = _out(wt, "rev-list", "--count", "HEAD")
    candidate_before = app_mod._candidate_of(wt)

    _out(repo, "checkout", "-q", "-b", "other")                # 目标不在绑定分支
    status, detail = commit_and_merge_back(
        wt, "merge-back", merge_into=repo, branch="agent/m14",
        target_branch=target, baseline=baseline,
    )
    assert status == "failed"
    assert "目标分支不匹配" in detail
    # 沙箱无新提交：HEAD、提交数、未提交现场全不变
    assert _out(wt, "rev-parse", "HEAD") == head_before
    assert _out(wt, "rev-list", "--count", "HEAD") == count_before
    assert "feat.py" in _out(wt, "status", "--porcelain")
    assert _out(repo, "branch", "--list", "agent/m14") != ""   # 候选分支保留
    # 外评 1223 A3：目标分支换了候选即变（旧预览不得再批准向新分支合入）；
    # 切回原分支后候选恢复，同一预览仍可继续
    assert app_mod._candidate_of(wt) != candidate_before

    _out(repo, "checkout", "-q", target)
    assert app_mod._candidate_of(wt) == candidate_before
    status2, _ = commit_and_merge_back(
        wt, "merge-back", merge_into=repo, branch="agent/m14",
        target_branch=target, baseline=baseline,
    )
    assert status2 == "merged"
    assert (repo / "feat.py").read_text(encoding="utf-8") == "y = 1\n"


def test_m13_baseline_inferred_fallback(repo):
    # M13 原语层部分：无 baseline 旧任务回落 merge-base，标注「基线为推断值」
    target = _out(repo, "branch", "--show-current")
    wt, err = create_worktree(repo_root=repo, branch="agent/m13")   # 无基线：从当前 HEAD 切
    assert err == ""
    (wt / "feat.py").write_text("y = 2\n", encoding="utf-8")
    _commit_in(wt, "feat: 旧任务产物")

    cs = worktree_changes(wt, "", target)   # baseline 空 + target_branch 给定 → 回落
    assert cs.baseline_inferred
    assert "feat.py" in cs.committed
    assert "基线为推断值" in cs.summary()
    # 旧调用语义保持：baseline/target 都空 → ①段恒空
    legacy = worktree_changes(wt)
    assert not legacy.committed and not legacy.baseline_inferred


def test_empty_sandbox_discarded(repo):
    # 真·空沙箱：四段全空 → empty 态 discard，不留目录不留分支
    baseline = _out(repo, "rev-parse", "HEAD")
    wt, err = create_worktree(repo_root=repo, branch="agent/empty", baseline=baseline)
    assert err == ""
    assert not worktree_changes(wt, baseline)   # 空沙箱 falsy（旧 if not changes 语义）
    status, _ = commit_and_merge_back(
        wt, "空", merge_into=repo, branch="agent/empty", baseline=baseline,
    )
    assert status == "empty"
    assert not wt.exists()
    assert _out(repo, "branch", "--list", "agent/empty") == ""
    assert _out(repo, "status", "--porcelain") == ""


def test_empty_sandbox_without_baseline_preserved_not_discarded(repo):
    # 外评 1223 A1：基线缺失时「已全部提交」与「确实无产物」不可区分——空沙箱
    # 不再走 empty 丢弃，落合入路径（无产物时 merge 即 Already up to date），
    # 绝不先行删除现场。
    wt, err = create_worktree(repo_root=repo, branch="agent/empty-legacy")
    assert err == ""
    status, _ = commit_and_merge_back(wt, "空", merge_into=repo, branch="agent/empty-legacy")
    assert status == "merged"      # 保守合入，不是 empty 删除
    assert not wt.exists()         # 合入成功后清理，现场干净收口


def test_no_empty_commit_for_committed_artifacts(repo):
    # 按需 commit：仅已提交产物时收口不补空提交（nothing-to-commit 防御）
    baseline = _out(repo, "rev-parse", "HEAD")
    target = _out(repo, "branch", "--show-current")
    wt, err = create_worktree(repo_root=repo, branch="agent/noec", baseline=baseline)
    assert err == ""
    (wt / "feat.py").write_text("y = 1\n", encoding="utf-8")
    _commit_in(wt, "feat: 只带已提交产物")

    status, _ = commit_and_merge_back(
        wt, "merge-back", merge_into=repo, branch="agent/noec",
        target_branch=target, baseline=baseline,
    )
    assert status == "merged"
    log = _out(repo, "log", "--oneline")
    assert "feat: 只带已提交产物" in log
    assert "merge-back" not in log                      # 收口消息没落成空提交
    assert _out(repo, "rev-list", "--count", f"{baseline}..HEAD") == "1"   # ff 即达


# ---------- app 层辅助（M8-M13、E1-E3）----------


def _task_ctx(llm) -> AppContext:
    """最小 AppContext（test_worktree._task_ctx 同款）：registry 恒裸，沙箱重锚自带五件。"""
    tools = ToolRegistry()

    def build_agent(session: Session, repo_root=None) -> Agent:
        agent = Agent(name="test", system_prompt="测试人设", registry=tools)
        ensure_persona(session, agent)
        return agent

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
    )


def _live_client(llm=None) -> TestClient:
    return TestClient(create_app(_task_ctx(llm or ScriptedLLM([]))))


def _call(name: str, args: dict) -> dict:
    return {"id": uuid.uuid4().hex[:8], "name": name, "arguments": json.dumps(args)}


def _write_llm(path: str = "feat.py", content: str = "print('feat')\n") -> ScriptedLLM:
    return ScriptedLLM([
        Message(
            role="assistant",
            content="",
            tool_calls=[_call("write_file", {"path": path, "content": content})],
        ),
        Message(role="assistant", content="完成"),
    ])


def _wait_task(client: TestClient, tid: str, timeout: float = 60.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        view = client.get(f"/api/tasks/{tid}").json()
        status = view["status"]
        if status in (TASK_DONE, TASK_FAILED):
            return status
        # R3 补：V2 新任务先落 waiting-steer 要求人工证据；本文件核对的是
        # 产物/合入链路，用既有确认接口替用户完成这一步（证据要求另有专项用例）。
        if status == TASK_WAITING_STEER and (view.get("acceptance") or {}).get("derived"):
            client.post(
                f"/api/tasks/{tid}/acceptance/{DERIVED_CRITERION_ID}/confirm",
                json={"status": "passed", "detail": "测试夹具确认"},
            )
        time.sleep(0.05)
    return ""


def _start_task(llm, repo: Path, *, goal: str = "干活"):
    client = _live_client(llm)
    tid = client.post(
        "/api/tasks", json={"goal": goal, "repo_root": str(repo)}
    ).json()["task_id"]
    return client, tid, _wait_task(client, tid)


def _make_repo(path: Path, base: str = "base.py") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / base).write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=path, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
        cwd=path,
        check=True,
    )
    return path


# ---------- M8-M12：settle 幂等 / 候选预览 / 验证如实 / 清理重试 / 重启重放 ----------


def test_m8_repeat_merge_applies_once(repo):
    client, tid, status = _start_task(_write_llm(), repo)
    assert status == TASK_DONE
    # P0-2 迁移：merge 必带 candidate（确认版本入口）——先 GET 预览拿候选
    d1 = client.post(
        f"/api/tasks/{tid}/worktree",
        json={"action": "merge", "candidate": client.get(f"/api/tasks/{tid}/worktree").json()["candidate"]},
    ).json()
    assert d1["status"] == "merged" and d1["cleared"] is True
    count = _out(repo, "rev-list", "--count", "HEAD")
    assert (repo / "feat.py").exists()

    # 重复点击/重发：返回原处置结果，不重复执行（幂等重放不要求 candidate）
    d2 = client.post(f"/api/tasks/{tid}/worktree", json={"action": "merge"}).json()
    assert d2["status"] == "merged" and d2["result"] == d1["result"]
    assert d2["detail"] == d1["detail"] and d2["cleared"] is True
    assert _out(repo, "rev-list", "--count", "HEAD") == count   # 目标分支只变一次
    assert client.get(f"/api/tasks/{tid}").json()["merge_status"] == "merged"


def test_m9_candidate_changed_preview_stale(repo):
    llm = ScriptedLLM([
        Message(
            role="assistant", content="",
            tool_calls=[_call("run_command", {"command": "echo ok"})],
        ),
        Message(
            role="assistant", content="",
            tool_calls=[_call("write_file", {"path": "x.py", "content": "1\n"})],
        ),
        Message(role="assistant", content="完成"),
    ])
    client, tid, status = _start_task(llm, repo)
    assert status == TASK_DONE
    d = client.get(f"/api/tasks/{tid}/worktree").json()
    assert d["verifications"] and d["verifications"][-1]["result"] == "passed"

    # 预览① 请求带过期候选 → 409（P0-2 判据升级：指纹级含目标移动）
    r = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": "stale-stale"}
    )
    assert r.status_code == 409
    assert "候选内容或目标已变化" in r.json()["detail"] and "重新生成预览" in r.json()["detail"]
    # 缺省 candidate 同样 409：确认版本入口，不做隐式放行（spec 分歧 2）
    r0 = client.post(f"/api/tasks/{tid}/worktree", json={"action": "merge"})
    assert r0.status_code == 409 and "请先获取预览并确认版本" in r0.json()["detail"]
    # 预览② 验证后改动发生变化（最近验证候选 ≠ 当前候选）→ 同样 409
    r2 = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": d["candidate"]}
    )
    assert r2.status_code == 409 and "重新核验" in r2.json()["detail"]
    assert client.get(f"/api/tasks/{tid}").json()["merge_status"] == "none"
    assert "feat" not in _out(repo, "log", "--oneline")   # 未合入不动目标分支


def test_m10_verification_honest_failed_not_run(repo, monkeypatch):
    monkeypatch.setattr("facta.tools.terminal.TIMEOUT_SECONDS", 1)   # 跑不完的检查→not_run
    # 命令要真跑不完：/dev/urandom 在 Linux 上会被 grep 立刻命中"zzz"并以 0 退出（记 passed），
    # 改用必须全盘遍历的根目录，1s 超时在 Linux/macOS 上同时成立。
    llm = ScriptedLLM([
        Message(
            role="assistant", content="",
            tool_calls=[_call("run_command", {"command": "grep zzz base.py"})],
        ),
        Message(
            role="assistant", content="",
            tool_calls=[_call("run_command", {"command": "grep -rs zzz /"})],
        ),
        Message(
            role="assistant", content="",
            tool_calls=[_call("write_file", {"path": "keep.py", "content": "1\n"})],
        ),
        Message(role="assistant", content="完成"),
    ])
    client, tid, status = _start_task(llm, repo)
    assert status == TASK_DONE
    d = client.get(f"/api/tasks/{tid}/worktree").json()
    assert [v["result"] for v in d["verifications"]] == ["failed", "not_run"]   # 不装绿
    assert [v["name"] for v in d["verifications"]] == [
        "grep zzz base.py", "grep -rs zzz /",
    ]
    assert all(v["candidate"] for v in d["verifications"])   # 与候选版本绑定
    assert client.get(f"/api/tasks/{tid}").json()["verifications"] == d["verifications"]


def test_m11_cleanup_failure_separate_retry(repo, monkeypatch):
    from facta.tools import worktree as wt_mod

    client, tid, status = _start_task(_write_llm(), repo)
    assert status == TASK_DONE
    preview = client.get(f"/api/tasks/{tid}/worktree").json()   # P0-2：merge 先 GET 预览拿 candidate
    orig = wt_mod._git

    def flaky(*args, **kwargs):
        if args[:2] == ("worktree", "remove"):
            return 1, "simulated cleanup failure"
        return orig(*args, **kwargs)

    monkeypatch.setattr(wt_mod, "_git", flaky)
    d1 = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": preview["candidate"]}
    ).json()
    assert d1["status"] == "merged" and d1["cleared"] is False
    assert "清理失败" in d1["detail"]
    assert client.get(f"/api/tasks/{tid}").json()["merge_status"] == "merged"
    assert (repo / "feat.py").exists()                      # 产物已合入不受影响
    count = _out(repo, "rev-list", "--count", "HEAD")

    monkeypatch.setattr(wt_mod, "_git", orig)               # 清理可再次成功
    d2 = client.post(f"/api/tasks/{tid}/worktree", json={"action": "merge"}).json()
    assert d2["status"] == "merged" and d2["cleared"] is True
    assert "清理重试成功" in d2["detail"]
    assert _out(repo, "rev-list", "--count", "HEAD") == count   # 仅重试清理，不重复 merge
    assert client.get(f"/api/tasks/{tid}").json()["worktree"] == ""


def test_m11b_cleanup_retry_preserves_changes_after_merge(repo, monkeypatch):
    """外评 1223 A2：清理失败残留目录里，合入后新写的文件不得被重试清理连坐删除。"""
    from facta.tools import worktree as wt_mod

    client, tid, status = _start_task(_write_llm(), repo)
    assert status == TASK_DONE
    preview = client.get(f"/api/tasks/{tid}/worktree").json()
    orig = wt_mod._git

    def flaky(*args, **kwargs):
        if args[:2] == ("worktree", "remove"):
            return 1, "simulated cleanup failure"
        return orig(*args, **kwargs)

    monkeypatch.setattr(wt_mod, "_git", flaky)
    d1 = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": preview["candidate"]}
    ).json()
    assert d1["status"] == "merged" and d1["cleared"] is False
    monkeypatch.setattr(wt_mod, "_git", orig)

    wt = Path(client.get(f"/api/tasks/{tid}").json()["worktree"])
    assert wt.is_dir()
    (wt / "later.txt").write_text("合入后才写\n", encoding="utf-8")

    d2 = client.post(f"/api/tasks/{tid}/worktree", json={"action": "merge"}).json()
    assert d2["status"] == "merged" and d2["cleared"] is False
    assert "现场已变化" in d2["detail"]
    assert (wt / "later.txt").exists()                       # 现场保留
    assert client.get(f"/api/tasks/{tid}").json()["worktree"] != ""


def test_m12_disposition_replay_only_applies_once(repo):
    client, tid, status = _start_task(_write_llm(), repo)
    assert status == TASK_DONE
    d1 = client.post(
        f"/api/tasks/{tid}/worktree",
        json={"action": "merge", "candidate": client.get(f"/api/tasks/{tid}/worktree").json()["candidate"]},
    ).json()
    assert d1["status"] == "merged"
    count = _out(repo, "rev-list", "--count", "HEAD")
    disp_id = client.get(f"/api/tasks/{tid}").json()["disposition"]["id"]

    for _ in range(2):   # 重复点击/重复请求：同结果同处置，目标分支不动
        d2 = client.post(f"/api/tasks/{tid}/worktree", json={"action": "merge"}).json()
        assert d2["status"] == "merged" and d2["result"] == d1["result"]
    assert _out(repo, "rev-list", "--count", "HEAD") == count
    assert client.get(f"/api/tasks/{tid}").json()["disposition"]["id"] == disp_id

    # merge/discard 互斥先到先得
    r = client.post(f"/api/tasks/{tid}/worktree", json={"action": "discard"})
    assert r.status_code == 409


def test_m13_app_legacy_baseline_inferred(repo, tmp_path):
    # app 层：无 baseline 旧任务读取兼容，产物判定回落 merge-base 并标注推断值
    target = _out(repo, "branch", "--show-current")
    wt, err = create_worktree(repo_root=repo, branch="agent/m13app")
    assert err == ""
    (wt / "feat.py").write_text("print('feat')\n", encoding="utf-8")
    _commit_in(wt, "feat: 旧任务产物")
    tid = uuid.uuid4().hex
    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir(exist_ok=True)
    (tasks_dir / f"{tid}.json").write_text(
        json.dumps({
            "task_id": tid,
            "goal": "旧任务",
            "status": "done",
            "worktree": str(wt),
            "worktree_branch": "agent/m13app",
            "repo_root": str(repo),
            "target_branch": target,
            "baseline": "",
        }),
        encoding="utf-8",
    )
    client = TestClient(create_app(_task_ctx(ScriptedLLM([]))))
    d = client.get(f"/api/tasks/{tid}/worktree").json()
    assert d["baseline_inferred"] is True
    assert "基线为推断值" in d["changes"]
    assert "feat.py" in d["segments"]["committed"]


def test_d2_default_workspace_keeps_committed_delivery(repo, tmp_path, monkeypatch):
    # 外评 02：默认工作区（无绑定）开箱也钉基线；「全部提交 + 工作区干净」的
    # 沙箱收口不得判成空沙箱删掉（唯一产物会随分支消失）。真空沙箱照旧清理。
    monkeypatch.delenv("FACTA_AGENT_WORKSPACE", raising=False)
    store = TaskStore(tmp_path / "tasks")
    task = store.create("默认工作区任务")
    wt, ok = app_mod._ensure_task_worktree(store, task)
    assert ok and wt is not None
    assert task.baseline == _out(repo, "rev-parse", "HEAD")   # 开箱即钉基线
    (wt / "feature.txt").write_text("output\n", encoding="utf-8")
    _commit_in(wt, "deliver feature")
    commit = _out(wt, "rev-parse", "HEAD")
    assert _out(wt, "status", "--porcelain") == ""            # 产物全在已提交段

    app_mod._task_sandbox_closeout(store, task, wt)
    assert wt.exists() and task.worktree                    # 沙箱与记录都保留
    assert _out(repo, "branch", "--contains", commit).strip()   # 提交仍有分支引用

    empty = store.create("真空沙箱")
    wt2, ok2 = app_mod._ensure_task_worktree(store, empty)
    assert ok2 and wt2 is not None
    app_mod._task_sandbox_closeout(store, empty, wt2)
    assert not wt2.exists() and empty.worktree == ""        # 确认全空才清理


def test_d2_legacy_unbound_closeout_infers_baseline(repo, tmp_path, monkeypatch):
    # 旧任务缺基线：默认工作区 HEAD 的 merge-base 回落仍能证明有已提交产物 → 保留
    monkeypatch.delenv("FACTA_AGENT_WORKSPACE", raising=False)
    store = TaskStore(tmp_path / "tasks")
    task = store.create("旧任务")
    wt, err = create_worktree(repo_root=repo)                # 旧开箱路径：不传基线
    assert err == ""
    task.worktree = str(wt)
    task.baseline = ""
    store.save(task)
    (wt / "legacy.txt").write_text("kept\n", encoding="utf-8")
    _commit_in(wt, "legacy delivery")

    app_mod._task_sandbox_closeout(store, task, wt)
    assert wt.exists() and task.worktree


# ---------- E1-E3：主验收场景全链 ----------


def test_e1_full_chain_fix_verify_merge(repo, monkeypatch):
    # 临时仓造失败测试（.gitignore 排除测试缓存：候选指纹不被噪声带偏）
    (repo / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")
    (repo / "app.py").write_text("VALUE = 1\n# TODO: should be 2\n", encoding="utf-8")
    (repo / "test_check.py").write_text(
        "from app import VALUE\n\n\ndef test_value():\n    assert VALUE == 2\n",
        encoding="utf-8",
    )
    _commit_in(repo, "init: 带一个失败测试")
    # 白名单口径：pytest 二进制须解析到系统/项目 venv 目录——补 PATH 后无需确认闸门
    monkeypatch.setenv("PATH", f"{WORKSPACE_ROOT / '.venv' / 'bin'}:{os.environ['PATH']}")

    llm = ScriptedLLM([
        Message(
            role="assistant", content="",
            tool_calls=[_call("run_command", {"command": "pytest test_check.py"})],
        ),
        Message(
            role="assistant", content="",
            tool_calls=[_call("write_file", {"path": "app.py", "content": "VALUE = 2\n"})],
        ),
        Message(
            role="assistant", content="",
            tool_calls=[_call("run_command", {"command": "pytest test_check.py"})],
        ),
        Message(role="assistant", content="修复完成"),
    ])
    client, tid, status = _start_task(llm, repo, goal="修复失败测试")
    assert status == TASK_DONE

    # 任务卡核验：diff + 测试结果（如实：先 failed 后 passed）
    d = client.get(f"/api/tasks/{tid}/worktree").json()
    assert "app.py" in d["changes"]
    assert [v["result"] for v in d["verifications"]] == ["failed", "passed"]
    assert all(v["name"] == "pytest test_check.py" for v in d["verifications"])

    # 批准合入（候选标识原样带回）
    r = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": d["candidate"]}
    )
    assert r.json()["status"] == "merged" and r.json()["cleared"] is True

    # 目标分支含修复
    assert (repo / "app.py").read_text(encoding="utf-8") == "VALUE = 2\n"
    target = _out(repo, "branch", "--show-current")
    assert "VALUE = 2" in _out(repo, "show", f"{target}:app.py")


def test_e2_two_repos_parallel_full_chain(tmp_path, monkeypatch):
    repo_a = _make_repo(tmp_path / "repo-a", "a_base.py")
    repo_b = _make_repo(tmp_path / "repo-b", "b_base.py")
    # 一 app 一任务根（部署形态如此）：双 app 共享任务根会互抢调度
    monkeypatch.setattr("facta.orchestrator.task.TASKS_DIR", tmp_path / "tasks-a")
    client_a = _live_client(_write_llm("only_a.py"))
    monkeypatch.setattr("facta.orchestrator.task.TASKS_DIR", tmp_path / "tasks-b")
    client_b = _live_client(_write_llm("only_b.py"))
    results: dict[str, object] = {}

    def scenario(key: str, client: TestClient, repo: Path, other: Path, mine: str) -> None:
        try:
            tid = client.post(
                "/api/tasks", json={"goal": "干活", "repo_root": str(repo)}
            ).json()["task_id"]
            status = _wait_task(client, tid)
            branch = client.get(f"/api/tasks/{tid}").json()["worktree_branch"]
            # P0-2：merge 必带 candidate——先 GET 预览拿候选
            preview = client.get(f"/api/tasks/{tid}/worktree").json()
            resp = client.post(
                f"/api/tasks/{tid}/worktree",
                json={"action": "merge", "candidate": preview["candidate"]},
            )
            results[key] = (status, branch, resp.json(), mine, repo, other)
        except Exception as exc:  # noqa: BLE001 —— 线程里的失败要带出来
            results[key] = exc

    t1 = threading.Thread(target=scenario, args=("a", client_a, repo_a, repo_b, "only_a.py"))
    t2 = threading.Thread(target=scenario, args=("b", client_b, repo_b, repo_a, "only_b.py"))
    t1.start()
    t2.start()
    t1.join(30)
    t2.join(30)

    for key in ("a", "b"):
        assert not isinstance(results[key], Exception), f"{key} 侧异常：{results[key]}"
    for key, mine, other_name in (("a", "only_a.py", "only_b.py"), ("b", "only_b.py", "only_a.py")):
        status, branch, settle, filename, repo, other = results[key]
        assert status == TASK_DONE and settle["status"] == "merged"
        assert (repo / mine).exists()                  # 写入/合入落点正确
        assert not (repo / other_name).exists()        # 父子写入不越界（文件证据）
        assert not (other / mine).exists()
        assert branch not in _out(repo, "branch", "--list")   # 合入后分支零残留


def test_e3_restart_replays_disposition(repo):
    client, tid, status = _start_task(_write_llm(), repo)
    assert status == TASK_DONE
    d1 = client.post(
        f"/api/tasks/{tid}/worktree",
        json={"action": "merge", "candidate": client.get(f"/api/tasks/{tid}/worktree").json()["candidate"]},
    ).json()
    assert d1["status"] == "merged"
    count = _out(repo, "rev-list", "--count", "HEAD")

    # 重启：同任务根重建 app（处置已落盘），重放 settle 返回原处置、不重复合入
    client2 = _live_client(ScriptedLLM([]))
    d2 = client2.post(f"/api/tasks/{tid}/worktree", json={"action": "merge"}).json()
    assert d2["status"] == "merged" and d2["result"] == d1["result"]
    assert d2["detail"] == d1["detail"] and d2["cleared"] is True
    assert _out(repo, "rev-list", "--count", "HEAD") == count

    view = client2.get(f"/api/tasks/{tid}").json()
    assert view["disposition"]["id"] == client.get(f"/api/tasks/{tid}").json()["disposition"]["id"]
    assert view["merge_status"] == "merged" and view["merge_commit"]


# ---------- R1-R6：P0 复审修复回归（P0-1 分支归属 / P0-2 候选指纹绑定）----------


def test_r1_discard_conflict_preserves_independent_branch(repo):
    # R1（P0-1）：worktree 切独立分支并提交 → 丢弃返回 conflict；独立分支引用、
    # 提交、worktree 内容全保留；记录分支也保留（任何情况下不得删除非记录分支）
    client, tid, status = _start_task(_write_llm(), repo)
    assert status == TASK_DONE
    view = client.get(f"/api/tasks/{tid}").json()
    recorded, wt = view["worktree_branch"], Path(view["worktree"])
    _out(wt, "checkout", "-q", "-b", "indep")
    (wt / "indep.py").write_text("keep\n", encoding="utf-8")
    _commit_in(wt, "indep: 独立分支提交")

    d = client.post(f"/api/tasks/{tid}/worktree", json={"action": "discard"}).json()
    assert d["status"] == "conflict" and d["cleared"] is False
    assert f"记录分支 {recorded} / 实际检出分支 indep" in d["detail"]   # detail 列记录/实际分支
    # 零删除：独立分支引用、提交、worktree 内容、记录分支全保留
    assert "indep" in _out(repo, "branch", "--list")
    assert recorded in _out(repo, "branch", "--list")
    assert "indep: 独立分支提交" in _out(wt, "log", "--oneline")
    assert (wt / "indep.py").read_text(encoding="utf-8") == "keep\n"
    # 幂等一致：重复丢弃返回同一 conflict
    d2 = client.post(f"/api/tasks/{tid}/worktree", json={"action": "discard"}).json()
    assert d2["status"] == d["status"] and d2["detail"] == d["detail"] and d2["cleared"] is False


def test_r2_discard_owned_zero_residue_idempotent(repo):
    # R2（P0-1）：归属明确的丢弃正常零残留；重复丢弃返回一致结果（幂等）
    client, tid, status = _start_task(_write_llm(), repo)
    assert status == TASK_DONE
    view = client.get(f"/api/tasks/{tid}").json()
    branch, wt = view["worktree_branch"], Path(view["worktree"])

    d = client.post(f"/api/tasks/{tid}/worktree", json={"action": "discard"}).json()
    assert d["status"] == "discarded" and d["cleared"] is True
    assert not wt.exists()                                  # 目录零残留
    assert _out(repo, "branch", "--list", branch) == ""     # 记录分支零残留
    d2 = client.post(f"/api/tasks/{tid}/worktree", json={"action": "discard"}).json()
    assert d2["status"] == "discarded" and d2["detail"] == d["detail"] and d2["cleared"] is True


def test_r3_cleanup_conflict_keeps_scene(repo, monkeypatch):
    # R3（P0-1）：自动清理/清理重试在归属冲突时不清、不删、如实报
    from facta.tools import worktree as wt_mod

    # 场景一：自动清理（worker 收口同款入口）——归属冲突 → 不清不删 + 如实报
    client, tid, status = _start_task(_write_llm(), repo)
    assert status == TASK_DONE
    view = client.get(f"/api/tasks/{tid}").json()
    recorded, wt = view["worktree_branch"], Path(view["worktree"])
    _out(wt, "checkout", "-q", "-b", "indep")
    (wt / "indep.py").write_text("keep\n", encoding="utf-8")
    _commit_in(wt, "indep: 独立分支提交")

    tasks = TaskStore()
    app_mod._task_sandbox_closeout(tasks, tasks.get(tid), wt)
    task = tasks.get(tid)
    assert "现场保留待人工裁决" in task.blocked_reason       # 如实报
    assert task.worktree == str(wt) and wt.exists()          # 不清不删
    assert recorded in _out(repo, "branch", "--list") and "indep" in _out(repo, "branch", "--list")

    # 场景二：merged 后清理重试路径同规——冲突不清不删、如实报
    client2, tid2, status2 = _start_task(_write_llm("throw.py"), repo)
    assert status2 == TASK_DONE
    preview = client2.get(f"/api/tasks/{tid2}/worktree").json()
    orig = wt_mod._git
    box = {"fail_remove": True}

    def flaky(*args, **kwargs):
        if box["fail_remove"] and args[:2] == ("worktree", "remove"):
            return 1, "simulated cleanup failure"
        return orig(*args, **kwargs)

    monkeypatch.setattr(wt_mod, "_git", flaky)
    d1 = client2.post(
        f"/api/tasks/{tid2}/worktree", json={"action": "merge", "candidate": preview["candidate"]}
    ).json()
    box["fail_remove"] = False
    assert d1["status"] == "merged" and d1["cleared"] is False   # 前提：清理未完成
    view2 = client2.get(f"/api/tasks/{tid2}").json()
    recorded2, wt2 = view2["worktree_branch"], Path(view2["worktree"])
    _out(wt2, "checkout", "-q", "-b", "indep2")
    (wt2 / "indep2.py").write_text("keep\n", encoding="utf-8")
    _commit_in(wt2, "indep2: 独立分支提交")

    d2 = client2.post(f"/api/tasks/{tid2}/worktree", json={"action": "merge"}).json()
    assert d2["cleared"] is False and "现场保留待人工裁决" in d2["detail"]   # 清理重试如实报
    assert wt2.exists() and "indep2" in _out(repo, "branch", "--list")      # 不清不删
    assert recorded2 in _out(repo, "branch", "--list")
    assert "indep2: 独立分支提交" in _out(wt2, "log", "--oneline")


def test_r4_untracked_content_change_invalidates_candidate(repo):
    # R4（P0-2）：同名未跟踪文件改内容 → 旧 candidate 的 merge 409；目标与候选
    # 保持可用；重新获取预览并批准后，合入内容与新预览一致（内容级断言）
    client, tid, status = _start_task(_write_llm("feat.py", "v1\n"), repo)
    assert status == TASK_DONE
    d1 = client.get(f"/api/tasks/{tid}/worktree").json()
    assert "v1" in d1["segments"]["untracked"]
    wt = Path(client.get(f"/api/tasks/{tid}").json()["worktree"])
    (wt / "feat.py").write_text("v2\n", encoding="utf-8")   # 同名未跟踪文件改内容（旧指纹不感知）

    r = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": d1["candidate"]}
    )
    assert r.status_code == 409 and "候选内容或目标已变化" in r.json()["detail"]
    assert not (repo / "feat.py").exists()                          # 目标保持可用（未合入不动）
    d2 = client.get(f"/api/tasks/{tid}/worktree").json()
    assert d2["candidate"] and d2["candidate"] != d1["candidate"]   # 候选保持可用且指纹已换
    assert "v2" in d2["segments"]["untracked"]                      # 新预览展示实际内容
    r2 = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": d2["candidate"]}
    )
    assert r2.json()["status"] == "merged"
    assert (repo / "feat.py").read_text(encoding="utf-8") == "v2\n"   # 合入内容与新预览一致


def test_r5_staged_content_replace_invalidates_candidate(repo):
    # R5（P0-2）：替换已暂存内容 → 旧 candidate 的 merge 409；重新预览批准后
    # 合入内容与新预览一致（内容级断言）
    client, tid, status = _start_task(_write_llm("base.py", "x = 2\n"), repo)
    assert status == TASK_DONE
    wt = Path(client.get(f"/api/tasks/{tid}").json()["worktree"])
    _out(wt, "add", "base.py")                                  # 全部进已暂存段
    d1 = client.get(f"/api/tasks/{tid}/worktree").json()
    assert "x = 2" in d1["segments"]["staged"] and not d1["segments"]["unstaged"]
    (wt / "base.py").write_text("x = 3\n", encoding="utf-8")
    _out(wt, "add", "base.py")                                  # 替换已暂存内容（旧指纹不感知）

    r = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": d1["candidate"]}
    )
    assert r.status_code == 409 and "候选内容或目标已变化" in r.json()["detail"]
    assert (repo / "base.py").read_text(encoding="utf-8") == "x = 1\n"   # 目标保持可用
    d2 = client.get(f"/api/tasks/{tid}/worktree").json()
    assert d2["candidate"] != d1["candidate"] and "x = 3" in d2["segments"]["staged"]
    r2 = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": d2["candidate"]}
    )
    assert r2.json()["status"] == "merged"
    assert (repo / "base.py").read_text(encoding="utf-8") == "x = 3\n"   # 合入内容与新预览一致


def test_r6_target_moved_invalidates_candidate(repo):
    # R6（P0-2）：目标分支前进 → 旧 candidate 的 merge 409；目标与候选保持可用；
    # 重新获取预览并批准后，合入内容与新预览一致（内容级断言）
    client, tid, status = _start_task(_write_llm(), repo)
    assert status == TASK_DONE
    d1 = client.get(f"/api/tasks/{tid}/worktree").json()
    (repo / "other.py").write_text("other\n", encoding="utf-8")
    _commit_in(repo, "target: 目标前进")                        # 目标移动（旧指纹不感知目标版本）

    r = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": d1["candidate"]}
    )
    assert r.status_code == 409 and "候选内容或目标已变化" in r.json()["detail"]
    assert not (repo / "feat.py").exists()                       # 目标保持可用（未合入不动）
    d2 = client.get(f"/api/tasks/{tid}/worktree").json()
    assert d2["candidate"] != d1["candidate"]                    # 目标移动即换指纹
    assert d2["target_moved"] is True
    assert "print('feat')" in d2["segments"]["untracked"]        # 新预览展示实际内容
    r2 = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": d2["candidate"]}
    )
    assert r2.json()["status"] == "merged"
    assert (repo / "feat.py").read_text(encoding="utf-8") == "print('feat')\n"   # 合入内容与新预览一致
    assert (repo / "other.py").read_text(encoding="utf-8") == "other\n"          # 目标前进产物不受影响



def test_resume_after_merge_rejected_delivery_intact(repo):
    """外评 2026-12-17 01 收紧项：合入后续跑被拒绝，已合入产物与任务现场完好。

    合入是交付终点（PRD prd-task-block-resume-after-merge.md）：resume 对
    merged 任务 409，任务保持 waiting-steer 等验收确认，目标仓产物不动。
    沙箱级处置（_reset_sandbox_state/_disposition_sandbox_matches）的防丢
    覆盖由 m11/m12/e3/r3 承担，本用例钉「合入后不可续跑」这一闸。
    """
    client = _live_client(ScriptedLLM([
        Message(role="assistant", content="", tool_calls=[
            _call("write_file", {"path": "one.txt", "content": "A\n"}),
        ]),
        Message(role="assistant", content="完成"),
    ]))
    contract = [{
        "id": "AC1", "statement": "核对交付", "required": True,
        "evidence": {"kind": "human", "ref": "delivery"},
    }]
    tid = client.post(
        "/api/tasks",
        json={"goal": "单轮交付", "repo_root": str(repo), "acceptance": contract},
    ).json()["task_id"]
    view = _wait_status(client, tid, {TASK_WAITING_STEER})
    assert view["worktree"]

    preview = client.get(f"/api/tasks/{tid}/worktree").json()
    merged = client.post(
        f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": preview["candidate"]}
    )
    assert merged.json()["status"] == "merged" and (repo / "one.txt").is_file()

    resumed = client.post(f"/api/tasks/{tid}/resume", json={"text": "再补一份文件"})
    assert resumed.status_code == 409
    assert "已合入的任务不支持继续" in resumed.json()["detail"]
    after = client.get(f"/api/tasks/{tid}").json()
    assert after["status"] == TASK_WAITING_STEER   # 未被 resume 改状态
    assert (repo / "one.txt").is_file()           # 产物原地不动
# ---------- D4：验收版本（外评 04）----------


def _wait_status(client: TestClient, tid: str, statuses: set[str], timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    view: dict = {}
    while time.time() < deadline:
        view = client.get(f"/api/tasks/{tid}").json()
        if view["status"] in statuses:
            return view
        time.sleep(0.05)
    raise AssertionError(f"任务未进入 {sorted(statuses)}：{view.get('status')}")


def test_d4_acceptance_records_candidate_and_rejects_stale_confirm(repo):
    """进入验收即记录实际版本；文件再改后旧版本的人工确认 409 并要求重新核对。"""
    llm = ScriptedLLM([
        Message(role="assistant", content="", tool_calls=[
            _call("write_file", {"path": "one.txt", "content": "version A\n"}),
        ]),
        Message(role="assistant", content="完成"),
    ])
    client = _live_client(llm)
    resp = client.post("/api/tasks", json={
        "goal": "交付文件",
        "repo_root": str(repo),
        "acceptance": [{
            "id": "AC1", "statement": "核对交付", "required": True,
            "evidence": {"kind": "human", "ref": "review"},
        }],
    })
    tid = resp.json()["task_id"]
    view = _wait_status(client, tid, {TASK_WAITING_STEER})
    old = view["candidate"]
    assert old                                      # 外评 04：验收版本不再是空串
    (Path(view["worktree"]) / "one.txt").write_text("version B\n", encoding="utf-8")

    r = client.post(f"/api/tasks/{tid}/acceptance/AC1/confirm", json={
        "status": "passed",
        "expected_run_id": view["run_ids"][-1],
        "expected_candidate": old,
    })
    assert r.status_code == 409 and "版本" in r.json()["detail"]
    assert client.get(f"/api/tasks/{tid}").json()["candidate"] != old


def _accepted_task(client, repo, llm):
    """到 waiting-steer 后人工验收通过 → done+verified 的任务（B2/B3 共用）。"""
    resp = client.post("/api/tasks", json={
        "goal": "交付文件",
        "repo_root": str(repo),
        "acceptance": [{
            "id": "AC1", "statement": "核对交付", "required": True,
            "evidence": {"kind": "human", "ref": "review"},
        }],
    })
    tid = resp.json()["task_id"]
    view = _wait_status(client, tid, {TASK_WAITING_STEER})
    ok = client.post(f"/api/tasks/{tid}/acceptance/AC1/confirm", json={
        "status": "passed",
        "expected_run_id": view["run_ids"][-1],
        "expected_candidate": view["candidate"],
    })
    assert ok.status_code == 200
    assert client.get(f"/api/tasks/{tid}").json()["outcome_evidence"] == "verified"
    return tid, view


def test_b2_verified_then_edit_merge_requires_reacceptance(repo):
    """外评 1223 B2：验收 A 后改成 B 合入 → 409 要求重新验收，验收不再冒充成立。"""
    llm = ScriptedLLM([
        Message(role="assistant", content="", tool_calls=[
            _call("write_file", {"path": "one.txt", "content": "version A\n"}),
        ]),
        Message(role="assistant", content="完成"),
    ])
    client = _live_client(llm)
    tid, view = _accepted_task(client, repo, llm)

    (Path(view["worktree"]) / "one.txt").write_text("version B\n", encoding="utf-8")
    preview = client.get(f"/api/tasks/{tid}/worktree").json()
    r = client.post(
        f"/api/tasks/{tid}/worktree",
        json={"action": "merge", "candidate": preview["candidate"]},
    )
    assert r.status_code == 409
    assert "重新验收" in r.json()["detail"]
    after = client.get(f"/api/tasks/{tid}").json()
    assert after["outcome_evidence"] != "verified"
    assert not (repo / "one.txt").exists()   # 未合入（B 仍在沙箱）


def test_b3_confirm_after_discard_rejected(repo):
    """外评 1223 B3：丢弃沙箱后旧 run 的验收确认 → 409，不得出现 discarded+done+verified。"""
    llm = ScriptedLLM([
        Message(role="assistant", content="", tool_calls=[
            _call("write_file", {"path": "one.txt", "content": "x\n"}),
        ]),
        Message(role="assistant", content="完成"),
    ])
    client = _live_client(llm)
    resp = client.post("/api/tasks", json={
        "goal": "交付文件", "repo_root": str(repo),
        "acceptance": [{"id": "AC1", "statement": "核对交付", "required": True,
                        "evidence": {"kind": "human", "ref": "review"}}],
    })
    tid = resp.json()["task_id"]
    view = _wait_status(client, tid, {TASK_WAITING_STEER})
    d = client.post(f"/api/tasks/{tid}/worktree", json={"action": "discard"})
    assert d.json()["status"] == "discarded"

    r = client.post(f"/api/tasks/{tid}/acceptance/AC1/confirm", json={
        "status": "passed",
        "expected_run_id": view["run_ids"][-1],
        "expected_candidate": view["candidate"],
    })
    assert r.status_code == 409
    assert "无法再验收" in r.json()["detail"]
    assert client.get(f"/api/tasks/{tid}").json()["outcome_evidence"] != "verified"


def test_d4_command_evidence_before_edit_is_not_verified(repo):
    """先运行命令、后改文件：旧检查记录不作数（候选已变 → not_run，不装 verified）。"""
    llm = ScriptedLLM([
        Message(role="assistant", content="", tool_calls=[
            _call("run_command", {"command": "echo ok"}),
        ]),
        Message(role="assistant", content="", tool_calls=[
            _call("write_file", {"path": "two.txt", "content": "x\n"}),
        ]),
        Message(role="assistant", content="完成"),
    ])
    client = _live_client(llm)
    resp = client.post("/api/tasks", json={
        "goal": "先查后改",
        "repo_root": str(repo),
        "acceptance": [{
            "id": "AC1", "statement": "检查通过", "required": True,
            "evidence": {"kind": "command", "ref": "echo ok"},
        }],
    })
    tid = resp.json()["task_id"]
    view = _wait_status(
        client, tid, {TASK_WAITING_STEER, TASK_BLOCKED, TASK_DONE, TASK_FAILED},
    )
    assert view["outcome_evidence"] != "verified"
    assert view["candidate"]
    assert view["verifications"]
    assert view["verifications"][-1]["candidate"] != view["candidate"]
    assert view["acceptance_results"][0]["status"] == "not_run"


def test_d4_confirm_tolerates_vanishing_candidate(repo, monkeypatch):
    """确认与沙箱收口并发：候选读空/读坏（目录被移除中）不算「内容变了」。

    回归：macOS CI 上收口线程删空沙箱与人工确认交错，`_candidate_of` 在目录
    删到一半时先拿到 HEAD、后几条 git 命令失败，返回非空的 `.error` 候选——
    只看「读空」不够。只有「读得到且确实不同」才 409。
    """
    # 每个任务用全新 client + ScriptedLLM：共享 LLM 会在第一个任务耗尽脚本，
    # 后面的任务不写文件 → 空沙箱被收口，确认时 workspace 已是 None，
    # 「读得到且不同」的 409 分支永远走不到（测试自身的时序陷阱）。
    # patch 只在「等完 verdict、确认前」生效，确认后复位：每个任务的 verdict
    # 都捕获真实候选，broken 值只影响确认侧的重算。
    real_candidate = app_mod._candidate_of

    def confirm_with_recompute(recompute: str) -> int:
        client = _live_client(ScriptedLLM([
            Message(role="assistant", content="", tool_calls=[
                _call("write_file", {"path": "one.txt", "content": "x\n"}),
            ]),
            Message(role="assistant", content="完成"),
        ]))
        resp = client.post("/api/tasks", json={
            "goal": "交付文件",
            "repo_root": str(repo),
            "acceptance": [{
                "id": "AC1", "statement": "核对交付", "required": True,
                "evidence": {"kind": "human", "ref": "review"},
            }],
        })
        _wait_status(client, resp.json()["task_id"], {TASK_WAITING_STEER})
        monkeypatch.setattr(app_mod, "_candidate_of", lambda wt, binding=None: recompute)
        r = client.post(
            f"/api/tasks/{resp.json()['task_id']}/acceptance/AC1/confirm",
            json={"status": "passed"},
        )
        monkeypatch.setattr(app_mod, "_candidate_of", real_candidate)
        return r.status_code

    for broken in ("", "aa11.error", "aa11.unreadable"):
        assert confirm_with_recompute(broken) == 200
    assert confirm_with_recompute("bb22.different") == 409

# ---------- D5：路径真值（外评 05）----------


def test_d5_quoted_paths_track_untracked_content(repo):
    """quotePath=true 时中文未跟踪文件按原始字节读取：内容变了候选必须变。

    旧实现按 `git ls-files` 的转义文本拆路径 → 读不到文件 → 全部记成同一个
    unreadable 指纹，改过的内容仍能拿旧预览合入。
    """
    client, tid, status = _start_task(_write_llm("交付.txt", "version A\n"), repo)
    assert status == TASK_DONE
    wt = Path(client.get(f"/api/tasks/{tid}").json()["worktree"])
    _out(wt, "config", "--local", "core.quotePath", "true")

    before = client.get(f"/api/tasks/{tid}/worktree").json()
    assert "=== 交付.txt ===" in before["segments"]["untracked"]
    assert "version A" in before["segments"]["untracked"]
    (wt / "交付.txt").write_text("version B\n", encoding="utf-8")
    after = client.get(f"/api/tasks/{tid}/worktree").json()
    assert after["candidate"] != before["candidate"]

    stale = client.post(
        f"/api/tasks/{tid}/worktree",
        json={"action": "merge", "candidate": before["candidate"]},
    )
    assert stale.status_code == 409


def test_d5_unreadable_candidate_cannot_be_merged(repo):
    """读不全的候选（.unreadable）不能确认合入：指纹不可信，预览承诺无从保证。"""
    client, tid, status = _start_task(_write_llm("one.txt", "x\n"), repo)
    assert status == TASK_DONE
    wt = Path(client.get(f"/api/tasks/{tid}").json()["worktree"])
    blocked = wt / "blocked.txt"
    blocked.write_text("secret\n", encoding="utf-8")
    blocked.chmod(0)
    try:
        d = client.get(f"/api/tasks/{tid}/worktree").json()
        assert d["candidate"].endswith(".unreadable")
        r = client.post(
            f"/api/tasks/{tid}/worktree", json={"action": "merge", "candidate": d["candidate"]},
        )
        assert r.status_code == 409 and "无法完整读取" in r.json()["detail"]
    finally:
        blocked.chmod(0o644)
