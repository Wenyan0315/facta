"""发布流程第一阶段的版本一致性检查（scripts/release_check.py）。

发布脚本的构建/测试阶段由 `release.sh <version> --dry-run` 人工排练；这里把
最容易漂移的版本口径钉成测试，避免「发布说明 2.1.0、代码还是 2.0.0」这类
到了 tag 前才发现的错位。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from release_check import check  # noqa: E402


def _make(
    root: Path,
    version: str = "2.1.0",
    init_version: str | None = None,
    vscode_version: str | None = None,
    notes: bool = True,
    notes_title: str | None = None,
) -> None:
    (root / "src" / "facta").mkdir(parents=True)
    (root / "src" / "facta" / "__init__.py").write_text(
        f'__version__ = "{init_version or version}"\n', encoding="utf-8")
    (root / "vscode").mkdir()
    (root / "vscode" / "package.json").write_text(
        json.dumps({"version": vscode_version or version}), encoding="utf-8")
    if notes:
        (root / "docs").mkdir()
        (root / "docs" / f"release-notes-{version}.md").write_text(
            f"# Facta {notes_title or version} 发布说明\n", encoding="utf-8")


def test_consistent_release_passes(tmp_path):
    _make(tmp_path)
    assert check(tmp_path, "2.1.0", ["v2.0.0"]) == []


def test_init_version_mismatch_is_reported(tmp_path):
    _make(tmp_path, init_version="2.0.0")
    errors = check(tmp_path, "2.1.0", ["v2.0.0"])
    assert any("__version__" in error and "2.0.0" in error for error in errors)


def test_vscode_version_mismatch_is_reported(tmp_path):
    _make(tmp_path, vscode_version="2.0.0")
    errors = check(tmp_path, "2.1.0", ["v2.0.0"])
    assert any("vscode/package.json" in error for error in errors)


def test_missing_release_notes_is_reported(tmp_path):
    _make(tmp_path, notes=False)
    assert any("缺发布说明" in error for error in check(tmp_path, "2.1.0", []))


def test_release_notes_title_must_name_version(tmp_path):
    _make(tmp_path, notes_title="2.0.0")
    assert any("发布说明标题" in error for error in check(tmp_path, "2.1.0", []))


def test_existing_tag_blocks_release(tmp_path):
    _make(tmp_path)
    assert any("已存在" in error for error in check(tmp_path, "2.1.0", ["v2.0.0", "v2.1.0"]))


def test_tag_without_v_prefix_is_reported(tmp_path):
    _make(tmp_path)
    assert any("缺 v 前缀" in error for error in check(tmp_path, "2.1.0", ["2.0.0"]))


def test_bad_version_format_is_reported(tmp_path):
    assert check(tmp_path, "v2.1.0", []) == ["版本号必须是 X.Y.Z（不带 v）：'v2.1.0'"]


def test_release_script_is_executable_and_dry_run_is_documented():
    script = ROOT / "scripts" / "release.sh"
    assert os.access(script, os.X_OK)
    subprocess.run(["bash", "-n", str(script)], check=True)
    text = script.read_text(encoding="utf-8")
    assert "--dry-run" in text
    assert "gh release create" in text
    assert "git tag -a" in text
