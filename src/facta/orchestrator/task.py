"""Task 一等实体（ADR 115 §1/§3/§4）：长期委派的记账本 + 续跑判定。

Task 1 : 1 Session : N Run——Task 是一段长期委派，Session 是它的上下文
（038 底片与 checkpoint 恢复沿用），每次执行/续跑 = 同一 Session 上的**新 Run**。
自动续跑是编排层循环（app.py 的 _task_worker），不进内核：run_turn 的
「一轮」语义、审计/确认/沙箱/围栏/checkpoint 全部不动（114 架构红线）。

状态机（waiting-approval 为**派生映射**，不落 Task 字段——序列化时由 app 层
读在飞 Run 的 status 映射，避免双份状态机）：

    queued → running → waiting-steer | blocked → done | failed | cancelled

分层纪律：本模块不 import server/（Web 壳在上层，倒依赖是层污染）。
should_continue 只读 run 的 status/events 字段（鸭子类型）；Run 状态字面量
与 run_store 常量同值，用 tests/test_task.py 的钉子测试锁死漂移。

落盘（TaskStore）：内存 dict 为读取快路径，data/tasks/<id>.json 为持久真值源。
落盘时机 = **状态迁移 + Run 边界**（不是「只在状态迁移」——那样 run_ids/
billing 在连续续跑期间永远不落盘，与「可追溯」自相矛盾，评审问题 5）。
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time
import uuid
from contextlib import suppress
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from facta import schema
from facta.memory.plan import StepStatus
from facta.orchestrator.acceptance import risk_level
from facta.paths import TASKS_DIR
from facta.tools.context import WorkspaceBinding

logger = logging.getLogger(__name__)

# ---- 保险丝常量（§3；env FACTA_* 可覆写，与 _STUCK_LIMIT 同款就位）----

TASK_MAX_CONTINUATIONS = int(os.environ.get("FACTA_TASK_MAX_CONTINUATIONS", "20"))
TASK_MAX_WALL_CLOCK_S = float(os.environ.get("FACTA_TASK_MAX_WALL_CLOCK_S", "7200"))
TASK_MAX_COST = (
    float(os.environ["FACTA_TASK_MAX_COST"])
    if os.environ.get("FACTA_TASK_MAX_COST")
    else None   # 缺省不限成本（076 逐轮 settle 的反方登记见 ADR，成本上限留给自用观察后再定）
)

# 续跑起新 Run 被 create_if_idle 拒（全局槽位满）时的退避重试（评审问题 3）：
# 2s × 15 次 ≈ 30s 总窗。不改 RunStore 并发语义、不为任务预留槽位（§3 裁定）
CONTINUE_RETRY_INTERVAL_S = 2.0
CONTINUE_RETRY_TIMES = 15

# ADR 115 补注四（116 顺手件 3）：skipped 被批量滥用成假收官后门的机械闸。
# done 判定前数最终计划（活跃/最后归档，同 _verdict_plan 计数口径）的 skipped：
# ≥ 闸值 → 不落 done，转 waiting-steer。解锁 = resume 后模型修订计划
# （skipped 改回 pending/done 或新建计划），再次判定过闸才落 done。
PLAN_SKIPPED_LIMIT = int(os.environ.get("FACTA_PLAN_SKIPPED_LIMIT", "3"))

# ADR 117 §2：任务级并发上限（M3）。计数口径 = running 任务数（worker 起线程
# 起，含 waiting-approval 挂起与退避等待——worker 线程活着就是真并发）。
TASK_MAX_CONCURRENT_TASKS = int(os.environ.get("FACTA_MAX_CONCURRENT_TASKS", "3"))

# ---- Task 状态常量 ----

TASK_QUEUED = "queued"
TASK_RUNNING = "running"
TASK_WAITING_STEER = "waiting-steer"
TASK_BLOCKED = "blocked"
TASK_DONE = "done"
TASK_FAILED = "failed"
TASK_CANCELLED = "cancelled"

TASK_TERMINAL = {TASK_DONE, TASK_FAILED, TASK_CANCELLED}

# Run 状态字面量（与 server/run_store.py 同值；不 import——见模块头「分层纪律」，
# 漂移由 tests/test_task.py::test_run_status_literal_pinned 钉住）
RUN_STATUS_COMPLETED = "completed"

# 首条消息的极简 kickoff 提示（§3：人设化归 M2 skill，M1 只一句，不新建人设）
KICKOFF_HINT = (
    "（复杂任务请先用 make_plan 列出计划，再逐步推进。"
    "轮次预算用尽后系统会自动续跑并接新预算：如实收尾、保留活跃计划即可，"
    "不要跳过重活步骤，也不要批量标失败。）"
)


@dataclass
class Task:
    """一段长期委派的账目。只记账不执行——执行永远是 Run 的事。

    repo_root 在 M1 **只登记不产生围栏**（§1 明写）：chat 模式的任务不因此
    产生文件围栏（围栏仍归 WORKSPACE_ROOT），项目隔离是 M2 的事。
    artifacts 不落字段：产物 = Run 引用（run_ids）+ 会话引用（session_id），
    序列化时现推（114 裁定「不新建存储」），不搞第二真值源。
    """

    task_id: str
    goal: str
    session_id: str = ""
    repo_root: str = ""
    status: str = TASK_QUEUED
    run_ids: list[str] = field(default_factory=list)
    billing: dict = field(default_factory=dict)   # {"runs": {rid: usage}, "approx_runs": [rid]}
    continuations: int = 0
    started_at: float = 0.0   # 时长保险丝基线（resume 时重置）
    cost_base: float = 0.0    # 成本保险丝基线（resume 时重置为当时合计）
    budget: float | None = None   # 任务预算上限（元）；None=不限（Spec 4 2.3，
                              # 与 TASK_MAX_COST 独立生效，先到者熔断）
    created_at: float = 0.0
    updated_at: float = 0.0
    # 归档时间戳（0=未归档）。归档是**独立维度**不是状态：只表示用户把这条
    # 已结束任务从主视图收起，status / isClosed 口径不变（PRD prd-task-archive.md §2）。
    archived_at: float = 0.0
    cancel_requested: bool = False
    fuse_fired: bool = False
    blocked_reason: str = ""   # 落 blocked 的原因（否则「在跑」与「被拒」分不清）
    # ---- 线五①（编排三步走第①步）：任务沙箱 ----
    worktree: str = ""         # git worktree 沙箱路径（chat 任务默认隔离）；
                               # 空=无沙箱/已收口。非空且终态=待显式合并/丢弃
    # ---- ADR 117（M3）----
    skill: str = ""            # 绑定的技能标识；空 = 主 agent（现状全池，档位不作用）
    # Spec D：第三方安装技能的历史快照（原生技能为空）——卸载后任务历史仍能读出
    # 「当时用的名称/来源/版本」。版本=内容摘要短标识，任务启动前据此校验漂移。
    skill_name: str = ""
    skill_source: str = ""
    skill_version: str = ""
    authorization: str = "readonly"   # 生效档位（技能声明 ∩ 请求收严；主 agent 任务不消费）
    authorized_write: bool = False    # write 档首写 approve 后置位（TaskStore 落盘，重启不丢）
    next_text: str = ""        # 起跑注入消息（创建=goal+kickoff；resume=用户指令/代打；空=续跑代打）
    # ---- P0 任务工作区绑定（Spec 2.1/2.2：创建即校验，三元组钉死；空=无绑定存量任务）----
    target_branch: str = ""        # 合入目标分支
    baseline: str = ""             # 基线提交全 SHA（创建时钉死）
    worktree_branch: str = ""      # 沙箱分支名（真值源；创建沙箱时由后续代理写入）
    candidate: str = ""            # 候选版本标识（HEAD+工作区指纹，后续代理计算）
    verified_candidate: str = ""   # 人工验收通过时的候选版本（外评 1223 B2）：
                                   # 合入版本与之不符 = 验收不再成立，须重新验收
    verifications: list[dict] = field(default_factory=list)  # [{name, result, time, candidate}]，result ∈ passed/failed/not_run
    merge_status: str = "none"     # none/merged/conflicted/discarded
    merge_commit: str = ""
    disposition: dict | None = None  # {id, action, candidate, status, detail, at}，幂等依据
    # ---- R2/R3 验收契约（p1-spec-acceptance-verifier）----
    acceptance: dict | None = None   # {"version": 1, "items": [...]}；None=无契约（兼容）
    acceptance_history: list[dict] = field(default_factory=list)  # 版本历史（预留，首版不可修改）
    acceptance_results: list[dict] = field(default_factory=list)  # 判定记录（Spec §2 形状）
    outcome_evidence: str = ""       # verified / unverified:* / legacy_unverified（裁决时落）
    # ---- R3 补：证据策略（只对新任务生效）----
    # "auto" = 裁决时若风险档为 V2 且无显式契约，自动派生一条人工证据要求；
    # 空串 = 历史任务/未启用——一条不动，不回溯改 done 语义（PRD r3-auto-evidence）。
    evidence_policy: str = ""
    # ---- R5 PR3：结构化恢复请求（p1-spec-durable-retry）----
    # {kind: resume|retry, subtask_id, expected_attempt, operation_id}；
    # 机器指令不走 next_text（模型不改写、不重复执行）；消费后清空。
    recovery_request: dict | None = None
    # ---- ADR 122：Run 级自动续跑的任务侧交接 ----
    # 重启回落时登记「最后一个非终态 Run」：worker 首轮先恢复被中断的那一轮
    # （user_text=None），成功后清空并回落既有注入消息路径。空=不恢复。
    resume_from_run: str = ""
    source_session_id: str = ""  # 委派前的对话，仅用于回链，不供执行加载。
    # ADR 125：创建时的落盘格式版本。随对象走——读盘拿到哪版，回写就还是
    # 哪版（新代码不拿新语义改写旧现场）；提升版本必须先登记读迁移。
    schema_version: int = field(default_factory=lambda: schema.TASK_VERSION)


def usage_delta(before: Any, after: Any) -> dict[str, float]:
    """UsageLedger 两次快照的差值 → 本轮成本切片。

    UsageLedger 全字段为数字（telemetry.py），机械逐字段相减即可；
    快照 = dataclasses.replace 拷贝（app 层做）。
    """
    return {f.name: getattr(after, f.name) - getattr(before, f.name) for f in fields(before)}


def billing_add(task: Task, run_id: str, usage: dict, approx: bool) -> None:
    """Run 收尾时把账单切片并入任务（Run 边界落盘由调用方接着做）。"""
    task.billing.setdefault("runs", {})[run_id] = usage
    if approx:
        approx_runs = task.billing.setdefault("approx_runs", [])
        if run_id not in approx_runs:
            approx_runs.append(run_id)


def billing_totals(task: Task) -> dict[str, float]:
    """合计 = Σ run.usage（推导值，不落盘——落盘的只有明细，合计永不漂移）。"""
    total: dict[str, float] = {}
    for usage in task.billing.get("runs", {}).values():
        for key, value in usage.items():
            total[key] = total.get(key, 0) + value
    return total


def to_dict(task: Task) -> dict:
    """显式挑字段序列化（与 /api/runs 同纪律：新增字段不漏进响应）。"""
    run_ids = list(task.run_ids)
    return {
        "task_id": task.task_id,
        "goal": task.goal,
        "session_id": task.session_id,
        **({"source_session_id": task.source_session_id} if task.source_session_id else {}),
        "repo_root": task.repo_root,
        "status": task.status,
        "run_ids": run_ids,
        "artifacts": {"session_id": task.session_id, "run_ids": run_ids},   # 产物=引用，不新建存储
        "budget": task.budget,
        "billing": {
            "totals": billing_totals(task),
            "approx_runs": list(task.billing.get("approx_runs", [])),
        },
        "continuations": task.continuations,
        "started_at": task.started_at,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        # 归档（0=未归档）：前端据此把任务从主视图移出，仅在「已归档」筛选可见
        "archived_at": task.archived_at,
        "cancel_requested": task.cancel_requested,
        "fuse_fired": task.fuse_fired,
        "blocked_reason": task.blocked_reason,
        # 线五①：沙箱路径（非空=隔离中/待收口，前端据此给收口动作）
        "worktree": task.worktree,
        # ADR 117：队列/授权三件（skill/authorization 恒报；authorized_write
        # 供验收与排查「首写授权是否已落」）
        "skill": task.skill,
        "skill_name": task.skill_name,
        "skill_source": task.skill_source,
        "skill_version": task.skill_version,
        "authorization": task.authorization,
        "authorized_write": task.authorized_write,
        # P0 工作区绑定三元组 + 产物收口（前端按此呈现合入/收口；空=无绑定存量任务）
        "target_branch": task.target_branch,
        "baseline": task.baseline,
        "worktree_branch": task.worktree_branch,
        "candidate": task.candidate,
        "verified_candidate": task.verified_candidate,
        "verifications": task.verifications,
        "merge_status": task.merge_status,
        "merge_commit": task.merge_commit,
        "disposition": task.disposition,
        # R2/R3：验收面（契约 + 判定结果 + 风险档 + 结果责任标注）。
        # 无契约任务保持空串（未设置验收），不补报 legacy_unverified：
        # 新任务不得被标成「存量任务」；该标记只留给显式历史迁移。
        "acceptance": task.acceptance,
        "acceptance_results": task.acceptance_results,
        "risk_level": risk_level(task),
        "outcome_evidence": task.outcome_evidence,
    }


# ---- 绑定三元组解析（P0 Spec 2.1：创建即校验）----


def _git(args: list[str], repo: Path) -> tuple[int, str]:
    """git 封装（-C 锚定仓库根，自足不依赖 worktree.py）：成功回 stdout，失败回 stderr 原文。"""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False
        )
    except OSError as exc:
        return 1, str(exc)
    if proc.returncode == 0:
        return 0, proc.stdout.strip()
    return proc.returncode, (proc.stderr or proc.stdout).strip()


def resolve_binding(repo_root: str, target_branch: str) -> tuple[WorkspaceBinding | None, str]:
    """创建任务时解析并校验绑定三元组：返回 (绑定, 错误串)。

    错误串非空 = 创建失败原因（中文，含 git 原文）；失败不得静默回落 Facta
    工作区——「创建失败是明确失败态」（Spec 2.1 末条）。规则：
    1. repo_root 非空 → 路径存在且 rev-parse --show-toplevel 成功，归一化为
       toplevel；路径不存在/非 Git → 错误串明确。
    2. target_branch 显式指定 → 校验 refs/heads/<b> 存在；缺省 → symbolic-ref
       取当前检出分支，detached HEAD 无从取 → 创建失败。
    3. baseline = refs/heads/<target_branch> 全 SHA（创建时钉死，不跟分支头）。
    4. repo_root 空（用户未选项目）→ (None, "")：三元组留空串 = 默认工作区。
    """
    if not repo_root.strip():
        return None, ""   # 未选项目：现状语义不变
    root = Path(repo_root).expanduser()
    if not root.exists():
        return None, (
            f"仓库路径不存在：{repo_root}。"
            "请选择已登记项目或 Facta 默认工作区，或填写存在的 Git 仓库路径。"
        )
    code, out = _git(["rev-parse", "--show-toplevel"], root)
    if code != 0:
        return None, f"不是 Git 仓库（{repo_root}）：{out}"
    toplevel = out
    branch = target_branch.strip()
    if branch:
        code, out = _git(["rev-parse", "--verify", f"refs/heads/{branch}"], root)
        if code != 0:
            return None, f"目标分支不存在：{branch}（{out}）"
    else:
        code, out = _git(["symbolic-ref", "--short", "HEAD"], root)
        if code != 0:
            return None, f"未指定 target_branch 且仓库处于 detached HEAD，无当前检出分支（{out}）"
        branch = out
    code, out = _git(["rev-parse", f"refs/heads/{branch}"], root)
    if code != 0:
        return None, f"无法解析基线提交 refs/heads/{branch}（{out}）"
    return WorkspaceBinding(repo_root=Path(toplevel), target_branch=branch, baseline=out), ""


class TaskStore:
    """内存 dict 快路径 + data/tasks/<id>.json 持久真值源。

    目录创建归这里（mkdir parents）；原子写（tmp + os.replace）防半截 JSON。
    升级信号：多实例部署换外置存储（与 RunStore 同一取舍）。
    """

    def __init__(self, root: Path | None = None) -> None:
        # 懒取 TASKS_DIR（函数体里读全局）：测试 monkeypatch 模块常量即可隔离
        self.root = root or TASKS_DIR
        self._tasks: dict[str, Task] = {}
        # ADR 117 §1：调度锁——护「扫描 queued + 置 running + 起 worker」的
        # 原子性（防双起）。住实例：测试每 app 一把天然隔离（ide_lock 同款）。
        self.sched_lock = threading.Lock()
        # IR-20261202-17：worker 存活的 task_id 集合（sched_lock 护读写）。
        # 状态字面量不能代替它——worker 已落 waiting-steer 但还在 finally 收口
        # 沙箱时，用户侧的 resume 会把任务改回 queued；只看 status 会再起一个
        # worker，两个线程在同一个 Task 对象上抢沙箱/记账（实测：第二个 worker
        # 撞上正在丢弃的 worktree → 误落 blocked，恢复请求永远没人消费）。
        self.active_workers: set[str] = set()
        # M5 承诺件 b：状态迁移外发缝（app 层注入任务总线转发）。save 是
        # 「状态迁移 + Run 边界」的唯一落盘收口点，挂这里 = 任务视图每次
        # 变化都有推送。守卫在 save 内（同 Run.emit 外发缝的收口点哲学）。
        self.on_save: Any = None

    def _path(self, task_id: str) -> Path:
        # task_id 是程序生成的 uuid hex，不像会话 id 那样有自由字符串入口；
        # 从磁盘加载的路径仍做一次兜底（信任边界）
        if not task_id or any(c not in "0123456789abcdef" for c in task_id):
            raise ValueError(f"非法 task_id：{task_id}")
        return self.root / f"{task_id}.json"

    def create(
        self,
        goal: str,
        session_id: str = "",
        repo_root: str = "",
        target_branch: str = "",
        baseline: str = "",
        *,
        skill: str = "",
        authorization: str = "readonly",
        skill_name: str = "",
        skill_source: str = "",
        skill_version: str = "",
        next_text: str = "",
        acceptance: dict | None = None,
        evidence_policy: str = "",
        source_session_id: str = "",
    ) -> Task:
        now = time.time()
        task = Task(
            task_id=uuid.uuid4().hex,
            goal=goal,
            session_id=session_id,
            repo_root=repo_root,
            target_branch=target_branch,
            baseline=baseline,
            started_at=now,
            created_at=now,
            updated_at=now,
            skill=skill,
            authorization=authorization,
            skill_name=skill_name,
            skill_source=skill_source,
            skill_version=skill_version,
            next_text=next_text,
            acceptance=acceptance,
            evidence_policy=evidence_policy,
            source_session_id=source_session_id,
        )
        self._tasks[task.task_id] = task
        self.save(task)   # 创建即落盘（状态迁移的第一次）
        return task

    def get(self, task_id: str) -> Task | None:
        """先问内存，再问磁盘（重启后仍可 resume/查询——落盘的意义所在）。"""
        task = self._tasks.get(task_id)
        if task is not None:
            return task
        try:
            path = self._path(task_id)
        except ValueError:
            return None
        if not path.is_file():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        # ADR 125：未知版本拒绝（消息即恢复指引）；存量文件无字段按 v1 读。
        schema.check(raw, kind="任务", path=path, current=schema.TASK_VERSION)
        task = Task(**raw)
        self._tasks[task_id] = task
        return task

    def list(self) -> list[Task]:
        """清单，新的在前（与 /api/runs 同款语义）。磁盘文件是超集（含重启前的）。

        ADR 125：单个文件的版本不认识 → 跳过并高声记日志（恢复指引在异常里），
        不让一条读不懂的任务把整张列表带崩。
        """
        ids = {p.stem for p in self.root.glob("*.json")} | set(self._tasks)
        tasks: list[Task] = []
        for tid in ids:
            try:
                task = self.get(tid)
            except schema.SchemaVersionError as exc:
                schema.log_refusal("任务清单跳过一条", exc)
                continue
            if task is not None:
                tasks.append(task)
        return sorted(tasks, key=lambda t: t.created_at, reverse=True)

    def save(self, task: Task) -> None:
        """快照落盘（调用时机 = 状态迁移 + Run 边界，见 ADR §1）。原子写。

        落盘格式 = dataclass 字段（asdict），与 API 视图 to_dict **刻意分开**：
        to_dict 是显式挑字段的响应形状（billing 折成 totals、artifacts 现推），
        拿它落盘会让 get 的 `Task(**json)` 炸在多余键与错形状上。落盘字段的
        真值源就是 Task 定义本身——加字段 asdict 自动跟上，不第二处维护清单。
        """
        task.updated_at = time.time()
        self.root.mkdir(parents=True, exist_ok=True)
        path = self._path(task.task_id)
        # tmp 名必须每写唯一（IR-20261202-17）：调度线程 / worker / API 端点都会
        # save 同一个任务，固定 ".tmp" 会让两个写者互删临时文件——先 replace 的
        # 成功，后者的 os.replace 抛 FileNotFoundError，正在收尾的 worker 线程
        # 当场死掉（任务永久停在 running，resume 请求再没人消费）。
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(json.dumps(asdict(task), ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)
        finally:
            # replace 成功后 tmp 已不存在；失败路径清掉自己的尾巴（别人的 tmp
            # 名字不同，不会被误删）
            with suppress(OSError):
                tmp.unlink(missing_ok=True)
        # M5 承诺件 b：落盘成功后外发（先真值源后投影——推送丢了顶多少刷
        # 一次 UI，落盘不能被外发缝的故障牵连）。守卫在收口点。
        # 由此读面（GET /api/tasks/{id}）可能比推送面先看到新状态：两条通道只
        # 保证最终一致（外发必达、终态不回退），没有跨通道原子性——断言推送
        # 序列的消费方要等推送面追平，别用读面结果推断总线已到（含测试）。
        if self.on_save is not None:
            try:
                self.on_save(task)
            except Exception:   # noqa: BLE001  # 外发失败不回吞落盘
                logger.warning("任务状态外发失败（task_id=%s）", task.task_id, exc_info=True)


# ---- 续跑判定（§3）与 done 判据（评审问题 4）----


def should_continue(task: Task, run: Any, session: Any) -> bool:
    """四条全满足才续跑。run 用鸭子类型（分层纪律，见模块头）。

    1. run.status == completed（读 Run 置态，不信 RunResult 回传）
    2. 本轮未触发 stuck（原地踏步 → 等人改向，不该自动续）
    3. 活跃计划存在且未全终态（计划是续跑的契约；无计划＝一发）
    4. 未触保险丝且未取消
    """
    if task.cancel_requested or task.fuse_fired:
        return False
    if run.status != RUN_STATUS_COMPLETED:
        return False
    if any(getattr(e, "type", "") == "stuck" for e in run.events):
        return False
    plan = session.plan.view()
    return plan is not None and not plan.is_complete()


def fuse_expired(task: Task, spend: float | None = None) -> str | None:
    """保险丝判据（§3）：到期返回原因，未到期 None。

    看守线程与轮间判定共用这一份（单一判据不漂移）。成本口径 = 任务启动/
    resume 以来的增量（cost_base 是基线，resume 重置——否则一恢复就再熔断）。
    spend：任务逐笔支出（Σ 已落笔 + 在飞暂扣，调用方从 call_ledger 取）；
    缺省回落账单合计（近似口径，逐笔真值优先——Spec 4 2.3）。
    """
    if task.continuations > TASK_MAX_CONTINUATIONS:
        # > 而非 >=：计数在「决定续跑」时 +1、实际起新 Run 前才查本判据——
        # >= 会把第 MAX 次续跑决策拦在起跑前（实机最多只执行 MAX-1 次）。
        # 语义 = 允许执行恰 MAX 次续跑，第 MAX+1 次决策时才阻断（实机验收发现）。
        return f"续跑次数达上限（{TASK_MAX_CONTINUATIONS}）"
    if time.time() - task.started_at > TASK_MAX_WALL_CLOCK_S:
        return f"任务时长超上限（{TASK_MAX_WALL_CLOCK_S:.0f} 秒）"
    if TASK_MAX_COST is not None:
        spent = billing_totals(task).get("llm_cost", 0.0) - task.cost_base
        if spent >= TASK_MAX_COST:
            return f"任务成本超上限（{TASK_MAX_COST}）"
    if task.budget is not None:
        used = spend if spend is not None else billing_totals(task).get("llm_cost", 0.0)
        if used >= task.budget:
            return f"预算耗尽（budget_exhausted）：已花费 {used:.4f} ≥ 预算 {task.budget}"
    return None


def _verdict_plan(session: Any) -> Any:
    """任务裁决用的计划快照：优先活跃计划，无活跃看最后一份归档。

    归档不吸收失败（ADR 问题 4 裁定的补口，实机验收发现）：finish_plan 收官
    后 plan.view() 为 None，只读活跃计划会把「含 failed 的计划一归档」洗白成
    done——finish_plan 变成失败后门。与 tools/plan.py 的 _record_failures
    同款 archive[-1] 姿势：收官时那一轮的计划就是本次裁决对象；更早归档的
    计划视为被后续计划取代（多计划粒度裁定，ADR 115 补注）。
    """
    plan = session.plan.view()
    if plan is not None:
        return plan
    archive = session.plan.archive
    return archive[-1].view() if archive else None


def _is_task_done(session: Any) -> bool:
    """done 自数判据：全 done/skipped 才算完；无计划的委派一发即 done。

    不能用 Plan.is_complete()——它把 FAILED 也算终态（plan.py:44-46），
    拿它当 done 会把「含失败步骤的任务」误判成成功（评审问题 4）。
    """
    plan = _verdict_plan(session)
    if plan is None:
        return True
    return all(s.status in (StepStatus.DONE, StepStatus.SKIPPED) for s in plan.steps)


def _plan_has_failed(session: Any) -> bool:
    """计划含 failed 步骤 → 任务 failed（§1 状态机：出现 failed 即 failed）。"""
    plan = _verdict_plan(session)
    return plan is not None and any(s.status is StepStatus.FAILED for s in plan.steps)


def _plan_skipped_over_limit(session: Any) -> bool:
    """补注四闸（116 顺手件 3）：skipped 批量滥用成假收官后门的机械约束。

    计数口径与 _verdict_plan 一致（活跃/最后归档计划）：skipped ≥
    PLAN_SKIPPED_LIMIT → 有假收官嫌疑，本可 done 也不落 done。
    """
    plan = _verdict_plan(session)
    return (
        plan is not None
        and sum(1 for s in plan.steps if s.status is StepStatus.SKIPPED) >= PLAN_SKIPPED_LIMIT
    )


def continue_message(session: Any) -> str:
    """续跑注入消息（§3）：显式标注的续跑指令，**刻意不用 user_text=None**
    ——那是 038 崩溃续跑语义（不追加提问、heal 悬挂调用），混用污染边界。
    """
    plan = session.plan.view()
    ids = [str(s.id) for s in plan.steps if not s.status.is_terminal] if plan else []
    if not ids:
        # ponytail: 降级文案而非空串拼接（原文会输出「未终态步骤 ，」）——
        # 此路径实际难达（should_continue 保证有未终态步骤才续跑），resume
        # 代打也可能撞上，宁可啰嗦不产出病句
        return "[自动续跑] 计划已无未终态步骤，请核对完成情况；若已全部完成请明确声明。"
    marks = "/".join(f"#{i}" for i in ids)
    return f"[自动续跑] 计划尚有未终态步骤 {marks}，请继续推进；若已全部完成请明确声明。"


def _last_nonterminal_run(task: Task, metas: list[dict]) -> str:
    """任务最后一个非终态 Run（ADR 122：worker 首轮先恢复被中断的那一轮）。

    只看盘上元快照：终态 Run 无需恢复；非终态 = 服务被杀留下的孤儿轮。
    元快照缺失（RunLog 未接线/文件损坏）→ 不登记，回落既有代打路径。
    """
    terminal = {"completed", "failed", "cancelled", "interrupted"}
    status_of = {str(m.get("run_id", "")): str(m.get("status", "")) for m in metas}
    for run_id in reversed(task.run_ids):
        status = status_of.get(run_id, "")
        if status and status not in terminal:
            return run_id
    return ""


def requeue_on_boot(tasks: TaskStore, run_log: Any | None = None) -> int:
    """ADR 117 §1 重启恢复：落盘任务里非终态的按语义回落，返回处理条数。

    - queued：本就在队（next_text 已有则保留，无则空——worker 起跑时代打）。
    - running 且干净（未熔断未取消）：回落 queued 重入队；next_text 清空 →
      worker 起跑时以续跑注入消息代打，不重发 goal（会话已有进展）。
      ADR 122：给了 run_log（＝任务侧自动续跑已开）时额外登记
      `resume_from_run`——worker 首轮先做**轮级恢复**（None），再按计划续跑。
    - running 且 fuse_fired / cancel_requested：保持语义落 blocked /
      cancelled——熔断不因重启洗白（评审问题 4），取消不留悬案。
    - waiting-steer / blocked：等人工，不动。

    只在服务启动（create_app）时调一次；幂等（重跑不产生新状态）。
    """
    moved = 0
    metas = run_log.list_metas() if run_log is not None else []
    for task in tasks.list():
        if task.status != TASK_RUNNING:
            continue
        if task.fuse_fired:
            task.status = TASK_BLOCKED
            task.blocked_reason = task.blocked_reason or "重启恢复：保险丝已熔断，待人工 resume"
        elif task.cancel_requested:
            task.status = TASK_CANCELLED
        else:
            task.status = TASK_QUEUED
            task.next_text = ""
            if run_log is not None:
                task.resume_from_run = _last_nonterminal_run(task, metas)
        tasks.save(task)
        moved += 1
    return moved
