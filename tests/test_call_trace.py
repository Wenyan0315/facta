"""R1 逐调用 Context / Usage / Latency Trace 验收（全离线，零真实调用）。

覆盖 docs/p1-spec-call-trace.md §八：用途归因（主/摘要/回验/子 Agent）、
实际模型、逐尝试时延、流式 TTFT、缓存零成本笔、缺失不填 0、敏感内容不外泄、
冻结评测导出的可复核读数。
"""

import json
import time
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from evals import frozen_eval as fe
from facta.core import obs
from facta.core.gateway import FallbackLLM, GatewayConfig, RobustLLM
from facta.core.llm import LLM, ScriptedLLM, StreamChunk
from facta.core.telemetry import (
    CallLedger,
    Timing,
    UsageLedger,
    current_call_purpose,
    verify_calls,
)
from facta.core.types import Message
from facta.memory.compressor import _summarize
from facta.memory.plan import Plan, Step, StepStatus
from facta.memory.store import Session
from facta.orchestrator.agent import Agent
from facta.orchestrator.loop import RunResult, run_turn
from facta.tools.plan import _verify_delivery
from facta.tools.registry import Tool, ToolRegistry
from facta.tools.spawn import spawn_subagent


class _UsageLLM(LLM):
    """返回可控 usage 的假模型：_model 用来断言「实际发起模型」。"""

    name = "usage_fake"
    _model = "fake-v1"

    def __init__(self, usage: dict | None | str = "default") -> None:
        self._usage = (
            {"prompt_tokens": 100, "completion_tokens": 20}
            if usage == "default" else usage
        )

    def generate(self, messages, tools=None) -> Message:
        return Message(role="assistant", content="ok", usage=self._usage)


class _BoomLLM(LLM):
    name = "boom"
    _model = "boom-v1"

    def generate(self, messages, tools=None) -> Message:
        raise ConnectionError("连不上")


class _SlowFailLLM(LLM):
    """第一次慢速失败、第二次成功：验证逐尝试计时不含前序退避。"""

    name = "slow_fail"
    _model = "slow-v1"

    def __init__(self) -> None:
        self.calls = 0

    def generate(self, messages, tools=None) -> Message:
        self.calls += 1
        if self.calls == 1:
            time.sleep(0.08)
            raise ConnectionError("抖动")
        return Message(
            role="assistant", content="ok",
            usage={"prompt_tokens": 1, "completion_tokens": 1},
        )


class _StreamLLM(LLM):
    """真流式假模型：可指定首块前失败 / 首块后失败。"""

    name = "stream_fake"
    _model = "stream-v1"

    def __init__(self, *, before_first: bool = False, mid: bool = False) -> None:
        self._before_first = before_first
        self._mid = mid

    def generate(self, messages, tools=None) -> Message:
        return Message(role="assistant", content="不该走到这里")

    def generate_stream(self, messages, tools=None):
        if self._before_first:
            raise ConnectionError("首 Token 前断了")
        yield StreamChunk(content="首块")
        if self._mid:
            raise ConnectionError("首 Token 后断了")
        yield StreamChunk(
            content="尾块",
            usage={"prompt_tokens": 10, "completion_tokens": 5},
        )


def _wrapped(inner: LLM, calls: CallLedger, *, cache: bool = False,
             retries: int = 0) -> RobustLLM:
    return RobustLLM(
        inner, UsageLedger(),
        GatewayConfig(cache=cache, retries=retries, backoff=0),
        call_ledger=calls,
    )


# ---- T1：主调用与请求构成 ----


def test_t1_context_composition_counts_without_copying_content():
    messages = [
        Message(role="system", content="S" * 10),
        Message(role="user", content="U" * 20),
        Message(role="tool", content="T" * 30, tool_call_id="c1"),
        Message(role="assistant", content="A" * 40),
        Message(role="user", content="X" * 50),
    ]
    tools = [{"type": "function", "function": {"name": "f"}}]
    ctx = RobustLLM._context_of(messages, tools)

    assert ctx.message_count == 5
    assert ctx.tool_count == 1
    assert ctx.components_chars == {
        "system_and_skill": 10,
        "tool_schema": len(json.dumps(tools, ensure_ascii=False)),
        "history": 60,
        "tool_results": 30,
        "current_input": 50,
    }
    assert ctx.measurement == "estimated_chars_and_serialized_bytes"
    assert ctx.serialized_bytes > 0


def test_t1_run_turn_records_main_purpose_and_actual_model():
    calls = CallLedger()
    llm = _wrapped(
        ScriptedLLM([Message(role="assistant", content="答")]), calls
    )
    session = Session()
    result, reply = run_turn(
        session, "问", llm=llm,
        agent=Agent(name="t", system_prompt="sys", registry=ToolRegistry()),
    )

    assert result is RunResult.COMPLETED and reply is not None
    assert calls.entries
    assert all(e.purpose == "main" for e in calls.entries)
    assert all(e.model == "scripted" for e in calls.entries)
    assert all(e.timing is not None and e.timing.elapsed_ms is not None
               for e in calls.entries)
    assert all(e.context is not None and e.context.message_count > 0
               for e in calls.entries)


# ---- T2 / T3：摘要与收官回验 ----


def test_t2_summary_purpose_scoped_and_restored():
    calls = CallLedger()
    llm = _wrapped(
        ScriptedLLM([Message(role="assistant", content="摘要")]), calls
    )
    assert current_call_purpose() == "other"

    out = _summarize(llm, None, [Message(role="user", content="旧对话")])

    assert out == "摘要"
    assert [e.purpose for e in calls.entries] == ["summary"]
    assert current_call_purpose() == "other"   # 作用域退出必须复位


def test_t3_delivery_review_purpose():
    calls = CallLedger()
    llm = _wrapped(
        ScriptedLLM([
            Message(role="assistant", content='{"score": 1, "reason": ""}'),
        ]),
        calls,
    )
    plan = Plan(steps=(Step(id=1, title="做事", status=StepStatus.DONE),))

    assert _verify_delivery(llm, plan, "总结") is None
    assert [e.purpose for e in calls.entries] == ["delivery_review"]


class _RecBackend:
    """最小记录后端：只记计数器（回验计数断言用，与 test_obs 的录制后端同形）。"""

    def __init__(self) -> None:
        self.metrics: list[tuple[str, float, dict]] = []

    def counter(self, name: str, value: float, attributes: dict) -> None:
        self.metrics.append((name, value, dict(attributes)))

    def histogram(self, name: str, value: float, attributes: dict) -> None:
        return None

    def flush(self) -> None:
        return None


def test_t3b_delivery_review_outcomes_counted(tmp_path):
    """外评 ER-20261220-09：回验每个出口都进观测计数，放行不静默。"""
    obs.configure(enabled=True, exporter="none", data_dir=tmp_path, force=True)
    obs._state.alerts = False
    rec = _RecBackend()
    obs._state.backend = rec

    class _Boom:
        def generate(self, messages):
            raise RuntimeError("boom")

    class _Unparseable:
        def generate(self, messages):
            return SimpleNamespace(content="不是 JSON")

    class _Consistent:
        def generate(self, messages):
            return SimpleNamespace(content='{"score": 1, "reason": ""}')

    class _Drift:
        def generate(self, messages):
            return SimpleNamespace(content='{"score": 0, "reason": "承诺漂移"}')

    plan = Plan(steps=(Step(id=1, title="做事", status=StepStatus.DONE),))
    try:
        assert _verify_delivery(None, plan, "总结") is None
        assert _verify_delivery(_Boom(), plan, "总结") is None
        assert _verify_delivery(_Unparseable(), plan, "总结") is None
        assert _verify_delivery(_Consistent(), plan, "总结") is None
        assert _verify_delivery(_Drift(), plan, "总结") == "承诺漂移"
    finally:
        obs.reset()

    outcomes = [
        attrs["facta.plan.delivery_review.outcome"]
        for name, _value, attrs in rec.metrics
        if name == "facta.plan.delivery_review"
    ]
    assert outcomes == ["no_llm", "call_failed", "unparseable", "consistent", "drift"]


def test_t5_request_growth_across_tool_rounds():
    """外评 ER-20261220-02 假设 C 的离线侧：请求体随工具轮只增不减。

    12 轮 × 3 条 6000 字符工具结果，逐轮用 RobustLLM._context_of 记录
    请求体估算——钉住「循环内不复查体积」的现状。修复（循环内剪枝/触发
    压缩）后，本测试的单调增长断言应随新行为更新。
    """
    registry = ToolRegistry()
    registry.register(Tool(
        name="big", description="返回大结果", parameters={"type": "object"},
        func=lambda **_: "x" * 6000,
    ))
    script = [
        Message(role="assistant", content="", tool_calls=[
            # index 必带（test_parallel_spawn._call 同款口径）：不带 index 的
            # 同轮多 tool_call 会被 merge_stream_chunks 归并到 idx=0、arguments
            # 拼接触发 JSON 解析失败
            {"id": f"c{r}a", "name": "big", "index": 0, "arguments": f'{{"r": {r}}}'},
            {"id": f"c{r}b", "name": "big", "index": 1, "arguments": f'{{"r": {r * 10}}}'},
            {"id": f"c{r}c", "name": "big", "index": 2, "arguments": f'{{"r": {r * 100}}}'},
        ])
        for r in range(12)
    ]
    script.append(Message(role="assistant", content="完成"))
    session = Session()
    llm = ScriptedLLM(script)

    result, reply = run_turn(
        session, "跑", llm=llm,
        agent=Agent(name="t", system_prompt="sys", registry=registry, max_tool_rounds=12),
    )

    assert result is RunResult.COMPLETED and reply is not None
    sizes = [
        RobustLLM._context_of(call, menu).serialized_bytes
        for call, menu in zip(llm.calls, llm.tool_menus, strict=True)
    ]
    assert len(sizes) == 13                       # 12 轮点菜 + 收尾段 final
    assert sizes == sorted(sizes) and sizes[-1] > sizes[0]   # 只增不减
    last_ctx = RobustLLM._context_of(llm.calls[-1], llm.tool_menus[-1])
    assert last_ctx.components_chars["tool_results"] >= 12 * 3 * 6000


# ---- T4：子 Agent ----


def test_t4_spawn_attributed_as_subagent():
    calls = CallLedger()
    llm = _wrapped(
        ScriptedLLM([Message(role="assistant", content="结论")]), calls
    )
    result, conclusion = spawn_subagent(
        "干活", llm=llm, registry=ToolRegistry()
    )

    assert result is RunResult.COMPLETED
    assert "结论" in conclusion
    assert calls.entries and all(e.purpose == "subagent" for e in calls.entries)


# ---- T5 / T6：重试与 fallback ----


def test_t5_retry_timing_per_attempt_not_cumulative():
    calls = CallLedger()
    llm = _wrapped(_SlowFailLLM(), calls, retries=2)
    llm.generate([Message(role="user", content="hi")])

    assert [e.outcome for e in calls.entries] == ["error", "ok"]
    first, second = calls.entries
    assert first.timing is not None and second.timing is not None
    assert first.timing.elapsed_ms >= 50          # 真睡了 80ms
    assert second.timing.elapsed_ms < first.timing.elapsed_ms
    assert first.flags == ()
    assert second.flags == ("retry",)


def test_t6_fallback_records_each_candidate_actual_model():
    calls = CallLedger()
    llm = FallbackLLM(
        [_wrapped(_BoomLLM(), calls), _wrapped(_UsageLLM(), calls)],
        UsageLedger(),
    )

    reply = llm.generate([Message(role="user", content="hi")])

    assert reply.content == "ok"
    failed = [e for e in calls.entries if e.outcome == "error"]
    ok = [e for e in calls.entries if e.outcome == "ok"]
    assert failed and ok
    assert "fallback" in failed[0].flags
    assert ok[0].model == "fake-v1"    # 不把首选模型写到备选结果上
    assert "fallback" in ok[0].flags


# ---- T7：缓存命中 ----


def test_t7_cache_hit_is_zero_cost_zero_time_and_no_attempt():
    ledger = UsageLedger()
    calls = CallLedger()
    llm = RobustLLM(
        _UsageLLM(), ledger, GatewayConfig(cache=True), call_ledger=calls
    )
    messages = [Message(role="user", content="同一个问题")]

    llm.generate(messages)
    llm.generate(messages)

    hit = calls.entries[-1]
    assert hit.attempts == 0
    assert hit.cost == 0.0
    assert hit.timing == Timing(elapsed_ms=0)
    assert "cache_hit" in hit.flags
    assert hit.context is not None and hit.context.message_count == 1
    assert verify_calls(calls, ledger).ok is True


# ---- T8：流式 TTFT / 缺失语义 / 敏感内容 ----


def test_t8_stream_records_ttft_and_decode():
    calls = CallLedger()
    llm = _wrapped(_StreamLLM(), calls)
    chunks = list(llm.generate_stream([Message(role="user", content="hi")]))

    assert "".join(c.content for c in chunks) == "首块尾块"
    timing = calls.entries[-1].timing
    assert timing is not None
    assert timing.elapsed_ms is not None
    assert timing.ttft_ms is not None
    assert timing.decode_ms is not None


def test_t8_stream_failure_before_first_chunk_has_no_ttft():
    calls = CallLedger()
    llm = _wrapped(_StreamLLM(before_first=True), calls)

    with pytest.raises(ConnectionError):
        list(llm.generate_stream([Message(role="user", content="hi")]))

    entry = calls.entries[-1]
    assert entry.outcome == "error" and entry.attempts == 1
    assert entry.timing is not None
    assert entry.timing.elapsed_ms is not None
    assert entry.timing.ttft_ms is None    # 首块没到，不能拿总耗时冒充


def test_t8_stream_failure_after_first_chunk_keeps_ttft():
    calls = CallLedger()
    llm = _wrapped(_StreamLLM(mid=True), calls)

    with pytest.raises(ConnectionError):
        list(llm.generate_stream([Message(role="user", content="hi")]))

    timing = calls.entries[-1].timing
    assert timing is not None
    assert timing.ttft_ms is not None
    assert timing.decode_ms is not None


def test_t8_missing_usage_and_reasoning_are_not_zero():
    calls = CallLedger()
    _wrapped(_UsageLLM(usage=None), calls).generate(
        [Message(role="user", content="hi")]
    )
    assert calls.entries[-1].usage is None

    _wrapped(_UsageLLM(), calls).generate([Message(role="user", content="hi")])
    usage = calls.entries[-1].usage
    assert usage is not None
    assert usage["reasoning_tokens"] is None
    assert usage["source"] == "provider"


def test_t8_trace_does_not_copy_prompt_secrets_or_tool_args():
    calls = CallLedger()
    secret = "sk-SECRET-API-KEY"
    tools = [{
        "type": "function",
        "function": {"name": "do", "parameters": {"token": "SECRET_ARG_VALUE"}},
    }]
    _wrapped(_UsageLLM(), calls).generate(
        [
            Message(role="system", content="人设 SECRET_PROMPT_TEXT"),
            Message(role="user", content=f"口令 {secret}"),
        ],
        tools,
    )

    dumped = json.dumps(asdict(calls.entries[-1]), ensure_ascii=False)
    assert "SECRET_PROMPT_TEXT" not in dumped
    assert secret not in dumped
    assert "SECRET_ARG_VALUE" not in dumped


# ---- 冻结评测导出 ----


def test_frozen_eval_exports_reviewable_readings():
    ledger = UsageLedger()
    ledger.record_llm(
        {
            "prompt_tokens": 100,
            "completion_tokens": 10,
            "prompt_cache_hit_tokens": 75,
            "prompt_cache_miss_tokens": 25,
        },
        cost=0.001,
        elapsed=2.5,
    )
    calls = CallLedger()
    calls.record(
        "x", 1,
        {"prompt_tokens": 1, "completion_tokens": 1, "reasoning_tokens": 40},
        "ok",
    )
    calls.record("x", 1, {"prompt_tokens": 1, "completion_tokens": 1}, "ok")

    fields = fe._ledger_fields(ledger, calls)
    assert fields["prefix_hit_rate"] == 0.75
    assert fields["llm_seconds"] == 2.5
    assert fields["reasoning_tokens"] == 40
    assert fields["reasoning_missing_calls"] == 1   # 缺失可数，不是 0 消耗


def test_frozen_eval_missing_readings_are_none():
    fields = fe._ledger_fields(UsageLedger())
    assert fields["prefix_hit_rate"] is None
    assert fields["reasoning_tokens"] is None
    assert fields["reasoning_missing_calls"] == 0
