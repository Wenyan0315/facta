"""github_bot 的 CI 复验判定（巡检 M24）。

复验结论是「bot 说验过了」的唯一凭据，判错方向两边都要防：
绿跑正文里出现 failed/error 不能判红，命令本身跑不起来（usage error）必须判红。
"""

from facta.github_bot import worker


def _fake_run_ci(monkeypatch, results: list[tuple[str, int]]) -> None:
    calls = iter(results)
    monkeypatch.setattr(worker, "_run_ci", lambda cmd: next(calls))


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
