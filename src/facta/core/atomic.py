"""原子落盘的唯一实现：每写唯一 tmp 名 + 失败清理。

固定 `<name>.tmp` 在多个写者并发时会互删临时文件：后写的先 replace，
先写的再 replace 时 `os.replace` 抛 FileNotFoundError（H10 的 TaskStore
实录），或内容倒退。巡检 M27 全仓复查又发现 todos/subtask/projects/
approval/run_log/notes 六处同款，收成一处，后续新增写点直接复用。
"""

from __future__ import annotations

import json
import os
import uuid
from contextlib import suppress
from pathlib import Path


def atomic_write_text(path: Path, text: str) -> None:
    """写文本并原子替换；任何失败都清掉临时文件，不留垃圾。"""
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        with suppress(OSError):
            tmp.unlink(missing_ok=True)   # 清理失败不掩盖原始异常


def atomic_write_json(path: Path, data: object) -> None:
    """写 JSON 并原子替换（中文原样存，缩进对齐既有落盘格式）。"""
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2))
