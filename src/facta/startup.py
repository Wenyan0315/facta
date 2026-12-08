"""启动首错：把配置类失败翻成一句话，而不是一整段 traceback。

缺 key / 未知供应商 / 端口写错都是「配置问题」，不是程序 bug；此前它们从
assemble 或 uvicorn 一路冒到终端，新用户第一眼就被劝退（产品巡检 P1
「启动错误友好化」）。本模块只放文案与统一出口：入口 catch 到
StartupConfigError 后调用 exit_with，以 2 退出（与参数错误的既有口径一致）。

文案固定回答三件事：缺什么、去哪儿配、不配怎么先用 mock。

边界：只捕获这一种异常。真正的代码 bug 仍要带 traceback 暴露，不在这里吞掉。
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from typing import NoReturn


class StartupConfigError(RuntimeError):
    """配置问题导致无法启动（缺 key / 未知供应商 / 端口非数字）。"""


def _mock_escape() -> str:
    return "没有 key 也能先看：python -m facta demo（mock，不联网不花钱）；逐项自检：python -m facta doctor"


def missing_key(prefix: str) -> StartupConfigError:
    key = f"{prefix}_API_KEY"
    return StartupConfigError(
        f"启动失败：缺少 {key} —— 在项目根目录 .env（或当前 shell）填入 {key}=sk-...；"
        + _mock_escape()
    )


def unknown_provider(provider: str, choices: Iterable[str]) -> StartupConfigError:
    return StartupConfigError(
        f"启动失败：未知的模型提供方 {provider!r} —— 可选：{', '.join(choices)}；"
        + _mock_escape()
    )


def bad_port(raw: str) -> StartupConfigError:
    return StartupConfigError(
        f"启动失败：FACTA_SERVER_PORT={raw!r} 不是整数 —— 改成 8000（或任意空闲端口）；"
        "逐项自检：python -m facta doctor"
    )


def exit_with(exc: StartupConfigError) -> NoReturn:
    """打印一句话并以 2 退出；traceback 不落地（配置问题不是 bug）。"""
    print(str(exc), file=sys.stderr)
    raise SystemExit(2)
