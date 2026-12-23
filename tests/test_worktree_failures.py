"""worktree 合入前置与失败分岔：目标零改动、候选保留。"""

from facta.tools import worktree as wt
from facta.tools.worktree import ChangeSet


def test_git_reports_os_error(tmp_path):
    code, out = wt._git("status", cwd=tmp_path / "missing")
    assert code == 1
    assert "git 命令执行失败" in out


def test_worktree_changes_error_branches(tmp_path, monkeypatch):
    responses = iter([(1, "status boom")])
    monkeypatch.setattr(wt, "_git", lambda *a, **k: next(responses))
    assert "status boom" in wt.worktree_changes(tmp_path).error

    responses = iter([(0, "\n  \n")])
    monkeypatch.setattr(wt, "_git", lambda *a, **k: next(responses))
    changes = wt.worktree_changes(tmp_path)
    assert not changes.any()

    responses = iter([(0, ""), (1, "no-base")])
    monkeypatch.setattr(wt, "_git", lambda *a, **k: next(responses))
    assert "基线推断失败" in wt.worktree_changes(tmp_path, target_branch="main").error

    responses = iter([(0, " M a"), (0, "sha"), (1, "log boom")])
    monkeypatch.setattr(wt, "_git", lambda *a, **k: next(responses))
    assert "已提交段检查失败" in wt.worktree_changes(tmp_path, baseline="sha").error

    responses = iter([(0, " M a"), (0, "log"), (1, "diff boom")])
    monkeypatch.setattr(wt, "_git", lambda *a, **k: next(responses))
    assert "已提交段检查失败" in wt.worktree_changes(tmp_path, baseline="sha").error


def test_merge_precheck_branches(tmp_path, monkeypatch):
    monkeypatch.setattr(wt, "_git", lambda *a, **k: (1, "no repo"))
    assert "无法确定合入目标分支" in wt._merge_precheck(tmp_path, "", "agent/x")[0]

    monkeypatch.setattr(wt, "_git", lambda *a, **k: (0, "other\n"))
    assert "目标分支不匹配" in wt._merge_precheck(tmp_path, "main", "agent/x")[0]

    responses = iter([(0, "main\n"), (0, "")])
    monkeypatch.setattr(wt, "_git", lambda *a, **k: next(responses))
    assert "合并中" in wt._merge_precheck(tmp_path, "main", "agent/x")[0]

    responses = iter([(0, "main\n"), (1, ""), (1, "status boom")])
    monkeypatch.setattr(wt, "_git", lambda *a, **k: next(responses))
    assert "目标状态检查失败" in wt._merge_precheck(tmp_path, "main", "agent/x")[0]

    responses = iter([(0, "main\n"), (1, ""), (0, " M dirty")])
    monkeypatch.setattr(wt, "_git", lambda *a, **k: next(responses))
    assert "目标工作区不干净" in wt._merge_precheck(tmp_path, "main", "agent/x")[0]


def test_merge_failed_non_conflict(tmp_path, monkeypatch):
    monkeypatch.setattr(wt, "_git", lambda *a, **k: (1, ""))
    status, detail = wt._merge_failed(tmp_path, tmp_path / "wt", "agent/x", "boom")
    assert status == "failed"
    assert "目标未合入" in detail


def test_create_worktree_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(wt, "WORKTREES_DIR", tmp_path / "wts")
    monkeypatch.setattr(wt, "_git", lambda *a, **k: (1, "boom"))
    _, error = wt.create_worktree(repo_root=tmp_path)
    assert "worktree 创建失败" in error


def test_commit_empty_discard_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(wt, "worktree_changes", lambda *a, **k: ChangeSet())
    monkeypatch.setattr(wt, "discard_worktree", lambda *a, **k: "delete failed")
    # 基线给定（外评 1223 A1 后 empty 丢弃只认基线在场）→ 走丢弃路径并如实报失败
    status, detail = wt.commit_and_merge_back(
        tmp_path, "msg", merge_into=tmp_path, baseline="b" * 40,
    )
    assert status == "empty"
    assert "清理失败" in detail


def test_commit_status_stage_commit_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(wt, "worktree_changes", lambda *a, **k: ChangeSet(untracked="?? a"))
    monkeypatch.setattr(wt, "_git", lambda *a, **k: (1, "status boom"))
    assert wt.commit_and_merge_back(tmp_path, "msg", merge_into=tmp_path)[0] == "failed"

    # 合入前置核对在 add/commit 之前：目标分支 → MERGE_HEAD → 目标工作区
    precheck_ok = [(0, "main\n"), (1, ""), (0, "")]
    responses = iter([(0, " M a"), *precheck_ok, (1, "add boom")])
    monkeypatch.setattr(wt, "_git", lambda *a, **k: next(responses))
    status, detail = wt.commit_and_merge_back(tmp_path, "msg", merge_into=tmp_path)
    assert status == "failed" and "staging 失败" in detail

    responses = iter([(0, " M a"), *precheck_ok, (0, ""), (1, "commit boom")])
    monkeypatch.setattr(wt, "_git", lambda *a, **k: next(responses))
    status, detail = wt.commit_and_merge_back(tmp_path, "msg", merge_into=tmp_path)
    assert status == "failed" and "commit 失败" in detail
