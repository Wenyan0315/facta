// Coding 入口页（ADR 121 第一批）：默认落地页，只负责导航与发起任务。
// 仓库、目标、最近变更三块；创建任务复用既有 POST /api/tasks——执行链路、
// 审批、验收、worktree 全部仍由服务端既有机制决定，本页不推断「已完成」。
// 第三批（P0-05）：仓库选定/路径离开输入框时预检（只读 GET /api/repos/inspect），
// 把分支、失败原因与写权限说明提前到入口页；创建仍走同一个 POST。
import { useEffect, useRef, useState } from "preact/hooks";
import { createTask, fetchProjects, fetchTasks, inspectRepo } from "../tasks/api.js";
import { doneStatusLabel } from "../tasks/status.js";

const RECENT_LIMIT = 5;
const INTRO = "在绑定的仓库里完成一次可核对的修改：选仓库、说目标，Agent 读完仓库后给你文件变更与检查结果。";
const STATUS_LABELS = {
  queued: "排队中",
  running: "执行中",
  "waiting-approval": "等你确认",
  "waiting-steer": "等你补充",
  blocked: "受阻",
  failed: "失败",
  cancelled: "已取消",
  interrupted: "已中断",
};
// done 的文案复用任务页口径：执行结束 ≠ 已验收（ADR 121 §5）。
const statusText = (task) =>
  task.status === "done" ? doneStatusLabel(task) : STATUS_LABELS[task.status] || task.status;
const repoLabel = (task, projects) =>
  (projects || []).find((entry) => entry.repo_root === task.repo_root)?.name
  || (task.repo_root || "").split("/").filter(Boolean).at(-1)
  || "默认工作区";

export default function App() {
  const [projects, setProjects] = useState(null);
  const [tasks, setTasks] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [repo, setRepo] = useState("");
  const [repoPath, setRepoPath] = useState("");
  const [goal, setGoal] = useState("");
  const [posting, setPosting] = useState(false);
  const [error, setError] = useState("");
  // 预检四态：null=未检查 / checking / ok / failed。换仓库或改路径时归零，
  // 迟到的旧结果用递增序号丢弃，避免 A 仓的检查覆盖 B 仓的现场。
  const [check, setCheck] = useState(null);
  const [branch, setBranch] = useState("");
  const checkSeq = useRef(0);

  async function load() {
    setLoadError("");
    try {
      const [nextProjects, nextTasks] = await Promise.all([fetchProjects(), fetchTasks()]);
      setProjects(nextProjects);
      setTasks(nextTasks);
    } catch (failure) {
      setLoadError(
        `入口页数据加载失败：${failure.message}。可以点「重试」，或直接填写仓库路径后开始任务。`,
      );
      setProjects((previous) => previous || []);
      setTasks((previous) => previous || []);
    }
  }

  useEffect(() => { load(); }, []);

  const chosen = repo === "custom" ? null : projects?.find((entry) => entry.name === repo);
  const repoRootOf = (value = repo, customPath = repoPath) =>
    (value === "custom"
      ? customPath.trim()
      : (projects || []).find((entry) => entry.name === value)?.repo_root || "");

  // 预检只读：判定路径能不能作为改造目标，拿回 Git 根、缺省分支与本地分支列表。
  // 失败不挡创建（服务端仍会拒建并给同一套理由），只把问题提前说给用户。
  async function inspect(target) {
    if (!target) {
      setCheck(null);
      return;
    }
    const mark = ++checkSeq.current;
    setCheck({ status: "checking" });
    setBranch("");
    try {
      const data = await inspectRepo(target);
      if (mark !== checkSeq.current) return;
      setCheck({ status: "ok", ...data });
      setBranch(data.target_branch);
    } catch (failure) {
      if (mark !== checkSeq.current) return;
      setCheck({ status: "failed", error: failure.message });
    }
  }

  async function start(event) {
    event.preventDefault();
    if (posting) return;
    setError("");
    const repoRoot = repoRootOf();
    if (repo === "custom" && !repoRoot) {
      setError("请填写本机仓库的绝对路径，例如 /Users/you/project。");
      return;
    }
    if (!repo) {
      setError("先选择本次要改的仓库，或填写仓库路径。");
      return;
    }
    if (!goal.trim()) {
      setError("说说这次要交付什么，例如「给任务列表加分页」。");
      return;
    }
    if (check?.status === "failed") {
      setError(`仓库检查未通过：${check.error}。修正后重试。`);
      return;
    }
    setPosting(true);
    try {
      const { task_id: taskId } = await createTask({
        goal: goal.trim(),
        ...(repoRoot ? { repo_root: repoRoot } : {}),
        ...(check?.status === "ok" && branch ? { target_branch: branch } : {}),
      });
      window.location.assign("/tasks?task=" + encodeURIComponent(taskId));
    } catch (failure) {
      setError(`未开始任务：${failure.message}。草稿已保留，可重试。`);
      setPosting(false);
    }
  }

  const recent = (tasks || []).filter((task) => !task.archived_at).slice(0, RECENT_LIMIT);

  return (
    <div class="code-entry">
      <header class="code-entry__head">
        <h1 id="code-entry-title">代码交付</h1>
        <p>{INTRO}</p>
        <a class="code-entry__review" href="/review">先评审方案（只读）</a>
      </header>

      {loadError ? (
        <div class="code-entry__feedback" role="alert">
          <span>{loadError}</span>
          <button class="tp-btn" type="button" onClick={load}>重试</button>
        </div>
      ) : null}

      <form class="code-entry__form" onSubmit={start} aria-labelledby="code-entry-title">
        <label class="code-entry__field">
          <span>仓库</span>
          <select
            id="code-repo"
            value={repo}
            disabled={posting}
            onChange={(event) => {
              const value = event.currentTarget.value;
              checkSeq.current += 1;   // 丢弃上一次预检的迟到结果
              setRepo(value);
              setCheck(null);
              setBranch("");
              setError("");
              if (value !== "custom") inspect(repoRootOf(value));
            }}
          >
            <option value="">选择本次要改的仓库</option>
            {(projects || []).map((project) => (
              <option key={project.name} value={project.name}>{project.name}</option>
            ))}
            <option value="custom">填写仓库路径…</option>
          </select>
        </label>
        {repo === "custom" ? (
          <label class="code-entry__field">
            <span>仓库路径</span>
            <input
              id="code-repo-path"
              type="text"
              autocomplete="off"
              placeholder="/path/to/repository"
              value={repoPath}
              disabled={posting}
              onInput={(event) => {
                checkSeq.current += 1;
                setRepoPath(event.currentTarget.value);
                setCheck(null);
                setBranch("");
                setError("");
              }}
              onBlur={() => inspect(repoPath.trim())}
            />
          </label>
        ) : null}
        <div class="code-entry__field">
          <span>仓库检查</span>
          {!repo ? (
            <p class="code-entry__hint" data-testid="repo-check-empty">
              还没选择仓库。选一个仓库或填写路径后会自动检查。
            </p>
          ) : check === null ? (
            <p class="code-entry__hint" data-testid="repo-check-unchecked">
              填好仓库路径后会自动检查；也可以直接开始任务，由服务端校验。
            </p>
          ) : check.status === "checking" ? (
            <p class="code-entry__hint" role="status" data-testid="repo-check-loading">
              正在检查仓库…
            </p>
          ) : check.status === "failed" ? (
            <p class="code-entry__error" role="alert" data-testid="repo-check-failed">
              仓库检查未通过：{check.error}
              <button
                class="tp-btn"
                type="button"
                disabled={posting}
                onClick={() => inspect(repoRootOf())}
              >
                重试检查
              </button>
            </p>
          ) : (
            <div class="code-entry__check" data-testid="repo-check-ok">
              <label class="code-entry__field">
                <span>目标分支</span>
                <select
                  id="code-branch"
                  value={branch}
                  disabled={posting}
                  onChange={(event) => {
                    setBranch(event.currentTarget.value);
                    setError("");
                  }}
                >
                  {(check.branches || []).map((name) => (
                    <option key={name} value={name}>{name}</option>
                  ))}
                </select>
              </label>
              <p class="code-entry__hint" data-testid="repo-check-permission">
                只读优先：先读取仓库并给出计划；写入前按现有确认规则逐项向你确认，
                改动先进沙箱，确认后再合入目标分支。
              </p>
              {check.current_branch && branch && branch !== check.current_branch ? (
                <p class="code-entry__error" role="alert" data-testid="repo-check-branch-mismatch">
                  注意：该仓库当前检出 {check.current_branch}。合入目标选的是 {branch}，
                  合入前需把仓库切到 {branch}，否则合入会被拦下（产物保留，可重试）。
                </p>
              ) : null}
            </div>
          )}
        </div>
        <label class="code-entry__field">
          <span>这次要交付什么</span>
          <textarea
            id="code-goal"
            rows={3}
            placeholder="例如：给任务列表加分页，并补一条测试"
            value={goal}
            disabled={posting}
            onInput={(event) => {
              setGoal(event.currentTarget.value);
              setError("");
            }}
          />
        </label>
        {projects !== null && projects.length === 0 ? (
          <p class="code-entry__hint">
            还没有登记仓库。先<a href="/projects">登记一个仓库</a>，或在上方「填写仓库路径…」。
          </p>
        ) : null}
        {error ? <p class="code-entry__error" role="alert" data-testid="code-error">{error}</p> : null}
        <div class="code-entry__actions">
          <button id="code-start" class="tp-btn tp-btn-primary" type="submit" disabled={posting}>
            {posting ? "正在启动…" : "开始任务"}
          </button>
          <span class="code-entry__hint">
            任务会先读取仓库并给出计划；写入前按现有确认规则向你请求授权。
          </span>
        </div>
      </form>

      <section class="code-entry__recent" aria-labelledby="code-recent-title">
        <h2 id="code-recent-title">最近任务</h2>
        {tasks === null ? (
          <p role="status">正在读取最近任务…</p>
        ) : recent.length === 0 ? (
          <p>还没有任务。填好上面的目标并开始任务，变更与检查会出现在这里。</p>
        ) : (
          <ul class="code-entry__list" data-testid="code-recent">
            {recent.map((task) => (
              <li key={task.task_id} data-task-id={task.task_id}>
                <a href={"/tasks?task=" + encodeURIComponent(task.task_id)}>
                  {(task.goal || "").split("\n")[0]}
                </a>
                <span class="code-entry__meta">{repoLabel(task, projects)} · {statusText(task)}</span>
              </li>
            ))}
          </ul>
        )}
        <a class="code-entry__more" href="/tasks">查看全部任务</a>
      </section>
    </div>
  );
}
