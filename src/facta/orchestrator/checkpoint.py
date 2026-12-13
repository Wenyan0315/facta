"""P0-3 Run checkpoint 与崩溃恢复（038 决策记录）。

问题：崩溃（kill / 断电 / OOM）发生在工具执行中间时，会留下两处残局——
  ① session.json 里 assistant 已点菜、tool 结果还没回填（孤儿 tool_calls，
     下次发给 API 直接 400）；
  ② 更糟的是无从判断那次调用「跑没跑过」：重放可能出双重副作用
     （add_todo 加两条、run_command 再扣一次款）。

038 的裁定是不做全量内存快照，只记「重建上下文的最小状态」。落地拆成两件：

  session.json（既有）= 底片真值源。在工具边界原子落盘（P0-3 顺手把
    save_session 改成 tmp + os.replace，半截 JSON 从此不可能存在）。
  {sid}.jsonl（本模块）= append-only 账本，只存底片表达不了的东西：
    intent —— 「这次调用发起过」的事实（底片里的 tool_calls 分不清
              「没跑」和「跑了但结果丢了」，这条能分）
    result —— 工具结果全文（heal 时原样回注，不重跑；账本不截断，
              与 audit 的 100/500 字摘要相反——那份是给人查的，这份要还原现场）

恢复语义（038 P2「已成功的非幂等调用不重复执行，改为回注其原始结果」）：
    heal() 把悬挂的 tool_calls 逐条补齐成合法底片，然后 run_turn(user_text=None)
    从现场往前走——**不重放任何调用**。副作用天然不会重复，因为根本没有第二次执行。
    补齐的 tool 消息内容分三档（有结果 / 发起过没结果 / 没发起过），
    并按 Tool.idempotent（只读工具免声明）告诉模型这一条能不能放心重做。

038 P3/P4 的边界照旧：粒度只到工具事件，不引图编排框架；只覆盖主 loop，
子 agent / worktree 交互不在本轮范围（spawn 的整段子任务崩溃后按
「发起过、结果未知」的非幂等档处理——保守方向）。

ponytail: 账本每轮 begin() 时截断重写，只保留当前 run 的记录——历史 run 的
账本没有消费者（底片已经是最终态），留全量等于无界增长。真要回溯执行史，
audit/ 那份才是长期档案。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from facta import schema
from facta.core.types import Message
from facta.memory.store import Session
from facta.orchestrator.subtask import PersistenceError
from facta.paths import CHECKPOINT_DIR
from facta.tools.registry import ToolRegistry


def _now() -> str:
    """账本时间戳（秒级 UTC，人可读、可 diff）。"""
    return datetime.now(UTC).isoformat(timespec="seconds")


def ledger_path(sid: str, directory: Path = CHECKPOINT_DIR) -> Path:
    """会话 id → 账本文件位置。

    sid 已在 SessionStore 侧过白名单校验（`^\\d{8}-\\d{6}(-\\d+)?$`），这里不再
    重复校验：信任边界在 HTTP 路由那一层，本函数只被 store/装配层调用。
    """
    return directory / f"{sid}.jsonl"


@dataclass
class Ledger:
    """账本的内存投影：一次 run 里「发起过哪些调用、拿到了哪些结果」。

    ADR 122 起多三件（都只读、不参与工具配对）：
      rounds     轮级安全点记录（定位「从第几轮之后继续」，对账用）
      approvals  审批索引（tool_call id → 审批项 id/状态）：heal 据此区分
                 「卡在审批上、根本没执行」与「执行了结果丢了」
      done       收尾行（run_id → 终态）：元快照漏写时按它修，不重跑
    """

    intents: dict[str, str] = field(default_factory=dict)    # tool_call id → 工具名
    results: dict[str, str] = field(default_factory=dict)    # tool_call id → 结果全文
    rounds: list[dict] = field(default_factory=list)         # 安全点（ADR 122）
    approvals: dict[str, dict] = field(default_factory=dict)  # tool_call id → 审批项
    done: dict[str, str] = field(default_factory=dict)       # run_id → 终态


def _ledger_version(path: Path) -> int:
    """账本文件级版本 = 第一条 `run` 记录的 schema_version（缺字段 = 历史 v1）。

    ADR 125：`resume()` 往同一现场追加新 Run 段时必须**沿用**文件已有的版本
    ——升级后的新代码不把旧账本当新语义改写。版本读不懂直接拒绝追加（读侧
    同款拒绝，见 read_ledger）。文件还不存在 → 当前版本。
    """
    try:
        with open(path, encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue          # 半截行：崩溃现场，继续找下一条 run 行
                if isinstance(record, dict) and record.get("type") == "run":
                    return schema.check(
                        record, kind="Run 账本", path=path, current=schema.LEDGER_VERSION
                    )
    except (FileNotFoundError, OSError):
        pass
    return schema.LEDGER_VERSION


def _absorb(ledger: Ledger, record: dict, path: Path) -> None:
    """把一条账本记录并进内存投影（run 行声明文件级版本，ADR 125）。"""
    kind = record.get("type")
    if kind == "run":
        schema.check(record, kind="Run 账本", path=path, current=schema.LEDGER_VERSION)
        return
    if kind == "round":
        ledger.rounds.append(record)
        return
    if kind == "done":
        ledger.done[str(record.get("run_id", ""))] = str(record.get("status", ""))
        return
    cid = record.get("id")
    if not cid:
        return                            # 其余无 id 的记录（未来的新类型）不参与配对
    if kind == "approval":
        ledger.approvals[str(cid)] = {
            "approval_id": str(record.get("approval_id", "")),
            "status": str(record.get("status", "")),
        }
        return
    if kind == "intent":
        ledger.intents[cid] = str(record.get("name", "?"))
    elif kind == "result":
        ledger.results[cid] = str(record.get("result", ""))


def read_ledger(path: Path) -> Ledger:
    """读账本。文件不存在 → 空账本；坏行跳过。

    坏行不是防御性编程而是主场景：进程被 SIGKILL 时，最后一行很可能只写了
    半截 JSON。丢掉半截行 = 丢掉「最后一次调用的结果」，heal 会把它当
    「发起过、结果未知」处理——保守方向，正确。

    ADR 125：`run` 行的版本不认识 → 整本拒绝（SchemaVersionError，消息即恢复
    指引）。账本是恢复定位/证据的唯一来源，拿错语义读出来的「没发起过」会让
    非幂等工具被重做——这比拒绝恢复危险得多。
    """
    ledger = Ledger()
    try:
        text = path.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        return ledger
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue                      # 半截行：崩溃现场，见 docstring
        if isinstance(record, dict):      # 合法 JSON 但不是对象：同样按坏行丢（不能让 get 炸掉恢复）
            _absorb(ledger, record, path)
    return ledger


class CheckpointWriter:
    """把 run 的执行事实写进账本 + 在工具边界落盘底片。

    挂在既有 on_event 缝上当消费者（不给 run_turn 加第六条缝——loop 不认得
    checkpoint，它只是照常发事件）。为此 tool_started/tool_result 的 payload
    各带一个 id 字段（P0-3 加的），前端忽略未知字段。

    save 是无参回调（调用方绑定 session 与路径）：writer 因此完全不懂
    SessionStore，测试可以直接塞 lambda。

    ADR 122 起两件可选增量（缺省关，既有调用方逐字节不变）：
      session       给句柄后，tool_result 时能在「工具批全部回填」这个
                    自洽边界上判定安全点（has_pending_calls）；不给则不判。
      round_commit  安全点成立时先 save 再 append round（顺序不可反，
                    否则账本说有安全点、盘上却没有）。
    """

    def __init__(
        self,
        ledger: Path,
        save: Callable[[], None],
        session: Session | None = None,
        round_commit: bool = True,
    ) -> None:
        self._ledger = ledger
        self._save = save
        self._session = session
        self._round_commit = round_commit
        self._run_id = ""

    def begin(self, run_id: str) -> None:
        """开一轮 run：截断旧账本（ponytail: 见模块 docstring）+ 记 run 行。"""
        self._run_id = run_id
        self._ledger.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(self._ledger, "w", encoding="utf-8") as f:
                f.write(json.dumps(
                    {
                        "type": "run",
                        "run_id": run_id,
                        # ADR 125：新账本写当前版本（截断重写 = 新文件级版本）
                        schema.FIELD: schema.LEDGER_VERSION,
                        "ts": _now(),
                    },
                    ensure_ascii=False,
                ) + "\n")
        except OSError:
            pass   # 写不进去 = 本轮没有崩溃恢复能力，但不该因此拒跑任务

    def resume(self, run_id: str) -> None:
        """中断续跑（R5 PR2，提案 §4.3）：append-only 追加新 Run 段，不截断。

        与 begin 的分工：begin 服务「新 attempt / 新一轮」（旧账本无消费者，
        截断重写）；resume 服务「同一 attempt 被中断后续跑」——旧 run/intent/
        result 行是崩溃现场证据，一行都不能丢。多 Run 段共存，read_ledger
        按 id 配对天然兼容。

        ADR 125：追加的 run 行沿用**文件已有版本**（不是当前版本）——同一本
        账不该出现两种版本语义；文件版本读不懂时拒绝追加。
        """
        self._run_id = run_id
        self._append({
            "type": "run",
            "run_id": run_id,
            schema.FIELD: _ledger_version(self._ledger),
        })

    def end(self, run_id: str, status: str) -> None:
        """收尾行：人工排查时能一眼看出这轮是正常结束还是被中断。"""
        self._append({"type": "done", "run_id": run_id, "status": status})

    def record_approval(self, tool_call_id: str, approval_id: str, status: str) -> None:
        """记一条审批索引（ADR 122 §1）：tool_call id → 审批项 id/状态。

        审批真值仍在 ApprovalStore（本记录不复制裁决，只给 heal 一个可寻址
        的线索）：恢复时据此区分「这条调用卡在审批上、根本没执行」与
        「执行过、结果没落盘」。没有 tool_call id 时跳过（并行批无作用域）。
        """
        if not tool_call_id:
            return
        self._append({
            "type": "approval",
            "id": tool_call_id,
            "approval_id": approval_id,
            "status": status,
        })

    def on_event(self, type_: str, data: dict) -> None:
        """消费 loop 的语义事件（只认工具/计划/纠偏，其余忽略）。

        落盘策略（038 反方意见 2「I/O 开销」的答复）：
          tool_started → 先写 intent 再存底片。顺序不能反：intent 先落，
            崩溃后才能区分「没跑过」与「跑了结果丢了」。
          tool_result  → 只写账本，不存底片。结果全文进账本就够恢复用，
            下一次 tool_started / plan 变更 / 轮末 settle 会把它带进底片。
            批**全部回填**后（安全点）才额外 save + round（ADR 122）。
          plan.*       → 只存底片。计划状态住在 session.json 的 plan 段，
            账本不重复记。
          steer.applied → 纠偏已进上下文，立即存底片（ADR 122 §7：租约里
            未 drain 的纠偏允许重复一次，不允许丢弃）。
        即「每工具一次全量写」——会话底片量级下（几十 KB）远小于一次 LLM
        往返的耗时。真要超限，升级路径是 delta JSONL（只追加新消息），
        不是现在就写。
        """
        if type_ == "tool_started":
            # intent 只记 id + 工具名：完整参数在底片的 assistant.tool_calls 里，
            # 账本再抄一份纯属重复（038 P1 说的「调用摘要」即此）
            self._append({
                "type": "intent",
                "id": data.get("id"),
                "name": data.get("name"),
            })
            self._save()
        elif type_ == "tool_result":
            self._append({
                "type": "result",
                "id": data.get("id"),
                "name": data.get("name"),
                "result": data.get("result", ""),
            })
            self._commit_round(str(data.get("id") or ""))
        elif type_.startswith("plan.") or type_ == "steer.applied":
            self._save()

    def _commit_round(self, last_id: str) -> None:
        """工具批全部回填 = 轮级安全点（ADR 122 §1）：先 save 再 append round。

        顺序不可反：反过来会出现「账本有 round、盘上没有」——恢复器会拿不存在
        的现场开工。批未结束时这里什么都不做（I/O 预算与 040 P6 一致）。
        """
        if self._session is None or not self._round_commit:
            return
        if has_pending_calls(self._session.messages):
            return
        self._save()
        self._append({
            "type": "round",
            "run_id": self._run_id,
            "n": len(self._session.messages),
            "last_id": last_id,
        })

    def _append(self, record: dict) -> None:
        """追加一行（append-only，与 audit 同款写法）。失败静默：丢的是恢复
        精度不是用户数据（底片另有原子写兜着），不值得为它中断任务。"""
        record["ts"] = _now()
        try:
            with open(self._ledger, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass


class StrictCheckpointWriter(CheckpointWriter):
    """durable 子任务账本：写失败即抛 PersistenceError，不静默降级。

    旧 CheckpointWriter 的宽容语义服务旧主循环（写不进去顶多少一次恢复
    精度）；durable 路径承诺「现场可恢复」，写失败还继续跑就是制造假现场。
    记录格式与 begin/append 行为逐字节沿用父类，只在失败分支分叉。
    """

    def begin(self, run_id: str) -> None:
        self._run_id = run_id
        self._ledger.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(
            {
                "type": "run",
                "run_id": run_id,
                # ADR 125：与父类同款——新账本写当前版本
                schema.FIELD: schema.LEDGER_VERSION,
                "ts": _now(),
            },
            ensure_ascii=False,
        ) + "\n"
        try:
            with open(self._ledger, "w", encoding="utf-8") as f:
                f.write(line)
        except OSError as exc:
            raise PersistenceError(
                f"子任务账本初始化失败（{self._ledger}）：{exc}"
            ) from exc

    def resume(self, run_id: str) -> None:
        """中断续跑同款严格版：追加失败即抛（durable 承诺不静默降级）。"""
        self._run_id = run_id
        self._append({"type": "run", "run_id": run_id})

    def _append(self, record: dict) -> None:
        record["ts"] = _now()
        try:
            with open(self._ledger, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as exc:
            raise PersistenceError(
                f"子任务账本写入失败（{self._ledger}）：{exc}"
            ) from exc


def has_pending_calls(messages: list[Message]) -> bool:
    """底片尾部是否有未回填的 tool_calls（ADR 122 安全点判据）。

    与 heal() 的尾部扫描同源：跳过尾部连续的 tool 消息，看那条 assistant
    是否还有 tool_call 没拿到对应结果。True = 现场仍在「半批工具调用」里，
    不是安全点；False = 可以提交轮级安全点。
    """
    ai = len(messages) - 1
    while ai >= 0 and messages[ai].role == "tool":
        ai -= 1
    if ai < 0:
        return False
    pending = messages[ai]
    if pending.role != "assistant" or not pending.tool_calls:
        return False
    answered = {m.tool_call_id for m in messages[ai + 1:] if m.role == "tool"}
    return any(call.get("id") and call.get("id") not in answered for call in pending.tool_calls)


def _recovery_note(call_id: str, name: str, ledger: Ledger, registry: ToolRegistry) -> str:
    """给一条悬挂的 tool_call 编出「补位结果」文本。

    三档事实 × 两档幂等性。文本是给模型看的（它据此决定重做还是核验），
    所以直说现场状态，不含糊。ADR 122 起先看审批索引：卡在审批上的调用
    根本没执行，不该按「工具跑没跑」猜。
    """
    if call_id in ledger.results:
        return ledger.results[call_id]      # 038 P2：原样回注，不重复执行

    approval = ledger.approvals.get(call_id)
    if approval is not None:
        state = approval.get("status", "")
        if state in ("approved", "unknown_result"):
            return (
                f"[崩溃恢复] {name} 这项操作上次已批准，但执行结果未知。"
                f"请先查看结果，再决定是否继续。"
            )
        if state == "rejected":
            return f"[崩溃恢复] {name} 上次中断时这项操作已被拒绝，未执行。"
        if state == "pending":
            return (
                f"[崩溃恢复] {name} 上次中断时这项操作还在等确认，确认后才会执行。"
            )

    tool = registry.get(name)
    redoable = tool is None or tool.is_readonly or tool.idempotent
    # tool is None（工具已下线，如 MCP 服务器死了）按可重做处理：
    # 重做会得到「工具不存在」的错误串，无副作用风险。

    if call_id in ledger.intents:
        if redoable:
            return (
                f"[崩溃恢复] {name} 在上次进程被中断时已发起，结果没来得及落盘。"
                f"这个工具重复执行是安全的，需要它的结果就重新调用一次。"
            )
        return (
            f"[崩溃恢复] {name} 在上次进程被中断时已发起，是否执行完成、"
            f"现场变成什么样都未知。它会产生副作用，请先核验现场"
            f"（读文件 / 查状态），确认没做过再重做——不要盲目重试。"
        )
    return (
        f"[崩溃恢复] {name} 在上次进程被中断时账本里没有发起记录，通常意味着没跑过。"
        + (
            "需要的话可以正常调用。"
            if redoable
            else "但它会产生副作用，重做前先看一眼现场确认没做过。"
        )
    )


def heal(session: Session, ledger: Ledger, registry: ToolRegistry) -> int:
    """补齐底片尾部悬挂的工具轮次，返回补上的 tool 消息条数（0 = 底片本就完整）。

    与 compressor.trim_incomplete_round 是一对反向操作：trim 是「掐掉残局」
    （取消路径用——用户主动不要这轮了），heal 是「补齐残局」（恢复路径用——
    这轮的工作要接着做，掐掉等于丢掉已完成的调用）。

    只处理尾部一个区块：崩溃只可能发生在最后一次写入处，更早的轮次要么
    完整、要么已被当时的 trim 收拾过。
    """
    messages = session.messages
    ai = len(messages) - 1
    while ai >= 0 and messages[ai].role == "tool":
        ai -= 1                            # 跳过已回填的结果，找点菜那条
    if ai < 0:
        return 0
    pending = messages[ai]                 # 绑成名字：mypy 的窄化不认下标表达式
    if pending.role != "assistant" or not pending.tool_calls:
        return 0                           # 尾部是完整边界（user/assistant 纯文本）

    answered = {m.tool_call_id for m in messages[ai + 1:] if m.role == "tool"}
    healed = 0
    for call in pending.tool_calls:
        call_id = call.get("id")
        if not call_id or call_id in answered:
            continue
        messages.append(Message(
            role="tool",
            tool_call_id=call_id,
            content=_recovery_note(call_id, str(call.get("name", "?")), ledger, registry),
        ))
        healed += 1
    return healed
