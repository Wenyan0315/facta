"""环境自检（doctor）：把「只有作者口头才知道」的启动前提一次说清。

用法：
    python -m facta doctor
    facta doctor            # 安装后（console script）

只做只读探测，不装配 agent、不发起网络请求、不调用模型。检查项分三类：
通过（可继续）、警告（能力会降级但仍能跑）、失败（按当前配置起不来）。
退出码：全部无失败 → 0；存在失败项 → 1。

为什么单独一条 embedding/RAG 检查：只配 LLM key 时检索会静默退化成词袋
（assemble._rag_missing_reason 只写 logger.info），界面不提示。doctor 必须
把这件事显式打出来，否则用户会以为语义检索正常。
"""

from __future__ import annotations

import importlib.util
import os
import socket
import sys
from dataclasses import dataclass

from dotenv import load_dotenv

from facta import __version__
from facta.core.llm import PROVIDERS
from facta.knowledge.knowledge_base import EMBED_PROVIDERS, configured_embed_provider
from facta.paths import (
    DATA_ROOT,
    GRAPH_PATH,
    IS_SOURCE_INSTALL,
    NOTES_DIR,
    SKILLS_DIR,
    WORKSPACE_ROOT,
)
from facta.tools.registry import approval_policy
from facta.tools.sandbox import detect_backend, sandbox_level

OK = "ok"
WARN = "warn"
FAIL = "fail"

TEACHING_PROVIDERS = ("mock", "echo", "repeat")
_LABELS = {OK: "通过", WARN: "警告", FAIL: "失败"}


@dataclass(frozen=True)
class Check:
    """单条检查结果：状态 + 事实描述 + 可选修复命令。"""

    name: str
    status: str
    detail: str
    fix: str | None = None


def _module_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _install_name() -> str:
    return "源码（仓库）" if IS_SOURCE_INSTALL else "wheel"


def _install_command(extras: str = "web") -> str:
    """按安装形态给可执行的装依赖命令（源码 editable / wheel extras）。"""
    if IS_SOURCE_INSTALL:
        return f'python -m pip install -e ".[{extras}]"'
    # PyPI 上还没有 facta 包（ER-08）：wheel 用户只能装本地文件，不能写包名。
    return f'python -m pip install "<你的 wheel 路径>[{extras}]"'


def _demo_command() -> str:
    """无 key 时的最短路径：一条命令灌示例 + 起 mock。"""
    return "python -m facta demo" if IS_SOURCE_INSTALL else "facta demo"


def _web_provider() -> str:
    """Web 入口实际会用的 provider（与 server/__main__.py 同口径）。"""
    return os.environ.get("FACTA_PROVIDER") or os.environ.get("AGENT_PROVIDER", "deepseek")


def _check_python() -> Check:
    version = f"{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}"
    if tuple(sys.version_info[:2]) < (3, 11):
        return Check(
            "Python 版本",
            FAIL,
            f"当前 {version}，低于要求的 3.11",
            "安装 Python 3.11 或 3.12 后重建 .venv：python3.12 -m venv .venv",
        )
    if tuple(sys.version_info[:2]) >= (3, 13):
        return Check(
            "Python 版本",
            WARN,
            f"当前 {version}；Facta 只验证到 3.12，3.13+ 依赖兼容性未确认",
            "推荐用 Python 3.12（3.11 也支持）：python3.12 -m venv .venv 并激活，"
            '再按原方式重装：源码 python -m pip install -e ".[web]"；'
            'wheel python -m pip install "<你的 wheel 路径>[web]"',
        )
    return Check("Python 版本", OK, f"当前 {version}（要求 3.11+，CI 验证 3.12）")


def _check_base_deps() -> Check:
    missing = [name for name in ("openai", "dotenv") if not _module_available(name)]
    if missing:
        return Check(
            "基础依赖",
            FAIL,
            f"缺少 {', '.join(missing)}",
            _install_command("web"),
        )
    return Check("基础依赖", OK, "openai、python-dotenv 已安装")


def _check_web_deps() -> Check:
    missing = [name for name in ("fastapi", "uvicorn") if not _module_available(name)]
    if missing:
        return Check(
            "Web 依赖",
            FAIL,
            f"缺少 {', '.join(missing)}，Web 服务无法启动",
            _install_command("web"),
        )
    return Check("Web 依赖", OK, "fastapi、uvicorn 已安装")


def _check_rag_deps() -> Check:
    impacts = {
        "chromadb": "语义检索降级为词袋（向量不落盘）",
        "httpx": "HTTP MCP 客户端不可用",
        "html2text": "fetch_web 网页抓取不可用",
    }
    missing = [name for name in impacts if not _module_available(name)]
    if missing:
        detail = "；".join(f"缺 {name} → {impacts[name]}" for name in missing)
        return Check(
            "RAG 可选依赖",
            WARN,
            f"{detail}。不影响启动与 mock 对话",
            _install_command("rag"),
        )
    return Check("RAG 可选依赖", OK, "chromadb、httpx、html2text 已安装")


def _check_env_file() -> Check:
    env_path = WORKSPACE_ROOT / ".env"
    if env_path.exists():
        return Check(".env 配置", OK, f"已找到 {env_path}")
    if IS_SOURCE_INSTALL:
        detail = "未找到 .env；没有 shell 导出的 key 时只能走 mock"
        fix = "cp .env.example .env"
    else:
        detail = "未找到 .env；wheel 安装没有示例模板，没有 shell 导出的 key 时只能走 mock"
        fix = (
            "在当前目录创建 .env，写入 DEEPSEEK_API_KEY=sk-...；"
            "或直接 export DEEPSEEK_API_KEY=sk-..."
        )
    return Check(".env 配置", WARN, detail, fix)


def _check_llm_key() -> Check:
    provider = _web_provider()
    lines = [f"Web（FACTA_PROVIDER）: {provider}"]
    status = OK
    fix: str | None = None

    if provider in TEACHING_PROVIDERS:
        lines.append("教学模型，无需 API key")
    else:
        cfg = PROVIDERS.get(provider)
        if cfg is None:
            status = FAIL
            lines.append("未知供应商")
            fix = f"把 FACTA_PROVIDER 改成 {', '.join(sorted(PROVIDERS))} 或 mock"
        else:
            key_name = f"{cfg['prefix']}_API_KEY"
            if os.environ.get(key_name):
                lines.append(f"{key_name} 已配置")
            else:
                status = FAIL
                lines.append(f"缺 {key_name}，Web 启动会直接报错")
                fix = (
                    f"在 .env 填 {key_name}（或 export {key_name}=...）；"
                    f"或先运行 {_demo_command()} 一键看演示"
                )

    # CLI 省略供应商时默认 deepseek-flash，与 Web 默认值不同——单独标注，
    # 但只有 Web 主路径缺 key 才算失败（mock 用户不该被 CLI 默认值挡住）。
    cli_cfg = PROVIDERS.get("deepseek-flash")
    if cli_cfg is not None:
        cli_key = f"{cli_cfg['prefix']}_API_KEY"
        if os.environ.get(cli_key):
            lines.append(f"CLI 默认 deepseek-flash: {cli_key} 已配置")
        else:
            lines.append(
                f"CLI 默认 deepseek-flash 需要 {cli_key}；当前未配置，"
                "直接运行 `python -m facta` 会报错"
            )
            if status == OK:
                status = WARN
                fix = f"在 .env 填 {cli_key}，或运行 {_demo_command()} 先看演示"

    return Check("LLM key", status, "；".join(lines), fix)


def _check_embedding() -> Check:
    """embedding key 与 RAG 模式单独一条：这是最容易静默降级的配置。"""
    provider = _web_provider()
    if provider in TEACHING_PROVIDERS:
        return Check(
            "Embedding / RAG",
            OK,
            f"{provider} 教学模式固定使用词袋嵌入（预期行为，无需 embedding key）",
        )

    name = configured_embed_provider()
    cfg = EMBED_PROVIDERS.get(name)
    if cfg is None:
        return Check(
            "Embedding / RAG",
            FAIL,
            f"未知的 FACTA_EMBED_PROVIDER={name}",
            f"改成 {', '.join(sorted(EMBED_PROVIDERS))}",
        )

    key_name = f"{cfg['prefix']}_API_KEY"
    missing = []
    if not os.environ.get(key_name):
        missing.append(f"缺 {key_name}")
    if not _module_available("chromadb"):
        missing.append("未安装 [rag]（chromadb）")
    if missing:
        return Check(
            "Embedding / RAG",
            WARN,
            f"{name}：{'；'.join(missing)} → 检索降级为词袋，仅影响检索质量，对话仍可用",
            f"在 .env 配 {key_name}；并执行 {_install_command('rag')}",
        )
    return Check(
        "Embedding / RAG",
        OK,
        f"{name}：{key_name} 已配置、chromadb 已安装 → 语义检索可用",
    )


def _check_data_dir() -> Check:
    try:
        DATA_ROOT.mkdir(parents=True, exist_ok=True)
        probe = DATA_ROOT / ".doctor-write-test"
        try:
            probe.write_text("ok", encoding="utf-8")
        finally:
            probe.unlink(missing_ok=True)
    except OSError as exc:
        return Check(
            "数据目录",
            FAIL,
            f"{DATA_ROOT} 不可写：{exc}",
            "设置 FACTA_DATA_DIR 指向可写目录，或修正目录权限",
        )
    if os.environ.get("FACTA_DATA_DIR"):
        source = "FACTA_DATA_DIR"
    elif IS_SOURCE_INSTALL:
        source = "源码默认仓库内 data/"
    else:
        source = "wheel 默认 ~/.facta/data"
    return Check("数据目录", OK, f"{DATA_ROOT} 可写（来源：{source}）")


def _check_corpus() -> Check:
    notes = list(NOTES_DIR.glob("*.md")) if NOTES_DIR.exists() else []
    skills = list(SKILLS_DIR.glob("*.md")) if SKILLS_DIR.exists() else []
    graph = "存在" if GRAPH_PATH.exists() else "缺失"
    detail = f"笔记 {len(notes)} 篇 / 技能 {len(skills)} 个 / graph.json {graph}"

    if not notes and not skills:
        if IS_SOURCE_INSTALL:
            return Check(
                "演示语料",
                WARN,
                f"{detail}；空数据根（新建 FACTA_DATA_DIR 时需自行放入语料与技能）",
                "从仓库 data/notes 与 data/skills 复制演示资产，或运行 "
                f"{_demo_command()} 在独立演示根里灌示例",
            )
        return Check(
            "演示语料",
            OK,
            f"{detail}；wheel 安装默认空数据根（正常），不影响启动；"
            f"可运行 {_demo_command()} 一键灌入示例笔记/技能",
        )
    if not skills:
        fix = (
            "从仓库 data/skills 复制 4 个内置技能到当前数据根"
            if IS_SOURCE_INSTALL
            else f"把技能 .md 文件放入 {SKILLS_DIR}（格式见 docs/configuration.md）"
        )
        return Check(
            "演示语料",
            WARN,
            f"{detail}；无技能文件，任务委派没有可选技能",
            fix,
        )
    if not GRAPH_PATH.exists():
        return Check(
            "演示语料",
            WARN,
            f"{detail}；首次启动会全量抽取图谱（真模型会产生 token 费用）",
            "先用 mock 启动一次，或配好 key 后接受首次抽取",
        )
    return Check("演示语料", OK, detail)


def _check_port() -> Check:
    raw = os.environ.get("FACTA_SERVER_PORT", "8000")
    try:
        port = int(raw)
    except ValueError:
        return Check(
            "Web 端口",
            FAIL,
            f"FACTA_SERVER_PORT={raw!r} 不是整数",
            "设置 FACTA_SERVER_PORT=8000（或任意空闲端口）",
        )
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError as exc:
        return Check(
            "Web 端口",
            FAIL,
            f"127.0.0.1:{port} 不可用：{exc}",
            f"bash scripts/start.sh --port {port + 1}，或设 FACTA_SERVER_PORT={port + 1}"
            if IS_SOURCE_INSTALL
            else f"设 FACTA_SERVER_PORT={port + 1} 后重新运行 facta-server",
        )
    finally:
        sock.close()
    return Check("Web 端口", OK, f"127.0.0.1:{port} 可用（只绑本机，无鉴权）")


def _check_sandbox() -> Check:
    level = sandbox_level()
    if level == "none":
        return Check(
            "执行沙箱",
            WARN,
            "FACTA_SANDBOX=none：终端命令无文件围栏",
            "去掉 FACTA_SANDBOX=none（默认 workspace-write）",
        )
    if level == "container":
        return Check(
            "执行沙箱",
            WARN,
            "container 档尚未实现，本版按 workspace-write 探测后端",
        )
    backend = detect_backend()
    if backend is None:
        return Check(
            "执行沙箱",
            WARN,
            f"{level}：本机无可用沙箱后端，终端命令将原样执行（诚实降级）",
            "Linux 可安装 bubblewrap（bwrap）；macOS 自带 sandbox-exec",
        )
    return Check("执行沙箱", OK, f"{level}，后端 {backend}")


def _check_approval() -> Check:
    policy = approval_policy()
    if policy == "never":
        return Check(
            "确认策略",
            WARN,
            "never：所有工具调用跳过确认（仅建议无头/bot 场景）",
            "去掉 FACTA_APPROVAL_POLICY=never（默认 on-request）",
        )
    return Check("确认策略", OK, f"{policy}（默认 on-request）")


def _check_web_search() -> Check:
    if os.environ.get("BOCHA_API_KEY") or os.environ.get("TAVILY_API_KEY"):
        return Check("联网搜索", OK, "已配置搜索 key，web_search / fetch_web 会上工具菜单")
    return Check(
        "联网搜索",
        OK,
        "未配置（可选能力：联网工具不上菜单，不影响启动与对话）",
        "需要联网搜索时在 .env 填 TAVILY_API_KEY 或 BOCHA_API_KEY",
    )


def _collect_checks() -> list[Check]:
    """逐项跑探测；单项自身出错也记成「失败」，不拖垮整份报告。

    自检的价值在于把环境事实一次说清。某个探测因异常配置（如畸形 env）
    直接抛错时，若让异常冒出去，用户只会看到 traceback——其余检查结果
    一起丢了。这里把单项错误收成一条失败项，其余照常输出。
    """
    specs = (
        ("Python 版本", _check_python),
        ("基础依赖", _check_base_deps),
        ("Web 依赖", _check_web_deps),
        ("RAG 可选依赖", _check_rag_deps),
        (".env 配置", _check_env_file),
        ("LLM key", _check_llm_key),
        ("Embedding / RAG", _check_embedding),
        ("数据目录", _check_data_dir),
        ("演示语料", _check_corpus),
        ("Web 端口", _check_port),
        ("执行沙箱", _check_sandbox),
        ("确认策略", _check_approval),
        ("联网搜索", _check_web_search),
    )
    checks: list[Check] = []
    for name, probe in specs:
        try:
            checks.append(probe())
        except Exception as exc:  # noqa: BLE001  # 单项探测失败不能拖垮整份自检
            checks.append(
                Check(
                    name,
                    FAIL,
                    f"自检项执行出错：{type(exc).__name__}: {exc}",
                    "把这一行贴到 issue；先运行 python -m facta demo 看演示",
                )
            )
    return checks


def main() -> int:
    """运行全部检查并打印报告；返回进程退出码（0=无失败项）。"""
    load_dotenv(WORKSPACE_ROOT / ".env")
    checks = _collect_checks()

    print(f"Facta v{__version__} 环境自检")
    print(f"工作目录：{WORKSPACE_ROOT}")
    print(f"安装方式：{_install_name()}")
    print()
    for check in checks:
        print(f"[{_LABELS[check.status]}] {check.name}：{check.detail}")
        if check.fix and check.status != OK:
            print(f"        修复：{check.fix}")

    failed = sum(1 for check in checks if check.status == FAIL)
    warned = sum(1 for check in checks if check.status == WARN)
    print()
    if failed:
        print(f"结果：{failed} 项失败、{warned} 项警告。按上面的修复建议处理后重跑 doctor。")
        print(f"提示：没有 API key 时先看演示：{_demo_command()}")
        return 1
    if warned:
        print(f"结果：全部必需项通过，{warned} 项警告（能力可能降级，见上）。")
    else:
        print("结果：全部检查通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
