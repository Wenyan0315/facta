"""浏览器冒烟（ADR 094 R08 / 118）：关键链路在真浏览器里过一遍。

- 聊天页加载，环境徽章可见（093 的 /api/status → sidebar 链路）；
- fork 按钮点击后会话清单 +1（093 把 085 的 fork 接进界面）；
- memory 面板加载出分组标题（fw 构建产物真被伺服）；
- 任务面板委派 → 待确认卡 → 批准 → done（118 验收钉子①，另起带技能的服务）。

playwright 未装或 chromium 缺席时本地整模块 skip，不挡三门；CI 用
`FACTA_REQUIRE_BROWSER=1` 把这两种情况判成失败（不再靠 skip 过关），
并开 trace：失败时每张页面落截图 + trace.zip 供 artifact 下载。
"""

import io
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
import zipfile
from contextlib import suppress
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

# CI 必跑：缺 playwright 时直接失败（本地仍 skip，不挡日常开发）。
if os.environ.get("FACTA_REQUIRE_BROWSER") == "1":
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError as exc:
        pytest.fail(f"CI 要求浏览器冒烟必跑，但 playwright 未安装：{exc}", pytrace=False)
else:
    pytest.importorskip("playwright.sync_api", reason="playwright 未装：浏览器冒烟跳过")

from playwright.sync_api import TimeoutError as PlaywrightTimeout  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

# 子进程引导脚本：最小 AppContext（与 test_app._make_ctx 同款最小面，
# 第二次出现，不抽共享模块）——冒烟只过 HTTP 壳，不需要 assemble 的重副作用。
_BOOT = """
import os
import sys
from pathlib import Path

import uvicorn

from facta.core.llm import ScriptedLLM
from facta.core.types import Message
from facta.memory.store import SessionStore
from facta.memory.todos import TodoStore
from facta.orchestrator.agent import Agent
from facta.orchestrator.assemble import AppContext, ensure_persona
from facta.server.app import create_app
from facta.tools.registry import ToolRegistry

root = Path(sys.argv[1])


def build_agent(session, repo_root=None):
    agent = Agent(name="browser-smoke", system_prompt="测试人设", registry=ToolRegistry())
    ensure_persona(session, agent)
    return agent


ctx = AppContext(
    provider=os.environ.get("FACTA_BOOT_PROVIDER", "mock"),
    ledger=None,
    embedder=None,
    llm=ScriptedLLM([Message(role="assistant", content="你好！")]),
    internal_llm=ScriptedLLM([]),
    kb=None,
    store=SessionStore(root / "sessions"),
    build_agent=build_agent,
    todos=TodoStore(root / "todos.json"),
)
uvicorn.run(create_app(ctx), host="127.0.0.1", port=int(sys.argv[2]), log_level="warning")
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


_READY_DEADLINE = 30.0   # 启动就绪窗口；CI 慢机上 10s 偶发不够（IR-20261201-01）
_STOP_GRACE = 15.0       # SIGTERM 后等子进程自退；超时才 kill，不再直接抛 TimeoutExpired
_RUN_TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
# 超时现场转储目录：CI 失败时整目录上传 artifact（见 .github/workflows/ci.yml）
_ARTIFACT_DIR = Path(os.environ.get("FACTA_BROWSER_ARTIFACTS", "artifacts/browser"))
# CI 必跑：缺 playwright/chromium 判失败而不是 skip；trace 只在需要时录，本地零开销。
_REQUIRE_BROWSER = os.environ.get("FACTA_REQUIRE_BROWSER") == "1"
_TRACE_BROWSER = os.environ.get("FACTA_BROWSER_TRACE") == "1"


def _dump_page_failure(pages: list, tag: str) -> None:
    """失败现场：还开着的页面各落一张截图 + 一份 trace（trace 未开录则只截图）。"""
    out = _ARTIFACT_DIR / tag
    for index, page in enumerate(pages):
        if page.is_closed():
            continue
        try:
            out.mkdir(parents=True, exist_ok=True)
        except OSError:
            return
        with suppress(Exception):
            page.screenshot(path=str(out / f"page{index}.png"), full_page=True)
        if _TRACE_BROWSER:
            with suppress(Exception):
                page.context.tracing.stop(path=str(out / f"page{index}-trace.zip"))


def _wait_ready(
    base: str, proc: subprocess.Popen, path: str, log_path: Path | None = None,
) -> None:
    """轮询到子进程 HTTP 就绪；进程提前退出或超时都如实报错。"""
    deadline = time.monotonic() + _READY_DEADLINE
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            if proc.stdout:
                tail = proc.stdout.read()
            elif log_path is not None:
                tail = log_path.read_text(encoding="utf-8", errors="replace")
            else:
                tail = ""
            raise RuntimeError(f"服务器子进程提前退出：\n{tail}")
        try:
            if urllib.request.urlopen(f"{base}{path}", timeout=1).status == 200:
                return
        except OSError:
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError(f"服务器子进程 {_READY_DEADLINE:g}s 未就绪：{path}")


def _stop(proc: subprocess.Popen) -> None:
    """先礼后兵：terminate 等 _STOP_GRACE，仍在跑就 kill。

    IR-20261201-01：原 `wait(timeout=5)` 在 CI 上偶发 TimeoutExpired，把用例判成
    ERROR；这里把「关不干净」变成可恢复的强制退出，仍保留最长等待上限。
    """
    proc.terminate()
    try:
        proc.wait(timeout=_STOP_GRACE)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _click_action(page, name: str) -> None:
    """点一个验收裁决按钮；超时后重载再试一次。

    IR-20261201-01：CI 上偶发「按钮已渲染但点不中」（30s 超时，根因未定，
    疑似渲染抖动叠加慢机）。重试一次可区分偶发与真故障——真故障仍显式失败，
    不吞错。重载后状态以服务端为准，不会改变断言事实。
    """
    button = page.get_by_role("button", name=name, exact=True)
    for attempt in range(2):
        try:
            button.click(timeout=15000)
        except PlaywrightTimeout:
            if attempt:
                raise
            page.reload()
            page.wait_for_load_state("load")
        else:
            return


@pytest.fixture(scope="module")
def server(tmp_path_factory, wt_git_repo):
    """起一台真服务器（子进程 uvicorn，数据根指 tmp）——冒烟要过真 HTTP 与真静态文件。

    ER-03：子进程里 conftest 的 monkeypatch 不生效，未绑定项目的任务会按
    默认工作区开 worktree。`FACTA_AGENT_WORKSPACE` 显式指向 session 级临时
    Git 仓，浏览器测试不再往开发者真实仓库登记 worktree/分支。
    """
    root = tmp_path_factory.mktemp("browser")
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-c", _BOOT, str(root), str(port)],
        env={
            **os.environ,
            "FACTA_DATA_DIR": str(root),
            "FACTA_USER_MEMORY": str(root / "user.md"),
            "FACTA_AGENT_WORKSPACE": str(wt_git_repo),
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"
    _wait_ready(base, proc, "/api/status")
    try:
        yield base
    finally:
        _stop(proc)


@pytest.fixture(scope="module")
def degraded_server(tmp_path_factory, wt_git_repo):
    """带语义检索降级的服务器：provider 非 mock、embedding 缺 key。

    ER-13：mock 档的 bow 是教学模式（rag_reason=None），不算降级；这条路径
    必须用真模型 provider 才能让 /api/status 给出降级原因。
    """
    root = tmp_path_factory.mktemp("browser-rag")
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-c", _BOOT, str(root), str(port)],
        env={
            **os.environ,
            "FACTA_DATA_DIR": str(root),
            "FACTA_USER_MEMORY": str(root / "user.md"),
            "FACTA_AGENT_WORKSPACE": str(wt_git_repo),
            "FACTA_BOOT_PROVIDER": "deepseek",
            "FACTA_EMBED_PROVIDER": "openai",
            "OPENAI_API_KEY": "",
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"
    _wait_ready(base, proc, "/api/status")
    try:
        yield base
    finally:
        _stop(proc)


class _TracedBrowser:
    """包一层 `new_page`：按需开 trace，并登记页面供失败转储。"""

    def __init__(self, browser):
        self._browser = browser
        self.pages: list = []

    def new_page(self, **kwargs):
        page = self._browser.new_page(**kwargs)
        if _TRACE_BROWSER:
            with suppress(Exception):
                page.context.tracing.start(screenshots=True, snapshots=True)
        self.pages.append(page)
        return page

    def __getattr__(self, name):
        return getattr(self._browser, name)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            msg = f"chromium 未安装（playwright install chromium）：{e}"
            if _REQUIRE_BROWSER:
                pytest.fail(f"CI 要求浏览器冒烟必跑，但启动失败：{msg}", pytrace=False)
            pytest.skip(msg)
        traced = _TracedBrowser(b)
        try:
            yield traced
        finally:
            b.close()


@pytest.fixture(autouse=True)
def _dump_browser_failure(request, browser):
    """用例失败时把打开中的页面截图 + trace 落盘；通过则清空登记。"""
    yield
    report = getattr(request.node, "rep_call", None)
    if report is not None and report.failed:
        _dump_page_failure(browser.pages, request.node.name)
    browser.pages.clear()


def test_chat_page_shows_env_badge(server, browser):
    page = browser.new_page()
    page.goto(f"{server}/chat")
    page.wait_for_function(
        "document.querySelector('#env-badge').textContent.includes('沙箱')"
    )
    assert "确认" in page.inner_text("#env-badge")
    page.close()


def test_navigation_shows_mock_badge_on_every_page(server, browser):
    # PROD-P0-02：mock 档要在任意页面持续可见，而不只在对话页/设置里。
    page = browser.new_page()
    page.goto(f"{server}/tasks")
    badge = page.wait_for_selector('[data-testid="mock-badge"]', state="visible")
    assert "演示模式" in (badge.inner_text() or "")
    assert "模拟" in (badge.get_attribute("title") or "")
    page.close()


def test_navigation_hides_mock_badge_for_real_provider(degraded_server, browser):
    # 真模型档不能冒充演示；徽章保持隐藏。
    page = browser.new_page()
    page.goto(f"{degraded_server}/tasks")
    page.wait_for_selector("facta-navigation", state="attached")
    assert page.locator('[data-testid="mock-badge"]').is_hidden()
    page.close()


@pytest.mark.parametrize("task_server", ["entry"], indirect=True)
def test_workbench_entry_delegates_through_compose(task_server, browser):
    """信息架构第二批：/ 直接是任务工作台；委派统一走 /compose，成功后进任务详情。

    代码交付入口页已下线：仓库预检由 /compose 的项目选择与创建时的服务端校验承担。
    独占一台 server（param=entry）：真建任务，不污染共享 chat server 的脚本队列。
    """
    base, repo = task_server
    name = f"entry-{uuid.uuid4().hex[:8]}"
    _json_request(f"{base}/api/projects", {"name": name, "repo_root": str(repo)})
    page = browser.new_page()
    page.goto(base)
    page.locator(".tc-hero h1").wait_for()
    assert page.locator(".tc-hero h1").inner_text() == "任务"
    assert page.get_by_test_id("quick-chat-entry").is_visible()

    page.locator(".tc-new-task").click()
    page.wait_for_url("**/compose")
    page.locator("#composer.is-task").wait_for()
    option = f'#task-project option[value="registered:{name}"]'
    page.locator(option).wait_for(state="attached")
    page.select_option("#task-project", f"registered:{name}")

    goal = "读一下仓库并说明当前状态"
    page.fill("#input", goal)
    page.locator("#send").click()
    page.wait_for_url("**/tasks?task=*")
    task_id = parse_qs(urlsplit(page.url).query)["task"][0]
    detail = _json_request(f"{base}/api/tasks/{task_id}")
    assert detail["goal"] == goal
    assert Path(detail["repo_root"]).resolve() == repo.resolve()

    page.goto(base)
    page.locator(f'[data-testid="task-card"][data-task-id="{task_id}"]').wait_for()
    page.close()


def test_env_badge_shows_rag_degradation(degraded_server, browser):
    # ER-13：语义检索降级不能只活在日志/doctor；侧栏徽章要显示降级与原因
    page = browser.new_page()
    page.goto(f"{degraded_server}/chat")
    page.wait_for_function(
        "document.querySelector('#env-badge').textContent.includes('检索 词袋（降级）')"
    )
    title = page.get_attribute("#env-badge", "title") or ""
    assert title.startswith("语义检索降级：")
    assert "OPENAI_API_KEY" in title
    assert page.evaluate(
        "document.querySelector('#env-badge').classList.contains('env-badge-degraded')"
    )
    page.close()


def test_fork_button_adds_session_copy(server, browser):
    urllib.request.urlopen(urllib.request.Request(f"{server}/api/sessions", method="POST"))
    page = browser.new_page()
    page.goto(f"{server}/chat")
    page.wait_for_selector("#session-list li button[title^='fork']", state="attached")
    before = len(page.query_selector_all("#session-list li"))
    page.hover("#session-list li")   # 行内操作按钮 hover 才显示（style.css 有意设计）
    page.click("#session-list li button[title^='fork']")
    page.wait_for_function(
        f"document.querySelectorAll('#session-list li').length === {before + 1}"
    )
    page.close()


def test_memory_page_lists_groups(server, browser):
    page = browser.new_page()
    page.goto(f"{server}/memory")
    page.wait_for_selector("h3.memory-group-title")
    assert "决定与理由" in page.inner_text("body")
    page.close()


def test_memory_page_loading_state_announces_progress(server, browser):
    """加载态：请求未返回时明确说「正在加载记忆…」，而不是一句「加载中」。"""
    page = browser.new_page()
    page.add_init_script("""
      const realFetch = window.fetch.bind(window);
      window.fetch = (url, opts) => {
        if (String(url).endsWith('/api/learned')) {
          return new Promise((resolve) => {
            window.__releaseMemory = () => resolve(realFetch(url, opts));
          });
        }
        return realFetch(url, opts);
      };
    """)
    page.goto(f"{server}/memory")
    page.get_by_text("正在加载记忆…").wait_for()
    # 加载文案可能先于 /api/learned 请求渲染；等拦截钩子就位再放行，避免竞态。
    page.wait_for_function("typeof window.__releaseMemory === 'function'")
    page.evaluate("window.__releaseMemory()")
    page.wait_for_selector("h3.memory-group-title")
    page.get_by_text("正在加载记忆…").wait_for(state="detached")
    page.close()


def test_memory_page_load_failure_is_actionable_and_retryable(server, browser):
    """失败态：说清失败原因与下一步，并且「重试」真的能把页面救回来。"""
    page = browser.new_page()
    calls = {"n": 0}

    def handle(route):
        calls["n"] += 1
        if calls["n"] == 1:
            route.fulfill(
                status=503,
                content_type="application/json",
                body=json.dumps({
                    "detail": "记忆文件不可读：/tmp/learned/constraints.md（Permission denied）。"
                              "请检查该文件或所在目录权限，然后重试。",
                }),
            )
        else:
            route.continue_()

    page.route("**/api/learned", handle)
    page.goto(f"{server}/memory")
    alert = page.locator('[role="alert"]')
    alert.wait_for()
    text = alert.inner_text()
    assert "记忆加载失败" in text
    assert "请确认服务仍在运行" in text
    assert "权限" in text
    page.get_by_role("button", name="重试").click()
    page.wait_for_selector("h3.memory-group-title")
    page.close()


def test_memory_page_empty_state_guides_next_action(server, browser):
    """空态：告诉用户记忆从哪来，并给出对话/任务两个入口。"""
    page = browser.new_page()
    page.goto(f"{server}/memory")
    empty = page.locator(".notes-banner", has_text="还没有记忆")
    empty.wait_for()
    assert empty.locator('a[href="/chat"]').count() == 1
    assert empty.locator('a[href="/tasks"]').count() == 1
    assert "对话" in empty.inner_text() and "任务" in empty.inner_text()
    page.close()


def test_memory_page_write_blocked_is_actionable(server, browser):
    """阻塞态：磁盘/权限不可写时给出可行动文案，并允许重新载入。"""
    page = browser.new_page()

    def handle(route):
        if route.request.method == "PUT":
            route.fulfill(
                status=503,
                content_type="application/json",
                body=json.dumps({
                    "detail": "记忆文件不可写：/tmp/learned/constraints.md（Permission denied）。"
                              "请检查该文件或所在目录权限，然后重试。",
                }),
            )
        else:
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps([{
                    "category": "constraints", "id": "abc12345",
                    "date": "2026-12-10", "content": "唯一",
                }]),
            )

    page.route("**/api/learned**", handle)
    page.goto(f"{server}/memory")
    entry = page.locator(".memory-entry")
    entry.wait_for()
    entry.hover()   # 条目操作按钮 hover 才显示（style.css 有意设计）
    page.get_by_role("button", name="编辑", exact=True).click()
    page.locator("textarea").fill("改过的内容")
    page.get_by_role("button", name="保存", exact=True).click()
    alert = page.locator('[role="alert"]')
    alert.wait_for()
    text = alert.inner_text()
    assert "记忆文件不可写" in text and "请检查" in text
    page.get_by_role("button", name="重新载入").wait_for()
    page.close()


def test_mcp_page_loads_manifest(server, browser):
    """106 第五入口：MCP 面板加载出清单信息（断言常驻文案，不依赖清单内容）。"""
    page = browser.new_page()
    page.goto(f"{server}/mcp")
    page.wait_for_function("document.querySelector('#mcp-root').textContent.includes('清单文件')")
    page.close()


def test_mcp_page_loading_state_announces_progress(server, browser):
    """加载态：请求未返回时明确说「正在加载 MCP 配置…」。"""
    page = browser.new_page()
    page.add_init_script("""
      const realFetch = window.fetch.bind(window);
      window.fetch = (url, opts) => {
        if (String(url).endsWith('/api/mcp')) {
          return new Promise((resolve) => {
            window.__releaseMcp = () => resolve(realFetch(url, opts));
          });
        }
        return realFetch(url, opts);
      };
    """)
    page.goto(f"{server}/mcp")
    page.get_by_text("正在加载 MCP 配置…").wait_for()
    # 加载文案可能先于 /api/mcp 请求渲染；等拦截钩子就位再放行，避免竞态。
    page.wait_for_function("typeof window.__releaseMcp === 'function'")
    page.evaluate("window.__releaseMcp()")
    page.get_by_text("清单文件：").wait_for()
    page.get_by_text("正在加载 MCP 配置…").wait_for(state="detached")
    page.close()


def test_mcp_page_load_failure_is_actionable_and_retryable(server, browser):
    """失败态：说清失败原因与下一步，「重试」能把页面救回来。"""
    page = browser.new_page()
    calls = {"n": 0}

    def handle(route):
        calls["n"] += 1
        if calls["n"] == 1:
            route.fulfill(
                status=503,
                content_type="application/json",
                body=json.dumps({
                    "detail": "MCP 清单文件不可读：/tmp/mcp_servers.json（Permission denied）。"
                              "请检查该文件或所在目录权限，然后重试。",
                }),
            )
        else:
            route.continue_()

    page.route("**/api/mcp", handle)
    page.goto(f"{server}/mcp")
    alert = page.locator('[role="alert"]')
    alert.wait_for()
    text = alert.inner_text()
    assert "MCP 配置加载失败" in text
    assert "请确认服务仍在运行" in text
    assert "权限" in text
    page.get_by_role("button", name="重试").click()
    page.get_by_text("清单文件：").wait_for()
    page.close()


def test_mcp_page_empty_state_guides_add(server, browser):
    """空态：告诉用户在哪里新增，而不是只说「暂无服务器」。"""
    page = browser.new_page()
    page.goto(f"{server}/mcp")
    empty = page.locator(".notes-banner", has_text="还没有配置 MCP 服务器")
    empty.wait_for()
    assert "接入本地命令或远程 URL" in empty.inner_text()
    page.get_by_role("button", name="＋ 新增服务器").wait_for()
    page.close()


def test_mcp_page_corrupt_manifest_is_read_only(server, browser):
    """阻塞态：清单损坏时不给任何写入口，只给修复路径。"""
    page = browser.new_page()
    page.route("**/api/mcp", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({
            "managed_path": "/tmp/mcp_servers.json",
            "effective_path": "/tmp/mcp_servers.json",
            "env_override": False,
            "hash": "",
            "parse_error": "Expecting value: line 1 column 1 (char 0)",
            "servers": [],
            "active": [],
        }),
    ))
    page.goto(f"{server}/mcp")
    alert = page.locator('[role="alert"]')
    alert.wait_for()
    text = alert.inner_text()
    assert "只读保护" in text and "修好或删除" in text
    assert page.get_by_role("button", name="＋ 新增服务器").count() == 0
    page.close()


def test_mcp_page_write_blocked_is_actionable(server, browser):
    """阻塞态：磁盘不可写时给出可行动文案，并允许重新载入。"""
    page = browser.new_page()

    def handle(route):
        if route.request.method == "PUT":
            route.fulfill(
                status=503,
                content_type="application/json",
                body=json.dumps({
                    "detail": "MCP 清单文件不可写：/tmp/mcp_servers.json（Permission denied）。"
                              "请检查该文件或所在目录权限，然后重试。",
                }),
            )
        else:
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({
                    "managed_path": "/tmp/mcp_servers.json",
                    "effective_path": "/tmp/mcp_servers.json",
                    "env_override": False,
                    "hash": "abc",
                    "parse_error": None,
                    "servers": [{
                        "name": "notes", "command": ["python", "notes.py"], "url": None,
                        "prefix": "", "timeout": 30, "enabled": True, "has_headers": False,
                    }],
                    "active": ["notes"],
                }),
            )

    page.route("**/api/mcp**", handle)
    page.goto(f"{server}/mcp")
    entry = page.locator(".memory-entry")
    entry.wait_for()
    entry.hover()   # 条目操作按钮 hover 才显示（style.css 有意设计）
    page.get_by_role("button", name="停用", exact=True).click()
    alert = page.locator('[role="alert"]')
    alert.wait_for()
    text = alert.inner_text()
    assert "MCP 清单文件不可写" in text and "请检查" in text
    page.get_by_role("button", name="重新载入").wait_for()
    page.close()


def test_projects_page_loading_state_announces_progress(server, browser):
    """加载态：请求未返回时明确说「正在加载项目…」。"""
    page = browser.new_page()
    page.add_init_script("""
      const realFetch = window.fetch.bind(window);
      window.fetch = (url, opts) => {
        if (String(url).endsWith('/api/projects')) {
          return new Promise((resolve) => {
            window.__releaseProjects = () => resolve(realFetch(url, opts));
          });
        }
        return realFetch(url, opts);
      };
    """)
    page.goto(f"{server}/projects")
    page.get_by_text("正在加载项目…").wait_for()
    # 加载文案可能先于 /api/projects 请求渲染；等拦截钩子就位再放行，避免竞态。
    page.wait_for_function("typeof window.__releaseProjects === 'function'")
    page.evaluate("window.__releaseProjects()")
    page.get_by_role("heading", name="登记项目").wait_for()
    page.get_by_text("正在加载项目…").wait_for(state="detached")
    page.close()


def test_projects_page_load_failure_is_actionable_and_retryable(server, browser):
    """失败态：说清失败原因与下一步，「重试」能把列表救回来。"""
    page = browser.new_page()
    calls = {"n": 0}

    def handle(route):
        calls["n"] += 1
        if calls["n"] == 1:
            route.fulfill(
                status=503,
                content_type="application/json",
                body=json.dumps({
                    "detail": "项目登记表不可读：/tmp/projects.json（Permission denied）。"
                              "请检查该文件或所在目录权限，然后重试。",
                }),
            )
        else:
            route.continue_()

    page.route("**/api/projects", handle)
    page.goto(f"{server}/projects")
    alert = page.locator('[role="alert"]')
    alert.wait_for()
    text = alert.inner_text()
    assert "项目列表加载失败" in text
    assert "请确认服务仍在运行" in text
    assert "权限" in text
    page.get_by_role("button", name="重试").click()
    page.get_by_role("heading", name="登记项目").wait_for()
    page.close()


def test_projects_page_empty_state_guides_registration(server, browser):
    """空态：告诉用户登记后能做什么，并把表单放在同一屏。"""
    page = browser.new_page()
    page.goto(f"{server}/projects")
    empty = page.get_by_text("还没有登记项目")
    empty.wait_for()
    assert "在下方填写项目名称和本地 Git 仓库目录" in empty.inner_text()
    page.get_by_role("heading", name="登记项目").wait_for()
    page.get_by_role("button", name="登记项目", exact=True).wait_for()
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_project_remove_registration_only_for_missing_path(task_server, browser):
    """PROD-12：失效路径才有「移除登记」；只删登记（记忆桶保留）；重新登记可恢复。

    口径见 PRD prd-project-remove-registration.md：入口条件、可逆性、数据不动。
    """
    base, repo = task_server
    root = repo.parent
    registry = root / "projects"
    ghost_learned = registry / "旧项目" / "learned"
    ghost_learned.mkdir(parents=True, exist_ok=True)
    (ghost_learned / "preferences.md").write_text("2026-12-01 [preferences] 旧记忆\n", encoding="utf-8")
    healthy_learned = registry / "健在项目" / "learned"
    healthy_learned.mkdir(parents=True, exist_ok=True)
    ghost_repo = root / "gone-repo"
    (registry / "projects.json").write_text(json.dumps({
        "旧项目": {
            "name": "旧项目", "repo_root": str(ghost_repo),
            "memory_mode": "centralized", "learned_path": str(ghost_learned),
        },
        "健在项目": {
            "name": "健在项目", "repo_root": str(repo),
            "memory_mode": "centralized", "learned_path": str(healthy_learned),
        },
    }, ensure_ascii=False), encoding="utf-8")

    page = browser.new_page()
    page.goto(f"{base}/projects")
    panel = page.locator('[data-testid="projects-panel"]')
    panel.wait_for()
    ghost = panel.locator(".tp-project", has_text="旧项目")
    healthy = panel.locator(".tp-project", has_text="健在项目")
    assert ghost.locator('[data-testid="project-missing"]').inner_text() == "路径不存在"
    assert ghost.locator('[data-testid="project-remove"]').count() == 1
    # 路径存在的项目看不到入口（也就没有「通用删除」后门）
    assert healthy.locator('[data-testid="project-remove"]').count() == 0
    assert healthy.locator('[data-testid="project-missing"]').count() == 0

    # 确认行：先说清后果，可「算了」取消
    ghost.locator('[data-testid="project-remove"]').click()
    confirm = panel.locator('[data-testid="project-remove-confirm"]')
    confirm.wait_for()
    assert "只移除登记" in confirm.inner_text() and "均保留" in confirm.inner_text()
    confirm.get_by_role("button", name="算了").click()
    assert panel.locator('[data-testid="project-remove-confirm"]').count() == 0

    ghost.locator('[data-testid="project-remove"]').click()
    confirm.get_by_role("button", name="确认移除").click()
    notice = panel.locator('[data-testid="project-remove-notice"]')
    notice.wait_for()
    assert notice.inner_text() == f"已移除登记：旧项目。记忆仍保留在 {ghost_learned}。"
    page.wait_for_function(
        "!Array.from(document.querySelectorAll('.tp-project strong'))"
        ".some((el) => el.textContent === '旧项目')")
    # 只删登记：记忆桶文件原样
    assert (ghost_learned / "preferences.md").read_text(encoding="utf-8") == "2026-12-01 [preferences] 旧记忆\n"
    assert [p["name"] for p in _json_request(f"{base}/api/projects")["projects"]] == ["健在项目"]

    # 路径恢复后同名同路径重新登记：learned_path 不变，旧记忆继续可读
    ghost_repo.mkdir()
    again = _json_request(f"{base}/api/projects", {"name": "旧项目", "repo_root": str(ghost_repo)})
    assert again["project"]["learned_path"] == str(ghost_learned)
    page.reload()
    panel.wait_for()
    back = panel.locator(".tp-project", has_text="旧项目")
    assert back.locator('[data-testid="project-missing"]').count() == 0
    assert back.locator('[data-testid="project-remove"]').count() == 0
    assert (ghost_learned / "preferences.md").is_file()
    page.close()


def test_projects_in_repo_switch_is_a_confirmed_write(server, browser):
    """阻塞态：写工作仓前必须显式确认；确认后才发 PUT，且能切回集中式。"""
    page = browser.new_page()
    state = {"mode": "centralized"}
    put_calls = []

    def handle(route):
        if route.request.method == "PUT":
            put_calls.append(json.loads(route.request.post_data))
            state["mode"] = "in-repo"
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"project": {
                    "name": "demo", "repo_root": "/tmp/demo",
                    "memory_mode": "in-repo", "learned_path": "/tmp/demo/.facta/learned",
                }}),
            )
        else:
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"projects": [{
                    "name": "demo", "repo_root": "/tmp/demo",
                    "memory_mode": state["mode"],
                    "learned_path": "/tmp/demo/.facta/learned" if state["mode"] == "in-repo"
                                   else "/tmp/projects/demo/learned",
                }]}),
            )

    page.route("**/api/projects**", handle)
    page.goto(f"{server}/projects")
    page.get_by_text("demo", exact=True).wait_for()
    page.get_by_role("button", name="切到就地式").click()
    warn = page.locator(".tp-warn")
    warn.wait_for()
    text = warn.inner_text()
    assert "写操作，需要你确认" in text
    assert "切回集中式" in text and "不会被删除" in text
    assert put_calls == []   # 确认前不发写请求

    page.get_by_role("button", name="确认切换").click()
    page.get_by_role("button", name="切回集中式").wait_for()
    assert put_calls == [{"memory_mode": "in-repo", "migrate": True, "confirm_repo_write": True}]
    page.close()


def test_projects_register_error_is_actionable(server, browser):
    """失败态：登记失败时把后端原因翻成下一步动作，而不是只甩原文。"""
    page = browser.new_page()

    def handle(route):
        if route.request.method == "POST":
            route.fulfill(
                status=400,
                content_type="application/json",
                body=json.dumps({
                    "detail": "不是 Git 仓库（/tmp/not-git）：fatal: not a git repository",
                }),
            )
        else:
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"projects": []}),
            )

    page.route("**/api/projects**", handle)
    page.goto(f"{server}/projects")
    page.get_by_label("项目名称").fill("demo")
    page.get_by_label("本地 Git 仓库目录").fill("/tmp/not-git")
    page.get_by_role("button", name="登记项目", exact=True).click()
    err = page.locator(".project-workbench__error")
    err.wait_for()
    text = err.inner_text()
    assert "不是 Git 仓库" in text
    assert "请选择 Git 仓库的根目录" in text
    assert "git init" in text
    page.close()


def test_ide_context_chip_appears_and_can_be_dropped(server, browser):
    """ADR 107：壳投递 → focus 拉取 → chip 可见 → 点「×」后服务端信箱也空。

    拉取时机是 focus 而非轮询（全站零轮询口径），所以必须真点一下输入框。
    """
    urllib.request.urlopen(urllib.request.Request(
        f"{server}/api/ide/context",
        data=json.dumps({"path": "demo.py", "selection": "a = 1\nb = 2"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    ))
    page = browser.new_page()
    page.goto(f"{server}/chat")
    page.click("#input")
    page.wait_for_function("!document.querySelector('#ide-ctx').classList.contains('hidden')")
    chip = page.inner_text("#ide-ctx")
    assert "demo.py" in chip and "选中 2 行" in chip

    page.click("#ide-ctx button")
    page.wait_for_function("document.querySelector('#ide-ctx').classList.contains('hidden')")
    # UI 先清、DELETE 后发（chip 一消失这一轮就不认领了）⇒ 轮询到服务端真空
    for _ in range(50):   # 最多 5s
        if json.loads(urllib.request.urlopen(f"{server}/api/ide/context").read()) is None:
            break
        time.sleep(0.1)
    else:
        pytest.fail("点「×」后服务端信箱未清空")
    page.close()


# ---------- ADR 118：任务面板委派全链路（另起一台带技能表的服务器） ----------
#
# 与上面三条不共用 fixture：ScriptedLLM 的脚本序列是一次性的，混用会互相吃光；
# 而且委派链路要 write 档技能 + 真写工具，最小 ctx 面不同。
_BOOT_TASKS = """
import json
import sys
from pathlib import Path

import uvicorn

from facta.core.audit import AuditLog
from facta.core.llm import ScriptedLLM
from facta.core.types import Message
from facta.memory.store import SessionStore
from facta.memory.todos import TodoStore
from facta.orchestrator.agent import Agent
from facta.orchestrator.assemble import AppContext
from facta.server.app import create_app
from facta.skill_install import SkillInstallStore
from facta.skills import (
    AUTH_READONLY,
    AUTH_WRITE,
    SKILL_TOOLS,
    SKILL_WRITE_TOOLS,
    SkillSpec,
    build_skill_agent,
    build_skill_registry,
    build_third_party_skill_registry,
)
from facta.tools.context import ToolContext
from facta.tools.registry import ToolRegistry

root = Path(sys.argv[1])

mode = sys.argv[3]
review = mode.startswith("review")
_spec = SkillSpec(
    name="review" if review else "demo", system_prompt="浏览器冒烟技能",
    authorization=AUTH_READONLY if review else AUTH_WRITE,
    tools=frozenset(SKILL_TOOLS if review else SKILL_TOOLS | SKILL_WRITE_TOOLS),
    max_tool_rounds=5, skip_settle=True,
)
_mother = ToolContext(notes_dir=root / "notes", workspace_root=root)
_audit = AuditLog(root / "audit")
_install_store = SkillInstallStore()
if mode == "installed":
    replies = [
        Message(role="assistant", content="", tool_calls=[
            {"id": "r1", "name": "read_skill_resource",
             "arguments": json.dumps({"path": "references/checklist.md"})},
        ]),
        Message(role="assistant", content="检查完成：清单包含版本号。"),
    ]
elif review:
    replies = [
        Message(role="assistant", content="初次评审：建议补充验收。"),
        Message(role="assistant", content="修订评审：已附 README.md:1 为依据。"),
    ]
elif mode == "chain":
    # P0-05 交付链路：写文件 + 跑一条真命令（审批后执行，留下检查证据）。
    replies = [
        Message(role="assistant", content="", tool_calls=[
            {"id": "c1", "name": "write_file",
             "arguments": json.dumps({"path": "feat.py", "content": "print('feat')"})},
        ]),
        Message(role="assistant", content="", tool_calls=[
            {"id": "c2", "name": "run_command",
             "arguments": json.dumps({"command": "echo ok"})},
        ]),
        Message(role="assistant", content="写完了，检查也过了"),
    ]
else:
    replies = [
        Message(role="assistant", content="", tool_calls=[
            {"id": "c1", "name": "write_file",
             "arguments": json.dumps({"path": "hello.txt", "content": "hi"})},
        ]),
        Message(role="assistant", content="写完了"),
    ]


def build_skill(session, skill, repo_root, authorization):
    # 复用生产两件（与 assemble._skill_agent_factory 同式），只把 spec 钉成 demo
    registry = build_skill_registry(_mother, _audit, repo_root, authorization or _spec.authorization)
    return build_skill_agent(_spec, registry, session)


def build_installed_skill(session, install_id, repo_root):
    # 与生产 assemble._installed_skill_agent_factory 同式：项目只读 + 技能资源读取。
    spec = _install_store.spec(install_id)
    registry = build_third_party_skill_registry(
        _mother, _audit, repo_root, _install_store.path(install_id))
    return build_skill_agent(spec, registry, session)


ctx = AppContext(
    provider="mock",           # 非生产 provider ⇒ 不触发 093 批准弹窗（面板链路才走得下去）
    ledger=None,
    embedder=None,
    llm=ScriptedLLM(replies),
    internal_llm=ScriptedLLM([]),
    kb=None,
    store=SessionStore(root / "sessions"),
    build_agent=lambda s, repo_root=None: Agent(
        name="browser-smoke", system_prompt="测试人设", registry=ToolRegistry(),
    ),
    todos=TodoStore(root / "todos.json"),
    skills={_spec.name: _spec},
    build_skill_agent=build_skill,
    skill_install=_install_store,
    build_installed_skill_agent=build_installed_skill,
)
uvicorn.run(create_app(ctx), host="127.0.0.1", port=int(sys.argv[2]), log_level="warning")
"""


class _TaskServer(tuple):
    """保持 `base, repo = task_server` 的老解包，同时挂上日志根与进程。"""

    def __new__(cls, base: str, repo: Path, root: Path):
        obj = super().__new__(cls, (base, repo))
        obj.base = base
        obj.repo = repo
        obj.root = root
        return obj


@pytest.fixture(scope="module")
def task_server(tmp_path_factory, request, wt_git_repo):
    """带脚本技能的服务和目标 Git 仓库，写操作只在隔离目录。

    P0 绑定校验波及（B1）：repo_root 现在必须是 Git 仓——fixture 地基补
    git init + 首提交（语义不弱化：委派目标仓仍是同一个自定义目录）。

    ER-03：同 `server`——子进程默认工作区也指到 session 级临时 Git 仓，
    避免未绑定项目时在真实仓库开 worktree。

    子进程输出直接落 server.log（不再走 PIPE）：失败现场转储要能读到 stderr，
    且避免管道写满后把 uvicorn 卡死。
    """
    root = tmp_path_factory.mktemp("browser-tasks")
    (root / "repo").mkdir()
    (root / "repo" / "base.txt").write_text("seed\n", encoding="utf-8")   # 空目录无从首提交
    subprocess.run(["git", "init", "-q"], cwd=root / "repo", check=True)
    subprocess.run(["git", "add", "-A"], cwd=root / "repo", check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
        cwd=root / "repo", check=True,
    )
    port = _free_port()
    log_path = root / "server.log"
    with log_path.open("w", encoding="utf-8", buffering=1) as log:
        proc = subprocess.Popen(
            [sys.executable, "-c", _BOOT_TASKS, str(root), str(port),
             getattr(request, "param", "write")],
            env={
                **os.environ,
                "FACTA_DATA_DIR": str(root),
                "FACTA_USER_MEMORY": str(root / "user.md"),
                "FACTA_AGENT_WORKSPACE": str(wt_git_repo),
            },
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
        )
        base = f"http://127.0.0.1:{port}"
        _wait_ready(base, proc, "/api/skills", log_path)
        try:
            yield _TaskServer(base, root / "repo", root)
        finally:
            _stop(proc)


# 本仓库源码根：子进程显式锚到这里，避免本地 editable 安装指向别的工作树。
_REPO_SRC = Path(__file__).resolve().parents[1] / "src"


@pytest.fixture(scope="module")
def demo_server(tmp_path_factory):
    """真 `facta demo` 子进程：首条任务冒烟的验收地基（ADR 120 §3）。

    与 `task_server` 的区别是「谁做的决定」：示例数据灌入、隔离环境变量、
    mock 模型全部由 `facta demo` 自己决定，测试只给数据根与端口——这样钉住的
    是用户真会敲的那条命令，而不是测试脚手架拼出来的等价物。
    """
    root = tmp_path_factory.mktemp("facta-demo")
    port = _free_port()
    log_path = root / "demo.log"
    env = {
        **os.environ,
        "PYTHONPATH": str(_REPO_SRC),
        # 子进程不跑 pytest，这条只属于浏览器用例的 CI 闸。
        "FACTA_REQUIRE_BROWSER": "0",
    }
    with log_path.open("w", encoding="utf-8", buffering=1) as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "facta", "demo",
             "--data-dir", str(root / "data"), "--port", str(port)],
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            _wait_ready(base, proc, "/api/status", log_path)
            yield base
        finally:
            _stop(proc)


def _wait_task_status(page, status: str, tries: int = 10) -> None:
    """等到任务卡转到某状态（最多 tries × 4s）。

    M5 承诺件 b 起面板是 SSE 推送（状态翻转即时可见）；这里每 4s 没等到就
    reload 兜底一次（防断流/丢事件）。注意别「reload 完立刻查 DOM」：数据
    还在飞，查到的永远是「加载中」，会活锁（本测试踩过）。
    """
    sel = f'[data-testid="task-card"][data-status="{status}"]'
    for _ in range(tries):
        try:
            page.wait_for_selector(sel, timeout=4000)
        except PlaywrightTimeout:
            page.reload()
        else:
            return
    pytest.fail(f"任务卡未在 {tries * 4}s 内转到 {status}")


def test_delegate_task_confirm_approve_done(task_server, browser):
    """统一委派走真实持久审批，刷新后只有一组裁决动作。"""
    base, repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/tasks")
    page.locator(".tc-new-task").click()
    page.fill("#input", "写一个 hello.txt")
    page.locator("#task-preset").select_option("demo")
    page.locator("#task-project").select_option("custom")
    page.fill("#task-path", str(repo))
    page.click("#send")
    page.wait_for_url("**/tasks?task=*")

    _wait_task_status(page, "waiting-approval")
    # 同一事实只表达一次：标题里只有一个「待你处理」状态徽章（IR-20261130-05）。
    assert page.locator(".task-head .task-badge").all_inner_texts().count("待你处理") == 1
    # 手机端标题布局同样只保留一个徽章，且不产生横向溢出。
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert page.locator(".task-head .task-badge").all_inner_texts().count("待你处理") == 1
    page.set_viewport_size({"width": 1280, "height": 720})
    page.reload()
    page.wait_for_selector('[data-testid="approval-approve"]')
    assert page.locator('[data-testid="approval-approve"]').count() == 1
    assert page.locator('[data-testid="approval-edit-btn"]').count() == 1
    assert page.locator('[data-testid="confirm-card"]').count() == 0
    # P0-06 人话摘要：四问先行，原始 JSON 默认折叠（不展开也能安全决策）。
    summary = page.locator('[data-testid="approval-summary"]').inner_text()
    assert "写入项目文件" in summary
    assert "hello.txt" in summary
    assert "为什么需要你批" in summary and "批了会怎样" in summary
    assert "后续" in summary
    raw = page.locator('[data-testid="approval-raw-args"]')
    assert raw.locator("pre").is_visible() is False
    raw.locator("summary").click()
    assert '"path": "hello.txt"' in raw.locator("pre").inner_text()

    page.click('[data-testid="approval-approve"]')
    # R3 补：写任务（V2、无显式契约）不再自动 done——先落待补充，要求人工证据
    _wait_task_status(page, "waiting-steer")
    hint = page.get_by_test_id("acceptance-derived-hint")
    hint.wait_for()
    assert "这条任务需要带证据才算完成" in hint.inner_text()
    page.get_by_role("button", name="确认通过").click()
    _wait_task_status(page, "done")
    assert (repo / "hello.txt").exists()
    page.close()


@pytest.mark.parametrize("task_server", ["write-race"], indirect=True)
def test_task_badge_survives_stale_list_refresh(task_server, browser):
    """推送先到、慢半拍的列表响应后到：徽章不得被写回「执行中」。

    复现时序：页面挂载时发起的 GET /api/tasks 在服务端算出的仍是 running，
    而 waiting-approval 的 SSE 先到；旧响应随后落地。修复前它会把推送状态
    覆盖回 running，要等 60s 兜底轮询才自愈——正是 macOS CI 偶发红的形态。
    """
    base, repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/tasks")
    page.locator(".tc-new-task").click()
    page.fill("#input", "写一个 hello.txt")
    page.locator("#task-preset").select_option("demo")
    page.locator("#task-project").select_option("custom")
    page.fill("#task-path", str(repo))
    page.click("#send")
    page.wait_for_url("**/tasks?task=*")
    _wait_task_status(page, "waiting-approval")
    page.wait_for_selector('[data-testid="approval-approve"]')

    task_id = parse_qs(urlsplit(page.url).query)["task"][0]
    tasks = _json_request(f"{base}/api/tasks")
    stale = [dict(item, status="running") if item["task_id"] == task_id else item
             for item in tasks]

    def stale_list(route):
        if urlsplit(route.request.url).path != "/api/tasks":
            route.continue_()
            return
        # 模拟「更早算出的快照，晚于推送才送达」：压 4s 再回灌 running。
        # 先让浏览器把 SSE 快照画出来，旧响应才落地——这正是要防的落地顺序。
        time.sleep(4)
        route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(stale, ensure_ascii=False),
        )

    page.route("**/api/tasks", stale_list)
    page.reload()
    page.wait_for_selector('[data-testid="task-card"][data-status="waiting-approval"]')
    page.wait_for_timeout(9000)   # 等两次延迟的旧响应都落地后仍不被写回
    assert page.locator('[data-testid="task-card"]').get_attribute("data-status") == "waiting-approval"
    assert page.locator('[data-testid="approval-approve"]').count() == 1
    page.close()


def _json_request(url: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data, method="POST" if data else "GET",
        headers={"Content-Type": "application/json"} if data else {},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read())


def _wait_task_state(base: str, task_id: str, wanted: set[str], tries: int = 60) -> str:
    status = ""
    for _ in range(tries):
        status = _json_request(f"{base}/api/tasks/{task_id}")["status"]
        if status in wanted:
            return status
        time.sleep(0.2)
    pytest.fail(f"任务 {task_id} 未在 {tries * 0.2}s 内进入 {wanted}（当前 {status}）")


def _wait_task_run_terminal(
    base: str, task_id: str, previous_run_id: str, tries: int = 150,
) -> dict:
    """等 resume 产生的新 Run 在服务端进入终态（不依赖 SSE 送达）。

    CI 偶发丢 run.updated：页面要等 FALLBACK_MS（60s）兜底轮询才拿到 Run
    摘要，而文本断言只有 30s。这里先用短轮询确认新 Run 已收尾、preview 已
    回填，再让调用方 reload 断言——只换交付通道，断言事实不变。
    """
    latest: dict = {}
    for _ in range(tries):
        task = _json_request(f"{base}/api/tasks/{task_id}")
        run_ids = task.get("run_ids") or []
        if run_ids and run_ids[-1] != previous_run_id:
            runs = _json_request(f"{base}/api/runs?session_id={task['session_id']}")
            latest = next((r for r in runs if r["run_id"] == run_ids[-1]), {})
            if latest.get("status") in _RUN_TERMINAL:
                return latest
        time.sleep(0.2)
    pytest.fail(f"任务 {task_id} 的新 Run 未在 {tries * 0.2}s 内进入终态（当前 {latest}）")


def _dump_failure(page, base: str, task_id: str, logs_root: Path, tag: str) -> None:
    """超时现场转储：task/runs JSON、截图、server 日志，供 CI artifact 收集。"""
    out = _ARTIFACT_DIR / tag
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError:
        return

    def write(name: str, text: str) -> None:
        with suppress(OSError):
            (out / name).write_text(text, encoding="utf-8")

    try:
        write("task.json", json.dumps(
            page.request.get(f"{base}/api/tasks/{task_id}").json(),
            ensure_ascii=False, indent=2))
    except Exception as exc:   # 转储失败不能盖住原始失败
        write("task.json", f"dump failed: {exc}")
    try:
        write("runs.json", json.dumps(
            page.request.get(f"{base}/api/runs").json(), ensure_ascii=False, indent=2))
    except Exception as exc:
        write("runs.json", f"dump failed: {exc}")
    with suppress(Exception):
        page.screenshot(path=str(out / "timeout.png"), full_page=True)
    with suppress(OSError):
        (out / "server.log").write_text(
            (logs_root / "server.log").read_text(encoding="utf-8", errors="replace"),
            encoding="utf-8")


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_list_shows_only_status_and_context(task_server, browser):
    """简单模式：列表卡只留状态、标题、一行上下文和单一主操作。"""
    base, _repo = task_server
    task = _json_request(f"{base}/api/tasks", {"goal": "评审 README 的一致性与可执行性"})
    _wait_task_state(base, task["task_id"], {"waiting-steer", "done", "failed", "blocked"})

    page = browser.new_page()
    page.goto(f"{base}/tasks")
    card = page.locator(f'[data-testid="task-card"][data-task-id="{task["task_id"]}"]').first
    card.wait_for()
    text = card.inner_text()
    # 「执行结束（未验收）」是列表必显的状态词（S1），不属工程字段；
    # 这里禁的是验收面板／工程细节进列表卡。
    for banned in ("更新于", "验收结果", "交付验收", "Run", "Token", "主 Agent", "已进入队列"):
        assert banned not in text, f"列表卡不应出现 {banned!r}：{text}"
    assert card.locator("a.tp-btn-primary").count() == 1
    page.close()


@pytest.mark.parametrize("task_server", ["progress"], indirect=True)
def test_task_list_progress_row_uses_live_facts_only(task_server, browser):
    """PRD prd-workbench-phase2 §3.1：进度行只拼状态词、分工计数与最近动作。

    SSE 那一段用取消一个挂起任务验证：进度行由推送的事件驱动，不靠刷新。
    """
    base, _repo = task_server
    run_id = uuid.uuid4().hex
    running = _seed_task(task_server.root, "正在跑的分工任务", status="running",
                         authorization="write", run_ids=[run_id])
    _seed_subtask(task_server.root, running, 1, "completed")
    _seed_subtask(task_server.root, running, 2, "running")
    _seed_run(task_server.root, run_id, running, "跑着呢",
              status="running", last_action={"tool": "run_command", "at": time.time() - 120})

    page = browser.new_page()
    page.goto(f"{base}/tasks")
    card = page.locator(f'[data-testid="task-card"][data-task-id="{running}"]')
    card.wait_for()
    progress = card.get_by_test_id("task-progress")
    assert "执行中 · 分工 1/2" in progress.inner_text()
    assert "进度：run_command · 2 分钟前" in card.get_by_test_id("task-last-action").inner_text()

    # 挂起任务：进度行随推送更新——取消后卡片落终态，进度行不再出现。
    hanging = _seed_task(task_server.root, "等补充的分工任务", status="waiting-steer",
                         authorization="write")
    _seed_subtask(task_server.root, hanging, 1, "completed")
    _seed_subtask(task_server.root, hanging, 2, "queued")
    page.reload()
    hanging_card = page.locator(f'[data-testid="task-card"][data-task-id="{hanging}"]')
    hanging_card.wait_for()
    assert "待补充 · 分工 1/2" in hanging_card.get_by_test_id("task-progress").inner_text()

    page.request.post(f"{base}/api/tasks/{hanging}/cancel")
    page.wait_for_selector(
        f'[data-testid="task-card"][data-task-id="{hanging}"][data-status="cancelled"]')
    assert hanging_card.get_by_test_id("task-progress").count() == 0
    # 窄屏不因新增两行产生横向滚动（PRD §8 桌面 + 390px 两档走查）
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.close()


@pytest.mark.parametrize("task_server", ["changes"], indirect=True)
def test_task_list_change_summary_follows_recorded_truth(task_server, browser):
    """PRD §3.1：待收口说状态词；有收口统计才带文件数；已合入照实写提交。"""
    base, _repo = task_server
    counted = _seed_task(task_server.root, "改完待收口", authorization="write",
                         worktree="/tmp/facta-wt-a", changed_files=3)
    uncounted = _seed_task(task_server.root, "改完待收口（无记录）", authorization="write",
                           worktree="/tmp/facta-wt-b")
    merged = _seed_task(task_server.root, "改动已合入", authorization="write",
                        merge_status="merged", merge_commit="a1b2c3d4e5f60718")

    page = browser.new_page()
    page.goto(f"{base}/tasks")

    def summary(task_id):
        return page.locator(
            f'[data-testid="task-card"][data-task-id="{task_id}"] [data-testid="task-change-summary"]')

    summary(counted).wait_for()
    assert summary(counted).inner_text() == "改动待收口 · 3 个文件"
    assert summary(uncounted).inner_text() == "改动待收口"
    assert summary(merged).inner_text() == "已合入 a1b2c3d4"
    page.close()


@pytest.mark.parametrize("task_server", ["perm"], indirect=True)
def test_composer_permission_tiers_follow_skill_declaration(task_server, browser):
    """PRD §3.2 / ADR 117：两档默认跟随技能声明；可写技能选只读随请求上报（只收严）。"""
    base, repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/compose")
    page.wait_for_selector("#composer.is-task")
    # 主 Agent（未选技能）：不设档位，只说明逐条确认。
    assert page.locator("#task-permission-row").is_hidden()
    assert "主 Agent 任务逐条确认，不设档位。" in page.get_by_test_id(
        "task-permission-hint").inner_text()

    page.locator("#task-preset").select_option("demo")
    page.locator("#task-permission-row").wait_for()
    assert page.locator("#task-auth-write").is_checked()   # 默认跟随技能声明（write）
    assert page.get_by_test_id("task-permission-hint").is_hidden()

    page.locator("#task-auth-readonly").check()
    assert "该技能最高可写；选只读只会收严，不会放宽。" in page.get_by_test_id(
        "task-permission-hint").inner_text()

    page.locator("#task-project").select_option("custom")
    page.fill("#task-path", str(repo))
    page.locator("#input").fill("写一个 hello.txt")
    page.locator("#send").click()
    page.wait_for_url("**/tasks?task=*")
    task_id = parse_qs(urlsplit(page.url).query)["task"][0]
    task = page.request.get(f"{base}/api/tasks/{task_id}").json()
    assert task["authorization"] == "readonly"
    permission = page.get_by_test_id("task-context-permission")
    permission.wait_for()
    assert "权限：只读" in permission.inner_text()
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_composer_readonly_skill_cannot_widen(task_server, browser):
    """ADR 117：声明只读的技能不能选「可写」；前端禁用只是规则可视化。"""
    base, _repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/compose")
    page.wait_for_selector("#composer.is-task")
    page.locator("#task-preset").select_option("review")
    page.locator("#task-permission-row").wait_for()
    assert page.locator("#task-auth-readonly").is_checked()
    assert page.locator("#task-auth-write").is_disabled()
    assert "该技能声明只读；「可写」不可选。" in page.get_by_test_id(
        "task-permission-hint").inner_text()
    page.close()


def test_navigation_drops_chat_and_tasks_page_keeps_quick_chat(task_server, browser):
    """PRD §3.3 + 信息架构第二批：一级导航只剩「任务 / 项目」，/chat 由任务页头进入。"""
    base, _repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/")
    nav = page.locator("facta-navigation .facta-nav__links")
    nav.wait_for()
    assert nav.locator('a[href="/chat"]').count() == 0
    # 代码交付 / 任务合并：默认落地 / 就是任务工作台，一级入口只有「任务」这一条。
    assert nav.get_by_role("link", name="代码交付").count() == 0
    workbench = nav.get_by_role("link", name="任务", exact=True)
    assert workbench.count() == 1
    assert workbench.get_attribute("href") == "/"
    page.locator(".tc-hero h1").wait_for()
    assert page.locator(".tc-hero h1").inner_text() == "任务"
    entry = page.get_by_test_id("quick-chat-entry")
    assert entry.inner_text() == "快速问答（不创建任务）"
    entry.click()
    page.wait_for_url("**/chat")
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_detail_normal_states_live_in_delivery_panels(task_server, browser):
    """P0-06：检查与验收的事实由交付面板承担；390px 下无横向滚动。"""
    base, _repo = task_server
    goal = "评审 " + "这是一段用于检查窄屏换行的较长任务目标。" * 6
    task = _json_request(f"{base}/api/tasks", {"goal": goal})
    _wait_task_state(base, task["task_id"], {"waiting-steer", "done", "failed", "blocked"})

    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.goto(f"{base}/tasks?task={task['task_id']}")
    page.get_by_test_id("task-detail-delivery").wait_for()
    assert page.locator('[data-testid="task-tri"]').count() == 0
    assert "未记录检查。本任务没有留下检查或测试命令记录。" in page.get_by_test_id(
        "task-check-empty").inner_text()
    assert "未设置验收" in page.get_by_test_id("acceptance-panel").inner_text()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.close()


def test_readonly_done_is_not_counted_as_finished(task_server, browser):
    # P0 状态语义：只读任务没有交付物，不算“执行结束”，更不能显示“完成”。
    # 只读只认技能档位；主 Agent 任务虽恒报 readonly，但可写，见下一条。
    base, _repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/tasks")
    page.wait_for_selector(".tc-overview__metrics")
    before = _metric_counts(page)
    _seed_task(
        task_server.root, "只读检索跑完", skill="review", authorization="readonly")
    page.reload()
    page.wait_for_selector(".tc-overview__metrics")
    after = _metric_counts(page)
    assert after["已验收"] == before["已验收"]
    assert after["执行结束"] == before["执行结束"]
    badge = page.locator('[data-testid="task-card"] .task-badge').first
    assert "执行结束（只读）" in badge.inner_text()
    assert "完成" not in badge.inner_text()
    page.close()


def test_main_agent_done_is_finished_not_readonly(task_server, browser):
    """主 Agent 任务（无技能）恒报 readonly，但可写；不能误标只读、漏计数。"""
    base, _repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/tasks")
    page.wait_for_selector(".tc-overview__metrics")
    before = _metric_counts(page)
    # 不传 skill：与服务端主 Agent 任务一致，authorization 恒为 readonly。
    _seed_task(task_server.root, "主 Agent 跑完但没验收", authorization="readonly")
    page.reload()
    page.wait_for_selector(".tc-overview__metrics")
    after = _metric_counts(page)
    assert after["已验收"] == before["已验收"]
    assert after["执行结束"] == before["执行结束"] + 1
    badge = page.locator('[data-testid="task-card"] .task-badge').first
    assert "执行结束（未验收）" in badge.inner_text()
    assert "只读" not in badge.inner_text()
    page.close()


def test_verified_done_shows_accepted_not_finished(task_server, browser):
    # 只有验收通过才叫“已验收”；done 本身只代表执行结束。
    base, _repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/tasks")
    page.wait_for_selector(".tc-overview__metrics")
    before = _metric_counts(page)
    _seed_task(
        task_server.root, "改完并验收", authorization="write",
        outcome_evidence="verified", acceptance={"status": "passed"},
    )
    page.reload()
    page.wait_for_selector(".tc-overview__metrics")
    after = _metric_counts(page)
    assert after["已验收"] == before["已验收"] + 1
    assert after["执行结束"] == before["执行结束"]
    badge = page.locator('[data-testid="task-card"] .task-badge').first
    assert "已验收" in badge.inner_text()
    assert "完成" not in badge.inner_text()
    page.close()


def test_write_done_without_acceptance_is_finished_not_completed(task_server, browser):
    base, _repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/tasks")
    page.wait_for_selector(".tc-overview__metrics")
    before = _metric_counts(page)
    _seed_task(task_server.root, "改完但没验收", authorization="write")
    page.reload()
    page.wait_for_selector(".tc-overview__metrics")
    after = _metric_counts(page)
    assert after["已验收"] == before["已验收"]
    assert after["执行结束"] == before["执行结束"] + 1
    badge = page.locator('[data-testid="task-card"] .task-badge').first
    assert "执行结束（未验收）" in badge.inner_text()
    page.close()


def _metric_counts(page) -> dict[str, int]:
    """读任务中心四个指标；模块级 server 有存量任务，断言用差值。"""
    text = page.locator(".tc-overview__metrics").inner_text()
    return {label: int(count) for count, label in re.findall(r"(\d+) (进行中|待你处理|已验收|执行结束)", text)}


def _seed_task(root, goal: str, **fields) -> str:
    """直接落盘一条任务快照：构造页面难以自然产生的状态组合。

    格式与 TaskStore.save 一致（dataclass 字段），服务器 list() 每次都扫目录，
    所以运行中写入即刻可见，不需要重启子进程。
    """
    task_id = uuid.uuid4().hex
    now = time.time()
    payload = {
        "task_id": task_id, "goal": goal, "status": "done",
        "created_at": now, "updated_at": now, **fields,
    }
    tasks_dir = root / "tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)
    (tasks_dir / f"{task_id}.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return task_id


# 任务中心「待办 / 进行中」口径（与 frontend/src/tasks/App.jsx 的 needsAttention / isActive 同款）；
# 其余状态归「已结束」。页面分组与被折叠条数都按这组口径计算。
PENDING_OR_ACTIVE = {
    "queued", "running", "waiting-approval", "waiting-steer", "blocked", "failed",
}


def _closed_tasks(tasks: list[dict]) -> list[dict]:
    # 归档任务不进主视图（PRD prd-task-archive.md），分组/计数口径都不含它们。
    return [task for task in tasks
            if task["status"] not in PENDING_OR_ACTIVE and not task.get("archived_at")]


def _open_tasks(base: str) -> list[dict]:
    """主视图可见任务：与 App.jsx 的 scopeTasks 同款（归档只在「已归档」可见）。"""
    return [task for task in _json_request(f"{base}/api/tasks") if not task.get("archived_at")]


def _seed_run(root, run_id: str, task_id: str, preview: str, **fields) -> None:
    """落盘一条 Run 元快照：任务详情「最近运行摘要」从 /api/runs 读它。"""
    payload = {
        "run_id": run_id, "session_id": "", "task_id": task_id,
        "status": "done", "title": "", "preview": preview, "reply_text": "",
        "created_at": time.time(), **fields,
    }
    runs_dir = root / "tasks" / "runs"   # RunLog 挂在 TaskStore.root 下
    runs_dir.mkdir(parents=True, exist_ok=True)
    (runs_dir / f"{run_id}.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _seed_subtask(root, task_id: str, ordinal: int, status: str, **fields) -> str:
    """落盘一条子任务现场（SubtaskStore 布局），供协作区展开态断言。

    只造 record.json 的最小快照；Session / 账本不参与前端只读呈现。
    """
    subtask_id = uuid.uuid4().hex
    now = time.time()
    payload = {
        "subtask_id": subtask_id,
        "batch_id": "batch-1",
        "parent_task_id": task_id,
        "parent_session_id": "",
        "origin_run_id": "",
        "parent_tool_call_id": "",
        "ordinal": ordinal,
        "task_text": f"第 {ordinal} 项分工：阅读相关文件并汇总",
        "tools": ["read_file"],
        "max_rounds": 4,
        "read_only": True,
        "status": status,
        "attempt": 1,
        "active_run_id": "",
        "last_run_id": "",
        "recovery_operation_id": None,
        "recovery_kind": "",
        "result_summary": "已完成，并留下结果摘要。" if status == "completed" else "",
        "error": {"message": "执行中断"} if status == "failed" else None,
        "artifact_refs": [],
        "evidence_refs": [],
        "rounds_used": 1,
        "created_at": now,
        "updated_at": now,
        "started_at": now,
        "finished_at": now,
        **fields,
    }
    d = root / "tasks" / "subtasks" / subtask_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "record.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return subtask_id


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
@pytest.mark.parametrize(
    ("results", "expected", "forbidden"),
    [
        (["passed", "passed"], "检查已通过", "未运行"),
        (["passed", "not_run"], "检查：1 通过 · 1 未运行", "检查已通过"),
        (["not_run"], "检查：1 未运行", "检查已通过"),
        (["skipped"], "检查：1 跳过", "检查已通过"),
        (["passed", "skipped"], "检查：1 通过 · 1 跳过", "检查已通过"),
        ([], "未记录检查", "检查已通过"),
    ],
)
def test_check_truth_never_writes_unrun_as_passed(
    task_server, browser, results, expected, forbidden,
):
    """P0-06 检查面板：只有全部 passed 才写「检查已通过」，其余回显真实汇总。"""
    base, repo = task_server
    task_id = _seed_task(
        repo.parent, "检查状态投影",
        verifications=[
            {"name": f"检查{index}", "result": result,
             "candidate": "c" * 40, "time": 1700000000 + index}
            for index, result in enumerate(results)
        ],
    )
    page = browser.new_page()
    page.goto(f"{base}/tasks?task={task_id}")
    summary = page.get_by_test_id("task-check-summary")
    summary.wait_for()
    assert expected in summary.inner_text()
    assert page.get_by_test_id("task-check-row").count() == len(results)
    # 汇总与逐条读数里不得出现被禁说法（面板说明文字不算结论）
    verdict = summary.inner_text() + "\n" + "\n".join(
        page.get_by_test_id("task-check-row").all_inner_texts())
    assert forbidden not in verdict
    if results:
        # 逐条给命令、候选短 SHA 与时间，不伪造日志
        row = page.get_by_test_id("task-check-row").first
        assert "检查0" in row.inner_text()
        assert "候选 cccccccccc" in row.inner_text()
        # 时间按本地时区渲染，CI（UTC）与本地（Asia/Shanghai）日期不同，只钉格式
        assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", row.inner_text())
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_failed_check_stays_visible_in_checks_panel(task_server, browser):
    """失败检查保持关注色，并给出真实汇总（不与「通过」混写）。"""
    base, repo = task_server
    task_id = _seed_task(repo.parent, "检查失败仍在关注态", verifications=[
        {"name": "构建", "result": "failed"},
        {"name": "单测", "result": "passed"},
    ])
    page = browser.new_page()
    page.goto(f"{base}/tasks?task={task_id}")
    summary = page.get_by_test_id("task-check-summary")
    summary.wait_for()
    text = summary.inner_text()
    assert "1 失败" in text and "1 通过" in text
    assert "failed" in (summary.get_attribute("class") or "")
    assert "检查已通过" not in page.locator('[data-testid="task-card"]').inner_text()
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_list_defaults_to_all_and_keeps_manual_filter(task_server, browser):
    """默认显示全部任务；待处理任务靠样式突出；主动筛选在刷新与 SSE 后保持。"""
    base, repo = task_server
    root = repo.parent
    running_id = _seed_task(root, "筛选默认值 · 执行中", status="running")
    done_id = _seed_task(root, "筛选默认值 · 完成", status="done")
    blocked_id = _seed_task(root, "筛选默认值 · 需要你", status="blocked")

    page = browser.new_page()
    page.goto(f"{base}/tasks")
    all_btn = page.locator(".tc-filters button", has_text="全部")
    all_btn.wait_for()
    assert all_btn.get_attribute("aria-pressed") == "true"
    for task_id in (running_id, done_id, blocked_id):
        assert page.locator(f'[data-task-id="{task_id}"]').count() == 1
    blocked_card = page.locator(f'[data-testid="task-card"][data-task-id="{blocked_id}"]')
    assert "needs-action" in (blocked_card.get_attribute("class") or "")

    page.get_by_role("button", name="待你处理").click()
    assert page.locator(f'[data-task-id="{running_id}"]').count() == 0
    assert page.locator(f'[data-task-id="{blocked_id}"]').count() == 1

    page.reload()
    page.wait_for_selector(f'[data-task-id="{blocked_id}"]')
    assert page.get_by_role("button", name="待你处理").get_attribute("aria-pressed") == "true"
    assert page.locator(f'[data-task-id="{running_id}"]').count() == 0

    # SSE 推送一条新任务后，用户的筛选选择仍不被重置。
    total_sel = ".tc-list-head > div:first-child > span"
    before_total = page.locator(total_sel).inner_text()
    created = _json_request(f"{base}/api/tasks", {"goal": "SSE 更新不重置筛选"})
    page.wait_for_function(
        "([sel, old]) => document.querySelector(sel)?.textContent !== old",
        arg=[total_sel, before_total],
    )
    assert page.get_by_role("button", name="待你处理").get_attribute("aria-pressed") == "true"

    page.locator(".tc-filters button", has_text="全部").click()
    page.wait_for_selector(f'[data-task-id="{running_id}"]')
    # task_server 是模块级共享 server：这条真任务必须先跑到终态再交棒，
    # 否则调度器会在下一条分页用例读数期间把它补成「已结束」，
    # 制造 reload 后 16 != 15 的偶发（main run 48923483745）。
    _wait_task_state(
        base, created["task_id"],
        {"done", "failed", "blocked", "waiting-steer", "cancelled", "interrupted"},
    )
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_list_paginates_without_changing_counts(task_server, browser):
    """P1 分页：显式筛选下每页 20 条、页码写 URL、换筛选回第 1 页，计数仍按全量算。"""
    base, repo = task_server
    for index in range(25):
        _seed_task(repo.parent, f"分页任务 {index:02d}", status="done")
    total = len(_open_tasks(base))

    page = browser.new_page()
    page.goto(f"{base}/tasks")
    # 分组视图不铺全量历史；分页仍适用于显式筛选，这里从「已结束」进入。
    page.locator(".tc-filters button", has_text="已结束").click()
    page.wait_for_selector(".tc-pagination")
    cards = page.locator('[data-testid="task-card"]')
    assert cards.count() == 20
    head = page.locator(".tc-list-head > div:first-child > span").inner_text()
    closed, shown_total = (int(value) for value in head.split(" / "))
    # 分母仍是全量任务数：筛选只改分子，不改「共多少条」。
    assert shown_total == total
    pages = (closed + 19) // 20
    second_page_count = min(20, closed - 20)
    pagination = page.locator(".tc-pagination").inner_text()
    assert f"第 1 / {pages} 页" in pagination and f"共 {closed} 条" in pagination
    assert page.get_by_role("button", name="上一页").is_disabled()

    page.get_by_role("button", name="下一页").click()
    page.wait_for_function(
        f"document.querySelectorAll('[data-testid=\"task-card\"]').length === {second_page_count}")
    assert f"第 2 / {pages} 页" in page.locator(".tc-pagination").inner_text()
    assert "page=2" in page.url

    page.reload()
    page.wait_for_selector(".tc-pagination")
    assert cards.count() == second_page_count
    assert f"第 2 / {pages} 页" in page.locator(".tc-pagination").inner_text()

    page.locator(".tc-filters button", has_text="已结束").click()
    page.wait_for_function("document.querySelectorAll('[data-testid=\"task-card\"]').length === 20")
    assert f"第 1 / {pages} 页" in page.locator(".tc-pagination").inner_text()
    assert "page=" not in page.url
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_inbox_groups_pending_first_and_collapses_history(task_server, browser):
    """PROD-01：待办优先分组——待你处理 > 进行中 > 已结束；历史只展开最近 5 条。"""
    base, repo = task_server
    root = repo.parent
    blocked_id = _seed_task(root, "分组 · 待你处理", status="blocked")
    running_id = _seed_task(root, "分组 · 进行中", status="running")
    # created_at 按微秒递增：保证这 8 条历史是本用例里最新的，折叠断言不受残留任务影响；
    # 只比当前时间晚几微秒，不会盖过后续用例新造的任务。
    base_time = time.time()
    done_ids = [
        _seed_task(root, f"分组 · 历史 {index}", status="done",
                   created_at=base_time + index * 0.000001)
        for index in range(8)
    ]

    history_total = len(_closed_tasks(_json_request(f"{base}/api/tasks")))
    assert history_total > 5

    page = browser.new_page()
    page.goto(f"{base}/tasks")
    inbox = page.locator('[data-testid="task-group-inbox"]')
    active = page.locator('[data-testid="task-group-active"]')
    history = page.locator('[data-testid="task-group-history"]')
    inbox.wait_for()
    # 待办在最上，历史在最后；组内任务归属明确。
    assert inbox.bounding_box()["y"] < active.bounding_box()["y"] < history.bounding_box()["y"]
    assert page.locator(f'[data-testid="task-group-inbox"] [data-task-id="{blocked_id}"]').count() == 1
    assert page.locator(f'[data-testid="task-group-active"] [data-task-id="{running_id}"]').count() == 1
    # 历史组只展开最近 5 条：最新 5 条可见，较早 3 条收起。
    for task_id in done_ids[3:]:
        assert page.locator(f'[data-testid="task-group-history"] [data-task-id="{task_id}"]').count() == 1
    for task_id in done_ids[:3]:
        assert page.locator(f'[data-task-id="{task_id}"]').count() == 0
    more = page.locator(".tc-group__more")
    assert f"还有 {history_total - 5} 条较早的任务未显示" in more.inner_text()
    assert page.locator(".tc-pagination").count() == 0

    # 兼容口径：显式筛选、搜索都回单列表，不分组。
    page.get_by_role("button", name="待你处理").click()
    page.wait_for_selector(f'[data-task-id="{blocked_id}"]')
    assert page.locator(".tc-group").count() == 0
    page.locator(".tc-filters button", has_text="全部").click()
    page.locator(".tc-search input").fill("分组 · 进行中")
    page.wait_for_function("document.querySelectorAll('[data-testid=\"task-card\"]').length === 1")
    assert page.locator(".tc-group").count() == 0
    assert page.locator(f'[data-task-id="{running_id}"]').count() == 1

    # 折叠出口：清掉搜索回到分组视图，点链接进入「已结束」完整列表。
    page.locator(".tc-search input").fill("")
    page.wait_for_selector('[data-testid="task-group-history"]')
    page.locator(".tc-group__more a").click()
    page.wait_for_selector(f'[data-task-id="{done_ids[0]}"]')
    assert "filter=done" in page.url
    assert page.locator('[data-testid="task-card"]').count() == min(history_total, 20)
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_history_expands_inline_and_keeps_state_in_url(task_server, browser):
    """PROD-01 交互：历史组就地展开/收起，展开状态写 URL 并在刷新后保持，换筛选自动收起。"""
    base, repo = task_server
    root = repo.parent
    base_time = time.time()
    done_ids = [
        _seed_task(root, f"展开 · 历史 {index}", status="done",
                   created_at=base_time + index * 0.000001)
        for index in range(8)
    ]
    history_total = len(_closed_tasks(_json_request(f"{base}/api/tasks")))
    assert history_total > 5

    page = browser.new_page()
    page.goto(f"{base}/tasks")
    history = page.locator('[data-testid="task-group-history"]')
    history.wait_for()
    expand = page.get_by_role("button", name="展开全部")
    assert expand.get_attribute("aria-expanded") == "false"
    assert history.locator('[data-testid="task-card"]').count() == 5

    expand.click()
    page.wait_for_function(
        "(total) => document.querySelectorAll("
        "'[data-testid=\"task-group-history\"] [data-testid=\"task-card\"]').length === total",
        arg=history_total,
    )
    assert "history=all" in page.url
    assert page.get_by_role("button", name="收起").get_attribute("aria-expanded") == "true"
    more_text = page.locator(".tc-group__more").inner_text()
    assert f"已显示全部 {history_total} 条历史任务" in more_text and "收起" in more_text

    # 刷新后仍是展开态：URL 是唯一真值源。
    page.reload()
    page.wait_for_selector(f'[data-task-id="{done_ids[0]}"]')
    assert history.locator('[data-testid="task-card"]').count() == history_total
    assert "history=all" in page.url

    # 收起：回到 5 条并清掉 URL 参数。
    page.get_by_role("button", name="收起").click()
    page.wait_for_function(
        "document.querySelectorAll("
        "'[data-testid=\"task-group-history\"] [data-testid=\"task-card\"]').length === 5")
    assert "history=all" not in page.url

    # 展开后换筛选：自动收起并清参数；回「全部」仍是折叠态。
    page.get_by_role("button", name="展开全部").click()
    page.wait_for_selector(f'[data-task-id="{done_ids[0]}"]')
    page.locator(".tc-filters button", has_text="已结束").click()
    page.wait_for_selector(f'[data-task-id="{done_ids[0]}"]')
    assert "history=all" not in page.url
    assert page.locator(".tc-group").count() == 0
    page.locator(".tc-filters button", has_text="全部").click()
    page.wait_for_selector('[data-testid="task-group-history"]')
    assert history.locator('[data-testid="task-card"]').count() == 5
    assert "history=all" not in page.url
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_archive_leaves_inbox_and_restores(task_server, browser):
    """PROD-01 剩余项：归档只收起、不关闭；默认收件箱排除，已归档可见并可恢复。

    断言口径来自 PRD prd-task-archive.md §2/§3：入口只在已结束任务上、归档后
    主视图消失、「已归档」筛选（写 URL、刷新保持）能看到且状态不变、恢复后
    回到「已结束」、未结束任务没有入口。
    """
    base, repo = task_server
    root = repo.parent
    base_time = time.time()
    done_id = _seed_task(root, "归档 · 已完成", status="done", created_at=base_time)
    blocked_id = _seed_task(root, "归档 · 待你处理", status="blocked",
                            created_at=base_time + 0.000001)

    page = browser.new_page()
    page.goto(f"{base}/tasks")
    history = page.locator('[data-testid="task-group-history"]')
    history.wait_for()
    card = page.locator(f'[data-task-id="{done_id}"]')
    card.wait_for()
    # 未结束任务没有归档入口：不能让人以为「收起来 = 处理完了」。
    assert page.locator(f'[data-task-id="{blocked_id}"] [data-testid="task-archive"]').count() == 0
    assert page.get_by_role("button", name="已归档").inner_text().strip() == "已归档"

    # 归档：卡片离开主视图，回执挂在列表上。
    card.locator('[data-testid="task-archive"]').click()
    notice = page.locator('[data-testid="task-archive-notice"]')
    notice.wait_for()
    assert notice.inner_text() == "已归档，可在「已归档」中恢复。"
    page.wait_for_function(
        "(tid) => !document.querySelector(`[data-task-id=\"${tid}\"]`)", arg=done_id)

    # 「已归档」筛选：写 URL、刷新保持，状态仍是 done（归档 ≠ 关闭）。
    page.get_by_role("button", name="已归档").click()
    page.wait_for_selector(f'[data-task-id="{done_id}"]')
    assert "filter=archived" in page.url
    assert page.locator(".tc-group").count() == 0
    assert card.get_attribute("data-status") == "done"
    page.reload()
    page.wait_for_selector(f'[data-task-id="{done_id}"]')
    assert "filter=archived" in page.url

    # 恢复：离开已归档，回「已结束」原位；服务端 archived_at 清零。
    card.locator('[data-testid="task-restore"]').click()
    page.wait_for_selector("text=还没有归档的任务")
    assert page.locator(f'[data-task-id="{done_id}"]').count() == 0
    assert _json_request(f"{base}/api/tasks/{done_id}")["archived_at"] == 0
    page.locator(".tc-filters button", has_text="已结束").click()
    page.wait_for_selector(f'[data-task-id="{done_id}"]')
    assert "filter=archived" not in page.url
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_archived_filter_paginates_and_combines_with_search(task_server, browser):
    """「已归档」是单列表 + 分页，且能叠加搜索；归档任务不回流主视图。

    归档不新写一套列表逻辑（沿用 visibleTasks + PAGE_SIZE），这条用例防的是
    「筛选换了但分页/搜索只对 scopeTasks 生效」这类走样。
    """
    base, repo = task_server
    root = repo.parent
    now = time.time()
    token = "ZZ归档令牌"
    for index in range(25):
        _seed_task(root, f"归档分页 {index}", status="done",
                   archived_at=now, created_at=now - index * 0.001)
    hit_id = _seed_task(root, f"{token} 归档命中", status="cancelled",
                        archived_at=now, created_at=now + 0.001)

    page = browser.new_page()
    page.goto(f"{base}/tasks?filter=archived")
    page.wait_for_selector(f'[data-task-id="{hit_id}"]')
    assert page.locator('[data-testid="task-card"]').count() == 20
    pagination = page.locator(".tc-pagination")
    assert "共 26 条" in pagination.inner_text()
    pagination.get_by_role("button", name="下一页").click()
    page.wait_for_function("window.location.search.includes('page=2')")
    assert page.locator('[data-testid="task-card"]').count() == 6

    # 归档任务不进主视图：切回「全部」看不到，计数也不算进去。
    page.locator(".tc-filters button", has_text="全部").click()
    page.wait_for_function("!window.location.search.includes('filter=archived')")
    page.wait_for_function(
        "(tid) => !document.querySelector(`[data-task-id=\"${tid}\"]`)", arg=hit_id)

    # 已归档 + 搜索：命中只剩一条，分页消失。
    page.goto(f"{base}/tasks?filter=archived&q={token}")
    page.wait_for_selector(f'[data-task-id="{hit_id}"]')
    assert page.locator('[data-testid="task-card"]').count() == 1
    assert page.locator(".tc-pagination").count() == 0
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_list_search_combines_with_filter_and_has_empty_state(task_server, browser):
    """P1 搜索：标题/目标、仓库路径都能搜；与筛选叠加；空结果说清原因并可清除。"""
    base, repo = task_server
    token = "ZZ搜索令牌"
    title_id = _seed_task(repo.parent, f"{token} 标题命中", status="done")
    running_id = _seed_task(repo.parent, f"{token} 进行中", status="running")
    repo_id = _seed_task(
        repo.parent, "只有仓库路径命中", status="done",
        repo_root="/tmp/facta-search-repo",
    )
    total = len(_open_tasks(base))

    page = browser.new_page()
    page.goto(f"{base}/tasks")
    search = page.locator(".tc-search input")
    search.fill(token)
    page.wait_for_function("document.querySelectorAll('[data-testid=\"task-card\"]').length === 2")
    assert page.locator(f'[data-task-id="{title_id}"]').count() == 1
    assert page.locator(f'[data-task-id="{running_id}"]').count() == 1
    assert page.locator(f'[data-task-id="{repo_id}"]').count() == 0
    assert page.locator(".tc-list-head > div:first-child > span").inner_text() == f"2 / {total}"
    assert "q=" in page.url

    # 搜索与筛选叠加：进行中只留下 running 那条。
    page.locator(".tc-filters button", has_text="进行中").click()
    page.wait_for_function(
        f"document.querySelectorAll('[data-task-id=\"{running_id}\"]').length === 1")
    assert page.locator('[data-testid="task-card"]').count() == 1
    assert page.locator(f'[data-task-id="{title_id}"]').count() == 0

    # 仓库路径搜索：先回全部筛选，再按路径片段搜。
    page.locator(".tc-filters button", has_text="全部").click()
    search.fill("facta-search-repo")
    page.wait_for_function(
        f"document.querySelectorAll('[data-task-id=\"{repo_id}\"]').length === 1")
    assert page.locator('[data-testid="task-card"]').count() == 1

    page.reload()
    page.wait_for_selector(f'[data-task-id="{repo_id}"]')
    assert search.input_value() == "facta-search-repo"

    missing = "zz-no-such-task"
    search.fill(missing)
    page.get_by_text(f"没有匹配「{missing}」的任务").wait_for()
    assert page.locator('[data-testid="task-card"]').count() == 0
    page.get_by_role("button", name="清除搜索").click()
    page.wait_for_function("document.querySelectorAll('[data-testid=\"task-card\"]').length > 0")
    assert search.input_value() == ""
    assert "q=" not in page.url
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_summary_renders_markdown_and_strips_unsafe_html(task_server, browser):
    """PROD-11 剩余项：任务摘要按 Markdown 渲染，但脚本/事件属性/危险链接被清掉。"""
    base, repo = task_server
    run_id = uuid.uuid4().hex
    task_id = _seed_task(repo.parent, "Markdown 摘要渲染", run_ids=[run_id])
    _seed_run(repo.parent, run_id, task_id, (
        "## 交付摘要\n\n"
        "- **已完成**：`README` 校对\n"
        "- 待办：补充截图\n\n"
        "```bash\npytest -q\n```\n\n"
        "[危险链接](javascript:window.__xss=1)\n\n"
        '<img src=x onerror="window.__xss=2">\n\n'
        "<script>window.__xss=3</script>"
    ))

    page = browser.new_page()
    page.goto(f"{base}/tasks?task={task_id}")
    # PRD prd-task-detail-workbench：运行输出在「对话」页签里回看。
    page.get_by_test_id("task-tab-log").click()
    page.locator(".task-result h2").wait_for()
    assert page.locator(".task-result h2").inner_text() == "交付摘要"
    assert "已完成" in page.locator(".task-result .task-markdown strong").inner_text()
    assert "pytest -q" in page.locator(".task-result pre code").inner_text()
    assert page.locator(".task-result script, .task-result img").count() == 0
    assert page.evaluate("window.__xss") is None
    danger = page.locator(".task-result a", has_text="危险链接")
    assert danger.count() == 1
    assert danger.get_attribute("href") is None
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_auxiliary_text_is_readable(task_server, browser):
    """PROD-06：任务页辅助文字不再用 9–10px 浅灰；最小 11px，次要信息用 #667085。"""
    base, repo = task_server
    task_id = _seed_task(
        repo.parent, "可读性任务", status="blocked", blocked_reason="等待补充信息")
    page = browser.new_page()

    def px(selector):
        return page.locator(selector).first.evaluate(
            "el => parseFloat(getComputedStyle(el).fontSize)")

    page.goto(f"{base}/tasks?task={task_id}")
    page.locator(".task-next").wait_for()
    assert px(".task-next") >= 12
    assert px(".task-context") >= 11
    assert page.locator(".task-context").first.evaluate(
        "el => getComputedStyle(el).color") == "rgb(102, 112, 133)"
    # P0-06：交付面板说明与既有折叠区副标题沿用 11px 辅助字号
    assert px(".task-panel__head small") >= 11
    assert px(".task-detail-section > summary small") >= 11

    page.set_viewport_size({"width": 390, "height": 844})
    assert px(".task-next") >= 11
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

    page.goto(f"{base}/tasks")
    assert px(".tc-overview__lead > span") >= 11
    assert px(".tc-list-head > div:first-child > span") >= 12
    assert px(".tc-filters button") >= 12
    assert page.locator(".tc-overview__lead > span").evaluate(
        "el => getComputedStyle(el).color") == "rgb(102, 112, 133)"
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_done_task_primary_action_reads_view_result(task_server, browser):
    """完成态列表卡的主按钮说「查看结果」，不再说「查看任务」（复审 §6.4）。"""
    base, repo = task_server
    task_id = _seed_task(repo.parent, "完成态主行动文案")
    page = browser.new_page()
    page.goto(f"{base}/tasks")
    card = page.locator(f'[data-testid="task-card"][data-task-id="{task_id}"]')
    card.wait_for()
    assert card.locator("a.tp-btn-primary").inner_text() == "查看结果"
    assert "查看任务" not in card.inner_text()
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_detail_delivery_panels_show_honest_empty_facts(task_server, browser):
    """P0-06：交付主列常驻，没有数据时给缺失原文，不拿空面板或成功色充数。"""
    base, repo = task_server
    plain_id = _seed_task(repo.parent, "交付主列 · 无交付数据")
    page = browser.new_page()
    page.goto(f"{base}/tasks?task={plain_id}")
    page.wait_for_selector('[data-testid="task-card"]')
    delivery = page.get_by_test_id("task-detail-delivery")
    delivery.wait_for()
    assert page.get_by_test_id("task-changes").count() == 1
    assert "暂时无法判断变更状态。" in page.get_by_test_id("change-undetermined").inner_text()
    # 检查空态与验收空态分开说，不能因为任务 done 就显示通过
    assert "未记录检查" in page.get_by_test_id("task-check-empty").inner_text()
    assert page.get_by_test_id("acceptance-panel").count() == 1
    assert "未设置验收" in delivery.inner_text()
    assert "检查已通过" not in page.locator('[data-testid="task-card"]').inner_text()
    # 无 Run 仍不渲染运行记录；技术详情始终存在（只是默认折叠）
    assert page.locator('[data-testid="task-detail-runs"]').count() == 0
    assert page.locator(".task-technical").count() == 1
    page.close()

    # 有验收契约时，验收区照常出现，不被「按需展示」误伤
    contract_id = _seed_task(repo.parent, "动态详情 · 有验收契约", acceptance={
        "items": [{"id": "delivery", "statement": "交付物可用", "required": True,
                   "evidence": {"kind": "human"}}],
    })
    page = browser.new_page()
    page.goto(f"{base}/tasks?task={contract_id}")
    page.locator('[data-testid="task-detail-delivery"]').wait_for()
    assert page.locator('[data-testid="acceptance-panel"]').count() == 1
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_detail_loading_empty_and_failure_states(task_server, browser):
    """P0-05 第二批：详情加载/空/失败各用自己的原文，不和列表共用一句话。

    加载态压住 `/api/tasks**`（含 SSE）：请求不响应，页面停在「正在读取任务…」。
    失败态返回 503 并断开 SSE，避免推送快照把错误态覆盖掉；放开后点「重试」
    必须能渲染出任务详情——错误提示给的是可执行动作，不是只解释原因。
    """
    base, repo = task_server

    page = browser.new_page()
    page.route("**/api/tasks**", lambda route: None)   # 不响应 = 一直是加载中
    page.goto(f"{base}/tasks?task={uuid.uuid4().hex}")
    loading = page.get_by_test_id("task-detail-loading")
    loading.wait_for()
    assert "正在读取任务" in loading.inner_text()
    assert page.get_by_role("link", name="返回任务列表").is_visible()
    page.close()

    page = browser.new_page()
    page.goto(f"{base}/tasks?task={uuid.uuid4().hex}")
    empty = page.get_by_test_id("task-detail-empty")
    empty.wait_for()
    assert "找不到该任务。它可能已被删除，或链接里的任务标识不对。" in empty.inner_text()
    assert empty.get_by_role("link", name="返回任务列表").get_attribute("href").startswith("/tasks")
    # 任务不存在不是输入错误：空态不用红色告警打断读屏
    assert page.locator('[data-testid="task-detail-empty"][role="alert"]').count() == 0
    page.close()

    task_id = _seed_task(repo.parent, "详情失败态恢复")

    def broken(route):
        if urlsplit(route.request.url).path.startswith("/api/tasks"):
            route.fulfill(
                status=503, content_type="application/json",
                body=json.dumps({"detail": "服务暂时不可用"}),
            )
        else:
            route.continue_()

    page = browser.new_page()
    page.route("**/api/tasks**", broken)
    page.goto(f"{base}/tasks?task={task_id}")
    err = page.get_by_test_id("task-detail-error")
    err.wait_for()
    text = err.inner_text()
    assert "读取任务失败" in text and "服务暂时不可用" in text
    page.unroute("**/api/tasks**")
    err.get_by_role("button", name="重试").click()
    page.locator(f'[data-testid="task-card"][data-task-id="{task_id}"]').wait_for()
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_detail_coding_context_and_permission_hint(task_server, browser):
    """P0-05 第二批：详情首屏回答「改哪个仓库、哪条分支、我能写吗」。

    只读任务给一句后果说明 + 「去发起一次可写任务」出口；可写任务说明逐次确认；
    主 Agent 任务服务端恒报 readonly，但写入由逐次确认把关，不能标成只读。
    """
    base, repo = task_server
    readonly_id = _seed_task(
        repo.parent, "只读任务的写入边界", skill="review", authorization="readonly",
        repo_root=str(repo), target_branch="main",
    )
    write_id = _seed_task(
        repo.parent, "可写任务的逐次确认", skill="demo", authorization="write",
        repo_root=str(repo), target_branch="main",
    )
    main_id = _seed_task(repo.parent, "主 Agent 任务不标只读", repo_root=str(repo))

    page = browser.new_page()
    page.goto(f"{base}/tasks?task={readonly_id}")
    page.locator(f'[data-testid="task-card"][data-task-id="{readonly_id}"]').wait_for()
    assert page.get_by_test_id("task-context-branch").inner_text() == "目标分支 main"
    assert page.get_by_test_id("task-context-permission").inner_text() == "权限：只读"
    note = page.get_by_test_id("task-permission-note")
    assert "只读任务不会修改仓库文件" in note.inner_text()
    assert note.get_by_role("link", name="去发起一次可写任务").get_attribute("href") == "/compose"
    # 技术详情不再重复仓库/分支/授权：同一事实只在一处说
    technical = page.locator(".task-technical").evaluate("el => el.textContent")
    assert "目标分支" not in technical and "readonly" not in technical

    page.goto(f"{base}/tasks?task={write_id}")
    page.locator(f'[data-testid="task-card"][data-task-id="{write_id}"]').wait_for()
    assert page.get_by_test_id("task-context-permission").inner_text() == "权限：可写 · 逐次确认"
    assert "写入前会逐个操作向你确认" in page.get_by_test_id("task-permission-note").inner_text()

    page.goto(f"{base}/tasks?task={main_id}")
    page.locator(f'[data-testid="task-card"][data-task-id="{main_id}"]').wait_for()
    assert page.get_by_test_id("task-context-permission").inner_text() == "权限：可写 · 逐次确认"
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_detail_primary_action_targets_section(task_server, browser):
    """P0-05 第二批：详情首屏只有一个主行动，指向既有区块（不新增写路径）。"""
    base, repo = task_server
    contract = {
        "items": [{"id": "AC1", "statement": "可核对", "required": True, "evidence": {"kind": "human"}}],
    }
    cases = [
        (_seed_task(
            repo.parent, "待验收的主行动", status="waiting-steer", acceptance=contract,
            outcome_evidence="unverified:incomplete",
        ), "核对并确认", "#task-delivery"),
        (_seed_task(repo.parent, "完成态的主行动", acceptance=contract),
         "查看结果", "#task-delivery"),
        (_seed_task(repo.parent, "失败态的主行动", status="failed", blocked_reason="执行中断：无法定位文件"),
         "查看问题", "#task-red-hint"),
    ]
    page = browser.new_page()
    for task_id, label, target in cases:
        page.goto(f"{base}/tasks?task={task_id}")
        primary = page.get_by_test_id("task-primary-action")
        primary.wait_for()
        assert primary.inner_text() == label
        assert primary.get_attribute("href") == target
        assert page.locator(".task-actions-main a.tp-btn-primary").count() == 1
    # 待审批：审批卡在工作台「审批」页签里，主行动直接切页签（不再是页内锚点）。
    approval_id = _seed_task(repo.parent, "待确认的主行动", status="waiting-approval")
    page.goto(f"{base}/tasks?task={approval_id}")
    primary = page.get_by_test_id("task-primary-action")
    primary.wait_for()
    assert primary.inner_text() == "去确认"
    primary.click()
    assert page.get_by_test_id("task-tab-approval").get_attribute("aria-selected") == "true"
    page.wait_for_selector('[data-testid="approval-panel"]')
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_change_panel_never_fakes_no_changes(task_server, browser):
    """P0-06：没有 worktree 时按事实分四种原文，任何一种都不写成「无改动」。

    已收口的三种事实（合入／丢弃／沙箱无产出）逐字断言：合入必须先说「改动已合入
    <sha>」，「没有遗留待合内容」单独一句——旧文案「已确认无沙箱改动」既能读成
    「没有改动」，也能读成「没有未处理改动」（UX-20261213-01）。
    """
    base, repo = task_server
    cases = [
        (_seed_task(
            repo.parent, "变更面板 · 只读", skill="review", authorization="readonly",
            repo_root=str(repo), target_branch="main",
        ), "change-readonly", "只读任务不会修改仓库文件。"),
        (_seed_task(
            repo.parent, "变更面板 · 直接写", skill="demo", authorization="write",
            repo_root=str(repo),
        ), "change-no-preview", "当前无法提供变更预览。本任务直接写在仓库里，Facta 没有保留它的改动快照。"),
        (_seed_task(
            repo.parent, "变更面板 · 已合入", merge_status="merged",
            merge_commit="a" * 40, disposition={"status": "merged", "detail": "已合入"},
        ), "change-settled", None),
        (_seed_task(
            repo.parent, "变更面板 · 已丢弃", merge_status="discarded",
            disposition={"status": "discarded", "detail": "已丢弃"},
        ), "change-settled", None),
        (_seed_task(
            repo.parent, "变更面板 · 沙箱无产出",
            disposition={"status": "empty", "detail": "沙箱里没有产物可合入"},
        ), "change-settled", None),
        (_seed_task(repo.parent, "变更面板 · 无法判断"),
         "change-undetermined", "暂时无法判断变更状态。"),
    ]
    # 已收口按服务端事实逐字给结论与「遗留」两句，不再用一句「无沙箱改动」盖住。
    settled_copy = {
        cases[2][0]: ("改动已合入 aaaaaaaaaa。", "沙箱已清理，没有遗留待合内容。"),
        cases[3][0]: ("改动已丢弃。", "沙箱已清理，没有遗留待合内容。"),
        cases[4][0]: ("沙箱里没有产生改动。", None),
    }
    page = browser.new_page()
    for task_id, testid, copy in cases:
        page.goto(f"{base}/tasks?task={task_id}")
        panel = page.get_by_test_id(testid)
        panel.wait_for()
        if copy is not None:
            assert copy in panel.inner_text()
        assert "无沙箱改动" not in page.get_by_test_id("task-changes").inner_text()
        assert "无改动" not in page.get_by_test_id("task-changes").inner_text()
    for task_id, (summary, leftover) in settled_copy.items():
        page.goto(f"{base}/tasks?task={task_id}")
        assert page.get_by_test_id("change-settled-summary").inner_text() == summary
        leftover_line = page.get_by_test_id("change-settled-leftover")
        if leftover is None:
            assert leftover_line.count() == 0
        else:
            assert leftover_line.inner_text() == leftover
    # 只读任务给可执行出口，不让用户卡在一条本来就不能写的任务上
    page.goto(f"{base}/tasks?task={cases[0][0]}")
    assert page.get_by_test_id("change-readonly").get_by_role(
        "link", name="去发起一次可写任务").get_attribute("href") == "/compose"
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_change_panel_loads_segments_and_warns(task_server, browser):
    """P0-06：点「查看文件变更」拉到四段与逐文件 diff，合入前能看到候选警示。"""
    base, repo = task_server
    task_id = _seed_task(
        repo.parent, "变更面板 · 多文件 diff", status="done",
        worktree=str(repo.parent / "wt-diff"), target_branch="main", baseline="b" * 40,
        verifications=[{"name": "pytest -q", "result": "passed", "candidate": "cand-1"}],
    )
    payload = {
        "changes": "M a.py\nM b.py",
        "segments": {
            "committed": (
                "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n+one\n"
                "diff --git a/b.py b/b.py\n--- a/b.py\n+++ b/b.py\n+two\n"
            ),
            "staged": "",
            "unstaged": "",
            "untracked": "=== c.txt ===\nnew\n",
        },
        "baseline_inferred": True,
        "candidate": "cand-1",
        "state": "ok",
        "verifications": [],
    }
    page = browser.new_page()
    page.route(
        f"**/api/tasks/{task_id}/worktree",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(payload, ensure_ascii=False),
        ) if route.request.method == "GET" else route.continue_(),
    )
    page.goto(f"{base}/tasks?task={task_id}")
    page.get_by_test_id("task-changes").wait_for()
    # 未加载前合入禁用：先看 diff 再决定，避免空候选直接 409
    assert page.get_by_role("button", name="批准合入").is_disabled()
    page.get_by_role("button", name="查看文件变更").click()
    diff = page.get_by_test_id("task-diff")
    diff.wait_for()
    text = diff.inner_text()
    for label in ("已提交未合入", "已暂存", "未暂存", "未跟踪"):
        assert label in text
    assert "基线为推断值" in text
    assert page.get_by_test_id("diff-file").count() == 2
    assert page.get_by_role("button", name="批准合入").is_enabled()
    # 合入与丢弃和 diff 同处一块
    panel = page.get_by_test_id("task-changes")
    assert panel.get_by_role("button", name="丢弃变更").count() == 1
    # 窄屏：diff 自身滚动，页面不横向溢出，收口按钮不被遮挡
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert panel.get_by_role("button", name="丢弃变更").is_visible()
    assert panel.get_by_role("button", name="批准合入").is_visible()
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_discard_requires_inline_confirmation(task_server, browser):
    """S2：丢弃不可恢复；第一次点击只展开确认行，确认后才调用一次收口接口。"""
    base, repo = task_server
    task_id = _seed_task(
        repo.parent, "丢弃前先确认", status="done", skill="demo", authorization="write",
        worktree=str(repo.parent / "wt-discard"), target_branch="main", baseline="b" * 40,
    )
    payload = {
        "changes": "M a.py",
        "segments": {
            "committed": "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n+one\n",
            "staged": "", "unstaged": "", "untracked": "",
        },
        "candidate": "cand-1",
        "state": "ok",
        "verifications": [],
    }
    calls = {"get": 0, "post": []}
    # 用服务端真实返回的任务形状做可控快照：丢弃成功后把它翻成 discarded，
    # 避免依赖 SSE / 60s 兜底轮询的时序。
    api_task = next(
        task for task in _json_request(f"{base}/api/tasks")
        if task["task_id"] == task_id
    )

    def handler(route):
        url = route.request.url.split("?")[0]
        if "/api/tasks/events" in url:
            # 关掉真实 SSE，避免旧 snapshot 覆盖下面这份可控任务事实。
            route.fulfill(status=200, headers={"content-type": "text/event-stream"}, body="")
            return
        if url.endswith("/api/tasks"):
            route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps([api_task], ensure_ascii=False),
            )
            return
        if url.endswith(f"/api/tasks/{task_id}/worktree"):
            if route.request.method == "GET":
                calls["get"] += 1
                route.fulfill(
                    status=200, content_type="application/json",
                    body=json.dumps(payload, ensure_ascii=False),
                )
                return
            calls["post"].append(route.request.post_data_json)
            # 模拟服务端收口后的任务事实：沙箱已清、状态落 discarded。
            api_task.update({
                "merge_status": "discarded",
                "worktree": None,
                "disposition": {"status": "discarded", "detail": "已丢弃"},
            })
            route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(
                    {"status": "discarded", "result": "已丢弃", "cleared": True},
                    ensure_ascii=False),
            )
            return
        route.continue_()

    page = browser.new_page()
    page.route("**/api/**", handler)
    page.goto(f"{base}/tasks?task={task_id}")
    page.get_by_role("button", name="查看文件变更").click()
    page.get_by_test_id("task-diff").wait_for()
    assert calls["get"] == 1

    # 第一次点击只展开确认行，不发写请求；原丢弃按钮让位给确认动作。
    page.get_by_role("button", name="丢弃变更").click()
    confirm = page.get_by_test_id("discard-confirm")
    confirm.wait_for()
    assert "不可恢复" in confirm.inner_text()
    assert calls["post"] == []
    assert page.get_by_role("button", name="丢弃变更").count() == 0

    # 取消回到原状，仍不发请求。
    confirm.get_by_role("button", name="算了").click()
    assert page.get_by_test_id("discard-confirm").count() == 0
    assert calls["post"] == []

    # 再次展开并确认：只调用一次，动作为 discard。
    page.get_by_role("button", name="丢弃变更").click()
    page.get_by_test_id("discard-confirm").get_by_role("button", name="确认丢弃").click()
    page.wait_for_function(
        "() => !document.querySelector('[data-testid=discard-confirm]')")
    assert len(calls["post"]) == 1
    assert calls["post"][0]["action"] == "discard"
    # 任务事实翻为 discarded 后，面板应立即进入既有空态；再刷新一次仍是同一事实。
    settled = page.get_by_test_id("change-settled-summary")
    settled.wait_for()
    assert settled.inner_text() == "改动已丢弃。"
    assert page.get_by_test_id("change-settled-leftover").inner_text() == (
        "沙箱已清理，没有遗留待合内容。")
    page.reload()
    settled.wait_for()
    assert settled.inner_text() == "改动已丢弃。"
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_diff_long_path_wraps_at_390px(task_server, browser):
    """S3：390px 下长 diff 路径在卡片内换行，不被 overflow:hidden 裁掉。"""
    base, repo = task_server
    long_path = (
        "src/facta/server/static/fw/assets/very_long_directory_name/"
        "another_directory/file_name_with_many_segments_example.py"
    )
    task_id = _seed_task(
        repo.parent, "窄屏长路径", status="done", skill="demo", authorization="write",
        worktree=str(repo.parent / "wt-long-path"), target_branch="main", baseline="b" * 40,
    )
    payload = {
        "changes": f"M {long_path}",
        "segments": {
            "committed": (
                f"diff --git a/{long_path} b/{long_path}\n"
                "--- a/file\n+++ b/file\n+one\n"
            ),
            "staged": "", "unstaged": "", "untracked": "",
        },
        "candidate": "cand-1",
        "state": "ok",
        "verifications": [],
    }
    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.route(
        f"**/api/tasks/{task_id}/worktree",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(payload, ensure_ascii=False),
        ) if route.request.method == "GET" else route.continue_(),
    )
    page.goto(f"{base}/tasks?task={task_id}")
    page.get_by_role("button", name="查看文件变更").click()
    page.get_by_test_id("task-diff").wait_for()

    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    card = page.get_by_test_id("task-card")
    assert card.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    summary = page.locator('[data-testid="diff-file"] summary').first
    assert summary.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert page.get_by_role("button", name="批准合入").is_visible()
    assert page.get_by_role("button", name="丢弃变更").is_visible()
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_change_panel_retries_failed_preview_and_stale_candidate(task_server, browser):
    """P0-06：预览读取失败可重试；候选一变必须重新核验后才能再合入。"""
    base, repo = task_server
    task_id = _seed_task(
        repo.parent, "变更面板 · 失败重试", status="done",
        worktree=str(repo.parent / "wt-retry"), target_branch="main",
    )
    payload = {
        "changes": "M a.py",
        "segments": {
            "committed": "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n+one\n",
            "staged": "", "unstaged": "", "untracked": "",
        },
        "baseline_inferred": False,
        "candidate": "cand-1",
        "state": "ok",
        "verifications": [],
    }
    calls = {"get": 0, "post": 0}

    def handler(route):
        if route.request.method == "GET":
            calls["get"] += 1
            if calls["get"] == 1:
                route.fulfill(
                    status=503, content_type="application/json",
                    body=json.dumps({"detail": "服务暂时不可用"}),
                )
                return
            route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(payload, ensure_ascii=False),
            )
            return
        calls["post"] += 1
        route.fulfill(
            status=409, content_type="application/json",
            body=json.dumps({"detail": "候选内容或目标已变化，请重新生成预览并确认"}),
        )

    page = browser.new_page()
    page.route(f"**/api/tasks/{task_id}/worktree", handler)
    page.goto(f"{base}/tasks?task={task_id}")
    page.get_by_role("button", name="查看文件变更").click()
    failure = page.get_by_test_id("change-load-error")
    failure.wait_for()
    assert "变更预览读取失败" in failure.inner_text() and "服务暂时不可用" in failure.inner_text()
    failure.get_by_role("button", name="重试").click()
    page.get_by_test_id("task-diff").wait_for()

    page.get_by_role("button", name="批准合入").click()
    stale = page.get_by_test_id("change-stale")
    stale.wait_for()
    assert "产物已变化，请重新核验" in stale.inner_text()
    assert page.get_by_role("button", name="批准合入").count() == 0
    calls_before = calls["get"]
    stale.get_by_role("button", name="重新核验").click()
    page.get_by_test_id("task-diff").wait_for()
    assert page.get_by_test_id("change-stale").count() == 0
    assert calls["get"] > calls_before
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_flow_groups_subtasks_by_batch_and_opens_output(task_server, browser):
    """子任务降级为流水步骤：按批归组，点步骤在「对话」页签回看这张卡。"""
    base, repo = task_server
    task_id = _seed_task(repo.parent, "流水里的分工")
    _seed_subtask(repo.parent, task_id, 1, "completed")
    _seed_subtask(repo.parent, task_id, 2, "failed")

    page = browser.new_page()
    page.goto(f"{base}/tasks?task={task_id}")
    batch = page.get_by_test_id("flow-batch")
    batch.first.wait_for()
    assert "第 1 批分工" in batch.first.inner_text()
    steps = page.locator('[data-testid="flow-step"][data-kind="subtask"]')
    assert steps.count() == 2
    # 默认在「变更 diff」页签：输出面板在 DOM 里但不可见
    card = page.locator('[data-testid="subtask-output"] [data-testid="subtask-card"]')
    assert not card.is_visible()

    steps.nth(1).click()
    assert page.get_by_test_id("task-tab-log").get_attribute("aria-selected") == "true"
    card.wait_for(state="visible")
    assert card.get_attribute("data-status") == "failed"
    assert page.locator('[data-testid="subtask-error"]').is_visible()
    # 继续 / 重试入口跟着卡走（不再有独立的协作面板）
    assert page.get_by_test_id("subtask-retry").is_visible()
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_flow_without_activity_is_single_line(task_server, browser):
    """无运行也无分工：流水只留「任务已提交」，给一句下一步说明。"""
    base, repo = task_server
    task_id = _seed_task(repo.parent, "无活动时流水收敛")
    page = browser.new_page()
    page.goto(f"{base}/tasks?task={task_id}")
    empty = page.get_by_test_id("flow-empty")
    empty.wait_for()
    assert "任务开始执行后" in empty.inner_text()
    assert page.locator('[data-testid="flow-batch"]').count() == 0
    assert page.locator('[data-testid="flow-step"]').count() == 1
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_workbench_stacks_on_mobile_and_keeps_step_lookback(task_server, browser):
    """390px：流水与页签面板纵向堆叠，点分工步骤仍能回看输出，无横向滚动。"""
    base, repo = task_server
    task_id = _seed_task(repo.parent, "手机端工作台")
    _seed_subtask(repo.parent, task_id, 1, "completed")
    _seed_subtask(repo.parent, task_id, 2, "completed")

    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.goto(f"{base}/tasks?task={task_id}")
    steps = page.locator('[data-testid="flow-step"][data-kind="subtask"]')
    steps.first.wait_for()
    assert steps.count() == 2
    flow = page.get_by_test_id("task-flow").bounding_box()
    panel = page.locator("#task-workbench-panel").bounding_box()
    assert panel["y"] > flow["y"]        # 单列堆叠：面板在流水下方

    steps.nth(0).click()
    page.locator('[data-testid="subtask-output"] [data-testid="subtask-card"]').wait_for(state="visible")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_workbench_tabs_switch_panels_without_leaving_page(task_server, browser):
    """三页签同页切换：变更 diff（默认）/ 对话 / 审批，各有独立面板。"""
    base, repo = task_server
    task_id = _seed_task(repo.parent, "工作台三页签")
    page = browser.new_page()
    page.goto(f"{base}/tasks?task={task_id}")
    tabs = page.locator('[role="tab"]')
    tabs.first.wait_for()
    assert [tabs.nth(i).inner_text() for i in range(tabs.count())] == ["变更 diff", "对话", "审批"]
    assert page.get_by_test_id("task-tab-diff").get_attribute("aria-selected") == "true"
    assert page.get_by_test_id("task-changes").is_visible()

    page.get_by_test_id("task-tab-log").click()
    assert page.get_by_test_id("task-tab-log").get_attribute("aria-selected") == "true"
    assert page.locator("#task-tabpanel-log").is_visible()
    assert not page.locator("#task-tabpanel-diff").is_visible()
    assert page.get_by_test_id("task-output").is_visible()

    page.get_by_test_id("task-tab-approval").click()
    page.wait_for_selector('[data-testid="approval-panel"]')
    assert page.get_by_test_id("approval-empty").is_visible()
    assert not page.locator("#task-tabpanel-log").is_visible()
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_flow_subtask_error_is_recoverable(task_server, browser):
    """流水四态之失败：分工读不到时报错并可重试，不遮挡其余事实。"""
    base, repo = task_server
    task_id = _seed_task(repo.parent, "流水分工读取失败")
    calls = {"n": 0}

    def handler(route):
        calls["n"] += 1
        if calls["n"] == 1:
            route.fulfill(status=503, content_type="application/json",
                          body=json.dumps({"detail": "服务暂时不可用"}))
            return
        route.continue_()

    page = browser.new_page()
    page.route(f"**/api/tasks/{task_id}/subtasks", handler)
    page.goto(f"{base}/tasks?task={task_id}")
    failure = page.get_by_test_id("flow-subtask-error")
    failure.wait_for()
    assert "分工读取失败" in failure.inner_text() and "服务暂时不可用" in failure.inner_text()
    # 流水本身不因分工读取失败而消失
    assert page.get_by_test_id("flow-step").count() >= 1
    failure.get_by_role("button", name="重试").click()
    page.wait_for_function(
        "() => document.querySelectorAll('[data-testid=flow-subtask-error]').length === 0")
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_steer_bar_is_always_visible(task_server, browser):
    """底部纠偏输入常驻：不需要先展开一行标题，直接可写（PRD §2）。"""
    base, repo = task_server
    task_id = _seed_task(repo.parent, "底部补充说明", status="waiting-steer")

    page = browser.new_page()
    page.goto(f"{base}/tasks?task={task_id}")
    bar = page.get_by_test_id("task-steer")
    bar.wait_for()
    assert "补充说明" in bar.inner_text()
    field = page.get_by_test_id("task-instruction")
    assert field.is_visible()
    assert field.get_attribute("placeholder").startswith("补充说明后任务重新排队")
    assert "直接继续" in bar.inner_text()

    # 390px 展开后仍无横向滚动（输入区与按钮纵向堆叠）。
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_running_task_accepts_append_steer_in_bottom_bar(task_server, browser):
    """运行中追加一句话纠偏：底部输入直达活动 Run；失败留在输入框可就地重试。

    Run 状态与纠偏回执在浏览器层打桩：真值端点（422/409 语义）由路由层用例
    覆盖，这里钉的是「输入 → 活动 Run → 回执/错误」这条界面链路。
    """
    base, repo = task_server
    run_id = uuid.uuid4().hex
    task_id = _seed_task(repo.parent, "运行中追加纠偏", status="running", run_ids=[run_id])
    _seed_run(repo.parent, run_id, task_id, "", status="running")
    calls = {"steer": 0, "bodies": []}

    def steer_handler(route):
        calls["steer"] += 1
        calls["bodies"].append(route.request.post_data)
        if calls["steer"] == 1:
            route.fulfill(status=202, content_type="application/json",
                          body=json.dumps({"status": "queued"}))
        else:
            route.fulfill(status=409, content_type="application/json",
                          body=json.dumps({"detail": "Run 已结束，无法纠偏"}))
    page = browser.new_page()
    page.route(f"**/api/runs/{run_id}/steer", steer_handler)
    page.route("**/api/tasks/events", lambda route: route.abort())
    page.route("**/api/runs", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps([{
            "run_id": run_id, "session_id": "", "status": "running",
            "title": "运行中的 Run", "preview": "", "created_at": time.time(),
        }], ensure_ascii=False),
    ))
    page.goto(f"{base}/tasks?task={task_id}")
    field = page.get_by_test_id("task-instruction")
    field.wait_for()
    assert field.get_attribute("placeholder") == "追加一句话纠偏（运行中发送，下一动作前生效）"
    field.fill("测试覆盖 auth 分支")
    with page.expect_response(
        lambda res: res.url.endswith(f"/api/runs/{run_id}/steer") and res.request.method == "POST"
    ) as sent:
        page.get_by_role("button", name="发送指令").click()
    assert sent.value.status == 202
    assert json.loads(calls["bodies"][0])["text"] == "测试覆盖 auth 分支"
    note = page.get_by_test_id("task-steer-note")
    note.wait_for()
    assert "下一次模型调用前生效" in note.inner_text()
    assert field.input_value() == ""

    # 失败：就地报错、输入不丢（PRD §6）
    field.fill("再试一次")
    page.get_by_role("button", name="发送指令").click()
    err = page.get_by_test_id("task-steer-error")
    err.wait_for()
    assert "Run 已结束" in err.inner_text()
    assert field.input_value() == "再试一次"
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_derived_evidence_explains_next_step_and_confirms(task_server, browser):
    """R3 补：V2 新任务自动要求证据时，界面不能只留一个沉默的红点。

    派生契约由服务端落盘（本用例直接造快照）；界面只读 `derived` 标记渲染
    说明与下一步，确认后走既有人工确认接口转 done。
    """
    base, repo = task_server
    task_id = _seed_task(
        repo.parent, "V2 无契约自动要求证据",
        status="waiting-steer",
        authorization="write",
        outcome_evidence="unverified:incomplete",
        blocked_reason="结果已生成，但验收未完成：AUTO-EVIDENCE",
        acceptance={
            "version": 1, "derived": True, "derived_reason": "risk_level=V2",
            "items": [{
                "id": "AUTO-EVIDENCE",
                "statement": "本任务涉及写入、命令执行或合入动作，需人工核对结果后确认交付。",
                "required": True, "evidence": {"kind": "human", "ref": "outcome"},
            }],
        },
        acceptance_results=[{
            "criterion_id": "AUTO-EVIDENCE", "status": "not_run", "detail": "待人工确认",
        }],
    )

    page = browser.new_page()
    page.goto(f"{base}/tasks?task={task_id}")
    hint = page.get_by_test_id("acceptance-derived-hint")
    hint.wait_for()
    assert "这条任务需要带证据才算完成" in hint.inner_text()
    assert "确认通过" in hint.inner_text() and "标记未通过" in hint.inner_text()
    assert "自动要求证据" in page.get_by_test_id("acceptance-derived-mark").inner_text()
    assert "需确认证据" in page.get_by_test_id("acceptance-verdict").inner_text()
    row = page.locator('[data-testid="acceptance-row"]').first
    assert row.get_attribute("data-status") == "not_run"
    assert "待确认" in row.inner_text()

    page.get_by_role("button", name="确认通过").click()
    page.wait_for_function(
        "() => (document.querySelector('[data-testid=acceptance-verdict]')?.textContent || '').includes('证据已确认')"
    )
    assert page.locator('[data-testid="task-card"]').get_attribute("data-status") == "done"
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_acceptance_rows_follow_server_order(task_server, browser):
    """验收明细按服务端返回顺序渲染，前端不再重排（IR-20261201-15）。

    顺序的唯一真值源是服务端：契约 items 与 acceptance_results 都按 ordinal 返回，
    界面顺序 = API 顺序，后续导出/分享不会出现两套顺序。
    """
    base, repo = task_server
    task_id = _seed_task(
        repo.parent, "验收顺序以服务端为准",
        acceptance={
            "items": [
                {"id": "AC1", "statement": "第一条", "required": True, "evidence": {"kind": "human"}},
                {"id": "AC2", "statement": "第二条", "required": True, "evidence": {"kind": "human"}},
                {"id": "AC3", "statement": "第三条", "required": True, "evidence": {"kind": "human"}},
            ],
        },
        acceptance_results=[
            {"criterion_id": "AC1", "status": "passed", "detail": "通过"},
            {"criterion_id": "AC2", "status": "failed", "detail": "未通过"},
            {"criterion_id": "AC3", "status": "passed", "detail": "通过"},
        ],
    )

    page = browser.new_page()
    page.goto(f"{base}/tasks?task={task_id}")
    page.locator('[data-testid="acceptance-toggle"]').click()
    rows = page.locator('[data-testid="acceptance-row"]')
    rows.first.wait_for()
    assert rows.count() == 3
    statuses = [rows.nth(index).get_attribute("data-status") for index in range(3)]
    # 服务端按契约 ordinal 返回：AC1 / AC2 / AC3，失败项不前置
    assert statuses == ["passed", "failed", "passed"]
    assert "AC1" in rows.nth(0).inner_text()
    assert "AC2" in rows.nth(1).inner_text() and "失败" in rows.nth(1).inner_text()
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_blocked_reason_and_action_error_stay_in_their_own_places(task_server, browser):
    """服务端原因与本次操作错误各归其位（IR-20261201-16 / PRD §6）。

    顶部红字只陈述 blocked_reason（服务端、带位置）；本次操作的错误就地显示在
    纠偏输入旁（PRD：失败保留输入、就地报错），不再把两件事塞进同一块红字。
    """
    base, repo = task_server
    task_id = _seed_task(
        repo.parent, "单一红色提示",
        status="waiting-steer",
        blocked_reason="归属冲突：现场保留待人工裁决",
    )

    page = browser.new_page()
    page.goto(f"{base}/tasks?task={task_id}")
    hint = page.get_by_test_id("task-red-hint")
    hint.wait_for()
    assert "归属冲突" in hint.inner_text()

    # 制造一次操作错误：该快照没有会话，点「补充说明并继续」会失败（404）
    page.get_by_test_id("task-instruction").fill("继续处理")
    page.get_by_role("button", name="补充说明并继续").click()
    failure = page.get_by_test_id("task-steer-error")
    failure.wait_for()
    assert failure.inner_text().strip()
    # 输入不丢，可就地重试
    assert page.get_by_test_id("task-instruction").input_value() == "继续处理"
    # 顶部仍只有服务端那条原因，不重复「本次操作」
    text = page.get_by_test_id("task-red-hint").inner_text()
    assert "归属冲突" in text and "本次操作" not in text
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_card_vertical_spacing_is_tightened(task_server, browser):
    """卡片纵向留白收紧到 8 / 12 两档，但不压字号与点击目标（复审 §6.5）。"""
    base, repo = task_server
    task_id = _seed_task(repo.parent, "卡片留白收紧")

    page = browser.new_page()
    page.goto(f"{base}/tasks")
    card = page.locator(f'[data-testid="task-card"][data-task-id="{task_id}"]')
    card.wait_for()
    metrics = card.evaluate("""(el) => {
      const own = getComputedStyle(el);
      const context = el.querySelector('.task-context');
      const actions = el.querySelector('.task-actions-main');
      return {
        padTop: parseFloat(own.paddingTop),
        padBottom: parseFloat(own.paddingBottom),
        contextTop: context ? parseFloat(getComputedStyle(context).marginTop) : 0,
        actionsTop: actions ? parseFloat(getComputedStyle(actions).marginTop) : 0,
        titleSize: parseFloat(getComputedStyle(el.querySelector('.task-title')).fontSize),
        listGap: parseFloat(getComputedStyle(el.parentElement).rowGap),
      };
    }""")
    assert metrics["padTop"] <= 16 and metrics["padBottom"] <= 14
    assert metrics["contextTop"] <= 8       # 标题与上下文同组，取 8px 档
    assert metrics["actionsTop"] <= 12      # 主行动前取 12px 档
    assert metrics["listGap"] <= 12
    assert metrics["titleSize"] >= 14       # 收紧留白不得挤压文字
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_card_spacing_holds_at_1440_width(task_server, browser):
    """1440px 宽屏：无横向滚动，留白仍为 8 / 12 两档，字号不被挤压（第五批队列 1）。"""
    base, repo = task_server
    task_id = _seed_task(repo.parent, "1440 宽屏留白")

    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto(f"{base}/tasks")
    card = page.locator(f'[data-testid="task-card"][data-task-id="{task_id}"]')
    card.wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    metrics = card.evaluate("""(el) => {
      const own = getComputedStyle(el);
      const context = el.querySelector('.task-context');
      const actions = el.querySelector('.task-actions-main');
      return {
        padTop: parseFloat(own.paddingTop),
        padBottom: parseFloat(own.paddingBottom),
        contextTop: context ? parseFloat(getComputedStyle(context).marginTop) : 0,
        actionsTop: actions ? parseFloat(getComputedStyle(actions).marginTop) : 0,
        titleSize: parseFloat(getComputedStyle(el.querySelector('.task-title')).fontSize),
        listGap: parseFloat(getComputedStyle(el.parentElement).rowGap),
      };
    }""")
    assert metrics["padTop"] <= 16 and metrics["padBottom"] <= 14
    assert metrics["contextTop"] <= 8
    assert metrics["actionsTop"] <= 12
    assert metrics["listGap"] <= 12
    assert metrics["titleSize"] >= 14
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_detail_spacing_holds_at_1440_width(task_server, browser):
    """详情页在 1440px 下同样无横向滚动、留白不漂移（IR-20261202-04）。"""
    base, repo = task_server
    task_id = _seed_task(
        repo.parent, "详情页 1440 留白",
        acceptance={
            "items": [
                {"id": "AC1", "statement": "第一条判据", "required": True, "evidence": {"kind": "human"}},
            ],
        },
        acceptance_results=[{"criterion_id": "AC1", "status": "passed", "detail": "通过"}],
    )

    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto(f"{base}/tasks?task={task_id}")
    card = page.locator(f'[data-testid="task-card"][data-task-id="{task_id}"]')
    card.wait_for()
    page.get_by_test_id("task-detail-delivery").wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    metrics = card.evaluate("""(el) => {
      const own = getComputedStyle(el);
      const detail = el.querySelector('.task-detail');
      return {
        padTop: parseFloat(own.paddingTop),
        padBottom: parseFloat(own.paddingBottom),
        detailTop: detail ? parseFloat(getComputedStyle(detail).marginTop) : 0,
        bodySize: parseFloat(getComputedStyle(el).fontSize),
      };
    }""")
    assert metrics["padTop"] <= 16 and metrics["padBottom"] <= 14
    assert metrics["detailTop"] <= 12      # 详情区与主体同用 12px 档（style.css:866）
    assert metrics["bodySize"] >= 13
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_long_goal_at_1440_wraps_without_squeezing_actions(task_server, browser):
    """长任务名 + 多按钮在 1440 下换行不挤压（第七批队列 1）。"""
    base, repo = task_server
    long_goal = (
        "核对导出顺序归属并把服务端作为唯一真值源同时补齐宽屏留白与折叠区提示合并的完整验收说明，"
        "并把冲突提示合并后仍保留带具体位置的那一条，确保长任务名在宽屏下换行而不挤压操作按钮"
    )
    task_id = _seed_task(
        repo.parent, long_goal,
        status="waiting-steer",
        worktree=str(repo.parent / "wt-long-title"),
        session_id="sess-long-title",
        source_session_id="sess-origin",
    )

    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto(f"{base}/tasks?task={task_id}")
    card = page.locator(f'[data-testid="task-card"][data-task-id="{task_id}"]')
    card.wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    layout = card.evaluate("""(el) => {
      const title = el.querySelector('.task-title');
      const head = el.querySelector('.task-head');
      const actions = el.querySelector('.task-actions-main');
      const buttons = [...actions.querySelectorAll('.tp-btn')];
      const overlaps = buttons.some((a, i) => buttons.some(
        (b, j) => i < j && a.getBoundingClientRect().left < b.getBoundingClientRect().right
          && b.getBoundingClientRect().left < a.getBoundingClientRect().right
          && a.getBoundingClientRect().top < b.getBoundingClientRect().bottom
          && b.getBoundingClientRect().top < a.getBoundingClientRect().bottom));
      return {
        titleLines: Math.round(title.getBoundingClientRect().height / parseFloat(getComputedStyle(title).lineHeight) || 0),
        headWidth: head.getBoundingClientRect().width,
        cardWidth: el.getBoundingClientRect().width,
        buttonCount: buttons.length,
        overlaps,
      };
    }""")
    assert layout["headWidth"] <= layout["cardWidth"]      # 标题区不撑破卡片
    assert layout["titleLines"] >= 2                       # 长目标名换行而不是溢出
    assert layout["buttonCount"] >= 2                      # 多按钮场景真的出现了
    assert layout["overlaps"] is False
    page.close()


@pytest.mark.parametrize("task_server", ["review"], indirect=True)
def test_review_preset_without_project_previews_readonly_scope(task_server, browser):
    """权限预览不能因未选项目就消失：默认工作区也要写明只读权限。

    回归：composer 曾只在选了项目时拼接 access 文案，从 ?compose=task&preset=review
    进入（项目留空）时看不到「只读」——与产品「启动前显示可用权限」不符。
    """
    base, _repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/chat?compose=task&preset=review")
    page.wait_for_function("document.getElementById('task-preset').value === 'review'")
    scope = page.locator("#task-scope").inner_text()
    assert "只读" in scope
    assert page.locator("#send").inner_text() == "启动任务"
    page.close()


@pytest.mark.parametrize("task_server", ["review"], indirect=True)
def test_default_workspace_note_readonly_has_no_write_warning(task_server, browser, wt_git_repo):
    """ER-01：默认工作区必须明示实际落点；只读任务只提示，不升级成写风险警示。"""
    base, _repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/chat?compose=task")
    page.wait_for_function("document.querySelector('#task-preset option[value=\"review\"]')")
    option = page.locator('#task-project option[value="default"]').inner_text()
    assert wt_git_repo.name in option and "自身仓库" not in option
    page.locator("#task-project").select_option("default")
    page.locator("#task-preset").select_option("review")
    page.wait_for_selector("#task-workspace-warning:not([hidden])")
    warning = page.locator("#task-workspace-warning")
    text = warning.inner_text()
    assert wt_git_repo.name in text and "只读" in text
    assert "可写入" not in text
    assert warning.get_attribute("data-risk") == "readonly"
    page.close()


def test_default_workspace_note_write_task_warns(task_server, browser, wt_git_repo):
    """ER-01：write 档 + 未绑定项目时，界面必须醒目提示会写实际默认工作区。"""
    base, _repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/chat?compose=task")
    page.wait_for_function("document.querySelector('#task-preset option[value=\"demo\"]')")
    page.locator("#task-project").select_option("default")
    page.locator("#task-preset").select_option("demo")
    page.wait_for_selector("#task-workspace-warning:not([hidden])")
    warning = page.locator("#task-workspace-warning")
    text = warning.inner_text()
    assert wt_git_repo.name in text and "自身仓库" not in text
    assert "可写入" in text and "CI 配置" in text
    assert warning.get_attribute("data-risk") == "write"
    page.close()


@pytest.mark.parametrize("task_server", ["review"], indirect=True)
def test_task_empty_state_suggestion_uses_runtime_skill(task_server, browser):
    """Spec D/demo 修复：空状态示例来自运行时技能，不再写死不可用模板。"""
    base, _repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/tasks")
    link = page.locator(".tc-first-task a").first
    link.wait_for()
    href = link.get_attribute("href")
    assert "preset=review" in href and "project=default" in href
    link.click()
    page.wait_for_function("document.getElementById('task-preset').value === 'review'")
    assert page.locator("#task-project").input_value() == "default"
    assert "只读" in page.locator("#task-scope").inner_text()
    page.close()


def test_demo_first_task_reaches_done(demo_server, browser):
    """ADR 120 §3：首条任务自动冒烟——空态推荐 → 预选技能 → 创建 → `done`。

    此前只验到「空态链接指向运行时技能」，创建之后的那一跳没人走完；本用例
    在真 `facta demo`（隔离数据根 + mock 模型）里把整条路径跑到底：空态推荐
    带出的技能可直接发任务，任务面板出现 `done` 且详情可打开。它替代不了
    十分钟人工计时（找不找得到入口仍需真人），但能挡住链路本身断掉。
    """
    page = browser.new_page()
    page.goto(f"{demo_server}/tasks")
    link = page.locator(".tc-first-task a").first
    link.wait_for()
    href = link.get_attribute("href") or ""
    assert "preset=demo-guide" in href and "project=default" in href
    link.click()
    page.wait_for_function("document.getElementById('task-preset').value === 'demo-guide'")
    assert "只读" in page.locator("#task-scope").inner_text()

    page.fill("#input", "介绍这个项目")
    page.click("#send")
    page.wait_for_url("**/tasks?task=*")
    _wait_task_status(page, "done")

    # 终点是「任务面板出现 done 任务且能打开结果」，不是「页面打开了」。
    assert page.locator(".task-head").is_visible()
    task_id = parse_qs(urlsplit(page.url).query)["task"][0]
    detail = page.request.get(f"{demo_server}/api/tasks/{task_id}").json()
    assert detail["status"] == "done"
    assert detail["skill"] == "demo-guide"
    page.close()


def test_compose_page_hides_chat_shell_and_shows_back(server, browser):
    """独立委派页形态（PRD web-ia-cleanup / UED 走查表）：委派模式、隐藏会话区、顶部返回。"""
    page = browser.new_page()
    page.goto(f"{server}/compose")
    page.wait_for_selector("#composer.is-task")
    assert page.locator("#compose-back").is_visible()
    assert page.locator("#session-list").is_hidden()
    assert page.locator("#todo-panel").is_hidden()
    assert page.locator(".composer-modes").is_hidden()
    # 无来源：返回目标是任务面板（有来源回来源页由浏览器 referrer 决定）
    assert page.locator("#compose-back").get_attribute("href") == "/tasks"


@pytest.mark.parametrize("task_server", ["installed"], indirect=True)
def test_skills_page_zip_preview_install_and_create_task(task_server, browser):
    """Spec C/D 浏览器闭环：ZIP → 预览 → 安装启用 → 用技能发起只读到 references。"""
    base, _repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/skills")
    page.get_by_role("heading", name="技能", exact=True).wait_for()

    sample = page.request.get(f"{base}/api/skills/sample.zip").body()
    page.locator("#skill-upload").set_input_files({
        "name": "release-checklist.zip",
        "mimeType": "application/zip",
        "buffer": sample,
    })
    page.locator("#skill-preview").wait_for()
    assert "release-checklist" in page.locator("#skill-preview-title").inner_text()
    assert "兼容性检查通过" in page.locator("#skill-preview").inner_text()

    page.locator("#skill-install-enable").click()
    installed_row = page.locator('.skill-installed__row[data-skill-id]')
    installed_row.first.wait_for()
    assert "release-checklist" in installed_row.first.inner_text()
    assert "已启用" in installed_row.first.inner_text()

    with page.expect_navigation():
        installed_row.first.locator('[data-action="create-task"]').click()
    assert "/compose" in page.url and "preset=sk_" in page.url
    page.wait_for_function("document.getElementById('task-preset').value.startsWith('sk_')")
    assert "第三方技能" in page.locator("#task-scope").inner_text()

    page.locator("#task-project").select_option("default")
    page.locator("#input").fill("对照清单检查这份发布说明")
    page.locator("#send").click()
    page.wait_for_url("**/tasks?task=*")
    task_id = parse_qs(urlsplit(page.url).query)["task"][0]
    status = _wait_task_state(base, task_id, {"waiting-steer", "done", "failed", "blocked"})
    assert status != "failed"

    task = page.request.get(f"{base}/api/tasks/{task_id}").json()
    assert task["skill_name"] == "release-checklist"
    assert task["skill_source"] == "本地 ZIP"
    assert task["skill_version"]
    events = []
    for log in (task_server.root / "audit").glob("audit-*.jsonl"):
        events.extend(json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
    assert any(
        event.get("tool") == "read_skill_resource"
        and "references/checklist.md" in json.dumps(event.get("args", {}), ensure_ascii=False)
        for event in events
    ), "只读任务必须实际读到技能自带 references/ 资料"
    page.close()


def test_skills_installed_empty_state_guides_to_discover(server, browser):
    """空态：没装任何技能时给出明确下一步，且按钮真的切到发现页。"""
    page = browser.new_page()
    page.goto(f"{server}/skills")
    page.get_by_role("button", name="已安装").click()
    panel = page.locator(".skill-installed .skill-panel")
    panel.wait_for()
    assert "还没有安装第三方技能" in panel.inner_text()
    page.get_by_role("button", name="去发现技能").click()
    page.get_by_text("上传 ZIP").wait_for()
    page.close()


def test_skills_loading_state_announces_progress(server, browser):
    """加载态：目录请求未返回时页面要明确说「正在加载技能目录…」。"""
    page = browser.new_page()
    page.add_init_script("""
      const realFetch = window.fetch.bind(window);
      window.fetch = (url, opts) => {
        if (String(url).includes('/api/skills/catalog')) {
          return new Promise((resolve) => {
            window.__releaseCatalog = () => resolve(realFetch(url, opts));
          });
        }
        return realFetch(url, opts);
      };
    """)
    page.goto(f"{server}/skills")
    page.get_by_text("正在加载技能目录…").wait_for()
    # 加载文案是首屏同步渲染的，catalog 请求要到 effect 里才发出：先等拦截钩子
    # 真正就位再放行（macOS CI 慢一拍时 __releaseCatalog 尚未定义，直接调用会
    # TypeError，把「加载态可见」测成失败——PR #166 合并后 main 红过一次）。
    page.wait_for_function("typeof window.__releaseCatalog === 'function'")
    page.evaluate("window.__releaseCatalog()")
    page.get_by_text("上传 ZIP").wait_for()
    page.get_by_text("正在加载技能目录…").wait_for(state="detached")
    page.close()


def test_skills_install_busy_state_announces_progress(server, browser):
    """安装中：按钮置灰之外还要说正在做什么，避免用户以为没反应。"""
    page = browser.new_page()
    page.add_init_script("""
      const realFetch = window.fetch.bind(window);
      window.fetch = (url, opts) => {
        if (String(url).endsWith('/api/skills/install')) {
          return new Promise((resolve) => {
            window.__releaseInstall = () => resolve(realFetch(url, opts));
          });
        }
        return realFetch(url, opts);
      };
    """)
    page.goto(f"{server}/skills")
    page.get_by_text("上传 ZIP").wait_for()
    sample = page.request.get(f"{server}/api/skills/sample.zip").body()
    page.locator("#skill-upload").set_input_files({
        "name": "release-checklist.zip",
        "mimeType": "application/zip",
        "buffer": sample,
    })
    page.locator("#skill-preview").wait_for()
    page.locator("#skill-install-enable").click()
    page.get_by_text("正在安装并启用…").wait_for()
    page.wait_for_function("typeof window.__releaseInstall === 'function'")
    page.evaluate("window.__releaseInstall()")
    page.locator(".skill-installed__row[data-skill-id]").first.wait_for()
    page.close()


def test_skills_bad_zip_error_is_actionable(server, browser):
    """失败态：坏 ZIP 的文案要告诉用户改什么、怎么重试。"""
    page = browser.new_page()
    page.goto(f"{server}/skills")
    page.get_by_text("上传 ZIP").wait_for()
    page.locator("#skill-upload").set_input_files({
        "name": "broken.zip",
        "mimeType": "application/zip",
        "buffer": b"not a zip",
    })
    error = page.locator(".skill-error")
    error.wait_for()
    text = error.inner_text()
    assert "不是有效的 ZIP 文件" in text and "重新选择" in text
    assert page.locator("#skill-preview").count() == 0
    page.close()


def test_skills_sh_link_candidates_and_zero_match_are_actionable(server, browser):
    """外评 §17.2 L637 的界面四态：候选可选、零匹配给下一步。

    链接解析与固定提交检索属于服务端行为，由 `tests/test_skill_install.py` 的
    夹具 + `/api/skills/preview` 用例覆盖；这里只验技能页拿到候选/错误后的呈现，
    因此用路由挡板喂固定响应，不让浏览器测试依赖外网。
    """
    candidates = {
        "candidates": [
            {"path": "one/skill-a", "name": "skill-a", "description": "一"},
            {"path": "two/skill-a", "name": "skill-a", "description": "二"},
        ],
        "source": {"kind": "github", "repo": "acme/skills", "commit": "f" * 40, "path": ""},
    }
    preview = {
        "preview_id": "sha256:test", "content_digest": "sha256:test", "version": "testtesttest",
        "name": "skill-a", "description": "检查发布说明。", "files": [], "resources": [],
        "dependencies": [], "permissions": ["目标项目只读（read_file / search_code / list_dir）"],
        "requested_tools": [], "compatible": True, "compatibility_reason": "",
        "skill_md": "---\nname: skill-a\n---\n正文\n",
        "source": {"kind": "github", "label": "GitHub · acme/skills/one/skill-a"},
    }

    state = {"zero": False}

    def handler(route):
        if state["zero"]:
            route.fulfill(status=400, content_type="application/json", body=json.dumps({
                "detail": (
                    "在 acme/skills 的当前提交里没有找到「skill-a」技能目录。"
                    "请粘贴具体技能目录的 GitHub 链接（…/tree/<分支>/<目录>），"
                    "或换成包含该目录的仓库链接。"
                )
            }, ensure_ascii=False))
        elif '"path"' in (route.request.post_data or ""):
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(preview, ensure_ascii=False))
        else:
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(candidates, ensure_ascii=False))

    page = browser.new_page()
    page.route("**/api/skills/preview", handler)
    page.goto(f"{server}/skills")
    page.fill("#skill-link", "https://skills.sh/acme/skills/skill-a")
    page.click("#skill-preview-link")
    group = page.locator(".skill-candidates")
    group.wait_for()
    assert group.locator("input[type=radio]").count() == 2
    page.locator('.skill-candidates input[value="two/skill-a"]').check()
    page.get_by_role("button", name="预览所选目录").click()
    modal = page.locator("#skill-preview")
    modal.wait_for()
    assert "skill-a" in modal.inner_text()

    # 零匹配：后端 400 的可行动原文必须出现在页面上，且不弹预览。
    modal.get_by_role("button", name="关闭").click()
    state["zero"] = True
    page.click("#skill-preview-link")
    error = page.locator(".skill-error")
    error.wait_for()
    text = error.inner_text()
    assert "没有找到「skill-a」技能目录" in text and "GitHub 链接" in text
    assert page.locator("#skill-preview").count() == 0
    page.close()


def test_skills_zip_with_folded_yaml_description_previews(server, browser):
    """外评 §17.2 L638：合法 YAML 折叠标量 `>` 的 description 要能上传预览。"""
    payload = (
        "---\nname: demo-skill\ndescription: >\n  检查发布说明\n  是否与代码一致。\n---\n"
        "你是演示技能。\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("demo-skill/SKILL.md", payload)

    page = browser.new_page()
    page.goto(f"{server}/skills")
    page.get_by_text("上传 ZIP").wait_for()
    page.locator("#skill-upload").set_input_files({
        "name": "demo-skill.zip",
        "mimeType": "application/zip",
        "buffer": buf.getvalue(),
    })
    modal = page.locator("#skill-preview")
    modal.wait_for()
    assert "检查发布说明 是否与代码一致。" in modal.inner_text()
    assert page.locator(".skill-error").count() == 0
    page.close()


def test_skills_incompatible_preview_is_blocked_with_way_out(server, browser):
    """阻塞态：不兼容技能要说明原因，并保留「仅安装，先停用」的出路。"""
    payload = (
        "---\nname: demo-skill\ndescription: 演示技能\nallowed-tools: [Bash]\n---\n"
        "你是演示技能。\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("demo-skill/SKILL.md", payload)

    page = browser.new_page()
    page.goto(f"{server}/skills")
    page.get_by_text("上传 ZIP").wait_for()
    page.locator("#skill-upload").set_input_files({
        "name": "demo-skill.zip",
        "mimeType": "application/zip",
        "buffer": buf.getvalue(),
    })
    modal = page.locator("#skill-preview")
    modal.wait_for()
    assert "不兼容" in modal.inner_text()
    assert "仅安装，先停用" in modal.inner_text()
    assert page.locator("#skill-install-enable").is_disabled()
    assert not page.locator("#skill-install-disabled").is_disabled()
    page.close()


def test_task_form_missing_repo_path_error_is_actionable(task_server, browser):
    """失败态：建任务时路径不存在，错误要给出可选动作。"""
    base, _repo = task_server
    page = browser.new_page()
    page.goto(f"{base}/tasks")
    page.locator(".tc-new-task").click()
    page.fill("#input", "检查发布说明")
    page.locator("#task-preset").select_option("demo")
    page.locator("#task-project").select_option("custom")
    page.fill("#task-path", "/definitely/not/a/repo")
    page.click("#send")
    page.wait_for_function(
        "document.querySelector('#task-error').textContent.includes('仓库路径不存在')"
    )
    text = page.locator("#task-error").inner_text()
    assert "请选择已登记项目" in text
    page.close()


def test_shared_composer_preserves_draft_and_only_sends_chat(server, browser):
    page = browser.new_page()
    page.goto(f"{server}/chat")
    page.fill("#input", "同一个输入框里的草稿")
    page.click("#compose-task")
    assert page.locator("#input").input_value() == "同一个输入框里的草稿"
    assert page.locator("#send").inner_text() == "启动任务"
    page.locator("#input").press("Enter")
    assert page.locator("#input").input_value() == "同一个输入框里的草稿\n"
    assert page.request.get(f"{server}/api/tasks").json() == []
    page.click("#compose-chat")
    assert page.locator("#input").input_value().strip() == "同一个输入框里的草稿"
    assert page.locator("#send").inner_text() == "发送消息"
    with page.expect_response(lambda res: res.url.endswith("/api/runs") and res.request.method == "POST"):
        page.locator("#input").press("Enter")
    page.get_by_text("你好！", exact=False).wait_for()
    assert page.request.get(f"{server}/api/tasks").json() == []
    page.close()


@pytest.mark.parametrize("task_server", ["review"], indirect=True)
def test_review_workbench_project_template_and_human_acceptance(task_server, browser):
    base, repo = task_server
    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.goto(f"{base}/projects")
    page.get_by_label("项目名称").fill("演示项目")
    page.get_by_label("本地 Git 仓库目录").fill(str(repo))
    page.get_by_role("button", name="登记项目", exact=True).click()
    page.get_by_text("演示项目", exact=True).wait_for()
    page.locator('[data-testid="projects-panel"]').get_by_role("link", name="委派任务").click()
    page.wait_for_function("document.getElementById('task-project').value === 'registered:演示项目'")
    page.locator("#task-preset").select_option("review")
    page.get_by_label("待评审方案").fill("README 说明计划")
    page.locator("#input").fill("这段材料独立存放")
    assert "只读" in page.locator("#task-scope").inner_text()
    page.locator("#send").click()
    page.wait_for_url("**/tasks?task=*")
    task_id = parse_qs(urlsplit(page.url).query)["task"][0]
    detail_path = f"{base}/api/tasks/{task_id}"
    _wait_task_status(page, "waiting-steer")
    task = page.request.get(detail_path).json()
    assert task["repo_root"] == str(repo.resolve())
    assert task["skill"] == "review" and task["authorization"] == "readonly"
    assert "这段材料独立存放" not in task["goal"]
    messages = page.request.get(f"{base}/api/sessions/{task['session_id']}/messages").json()
    assert "这段材料独立存放" in messages[0]["content"]
    assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")

    _click_action(page, "标记未通过")
    page.wait_for_selector('[data-testid="acceptance-row"][data-status="failed"]')
    assert page.request.get(detail_path).json()["outcome_evidence"] == "unverified:failed"
    # 底部纠偏输入常驻：直接填说明（PRD 一期）
    page.get_by_test_id("task-instruction").fill("请补充来源")
    previous_run_id = page.request.get(detail_path).json()["run_ids"][-1]
    with page.expect_response(lambda res: res.url.endswith(f"/{task_id}/resume") and res.request.method == "POST"):
        page.get_by_role("button", name="补充说明并继续").click()
    # SSE 丢 run.updated 时页面要等 60s 兜底轮询才有终态摘要，而文本等待只有
    # 30s（main CI 红灯的 flake）。先轮询 API 等新 Run 进入终态，再 reload 断言：
    # 断言内容不降级，只是不再把交付押在单次 SSE 事件上。
    _wait_task_run_terminal(base, task_id, previous_run_id)
    page.reload()
    # 运行输出在「对话」页签里回看（PRD prd-task-detail-workbench）
    page.get_by_test_id("task-tab-log").click()
    try:
        page.get_by_text("修订评审：已附 README.md:1 为依据。", exact=True).first.wait_for(timeout=15000)
    except PlaywrightTimeout:
        _dump_failure(page, base, task_id, task_server.root, f"review-workbench-{task_id}")
        raise
    # 文本先于收尾出现；裁决按钮只在 waiting-steer + 未通过 时渲染，先等状态再点
    _wait_task_status(page, "waiting-steer")
    stale = page.request.post(f"{detail_path}/acceptance/delivery/confirm", data={
        "status": "passed",
        "expected_run_id": task["run_ids"][-1],
        "expected_candidate": "",
    })
    assert stale.status == 409
    _click_action(page, "确认通过")
    _wait_task_status(page, "done")
    assert page.request.get(detail_path).json()["outcome_evidence"] == "verified"

    page.get_by_role("link", name="查看执行对话").click()
    page.get_by_role("link", name="返回任务详情").click()
    assert parse_qs(urlsplit(page.url).query)["task"] == [task_id]
    page.close()

def test_mobile_chat_sidebar_leaves_first_screen_to_conversation(server, browser):
    """PROD-04：390px 下导航/会话/清单压成紧凑两行，首屏留给消息与输入框。

    改造前侧栏占 844px 视口的 415px（近一半），消息区只剩 250px；会话与
    清单各占一整块纵向空间。这里锁住三件事：侧栏高度受控、会话/清单是
    单行横条（超出横向滑动）、页面本身不横向溢出。
    """
    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.goto(f"{server}/chat")
    page.wait_for_selector("#composer")
    for text in ["待办一：确认首屏", "待办二：移动端可横滑", "待办三：不挤占输入区"]:
        page.request.post(f"{server}/api/todos", data={"text": text})
    page.reload()
    page.wait_for_selector("#composer")
    page.wait_for_timeout(300)

    def box(selector):
        return page.locator(selector).first.evaluate(
            "el => { const r = el.getBoundingClientRect();"
            " return {top: Math.round(r.top), height: Math.round(r.height),"
            " bottom: Math.round(r.bottom), width: Math.round(r.width)}; }")

    assert box("#sidebar")["height"] <= 240
    assert box("#composer")["bottom"] <= 844
    assert box("#messages")["height"] >= 420
    assert box("#session-list")["height"] <= 52   # 单行 chip（标题 + 时间）
    assert box("#todo-panel")["height"] <= 48
    todo_list = page.locator("#todo-list")
    assert todo_list.evaluate("el => el.scrollWidth > el.clientWidth")
    assert todo_list.evaluate(
        "el => el.getBoundingClientRect().height <= 30")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

    # 更矮的 390×667 也要保证消息区与输入框都在首屏
    page.set_viewport_size({"width": 390, "height": 667})
    page.wait_for_timeout(200)
    assert box("#composer")["bottom"] <= 667
    assert box("#messages")["height"] >= 260

    # 桌面端保持原来的纵向侧栏：改造只作用于窄屏
    page.set_viewport_size({"width": 1280, "height": 800})
    page.wait_for_timeout(200)
    assert box("#sidebar")["width"] == 260
    assert box("#sidebar")["height"] >= 700
    page.close()

_SMALL_TEXT_SCAN = """() => {
  const light = ["rgb(138, 138, 142)", "rgb(152, 162, 179)", "rgb(156, 163, 175)"];
  const out = [];
  const seen = new Set();
  for (const el of document.querySelectorAll("body *")) {
    const rect = el.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) continue;
    const own = Array.from(el.childNodes).some(
      (node) => node.nodeType === 3 && node.textContent.trim());
    if (!own) continue;
    const style = getComputedStyle(el);
    if (style.visibility === "hidden" || style.opacity === "0") continue;
    const size = parseFloat(style.fontSize);
    const key = `${el.tagName}|${el.className}|${size}|${style.color}`;
    if (seen.has(key)) continue;
    seen.add(key);
    if (size < 11 || light.includes(style.color)) {
      out.push({
        tag: el.tagName.toLowerCase(),
        cls: String(el.className).slice(0, 60),
        size,
        color: style.color,
        text: el.textContent.trim().slice(0, 30),
      });
    }
  }
  return out;
}"""


def test_non_task_pages_auxiliary_text_is_readable(server, browser):
    """PROD-06 剩余项：对话/技能/记忆/资料/关系/项目/工具/Brief 页的辅助文字。

    台账「剩余」的判定口径：9–11px 浅灰。这里直接量渲染结果——没有可见
    文字小于 11px，也没有 `#8a8a8e`(138,138,142) 这类浅灰；同时窄屏不横向溢出。
    """
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    pages = ["/", "/chat", "/skills", "/memory", "/notes", "/graph", "/projects", "/mcp", "/brief"]
    for path in pages:
        page.goto(f"{server}{path}")
        page.wait_for_timeout(800)
        offenders = page.evaluate(_SMALL_TEXT_SCAN)
        assert offenders == [], f"{path} 仍有过小/过浅的辅助文字：{offenders}"

    # 浅灰不只看两个已知色值：次要文字统一到 #667085（与任务页同口径）。
    # 用常驻元素断言，避免依赖「暂无会话」这类空态文案（前面用例可能已建会话）。
    page.goto(f"{server}/chat")
    page.wait_for_selector("#env-badge")
    assert page.locator("#env-badge").evaluate(
        "el => getComputedStyle(el).color") == "rgb(102, 112, 133)"
    assert page.locator(".todo-head").evaluate(
        "el => getComputedStyle(el).color") == "rgb(102, 112, 133)"

    # 任务页侧栏步骤序号原来 10px，一并抬到 11px
    page.goto(f"{server}/tasks")
    page.wait_for_timeout(600)
    step = page.locator(".task-sidebar__guide i")
    if step.count():
        assert step.first.evaluate(
            "el => parseFloat(getComputedStyle(el).fontSize)") >= 11

    # 窄屏抽查：辅助文字同样达标，且没有横向溢出
    page.set_viewport_size({"width": 390, "height": 844})
    for path in ["/", "/chat", "/memory", "/skills", "/tasks"]:
        page.goto(f"{server}{path}")
        page.wait_for_timeout(700)
        assert page.evaluate(_SMALL_TEXT_SCAN) == [], f"{path} 移动端仍有过小/过浅的辅助文字"
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth"), f"{path} 390px 横向溢出"
    page.close()

def test_desktop_delegation_form_is_the_page_content(server, browser):
    """PROD-05：桌面委派首屏把表单变成页面主体，而不是底部输入栏 + 大片空白。

    改造前 1440×900：空对话区 531px 只有一句提示，表单挤在底部（宽 820、贴底）。
    现在：提示降为说明行（约 18px），表单居中成卡片（≤760 宽、圆角 12px、不贴底），
    页面无纵向滚动；有消息后自动回到原来的底部输入栏形态。窄屏不受影响。
    """
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto(f"{server}/chat?compose=task")
    page.wait_for_selector("#composer.is-task")
    page.wait_for_timeout(500)

    def box(selector):
        return page.locator(selector).first.evaluate(
            "el => { const r = el.getBoundingClientRect();"
            " return {top: Math.round(r.top), height: Math.round(r.height),"
            " bottom: Math.round(r.bottom), width: Math.round(r.width)}; }")

    messages = box("#messages")
    composer = box("#composer")
    assert messages["height"] <= 40                 # 空对话区不再是 531px 的空白
    assert 700 <= composer["width"] <= 780          # 居中卡片，不是通栏底栏
    assert composer["top"] - messages["bottom"] <= 30
    assert composer["bottom"] <= 800                # 不贴底，上下留白均衡
    assert page.locator("#composer").evaluate(
        "el => getComputedStyle(el).borderTopLeftRadius") == "12px"
    assert page.evaluate("document.documentElement.scrollHeight <= window.innerHeight + 1")

    # 有消息后回到原来的底部输入栏（本改造不改变正常对话形态）
    page.goto(f"{server}/chat")
    page.fill("#input", "你好")
    page.locator("#input").press("Enter")
    page.get_by_text("你好！", exact=False).wait_for()
    page.click("#compose-task")
    page.wait_for_timeout(300)
    assert box("#composer")["width"] == 820
    assert box("#composer")["bottom"] == 900
    assert page.locator("#composer").evaluate(
        "el => getComputedStyle(el).borderTopLeftRadius") == "0px"

    # 窄屏不受影响：输入区仍是通栏贴底
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{server}/chat?compose=task")
    page.wait_for_selector("#composer.is-task")
    page.wait_for_timeout(300)
    assert box("#composer")["width"] == 390
    assert box("#composer")["bottom"] == 844
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.close()

def test_mobile_task_list_height_stays_usable_with_many_tasks(task_server, browser):
    """PROD-03：51 条任务规模下，390px 任务页不再是一条近万像素的长列表。

    评审样本：51 条任务、页面高约 9344px。分页（20/页）与待办优先分组
    落地后，同一规模下只渲染 待你处理 10 + 进行中 3 + 已结束 5 共 18 张卡。
    这里锁住结果：首屏分组仍在、渲染卡数受控、整页高度远低于评审读数。
    """
    base, repo = task_server
    root = repo.parent
    now = time.time()
    for i in range(37):
        _seed_task(root, f"历史任务 {i}：整理评审记录与结论", status="done",
                   created_at=now - 7200 - i * 60, updated_at=now - 7000 - i * 60)
    for i in range(10):
        _seed_task(root, f"待你处理任务 {i}：确认写入范围", status="blocked",
                   blocked_reason="等待补充信息",
                   created_at=now - 60 - i, updated_at=now - 50 - i)
    for i in range(3):
        _seed_task(root, f"进行中任务 {i}：跑测试并汇总", status="running",
                   created_at=now - 30 - i, updated_at=now - 20 - i)

    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.goto(f"{base}/tasks")
    page.wait_for_selector('[data-testid="task-card"]')
    page.wait_for_timeout(600)
    metrics = page.evaluate("""() => ({
      height: document.documentElement.scrollHeight,
      cards: document.querySelectorAll('[data-testid="task-card"]').length,
    })""")
    assert metrics["cards"] <= 24, f"52 条任务仍渲染了 {metrics['cards']} 张卡"
    assert metrics["height"] <= 4800, f"移动端页面高 {metrics['height']}px，接近评审读数 9344px"
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    # 待办仍在最前，历史收在最后（分组顺序不因窄屏改变）
    titles = [t.split("\n")[0] for t in page.locator(".tc-group__title").all_inner_texts()]
    assert titles == ["待你处理", "进行中", "已结束"]
    page.close()


def test_task_summary_links_keep_external_target_in_new_tab(task_server, browser):
    """PROD-11：摘要里的外链明确新标签页打开，站内/邮件链接留在原页；字号行高合规。

    安全清洗与 Markdown 子集由 PR #190 落地；本条补「链接行为」这一半：
    外链 https 目标新标签页 + noopener noreferrer，站内相对链接与 mailto
    不设 target，避免把用户从任务详情带离。
    """
    base, repo = task_server
    run_id = uuid.uuid4().hex
    task_id = _seed_task(repo.parent, "摘要链接行为", run_ids=[run_id])
    _seed_run(repo.parent, run_id, task_id, (
        "## 参考\n\n"
        "- [外部文档](https://example.com/doc)\n"
        "- [站内任务](/tasks)\n"
        "- [邮件](mailto:dev@example.com)\n"
    ))

    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.goto(f"{base}/tasks?task={task_id}")
    page.get_by_test_id("task-tab-log").click()
    page.locator(".task-result .task-markdown a").first.wait_for()

    external = page.locator('.task-result a[href="https://example.com/doc"]')
    assert external.get_attribute("target") == "_blank"
    assert "noopener" in (external.get_attribute("rel") or "")
    assert page.locator('.task-result a[href="/tasks"]').get_attribute("target") is None
    assert page.locator('.task-result a[href^="mailto:"]').get_attribute("target") is None

    # 渲染后的字号/行高与 11px 辅助文字规范不冲突：正文 12px、行高 ≥1.6
    style = page.locator(".task-result .task-markdown").first.evaluate(
        "el => { const cs = getComputedStyle(el);"
        " return {size: parseFloat(cs.fontSize), lh: parseFloat(cs.lineHeight),"
        " color: cs.color}; }")
    assert style["size"] >= 11
    assert style["lh"] >= style["size"] * 1.5
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_task_search_paginates_and_resets_page_with_filter(task_server, browser):
    """组合回归：筛选 × 搜索 × 分页。

    搜索把页码拉回第 1 页、结果超过 20 条时仍然分页、换筛选保留搜索词且
    回第 1 页、清除搜索后回到分组视图；分母始终是「当前口径的全量」。
    """
    base, repo = task_server
    token = "ZZ组合搜索分页"
    for index in range(25):
        _seed_task(repo.parent, f"{token} {index:02d}", status="done")
    total = len(_open_tasks(base))

    page = browser.new_page()
    page.goto(f"{base}/tasks?filter=done&page=2")
    page.wait_for_selector(".tc-pagination")
    assert "page=2" in page.url

    search = page.locator(".tc-search input")
    search.fill(token)
    page.wait_for_function("document.querySelectorAll('[data-testid=\"task-card\"]').length === 20")
    pagination = page.locator(".tc-pagination").inner_text()
    assert "第 1 / 2 页" in pagination and "共 25 条" in pagination
    assert "page=" not in page.url and "q=" in page.url
    assert page.locator(".tc-list-head > div:first-child > span").inner_text() == f"25 / {total}"

    page.get_by_role("button", name="下一页").click()
    page.wait_for_function("document.querySelectorAll('[data-testid=\"task-card\"]').length === 5")
    assert "page=2" in page.url and "q=" in page.url
    assert "第 2 / 2 页" in page.locator(".tc-pagination").inner_text()

    # 换筛选：保留搜索词、回第 1 页；有搜索词时不分组。
    page.locator(".tc-filters button", has_text="全部").click()
    page.wait_for_function("document.querySelectorAll('[data-testid=\"task-card\"]').length === 20")
    assert "filter=" not in page.url and "page=" not in page.url and "q=" in page.url
    assert page.locator(".tc-group").count() == 0
    assert page.locator(".tc-list-head > div:first-child > span").inner_text() == f"25 / {total}"

    # 清除搜索：回第 1 页，分组视图恢复。
    page.locator(".tc-search button").click()
    page.wait_for_selector('[data-testid="task-group-history"]')
    assert "q=" not in page.url and "page=" not in page.url
    page.close()


@pytest.mark.parametrize("task_server", ["review-ui"], indirect=True)
def test_archived_filter_counts_stay_in_scope_with_search(task_server, browser):
    """组合回归：归档 × 搜索 × 计数。

    「已归档」的分母是归档总数（不是主视图总数，避免「5 / 0」）；搜索只改
    分子；同一搜索词切到「全部」时归档任务不回流；归档视图内搜不到时给
    「没有匹配」而不是「还没有归档的任务」。
    """
    base, repo = task_server
    root = repo.parent
    token = "ZZ归档组合"
    now = time.time()
    first = _seed_task(root, f"{token} 归档一", status="done",
                       archived_at=now, created_at=now)
    _seed_task(root, f"{token} 归档二", status="cancelled",
               archived_at=now, created_at=now + 0.001)
    for index in range(3):
        _seed_task(root, f"{token} 活跃 {index}", status="done")

    tasks = _json_request(f"{base}/api/tasks")
    archived_total = len([task for task in tasks if task.get("archived_at")])
    open_total = len([task for task in tasks if not task.get("archived_at")])

    page = browser.new_page()
    page.goto(f"{base}/tasks?filter=archived")
    page.wait_for_selector(f'[data-task-id="{first}"]')
    head = page.locator(".tc-list-head > div:first-child > span")
    assert head.inner_text() == f"{archived_total} / {archived_total}"

    page.locator(".tc-search input").fill(token)
    page.wait_for_function("document.querySelectorAll('[data-testid=\"task-card\"]').length === 2")
    assert head.inner_text() == f"2 / {archived_total}"
    assert page.locator(".tc-filters button", has_text="已归档").locator("span").inner_text() == str(
        archived_total)

    # 同一搜索词切到「全部」：归档任务不回流，只剩 3 条未归档命中。
    page.locator(".tc-filters button", has_text="全部").click()
    page.wait_for_function("document.querySelectorAll('[data-testid=\"task-card\"]').length === 3")
    assert page.locator(f'[data-task-id="{first}"]').count() == 0
    assert head.inner_text() == f"3 / {open_total}"

    # 归档视图内搜不到：给「没有匹配」而不是「还没有归档的任务」。
    page.goto(f"{base}/tasks?filter=archived&q=zz-archive-none")
    page.get_by_text("没有匹配「zz-archive-none」的任务").wait_for()
    assert page.locator(".tc-pagination").count() == 0
    page.close()


@pytest.mark.parametrize("task_server", ["chain"], indirect=True)
def test_workbench_to_merge_chain(task_server, browser):
    """P0-05 最后一跳：仓库 → 变更 → 检查 → 交付，一条真任务走到底。

    此前三段各自有用例，但「工作台建任务 → 沙箱里真写出文件 → 真跑一条命令
    留下检查 → 合入仓库」从没在同一个浏览器会话里连起来过：变更/检查面板的
    用例全部用 seed + route 假数据。本用例从 `/` 工作台经「＋委派任务」进
    `/compose` 创建**真沙箱任务**，只在「验收确认」一处按人该做的动作点击，
    其余事实都来自服务端（mock 档不弹审批，审批链路另有
    `test_delegate_task_confirm_approve_done` 钉住）。
    """
    base, repo = task_server
    name = f"chain-{uuid.uuid4().hex[:8]}"
    _json_request(f"{base}/api/projects", {"name": name, "repo_root": str(repo)})

    page = browser.new_page()
    page.goto(base)
    page.locator(".tc-new-task").click()
    page.wait_for_url("**/compose")
    page.locator("#composer.is-task").wait_for()
    option = f'#task-project option[value="registered:{name}"]'
    page.locator(option).wait_for(state="attached")
    page.select_option("#task-project", f"registered:{name}")
    page.fill("#input", "在仓库里加一个 feat.py 并跑一次检查")
    page.locator("#send").click()
    page.wait_for_url("**/tasks?task=*")
    assert "/tasks?task=" in page.url

    # 检查段：沙箱里真跑过一条命令，通过的记录直接进交付主列。
    _wait_task_status(page, "waiting-steer")
    checks = page.get_by_test_id("task-checks").inner_text()
    assert "检查已通过" in checks and "echo ok" in checks

    # 验收段：无契约任务要人工确认，确认后才是 done（执行结束 ≠ 已验收）。
    page.get_by_role("button", name="确认通过").click()
    _wait_task_status(page, "done")

    # 变更段：沙箱里的真实产物出现在四段 diff 里，合入入口与 diff 同屏。
    page.get_by_role("button", name="查看文件变更").click()
    diff = page.get_by_test_id("task-diff")
    diff.wait_for()
    assert "feat.py" in diff.inner_text()
    page.get_by_role("button", name="批准合入").click()
    settled = page.get_by_test_id("change-settled")
    settled.wait_for()

    # 交付落点以服务端事实为准：目标分支里有这个文件，任务回到已合入。
    assert (repo / "feat.py").exists()
    task_id = parse_qs(urlsplit(page.url).query)["task"][0]
    detail = page.request.get(f"{base}/api/tasks/{task_id}").json()
    assert detail["status"] == "done" and detail["merge_status"] == "merged"
    # 刚合入过改动就逐字说「改动已合入 <sha>」；「没有遗留待合内容」单独一句，
    # 不写「无沙箱改动」（UX-20261213-01）。
    assert page.get_by_test_id("change-settled-summary").inner_text() == (
        f"改动已合入 {detail['merge_commit'][:10]}。")
    assert page.get_by_test_id("change-settled-leftover").inner_text() == (
        "沙箱已清理，没有遗留待合内容。")
    assert "无沙箱改动" not in settled.inner_text()
    page.close()
