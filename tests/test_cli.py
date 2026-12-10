"""CLI 事件打印与入口校验（巡检 M29 / L23）。"""

import os
import subprocess
import sys
from pathlib import Path

from facta.cli import _cli_on_event


def test_step_updated_missing_fields_is_skipped(capsys):
    _cli_on_event("plan.step_updated", {"status": "done"})   # 缺 id
    _cli_on_event("plan.step_updated", {"id": 1})            # 缺 status
    assert capsys.readouterr().out == ""


def test_step_updated_prints_when_fields_present(capsys):
    _cli_on_event("plan.step_updated", {"id": 1, "status": "done", "note": "做完"})
    out = capsys.readouterr().out
    assert "#1 → done" in out
    assert "做完" in out


def test_unknown_provider_prints_choices_and_exits_2():
    # L23：未知 provider 给可用列表 + 退出码 2，而不是 assemble 里 traceback
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    proc = subprocess.run(
        [sys.executable, "-m", "facta", "definitely-not-a-provider"],
        cwd=root, capture_output=True, text=True, timeout=120, env=env,
        check=False,
    )
    assert proc.returncode == 2
    out = proc.stdout + proc.stderr
    assert "未知的模型提供方" in out
    assert "deepseek-flash" in out


def test_event_rendering_covers_all_kinds(capsys):
    _cli_on_event("tool_started", {"name": "read_file", "arguments": {"path": "a"}})
    _cli_on_event("tool_result", {"result": "ok"})
    _cli_on_event("max_rounds", {})
    _cli_on_event("stuck", {"tools": ["a", "b"]})
    _cli_on_event("error", {"message": "down"})
    _cli_on_event("plan.created", {"steps": [{"id": 1, "title": "查资料"}]})
    _cli_on_event("plan.revised", {"reason": "换路", "steps": [{"id": 2, "title": "重试"}]})
    _cli_on_event("plan.finished", {"summary": "完成"})
    out = capsys.readouterr().out
    assert "[调用工具] read_file" in out
    assert "[工具结果] ok" in out
    assert "轮数上限" in out
    assert "原地重复" in out and "a、b" in out
    assert "[模型不可用] down" in out
    assert "1.查资料" in out
    assert "[计划修订] 换路" in out
    assert "2.重试" in out
    assert "任务收官：完成" in out


def test_cli_confirm_explicit_yes(monkeypatch, capsys):
    from facta.cli import _cli_on_confirm

    monkeypatch.setattr("builtins.input", lambda prompt="": " Y ")
    assert _cli_on_confirm("run_command", {"command": "rm x"}) is True
    monkeypatch.setattr("builtins.input", lambda prompt="": "")
    assert _cli_on_confirm("run_command", {"command": "rm x"}) is False
    assert "高危操作待确认" in capsys.readouterr().out


def test_run_chat_quit_new_and_interrupt(monkeypatch, capsys):
    from facta.cli import EXIT_INTERRUPT, EXIT_NEW, EXIT_QUIT, run_chat
    from facta.core.llm import MockLLM

    inputs = iter(["", "quit"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(inputs))
    session, reason = run_chat(MockLLM())
    assert reason == EXIT_QUIT
    assert session.messages[0].role == "system"

    monkeypatch.setattr("builtins.input", lambda prompt="": "/new")
    _, reason = run_chat(MockLLM())
    assert reason == EXIT_NEW

    def interrupt(prompt=""):
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", interrupt)
    _, reason = run_chat(MockLLM())
    assert reason == EXIT_INTERRUPT
    assert "丢弃未完成的一轮" in capsys.readouterr().out


def test_entrypoint_routes_demo_and_doctor(monkeypatch):
    import pytest

    import facta.__main__ as entry
    import facta.demo
    import facta.doctor

    monkeypatch.setattr(facta.demo, "main", lambda argv: 0)
    monkeypatch.setattr(entry.sys, "argv", ["facta", "demo"])
    with pytest.raises(SystemExit) as exc:
        entry.main()
    assert exc.value.code == 0

    monkeypatch.setattr(facta.doctor, "main", lambda: 0)
    monkeypatch.setattr(entry.sys, "argv", ["facta", "doctor"])
    with pytest.raises(SystemExit) as exc:
        entry.main()
    assert exc.value.code == 0


def test_main_full_flow_with_new_then_quit(monkeypatch, capsys):
    from types import SimpleNamespace

    import facta.__main__ as entry
    import facta.cli as cli_mod
    import facta.core.telemetry as telemetry_mod
    import facta.orchestrator.assemble as assemble_mod
    import facta.orchestrator.checkpoint as checkpoint_mod
    from facta.cli import EXIT_NEW, EXIT_QUIT
    from facta.core.llm import MockLLM
    from facta.memory.store import Session

    class Store:
        def latest(self):
            return "s1"

        def create(self, session):
            return "s2"

        def load(self, sid):
            return Session()

        def save(self, sid, session):
            return None

    class Ctx:
        store = Store()
        llm = MockLLM()
        internal_llm = MockLLM()
        ledger = SimpleNamespace(bill=lambda: "本次账单")
        call_ledger = object()
        mcp_clients = [SimpleNamespace(close=lambda: None)]

        def build_agent(self, session):
            return SimpleNamespace(system_prompt="sys", registry=None)

    ctx = Ctx()
    # 入口按需 import（冷启动优化）：patch 真值模块，而不是已不再常驻的入口属性。
    monkeypatch.setattr(assemble_mod, "assemble", lambda provider: ctx)
    monkeypatch.setattr(checkpoint_mod, "heal", lambda *a: 1)
    monkeypatch.setattr(checkpoint_mod, "read_ledger", lambda path: [])
    monkeypatch.setattr(checkpoint_mod, "ledger_path", lambda sid: "ledger")
    monkeypatch.setattr(assemble_mod, "settle_session", lambda *a, **k: "settled")
    monkeypatch.setattr(telemetry_mod, "verify_calls", lambda *a: SimpleNamespace(ok=False))

    reasons = iter([EXIT_NEW, EXIT_QUIT])
    monkeypatch.setattr(cli_mod, "run_chat", lambda *a, **k: (Session(), next(reasons)))
    monkeypatch.setattr(entry.sys, "argv", ["facta", "mock"])

    entry.main()
    out = capsys.readouterr().out
    assert "崩溃恢复" in out
    assert "新会话开始" in out
    assert "本次账单" in out
    assert "成本记账核验未通过" in out
