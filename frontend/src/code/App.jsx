// Coding 入口页（ADR 121 第一批）：默认落地页，只负责导航与发起任务。
// 仓库、目标、最近变更三块；创建任务复用既有 POST /api/tasks——执行链路、
// 审批、验收、worktree 全部仍由服务端既有机制决定，本页不推断「已完成」。
import { useEffect, useState } from "preact/hooks";
import { createTask, fetchProjects, fetchTasks } from "../tasks/api.js";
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

  async function start(event) {
    event.preventDefault();
    if (posting) return;
    setError("");
    const repoRoot = repo === "custom" ? repoPath.trim() : chosen?.repo_root || "";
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
    setPosting(true);
    try {
      const { task_id: taskId } = await createTask({
        goal: goal.trim(),
        ...(repoRoot ? { repo_root: repoRoot } : {}),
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
              setRepo(event.currentTarget.value);
              setError("");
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
                setRepoPath(event.currentTarget.value);
                setError("");
              }}
            />
          </label>
        ) : null}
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
        {error ? <p class="code-entry__error" role="alert">{error}</p> : null}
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
        <h2 id="code-recent-title">最近的变更</h2>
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
