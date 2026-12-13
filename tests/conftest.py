"""测试隔离总闸：所有运行时落盘目录默认进 tmp_path。

此前只有部分用例文件各自 monkeypatch `facta.orchestrator.task.TASKS_DIR`，
漏patch的用例会把任务快照/Run 元快照写进仓库真目录（RunLog 让每个 Run
创建都落盘，泄漏面从「偶尔写任务」扩大到「每跑必写」）。集中在这里：
autouse + tmp_path，一把钥匙全测生效；个别用例自己的 patch 照旧可覆盖
（同为 tmp 路径，殊途同归）。

ER-02 补强：checkpoint 账本（每个 Run 一份）、recall x-ray、失败台账与
用户级记忆此前仍锚真实 DATA_ROOT，跑一次全量测试就往 data/ 写几十个文件。
同一个 autouse 闸继续兜住；CI 另有「测试前后 data/ 与 git status 不变」的
卫生闸（.github/workflows/ci.yml）。
"""

import subprocess
import sys

import pytest


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """把各阶段报告挂到 item 上：浏览器失败转储靠 rep_call.failed 判断。"""
    outcome = yield
    report = outcome.get_result()
    setattr(item, f"rep_{report.when}", report)


@pytest.fixture(autouse=True)
def _allow_testclient_host(monkeypatch):
    """ER-05 Host/Origin 守卫：TestClient 的默认 Host 是 testserver——只给测试放行。"""
    monkeypatch.setenv("FACTA_ALLOWED_HOSTS", "testserver")


@pytest.fixture(scope="session", autouse=True)
def _checkpoint_sink(tmp_path_factory):
    """ER-02 补强：app 的 Run 账本落到 session 级 tmp。

    单用例级 monkeypatch 在 worker 活过 teardown 时会回落到真实 `CHECKPOINT_DIR`：
    2026-12-06 macOS CI 的 data 卫生闸就抓到一只晚到的 worker 写
    `data/checkpoints/<sid>.jsonl`。session 级 sink 在整轮测试期间始终有效；
    用例级覆盖仍可照常覆盖，teardown 只会恢复到这个 sink。
    """
    if "facta.server.app" not in sys.modules:
        yield
        return
    import facta.server.app as app_mod

    sink = tmp_path_factory.mktemp("checkpoints")
    original = app_mod.ledger_path
    app_mod.ledger_path = lambda sid: sink / f"{sid}.jsonl"
    try:
        yield
    finally:
        app_mod.ledger_path = original


@pytest.fixture(autouse=True)
def _isolate_observability(monkeypatch):
    """ADR 123：观测旁路默认关，禁止测试进程被外部 FACTA_OTEL 环境带跑。

    需要验证真实导出的用例自己 `obs.configure(enabled=True, data_dir=tmp_path)`，
    teardown 统一复位（关掉 provider 的后台导出线程/文件句柄）。
    """
    for key in ("FACTA_OTEL", "FACTA_OTEL_EXPORTER", "FACTA_OTEL_DIR"):
        monkeypatch.delenv(key, raising=False)
    from facta.core import obs

    obs.reset()
    yield
    obs.reset()


@pytest.fixture(autouse=True)
def _isolate_tasks_dir(tmp_path, monkeypatch):
    monkeypatch.setattr("facta.orchestrator.task.TASKS_DIR", tmp_path / "tasks")
    # R5：durable 子任务现场默认落在 TASKS_DIR/subtasks；同一把钥匙隔离，
    # 避免跑测试时往仓库 data/ 写记录。
    monkeypatch.setattr("facta.orchestrator.subtask.TASKS_DIR", tmp_path / "tasks")


@pytest.fixture(autouse=True)
def _isolate_runtime_dirs(tmp_path, monkeypatch):
    """ER-02：其余「每跑必写」的运行态文件也进 tmp_path。

    - checkpoint 账本：`app.py` 在 import 期就绑定了 `ledger_path` 函数对象，
      默认参数里的 `CHECKPOINT_DIR` 已经固化——重指 paths 常量无效，只能换
      app 模块里的名字。未 import app 的用例没有落盘路径，不必为此拖入依赖。
    - plan 的 recall x-ray / 失败台账、图谱工具：模块常量在函数体里解析，
      patch 名字即生效。
    - 用户级记忆：未显式覆写的用例给一个 tmp 默认值（显式 setenv 的照常覆盖）。
    """
    monkeypatch.setenv("FACTA_USER_MEMORY", str(tmp_path / "user.md"))
    monkeypatch.setattr("facta.tools.plan._XRAY_PATH", tmp_path / "recall_xray.jsonl")
    monkeypatch.setattr("facta.tools.plan._FAILURES_PATH", tmp_path / "plan_failures.jsonl")
    monkeypatch.setattr("facta.tools.graph.GRAPH_PATH", tmp_path / "graph.json")
    # Spec D：第三方技能安装目录/来源设置默认也进 tmp——端点首次懒创建时不写仓库 data/。
    monkeypatch.setattr("facta.skill_install.INSTALLED_SKILLS_DIR", tmp_path / "installed_skills")
    monkeypatch.setattr("facta.skill_install.SKILL_SOURCES_PATH", tmp_path / "skills-sources.json")
    if "facta.server.app" in sys.modules:
        monkeypatch.setattr(
            "facta.server.app.ledger_path",
            lambda sid: tmp_path / "checkpoints" / f"{sid}.jsonl",
        )


@pytest.fixture(scope="session")
def wt_git_repo(tmp_path_factory):
    """session 级真 git 仓库（基线一份提交）——worktree 隔离闸的地基。

    线五①起 chat 任务默认开沙箱（真 git worktree）：不隔离的话测试会往
    真项目仓库建分支（test_worktree.py 头注记的血案同款）。git init 每个
    测试跑一次太重，session 造一次、分支名 uuid 不碰撞，顺序执行无竞态。
    """
    repo = tmp_path_factory.mktemp("wt-repo")
    (repo / "base.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
        cwd=repo,
        check=True,
    )
    return repo


@pytest.fixture(autouse=True)
def _isolate_worktree_roots(wt_git_repo, monkeypatch):
    """worktree 模块的两个根名指进 session 仓库（函数体解析名字，patch 运行时生效）。

    test_worktree.py 的 git_repo fixture 同名属性二次 patch（指它自己的
    tmp_path）——后设先生效，teardown 逆序还原，双层共存无碍。
    """
    from facta.tools import worktree as wt_mod

    monkeypatch.setattr(wt_mod, "WORKSPACE_ROOT", wt_git_repo)
    monkeypatch.setattr(wt_mod, "WORKTREES_DIR", wt_git_repo / "data" / "worktrees")
