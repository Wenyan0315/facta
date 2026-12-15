"""Run Store：内存版任务状态机 + 事件序列（S2b）。

支撑「Run 三接口分离」：任务状态不依赖单次 HTTP 请求的生命周期——
浏览器断开，后台 Run 继续跑，事件落在这里，等重连后按 seq 重放。

课程术语（Run/Step/Attempt 三层执行模型）：
    Run     一次任务，对应 run_id（本模块显式建模的对象）
    Step    一轮「决策→工具→观察」循环（run_turn 内部的 for 轮）
    Attempt 一次模型调用的重试（网关 RobustLLM 内部，已由 M7.5 承载）
v1 只显式建模 Run；Step/Attempt 概念先落在注释里，等 checkpoint 需求
（长任务断点续跑）出现时再建实体——YAGNI。

不变量：一个 Run 只有一个终态（completed/failed/cancelled 三选一）。
事件 append-only（只增不改）——「模型可见即已记录」事件流思想的 v0，
S3 审计流事件化（素材库#8）在此继续长。

P1 追加两件基建（与 Run 状态机并列、互不依赖）：
    TaskBus 游标代号  续传游标带总线实例代号（gen:seq），跨代际断层不再漏件；
    ApprovalStore     审批项持久化原语——重启可恢复、按审批项 id 幂等裁决，
                      替代 Run.request_confirm 的内存单槽位（端点接线波迁移）。
"""

from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from facta import schema
from facta.core.atomic import atomic_write_json
from facta.paths import DATA_ROOT

if TYPE_CHECKING:   # 循环引用护栏：run_log import 本模块的 RunEvent
    from facta.server.run_log import RunLog

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "1"   # 事件协议版本护栏：未知 type/字段出现时，旧客户端忽略而非崩溃

# Run 状态机：三个活跃态 + 四个互斥终态
STATUS_PENDING = "pending"       # 已创建，后台线程尚未真正启动
STATUS_RUNNING = "running"       # 执行中
STATUS_WAITING = "waiting_approval"   # S4b：挂起等用户裁决 L2 确认（活跃态，非终态）
STATUS_COMPLETED = "completed"   # 正常终态
STATUS_FAILED = "failed"         # 模型挂/异常终态
STATUS_CANCELLED = "cancelled"   # 用户取消终态
STATUS_INTERRUPTED = "interrupted"   # M5：孤儿轮——服务被杀留下的未收尾轮次，从盘上重建时按此收口

_TERMINAL = {STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELLED, STATUS_INTERRUPTED}
# 准入口径：等待确认也算在跑——**同会话互斥条**如此（人在裁决，会话仍被占着）；
# 全局上限条则把 waiting_approval 排除在外（P1 审批挂起不占执行槽，见
# create_if_idle）；in_flight_count 的账单近似标注口径不动（归因正确性归 Spec 4）。
_IN_FLIGHT = {STATUS_PENDING, STATUS_RUNNING, STATUS_WAITING}


@dataclass
class RunEvent:
    """Run 内的一条已发生事实。seq 是它的位置键（排序/去重/重放）。

    run_id / schema_version 不属于事件本身——由 SSE 编码层从 Run 补充，
    让事件保持「内容 + 序号」的纯粹性（同一个事件对象可被多个协议消费）。
    """

    seq: int
    type: str
    data: dict = field(default_factory=dict)


@dataclass
class Run:
    """一次任务的运行状态：run_id + 状态机 + 事件序列 + 取消标志 + 订阅队列。

    title/preview 是任务视图的展示字段（人读的标签，不参与状态机）：
    title=创建时的用户消息截断，preview=最终回复截断（完成时回填）。
    reply_text 是 headless 的完整回复文本（ADR 081）——preview 截 300 字
    不够给外部自动化，二者并存：preview 喂任务视图，reply_text 喂同步端点。
    """

    run_id: str
    # S8a：这个 Run 属于哪段对话。session_id 是并发隔离的单位——「同一会话只能
    # 有一个在跑的 Run」（并发会互踩 session.messages），不同会话可并行。
    session_id: str = ""
    status: str = STATUS_PENDING
    title: str = ""
    preview: str = ""
    reply_text: str = ""   # ADR 081：完整最终回复（headless 同步端点原料）
    events: list[RunEvent] = field(default_factory=list)
    created_at: float = 0.0   # M5：落盘元快照的排序键（跨重启保「新的在前」）
    # 首屏进度行的「最近动作」（PRD prd-workbench-phase2 §3.1）：tool.started 时
    # 更新内存，随常规元快照顺带落盘；纯展示字段，不参与状态机。
    last_action: dict = field(default_factory=dict)   # {"tool": str, "at": float}
    cancel_requested: bool = False
    confirm_pending: bool = False   # S4b：是否正挂着一个待裁决的 L2 确认（confirm 端点判据）
    # ---- ADR 115（M1）：Task 归属 + steering 信箱 + per-Run 账单切片 ----
    task_id: str = ""        # 所属 Task；""= 未纳入任务（既有调用方逐字节不受影响）
    steer_pending: str = ""  # steering 信箱（累积式：两次纠偏都得进上下文，不互相覆盖）
    # ---- ADR 122：恢复租约（元快照的加法字段）----
    # 只回答「要不要恢复、用什么参数、已经试过几次」——不复制任何状态：
    # 消息/计划在底片，安全点在账本，裁决在 ApprovalStore。
    mode: str = "chat"            # 重建 agent 用（技能名或 chat）
    repo_root: str = ""           # 技能 mode 的目标仓
    resume_policy: str = "auto"   # auto | manual | off
    resume_attempt: int = 0       # 本 Run 是第几次自动恢复（0=用户直接发起）
    resumed_from: str = ""        # 本 Run 由哪个 Run 恢复而来
    resume_reason: str = ""       # 放弃自动恢复的原因（人能读的一句话）
    # 落盘版纠偏信箱：steer_pending 被 loop 检查点① drain 后它仍在，直到
    # 纠偏确实随底片落盘（confirm_steer）才清——进程一死，未 drain 的纠偏
    # 至少一次送达（ADR 122 §7；窄窗口允许重复一次，不允许丢）。
    _steer_lease: str = field(default="", repr=False)
    # ADR 125：Run 创建时的元快照格式版本（随元快照落盘；恢复起的新 Run 取
    # 当前版本，旧 Run 的盘上版本不被改写）。
    schema_version: int = field(default_factory=lambda: schema.RUN_VERSION)
    fuse_fired: bool = False   # 任务保险丝熔断标记（与用户取消区分开，_task_worker 判定读）
    usage: dict = field(default_factory=dict)   # per-Run 账单切片（UsageLedger 快照差，收尾时回填）
    usage_approx: bool = False   # 窗口内有并发 Run 在飞 → 归因为近似（显式标注，绝不静默串账）
    _subscribers: list = field(default_factory=list, repr=False)   # 广播模型（评审修复轮）：每连接独立队列——此前单队列，聊天页+任务页同时订阅同一 Run 时事件被随机分食（竞争消费）
    _seq: int = 0
    # ADR 124：确认等待改成条件变量谓词——不再 Event.wait(0.2) 轮询。
    # _confirm_decision 由 resolve_confirm 写入；取消由 request_cancel 置位并
    # notify_all。等待者只在「有裁决 / 已取消」时醒来。
    _confirm_cond: threading.Condition = field(default_factory=threading.Condition, repr=False)
    _confirm_decision: bool | None = field(default=None, repr=False)
    # ADR 124：审批流（_ApprovalFlow）的取消唤醒面——每个等待者一个 Event，
    # request_cancel 统一 set 后由等待者自行重读审批真值（不携带状态）。
    _confirm_waiters: set[threading.Event] = field(default_factory=set, repr=False)
    _confirm_waiters_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    # S6b 并行确认锁：单槽位（confirm_pending/_confirm_decision）在多 spawn
    # 并行时会被踩——两个子 agent 同时触发确认，第二个 clear event 把第一个
    # 的裁决通道冲掉。锁串行化裁决：同一时刻只处理一个确认，其余排队——
    # 语义正确（人一次只能看一个确认弹窗，确认本就该串行）。
    _confirm_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    # 059 事件写入锁：spawn 并行时各 worker 线程都会 emit（此前只有确认缝
    # 跨线程，059 起子 agent 的 sub.* 过程事件也常态跨线程）。_next_seq 是
    # `self._seq += 1` 非原子，并发下会重号（seq 是排序/去重/重放的位置键，
    # 重号=客户端可能漏读一条）。修共享收口点一次，不在调用侧各自加锁。
    # RLock：finish 在锁内串起「翻终态 → emit → 哨兵」需要重入 emit（059 原子性
    # 不变，只是终态序列整体纳入临界区）
    _emit_lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    # ADR 115 steering 信箱锁：「取出」与「置空」必须原子（ide_ctx 闭包锁同款
    # 理由），且与「投递」互斥——防止 append 与 take 交错丢件。独立于
    # _emit_lock：信箱不发事件，两把锁各管各的临界区。
    _steer_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    # ADR 115：本轮终局 Session 挂给 _task_worker 判定读（续跑要看 session.plan
    # ——session 是 _run_worker 的局部变量，不挂出来宿主循环拿不到）
    _final_session: Any = field(default=None, repr=False)
    # ADR 076 收官同步点：worker 的异步 settle 跑在 SSE 流 sentinel 收口
    # 之后，测试无法再靠「读完事件流」推断收官完成——等这个 Event。
    # 生产逻辑零参与（只 set 不 wait）。
    _settle_done: threading.Event = field(default_factory=threading.Event, repr=False)
    # M5 承诺件 a：Run 明细落盘缝（RunLog；None=不持久化，直造 Run 的单测同旧）
    _log: Any = field(default=None, repr=False)
    # M5 承诺件 b：事件外发缝（app 层注入总线转发）。守卫在 emit 收口点——
    # 回调失败不拖垮 run_turn；回调不得回发本 Run 事件（嵌套 emit 会撕破
    # 「seq 分配到广播」的原子序，RLock 能跑但语义不许）
    on_event: Callable[[Run, RunEvent], None] | None = field(default=None, repr=False)

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def emit(self, type: str, data: dict | None = None) -> None:
        """记录一条事件并广播给所有订阅者（append-only，seq 自增）。

        返回 None 而不是 RunEvent：emit 的一个主要用途是直接当 run_turn 的
        on_text/on_event 回调，而那两处要 Callable[..., None]——返回事件会让
        lambda 形式过不了类型检查。要读事件走 run.events。

        整体持锁（059）：seq 分配、events.append、广播三步必须原子——
        否则两个线程可能先各自拿到 seq 再乱序 append，重放段与实时流顺序打架。
        M5 起落盘与外发也在锁内（先落盘再广播，checkpoint 同款顺序——客户端
        看见的事实必然已在盘上），转发顺序与 seq 顺序一致。
        """
        event = RunEvent(seq=0, type=type, data=data or {})
        with self._emit_lock:
            event.seq = self._next_seq()
            self.events.append(event)
            if self._log is not None:
                self._log.append_event(self.run_id, event)
            for q in self._subscribers:
                q.put(event)
            if self.on_event is not None:
                try:
                    self.on_event(self, event)
                except Exception:   # 外发缝守卫在收口点（同 _emit_lock 理由）：转发失败不拖垮 run_turn
                    logger.warning("Run 事件转发失败（type=%s）", event.type, exc_info=True)

    def subscribe(self) -> queue.Queue:
        """新订阅者获得独立队列（广播模型）；断开时必须 unsubscribe 防泄漏。

        终态补发哨兵：Run 已结束时才连接的订阅者错过了已广播的 None——
        单队列时代靠积压天然送达，广播模型必须显式补（否则流永不收口，
        晚到的客户端死等心跳——TestClient 挂起事故的根因）。重放段已含
        run.completed 终态事件，补发哨兵后流可正常结束。
        """
        q: queue.Queue = queue.Queue()
        with self._emit_lock:
            self._subscribers.append(q)
            if self.status in _TERMINAL:
                q.put(None)   # 与 finish 的「翻终态→终态事件→哨兵」同锁排队：
                              # 要么排在整段之前（快照重放拿到终态事件），
                              # 要么排在整段之后（早期哨兵 + 快照已含终态事件）
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        """SSE 连接断开时退订（generator finally 调用）；不退则队列引用滞留。
        与广播同锁：否则 emit 的迭代可能踩到并发 remove（跳件/炸迭代）。"""
        with self._emit_lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def finish(self, status: str) -> None:
        """推进到终态并通知所有订阅者结束。只有一个终态——重复调用不覆盖。

        终态事件（run.completed/failed/cancelled）也进事件流：客户端靠它渲染
        最终结果，不能只靠「流断了」来推断成功还是失败。

        整段持 _emit_lock（RLock，emit 同锁可重入）：「翻终态 → 终态事件进队
        → 哨兵进队」必须对 subscribe 原子。否则 subscribe 落在翻状态与事件
        进队之间时，早期哨兵排到终态事件前面——重放段（快照）没它、实时段
        先见哨兵断流，run.completed 就丢了（CI 慢盘抓到的 flake：write_meta
        的磁盘 IO 把这个纳秒窗口拉成了毫秒级）。
        """
        if self.status not in _TERMINAL:
            with self._emit_lock:
                self.status = status
                if self._log is not None:
                    self._log.write_meta(self)   # M5：终版元快照先进盘（status/preview 就位）
                self.emit(f"run.{status}", {})   # 终态事件先进流（广播给全部订阅者）
                for q in list(self._subscribers):
                    q.put(None)            # 再 sentinel 结束流（只在首次终态推进时发一次）

    def request_cancel(self) -> bool:
        """请求取消：只在尚未终态时有效，终态后取消是无效操作。

        ADR 124：同时唤醒确认等待者——审批挂起不挡取消通道（旧行为靠
        0.2s 轮询取消标志；现在事件驱动，取消即时可见）。
        """
        if self.status in _TERMINAL:
            return False
        self.cancel_requested = True
        with self._confirm_cond:
            self._confirm_cond.notify_all()
        with self._confirm_waiters_lock:
            waiters = list(self._confirm_waiters)
        for wake in waiters:
            wake.set()
        return True

    def request_steer(self, text: str) -> bool:
        """steering 投递（ADR 115）：仅非终态生效；信箱累积而非覆盖。

        覆盖会静默丢掉用户前一条纠偏——两次改向都在下一次模型调用前进上下文。
        ADR 122：同时写进落盘租约（进程一死，未 drain 的纠偏还在）。
        """
        if self.status in _TERMINAL:
            return False
        text = text.strip()
        if not text:
            return False
        with self._steer_lock:
            self.steer_pending = f"{self.steer_pending}\n{text}" if self.steer_pending else text
            self._steer_lease = self.steer_pending
        if self._log is not None:
            self._log.write_meta(self)
        return True

    def take_steer(self) -> str | None:
        """清空并取出信箱（ADR 115）：「取出」与「置空」原子，空信箱给 None。"""
        with self._steer_lock:
            taken, self.steer_pending = self.steer_pending or None, ""
        return taken

    @property
    def steer_lease(self) -> str:
        """落盘版纠偏信箱（run_log 序列化用；take_steer 不清它）。"""
        return self._steer_lease

    def confirm_steer(self) -> None:
        """纠偏确已进底片（steer.applied → save 之后）：清租约并写回元快照。

        不清 steer_pending：那份已被 take_steer 取走；若还有新投递就留着等
        下一次检查点——清它等于把未读纠偏吞掉。
        """
        with self._steer_lock:
            self._steer_lease = ""
        if self._log is not None:
            self._log.write_meta(self)

    def request_confirm(self, tool: str, arguments: dict, kind: str = "") -> bool:
        """S4b L2 裁决挂起：worker 线程内调用，阻塞到用户落子或取消。

        状态翻转 running→waiting_approval→running；confirm.request /
        confirm.resolved 都进 append-only 事件流——断线重放时，request
        无对应 resolved 则前端重新弹窗（确认不随断线丢失）。
        等待中取消视为拒绝：确认挂起不挡取消通道。

        kind（ADR 118 §3）：确认的「语义类别」，进事件载荷供 UI 出文案。
        缺省空串 = 普通确认（run_command 动态停 / make_plan 人审）——既有
        调用方一字不改，前端对空 kind 零变化。write 档任务首写停传
        WRITE_AUTH_GUARD（"write-auth"），UI 据此明示「批准后本任务后续写
        免停」（117 观察 3：档位语义此前无载体，只能靠人记住）。
        """
        # S6b 并行确认锁：整个「挂起→等裁决→复位」临界区串行化。并行
        # spawn 的多个确认请求排队处理——单槽位不会被并发 clear/write 踩踏
        # （旧代码两个子 agent 同时确认时，第二个 clear 会把第一个的裁决
        # 通道冲掉）。wait 循环在锁内，第二个确认等第一个裁决完才进入。
        with self._confirm_lock:
            prev, self.status = self.status, STATUS_WAITING
            with self._confirm_cond:
                self.confirm_pending = True
                self._confirm_decision = None
            self.emit("confirm.request", {"tool": tool, "arguments": arguments, "kind": kind})
            # ADR 124：条件变量谓词等待（不再 0.2s 轮询）。resolve_confirm /
            # request_cancel 都会 notify；裁决若发生在 wait 之前，谓词直接为真。
            with self._confirm_cond:
                self._confirm_cond.wait_for(
                    lambda: self._confirm_decision is not None or self.cancel_requested
                )
                approved = bool(self._confirm_decision)
            self.confirm_pending = False
            self.status = prev
            self.emit("confirm.resolved", {"tool": tool, "approved": approved})
            return approved

    def add_confirm_waiter(self, wake: threading.Event) -> None:
        """登记审批流等待者（ADR 124）：取消时统一唤醒，等待者自行重读真值。"""
        with self._confirm_waiters_lock:
            self._confirm_waiters.add(wake)

    def remove_confirm_waiter(self, wake: threading.Event) -> None:
        with self._confirm_waiters_lock:
            self._confirm_waiters.discard(wake)

    def resolve_confirm(self, approved: bool) -> bool:
        """用户裁决落子（confirm 端点调用）；无 pending 确认时返回 False。"""
        with self._confirm_cond:
            if not self.confirm_pending:
                return False
            self._confirm_decision = approved
            self._confirm_cond.notify_all()
        return True


class RunStore:
    """内存版多 Run 容器（教学版）。

    升级触发信号：>1 进程/多实例部署时换 Redis/DB（课件 Run Store 段的
    「先内存打通事件协议，再换底层」）。

    M5 承诺件 a：`log` 挂上 RunLog 后，创建/emit/finish 逐事件落盘，
    get/list_runs 从盘上重建只读 Run（重启后下钻照旧可用）；`on_run_event`
    是事件外发缝（app 层注入任务总线转发）。两者都可不挂（单测同旧）。
    """

    def __init__(
        self,
        max_in_flight: int = 1,
        log: RunLog | None = None,
        on_run_event: Callable[[Run, RunEvent], None] | None = None,
    ) -> None:
        # S8a：并发上限。默认 1 = S2b 起的老语义（全进程只跑一个 Run），
        # 直接构造 RunStore() 的调用方行为不变；服务端从
        # FACTA_MAX_CONCURRENT_RUNS 注入更大的值以支持「长任务期间另开会话聊」。
        self._runs: dict[str, Run] = {}
        self._max_in_flight = max(1, int(max_in_flight))
        self._lock = threading.Lock()   # 保护 _runs 与「准入」检查+创建的原子性
        self.log = log
        self.on_run_event = on_run_event

    @property
    def max_in_flight(self) -> int:
        """全局并发上限的语义（P1 补注）：数的是「真在跑」的 Run——审批挂起
        （waiting_approval）不占槽（create_if_idle 全局上限条），同会话互斥条
        仍把挂起算「会话在忙」。"""
        return self._max_in_flight

    def _adopt(self, run: Run) -> Run:
        """新建 Run 挂缝（M5）：落盘/外发两缝就位 + 元快照初版落盘。

        在 _runs 注册之后、_lock 之外做——写盘不该占着准入锁。
        """
        run.created_at = run.created_at or time.time()
        run._log = self.log
        run.on_event = self.on_run_event
        if self.log is not None:
            self.log.write_meta(run)
        return run

    def create(self, title: str = "", session_id: str = "") -> Run:
        """无条件创建（不走准入检查）——诊断/测试用的后门。"""
        run = Run(run_id=uuid.uuid4().hex, session_id=session_id, title=title)
        with self._lock:
            self._runs[run.run_id] = run
        return self._adopt(run)

    def create_if_idle(
        self,
        session_id: str,
        title: str = "",
        *,
        task_id: str = "",
        mode: str = "chat",
        repo_root: str = "",
        resume_policy: str = "auto",
        resumed_from: str = "",
        resume_attempt: int = 0,
    ) -> Run | str:
        """原子地「准入通过才创建」——检查与创建不可分割。

        准入两条（S8a 起单锁口径从「全进程一把」收窄到「一段对话一把」）：
          1. 同一会话已有 in-flight → 拒。真正的正确性约束：session.messages
             是共享可变列表，两个 Run 并发 append 会互相踩（工具历史/滚动摘要
             都会错位）。
          2. 全局 in-flight 数达上限 → 拒。资源约束：每个 Run 一个线程 + 一条
             模型长连接，无上限会让「开 20 个标签页」变成 20 路并发。

        返回 Run = 成功；返回 str = 被拒原因（调用方直接当 409 的 detail）。
        不用 None：那会丢掉「该会话在忙」vs「全局满了」的区分，而前端要按
        原因显示不同文案（前者提示切会话，后者只能等）。

        ADR 122：归属/恢复参数在**首次 write_meta 之前**一次落齐——若恰在
        Run 创建后、补 task_id 前崩溃，盘上元快照的 task_id 会是空串，恢复器
        会把任务 Run 误判成聊天 Run。缺省值保持既有调用方语义不变。
        """
        with self._lock:
            in_flight = [r for r in self._runs.values() if r.status in _IN_FLIGHT]
            if any(r.session_id == session_id for r in in_flight):
                return "该会话已有任务在运行，请稍候再发"
            # P1（spec 2.4）全局上限条：waiting_approval 不计入——审批挂起是
            # 「人在裁决」不是「在跑」，压着上限会让一个弹窗卡死全进程的准入。
            # 同会话互斥条（上一行）不动；in_flight_count（账单近似）口径不动。
            busy = [r for r in in_flight if r.status != STATUS_WAITING]
            if len(busy) >= self._max_in_flight:
                return f"并发任务已达上限（{self._max_in_flight}），请等待其中一个完成"
            run = Run(
                run_id=uuid.uuid4().hex,
                session_id=session_id,
                title=title,
                task_id=task_id,
                mode=mode,
                repo_root=repo_root,
                resume_policy=resume_policy,
                resumed_from=resumed_from,
                resume_attempt=resume_attempt,
            )
            self._runs[run.run_id] = run
        return self._adopt(run)

    def list_runs(self, session_id: str | None = None) -> list[Run]:
        """Run 清单，新的在前（任务视图原料）；给 session_id 则只列该会话的。

        dict 保插入序 = 创建序。M5 起合并盘上元快照（内存缺的 = 重启前的
        Run）：内存段（全部晚于本进程启动）在前、盘上段按 created_at 降序
        在后，跨重启仍保「新的在前」。列清单只读元快照不读事件。
        """
        with self._lock:
            runs = list(self._runs.values())[::-1]
        seen = {r.run_id for r in runs}
        if self.log is not None:
            disk = [m for m in self.log.list_metas() if m.get("run_id") not in seen]
            disk.sort(key=lambda m: m.get("created_at", 0.0), reverse=True)
            runs.extend(self._from_disk(meta, []) for meta in disk)
        if session_id is not None:
            runs = [r for r in runs if r.session_id == session_id]
        return runs

    def get(self, run_id: str) -> Run | None:
        """先问内存，再问盘（M5：重启后下钻照旧可用；盘上重建的 Run 只读回放）。"""
        with self._lock:
            run = self._runs.get(run_id)
        if run is not None or self.log is None:
            return run
        loaded = self.log.load(run_id)
        if loaded is None:
            return None
        meta, events = loaded
        run = self._from_disk(meta, events)
        with self._lock:
            self._runs[run.run_id] = run   # 缓存：同一 Run 的多次下钻/订阅不再读盘
        return run

    def _from_disk(self, meta: dict, events: list[RunEvent]) -> Run:
        """元快照 + 事件序列 → 只读 Run（M5）。

        非终态元快照 = 服务被杀留下的孤儿轮：按 interrupted 收口（终态之一，
        不占准入槽、SSE 正常收口）——「还在跑」是假话，「失败」也不对。
        """
        status = meta.get("status", "")
        if status not in _TERMINAL:
            status = STATUS_INTERRUPTED
        run = Run(
            run_id=str(meta.get("run_id", "")),
            session_id=str(meta.get("session_id", "")),
            status=status,
            title=str(meta.get("title", "")),
            preview=str(meta.get("preview", "")),
            reply_text=str(meta.get("reply_text", "")),
            events=events,
            created_at=float(meta.get("created_at", 0.0)),
        )
        # 旧元快照没有 last_action：缺省 {}，前端据此不渲染最近动作，不猜。
        raw_action = meta.get("last_action")
        run.last_action = raw_action if isinstance(raw_action, dict) else {}
        run.task_id = str(meta.get("task_id", ""))
        # ADR 125：盘上版本随对象走（读侧已在 RunLog 校验；这里只复原钉住的版本）
        version = meta.get(schema.FIELD)
        if isinstance(version, int) and not isinstance(version, bool):
            run.schema_version = version
        # ADR 122：恢复租约复原（重建 agent 的参数、恢复次数、来源、放弃原因）
        run.mode = str(meta.get("mode") or "chat")
        run.repo_root = str(meta.get("repo_root") or "")
        run._steer_lease = str(meta.get("steer_pending") or "")
        raw_resume = meta.get("resume")
        resume: dict = raw_resume if isinstance(raw_resume, dict) else {}
        run.resume_policy = str(resume.get("policy") or "manual")
        try:
            run.resume_attempt = int(resume.get("attempt", 0) or 0)
        except (TypeError, ValueError):
            run.resume_attempt = 0
        run.resumed_from = str(resume.get("from") or "")
        run.resume_reason = str(resume.get("reason") or "")
        run._seq = events[-1].seq if events else 0
        return run

    def active_run(self, session_id: str | None = None) -> Run | None:
        """当前 in-flight 的 Run（供诊断/测试）；给 session_id 则限该会话。

        S8a 后「当前唯一」只在会话内成立（create_if_idle 原子保证），
        全局可同时有 max_in_flight 个。
        """
        with self._lock:
            for run in self._runs.values():
                if run.status not in _IN_FLIGHT:
                    continue
                if session_id is None or run.session_id == session_id:
                    return run
            return None

    def in_flight_count(self) -> int:
        """当前 in-flight 数（ADR 115 §4）：per-Run 账单归因的并发标注判据
        ——快照窗口内 >1 就标 usage_approx（不假装精确、不禁并发）。"""
        with self._lock:
            return sum(1 for r in self._runs.values() if r.status in _IN_FLIGHT)


class TaskBus:
    """任务级事件总线（M5 承诺件 b）：全局 seq + 环形缓冲的推送/续传面。

    与 Run 的事件流同款广播模型（每订阅者独立队列、unsubscribe 防泄漏），
    多两件：全局 seq + 环形缓冲供 Last-Event-ID 断线续传（since()）；不设
    终态（任务面是常驻流，心跳保活、客户端自行断开）。载荷复用 RunEvent
    ——「同一个事件对象可被多个协议消费」，SSE 编码层零改动。

    ponytail: 缓冲定长 500——断层（缓冲挤掉缺件）就发全量快照自愈（快照
    载荷本身是全量状态，幂等重放可容忍重复）；升级路径＝断层也要增量续传
    时再上落盘事件日志，触发信号＝实测出现「快照自愈抖动」投诉。

    P1 游标代号：seq 只在单个总线实例内单调——服务重启后新总线 seq 从 1
    重来，旧游标只带数字会被误判「已追平」（增量空、无快照 = 心跳干等，
    即复现的 SSE 跨代际断层 bug）。游标因此带实例代号 gen（gen:seq），
    跨代际或无法验真一律快照自愈。
    """

    def __init__(self, maxlen: int = 500) -> None:
        self._buf: deque[RunEvent] = deque(maxlen=maxlen)
        self._subs: list[queue.Queue] = []
        self._seq = 0
        self._lock = threading.Lock()
        # 实例代号（P1）：8 位 hex 短码足够——只需区分总线实例（服务每次
        # 启动建一个新总线），不追求全局唯一到防碰撞级。
        self.gen = uuid.uuid4().hex[:8]

    @property
    def seq(self) -> int:
        """当前全局 seq（SSE 端点的续传哨兵）。"""
        with self._lock:
            return self._seq

    def cursor(self) -> str:
        """当前续传游标（gen:seq）——客户端 Last-Event-ID 回传的就是它。"""
        with self._lock:
            return f"{self.gen}:{self._seq}"

    def event_id(self, seq: int) -> str:
        """事件帧 id（gen:seq，与 cursor() 同构）：app 层拼 SSE 帧 id 用，
        客户端断线回传即游标（不改 RunEvent 结构，id 由调用方拼）。"""
        return f"{self.gen}:{seq}"

    def emit(self, type: str, data: dict | None = None) -> None:
        """广播一条任务面事件（append-only；载荷=全量状态，幂等可重放）。"""
        event = RunEvent(seq=0, type=type, data=data or {})
        with self._lock:
            self._seq += 1
            event.seq = self._seq
            self._buf.append(event)
            for q in self._subs:
                q.put(event)

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def since(self, cursor: str | int | None) -> list[RunEvent] | None:
        """续传段：本代游标（gen:seq）且缓冲完整覆盖 → 只补缺的事件；否则 None。

        None = 续传不可信 → 调用方发全量快照自愈（快照载荷幂等，宁可重放
        全量，不可漏件）。四种 None：跨代际（gen 不匹配——服务重启后旧 seq
        已无意义）、seq 超前（> 当前 seq，游标来自别处）、断层（缺件已被
        环形缓冲挤掉）、旧 int 游标/None/无法解析的串（无 gen 佐证，不能
        证明同代——「旧游标 300 连上重启后总线只收心跳」的 bug 正是它）。
        gen 匹配时 seq 语义与旧 int 版一致（补齐/去重口径不变）。
        """
        with self._lock:
            seq = self._cursor_seq(cursor)
            if seq is None or seq > self._seq:
                return None   # 不可解析 / 超前：快照自愈
            if not self._buf:
                return [] if seq == self._seq else None
            if seq + 1 < self._buf[0].seq:
                return None   # 缺件已被环形缓冲挤掉
            return [ev for ev in self._buf if ev.seq > seq]

    def _cursor_seq(self, cursor: str | int | None) -> int | None:
        """游标 → 本代 seq；非「本代 gen:seq」形态一律 None（快照判据收口点）。"""
        if not isinstance(cursor, str):
            return None   # 旧 int 游标 / None：无 gen 佐证
        gen, sep, rest = cursor.partition(":")
        if not sep or gen != self.gen:
            return None
        try:
            seq = int(rest)
        except ValueError:
            return None
        return seq if seq >= 0 else None


# ---- P1：审批持久化原语（ApprovalStore）----
# 存在意义：Run 的确认单槽位（request_confirm/_confirm_cond）是内存态，服务
# 重启全丢、重复裁决可能落到该 Run 的下一项审批。审批项落成可寻址的持久记录
# 后：重启可恢复（pending 清单照常弹窗）、裁决按审批项 id 幂等、编辑走版本链
# 重新审。Run.request_confirm 现有行为不动——端点接线波迁到本仓，本波只加不破。

# 审批项状态机：
#   pending →（裁决）approved/rejected →（执行回填）留结果
#   pending →（编辑）superseded（让位新版本，此后不再受理裁决）
#   approved/rejected → unknown_result（执行结果不明，防「以为没跑而重复执行」）
APPROVAL_PENDING = "pending"
APPROVAL_APPROVED = "approved"
APPROVAL_REJECTED = "rejected"
APPROVAL_SUPERSEDED = "superseded"
APPROVAL_UNKNOWN = "unknown_result"

# ADR 124：审批等待的可选超时（秒）。缺省 0 = 关闭——不写 deadline，等待
# 语义与今天逐字节一致；只有显式 >0 才启用新的「到点自动拒绝」语义。
APPROVAL_TIMEOUT_ENV = "FACTA_APPROVAL_TIMEOUT_S"

DECIDED_BY_USER = "user"
DECIDED_BY_TIMEOUT = "timeout"


def approval_timeout_s() -> float:
    """读审批超时开关：0/未设置/非法值一律关闭（保守，默认行为不变）。"""
    raw = os.environ.get(APPROVAL_TIMEOUT_ENV, "").strip()
    if not raw:
        return 0.0
    try:
        value = float(raw)
    except ValueError:
        logger.warning("审批超时开关非法（%s=%r），按关闭处理", APPROVAL_TIMEOUT_ENV, raw)
        return 0.0
    return value if value > 0 else 0.0


def approval_deadline(now: float | None = None) -> float:
    """新审批项的 deadline（epoch 秒）；开关关闭时 0。"""
    timeout = approval_timeout_s()
    return (now if now is not None else time.time()) + timeout if timeout > 0 else 0.0


class _ApprovalHub:
    """同一审批档路径共享的变更唤醒面（ADR 124）。

    等待者注册自己的 Event；任何落盘变更 set 所有 Event，等待者醒来后**重读
    审批真值**——通知不携带状态，避免第二份真值。按路径共享是为了让同档的
    多个 ApprovalStore 实例（测试/晚绑定）也能互相唤醒；跨进程不广播，沿用
    「单进程本地盘」前提。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._wakers: set[threading.Event] = set()

    def subscribe(self, wake: threading.Event) -> None:
        with self._lock:
            self._wakers.add(wake)

    def unsubscribe(self, wake: threading.Event) -> None:
        with self._lock:
            self._wakers.discard(wake)

    def notify(self) -> None:
        with self._lock:
            wakers = list(self._wakers)
        for wake in wakers:
            wake.set()


_APPROVAL_HUBS: dict[str, _ApprovalHub] = {}
_APPROVAL_HUBS_GUARD = threading.Lock()


def _approval_hub(path: Path) -> _ApprovalHub:
    key = str(path.resolve())
    with _APPROVAL_HUBS_GUARD:
        hub = _APPROVAL_HUBS.get(key)
        if hub is None:
            hub = _APPROVAL_HUBS[key] = _ApprovalHub()
        return hub


def _now_iso() -> str:
    """审批时刻（ISO 串落盘字段）；naive 本地时间与会话时间戳同口径。"""
    return datetime.now().isoformat(timespec="seconds")


@dataclass
class ApprovalItem:
    """一项操作审批（持久化记录，独立于 Run 类）。

    版本链（supersedes/superseded_by）：编辑 = 旧项 superseded 留档 + 新项
    pending 重新走审——历史可追溯，「改了参数偷偷批」在结构上不可能。
    """

    id: str                      # uuid4
    task_id: str                 # 可空（聊天 Run 无任务）
    run_id: str
    tool: str
    arguments: dict              # 操作参数（结构化）
    target: str                  # 操作目标（如文件路径/资源标识），可空
    status: str                  # pending | approved | rejected | superseded | unknown_result
    approved: bool | None = None   # 裁决结果（superseded 恒 None——编辑不落裁决）
    result: str = ""             # 执行结果回填（可恢复查询）
    candidate: str = ""          # 执行时的候选指纹（P0-3：恢复回填证据须带原候选）
    executed: bool = False       # 是否已执行（match_decided 的幂等判据）
    created_at: str = ""         # ISO 时间
    decided_at: str = ""
    supersedes: str = ""         # 版本链：本项取代了谁
    superseded_by: str = ""      # 被谁取代
    # ADR 122：可寻址关联（heal 要知道「这条调用卡在哪项审批上」；聊天 Run
    # 的未决项也按会话复用，不重复弹窗）。旧档缺这两字段 → 空串，语义不变。
    session_id: str = ""
    tool_call_id: str = ""
    # ADR 124：持久化等待计时。deadline_at 是 epoch 秒（0=无超时，默认关）；
    # decided_by 记录裁决来源（""=旧档/未决，user=人，timeout=计时器）——
    # 裁决真值仍是 status/approved，这两个字段只回答「等到何时、谁落的子」。
    deadline_at: float = 0.0
    decided_by: str = ""


class ApprovalStore:
    """持久化审批仓：单一 JSON 快照 + 线程锁，读写即存盘，重启存活。

    路径默认值经 facta.paths 数据目录拼装（paths.py 惯例：只被一个模块用的
    路径留在消费者本地）；__init__ 参数可注入 tmp_path 做测试隔离。每次变更
    整档原子写回（个人规模够用；ponytail：写放大成瓶颈再换逐项文件，触发
    信号＝审批项上千且写延迟可感）。读档损坏保守重建空档 + 告警不炸启动，
    瞬时 IO 故障照常上抛——重建空档只对「内容坏了」，不吞磁盘故障再覆盖真档。
    """

    def __init__(self, path: Path = DATA_ROOT / "approvals.json") -> None:
        self.path = path
        self._lock = threading.Lock()   # 「读-改-写」整段原子；无内存缓存，锁只护文件档
        self._hub = _approval_hub(path)   # ADR 124：同档共享的变更唤醒面

    def subscribe(self, wake: threading.Event) -> None:
        """登记落盘变更唤醒（ADR 124）；醒来后由调用方重读审批真值。"""
        self._hub.subscribe(wake)

    def unsubscribe(self, wake: threading.Event) -> None:
        self._hub.unsubscribe(wake)

    def _load(self) -> dict[str, ApprovalItem]:
        """读档 → {id: 项}。缺失=新档（空）；损坏=保守重建空档 + 告警。

        ADR 125：版本不认识**不走**「损坏→空档」那条路——重建空档等于把审批
        历史静默丢掉，且写操作会绕过既有裁决。版本拒绝照常上抛，消息即恢复
        指引（审批档是单一档案，没有「跳过一条」的粒度）。
        """
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            schema.check(
                raw, kind="审批档", path=self.path, current=schema.APPROVAL_VERSION
            )
            return {it.id: it for it in (ApprovalItem(**r) for r in raw["items"])}
        except FileNotFoundError:
            return {}
        except (ValueError, TypeError, KeyError):
            logger.warning("审批档损坏，保守重建空档（path=%s）", self.path, exc_info=True)
            return {}

    def _save(self, items: dict[str, ApprovalItem]) -> None:
        """整档原子写回（tmp + os.replace，TaskStore.save 同款防半截 JSON）。

        写失败照常上抛：裁决没落盘却返回成功才是丢数据。
        ADR 124：落盘成功后唤醒等待者——先落盘再通知，与「客户端看见的事实
        必然已在盘上」同款顺序。
        ADR 125：整档写当前版本号（旧档无该字段 → 读侧按 v1，写一次即回填）。
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, {
            schema.FIELD: schema.APPROVAL_VERSION,
            "items": [asdict(it) for it in items.values()],
        })
        self._hub.notify()

    def create(
        self,
        task_id: str,
        run_id: str,
        tool: str,
        arguments: dict,
        target: str = "",
        session_id: str = "",
        tool_call_id: str = "",
        deadline_at: float | None = None,
    ) -> ApprovalItem:
        """新建待审项并即存盘（读写即存盘 = 重启存活的全部机制）。

        session_id / tool_call_id 是 ADR 122 的可寻址关联：前者让聊天 Run 的
        未决项按会话复用（恢复后不重复弹窗），后者让账本审批索引能指回本项。
        deadline_at 是 ADR 124 的持久化等待计时：None = 按开关现算（默认关
        为 0），显式传值（含 0）则原样采用。
        """
        item = ApprovalItem(
            id=uuid.uuid4().hex,
            task_id=task_id,
            run_id=run_id,
            tool=tool,
            arguments=arguments,
            target=target,
            status=APPROVAL_PENDING,
            created_at=_now_iso(),
            session_id=session_id,
            tool_call_id=tool_call_id,
            deadline_at=approval_deadline() if deadline_at is None else deadline_at,
        )
        with self._lock:
            items = self._load()
            items[item.id] = item
            self._save(items)
        return item

    def get(self, approval_id: str) -> ApprovalItem | None:
        with self._lock:
            return self._load().get(approval_id)

    def pending_for(
        self, run_id: str = "", task_id: str = "", session_id: str = ""
    ) -> list[ApprovalItem]:
        """待审清单（创建序）：给 run_id/task_id/session_id 则按归属过滤，空串=不过滤。

        列表而非单槽位：一个 Run 可以同时挂着多项审批（并行 spawn 各自确认）。
        ADR 122：session_id 过滤让聊天 Run 的未决项在恢复后按原项复用。
        """
        with self._lock:
            return [
                it for it in self._load().values()
                if it.status == APPROVAL_PENDING
                and (not run_id or it.run_id == run_id)
                and (not task_id or it.task_id == task_id)
                and (not session_id or it.session_id == session_id)
            ]

    def all(self) -> list[ApprovalItem]:
        with self._lock:
            return list(self._load().values())

    def ensure_deadline(self, approval_id: str, deadline_at: float) -> ApprovalItem | None:
        """给「开关开启前创建的 pending 项」补 deadline（ADR 124）。

        只补空 deadline，不改已有值——重启后复用的 pending 项必须沿用原到期
        时刻，不能因为重新挂上等待就顺延。非 pending / 不存在 → 原样返回。
        """
        if deadline_at <= 0:
            return self.get(approval_id)
        with self._lock:
            items = self._load()
            item = items.get(approval_id)
            if item is None or item.status != APPROVAL_PENDING or item.deadline_at > 0:
                return item
            item.deadline_at = deadline_at
            self._save(items)
            return item

    def expire(self, approval_id: str) -> tuple[ApprovalItem | None, bool]:
        """审批超时收口（ADR 124）：pending → rejected，按拒绝语义继续。

        只动 pending：已决/已编辑/结果未知一律幂等不动——计时器不能覆盖人的
        裁决。返回 (项, 是否本次真的落子)；落子即 atomic 写盘 + 唤醒等待者。
        """
        with self._lock:
            items = self._load()
            item = items.get(approval_id)
            if item is None or item.status != APPROVAL_PENDING:
                return item, False
            item.status = APPROVAL_REJECTED
            item.approved = False
            item.decided_at = _now_iso()
            item.decided_by = DECIDED_BY_TIMEOUT
            self._save(items)
            return item, True

    def decide(
        self,
        approval_id: str,
        approved: bool,
        arguments: dict | None = None,
        target: str | None = None,
    ) -> tuple[ApprovalItem | None, str]:
        """裁决一项审批（按审批项 id 幂等）。返回 (项, 提示语)。

        (None, 拒绝语) = 请求被拒，调用方不得执行任何操作；(项, "") = 裁决落定。
        幂等三防线（修「重复裁决落到该 Run 下一项审批」的 bug——裁决永远只认
        审批项 id，不认「Run 当前挂着的那项」）：
          - 已决同参 → 原样返回原裁决（状态/执行标记一律不动，不重复执行）；
          - 已决异参 → 明确拒绝（不许借重放偷换参数「追认」）；
          - 编辑 pending → 不落裁决：supersede 出新版本重新走审。
        arguments/target 为 None = 请求未带（沿用原值）；带了且不同 = 编辑。
        ADR 124：pending 项若已过 deadline，裁决入口也按超时拒绝收口——不能
        因为停机期间没人挂等待，就让迟到的批准把过期项「复活」。
        """
        with self._lock:
            items = self._load()
            item = items.get(approval_id)
            if item is None:
                return None, "审批项不存在"
            if item.status == APPROVAL_SUPERSEDED:
                return None, "已被新版本取代"
            if item.status == APPROVAL_PENDING and item.deadline_at > 0 and time.time() >= item.deadline_at:
                item.status = APPROVAL_REJECTED
                item.approved = False
                item.decided_at = _now_iso()
                item.decided_by = DECIDED_BY_TIMEOUT
                self._save(items)
                return item, "审批已超时，按拒绝处理"
            if item.status != APPROVAL_PENDING:
                # 已决（approved/rejected；unknown_result 也是「已裁决、仅结果
                # 不明」）：按参数/目标一致性分流幂等返回 / 明确拒绝
                same = (arguments is None or arguments == item.arguments) and (
                    target is None or target == item.target
                )
                if same:
                    verdict = "批准" if item.approved else "拒绝"
                    return item, f"重复请求，返回原裁决：{verdict}"
                return None, "参数或目标与已决审批不一致，已明确拒绝"
            edited = (arguments is not None and arguments != item.arguments) or (
                target is not None and target != item.target
            )
            if not edited:
                item.approved = approved
                item.status = APPROVAL_APPROVED if approved else APPROVAL_REJECTED
                item.decided_at = _now_iso()
                item.decided_by = DECIDED_BY_USER
                self._save(items)
                return item, ""
            # 编辑不落裁决：旧项留档 superseded，新项 pending 重新走审（版本链可追溯）
            # ADR 124：新版本继承原 deadline（编辑不顺延等待）；同时带上 ADR 122
            # 的可寻址关联，避免编辑后审批项失去会话/调用归属。
            new = ApprovalItem(
                id=uuid.uuid4().hex,
                task_id=item.task_id,
                run_id=item.run_id,
                tool=item.tool,
                arguments=item.arguments if arguments is None else arguments,
                target=item.target if target is None else target,
                status=APPROVAL_PENDING,
                created_at=_now_iso(),
                supersedes=item.id,
                session_id=item.session_id,
                tool_call_id=item.tool_call_id,
                deadline_at=item.deadline_at,
            )
            item.status = APPROVAL_SUPERSEDED
            item.superseded_by = new.id
            items[new.id] = new
            self._save(items)
            return new, "参数/目标已编辑，生成新的待审版本"

    def match_decided(
        self, task_id: str, tool: str, arguments: dict, target: str = ""
    ) -> ApprovalItem | None:
        """找「同任务同工具同参同目标、已裁决且已执行」的项——调用方据此自动
        套用原裁决与原结果（重放裁决不重复弹窗、不重复执行）。

        未决/未执行/结果未知（unknown_result）一律不命中：宁可重新走审，
        不可冒重复执行的险。多项命中取最新的（同参重审后再执行过，最近的
        裁决才是现行的）。
        """
        with self._lock:
            items = list(self._load().values())
        for it in reversed(items):
            if (
                it.task_id == task_id
                and it.tool == tool
                and it.arguments == arguments
                and it.target == target
                and it.status in (APPROVAL_APPROVED, APPROVAL_REJECTED)
                and it.executed
            ):
                return it
        return None

    def record_result(self, approval_id: str, result: str, candidate: str = "") -> bool:
        """执行结果回填 + 置 executed（match_decided 的幂等判据）；无此项 → False。

        candidate = 执行时的候选指纹（P0-3）：恢复回填验证证据必须带原执行候选，
        不能拿恢复时的现状冒充。空串 = 调用方无候选概念（聊天端/测试）。
        """
        with self._lock:
            items = self._load()
            item = items.get(approval_id)
            if item is None:
                return False
            item.result = result
            item.candidate = candidate
            item.executed = True
            self._save(items)
            return True

    def find(
        self,
        task_id: str,
        tool: str,
        arguments: dict,
        target: str = "",
        statuses: tuple[str, ...] = (),
    ) -> ApprovalItem | None:
        """按（任务, 工具, 参数, 目标）找最新一项（可限定状态集）。

        P0-3 恢复判定用：最新一项若是同参新操作（pending/rejected/unknown），
        旧已执行结果不得回填——参数指纹分不清「同一操作」与「同参新操作」，
        由持久项的新旧次序裁定。
        """
        with self._lock:
            items = list(self._load().values())
        for it in reversed(items):
            if (
                it.task_id == task_id
                and it.tool == tool
                and it.arguments == arguments
                and it.target == target
                and (not statuses or it.status in statuses)
            ):
                return it
        return None

    def mark_unknown(self, approval_id: str) -> bool:
        """执行结果不明（裁决后服务被杀，无法确认是否已执行）→ unknown_result。

        match_decided 从此不命中它——防「以为没跑而重复执行」；裁决记录仍留
        在 approved 字段，可恢复查询。
        """
        with self._lock:
            items = self._load()
            item = items.get(approval_id)
            if item is None:
                return False
            item.status = APPROVAL_UNKNOWN
            self._save(items)
            return True
