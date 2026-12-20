"""ADR 123 观测旁路验收：默认 no-op、三层 span、指标/告警与文件导出。

不变量：
- 默认（FACTA_OTEL 未设置）全链路 no-op——不建目录、不 import 后端、不改行为；
- 开启后 Run / LLM / 工具三层 span 可嵌套，关键指标与 CallLedger 同源；
- 审计与账本仍是真值源：观测后端故障只降级，不影响调用与记账。
"""

from __future__ import annotations

import contextlib
import json
import time
from types import SimpleNamespace

import pytest

from facta.core import obs
from facta.core.llm import ScriptedLLM
from facta.core.telemetry import CallEntry, CallLedger, Timing
from facta.core.types import Message
from facta.memory.store import Session
from facta.orchestrator.agent import Agent
from facta.orchestrator.loop import RunResult, run_turn
from facta.tools.registry import Tool, ToolRegistry


class _FakeSpan:
    def __init__(self, name: str, attributes: dict, parent: str | None) -> None:
        self.name = name
        self.attributes = dict(attributes)
        self.parent = parent
        self.exceptions: list[BaseException] = []
        self.ended = False

    def set_attribute(self, key: str, value) -> None:
        self.attributes[key] = value

    def record_exception(self, exc: BaseException) -> None:
        self.exceptions.append(exc)


class _RecordingBackend:
    """测试后端：与 _Backend 同形，只记录不导出；模拟 span 的嵌套栈。"""

    def __init__(self) -> None:
        self.spans: list[_FakeSpan] = []
        self.metrics: list[tuple[str, str, float, dict]] = []
        self._stack: list[str] = []

    @contextlib.contextmanager
    def start_span(self, name: str, attributes: dict):
        span = _FakeSpan(name, attributes, self._stack[-1] if self._stack else None)
        self.spans.append(span)
        self._stack.append(name)
        try:
            yield span
        finally:
            self._stack.pop()
            span.ended = True

    def counter(self, name: str, value: float, attributes: dict) -> None:
        self.metrics.append(("counter", name, value, dict(attributes)))

    def histogram(self, name: str, value: float, attributes: dict) -> None:
        self.metrics.append(("histogram", name, value, dict(attributes)))

    def flush(self) -> None:
        return None

    def shutdown(self) -> None:
        return None


@pytest.fixture
def backend(tmp_path):
    """开启旁路但不建 OTel provider（告警默认关，避免写临时目录外）。"""
    obs.configure(enabled=True, exporter="none", data_dir=tmp_path, force=True)
    obs._state.alerts = False
    recording = _RecordingBackend()
    obs._state.backend = recording
    yield recording
    obs.reset()


def _tool_agent(result: str = "ok", *, needs_confirmation: bool = False) -> Agent:
    registry = ToolRegistry()
    registry.register(Tool(
        name="echo", description="回显", parameters={"type": "object", "properties": {}},
        func=lambda: result, is_readonly=True, needs_confirmation=needs_confirmation,
    ))
    return Agent(name="test", system_prompt="sys", registry=registry)


def _run_with_tool(agent: Agent, result: str = "ok") -> tuple[RunResult, Message | None]:
    llm = obs.instrument_llm(ScriptedLLM([
        Message(role="assistant", content="", tool_calls=[
            {"id": "call_1", "name": "echo", "arguments": "{}"},
        ]),
        Message(role="assistant", content="done"),
    ]))
    session = Session()
    session.messages.append(Message(role="system", content="sys"))
    return run_turn(session, "go", llm=llm, agent=agent)


# ---------- 默认关闭 ----------


def test_default_is_noop(tmp_path):
    assert obs.enabled() is False
    with obs.span("facta.test", {"a": 1}) as span:
        span.set_attribute("b", 2)
    obs.record_llm_entry(CallEntry(
        call_id="c1", operation="x", attempts=1, usage=None, outcome="ok",
    ))
    assert not list(tmp_path.iterdir())   # 不建目录、不落文件


# ---------- 三层 span 与指标 ----------


def test_run_llm_tool_spans_nest(backend):
    result, reply = _run_with_tool(_tool_agent())

    assert result is RunResult.COMPLETED and reply is not None
    names = [span.name for span in backend.spans]
    assert "facta.run" in names
    assert "facta.llm" in names
    assert "facta.tool" in names
    run_span = next(span for span in backend.spans if span.name == "facta.run")
    tool_span = next(span for span in backend.spans if span.name == "facta.tool")
    assert run_span.parent is None
    assert tool_span.parent == "facta.run"
    assert run_span.attributes["facta.run.outcome"] == "completed"
    assert any(
        kind == "counter" and name == "facta.run_turn.outcome"
        for kind, name, _, _ in backend.metrics
    )


def test_tool_failure_and_denial_are_classified(backend):
    _run_with_tool(_tool_agent("错误：boom"))
    assert any(
        name == "facta.tool.failures" and attrs.get("facta.tool.name") == "echo"
        for _, name, _, attrs in backend.metrics
    )

    metrics_before = len(backend.metrics)
    _run_with_tool(_tool_agent(needs_confirmation=True))
    denied = [
        attrs for _, name, _, attrs in backend.metrics[metrics_before:]
        if name == "facta.tool.invocations" and attrs.get("facta.tool.outcome") == "denied"
    ]
    assert denied   # 确认拒绝不是执行失败，单独归类


def test_llm_entry_mirrors_tokens_and_latency(backend):
    ledger = CallLedger()
    ledger.on_entry = obs.record_llm_entry
    ledger.record(
        "deepseek", 1, {"prompt_tokens": 10, "completion_tokens": 5}, "ok",
        model="deepseek-chat", timing=Timing(elapsed_ms=120, ttft_ms=80),
    )
    ledger.record("deepseek", 0, {"prompt_tokens": 7}, "ok", model="deepseek-chat")

    kinds = {(name, attrs.get("facta.token.kind")) for _, name, _, attrs in backend.metrics}
    assert ("facta.llm.tokens", "input") in kinds
    assert ("facta.llm.tokens", "output") in kinds
    assert any(name == "facta.llm.latency_seconds" for _, name, _, _ in backend.metrics)
    assert any(name == "facta.llm.ttft_seconds" for _, name, _, _ in backend.metrics)
    assert any(name == "facta.llm.cache_hits" for _, name, _, _ in backend.metrics)


def test_approval_wait_records_duration(backend):
    registry = ToolRegistry()
    registry.register(Tool(
        name="needs_ok", description="d", parameters={"type": "object", "properties": {}},
        func=lambda: "done", needs_confirmation=True,
    ))
    registry.register(Tool(
        name="needs_no", description="d", parameters={"type": "object", "properties": {}},
        func=lambda: "done", needs_confirmation=True,
    ))

    def _slow_yes(_name, _args):
        time.sleep(0.02)
        return True

    assert registry.execute("needs_ok", "{}", confirm=_slow_yes).startswith("done")
    assert "确认闸门拒绝" in registry.execute("needs_no", "{}", confirm=lambda *_: False)

    waits = {
        attrs["facta.approval.outcome"]: value
        for _, name, value, attrs in backend.metrics
        if name == "facta.approval.wait_seconds"
    }
    assert set(waits) == {"approved", "rejected"}
    assert waits["approved"] >= 0.01   # 慢批准真的被计到等待时长
    assert waits["rejected"] >= 0.0


def test_run_event_and_task_transition_metrics(backend):
    started: dict[str, float] = {}
    run = SimpleNamespace(run_id="run-1")
    obs.observe_run_event(run, SimpleNamespace(type="run.started"), started)
    obs.observe_run_event(run, SimpleNamespace(type="run.completed"), started)
    assert any(name == "facta.run.duration_seconds" for _, name, _, _ in backend.metrics)
    assert not started   # 终态后清理，不泄漏 run_id

    seen: dict[str, str] = {}
    task = SimpleNamespace(task_id="task-1", status="queued")
    obs.observe_task(task, seen)
    task.status = "running"
    obs.observe_task(task, seen)
    task.status = "done"
    obs.observe_task(task, seen)
    obs.observe_task(task, seen)   # 重复 save 不重复计数
    transitions = [
        attrs for _, name, _, attrs in backend.metrics if name == "facta.task.transitions"
    ]
    assert [(t["facta.task.from"], t["facta.task.to"]) for t in transitions] == [
        ("new", "queued"), ("queued", "running"), ("running", "done"),
    ]


# ---------- 告警（本地文件，不触发控制动作） ----------


def _alert_rules(tmp_path) -> list[str]:
    rules: list[str] = []
    for path in tmp_path.glob("alerts-*.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            rules.append(json.loads(line)["rule"])
    return rules


def test_tool_failure_rate_alert_fires_once_per_cooldown(tmp_path, monkeypatch):
    monkeypatch.delenv("FACTA_OTEL_ALERTS", raising=False)
    obs.configure(enabled=True, exporter="none", data_dir=tmp_path, force=True)
    for _ in range(obs._TOOL_WINDOW_MIN):
        obs._record_tool("flaky", 0.01, "error")
    for _ in range(3):
        obs._record_tool("flaky", 0.01, "error")
    assert _alert_rules(tmp_path) == ["tool_failure_rate"]


def test_approval_wait_alert_threshold(tmp_path, monkeypatch):
    monkeypatch.delenv("FACTA_OTEL_ALERTS", raising=False)
    monkeypatch.setenv("FACTA_ALERT_APPROVAL_WAIT_S", "0.001")
    obs.configure(enabled=True, exporter="none", data_dir=tmp_path, force=True)
    with obs.approval_wait("run_command") as wait:
        time.sleep(0.01)
        wait.decided(True)
    assert _alert_rules(tmp_path) == ["approval_wait"]


# ---------- 真实 OTel file 导出 ----------


def test_file_exporter_writes_jsonl(tmp_path):
    pytest.importorskip("opentelemetry.sdk")
    obs.configure(enabled=True, exporter="file", data_dir=tmp_path, force=True)
    with obs.span("facta.test.file", {"k": "v"}):
        pass
    obs._counter("facta.test.counter", 1, {"k": "v"})
    obs.flush()
    obs._state.backend.shutdown()

    traces = list(tmp_path.glob("traces-*.jsonl"))
    metrics = list(tmp_path.glob("metrics-*.jsonl"))
    assert traces and metrics
    span_record = json.loads(traces[0].read_text(encoding="utf-8").splitlines()[0])
    assert span_record["name"] == "facta.test.file"
    assert span_record["attributes"] == {"k": "v"}
    metric_names = {
        json.loads(line)["metric"]
        for line in metrics[0].read_text(encoding="utf-8").splitlines()
    }
    assert "facta.test.counter" in metric_names


# ---------- 工具成败分类（外评 ER-20261220-06） ----------


def test_classify_tool_result_known_failure_prefixes():
    """不走异常路径的失败文案必须认作 error，否则错误率被系统性低估。"""
    assert obs._classify_tool_result("错误：超时") == "error"
    assert obs._classify_tool_result("文件不存在：a.py（可用 list_dir 浏览目录）") == "error"
    assert obs._classify_tool_result("MCP 服务器已离线，无法调用 x") == "error"
    assert obs._classify_tool_result("操作被确认闸门拒绝") == "denied"
    assert obs._classify_tool_result("第 1-3 行：...") == "ok"
    assert obs._classify_tool_result(None) == "ok"
