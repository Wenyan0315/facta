"""assemble() 装配面：路径全隔离后跑通 mock 上下文、工厂与降级分支。"""

from pathlib import Path

import pytest

from facta.memory.store import Session
from facta.orchestrator import assemble as assemble_mod
from facta.skill_install import sample_skill_zip


@pytest.fixture
def isolated_assemble(tmp_path, monkeypatch):
    """把 assemble 模块级路径全部指到 tmp，并切断外部副作用。"""
    dirs = {
        "NOTES_DIR": tmp_path / "notes",
        "GRAPH_PATH": tmp_path / "graph.json",
        "VECTOR_DB_DIR": tmp_path / "vector_db",
        "SESSIONS_DIR": tmp_path / "sessions",
        "TODOS_PATH": tmp_path / "todos.json",
        "AUDIT_DIR": tmp_path / "audit",
        "SKILLS_DIR": tmp_path / "skills",
        "LEARNED_DIR": tmp_path / "learned",
        "AGENT_WORKSPACE": tmp_path / "workspace",
        "MEMORY_PATH": tmp_path / "session.json",
    }
    for name, path in dirs.items():
        monkeypatch.setattr(assemble_mod, name, path)
    dirs["NOTES_DIR"].mkdir()
    dirs["SKILLS_DIR"].mkdir()
    dirs["AGENT_WORKSPACE"].mkdir()
    monkeypatch.setattr(assemble_mod, "cleanup_stale_worktrees", lambda keep=None: 0)
    monkeypatch.setattr(assemble_mod, "get_web_search", lambda: None)
    monkeypatch.setattr(assemble_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("FACTA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MCP_SERVERS", str(tmp_path / "mcp_servers.json"))
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("FACTA_SEMANTIC_CACHE", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return tmp_path


def test_assemble_mock_context_and_factories(isolated_assemble, monkeypatch):
    monkeypatch.setenv("FACTA_EMBED_PROVIDER", "openai")   # mock 档不查 key，仍走词袋
    ctx = assemble_mod.assemble("mock")

    assert ctx.provider == "mock"
    assert ctx.skill_install is not None
    assert ctx.graph is not None
    assert ctx.mcp_active == []
    assert ctx.build_skill_agent is not None

    # 主 agent 工厂：母 registry 搬运 + 会话绑定七件 + 人设
    session = Session()
    agent = ctx.build_agent(session)
    assert agent is not None
    assert any(msg.role == "system" for msg in session.messages)

    # 第三方技能工厂：示例 ZIP → 安装 → 收窄只读池可运行
    preview = ctx.skill_install.preview_zip(sample_skill_zip())
    entry = ctx.skill_install.install(preview["preview_id"], "enable")
    repo_root = isolated_assemble / "repo"
    repo_root.mkdir()
    installed = ctx.build_installed_skill_agent(Session(), entry["id"], repo_root)
    assert installed is not None
    assert installed.name


def test_assemble_semantic_cache_flag(isolated_assemble, monkeypatch):
    from facta.core.gateway import SemanticCacheLLM

    monkeypatch.setenv("FACTA_SEMANTIC_CACHE", "1")
    ctx = assemble_mod.assemble("mock")
    assert isinstance(ctx.llm, SemanticCacheLLM)


def test_assemble_bad_mcp_config_does_not_block(isolated_assemble):
    Path(isolated_assemble / "mcp_servers.json").write_text("{not json", encoding="utf-8")
    ctx = assemble_mod.assemble("mock")
    assert ctx.mcp_clients == []
    assert ctx.mcp_active == []


def test_assemble_degrades_when_embedding_key_missing(isolated_assemble, monkeypatch):
    monkeypatch.setenv("FACTA_EMBED_PROVIDER", "openai")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")   # 只构造客户端，不发请求
    ctx = assemble_mod.assemble("deepseek")
    assert ctx.provider == "deepseek"
    # 缺 key → 词袋 + 内存库；不能碰 Chroma 磁盘集合
    assert type(ctx.embedder).__name__ == "BagOfWordsEmbedder"
