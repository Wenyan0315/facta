"""标准技能包（SKILL.md / ZIP / GitHub）的解析、预览与安装登记（Spec D）。

与原生技能（`data/skills/*.md`，skills.py）**完全分开**：原生加载规则不动；
这里只处理标准包，安装内容住 `paths.INSTALLED_SKILLS_DIR`，独立于原生技能
目录、目标项目与任务工作区。

边界（Spec D §2.1/§2.2）：
- 安装与运行都不执行包内任何东西；脚本只标「不兼容」，仍可仅安装停用。
- ZIP 先写临时目录，校验通过才提交；拒绝逃逸路径、链接、冲突条目、超限额。
- 预览标识绑定内容摘要；安装前重算，内容漂移必须重新预览（409）。
- 同一来源+内容并发提交只产生一条记录；服务重启后登记表继续可用。
- 远端来源只接受明确的 GitHub 目录（及 skills.sh 的 GitHub 条目映射），
  校验地址/重定向/响应大小，不做任意网络代理。
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import stat
import tarfile
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from facta.core.atomic import atomic_write_json
from facta.paths import INSTALLED_SKILLS_DIR, SKILL_SOURCES_PATH
from facta.skills import AUTH_READONLY, SKILL_THIRD_PARTY_TOOLS, SkillSpec

logger = logging.getLogger(__name__)

SKILL_FILENAME = "SKILL.md"

# Spec D §2.2 / Spec C：限额先给常量，按实测再调；上传控件旁展示同一份数值。
MAX_ZIP_BYTES = 2 * 1024 * 1024
MAX_UNPACKED_BYTES = 20 * 1024 * 1024
MAX_ZIP_ENTRIES = 200
MAX_SKILL_MD_BYTES = 512 * 1024
MAX_REMOTE_BYTES = 8 * 1024 * 1024

# 首版不执行的扩展名：包内出现即标不兼容（可仅安装停用）。
SCRIPT_SUFFIXES = frozenset({
    ".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".cjs", ".ts", ".rb",
    ".pl", ".php", ".ps1", ".bat", ".cmd", ".exe", ".dll", ".so", ".dylib",
})

# allowed-tools 声明只要落在这张表外，就按「需要本机未提供的权限」处理。
_PERMISSION_HINTS = frozenset({
    "write_file", "write_note", "run_command", "terminal", "shell", "bash",
    "fetch_web", "web_search", "http", "mcp", "browser", "memory", "notes",
})

# skills.sh 首版只做「可唯一映射到 GitHub 仓库目录」的条目。
_REMOTE_HOSTS = frozenset({"github.com", "www.github.com", "skills.sh", "www.skills.sh"})
# 下载链路会经过 GitHub API / codeload；用户输入仍只允许上面的公开页面域名。
_FETCH_HOSTS = _REMOTE_HOSTS | {"api.github.com", "codeload.github.com"} | frozenset({
    "raw.githubusercontent.com",
    "objects.githubusercontent.com",
})
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

SAMPLE_SKILL_ID = "release-checklist"
_SAMPLE_SKILL_MD = """---
name: release-checklist
description: 检查发布说明中的遗漏，对照随包参考资料给出可执行的修改建议。
license: MIT
compatibility: Facta 只读任务（项目只读 + 技能资源读取）
---

你是发布说明检查技能。用户会给出待检查的发布说明或仓库片段。

工作方式：
1. 先用 read_skill_resource 读取 `references/checklist.md`，把清单当作检查依据。
2. 再用 read_file / search_code / list_dir 查看用户指定的项目资料。
3. 按清单逐项给出结论：通过、缺失或待验证；每条结论附文件与行号或资料出处。
4. 只评审，不修改文件。

如果资料不足，明确列出需要补充什么，不要编造已经检查过的证据。
"""

_SAMPLE_CHECKLIST = """# 发布说明检查清单

- [ ] 版本号与发布日期是否写明
- [ ] 破坏性变更是否单列并给出迁移指引
- [ ] 新增配置项是否有示例与默认值
- [ ] 已知问题与回滚方式是否说明
- [ ] 每条结论是否能指回原文或代码位置
"""

# Facta 精选：只有通过真实任务验收的条目才可安装；未验证条目只做发现展示。
CURATED_SKILLS: tuple[dict[str, Any], ...] = (
    {
        "id": SAMPLE_SKILL_ID,
        "name": "发布说明检查",
        "description": "检查发布说明中的遗漏，对照 references/checklist.md 给出修改建议。",
        "source": {"kind": "local", "label": "Facta 精选 · 随包示例"},
        "license": "MIT",
        "verified": True,
        "task_evidence": "随包示例 ZIP 的只读任务验收（tests/test_skill_install.py）。",
    },
    {
        "id": "anthropics-pdf",
        "name": "PDF 处理（社区）",
        "description": "来自 anthropics/skills 的 PDF 技能目录，需联网解析；首版只做发现入口。",
        "source": {
            "kind": "github",
            "url": "https://github.com/anthropics/skills/tree/main/skills/pdf",
            "label": "GitHub · anthropics/skills",
        },
        "license": "见仓库",
        "verified": False,
        "task_evidence": "",
    },
    {
        "id": "anthropics-docx",
        "name": "Word 文档（社区）",
        "description": "来自 anthropics/skills 的 docx 技能目录，需联网解析；首版只做发现入口。",
        "source": {
            "kind": "github",
            "url": "https://github.com/anthropics/skills/tree/main/skills/docx",
            "label": "GitHub · anthropics/skills",
        },
        "license": "见仓库",
        "verified": False,
        "task_evidence": "",
    },
)

DEFAULT_SOURCES: tuple[dict[str, Any], ...] = (
    {
        "id": "facta_curated",
        "kind": "curated",
        "label": "Facta 精选",
        "enabled": True,
        "builtin": True,
    },
    {
        "id": "skills_sh",
        "kind": "skills_sh",
        "label": "skills.sh（外部浏览）",
        "url": "https://skills.sh",
        "enabled": True,
        "builtin": True,
    },
    {
        "id": "github",
        "kind": "github",
        "label": "GitHub 公开仓库",
        "enabled": True,
        "builtin": True,
    },
)


class InstallError(ValueError):
    """可修正的安装/预览错误（端点映射 400）。"""


class PreviewConflict(InstallError):
    """预览标识与当前内容不符（端点映射 409，要求重新预览）。"""


class SkillInUse(InstallError):
    """卸载时仍有非终态任务引用（端点映射 409 + 任务清单）。"""

    def __init__(self, message: str, task_ids: list[str]) -> None:
        super().__init__(message)
        self.task_ids = task_ids


@dataclass(frozen=True)
class SkillFileInfo:
    path: str
    size: int

    def as_dict(self) -> dict[str, Any]:
        return {"path": self.path, "size": self.size}


@dataclass(frozen=True)
class ParsedSkill:
    """标准技能目录的解析产物（预览与运行时共用）。"""

    root: Path
    name: str
    description: str
    body: str
    metadata: dict[str, Any]
    files: tuple[SkillFileInfo, ...]
    resources: tuple[str, ...]
    dependencies: tuple[str, ...]
    compatibility_reason: str
    requested_tools: tuple[str, ...]

    @property
    def compatible(self) -> bool:
        return not self.compatibility_reason

    def to_spec(self) -> SkillSpec:
        """转成运行时 SkillSpec：正文=SKILL.md 正文，档位固定只读。"""
        return SkillSpec(
            name=self.name,
            system_prompt=self.body,
            authorization=AUTH_READONLY,
        )

    def as_preview(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "files": [f.as_dict() for f in self.files],
            "resources": list(self.resources),
            "dependencies": list(self.dependencies),
            "permissions": _permission_labels(),
            "requested_tools": list(self.requested_tools),
            "compatible": self.compatible,
            "compatibility_reason": self.compatibility_reason,
            "skill_md": _read_skill_md(self.root),
        }


@dataclass
class _Staged:
    preview_id: str
    digest: str
    staging_dir: Path
    cleanup_root: Path
    parsed: ParsedSkill
    source: dict[str, Any]
    source_key: str
    created_at: float = field(default_factory=time.time)


def _permission_labels() -> list[str]:
    return [
        "目标项目只读（read_file / search_code / list_dir）",
        "技能资源读取（read_skill_resource）",
    ]


def _source_key(source: dict[str, Any]) -> str:
    kind = str(source.get("kind", ""))
    if kind == "github":
        return f"github:{source.get('repo', '')}@{source.get('commit', '')}:{source.get('path', '')}"
    if kind == "local":
        return f"local:{source.get('id', SAMPLE_SKILL_ID)}"
    if kind == "curated":
        return f"curated:{source.get('id', '')}"
    return "zip:local"


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


_BLOCK_STYLES = (">", "|", ">-", "|-", ">+", "|+")


def _block_scalar(lines: list[str], style: str) -> str:
    """YAML 块标量：`>` 折叠（单换行变空格、空行变换行），`|` 保留换行。"""
    indent = min(len(raw) - len(raw.lstrip()) for raw in lines if raw.strip())
    body = [raw[indent:] if raw.strip() else "" for raw in lines]
    if style.startswith(">"):
        folded: list[str] = []
        for line in body:
            if line.strip():
                if folded and folded[-1] not in ("", "\n"):
                    folded.append(" ")
                folded.append(line.strip())
            else:
                folded.append("\n")
        text = "".join(folded)
    else:
        text = "\n".join(body)
    return text if style.endswith("+") else text.rstrip("\n")


def _frontmatter_end(lines: list[str]) -> int:
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return index
    raise InstallError("SKILL.md 的 YAML frontmatter 未闭合（缺少结束 ---）")


def _append_list_item(meta: dict[str, Any], key: str, raw: str) -> None:
    item = raw.strip()
    if item.startswith("-"):
        item = item[1:].strip()
    if not item:
        return
    existing = meta.get(key)
    if not isinstance(existing, list):
        existing = []
    existing.append(item)
    meta[key] = existing


def _apply_pair(
    raw: str, meta: dict[str, Any], blocks: dict[str, tuple[str, list[str]]]
) -> str | None:
    """`key: value` 行 → 写入 meta/blocks 并返回新的 current_key。"""
    if ":" not in raw:
        raise InstallError(f"SKILL.md frontmatter 行无法解析：{raw!r}")
    key, value = raw.split(":", 1)
    key, value = key.strip(), value.strip()
    if not key:
        raise InstallError(f"SKILL.md frontmatter 键为空：{raw!r}")
    if value in _BLOCK_STYLES:
        meta[key] = ""
        blocks[key] = (value, [])
        return key
    if value:
        meta[key] = _unquote(value)
        return None
    meta[key] = []
    return key


def _collect_frontmatter(lines: list[str]) -> tuple[dict[str, Any], dict[str, tuple[str, list[str]]]]:
    meta: dict[str, Any] = {}
    blocks: dict[str, tuple[str, list[str]]] = {}
    current_key: str | None = None
    for raw in lines:
        if current_key in blocks and raw[:1] in (" ", "\t"):
            blocks[current_key][1].append(raw)
            continue
        if not raw.strip():
            if current_key in blocks:
                blocks[current_key][1].append("")
            continue
        if raw.lstrip().startswith("#"):
            continue
        if raw.startswith(("  ", "\t")) and current_key is not None:
            _append_list_item(meta, current_key, raw)
            continue
        current_key = _apply_pair(raw, meta, blocks)
    return meta, blocks


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """最小 YAML frontmatter 解析（只服务 SKILL.md 的已知键，不引新依赖）。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise InstallError("SKILL.md 缺少 YAML frontmatter（首行应为 ---）")
    end = _frontmatter_end(lines)
    meta, blocks = _collect_frontmatter(lines[1:end])
    for key, (style, block_lines) in blocks.items():
        meta[key] = _block_scalar(block_lines, style) if block_lines else ""
    return meta, "\n".join(lines[end + 1:]).strip()


def _as_list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    text = str(value).strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    return [part.strip() for part in text.split(",") if part.strip()]


def _read_skill_md(root: Path) -> str:
    path = root / SKILL_FILENAME
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _find_skill_root(root: Path) -> Path:
    if (root / SKILL_FILENAME).is_file():
        return root
    candidates = [
        p for p in sorted(root.iterdir()) if p.is_dir() and (p / SKILL_FILENAME).is_file()
    ]
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        names = ", ".join(p.name for p in candidates)
        raise InstallError(
            f"包内发现多个技能目录（{names}）。请单独压缩目标技能目录，或从仓库链接里选择具体目录。"
        )
    raise InstallError("未找到 SKILL.md：ZIP 根目录或唯一的顶层技能目录里必须有 SKILL.md")


def discover_candidates(root: Path) -> list[dict[str, str]]:
    """列出包内候选技能目录（多技能仓库先选目录再预览）。"""
    found: list[dict[str, str]] = []
    for path in sorted(root.rglob(SKILL_FILENAME)):
        rel = path.parent.relative_to(root).as_posix()
        if rel == ".":
            rel = ""
        try:
            meta, _ = _parse_frontmatter(path.read_text(encoding="utf-8"))
            name = str(meta.get("name", "")).strip()
            desc = str(meta.get("description", "")).strip()
        except (InstallError, OSError):
            name, desc = "", ""
        found.append({"path": rel, "name": name or rel or "(根目录)", "description": desc})
    return found


def _validate_meta(meta: dict[str, Any]) -> tuple[str, str]:
    name = str(meta.get("name", "")).strip()
    if not name:
        raise InstallError("SKILL.md frontmatter 缺少 name")
    if not _NAME_RE.match(name):
        raise InstallError("技能名不合规：只允许小写字母、数字与连字符（1–64 字符）")
    description = str(meta.get("description", "")).strip()
    if not description:
        raise InstallError("SKILL.md frontmatter 缺少 description")
    if len(description) > 1024:
        raise InstallError("description 超过 1024 字符")
    return name, description


def _scan_package_files(skill_root: Path) -> tuple[list[SkillFileInfo], list[str], list[str]]:
    files: list[SkillFileInfo] = []
    resources: list[str] = []
    script_hits: list[str] = []
    total = 0
    for path in sorted(skill_root.rglob("*")):
        if path.is_symlink():
            raise InstallError(f"技能包不得包含链接：{path.relative_to(skill_root).as_posix()}")
        if not path.is_file():
            continue
        rel = path.relative_to(skill_root).as_posix()
        file_size = path.stat().st_size
        total += file_size
        if total > MAX_UNPACKED_BYTES:
            raise InstallError(f"技能包解包体积超过 {MAX_UNPACKED_BYTES} 字节上限")
        files.append(SkillFileInfo(path=rel, size=file_size))
        if rel != SKILL_FILENAME:
            resources.append(rel)
        if path.suffix.lower() in SCRIPT_SUFFIXES:
            script_hits.append(rel)
    return files, resources, script_hits


def _compatibility_reason(
    requested: tuple[str, ...], dependencies: tuple[str, ...], script_hits: list[str]
) -> str:
    reasons: list[str] = []
    if script_hits:
        reasons.append("包含包内脚本/可执行文件（首版不执行）：" + "、".join(script_hits))
    unsupported = [name for name in requested if name not in SKILL_THIRD_PARTY_TOOLS]
    if unsupported:
        reasons.append(
            "allowed-tools 声明了本机未授予的权限：" + "、".join(unsupported)
            + "（声明只作预览展示，不授予权限）"
        )
    if any(name.lower() in _PERMISSION_HINTS for name in requested):
        reasons.append("需要写/终端/联网/MCP 等第三方技能首版不提供的权限")
    if dependencies:
        reasons.append("声明了运行依赖：" + "、".join(dependencies))
    return "；".join(dict.fromkeys(reasons))


def parse_skill_dir(root: Path) -> ParsedSkill:
    """解析一个标准技能目录（frontmatter + 正文 + 伴随资源 + 兼容性判定）。"""
    root = root.resolve()
    skill_root = _find_skill_root(root)
    md_path = skill_root / SKILL_FILENAME
    try:
        size = md_path.stat().st_size
    except OSError as exc:
        raise InstallError(f"SKILL.md 不可读：{exc}") from exc
    if size > MAX_SKILL_MD_BYTES:
        raise InstallError(f"SKILL.md 超过 {MAX_SKILL_MD_BYTES} 字节上限")
    try:
        text = md_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise InstallError("SKILL.md 不是 UTF-8 文本") from None

    meta, body = _parse_frontmatter(text)
    name, description = _validate_meta(meta)
    if not body:
        raise InstallError("SKILL.md 缺少正文（frontmatter 之后的人设/工作说明）")

    files, resources, script_hits = _scan_package_files(skill_root)
    requested = tuple(_as_list(meta.get("allowed-tools") or meta.get("allowed_tools")))
    dependencies = tuple(_as_list(meta.get("dependencies") or meta.get("requires")))
    return ParsedSkill(
        root=skill_root,
        name=name,
        description=description,
        body=body,
        metadata=meta,
        files=tuple(files),
        resources=tuple(resources),
        dependencies=dependencies,
        compatibility_reason=_compatibility_reason(requested, dependencies, script_hits),
        requested_tools=requested,
    )


def _digest_dir(root: Path) -> str:
    """内容摘要：相对路径 + 字节，排序后哈希（与包装层级无关）。"""
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return "sha256:" + digest.hexdigest()


def _short_version(digest: str) -> str:
    return digest.split(":", 1)[-1][:12]


def sample_skill_zip() -> bytes:
    """随包可下载的验证样例：release-checklist/SKILL.md + references/checklist.md。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{SAMPLE_SKILL_ID}/{SKILL_FILENAME}", _SAMPLE_SKILL_MD)
        zf.writestr(f"{SAMPLE_SKILL_ID}/references/checklist.md", _SAMPLE_CHECKLIST)
    return buf.getvalue()


def _safe_rel(name: str) -> str:
    """ZIP/tar 条目名 → 安全相对路径；越界/绝对/反斜杠一律拒绝。"""
    if not name or "\\" in name:
        raise InstallError(f"包内路径不合法：{name!r}")
    pure = Path(name)
    if pure.is_absolute() or any(part in ("..", "") for part in pure.parts):
        raise InstallError(f"包内路径越界：{name!r}")
    safe = pure.as_posix().lstrip("./")
    if not safe:
        raise InstallError(f"包内路径不合法：{name!r}")
    return safe


def _limits() -> dict[str, int]:
    return {
        "zip_bytes": MAX_ZIP_BYTES,
        "unpacked_bytes": MAX_UNPACKED_BYTES,
        "entries": MAX_ZIP_ENTRIES,
        "skill_md_bytes": MAX_SKILL_MD_BYTES,
    }


def _market() -> dict[str, Any]:
    return {
        "curated": [dict(item) for item in CURATED_SKILLS],
        "external_url": "https://skills.sh",
        "limits": _limits(),
    }


# ---------------------------------------------------------------- GitHub 解析

@dataclass(frozen=True)
class RemoteSkill:
    repo: str
    path: str
    ref: str
    search: str = ""   # skills.sh 条目：要在固定提交内按目录名检索的技能路径


def parse_remote_url(url: str) -> RemoteSkill:
    """把 GitHub 目录链接 / skills.sh 条目链接解析成 (repo, path, ref)。"""
    raw = (url or "").strip()
    if not raw:
        raise InstallError("请填写 GitHub 技能目录链接")
    parsed = urlsplit(raw)
    if parsed.scheme not in ("http", "https") or (parsed.hostname or "") not in _REMOTE_HOSTS:
        raise InstallError("只支持 github.com 或 skills.sh 的公开链接")
    parts = [p for p in parsed.path.split("/") if p]
    host = parsed.hostname or ""
    if host.endswith("github.com"):
        if len(parts) < 2:
            raise InstallError("GitHub 链接缺少仓库名")
        if any(part in ("..", ".") for part in parts):
            raise InstallError("GitHub 链接包含不合法路径")
        owner, repo = parts[0], parts[1]
        repo_full = f"{owner}/{repo}"
        if len(parts) >= 3 and parts[2] not in ("tree", "blob"):
            raise InstallError("请粘贴具体技能目录链接（…/tree/<分支>/<目录>）")
        if len(parts) < 3:
            return RemoteSkill(repo=repo_full, path="", ref="HEAD")
        if parts[2] == "blob":
            raise InstallError("这是文件链接；请粘贴技能目录链接（…/tree/<分支>/<目录>）")
        if len(parts) < 4:
            raise InstallError("GitHub tree 链接缺少分支")
        ref = parts[3]
        path = "/".join(parts[4:])
        return RemoteSkill(repo=repo_full, path=path, ref=ref)

    # skills.sh/<owner>/<repo>[/<path>]：首版只接受能唯一映射到 GitHub 仓库的条目。
    if len(parts) < 3:
        raise InstallError("skills.sh 链接无法唯一映射到 GitHub 仓库；请改用 GitHub 目录链接")
    if any(part in ("..", ".") for part in parts):
        raise InstallError("skills.sh 链接包含不合法路径")
    owner, repo = parts[0], parts[1]
    # 第 3 段起是技能在该仓库里的位置（常见 skills/<name>），不是仓库根目录：
    # 解包后按它检索目录，不能直接当 tar 前缀。
    return RemoteSkill(repo=f"{owner}/{repo}", path="", ref="HEAD", search="/".join(parts[2:]))


def _match_search(candidates: list[dict[str, str]], wanted: str) -> list[dict[str, str]]:
    """skills.sh 条目 → 仓库内候选目录：先按完整路径，再按末段目录名匹配。"""
    wanted = wanted.strip("/")
    exact = [item for item in candidates if item["path"].strip("/") == wanted]
    if exact:
        return exact
    name = wanted.rsplit("/", maxsplit=1)[-1]
    return [item for item in candidates if item["path"].rsplit("/", maxsplit=1)[-1] == name]


def _missing_skill_error(repo: str, wanted: str) -> InstallError:
    name = wanted.rsplit("/", maxsplit=1)[-1]
    return InstallError(
        f"在 {repo} 的当前提交里没有找到「{name}」技能目录。"
        "请粘贴具体技能目录的 GitHub 链接（…/tree/<分支>/<目录>），"
        "或换成包含该目录的仓库链接。"
    )


def _select_search_candidates(
    candidates: list[dict[str, str]], wanted: str, repo: str
) -> list[dict[str, str]]:
    matches = _match_search(candidates, wanted)
    if not matches:
        raise _missing_skill_error(repo, wanted)
    return matches


def _http_get(url: str, *, limit: int = MAX_REMOTE_BYTES) -> bytes:
    req = Request(url, headers={"User-Agent": "facta-skill-install/1.0"})
    try:
        resp = urlopen(req, timeout=20)   # noqa: S310 - 地址已由 parse_remote_url 限定
    except OSError as exc:
        raise InstallError(
            "下载失败：来源不可访问或网络不可用。"
            "请确认链接指向公开的 GitHub 技能目录，或稍后重试。"
        ) from exc
    with resp:
        final = urlsplit(resp.geturl())
        if final.hostname not in _FETCH_HOSTS:
            raise InstallError(f"下载被重定向到不受支持的来源：{final.hostname}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = resp.read(64 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InstallError(f"远端响应超过 {limit} 字节上限")
            chunks.append(chunk)
    return b"".join(chunks)


def _resolve_commit(repo: str, ref: str) -> str:
    api = f"https://api.github.com/repos/{repo}/commits/{ref}"
    data = _http_get(api, limit=1024 * 1024)
    try:
        payload = json.loads(data)
        sha = str(payload["sha"])
    except (ValueError, KeyError, TypeError):
        raise InstallError(
            "无法从 GitHub 解析固定提交（仓库或分支不可访问）。"
            "请确认仓库公开，且分支与技能目录存在。"
        ) from None
    if not re.fullmatch(r"[0-9a-f]{7,40}", sha):
        raise InstallError("GitHub 返回的提交标识不合法")
    return sha


def _extract_tar_subtree(data: bytes, repo: str, commit: str, path: str, target: Path) -> None:
    prefix = f"{repo.split('/', 1)[-1]}-{commit}/"
    if path:
        prefix += path.strip("/").rstrip("/") + "/"
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
            for member in tf.getmembers():
                if not member.name.startswith(prefix):
                    continue
                rel = member.name[len(prefix):]
                if not rel:
                    continue
                safe = _safe_rel(rel)
                if member.issym() or member.islnk():
                    raise InstallError(f"技能仓库不得包含链接：{safe}")
                if not member.isfile():
                    continue
                if member.size > MAX_UNPACKED_BYTES:
                    raise InstallError(f"技能文件超过 {MAX_UNPACKED_BYTES} 字节上限：{safe}")
                total += member.size
                if total > MAX_UNPACKED_BYTES:
                    raise InstallError(f"技能目录解包体积超过 {MAX_UNPACKED_BYTES} 字节上限")
                dest = (target / safe).resolve()
                if not dest.is_relative_to(target.resolve()):
                    raise InstallError(f"技能目录条目越界：{safe}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                data_bytes = extracted.read(MAX_UNPACKED_BYTES + 1)
                if len(data_bytes) > MAX_UNPACKED_BYTES:
                    raise InstallError(f"技能文件超过 {MAX_UNPACKED_BYTES} 字节上限：{safe}")
                dest.write_bytes(data_bytes)
    except tarfile.TarError as exc:
        raise InstallError(f"远端技能包解压失败：{exc}") from exc


def default_workspace() -> Path:
    """当前默认工作区（端点/表单展示用，与 agent 锚点同源）。"""
    from facta.paths import AGENT_WORKSPACE
    return AGENT_WORKSPACE


class SkillInstallStore:
    """安装目录 + 登记表 + 预览快照 + 来源设置（Spec D 的单一真值源）。"""

    def __init__(self, root: Path | None = None, sources_path: Path | None = None) -> None:
        self.root = root or INSTALLED_SKILLS_DIR
        self.sources_path = sources_path or SKILL_SOURCES_PATH
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._previews: dict[str, _Staged] = {}
        self._entries: dict[str, dict[str, Any]] = {}
        self._load_registry()
        self._cleanup_staging()

    # ---- 登记表 ----
    @property
    def registry_path(self) -> Path:
        return self.root / "registry.json"

    def _load_registry(self) -> None:
        try:
            raw = json.loads(self.registry_path.read_text(encoding="utf-8"))
            entries = raw.get("skills", []) if isinstance(raw, dict) else []
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            logger.warning("技能登记表不可读，按空表启动：%s", self.registry_path, exc_info=True)
            return
        for entry in entries:
            if isinstance(entry, dict) and entry.get("id"):
                self._entries[str(entry["id"])] = entry

    def _save_registry(self) -> None:
        atomic_write_json(
            self.registry_path,
            {"version": 1, "skills": list(self._entries.values())},
        )

    def _cleanup_staging(self) -> None:
        staging = self.root / ".staging"
        if not staging.is_dir():
            return
        for child in staging.iterdir():
            shutil.rmtree(child, ignore_errors=True)

    def _new_staging(self) -> Path:
        path = self.root / ".staging" / uuid.uuid4().hex
        path.mkdir(parents=True, exist_ok=False)
        return path

    # ---- 预览 ----
    def preview_zip(self, data: bytes, *, filename: str = "") -> dict[str, Any]:
        stage = self._new_staging()
        try:
            self._extract_zip(data, stage)
            parsed = parse_skill_dir(stage)
            source = {
                "kind": "zip",
                "label": "本地 ZIP",
                **({"name": filename} if filename else {}),
            }
            return self._register_preview(parsed, source, parsed.root, stage)
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            raise

    def preview_remote(self, url: str, *, path: str = "") -> dict[str, Any]:
        remote = parse_remote_url(url)
        self._assert_remote_source_enabled(url, remote.repo)
        explicit = bool(path)
        if explicit:
            remote = RemoteSkill(repo=remote.repo, path=path, ref=remote.ref)
        return self._preview_remote(remote, discover=not explicit)

    def preview_curated(self, item_id: str) -> dict[str, Any]:
        if not self._source_enabled("curated"):
            raise InstallError("精选来源已停用；可在「来源设置」里重新启用")
        item = next((it for it in CURATED_SKILLS if it["id"] == item_id), None)
        if item is None:
            raise InstallError(f"未知的精选条目：{item_id}")
        if not item.get("verified"):
            raise InstallError("该精选条目尚未通过 Facta 真实任务验收，暂不可安装；可去来源页浏览或改用链接安装。")
        source = dict(item["source"])
        source["id"] = item_id
        if source.get("kind") == "local":
            stage = self._new_staging()
            try:
                self._extract_zip(sample_skill_zip(), stage)
                parsed = parse_skill_dir(stage)
                return self._register_preview(parsed, source, parsed.root, stage)
            except Exception:
                shutil.rmtree(stage, ignore_errors=True)
                raise
        if source.get("kind") == "github":
            return self.preview_remote(str(source.get("url", "")))
        raise InstallError("该精选条目的来源类型暂不支持")

    def _preview_remote(self, remote: RemoteSkill, *, discover: bool = False) -> dict[str, Any]:
        stage = self._new_staging()
        try:
            commit = _resolve_commit(remote.repo, remote.ref)
            tarball = _http_get(
                f"https://codeload.github.com/{remote.repo}/tar.gz/{commit}",
                limit=MAX_REMOTE_BYTES,
            )
            _extract_tar_subtree(tarball, remote.repo, commit, remote.path, stage)
            candidates = discover_candidates(stage) if discover else []
            if candidates:
                prefix = remote.path.strip("/")
                candidates = [
                    {**item, "path": "/".join(p for p in (prefix, item["path"]) if p)}
                    for item in candidates
                ]
            if remote.search:
                candidates = _select_search_candidates(candidates, remote.search, remote.repo)
            if len(candidates) > 1:
                return {
                    "candidates": candidates,
                    "source": {
                        "kind": "github",
                        "repo": remote.repo,
                        "commit": commit,
                        "path": remote.path,
                        "label": f"GitHub · {remote.repo}",
                    },
                }
            if candidates:
                resolved = candidates[0]["path"]
                target = stage / resolved
            else:
                resolved, target = remote.path, stage
            parsed = parse_skill_dir(target)
            source = {
                "kind": "github",
                "repo": remote.repo,
                "commit": commit,
                "path": resolved,
                "label": f"GitHub · {remote.repo}" + (f"/{resolved}" if resolved else ""),
            }
            return self._register_preview(parsed, source, parsed.root, stage)
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            raise

    def _register_preview(
        self, parsed: ParsedSkill, source: dict[str, Any], staging_dir: Path, cleanup_root: Path
    ) -> dict[str, Any]:
        digest = _digest_dir(parsed.root)
        with self._lock:
            old = self._previews.get(digest)
            if old is not None and old.cleanup_root != cleanup_root:
                shutil.rmtree(old.cleanup_root, ignore_errors=True)
                staging_dir = parsed.root
            self._previews[digest] = _Staged(
                preview_id=digest,
                digest=digest,
                staging_dir=staging_dir,
                cleanup_root=cleanup_root,
                parsed=parsed,
                source=source,
                source_key=_source_key(source),
            )
        return {
            "preview_id": digest,
            "content_digest": digest,
            "version": _short_version(digest),
            "source": source,
            **parsed.as_preview(),
        }

    def _extract_zip_entry(
        self, zf: zipfile.ZipFile, info: zipfile.ZipInfo, target: Path, safe: str
    ) -> int:
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            raise InstallError(f"ZIP 含链接条目：{safe}")
        dest = (target / safe).resolve()
        if not dest.is_relative_to(target.resolve()):
            raise InstallError(f"ZIP 条目越界：{safe}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        with zf.open(info) as src, dest.open("wb") as dst:
            while True:
                chunk = src.read(64 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_UNPACKED_BYTES:
                    raise InstallError(f"ZIP 条目超过 {MAX_UNPACKED_BYTES} 字节上限：{safe}")
                dst.write(chunk)
        if written != info.file_size:
            # 声明大小与实际不一致（可疑包）：仍以实际写入为准，不中断。
            logger.warning("ZIP 条目声明大小与实际不一致：%s", safe)
        return written

    def _extract_zip(self, data: bytes, target: Path) -> None:
        if len(data) > MAX_ZIP_BYTES:
            raise InstallError(f"ZIP 超过 {MAX_ZIP_BYTES} 字节压缩上限")
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise InstallError(
                "不是有效的 ZIP 文件：请确认选择的是 .zip，且包内有 SKILL.md，然后重新选择。"
            ) from None
        with zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise InstallError(f"ZIP 条目数超过 {MAX_ZIP_ENTRIES} 上限")
            names: set[str] = set()
            total = 0
            actual_total = 0
            for info in infos:
                if not info.filename or info.is_dir():
                    continue
                safe = _safe_rel(info.filename)
                if safe in names:
                    raise InstallError(f"ZIP 含重复条目：{safe}")
                names.add(safe)
                total += info.file_size
                if total > MAX_UNPACKED_BYTES:
                    raise InstallError(f"ZIP 解包体积超过 {MAX_UNPACKED_BYTES} 字节上限")
                actual_total += self._extract_zip_entry(zf, info, target, safe)
                if actual_total > MAX_UNPACKED_BYTES:
                    raise InstallError(f"ZIP 解包体积超过 {MAX_UNPACKED_BYTES} 字节上限")

    # ---- 安装/生命周期 ----
    def install(self, preview_id: str, mode: str) -> dict[str, Any]:
        if mode not in ("enable", "disable_only"):
            raise InstallError("mode 只能是 enable 或 disable_only")
        with self._lock:
            staged = self._previews.get(preview_id)
            if staged is None:
                raise PreviewConflict("预览已失效或内容已变化，请重新预览")
            if not staged.staging_dir.is_dir():
                raise PreviewConflict("预览暂存已清理，请重新预览")
            digest = _digest_dir(staged.staging_dir)
            if digest != staged.preview_id:
                raise PreviewConflict("预览后内容发生变化，请重新预览（不会安装旧快照）")

            for entry in self._entries.values():
                if entry.get("digest") == digest and entry.get("source_key") == staged.source_key:
                    if mode == "enable" and not entry.get("enabled"):
                        before = entry.get("enabled", False)
                        entry["enabled"] = True
                        try:
                            self._save_registry()
                        except OSError:
                            entry["enabled"] = before
                            raise
                    return {**entry, "already_installed": True}

            install_id = "sk_" + hashlib.sha256(
                f"{staged.source_key}\0{digest}".encode()
            ).hexdigest()[:16]
            target = self.root / install_id
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            os.replace(staged.staging_dir, target)
            entry = {
                "id": install_id,
                "name": staged.parsed.name,
                "description": staged.parsed.description,
                "source": staged.source,
                "source_key": staged.source_key,
                "version": _short_version(digest),
                "digest": digest,
                "enabled": mode == "enable",
                "permissions": _permission_labels(),
                "dependencies": list(staged.parsed.dependencies),
                "files": [f.as_dict() for f in staged.parsed.files],
                "installed_at": time.time(),
            }
            self._entries[install_id] = entry
            try:
                self._save_registry()
            except OSError:
                self._entries.pop(install_id, None)
                # 登记失败时把内容退回暂存，保证「安装失败可重试」不丢预览快照。
                try:
                    os.replace(target, staged.staging_dir)
                except OSError:
                    shutil.rmtree(target, ignore_errors=True)
                raise
            # 包装目录（若技能在顶层目录里）在安装成功后再清掉。
            if staged.cleanup_root != staged.staging_dir:
                shutil.rmtree(staged.cleanup_root, ignore_errors=True)
            self._previews.pop(preview_id, None)
            return {**entry, "already_installed": False}

    def get(self, install_id: str) -> dict[str, Any] | None:
        entry = self._entries.get(install_id)
        if entry is None:
            return None
        return {**entry, "available": (self.root / install_id / SKILL_FILENAME).is_file()}

    def is_installed(self, install_id: str) -> bool:
        return install_id in self._entries

    def path(self, install_id: str) -> Path:
        if install_id not in self._entries:
            raise InstallError(f"未知技能安装：{install_id}")
        return self.root / install_id

    def set_enabled(self, install_id: str, enabled: bool) -> dict[str, Any]:
        with self._lock:
            entry = self._entries.get(install_id)
            if entry is None:
                raise InstallError(f"未知技能安装：{install_id}")
            entry["enabled"] = enabled
            self._save_registry()
            return self.get(install_id) or entry

    def delete(self, install_id: str, *, in_use: list[str] | None = None) -> None:
        with self._lock:
            if install_id not in self._entries:
                raise InstallError(f"未知技能安装：{install_id}")
            if in_use:
                raise SkillInUse(
                    f"技能仍被 {len(in_use)} 个未结束任务引用，请先结束对应任务再卸载",
                    in_use,
                )
            target = self.root / install_id
            shutil.rmtree(target, ignore_errors=True)
            self._entries.pop(install_id, None)
            self._save_registry()

    def catalog(self) -> list[dict[str, Any]]:
        return [self.get(i) or {} for i in self._entries]

    def limits(self) -> dict[str, int]:
        return _limits()

    def spec(self, install_id: str) -> SkillSpec:
        path = self.path(install_id)
        return parse_skill_dir(path).to_spec()

    # ---- 来源设置 ----
    def sources(self) -> list[dict[str, Any]]:
        saved: dict[str, dict[str, Any]] = {}
        try:
            raw = json.loads(self.sources_path.read_text(encoding="utf-8"))
            for item in raw.get("sources", []):
                if isinstance(item, dict) and item.get("id"):
                    saved[str(item["id"])] = item
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            logger.warning("技能来源设置不可读，使用默认值：%s", self.sources_path, exc_info=True)
        merged: list[dict[str, Any]] = []
        for default in DEFAULT_SOURCES:
            item = dict(default)
            item.update({k: v for k, v in saved.pop(str(default["id"]), {}).items()
                         if k == "enabled"})
            merged.append(item)
        for item in saved.values():
            if item.get("kind") == "github" and item.get("url"):
                merged.append({
                    "id": str(item["id"]),
                    "kind": "github",
                    "label": str(item.get("label") or item["url"]),
                    "url": str(item["url"]),
                    "enabled": bool(item.get("enabled", True)),
                    "builtin": False,
                })
        return merged

    def _save_sources(self, items: list[dict[str, Any]]) -> None:
        atomic_write_json(self.sources_path, {"version": 1, "sources": items})

    def add_source(self, url: str, label: str = "") -> dict[str, Any]:
        remote = parse_remote_url(url)
        repo_url = f"https://github.com/{remote.repo}"
        items = self.sources()
        if any(item.get("url", "").rstrip("/") == repo_url for item in items):
            raise InstallError("该 GitHub 来源已存在")
        source_id = "gh_" + hashlib.sha256(repo_url.encode("utf-8")).hexdigest()[:10]
        item = {
            "id": source_id,
            "kind": "github",
            "label": label.strip() or remote.repo,
            "url": repo_url,
            "enabled": True,
            "builtin": False,
        }
        self._save_sources(items + [item])
        return item

    def set_source_enabled(self, source_id: str, enabled: bool) -> dict[str, Any]:
        items = self.sources()
        target = next((item for item in items if item["id"] == source_id), None)
        if target is None:
            raise InstallError(f"未知来源：{source_id}")
        target["enabled"] = enabled
        self._save_sources(items)
        return target

    def delete_source(self, source_id: str) -> None:
        items = self.sources()
        target = next((item for item in items if item["id"] == source_id), None)
        if target is None:
            raise InstallError(f"未知来源：{source_id}")
        if target.get("builtin"):
            raise InstallError("内置来源不可删除；可以停用")
        self._save_sources([item for item in items if item["id"] != source_id])

    def _source_enabled(self, kind: str) -> bool:
        return any(item.get("kind") == kind and item.get("enabled") for item in self.sources())

    def _assert_remote_source_enabled(self, url: str, repo: str) -> None:
        host = (urlsplit(url).hostname or "").lower()
        kind = "skills_sh" if host.endswith("skills.sh") else "github"
        if not self._source_enabled(kind):
            raise InstallError("对应来源已停用；可在「来源设置」里重新启用")
        repo_url = f"https://github.com/{repo}".rstrip("/")
        custom = [
            item for item in self.sources()
            if not item.get("builtin") and str(item.get("url", "")).rstrip("/") == repo_url
        ]
        if custom and not any(item.get("enabled") for item in custom):
            raise InstallError("该仓库来源已停用；可在「来源设置」里重新启用")

    def market(self) -> dict[str, Any]:
        data = _market()
        if not self._source_enabled("curated"):
            data["curated"] = []
        return {
            **data,
            "sources": self.sources(),
            "workspace": str(default_workspace()),
        }


__all__ = [
    "CURATED_SKILLS",
    "InstallError",
    "MAX_SKILL_MD_BYTES",
    "MAX_UNPACKED_BYTES",
    "MAX_ZIP_BYTES",
    "MAX_ZIP_ENTRIES",
    "ParsedSkill",
    "PreviewConflict",
    "SkillInUse",
    "SkillInstallStore",
    "default_workspace",
    "discover_candidates",
    "parse_remote_url",
    "parse_skill_dir",
    "sample_skill_zip",
]
