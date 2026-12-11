"""R3 收益回放分析器的离线测试（不依赖真实 data/tasks 快照）。"""

import json
import time
from dataclasses import asdict

from evals import risk_verifier_analysis as rva
from facta.orchestrator.task import Task


def _record(tmp_path, task_id: str, **fields) -> None:
    base = Task(task_id=task_id, goal="g", session_id="s", started_at=time.time())
    data = {**asdict(base), **fields}
    (tmp_path / f"{task_id}.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8",
    )


def _verification(result: str, name: str = "pytest tests/test_x.py") -> dict:
    return {
        "name": name, "result": result, "time": time.time(),
        "candidate": "cand-1", "source": "executed", "approval_id": "op-1",
    }


def test_analyze_separates_confirmed_bad_from_insufficient(tmp_path):
    _record(tmp_path, "a" * 32)
    _record(
        tmp_path, "b" * 32, status="done",
        verifications=[_verification("passed"), _verification("failed")],
    )
    _record(tmp_path, "c" * 32, status="done", authorization="write")
    _record(
        tmp_path, "d" * 32, status="done",
        verifications=[_verification("passed")],
    )

    report = rva.analyze(tmp_path)

    assert report["total"] == 4
    assert report["by_risk"] == {"V0": 1, "V2": 3}
    assert report["with_contract"] == 0
    v2 = report["v2"]
    assert v2["confirmed_bad"] == 1                 # 只有 b 的最新检查是 failed
    assert v2["caught_confirmed_bad"] == 1          # 风险门拦下
    assert v2["missed_confirmed_bad_under_legacy"] == 1
    assert v2["gate_passed"] == 1                   # d 的检查通过
    assert v2["held_unverified"] == 1               # c 没有证据 → pending，不算坏交付
    assert v2["verification"]["llm_calls"] == 0
    assert v2["verification"]["total_us"] > 0


def test_analysis_does_not_mutate_task_records(tmp_path):
    _record(
        tmp_path, "a" * 32, status="done",
        verifications=[_verification("failed")],
    )
    path = tmp_path / f"{'a' * 32}.json"
    before = path.read_bytes()
    rva.analyze(tmp_path)
    assert path.read_bytes() == before


def test_unreadable_record_is_reported_not_fatal(tmp_path):
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    _record(tmp_path, "a" * 32)

    report = rva.analyze(tmp_path)

    assert report["total"] == 1
    assert len(report["unreadable"]) == 1
    assert "broken.json" in report["unreadable"][0]


def test_synthesized_contract_prefers_commands_and_falls_back_to_candidate():
    with_checks = Task(
        task_id="a" * 32, goal="g",
        verifications=[_verification("passed", "pytest"), _verification("failed", "pytest"),
                       _verification("passed", "ruff")],
    )
    contract = rva.synthesized_contract(with_checks)
    refs = [item["evidence"]["ref"] for item in contract["items"]]
    assert refs == ["pytest", "ruff"]               # 去重且保留首次出现顺序
    assert all(item["evidence"]["kind"] == "command" for item in contract["items"])

    no_checks = Task(task_id="b" * 32, goal="g", authorization="write")
    fallback = rva.synthesized_contract(no_checks)
    assert fallback["items"][0]["evidence"]["kind"] == "candidate"


def test_render_markdown_includes_numbers_and_limitations(tmp_path):
    _record(
        tmp_path, "a" * 32, status="done",
        verifications=[_verification("failed")],
    )
    report = rva.analyze(tmp_path)
    markdown = rva.render_markdown(report)

    assert "# R3 风险化 Verifier 收益回放" in markdown
    assert "已确认坏交付" in markdown
    assert "0 次 LLM 调用" in markdown
    assert "没有一条任务使用契约" in markdown       # 限制必须留在报告里
    assert "不能" in markdown


def test_cli_writes_markdown_and_json(tmp_path):
    _record(tmp_path, "a" * 32)
    out = tmp_path / "report.md"
    json_out = tmp_path / "report.json"

    code = rva.main([
        "--tasks-dir", str(tmp_path), "--out", str(out), "--json-out", str(json_out),
    ])

    assert code == 0
    assert "# R3 风险化 Verifier 收益回放" in out.read_text(encoding="utf-8")
    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert data["total"] == 1
    assert data["v2"]["count"] == 0


def test_empty_dir_exits_nonzero(tmp_path):
    assert rva.main(["--tasks-dir", str(tmp_path)]) == 2
