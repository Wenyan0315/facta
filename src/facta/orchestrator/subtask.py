"""Durable Subtask PR1：子任务的持久记录、私有 Session 与私有账本。

外部评审 R5 的第一个垂直切片，只覆盖 **Task 内只读 fan-out**。本模块不执行
任务、不恢复任务，只负责「现场」的真值源：

    tasks/subtasks/<subtask_id>/
    ├── record.json                 最小状态快照（状态机 + 归属 + 摘要）
    ├── session.json                子 Agent 上下文（与普通会话同格式，但私有）
    ├── checkpoint-attempt-1.jsonl  本 attempt 的工具 intent/result 账本
    └── events.jsonl                审计/下钻事件（不含结果全文）

三条边界（与 Spec §2 一致）：
- 先持久化、后执行：调用方必须在首次模型调用前 create（record + session）与
  begin（账本）；本模块的写失败一律抛 PersistenceError，不静默降级。
- Session 是上下文真值源，ledger 是工具事实真值源，events 只做审计——三者
  职责不互相替代，events 不复制工具结果全文。
- 目录只接受服务端生成的 32 位 hex id（路径白名单），所有写入走 tmp +
  os.replace 原子换名；per-store 锁为 PR2/PR3 的并发接管打底。
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from facta import schema
from facta.core.atomic import atomic_write_json
from facta.memory.store import Session, load_session, save_session
from facta.paths import TASKS_DIR

logger = logging.getLogger(__name__)

SUBTASK_SCHEMA_VERSION = schema.SUBTASK_VERSION

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
STATUS_INTERRUPTED = "interrupted"   # PR2 启动 reconcile 才会写入；PR1 不产生

_TERMINAL = frozenset({STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELLED})
_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class PersistenceError(RuntimeError):
    """durable 承诺被打破：现场无法可靠落盘。

    与旧 CheckpointWriter 的「写失败也继续」相反——durable 路径下继续跑
    等于制造一个无法恢复的假现场，必须让调用方中止并如实报告
    `durable_unavailable`。
    """


@dataclass
class SubtaskRecord:
    """一个可恢复子任务的最小状态快照（字段语义见 Spec §2.3）。"""

    subtask_id: str
    batch_id: str
    parent_task_id: str
    parent_session_id: str
    origin_run_id: str
    parent_tool_call_id: str
    ordinal: int
    task_text: str
    tools: list[str]
    max_rounds: int
    read_only: bool
    status: str = STATUS_QUEUED
    attempt: int = 1
    active_run_id: str = ""       # 只表示当前活跃 Run；终态清空
    last_run_id: str = ""         # 最近一次实际执行段；终态保留（UI 展示真值）
    recovery_operation_id: str | None = None
    recovery_kind: str = ""       # resume / retry：与 operation 成对，防跨类型复用
    result_summary: str = ""
    error: dict | None = None
    artifact_refs: list[str] = field(default_factory=list)
    evidence_refs: list[str] = field(default_factory=list)
    rounds_used: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0
    started_at: float = 0.0
    finished_at: float = 0.0
    schema_version: int = SUBTASK_SCHEMA_VERSION


def new_subtask_id() -> str:
    """服务端生成子任务 id：跨 attempt 稳定，永远不来自模型拼接。"""
    return uuid.uuid4().hex


def _now() -> float:
    return time.time()


class SubtaskStore:
    """磁盘真值源 + 原子写 + per-ID 临界区。"""

    def __init__(self, root: Path | None = None) -> None:
        # 懒取 TASKS_DIR（函数体里读全局）：测试 monkeypatch 模块常量即可隔离，
        # 与 TaskStore 的隔离惯例同款。
        self.root = root or (TASKS_DIR / "subtasks")
        self._lock = threading.Lock()

    # ---- 路径（白名单 + 幂等派生） ----

    @staticmethod
    def _check_id(subtask_id: str) -> str:
        if not subtask_id or not _ID_RE.match(subtask_id):
            raise ValueError(f"非法 subtask_id：{subtask_id!r}")
        return subtask_id

    def dir(self, subtask_id: str) -> Path:
        return self.root / self._check_id(subtask_id)

    def session_path(self, subtask_id: str) -> Path:
        return self.dir(subtask_id) / "session.json"

    def archived_session_path(self, subtask_id: str, attempt: int) -> Path:
        """旧 attempt 的底片归档位（PR3 retry 不覆盖旧证据，Spec §1）。"""
        return self.dir(subtask_id) / f"session-attempt-{attempt}.json"

    def archive_session(self, subtask_id: str, attempt: int) -> None:
        """retry 换新 Session 前把旧 attempt 底片留档；不存在则静默跳过。"""
        src = self.session_path(subtask_id)
        if src.is_file():
            src.replace(self.archived_session_path(subtask_id, attempt))

    def ledger_path(self, subtask_id: str, attempt: int) -> Path:
        if attempt < 1:
            raise ValueError(f"非法 attempt：{attempt}")
        return self.dir(subtask_id) / f"checkpoint-attempt-{attempt}.jsonl"

    def events_path(self, subtask_id: str) -> Path:
        return self.dir(subtask_id) / "events.jsonl"

    # ---- 写（create / save / transition） ----

    def create(self, record: SubtaskRecord, session: Session) -> None:
        """建现场：先 session 再 record。任一失败 → 清目录并抛 PersistenceError。

        顺序是有意的：record 一旦可见就代表「可恢复现场存在」，而恢复必须
        先有上下文；先写 record 会留下「有记录、无底片」的假现场。
        """
        with self._lock:
            d = self.dir(record.subtask_id)
            try:
                d.mkdir(parents=True, exist_ok=True)
                save_session(session, self.session_path(record.subtask_id))
                # 审计文件建空壳：现场目录布局从第一刻起就是完整的（下钻
                # 不需要猜「文件为什么不存在」）
                self.events_path(record.subtask_id).touch()
                record.created_at = record.created_at or _now()
                self._write(record)
            except OSError as exc:
                shutil.rmtree(d, ignore_errors=True)
                raise PersistenceError(
                    f"子任务现场初始化失败（{record.subtask_id}）：{exc}"
                ) from exc

    def save(self, record: SubtaskRecord) -> None:
        with self._lock:
            self._write(record)

    def transition(
        self,
        subtask_id: str,
        *,
        expect_status: str | Iterable[str],
        expect_attempt: int | None = None,
        mutate: Callable[[SubtaskRecord], None],
    ) -> SubtaskRecord | None:
        """CAS 状态迁移：状态/attempt 不匹配返回 None；匹配则原地 mutate 后落盘。

        PR1 用它做 queued→running 与 running→终态；PR3 的 resume/retry 复用。
        mutate 内只改字段，不做 I/O——写盘由本方法收口，失败抛 PersistenceError。
        """
        expected = (
            {expect_status} if isinstance(expect_status, str) else set(expect_status)
        )
        with self._lock:
            record = self._read(subtask_id)
            if record is None:
                return None
            if record.status not in expected:
                return None
            if expect_attempt is not None and record.attempt != expect_attempt:
                return None
            mutate(record)
            self._write(record)
            return record

    def load(self, subtask_id: str) -> SubtaskRecord | None:
        """读记录；不存在/坏文件/非法 id → None（恢复侧按「无现场」处理）。"""
        with self._lock:
            return self._read(subtask_id)

    def append_event(self, subtask_id: str, type_: str, data: dict) -> None:
        """审计事件：best-effort，不抛错、不复制工具结果全文。

        归属字段（复审 P1）：`attempt` / `run_id` / `seq` 随每条事件落盘，
        让事件能稳定归属到具体执行段；`seq` 为该子任务事件文件内单调序号
        （单写入者假设；并发写时序号可能重复，审计不是恢复真值源）。
        """
        record = {"type": type_, "ts": _now()}
        for key in ("id", "name", "task"):
            value = data.get(key)
            if value:
                record[key] = value
        try:
            rec = self._read(subtask_id)
            if rec is not None:
                record["attempt"] = rec.attempt
                record["run_id"] = rec.active_run_id or rec.last_run_id
            path = self.events_path(subtask_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            seq = 1
            if path.is_file():
                with open(path, encoding="utf-8") as f:
                    seq = sum(1 for _ in f) + 1
            record["seq"] = seq
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except (OSError, ValueError):
            pass   # 审计不是真值源；丢了不影响恢复，不值得中止任务

    # ---- 内部：无锁读取与原子写（调用方已持锁） ----

    def _read(self, subtask_id: str) -> SubtaskRecord | None:
        try:
            path = self.dir(subtask_id) / "record.json"
        except ValueError:
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return None
        # ADR 125：未知版本拒绝（消息即恢复指引）。坏文件/缺字段仍按「无现场」
        # 返回 None——那是 PR1 既有语义，不是版本问题。
        schema.check(raw, kind="子任务记录", path=path, current=schema.SUBTASK_VERSION)
        try:
            return SubtaskRecord(**raw)
        except TypeError:
            return None

    def _write(self, record: SubtaskRecord) -> None:
        record.updated_at = _now()
        d = self.dir(record.subtask_id)
        path = d / "record.json"
        try:
            d.mkdir(parents=True, exist_ok=True)
            # L4 同款：临时名每写唯一（并发写同一 record 不互删）
            atomic_write_json(path, asdict(record))
        except OSError as exc:
            raise PersistenceError(
                f"record 落盘失败（{record.subtask_id}）：{exc}"
            ) from exc


def load_subtask_session(store: SubtaskStore, subtask_id: str) -> Session:
    """读子 Session（PR2 恢复入口；PR1 只用于测试与下钻）。"""
    return load_session(store.session_path(subtask_id))


def _iter_records(store: SubtaskStore) -> list[SubtaskRecord]:
    """扫全量记录（启动 reconcile 与 barrier 定位共用的最小遍历）。

    ADR 125：单条记录的版本不认识 → 跳过并高声记日志（恢复指引在异常里）。
    启动 reconcile 不能因为一个读不懂的现场就起不来服务。
    """
    found: list[SubtaskRecord] = []
    if not store.root.is_dir():
        return found
    for d in sorted(store.root.iterdir()):
        if not d.is_dir() or not _ID_RE.match(d.name):
            continue   # batches/ 等非子任务目录、临时文件不混入
        try:
            record = store.load(d.name)
        except schema.SchemaVersionError as exc:
            schema.log_refusal("子任务扫描跳过一条", exc)
            continue
        if record is not None:
            found.append(record)
    return found


def reconcile_subtasks(store: SubtaskStore) -> int:
    """启动 reconcile（R5 PR2，提案 §6.1）：非终态现场落 interrupted，返回处理条数。

    - queued/running → interrupted，清 active_run_id，保留 attempt/session/
      ledger/events（现场原样，等父 Run 新一轮接管）；
    - completed/failed/cancelled/interrupted 不动（终态不被重启洗白；
      interrupted 不重复处理）；
    - 幂等：重跑零新状态、零执行事件、不增 attempt；
    - 启动阶段不起子任务线程——恢复只由父 Task 的新 Run 驱动。
    """
    moved = 0

    def _to_interrupted(rec: SubtaskRecord) -> None:
        rec.status = STATUS_INTERRUPTED
        rec.active_run_id = ""

    for record in _iter_records(store):
        if record.status not in (STATUS_QUEUED, STATUS_RUNNING):
            continue
        store.transition(
            record.subtask_id,
            expect_status=(STATUS_QUEUED, STATUS_RUNNING),
            mutate=_to_interrupted,
        )
        moved += 1
    return moved


def records_for_tool_call(store: SubtaskStore, parent_tool_call_id: str) -> list[SubtaskRecord]:
    """按父 tool_call id 检索 durable 记录（恢复侧定位未完结 barrier）。"""
    return [
        r for r in _iter_records(store)
        if r.parent_tool_call_id == parent_tool_call_id
    ]


def records_for_parent(store: SubtaskStore, parent_task_id: str) -> list[SubtaskRecord]:
    """按父 Task 检索记录（PR3 清单面 / PR4a 视图：按 ordinal 稳定排序）。

    排序由服务端定（p1-spec-durable-ui-evidence §1.4 U2）：前端不自行排序；
    ordinal 相同（理论上不该发生）用创建时刻与 id 兜底，保证响应顺序可复现。
    """
    rows = [
        r for r in _iter_records(store)
        if r.parent_task_id == parent_task_id
    ]
    rows.sort(key=lambda r: (r.ordinal, r.created_at, r.subtask_id))
    return rows


def subtask_summaries(store: SubtaskStore) -> dict[str, dict]:
    """一次扫描生成任务列表协作摘要，避免前端逐任务请求形成 N+1。

    只返回聚合计数与最近更新时间，不复制任务书、Session 或错误详情；
    完整记录仍由 ``/api/tasks/{task_id}/subtasks`` 按需下钻。
    """
    counts: dict[str, dict] = {}
    batches: dict[str, set[str]] = {}
    for record in _iter_records(store):
        row = counts.setdefault(record.parent_task_id, {
            "total": 0,
            "completed": 0,
            "running": 0,
            "queued": 0,
            "failed": 0,
            "interrupted": 0,
            "cancelled": 0,
            "attention": 0,
            "batches": 0,
            "updated_at": 0.0,
        })
        row["total"] += 1
        if record.status in (
            STATUS_COMPLETED, STATUS_RUNNING, STATUS_QUEUED,
            STATUS_FAILED, STATUS_INTERRUPTED, STATUS_CANCELLED,
        ):
            row[record.status] += 1
        row["updated_at"] = max(row["updated_at"], record.updated_at)
        batches.setdefault(record.parent_task_id, set()).add(record.batch_id)
    for task_id, row in counts.items():
        row["attention"] = row[STATUS_FAILED] + row[STATUS_INTERRUPTED]
        row["batches"] = len(batches[task_id])
    return counts
