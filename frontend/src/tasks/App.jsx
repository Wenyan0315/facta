import { useEffect, useRef, useState } from "preact/hooks";
import {
  fetchProjects,
  fetchRuns,
  fetchSkillCatalog,
  fetchSubtaskSummaries,
  fetchTasks,
} from "./api.js";
import TaskCard from "./TaskCard.jsx";
import { isReadonlyTask, isVerifiedDone } from "./status.js";

const FALLBACK_MS = 60000;
// 任务多时一次性铺满页面既难扫也拖慢首屏；按 20 条分页，筛选与计数仍按全量算，
// SSE 增量只改数据、不重置用户所在页（页数变少时在渲染时收敛到最后一页）。
const PAGE_SIZE = 20;
const SKILL_TITLES = {
  "demo-guide": "演示引导",
  review: "只读方案评审",
  "internal-review": "内部评审挑刺",
  brief: "生成项目 Brief",
  "demo-note-taker": "演示笔记",
};
const SUGGEST_ORDER = ["demo-guide", "review", "internal-review", "brief"];
const suggestionTitle = (skill) => SKILL_TITLES[skill.name] || skill.name;
const EMPTY_SUMMARY = {
  total: 0, completed: 0, running: 0, queued: 0,
  failed: 0, interrupted: 0, cancelled: 0, attention: 0, batches: 0,
};
const FILTERS = [
  ["all", "全部"],
  ["active", "进行中"],
  ["attention", "待你处理"],
  ["done", "已结束"],
  // PRD prd-task-archive.md：归档是独立维度，不是第七个状态——「已归档」是唯一
  // 能看到归档任务的地方，其余筛选与分组一律排除已归档。
  ["archived", "已归档"],
];
const isActive = (task) => ["queued", "running"].includes(task.status);
const needsAttention = (task) =>
  ["waiting-approval", "waiting-steer", "blocked", "failed"].includes(task.status);
// 「已结束」= 既不在待办、也不在进行中的终态（done / cancelled / 未来新增终态）。
// 筛选计数与分组共用这一条口径，避免「已结束」组里有任务却在筛选里找不到。
const isClosed = (task) => !needsAttention(task) && !isActive(task);
// PROD-01 待办收件箱：只在「全部」且未搜索时分组；显式筛选/搜索保持单列表 + 分页。
// 待办口径与「待你处理」计数一致（waiting-approval / waiting-steer / blocked / failed），
// 组内沿用接口顺序（created_at 降序），只有历史组折叠，见 HISTORY_PREVIEW。
const INBOX_GROUPS = [
  ["inbox", "待你处理", needsAttention],
  ["active", "进行中", isActive],
  ["history", "已结束", isClosed],
];
const HISTORY_PREVIEW = 5;

export default function App() {
  const params = new URLSearchParams(window.location.search);
  const detailId = params.get("task");
  const projectName = params.get("project") || "";
  const listHref = projectName ? "/tasks?" + new URLSearchParams({ project: projectName }) : "/tasks";
  // PRD prd-entry-consolidation：发起面统一为 /，委派表单由 /?compose=task 直达。
  const composeHref = "/?" + new URLSearchParams({
    compose: "task",
    ...(projectName && { project: projectName }),
  });
  const [tasks, setTasks] = useState(null);
  const [runs, setRuns] = useState([]);
  const [summaries, setSummaries] = useState(null);
  const [project, setProject] = useState(null);
  const [projectError, setProjectError] = useState("");
  const [skills, setSkills] = useState(null);
  const [error, setError] = useState(null);
  // 归档/恢复的操作回执：卡片归档后会立刻从列表消失，回执只能挂在列表上。
  // {text, error}；换筛选时清掉，避免旧回执留在新视图里。
  const [notice, setNotice] = useState(null);
  // SSE 最新游标：HTTP 全量刷新与推送并发时，用它判定「响应是否已被更新的事件
  // 超越」。任务视图的 waiting-approval 是从 Run 现推的派生状态，Task.updated_at
  // 在确认挂起时不前进，光靠时间戳分不出新旧——必须用事件游标。
  const lastEventId = useRef("");
  // 首屏只消费一次完整快照（外评 08 后半）：SSE 连接建立后服务端立即发
  // snapshot（tasks/runs/subtask_summaries 全量），挂载时的 HTTP 全量是双份
  // 传输——删掉。首连失败（onerror 且从未 onopen）才回退 HTTP；重连成功后的
  // refreshList 是增量缓冲之外的防御兜底，不在首屏路径上。
  const openedOnce = useRef(false);
  // 筛选写进 URL：刷新、前进后退和分享链接都保持用户主动选择（UED 指导 §8）。
  const [filter, setFilter] = useState(() =>
    FILTERS.some(([value]) => value === params.get("filter")) ? params.get("filter") : "all");
  // 页码也写进 URL：刷新/分享能回到同一页；非法值回落第 1 页，越界在渲染时收敛。
  const [page, setPage] = useState(() => {
    const value = Number(params.get("page"));
    return Number.isInteger(value) && value > 0 ? value : 1;
  });
  // 搜索词同样写 URL：刷新、分享和「筛选 + 搜索」组合都能原样恢复。
  const [query, setQuery] = useState(() => params.get("q") || "");
  // 历史组展开状态也写 URL（history=all）：刷新/分享保持「我就是要看全部」。
  const [historyExpanded, setHistoryExpanded] = useState(
    () => params.get("history") === "all");

  const refreshSummaries = async () => {
    try {
      setSummaries(await fetchSubtaskSummaries());
    } catch {
      // 主任务列表仍可工作；摘要保持旧值，卡片会明确标注暂不可用。
    }
  };

  const refreshList = async () => {
    // 请求发出前的推送游标。若响应回来时游标已前进，说明期间有一条更新的
    // SSE 事实到达；这份 HTTP 快照是更早时刻算的，绝不能反过来覆盖它。
    // 不加这一步会出现：确认卡已出现（审批查询直达），页头却因慢半拍的
    // 列表响应被写回「执行中」，要等 60s 兜底轮询才自愈。
    const eventMark = lastEventId.current;
    try {
      const [nextTasks, nextRuns, nextSummaries] = await Promise.all([
        fetchTasks(),
        fetchRuns(),
        fetchSubtaskSummaries().catch(() => null),
      ]);
      if (lastEventId.current === eventMark) {
        setTasks(nextTasks);
        setRuns(nextRuns);
      }
      if (nextSummaries !== null) setSummaries(nextSummaries);
      setError(null);
    } catch (e) {
      setError(e.message);
    }
  };

  useEffect(() => {
    if (!projectName) return;
    let alive = true;
    fetchProjects().then((projects) => {
      if (!alive) return;
      const entry = projects.find((item) => item.name === projectName);
      if (entry) setProject(entry);
      else setProjectError("找不到该项目。");
    }).catch(() => {
      if (alive) setProjectError("暂时无法读取项目设置。");
    });
    return () => { alive = false; };
  }, [projectName]);

  useEffect(() => {
    let alive = true;
    fetchSkillCatalog()
      .then((data) => { if (alive) setSkills(data.skills || []); })
      .catch(() => { if (alive) setSkills([]); });
    return () => { alive = false; };
  }, []);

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
      if (event.lastEventId) lastEventId.current = event.lastEventId;
      try {
        apply(JSON.parse(event.data).data || {});
      } catch (err) {
        console.warn("[tasks] 坏事件忽略：", event.type, err);
      }
    };

    // 首屏只消费一次完整快照（外评 08 后半）：SSE 连接建立后服务端立即发
    // snapshot（tasks/runs/subtask_summaries 全量），挂载时的 HTTP 全量是
    // 双份传输——删掉。首连失败（onerror 且从未 onopen）才回退 HTTP；
    // 重连成功后的 refreshList 是增量缓冲之外的防御兜底，不在首屏路径上。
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
    events.onopen = () => {
      if (alive && openedOnce.current) refreshList();
      openedOnce.current = true;
    };
    events.onerror = () => {
      if (alive && !openedOnce.current) refreshList();
    };

    const timer = setInterval(() => {
      if (alive) refreshList();
    }, FALLBACK_MS);
    return () => {
      alive = false;
      events.close();
      clearInterval(timer);
    };
  }, []);

  // 详情加载/失败（P0-05 第二批）：任务链接有自己的原文，不能和列表共用
  // 「正在整理任务与协作状态…」——否则用户分不清是列表没好还是这条任务读不到。
  if (detailId && tasks === null) {
    return (
      <div class="tp-page task-center">
        <a class="tc-back" href={listHref}>返回任务列表</a>
        {error ? (
          <div class="tc-error" role="alert" data-testid="task-detail-error">
            读取任务失败：{String(error).replace(/[。.]$/, "")}。
            <button class="tp-btn" onClick={refreshList}>重试</button>
          </div>
        ) : (
          <div class="tc-loading" role="status" data-testid="task-detail-loading">
            <span class="tc-loading__mark" aria-hidden="true" />
            <span>正在读取任务…</span>
          </div>
        )}
      </div>
    );
  }

  if (tasks === null && error) {
    return (
      <div class="tc-error" role="alert">
        读取任务失败。 <button class="tp-btn" onClick={refreshList}>重试</button>
      </div>
    );
  }

  if (tasks === null || (projectName && !project && !projectError && !detailId)) {
    return (
      <div class="tc-loading" role="status">
        <span class="tc-loading__mark" aria-hidden="true" />
        <span>正在整理任务与协作状态…</span>
      </div>
    );
  }

  const projectTasks = projectName
    ? tasks.filter((task) => project && task.repo_root === project.repo_root)
    : tasks;
  // 归档是独立维度（PRD prd-task-archive.md §2）：主视图（分组、四个既有筛选、
  // 页头指标）只看未归档任务；归档任务只在「已归档」筛选可见——那里是另一个
  // 列表，所以不参与 scopeTasks 的空状态判断。
  const scopeTasks = projectTasks.filter((task) => !task.archived_at);
  const archivedTasks = projectTasks.filter((task) => task.archived_at);
  const renderTask = (task, detail = false) => (
    <TaskCard
      key={task.task_id}
      task={task}
      detail={detail}
      projectName={projectName}
      runs={runs}
      subtaskSummary={summaries === null ? null : (summaries[task.task_id] || EMPTY_SUMMARY)}
      onChanged={refreshList}
      onNotice={setNotice}
    />
  );

  if (detailId) {
    const task = tasks.find((item) => item.task_id === detailId);
    if (!task) {
      return (
        <div class="tp-page task-center">
          <div class="tc-empty" data-testid="task-detail-empty">
            <p>找不到该任务。它可能已被删除，或链接里的任务标识不对。</p>
            <a class="tp-btn" href={listHref}>返回任务列表</a>
          </div>
        </div>
      );
    }
    return (
      <div class="tp-page task-center">
        <a class="tc-back" href={listHref}>返回任务列表</a>
        {renderTask(task, true)}
      </div>
    );
  }

  const counts = {
    all: scopeTasks.length,
    active: scopeTasks.filter(isActive).length,
    attention: scopeTasks.filter(needsAttention).length,
    done: scopeTasks.filter(isClosed).length,
    archived: archivedTasks.length,
    verified: scopeTasks.filter(isVerifiedDone).length,
    // 只读任务没有交付物，不计入「执行结束」；它们仍在「已结束」筛选里。
    // 只读技能任务没有交付物，不计入「执行结束」；它们仍在「已结束」筛选里。
    // 主 Agent 任务服务端恒报 readonly，但可写、可能有交付物，必须计入（外评 1223 B5）。
    finished: scopeTasks.filter(
      (task) => task.status === "done" && !isVerifiedDone(task) && !isReadonlyTask(task),
    ).length,
  };
  // 筛选状态同步到 URL：刷新、前进后退与分享链接都保持用户选择。
  const chooseFilter = (value) => {
    setFilter(value);
    setNotice(null);
    // 换筛选后回到第 1 页：否则停在第 3 页却只剩 1 页结果，看起来像「没有任务」。
    setPage(1);
    // 展开只属于「全部」视图：换筛选时一并收起，避免分享出无意义的组合状态。
    setHistoryExpanded(false);
    const next = new URLSearchParams(window.location.search);
    if (value === "all") next.delete("filter");
    else next.set("filter", value);
    next.delete("page");
    next.delete("history");
    const query = next.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${query ? `?${query}` : ""}`);
  };
  const chooseHistory = (expanded) => {
    setHistoryExpanded(expanded);
    const next = new URLSearchParams(window.location.search);
    if (expanded) next.set("history", "all");
    else next.delete("history");
    const search = next.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${search ? `?${search}` : ""}`);
  };
  const needle = query.trim().toLowerCase();
  // 当前标题就是 goal（TaskCard 直接渲染 task.goal）；仍把 title 纳入，避免
  // 以后加独立标题字段时搜索悄悄漏掉。仓库路径按完整字符串做包含匹配。
  const matchesQuery = (task) => !needle || [task.title, task.goal, task.repo_root]
    .some((value) => String(value || "").toLowerCase().includes(needle));
  const visibleTasks = (filter === "archived" ? archivedTasks : scopeTasks.filter((task) => {
    if (filter === "active") return isActive(task);
    if (filter === "attention") return needsAttention(task);
    if (filter === "done") return isClosed(task);
    return true;
  })).filter(matchesQuery);
  const chooseQuery = (value) => {
    setQuery(value);
    setPage(1);
    const next = new URLSearchParams(window.location.search);
    if (value.trim()) next.set("q", value);
    else next.delete("q");
    next.delete("page");
    const search = next.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${search ? `?${search}` : ""}`);
  };
  const pageCount = Math.max(1, Math.ceil(visibleTasks.length / PAGE_SIZE));
  // SSE 新增/筛选变化都可能让当前页越界：渲染时收敛，不额外写 URL 触发重渲染。
  const currentPage = Math.min(page, pageCount);
  const pageStart = (currentPage - 1) * PAGE_SIZE;
  const pageTasks = visibleTasks.slice(pageStart, pageStart + PAGE_SIZE);
  // 分组视图不铺全量历史，因此不分页；显式筛选/搜索仍走单列表 + 分页。
  const grouped = filter === "all" && !needle;
  const filterHref = (value) => {
    const next = new URLSearchParams(window.location.search);
    next.set("filter", value);
    next.delete("page");
    return `${window.location.pathname}?${next.toString()}`;
  };
  const choosePage = (value) => {
    const nextPage = Math.min(Math.max(1, value), pageCount);
    setPage(nextPage);
    const next = new URLSearchParams(window.location.search);
    if (nextPage === 1) next.delete("page");
    else next.set("page", String(nextPage));
    const query = next.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${query ? `?${query}` : ""}`);
  };
  // 空状态按运行时可用技能给示例（不再写死可能不存在的模板名）；demo 里
  // 随包的 demo-guide 会排在首位，普通安装回落 review/internal-review。
  // 只建议只读技能：未绑定项目时默认工作区可能是 Facta 自身仓库，不拿
  // 写权限技能引导用户。
  const enabledSkills = (skills || []).filter(
    (skill) => skill.enabled !== false && skill.available !== false);
  const readonlySkills = enabledSkills.filter(
    (skill) => skill.authorization === "readonly");
  const suggested = SUGGEST_ORDER
    .map((name) => readonlySkills.find((skill) => skill.name === name))
    .find(Boolean) || readonlySkills[0];
  const suggestionHref = suggested
    ? `${composeHref}&preset=${encodeURIComponent(suggested.id || suggested.name)}`
      + (projectName ? "" : "&project=default")
    : composeHref;

  return (
    <div class="tp-page task-center">
      <header class="tc-hero">
        <div>
          <h1>任务</h1>
          {projectName ? (
            <div class="tc-scope">
              <span>项目 {projectName}</span>
              <a href="/tasks">查看所有项目的任务</a>
            </div>
          ) : null}
        </div>
        <a class="tp-btn tp-btn-primary tc-new-task" href={projectError ? "/?compose=task" : composeHref}>
          <span aria-hidden="true">＋</span>
          委派任务
        </a>
      </header>

      <section class="tc-overview" aria-label="任务状态总览">
        <div class="tc-overview__lead">
          <span>当前工作</span>
          <strong>{counts.active ? `${counts.active} 个任务正在推进` : "当前没有执行中的任务"}</strong>
        </div>
        <div class="tc-overview__metrics">
          <span><i class="is-active" aria-hidden="true" />{counts.active} 进行中</span>
          <span class={counts.attention ? "is-attention" : ""}><i aria-hidden="true" />{counts.attention} 待你处理</span>
          <span><i class="is-done" aria-hidden="true" />{counts.verified} 已验收</span>
          <span><i class="is-finished" aria-hidden="true" />{counts.finished} 执行结束</span>
        </div>
      </section>

      {error ? <div class="tp-err tc-error" role="alert">刷新失败。{error}</div> : null}
      {projectError ? <div class="tp-err tc-error" role="alert">{projectError}</div> : null}

      <section class="tc-tasks" aria-labelledby="task-list-title">
        <div class="tc-list-head">
          <div>
            <h2 id="task-list-title">我的任务</h2>
            {/* 分母跟「当前口径的全量」走：已归档视图里全量就是归档数，
                否则会出现「5 / 0」这种自相矛盾的读法。 */}
            <span>{visibleTasks.length} / {filter === "archived" ? counts.archived : counts.all}</span>
          </div>
          <div class="tc-list-tools">
            <div class="tc-search">
              <input
                type="search"
                value={query}
                aria-label="搜索任务"
                placeholder="搜索标题、目标或仓库路径"
                onInput={(event) => chooseQuery(event.currentTarget.value)}
              />
              {query ? (
                <button type="button" onClick={() => chooseQuery("")}>清除</button>
              ) : null}
            </div>
            <div class="tc-filters" aria-label="筛选任务">
              {FILTERS.map(([value, label]) => (
                <button
                  key={value}
                  class={filter === value ? "is-active" : ""}
                  aria-pressed={filter === value}
                  onClick={() => chooseFilter(value)}
                >
                  {label}
                  {value !== "all" && counts[value] ? <span>{counts[value]}</span> : null}
                </button>
              ))}
            </div>
          </div>
        </div>

        {notice ? (
          <div
            class={notice.error ? "tc-notice tc-notice--error" : "tc-notice"}
            role={notice.error ? "alert" : "status"}
            data-testid="task-archive-notice"
          >
            {notice.text}
          </div>
        ) : null}

        {filter === "archived" && archivedTasks.length === 0 ? (
          <div class="tc-filter-empty">
            <strong>还没有归档的任务</strong>
            <button onClick={() => chooseFilter("all")}>查看全部任务</button>
          </div>
        ) : scopeTasks.length === 0 && archivedTasks.length === 0 ? (
          <div class="tc-first-task">
            <strong>{projectName ? "该项目暂无任务" : "还没有任务"}</strong>
            {!projectError ? (
              <p>
                {suggested ? (
                  <a href={suggestionHref}>用「{suggestionTitle(suggested)}」开始一个只读任务</a>
                ) : (
                  <a href={composeHref}>创建第一个任务</a>
                )}
                {"，或"}
                <a href={composeHref}>自行填写目标</a>
              </p>
            ) : null}
          </div>
        ) : visibleTasks.length === 0 ? (
          <div class="tc-filter-empty">
            {needle ? (
              <>
                <strong>没有匹配「{query.trim()}」的任务</strong>
                <p>可以换个关键词试试：任务标题、目标或仓库路径。</p>
                <button onClick={() => chooseQuery("")}>清除搜索</button>
              </>
            ) : (
              <>
                <strong>这个筛选下没有任务</strong>
                <button onClick={() => chooseFilter("all")}>查看全部任务</button>
              </>
            )}
          </div>
        ) : grouped ? (
          <div class="tc-groups">
            {INBOX_GROUPS.map(([key, title, matches]) => {
              const groupTasks = visibleTasks.filter(matches);
              if (!groupTasks.length) return null;
              const preview = key === "history" && !historyExpanded
                ? groupTasks.slice(0, HISTORY_PREVIEW)
                : groupTasks;
              return (
                <section
                  key={key}
                  class={`tc-group tc-group--${key}`}
                  data-testid={`task-group-${key}`}
                  aria-labelledby={`task-group-${key}-title`}
                >
                  <h3 id={`task-group-${key}-title`} class="tc-group__title">
                    {title}<span>{groupTasks.length}</span>
                  </h3>
                  <div class="tc-task-list" id={key === "history" ? "task-history-list" : undefined}>
                    {preview.map((task) => renderTask(task))}
                  </div>
                  {key === "history" && groupTasks.length > preview.length ? (
                    <p class="tc-group__more">
                      还有 {groupTasks.length - preview.length} 条较早的任务未显示。
                      <button
                        type="button"
                        aria-expanded="false"
                        aria-controls="task-history-list"
                        onClick={() => chooseHistory(true)}
                      >
                        展开全部
                      </button>
                      <a href={filterHref("done")}>在已结束中查看</a>
                    </p>
                  ) : null}
                  {key === "history" && historyExpanded && groupTasks.length > HISTORY_PREVIEW ? (
                    <p class="tc-group__more">
                      已显示全部 {groupTasks.length} 条历史任务。
                      <button
                        type="button"
                        aria-expanded="true"
                        aria-controls="task-history-list"
                        onClick={() => chooseHistory(false)}
                      >
                        收起
                      </button>
                    </p>
                  ) : null}
                </section>
              );
            })}
          </div>
        ) : (
          <>
            <div class="tc-task-list">
              {pageTasks.map((task) => renderTask(task))}
            </div>
            {pageCount > 1 ? (
              <nav class="tc-pagination" aria-label="任务分页">
                <button
                  type="button"
                  disabled={currentPage <= 1}
                  onClick={() => choosePage(currentPage - 1)}
                >
                  上一页
                </button>
                <span>
                  第 {currentPage} / {pageCount} 页 · 本页 {pageStart + 1}–{pageStart + pageTasks.length}
                  {" "}/ 共 {visibleTasks.length} 条
                </span>
                <button
                  type="button"
                  disabled={currentPage >= pageCount}
                  onClick={() => choosePage(currentPage + 1)}
                >
                  下一页
                </button>
              </nav>
            ) : null}
          </>
        )}
      </section>
    </div>
  );
}
