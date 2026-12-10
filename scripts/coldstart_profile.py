#!/usr/bin/env python3
"""Facta 冷启动逐段计时（mock / Web，可重复）。

口径：从子进程解释器启动到 `GET /api/tasks` 首次 200（首条任务可用）。
安装后的 wheel 与源码树都能跑；数据根用 `facta demo` 同一套示例数据。

用法：
    python scripts/coldstart_profile.py --runs 5
    python scripts/coldstart_profile.py --data-dir /tmp/facta-cold --json

输出：分段表（中位数 / 占比）+ 原始 JSON。父进程记录墙钟，子进程记录内部分段。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

_T0 = time.perf_counter()
_T0_WALL = time.time()

# 阶段名 → 展示名（顺序即表中顺序）
STAGE_LABELS = [
    ("00_boot", "解释器启动（父进程 spawn → 脚本首行）"),
    ("01_import", "import（uvicorn/dotenv/facta/FastAPI）"),
    ("02_config", "配置加载（load_dotenv + provider）"),
    ("03_skill_scan", "技能扫描（data/skills/*.md）"),
    ("04_index_memory", "索引/记忆初始化（embedder/KB/图谱/会话/MCP）"),
    ("05_service_bind", "服务装配与绑定（create_app + uvicorn listen）"),
    ("06_frontend", "前端资源（首个 /api/status + 首页/JS/CSS）"),
]


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _get(port: int, path: str) -> tuple[int, int, float]:
    start = time.perf_counter()
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as resp:
        body = resp.read()
        return resp.status, len(body), time.perf_counter() - start


def _timed(name: str, sink: dict[str, float], fn):
    def wrapper(*args, **kwargs):
        start = time.perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            sink[name] = sink.get(name, 0.0) + (time.perf_counter() - start)

    return wrapper


def child(data_dir: str) -> None:
    os.environ["FACTA_DATA_DIR"] = data_dir
    os.environ["FACTA_USER_MEMORY"] = str(Path(data_dir) / "user.md")
    os.environ["MCP_SERVERS"] = str(Path(data_dir) / "mcp_servers.json")
    os.environ["FACTA_AGENT_WORKSPACE"] = data_dir
    os.environ["FACTA_PROVIDER"] = "mock"
    # 与 `facta demo` 的隔离缝一致：不把用户 .env 里的联网/路由 key 带进基准
    for key in ("BOCHA_API_KEY", "TAVILY_API_KEY", "JEV_API_KEY"):
        os.environ[key] = ""

    rows: dict[str, float] = {}
    marks: dict[str, float] = {}

    def mark(name: str) -> None:
        marks[name] = time.perf_counter()

    def since(name: str, start_mark: str) -> None:
        rows[name] = time.perf_counter() - marks[start_mark]

    rows["00_boot"] = _T0_WALL - float(os.environ.get("FACTA_PROFILE_SPAWN_WALL", _T0_WALL))

    # ---- 1. import ----
    mark("import")
    import uvicorn  # noqa: F401
    from dotenv import load_dotenv

    from facta import __version__  # noqa: F401
    from facta.demo import prepare
    from facta.orchestrator import assemble as assemble_mod
    from facta.server.app import create_app

    since("01_import", "import")

    # ---- 2. 配置 ----
    mark("config")
    load_dotenv()
    provider = os.environ.get("FACTA_PROVIDER") or "mock"
    since("02_config", "config")

    # 示例数据落盘不计入六段（demo 安装前的一次性动作）
    prepare(Path(data_dir), force=False)

    # ---- 3/4. 装配：技能扫描 + 索引/记忆/MCP（函数级插桩）----
    parts: dict[str, float] = {}
    patches = {
        "cleanup_stale_worktrees": "worktree_cleanup",
        "get_embedder": "embedder",
        "get_llm": "llm_chain",
        "KnowledgeBase": "kb_construct",
        "sync_notes": "kb_sync",
        "sync_graph": "graph_sync",
        "SessionStore": "sessions",
        "get_web_search": "web_client",
        "TodoStore": "todos",
        "AuditLog": "audit",
        "load_server_specs": "mcp_config",
        "assemble_servers": "mcp_connect",
        "load_skills": "skill_scan",
        "SkillInstallStore": "skill_install",
    }
    originals = {}
    for name, label in patches.items():
        if hasattr(assemble_mod, name):
            originals[name] = getattr(assemble_mod, name)
            setattr(assemble_mod, name, _timed(label, parts, originals[name]))

    graph_cls = assemble_mod.GraphStore
    orig_graph_load = graph_cls.load.__func__

    def graph_load(cls, *args, **kwargs):
        start = time.perf_counter()
        try:
            return orig_graph_load(cls, *args, **kwargs)
        finally:
            parts["graph_load"] = parts.get("graph_load", 0.0) + (time.perf_counter() - start)

    graph_cls.load = classmethod(graph_load)

    mark("assemble")
    ctx = assemble_mod.assemble(provider)
    assemble_total = time.perf_counter() - marks["assemble"]
    rows["03_skill_scan"] = parts.get("skill_scan", 0.0)
    rows["04_index_memory"] = max(0.0, assemble_total - rows["03_skill_scan"])
    detail = {key: round(value, 5) for key, value in parts.items()}

    # ---- 5. create_app + uvicorn 绑定 ----
    mark("app")
    app = create_app(ctx)
    create_app_s = time.perf_counter() - marks["app"]

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    mark("bind")
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            raise RuntimeError("uvicorn 启动线程提前退出")
        time.sleep(0.001)
    bind_s = time.perf_counter() - marks["bind"]
    rows["05_service_bind"] = create_app_s + bind_s

    # ---- 6. 前端资源 ----
    mark("front")
    api_status = _get(port, "/api/status")
    api_tasks = _get(port, "/api/tasks")
    index = _get(port, "/")
    js = _get(port, "/composer.js")
    css = _get(port, "/style.css")
    front_s = time.perf_counter() - marks["front"]
    rows["06_frontend"] = front_s

    server.should_exit = True
    thread.join(timeout=5)

    print(json.dumps({
        "python": sys.version.split()[0],
        "version": __version__,
        "provider": provider,
        "total": time.perf_counter() - _T0,
        "stages": rows,
        "detail": detail,
        "http": {
            "api_status_ms": round(api_status[2] * 1000, 2),
            "api_tasks_ms": round(api_tasks[2] * 1000, 2),
            "index_html_ms": round(index[2] * 1000, 2),
            "composer_js_ms": round(js[2] * 1000, 2),
            "style_css_ms": round(css[2] * 1000, 2),
            "bytes": api_status[1] + api_tasks[1] + index[1] + js[1] + css[1],
        },
        "status": {"api_status": api_status[0], "api_tasks": api_tasks[0], "index": index[0]},
    }, ensure_ascii=False))


def parent(data_dir: str, runs: int) -> None:
    samples = []
    for i in range(runs):
        env = os.environ.copy()
        env["FACTA_PROFILE_SPAWN_WALL"] = str(time.time())
        proc = subprocess.run(
            [sys.executable, os.path.abspath(__file__), "--child", "--data-dir", data_dir],
            capture_output=True, text=True, env=env, timeout=120,
        )
        if proc.returncode != 0:
            print(proc.stdout)
            print(proc.stderr, file=sys.stderr)
            raise SystemExit(f"子进程失败（run {i}）")
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        samples.append(payload)
        print(f"run {i}: total={payload['total']:.3f}s", flush=True)

    medians: dict[str, float] = {}
    keys = [k for k, _ in STAGE_LABELS]
    for key in keys:
        medians[key] = statistics.median(item["stages"][key] for item in samples)
    total = sum(medians.values())

    print("\n| 阶段 | 中位耗时 (ms) | 占比 |\n|---|---:|---:|")
    for key, label in STAGE_LABELS:
        print(f"| {label} | {medians[key] * 1000:.1f} | {medians[key] / total * 100:.1f}% |")
    print(f"| **合计** | **{total * 1000:.1f}** | 100.0% |")

    print("\n装配细分（中位，ms）：")
    detail_keys = sorted({k for item in samples for k in item["detail"]})
    detail_med = {
        k: statistics.median(item["detail"].get(k, 0.0) for item in samples) for k in detail_keys
    }
    for key, value in sorted(detail_med.items(), key=lambda kv: kv[1], reverse=True):
        print(f"- {key}: {value * 1000:.2f}")

    print("\n原始 JSON：")
    print(json.dumps({"runs": samples, "medians": medians, "total": total}, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--data-dir", default=None, help="演示数据根（缺省临时目录）")
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    data_dir = args.data_dir or tempfile.mkdtemp(prefix="facta-coldstart-")
    if args.child:
        child(data_dir)
    else:
        parent(data_dir, args.runs)


if __name__ == "__main__":
    main()
