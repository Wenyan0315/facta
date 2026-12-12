#!/usr/bin/env python3
"""发布前版本一致性检查（scripts/release.sh 的第一阶段）。

只做只读校验，不写文件：
- 目标版本是 X.Y.Z（不带 v）；git tag 用 `v` 前缀；
- `src/facta/__init__.py` 的 `__version__`、`vscode/package.json` 的 `version`
  与目标版本一致（wheel 版本由 pyproject 动态取 `__version__`，不另存一份）；
- `docs/release-notes-<version>.md` 存在且标题写明该版本；
- 目标 tag 尚未存在，且仓库里没有缺 `v` 前缀的版本型 tag。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_INIT_RE = re.compile(r'^__version__\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)
_TAG_RE = re.compile(r"^\d+\.\d+\.\d+$")


def check(root: Path, version: str, tags: list[str]) -> list[str]:
    """返回问题清单；空列表 = 可以进入构建阶段。"""
    if not _VERSION_RE.fullmatch(version):
        return [f"版本号必须是 X.Y.Z（不带 v）：{version!r}"]
    return [
        *_check_init(root, version),
        *_check_vscode(root, version),
        *_check_notes(root, version),
        *_check_tags(tags, version),
    ]


def _check_init(root: Path, version: str) -> list[str]:
    path = root / "src" / "facta" / "__init__.py"
    try:
        match = _INIT_RE.search(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return [f"读不到 {path.relative_to(root)}：{exc}"]
    if match is None:
        return [f"{path.relative_to(root)} 里找不到 __version__"]
    if match.group(1) != version:
        return [f"__version__ 是 {match.group(1)}，与目标版本 {version} 不一致"]
    return []


def _check_vscode(root: Path, version: str) -> list[str]:
    path = root / "vscode" / "package.json"
    try:
        actual = json.loads(path.read_text(encoding="utf-8")).get("version")
    except (OSError, json.JSONDecodeError) as exc:
        return [f"读不到 {path.relative_to(root)}：{exc}"]
    if actual != version:
        return [f"vscode/package.json 是 {actual}，与目标版本 {version} 不一致"]
    return []


def _check_notes(root: Path, version: str) -> list[str]:
    path = root / "docs" / f"release-notes-{version}.md"
    if not path.is_file():
        return [f"缺发布说明：docs/release-notes-{version}.md"]
    first_line = path.read_text(encoding="utf-8").splitlines()[0]
    if f"Facta {version}" not in first_line:
        return [f"发布说明标题没写 Facta {version}：{first_line!r}"]
    return []


def _check_tags(tags: list[str], version: str) -> list[str]:
    errors: list[str] = []
    tag = f"v{version}"
    if tag in tags:
        errors.append(
            f"tag {tag} 已存在——不能重复发布同一版本；"
            f"若上次 push/release 中途失败，先 git tag -d {tag} 再重跑"
        )
    errors += [
        f"tag {existing} 缺 v 前缀（发布 tag 统一用 vX.Y.Z）"
        for existing in tags
        if _TAG_RE.fullmatch(existing)
    ]
    return errors


def _git_tags(root: Path) -> list[str]:
    result = subprocess.run(
        ["git", "tag", "--list"], cwd=root, capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        raise SystemExit(f"读取 git tag 失败：{result.stderr.strip()}")
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="检查 Facta 发布版本是否自洽")
    parser.add_argument("version", help="目标版本，如 2.1.0")
    parser.add_argument("--root", default=".", help="仓库根目录（默认当前目录）")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    errors = check(root, args.version, _git_tags(root))
    if errors:
        print("版本一致性检查未通过：", file=sys.stderr)
        for error in errors:
            print(f" - {error}", file=sys.stderr)
        return 1
    print(f"版本一致性检查通过：{args.version}（tag v{args.version}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
