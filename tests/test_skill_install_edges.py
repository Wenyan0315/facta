"""技能安装的错误分支与来源/远端边界（P0 核心路径的补盲）。"""

import io
import json
import tarfile
from pathlib import Path

import pytest

from facta import skill_install as si
from facta.skill_install import (
    InstallError,
    PreviewConflict,
    SkillInstallStore,
    parse_remote_url,
    parse_skill_dir,
    sample_skill_zip,
)


def _write_skill(root: Path, text: str, name: str = "SKILL.md") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    path.write_text(text, encoding="utf-8")
    return path


def _md(name: str = "demo-skill", body: str = "正文", extra: str = "") -> str:
    return f"---\nname: {name}\ndescription: 测试技能\n{extra}---\n\n{body}\n"


def _store(tmp_path: Path) -> SkillInstallStore:
    return SkillInstallStore(root=tmp_path / "installed", sources_path=tmp_path / "sources.json")


# ---------------------------------------------------------------- 解析分支


def test_frontmatter_error_variants(tmp_path):
    with pytest.raises(InstallError, match="首行"):
        parse_skill_dir(_write_skill(tmp_path / "a", "name: x\n").parent)
    with pytest.raises(InstallError, match="未闭合"):
        parse_skill_dir(_write_skill(tmp_path / "b", "---\nname: x\n").parent)
    with pytest.raises(InstallError, match="无法解析"):
        parse_skill_dir(_write_skill(tmp_path / "c", "---\nname: x\nbroken\n---\n正文\n").parent)
    with pytest.raises(InstallError, match="键为空"):
        parse_skill_dir(_write_skill(tmp_path / "d", "---\nname: x\n: v\n---\n正文\n").parent)


def test_frontmatter_lists_and_brackets(tmp_path):
    text = _md(extra="allowed-tools:\n  - read_file\n  - write_file\n")
    parsed = parse_skill_dir(_write_skill(tmp_path / "list", text).parent)
    assert parsed.requested_tools == ("read_file", "write_file")
    assert "write_file" in parsed.compatibility_reason

    text = _md(extra="allowed-tools: [read_file, list_dir]\ndependencies: dep-a, dep-b\n")
    parsed = parse_skill_dir(_write_skill(tmp_path / "bracket", text).parent)
    assert parsed.requested_tools == ("read_file", "list_dir")
    assert parsed.dependencies == ("dep-a", "dep-b")
    assert "dep-a" in parsed.compatibility_reason


def test_frontmatter_block_scalars(tmp_path):
    """外评 §17.2 L638：合法的 YAML 块标量不能被判成「行无法解析」。"""
    folded = _write_skill(
        tmp_path / "folded",
        "---\nname: demo-skill\ndescription: >\n  检查发布说明是否与代码一致，\n  # 这一行是正文不是注释\n  并给出可复核的清单。\n---\n\n正文\n",
    ).parent
    assert (
        parse_skill_dir(folded).description
        == "检查发布说明是否与代码一致， # 这一行是正文不是注释 并给出可复核的清单。"
    )

    literal = _write_skill(
        tmp_path / "literal",
        "---\nname: demo-skill\ndescription: |\n  第一行\n  第二行\n---\n\n正文\n",
    ).parent
    assert parse_skill_dir(literal).description == "第一行\n第二行"

    chomped = _write_skill(
        tmp_path / "chomped",
        "---\nname: demo-skill\ndescription: >-\n  折叠后不留尾换行\n\n  第二段\n---\n\n正文\n",
    ).parent
    assert parse_skill_dir(chomped).description == "折叠后不留尾换行\n第二段"


def test_frontmatter_block_scalar_empty_is_missing_description(tmp_path):
    root = _write_skill(tmp_path / "empty-block", "---\nname: demo-skill\ndescription: >\n---\n正文\n").parent
    with pytest.raises(InstallError, match="缺少 description"):
        parse_skill_dir(root)


def test_as_list_direct():
    assert si._as_list(None) == []
    assert si._as_list("") == []
    assert si._as_list([" a ", "", "b"]) == ["a", "b"]
    assert si._as_list("a, b") == ["a", "b"]
    assert si._as_list("[a, b]") == ["a", "b"]


def test_find_skill_root_errors(tmp_path):
    multi = tmp_path / "multi"
    _write_skill(multi / "a", _md("a"))
    _write_skill(multi / "b", _md("b"))
    with pytest.raises(InstallError, match="多个技能目录"):
        parse_skill_dir(multi)
    (tmp_path / "empty").mkdir()
    with pytest.raises(InstallError, match="未找到 SKILL.md"):
        parse_skill_dir(tmp_path / "empty")


def test_validate_meta_errors(tmp_path):
    cases = [
        ("---\ndescription: x\n---\n正文\n", "缺少 name"),
        ("---\nname: Bad_Name\ndescription: x\n---\n正文\n", "不合规"),
        ("---\nname: ok-name\n---\n正文\n", "缺少 description"),
        ("---\nname: ok-name\ndescription: " + "x" * 1025 + "\n---\n正文\n", "1024"),
    ]
    for index, (text, needle) in enumerate(cases):
        with pytest.raises(InstallError, match=needle):
            parse_skill_dir(_write_skill(tmp_path / f"case{index}", text).parent)


def test_discover_candidates_bad_frontmatter_falls_back(tmp_path):
    root = tmp_path / "repo"
    _write_skill(root / "good", _md("good-skill"))
    _write_skill(root / "bad", "not a frontmatter")
    items = si.discover_candidates(root)
    by_path = {item["path"]: item for item in items}
    assert by_path["good"]["name"] == "good-skill"
    assert by_path["bad"]["name"] == "bad"


def test_parse_skill_dir_limits(tmp_path, monkeypatch):
    root = tmp_path / "big"
    _write_skill(root, _md())
    monkeypatch.setattr(si, "MAX_SKILL_MD_BYTES", 5)
    with pytest.raises(InstallError, match="字节上限"):
        parse_skill_dir(root)


def test_parse_skill_dir_encoding(tmp_path):
    root = tmp_path / "bad-utf8"
    root.mkdir()
    (root / "SKILL.md").write_bytes(b"---\nname: x\ndescription: y\n---\n\xff")
    with pytest.raises(InstallError, match="UTF-8"):
        parse_skill_dir(root)


def test_scan_package_files_rejects_symlink(tmp_path):
    root = tmp_path / "linked"
    _write_skill(root, _md())
    (root / "link.md").symlink_to(root / "SKILL.md")
    with pytest.raises(InstallError, match="链接"):
        parse_skill_dir(root)


def test_scan_package_files_size_limit(tmp_path, monkeypatch):
    root = tmp_path / "huge"
    _write_skill(root, _md())
    (root / "refs").mkdir()
    (root / "refs" / "big.md").write_text("x" * 50, encoding="utf-8")
    monkeypatch.setattr(si, "MAX_UNPACKED_BYTES", 10)
    with pytest.raises(InstallError, match="解包体积"):
        parse_skill_dir(root)


def test_safe_rel_and_source_key():
    for value in ("", "a\\b", "/abs", "../x"):
        with pytest.raises(InstallError):
            si._safe_rel(value)
    assert si._safe_rel("./dir/file.md") == "dir/file.md"
    assert si._source_key({"kind": "curated", "id": "x"}) == "curated:x"
    assert si._source_key({"kind": "local"}) == "local:release-checklist"
    assert si._source_key({"kind": "github", "repo": "o/r", "commit": "c", "path": "p"}) == "github:o/r@c:p"
    assert si._source_key({}) == "zip:local"


# ---------------------------------------------------------------- 远端解析


@pytest.mark.parametrize(
    "url,needle",
    [
        ("", "请填写"),
        ("https://gitlab.com/o/r", "只支持"),
        ("https://github.com/o", "缺少仓库名"),
        ("https://github.com/o/r/../x", "不合法路径"),
        ("https://github.com/o/r/issues", "具体技能目录"),
        ("https://github.com/o/r/blob/main/x/SKILL.md", "文件链接"),
        ("https://github.com/o/r/tree", "缺少分支"),
        ("https://skills.sh/o", "无法唯一映射"),
        ("https://skills.sh/o/r/../x", "不合法路径"),
    ],
)
def test_parse_remote_url_errors(url, needle):
    with pytest.raises(InstallError, match=needle):
        parse_remote_url(url)


def test_parse_remote_url_shapes():
    assert parse_remote_url("https://github.com/o/r").path == ""
    assert parse_remote_url("https://github.com/o/r/tree/main/skills/foo").path == "skills/foo"
    # skills.sh 的第 3 段起是技能在仓库里的位置，不是 tar 前缀：解包后按它检索目录。
    sh = parse_remote_url("https://skills.sh/o/r/skills/foo")
    assert (sh.path, sh.search) == ("", "skills/foo")


class _FakeResp:
    def __init__(self, url: str, chunks: list[bytes]):
        self.url = url
        self.chunks = chunks

    def geturl(self) -> str:
        return self.url

    def read(self, _size: int) -> bytes:
        return self.chunks.pop(0) if self.chunks else b""

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        return None


def test_http_get_rejects_redirect_and_oversize(monkeypatch):
    monkeypatch.setattr(si, "urlopen", lambda req, timeout=0: _FakeResp("https://evil.example/x", []))
    with pytest.raises(InstallError, match="重定向"):
        si._http_get("https://api.github.com/x")

    monkeypatch.setattr(
        si, "urlopen", lambda req, timeout=0: _FakeResp("https://api.github.com/x", [b"abcd"])
    )
    with pytest.raises(InstallError, match="超过"):
        si._http_get("https://api.github.com/x", limit=3)

    def boom(req, timeout=0):
        raise OSError("down")

    monkeypatch.setattr(si, "urlopen", boom)
    with pytest.raises(InstallError, match="下载失败"):
        si._http_get("https://api.github.com/x")


def test_resolve_commit_rejects_bad_payload(monkeypatch):
    monkeypatch.setattr(si, "_http_get", lambda *a, **k: b"not-json")
    with pytest.raises(InstallError, match="固定提交"):
        si._resolve_commit("o/r", "main")

    monkeypatch.setattr(si, "_http_get", lambda *a, **k: json.dumps({"sha": "XYZ"}).encode())
    with pytest.raises(InstallError, match="不合法"):
        si._resolve_commit("o/r", "main")


def _tar(members: list[tuple[str, bytes, bytes]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data, kind in members:
            info = tarfile.TarInfo(name)
            info.type = kind
            if kind == tarfile.REGTYPE:
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            else:
                info.linkname = "x"
                tf.addfile(info)
    return buf.getvalue()


def test_extract_tar_subtree_boundaries(tmp_path, monkeypatch):
    prefix = "r-abc/"
    data = _tar([(prefix + "SKILL.md", b"ok", tarfile.REGTYPE)])
    target = tmp_path / "out"
    target.mkdir()
    si._extract_tar_subtree(data, "o/r", "abc", "", target)
    assert (target / "SKILL.md").read_bytes() == b"ok"

    with pytest.raises(InstallError, match="解压失败"):
        si._extract_tar_subtree(b"not-tar", "o/r", "abc", "", tmp_path / "x")

    link = _tar([(prefix + "link", b"", tarfile.SYMTYPE)])
    with pytest.raises(InstallError, match="链接"):
        si._extract_tar_subtree(link, "o/r", "abc", "", tmp_path / "y")

    escape = _tar([(prefix + "../evil", b"x", tarfile.REGTYPE)])
    with pytest.raises(InstallError, match="越界|不合法"):
        si._extract_tar_subtree(escape, "o/r", "abc", "", tmp_path / "z")

    monkeypatch.setattr(si, "MAX_UNPACKED_BYTES", 1)
    big = _tar([(prefix + "big", b"xx", tarfile.REGTYPE)])
    with pytest.raises(InstallError, match="字节上限"):
        si._extract_tar_subtree(big, "o/r", "abc", "", tmp_path / "w")


# ---------------------------------------------------------------- 安装/来源分支


def test_preview_curated_error_branches(tmp_path, monkeypatch):
    store = _store(tmp_path)
    with pytest.raises(InstallError, match="未通过"):
        store.preview_curated("anthropics-pdf")
    with pytest.raises(InstallError, match="未知"):
        store.preview_curated("nope")

    monkeypatch.setattr(si, "CURATED_SKILLS", (
        {"id": "weird", "verified": True, "source": {"kind": "ftp"}},
    ))
    with pytest.raises(InstallError, match="来源类型"):
        store.preview_curated("weird")

    store.set_source_enabled("facta_curated", False)
    with pytest.raises(InstallError, match="已停用"):
        store.preview_curated("release-checklist")


def test_register_preview_replaces_old_staging(tmp_path):
    store = _store(tmp_path)
    first = store.preview_zip(sample_skill_zip(), filename="a.zip")
    second = store.preview_zip(sample_skill_zip(), filename="b.zip")
    assert first["preview_id"] == second["preview_id"]


def test_install_error_branches(tmp_path, monkeypatch):
    store = _store(tmp_path)
    with pytest.raises(InstallError, match="mode"):
        store.install("x", "bad")
    with pytest.raises(PreviewConflict, match="预览已失效"):
        store.install("missing", "enable")
    with pytest.raises(InstallError, match="未知技能安装"):
        store.path("missing")
    with pytest.raises(InstallError, match="未知技能安装"):
        store.set_enabled("missing", True)
    with pytest.raises(InstallError, match="未知技能安装"):
        store.delete("missing")
    with pytest.raises(InstallError, match="未知技能安装"):
        store.spec("missing")

    preview = store.preview_zip(sample_skill_zip())
    staged = store._previews[preview["preview_id"]]
    (staged.staging_dir / "late.md").write_text("drift", encoding="utf-8")
    with pytest.raises(PreviewConflict, match="内容发生变化"):
        store.install(preview["preview_id"], "enable")


def test_install_re_enable_existing_entry(tmp_path):
    store = _store(tmp_path)
    preview = store.preview_zip(sample_skill_zip())
    entry = store.install(preview["preview_id"], "enable")
    store.set_enabled(entry["id"], False)

    again = store.preview_zip(sample_skill_zip())
    enabled = store.install(again["preview_id"], "enable")
    assert enabled["id"] == entry["id"]
    assert enabled["enabled"] is True
    assert enabled["already_installed"] is True


def test_install_registry_failure_rolls_back(tmp_path, monkeypatch):
    store = _store(tmp_path)
    preview = store.preview_zip(sample_skill_zip())

    def fail():
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save_registry", fail)
    with pytest.raises(OSError, match="disk full"):
        store.install(preview["preview_id"], "enable")
    assert store.catalog() == []


def test_sources_merge_and_errors(tmp_path):
    path = tmp_path / "sources.json"
    path.write_text("{bad", encoding="utf-8")
    store = SkillInstallStore(root=tmp_path / "installed", sources_path=path)
    assert [item["id"] for item in store.sources()][:3] == ["facta_curated", "skills_sh", "github"]

    path.write_text(json.dumps({"sources": [
        {"id": "gh_custom", "kind": "github", "url": "https://github.com/o/custom"},
        {"id": "bad", "kind": "curated"},
    ]}), encoding="utf-8")
    labels = {item["id"] for item in store.sources()}
    assert "gh_custom" in labels and "bad" not in labels

    item = store.add_source("https://github.com/o/r", "我的仓库")
    assert item["label"] == "我的仓库"
    with pytest.raises(InstallError, match="已存在"):
        store.add_source("https://github.com/o/r")
    with pytest.raises(InstallError, match="未知来源"):
        store.set_source_enabled("nope", True)
    with pytest.raises(InstallError, match="未知来源"):
        store.delete_source("nope")
    with pytest.raises(InstallError, match="内置来源不可删除"):
        store.delete_source("facta_curated")

    store.set_source_enabled(item["id"], False)
    store.set_source_enabled("github", False)
    with pytest.raises(InstallError, match="来源已停用"):
        store._assert_remote_source_enabled("https://github.com/o/r", "o/r")
    store.set_source_enabled("github", True)
    with pytest.raises(InstallError, match="仓库来源已停用"):
        store._assert_remote_source_enabled("https://github.com/o/r", "o/r")
