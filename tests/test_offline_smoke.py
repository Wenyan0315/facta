"""文档的离线冒烟：按 getting-started 逐字跑 `python -m facta demo`。

浏览器冒烟（test_browser.py）要 Playwright + Chromium，下载不到时整模块
skip；这里补「不依赖浏览器」的那半：真子进程按文档命令起一台 mock 服务，
确认对话页 / 任务页 / 技能页与 /api/status 都能在无 key、无 [rag] 的前提下
返回 200——文档承诺的入口不是靠作者口头保证。

边界：Web 依赖没装（未装 [web]）时 skip，因为离线冒烟的前提是服务能起；
CI 装了 [web]，恒跑。Chromium 缺不缺与本文件无关，不会因此变红。
"""

from __future__ import annotations

import importlib.util
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    any(importlib.util.find_spec(name) is None for name in ("fastapi", "uvicorn")),
    reason="未安装 [web]（fastapi/uvicorn）：离线冒烟跳过",
)

ROOT = Path(__file__).resolve().parents[1]
# 不走系统代理：冒烟只连 127.0.0.1，代理环境变量会让 urllib 误发到代理。
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_READY_DEADLINE = 45.0


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _get(url: str) -> tuple[int, str]:
    with _OPENER.open(url, timeout=2) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")


def _wait_ready(base: str, proc: subprocess.Popen, log_path: Path) -> None:
    deadline = time.monotonic() + _READY_DEADLINE
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"facta demo 提前退出（{proc.returncode}）：\n{tail}")
        try:
            if _get(f"{base}/api/status")[0] == 200:
                return
        except OSError:
            time.sleep(0.1)
    proc.kill()
    tail = log_path.read_text(encoding="utf-8", errors="replace")
    raise RuntimeError(f"facta demo {_READY_DEADLINE:g}s 未就绪：\n{tail}")


def test_demo_command_serves_documented_pages(tmp_path):
    port = _free_port()
    data_dir = tmp_path / "demo"
    log_path = tmp_path / "demo.log"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    # 不把开发机的真实 key 带进演示：demo 自己会切 mock，这里只防意外。
    for key in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "SILICONFLOW_API_KEY"):
        env.pop(key, None)

    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [
                sys.executable, "-m", "facta", "demo",
                "--data-dir", str(data_dir), "--port", str(port),
            ],
            cwd=ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            _wait_ready(base, proc, log_path)
            for path in ("/", "/tasks", "/skills", "/memory", "/mcp"):
                status, body = _get(base + path)
                assert status == 200, f"{path} 返回 {status}"
                assert "<html" in body.lower(), f"{path} 不是页面：{body[:80]!r}"
            assert _get(f"{base}/api/status")[0] == 200
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
