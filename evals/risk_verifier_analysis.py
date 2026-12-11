"""R3 收益回放：风险分档 + 证据门在真实任务记录上的离线分析。

外部评审 R3 的缺口不是「有没有 risk_level」，而是「分级是否真的省了验证
成本、又没放过坏交付」。本模块只做离线证据，不改运行时行为：

- 语料 = `data/tasks/*.json` 真实任务快照（运行时数据，不入库）；
- 分档 = 直接调用 `facta.orchestrator.acceptance.risk_level`，不复制判据；
- 旧语义臂 = 历史实际结果（无契约 done 即交付）；
- 风险门臂 = 对 V2 任务，用其已记录的真实检查合成最小契约，再调用
  `evaluate_acceptance` + `acceptance_gate` 回放——纯确定性，零 LLM。

两个计数口径必须分开，否则会把「证据不足」误报成「坏交付」：
- 已确认坏交付 = 最新一次真实检查结果为 failed；
- 证据不足 = 无检查/无候选绑定（门应 pending，但无法证明交付是坏的）。

成本口径同理：风险门臂只测判定耗时与 LLM 调用数（本模块不接任何 LLM），
不把「没跑模型」写成「省了多少钱」——绝对增量是 0 Token、微秒级耗时，
相对某个未实现的「全量 LLM 回验」基线不做推算。
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from collections import Counter
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from facta.orchestrator.acceptance import (
    GATE_PASS,
    acceptance_gate,
    evaluate_acceptance,
    normalize_contract,
    required_ids,
    risk_level,
)
from facta.orchestrator.task import TASK_DONE, Task

# 回放契约的 id 前缀：与真实用户契约区分，避免报告读起来像生产契约
_REPLAY_PREFIX = "REPLAY"


def load_tasks(tasks_dir: Path) -> tuple[list[Task], list[str]]:
    """读取 Task 快照；坏记录不中断分析，原样记入 unreadable。"""
    tasks: list[Task] = []
    unreadable: list[str] = []
    for path in sorted(tasks_dir.glob("*.json")):
        try:
            tasks.append(Task(**json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, TypeError, ValueError) as exc:
            unreadable.append(f"{path.name}: {type(exc).__name__}: {exc}")
    return tasks, unreadable


def latest_verification(task: Task) -> str:
    """最新一次真实检查结果；无记录返回空串（不猜 passed）。"""
    return str(task.verifications[-1].get("result") or "") if task.verifications else ""


def synthesized_contract(task: Task) -> dict:
    """按任务已记录的真实检查合成最小 V2 契约。

    有检查记录 → 每个不同命令一条 required command 判据（与真实契约同一种
    证据类型，不新造 artifact/judge）；无检查记录 → 一条 candidate 判据，
    让「没有候选绑定」如实落 insufficient_evidence/not_run，而不是假通过。
    """
    names: list[str] = []
    for verification in task.verifications:
        name = str(verification.get("name") or "")
        if name and name not in names:
            names.append(name)
    items: list[dict[str, Any]] = [
        {
            "id": f"{_REPLAY_PREFIX}-{i}",
            "statement": f"命令检查通过：{name}",
            "required": True,
            "evidence": {"kind": "command", "ref": name},
        }
        for i, name in enumerate(names, start=1)
    ]
    if not items:
        items = [{
            "id": f"{_REPLAY_PREFIX}-1",
            "statement": "交付候选必须被真实检查绑定",
            "required": True,
            "evidence": {"kind": "candidate", "ref": "current_candidate"},
        }]
    contract, err = normalize_contract(items)
    if contract is None:
        raise ValueError(f"合成契约非法：{err}")
    return contract


def _replay_case(task: Task) -> dict[str, Any]:
    """单个 V2 任务的风险门回放（判定后不改原 Task）。"""
    contract = synthesized_contract(task)
    probe = replace(task, acceptance=contract)
    started = time.perf_counter()
    rows = evaluate_acceptance(probe)
    gate, message = acceptance_gate(rows, required_ids=required_ids(probe))
    elapsed_us = (time.perf_counter() - started) * 1_000_000
    latest = latest_verification(task)
    return {
        "task_id": task.task_id,
        "status": task.status,
        "authorization": task.authorization,
        "authorized_write": task.authorized_write,
        "merge_status": task.merge_status,
        "latest_verification": latest or "none",
        "confirmed_bad": latest == "failed",
        "gate": gate,
        "gate_message": message,
        "row_statuses": [row["status"] for row in rows],
        "elapsed_us": round(elapsed_us, 3),
    }


def analyze(tasks_dir: Path) -> dict[str, Any]:
    """全量分析 → 可序列化报告（不写任何文件）。"""
    tasks, unreadable = load_tasks(tasks_dir)
    by_status = Counter(task.status for task in tasks)
    by_risk = Counter(risk_level(task) for task in tasks)
    with_contract = sum(1 for task in tasks if task.acceptance)

    v2_tasks = [task for task in tasks if risk_level(task) == "V2"]
    cases = [_replay_case(task) for task in v2_tasks]
    confirmed_bad = [case for case in cases if case["confirmed_bad"]]
    caught = [case for case in confirmed_bad if case["gate"] != GATE_PASS]
    gate_passed = [case for case in cases if case["gate"] == GATE_PASS]
    held_unverified = [
        case for case in cases if not case["confirmed_bad"] and case["gate"] != GATE_PASS
    ]
    latencies = [case["elapsed_us"] for case in cases]

    v0_tasks = [task for task in tasks if risk_level(task) == "V0"]
    return {
        "tasks_dir": str(tasks_dir),
        "tasks_dir_display": "/".join(tasks_dir.parts[-2:]),
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "total": len(tasks),
        "unreadable": unreadable,
        "by_status": dict(sorted(by_status.items())),
        "by_risk": dict(sorted(by_risk.items())),
        "with_contract": with_contract,
        "v2": {
            "count": len(cases),
            "done": sum(1 for case in cases if case["status"] == TASK_DONE),
            "confirmed_bad": len(confirmed_bad),
            "caught_confirmed_bad": len(caught),
            "missed_confirmed_bad_under_legacy": sum(
                1 for case in confirmed_bad if case["status"] == TASK_DONE
            ),
            "gate_passed": len(gate_passed),
            "held_unverified": len(held_unverified),
            "verification": {
                "llm_calls": 0,
                "tokens": 0,
                "cost": 0.0,
                "total_us": round(sum(latencies), 3),
                "mean_us": round(statistics.mean(latencies), 3) if latencies else 0.0,
                "median_us": round(statistics.median(latencies), 3) if latencies else 0.0,
                "max_us": round(max(latencies), 3) if latencies else 0.0,
            },
            "cases": cases,
        },
        "v0": {
            "count": len(v0_tasks),
            "done": sum(1 for task in v0_tasks if task.status == TASK_DONE),
            "added_checks": 0,
            "llm_calls": 0,
        },
    }


def _table(rows: list[tuple[str, Any]], header: tuple[str, str]) -> str:
    def fmt(value: Any) -> str:
        if isinstance(value, dict):
            return " / ".join(f"{key} {item}" for key, item in value.items())
        return str(value)

    body = "\n".join(f"| {name} | {fmt(value)} |" for name, value in rows)
    return f"| {header[0]} | {header[1]} |\n|---|---|\n{body}"


def render_markdown(report: dict[str, Any]) -> str:
    """把报告渲染成可入库的 Markdown（数字全部来自报告，不手抄）。"""
    v2 = report["v2"]
    v0 = report["v0"]
    verification = v2["verification"]
    extra: list[str] = []
    if report["with_contract"] == 0:
        extra.append(
            "所有真实记录都没有显式验收契约：风险档目前只是展示/派生字段，"
            "不改写任何无契约任务的收官行为（与 p1-spec §0 第 5 条一致）。"
        )
    if v2["missed_confirmed_bad_under_legacy"]:
        extra.append(
            f"旧语义在这份快照里放过了 {v2['missed_confirmed_bad_under_legacy']} 条"
            "「最新真实检查为 failed 却仍 done」的交付；风险门回放可全部拦下，"
            "但它们实际都没有契约，属**当前接线的残余缺口**，不是门本身的失效。"
        )
    if v2["held_unverified"]:
        extra.append(
            f"另有 {v2['held_unverified']} 条 V2 任务没有任何检查/候选证据，"
            "风险门回放落 pending（证据不足），不能据此认定交付是坏的，"
            "只能说明它们此前以未验证状态收官。"
        )
    extra.append(
        "成本结论只覆盖本机制自身：风险门是纯确定性判定，"
        f"回放 {v2['count']} 条 V2 任务合计 {verification['total_us']} 微秒、"
        "0 次 LLM 调用、0 Token；V0 任务不增加任何检查。"
        "本报告不把它换算成「相对全量 LLM 回验节省了多少钱」——那条基线没有实测。"
    )
    extra.append(
        "样本量小且来自本机运行记录，夹具/脚本任务占比高；结论只用于判断"
        "「结构是否按预期工作 + 是否暴露了真实的 fail-open」，不外推到总体漏检率。"
    )

    case_rows = "\n".join(
        f"| `{case['task_id'][:8]}` | {case['status']} | {case['authorization']} | "
        f"{case['latest_verification']} | {case['gate']} | {case['elapsed_us']} |"
        for case in v2["cases"]
    )
    return f"""# R3 风险化 Verifier 收益回放（{report['generated_at'][:10]}）

> 证据类型：**离线回放**（真实任务快照 + 当前策略函数），不是真实模型新跑。
> 生成命令：`python -m evals.risk_verifier_analysis --tasks-dir <data/tasks> --out <本文件>`。
> 数据源：`{report['tasks_dir_display']}`（运行时数据，不入库；同一快照可复现）。
> 限制先写在前面：这是**收益证据**，不是机制变更；运行时行为本 PR 未改。

## 1. 方法

- 语料：{report['total']} 条 Task 快照；读不出的记录 {len(report['unreadable'])} 条，不静默丢弃。
- 分档：直接调用 `risk_level(task)`，与生产同一份判据。
- 旧语义臂：历史实际结果（无契约任务 `done` 即交付）。
- 风险门臂：对 V2 任务，用其**已记录的真实检查**合成最小契约（每个不同命令
  一条 required `command` 判据；无检查时用 `candidate` 判据），再调用
  `evaluate_acceptance` + `acceptance_gate` 回放；全程零 LLM。
- 「已确认坏交付」只认最新一次真实检查为 `failed`；无证据只记「证据不足」，
  不混进坏交付计数。

## 2. 语料分布

{_table([
    ("任务总数", report['total']),
    ("状态分布", report['by_status']),
    ("风险档分布", report['by_risk']),
    ("带显式契约", report['with_contract']),
], ("项", "值"))}

## 3. 高风险（V2）回放

{_table([
    ("V2 任务数", v2['count']),
    ("历史状态为 done", v2['done']),
    ("已确认坏交付（最新检查 failed）", v2['confirmed_bad']),
    ("旧语义放过的已确认坏交付", v2['missed_confirmed_bad_under_legacy']),
    ("风险门拦下的已确认坏交付", v2['caught_confirmed_bad']),
    ("风险门判 pass", v2['gate_passed']),
    ("证据不足被挂起（pending）", v2['held_unverified']),
], ("指标", "值"))}

逐条现场：

| 任务 | 历史状态 | 授权 | 最新检查 | 风险门 | 判定耗时(µs) |
|---|---|---|---|---|---|
{case_rows}

## 4. 低成本档（V0）与验证成本

{_table([
    ("V0 任务数", v0['count']),
    ("V0 历史 done", v0['done']),
    ("为 V0 新增的检查数", v0['added_checks']),
    ("V2 风险门 LLM 调用数", verification['llm_calls']),
    ("V2 风险门 Token", verification['tokens']),
    ("V2 风险门合计耗时(µs)", verification['total_us']),
    ("V2 单任务平均耗时(µs)", verification['mean_us']),
    ("V2 单任务中位耗时(µs)", verification['median_us']),
    ("V2 单任务最大耗时(µs)", verification['max_us']),
], ("指标", "值"))}

## 5. 结论与限制

{chr(10).join(f'{i}. {line}' for i, line in enumerate(extra, start=1))}

**判定**：风险门在「有证据可比对」的 V2 任务上按设计工作（已确认坏交付全部拦下、
好交付不误伤、证据不足不假通过），且自身成本是微秒级、零 Token；但真实记录里
没有一条任务使用契约，V2 无契约交付仍按旧语义 `done`。因此本条只能维持
「结构已落地 + 离线收益证据成立」，**不能**据此宣称生产漏检率已被消除。
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="R3 风险化 Verifier 收益回放")
    parser.add_argument("--tasks-dir", type=Path, default=None,
                        help="Task 快照目录（缺省 facta.paths.TASKS_DIR）")
    parser.add_argument("--out", type=Path, default=None, help="Markdown 报告输出路径")
    parser.add_argument("--json-out", type=Path, default=None, help="原始报告 JSON 输出路径")
    args = parser.parse_args(argv)

    tasks_dir = args.tasks_dir
    if tasks_dir is None:
        from facta.paths import TASKS_DIR

        tasks_dir = TASKS_DIR
    report = analyze(tasks_dir)
    markdown = render_markdown(report)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(markdown, encoding="utf-8")
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8",
        )
    if args.out is None:
        print(markdown)
    else:
        print(
            f"已写 {args.out}：任务 {report['total']} 条，V2 {report['v2']['count']} 条，"
            f"拦截已确认坏交付 {report['v2']['caught_confirmed_bad']} 条",
        )
    return 0 if report["total"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
