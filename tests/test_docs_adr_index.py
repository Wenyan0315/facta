"""文档契约（ADR 120）：ADR 计数、索引与模板路径不得漂移。

真值源永远是 docs/decisions/ 下的编号文件；README 与 docs/architecture.md
只是索引。新增 ADR 忘写索引、或改了一处计数忘了另一处，这里直接红。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DECISIONS = ROOT / "docs" / "decisions"
README = ROOT / "README.md"
ARCHITECTURE = ROOT / "docs" / "architecture.md"
ADR120 = DECISIONS / "120-product-flow-in-dev-loop.md"
TEMPLATES = ROOT / "docs" / "templates"

_NUMBERED_ADR = re.compile(r"^(\d{3})-.+\.md$")
_ARCH_ROW = re.compile(
    r"^\| \[(\d{3})-[^\]]+\]\(decisions/(\d{3}-[^)]+\.md)\) \|", re.MULTILINE
)
_MD_LINK = re.compile(r"\[[^\]]+\]\(([^)]+)\)")

_REQUIRED_TEMPLATE_MARKERS = {
    "prd.md": (
        "谁用",
        "第一条成功路径",
        "界面上会出现哪几句关键话",
        "权限边界",
        "明确不做什么",
        "怎么算完成",
        "失败时用户看到什么",
    ),
    "ui-design.md": (
        "空状态必须给下一步动作",
        "错误提示必须给可执行动作，而不是只解释原因",
        "新概念第一次出现要一句话解释",
        "复用现有组件",
    ),
    "pr-review.md": (
        "改了什么",
        "为什么改",
        "怎么验",
        "坏了怎么回滚",
        "视角自检",
        "PD",
        "UED",
        "架构师",
        "开发",
        "测试",
        "PMO",
        "这次有没有人看",
        "证据在哪",
        "不适用理由",
        "验收清单已附",
    ),
    "acceptance.md": (
        "浏览器验收",
        "首条任务冒烟",
    ),
}


def _numbered_adrs() -> list[tuple[int, Path]]:
    found = []
    for path in DECISIONS.iterdir():
        match = _NUMBERED_ADR.match(path.name)
        if match:
            found.append((int(match.group(1)), path))
    return sorted(found)


def test_adr_numbering_is_contiguous():
    nums = [num for num, _ in _numbered_adrs()]
    assert nums, "docs/decisions/ 下没有编号 ADR"
    assert nums == list(range(1, nums[-1] + 1)), f"ADR 编号不连续：{nums}"


def test_readme_counts_match_adr_files():
    total = len(_numbered_adrs())
    readme = README.read_text(encoding="utf-8")
    expected = (
        f"与 {total} 份[决策记录](docs/decisions/)",
        f"and {total} [decision records](docs/decisions/)",
        f"ADR（{total} 份）",
        f"ADRs ({total})",
        f"{total} 份 ADR 索引",
        f"index of {total} ADRs",
        f"ADR 001–{total:03d}",
    )
    for snippet in expected:
        assert snippet in readme, f"README 计数漂移，缺少：{snippet}"
    stale = {
        int(num)
        for num in re.findall(
            r"(?:与 |and )(\d+) (?:份\[决策记录\]|\[decision records\])", readme
        )
        if int(num) != total
    }
    assert not stale, f"README 仍有旧计数：{sorted(stale)}"


def test_architecture_index_matches_adr_files():
    adrs = _numbered_adrs()
    expected_nums = [num for num, _ in adrs]
    rows = _ARCH_ROW.findall(ARCHITECTURE.read_text(encoding="utf-8"))
    assert len(rows) == len(adrs), (
        f"architecture.md 索引行数 {len(rows)} != ADR 文件数 {len(adrs)}"
    )
    assert [int(num) for num, _ in rows] == expected_nums
    for (num, path), (row_num, row_file) in zip(adrs, rows, strict=True):
        assert int(row_num) == num
        assert row_file == path.name, f"索引文件名与真值不一致：{row_file} != {path.name}"


def test_adr120_templates_exist_and_are_linked():
    assert ADR120.exists(), "缺少 ADR 120"
    adr = ADR120.read_text(encoding="utf-8")
    for name, markers in _REQUIRED_TEMPLATE_MARKERS.items():
        template = TEMPLATES / name
        assert template.exists(), f"缺少模板：docs/templates/{name}"
        body = template.read_text(encoding="utf-8")
        for marker in markers:
            assert marker in body, f"{name} 缺少必填段落：{marker}"
        assert f"../templates/{name}" in adr, f"ADR 120 未链接模板：{name}"


def test_adr120_role_checkpoints_and_pr_gate_are_pinned():
    adr = "".join(ADR120.read_text(encoding="utf-8").split())
    required = (
        "角色压成检查点",
        "不设七个并列工位",
        "用户不会用",
        "界面说不清、四态不一致",
        "以后改不动、权限越界",
        "实现走样、没自测",
        "绿了但坏的",
        "说法和证据对不上、发布落后",
        "必须同时",
        "PRD",
        "验收清单",
        "PR描述",
        "架构性或权限相关改动",
        "缺哪一份就不算可合并",
        "视角自检",
    )
    missing = [phrase for phrase in required if phrase not in adr]
    assert not missing, f"ADR 120 缺少角色检查点/PR 门槛段落：{missing}"


def test_adr120_relative_links_resolve():
    adr = ADR120.read_text(encoding="utf-8")
    missing = []
    for target in _MD_LINK.findall(adr):
        if target.startswith(("http://", "https://", "#")):
            continue
        path = (ADR120.parent / target.split("#", 1)[0]).resolve()
        if not path.exists():
            missing.append(target)
    assert not missing, f"ADR 120 引用了不存在的路径：{missing}"
