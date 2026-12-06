#!/usr/bin/env python3
"""ADR 120 PR 门槛：检查 PR 描述四问与「视角自检」六行。

用法：
    PR_BODY="$(cat pr.md)" python scripts/check_pr_body.py
    python scripts/check_pr_body.py --body-file pr.md

规则：
- 必须有「改了什么 / 为什么改 / 怎么验 / 坏了怎么回滚」四段且内容非空；
- 必须有「视角自检」表，PD/UED/架构师/开发/测试/PMO 六行齐全；
- 每行「这次有没有人看」不能空；标「否」时「不适用理由」不能空；
  标「是」时「证据在哪」不能空；
- 「PRD」引用可写链接/路径，纯内部或 CI 改动写「不适用（理由）」。
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROLES = ("PD", "UED", "架构师", "开发", "测试", "PMO")
QUESTIONS = (
    ("改了什么", "「改了什么」"),
    ("为什么改", "「为什么改」"),
    ("怎么验", "「怎么验」"),
    ("回滚", "「坏了怎么回滚」"),
)
_PLACEHOLDERS = {"", "____", "…", "...", "是 / 否", "是/否", "—", "-", "–", "无"}


def _strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)


def _clean(text: str) -> str:
    text = _strip_comments(text)
    text = re.sub(r"^[\s\-*_`|:：#>\[\]xX]+", "", text)
    return re.sub(r"[\s\-*_`|]+$", "", text).strip()


def _filled(text: str) -> bool:
    value = _clean(text)
    return value not in _PLACEHOLDERS and len(value) >= 1


def _sections(body: str) -> list[tuple[str, str]]:
    """按 Markdown 标题切段；返回 (标题, 正文)。"""
    sections: list[tuple[str, str]] = []
    title = ""
    lines: list[str] = []
    for line in body.splitlines():
        match = re.match(r"^\s{0,3}(#{1,6})\s+(.*\S)\s*$", line)
        if match:
            sections.append((title, "\n".join(lines)))
            title = match.group(2)
            lines = []
        else:
            lines.append(line)
    sections.append((title, "\n".join(lines)))
    return sections


def _section(sections: list[tuple[str, str]], keyword: str) -> str | None:
    for title, content in sections:
        if keyword in title:
            return content
    return None


def _check_prd(body: str) -> str | None:
    pattern = re.compile(r"(?i)\bPRD\b\s*(?:（[^）]*）|\([^)]*\))?\s*[:：]\s*(.+)")
    for line in body.splitlines():
        match = pattern.search(line)
        if not match:
            continue
        value = match.group(1).strip()
        if not _filled(value):
            return "「PRD」引用为空：给链接/路径；纯内部或 CI 改动写「不适用（理由）」"
        if "不适用" in value:
            tail = re.sub(r"[\s（）()：:，,。.\-—]+", "", value.split("不适用", 1)[1])
            if len(tail) < 2:
                return "「PRD」标了「不适用」但没写理由"
            return None
        if re.search(r"https?://|docs/|\.md|引用|见\s", value):
            return None
        return "「PRD」看不出指向：给链接/路径，或写「不适用（理由）」"
    return "缺「PRD」引用：给链接/路径；纯内部或 CI 改动写「PRD：不适用（理由）」"


def _check_questions(sections: list[tuple[str, str]]) -> list[str]:
    errors: list[str] = []
    for keyword, label in QUESTIONS:
        content = _section(sections, keyword)
        if content is None:
            errors.append(f"缺 {label} 段（四问之一）")
        elif not _filled(content):
            errors.append(f"{label} 内容为空：写清结论，不能只留模板注释")
    return errors


def _check_self_review(sections: list[tuple[str, str]]) -> list[str]:
    block = _section(sections, "视角自检")
    if block is None:
        return [
            "缺「视角自检」区块：按 docs/templates/pr-review.md 补六行"
            "（PD / UED / 架构师 / 开发 / 测试 / PMO）"
        ]

    rows: dict[str, list[str]] = {}
    for line in block.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 4 or "视角" in cells[0]:
            continue
        role = re.sub(r"[*_`\s]", "", cells[0])
        if role in ROLES:
            rows[role] = cells

    errors: list[str] = []
    for role in ROLES:
        cells = rows.get(role)
        if cells is None:
            errors.append(f"视角自检缺 {role} 行")
            continue
        if len(cells) < 5:
            errors.append(f"{role} 行缺列：需要「视角 / 对应失败 / 有没有人看 / 证据在哪 / 不适用理由」")
            continue
        has_look = _clean(cells[2])
        evidence = _clean(cells[3])
        reason = _clean(cells[4])
        if not _filled(has_look):
            errors.append(f"{role} 行「这次有没有人看」为空：填「是」或「否」")
        elif has_look.startswith(("否", "不适用")):
            if not _filled(reason):
                errors.append(f"{role} 行标了「{has_look}」，但「不适用理由」为空")
        elif not _filled(evidence):
            errors.append(f"{role} 行「证据在哪」为空：给文件/测试名/命令输出，或标「否」写理由")
    return errors


def validate(body: str) -> list[str]:
    sections = _sections(_strip_comments(body))
    errors = _check_questions(sections) + _check_self_review(sections)
    prd_error = _check_prd(_strip_comments(body))
    if prd_error:
        errors.append(prd_error)
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="检查 PR 描述是否符合 ADR 120 三件套")
    parser.add_argument("--body-file", help="PR 描述文件；默认读 PR_BODY 环境变量或 stdin")
    args = parser.parse_args(argv)

    if args.body_file:
        body = Path(args.body_file).read_text(encoding="utf-8")
    else:
        body = os.environ.get("PR_BODY") or sys.stdin.read()

    errors = validate(body)
    if errors:
        print("PR 描述未通过 ADR 120 门槛：")
        for error in errors:
            print(f" - {error}")
        print("\n修改 PR 描述后检查会自动重跑。模板见 docs/templates/pr-review.md。")
        return 1
    print("PR 描述检查通过：四问 + 视角自检六行 + PRD 引用。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
