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
