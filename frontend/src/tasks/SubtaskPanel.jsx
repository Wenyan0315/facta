// SubtaskPanel：把 Durable fan-out 呈现为普通开发者能读懂的 Agent 协作图。
//
// 首层只回答四个问题：主 Agent 要做什么、拆成了哪些分工、每项进展如何、结果是什么。
// Run / operation / attempt 等排障信息仍完整保留，但收进每项的「技术详情」。
// 操作契约不变：resume/retry 携带 expected_attempt（CAS）+ operation_id（幂等键）。
//
// 渐进披露（复审 §6.2）：默认只占一行摘要，用户主动展开才拉取并展示完整分工；
// 没有子任务时收敛为一行「由主 Agent 独立处理」，不留大型空协作面板。
// 手机端（复审 §6.3）：每张子任务卡单独展开、互不影响，桌面维持全部展开。
import { useEffect, useState } from "preact/hooks";
import { fetchSubtasks, resumeSubtask, retrySubtask } from "./api.js";

const STATUS_ZH = {
  queued: "等待开始",
  running: "正在执行",
  completed: "已完成",
  failed: "需要重试",
  interrupted: "可继续",
  cancelled: "已取消",
};
const STATUS_CLS = {
  queued: "pending",
  running: "running",
  completed: "done",
  failed: "failed",
  interrupted: "blocked",
  cancelled: "cancelled",
};
const PARENT_STATUS_ZH = {
  queued: "主任务排队中",
  running: "主任务运行中",
  "waiting-approval": "等待你的确认",
  "waiting-steer": "等待继续指令",
  blocked: "主任务已暂停",
  done: "主任务已完成",
  failed: "主任务未完成",
  cancelled: "主任务已取消",
};
// 手机断点与 style.css 的 700px 任务页断点一致
const MOBILE_QUERY = "(max-width: 700px)";

const shortId = (id) => (id ? String(id).slice(0, 8) : "—");
const displayValue = (value) => {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string" || typeof value === "number") return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
};

function newOperationId() {
  const c = globalThis.crypto;
  if (c?.randomUUID) return c.randomUUID();
  return `op-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

// 排队的真值由后端派生字段决定（复审 P0-3）：recovery_operation_id 是历史
// 标识，终态仍会保留，不能据「非空」推断仍在排队。failed / interrupted
// 在没有真实待消费请求时始终保留人工操作入口。
function recoveryPending(rec) {
  return Boolean(rec.recovery_pending);
}

function actionFor(rec) {
  if (recoveryPending(rec)) return null;
  if (rec.status === "interrupted") return "resume";
  if (rec.status === "failed") return "retry";
  return null;
}

function groupBatches(items) {
  const groups = new Map();
  for (const rec of items) {
    const key = rec.batch_id || `unbatched-${rec.subtask_id}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(rec);
  }
  return [...groups.entries()];
}

// 摘要只陈述计数，不复制任务书或错误详情（完整内容展开后再拉）。
function countsSummary({ total = 0, completed = 0, running = 0, queued = 0, attention = 0, cancelled = 0, runningOrdinal = null }) {
  const parts = [];
  if (completed) parts.push(`${completed} 个已完成`);
  if (running) {
    parts.push(running === 1 && runningOrdinal != null ? `正在处理 #${runningOrdinal}` : `${running} 个执行中`);
  }
  if (queued) parts.push(`${queued} 个等待开始`);
  if (attention) parts.push(`${attention} 个需要处理`);
  if (cancelled) parts.push(`${cancelled} 个已取消`);
  return `主 Agent 将任务拆成 ${total} 个子任务${parts.length ? `：${parts.join("，")}` : ""}。`;
}

function collaborationSummary(items) {
  const count = (status) => items.filter((rec) => rec.status === status).length;
  const runningItems = items.filter((rec) => rec.status === "running");
  return countsSummary({
    total: items.length,
    completed: count("completed"),
    running: runningItems.length,
    queued: count("queued"),
    attention: count("failed") + count("interrupted"),
    cancelled: count("cancelled"),
    runningOrdinal: runningItems.length === 1 ? runningItems[0].ordinal : null,
  });
}

// 协作区默认收起时的摘要直接取列表已聚合好的计数，避免为一行文案先拉全量分工。
function summaryFromCounts(summary) {
  if (!summary?.total) return "由主 Agent 独立处理。";
  return countsSummary(summary);
}

// 手机端才启用「一次展开一个子任务」；桌面端继续完整展示（复审 §6.3）。
function useMobileLayout() {
  const [mobile, setMobile] = useState(() => (
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia(MOBILE_QUERY).matches
      : false
  ));
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return undefined;
    const query = window.matchMedia(MOBILE_QUERY);
    const onChange = (event) => setMobile(event.matches);
    query.addEventListener?.("change", onChange);
    return () => query.removeEventListener?.("change", onChange);
  }, []);
  return mobile;
}

function AgentMark() {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" focusable="false">
      <rect x="8" y="3" width="8" height="6" rx="2" fill="none" stroke="currentColor" stroke-width="1.6" />
      <rect x="2" y="15" width="7" height="6" rx="2" fill="none" stroke="currentColor" stroke-width="1.6" />
      <rect x="15" y="15" width="7" height="6" rx="2" fill="none" stroke="currentColor" stroke-width="1.6" />
      <path d="M12 9v3M5.5 15v-3h13v3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
    </svg>
  );
}

function MainAgent({ goal, status, empty = false }) {
  return (
    <div class="agent-root" data-testid="main-agent-node">
      <div class="agent-root__mark"><AgentMark /></div>
      <div class="agent-root__body">
        <div class="agent-root__eyebrow">
          <span>主 Agent · 协调者</span>
          {status ? <span class="agent-root__status">{PARENT_STATUS_ZH[status] || status}</span> : null}
        </div>
        <div class="agent-root__goal">{goal || "未填写任务目标"}</div>
        <div class="agent-root__role">
          {empty ? "当前独立理解任务并执行；发生拆分后，也负责协调与汇总。" : "负责拆解任务、协调子 Agent，并根据各项结果继续决策。"}
        </div>
      </div>
    </div>
  );
}

function TechnicalDetails({ rec }) {
  const rows = [
    ["子任务 ID", rec.subtask_id],
    ["Batch ID", rec.batch_id],
    ["当前 Run", rec.active_run_id],
    ["最近 Run", rec.last_run_id],
    ["初始 Run", rec.origin_run_id],
    ["执行次数", `第 ${rec.attempt ?? "—"} 次尝试`],
    ["模型轮次", `${rec.rounds_used ?? 0} / ${rec.max_rounds ?? "—"}`],
    ["只读", rec.read_only ? "是" : "否"],
    ["工具", (rec.tools || []).join(", ")],
    ["产物引用", `${(rec.artifact_refs || []).length} 个`],
    ["证据引用", `${(rec.evidence_refs || []).length} 个`],
    ["最近恢复 operation", rec.recovery_operation_id],
  ];
  return (
    <details class="agent-tech">
      <summary>技术详情</summary>
      <dl class="agent-tech__list">
        {rows.map(([label, value]) => (
          <div class="agent-tech__row" key={label}>
            <dt>{label}</dt>
            <dd title={displayValue(value)}>{displayValue(value)}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

function SubtaskCard({ rec, busy, onAct, collapsible }) {
  const action = actionFor(rec);
  const pending = recoveryPending(rec);
  const error = rec.error?.message || rec.error?.code || "执行失败，但没有返回错误详情。";
  // 手机端失败 / 中断项默认展开：异常优先，别让用户再点一次才看到原因。
  const [open, setOpen] = useState(() => rec.status === "failed" || rec.status === "interrupted");

  const head = (
    <>
      <div class="agent-card__identity">
        <span class="agent-card__number">{String(rec.ordinal ?? "—").padStart(2, "0")}</span>
        <span>子 Agent #{rec.ordinal ?? "—"}</span>
      </div>
      <span class={`task-badge ${STATUS_CLS[rec.status] || "pending"}`}>
        {STATUS_ZH[rec.status] || rec.status || "未知状态"}
      </span>
    </>
  );

  const body = (
    <>
      <div class="agent-card__assignment">
        <span class="agent-card__label">负责事项</span>
        <p>{rec.task_text || "未记录任务书"}</p>
      </div>

      {rec.status === "completed" ? (
        <div class="agent-card__result" data-testid="subtask-result">
          <span class="agent-card__label">交付结果</span>
          <p>{rec.result_summary || "已完成，但没有留下结果摘要。"}</p>
        </div>
      ) : null}
      {rec.status === "failed" ? (
        <div class="agent-card__error" data-testid="subtask-error">
          <span class="agent-card__label">失败原因</span>
          <p>{error}</p>
        </div>
      ) : null}
      {rec.status === "interrupted" ? (
        <p class="agent-card__explain">执行已中断，可以从这一项继续，不影响其他子任务。</p>
      ) : null}
      {rec.status === "running" ? (
        <p class="agent-card__explain">正在处理这项分工，结果会返回给主 Agent。</p>
      ) : null}
      {rec.status === "queued" ? <p class="agent-card__explain">分工已记录，等待开始执行。</p> : null}
      {rec.status === "cancelled" ? <p class="agent-card__explain">这项分工已取消，保留现有记录。</p> : null}

      {pending ? (
        <div class="agent-card__pending" data-testid="subtask-recovery-queued">
          恢复请求处理中，等待最新执行状态。
        </div>
      ) : null}

      {action ? (
        <div class="agent-card__actions">
          <button
            class="tp-btn tp-btn-primary agent-card__button"
            disabled={busy}
            data-testid={`subtask-${action}`}
            onClick={() => onAct(rec, action)}
          >
            {busy ? "正在提交…" : action === "resume" ? "继续执行" : "仅重试此项"}
          </button>
          <span>只处理这一项，其他已完成子任务不会重跑。</span>
        </div>
      ) : null}

      <TechnicalDetails rec={rec} />
    </>
  );

  if (!collapsible) {
    return (
      <article class="agent-card" data-testid="subtask-card" data-status={rec.status}>
        <div class="agent-card__head">{head}</div>
        {body}
      </article>
    );
  }

  const bodyId = `subtask-body-${rec.subtask_id}`;
  return (
    <article class={`agent-card agent-card--collapsible${open ? " is-open" : ""}`}
      data-testid="subtask-card" data-status={rec.status}>
      <button
        type="button"
        class="agent-card__head agent-card__head--toggle"
        aria-expanded={open}
        aria-controls={open ? bodyId : undefined}
        data-testid="subtask-toggle"
        onClick={() => setOpen(!open)}
      >
        {head}
        <span class="task-caret" aria-hidden="true">{open ? "▾" : "▸"}</span>
      </button>
      {open ? (
        <div class="agent-card__body" id={bodyId} data-testid="subtask-body">{body}</div>
      ) : (
        <p class="agent-card__peek">{rec.task_text || "未记录任务书"}</p>
      )}
    </article>
  );
}

export default function SubtaskPanel({ taskId, goal, parentStatus, updatedAt, summary = null, onChanged }) {
  const [items, setItems] = useState(null);
  const [expanded, setExpanded] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [err, setErr] = useState(null);
  const [note, setNote] = useState(null);
  const mobile = useMobileLayout();

  const load = async () => {
    try {
      setItems(await fetchSubtasks(taskId));
      setErr(null);
    } catch (e) {
      setItems((value) => value ?? []);
      setErr(e.message);
    }
  };

  useEffect(() => {
    setNote(null);
  }, [taskId, updatedAt]);

  // 默认收起时不拉全量分工；用户展开后再按需加载（复审 §6.2）。
  useEffect(() => {
    if (expanded) load();
    // 依赖只放真实数据键：load 每次渲染都是新函数，不能进依赖数组。
  }, [taskId, updatedAt, expanded]);

  const act = async (rec, kind) => {
    setBusyId(rec.subtask_id);
    setErr(null);
    setNote(null);
    try {
      const send = kind === "resume" ? resumeSubtask : retrySubtask;
      await send(taskId, rec.subtask_id, rec.attempt, newOperationId());
      setNote(`${kind === "resume" ? "继续" : "重试"}请求已提交，只处理子任务 #${rec.ordinal}；其他子任务不会重跑。`);
      await load();
      onChanged?.();
    } catch (e) {
      if (e.status === 409 || e.status === 422) await load();
      setErr(e.message);
    } finally {
      setBusyId(null);
    }
  };

  const batches = groupBatches(items || []);
  const collapsedSummary = items ? collaborationSummary(items) : summaryFromCounts(summary);
  // 摘要接口缺席（summary 为 null）时不能假定「有分工」：拉完明细确认为空，
  // 也应收敛成一行，而不是留一个展开后没有内容的入口（IR-20261201-09）。
  const knownEmpty = summary?.total === 0 || (summary == null && items !== null && items.length === 0);

  // 无子任务：收敛为一行，不保留大型空协作面板（复审 §6.2）。
  if (knownEmpty) {
    return (
      <section class="agent-collab agent-collab--solo" data-testid="subtask-panel" aria-label="Agent 协作视图">
        <p data-testid="subtask-empty">由主 Agent 独立处理</p>
      </section>
    );
  }

  return (
    <section class="agent-collab" data-testid="subtask-panel" aria-label="Agent 协作视图">
      <button
        type="button"
        class="agent-collab__toggle"
        aria-expanded={expanded}
        aria-controls={expanded ? `agent-collab-body-${taskId}` : undefined}
        data-testid="collab-toggle"
        onClick={() => setExpanded(!expanded)}
      >
        <span class="agent-collab__toggle-main">
          <strong>Agent 协作</strong>
          <span data-testid="collaboration-summary">{collapsedSummary}</span>
        </span>
        {summary?.total ? <span class="agent-collab__count">{summary.total} 项分工</span> : null}
        <span class="task-caret" aria-hidden="true">{expanded ? "▾" : "▸"}</span>
      </button>

      {expanded ? (
        <div class="agent-collab__body" id={`agent-collab-body-${taskId}`}>
          {err ? <div class="tp-err" role="alert">{err}</div> : null}
          {note ? <div class="agent-collab__notice" role="status" data-testid="subtask-note">{note}</div> : null}

          <MainAgent goal={goal} status={parentStatus} empty={!items?.length} />

          {items === null ? (
            <div class="agent-loading" role="status">正在读取分工与执行状态…</div>
          ) : items.length === 0 ? (
            <div class="agent-empty" data-testid="subtask-empty">
              <strong>当前由主 Agent 独立处理</strong>
              <p>拆分协作后，这里会显示每个子 Agent 的分工、进度和交付结果。</p>
            </div>
          ) : (
            <>
              <div class="agent-collab__summary">
                {collaborationSummary(items)}
              </div>
              <div class="agent-delegate" aria-hidden="true">
                <span>拆解任务 · 分派给子 Agent</span>
              </div>
              <div class="agent-batches">
                {batches.map(([batchId, records], batchIndex) => {
                  const readOnly = records.filter((rec) => rec.read_only).length;
                  return (
                    <section class="agent-batch" key={batchId} aria-label={`第 ${batchIndex + 1} 批并行分工`}>
                      <div class="agent-batch__header">
                        <div>
                          <span class="agent-batch__kicker">第 {batchIndex + 1} 批</span>
                          <h4>并行分工</h4>
                        </div>
                        <span>{records.length} 项子任务{readOnly ? ` · ${readOnly} 项只读` : ""}</span>
                      </div>
                      <div class={`agent-batch__grid ${records.length === 1 ? "is-single" : ""}`}>
                        {records.map((rec) => (
                          <div class="agent-branch" key={rec.subtask_id}>
                            <SubtaskCard
                              rec={rec}
                              busy={busyId === rec.subtask_id}
                              onAct={act}
                              collapsible={mobile}
                            />
                          </div>
                        ))}
                      </div>
                    </section>
                  );
                })}
              </div>
              <div class="agent-return">
                <span class="agent-return__line" aria-hidden="true" />
                <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true" focusable="false">
                  <path d="M10 16V4m0 0L5 9m5-5 5 5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
                <div>
                  <strong>结果返回主 Agent</strong>
                  <span>汇总各项交付，决定继续、补充分工或结束任务。</span>
                </div>
              </div>
            </>
          )}
        </div>
      ) : null}
    </section>
  );
}
