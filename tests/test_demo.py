"""P2 `facta demo`：示例语料播种 + 隔离环境 + 错误路径 + 入口/文档/分发冒烟。"""

import io
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import pytest

from facta import demo
from facta.core.types import Message
from facta.demo import prepare
from facta.skills import load_skills

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_prepare_seeds_notes_skills_and_dirs(tmp_path: Path) -> None:
    copied = prepare(tmp_path)

    notes = sorted((tmp_path / "notes").glob("*.md"))
    skills = sorted((tmp_path / "skills").glob("*.md"))
    assert len(notes) >= 3
    assert len(skills) == 2
    assert {p.name for p in skills} == {"demo-guide.md", "demo-note-taker.md"}
    assert len(copied) == len(notes) + len(skills)
    assert (tmp_path / "memory" / "sessions").is_dir()
    assert (tmp_path / "learned").is_dir()

    specs = load_skills(tmp_path / "skills")
    assert set(specs) == {"demo-guide", "demo-note-taker"}
    assert specs["demo-note-taker"].authorization == "write"


def test_prepare_is_idempotent_and_keeps_user_files(tmp_path: Path) -> None:
    prepare(tmp_path)
    user_note = tmp_path / "notes" / "我的笔记.md"
    user_note.write_text("用户自己的内容", encoding="utf-8")
    demo_note = next((tmp_path / "notes").glob("facta-demo-*.md"))
    original = demo_note.read_text(encoding="utf-8")

    copied = prepare(tmp_path)

    assert copied == []
    assert user_note.read_text(encoding="utf-8") == "用户自己的内容"
    assert demo_note.read_text(encoding="utf-8") == original


def test_prepare_reset_restores_demo_files_only(tmp_path: Path) -> None:
    prepare(tmp_path)
    demo_note = next((tmp_path / "notes").glob("facta-demo-*.md"))
    user_note = tmp_path / "notes" / "keep.md"
    user_note.write_text("保留", encoding="utf-8")
    demo_note.write_text("被改坏了", encoding="utf-8")

    copied = prepare(tmp_path, force=True)

    assert f"notes/{demo_note.name}" in copied
    assert demo_note.read_text(encoding="utf-8") != "被改坏了"
    assert user_note.read_text(encoding="utf-8") == "保留"


# ---- 演示脚本：MockLLM 只读用户消息，按场景固定回复 ----


def _mock_reply(messages: list[Message], degraded: bool = False) -> str:
    from facta.core.llm import MockLLM

    return MockLLM(degraded=degraded).generate(messages).content


def test_mock_ignores_internal_time_stamp() -> None:
    """投影尾部的「今天：…」是 system stamp，不能当用户最后一句话。"""
    reply = _mock_reply([
        Message(role="system", content="系统人设"),
        Message(role="user", content="你好"),
        Message(role="system", content="今天：2026-12-10（周四）晚间"),
    ])

    assert "你好" in reply
    assert "今天：" not in reply


def test_mock_intro_script_delivers_project_intro() -> None:
    reply = _mock_reply([Message(role="user", content="介绍这个项目")])

    assert "Facta" in reply
    assert "主要模块" in reply and "启动方式" in reply
    assert "来源：" in reply
    assert "未调用真实模型" in reply


def test_mock_modify_script_previews_diff_without_writing() -> None:
    reply = _mock_reply([Message(role="user", content="模拟修改 README")])

    assert "```diff" in reply
    assert "模拟测试" in reply
    assert "不会修改任何真实文件" in reply


def test_mock_freeform_input_gets_guidance_not_time_stamp() -> None:
    reply = _mock_reply([Message(role="user", content="随便聊聊")])

    assert "随便聊聊" in reply
    assert "介绍这个项目" in reply and "模拟修改" in reply
    assert "今天：" not in reply


def test_mock_without_user_message_does_not_repeat_system_stamp() -> None:
    reply = _mock_reply([
        Message(role="system", content="系统人设"),
        Message(role="system", content="今天：2026-12-10（周四）晚间"),
    ])

    assert "没有用户输入" in reply
    assert "今天：" not in reply


def test_mock_degraded_prefix_is_kept() -> None:
    reply = _mock_reply([Message(role="user", content="你好")], degraded=True)

    assert reply.startswith("⚠️ 真模型暂时不可用")
    assert "[mock]" in reply


# ---- 隔离边界：demo 子进程的环境变量全部落在演示数据根 ----


def test_prepare_writes_empty_mcp_manifest(tmp_path: Path) -> None:
    prepare(tmp_path)
    manifest = json.loads((tmp_path / "mcp_servers.json").read_text(encoding="utf-8"))
    assert manifest == {"servers": []}


def _fake_execvpe(monkeypatch, captured: dict) -> None:
    """拦住 os.execvpe：demo.main 只负责算 env，不真的换进程。"""

    def fake(file: str, args: list[str], env: dict[str, str]) -> None:
        captured.update(file=file, args=args, env=env)

    monkeypatch.setattr(os, "execvpe", fake)
    monkeypatch.setattr(demo, "_web_deps_missing", lambda: [])
    monkeypatch.setattr(demo, "_port_available", lambda port: True)


def test_main_exports_isolated_env(tmp_path: Path, monkeypatch) -> None:
    captured: dict = {}
    _fake_execvpe(monkeypatch, captured)
    data_dir = (tmp_path / "demo").resolve()

    rc = demo.main(["--data-dir", str(data_dir), "--port", "8123"])

    assert rc == 0
    env = captured["env"]
    assert captured["args"] == [sys.executable, "-m", "facta.server"]
    assert env["FACTA_PROVIDER"] == "mock"
    assert env["FACTA_SERVER_PORT"] == "8123"
    # 四条隔离缝全部锚演示根，不落真实仓库/家目录
    assert Path(env["FACTA_DATA_DIR"]) == data_dir
    assert Path(env["FACTA_USER_MEMORY"]) == data_dir / "user.md"
    assert Path(env["MCP_SERVERS"]) == data_dir / "mcp_servers.json"
    assert Path(env["FACTA_AGENT_WORKSPACE"]) == data_dir
    # ADR 121：演示模式默认入口仍是对话页（演示工作区不是 Git 仓库）
    assert env["FACTA_DEMO"] == "1"
    assert (data_dir / "mcp_servers.json").is_file()
    # ER-06：搜索/路由凭据先置空，子进程 load_dotenv 不会把它们从仓库 .env 补回来
    for key in demo.ISOLATED_ENV_KEYS:
        assert env[key] == ""


def test_main_clears_search_keys_even_when_shell_has_them(tmp_path, monkeypatch):
    captured: dict = {}
    _fake_execvpe(monkeypatch, captured)
    monkeypatch.setenv("BOCHA_API_KEY", "sk-real")
    monkeypatch.setenv("JEV_API_KEY", "sk-real")

    demo.main(["--data-dir", str(tmp_path / "demo")])

    assert captured["env"]["BOCHA_API_KEY"] == ""
    assert captured["env"]["JEV_API_KEY"] == ""


class _RecordingStdout(io.StringIO):
    """记录 flush 次数：exec 前的 flush 是横幅不丢的唯一保证（ER-16）。"""

    def __init__(self) -> None:
        super().__init__()
        self.flush_calls = 0

    def flush(self) -> None:
        self.flush_calls += 1
        super().flush()


def test_main_flushes_banner_before_exec(tmp_path, monkeypatch):
    captured: dict = {}
    _fake_execvpe(monkeypatch, captured)
    recorder = _RecordingStdout()
    monkeypatch.setattr(sys, "stdout", recorder)

    assert demo.main(["--data-dir", str(tmp_path / "demo")]) == 0
    assert recorder.flush_calls >= 1
    assert "Facta demo" in recorder.getvalue()


def test_main_reset_forwards_force(tmp_path: Path, monkeypatch) -> None:
    captured: dict = {}
    _fake_execvpe(monkeypatch, captured)
    calls: list[bool] = []
    monkeypatch.setattr(
        demo, "prepare", lambda data_dir, force=False: calls.append(force) or []
    )

    demo.main(["--data-dir", str(tmp_path / "demo"), "--reset"])

    assert calls == [True]


# ---- 错误路径 ----


def test_main_reports_missing_web_deps(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(demo, "_web_deps_missing", lambda: ["fastapi", "uvicorn"])

    rc = demo.main(["--data-dir", str(tmp_path / "demo")])

    out = capsys.readouterr().out
    assert rc == 2
    assert "缺少 Web 依赖" in out
    assert "fastapi" in out and "uvicorn" in out


def test_main_rejects_non_numeric_port(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(demo, "_web_deps_missing", lambda: [])

    rc = demo.main(["--data-dir", str(tmp_path / "demo"), "--port", "abc"])

    out = capsys.readouterr().out
    assert rc == 2
    assert "端口必须是数字" in out


def test_main_reports_port_in_use(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(demo, "_web_deps_missing", lambda: [])
    monkeypatch.setattr(demo, "_port_available", lambda port: False)

    rc = demo.main(["--data-dir", str(tmp_path / "demo"), "--port", "8000"])

    out = capsys.readouterr().out
    assert rc == 1
    assert "已被占用" in out


# ---- 入口分发与 doctor 文案 ----


def test_entry_dispatches_demo(monkeypatch) -> None:
    from facta import __main__ as entry

    seen: dict = {}

    def fake_demo_main(argv: list[str]) -> int:
        seen["argv"] = argv
        return 7

    monkeypatch.setattr("facta.demo.main", fake_demo_main)
    monkeypatch.setattr(sys, "argv", ["facta", "demo", "--data-dir", "/tmp/demo"])

    with pytest.raises(SystemExit) as exc:
        entry.main()

    assert exc.value.code == 7
    assert seen["argv"] == ["--data-dir", "/tmp/demo"]


def test_doctor_demo_command_follows_install_shape(monkeypatch) -> None:
    from facta import doctor

    monkeypatch.setattr(doctor, "IS_SOURCE_INSTALL", True)
    assert doctor._demo_command() == "python -m facta demo"
    monkeypatch.setattr(doctor, "IS_SOURCE_INSTALL", False)
    assert doctor._demo_command() == "facta demo"


def test_doctor_wheel_install_hint_does_not_reference_pypi(monkeypatch) -> None:
    """ER-08：PyPI 上没有 facta——wheel 提示只能指向本地 wheel 文件。"""
    from facta import doctor

    monkeypatch.setattr(doctor, "IS_SOURCE_INSTALL", False)
    assert '"facta[' not in doctor._install_command("web")
    assert '"<你的 wheel 路径>[web]"' in doctor._install_command("web")


def test_doctor_points_to_demo_when_key_missing(monkeypatch, capsys) -> None:
    from facta import doctor

    monkeypatch.setattr(doctor, "IS_SOURCE_INSTALL", True)
    monkeypatch.setattr(doctor, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(
        doctor,
        "_collect_checks",
        lambda: [doctor.Check("LLM key", doctor.FAIL, "缺 DEEPSEEK_API_KEY", doctor._demo_command())],
    )

    rc = doctor.main()

    out = capsys.readouterr().out
    assert rc == 1
    assert "先看演示" in out
    assert "python -m facta demo" in out


# ---- 分发与真实子进程冒烟 ----


def test_wheel_contains_demo_data(tmp_path: Path) -> None:
    """示例笔记/技能必须真的进 wheel；否则 pip 安装后 demo 无内容可灌。"""
    dist = tmp_path / "dist"
    subprocess.run(
        [
            sys.executable, "-m", "pip", "wheel", ".",
            "--no-deps", "-w", str(dist),
        ],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )
    wheel = next(dist.glob("facta-*.whl"))
    names = set(zipfile.ZipFile(wheel).namelist())
    assert "facta/demo_data/__init__.py" in names
    assert "facta/demo_data/notes/facta-demo-使用指南.md" in names
    assert "facta/demo_data/skills/demo-guide.md" in names
    assert "facta/demo_data/skills/demo-note-taker.md" in names


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.mark.timeout(90)
def test_demo_subprocess_serves_status(tmp_path: Path) -> None:
    """真子进程冒烟：临时 HOME + --data-dir，等 /api/status 返回 200。"""
    port = _free_port()
    home = tmp_path / "home"
    home.mkdir()
    data_dir = tmp_path / "demo"
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["PYTHONUNBUFFERED"] = "1"

    proc = subprocess.Popen(
        [
            sys.executable, "-m", "facta", "demo",
            "--data-dir", str(data_dir), "--port", str(port),
        ],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        status = None
        deadline = time.time() + 60
        while time.time() < deadline:
            if proc.poll() is not None:
                output = proc.stdout.read() if proc.stdout else ""
                pytest.fail(f"demo 进程提前退出（code={proc.returncode}）：\n{output[-2000:]}")
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/status", timeout=2
                ) as resp:
                    if resp.status == 200:
                        status = json.loads(resp.read())
                        break
            except OSError:
                time.sleep(0.5)
        assert status is not None, "60s 内没等到 /api/status"
        assert "version" in status
        # 子进程确实用了临时数据根：示例已灌入
        assert any((data_dir / "notes").glob("facta-demo-*.md"))
        assert (data_dir / "mcp_servers.json").is_file()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

