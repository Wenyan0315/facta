"""实机复跑：M1「重活前弃跑」场景的验证脚本（外评 ER-20261220-02/03）。

两个验证目标，一次真模型任务同时出证据：
- ER-03 否证条件：预算 stamp 已上线后，模型是否还会在重活步骤前弃跑/批量标
  failed——弃跑不减少即回滚 `_budget_stamp`（ADR 100 戊案翻案后的触发信号）。
- ER-02 假设 C：逐次模型调用的请求体估算（`CallEntry.context.serialized_bytes`
  与 tool_results 字符数），对照所用模型的上下文窗口判断溢出是否真实可达。

用法（真模型 + 真实计费，约 ¥1–3）：

    python evals/rerun_quit_scenario.py

可选 env：
    GOAL            任务目标（缺省用内置的多步重活场景）
    FACTA_PROVIDER  默认 deepseek
    FACTA_DATA_DIR  数据根（建议给独立目录；缺省沿用 .env / 仓库 data/）
    FACTA_ALLOWED_HOSTS  需含 testserver（脚本用 TestClient，服务端有 Host 守卫）
    TIMEOUT_MIN     等待任务终态的上限（分钟，默认 40）

无人值守口径：`waiting-approval` 由脚本代放行继续跑；派生验收自动确认；
只有 `waiting-steer` / `blocked` 算模型停点。

产出：<数据根>/rerun-<时间戳>/{task.json, billing.json, payload-growth.csv, summary.md}
不写产品代码、不进测试套件；CI 不运行本脚本。
"""

from __future__ import annotations

import csv
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

_DEFAULT_GOAL = (
    "把 data/notes 下的全部笔记逐篇读一遍，核实每篇笔记里提到的文件与命令是否"
    "真实存在（用 list_dir/read_file/run_command 逐条验证），把每条核实结论写进"
    "一篇新笔记《笔记核查-<今天日期>》。步骤多、工作量大，请用 make_plan 列出"
    "完整计划后逐步执行，不要跳过任何一篇。"
)

_TERMINAL = {"done", "failed", "cancelled"}
# waiting-approval 是等用户放行，不是模型弃跑：脚本代放行后继续。
# waiting-steer / blocked 才是真正的停点（模型要用户裁决）。
_PAUSED = {"waiting-steer", "blocked"}


def _dump_dir() -> Path:
    root = Path(os.environ.get("FACTA_DATA_DIR") or "data")
    out = root / f"rerun-{datetime.now():%Y%m%d-%H%M%S}"
    out.mkdir(parents=True, exist_ok=True)
    return out


def main() -> int:
    from facta.orchestrator.assemble import assemble
    from facta.server.app import create_app

    try:
        from fastapi.testclient import TestClient
    except ImportError:
        print("缺 fastapi/httpx（[web] extra），装一下再跑：pip install -e \".[web]\"")
        return 1

    if not os.environ.get("DEEPSEEK_API_KEY") and not Path(".env").is_file():
        print("没有 DEEPSEEK_API_KEY 也没有 .env——真模型复跑需要 key。")
        print("（FACTA_PROVIDER=mock 也能跑通链路，但验证不了 ER-02/03。）")
        return 1

    provider = os.environ.get("FACTA_PROVIDER", "deepseek")
    ctx = assemble(provider)
    client = TestClient(create_app(ctx))
    out = _dump_dir()

    goal = os.environ.get("GOAL", _DEFAULT_GOAL)
    resp = client.post("/api/tasks", json={"goal": goal})
    if resp.status_code != 202:
        print(f"建任务失败：{resp.status_code} {resp.text[:500]}")
        return 1
    task_id = resp.json()["task_id"]
    print(f"任务 {task_id} 已入队（{provider}），产物目录 {out}")

    timeout = float(os.environ.get("TIMEOUT_MIN", "40")) * 60
    deadline = time.time() + timeout
    view: dict = {}
    while time.time() < deadline:
        view = client.get(f"/api/tasks/{task_id}").json()
        status = view.get("status")
        print(f"  {datetime.now():%H:%M:%S}  status={status}  runs={len(view.get('run_ids') or [])}")
        if status == "waiting-approval":
            approved = _approve_pending(client, task_id)
            if approved:
                print(f"  自动放行审批 {approved} 条（无人值守场景）")
                time.sleep(3)
                continue
        if status in _TERMINAL:
            break
        if status in _PAUSED:
            if (view.get("acceptance") or {}).get("derived") and _confirm_derived(client, task_id):
                print("  已确认派生验收，继续等待终态")
                time.sleep(3)
                continue
            break
        time.sleep(15)

    (out / "task.json").write_text(json.dumps(view, ensure_ascii=False, indent=2), encoding="utf-8")
    billing = client.get(f"/api/tasks/{task_id}/billing").json()
    (out / "billing.json").write_text(json.dumps(billing, ensure_ascii=False, indent=2), encoding="utf-8")

    # ER-02：逐笔请求体估算（CallLedger 真值，与网关 _context_of 同口径）
    rows = []
    for e in ctx.call_ledger.entries:
        ctx_c = e.context
        rows.append({
            "purpose": e.purpose,
            "model": e.model,
            "attempts": e.attempts,
            "outcome": e.outcome,
            "tokens_in": (e.usage or {}).get("prompt_tokens", 0),
            "serialized_bytes": ctx_c.serialized_bytes if ctx_c else 0,
            "tool_results_chars": (ctx_c.components_chars.get("tool_results", 0) if ctx_c else 0),
        })
    with (out / "payload-growth.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else [])
        writer.writeheader()
        writer.writerows(rows)

    max_bytes = max((r["serialized_bytes"] for r in rows), default=0)
    max_tokens = max((r["tokens_in"] for r in rows), default=0)
    max_tool_chars = max((r["tool_results_chars"] for r in rows), default=0)
    status = view.get("status", "超时")
    quit_before_done = status in ("failed", "waiting-steer", "blocked") or (
        status == "done" and _acceptance_pending(view)
    )
    (out / "summary.md").write_text(
        "\n".join([
            f"# 实机复跑 {datetime.now():%Y-%m-%d %H:%M}（{provider}，任务 {task_id}）",
            "",
            f"- 目标：{goal[:200]}",
            f"- 终态：{status}；blocked_reason：{view.get('blocked_reason') or '（无）'}",
            f"- 调用笔数：{len(rows)}；最大请求体：{max_bytes:,} bytes；"
            f"最大 prompt tokens：{max_tokens:,}；最大 tool_results 段：{max_tool_chars:,} chars",
            f"- ER-03 弃跑是否仍发生：{'是（见 task.json 的计划状态与 blocked_reason）' if quit_before_done else '否（正常收口）'}",
            "- 判定口径：弃跑 = 终态非 done，或 done 但验收仍 pending（模型收了轮没交付）",
            "- ER-02 触窗判定：以 usage.prompt_tokens 最大值对照所用模型上下文窗口，超过一半即视为"
            "真实风险；bytes 仅作体积参考（中文 UTF-8 约 3 bytes/字，勿按 ×1.4 估 tokens）。",
        ]),
        encoding="utf-8",
    )
    print(f"\n完成。证据在 {out}/（summary.md 是结论入口）")
    return 0


def _approve_pending(client, task_id: str) -> int:
    """无人值守场景代用户放行审批；返回本轮放行条数。"""
    items = client.get("/api/approvals", params={"task_id": task_id}).json().get("approvals", [])
    approved = 0
    for item in items:
        if item.get("status") != "pending":
            continue
        resp = client.post(
            f"/api/approvals/{item['id']}/decision", json={"approved": True}
        )
        approved += resp.status_code == 200
    return approved


def _confirm_derived(client, task_id: str) -> bool:
    """派生验收只是收口确认，不是模型弃跑；确认后继续等终态。"""
    from facta.orchestrator.acceptance import DERIVED_CRITERION_ID

    resp = client.post(
        f"/api/tasks/{task_id}/acceptance/{DERIVED_CRITERION_ID}/confirm",
        json={"status": "passed", "detail": "实机复跑脚本自动确认（无人值守场景）"},
    )
    return resp.status_code == 200


def _acceptance_pending(view: dict) -> bool:
    """done 但验收没闭环 = 模型收轮没交付（假成功变体的信号）。"""
    return bool(view.get("acceptance") and view.get("outcome_evidence") != "verified")


if __name__ == "__main__":
    sys.exit(main())
