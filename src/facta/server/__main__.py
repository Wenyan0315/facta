"""Web 服务启动入口：python -m facta.server。

provider 从 FACTA_PROVIDER 环境变量取（Web 常驻场景用环境变量，而非 CLI 的
argv），默认 deepseek。安全默认：只绑 127.0.0.1（OpenClaw 调研吸收，本机单人使用）。

P2-8 评审修复：先 load_dotenv 再读 provider——原顺序下 `.env` 里的
FACTA_PROVIDER 要等 assemble 才被加载，对本入口的模型选择来得太晚，
只有 shell export 才生效（评审实测 .env 填 mock 仍选 deepseek）。
旧名 AGENT_PROVIDER 兼容读取（新名优先）。
"""

from __future__ import annotations

import os

import uvicorn
from dotenv import load_dotenv

from facta import startup
from facta.core.llm import PROVIDER_CHOICES
from facta.orchestrator.assemble import assemble
from facta.server.app import create_app


def server_port() -> int:
    """D01 评审②（ADR 104）：端口可配——FACTA_SERVER_PORT env，缺省 8000。

    VS Code 壳拉子进程时按 serverUrl 解析出的端口注入；host 维持只绑
    127.0.0.1（安全默认不动）。
    """
    return int(os.environ.get("FACTA_SERVER_PORT", "8000"))


def main() -> None:
    load_dotenv()   # 先于 provider 读取：.env 里的 FACTA_PROVIDER 必须对本进程生效
    provider = os.environ.get("FACTA_PROVIDER") or os.environ.get("AGENT_PROVIDER", "deepseek")
    # 配置问题（未知供应商 / 端口写错 / 缺 key）在入口收敛成一句话 + 退出码 2；
    # 其他异常照旧冒泡，别把真 bug 吞成「配置错误」。
    if provider not in PROVIDER_CHOICES:
        startup.exit_with(startup.unknown_provider(provider, PROVIDER_CHOICES))
    try:
        port = server_port()
    except ValueError:
        startup.exit_with(startup.bad_port(os.environ.get("FACTA_SERVER_PORT", "")))
    try:
        ctx = assemble(provider)
    except startup.StartupConfigError as exc:
        startup.exit_with(exc)
    app = create_app(ctx)
    uvicorn.run(app, host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
