"""Spec D 安装契约：解析 / ZIP 拒绝面 / 预览快照 / 登记表 / 权限边界。

覆盖 V-D1–V-D10 的纯后端半边；浏览器闭环在 tests/test_browser.py。
"""

import io
import json
import stat
import tarfile
import tempfile
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from facta.core.audit import AuditLog
from facta.core.llm import ScriptedLLM
from facta.memory.store import Session, SessionStore
from facta.memory.todos import TodoStore
from facta.orchestrator.agent import Agent, ensure_persona
from facta.orchestrator.assemble import AppContext
from facta.orchestrator.task import Task
from facta.server.app import _agent_for_mode, _installed_skill_block_reason, create_app
from facta.skill_install import (
    InstallError,
    PreviewConflict,
    SkillInstallStore,
    _http_get,
    parse_remote_url,
    parse_skill_dir,
    sample_skill_zip,
)
from facta.skills import SKILL_THIRD_PARTY_TOOLS, build_third_party_skill_registry
from facta.tools.context import ToolContext
from facta.tools.registry import ToolRegistry

SKILL_MD = """---
name: release-checklist
description: 对照清单检查发布说明。
---

你是发布说明检查技能。先读取 references/checklist.md。
"""


def _zip(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _store(tmp_path: Path) -> SkillInstallStore:
    return SkillInstallStore(tmp_path / "installed", tmp_path / "sources.json")


def _client(
    tmp_path: Path,
    install: SkillInstallStore,
    *,
    skills: dict | None = None,
    installed_factory=None,
) -> TestClient:
    def build_agent(session, repo_root=None):
        agent = Agent(name="t", system_prompt="s", registry=ToolRegistry())
        ensure_persona(session, agent)
        return agent

    ctx = AppContext(
        provider="mock",
        ledger=None,
        embedder=None,
        llm=ScriptedLLM([]),
        internal_llm=ScriptedLLM([]),
        kb=None,
        store=SessionStore(tmp_path / "sessions"),
        build_agent=build_agent,
        todos=TodoStore(tmp_path / "todos.json"),
        skills=skills or {},
        build_skill_agent=lambda s, n, r, a=None: build_agent(s, r),
        skill_install=install,
        build_installed_skill_agent=installed_factory or (lambda s, i, r: build_agent(s, r)),
    )
    return TestClient(create_app(ctx))


# ---------- V-D1：标准 SKILL.md 解析 ----------


def test_parse_standard_skill_nested_and_root(tmp_path):
    nested = tmp_path / "release-checklist"
    (nested / "references").mkdir(parents=True)
    (nested / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    (nested / "references" / "checklist.md").write_text("- 版本号\n", encoding="utf-8")
    parsed = parse_skill_dir(tmp_path)
    assert parsed.name == "release-checklist"
    assert parsed.description == "对照清单检查发布说明。"
    assert "references/checklist.md" in parsed.resources
    assert parsed.compatible
    assert parsed.to_spec().system_prompt.startswith("你是发布说明检查技能")

    root = tmp_path / "root-skill"
    root.mkdir()
    (root / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    assert parse_skill_dir(root).name == "release-checklist"


@pytest.mark.parametrize(
    ("md", "needle"),
    [
        ("---\nname: Bad Name\ndescription: d\n---\n正文\n", "技能名不合规"),
        ("---\nname: ok\ndescription: ''\n---\n正文\n", "缺少 description"),
        ("---\nname: ok\ndescription: d\n---\n", "缺少正文"),
        ("没有 frontmatter\n", "缺少 YAML frontmatter"),
    ],
)
def test_parse_rejects_bad_metadata(tmp_path, md, needle):
    (tmp_path / "bad" / "SKILL.md").parent.mkdir()
    (tmp_path / "bad" / "SKILL.md").write_text(md, encoding="utf-8")
    with pytest.raises(InstallError, match=needle):
        parse_skill_dir(tmp_path)


def test_parse_rejects_multiple_skill_dirs(tmp_path):
    for name in ("a", "b"):
        d = tmp_path / name
        d.mkdir()
        (d / "SKILL.md").write_text(SKILL_MD.replace("release-checklist", name), encoding="utf-8")
    with pytest.raises(InstallError, match="多个技能目录"):
        parse_skill_dir(tmp_path)


# ---------- V-D3：ZIP 拒绝面 ----------


def test_zip_rejects_escape_and_symlink(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(InstallError, match="越界"):
        store.preview_zip(_zip({"../evil.md": "x"}), filename="bad.zip")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("release-checklist/SKILL.md", SKILL_MD)
        info = zipfile.ZipInfo("release-checklist/link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "../../outside")
    with pytest.raises(InstallError, match="链接"):
        store.preview_zip(buf.getvalue(), filename="link.zip")


def test_zip_rejects_duplicate_and_limits(tmp_path, monkeypatch):
    store = _store(tmp_path)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("release-checklist/SKILL.md", SKILL_MD)
        zf.writestr("release-checklist/references/a.md", "a")
        zf.writestr("release-checklist/references/a.md", "b")
    with pytest.raises(InstallError, match="重复条目"):
        store.preview_zip(buf.getvalue(), filename="dup.zip")

    monkeypatch.setattr("facta.skill_install.MAX_UNPACKED_BYTES", 10)
    with pytest.raises(InstallError, match="解包体积"):
        store.preview_zip(
            _zip({"release-checklist/SKILL.md": SKILL_MD, "release-checklist/a.md": "x" * 20}),
            filename="big.zip",
        )

    monkeypatch.setattr("facta.skill_install.MAX_ZIP_ENTRIES", 2)
    with pytest.raises(InstallError, match="条目数"):
        store.preview_zip(
            _zip({
                "release-checklist/SKILL.md": SKILL_MD,
                "release-checklist/a.md": "a",
                "release-checklist/b.md": "b",
            }),
            filename="many.zip",
        )


def test_zip_accepts_wrapper_dir_and_root(tmp_path):
    store = _store(tmp_path)
    wrapped = store.preview_zip(
        _zip({
            "release-checklist/SKILL.md": SKILL_MD,
            "release-checklist/references/checklist.md": "- 版本号\n",
        }),
        filename="wrapped.zip",
    )
    assert wrapped["name"] == "release-checklist"
    assert wrapped["compatible"] is True
    flat = store.preview_zip(_zip({"SKILL.md": SKILL_MD}), filename="flat.zip")
    assert flat["name"] == "release-checklist"


# ---------- V-D4/V-D5：预览快照 + 并发去重 ----------


def test_preview_drift_conflicts(tmp_path):
    store = _store(tmp_path)
    preview = store.preview_zip(sample_skill_zip(), filename="sample.zip")
    staged = store._previews[preview["preview_id"]]  # noqa: SLF001 - 测试构造漂移现场
    with (staged.staging_dir / "SKILL.md").open("a", encoding="utf-8") as fh:
        fh.write("\n漂移\n")
    with pytest.raises(PreviewConflict):
        store.install(preview["preview_id"], "enable")


def test_repeat_install_dedupes_and_survives_restart(tmp_path):
    store = _store(tmp_path)
    first = store.preview_zip(sample_skill_zip(), filename="a.zip")
    entry = store.install(first["preview_id"], "disable_only")
    assert entry["enabled"] is False
    second = store.preview_zip(sample_skill_zip(), filename="b.zip")
    again = store.install(second["preview_id"], "enable")
    assert again["already_installed"] is True
    assert again["id"] == entry["id"]
    assert again["enabled"] is True

    restarted = SkillInstallStore(tmp_path / "installed", tmp_path / "sources.json")
    assert restarted.get(entry["id"])["name"] == "release-checklist"
    assert restarted.get(entry["id"])["available"] is True


def test_install_requires_known_preview(tmp_path):
    with pytest.raises(PreviewConflict):
        _store(tmp_path).install("sha256:missing", "enable")


def test_install_failure_keeps_preview_for_retry(tmp_path, monkeypatch):
    """登记落盘失败时内容退回暂存，预览仍可重试（Spec D「安装失败可重试」）。"""
    store = _store(tmp_path)
    preview = store.preview_zip(sample_skill_zip(), filename="s.zip")
    original = store._save_registry  # noqa: SLF001 - 测试注入一次落盘失败
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk full")
        original()

    monkeypatch.setattr(store, "_save_registry", flaky)
    with pytest.raises(OSError):
        store.install(preview["preview_id"], "enable")
    entry = store.install(preview["preview_id"], "enable")
    assert entry["enabled"] is True and entry["already_installed"] is False


# ---------- V-D2：第三方权限边界 ----------


def test_third_party_registry_is_narrow_and_reads_resources(tmp_path):
    skill_dir = tmp_path / "skill"
    (skill_dir / "references").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    (skill_dir / "references" / "checklist.md").write_text("- 版本号\n", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()

    reg = build_third_party_skill_registry(
        ToolContext(notes_dir=tmp_path / "notes"),
        AuditLog(tmp_path / "audit"),
        repo,
        skill_dir,
    )
    assert set(reg.names()) == SKILL_THIRD_PARTY_TOOLS
    for forbidden in ("write_file", "run_command", "read_notes", "search_notes", "fetch_web"):
        assert forbidden not in reg.names()

    result = reg.execute("read_skill_resource", json.dumps({"path": "references/checklist.md"}))
    assert "版本号" in result
    escaped = reg.execute("read_skill_resource", json.dumps({"path": "../SKILL.md"}))
    assert "越界" in escaped or "拒绝" in escaped


def test_allowed_tools_never_grant_permissions(tmp_path):
    md = SKILL_MD.replace(
        "---\n\n", "allowed-tools:\n  - write_file\n  - run_command\n---\n\n", 1
    )
    d = tmp_path / "danger"
    d.mkdir()
    (d / "SKILL.md").write_text(md, encoding="utf-8")
    parsed = parse_skill_dir(tmp_path)
    assert parsed.compatible is False
    assert "未授予" in parsed.compatibility_reason

    store = _store(tmp_path)
    preview = store.preview_zip(_zip({"danger/SKILL.md": md}), filename="danger.zip")
    assert preview["compatible"] is False
    entry = store.install(preview["preview_id"], "disable_only")
    assert entry["enabled"] is False


# ---------- V-D7：任务版本固定 / 停用阻塞 ----------


def test_installed_skill_block_reason(tmp_path):
    store = _store(tmp_path)
    preview = store.preview_zip(sample_skill_zip(), filename="s.zip")
    entry = store.install(preview["preview_id"], "enable")
    from facta.skills import SkillSpec
    ctx = AppContext(
        provider="mock", ledger=None, embedder=None, llm=ScriptedLLM([]),
        internal_llm=ScriptedLLM([]), kb=None,
        store=SessionStore(tmp_path / "sessions"),
        build_agent=lambda s, r=None: Agent(name="t", system_prompt="s", registry=ToolRegistry()),
        todos=TodoStore(tmp_path / "todos.json"), skills={"native": SkillSpec(name="native", system_prompt="s")},
        skill_install=store,
    )
    task = Task(task_id="t1", goal="g", skill=entry["id"], skill_version=entry["version"])
    assert _installed_skill_block_reason(ctx, task) is None

    store.set_enabled(entry["id"], False)
    assert "停用" in (_installed_skill_block_reason(ctx, task) or "")
    store.set_enabled(entry["id"], True)
    task.skill_version = "outdated"
    assert "版本已变化" in (_installed_skill_block_reason(ctx, task) or "")

    store.delete(entry["id"])
    assert "卸载" in (_installed_skill_block_reason(ctx, task) or "")
    assert _installed_skill_block_reason(ctx, Task(task_id="t2", goal="g", skill="native")) is None


def test_agent_for_mode_routes_installed_skill(tmp_path):
    store = _store(tmp_path)
    preview = store.preview_zip(sample_skill_zip(), filename="s.zip")
    entry = store.install(preview["preview_id"], "enable")
    calls: list[str] = []

    def installed_factory(session, install_id, repo_root):
        calls.append(install_id)
        return Agent(name="installed", system_prompt="s", registry=ToolRegistry())

    ctx = AppContext(
        provider="mock", ledger=None, embedder=None, llm=ScriptedLLM([]),
        internal_llm=ScriptedLLM([]), kb=None,
        store=SessionStore(tmp_path / "sessions"),
        build_agent=lambda s, r=None: Agent(name="t", system_prompt="s", registry=ToolRegistry()),
        todos=TodoStore(tmp_path / "todos.json"), skills={}, skill_install=store,
        build_installed_skill_agent=installed_factory,
    )
    agent = _agent_for_mode(ctx, Session(), entry["id"], None)
    assert agent.name == "installed"
    assert calls == [entry["id"]]


# ---------- V-D9：HTTP 面与变更端点安全 ----------


def test_http_install_lifecycle_and_origin_guard(tmp_path, monkeypatch):
    monkeypatch.setattr("facta.server.app._maybe_start_queued", lambda *a, **k: None)
    store = _store(tmp_path)
    client = _client(tmp_path, store)

    preview = client.post(
        "/api/skills/upload",
        content=sample_skill_zip(),
        headers={"content-type": "application/zip", "x-filename": "sample.zip"},
    ).json()
    assert preview["compatible"] is True and preview["preview_id"]

    entry = client.post(
        "/api/skills/install", json={"preview_id": preview["preview_id"], "mode": "enable"}
    ).json()
    assert entry["enabled"] is True
    catalog = client.get("/api/skills/catalog").json()
    assert [s["id"] for s in catalog["skills"] if s["kind"] == "installed"] == [entry["id"]]
    assert catalog["workspace"]

    task = client.post(
        "/api/tasks", json={"goal": "检查发布说明", "skill": entry["id"]}
    )
    assert task.status_code == 202
    view = next(t for t in client.get("/api/tasks").json() if t["task_id"] == task.json()["task_id"])
    assert (view["skill_name"], view["skill_version"]) == ("release-checklist", entry["version"])

    assert client.post(f"/api/skills/{entry['id']}/disable").json()["enabled"] is False
    blocked = client.post("/api/tasks", json={"goal": "g", "skill": entry["id"]})
    assert blocked.status_code == 422
    assert client.post(f"/api/skills/{entry['id']}/enable").json()["enabled"] is True

    evil = client.post(
        f"/api/skills/{entry['id']}/disable", headers={"origin": "https://evil.example"}
    )
    assert evil.status_code == 403


def test_http_upload_bad_zip_is_actionable(tmp_path):
    """坏 ZIP 的 400 文案要说清下一步，而不是只报「不是有效的 ZIP」。"""
    client = _client(tmp_path, _store(tmp_path))
    resp = client.post(
        "/api/skills/upload",
        content=b"not a zip",
        headers={"content-type": "application/zip", "x-filename": "broken.zip"},
    )
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "不是有效的 ZIP 文件" in detail and "重新选择" in detail


def test_http_install_unwritable_data_dir_is_actionable(tmp_path, monkeypatch):
    """数据目录不可写（OSError）→ 503 + 可行动文案，不再暴露 500/Internal Server Error。"""
    store = _store(tmp_path)
    client = _client(tmp_path, store)

    def deny(*_args, **_kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(store, "install", deny)
    resp = client.post(
        "/api/skills/install", json={"preview_id": "whatever", "mode": "enable"}
    )
    assert resp.status_code == 503
    detail = resp.json()["detail"]
    assert "技能数据目录不可写" in detail
    assert "权限" in detail and "--data-dir" in detail


def test_http_uninstall_without_tasks(tmp_path, monkeypatch):
    monkeypatch.setattr("facta.server.app._maybe_start_queued", lambda *a, **k: None)
    store = _store(tmp_path)
    client = _client(tmp_path, store)
    preview = client.post(
        "/api/skills/upload", content=sample_skill_zip(),
        headers={"content-type": "application/zip", "x-filename": "sample.zip"},
    ).json()
    entry = client.post(
        "/api/skills/install", json={"preview_id": preview["preview_id"], "mode": "enable"}
    ).json()
    assert client.delete(f"/api/skills/{entry['id']}").status_code == 200
    assert client.get("/api/skills/catalog").json()["skills"] == []


def test_uninstall_with_running_task_conflicts(tmp_path, monkeypatch):
    monkeypatch.setattr("facta.server.app._maybe_start_queued", lambda *a, **k: None)
    store = _store(tmp_path)
    client = _client(tmp_path, store)
    preview = client.post(
        "/api/skills/upload", content=sample_skill_zip(),
        headers={"content-type": "application/zip", "x-filename": "sample.zip"},
    ).json()
    entry = client.post(
        "/api/skills/install", json={"preview_id": preview["preview_id"], "mode": "enable"}
    ).json()
    task = client.post("/api/tasks", json={"goal": "g", "skill": entry["id"]}).json()
    resp = client.delete(f"/api/skills/{entry['id']}")
    assert resp.status_code == 409
    assert task["task_id"] in resp.json()["detail"]["task_ids"]


def test_curated_market_and_sources(tmp_path):
    store = _store(tmp_path)
    market = store.market()
    assert market["external_url"].startswith("https://")
    assert any(item["verified"] for item in market["curated"])
    assert store.sources()[0]["id"] == "facta_curated"

    with pytest.raises(InstallError, match="尚未通过"):
        store.preview_curated("anthropics-pdf")

    preview = store.preview_curated("release-checklist")
    assert preview["name"] == "release-checklist"

    store.set_source_enabled("facta_curated", False)
    assert store.market()["curated"] == []
    with pytest.raises(InstallError, match="精选来源已停用"):
        store.preview_curated("release-checklist")
    store.set_source_enabled("facta_curated", True)

    added = store.add_source("https://github.com/acme/skills/tree/main/skill-a")
    assert store.sources()[-1]["id"] == added["id"]
    assert store.set_source_enabled(added["id"], False)["enabled"] is False
    with pytest.raises(InstallError, match="不可删除"):
        store.delete_source("facta_curated")
    store.delete_source(added["id"])
    assert all(item["id"] != added["id"] for item in store.sources())


# ---------- V-D8：远程来源 ----------


def test_parse_remote_url_variants():
    assert parse_remote_url("https://github.com/acme/skills/tree/main/skill-a").repo == "acme/skills"
    assert parse_remote_url("https://github.com/acme/skills/tree/main/skill-a").path == "skill-a"
    assert parse_remote_url("https://skills.sh/acme/skills/skill-a").repo == "acme/skills"
    with pytest.raises(InstallError):
        parse_remote_url("https://example.com/acme/skills")
    with pytest.raises(InstallError, match="文件链接"):
        parse_remote_url("https://github.com/acme/skills/blob/main/x/SKILL.md")
    with pytest.raises(InstallError, match="不合法路径"):
        parse_remote_url("https://github.com/acme/skills/tree/main/../evil")


def _tarball(files: dict[str, str], repo: str, commit: str) -> bytes:
    buf = io.BytesIO()
    root = repo.rsplit("/", maxsplit=1)[-1]
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, content in files.items():
            data = content.encode("utf-8")
            info = tarfile.TarInfo(f"{root}-{commit}/{name}")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_remote_preview_candidates_and_selection(tmp_path, monkeypatch):
    repo, commit = "acme/skills", "a" * 40
    tarball = _tarball({
        "skills/one/SKILL.md": SKILL_MD.replace("release-checklist", "one"),
        "skills/two/SKILL.md": SKILL_MD.replace("release-checklist", "two"),
    }, repo, commit)
    monkeypatch.setattr("facta.skill_install._resolve_commit", lambda r, ref: commit)
    monkeypatch.setattr("facta.skill_install._http_get", lambda url, limit=0: tarball)

    store = _store(tmp_path)
    preview = store.preview_remote("https://github.com/acme/skills/tree/main/skills")
    assert {c["path"] for c in preview["candidates"]} == {"skills/one", "skills/two"}

    selected = store.preview_remote(
        "https://github.com/acme/skills/tree/main/skills", path="skills/one"
    )
    assert selected["name"] == "one"
    assert selected["source"]["commit"] == commit
    assert selected["source"]["path"] == "skills/one"


def test_skill_preview_skills_sh_nested_dir_resolves_unique_match(tmp_path, monkeypatch):
    """外评 §17.2 L637：skills.sh 条目把技能名当根目录 → 在固定提交内检索。

    唯一匹配直接预览；不额外请求 skills.sh，仍只读 GitHub 固定提交。
    """
    repo, commit = "acme/skills", "b" * 40
    tarball = _tarball({
        ".claude-plugin/marketplace.json": "{}",
        "skills/skill-a/SKILL.md": SKILL_MD.replace("release-checklist", "skill-a"),
    }, repo, commit)
    monkeypatch.setattr("facta.skill_install._resolve_commit", lambda r, ref: commit)
    monkeypatch.setattr("facta.skill_install._http_get", lambda url, limit=0: tarball)

    preview = _store(tmp_path).preview_remote("https://skills.sh/acme/skills/skill-a")
    assert preview["name"] == "skill-a"
    assert preview["source"]["path"] == "skills/skill-a"
    assert preview["source"]["commit"] == commit
    assert preview["compatible"] is True


def test_skill_preview_skills_sh_ambiguous_name_returns_candidates(tmp_path, monkeypatch):
    repo, commit = "acme/skills", "c" * 40
    tarball = _tarball({
        "one/skill-a/SKILL.md": SKILL_MD.replace("release-checklist", "skill-a"),
        "two/skill-a/SKILL.md": SKILL_MD.replace("release-checklist", "skill-a"),
    }, repo, commit)
    monkeypatch.setattr("facta.skill_install._resolve_commit", lambda r, ref: commit)
    monkeypatch.setattr("facta.skill_install._http_get", lambda url, limit=0: tarball)

    preview = _store(tmp_path).preview_remote("https://skills.sh/acme/skills/skill-a")
    assert {item["path"] for item in preview["candidates"]} == {"one/skill-a", "two/skill-a"}


def test_skill_preview_skills_sh_zero_match_is_actionable(tmp_path, monkeypatch):
    repo, commit = "acme/skills", "d" * 40
    tarball = _tarball({
        "skills/other/SKILL.md": SKILL_MD.replace("release-checklist", "other"),
    }, repo, commit)
    monkeypatch.setattr("facta.skill_install._resolve_commit", lambda r, ref: commit)
    monkeypatch.setattr("facta.skill_install._http_get", lambda url, limit=0: tarball)

    with pytest.raises(InstallError, match="没有找到「skill-a」技能目录") as excinfo:
        _store(tmp_path).preview_remote("https://skills.sh/acme/skills/skill-a")
    assert "GitHub 链接" in str(excinfo.value)


def test_http_preview_skills_sh_returns_preview(tmp_path, monkeypatch):
    repo, commit = "acme/skills", "e" * 40
    tarball = _tarball({
        "skills/skill-a/SKILL.md": SKILL_MD.replace("release-checklist", "skill-a"),
    }, repo, commit)
    monkeypatch.setattr("facta.server.app._maybe_start_queued", lambda *a, **k: None)
    monkeypatch.setattr("facta.skill_install._resolve_commit", lambda r, ref: commit)
    monkeypatch.setattr("facta.skill_install._http_get", lambda url, limit=0: tarball)
    client = _client(tmp_path, _store(tmp_path))

    resp = client.post(
        "/api/skills/preview",
        json={"source": {"kind": "github", "url": "https://skills.sh/acme/skills/skill-a"}},
    )
    assert resp.status_code == 200
    assert resp.json()["source"]["path"] == "skills/skill-a"


def test_remote_preview_rejects_non_remote_host():
    store = SkillInstallStore(Path(tempfile.mkdtemp()) / "installed", Path(tempfile.mkdtemp()) / "s.json")
    with pytest.raises(InstallError):
        store.preview_remote("https://example.com/a/b/tree/main/skill")


def test_remote_offline_is_actionable(monkeypatch):
    """目录服务离线 → 可读的 400 文案，而不是 500。"""
    def offline(*_args, **_kwargs):
        raise OSError("network down")

    monkeypatch.setattr("facta.skill_install.urlopen", offline)
    with pytest.raises(InstallError, match="网络不可用"):
        _http_get("https://api.github.com/repos/a/b/commits/main")


def test_http_market_preview_and_sources(tmp_path):
    store = _store(tmp_path)
    client = _client(tmp_path, store)

    market = client.get("/api/skills/market").json()
    assert market["external_url"] == "https://skills.sh"
    assert market["limits"]["zip_bytes"] > 0
    assert any(item["verified"] for item in market["curated"])

    preview = client.post(
        "/api/skills/preview", json={"source": {"kind": "curated", "id": "release-checklist"}}
    )
    assert preview.status_code == 200
    assert preview.json()["name"] == "release-checklist"

    rejected = client.post(
        "/api/skills/preview", json={"source": {"kind": "curated", "id": "anthropics-pdf"}}
    )
    assert rejected.status_code == 400
    assert "尚未通过" in rejected.json()["detail"]

    added = client.post(
        "/api/skills/sources", json={"url": "https://github.com/acme/skills"}
    ).json()
    assert any(item["id"] == added["id"] for item in client.get("/api/skills/sources").json()["sources"])
    assert client.post(
        "/api/skills/sources", json={"id": added["id"], "enabled": False}
    ).json()["enabled"] is False
    assert client.delete(f"/api/skills/sources/{added['id']}").status_code == 200
    assert client.delete("/api/skills/sources/facta_curated").status_code == 400


def test_install_delete_keeps_task_history(tmp_path):
    store = _store(tmp_path)
    preview = store.preview_zip(sample_skill_zip(), filename="s.zip")
    entry = store.install(preview["preview_id"], "enable")
    task = Task(
        task_id="t1", goal="g", skill=entry["id"],
        skill_name=entry["name"], skill_source=entry["source"]["label"],
        skill_version=entry["version"],
    )
    store.delete(entry["id"])
    assert store.get(entry["id"]) is None
    assert (task.skill_name, task.skill_source, task.skill_version) == (
        "release-checklist", "本地 ZIP", entry["version"],
    )
