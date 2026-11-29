"""M6.2 摘要压缩：上下文窗口管理（只造投影，不碰底片）。

三件套分工：
- 底片 messages：完整历史，agent_loop append-only 维护，落盘 session.json
- 缓存 summary/summarized_upto：滚动摘要 + 覆盖进度，触发式重算、平时复用
- 投影 payload：每次 llm.generate 前由 build_payload 现切，纯函数零副作用

两条铁律：
① 窗口左边界必须落在 user 消息上。裸切 messages[-K:] 可能把 role="tool"
   消息和它的 tool_calls 爹切分家——孤儿 tool 消息会被 API 直接 400 拒收
  （M5 的血泪教训；mock 模型不校验，本地全绿、真模型间歇炸）
② 摘要是内部 LLM 调用，tools 参数永远传 None——防"摘要调工具、工具的
   回答再触发摘要"的无限递归（与 search_and_summarize 同款防线）
"""

import json
import logging

from facta.core.llm import LLM
from facta.core.telemetry import call_purpose
from facta.core.types import Message
from facta.memory.learned import STATUS_PREFIXES
from facta.tools.files import read_file_succeeded, write_file_succeeded

logger = logging.getLogger(__name__)

# 原文窗口大小：最近 6 条（约 3 轮对话）逐字进 payload
KEEP_LAST = 6
# 触发阈值：窗口外积压 ≥ 6 条还没进摘要时，才花一次 LLM 调用做滚动摘要
# （早触发策略：宁可每次压小块，不做"快满了才压"的自指挤压/悬崖赌博）
TRIGGER_MARGIN = 6

_SUMMARY_PROMPT = (
    "你是对话记忆压缩器。请把【已有摘要】与【待并入的对话】合并成一段新的中文摘要。"
    "必须保留：用户的个人信息与偏好、重要决定与结论、承诺或待办、"
    "关键事实（暗号、日期、数字、文件名等）。"
    "可以丢弃：寒暄、重复内容、与任务无关的细节。"
    "纪律：你是档案员，不是评论员——只记录对话中发生的事实。"
    "禁止写入：对助手自身能力/表现的评价或建议（如'检索偶发不命中，需兜底'）、"
    "对用户意图的猜测（如'用户在测试边界'）、任何策略性元叙事。"
    "这类内容混进摘要会污染后续行为（自证预言）。"
    "摘要按六段式组织（ADR 085，Pi 结构），无内容的段整段省略："
    "「【目标】」用户本次任务要达成的结果；"
    "「【约束】」必须遵守的限制（环境、偏好、硬性要求）；"
    "「【进展】」已完成的步骤与结论；"
    "「【关键决定与约束】」内分三段，无内容的段整段省略——"
    "「有效：」列仍有效的决定、承诺、约束（含旧摘要里仍有效的）；"
    "「被取代：」列被本次对话推翻的旧决定，写明旧 → 新的取代关系；"
    "「已撤回：」列用户明确收回且无替代的。"
    "滚动合并纪律：旧摘要决定节里的每一条必须在新小节三段之一落位，"
    "不许静默消失——「不做了」这类改主意绝不能洗成「曾讨论过该计划」，"
    "必须以「被取代/已撤回」留痕；"
    "确实没有任何决定类内容时写「【关键决定与约束】无」；"
    "「【下一步】」待办与下一步行动；"
    "「【关键上下文】」后续轮次必须知道、否则会走弯路的上下文。"
    "除这六段外直接输出摘要正文，不要前言、标题或解释。"
)

# 073 摘要决定节：摘要末尾的固定小节标记——程序校验的锚点（防摘要
# 洗平决定：Confidence Routing ⑦④ 与 FR「滚动摘要洗平撤回」同族）。
_DECISION_TAG = "【关键决定与约束】"

# 077 决定节轨迹词：复用 074 learned 状态词表（learned.STATUS_PREFIXES）——
# 「被取代/已撤回」跨两个载体（learned 行内 tag、摘要决定节段头）只认一份词。
# 已过期排除：时效失效是 074 规则层的活，与「改主意」（撤回/取代）不同范畴。
_RETRACT_TAGS = tuple(t for t in STATUS_PREFIXES if t != "已过期")


def window_start(messages: list[Message], keep_last: int = KEEP_LAST) -> int:
    """计算原文窗口的起始下标（铁律①的执行者）。

    先取裸切点 max(1, len-keep_last)（1 = 保住第 0 条 system 人设），
    再向右推进，跳过开头的 tool / 点菜 assistant，直到踩到 user。
    极端情况：窗口内一条 user 都没有（工具轮超长）→ 向左扩展到最近的
    user——宁可窗口大一点，绝不制造孤儿。
    """
    raw = max(1, len(messages) - keep_last)
    i = raw
    while i < len(messages) and messages[i].role != "user":
        i += 1
    if i < len(messages):
        return i            # 窗口内有 user：右移收口到轮次边界
    j = raw - 1             # 窗口内没有 user：向左扩
    while j >= 1 and messages[j].role != "user":
        j -= 1
    return max(1, j)


def build_payload(
    messages: list[Message],
    summary: str | None,
    summarized_upto: int = 1,
    keep_last: int = KEEP_LAST,
) -> list[Message]:
    """从底片切出发送用投影：[system 人设] + [摘要] + [尚未进摘要的原文]。

    纯函数：绝不修改 messages。没有摘要时退化为全量直发（M6.1 语义）。

    覆盖不变量（验收翻车后立下的规矩）：
    每条消息必须可见——要么已被摘要覆盖，要么原文在 payload 里。
    窗口外、但还没攒够触发阈值的积压（死区）必须原样带上；
    第一版没有这条，暗号恰好落在死区 → 模型看不见 → 当场编了个假暗号。
    """
    start = window_start(messages, keep_last)
    start = min(start, summarized_upto)   # 死区防御：没进摘要的消息绝不从视野里消失
    # 第 0 条 system 人设永远在位，不随窗口滑动丢失
    head = messages[:1] if messages and messages[0].role == "system" else []
    if not summary:
        return head + messages[start:]
    # 措辞即语义：说"本会话较早内容"而非"更早对话"——后者会被模型
    # 误读成"上一次对话"（4.0 验收翻车点：同会话压缩区≠另一个会话）
    summary_text = (
        "以下是本会话较早内容的摘要（原文已压缩，逐字原话可用 search_history 检索）：\n"
        f"{summary}"
    )
    # ADR 085 文件清单：确定性拼接在摘要消息尾部（不经 LLM），让模型
    # 「压缩后别再重复读已读文件」有据可依。无清单时零影响。
    read, modified = collect_file_activity(messages)
    if read or modified:
        lines: list[str] = []
        if read:
            lines.append("【已读文件】")
            lines.extend(f"- {p}" for p in read)
        if modified:
            lines.append("【已改文件】")
            lines.extend(f"- {p}" for p in modified)
        summary_text += "\n\n" + "\n".join(lines)
    summary_msg = Message(role="system", content=summary_text)
    return head + [summary_msg] + messages[start:]


def collect_file_activity(messages: list[Message]) -> tuple[list[str], list[str]]:
    """从完整底片提取（已读文件, 已改文件）清单（ADR 085；R04/091 起核对结果）。

    配对：M5 起 tool 结果消息带 tool_call_id，按 id 把点菜和结果对上
    （first-wins）。成败：委托 files.py 的白名单判定（文案生产者自带判定，
    单一真值源）——只认成功文案固有格式，失败/拒绝/闸门/崩溃补位自动排除。
    缺席：结果消息不存在（取消、崩溃、M5 前无 id 的远古底片）= 未知，
    一律不冒充成功，退化为无清单（085 前行为）。
    去重保序（按首现顺序）；「累计」由每次扫描全量底片现算，与底片永远一致。
    """
    results: dict[str, str] = {}
    for m in messages:
        if m.role == "tool" and m.tool_call_id and m.tool_call_id not in results:
            results[m.tool_call_id] = m.content or ""
    read: list[str] = []
    modified: list[str] = []
    seen_read: set[str] = set()
    seen_modified: set[str] = set()
    for m in messages:
        for tc in m.tool_calls or []:
            name = tc.get("name")
            if name not in ("read_file", "write_file"):
                continue
            result = results.get(tc.get("id") or "")
            if result is None:
                continue  # 结果缺席 = 未知，不冒充成功
            try:
                args = json.loads(tc.get("arguments") or "{}")
            except (json.JSONDecodeError, TypeError):
                continue
            if not isinstance(args, dict):
                continue
            path = args.get("path")
            if not isinstance(path, str) or not path:
                continue
            if name == "read_file":
                _record(path, read_file_succeeded(result, path), read, seen_read)
            else:
                _record(path, write_file_succeeded(result), modified, seen_modified)
    return read, modified


def _record(path: str, ok: bool, target: list[str], seen: set[str]) -> None:
    """判定成功且首次出现才入清单（去重保序）。"""
    if ok and path not in seen:
        seen.add(path)
        target.append(path)


def maybe_compress(
    llm: LLM,
    messages: list[Message],
    summary: str | None,
    summarized_upto: int,
    keep_last: int = KEEP_LAST,
    margin: int = TRIGGER_MARGIN,
) -> tuple[str | None, int]:
    """触发式滚动摘要：不到阈值就复用缓存（零 token），到了才付一次 LLM 调用。

    返回 (新摘要, 新覆盖进度 summarized_upto)。
    覆盖进度 = 摘要已涵盖到 messages 的第几条（下一条还没进摘要）。
    """
    start = window_start(messages, keep_last)
    fresh = messages[summarized_upto:start]    # 窗口外、尚未进摘要的积压
    if len(fresh) < margin:
        return summary, summarized_upto        # 缓存复用：本轮零成本
    logger.debug("记忆压缩：窗口外积压 %s 条 → 滚动摘要（一次内部 LLM 调用）", len(fresh))
    prev = summary
    summary = _summarize(llm, summary, fresh)
    # 073 程序校验：决定节必须在场（指令层要求 + 程序检查兑现——062 同款
    # 「谁检查兑现」补位）。宽容方向：缺失只记 warning 照用不阻断——观测
    # 信号攒触发信号（见 073 边界），不为格式漂移付重试 token。
    if _DECISION_TAG not in summary:
        logger.warning(
            "[摘要决定节缺失] 滚动摘要未携带「%s」小节（照用不阻断；升级前落盘的"
            "旧缓存重组一次即自愈）", _DECISION_TAG,
        )
    # 077 轨迹丢失检测：撤回/取代状态一旦落进决定节，滚动合并只增不减——
    # 空段省略的段头在场性是程序可判信号（旧带新无 = 对账纪律被违反）。
    # 「该落没落」防不了（那是 P1-5 六段式的语义对照活），只防「落了又洗」。
    lost = tuple(t for t in _RETRACT_TAGS if t in (prev or "") and t not in summary)
    if lost:
        logger.warning(
            "[决定节轨迹丢失] 滚动合并洗掉了旧摘要已落的撤回/取代状态（%s）——"
            "照用不阻断（ADR 077）", "、".join(lost),
        )
    logger.debug("摘要完成：%s", summary)   # 可观测性：摘要不再是黑箱，当场查验保真度
    return summary, start


def _summarize(llm: LLM, old_summary: str | None, fresh: list[Message]) -> str:
    """滚动摘要：旧摘要 + 新积压 → 新摘要（铁律②：tools=None）。"""
    parts = []
    if old_summary:
        parts.append(f"【已有摘要】\n{old_summary}")
    dialog = "\n".join(f"[{m.role}] {m.content}" for m in fresh)
    parts.append(f"【待并入的对话】\n{dialog}")
    with call_purpose("summary"):   # R1：摘要调用单独归因，不混进主循环
        reply = llm.generate(
            [
                Message(role="system", content=_SUMMARY_PROMPT),
                Message(role="user", content="\n\n".join(parts)),
            ],
            None,   # 铁律②：内部调用绝不递菜单
        )
    return reply.content


def trim_incomplete_round(messages: list[Message]) -> list[Message]:
    """崩溃修复：掐掉尾部不完整的工具轮（Ctrl+C 打断的残局）。

    中断可能落在 assistant(tool_calls) 已入史、tool 结果还没回填的瞬间——
    这种状态直接落盘，下次启动会被 API 400 拒收。
    从尾部弹出孤儿（tool 消息 / 带点菜的 assistant），恢复到最后一个合法边界。
    这不算篡改历史：不完整的轮次从来就不是合法的对话状态。
    """
    while messages and (
        messages[-1].role == "tool"
        or (messages[-1].role == "assistant" and messages[-1].tool_calls)
    ):
        messages.pop()
    return messages
