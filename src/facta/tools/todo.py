"""待办工具三件：add_todo / list_todos / complete_todo（2026-09-17）。

语义裁定（014 产品定位）：「任务」= 个人待办（UI 创建/勾销，agent 可读写）；
工程委派（长任务 Run）是 S4/S6 的能力，不占「任务」一词。

不学 Claude Code 的单工具 TodoWrite（整体覆写语义）：三个简单工具
参数更浅、模型点菜更准；个人待办量级下没有批量改写的真实需求
（触发信号：出现「一次改十条」的真实用法再并）。
"""

from __future__ import annotations

from facta.memory.todos import TodoStore
from facta.tools.registry import Tool, ToolRegistry


def _fmt(todos: list) -> str:
    if not todos:
        return "（无待办）"
    lines = []
    for t in todos:
        mark = "✓" if t.done else "○"
        extra = f"（{t.done_at[:10]} 完成）" if t.done_at else ""
        lines.append(f"{mark} #{t.id} {t.text}{extra}")
    return "\n".join(lines)


def _as_id(raw: object) -> int | None:
    """todo_id 转换（L10）：绕过 schema 传字符串/None 时按「不存在」处理。

    registry 的 JSON Schema 校验能挡大部分错型，但直接把工具函数当库调用
    （测试/内部路径）时仍会漏进来——转换失败不该抛 ValueError 冒到调用方。
    """
    if isinstance(raw, bool):   # bool 是 int 子类：True→#1 会把参数错静默当成另一条
        return None
    try:
        return int(raw)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return None


def register_todo_tools(registry: ToolRegistry, store: TodoStore) -> None:
    """待办工具注册。store 由装配层构造注入（同一实例给 Web API 共用）。"""
    registry.register(Tool(
        name="add_todo",
        description="添加一条个人待办。用户说「记一下」「提醒我」「别忘了」指未来要做的事时使用。",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "待办内容，一句话说清做什么（如「9/20 后查阳澄湖天气」）"},
            },
            "required": ["text"],
        },
        func=lambda text: (
            "待办内容不能为空：请给出一句能执行的具体事项（例如「9/20 后查阳澄湖天气」）"
            if not text.strip()
            else f"已添加待办 #{store.add(text).id}：{text}"
        ),
    ))
    registry.register(Tool(
        name="list_todos",
        description="列出个人待办。用户问「我有什么待办」「还有什么没做」时使用；确认待办内容时也用它先看现状。",
        parameters={
            "type": "object",
            "properties": {
                "only_pending": {"type": "boolean", "description": "只看未完成的（默认 true）；false 时含已完成"},
            },
            "required": [],
        },
        func=lambda only_pending=True: _fmt(store.list(only_pending=bool(only_pending))),
        is_readonly=True,
    ))
    registry.register(Tool(
        name="complete_todo",
        description="勾销一条待办。用户说某件事「做完了」「搞定了」时使用。",
        parameters={
            "type": "object",
            "properties": {
                "todo_id": {"type": "integer", "description": "待办编号（#号后的数字），先用 list_todos 查"},
            },
            "required": ["todo_id"],
        },
        func=lambda todo_id: (
            f"已勾销 #{todo_id}：{t.text}"
            if (tid := _as_id(todo_id)) is not None
            and (t := store.complete(tid)) is not None
            else f"#{todo_id} 不存在，请先用 list_todos 查看现有编号"
        ),
        idempotent=True,   # P0-3：设值型，重复勾销不产生双重副作用
    ))
    registry.register(Tool(
        name="update_todo",
        description="修改待办文本（改错字、补充细节）。只改内容不动完成状态。",
        parameters={
            "type": "object",
            "properties": {
                "todo_id": {"type": "integer", "description": "待办编号（#号后的数字），先用 list_todos 查"},
                "text": {"type": "string", "description": "修改后的完整待办内容（全量替换，非追加）"},
            },
            "required": ["todo_id", "text"],
        },
        func=lambda todo_id, text: (
            "待办内容不能为空：请提供修改后的完整内容（要删掉这条请用 delete_todo）"
            if not text.strip()
            else f"已修改 #{todo_id} → {text}"
            if (tid := _as_id(todo_id)) is not None
            and store.update_text(tid, text) is not None
            else f"#{todo_id} 不存在，请先用 list_todos 查看现有编号"
        ),
        idempotent=True,   # P0-3：全量替换文本，重复执行结果一致
    ))
    registry.register(Tool(
        name="delete_todo",
        description="删除一条待办（这条不该存在：记错了、不要了）。做完了的事用 complete_todo 勾销而非删除。",
        parameters={
            "type": "object",
            "properties": {
                "todo_id": {"type": "integer", "description": "待办编号（#号后的数字），先用 list_todos 查"},
            },
            "required": ["todo_id"],
        },
        func=lambda todo_id: (
            f"已删除 #{todo_id}：{t.text}"
            if (tid := _as_id(todo_id)) is not None
            and (t := store.delete(tid)) is not None
            else f"#{todo_id} 不存在，请先用 list_todos 查看现有编号"
        ),
        idempotent=True,   # P0-3：删除型，重复删除同一条无累积副作用
    ))
