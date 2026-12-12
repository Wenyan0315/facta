"""一键演示：建目录、灌示例、起 mock 服务。

用法：
    python -m facta demo
    facta demo

给第一次接触 Facta 的人一条命令看到「有内容的工作区」：把随包分发的示例笔记与
示例技能写进独立数据根（默认 ``~/.facta/demo``，不碰真实数据），然后以 mock
模型启动 Web 服务。mock 不调用真实模型、不产生费用。

演示数据根与正式数据根分开，是为了避免示例笔记混进用户自己的知识库；想重置
示例文件用 ``--reset``（只覆盖同名示例文件，不删除用户自己加的内容）。

隔离边界（2026-12）：子进程除 FACTA_DATA_DIR 外，还固定
FACTA_USER_MEMORY / MCP_SERVERS / FACTA_AGENT_WORKSPACE 到演示根——
用户级记忆、个人 MCP、工具与 binding-none 沙箱锚点都不碰正式仓库。
WORKSPACE_ROOT 本身不改（数据根与写围栏仍按仓库语义推导）。
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import socket
import sys
from importlib.resources import files
from pathlib import Path

DEMO_PACKAGE = "facta.demo_data"
DEFAULT_DEMO_DIR = Path.home() / ".facta" / "demo"
# demo 专用空 MCP 清单：不把用户个人 MCP（可能带 key、带真实副作用）带进演示。
EMPTY_MCP_SERVERS = '{\n  "servers": []\n}\n'
# ER-06：子进程仍会 load_dotenv() 读到仓库 .env。先置空这些凭据键（空值也算
# 「已存在」，load_dotenv 默认不覆盖），联网搜索工具与 Jev 路由就不会进演示菜单。
ISOLATED_ENV_KEYS = ("BOCHA_API_KEY", "TAVILY_API_KEY", "JEV_API_KEY")


def _web_deps_missing() -> list[str]:
    return [name for name in ("fastapi", "uvicorn") if importlib.util.find_spec(name) is None]


def _port_available(port: int) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        return False
    finally:
        sock.close()
    return True


def _seed_dir(data_dir: Path, kind: str, force: bool) -> list[str]:
    """把 demo_data/<kind>/*.md 写到 data_dir/<kind>/；默认不覆盖已有文件。"""
    target_dir = data_dir / kind
    target_dir.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for entry in files(DEMO_PACKAGE).joinpath(kind).iterdir():
        if not entry.name.endswith(".md"):
            continue
        target = target_dir / entry.name
        if force or not target.exists():
            target.write_text(entry.read_text(encoding="utf-8"), encoding="utf-8")
            copied.append(f"{kind}/{entry.name}")
    return copied


def prepare(data_dir: Path, force: bool = False) -> list[str]:
    """建演示目录并灌入示例笔记/技能；返回本次实际写入的相对路径。"""
    data_dir = data_dir.expanduser().resolve()
    for sub in ("notes", "skills", "memory", "memory/sessions", "learned"):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)
    copied = _seed_dir(data_dir, "notes", force)
    copied.extend(_seed_dir(data_dir, "skills", force))
    # 空 MCP 清单：MCP_SERVERS 指向它，个人 MCP 不进入演示进程。
    mcp_path = data_dir / "mcp_servers.json"
    if force or not mcp_path.exists():
        mcp_path.write_text(EMPTY_MCP_SERVERS, encoding="utf-8")
    return copied


def _count(data_dir: Path, kind: str) -> int:
    return len(list((data_dir / kind).glob("*.md")))


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="facta demo",
        description="建演示工作区（示例笔记/技能）并以 mock 模型启动 Web 服务。",
    )
    parser.add_argument(
        "--data-dir",
        default=str(DEFAULT_DEMO_DIR),
        help="演示数据根（默认 ~/.facta/demo；与正式数据分开）",
    )
    parser.add_argument(
        "--port",
        default=os.environ.get("FACTA_SERVER_PORT", "8000"),
        help="Web 端口（默认 8000，只绑 127.0.0.1）",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="覆盖同名示例笔记/技能（不会删除你自己加的文件）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    data_dir = Path(args.data_dir).expanduser().resolve()

    missing = _web_deps_missing()
    if missing:
        print(f"缺少 Web 依赖：{', '.join(missing)}")
        print('  源码安装：python -m pip install -e ".[web]"')
        print('  wheel 安装：python -m pip install "<你的 wheel 路径>[web]"')
        return 2

    try:
        port = int(args.port)
    except ValueError:
        print(f"端口必须是数字，当前是 {args.port!r}")
        return 2

    if not _port_available(port):
        print(f"127.0.0.1:{port} 已被占用；换一个端口：")
        print(f"  python -m facta demo --port {port + 1}")
        return 1

    copied = prepare(data_dir, force=args.reset)
    note_count = _count(data_dir, "notes")
    skill_count = _count(data_dir, "skills")

    print("Facta demo")
    print(f"演示数据根：{data_dir}")
    if copied:
        print(f"已灌入 {len(copied)} 个示例文件（不覆盖已有文件）。")
    print(f"当前工作区：笔记 {note_count} 篇 / 技能 {skill_count} 个")
    print()
    print("隔离边界：数据、记忆、MCP 清单与工具工作区都在演示数据根内，")
    print(f"  不会读写正式数据（{Path.home() / '.facta'}）。")
    print("  演示工作区不是 Git 仓库：无技能的自由聊天任务无法建沙箱，")
    print("  请用技能任务（如 demo-guide）或普通只读对话。")
    print()
    print("下一步：")
    print(f"  1. 打开对话页：http://127.0.0.1:{port}/")
    print("     输入：「介绍这个项目」或「模拟修改 README」看脚本化演示。")
    print(f"  2. 打开任务页：http://127.0.0.1:{port}/tasks")
    print("     选一个 demo 技能，委派一个只读任务试试。")
    print("  3. 想看真实模型：在 .env 填 DEEPSEEK_API_KEY，然后运行 facta-server。")
    print("     演示工作区不影响你的正式数据；换数据根用 --data-dir，重灌示例用 --reset。")
    print()
    print("正在以 mock 模式启动（不调用真实模型、不产生费用）；按 Ctrl-C 停止。")

    env = os.environ.copy()
    env["FACTA_PROVIDER"] = "mock"
    env["FACTA_DATA_DIR"] = str(data_dir)
    env["FACTA_SERVER_PORT"] = str(port)
    # 三条隔离缝：用户级记忆、MCP 清单、工具/沙箱锚点都落演示根。
    # 不改 WORKSPACE_ROOT——数据根/围栏的仓库语义保持不变。
    env["FACTA_USER_MEMORY"] = str(data_dir / "user.md")
    env["MCP_SERVERS"] = str(data_dir / "mcp_servers.json")
    env["FACTA_AGENT_WORKSPACE"] = str(data_dir)
    # ADR 121：演示工作区不是 Git 仓库，默认入口仍落对话页（/chat 平移到非演示场景）。
    env["FACTA_DEMO"] = "1"
    for key in ISOLATED_ENV_KEYS:
        env[key] = ""
    # exec 换进程不 flush Python 缓冲：stdout 非终端时横幅会整段丢失。
    sys.stdout.flush()
    # 用 exec 换进程：Ctrl-C 直接交给 uvicorn，父进程不留壳；子进程重新导入
    # paths，FACTA_DATA_DIR / FACTA_AGENT_WORKSPACE 才会在导入期生效。
    os.execvpe(sys.executable, [sys.executable, "-m", "facta.server"], env)
    return 0   # pragma: no cover - exec 成功时不会执行


if __name__ == "__main__":
    raise SystemExit(main())
