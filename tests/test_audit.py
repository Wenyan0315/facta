"""审计读取的坏行容错（巡检 L3）。"""

import json

from facta.core.audit import AuditLog


def test_read_skips_bad_line_and_keeps_rest(tmp_path):
    log = AuditLog(tmp_path / "audit")
    log.record("read_file", {"path": "a"}, "ok", True)
    path = next((tmp_path / "audit").glob("audit-*.jsonl"))
    with path.open("a", encoding="utf-8") as f:
        f.write('{"tool": "half", "args":\n')   # 损坏行（独占一行）
        f.write(json.dumps({"tool": "search_code"}) + "\n")

    events = log.read()
    assert [e["tool"] for e in events] == ["read_file", "search_code"]
