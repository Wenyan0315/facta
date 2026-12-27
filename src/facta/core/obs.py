"""观测旁路（OpenTelemetry）：指标 / 追踪 / 告警的加法层（ADR 123）。

真值源不在这里：`audit.py` 的 append-only jsonl 管「谁做了什么」（安全），
`telemetry.UsageLedger` / `CallLedger` 管「花了多少」（成本）。本模块只读
它们已经产出的读数，把副本送进 OpenTelemetry 与本地告警流——不参与决策、
不重试、不拦调用。后端任何故障都降级成 no-op，绝不让观测拖垮业务。

默认零配置 = 全 no-op（不 import OpenTelemetry、不建目录、不起线程）：

    FACTA_OTEL=1                      打开旁路
    FACTA_OTEL_EXPORTER=file|none|otlp
                                      默认 file：本地 jsonl，无需常驻 collector
    FACTA_OTEL_DIR=<dir>              默认 <DATA_ROOT>/otel
    FACTA_OTEL_ALERTS=0               关闭本地阈值告警（默认开）

`otlp` 需要额外安装 `opentelemetry-exporter-otlp-proto-http`（不在默认
extra 里）；缺包时告警并回退 file。OpenTelemetry 本体也不在必装依赖里：
未安装时只 warning 一次，测试与 `facta demo` 照常跑。

命名与基数纪律（观测不是第二份真值）：
- span：`facta.run` / `facta.llm` / `facta.tool` 三层，外层由 run_turn 开，
  LLM 与工具自动嵌套（并行工具线程由 orchestrator/executor 转录上下文）。
- 属性只放低基数标签（模型名、工具名、结果枚举、用途），**不放**消息正文、
  工具参数、工具结果、文件路径——那些归审计，不归观测。
- 指标：`facta.run.duration` / `facta.task.transitions` / `facta.llm.*` /
  `facta.tool.*` / `facta.approval.wait_seconds`；读数与 CallLedger 同源，
  并发下允许近似（同 telemetry.py 的账本口径）。
- 告警是「旁路里的旁路」：只写 logger 与 data/otel/alerts-*.jsonl，不取消
  Run、不重试、不改任务状态——处置动作仍归既有保险丝与人工裁决。
"""

from __future__ import annotations

import atexit
import contextvars
import functools
import json
import logging
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from facta.core.llm import LLM
from facta.core.telemetry import current_attribution

if TYPE_CHECKING:   # 只为类型：运行期不反向依赖，避免 import 环
    from facta.core.telemetry import CallEntry
    from facta.core.types import Message

logger = logging.getLogger(__name__)

# ---- 配置状态（一次性结算；env 热改不生效，与项目既有「点用点读」惯例折中：
# 观测开关属于进程级装配，重启生效即可）----
_lock = threading.Lock()


class _State:
    """进程级观测配置（对象字段而非模块 global：本仓 ruff 禁 PLW0603）。"""

    configured: bool = False
    enabled: bool = False
    alerts: bool = False
    backend: _Backend | None = None
    data_dir: Path | None = None
    alert_sink: _JsonlSink | None = None
    llm_consecutive_failures: int = 0


_state = _State()

# 告警阈值（env 可覆盖；默认值按个人 agent 的常用量级取，宁可迟钝不误报）
_ALERT_COOLDOWN_S = 60.0          # 同一规则两次告警的最小间隔
_TOOL_WINDOW_MIN = 10             # 工具失败率至少凑够这么多笔才判定
_TOOL_WINDOW_MAX = 200            # 滑动窗口长度
_alert_lock = threading.RLock()
_tool_window: deque[bool] = deque(maxlen=_TOOL_WINDOW_MAX)
_llm_consecutive_failures = 0
_last_fired: dict[str, float] = {}


# ======================================================================
# 公开 API：业务侧只认这几件，全部在关闭时退化为零开销 no-op
# ======================================================================


def configure(
    enabled: bool | None = None,
    exporter: str | None = None,
    data_dir: Path | str | None = None,
    force: bool = False,
) -> None:
    """结算旁路配置（幂等）。参数只给测试/显式装配用，生产走 env。

    enabled=None 读 `FACTA_OTEL`；exporter=None 读 `FACTA_OTEL_EXPORTER`
    （默认 file）；data_dir=None 读 `FACTA_OTEL_DIR`（默认 DATA_ROOT/otel）。
    任何一步失败都只 warning——观测是旁路，装配不能因它起不来。
    """
    with _lock:
        if _state.configured and not force:
            return
        _shutdown_backend_locked()
        _state.enabled = _truthy(os.environ.get("FACTA_OTEL")) if enabled is None else enabled
        _state.alerts = _state.enabled and os.environ.get("FACTA_OTEL_ALERTS", "1") not in (
            "0", "false", "off", "no",
        )
        chosen_exporter = (
            exporter or os.environ.get("FACTA_OTEL_EXPORTER") or "file"
        ).strip().lower()
        configured_dir = data_dir or os.environ.get("FACTA_OTEL_DIR")
        _state.data_dir = Path(configured_dir).expanduser() if configured_dir else None
        _state.backend = None
        if _state.enabled:
            if chosen_exporter == "none":
                logger.info("观测旁路：已开启（exporter=none，仅本地告警）")
            else:
                _state.backend = _build_backend(chosen_exporter)
        _state.configured = True


def reset() -> None:
    """复位到「未配置」状态（测试用；生产只在进程退出时隐式 shutdown）。"""
    with _lock:
        _shutdown_backend_locked()
        _state.configured = False
        _state.enabled = False
        _state.alerts = False
        _state.backend = None
        _state.data_dir = None
        _state.alert_sink = None
        _state.llm_consecutive_failures = 0
    with _alert_lock:
        _tool_window.clear()
        _last_fired.clear()


def flush() -> None:
    """强制导出已缓冲的 span/指标（CLI 退出、测试断言文件前调用）。"""
    backend = _state.backend
    if backend is not None:
        _safe(backend.flush)


def enabled() -> bool:
    """旁路是否开启（首次调用时结算 env）。"""
    _ensure_configured()
    return _state.enabled


@contextmanager
def span(name: str, attributes: dict | None = None) -> Iterator[_SpanHandle]:
    """开一个 span；关闭时给 no-op 句柄。后端故障不向外抛。"""
    backend = _active_backend()
    if backend is None:
        yield _NOOP_SPAN
        return
    cm = None
    try:
        cm = backend.start_span(name, _clean_attrs(attributes))
        handle = cm.__enter__()
    except Exception:
        logger.debug("观测 span 启动失败：%s", name, exc_info=True)
        yield _NOOP_SPAN
        return
    try:
        yield handle
    except BaseException as exc:   # 业务异常必须原样上抛（观测不吞业务错误）
        _safe(handle.record_exception, exc)
        _safe(cm.__exit__, type(exc), exc, exc.__traceback__)
        raise
    else:
        _safe(cm.__exit__, None, None, None)


@contextmanager
def run_observation(purpose: str = "main") -> Iterator[_RunObservation]:
    """Run 层观测：span + 时长/终态指标（run_turn 的装饰器入口）。"""
    observation = _RunObservation()
    if not enabled():
        yield observation
        return
    task_id, run_id, session_id = current_attribution()
    start = time.perf_counter()
    attrs = {
        "facta.purpose": purpose,
        "facta.task_id": task_id or None,
        "facta.run_id": run_id or None,
        "facta.session_id": session_id or None,
    }
    with span("facta.run", attrs) as handle:
        try:
            yield observation
        finally:
            outcome = observation.outcome or "unknown"
            _safe(handle.set_attribute, "facta.run.outcome", outcome)
            seconds = time.perf_counter() - start
            _histogram(
                "facta.run_turn.duration_seconds", seconds,
                {"facta.purpose": purpose, "facta.run.outcome": outcome},
            )
            _counter(
                "facta.run_turn.outcome", 1,
                {"facta.purpose": purpose, "facta.run.outcome": outcome},
            )


def observed_run(fn: Callable) -> Callable:
    """run_turn 的观测装饰器：包住整轮，终态取自返回值首元素（RunResult）。"""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with run_observation(str(kwargs.get("purpose", "main"))) as observation:
            result = fn(*args, **kwargs)
            if isinstance(result, tuple) and result:
                observation.finish(getattr(result[0], "value", None))
            return result

    return wrapper


def observed_tool(fn: Callable) -> Callable:
    """工具执行的观测装饰器（Agent.execute 上挂一次，覆盖串行/并行全部路径）。

    结果分类是**启发式**：工具把失败编码成错误字符串（M5 惯例），这里按
    `错误：` 前缀与确认拒绝文案归类；真值仍是审计 jsonl 与工具返回值本身。
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if not enabled():
            return fn(*args, **kwargs)
        name = str(kwargs.get("name") or (args[1] if len(args) > 1 else "unknown"))
        start = time.perf_counter()
        with span("facta.tool", {"facta.tool.name": name}) as handle:
            try:
                result = fn(*args, **kwargs)
            except BaseException:
                _record_tool(name, time.perf_counter() - start, "exception")
                _safe(handle.set_attribute, "facta.tool.outcome", "exception")
                raise
            outcome = _classify_tool_result(result)
            _record_tool(name, time.perf_counter() - start, outcome)
            _safe(handle.set_attribute, "facta.tool.outcome", outcome)
            return result

    return wrapper


@contextmanager
def approval_wait(tool: str) -> Iterator[_ApprovalObservation]:
    """审批等待观测：包住 confirm 缝调用，记录等待秒数与批准/拒绝结果。

    放在 registry.execute（所有确认通道的必经点）——CLI 的 input()、Web 的
    审批项轮询、并行 spawn 的确认都从这一个口子过，不另起第二套计时。
    """
    observation = _ApprovalObservation()
    if not enabled():
        yield observation
        return
    start = time.perf_counter()
    try:
        yield observation
    finally:
        seconds = time.perf_counter() - start
        outcome = observation.outcome or ("approved" if observation.approved else "rejected")
        _histogram(
            "facta.approval.wait_seconds", seconds,
            {"facta.tool.name": tool, "facta.approval.outcome": outcome},
        )
        _counter(
            "facta.approval.decisions", 1,
            {"facta.tool.name": tool, "facta.approval.outcome": outcome},
        )
        limit = _env_float("FACTA_ALERT_APPROVAL_WAIT_S", 300.0)
        if seconds >= limit:
            _fire(
                "approval_wait",
                f"审批等待 {seconds:.1f}s（工具 {tool}，阈值 {limit:.0f}s）",
                {"tool": tool, "seconds": round(seconds, 1)},
            )


def record_llm_entry(entry: CallEntry) -> None:
    """CallLedger 的逐笔回调：把账本读数镜像成指标（不改账本本体）。

    由 assemble 挂到 `CallLedger.on_entry`；attempts=0 的缓存留痕笔只计
    命中数，不计延迟/失败——它不是一次真实下游调用。
    """
    if not enabled():
        return
    try:
        _record_llm_entry(entry)
    except Exception:   # 观测旁路不得影响记账/调用
        logger.debug("LLM 观测记录失败", exc_info=True)


def counter(name: str, value: float = 1.0, attributes: dict | None = None) -> None:
    """旁路计数器（工具/LLM 路径之外的计数入口，如回验放行原因计数）。

    与 _record_tool 同口径：后端缺失时 no-op，绝不影响业务路径。
    """
    _counter(name, value, attributes)


def instrument_llm(llm: LLM) -> LLM:
    """给 LLM 链套一层观测壳（关闭时不套，零额外对象）。"""
    if not enabled():
        return llm
    return _ObservedLLM(llm)


def capture_context() -> contextvars.Context | None:
    """捕获当前观测上下文（线程池提交侧调用；关闭时 None）。"""
    return contextvars.copy_context() if enabled() else None


def run_in_context(ctx: contextvars.Context | None, fn: Callable[[], Any]) -> Any:
    """在转录的上下文里执行（并行工具线程用；None 直接执行）。"""
    return fn() if ctx is None else ctx.run(fn)


def observe_run_event(run: Any, event: Any, started: dict[str, float]) -> None:
    """Web Run 生命周期观测：状态迁移计数 + Run 时长（app 层 on_run_event 缝）。

    started 由调用方（create_app 闭包）持有——不放进本模块，避免跨 app 实例
    泄漏，也避免观测层持有业务对象。
    """
    if not enabled():
        return
    try:
        kind = str(getattr(event, "type", ""))
        run_id = str(getattr(run, "run_id", ""))
        if kind == "run.started":
            started[run_id] = time.perf_counter()
            _counter("facta.run.status", 1, {"facta.run.status": "running"})
            return
        if kind not in ("run.completed", "run.failed", "run.cancelled"):
            return
        status = kind.split(".", 1)[1]
        _counter("facta.run.status", 1, {"facta.run.status": status})
        begin = started.pop(run_id, None)
        if begin is None:
            return
        seconds = time.perf_counter() - begin
        _histogram("facta.run.duration_seconds", seconds, {"facta.run.status": status})
        limit = _env_float("FACTA_ALERT_RUN_S", 600.0)
        if seconds >= limit:
            _fire(
                "run_duration",
                f"Run {run_id[:8]} 运行 {seconds:.0f}s（阈值 {limit:.0f}s，状态 {status}）",
                {"run_id": run_id, "seconds": round(seconds, 1), "status": status},
            )
    except Exception:
        logger.debug("Run 事件观测失败", exc_info=True)


def observe_task(task: Any, seen: dict[str, str]) -> None:
    """Task 状态迁移观测（app 层 task_store.on_save 缝）。

    seen 由调用方持有（task_id → 上一状态）。只记迁移，不落 Task 字段——
    状态机真值仍在 task.py / tasks/*.json。
    """
    if not enabled():
        return
    try:
        task_id = str(getattr(task, "task_id", ""))
        status = str(getattr(task, "status", ""))
        if not task_id or not status:
            return
        previous = seen.get(task_id, "")
        if previous == status:
            return
        seen[task_id] = status
        _counter(
            "facta.task.transitions", 1,
            {"facta.task.from": previous or "new", "facta.task.to": status},
        )
        if status in ("failed", "blocked"):
            _fire(
                "task_unhealthy",
                f"任务 {task_id[:8]} 进入 {status}",
                {"task_id": task_id, "status": status},
            )
    except Exception:
        logger.debug("Task 状态观测失败", exc_info=True)


# ======================================================================
# 内部：观测句柄与记录
# ======================================================================


class _SpanHandle:
    """span 句柄协议（no-op 与 OTel 实现同形）。"""

    def set_attribute(self, key: str, value: Any) -> None:   # pragma: no cover - 协议
        raise NotImplementedError

    def record_exception(self, exc: BaseException) -> None:   # pragma: no cover
        raise NotImplementedError


class _NoopSpan(_SpanHandle):
    def set_attribute(self, key: str, value: Any) -> None:
        return None

    def record_exception(self, exc: BaseException) -> None:
        return None


_NOOP_SPAN = _NoopSpan()


class _RunObservation:
    """Run 观测的可写句柄：run_turn 装饰器把终态写进来。"""

    outcome: str | None = None

    def finish(self, outcome: Any) -> None:
        if outcome:
            self.outcome = str(outcome)


class _ApprovalObservation:
    """审批观测的可写句柄：decided() 记结果，异常时由 finally 记 error。"""

    approved: bool | None = None
    outcome: str | None = None

    def decided(self, approved: bool) -> None:
        self.approved = bool(approved)
        self.outcome = "approved" if approved else "rejected"


def _classify_tool_result(result: Any) -> str:
    """工具结果 → 观测枚举：ok / denied / error（启发式，审计才是真值）。

    错误前缀清单（外评 ER-20261220-06）：read_file 的「文件不存在：」与 MCP
    掉线的「MCP 服务器已离线」不走异常路径，必须显式认作 error，否则错误率
    被系统性低估。
    """
    text = "" if result is None else str(result)
    if text.startswith(("错误：", "文件不存在：", "MCP 服务器已离线")):
        return "error"
    if "操作被确认闸门拒绝" in text[:200] or "未执行" in text[:200]:
        return "denied"
    return "ok"


def _record_tool(name: str, seconds: float, outcome: str) -> None:
    _histogram(
        "facta.tool.duration_seconds", seconds,
        {"facta.tool.name": name, "facta.tool.outcome": outcome},
    )
    _counter(
        "facta.tool.invocations", 1,
        {"facta.tool.name": name, "facta.tool.outcome": outcome},
    )
    failed = outcome in ("error", "exception")
    if failed:
        _counter("facta.tool.failures", 1, {"facta.tool.name": name})
    if not _state.alerts:
        return
    with _alert_lock:
        _tool_window.append(failed)
        samples = len(_tool_window)
        if samples < _TOOL_WINDOW_MIN:
            return
        rate = sum(_tool_window) / samples
        threshold = _env_float("FACTA_ALERT_TOOL_FAILURE_RATE", 0.5)
        if rate >= threshold:
            _fire(
                "tool_failure_rate",
                f"工具失败率 {rate:.0%}（{sum(_tool_window)}/{samples}，阈值 {threshold:.0%}）",
                {"rate": round(rate, 3), "samples": samples},
            )


def _record_llm_entry(entry: CallEntry) -> None:
    model = entry.model or entry.provider or "unknown"
    attrs = {
        "facta.model": model,
        "facta.purpose": entry.purpose,
        "facta.llm.operation": entry.operation,
        "facta.outcome": entry.outcome,
    }
    if entry.attempts == 0:   # 缓存留痕笔：不是真实下游调用
        _counter("facta.llm.cache_hits", 1, {"facta.model": model, "facta.purpose": entry.purpose})
        return
    if entry.timing is not None:
        if entry.timing.elapsed_ms is not None:
            _histogram("facta.llm.latency_seconds", entry.timing.elapsed_ms / 1000.0, attrs)
        if entry.timing.ttft_ms is not None:
            _histogram("facta.llm.ttft_seconds", entry.timing.ttft_ms / 1000.0, attrs)
    usage = entry.usage or {}
    for kind, key in (("input", "prompt_tokens"), ("output", "completion_tokens")):
        tokens = usage.get(key)
        if isinstance(tokens, int) and tokens > 0:
            _counter(
                "facta.llm.tokens", tokens,
                {"facta.model": model, "facta.purpose": entry.purpose, "facta.token.kind": kind},
            )
    if usage.get("prompt_cache_hit_tokens"):
        _counter(
            "facta.llm.prompt_cache_hits", int(usage["prompt_cache_hit_tokens"]),
            {"facta.model": model},
        )
    if entry.outcome == "error":
        _counter("facta.llm.failures", 1, {"facta.model": model, "facta.purpose": entry.purpose})
        if _state.alerts:
            with _alert_lock:
                _state.llm_consecutive_failures += 1
                streak = _state.llm_consecutive_failures
                limit = int(_env_float("FACTA_ALERT_LLM_FAILURES", 3))
                if streak >= limit:
                    _fire(
                        "llm_failures",
                        f"LLM 连续失败 {streak} 次（阈值 {limit}，模型 {model}）",
                        {"model": model, "streak": streak},
                    )
    else:
        _state.llm_consecutive_failures = 0


# ======================================================================
# 内部：后端（OpenTelemetry 或 no-op）
# ======================================================================


class _Backend:
    """后端协议：测试用假实现只需同形（start_span/counter/histogram/shutdown）。"""

    def start_span(self, name: str, attributes: dict) -> Any:   # pragma: no cover
        raise NotImplementedError

    def counter(self, name: str, value: float, attributes: dict) -> None:   # pragma: no cover
        raise NotImplementedError

    def histogram(self, name: str, value: float, attributes: dict) -> None:   # pragma: no cover
        raise NotImplementedError

    def shutdown(self) -> None:   # pragma: no cover
        raise NotImplementedError

    def flush(self) -> None:   # pragma: no cover
        raise NotImplementedError


class _OtelSpanHandle(_SpanHandle):
    def __init__(self, span: Any) -> None:
        self._span = span

    def set_attribute(self, key: str, value: Any) -> None:
        try:
            self._span.set_attribute(key, value if _scalar(value) else str(value))
        except Exception:
            logger.debug("span 属性写入失败：%s", key, exc_info=True)

    def record_exception(self, exc: BaseException) -> None:
        try:
            self._span.record_exception(exc)
        except Exception:
            logger.debug("span 异常记录失败", exc_info=True)


class _OtelBackend(_Backend):
    """OTel SDK 后端：显式 provider 实例，不碰全局 tracer/meter provider。

    用实例而不是 `trace.set_tracer_provider`：单测里多次启停不会互相污染，
    也不会覆盖宿主进程（将来有的话）的全局配置。
    """

    def __init__(self, exporter: str, data_dir: Path) -> None:
        # 延迟 import：未装 OTel 的安装包在关闭态下完全零依赖
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        resource = Resource.create({"service.name": "facta"})
        span_exporter, metric_exporter, where = _exporters(exporter, data_dir)
        self._tracer_provider = TracerProvider(resource=resource, shutdown_on_exit=False)
        self._tracer_provider.add_span_processor(BatchSpanProcessor(span_exporter))
        self._metric_reader = PeriodicExportingMetricReader(
            metric_exporter, export_interval_millis=15000, export_timeout_millis=5000,
        )
        self._meter_provider = MeterProvider(
            resource=resource, metric_readers=[self._metric_reader], shutdown_on_exit=False,
        )
        self._tracer = self._tracer_provider.get_tracer("facta")
        self._meter = self._meter_provider.get_meter("facta")
        self._instruments: dict[tuple[str, str], Any] = {}
        self._instrument_lock = threading.Lock()
        self._closed = False
        atexit.register(self.shutdown)
        logger.info("观测旁路：已开启（exporter=%s，目录=%s）", exporter, where)

    def start_span(self, name: str, attributes: dict) -> Any:
        return self._tracer.start_as_current_span(name, attributes=attributes)

    def counter(self, name: str, value: float, attributes: dict) -> None:
        instrument = self._instrument("c", name)
        instrument.add(value, attributes or None)

    def histogram(self, name: str, value: float, attributes: dict) -> None:
        instrument = self._instrument("h", name)
        instrument.record(value, attributes or None)

    def _instrument(self, kind: str, name: str) -> Any:
        key = (kind, name)
        with self._instrument_lock:
            instrument = self._instruments.get(key)
            if instrument is None:
                instrument = (
                    self._meter.create_counter(name, unit="1")
                    if kind == "c"
                    else self._meter.create_histogram(name, unit="s")
                )
                self._instruments[key] = instrument
            return instrument

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        for close in (self._tracer_provider.shutdown, self._meter_provider.shutdown):
            try:
                close()
            except Exception:
                logger.debug("观测后端关闭失败", exc_info=True)

    def flush(self) -> None:
        for flush in (self._tracer_provider.force_flush, self._meter_provider.force_flush):
            try:
                flush()
            except Exception:
                logger.debug("观测后端 flush 失败", exc_info=True)


def _exporters(exporter: str, data_dir: Path) -> tuple[Any, Any, Path | str]:
    """按名字选导出器；otlp 缺包回退 file（返回 (trace, metric, 位置)）。"""
    if exporter == "otlp":
        try:
            from opentelemetry.exporter.otlp.proto.http.metric_exporter import (  # type: ignore[import-not-found]
                OTLPMetricExporter,
            )
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # type: ignore[import-not-found]
                OTLPSpanExporter,
            )
        except ImportError as exc:
            logger.warning(
                "FACTA_OTEL_EXPORTER=otlp 但未安装导出器（%s）；回退本地文件。"
                "安装：pip install opentelemetry-exporter-otlp-proto-http", exc,
            )
        else:
            return OTLPSpanExporter(), OTLPMetricExporter(), "otlp"
    return _file_span_exporter(data_dir), _file_metric_exporter(data_dir)[0], data_dir


def _file_span_exporter(data_dir: Path) -> Any:
    from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

    class _JsonlSpanExporter(SpanExporter):
        def __init__(self) -> None:
            self._sink = _JsonlSink(data_dir, "traces")

        def export(self, spans: Any) -> Any:
            for span in spans:
                self._sink.write(_span_record(span))
            return SpanExportResult.SUCCESS

        def shutdown(self) -> None:
            return None

    return _JsonlSpanExporter()


def _file_metric_exporter(data_dir: Path) -> tuple[Any, Path]:
    from opentelemetry.sdk.metrics.export import (
        MetricExporter,
        MetricExportResult,
    )

    class _JsonlMetricExporter(MetricExporter):
        def __init__(self) -> None:
            super().__init__()   # 1.44 起基类持有 preferred_temporality 等实例字段
            self._sink = _JsonlSink(data_dir, "metrics")

        def export(
            self, metrics_data: Any, timeout_millis: float = 10000, **kwargs: Any,
        ) -> Any:
            for resource_metrics in metrics_data.resource_metrics:
                for scope_metrics in resource_metrics.scope_metrics:
                    for metric in scope_metrics.metrics:
                        self._export_metric(metric)
            return MetricExportResult.SUCCESS

        def _export_metric(self, metric: Any) -> None:
            data = metric.data
            for point in data.data_points:
                record = {
                    "metric": metric.name,
                    "unit": metric.unit,
                    "kind": type(data).__name__.lower(),
                    "attributes": dict(getattr(point, "attributes", {}) or {}),
                }
                if hasattr(point, "value"):
                    record["value"] = point.value
                else:
                    record.update({
                        "count": getattr(point, "count", None),
                        "sum": getattr(point, "sum", None),
                        "min": getattr(point, "min", None),
                        "max": getattr(point, "max", None),
                    })
                self._sink.write(record)

        def shutdown(self, timeout_millis: float = 30000, **kwargs: Any) -> None:
            return None

        def force_flush(self, timeout_millis: float = 10000) -> bool:
            return True

    return _JsonlMetricExporter(), data_dir


class _JsonlSink:
    """append-only 日滚动 jsonl（与 audit.py 同款：旁路写失败静默）。"""

    def __init__(self, directory: Path, prefix: str) -> None:
        self.directory = directory
        self._prefix = prefix
        self._lock = threading.Lock()

    def write(self, record: dict) -> None:
        try:
            line = json.dumps(record, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return
        try:
            with self._lock:
                self.directory.mkdir(parents=True, exist_ok=True)
                path = self.directory / f"{self._prefix}-{datetime.now():%Y%m%d}.jsonl"
                with open(path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
        except OSError:
            pass   # 观测写盘失败不许拖垮业务（audit.py 同款取舍）


def _span_record(span: Any) -> dict:
    context = span.get_span_context()
    parent = span.parent
    record = {
        "trace_id": format(context.trace_id, "032x"),
        "span_id": format(context.span_id, "016x"),
        "parent_span_id": format(parent.span_id, "016x") if parent else None,
        "name": span.name,
        "start_unix_nano": span.start_time,
        "end_unix_nano": span.end_time,
        "duration_ms": (
            round((span.end_time - span.start_time) / 1e6, 3)
            if span.end_time and span.start_time else None
        ),
        "status": span.status.status_code.name.lower(),
        "attributes": _jsonable(dict(span.attributes or {})),
        "events": [
            {"name": event.name, "attributes": _jsonable(dict(event.attributes or {}))}
            for event in span.events
        ],
    }
    return record


# ======================================================================
# 内部：LLM 包装
# ======================================================================


class _ObservedLLM(LLM):
    """LLM 观测壳：包住一次逻辑调用（含网关内部重试），产出 `facta.llm` span。

    逐尝试的延迟/token 由 CallLedger 回调补齐（见 record_llm_entry）——这里
    只回答「Run 视角看到的一次模型调用花了多久」。
    """

    def __init__(self, inner: LLM) -> None:
        object.__setattr__(self, "_inner", inner)
        self.name = getattr(inner, "name", "") or type(inner).__name__

    def __getattr__(self, item: str) -> Any:
        return getattr(self._inner, item)

    def generate(self, messages: list[Message], tools: list[dict] | None = None) -> Message:
        if not enabled():
            return self._inner.generate(messages, tools)
        attrs = _llm_span_attrs(self.name, tools)
        with span("facta.llm", attrs) as handle:
            try:
                reply = self._inner.generate(messages, tools)
            except BaseException as exc:
                _safe(handle.record_exception, exc)
                raise
            _set_llm_result(handle, getattr(reply, "usage", None), reply)
            return reply

    def generate_stream(
        self, messages: list[Message], tools: list[dict] | None = None,
    ) -> Iterator[Any]:
        if not enabled():
            yield from self._inner.generate_stream(messages, tools)
            return
        attrs = _llm_span_attrs(self.name, tools)
        stream = self._inner.generate_stream(messages, tools)
        usage: dict | None = None
        with span("facta.llm", attrs) as handle:
            try:
                for chunk in stream:
                    if getattr(chunk, "usage", None):
                        usage = chunk.usage
                    yield chunk
            except GeneratorExit:
                _safe(handle.set_attribute, "facta.llm.outcome", "cancelled")
                raise
            except BaseException as exc:
                _safe(handle.record_exception, exc)
                raise
            else:
                _set_llm_result(handle, usage, None)
            finally:
                close = getattr(stream, "close", None)
                if close is not None:
                    _safe(close)


def _llm_span_attrs(model: str, tools: list[dict] | None) -> dict:
    from facta.core.telemetry import current_call_purpose

    return {
        "facta.llm.model": model,
        "facta.purpose": current_call_purpose(),
        "facta.llm.tool_count": len(tools) if tools else 0,
    }


def _set_llm_result(handle: _SpanHandle, usage: dict | None, reply: Message | None) -> None:
    usage = usage or {}
    for key, attr in (
        ("prompt_tokens", "facta.llm.tokens.input"),
        ("completion_tokens", "facta.llm.tokens.output"),
    ):
        tokens = usage.get(key)
        if isinstance(tokens, int):
            _safe(handle.set_attribute, attr, tokens)
    calls = reply.tool_calls if reply is not None else None
    if calls:
        _safe(handle.set_attribute, "facta.llm.tool_calls", len(calls))


# ======================================================================
# 内部：配置、指标、告警
# ======================================================================


def _ensure_configured() -> None:
    if _state.configured:
        return
    configure()


def _active_backend() -> _Backend | None:
    _ensure_configured()
    return _state.backend


def _build_backend(exporter: str) -> _Backend | None:
    try:
        return _OtelBackend(exporter, _otel_dir())
    except ImportError as exc:
        logger.warning(
            "FACTA_OTEL 已开启，但 OpenTelemetry 未安装（%s）；观测退化为 no-op。"
            "安装：pip install \"facta[otel]\"", exc,
        )
    except Exception:
        logger.warning("观测后端初始化失败，退化为 no-op", exc_info=True)
    return None


def _shutdown_backend_locked() -> None:
    backend = _state.backend
    if backend is not None:
        try:
            backend.shutdown()
        except Exception:
            logger.debug("观测后端关闭失败", exc_info=True)
        _state.backend = None


def _otel_dir() -> Path:
    if _state.data_dir is not None:
        return _state.data_dir
    from facta.paths import DATA_ROOT  # 延迟 import：让本模块可独立 import

    return DATA_ROOT / "otel"


def _counter(name: str, value: float, attributes: dict | None = None) -> None:
    backend = _active_backend()
    if backend is None:
        return
    _safe(backend.counter, name, value, _clean_attrs(attributes))


def _histogram(name: str, value: float, attributes: dict | None = None) -> None:
    backend = _active_backend()
    if backend is None:
        return
    _safe(backend.histogram, name, value, _clean_attrs(attributes))


def _fire(rule: str, message: str, attributes: dict) -> None:
    """本地告警：logger + alerts jsonl；按规则冷却，绝不触发控制动作。"""
    if not _state.alerts:
        return
    now = time.monotonic()
    with _alert_lock:
        if now - _last_fired.get(rule, -1e9) < _ALERT_COOLDOWN_S:
            return
        _last_fired[rule] = now
    logger.warning("[观测告警] %s", message)
    with _alert_lock:
        if _state.alert_sink is None or _state.alert_sink.directory != _otel_dir():
            _state.alert_sink = _JsonlSink(_otel_dir(), "alerts")
        sink = _state.alert_sink
    sink.write({
        "ts": datetime.now().isoformat(timespec="seconds"),
        "rule": rule,
        "message": message,
        "attributes": _jsonable(attributes),
    })


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() not in ("", "0", "false", "off", "no")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _scalar(value: Any) -> bool:
    return isinstance(value, (str, int, float, bool))


def _clean_attrs(attributes: dict | None) -> dict:
    """OTel 属性只收标量；None 丢弃，其余转字符串（观测不存正文）。"""
    if not attributes:
        return {}
    return {
        str(key): value if _scalar(value) else str(value)
        for key, value in attributes.items()
        if value is not None
    }


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value if _scalar(value) or value is None else str(value)


def _safe(fn: Callable, *args: Any, **kwargs: Any) -> None:
    """观测调用哨兵：任何异常都只落 debug，不向业务传播。"""
    try:
        fn(*args, **kwargs)
    except Exception:
        logger.debug("观测旁路调用失败：%s", getattr(fn, "__name__", fn), exc_info=True)
