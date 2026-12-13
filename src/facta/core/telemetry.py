"""M7.5 账本（telemetry）：所有外部模型调用的花费与成败记录。

职责只有记账——不参与调用控制（重试/缓存/熔断归 gateway.py），也不做决策。
它是「事后归因」的证据，也是后续几段的度量尺：缓存省了多少钱、熔断挡了
多少次撞墙，全凭这本账说话。

LLM 与 embedding 共用一本账（全局一个实例），
退出的账单打印归组装层（账本自己不懂何时该开口）。

并发下的计数是近似值（S8a 起多会话 worker 并行）：`x += 1` 在 CPython 里
是读-改-写三步，GIL 可在中间切换，两个线程同时记一笔可能只加一次。
裁定不加锁——10 个 record_* 各包一层 with 噪音大，dataclass 塞 Lock 字段
还会污染 ==/repr 语义（测试要比对账本）。账单是参考值不是结算账目，
误差量级 = 并发度，可接受。真要精确账目得上进程外聚合，那是多进程演进的事。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar, Token
from dataclasses import dataclass, field

# ---- 逐笔归因与预算闸（Spec 4）：执行链在调用点注入，网关不感知任务 ----
#
# 归因/预算都是「执行上下文」而非网关配置：contextvar 随调用链传递（子 Agent
# 线程边界处由 spawn 显式转录），网关记账时读当前值——两重叠 Run 各归各的
# 调用，快照差窗口的双记由逐笔真值取代（外部评审 0.04 双记回归）。

_ATTRIB: ContextVar[tuple[str, str, str]] = ContextVar(
    "facta_attribution", default=("", "", "")
)
_EXTRA_FLAGS: ContextVar[tuple[str, ...]] = ContextVar("facta_extra_flags", default=())
_BUDGET_GUARD: ContextVar[Callable[[], str | None]] = ContextVar(
    "facta_budget_guard", default=lambda: None
)


class BudgetExceededError(RuntimeError):
    """预算耗尽：付费调用在发起前被拦（Spec 4 2.3）——不是调用失败，不重试不降级。"""


@contextmanager
def attribution(
    task_id: str = "", run_id: str = "", session_id: str = "",
) -> Iterator[None]:
    """把 (task_id, run_id, session_id) 绑进当前调用链：网关记账与 durable
    子任务记录逐笔读取。session_id 是 R5 加的最窄扩展——父会话归属只在
    执行点知道，不给 ToolContext/build_agent 加参数（签名面不扩散）。"""
    token = _ATTRIB.set((task_id, run_id, session_id))
    try:
        yield
    finally:
        _ATTRIB.reset(token)


def current_attribution() -> tuple[str, str, str]:
    return _ATTRIB.get()


@contextmanager
def extra_flags(*flags: str) -> Iterator[None]:
    """给链内记账追加标记（如 FallbackLLM 的 fallback）——叠加不覆盖。"""
    token = _EXTRA_FLAGS.set(_EXTRA_FLAGS.get() + flags)
    try:
        yield
    finally:
        _EXTRA_FLAGS.reset(token)


def current_extra_flags() -> tuple[str, ...]:
    return _EXTRA_FLAGS.get()


# R1 逐调用 trace：调用用途（main/summary/delivery_review/router/subagent/other）。
# 与归因/标记同为执行上下文：调用方在合适边界设置，网关记账时读取——
# 不给 LLM 接口加参数，所有既有实现与调用点零改动。默认 other 而非 main：
# 标题生成、记忆整理等内部调用不该被误算成主循环。
_PURPOSE: ContextVar[str] = ContextVar("facta_call_purpose", default="other")


@contextmanager
def call_purpose(purpose: str) -> Iterator[None]:
    """在作用域内把模型调用用途标成 purpose（嵌套时内层覆盖外层）。"""
    token = _PURPOSE.set(purpose)
    try:
        yield
    finally:
        _PURPOSE.reset(token)


def set_call_purpose(purpose: str) -> Token[str]:
    """逐函数设置用途并返回复位 token（`run_turn` 这种整段包裹的场景用）。

    调用方必须在 finally 里 `reset_call_purpose(token)`——否则异常路径会把
    用途泄漏给后续调用（contextvar 复用的经典坑）。
    """
    return _PURPOSE.set(purpose)


def reset_call_purpose(token: Token[str]) -> None:
    _PURPOSE.reset(token)


def current_call_purpose() -> str:
    return _PURPOSE.get()


# R5：当前正在执行的工具调用 id（主循环在 agent.execute 外层注入）。
# durable fan-out 靠它把子任务记录绑定到父会话里那条 tool_call——
# 不扩 registry.execute 的参数面，工具签名零改动。
_TOOL_CALL: ContextVar[str] = ContextVar("facta_tool_call_id", default="")


@contextmanager
def tool_call_scope(call_id: str) -> Iterator[None]:
    token = _TOOL_CALL.set(call_id)
    try:
        yield
    finally:
        _TOOL_CALL.reset(token)


def current_tool_call_id() -> str:
    return _TOOL_CALL.get()


@contextmanager
def budget_scope(guard: Callable[[], str | None]) -> Iterator[None]:
    """注入预算闸：guard 返回 None=放行，返回原因串=达上限（网关发起前拦截）。"""
    token = _BUDGET_GUARD.set(guard)
    try:
        yield
    finally:
        _BUDGET_GUARD.reset(token)


def budget_guard() -> str | None:
    return _BUDGET_GUARD.get()()


def current_budget_guard() -> Callable[[], str | None]:
    """读预算闸本体（默认放行）——线程边界转录用（P1 双注入，Spec 4）。

    与 budget_guard 的分工：那个读「裁决」（发起前判据），这个读「闸本体」
    供 fan-out / executor 在提交侧捕获、子线程内 budget_scope 注入——
    contextvar 不随线程池传播，不转录就是默认放行（预算闸被线程边界击穿）。
    """
    return _BUDGET_GUARD.get()


@dataclass
class UsageLedger:
    """进程级账本：累计 token、钱、成败。字段只增不减。"""

    llm_calls: int = 0      # 成功落地的 LLM 调用次数
    llm_retries: int = 0    # 重试次数（b 段启用）
    llm_failures: int = 0   # 最终失败次数（重试耗尽）
    llm_cache_hits: int = 0 # 缓存直接命中（c 段启用）
    tokens_in: int = 0
    tokens_out: int = 0
    # 080：prefix 缓存账目（DeepSeek 字节稳定前缀命中）——命中率纳入成本回归，
    # 账单是「事后归因」的观测尺，不是精确结算账目（并发近似同本文件约定）
    prompt_cache_hit_tokens: int = 0
    prompt_cache_miss_tokens: int = 0
    llm_cost: float = 0.0
    llm_seconds: float = 0.0  # 累计耗时（含重试），可换算平均延迟
    embed_calls: int = 0
    embed_tokens: int = 0
    embed_cost: float = 0.0
    # M10 场景路由（Jev 决策模型）：路由调用与降级次数（降级=Jev 故障
    # fail-open 走 LLM 原生路径——账单可见，可观测性要求降级显式化）
    jev_calls: int = 0
    jev_degradations: int = 0

    def record_llm(
        self, usage: dict | None, cost: float = 0.0, elapsed: float = 0.0
    ) -> None:
        """一笔成功调用入账。usage 是 OpenAI 格式 token 账目，可能为 None。"""
        self.llm_calls += 1
        if usage:
            self.tokens_in += usage.get("prompt_tokens", 0)
            self.tokens_out += usage.get("completion_tokens", 0)
            self.prompt_cache_hit_tokens += usage.get("prompt_cache_hit_tokens") or 0
            self.prompt_cache_miss_tokens += usage.get("prompt_cache_miss_tokens") or 0
        self.llm_cost += cost
        self.llm_seconds += elapsed

    def record_llm_failure(self) -> None:
        self.llm_failures += 1

    def record_retry(self) -> None:
        self.llm_retries += 1

    def record_cache_hit(self) -> None:
        self.llm_cache_hits += 1

    def record_embed(self, tokens: int, cost: float = 0.0) -> None:
        self.embed_calls += 1
        self.embed_tokens += tokens
        self.embed_cost += cost

    def record_jev(self) -> None:
        """一笔 Jev 路由调用入账（M10）。token/成本暂不展开——路由按次计费，
        量级远低于 LLM（bench：约 1/20），账单行先记次数。"""
        self.jev_calls += 1

    def record_jev_degradation(self) -> None:
        """一次路由降级入账（M10）：Jev 故障 fail-open 走 LLM 原生路径。"""
        self.jev_degradations += 1

    def bill(self) -> str:
        """把账本渲染成人话账单（退出时由 __main__ 调用）。"""
        notes = []
        if self.llm_retries or self.llm_failures:
            notes.append(f"重试 {self.llm_retries} 次 / 失败 {self.llm_failures} 次")
        if self.llm_cache_hits:
            notes.append(f"缓存命中 {self.llm_cache_hits} 次")
        tail = f"（{'，'.join(notes)}）" if notes else ""

        lines = [
            "===== 本次会话账单 =====",
            f"LLM 调用   : {self.llm_calls} 次{tail}",
            f"  tokens   : 入 {self.tokens_in:,} / 出 {self.tokens_out:,}",
            f"  LLM 小计 : ¥{self.llm_cost:.4f}",
            f"Embedding  : {self.embed_calls} 次，{self.embed_tokens:,} tokens，¥{self.embed_cost:.4f}",
            f"合计       : ¥{self.llm_cost + self.embed_cost:.4f}",
        ]
        if self.llm_calls:
            lines.insert(2, f"  平均耗时 : {self.llm_seconds / self.llm_calls:.2f}s/次")
        prefix_total = self.prompt_cache_hit_tokens + self.prompt_cache_miss_tokens
        if prefix_total:
            rate = self.prompt_cache_hit_tokens / prefix_total
            lines.insert(3, f"  prefix   : 命中 {rate:.1%}（{self.prompt_cache_hit_tokens:,} / {prefix_total:,} tokens）")
        if self.jev_calls or self.jev_degradations:
            deg = f"（降级 {self.jev_degradations} 次走原生路径）" if self.jev_degradations else ""
            lines.append(f"Jev 路由   : {self.jev_calls} 次{deg}")
        return "\n".join(lines)


@dataclass
class Timing:
    """单次下游尝试的时延（R1）。非流式只有 elapsed；TTFT/decode 仅真流式。"""

    elapsed_ms: int | None = None
    ttft_ms: int | None = None
    decode_ms: int | None = None


@dataclass
class CallContext:
    """请求构成的估算读数（R1）：只存计数，不存正文/参数原文。

    components_chars 是字符数估算（分段定位成本热点），总 Prompt Token
    仍以供应商 usage 为准；measurement 字段把这个边界写死在数据里。
    """

    message_count: int = 0
    tool_count: int = 0
    serialized_bytes: int = 0
    components_chars: dict[str, int] = field(default_factory=dict)
    measurement: str = "estimated_chars_and_serialized_bytes"


@dataclass
class CallEntry:
    """一笔下游模型尝试的明细记录；重试逐尝试成笔（retry 标记），缓存命中
    另记 0 成本留痕笔（attempts=0，不进 verify 恒等式）。

    call_id 进程内唯一；attempts 是真实下游尝试次数——观测真源，来自
    RobustLLM 重试循环控制流（_inner.generate 每被调用一次），不取自 usage
    字段：即使 usage=None，请求尝试次数仍准确记 1；usage 是 LLM 自报用量
    （可能 None，失败或无响应体时不猜测）；outcome 为 ok|error。
    逐笔归因（Spec 4 2.1）：task_id/run_id 随执行链传递，重叠 Run 各归各的
    调用——快照差窗口的双记由逐笔真值取代。flags：retry/cache_hit/fallback；
    cost_class：confirmed（返回用量且有价目）/ estimated（有用量无价目，成本
    待估不冒充）/ missing（usage=None 不虚构）。

    R1 加法字段（全部有缺省，旧构造不受影响）：purpose/model 标明「谁发的、
    哪个模型」；timing 是本次尝试时延（不含前序重试的退避）；context 是
    请求构成的字符/字节估算；parent_call_id/step_ref/subtask_id 本期预留
    （子任务稳定身份随 R5 Durable Subtask 引入，先建字段不填假值）。
    """

    call_id: str
    operation: str
    attempts: int
    usage: dict | None
    outcome: str
    task_id: str = ""
    run_id: str = ""
    provider: str = ""
    flags: tuple[str, ...] = ()
    cost_class: str = ""
    cost: float = 0.0
    purpose: str = "other"
    model: str = ""
    parent_call_id: str | None = None
    step_ref: str | None = None
    subtask_id: str | None = None
    timing: Timing | None = None
    context: CallContext | None = None


class CallLedger:
    """明细账：与 UsageLedger 累计尺职责分离（累计尺只增不减，明细逐笔）。

    UsageLedger 答「总共花了多少」，CallLedger 答「每一笔花在哪」——
    call_id 是核验【唯一归属】的锚（查双计/漏记/虚构全靠它）。
    """

    def __init__(self) -> None:
        self._entries: list[CallEntry] = []
        self._seq = 0
        # 在飞未收尾调用的估算暂扣（Spec 4 2.3/分歧三）：token → (估算, task_id)
        self._inflight: dict[str, tuple[float, str]] = {}
        self._hold_seq = 0
        # ADR 123 观测旁路：逐笔读数回调（assemble 挂 obs.record_llm_entry）。
        # 只读回调，不改账本语义；抛异常一律吞掉——账本是真值源，观测是旁路。
        self.on_entry: Callable[[CallEntry], None] | None = None

    def begin_inflight(self, estimate: float) -> str:
        """发起付费调用前登记估算暂扣；收尾 end_inflight 回正（判定偏严可接受）。"""
        self._hold_seq += 1
        token = f"h{self._hold_seq:04d}"
        self._inflight[token] = (estimate, current_attribution()[0])
        return token

    def end_inflight(self, token: str) -> None:
        self._inflight.pop(token, None)

    def task_spend(self, task_id: str) -> float:
        """任务已记支出 = Σ 已落笔 + 在飞暂扣（逐笔真值；快照差降参考标注）。"""
        landed = sum(e.cost for e in self._entries if e.task_id == task_id)
        holds = sum(est for est, tid in self._inflight.values() if tid == task_id)
        return landed + holds

    def entries_for(self, task_id: str) -> list[CallEntry]:
        return [e for e in self._entries if e.task_id == task_id]

    def record(
        self,
        operation: str,
        attempts: int,
        usage: dict | None,
        outcome: str,
        call_id: str | None = None,
        *,
        task_id: str | None = None,
        run_id: str | None = None,
        provider: str = "",
        flags: tuple[str, ...] = (),
        cost_class: str = "",
        cost: float = 0.0,
        purpose: str | None = None,
        model: str = "",
        timing: Timing | None = None,
        context: CallContext | None = None,
    ) -> str:
        """落一笔，返回 call_id。production 自增；测试传固定 call_id 制造篡改场景。

        task_id/run_id 缺省取当前归因上下文（attribution）——网关不感知任务，
        归因由执行链在调用点注入（Spec 4 2.1）。purpose 缺省取当前调用用途
        上下文（call_purpose），同样由执行链注入（R1）。

        usage 有值时做一层副本规范化：补 reasoning_tokens=None 与
        source="provider"——供应商没返回细分字段就标缺失，绝不填 0 冒充
        「没有消耗」；usage=None 保持 None（失败/无响应体不猜测）。
        """
        if call_id is None:
            self._seq += 1
            call_id = f"c{self._seq:04d}"
        ctx_task, ctx_run, _ = current_attribution()
        if usage is not None:
            usage = dict(usage)
            usage.setdefault("reasoning_tokens", None)
            usage.setdefault("source", "provider")
        entry = CallEntry(
            call_id, operation, attempts, usage, outcome,
            task_id=ctx_task if task_id is None else task_id,
            run_id=ctx_run if run_id is None else run_id,
            provider=provider or operation,
            flags=flags, cost_class=cost_class, cost=cost,
            purpose=current_call_purpose() if purpose is None else purpose,
            model=model, timing=timing, context=context,
        )
        self._entries.append(entry)
        if self.on_entry is not None:
            # 观测旁路故障不许影响记账/调用（ADR 123）
            with suppress(Exception):
                self.on_entry(entry)
        return call_id

    @property
    def entries(self) -> list[CallEntry]:
        return list(self._entries)


@dataclass
class CallVerification:
    """明细账 vs 累计尺 vs 唯一归属的交叉核验结果。"""

    ledger_attempts: int         # 明细账 attempt 合计
    expected_attempts: int       # 累计尺推算的总 attempt 数（calls+retries+failures）
    ledger_matches_total: bool
    duplicates: list[str]        # 同一 call_id 重复入账
    ok: bool


def verify_calls(call_ledger: CallLedger, usage: UsageLedger) -> CallVerification:
    """交叉核验：明细账 attempt 合计须等于累计尺推算值，且 call_id 无重复。

    恒等式依据：一次逻辑调用要么成功（1 次落地 attempt + 其重试）要么最终失败
    （重试耗尽），每一次 attempt 恰好落入 calls / retries / failures 三者之一——
    故 总 attempt = llm_calls + llm_retries + llm_failures。这是「内部一致性」，
    只能查出账本内部漏写；「与外部观测不一致」的漏记/虚构靠测试替身的
    matches_observation 兜住（见 ADR 108 档 A）。
    """
    entries = call_ledger.entries
    ledger_attempts = sum(e.attempts for e in entries)
    expected = usage.llm_calls + usage.llm_retries + usage.llm_failures
    seen: dict[str, int] = {}
    for e in entries:
        seen[e.call_id] = seen.get(e.call_id, 0) + 1
    duplicates = [cid for cid, n in seen.items() if n > 1]
    ok = ledger_attempts == expected and not duplicates
    return CallVerification(
        ledger_attempts=ledger_attempts,
        expected_attempts=expected,
        ledger_matches_total=ledger_attempts == expected,
        duplicates=duplicates,
        ok=ok,
    )
