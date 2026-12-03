"""个人待办验收：TodoStore 存取 / 工具三件 / 并发与幂等（2026-09-17）。

语义裁定（014）：任务=个人待办——UI 创建/勾销，agent 可读写；
跨会话资产，独立于 session（不随归档走）。
"""

import json
import threading

import pytest

from facta.memory.todos import CorruptTodoFile, TodoStore
from facta.tools.registry import ToolRegistry
from facta.tools.todo import register_todo_tools


def _store(tmp_path) -> TodoStore:
    return TodoStore(tmp_path / "todos.json")


def test_concurrent_stores_do_not_collide_on_tmp(tmp_path):
    """L4：两个写者并发写入不互删临时文件（固定 .tmp 名曾 FileNotFoundError）。"""
    stores = [TodoStore(tmp_path / "todos.json") for _ in range(2)]
    errors: list[BaseException] = []

    def work(store: TodoStore) -> None:
        try:
            for i in range(30):
                store.add(f"t{i}")
        except BaseException as exc:   # noqa: BLE001 —— 收集线程内异常回主线程断言
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(s,)) for s in stores]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    raw = json.loads((tmp_path / "todos.json").read_text(encoding="utf-8"))
    assert raw["todos"]   # 落盘文件完整可解析（不是半截）


def test_add_assigns_incrementing_ids(tmp_path):
    store = _store(tmp_path)
    t1 = store.add("查阳澄湖天气")
    t2 = store.add("订大闸蟹")
    assert (t1.id, t2.id) == (1, 2)   # id 自增（勾销要引用，对模型友好）
    assert t1.done is False and t1.created   # 时间戳程序加


def test_complete_marks_done_and_survives_reload(tmp_path):
    store = _store(tmp_path)
    t = store.add("做完了的事")
    assert store.complete(t.id).done is True
    assert store.complete(t.id).done_at == store.complete(t.id).done_at   # 重复勾销幂等，不覆盖首次时间

    reloaded = _store(tmp_path)   # 新实例 = 从盘上重读（持久化验证）
    done = reloaded.list()[0]
    assert done.done and done.done_at


def test_complete_unknown_id_returns_none(tmp_path):
    assert _store(tmp_path).complete(99) is None


def test_delete_removes_and_keeps_id_gaps(tmp_path):
    store = _store(tmp_path)
    store.add("第一条")
    store.add("要删的")
    store.add("第三条")

    deleted = store.delete(2)
    assert deleted.text == "要删的"

    remaining = store.list()
    assert [t.id for t in remaining] == [1, 3]   # id 空洞不复用（引用键防悬垂）
    next_one = store.add("新的")
    assert next_one.id == 4                       # max+1 继续，不回填 2
    assert store.delete(99) is None               # 删不存在的返回 None


def test_delete_max_id_does_not_reuse(tmp_path):
    # 回归 087/R01：旧 max+1 实现删除最大编号后旧 id 会复用（悬垂引用）
    store = _store(tmp_path)
    assert store.add("第一条").id == 1
    store.delete(1)
    assert store.add("第二条").id == 2            # 不复用旧 id
    assert [t.id for t in store.list()] == [2]


def test_next_id_survives_reload(tmp_path):
    store = _store(tmp_path)
    store.add("第一条")
    store.add("第二条")
    store.delete(2)                                # 删最大编号

    reloaded = _store(tmp_path)
    assert reloaded.add("第三条").id == 3          # next_id 持久化，重读后仍不回退


def test_save_is_atomic_and_persists_next_id(tmp_path):
    store = _store(tmp_path)
    store.add("第一条")

    assert not (tmp_path / "todos.json.tmp").exists()   # 原子写后无 tmp 残留
    raw = json.loads((tmp_path / "todos.json").read_text(encoding="utf-8"))
    assert raw["version"] == 2 and raw["next_id"] == 2   # 计数随文件持久化


def test_legacy_format_migrates_next_id(tmp_path):
    # 旧格式（version 1，无 next_id）：存量保留，next_id 由 max+1 推导
    path = tmp_path / "todos.json"
    path.write_text(
        json.dumps({
            "version": 1,
            "todos": [{"id": 1, "text": "旧", "done": False, "created": "", "done_at": None}],
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    store = _store(tmp_path)
    assert store.list()[0].text == "旧"
    assert store.add("新").id == 2



def test_update_text_keeps_status(tmp_path):
    store = _store(tmp_path)
    t = store.add("原文本")
    store.complete(t.id)

    updated = store.update_text(t.id, "改后的文本")
    assert updated.text == "改后的文本"
    assert updated.done is True                   # 改文本不动完成状态
    assert _store(tmp_path).list()[0].text == "改后的文本"   # 落盘验证
    assert store.update_text(99, "x") is None


def test_empty_text_rejected_on_add_and_update(tmp_path):
    """巡检 M6：空/纯空白内容不得写入，已有条目不被改成空文本。"""
    store = _store(tmp_path)
    t = store.add("原文本")
    for empty in ("", "   "):
        with pytest.raises(ValueError, match="待办内容不能为空"):
            store.add(empty)
        with pytest.raises(ValueError, match="待办内容不能为空"):
            store.update_text(t.id, empty)
    assert [x.text for x in _store(tmp_path).list()] == ["原文本"]   # 落盘未变


def test_list_filters_pending(tmp_path):
    store = _store(tmp_path)
    store.add("没做的")
    done_one = store.add("做了的")
    store.complete(done_one.id)

    pending = store.list(only_pending=True)
    assert [t.text for t in pending] == ["没做的"]        # 完成项被滤掉
    assert [t.text for t in store.list()] == ["没做的", "做了的"]   # 全量含完成


def test_corrupt_file_raises_and_preserves_original(tmp_path):
    # 087/R01 重新裁定：坏 JSON 不再当空仓，明确报错并保留原文件，避免后续 add 静默覆盖
    path = tmp_path / "todos.json"
    path.write_text("{半截", encoding="utf-8")
    original = path.read_bytes()

    store = _store(tmp_path)
    with pytest.raises(CorruptTodoFile):
        store.list()
    assert path.read_bytes() == original   # 原文件未被覆盖


# ---------- 工具三件（agent 视角） ----------

def test_tools_registered_and_usable(tmp_path):
    store = _store(tmp_path)
    registry = ToolRegistry()
    register_todo_tools(registry, store)
    names = registry.names()
    assert {"add_todo", "list_todos", "complete_todo"} <= set(names)

    assert "#1" in registry.execute("add_todo", '{"text": "9/20 查天气"}')
    listing = registry.execute("list_todos", "{}")
    assert "9/20 查天气" in listing and "○" in listing
    assert "已勾销 #1" in registry.execute("complete_todo", '{"todo_id": 1}')
    assert "不exist".replace("exist", "存在") in registry.execute("complete_todo", '{"todo_id": 9}')
    # 修改与删除（2026-09-17 补）
    assert "已修改 #1" in registry.execute("update_todo", '{"todo_id": 1, "text": "9/21 查天气"}')
    assert "已删除 #1" in registry.execute("delete_todo", '{"todo_id": 1}')
    assert "（无待办）" in registry.execute("list_todos", "{}")


def test_empty_text_tool_reply_is_self_correctable(tmp_path):
    """IR-20261202-08：空文本回可自纠提示，不是「工具执行失败」。"""
    store = _store(tmp_path)
    registry = ToolRegistry()
    register_todo_tools(registry, store)
    registry.execute("add_todo", '{"text": "原文本"}')
    added = registry.execute("add_todo", '{"text": "   "}')
    updated = registry.execute("update_todo", '{"todo_id": 1, "text": ""}')
    for reply in (added, updated):
        assert "不能为空" in reply
        assert "工具执行失败" not in reply
    assert "delete_todo" in updated            # 修改场景给出下一步可执行动作
    assert "原文本" in registry.execute("list_todos", "{}")


def test_non_integer_todo_id_reports_missing(tmp_path):
    # L10：绕过 schema 直接调工具函数时，非数字 id 走「不存在」而非 ValueError
    store = _store(tmp_path)
    registry = ToolRegistry()
    register_todo_tools(registry, store)
    assert "不存在" in registry.get("complete_todo").func("abc")
    assert "不存在" in registry.get("delete_todo").func(None)
    assert "不存在" in registry.get("update_todo").func("一号", "新文本")


def test_boolean_param_passes_validation(tmp_path):
    # 回归（真实事故：模型调 list_todos 传 only_pending:true 被「应为数字」误拒）
    # 根因：registry 校验器 and/or 优先级漏括号——bool 值一律命中 number 分支。
    # 用事故现场的真实工具+真实参数钉死。
    store = _store(tmp_path)
    registry = ToolRegistry()
    register_todo_tools(registry, store)
    store.add("没做的")

    out = registry.execute("list_todos", '{"only_pending": true}')
    assert "没做的" in out and "错误" not in out   # bool 放行，正常列出
    out_false = registry.execute("list_todos", '{"only_pending": false}')
    assert "错误" not in out_false


def test_agent_and_ui_share_one_store(tmp_path):
    # 工具（agent）与 API 共用同一实例——UI 添加的，agent 能看到；反之亦然
    store = _store(tmp_path)
    store.add("UI 加的")
    registry = ToolRegistry()
    register_todo_tools(registry, store)
    assert "UI 加的" in registry.execute("list_todos", "{}")
