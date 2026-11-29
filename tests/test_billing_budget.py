"""Spec 4 并发账单与任务预算：C1-C8 测试矩阵。

不变量：
- 逐笔归因唯一：同一笔调用恰记一次，重叠 Run 不双记（外部评审 0.04 回归）
- 记账口径：重试逐尝试成笔（retry 标记）、回退逐候选成笔（fallback 标记）、
  缓存命中 0 成本留痕（attempts=0 不进 verify 恒等式）
- 成本三分类：confirmed / estimated / missing——usage=None 不虚构成本
- 预算：付费调用发起前判定（BudgetExceededError 不重试不降级），
  达上限熔断原因串含 budget_exhausted；在飞未收尾调用按估算暂扣
"""

import threading
import time

import pytest

from facta.core.gateway import FallbackLLM, GatewayConfig, RobustLLM
from facta.core.llm import LLM
from facta.core.telemetry import (
    BudgetExceededError,
    CallLedger,
    UsageLedger,
    attribution,
    budget_scope,
    verify_calls,
)
from facta.core.types import Message
from facta.orchestrator.task import Task, billing_add, billing_totals, fuse_expired, to_dict


class _UsageLLM(LLM):
    """返回固定 usage 的假模型：10k prompt tokens × 2 元/M = 0.02/笔。"""

    name = "fake"
    pricing = {"in": 2.0, "out": 2.0}

    def __init__(self, usage: dict | None = None, fail_times: int = 0) -> None:
        self.calls = 0
        self._usage = usage if usage is not None else {"prompt_tokens": 10_000, "completion_tokens": 0}
        self._fail_times = fail_times

    def generate(self, messages, tools=None):
        self.calls += 1
        if self.calls <= self._fail_times:
            raise RuntimeError("flaky")
        return Message(role="assistant", content="ok", usage=self._usage)

    def generate_stream(self, messages, tools=None):
        from facta.core.types import StreamChunk

        yield StreamChunk(content="ok", usage=self._usage)


class _NoPriceLLM(_UsageLLM):
    """有 usage 无价目：成本分类应为 estimated。"""

    pricing = None


class _NoUsageLLM(_UsageLLM):
    """usage=None：不猜测，成本分类 missing。"""

    def __init__(self) -> None:
        super().__init__()
        self._usage = None   # 哨兵覆盖：None 就是「未返回」，不是「换默认值」


class _FailLLM(_UsageLLM):
    def generate(self, messages, tools=None):
        raise RuntimeError("dead")


def _robust(inner: LLM, calls: CallLedger, **cfg) -> RobustLLM:
    defaults = {"retries": 0, "backoff": 0, "cache": False}
    defaults.update(cfg)
    return RobustLLM(inner, UsageLedger(), GatewayConfig(**defaults), call_ledger=calls)


def _msg(text: str = "q") -> list[Message]:
    return [Message(role="user", content=text)]


# ---------- C1 逐笔归因唯一（重叠 Run 不双记） ----------

def test_c1_attribution_unique_no_double_count():
    calls = CallLedger()
    llm = _robust(_UsageLLM(), calls)
    # 两笔 0.02 的调用在两个「重叠」Run 里发生：逐笔归因各记一次，
    # 任务合计恰 0.04——旧快照差口径下两个 Run 的窗口互含对方调用会双记 0.08
    with attribution("task-a", "run-1"):
        llm.generate(_msg("q1"))
    with attribution("task-a", "run-2"):
        llm.generate(_msg("q2"))
    assert calls.task_spend("task-a") == pytest.approx(0.04)
    assert sorted(e.run_id for e in calls.entries_for("task-a")) == ["run-1", "run-2"]
    assert calls.task_spend("task-b") == 0.0          # 不串任务
    assert all(e.task_id == "task-a" for e in calls.entries_for("task-a"))
    assert verify_calls(calls, llm._ledger).ok


# ---------- C2 重试记账口径 ----------

def test_c2_retry_per_attempt_entries():
    calls = CallLedger()
    llm = _robust(_UsageLLM(fail_times=2), calls, retries=3)
    with attribution("task-a", "run-1"):
        llm.generate(_msg())
    entries = calls.entries_for("task-a")
    assert len(entries) == 3                          # 3 次尝试 = 3 笔
    assert [e.outcome for e in entries] == ["error", "error", "ok"]
    assert [e.flags for e in entries] == [(), ("retry",), ("retry",)]  # 重试笔标 retry
    assert all(e.attempts == 1 for e in entries)
    assert verify_calls(calls, llm._ledger).ok        # 恒等式：2 retry + 1 call = 3


# ---------- C3 回退记账口径 ----------

def test_c3_fallback_per_candidate_entries():
    calls = CallLedger()
    bad = _robust(_FailLLM(), calls, retries=0)
    bad.name = "bad-cand"
    good = _robust(_UsageLLM(), calls)
    good.name = "good-cand"
    chain = FallbackLLM([bad, good], UsageLedger())
    with attribution("task-a", "run-1"):
        chain.generate(_msg())
    entries = calls.entries_for("task-a")
    assert [(e.provider, e.outcome) for e in entries] == [
        ("bad-cand", "error"), ("good-cand", "ok"),
    ]                                              # 供应商各记实际候选
    assert all("fallback" in e.flags for e in entries)  # 链上尝试都标 fallback


# ---------- C4 缓存命中留痕 ----------

def test_c4_cache_hit_zero_cost_entry():
    calls = CallLedger()
    llm = _robust(_UsageLLM(), calls, cache=True)
    with attribution("task-a", "run-1"):
        llm.generate(_msg())
        llm.generate(_msg())                        # 同输入 → 命中精确缓存
    entries = calls.entries_for("task-a")
    assert len(entries) == 2
    hit = entries[-1]
    assert "cache_hit" in hit.flags and hit.cost == 0.0 and hit.attempts == 0
    assert calls.task_spend("task-a") == pytest.approx(0.02)   # 命中不花钱
    assert verify_calls(calls, llm._ledger).ok      # attempts=0 不进恒等式


# ---------- C5 成本三分类 ----------

def test_c5_cost_classes():
    calls = CallLedger()
    _robust(_UsageLLM(), calls).generate(_msg())
    _robust(_NoPriceLLM(), calls).generate(_msg())
    _robust(_NoUsageLLM(), calls).generate(_msg())
    classes = [e.cost_class for e in calls.entries]
    assert classes == ["confirmed", "estimated", "missing"]
    confirmed, estimated, missing = calls.entries
    assert confirmed.cost == pytest.approx(0.02)    # 价目换算
    assert missing.cost == 0.0 and missing.usage is None   # 不虚构成本


# ---------- C6 任务中途读取支出（在飞暂扣） ----------

def test_c6_spend_includes_inflight_hold():
    class _BlockLLM(_UsageLLM):
        def __init__(self) -> None:
            super().__init__()
            self.started = threading.Event()
            self.release = threading.Event()

        def generate(self, messages, tools=None):
            self.calls += 1
            if self.calls == 1:
                return super().generate(messages, tools)   # 第一笔立即落地 0.02
            self.started.set()
            assert self.release.wait(5)
            return super().generate(messages, tools)

    calls = CallLedger()
    llm = _robust(_BlockLLM(), calls)
    with attribution("task-a", "run-1"):
        llm.generate(_msg("first"))
        done = threading.Event()

        def _second() -> None:
            with attribution("task-a", "run-1"):   # 线程边界显式转录（同 fan-out）
                llm.generate(_msg("second"))
            done.set()

        t = threading.Thread(target=_second)
        t.start()
        assert llm.inner.started.wait(5)
        # 第二笔在飞未收尾：支出 = 已落笔 0.02 + 估算暂扣 0.02（最近一笔成本）
        assert calls.task_spend("task-a") == pytest.approx(0.04)
        llm.inner.release.set()
        assert done.wait(5)
        t.join()
    # 收尾回正：两笔各 0.02 落地，暂扣清零
    assert calls.task_spend("task-a") == pytest.approx(0.04)


# ---------- C7 预算熔断（发起前拦截 + 熔断判据） ----------

def test_c7_budget_blocks_before_paid_call():
    calls = CallLedger()
    llm = _robust(_UsageLLM(), calls)

    def guard() -> str | None:
        used = calls.task_spend("task-a")
        if used >= 0.02:
            return f"预算耗尽（budget_exhausted）：已花费 {used:.4f} ≥ 预算 0.02"
        return None

    with attribution("task-a", "run-1"), budget_scope(guard):
        llm.generate(_msg("first"))                  # 0.02 落地
        with pytest.raises(BudgetExceededError) as exc:
            llm.generate(_msg("second"))             # 发起前被拦
    assert "budget_exhausted" in str(exc.value)
    # 被拦的调用零记账（不发起不记账不重试）
    assert len(calls.entries_for("task-a")) == 1
    # 降级链不得吞预算异常换候选（拦住就走）
    chain = FallbackLLM([llm], UsageLedger())
    with attribution("task-a", "run-2"), budget_scope(guard), pytest.raises(BudgetExceededError):
        chain.generate(_msg("third"))
    # 保险丝判据同款原因串（呈现沿用保险丝通道）
    task = Task(task_id="t1", goal="g", budget=0.02, started_at=time.time())
    assert fuse_expired(task, spend=0.01) is None
    reason = fuse_expired(task, spend=0.02)
    assert reason is not None and "budget_exhausted" in reason


# ---------- C8 旧账单兼容 ----------

def test_c8_legacy_billing_compat():
    task = Task(task_id="t1", goal="g", started_at=time.time())
    usage = {"llm_calls": 1, "tokens_in": 10, "tokens_out": 5, "llm_cost": 0.02}
    billing_add(task, "run-1", usage, approx=True)   # 旧签名不变
    billing_add(task, "run-1", usage, approx=True)   # 同 run 幂等覆盖不双记
    assert task.billing["runs"]["run-1"] == usage
    assert task.billing["approx_runs"] == ["run-1"]
    totals = billing_totals(task)
    assert "llm_cost" in totals                      # 旧合计口径可读
    d = to_dict(task)
    assert d["budget"] is None                       # 新键加法；旧任务缺省不限预算
    assert d["billing"]["totals"]["llm_cost"] == pytest.approx(0.02)   # 旧视图形状原样
    assert d["billing"]["approx_runs"] == ["run-1"]
    # fuse 缺省预算不熔断
    assert fuse_expired(task, spend=999.0) is None
