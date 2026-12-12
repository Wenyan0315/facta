"""R2/R3：Task Acceptance Contract 与风险化 Verifier Policy（p1-spec-acceptance-verifier）。

区分「结束」与「达成」：契约（可选、创建时固定）给出验收条件，本模块在任务
裁决时用**真实证据**逐条判定，done 只在必需项全过时成立。

三条设计纪律：
- 纯确定性，零 LLM：退出码、文件事实、候选绑定、人工确认是仅有的证据源。
  叙事回验（tools/plan.py 的 _verify_delivery）不参与 done 判定——真实测试
  失败时 judge 高分不能翻案。
- 候选失效铁律：command/human 证据绑定 candidate，候选变化后证据作废，
  同参新检查必须真实重跑（P0-3「同参新操作不复用旧结果」同源）。
- 不建平行证据链：运行事实唯一真值源仍是 Task.verifications（executed/
  restored/unknown，app._verify_track / _restore_verifications 记录）；
  acceptance_results 是裁决时的**判定记录**，由本模块推导并落盘。

分层：本模块鸭子类型读 Task 字段，不 import task.py（与 should_continue
同款分层纪律）；_task_verdict（app.py）是唯一消费点。
"""

from __future__ import annotations

import hashlib
import time
import uuid
from pathlib import Path
from typing import Any

from facta.paths import WORKSPACE_ROOT

CONTRACT_VERSION = 1

# 判据状态（评审 R2 结果形状）：insufficient_evidence 与 passed/failed 三分，
# 不可折叠成成功——拒绝/超时/解析失败就是「证据不足」。
STATUS_PASSED = "passed"
STATUS_FAILED = "failed"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_NOT_RUN = "not_run"

EVIDENCE_KINDS = ("command", "file", "candidate", "artifact", "human")

# 门三分：pass=必需项全过；fail=有必需项硬失败；pending=证据不足/未运行。
GATE_PASS = "pass"
GATE_FAIL = "fail"
GATE_PENDING = "pending"


def normalize_contract(raw: list | None) -> tuple[dict | None, str]:
    """校验并归一化契约清单 → ({version, items}, "") 或 (None, 错误串)。

    创建时显式给定、首版不可修改（不可改 = 版本历史要求天然满足）；
    required 必须显式给布尔，不猜缺省——契约是用户拍板的验收条件。
    """
    if raw is None:
        return None, ""
    if not isinstance(raw, list) or not raw:
        return None, "acceptance 必须是非空清单（或省略表示无契约）"
    items: list[dict] = []
    seen: set[str] = set()
    for i, entry in enumerate(raw):
        if not isinstance(entry, dict):
            return None, f"acceptance[{i}] 必须是对象"
        cid = str(entry.get("id") or "").strip()
        statement = str(entry.get("statement") or "").strip()
        required = entry.get("required")
        evidence = entry.get("evidence")
        if not cid:
            return None, f"acceptance[{i}].id 不能为空"
        if cid in seen:
            return None, f"acceptance[{i}].id 重复：{cid}"
        seen.add(cid)
        if not statement:
            return None, f"acceptance[{i}].statement 不能为空"
        if not isinstance(required, bool):
            return None, f"acceptance[{i}].required 必须显式给布尔值"
        if not isinstance(evidence, dict):
            return None, f"acceptance[{i}].evidence 必须是对象"
        kind = str(evidence.get("kind") or "").strip()
        ref = str(evidence.get("ref") or "").strip()
        if kind not in EVIDENCE_KINDS:
            return None, f"acceptance[{i}].evidence.kind 非法：{kind!r}（可用：{list(EVIDENCE_KINDS)}）"
        if not ref:
            return None, f"acceptance[{i}].evidence.ref 不能为空"
        items.append({
            "id": cid,
            "statement": statement,
            "required": required,
            "evidence": {"kind": kind, "ref": ref},
        })
    return {"version": CONTRACT_VERSION, "items": items}, ""


def _row(
    cid: str,
    status: str,
    detail: str,
    *,
    source: str = "legacy",
    operation_id: str = "",
    candidate: str = "",
    at: float | None = None,
) -> dict:
    return {
        "criterion_id": cid,
        "status": status,
        "source": source,
        "operation_id": operation_id,
        "candidate": candidate,
        "artifact_refs": [],
        "detail": detail,
        "at": time.time() if at is None else at,
    }


def _command_row(item: dict, task: Any) -> dict:
    """command 证据：采信 Task.verifications 的最新有效记录，候选失效铁律在此收口。"""
    cid, ref = item["id"], item["evidence"]["ref"]
    current = task.candidate or ""
    rows = [v for v in task.verifications if v.get("name") == ref]
    if not rows:
        return _row(cid, STATUS_NOT_RUN, "未运行：无该命令的检查记录")
    executed = [
        v for v in rows
        if v.get("source") in ("executed", "restored") and v.get("result") in ("passed", "failed")
    ]
    fresh = [v for v in executed if not current or v.get("candidate") == current]
    if fresh:
        best = max(fresh, key=lambda v: v.get("time", 0.0))
        return _row(
            cid, str(best.get("result")), f"检查记录：{ref}",
            source=str(best.get("source") or "executed"),
            operation_id=str(best.get("approval_id") or ""),
            candidate=str(best.get("candidate") or ""),
            at=float(best.get("time") or 0.0) or None,
        )
    if executed:
        return _row(cid, STATUS_NOT_RUN, "候选已变化，证据失效，需重跑")
    return _row(cid, STATUS_INSUFFICIENT, "检查未取得退出结果（拒绝/超时/中断）")


def _file_row(item: dict, workspace: Path | None) -> dict:
    """file 证据：判定时真实 stat + 内容摘要（hash/引用，不存全文）。"""
    cid, ref = item["id"], item["evidence"]["ref"]
    root = workspace if workspace is not None else WORKSPACE_ROOT
    path = root / ref
    if not path.is_file():
        return _row(cid, STATUS_FAILED, f"文件不存在：{ref}")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    return _row(cid, STATUS_PASSED, f"存在：{ref} size={path.stat().st_size} sha256={digest}")


def _candidate_row(item: dict, task: Any) -> dict:
    """candidate 证据：当前候选须被真实检查绑定（候选变化后绑定自动失效）。"""
    cid = item["id"]
    current = task.candidate or ""
    if not current:
        return _row(cid, STATUS_INSUFFICIENT, "无候选版本可绑定")
    bound = [
        v for v in task.verifications
        if v.get("candidate") == current and v.get("source") in ("executed", "restored")
    ]
    if bound:
        return _row(cid, STATUS_PASSED, f"候选已被检查绑定：{current[:12]}")
    return _row(cid, STATUS_NOT_RUN, "当前候选尚无检查绑定，需重跑检查")


def _human_row(item: dict, task: Any, prior: list[dict]) -> dict:
    """human 证据：只认用户显式确认；未确认不得自动通过，候选变化后需重确认。"""
    cid = item["id"]
    current = task.candidate or ""
    confirms = [
        r for r in prior
        if r.get("criterion_id") == cid and r.get("source") == "human"
    ]
    if not confirms:
        return _row(cid, STATUS_NOT_RUN, "待人工确认")
    best = max(confirms, key=lambda r: r.get("at", 0.0))
    if current and best.get("candidate") != current:
        return _row(cid, STATUS_NOT_RUN, "候选已变化，需重新确认")
    # 文字交付没有 Git 候选，用户确认的是上一次运行的输出。
    if not current and best.get("run_id") and best["run_id"] not in task.run_ids[-1:]:
        return _row(cid, STATUS_NOT_RUN, "交付已更新，需重新确认")
    return {
        **best,
        "detail": f"人工确认：{best.get('detail') or ''}".strip(),
    }


def evaluate_acceptance(task: Any, *, workspace: Path | None = None) -> list[dict]:
    """逐条判定契约 → 结果行清单（契约顺序）。

    旧行不复用：除 source=human 的人工确认外整批重算——候选变化后旧证据
    自动失效（铁律）。调用方把返回值落进 task.acceptance_results。
    """
    contract = task.acceptance
    if not contract:
        return []
    prior = list(task.acceptance_results)
    rows: list[dict] = []
    for item in contract.get("items", []):
        kind = item["evidence"]["kind"]
        if kind == "command":
            row = _command_row(item, task)
        elif kind == "file":
            row = _file_row(item, workspace)
        elif kind == "candidate":
            row = _candidate_row(item, task)
        elif kind == "human":
            row = _human_row(item, task, prior)
        else:
            # artifact：产物登记面未接线（保留类型）——诚实空缺，不装绿
            row = _row(item["id"], STATUS_INSUFFICIENT, "artifact 证据登记未接线（保留类型）")
        rows.append(row)
    return rows


def acceptance_gate(results: list[dict], *, required_ids: set[str]) -> tuple[str, str]:
    """验收门：必需项全 passed 才 pass；硬失败 fail；其余 pending。"""
    required_rows = [r for r in results if r["criterion_id"] in required_ids]
    failed = [r["criterion_id"] for r in required_rows if r["status"] == STATUS_FAILED]
    if failed:
        return GATE_FAIL, f"验收未通过（必需项失败）：{'、'.join(failed)}"
    pending = [
        r["criterion_id"] for r in required_rows
        if r["status"] in (STATUS_NOT_RUN, STATUS_INSUFFICIENT)
    ]
    if pending:
        return GATE_PENDING, f"结果已生成，但验收未完成：{'、'.join(pending)}"
    return GATE_PASS, "验收通过"


def required_ids(task: Any) -> set[str]:
    contract = task.acceptance or {}
    return {
        item["id"] for item in contract.get("items", []) if item.get("required")
    }


# R3 补：V2 无显式契约的新任务自动派生人工证据要求（PRD r3-auto-evidence）。
# 只认人工确认：artifact 证据面未接线，command 的 ref 在派生时无从确定，
# 而 human 是唯一已有「下一步」交互的判据（验收面板的确认/未通过按钮）。
DERIVED_CRITERION_ID = "AUTO-EVIDENCE"


def derive_evidence_contract(task: Any) -> dict | None:
    """V2 无显式契约的新任务 → 派生一条人工证据要求；历史任务返回 None。

    生效条件（三条同时成立，口径全部复用现有实现）：
    1. `evidence_policy == "auto"`：只由新任务创建路径登记；历史任务落盘里
       没有该字段（dataclass 默认空串），因此不会被回溯改语义。
    2. 无显式契约：用户拍板的 acceptance 优先，不覆盖、不合并。
    3. `risk_level(task) == "V2"`：沿用既有风险分级（写授权/真实检查/合入/
       命令判据），不新造一套判定。

    派生契约打 `derived` 标记，判定仍走 evaluate_acceptance + acceptance_gate：
    人工行初始 not_run → 门 pending → 任务落 waiting-steer，不落 done。
    """
    if task.acceptance:
        return None
    if getattr(task, "evidence_policy", "") != "auto":
        return None
    if risk_level(task) != "V2":
        return None
    return {
        "version": CONTRACT_VERSION,
        "derived": True,
        "derived_reason": "risk_level=V2",
        "items": [{
            "id": DERIVED_CRITERION_ID,
            "statement": "本任务涉及写入、命令执行或合入动作，需人工核对结果后确认交付。",
            "required": True,
            "evidence": {"kind": "human", "ref": "outcome"},
        }],
    }


def acceptance_continue_message(results: list[dict]) -> str:
    """验收失败续跑消息：列失败判据与详情，让模型修复后重新取得证据。"""
    lines = ["[验收未通过] 必需验收项未达成，请修复问题并重新运行检查取得证据："]
    for r in results:
        if r["status"] == STATUS_FAILED:
            lines.append(f"- {r['criterion_id']}：{r['detail']}")
    return "\n".join(lines)


def record_human_confirm(
    task: Any, criterion_id: str, status: str, detail: str = "",
) -> tuple[dict | None, str]:
    """人工确认（human 判据专用）→ 落 acceptance_results 行，返回 (行, 错误串)。"""
    contract = task.acceptance
    if not contract:
        return None, "本任务无验收契约"
    item = next(
        (i for i in contract.get("items", []) if i["id"] == criterion_id), None
    )
    if item is None:
        return None, f"未知判据：{criterion_id}"
    if item["evidence"]["kind"] != "human":
        return None, f"仅 human 判据支持人工确认（{criterion_id} 是 {item['evidence']['kind']}）"
    if status not in (STATUS_PASSED, STATUS_FAILED):
        return None, f"status 只认 passed/failed（收到 {status!r}）"
    row = _row(
        criterion_id, status, detail,
        source="human",
        operation_id=uuid.uuid4().hex,
        candidate=str(task.candidate or ""),
    )
    if task.run_ids:
        row["run_id"] = task.run_ids[-1]
    task.acceptance_results.append(row)
    return row, ""


def risk_level(task: Any) -> str:
    """风险分级（评审 R3）：判定从严，无法判定按更严档。

    V2：有真实命令执行/写授权/合入动作/命令判据（可逆工作区写入档）；
    V1：有契约但无上述动作面（事实/可审查档）；
    V0：其余低风险只读（无契约=现状零变化）。
    """
    if task.authorization == "write" or task.authorized_write:
        return "V2"
    if task.verifications:
        return "V2"
    if task.merge_status not in ("", "none"):
        return "V2"
    contract = task.acceptance
    if contract:
        # 派生契约本身就是 V2 的产物：只有 human 判据也不得降回 V1，
        # 否则界面会把「因 V2 才要求证据」的任务显示成低风险（口径自相矛盾）。
        if contract.get("derived"):
            return "V2"
        if any(i["evidence"]["kind"] == "command" for i in contract.get("items", [])):
            return "V2"
        return "V1"
    return "V0"
