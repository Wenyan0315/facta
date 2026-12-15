"""ADR 115（M1）数据层验收：Task 实体 / TaskStore / 续跑判定 / 保险丝 / 分账。

钉子测试也在这里：task.py 不 import server/（分层纪律），Run 状态字面量
与 run_store 常量同值靠 test_run_status_literal_pinned 锁死漂移。
"""

import threading
import time

from facta.core.telemetry import UsageLedger
from facta.core.types import Message
from facta.memory.store import Session
from facta.orchestrator.task import (
    PLAN_SKIPPED_LIMIT,
    RUN_STATUS_COMPLETED,
    TASK_DONE,
    TASK_MAX_CONTINUATIONS,
    TASK_MAX_COST,
    TASK_MAX_WALL_CLOCK_S,
    TASK_QUEUED,
    TASK_WAITING_STEER,
    Task,
    TaskStore,
    _is_task_done,
    _plan_has_failed,
    _plan_skipped_over_limit,
    billing_add,
    billing_totals,
    continue_message,
    fuse_expired,
    should_continue,
    to_dict,
    usage_delta,
)
from facta.server.app import _task_verdict
from facta.server.run_store import STATUS_CANCELLED, STATUS_COMPLETED, STATUS_FAILED, Run


def _run(status: str = STATUS_COMPLETED) -> Run:
    run = Run(run_id="r1", session_id="s1")
    run.status = status
    return run


def _session_with_plan(*titles: str) -> Session:
    s = Session()
    s.plan.make_plan([{"title": t} for t in titles])
    return s


# ---- 钉子：分层纪律 ----


def test_run_status_literal_pinned():
    """task.py 的 RUN_STATUS_COMPLETED 必须与 run_store 常量同值。

    task 不 import server（倒依赖是层污染），跨模块一致靠这一根钉子。
    """
    assert RUN_STATUS_COMPLETED == STATUS_COMPLETED


# ---- 续跑判定（§3）----


def test_should_continue_open_plan_completed_run():
    task = Task(task_id="t1", goal="g")
    assert should_continue(task, _run(), _session_with_plan("a", "b")) is True


def test_should_continue_requires_completed_run():
    task = Task(task_id="t1", goal="g")
    assert should_continue(task, _run(STATUS_FAILED), _session_with_plan("a")) is False
    assert should_continue(task, _run(STATUS_CANCELLED), _session_with_plan("a")) is False


def test_should_continue_blocked_by_stuck():
    task = Task(task_id="t1", goal="g")
    run = _run()
    run.emit("stuck", {"tools": ["x"]})
    assert should_continue(task, run, _session_with_plan("a")) is False


def test_should_continue_blocked_by_cancel_or_fuse():
    session = _session_with_plan("a")
    cancelled = Task(task_id="t1", goal="g", cancel_requested=True)
    assert should_continue(cancelled, _run(), session) is False
    fused = Task(task_id="t1", goal="g", fuse_fired=True)
    assert should_continue(fused, _run(), session) is False


def test_should_continue_requires_active_plan():
    task = Task(task_id="t1", goal="g")
    # 无计划＝一发委派，不续跑
    assert should_continue(task, _run(), Session()) is False
    # 计划已全终态（含 failed）也不续跑——is_complete 把 FAILED 也算终态
    s = _session_with_plan("a")
    s.plan.update_step(1, "failed", "没成")
    assert should_continue(task, _run(), s) is False


# ---- done 自数判据（评审问题 4）----


def test_done_judgement_without_plan():
    assert _is_task_done(Session()) is True


def test_done_judgement_all_done_or_skipped():
    s = _session_with_plan("a", "b")
    s.plan.update_step(1, "done", "好了")
    s.plan.update_step(2, "skipped", "不需要了")
    assert _is_task_done(s) is True
    assert _plan_has_failed(s) is False


def test_done_judgement_failed_step_is_not_done():
    s = _session_with_plan("a", "b")
    s.plan.update_step(1, "done", "好了")
    s.plan.update_step(2, "failed", "没成")
    assert _is_task_done(s) is False   # 不能用 Plan.is_complete（它把 FAILED 算终态）
    assert _plan_has_failed(s) is True


def test_done_judgement_archive_does_not_absorb_failure():
    """finish_plan 归档不吸收失败（ADR 问题 4 补口，实机验收发现）。

    模型收官归档含 failed 的计划后 view() 为 None——判 done 就是给
    「用 finish_plan 洗白失败」开后门（真机第二轮实测踩中）。裁决回落到
    最后一份归档计划。
    """
    s = _session_with_plan("a", "b")
    s.plan.update_step(1, "done", "好了")
    s.plan.update_step(2, "failed", "没成")
    s.plan.finish_plan("收官")
    assert s.plan.view() is None   # 前提：活跃计划已归档
    assert _is_task_done(s) is False
    assert _plan_has_failed(s) is True


def test_done_judgement_last_archived_plan_wins():
    """多份归档只看最后一份：后续计划取代先前计划的失败（粒度裁定，ADR 补注）。"""
    s = _session_with_plan("旧计划")
    s.plan.update_step(1, "failed", "旧的没做成")
    s.plan.finish_plan("旧收官")
    s.plan.make_plan([{"title": "新计划"}])
    s.plan.update_step(1, "done", "补做成功")
    s.plan.finish_plan("新收官")
    assert _is_task_done(s) is True
    assert _plan_has_failed(s) is False


# ---- 保险丝判据（§3，看守与轮间共用一份）----


def test_fuse_continuations():
    # 边界语义（实机验收发现的 off-by-one 修复）：允许执行恰 MAX 次续跑，
    # 第 MAX+1 次决策时才判定达上限（>= 会把第 MAX 次拦在起跑前）
    task = Task(task_id="t1", goal="g", started_at=time.time(), continuations=TASK_MAX_CONTINUATIONS)
    assert fuse_expired(task) is None
    task.continuations = TASK_MAX_CONTINUATIONS + 1
    assert "续跑" in (fuse_expired(task) or "")
    task.continuations = 0
    assert fuse_expired(task) is None


def test_fuse_wall_clock(monkeypatch):
    monkeypatch.setattr("facta.orchestrator.task.TASK_MAX_WALL_CLOCK_S", 1.0)
    task = Task(task_id="t1", goal="g", started_at=time.time() - 10)
    assert "时长" in (fuse_expired(task) or "")
    task.started_at = time.time()
    assert fuse_expired(task) is None


def test_fuse_cost_with_base(monkeypatch):
    monkeypatch.setattr("facta.orchestrator.task.TASK_MAX_COST", 1.0)
    task = Task(task_id="t1", goal="g", started_at=time.time())
    billing_add(task, "r1", {"llm_cost": 2.0}, approx=False)
    assert "成本" in (fuse_expired(task) or "")
    # cost_base 基线（resume 重置）：已花的不算新预算
    task.cost_base = 2.0
    assert fuse_expired(task) is None


def test_fuse_defaults_are_sane():
    assert TASK_MAX_CONTINUATIONS >= 1
    assert TASK_MAX_WALL_CLOCK_S > 0
    assert TASK_MAX_COST is None or TASK_MAX_COST > 0


# ---- 分账（§2）----


def test_usage_delta():
    before = UsageLedger()
    after = UsageLedger()
    after.llm_calls = 3
    after.llm_cost = 1.5
    after.tokens_in = 100
    delta = usage_delta(before, after)
    assert delta["llm_calls"] == 3
    assert delta["llm_cost"] == 1.5
    assert delta["tokens_in"] == 100
    assert delta["tokens_out"] == 0


def test_billing_add_and_totals():
    task = Task(task_id="t1", goal="g")
    billing_add(task, "r1", {"llm_cost": 1.0, "llm_calls": 2}, approx=False)
    billing_add(task, "r2", {"llm_cost": 0.5, "llm_calls": 1}, approx=True)
    totals = billing_totals(task)
    assert totals["llm_cost"] == 1.5
    assert totals["llm_calls"] == 3
    assert task.billing["approx_runs"] == ["r2"]   # 近似标注只进名单，不改数字
    # 同一 Run 重复入账不重复记近似
    billing_add(task, "r2", {"llm_cost": 0.5, "llm_calls": 1}, approx=True)
    assert task.billing["approx_runs"] == ["r2"]


# ---- 续跑注入消息 ----


def test_continue_message_lists_open_steps():
    s = _session_with_plan("a", "b")
    text = continue_message(s)
    assert "#1" in text and "#2" in text
    assert text.startswith("[自动续跑]")


def test_continue_message_no_open_steps_degrades():
    s = _session_with_plan("a")
    s.plan.update_step(1, "done", "好了")
    text = continue_message(s)
    assert "已无未终态步骤" in text   # 不产出「未终态步骤 ，」病句


# ---- TaskStore 持久化（内存快路径 + 磁盘真值源）----


def test_task_store_roundtrip(tmp_path):
    store = TaskStore(root=tmp_path)
    task = store.create("做成这件事", session_id="20260101-000000", repo_root="/x")
    assert task.status == TASK_QUEUED
    assert (tmp_path / f"{task.task_id}.json").is_file()

    task.status = TASK_DONE
    task.run_ids.append("r1")
    billing_add(task, "r1", {"llm_cost": 0.3}, approx=False)
    store.save(task)

    # 新实例从磁盘懒加载（重启后仍可 resume/查询）
    fresh = TaskStore(root=tmp_path)
    loaded = fresh.get(task.task_id)
    assert loaded is not None
    assert loaded.status == TASK_DONE
    assert loaded.run_ids == ["r1"]
    assert billing_totals(loaded)["llm_cost"] == 0.3


def test_task_store_archived_at_roundtrip_and_legacy_file(tmp_path):
    """归档时间戳随任务落盘；老任务文件没有该字段时按 0（未归档）读入。

    归档是独立维度（PRD prd-task-archive.md §2）：status 不变，只多一个时间戳，
    所以老文件兼容必须是「缺字段=0」而不是加载失败。
    """
    store = TaskStore(root=tmp_path)
    task = store.create("归档一条", session_id="20260101-000000")
    task.status = TASK_DONE
    task.archived_at = 1_700_000_000.0
    store.save(task)

    loaded = TaskStore(root=tmp_path).get(task.task_id)
    assert loaded is not None
    assert loaded.archived_at == 1_700_000_000.0
    assert loaded.status == TASK_DONE          # 归档不改状态

    legacy = tmp_path / "deadbeef.json"
    legacy.write_text('{"task_id": "deadbeef", "goal": "老任务", "status": "done"}', encoding="utf-8")
    old = TaskStore(root=tmp_path).get("deadbeef")
    assert old is not None and old.archived_at == 0.0 and old.status == TASK_DONE


def test_task_store_evidence_policy_roundtrip_and_legacy_file(tmp_path):
    """R3 补：新任务落 evidence_policy=auto；历史文件缺字段按空串读入。

    空串 = 不派生证据要求、不回溯改 done 语义（PRD r3-auto-evidence §2）。
    """
    store = TaskStore(root=tmp_path)
    fresh = store.create("新任务", evidence_policy="auto")
    assert fresh.evidence_policy == "auto"
    assert TaskStore(root=tmp_path).get(fresh.task_id).evidence_policy == "auto"

    legacy = tmp_path / "deadbeef.json"
    legacy.write_text('{"task_id": "deadbeef", "goal": "老任务", "status": "done"}', encoding="utf-8")
    old = TaskStore(root=tmp_path).get("deadbeef")
    assert old is not None and old.evidence_policy == ""


def test_task_store_concurrent_saves_do_not_collide(tmp_path):
    """IR-20261202-17：多线程 save 同一任务不得互删临时文件。

    调度线程 / worker / API 端点都会 save；固定 ".tmp" 名时两个写者会互删
    临时文件——先 replace 的成功，后者的 os.replace 抛 FileNotFoundError，
    正在收尾的 worker 线程当场死掉（任务永远停在 running）。tmp 名每写唯一后，
    并发 save 全部成功，磁盘文件是其中一个合法快照。
    """
    store = TaskStore(root=tmp_path)
    task = store.create("并发保存", session_id="20260101-000000")
    errors: list[BaseException] = []

    def worker(i: int) -> None:
        try:
            for _ in range(20):
                task.continuations = i
                store.save(task)
        except BaseException as exc:   # noqa: BLE001  测试：收集所有异常
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert (tmp_path / f"{task.task_id}.json").is_file()
    assert list(tmp_path.glob("*.tmp")) == []          # 不留临时尾巴
    loaded = TaskStore(root=tmp_path).get(task.task_id)
    assert loaded is not None and loaded.status == task.status


def test_task_store_get_rejects_bad_id(tmp_path):
    store = TaskStore(root=tmp_path)
    assert store.get("../../etc/passwd") is None
    assert store.get("no-such-id") is None


def test_to_dict_shape(tmp_path):
    store = TaskStore(root=tmp_path)
    task = store.create("g", session_id="s9")
    task.run_ids.append("r1")
    d = to_dict(task)
    # 显式挑字段：新增字段不漏进响应（/api/runs 同纪律）
    assert set(d) == {
        "task_id", "goal", "session_id", "repo_root", "status", "run_ids",
        "artifacts", "billing", "continuations", "started_at", "created_at",
        "updated_at", "cancel_requested", "fuse_fired", "blocked_reason",
        # PRD prd-task-archive.md：归档是独立维度（0=未归档），契约新增
        "archived_at",
        "skill", "authorization", "authorized_write",   # ADR 117 §3/§4（next_text 刻意不外露）
        # Spec D：第三方安装技能的历史快照（名称/来源/版本；原生技能为空）
        "skill_name", "skill_source", "skill_version",
        "worktree",   # 线五①：沙箱路径（前端据此给收口动作），有意的契约新增
        # P0 工作区绑定 + 产物收口（S1-1/S1-3 契约新增，空=无绑定存量任务）
        "target_branch", "baseline", "worktree_branch", "candidate",
        "verifications", "merge_status", "merge_commit", "disposition",
        # PRD prd-workbench-phase2 §3.1：收口核验时统计的文件数（0=无记录）
        "changed_files",
        "budget",   # Spec 4 2.3：任务预算上限（None=不限），有意的契约新增
        # R2/R3 验收面（p1-spec-acceptance-verifier：契约/判定结果/风险档/结果责任）
        "acceptance", "acceptance_results", "risk_level", "outcome_evidence",
    }
    # 产物=引用，不新建存储
    assert d["artifacts"] == {"session_id": "s9", "run_ids": ["r1"]}
    assert d["billing"]["totals"] == {}


# ---- 补注四闸（115 补注四 / 116 顺手件 3）：skipped ≥ 闸值 → waiting-steer ----


def test_skipped_over_limit_blocks_done(monkeypatch):
    """3 步全 skipped 的「假收官」不落 done：本可 done 也转 waiting-steer。

    解锁 = resume 后模型修订计划再判（下一测试）。闸值钉 3（env 缺省），
    monkeypatch 摆脱对运行环境变量的依赖。
    """
    monkeypatch.setattr("facta.orchestrator.task.PLAN_SKIPPED_LIMIT", 3)
    task = Task(task_id="t1", goal="g")
    s = _session_with_plan("a", "b", "c")
    for i in (1, 2, 3):
        s.plan.update_step(i, "skipped", "不需要了")

    assert _is_task_done(s) is True          # 前提：done 判据本身放行
    assert _plan_skipped_over_limit(s) is True
    assert _task_verdict(task, _run(), s) is None
    assert task.status == TASK_WAITING_STEER


def test_skipped_under_limit_still_done(monkeypatch):
    # 2 skipped 不到闸（闸值 3）：照常落 done——闸抓的是批量滥用不是零星跳过
    monkeypatch.setattr("facta.orchestrator.task.PLAN_SKIPPED_LIMIT", 3)
    task = Task(task_id="t1", goal="g")
    s = _session_with_plan("a", "b", "c")
    s.plan.update_step(1, "done", "好了")
    s.plan.update_step(2, "skipped", "不需要了")
    s.plan.update_step(3, "skipped", "不需要了")

    assert _plan_skipped_over_limit(s) is False
    assert _task_verdict(task, _run(), s) is None
    assert task.status == TASK_DONE


def test_gate_unlocks_after_resume_revises_plan(monkeypatch):
    # 解锁语义：resume 后模型修订计划（终态步骤不可再改 → 走 make_plan 新建
    # 计划取代），再次判定过闸才 done——计数口径看活跃/最后归档的最新计划
    monkeypatch.setattr("facta.orchestrator.task.PLAN_SKIPPED_LIMIT", 3)
    task = Task(task_id="t1", goal="g")
    s = _session_with_plan("a", "b", "c")
    for i in (1, 2, 3):
        s.plan.update_step(i, "skipped", "不需要了")
    assert _task_verdict(task, _run(), s) is None
    assert task.status == TASK_WAITING_STEER

    # 修订＝新建计划（修订要求每步显式 status，对照旧计划继承）
    s.plan.make_plan(
        [{"title": "补做一", "status": "pending"}, {"title": "补做二", "status": "pending"}],
        reason="假收官嫌疑，补做",
    )
    s.plan.update_step(1, "done", "补做完成")
    s.plan.update_step(2, "done", "补做完成")
    assert _task_verdict(task, _run(), s) is None
    assert task.status == TASK_DONE


def _session_with_reply(text: str) -> Session:
    s = Session()
    s.messages.append(Message(role="user", content="目标"))
    s.messages.append(Message(role="assistant", content=text))
    return s


def test_awaiting_user_confirmation_goes_waiting_steer():
    """模型明说「说一声我就继续」时任务其实是待用户决定，不能落 done。"""
    task = Task(task_id="t1", goal="g")
    s = _session_with_reply("第一步已完成：输出 42。下一步写 NOTES.md，说一声我就继续。")
    assert _task_verdict(task, _run(), s) is None
    assert task.status == TASK_WAITING_STEER


def test_polite_closing_without_confirmation_still_done():
    # 普通客套结尾不是「等你确认」，照常 done，避免把完成态误判成待继续
    task = Task(task_id="t1", goal="g")
    s = _session_with_reply("已完成。如需更多帮助，请告诉我。")
    assert _task_verdict(task, _run(), s) is None
    assert task.status == TASK_DONE


def test_plan_skipped_limit_default():
    # env 缺省闸值 3（FACTA_PLAN_SKIPPED_LIMIT 覆写点）；≥2 才有闸义
    assert PLAN_SKIPPED_LIMIT >= 2
