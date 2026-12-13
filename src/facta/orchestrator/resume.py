"""Run 级自动续跑（ADR 122）：宿主启动时的恢复规划器。

问题：服务被杀后盘上的非终态 Run 会被读侧收口成 `interrupted`，但没有任何
东西会**接着跑**——用户必须再发一条「继续」。本案补的是**推进者**：宿主启动
时扫一遍孤儿轮，决定哪些该恢复、用什么参数恢复、放弃时写什么原因。

边界（ADR 122 的架构红线）：
  - 只做纯规划，不碰盘、不起线程、不改状态——执行归 app 层（create_app
    的恢复器：create_if_idle + `_run_worker` + `run_turn(user_text=None)`）。
  - 不动执行内核：恢复 = 同一 Session 上起**新 Run**，旧 Run 保持
    `interrupted`；`run_turn` / loop / executor / 审批 / 沙箱一行不改。
  - 归属即互斥：Task 的 Run 只由 `_task_worker` 起（本模块只把结论判成
    「交给任务队列」），聊天/技能 Run 才归恢复器。
  - 审批真值仍在 `ApprovalStore`，安全点在账本；元快照只回答「要不要恢复、
    用什么参数、试过几次」。

灰度：`FACTA_RUN_AUTO_RESUME = off | chat | all`，**默认 off**——默认关闭时
规划器一条都不恢复，行为与今天逐字节一致。`FACTA_ROUND_COMMIT` 缺省跟随该
开关（关了就不追加轮级安全点，零额外 I/O）。
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass

from facta.orchestrator.checkpoint import Ledger
from facta.orchestrator.task import (
    TASK_BLOCKED,
    TASK_TERMINAL,
    TASK_WAITING_STEER,
    Task,
)

# ---- 灰度开关与限额（ADR 122 §4/§9；env 可覆写，与 FACTA_* 同款就位）----

POLICY_OFF = "off"
POLICY_CHAT = "chat"
POLICY_ALL = "all"
_SWITCHES = (POLICY_OFF, POLICY_CHAT, POLICY_ALL)

# 自动续跑时效窗：只恢复 24 小时内创建的 Run（周任务重启后突然烧 token 是
# 真实事故；更早的中断留给人工「继续」）。
RUN_RESUME_WINDOW_S = float(os.environ.get("FACTA_RUN_RESUME_WINDOW_S", str(24 * 3600)))

# 自动续跑次数上限：连续两次恢复仍未完成就停下等人工，不无限重启。
RUN_RESUME_MAX_ATTEMPTS = int(os.environ.get("FACTA_RUN_RESUME_MAX_ATTEMPTS", "2"))

# 启动时抢不到并发槽的恢复排队 TTL（由 60s 巡检顺带重试，不新增常驻线程）。
RESUME_QUEUE_TTL_S = float(os.environ.get("FACTA_RUN_RESUME_QUEUE_TTL_S", "600"))

# 放弃原因（人能读的一句话；PRD §5 的失败文案与之一一对应）
REASON_SWITCH_OFF = "自动续跑未开启"
REASON_MANUAL = "该执行需要手动继续"
REASON_WINDOW = "已超过自动续跑时限"
REASON_ATTEMPTS = "连续自动恢复失败，已停止重试"
REASON_SUPERSEDED = "同一会话已有新的执行"
REASON_TASK_ENDED = "所属任务已结束"
REASON_TASK_PAUSED = "所属任务已暂停，等待人工恢复"
REASON_INCONSISTENT = "上次执行的现场不完整"

# Run 终态（与 server/run_store.py 同值；分层纪律：orchestrator 不 import
# server，漂移由 tests/test_resume.py 的字面量钉子锁死）
_TERMINAL_STATUS = frozenset({"completed", "failed", "cancelled", "interrupted"})

# Run 元快照缺 resume 段时的默认策略：`manual`——本功能上线前创建的 Run
# （尤其 headless 同步调用）不自动续跑，宁可让用户点「继续」。
_DEFAULT_RUN_POLICY = "manual"


def auto_resume_switch() -> str:
    """读灰度开关：off（默认）/ chat / all；未知值一律按 off（保守）。"""
    raw = os.environ.get("FACTA_RUN_AUTO_RESUME", "").strip().lower()
    return raw if raw in _SWITCHES else POLICY_OFF


def round_commit_enabled() -> bool:
    """轮级安全点是否落账本：显式 FACTA_ROUND_COMMIT 优先，否则跟随开关。"""
    raw = os.environ.get("FACTA_ROUND_COMMIT", "").strip().lower()
    if raw in ("1", "true", "on", "yes"):
        return True
    if raw in ("0", "false", "off", "no"):
        return False
    return auto_resume_switch() != POLICY_OFF


def default_resume_policy(*, headless: bool = False) -> str:
    """新建 Run 的恢复策略：同步调用 manual，其余 auto（ADR 122 §1 租约）。"""
    return "manual" if headless else "auto"


@dataclass
class ResumeDecision:
    """一条孤儿轮的恢复结论（规划器的唯一输出，执行归调用方）。

    resume=True  → 起新 Run（参数从本对象复制；旧 Run 写回 `write_status`）。
    resume=False 且 write_status 非空 → 只收口不恢复（reason 是给人看的原因；
                  空串表示「交给任务队列处理」这类非放弃的移交）。
    write_status="" → 盘上不动（终态元快照 / 不属于本规划器的条目）。
    """

    run_id: str = ""
    session_id: str = ""
    task_id: str = ""
    title: str = ""
    mode: str = "chat"
    repo_root: str = ""
    attempt: int = 0
    created_at: float = 0.0
    resume: bool = False
    write_status: str = ""
    reason: str = ""


def _run_policy(meta: dict) -> str:
    resume = meta.get("resume")
    policy = resume.get("policy") if isinstance(resume, dict) else ""
    return str(policy or _DEFAULT_RUN_POLICY)


def _run_attempt(meta: dict) -> int:
    resume = meta.get("resume")
    try:
        return int(resume.get("attempt", 0)) if isinstance(resume, dict) else 0
    except (TypeError, ValueError):
        return 0


def _last_round(ledger: Ledger, run_id: str) -> dict | None:
    """账本里该 Run 的最后一条安全点（没有 = 无定位信息，跳过错账）。"""
    found = [r for r in ledger.rounds if str(r.get("run_id", "")) == run_id]
    return found[-1] if found else None


def _inconsistent(meta: dict, ledger: Ledger, session_len: Callable[[str], int] | None) -> bool:
    """底片条数 < 最后安全点声称的条数 → 现场对不上（ADR 122 §1 恢复定位）。

    只在账本里有该 Run 的 round 时判定；没有 round（灰度前孤儿 / 关了
    FACTA_ROUND_COMMIT）不影响正确性，只少一句「从第几轮之后继续」。
    """
    run_id = str(meta.get("run_id", ""))
    round_rec = _last_round(ledger, run_id)
    if round_rec is None or session_len is None:
        return False
    try:
        claimed = int(round_rec.get("n", 0))
        actual = int(session_len(str(meta.get("session_id", ""))))
    except (OSError, ValueError):
        return False   # 读不到底片不猜现场：交给 heal 按底片现状处理
    return actual < claimed


def _abandon(meta: dict, reason: str) -> ResumeDecision:
    return ResumeDecision(
        run_id=str(meta.get("run_id", "")),
        session_id=str(meta.get("session_id", "")),
        task_id=str(meta.get("task_id", "")),
        write_status="interrupted",
        reason=reason,
    )


def _resume(meta: dict) -> ResumeDecision:
    return ResumeDecision(
        run_id=str(meta.get("run_id", "")),
        session_id=str(meta.get("session_id", "")),
        task_id=str(meta.get("task_id", "")),
        title=str(meta.get("title", "")),
        mode=str(meta.get("mode") or "chat"),
        repo_root=str(meta.get("repo_root") or ""),
        attempt=_run_attempt(meta),
        created_at=float(meta.get("created_at", 0.0) or 0.0),
        resume=True,
        write_status="interrupted",
    )


def _task_owner_verdict(
    meta: dict, tasks_by_id: dict[str, Task], session_owned: bool
) -> ResumeDecision | None:
    """归属判定：None = 不归任务侧（继续走恢复器自己的判定）。

    task_id 非空或会话被非终态 Task 引用 → 任务侧 ownership：只收口、由
    `_task_worker` 起新 Run（否则两套 starter 争抢同一会话，绕过
    create_if_idle 的会话互斥）。
    """
    task_id = str(meta.get("task_id", ""))
    task = tasks_by_id.get(task_id) if task_id else None
    if task_id:
        if task is None or task.status in TASK_TERMINAL:
            return _abandon(meta, REASON_TASK_ENDED)
        if task.status in (TASK_BLOCKED, TASK_WAITING_STEER):
            return _abandon(meta, REASON_TASK_PAUSED)
        handoff = _abandon(meta, "")
        return handoff
    if session_owned:
        return _abandon(meta, "")
    return None


def _pre_verdict(
    meta: dict,
    ledger: Ledger,
    tasks_by_id: dict[str, Task],
    live_task_sessions: set[str],
    newest: dict[str, float],
) -> ResumeDecision | None:
    """归属与新近性（先归属、再安全）：非 None = 已有结论，不再往下判。"""
    run_id = str(meta.get("run_id", ""))
    done = ledger.done.get(run_id, "")
    if done in _TERMINAL_STATUS:
        # 收尾元快照漏写：按账本 done 行修元快照，不重跑（ADR §3 第 1 条）
        fixed = _abandon(meta, "")
        fixed.write_status = done
        return fixed
    sid = str(meta.get("session_id", ""))
    owned = _task_owner_verdict(meta, tasks_by_id, sid in live_task_sessions)
    if owned is not None:
        return owned
    created = float(meta.get("created_at", 0.0) or 0.0)
    if newest.get(sid, created) > created:
        return _abandon(meta, REASON_SUPERSEDED)
    return None


def _gate_verdict(
    meta: dict,
    ledger: Ledger,
    now: float,
    enabled: str,
    session_len: Callable[[str], int] | None,
) -> ResumeDecision | None:
    """现场一致性 + 策略 + 时效 + 次数：非 None = 不恢复（放弃原因已写）。"""
    if _inconsistent(meta, ledger, session_len):
        return _abandon(meta, REASON_INCONSISTENT)
    if _run_policy(meta) != "auto":
        return _abandon(meta, REASON_MANUAL)
    if enabled == POLICY_OFF:
        return _abandon(meta, REASON_SWITCH_OFF)
    if enabled == POLICY_CHAT and meta.get("task_id"):
        return _abandon(meta, REASON_MANUAL)
    created = float(meta.get("created_at", 0.0) or 0.0)
    if now - created > RUN_RESUME_WINDOW_S:
        return _abandon(meta, REASON_WINDOW)
    if _run_attempt(meta) >= RUN_RESUME_MAX_ATTEMPTS:
        return _abandon(meta, REASON_ATTEMPTS)
    return None


def plan_boot_resume(
    metas: list[dict],
    tasks: list[Task],
    now: float,
    *,
    switch: str | None = None,
    ledger_of: Callable[[str], Ledger] | None = None,
    session_len: Callable[[str], int] | None = None,
) -> list[ResumeDecision]:
    """盘上元快照 + 任务表 → 恢复结论（新的在前，纯函数，不碰盘）。

    判定顺序（ADR 122 §3：先归属、再安全、最后资源）：
      终态跳过 → 账本 done 对账 → 归属（任务/会话）→ 新近性（被更新执行取代）
      → 现场一致性 → 策略 → 时效 → 次数。资源（并发槽）不在这里判——
      调用方用 create_if_idle 的既有准入，被拒再排队/放弃。

    metas 里非终态的条目才会出现在返回值里；终态元快照完全不动。
    ledger_of 缺省不读账本（done 对账与现场对账都跳过）：测试与最小装配
    因此不需要磁盘。
    """
    enabled = switch if switch is not None else auto_resume_switch()
    tasks_by_id = {t.task_id: t for t in tasks}
    live_task_sessions = {
        t.session_id for t in tasks if t.status not in TASK_TERMINAL and t.session_id
    }
    # 会话内「创建更晚的 Run」：任意状态都算——后来的执行进场时已 heal 并
    # 截断账本，再按旧 Run 恢复会基于被消费过的前置条件重跑（ADR §3 第 3 条）。
    newest: dict[str, float] = {}
    for meta in metas:
        sid = str(meta.get("session_id", ""))
        newest[sid] = max(newest.get(sid, 0.0), float(meta.get("created_at", 0.0) or 0.0))

    out: list[ResumeDecision] = []
    for meta in sorted(metas, key=lambda m: float(m.get("created_at", 0.0) or 0.0), reverse=True):
        run_id = str(meta.get("run_id", ""))
        if not run_id or str(meta.get("status", "")) in _TERMINAL_STATUS:
            continue                      # 终态跳过：不碰
        ledger = ledger_of(str(meta.get("session_id", ""))) if ledger_of is not None else Ledger()
        verdict = _pre_verdict(meta, ledger, tasks_by_id, live_task_sessions, newest)
        if verdict is None:
            verdict = _gate_verdict(meta, ledger, now, enabled, session_len)
        out.append(verdict if verdict is not None else _resume(meta))
    return out
