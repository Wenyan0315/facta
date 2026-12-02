"""CLI 事件打印的字段防御（巡检 M29）。

`_cli_on_event` 是内核 on_event 缝的 CLI 实现——它拿到的事件可能来自旧账本/
外部源，缺字段时必须跳过，不能把 KeyError 冒泡回内核打断整轮。
"""

from facta.cli import _cli_on_event


def test_step_updated_missing_fields_is_skipped(capsys):
    _cli_on_event("plan.step_updated", {"status": "done"})   # 缺 id
    _cli_on_event("plan.step_updated", {"id": 1})            # 缺 status
    assert capsys.readouterr().out == ""


def test_step_updated_prints_when_fields_present(capsys):
    _cli_on_event("plan.step_updated", {"id": 1, "status": "done", "note": "做完"})
    out = capsys.readouterr().out
    assert "#1 → done" in out
    assert "做完" in out
