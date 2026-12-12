"""文档里容易再漂的命令/路径钉子（不启动服务，毫秒级）。

对应 2026-12-08 的文档可执行性审计：安装命令、demo 命令、示例技能路径、
前端入口路径必须和代码/构建配置一致。改了这些地方就来改这里。
"""
import io
import re
import tomllib
import zipfile
from pathlib import Path

from facta import __version__
from facta.skill_install import SAMPLE_SKILL_ID, parse_skill_dir, sample_skill_zip

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
GETTING_STARTED = (ROOT / "docs/getting-started.md").read_text(encoding="utf-8")
CONFIGURATION = (ROOT / "docs/configuration.md").read_text(encoding="utf-8")


def test_wheel_filename_in_docs_matches_version():
    wheel = f"facta-{__version__}-py3-none-any.whl"
    assert wheel in GETTING_STARTED
    assert f'"dist/{wheel}[web]"' in GETTING_STARTED


def test_demo_commands_are_documented():
    for text in (README, GETTING_STARTED):
        assert "python -m facta demo" in text
        assert "facta demo" in text


def test_demo_sample_skills_exist():
    assert (ROOT / "src/facta/demo_data/skills/demo-guide.md").is_file()
    with zipfile.ZipFile(io.BytesIO(sample_skill_zip())) as zf:
        names = zf.namelist()
        assert f"{SAMPLE_SKILL_ID}/SKILL.md" in names
        assert f"{SAMPLE_SKILL_ID}/references/checklist.md" in names


def test_minimal_skill_example_is_installable(tmp_path):
    """README 里的最小技能包必须真能被解析器接受，不能是摆设。"""
    section = README.split("## 最小技能包 / Minimal Skill Package", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"```markdown\n(.*?)```", section, re.DOTALL)
    assert blocks, "README 最小技能包缺少 SKILL.md 示例"
    assert "name: hello-skill" in blocks[0], "README 最小技能包示例块抽取错位"
    skill_dir = tmp_path / "hello-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(blocks[0], encoding="utf-8")

    parsed = parse_skill_dir(skill_dir)
    assert parsed.name == "hello-skill"
    assert parsed.description
    assert parsed.body.strip()
    assert parsed.compatible
    # 端点路径才是照抄就会 404 的漂移点；命令细节留给脚本自身。
    assert "/api/skills/upload" in section
    assert "/api/skills/install" in section
    assert '"mode":"enable"' in section


def test_console_scripts_declared_in_pyproject():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = data["project"]["scripts"]
    assert scripts["facta"] == "facta.__main__:main"
    assert scripts["facta-server"] == "facta.server.__main__:main"


def test_frontend_entries_and_dev_paths_match_docs():
    vite = (ROOT / "frontend/vite.config.mjs").read_text(encoding="utf-8")
    assert 'base: "/fw/"' in vite
    for name in (
        "tasks", "skills", "memory", "graph", "notes",
        "mcp", "review", "brief", "projects",
    ):
        assert (ROOT / f"frontend/{name}.html").is_file()
        assert f'{name}: resolve(import.meta.dirname, "{name}.html")' in vite
    assert "http://localhost:5173/fw/tasks.html" in README


def test_wheel_install_path_matches_build_output():
    assert "pip install dist/facta-*.whl" in CONFIGURATION
    assert "pip install facta-*.whl" not in CONFIGURATION
