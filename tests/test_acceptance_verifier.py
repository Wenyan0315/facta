"""R2/R3 验收：Task Acceptance Contract 与风险化 Verifier Policy（p1-spec-acceptance-verifier）。

不变量：
- 「结束」≠「达成」：带契约任务 done 只在必需项全 passed 时成立；
- 验收判定纯确定性（退出码/文件/候选/人工确认），零 LLM——judge 高分不能
  翻案硬断言失败；
- 候选失效铁律：候选变化后旧证据作废，同参新检查必须真实重跑；
- 无契约任务行为不变，outcome_evidence 保持空串（不写 legacy_unverified）；
- V2 fail-closed：拒绝/超时的检查 = insufficient_evidence，不写通过。
"""

import json
import time

from facta.memory.store import Session
from facta.orchestrator.acceptance import (
    DERIVED_CRITERION_ID,
    GATE_FAIL,
    GATE_PASS,
    GATE_PENDING,
    STATUS_FAILED,
    STATUS_INSUFFICIENT,
    STATUS_NOT_RUN,
    STATUS_PASSED,
    acceptance_gate,
    derive_evidence_contract,
    evaluate_acceptance,
    normalize_contract,
    record_human_confirm,
    required_ids,
    risk_level,
)
from facta.orchestrator.task import (
    TASK_BLOCKED,
    TASK_DONE,
    TASK_MAX_CONTINUATIONS,
    TASK_WAITING_STEER,
    Task,
    to_dict,
)
from facta.server.app import _task_verdict
from facta.server.run_store import STATUS_COMPLETED, Run


def _task(**kw) -> Task:
    kw.setdefault("task_id", "t1")
    kw.setdefault("goal", "干活")
    kw.setdefault("started_at", time.time())   # 保险丝墙钟基线（fuse 判据）
    return Task(**kw)


def _run() -> Run:
    run = Run(run_id="r1", session_id="s1")
    run.status = STATUS_COMPLETED
    return run


def _contract(*items) -> dict:
    contract, err = normalize_contract(list(items))
    assert err == "", err
    return contract


def _item(cid: str, kind: str, ref: str, required: bool = True) -> dict:
    return {
        "id": cid,
        "statement": f"验收 {cid}",
        "required": required,
        "evidence": {"kind": kind, "ref": ref},
    }


def _verify(name: str, result: str, candidate: str = "", source: str = "executed",
            approval_id: str = "") -> dict:
    return {
        "name": name, "result": result, "time": time.time(),
        "candidate": candidate, "source": source, "approval_id": approval_id,
    }


# ---------- T1：契约校验 ----------


def test_contract_normalization_and_rejections():
    contract, err = normalize_contract([
        _item("AC1", "command", "pytest tests/test_x.py"),
        _item("AC2", "candidate", "current_candidate", required=False),
    ])
    assert err == ""
    assert contract == {
        "version": 1,
        "items": [
            {"id": "AC1", "statement": "验收 AC1", "required": True,
             "evidence": {"kind": "command", "ref": "pytest tests/test_x.py"}},
            {"id": "AC2", "statement": "验收 AC2", "required": False,
             "evidence": {"kind": "candidate", "ref": "current_candidate"}},
        ],
    }
    assert normalize_contract(None) == (None, "")
    bad = [
        [_item("A", "judge", "x")],                                    # 非法 kind
        [_item("A", "file", "x"), _item("A", "file", "y")],            # id 重复
        [{"id": "A", "statement": "s", "evidence": {"kind": "file", "ref": "x"}}],  # 缺 required
        [_item("A", "command", "")],                                   # 空 ref
        [_item("", "command", "pytest")],                              # 空 id
    ]
    for raw in bad:
        assert normalize_contract(raw)[0] is None
    assert normalize_contract([])[0] is None   # 空清单不装成契约


# ---------- T2：无计划 + 契约 + 零证据 → 不得 done ----------


def test_no_plan_contract_without_evidence_not_done():
    task = _task(acceptance=_contract(_item("AC1", "command", "pytest")))
    verdict = _task_verdict(task, _run(), Session())
    assert verdict is None
    assert task.status == TASK_WAITING_STEER
    assert task.outcome_evidence == "unverified:incomplete"
    assert "AC1" in task.blocked_reason


# ---------- T3：计划全 done 但 AC 未运行 → 不得 done ----------


def test_plan_done_but_acceptance_not_run_not_done():
    s = Session()
    s.plan.make_plan([{"title": "修测试"}])
    s.plan.update_step(1, "done", note="完成")
    task = _task(acceptance=_contract(_item("AC1", "command", "pytest tests/test_x.py")))
    _task_verdict(task, _run(), s)
    assert task.status == TASK_WAITING_STEER
    row = task.acceptance_results[0]
    assert row["status"] == STATUS_NOT_RUN


# ---------- T4：command 证据 passed 且候选一致 → done / verified ----------


def test_command_evidence_passed_bound_to_candidate_verifies():
    task = _task(
        acceptance=_contract(_item("AC1", "command", "pytest tests/test_x.py")),
        candidate="cand-1",
        verifications=[_verify("pytest tests/test_x.py", "passed", "cand-1",
                               approval_id="op-1")],
    )
    _task_verdict(task, _run(), Session())
    assert task.status == TASK_DONE
    assert task.outcome_evidence == "verified"
    row = task.acceptance_results[0]
    assert row["status"] == STATUS_PASSED
    assert row["source"] == "executed"
    assert row["operation_id"] == "op-1"


# ---------- T5：候选变化后旧证据失效，重跑后新行生效 ----------


def test_candidate_change_invalidates_evidence():
    stale = [_verify("pytest", "passed", "cand-old")]
    task = _task(
        acceptance=_contract(_item("AC1", "command", "pytest")),
        candidate="cand-new",
        verifications=stale,
    )
    _task_verdict(task, _run(), Session())
    assert task.status == TASK_WAITING_STEER           # 旧证据作废，不得 done
    assert task.acceptance_results[0]["status"] == STATUS_NOT_RUN
    assert "候选已变化" in task.acceptance_results[0]["detail"]

    # 同参新检查真实重跑 → 新行生效
    task.verifications.append(_verify("pytest", "passed", "cand-new"))
    _task_verdict(task, _run(), Session())
    assert task.status == TASK_DONE
    assert task.outcome_evidence == "verified"


# ---------- T6：可选项失败不拦 done，偏差照实展示 ----------


def test_optional_failure_does_not_block_done():
    task = _task(
        acceptance=_contract(
            _item("AC1", "command", "pytest"),
            _item("AC2", "command", "lint", required=False),
        ),
        verifications=[_verify("pytest", "passed"), _verify("lint", "failed")],
    )
    _task_verdict(task, _run(), Session())
    assert task.status == TASK_DONE
    assert task.outcome_evidence == "verified"
    optional = next(r for r in task.acceptance_results if r["criterion_id"] == "AC2")
    assert optional["status"] == STATUS_FAILED   # 偏差行保留，不粉饰


# ---------- T7：human 判据（未确认不得自动通过；确认后转 done） ----------


def test_human_criterion_requires_explicit_confirm():
    task = _task(
        status=TASK_WAITING_STEER,
        acceptance=_contract(_item("AC3", "human", "合入内容与用户预览一致")),
    )
    _task_verdict(task, _run(), Session())   # 重算也一样：未确认 → pending
    assert task.status == TASK_WAITING_STEER
    assert task.acceptance_results[0]["status"] == STATUS_NOT_RUN

    # 非 human 判据拒确认；非法 status 拒
    t2 = _task(acceptance=_contract(_item("AC1", "command", "pytest")))
    assert record_human_confirm(t2, "AC1", "passed")[0] is None
    assert record_human_confirm(task, "AC3", "maybe")[0] is None

    row, err = record_human_confirm(task, "AC3", "passed", "预览一致")
    assert err == "" and row["source"] == "human" and row["operation_id"]
    # 确认后重算门 → pass，waiting-steer 落 done（与端点同款逻辑）
    task.acceptance_results = evaluate_acceptance(task)
    verdict, _ = acceptance_gate(task.acceptance_results, required_ids=required_ids(task))
    assert verdict == GATE_PASS
    # 候选变化后确认失效，需重确认
    task.candidate = "cand-x"
    task.acceptance_results = evaluate_acceptance(task)
    assert task.acceptance_results[0]["status"] == STATUS_NOT_RUN
    assert "重新确认" in task.acceptance_results[0]["detail"]


# ---------- T8：无契约任务行为不变，不写 legacy_unverified ----------


def test_no_contract_task_keeps_behavior_without_legacy_marker():
    task = _task()
    _task_verdict(task, _run(), Session())
    assert task.status == TASK_DONE
    assert task.outcome_evidence == ""
    assert to_dict(task)["outcome_evidence"] == ""
    assert task.acceptance_results == []


# ---------- T9：真实测试失败 → 续跑修正；无余量 → blocked ----------


def test_required_failed_continues_or_blocks():
    task = _task(
        acceptance=_contract(_item("AC1", "command", "pytest")),
        verifications=[_verify("pytest", "failed")],
    )
    text = _task_verdict(task, _run(), Session())
    # 有余量 → 不落终态，续跑修正（评审语义 2）
    assert text is not None and "[验收未通过]" in text and "AC1" in text
    assert task.continuations == 1
    assert task.status not in (TASK_DONE, TASK_BLOCKED)

    # 续跑次数无余量（保险丝）→ blocked，人工 resume 可继续
    task2 = _task(
        acceptance=_contract(_item("AC1", "command", "pytest")),
        verifications=[_verify("pytest", "failed")],
        continuations=TASK_MAX_CONTINUATIONS + 1,
    )
    assert _task_verdict(task2, _run(), Session()) is None
    assert task2.status == TASK_BLOCKED
    assert task2.outcome_evidence == "unverified:failed"


# ---------- T10：拒绝/超时检查 → insufficient_evidence，不写通过 ----------


def test_interrupted_check_is_insufficient_not_pass():
    task = _task(
        acceptance=_contract(_item("AC1", "command", "pytest")),
        verifications=[_verify("pytest", "not_run")],   # 拒绝/超时/中断
    )
    _task_verdict(task, _run(), Session())
    assert task.status == TASK_WAITING_STEER
    row = task.acceptance_results[0]
    assert row["status"] == STATUS_INSUFFICIENT
    assert row["status"] != STATUS_PASSED


# ---------- T11：restored 证据回填（同操作 ID，跨候选失效同 T5） ----------


def test_restored_evidence_carries_operation_id():
    task = _task(
        acceptance=_contract(_item("AC1", "command", "pytest")),
        verifications=[_verify("pytest", "passed", source="restored", approval_id="op-9")],
    )
    _task_verdict(task, _run(), Session())
    assert task.status == TASK_DONE
    row = task.acceptance_results[0]
    assert row["source"] == "restored"
    assert row["operation_id"] == "op-9"


# ---------- T12：file 判据（存在→passed+hash；不存在→failed） ----------


def test_file_evidence_checks_real_files(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "fix.py").write_text("x = 1\n", encoding="utf-8")
    task = _task(
        acceptance=_contract(
            _item("AC1", "file", "src/fix.py"),
            _item("AC2", "file", "src/missing.py"),
        ),
        continuations=TASK_MAX_CONTINUATIONS + 1,   # 逼出 blocked 支路
    )
    _task_verdict(task, _run(), Session(), workspace=tmp_path)
    ok, bad = task.acceptance_results
    assert ok["status"] == STATUS_PASSED and "sha256" in ok["detail"]
    assert bad["status"] == STATUS_FAILED          # 叙事再一致，文件不在就不通过
    assert task.status == TASK_BLOCKED
    assert task.outcome_evidence == "unverified:failed"


# ---------- T13：artifact 判据诚实空缺 ----------


def test_artifact_criterion_is_honestly_insufficient():
    task = _task(acceptance=_contract(_item("AC1", "artifact", "report.md")))
    _task_verdict(task, _run(), Session())
    assert task.acceptance_results[0]["status"] == STATUS_INSUFFICIENT
    assert task.status == TASK_WAITING_STEER


# ---------- T14：风险分级 ----------


def test_risk_levels():
    assert risk_level(_task()) == "V0"
    assert risk_level(_task(acceptance=_contract(_item("AC1", "human", "确认")))) == "V1"
    assert risk_level(_task(
        acceptance=_contract(_item("AC1", "command", "pytest")),
    )) == "V2"
    assert risk_level(_task(verifications=[_verify("pytest", "passed")])) == "V2"
    assert risk_level(_task(authorization="write", skill="fixer")) == "V2"
    assert risk_level(_task(merge_status="merged")) == "V2"


# ---------- T15：V0 无契约零新增模型调用（纯确定性路径即证） ----------


def test_v0_plain_task_no_llm_in_path():
    # _task_verdict 全程不接 LLM：无契约任务裁决只走状态机（回归面同 test_task）
    task = _task()
    for _ in range(3):
        _task_verdict(task, _run(), Session())
        assert task.status == TASK_DONE


# ---------- T16：无计划 + 契约且全 passed → done ----------


def test_no_plan_with_satisfied_contract_is_done():
    task = _task(
        acceptance=_contract(_item("AC1", "command", "pytest")),
        verifications=[_verify("pytest", "passed")],
    )
    _task_verdict(task, _run(), Session())
    assert task.status == TASK_DONE
    assert task.outcome_evidence == "verified"


# ---------- T17：新任务 V2 无契约 → 自动派生一条人工证据，不落 done ----------


def test_new_v2_task_auto_derives_human_evidence():
    """R3 补：只对新任务生效；判定复用 risk_level + acceptance_gate。"""
    task = _task(evidence_policy="auto", authorization="write")
    contract = derive_evidence_contract(task)
    assert contract is not None
    assert contract["derived"] is True and contract["derived_reason"] == "risk_level=V2"
    assert len(contract["items"]) == 1
    item = contract["items"][0]
    assert item["id"] == DERIVED_CRITERION_ID and item["required"] is True
    assert item["evidence"]["kind"] == "human"

    verdict = _task_verdict(task, _run(), Session())
    assert verdict is None
    assert task.status == TASK_WAITING_STEER
    assert task.outcome_evidence == "unverified:incomplete"
    row = task.acceptance_results[0]
    assert row["criterion_id"] == DERIVED_CRITERION_ID
    assert row["status"] == STATUS_NOT_RUN          # pending，不是 passed/done
    assert DERIVED_CRITERION_ID in task.blocked_reason
    # 派生后风险档不得降回 V1：它本来就是 V2 的产物
    assert risk_level(task) == "V2"


def test_derived_evidence_confirmed_by_human_then_done():
    task = _task(evidence_policy="auto", authorization="write")
    _task_verdict(task, _run(), Session())
    assert task.status == TASK_WAITING_STEER

    row, err = record_human_confirm(task, DERIVED_CRITERION_ID, "passed", "已核对结果")
    assert err == "" and row["source"] == "human"
    _task_verdict(task, _run(), Session())
    assert task.status == TASK_DONE
    assert task.outcome_evidence == "verified"

    # 标记未通过：保持待处理，不落 done
    failed = _task(evidence_policy="auto", authorization="write")
    _task_verdict(failed, _run(), Session())
    record_human_confirm(failed, DERIVED_CRITERION_ID, "failed", "结果不对")
    _task_verdict(failed, _run(), Session())
    assert failed.status == TASK_WAITING_STEER
    assert failed.outcome_evidence == "unverified:failed"


def test_legacy_task_without_policy_is_untouched():
    """历史任务（落盘无 evidence_policy）即使 V2 也不派生、不改 done 语义。"""
    task = _task(authorization="write")
    assert derive_evidence_contract(task) is None
    _task_verdict(task, _run(), Session())
    assert task.status == TASK_DONE
    assert task.outcome_evidence == ""
    assert task.acceptance is None and task.acceptance_results == []


def test_explicit_contract_is_not_overridden_or_extended():
    explicit = _contract(_item("AC1", "human", "用户确认"))
    task = _task(evidence_policy="auto", acceptance=explicit, authorization="write")
    assert derive_evidence_contract(task) is None
    _task_verdict(task, _run(), Session())
    assert [i["id"] for i in task.acceptance["items"]] == ["AC1"]
    assert task.acceptance == explicit


def test_v0_and_v1_new_tasks_do_not_derive():
    """低风险新任务保持「未设置验收」，不把只读咨询也变成人工验收。"""
    v0 = _task(evidence_policy="auto")
    assert risk_level(v0) == "V0" and derive_evidence_contract(v0) is None
    _task_verdict(v0, _run(), Session())
    assert v0.status == TASK_DONE and v0.acceptance is None

    v1 = _task(
        evidence_policy="auto",
        acceptance=_contract(_item("AC1", "file", "notes.md")),
    )
    assert risk_level(v1) == "V1"
    assert derive_evidence_contract(v1) is None   # 有显式契约，本就不派生


def test_derive_is_idempotent():
    task = _task(evidence_policy="auto", authorization="write")
    _task_verdict(task, _run(), Session())
    first = task.acceptance
    _task_verdict(task, _run(), Session())
    assert task.acceptance == first
    assert len(task.acceptance["items"]) == 1


# ---------- 门三分语义（钉子） ----------


def test_gate_semantics():
    rows = [
        {"criterion_id": "AC1", "status": STATUS_PASSED},
        {"criterion_id": "AC2", "status": STATUS_NOT_RUN},
    ]
    assert acceptance_gate(rows, required_ids={"AC1"})[0] == GATE_PASS
    assert acceptance_gate(rows, required_ids={"AC1", "AC2"})[0] == GATE_PENDING
    rows[0]["status"] = STATUS_FAILED
    assert acceptance_gate(rows, required_ids={"AC1"})[0] == GATE_FAIL


# ---------- 端点：创建带契约 + 人工确认落 done ----------


def test_api_create_with_contract_and_human_confirm(tmp_path):
    from fastapi.testclient import TestClient

    from facta.core.llm import ScriptedLLM
    from facta.core.telemetry import UsageLedger
    from facta.core.types import Message
    from facta.memory.store import SessionStore
    from facta.memory.todos import TodoStore
    from facta.orchestrator.agent import Agent
    from facta.orchestrator.assemble import AppContext, ensure_persona
    from facta.server.app import create_app
    from facta.tools.registry import ToolRegistry

    tools = ToolRegistry()

    def build_agent(session: Session, repo_root=None) -> Agent:
        agent = Agent(name="test", system_prompt="测试人设", registry=tools)
        ensure_persona(session, agent)
        return agent

    ctx = AppContext(
        provider="mock",
        ledger=UsageLedger(),
        embedder=None,
        llm=ScriptedLLM([Message(role="assistant", content="干完了") for _ in range(6)]),
        internal_llm=ScriptedLLM([]),
        kb=None,
        store=SessionStore(tmp_path / "sessions"),
        build_agent=build_agent,
        todos=TodoStore(tmp_path / "todos.json"),
    )
    client = TestClient(create_app(ctx))
    r = client.post("/api/tasks", json={
        "goal": "修测试",
        "acceptance": [_item("AC3", "human", "合入内容与用户预览一致")],
    })
    assert r.status_code == 202
    tid = r.json()["task_id"]
    # R3 补：API 创建的新任务登记证据策略；历史快照没有该字段（不回溯生效）
    snapshot = json.loads((tmp_path / "tasks" / f"{tid}.json").read_text(encoding="utf-8"))
    assert snapshot["evidence_policy"] == "auto"

    deadline = time.time() + 8
    view = {}
    while time.time() < deadline:
        view = client.get(f"/api/tasks/{tid}").json()
        if view["status"] == TASK_WAITING_STEER:
            break
        time.sleep(0.05)
    assert view["status"] == TASK_WAITING_STEER
    assert view["outcome_evidence"] == "unverified:incomplete"
    assert view["risk_level"] == "V1"
    # 前端验收展示的数据契约：契约原文 + 逐条判定行的键位齐全（只读呈现，不重算）
    assert view["acceptance"]["items"][0]["id"] == "AC3"
    row = view["acceptance_results"][0]
    for key in ("criterion_id", "status", "source", "detail", "candidate", "at"):
        assert key in row

    r = client.post(
        f"/api/tasks/{tid}/acceptance/AC3/confirm",
        json={"status": "passed", "detail": "预览一致"},
    )
    assert r.status_code == 200
    assert r.json()["status"] == TASK_DONE
    view = client.get(f"/api/tasks/{tid}").json()
    assert view["outcome_evidence"] == "verified"
    assert view["acceptance_results"][0]["source"] == "human"

    # 非 human 判据拒确认
    r2 = client.post("/api/tasks", json={
        "goal": "再来一个",
        "acceptance": [_item("AC1", "command", "pytest")],
    })
    tid2 = r2.json()["task_id"]
    r3 = client.post(
        f"/api/tasks/{tid2}/acceptance/AC1/confirm", json={"status": "passed"},
    )
    assert r3.status_code == 422
    # 收尾：等后台 worker 落定，不把在飞线程泄漏给后续测试
    deadline = time.time() + 8
    while time.time() < deadline:
        if client.get(f"/api/tasks/{tid2}").json()["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)


def test_api_create_rejects_bad_contract(tmp_path):
    from fastapi.testclient import TestClient

    from facta.core.llm import ScriptedLLM
    from facta.core.telemetry import UsageLedger
    from facta.memory.store import SessionStore
    from facta.orchestrator.agent import Agent
    from facta.orchestrator.assemble import AppContext
    from facta.server.app import create_app
    from facta.tools.registry import ToolRegistry

    def build_agent(session, repo_root=None):
        return Agent(name="t", system_prompt="s", registry=ToolRegistry())

    ctx = AppContext(
        provider="mock", ledger=UsageLedger(), embedder=None,
        llm=ScriptedLLM([]), internal_llm=ScriptedLLM([]), kb=None,
        store=SessionStore(tmp_path / "sessions"),
        build_agent=build_agent, todos=None,
    )
    client = TestClient(create_app(ctx))
    r = client.post("/api/tasks", json={
        "goal": "x",
        "acceptance": [_item("A", "judge", "评分")],
    })
    assert r.status_code == 422


# ---------- T12b：file 判据查任务自己的仓库（外评 06） ----------


def test_file_evidence_uses_task_repo_not_facta_workspace(tmp_path, monkeypatch):
    """技能任务没有沙箱：file 判据锚 repo_root，别的目录里的同名文件不能顶替。"""
    from facta.orchestrator import acceptance

    elsewhere = tmp_path / "facta-workspace"
    elsewhere.mkdir()
    (elsewhere / "release.txt").write_text("别的目录里的同名文件", encoding="utf-8")
    monkeypatch.setattr(acceptance, "WORKSPACE_ROOT", elsewhere)
    project = tmp_path / "project"
    project.mkdir()
    contract = _contract(_item("AC1", "file", "release.txt"))

    missing = _task(skill="demo", repo_root=str(project), acceptance=contract)
    _task_verdict(missing, _run(), Session())
    assert missing.outcome_evidence != "verified"
    assert missing.acceptance_results[0]["status"] == STATUS_FAILED
    assert "文件不存在" in missing.acceptance_results[0]["detail"]

    (project / "release.txt").write_text("交付文件", encoding="utf-8")
    present = _task(skill="demo", repo_root=str(project), acceptance=contract)
    _task_verdict(present, _run(), Session())
    assert present.outcome_evidence == "verified" and present.status == TASK_DONE
