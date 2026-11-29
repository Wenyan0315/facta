// 任务中心：Task 是一等视图，Run 与工程字段在详情中按需下钻。
// 首屏只承担三件事：委派目标、判断哪些任务需要处理、进入协作与交付详情。
import { useEffect, useState } from "preact/hooks";
import {
  fetchIdeContext,
  fetchProjects,
  fetchRuns,
  fetchSkills,
  fetchStatus,
  fetchSubtaskSummaries,
  fetchTasks,
} from "./api.js";
import NewTaskForm from "./NewTaskForm.jsx";
import ProjectsPanel from "./ProjectsPanel.jsx";
import TaskCard from "./TaskCard.jsx";

const FALLBACK_MS = 60000;
const EMPTY_SUMMARY = {
  total: 0, completed: 0, running: 0, queued: 0,
  failed: 0, interrupted: 0, cancelled: 0, attention: 0, batches: 0,
};
const FILTERS = [
  ["all", "全部"],
  ["active", "进行中"],
  ["attention", "待处理"],
  ["done", "已完成"],
];
const isActive = (task) => ["queued", "running"].includes(task.status);
const needsAttention = (task) =>
  ["waiting-approval", "waiting-steer", "blocked", "failed"].includes(task.status);

export default function App() {
  const [tasks, setTasks] = useState(null);
  const [runs, setRuns] = useState([]);
  const [summaries, setSummaries] = useState(null);
  const [skills, setSkills] = useState([]);
  const [projects, setProjects] = useState([]);
  const [ideContext, setIdeContext] = useState(null);
  const [version, setVersion] = useState("");
  const [error, setError] = useState(null);
  const [composerOpen, setComposerOpen] = useState(false);
  const [filter, setFilter] = useState("all");

  const refreshSummaries = async () => {
    try {
      setSummaries(await fetchSubtaskSummaries());
    } catch {
      // 主任务列表仍可工作；摘要保持旧值，卡片会明确标注暂不可用。
    }
  };

  const refreshList = async () => {
    try {
      const [nextTasks, nextRuns, nextSummaries] = await Promise.all([
        fetchTasks(),
        fetchRuns(),
        fetchSubtaskSummaries().catch(() => null),
      ]);
      setTasks(nextTasks);
      setRuns(nextRuns);
      if (nextSummaries !== null) setSummaries(nextSummaries);
      setError(null);
    } catch (e) {
      setError(e.message);
    }
  };

  const refreshSide = async () => {
    const [sk, pj, ide, st] = await Promise.allSettled([
      fetchSkills(), fetchProjects(), fetchIdeContext(), fetchStatus(),
    ]);
    if (sk.status === "fulfilled") setSkills(sk.value);
    if (pj.status === "fulfilled") setProjects(pj.value);
    if (ide.status === "fulfilled") setIdeContext(ide.value);
    if (st.status === "fulfilled") setVersion(st.value.version || "");
  };

  useEffect(() => {
    let alive = true;
    // 保持原事件去重逻辑：按键替换，不重复插入同一任务或 Run。
    const replace = (list, item, key) => {
      const index = list.findIndex((x) => x[key] === item[key]);
      return index >= 0
        ? list.map((x) => (x[key] === item[key] ? item : x))
        : [item, ...list];
    };
    const onEnvelope = (apply) => (event) => {
      if (!alive) return;
      try {
        apply(JSON.parse(event.data).data || {});
      } catch (err) {
        console.warn("[tasks] 坏事件忽略：", event.type, err);
      }
    };

    refreshList();
    refreshSide();
    const events = new EventSource("/api/tasks/events");
    events.addEventListener("snapshot", onEnvelope((data) => {
      setTasks(data.tasks || []);
      setRuns(data.runs || []);
      if (data.subtask_summaries) setSummaries(data.subtask_summaries);
      setError(null);
    }));
    events.addEventListener("task.updated", onEnvelope((data) => {
      setTasks((previous) => replace(previous ?? [], data, "task_id"));
      refreshSummaries();
    }));
    events.addEventListener("run.updated", onEnvelope((data) =>
      setRuns((previous) => replace(previous, data, "run_id"))));
    events.addEventListener("ide.updated", () => refreshSide());
    events.onopen = () => { if (alive) refreshList(); };

    const timer = setInterval(() => {
      if (alive) {
        refreshList();
        refreshSide();
      }
    }, FALLBACK_MS);
    return () => {
      alive = false;
      events.close();
      clearInterval(timer);
    };
  }, []);

  if (tasks === null) {
    return (
      <div class="tc-loading" role="status">
        <span class="tc-loading__mark" aria-hidden="true" />
        <span>正在整理任务与协作状态…</span>
      </div>
    );
  }

  const counts = {
    all: tasks.length,
    active: tasks.filter(isActive).length,
    attention: tasks.filter(needsAttention).length,
    done: tasks.filter((task) => task.status === "done").length,
  };
  const visibleTasks = tasks.filter((task) => {
    if (filter === "active") return isActive(task);
    if (filter === "attention") return needsAttention(task);
    if (filter === "done") return task.status === "done";
    return true;
  });

  return (
    <div class="tp-page task-center">
      <header class="tc-hero">
        <div>
          <span class="tc-eyebrow">FACTA 工作台</span>
          <h1>任务中心</h1>
          <p>委派一个目标，看清 Agent 如何分工，并验收最终结果。</p>
        </div>
        <button
          class="tp-btn tp-btn-primary tc-new-task"
          aria-expanded={composerOpen || tasks.length === 0}
          onClick={() => setComposerOpen((value) => !value)}
        >
          <span aria-hidden="true">＋</span>
          {composerOpen && tasks.length ? "收起委派" : "委派新任务"}
        </button>
      </header>

      {composerOpen || tasks.length === 0 ? (
        <NewTaskForm
          skills={skills}
          projects={projects}
          ideContext={ideContext}
          onCreated={() => {
            setComposerOpen(false);
            refreshList();
            refreshSide();
          }}
          onIdeCleared={() => refreshSide()}
        />
      ) : null}

      <section class="tc-overview" aria-label="任务状态总览">
        <div class="tc-overview__lead">
          <span>当前工作</span>
          <strong>{counts.active ? `${counts.active} 个任务正在推进` : "当前没有执行中的任务"}</strong>
        </div>
        <div class="tc-overview__metrics">
          <span><i class="is-active" aria-hidden="true" />{counts.active} 进行中</span>
          <span class={counts.attention ? "is-attention" : ""}><i aria-hidden="true" />{counts.attention} 待处理</span>
          <span><i class="is-done" aria-hidden="true" />{counts.done} 已完成</span>
        </div>
      </section>

      {error ? <div class="tp-err tc-error" role="alert">刷新失败：{error}</div> : null}

      <section class="tc-tasks" aria-labelledby="task-list-title">
        <div class="tc-list-head">
          <div>
            <h2 id="task-list-title">我的任务</h2>
            <span>{visibleTasks.length} / {tasks.length}</span>
          </div>
          <div class="tc-filters" aria-label="筛选任务">
            {FILTERS.map(([value, label]) => (
              <button
                key={value}
                class={filter === value ? "is-active" : ""}
                aria-pressed={filter === value}
                onClick={() => setFilter(value)}
              >
                {label}
                {value !== "all" && counts[value] ? <span>{counts[value]}</span> : null}
              </button>
            ))}
          </div>
        </div>

        {tasks.length === 0 ? (
          <div class="tc-first-task">
            <strong>从第一个目标开始</strong>
            <p>在上方描述你想要的结果。创建后，这里会显示主 Agent 的进度、分工与交付。</p>
          </div>
        ) : visibleTasks.length === 0 ? (
          <div class="tc-filter-empty">
            <strong>这个筛选下没有任务</strong>
            <button onClick={() => setFilter("all")}>查看全部任务</button>
          </div>
        ) : (
          <div class="tc-task-list">
            {visibleTasks.map((task) => (
              <TaskCard
                key={task.task_id}
                task={task}
                runs={runs}
                subtaskSummary={summaries === null ? null : (summaries[task.task_id] || EMPTY_SUMMARY)}
                onChanged={refreshList}
              />
            ))}
          </div>
        )}
      </section>

      <ProjectsPanel projects={projects} onChanged={refreshSide} />

      <div class="tp-footer muted" data-testid="footer-version">
        <span>Facta {version || "?"} · 本地任务工作台</span>
        <a href="/">返回对话</a>
      </div>
    </div>
  );
}
