"""doctor 各检查项的通过/警告/失败分支（只读探测，不发网络请求）。"""

import socket
from types import SimpleNamespace

import pytest

from facta import doctor


@pytest.fixture(autouse=True)
def _isolated_doctor(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "WORKSPACE_ROOT", tmp_path)
    monkeypatch.setattr(doctor, "DATA_ROOT", tmp_path / "data")
    monkeypatch.setattr(doctor, "NOTES_DIR", tmp_path / "notes")
    monkeypatch.setattr(doctor, "SKILLS_DIR", tmp_path / "skills")
    monkeypatch.setattr(doctor, "GRAPH_PATH", tmp_path / "graph.json")
    monkeypatch.setattr(doctor, "load_dotenv", lambda *a, **k: None)
    monkeypatch.delenv("FACTA_PROVIDER", raising=False)
    monkeypatch.delenv("AGENT_PROVIDER", raising=False)
    monkeypatch.delenv("FACTA_DATA_DIR", raising=False)
    monkeypatch.delenv("FACTA_EMBED_PROVIDER", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("SILICONFLOW_API_KEY", raising=False)
    monkeypatch.delenv("BOCHA_API_KEY", raising=False)
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)


def test_check_python_branches(monkeypatch):
    monkeypatch.setattr(doctor, "sys", SimpleNamespace(version_info=(3, 10, 9)))
    assert doctor._check_python().status == doctor.FAIL

    monkeypatch.setattr(doctor, "sys", SimpleNamespace(version_info=(3, 13, 0)))
    assert doctor._check_python().status == doctor.WARN

    monkeypatch.setattr(doctor, "sys", SimpleNamespace(version_info=(3, 12, 4)))
    assert doctor._check_python().status == doctor.OK


def test_dependency_checks(monkeypatch):
    missing = {"openai", "fastapi", "chromadb"}
    monkeypatch.setattr(doctor, "_module_available", lambda name: name not in missing)
    assert doctor._check_base_deps().status == doctor.FAIL
    assert doctor._check_web_deps().status == doctor.FAIL
    rag = doctor._check_rag_deps()
    assert rag.status == doctor.WARN and "chromadb" in rag.detail

    monkeypatch.setattr(doctor, "_module_available", lambda name: True)
    assert doctor._check_base_deps().status == doctor.OK
    assert doctor._check_web_deps().status == doctor.OK
    assert doctor._check_rag_deps().status == doctor.OK


def test_env_file_branches(tmp_path, monkeypatch):
    assert doctor._check_env_file().status == doctor.WARN
    (tmp_path / ".env").write_text("X=1", encoding="utf-8")
    assert doctor._check_env_file().status == doctor.OK

    (tmp_path / ".env").unlink()
    monkeypatch.setattr(doctor, "IS_SOURCE_INSTALL", False)
    result = doctor._check_env_file()
    assert result.status == doctor.WARN and "wheel" in result.detail


def test_llm_key_branches(monkeypatch):
    monkeypatch.setenv("FACTA_PROVIDER", "mock")
    assert doctor._check_llm_key().status == doctor.WARN   # CLI 默认 key 未配

    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    assert doctor._check_llm_key().status == doctor.OK

    monkeypatch.setenv("FACTA_PROVIDER", "nope")
    result = doctor._check_llm_key()
    assert result.status == doctor.FAIL and "未知供应商" in result.detail

    monkeypatch.setenv("FACTA_PROVIDER", "deepseek")
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    result = doctor._check_llm_key()
    assert result.status == doctor.FAIL and "缺 DEEPSEEK_API_KEY" in result.detail


def test_embedding_branches(monkeypatch):
    monkeypatch.setenv("FACTA_PROVIDER", "mock")
    assert doctor._check_embedding().status == doctor.OK

    monkeypatch.setenv("FACTA_PROVIDER", "deepseek")
    monkeypatch.setenv("FACTA_EMBED_PROVIDER", "nope")
    assert doctor._check_embedding().status == doctor.FAIL

    monkeypatch.setenv("FACTA_EMBED_PROVIDER", "siliconflow")
    monkeypatch.setattr(doctor, "_module_available", lambda name: False)
    result = doctor._check_embedding()
    assert result.status == doctor.WARN and "降级" in result.detail

    monkeypatch.setenv("SILICONFLOW_API_KEY", "k")
    monkeypatch.setattr(doctor, "_module_available", lambda name: True)
    assert doctor._check_embedding().status == doctor.OK


def test_data_dir_branches(tmp_path, monkeypatch):
    monkeypatch.setenv("FACTA_DATA_DIR", str(tmp_path / "data"))
    assert doctor._check_data_dir().status == doctor.OK

    monkeypatch.delenv("FACTA_DATA_DIR")
    monkeypatch.setattr(doctor, "IS_SOURCE_INSTALL", False)
    assert "wheel" in doctor._check_data_dir().detail

    bad = tmp_path / "not-a-dir"
    bad.write_text("x", encoding="utf-8")
    monkeypatch.setattr(doctor, "DATA_ROOT", bad)
    assert doctor._check_data_dir().status == doctor.FAIL


def test_corpus_branches(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "IS_SOURCE_INSTALL", True)
    assert doctor._check_corpus().status == doctor.WARN
    monkeypatch.setattr(doctor, "IS_SOURCE_INSTALL", False)
    assert doctor._check_corpus().status == doctor.OK

    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "a.md").write_text("x", encoding="utf-8")
    assert doctor._check_corpus().status == doctor.WARN   # 有笔记无技能

    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "s.md").write_text("x", encoding="utf-8")
    assert doctor._check_corpus().status == doctor.WARN   # graph 缺失

    (tmp_path / "graph.json").write_text("{}", encoding="utf-8")
    assert doctor._check_corpus().status == doctor.OK


def test_port_branches(monkeypatch):
    monkeypatch.setenv("FACTA_SERVER_PORT", "not-int")
    assert doctor._check_port().status == doctor.FAIL

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    busy = sock.getsockname()[1]
    try:
        monkeypatch.setenv("FACTA_SERVER_PORT", str(busy))
        assert doctor._check_port().status == doctor.FAIL
    finally:
        sock.close()

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    free = probe.getsockname()[1]
    probe.close()
    monkeypatch.setenv("FACTA_SERVER_PORT", str(free))
    assert doctor._check_port().status == doctor.OK


def test_sandbox_and_approval_branches(monkeypatch):
    monkeypatch.setattr(doctor, "sandbox_level", lambda: "none")
    assert doctor._check_sandbox().status == doctor.WARN

    monkeypatch.setattr(doctor, "sandbox_level", lambda: "container")
    assert doctor._check_sandbox().status == doctor.WARN

    monkeypatch.setattr(doctor, "sandbox_level", lambda: "workspace-write")
    monkeypatch.setattr(doctor, "detect_backend", lambda: None)
    assert doctor._check_sandbox().status == doctor.WARN
    monkeypatch.setattr(doctor, "detect_backend", lambda: "seatbelt")
    assert doctor._check_sandbox().status == doctor.OK

    monkeypatch.setattr(doctor, "approval_policy", lambda: "never")
    assert doctor._check_approval().status == doctor.WARN
    monkeypatch.setattr(doctor, "approval_policy", lambda: "on-request")
    assert doctor._check_approval().status == doctor.OK


def test_web_search_branches(monkeypatch):
    assert doctor._check_web_search().status == doctor.OK
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    assert "会上工具菜单" in doctor._check_web_search().detail


def test_main_exit_codes(monkeypatch):
    monkeypatch.setattr(doctor, "_collect_checks", lambda: [
        doctor.Check("x", doctor.FAIL, "bad", "fix"),
        doctor.Check("y", doctor.WARN, "warn"),
    ])
    assert doctor.main() == 1

    monkeypatch.setattr(doctor, "_collect_checks", lambda: [
        doctor.Check("x", doctor.WARN, "warn"),
    ])
    assert doctor.main() == 0

    monkeypatch.setattr(doctor, "_collect_checks", lambda: [
        doctor.Check("x", doctor.OK, "fine"),
    ])
    assert doctor.main() == 0


def test_broken_probe_becomes_failure_instead_of_traceback(monkeypatch):
    """单项探测抛错：收成一条失败项，其余照常输出（doctor 不再整份崩掉）。"""
    def boom():
        raise RuntimeError("畸形配置")

    monkeypatch.setattr(doctor, "_check_web_search", boom)
    checks = doctor._collect_checks()
    broken = next(c for c in checks if c.name == "联网搜索")
    assert broken.status == doctor.FAIL
    assert "畸形配置" in broken.detail
    assert any(c.name == "Python 版本" for c in checks)   # 其余检查没被拖垮
