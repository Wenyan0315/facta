"""ADR 120 PR 描述闸门：四问 + 视角自检六行 + PRD 引用。"""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_pr_body.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_pr_body", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = _load_gate()

VALID = """\
## PRD 引用

PRD：不适用（纯 CI 工具链改动，不改产品行为）

## 1. 改了什么

新增 PR 描述检查脚本与工作流。

## 2. 为什么改

ADR 120 的三件套此前靠人记。

## 3. 怎么验

跑 tests/test_pr_body_gate.py 与本地脚本。

## 4. 坏了怎么回滚

revert 合并提交。

## 5. 视角自检

| 视角 | 对应失败 | 这次有没有人看 | 证据在哪 | 不适用理由 |
|---|---|---|---|---|
| PD | 用户不会用 | 否 | — | 不改用户可见面 |
| UED | 界面说不清、四态不一致 | 否 | — | 不改界面 |
| 架构师 | 以后改不动、权限越界 | 否 | — | 不改架构与权限 |
| 开发 | 实现走样、没自测 | 是 | tests/test_pr_body_gate.py | |
| 测试 | 绿了但坏的 | 是 | tests/test_pr_body_gate.py | |
| PMO | 说法和证据对不上、发布落后 | 是 | PR 描述与脚本提示 | |
"""


def test_valid_body_passes():
    assert gate.validate(VALID) == []


def test_missing_self_review_block_is_reported():
    errors = gate.validate(VALID.replace("## 5. 视角自检", "## 5. 其他"))
    assert any("视角自检" in error for error in errors)


def test_missing_role_row_names_the_role():
    errors = gate.validate(VALID.replace("| 测试 | 绿了但坏的 |", "| 别的 | 绿了但坏的 |"))
    assert any("测试" in error and "缺" in error for error in errors)


def test_no_row_requires_reason():
    errors = gate.validate(
        VALID.replace("| 否 | — | 不改用户可见面 |", "| 否 | — | |", 1)
    )
    assert any("PD" in error and "理由" in error for error in errors)


def test_yes_row_requires_evidence():
    errors = gate.validate(
        VALID.replace("| 是 | tests/test_pr_body_gate.py |", "| 是 | |", 1)
    )
    assert any("开发" in error and "证据" in error for error in errors)


def test_missing_rollback_question_is_reported():
    errors = gate.validate(VALID.replace("## 4. 坏了怎么回滚", "## 4. 其他"))
    assert any("回滚" in error for error in errors)


def test_empty_question_section_is_reported():
    errors = gate.validate(
        VALID.replace("revert 合并提交。", "<!-- 回滚说明 -->")
    )
    assert any("回滚" in error and "为空" in error for error in errors)


def test_prd_na_without_reason_fails():
    errors = gate.validate(VALID.replace("不适用（纯 CI 工具链改动，不改产品行为）", "不适用"))
    assert any("PRD" in error and "理由" in error for error in errors)


def test_prd_link_passes():
    body = VALID.replace(
        "不适用（纯 CI 工具链改动，不改产品行为）",
        "[docs/prd-skill-install-p0.md](docs/prd-skill-install-p0.md)",
    )
    assert gate.validate(body) == []


def test_missing_prd_line_fails():
    errors = gate.validate(VALID.replace("PRD：不适用（纯 CI 工具链改动，不改产品行为）", ""))
    assert any("PRD" in error for error in errors)


def test_placeholder_has_look_fails():
    errors = gate.validate(
        VALID.replace("| 是 | tests/test_pr_body_gate.py |", "| 是 / 否 | tests/test_pr_body_gate.py |", 1)
    )
    assert any("开发" in error and "有没有人看" in error for error in errors)
