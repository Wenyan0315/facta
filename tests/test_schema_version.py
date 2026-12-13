"""ADR 125：运行时落盘结构的版本契约。

三件事必须一直成立（改一条即红）：
1. **兼容优先**：存量文件没有 `schema_version` 也能读（默认模式按 v1），
   行为与加字段之前等价。
2. **不猜版本**：读到不认识的版本一律拒绝，消息里带可执行的恢复指引；
   严格模式（`FACTA_SCHEMA_STRICT=1`）连「没声明版本」也拒绝。
3. **版本随对象走**：Task / Run / 子任务记录 / 账本都钉住创建时的版本，
   新代码不拿新语义改写旧现场。
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from facta import schema
from facta.memory.store import Session, SessionStore, load_session, save_session
from facta.orchestrator.checkpoint import CheckpointWriter, read_ledger
from facta.orchestrator.subtask import (
    STATUS_INTERRUPTED,
    STATUS_QUEUED,
    SubtaskRecord,
    SubtaskStore,
    reconcile_subtasks,
)
from facta.orchestrator.task import Task, TaskStore
from facta.server.run_log import RunLog
from facta.server.run_store import ApprovalStore, Run

GUIDANCE = "处置："     # 拒绝消息必须给可执行动作，不只解释原因


def _write_json(path: Path, payload: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _task_file(root: Path, **overrides) -> Path:
    task = Task(
        task_id="a" * 32,
        goal="版本化",
        session_id="20261213-120000",
        created_at=1.0,
        updated_at=1.0,
    )
    raw = asdict(task)
    raw.update(overrides)
    return _write_json(root / f"{task.task_id}.json", raw)


def _subtask_record(subtask_id: str = "b" * 32) -> SubtaskRecord:
    return SubtaskRecord(
        subtask_id=subtask_id,
        batch_id="batch-1",
        parent_task_id="c" * 32,
        parent_session_id="20261213-120000",
        origin_run_id="d" * 32,
        parent_tool_call_id="call_1",
        ordinal=0,
        task_text="只读子任务",
        tools=[],
        max_rounds=1,
        read_only=True,
    )


# ---- 1. 兼容：缺字段 = 历史 v1，照常读 ----------------------------------


def test_legacy_session_without_version_reads(tmp_path: Path):
    path = _write_json(tmp_path / "20261213-120000.json", {
        "title": "老会话",
        "messages": [{"role": "user", "content": "你好"}],
        "memory": {"summary": None, "summarized_upto": 1},
    })
    session = load_session(path)
    assert session.title == "老会话"
    assert len(session.messages) == 1


def test_legacy_session_with_old_version_field_reads(tmp_path: Path):
    """早期会话文件把版本写在 `version` 字段——读别名认它，不因改名而拒读。"""
    path = _write_json(tmp_path / "20261213-120000.json", {
        "version": 1, "title": "老字段", "messages": [],
    })
    assert load_session(path).title == "老字段"


def test_legacy_task_and_run_meta_without_version_read(tmp_path: Path):
    root = tmp_path / "tasks"
    path = _task_file(root)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw.pop("schema_version")
    _write_json(path, raw)

    task = TaskStore(root=root).get("a" * 32)
    assert task is not None and task.goal == "版本化"
    assert task.schema_version == schema.TASK_VERSION

    log = RunLog(tmp_path / "runs")
    meta = {"run_id": "e" * 32, "session_id": "20261213-120000", "status": "completed"}
    _write_json(log.root / f"{meta['run_id']}.json", meta)
    loaded = log.load(meta["run_id"])
    assert loaded is not None and loaded[0]["run_id"] == meta["run_id"]


def test_legacy_approval_archive_without_version_reads(tmp_path: Path):
    store = ApprovalStore(path=_write_json(tmp_path / "approvals.json", {"items": []}))
    assert store.all() == []


def test_legacy_ledger_without_version_reads(tmp_path: Path):
    path = tmp_path / "20261213-120000.jsonl"
    path.write_text(
        "\n".join([
            json.dumps({"type": "run", "run_id": "f" * 32}),
            json.dumps({"type": "intent", "id": "call_1", "name": "read_file"}),
            json.dumps({"type": "result", "id": "call_1", "result": "ok"}),
        ]) + "\n",
        encoding="utf-8",
    )
    ledger = read_ledger(path)
    assert ledger.intents == {"call_1": "read_file"}
    assert ledger.results == {"call_1": "ok"}


def test_legacy_subtask_record_without_version_reads(tmp_path: Path):
    store = SubtaskStore(root=tmp_path / "subtasks")
    record = _subtask_record()
    store.create(record, Session())
    path = store.dir(record.subtask_id) / "record.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw.pop("schema_version")
    _write_json(path, raw)

    loaded = store.load(record.subtask_id)
    assert loaded is not None and loaded.status == STATUS_QUEUED


# ---- 2. 写侧：所有结构都写当前版本 --------------------------------------


def test_writers_stamp_current_version(tmp_path: Path):
    session_path = tmp_path / "sessions" / "20261213-120000.json"
    save_session(Session(), session_path)
    raw_session = json.loads(session_path.read_text(encoding="utf-8"))
    assert raw_session["schema_version"] == schema.SESSION_VERSION
    assert "version" not in raw_session   # 旧字段名不再写出

    task_store = TaskStore(root=tmp_path / "tasks")
    task = task_store.create(goal="打版本")
    raw_task = json.loads(task_store._path(task.task_id).read_text(encoding="utf-8"))
    assert raw_task["schema_version"] == schema.TASK_VERSION

    log = RunLog(tmp_path / "runs")
    log.write_meta(Run(run_id="1" * 32, session_id="20261213-120000"))
    assert log.read_meta("1" * 32)["schema_version"] == schema.RUN_VERSION

    approvals = ApprovalStore(path=tmp_path / "approvals.json")
    approvals.create(task_id="", run_id="1" * 32, tool="write_file", arguments={})
    raw_approvals = json.loads(approvals.path.read_text(encoding="utf-8"))
    assert raw_approvals["schema_version"] == schema.APPROVAL_VERSION

    ledger_path = tmp_path / "checkpoints" / "20261213-120000.jsonl"
    CheckpointWriter(ledger_path, lambda: None).begin("2" * 32)
    first = json.loads(ledger_path.read_text(encoding="utf-8").splitlines()[0])
    assert first["schema_version"] == schema.LEDGER_VERSION

    subtasks = SubtaskStore(root=tmp_path / "subtasks")
    record = _subtask_record()
    subtasks.create(record, Session())
    raw_record = json.loads(
        (subtasks.dir(record.subtask_id) / "record.json").read_text(encoding="utf-8")
    )
    assert raw_record["schema_version"] == schema.SUBTASK_VERSION


# ---- 3. 不猜版本：不认识的版本一律拒绝，并给恢复指引 --------------------


def _assert_refused(exc_info, kind_fragment: str, version: int) -> None:
    message = str(exc_info.value)
    assert kind_fragment in message
    assert f"schema_version={version}" in message
    assert GUIDANCE in message


def test_newer_session_version_refused(tmp_path: Path):
    path = _write_json(tmp_path / "20261213-120000.json", {
        "schema_version": 99,
        "messages": [],
    })
    with pytest.raises(schema.SchemaVersionError) as exc:
        load_session(path)
    _assert_refused(exc, "会话", 99)


def test_newer_task_version_refused(tmp_path: Path):
    root = tmp_path / "tasks"
    _task_file(root, schema_version=99)
    with pytest.raises(schema.SchemaVersionError) as exc:
        TaskStore(root=root).get("a" * 32)
    _assert_refused(exc, "任务", 99)


def test_newer_run_meta_version_refused(tmp_path: Path):
    log = RunLog(tmp_path / "runs")
    _write_json(log.root / f"{'3' * 32}.json", {
        "schema_version": 99, "run_id": "3" * 32, "session_id": "x", "status": "completed",
    })
    with pytest.raises(schema.SchemaVersionError) as exc:
        log.load("3" * 32)
    _assert_refused(exc, "Run 元快照", 99)


def test_newer_approval_version_refused_and_archive_untouched(tmp_path: Path):
    payload = {"schema_version": 99, "items": [{"id": "keep-me"}]}
    path = _write_json(tmp_path / "approvals.json", payload)
    store = ApprovalStore(path=path)
    with pytest.raises(schema.SchemaVersionError) as exc:
        store.all()
    _assert_refused(exc, "审批档", 99)
    # 拒绝 ≠ 损坏：不得重建空档把真档覆盖掉
    assert json.loads(path.read_text(encoding="utf-8")) == payload


def test_newer_ledger_version_refused(tmp_path: Path):
    path = tmp_path / "20261213-120000.jsonl"
    path.write_text(
        json.dumps({"type": "run", "run_id": "4" * 32, "schema_version": 99}) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(schema.SchemaVersionError) as exc:
        read_ledger(path)
    _assert_refused(exc, "Run 账本", 99)


def test_newer_subtask_version_refused(tmp_path: Path):
    store = SubtaskStore(root=tmp_path / "subtasks")
    record = _subtask_record()
    store.create(record, Session())
    path = store.dir(record.subtask_id) / "record.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["schema_version"] = 99
    _write_json(path, raw)

    with pytest.raises(schema.SchemaVersionError) as exc:
        store.load(record.subtask_id)
    _assert_refused(exc, "子任务记录", 99)


def test_non_integer_version_refused(tmp_path: Path):
    path = _write_json(tmp_path / "20261213-120000.json", {
        "schema_version": "two", "messages": [],
    })
    with pytest.raises(schema.SchemaVersionError) as exc:
        load_session(path)
    assert GUIDANCE in str(exc.value)


# ---- 4. 严格模式：默认关（兼容），开了才拒绝「没声明版本」 --------------


def test_strict_mode_refuses_unversioned(tmp_path: Path, monkeypatch):
    path = _write_json(tmp_path / "20261213-120000.json", {"messages": []})
    assert load_session(path).messages == []          # 默认：按 v1 兼容

    monkeypatch.setenv("FACTA_SCHEMA_STRICT", "1")
    with pytest.raises(schema.SchemaVersionError) as exc:
        load_session(path)
    assert schema.STRICT_ENV in str(exc.value)
    assert GUIDANCE in str(exc.value)


def test_session_list_skips_refused_file(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions")
    store.create(Session(title="好的"))
    bad = _write_json(store.dir / "20260101-000000.json", {
        "schema_version": 99, "messages": [],
    })
    metas = store.list_metas()
    assert [m.title for m in metas] == ["好的"]
    assert bad.is_file()      # 跳过 ≠ 改写/删除


# ---- 5. 版本随对象走：新代码不改写旧现场 --------------------------------


def test_task_save_keeps_creation_version(tmp_path: Path, monkeypatch):
    root = tmp_path / "tasks"
    store = TaskStore(root=root)
    old = store.create(goal="升级前创建")
    old_path = store._path(old.task_id)

    monkeypatch.setattr(schema, "TASK_VERSION", 2)   # 模拟下一次格式升级
    store.save(old)                                   # 回写不得把旧现场升版
    assert json.loads(old_path.read_text(encoding="utf-8"))["schema_version"] == 1

    fresh = store.create(goal="升级后创建")
    assert fresh.schema_version == 2                  # 新任务钉在新版本
    fresh_raw = json.loads(store._path(fresh.task_id).read_text(encoding="utf-8"))
    assert fresh_raw["schema_version"] == 2

    # v1 现场没有登记读迁移 → 拒绝（不是猜读），指引在消息里
    with pytest.raises(schema.SchemaVersionError):
        TaskStore(root=root).get(old.task_id)   # 新实例：绕过内存里那份旧对象


def test_run_meta_keeps_creation_version(tmp_path: Path, monkeypatch):
    log = RunLog(tmp_path / "runs")
    old = Run(run_id="5" * 32, session_id="20261213-120000")
    log.write_meta(old)

    monkeypatch.setattr(schema, "RUN_VERSION", 2)
    log.write_meta(old)                               # 同一 Run 回写：仍是 1
    old_meta = json.loads((log.root / f"{old.run_id}.json").read_text(encoding="utf-8"))
    assert old_meta["schema_version"] == 1

    fresh = Run(run_id="6" * 32, session_id="20261213-120000")
    log.write_meta(fresh)
    new_meta = json.loads((log.root / f"{fresh.run_id}.json").read_text(encoding="utf-8"))
    assert new_meta["schema_version"] == 2


def test_ledger_resume_keeps_file_version(tmp_path: Path):
    """同一本账不出现两种版本语义：老账本（无版本）追加段仍按 v1 落。"""
    path = tmp_path / "20261213-120000.jsonl"
    path.write_text(
        json.dumps({"type": "run", "run_id": "7" * 32}) + "\n", encoding="utf-8"
    )
    CheckpointWriter(path, lambda: None).resume("8" * 32)

    run_lines = [
        record
        for record in (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())
        if record["type"] == "run"
    ]
    assert [line.get(schema.FIELD, 1) for line in run_lines] == [1, 1]


def test_ledger_resume_refuses_unreadable_file(tmp_path: Path):
    """账本版本读不懂时拒绝追加——不在自己解释不了的现场上继续写。"""
    path = tmp_path / "20261213-120000.jsonl"
    path.write_text(
        json.dumps({"type": "run", "run_id": "9" * 32, "schema_version": 99}) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(schema.SchemaVersionError):
        CheckpointWriter(path, lambda: None).resume("8" * 32)


# ---- 6. 集合扫描：一条读不懂不拖垮整体 ----------------------------------


def test_subtask_reconcile_skips_unreadable_record(tmp_path: Path):
    store = SubtaskStore(root=tmp_path / "subtasks")
    good = _subtask_record()
    store.create(good, Session())                     # queued，应被 reconcile

    bad = _subtask_record(subtask_id="e" * 32)
    store.create(bad, Session())
    bad_path = store.dir(bad.subtask_id) / "record.json"
    raw = json.loads(bad_path.read_text(encoding="utf-8"))
    raw["schema_version"] = 99
    _write_json(bad_path, raw)

    assert reconcile_subtasks(store) == 1             # 只有好的那条被收口
    assert store.load(good.subtask_id).status == STATUS_INTERRUPTED
    with pytest.raises(schema.SchemaVersionError):
        store.load(bad.subtask_id)
