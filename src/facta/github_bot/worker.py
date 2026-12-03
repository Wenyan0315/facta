"""GitHub 非交互 worker —— 让 facta 以 bot 身份处理 issue / 审查 PR。

触发入口是 GitHub Actions（见 .github/workflows/agent.yml），本模块只做三件事：
  1. 从环境变量读任务参数（BOT_TASK / ISSUE_NUMBER / PR_NUMBER / …）
  2. 用内核公开接口（assemble / run_turn）跑一轮 ReAct —— 与 __main__、server worker 同层
  3. 把 agent 的改动收成 git 提交 / PR，或把审查意见发成 PR review

设计约定：
  - 不碰内核：三条缝（on_text 流式 / on_event 语义事件 / on_confirm 确认）全部复用
  - 高危操作默认拒绝（on_confirm 恒 False）——bot 没有「批准」的概念，只有人批准
  - git 分支/提交/PR 由本文件执行，不信模型自报 —— 模型只负责改文件和跑测试
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from facta.github_bot.prompts import render_task
from facta.memory.store import Session
from facta.orchestrator.agent import Agent
from facta.orchestrator.assemble import AppContext, assemble, settle_session
from facta.orchestrator.loop import RunResult, run_turn

# ---------------------------------------------------------------- 环境契约
# BOT_TASK: "fix-issue" | "review-pr"
# ISSUE_NUMBER / PR_NUMBER: 二选一
# FACTA_PROVIDER: 模型档，默认 deepseek-flash（与 __main__.py 默认一致）
# BOT_TOKEN: 细粒度 PAT（推分支/开 PR 会触发 CI；GITHUB_TOKEN 的 push 不触发工作流，
#            见 docs/github-bot.md「为什么需要 PAT」）。缺省退回 GITHUB_TOKEN。
# BOT_DRY_RUN=1: 只跑 agent + 打印结果，不做任何 git/网络写操作（本地调试）

DRY_RUN = os.environ.get("BOT_DRY_RUN") == "1"
PROGRESS_INTERVAL = 15.0  # 进度评论节流秒数
TRACE_TAIL = 4000         # 收尾评论里带上的模型输出/事件尾巴长度

logger = logging.getLogger(__name__)

# 记忆子系统的数据目录（data/graph.json、data/memory/sessions/、data/learned/）：
# agent 运行本身就会产生副作用写（会话落盘、图谱同步、固化），与任务无关。
# 状态判断和提交都必须排除它们——否则 git add -A 会把副作用扫进 PR（issue #2 实录）。
GIT_EXCLUDES = [":(exclude)data/"]

# 提交闸门（issue #15 ②）：agent 干活时会自己造临时文件（补丁脚本、探针脚本……），
# 它自述「用完即删」但可能没删（PR #14 的 patch_013.py 实录）。git add -A 会把它们
# 一并扫进 PR。改为白名单提交：只有预期路径进 commit，其余列进 PR 正文供人工核对。
COMMIT_ALLOW_PREFIXES = ("src/", "tests/", "docs/", "evals/")
COMMIT_ALLOW_FILES = frozenset({"pyproject.toml", "README.md"})


def env(name: str, default: str | None = None) -> str:
    v = os.environ.get(name, default)
    if v is None:
        raise SystemExit(f"[facta-bot] 缺少环境变量 {name}")
    return v


REPO = env("GITHUB_REPOSITORY", "local/dry-run")
TOKEN = env("BOT_TOKEN", os.environ.get("GITHUB_TOKEN", ""))
TASK = env("BOT_TASK", "fix-issue")
ISSUE = os.environ.get("ISSUE_NUMBER", "")
PR = os.environ.get("PR_NUMBER", "")
PROVIDER = os.environ.get("FACTA_PROVIDER", "deepseek-flash")
# 工具轮数预算：内核默认 5 是「人还在场、下轮继续」的交互价；bot 要单发完成
# 「勘查→改动→跑测试」全程，默认放宽到 15（issue #2 首轮就烧光预算没写成）。
# 失控兜底仍在：原地踏步熔断 + workflow 30 分钟超时。
BOT_MAX_ROUNDS = int(os.environ.get("BOT_MAX_ROUNDS", "15"))


# ---------------------------------------------------------------- 小工具
def _run(cmd: list[str], *, input_text: str | None = None, check: bool = True) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True, input=input_text, check=False)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} 失败: {p.stderr.strip()[:500]}")
    return p.stdout


def gh(*args: str, input_text: str | None = None, check: bool = True) -> str:
    full = ["gh", *args]
    envs = dict(os.environ)
    if TOKEN:
        envs["GH_TOKEN"] = TOKEN
    p = subprocess.run(full, capture_output=True, text=True, input=input_text, env=envs, check=False)
    if check and p.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} 失败: {p.stderr.strip()[:500]}")
    return p.stdout


def gh_json(api_path: str) -> dict:
    return json.loads(gh("api", f"repos/{REPO}/{api_path}"))



# ---------------------------------------------------------------- 进度评论
class Progress:
    """一条 issue/PR 评论的流式更新（复用 streaming 缝：on_text/on_event 都喂进来）。"""

    def __init__(self, number: str) -> None:
        self.number = number
        self.comment_id: str | None = None
        self.last_flush = 0.0
        self.lines: list[str] = []      # 事件流水（保留最近 30 条）
        self.reply_parts: list[str] = []  # 模型流式输出全文

    @property
    def reply(self) -> str:
        return "".join(self.reply_parts)

    def post(self, body: str) -> None:
        """发一条评论（首条新建，之后 PATCH 同一条）。

        M25：进度评论是**旁路**——`gh api` 失败（限流 / token 失效 / 网络）
        只丢这一条进度，绝不能从 `on_event` 冒泡打断 `run_turn`（loop.py 的
        on_event 调用无保护，冒泡会让整轮白跑、PR 也不会创建）。所有外发
        （event → flush → post、收尾直接 post）都汇到这一处，异常在此收口。
        """
        if DRY_RUN or not self.number:
            print(f"\n[dry-run 评论]\n{body}\n")
            return
        try:
            if self.comment_id is None:
                out = gh("api", f"repos/{REPO}/issues/{self.number}/comments",
                         "-f", f"body={body}")
                self.comment_id = json.loads(out)["id"]
            else:
                gh("api", "--method", "PATCH",
                   f"repos/{REPO}/issues/comments/{self.comment_id}", "-f", f"body={body}")
        except Exception:   # noqa: BLE001 —— 旁路失败只丢进度，不影响主流程
            logger.warning("进度评论发布失败（已忽略，不影响主流程）", exc_info=True)
            return
        self.last_flush = time.monotonic()

    def event(self, text: str) -> None:
        self.lines.append(text)
        self.lines = self.lines[-30:]
        if time.monotonic() - self.last_flush > PROGRESS_INTERVAL:
            self.flush()

    def on_text(self, chunk: str) -> None:
        self.reply_parts.append(chunk)

    def on_event(self, event_type: str, data: dict) -> None:
        if event_type == "tool_started":
            self.event(f"🔧 调用工具 `{data.get('name')}`")
        elif event_type == "plan.created":
            self.event("📋 已建立计划")
        elif event_type == "max_rounds":
            self.event("⚠️ 达到轮数上限，强制收尾")
        elif event_type == "stuck":
            self.event(f"⚠️ 检测到重复调用，已停止（{data.get('tools')}）")
        elif event_type == "error":
            self.event(f"❌ 模型不可用：{data.get('message')}")

    def flush(self) -> None:
        tail = "\n".join(self.lines)
        body = (
            f"🤖 facta 正在处理（task={TASK}）\n\n"
            f"**进展**\n{tail or '（思考中…）'}\n\n"
            f"<details><summary>模型输出（尾部）</summary>\n\n```\n"
            f"{self.reply[-TRACE_TAIL:]}\n```\n</details>"
        )
        self.post(body)


# ---------------------------------------------------------------- 主流程
def _session_with_persona(ctx, persona: str | None) -> tuple[Session, Agent]:
    """新建一段空会话并种人设法——与 __main__ 同款姿势，换的是可选人设。"""
    sid = ctx.store.create(Session())
    session = ctx.store.load(sid)
    agent = ctx.build_agent(session)
    # Agent 是 frozen dataclass（「frozen=配置不是状态」）：放宽预算走 replace 换新实例，
    # 内核默认值不动（spawn.py 注预算也是构造期注入，同款姿势）
    agent = dataclasses.replace(agent, max_tool_rounds=BOT_MAX_ROUNDS)
    if persona:
        agent.system_prompt = persona  # 外设层覆盖人设：不动工厂默认
    from facta.core.types import Message  # 延迟导入：与 cli.py 同款的底片播种
    if not session.messages:
        session.messages.append(Message(role="system", content=agent.system_prompt))
    return session, agent


def _auto_deny(name: str, args: dict) -> bool:
    print(f"[facta-bot] 高危操作已自动拒绝: {name} {args}")
    return False  # bot 不批准任何事；被拒后 run_turn 会把拒绝回灌给模型


def _run_ci(cmd: list[str]) -> tuple[str, int]:
    """跑一门 CI 检查：返回（合并输出, 退出码）。

    M24：判绿/红必须按退出码，不能按输出子串。实测样本——pytest 的
    `--timeout` 在未装 pytest-timeout 的环境里只打印 usage error，旧实现
    凭 `"error" in out` 把整个复验永远判红（测试根本没跑）；反过来，绿跑
    的日志正文/用例名里出现 failed/error 也会误判。stderr 一并收进输出，
    失败原因才能进 PR 正文。
    """
    p = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return (p.stdout or "") + (p.stderr or ""), p.returncode


def _verify_ci_trio() -> tuple[str, str, str, list[str]]:
    """CI 同口径复验（issue #15 ①）：提示词要求的三门由 worker 兜底复跑。

    返回 (ruff 输出, mypy 输出, pytest 输出, 未通过的科目列表)——任何一门红了
    都如实写进 PR 正文：「bot 认为验证过了」必须等于「CI 认为通过」。
    判定按退出码（M24），文本只用于展示。
    """
    lint_out, lint_rc = _run_ci(["ruff", "check", "src/", "evals/", "tests/"])
    type_out, type_rc = _run_ci(["mypy"])
    test_out, test_rc = _run_ci(
        ["python", "-m", "pytest", "tests/", "-x", "--timeout", "120"]
    )
    bad = []
    if lint_rc != 0:
        bad.append("ruff")
    if type_rc != 0:
        bad.append("mypy")
    if test_rc != 0:
        bad.append("pytest")
    return lint_out, type_out, test_out, bad


def _stage_whitelist() -> tuple[list[str], list[str]]:
    """提交闸门（issue #15 ②）：白名单路径才进 commit。

    agent 干活时会自造临时文件（补丁脚本、探针脚本……），它自述「用完即删」但
    可能没删（PR #14 的 patch_013.py 实录）。返回 (待提交, 被拦截) 两组路径，
    拦截组不进 commit、列进 PR 正文供人工核对。
    """
    staged, blocked = [], []
    # --no-optional-locks：只读检查不刷索引、不持 index.lock（IR-20261202-14，
    # 与 tools/worktree.py 同款；此处单线程自洽，但别让两份机制漂移）
    # L20：用 -z（NUL 分隔）而不是 v1 文本——CI 默认 core.quotepath=true 会把
    # 中文/引号/空格路径转义成 "\344\270\255 ..."，按 [3:].split(" -> ") 解析
    # 会把带引号的路径当成白名单外（实测样本见台账）。-z 输出原始字节且
    # rename 是「新路径\0旧路径」两段。
    raw = _run([
        "git", "--no-optional-locks", "status", "--porcelain", "-z",
        "--", ".", *GIT_EXCLUDES,
    ])
    entries = raw.split("\0")
    paths: list[str] = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if not entry:
            continue
        code, path = entry[:2], entry[3:]
        if "R" in code or "C" in code:
            i += 1   # 下一段是 rename/copy 的原路径，不提交
        paths.append(path)
    for path in paths:
        if path.startswith(COMMIT_ALLOW_PREFIXES) or path in COMMIT_ALLOW_FILES:
            staged.append(path)
        else:
            blocked.append(path)
    return staged, blocked


def _close_mcp(ctx: AppContext) -> None:
    """MCP 子进程收口（H3）：成功路径、早退、异常路径都必须关，不留孤儿。

    逐 client 兜异常——一个关失败不能挡住后面的。
    """
    for client in ctx.mcp_clients:
        with contextlib.suppress(Exception):
            client.close()


def run_fix_issue(progress: Progress) -> int:
    issue = gh_json(f"issues/{ISSUE}")
    title = issue.get("title", "")
    body = issue.get("body", "") or ""
    comments = gh_json(f"issues/{ISSUE}/comments")
    comment_text = "\n\n".join(
        # L18：ghost 用户的 user 为 null（或键缺失），直接取键会 TypeError
        f"@{(c.get('user') or {}).get('login') or 'ghost'}: {c.get('body') or ''}"
        for c in (comments or [])[-10:]
    )

    branch = f"bot/issue-{ISSUE}"
    if not DRY_RUN:
        _run(["git", "config", "user.name", "facta-bot"])
        _run(["git", "config", "user.email", "facta-bot@users.noreply.github.com"])
        _run(["git", "checkout", "-b", branch])
    print(f"[facta-bot] 分支 {branch}（dry_run={DRY_RUN}）")

    prompt = render_task("fix-issue", {
        "number": ISSUE, "title": title, "body": body, "comments": comment_text,
    })
    progress.post(f"🤖 facta 开工：issue #{ISSUE}「{title}」")

    ctx = assemble(PROVIDER)
    try:
        return _fix_issue_after_assemble(ctx, progress, prompt, branch, title)
    finally:
        _close_mcp(ctx)


def _fix_issue_after_assemble(
    ctx: AppContext, progress: Progress, prompt: str, branch: str, title: str,
) -> int:
    session, agent = _session_with_persona(ctx, None)
    try:
        result, reply = run_turn(
            session, prompt,
            agent=agent, llm=ctx.llm, summarizer=ctx.internal_llm,
            on_text=progress.on_text,
            on_event=progress.on_event,
            on_confirm=_auto_deny,
        )
    finally:
        print(ctx.ledger.bill())  # M7.5 账单纪律：bot 跑也要报账
        sid = ctx.store.latest()
        if sid:
            print(settle_session(session, sid, ctx.store, ctx.internal_llm, flush=True))

    if result is not RunResult.COMPLETED or not reply:
        progress.post(f"❌ 本轮没有完成（result={result}），未产生提交。\n\n"
                      f"<details><summary>输出</summary>\n\n```\n{progress.reply[-TRACE_TAIL:]}\n```\n</details>")
        return 1

    if DRY_RUN:
        print("[facta-bot] dry-run：跳过提交/PR")
        print(progress.reply[-TRACE_TAIL:])
        return 0

    if not _run(["git", "--no-optional-locks", "status", "--porcelain", "--", ".", *GIT_EXCLUDES]).strip():
        progress.post("✅ 调查完毕，但 agent 判断无需修改代码，未产生提交。\n\n" + progress.reply[-2000:])
        return 0

    lint_out, type_out, test_out, verify_bad = _verify_ci_trio()
    if verify_bad:
        progress.post(f"⚠️ agent 已改完但复验未全绿（{', '.join(verify_bad)}），"
                      f"先把现状推上来供人工接手。\n\n"
                      f"```\n{(lint_out + type_out + test_out)[-2000:]}\n```")

    staged, blocked = _stage_whitelist()
    if not staged:
        progress.post("✅ 调查完毕，但改动均在提交白名单之外，未产生提交。\n\n"
                      + progress.reply[-2000:])
        return 0
    _run(["git", "add", "--", *staged])
    _run(["git", "commit", "-m", f"bot: fix issue #{ISSUE} - {title[:60]}"])
    _run(["git", "push", "-u", "origin", branch])
    blocked_note = ""
    if blocked:
        blocked_note = ("\n\n## ⚠️ 提交闸门拦截的文件（未进本 PR，请人工核对后清理）\n\n"
                        + "\n".join(f"- `{p}`" for p in blocked))
    pr_url = gh("pr", "create", "--title", f"bot: fix #{ISSUE} {title[:60]}",
                "--body-file", "-", input_text=(
                    f"Fixes #{ISSUE}\n\n## agent 调查与修改说明\n\n{progress.reply[-TRACE_TAIL:]}\n\n"
                    f"## 复验结果（worker 兜底复跑，与 CI 同口径）\n\n"
                    f"### ruff\n```\n{lint_out[-1000:] or 'clean'}\n```\n"
                    f"### mypy\n```\n{type_out[-1000:]}\n```\n"
                    f"### pytest\n```\n{test_out[-2000:]}\n```\n"
                    f"{blocked_note}\n\n"
                    f"> 由 facta-bot 生成，合并前请人工 review。"
                )).strip()
    progress.post(f"✅ PR 已创建：{pr_url}")
    return 0


def _post_review(review_body: str) -> None:
    """把审查正文写成临时文件交给 `gh pr review`，无论成败都删除临时文件。

    M26：原实现用 `NamedTemporaryFile(delete=False)` 且从不删除——成功路径
    在 CI 的 /tmp 里留下一份正文，`gh pr review` 失败时同样残留。抽取成
    函数是为了让「临时文件必被清理」能离线单测（run_review_pr 依赖真
    gh/assembly，不适合为此起端到端）。
    """
    path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write(review_body)
            path = Path(f.name)
        gh("pr", "review", PR, "--comment", "-F", str(path))
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


def run_review_pr(progress: Progress) -> int:
    pr = gh_json(f"pulls/{PR}")
    # 事件可能延迟派发：PR 已被合并/关闭（分支随之删除）时安静跳过，
    # 不让一次过期事件把 bot 工作流染红（合并后 checkout 失败的老问题）。
    if pr.get("state") != "open":
        print(f"[facta-bot] PR #{PR} 状态为 {pr.get('state', 'unknown')}，跳过审查（事件延迟派发）")
        return 0
    title = pr.get("title", "")
    body = pr.get("body", "") or ""
    diff = gh("pr", "diff", PR)

    if not DRY_RUN:
        _run(["git", "config", "user.name", "facta-bot"])
        _run(["git", "config", "user.email", "facta-bot@users.noreply.github.com"])
        try:
            gh("pr", "checkout", PR)
        except RuntimeError as exc:
            print(f"[facta-bot] PR #{PR} 无法 checkout（分支可能已删除），跳过审查：{exc}")
            return 0

    prompt = render_task("review-pr", {
        "number": PR, "title": title, "body": body,
        "diff": diff[-30000:],  # 超长 diff 截尾：prompt 预算防线
    })
    progress.post(f"🤖 facta 开始审查 PR #{PR}「{title}」")

    ctx = assemble(PROVIDER)
    try:
        return _review_pr_after_assemble(ctx, progress, prompt)
    finally:
        _close_mcp(ctx)


def _review_pr_after_assemble(
    ctx: AppContext, progress: Progress, prompt: str,
) -> int:
    session, agent = _session_with_persona(ctx, None)
    try:
        result, reply = run_turn(
            session, prompt,
            agent=agent, llm=ctx.llm, summarizer=ctx.internal_llm,
            on_text=progress.on_text,
            on_event=progress.on_event,
            on_confirm=_auto_deny,
        )
    finally:
        print(ctx.ledger.bill())
        sid = ctx.store.latest()
        if sid:
            print(settle_session(session, sid, ctx.store, ctx.internal_llm, flush=True))

    review_body = (reply.content if reply is not None else "") or progress.reply[-TRACE_TAIL:]
    if DRY_RUN:
        print(review_body)
        return 0
    _post_review(review_body)
    progress.post(f"✅ 审查意见已发到 PR #{PR}")
    return 0


def main() -> int:
    # L19：缺凭据时前置报错——否则首个 gh 调用才以 RuntimeError 暴露，
    # 定位成本高且容易误以为是业务失败。
    if not TOKEN:
        print("[facta-bot] 未配置 GITHUB_TOKEN（或 BOT_TOKEN），无法调用 gh；请设置后重试。")
        return 2
    number = ISSUE or PR
    progress = Progress(number)
    if TASK not in ("fix-issue", "review-pr"):
        raise SystemExit(f"[facta-bot] 未知 BOT_TASK: {TASK}")
    try:
        if TASK == "fix-issue":
            return run_fix_issue(progress)
        return run_review_pr(progress)
    except Exception as e:  # noqa: BLE001 —— bot 层要兜住所有异常并回显到 issue
        with contextlib.suppress(Exception):
            progress.post(f"❌ facta-bot 运行失败：`{e}`")
        raise


if __name__ == "__main__":
    sys.exit(main())
