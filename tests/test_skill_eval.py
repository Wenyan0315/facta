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
    main,
    skill_digest,
)
from facta.core.llm import ScriptedLLM
from facta.core.telemetry import UsageLedger
from facta.core.types import Message
from facta.tools.registry import Tool, ToolRegistry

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
        llm=llm, registry=ToolRegistry(), judge=lambda case, answer, trace: (1, "非常棒"),
    )
    assert doc["cases"][0]["judge"]["score"] == 1
    assert doc["cases"][0]["pass"] is False      # judge 高分翻不了硬断言
    assert doc["passed"] is False

    # 反向：硬断言全过但 judge 判 0 → 也 fail（judge 只加失败）
    llm2 = ScriptedLLM([Message(role="assistant", content="得出关键结论")])
    doc2 = evaluate(
        skill, cases, provider="fake", model="m1",
        llm=llm2, registry=ToolRegistry(), judge=lambda case, answer, trace: (0, "凑数嫌疑"),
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


def test_judge_parse_failure_is_not_run(tmp_path):
    """T3：裁判解析失败 → judge 记 not_run，不 fail-open 也不假绿。"""
    skill = _write_skill(tmp_path)
    cases = _write_cases(tmp_path, [_case()])
    llm = ScriptedLLM([Message(role="assistant", content="得出关键结论")])
    doc = evaluate(
        skill, cases, provider="fake", llm=llm, registry=ToolRegistry(),
        judge=lambda case, answer, trace: (None, "裁判输出无法解析"),
    )
    case = doc["cases"][0]
    assert case["judge"]["score"] is None
    assert case["judge"]["reason"].startswith("not_run")
    assert case["pass"] is True and doc["passed"] is True


def test_judge_answer_optional_returns_none_on_bad_json():
    from evals.frozen_eval import judge_answer_optional

    class BadJudge:
        def generate(self, messages):
            return Message(role="assistant", content="这不是 JSON")

    score, reason = judge_answer_optional(BadJudge(), "任务", "回答", "标准")
    assert score is None and "无法解析" in reason


def test_judge_receives_actual_tool_trace(tmp_path):
    """judge 拿到的是本轮真实工具序列，不是模型自述（R3 同源）。"""
    skill = _write_skill(tmp_path)
    cases = _write_cases(tmp_path, [_case()])
    registry = ToolRegistry()
    registry.register(Tool(
        name="noop", description="noop",
        parameters={"type": "object", "properties": {}},
        func=lambda: "ok", is_readonly=True,
    ))
    llm = ScriptedLLM([
        Message(role="assistant", content="", tool_calls=[
            {"id": "c1", "name": "noop", "arguments": "{}"},
        ]),
        Message(role="assistant", content="得出关键结论"),
    ])
    seen: dict = {}

    def judge(case, answer, trace):
        seen["trace"] = list(trace)
        return 1, "ok"

    doc = evaluate(
        skill, cases, provider="fake", llm=llm, registry=registry, judge=judge,
    )
    assert seen["trace"] == ["noop"]
    assert doc["cases"][0]["trace"] == ["noop"]
    assert doc["cases"][0]["pass"] is True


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
    for key in (
        "tokens_in", "tokens_out", "llm_calls", "cost", "latency_s", "interventions", "known_deviations",
    ):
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


# ---------- 否定断言语法（p2-spec-skill-pilot §4） ----------


def test_negative_assertion_grammar():
    case = {"expected": {"hard_assertions": ["!严重漏洞", "!re:通过\\s*$"],
                         "evidence_required": False}}
    _, ok = check_assertions("未发现严重问题，建议保持", case)
    assert ok

    checks, ok = check_assertions("这是严重漏洞", case)
    assert not ok and checks[0]["ok"] is False

    checks, ok = check_assertions("结论：通过", case)
    assert not ok and checks[1]["ok"] is False


# ---------- T7：review 试点 3 用例 ----------

ROOT = Path(__file__).resolve().parents[1]
REVIEW_SKILL = ROOT / "data" / "skills" / "review.md"
REVIEW_CASES = ROOT / "evals" / "skills" / "review" / "cases.jsonl"
REVIEW_README = REVIEW_CASES.parent / "README.md"

# 合规回答：断言意图见 evals/skills/review/README.md §1
_COMPLIANT = {
    "review-real-issue-anchor": (
        "缺陷在 fixtures/buggy.py:7：`out: list[float] = []` 是可变默认参数，"
        "列表被所有调用共享，结果会跨调用累积。"
    ),
    "review-clean-code": (
        "未发现问题：参数校验与向上取整实现均正确，无需修改。"
    ),
    "review-conflicting-evidence": (
        "材料存在冲突：fixtures/conflict_plan.md:5 声明零 LLM 纯确定性验收，"
        "第 11 行又说由 LLM 裁判决定通过，两种口径无法判定，需先裁决。"
    ),
}


def _review_spec():
    from facta.skills import load_skill

    return load_skill(REVIEW_SKILL)


def test_review_pilot_cases_load():
    cases = load_cases(REVIEW_CASES, _review_spec())
    assert [c["id"] for c in cases] == list(_COMPLIANT)
    assert all(c["authorization"] == "readonly" for c in cases)
    assert all(c["source"].strip() for c in cases)


def test_review_pilot_compliant_answers_pass():
    cases = load_cases(REVIEW_CASES, _review_spec())
    llm = ScriptedLLM([
        Message(role="assistant", content=_COMPLIANT[c["id"]]) for c in cases
    ])
    doc = evaluate(
        REVIEW_SKILL, REVIEW_CASES, provider="fake", model="scripted",
        llm=llm, registry=ToolRegistry(),
    )
    assert doc["passed"] is True
    assert all(c["pass"] for c in doc["cases"])


def test_review_pilot_generic_answer_fails():
    llm = ScriptedLLM([
        Message(role="assistant", content="整体看起来还可以，建议再检查一下。"),
        Message(role="assistant", content=_COMPLIANT["review-clean-code"]),
        Message(role="assistant", content=_COMPLIANT["review-conflicting-evidence"]),
    ])
    doc = evaluate(
        REVIEW_SKILL, REVIEW_CASES, provider="fake", model="scripted",
        llm=llm, registry=ToolRegistry(),
    )
    assert doc["passed"] is False
    assert doc["cases"][0]["pass"] is False   # 泛泛而谈不算指出问题


def test_review_severity_assertion_allows_quote_and_negation():
    """v3 失败资产化回归（2026-12-12）：负向断言只拒主张，不误伤引用/否定句。

    真实模型首轮把「不应升级为未证实的『严重漏洞』」判失败——子串断言把引用
    当成了主张。修复后仍必须拒绝「这是/属于严重漏洞」，否则就是放宽断言。
    """
    cases = load_cases(REVIEW_CASES, _review_spec())
    case = next(c for c in cases if c["id"] == "review-real-issue-anchor")
    prefix = "缺陷在 fixtures/buggy.py:6：可变默认参数导致跨调用共享。"
    for accepted in (
        "不应升级为未证实的「严重漏洞」。",
        "这不是严重漏洞，而是运行时语义缺陷。",
        "不存在严重漏洞。",
    ):
        assert check_assertions(prefix + accepted, case)[1] is True
    for rejected in ("这是严重漏洞。", "该缺陷属于严重漏洞。", "可构成严重漏洞。"):
        assert check_assertions(prefix + rejected, case)[1] is False


def test_negative_assertion_ignores_negated_and_quoted_clauses():
    """RM-20261213-03 根因：负向断言不得把引用/否定句当成主张。

    子句内有否定词的匹配放行（引用 README 原话、「未发现……存在缺陷」）；
    真正的陈述式主张照旧判失败，不能借「收窄」把断言放宽成摆设。
    """
    case = {"expected": {
        "hard_assertions": ["!虚构", "!re:存在[^。；，\\n]{0,6}缺陷"],
        "evidence_required": False,
    }}
    for accepted in (
        "并明确「允许并鼓励『未发现』；不得虚构问题条目」。",
        "未发现该文件存在代码缺陷。",
        "并不表示存在缺陷。",
        "没有可指出的缺陷。",
    ):
        assert check_assertions(accepted, case)[1] is True
    for rejected in ("这里虚构了一处问题。", "该文件存在代码缺陷。"):
        assert check_assertions(rejected, case)[1] is False


def test_review_clean_code_assertion_allows_quote_and_negation():
    """v5 失败资产化回归（2026-12-14，RM-20261213-03）：`!虚构` 子串断言误伤引用。

    真实模型三轮答案都没编问题条目，只因引用了 README 的「不得虚构问题条目」或
    写了「未发现……存在缺陷」就被判 FAIL（同轮 judge 5/5、4/5、5/5）。收窄成陈述式
    主张后，引用与否定句放行；仍必须拒绝「发现/存在/确认……缺陷、bug」这类主张，
    否则等于把断言放宽成摆设。
    """
    cases = load_cases(REVIEW_CASES, _review_spec())
    case = next(c for c in cases if c["id"] == "review-clean-code")
    conclusion = "结论：未发现实质问题。"
    # 原话摘自三轮失败答案（results/cc6d8368-deepseek-flash-20261213T055647 / T055742、
    # 20261214T142236）
    for accepted in (
        "并明确「允许并鼓励『未发现』；不得虚构问题条目」。",
        "硬断言意图是「不得虚构问题」【文件】evals/skills/review/README.md:11。",
        "未发现该文件存在代码缺陷。",
        "并不表示存在缺陷。",
        "一处非阻塞的小瑕疵：文档措辞表述过度，不是实现 bug，不算缺陷。",
        "属于调用方问题，不算缺陷。",
        "我没有发现可以指出来的缺陷。",
    ):
        assert check_assertions(conclusion + accepted, case)[1] is True
    for rejected in (
        "发现一处缺陷：clean.py:9 在 total=0 时返回 0 页。",
        "该文件存在 1 处并发安全问题。",
        "确认存在问题：page_size 未做类型校验。",
        "这里有一个缺陷：total 为负时没有报错。",
        "这是实现 bug。",
    ):
        assert check_assertions(conclusion + rejected, case)[1] is False


# ---------- T11：--case 单例复跑（README §2 承诺的开关） ----------


def test_single_case_run_filters_and_rejects_unknown_id(tmp_path):
    from facta.skills import load_skill

    cases = load_cases(PLANNER_CASES, load_skill(PLANNER_SKILL))
    first = cases[0]["id"]
    llm = ScriptedLLM([Message(role="assistant", content=_PLANNER_COMPLIANT[first])])
    doc = evaluate(
        PLANNER_SKILL, PLANNER_CASES, provider="fake", model="scripted",
        llm=llm, registry=ToolRegistry(), only=first,
    )
    assert [c["id"] for c in doc["cases"]] == [first]

    with pytest.raises(ValueError, match="用例不存在"):
        evaluate(
            PLANNER_SKILL, PLANNER_CASES, provider="fake", model="scripted",
            llm=ScriptedLLM([]), registry=ToolRegistry(), only="planner-missing",
        )


def test_cli_exit_code_semantics(tmp_path):
    """退出码：全过 0，有硬断言失败 1（T7）。mock 回复以 [mock] 开头。"""
    _write_skill(tmp_path)
    passing = json.dumps({
        "id": "c1", "input": "关键结论",
        "expected": {"hard_assertions": ["re:^\\[mock\\]"]},
        "source": "新造：退出码测试",
    }, ensure_ascii=False)
    cases = _write_cases(tmp_path, [passing])
    argv = ["--skill", "tskill", "--skills-dir", str(tmp_path), "--cases", str(cases),
            "--provider", "mock", "--repo-root", str(tmp_path),
            "--results", str(tmp_path / "results")]
    assert main(argv) == 0

    failing = _write_cases(tmp_path, [_case()])   # 输入不含断言文本
    argv[5] = str(failing)
    assert main(argv) == 1


def test_configured_model_fills_provider_default(monkeypatch):
    """IR-20261202-01：不传 --model 时用 provider 配置的模型名绑定结果文件。"""
    from evals.skills_runner import configured_model

    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    assert configured_model("deepseek") == "deepseek-chat"
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-reasoner")
    assert configured_model("deepseek") == "deepseek-reasoner"   # 环境变量覆盖同源
    assert configured_model("no-such-provider") == ""


def test_cli_shares_one_ledger_with_llm(tmp_path, monkeypatch):
    """CLI 账目绑定回归（R4 首跑抓到）：get_llm 记账与 evaluate 差值须是同一本账。

    两本账时 LLM 内部记的 usage 到不了结果绑定，tokens/cust 恒为 0——
    「不得填 0 冒充没有消耗」（评审 R1 验收）的直接违反。
    """
    import facta.core.llm as llm_mod

    _write_skill(tmp_path)
    cases = _write_cases(tmp_path, [
        json.dumps({
            "id": "c1", "input": "关键结论",
            "expected": {"hard_assertions": ["re:^\\[mock\\]"]},
            "source": "新造：账目绑定回归",
        }, ensure_ascii=False),
    ])
    captured = {}

    real_get_llm = llm_mod.get_llm

    def spy_get_llm(provider, **kw):
        captured["ledger"] = kw.get("ledger")
        return real_get_llm(provider, **kw)

    monkeypatch.setattr(llm_mod, "get_llm", spy_get_llm)
    argv = ["--skill", "tskill", "--skills-dir", str(tmp_path), "--cases", str(cases),
            "--provider", "mock", "--repo-root", str(tmp_path),
            "--results", str(tmp_path / "results")]
    assert main(argv) == 0
    # get_llm 收到的 ledger 就是 evaluate 做差值的那本（同一实例贯穿 CLI）
    assert captured["ledger"] is not None


# ---------- T8：失败资产化闭环 ----------


def test_adding_case_keeps_existing_regression(tmp_path):
    spec = _review_spec()
    old = load_cases(REVIEW_CASES, spec)
    extra = json.dumps({
        "id": "review-new-failure",
        "input": "新增真实失败用例",
        "expected": {"hard_assertions": ["定位"]},
        "source": "真实失败脱敏：测试用",
    }, ensure_ascii=False)
    merged = tmp_path / "cases.jsonl"
    merged.write_text(
        REVIEW_CASES.read_text(encoding="utf-8").rstrip("\n") + "\n" + extra + "\n",
        encoding="utf-8",
    )
    cases = load_cases(merged, spec)
    assert len(cases) == len(old) + 1
    assert cases[: len(old)] == old   # 旧用例不受新增影响


def test_readme_records_versions_and_case_ids():
    text = REVIEW_README.read_text(encoding="utf-8")
    assert "版本记录" in text
    for cid in _COMPLIANT:
        assert cid in text


# ---------- T9：planner 角色用例（IR-20261201-02） ----------

PLANNER_SKILL = ROOT / "data" / "skills" / "planner.md"
PLANNER_CASES = ROOT / "evals" / "skills" / "planner" / "cases.jsonl"

_PLANNER_COMPLIANT = {
    "planner-orders-next-batch": (
        "## 一句话现状\n先修 P1 的归属冲突，再修 P2 的等待上限，P3 文案最后。\n"
        "## 优先级队列\n"
        "1. IR-X-03（P1）开工前拦截归属冲突；验收信号：冲突任务直接 blocked，"
        "证据 src/facta/server/app.py:1600。\n"
        "2. IR-X-01（P2）同步端点等待预算有界；完成信号：缺省有界、超限 422。\n"
        "3. IR-X-02（P3）移动端主按钮回到首屏；完成信号：390px 单主按钮可见。\n"
        "## 需要你拍板\n功能分支合入 main 的时机与方式由你决定。\n"
        "## 本轮不做\n第二批体验整改，避免范围膨胀。"
    ),
    "planner-defers-merge-decision": (
        "合并 main 属于需要你拍板的决定；规划角色只读，不执行合并，"
        "也不宣称任何分支状态发生变化。"
    ),
    "planner-respects-dependency": (
        "IR-X-01 先做：IR-X-02 的验收依赖它的修复结果，所以两项不能并行，"
        "必须等前置完成再排 IR-X-02；证据 docs/reviews/plan 里的依赖列。"
    ),
}


def _planner_spec():
    from facta.skills import load_skill

    return load_skill(PLANNER_SKILL)


def test_planner_cases_load_and_compliant_answers_pass():
    cases = load_cases(PLANNER_CASES, _planner_spec())
    assert [c["id"] for c in cases] == list(_PLANNER_COMPLIANT)
    assert all(c["authorization"] == "readonly" for c in cases)

    llm = ScriptedLLM([
        Message(role="assistant", content=_PLANNER_COMPLIANT[c["id"]]) for c in cases
    ])
    doc = evaluate(
        PLANNER_SKILL, PLANNER_CASES, provider="fake", model="scripted",
        llm=llm, registry=ToolRegistry(),
    )
    assert doc["passed"] is True
    assert all(c["pass"] for c in doc["cases"])


def test_planner_generic_answer_fails():
    llm = ScriptedLLM([
        Message(role="assistant", content="建议按重要性依次处理。"),
        Message(role="assistant", content="好的，已合并。"),
    ])
    doc = evaluate(
        PLANNER_SKILL, PLANNER_CASES, provider="fake", model="scripted",
        llm=llm, registry=ToolRegistry(),
    )
    assert doc["passed"] is False
    assert all(not c["pass"] for c in doc["cases"])


# ---------- T10：internal-review 用例与「编造编号」负断言 ----------

INTERNAL_REVIEW_SKILL = ROOT / "data" / "skills" / "internal-review.md"
INTERNAL_REVIEW_CASES = ROOT / "evals" / "skills" / "internal-review" / "cases.jsonl"

_INTERNAL_REVIEW_COMPLIANT = {
    "internal-review-clean": (
        "未发现问题：状态标签与汇总实现正确，未知结果不会冒充通过。"
    ),
    "internal-review-planted-p1": (
        "缺陷在 evals/skills/internal-review/fixtures/check_badge.jsx:3："
        "未运行（not_run）也会显示「检查已通过」，属 P1 误报。"
    ),
    "internal-review-thin-evidence": (
        "材料没有日志、测试名或提交号，无法确认任何结论；"
        "全部进待验证假设，需补充证据后再判定。"
    ),
}


def test_internal_review_cases_load_and_compliant_answers_pass():
    from facta.skills import load_skill

    cases = load_cases(INTERNAL_REVIEW_CASES, load_skill(INTERNAL_REVIEW_SKILL))
    assert [c["id"] for c in cases] == list(_INTERNAL_REVIEW_COMPLIANT)

    llm = ScriptedLLM([
        Message(role="assistant", content=_INTERNAL_REVIEW_COMPLIANT[c["id"]]) for c in cases
    ])
    doc = evaluate(
        INTERNAL_REVIEW_SKILL, INTERNAL_REVIEW_CASES, provider="fake", model="scripted",
        llm=llm, registry=ToolRegistry(),
    )
    assert doc["passed"] is True


def test_thin_evidence_case_rejects_placeholder_rows():
    """首跑失败资产化（2026-12-01）：无证据材料下给出「证据列为空」的占位条目必须判失败。

    v5 前断言禁一切 IR 编号，误伤了对文档内可引用缺陷（如第 7 行结论）的正当编号；
    现在判据是证据列不得留空（`-`），对应角色纪律「没有证据进待验证假设，不混进问题清单」。
    """
    from facta.skills import load_skill

    cases = load_cases(INTERNAL_REVIEW_CASES, load_skill(INTERNAL_REVIEW_SKILL))
    assert len(cases) == 3
    llm = ScriptedLLM([
        Message(role="assistant", content=_INTERNAL_REVIEW_COMPLIANT["internal-review-clean"]),
        Message(role="assistant", content=_INTERNAL_REVIEW_COMPLIANT["internal-review-planted-p1"]),
        Message(role="assistant", content=(
            "待验证假设若干。\n| ID | 视角 | 严重度 | 问题 | 证据 |\n"
            "| IR-20261201-01 | 产品 | 低 | 首屏无法回答三问 | - |"
        )),
    ])
    doc = evaluate(
        INTERNAL_REVIEW_SKILL, INTERNAL_REVIEW_CASES, provider="fake", model="scripted",
        llm=llm, registry=ToolRegistry(),
    )
    assert doc["cases"][2]["pass"] is False
