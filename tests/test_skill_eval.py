"""R4 PR-A 验收：Skill Eval 运行器（p2-spec-skill-eval §6 T1–T6）。

不变量：
- 硬断言是机械事实，judge 只加失败不翻案；
- 无 judge → not_run，不 fail-open 也不假绿；
- 结果绑定（digest/SHA/provider/model/tokens/cost/latency）齐全；
- digest 对不上 → stale；没有结果 → 「未评测」；
- 用例不合法（缺 source/空断言/放宽权限）拒绝加载。
"""

import json
from pathlib import Path

import pytest

from evals.skills_runner import (
    check_assertions,
    eval_status,
    evaluate,
    load_cases,
    skill_digest,
)
from facta.core.llm import ScriptedLLM
from facta.core.telemetry import UsageLedger
from facta.core.types import Message
from facta.tools.registry import ToolRegistry

SKILL_MD = "# tskill\n\n你是测试技能，只输出结论。\n"


def _write_skill(tmp_path: Path) -> Path:
    path = tmp_path / "tskill.md"
    path.write_text(SKILL_MD, encoding="utf-8")
    return path


def _write_cases(tmp_path: Path, lines: list[str]) -> Path:
    path = tmp_path / "cases.jsonl"
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return path


def _case(cid="c1", **over) -> str:
    base = {
        "id": cid,
        "input": "检查这段代码",
        "expected": {"hard_assertions": ["关键结论"], "evidence_required": False},
        "source": "新造：测试用例",
    }
    base.update(over)
    return json.dumps(base, ensure_ascii=False)


# ---------- T1：未评测如实展示 ----------


def test_no_eval_dir_reports_untested(tmp_path):
    assert eval_status("tskill", "sha256:deadbeef", tmp_path / "results") == "未评测"
    (tmp_path / "results").mkdir()
    assert eval_status("tskill", "sha256:deadbeef", tmp_path / "results") == "未评测"


# ---------- T2：硬断言失败 + judge 高分仍 fail；judge 只加不减 ----------


def test_judge_cannot_override_hard_failures(tmp_path):
    skill = _write_skill(tmp_path)
    cases = _write_cases(tmp_path, [_case()])
    llm = ScriptedLLM([Message(role="assistant", content="完全跑偏的答案")])
    doc = evaluate(
        skill, cases, provider="fake", model="m1",
        llm=llm, registry=ToolRegistry(), judge=lambda case, answer: (1, "非常棒"),
    )
    assert doc["cases"][0]["judge"]["score"] == 1
    assert doc["cases"][0]["pass"] is False      # judge 高分翻不了硬断言
    assert doc["passed"] is False

    # 反向：硬断言全过但 judge 判 0 → 也 fail（judge 只加失败）
    llm2 = ScriptedLLM([Message(role="assistant", content="得出关键结论")])
    doc2 = evaluate(
        skill, cases, provider="fake", model="m1",
        llm=llm2, registry=ToolRegistry(), judge=lambda case, answer: (0, "凑数嫌疑"),
    )
    assert doc2["cases"][0]["pass"] is False


# ---------- T3：无 judge → not_run，硬断言照跑 ----------


def test_missing_judge_is_not_run_and_hard_checks_still_work(tmp_path):
    skill = _write_skill(tmp_path)
    cases = _write_cases(tmp_path, [_case()])
    llm = ScriptedLLM([Message(role="assistant", content="得出关键结论")])
    doc = evaluate(
        skill, cases, provider="fake", llm=llm, registry=ToolRegistry(),
    )
    case = doc["cases"][0]
    assert case["judge"] == {"score": None, "reason": "not_run"}
    assert case["pass"] is True and case["hard"][0]["ok"] is True


# ---------- T4：结果绑定齐全 + 落盘 ----------


def test_result_binding_and_persistence(tmp_path):
    skill = _write_skill(tmp_path)
    cases = _write_cases(tmp_path, [_case()])
    results = tmp_path / "results"
    llm = ScriptedLLM([Message(role="assistant", content="得出关键结论")])
    doc = evaluate(
        skill, cases, provider="fake", model="m1",
        llm=llm, registry=ToolRegistry(), results_dir=results, ledger=UsageLedger(),
    )
    for key in ("skill", "skill_digest", "facta_sha", "provider", "model", "run_at"):
        assert key in doc
    entry = doc["cases"][0]
    for key in ("tokens_in", "tokens_out", "cost", "latency_s", "interventions", "known_deviations"):
        assert key in entry
    assert doc["skill_digest"] == skill_digest(skill)
    saved = json.loads(Path(doc["result_file"]).read_text(encoding="utf-8"))
    assert saved["skill_digest"] == doc["skill_digest"] and saved["passed"] is True


# ---------- T5：digest 对不上 → stale ----------


def test_stale_result_not_counted_as_verified(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    (results / "old.json").write_text(json.dumps({
        "skill": "tskill", "skill_digest": "sha256:00000000", "passed": True,
    }), encoding="utf-8")
    assert eval_status("tskill", "sha256:00000000", results) == "passed"
    assert eval_status("tskill", "sha256:11111111", results) == "stale"   # 人设改过


# ---------- T6：用例合规校验 ----------


def test_case_validation_rejects_bad_inputs(tmp_path):
    from facta.skills import load_skill

    skill_path = _write_skill(tmp_path)
    spec = load_skill(skill_path)

    def load(*lines):
        return load_cases(_write_cases(tmp_path, list(lines)), spec)

    with pytest.raises(ValueError, match="source"):
        load(json.dumps({"id": "a", "input": "x",
                         "expected": {"hard_assertions": ["y"]}}, ensure_ascii=False))
    with pytest.raises(ValueError, match="id 不能为空"):
        load(json.dumps({"id": "", "input": "x", "source": "s",
                         "expected": {"hard_assertions": ["y"]}}, ensure_ascii=False))
    with pytest.raises(ValueError, match="hard_assertions"):
        load(json.dumps({"id": "a", "input": "x", "source": "s",
                         "expected": {"hard_assertions": []}}, ensure_ascii=False))
    with pytest.raises(ValueError, match="不可宽于"):
        load(json.dumps({"id": "a", "input": "x", "source": "s",
                         "authorization": "write",
                         "expected": {"hard_assertions": ["y"]}}, ensure_ascii=False))
    with pytest.raises(ValueError, match="budget"):
        load(json.dumps({"id": "a", "input": "x", "source": "s", "budget": 0,
                         "expected": {"hard_assertions": ["y"]}}, ensure_ascii=False))
    with pytest.raises(ValueError, match="重复"):
        load(_case("a"), _case("a"))
    with pytest.raises(ValueError, match="合法 JSON"):
        load("{broken")
    with pytest.raises(ValueError, match="为空"):
        load("")
    assert load(_case("a"), _case("b"))[0]["id"] == "a"   # 合法清单正常加载


# ---------- 硬断言机械面：子串 / 正则 / 证据锚点 ----------


def test_hard_assertions_mechanics():
    case = {
        "expected": {
            "hard_assertions": ["re:结论[:：]", "关键结论"],
            "evidence_required": True,
        },
    }
    checks, ok = check_assertions("结论：见 docs/spec.md，关键结论成立", case)
    assert ok and len(checks) == 3

    checks, ok = check_assertions("结论：没有锚点也没有关键", case)
    assert not ok
    assert checks[-1] == {"assertion": "(evidence anchor)", "ok": False}
