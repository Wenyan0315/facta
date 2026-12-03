"""github_bot 的 CI 复验判定与旁路健壮性（巡检 M24/M25/M26）。

复验结论是「bot 说验过了」的唯一凭据，判错方向两边都要防：
绿跑正文里出现 failed/error 不能判红，命令本身跑不起来（usage error）必须判红。
进度评论与临时文件都是旁路，失败不得打断主流程、也不得残留。
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from facta.github_bot import worker


class _FakeClient:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _bot_ctx(client: _FakeClient) -> SimpleNamespace:
    return SimpleNamespace(
        mcp_clients=[client],
        ledger=SimpleNamespace(bill=lambda: ""),
        store=SimpleNamespace(latest=lambda: None),
        llm=object(),
        internal_llm=object(),
    )


def _patch_bot(monkeypatch, ctx: SimpleNamespace) -> None:
    monkeypatch.setattr(worker, "DRY_RUN", True)
    monkeypatch.setattr(
        worker, "gh_json",
        lambda path: [] if path.endswith("/comments") else {"title": "t", "state": "open"},
    )
    monkeypatch.setattr(worker, "gh", lambda *a, **k: "")
    monkeypatch.setattr(worker, "assemble", lambda provider: ctx)
    monkeypatch.setattr(worker, "_session_with_persona", lambda c, repo: (object(), object()))
    monkeypatch.setattr(worker, "render_task", lambda name, variables: "prompt")


def _fake_run_ci(monkeypatch, results: list[tuple[str, int]]) -> None:
    calls = iter(results)
    monkeypatch.setattr(worker, "_run_ci", lambda cmd: next(calls))


def _raise_runtime_error(*args, **kwargs):
    raise RuntimeError("gh api 失败：限流")


def test_verify_trio_green_follows_exit_code_not_text(monkeypatch):
    # M24 样本：绿跑日志正文/用例名含 failed/error，旧子串判定会误判成红
    _fake_run_ci(monkeypatch, [
        ("All checks passed!", 0),
        ("Success: no issues found in 70 source files", 0),
        ("1285 passed, 7 skipped  # 用例名如 test_..._error_...", 0),
    ])
    _, _, test_out, bad = worker._verify_ci_trio()
    assert bad == []
    assert "1285 passed" in test_out


def test_verify_trio_red_when_command_itself_errors(monkeypatch):
    # M24 实测：--timeout 缺插件时 pytest 只打印 usage error（退出码 4）；
    # 旧实现靠 "error" 子串也会判红，但真正正确的是「命令没跑起来 = 没验过」
    _fake_run_ci(monkeypatch, [
        ("All checks passed!", 0),
        ("Success: no issues found in 70 source files", 0),
        ("pytest: error: unrecognized arguments: --timeout", 4),
    ])
    _, _, _, bad = worker._verify_ci_trio()
    assert bad == ["pytest"]


def test_fix_issue_closes_mcp_on_run_turn_exception(monkeypatch):
    # H3：异常路径也必须关闭 MCP 子进程，不留孤儿
    client = _FakeClient()
    _patch_bot(monkeypatch, _bot_ctx(client))

    def boom(*args, **kwargs):
        raise RuntimeError("模型挂了")

    monkeypatch.setattr(worker, "run_turn", boom)
    with pytest.raises(RuntimeError, match="模型挂了"):
        worker.run_fix_issue(worker.Progress("1"))
    assert client.closed


def test_fix_issue_closes_mcp_on_early_return(monkeypatch):
    # H3：未完成早退（result != COMPLETED）同样要关闭
    client = _FakeClient()
    _patch_bot(monkeypatch, _bot_ctx(client))
    monkeypatch.setattr(worker, "run_turn", lambda *a, **k: (worker.RunResult.FAILED, None))

    assert worker.run_fix_issue(worker.Progress("1")) == 1
    assert client.closed


def test_review_pr_closes_mcp_on_exception(monkeypatch):
    # H3：审查任务异常路径同样收口
    client = _FakeClient()
    _patch_bot(monkeypatch, _bot_ctx(client))

    def boom(*args, **kwargs):
        raise RuntimeError("审查挂了")

    monkeypatch.setattr(worker, "run_turn", boom)
    with pytest.raises(RuntimeError, match="审查挂了"):
        worker.run_review_pr(worker.Progress("1"))
    assert client.closed


def test_fix_issue_tolerates_ghost_comment_user(monkeypatch):
    # L18：ghost 用户的 user 为 null / 键缺失，不能 TypeError
    client = _FakeClient()
    _patch_bot(monkeypatch, _bot_ctx(client))
    captured: dict[str, str] = {}

    def capture(name, variables):
        captured.update(variables)
        return "prompt"

    monkeypatch.setattr(worker, "render_task", capture)
    monkeypatch.setattr(
        worker, "gh_json",
        lambda path: (
            [
                {"user": None, "body": "hi"},
                {"body": "no-user-key"},
                {"user": {"login": "alice"}, "body": "yo"},
            ]
            if path.endswith("/comments")
            else {"title": "t"}
        ),
    )
    monkeypatch.setattr(worker, "run_turn", lambda *a, **k: (worker.RunResult.FAILED, None))

    assert worker.run_fix_issue(worker.Progress("1")) == 1
    assert "@ghost: hi" in captured["comments"]
    assert "@ghost: no-user-key" in captured["comments"]
    assert "@alice: yo" in captured["comments"]


def test_review_pr_skips_closed_pr(monkeypatch):
    # 事件延迟派发：已合并/关闭的 PR 安静跳过，不染红
    client = _FakeClient()
    _patch_bot(monkeypatch, _bot_ctx(client))
    monkeypatch.setattr(worker, "gh_json", lambda path: {"title": "t", "state": "closed"})
    monkeypatch.setattr(worker, "assemble", lambda provider: pytest.fail("不应装配"))

    assert worker.run_review_pr(worker.Progress("1")) == 0


def test_review_pr_skips_deleted_branch_checkout(monkeypatch):
    # 分支已删导致 checkout 失败：跳过而不是失败退出
    client = _FakeClient()
    _patch_bot(monkeypatch, _bot_ctx(client))
    monkeypatch.setattr(worker, "DRY_RUN", False)
    monkeypatch.setattr(worker, "_run", lambda *a, **k: "")

    def bad_gh(*args, **kwargs):
        if args[:2] == ("pr", "checkout"):
            raise RuntimeError("could not find remote branch")
        return ""

    monkeypatch.setattr(worker, "gh", bad_gh)
    monkeypatch.setattr(worker, "assemble", lambda provider: pytest.fail("不应装配"))

    assert worker.run_review_pr(worker.Progress("1")) == 0


def test_main_requires_github_token(monkeypatch, capsys):
    # L19：缺凭据前置报错并以 2 退出
    monkeypatch.setattr(worker, "TOKEN", "")
    assert worker.main() == 2
    assert "GITHUB_TOKEN" in capsys.readouterr().out


def test_stage_whitelist_parses_nul_separated_paths(monkeypatch):
    # L20：-z 原始路径（空格/中文/引号）+ rename 两段格式
    raw = (
        " M src/facta/a.py\0"
        "RM src/facta/new name.py\0src/facta/old name.py\0"
        '?? scratch "文件".py\0'
    )
    monkeypatch.setattr(worker, "_run", lambda cmd: raw)
    monkeypatch.setattr(worker, "COMMIT_ALLOW_PREFIXES", ("src/",))
    monkeypatch.setattr(worker, "COMMIT_ALLOW_FILES", ())

    staged, blocked = worker._stage_whitelist()
    assert staged == ["src/facta/a.py", "src/facta/new name.py"]
    assert blocked == ['scratch "文件".py']


def test_progress_post_swallows_gh_failure(monkeypatch):
    # M25：进度评论是旁路——gh api 失败只丢进度，不得从 on_event 冒泡
    monkeypatch.setattr(worker, "DRY_RUN", False)
    monkeypatch.setattr(worker, "gh", _raise_runtime_error)
    progress = worker.Progress("1")
    progress.post("正文")   # 修复前这里会抛 RuntimeError
    assert progress.comment_id is None
    assert progress.last_flush == 0.0


def test_progress_on_event_survives_gh_failure(monkeypatch):
    # M25 的 on_event 路径：首条事件即超过节流窗口 → flush → post
    monkeypatch.setattr(worker, "DRY_RUN", False)
    monkeypatch.setattr(worker, "gh", _raise_runtime_error)
    progress = worker.Progress("1")
    progress.on_event("tool_started", {"name": "run_command"})   # 修复前打断 run_turn
    assert progress.lines == ["🔧 调用工具 `run_command`"]


def test_post_review_removes_temp_file_on_success(monkeypatch):
    # M26：成功路径也不留正文临时文件
    seen: dict[str, str] = {}

    def fake_gh(*args, **kwargs):
        seen["path"] = args[-1]
        seen["body"] = Path(args[-1]).read_text(encoding="utf-8")
        return ""

    monkeypatch.setattr(worker, "gh", fake_gh)
    worker._post_review("审查正文")
    assert seen["body"] == "审查正文"
    assert not Path(seen["path"]).exists()


def test_post_review_removes_temp_file_on_failure(monkeypatch):
    # M26：gh pr review 失败时同样清理，异常照旧上抛
    seen: dict[str, str] = {}

    def boom(*args, **kwargs):
        seen["path"] = args[-1]
        raise RuntimeError("gh pr review 失败")

    monkeypatch.setattr(worker, "gh", boom)
    with pytest.raises(RuntimeError, match="gh pr review"):
        worker._post_review("审查正文")
    assert not Path(seen["path"]).exists()
