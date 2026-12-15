"""启动首错：配置问题给一句话 + 退出码 2，而不是 traceback。

入口层的三条已知失败路径（CLI 缺 key / Web 缺 key / Web 配置写错）都用真
子进程跑：只有子进程才能证明「终端里不会再出现 Traceback」。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(args: list[str], cwd: Path, **overrides: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ}
    for key in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "SILICONFLOW_API_KEY"):
        # 置空而非删除：assemble.load_dotenv() 从源码向上找到仓库 .env（override=False），
        # 删除会「复活」真 key；已存在的空值不被覆盖，而 key 检查按真值判缺。
        env[key] = ""
    for key in ("FACTA_PROVIDER", "AGENT_PROVIDER", "FACTA_SERVER_PORT"):
        env.pop(key, None)
    env["PYTHONPATH"] = str(ROOT / "src")
    env.update(overrides)
    return subprocess.run(
        [sys.executable, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _assert_friendly(proc: subprocess.CompletedProcess[str]) -> str:
    out = proc.stdout + proc.stderr
    assert proc.returncode == 2, out
    assert "Traceback" not in out
    assert "启动失败" in out
    return out


def test_cli_missing_key_exits_2_without_traceback(tmp_path):
    out = _assert_friendly(_run(["-m", "facta", "deepseek-flash"], tmp_path))
    assert "DEEPSEEK_API_KEY" in out      # 缺什么
    assert ".env" in out                  # 去哪儿配
    assert "python -m facta demo" in out  # mock 出口


def test_server_missing_key_exits_2_without_traceback(tmp_path):
    out = _assert_friendly(_run(["-m", "facta.server"], tmp_path))
    assert "DEEPSEEK_API_KEY" in out
    assert "python -m facta demo" in out


def test_server_unknown_provider_lists_choices(tmp_path):
    out = _assert_friendly(_run(["-m", "facta.server"], tmp_path, FACTA_PROVIDER="nope"))
    assert "未知的模型提供方" in out and "deepseek-flash" in out


def test_server_bad_port_names_the_env_var(tmp_path):
    out = _assert_friendly(
        _run(["-m", "facta.server"], tmp_path, FACTA_PROVIDER="mock", FACTA_SERVER_PORT="abc")
    )
    assert "FACTA_SERVER_PORT" in out and "8000" in out
