// TaskCard：面向任务使用者的渐进披露视图。
// 首层 = 目标 / 下一步 / 协作摘要 / 执行·检查·验收·合入；
// 展开 = 审批、Agent 协作、验收与产物；Run、账单和绑定信息继续下钻。
import { useState } from "preact/hooks";
import {
  cancelTask,
  fetchTaskBilling,
  fetchTaskWorktree,
  resumeTask,
  settleTaskWorktree,
  steerRun,
} from "./api.js";
import ApprovalPanel from "./ApprovalPanel.jsx";
import AcceptancePanel, { acceptanceChip } from "./AcceptancePanel.jsx";
import ConfirmCard from "./ConfirmCard.jsx";
import RunDetail from "./RunDetail.jsx";
import SubtaskPanel from "./SubtaskPanel.jsx";

const STATUS_ZH = {
  queued: "排队中",
  running: "运行中",
  "waiting-approval": "待确认",
  "waiting-steer": "待继续",
  blocked: "已暂停",
  done: "已完成",
  failed: "未完成",
  cancelled: "已取消",
};
const NEXT_ACTION = {
  queued: "已进入队列，等待执行资源",
  running: "主 Agent 正在推进，你可以查看分工或补充指令",
  "waiting-approval": "需要你确认一项操作，处理后任务才会继续",
  "waiting-steer": "任务已暂停，可以补充指令或继续执行",
  blocked: "执行已暂停，请查看原因后决定是否继续",
  done: "执行已完成，可以查看交付、验收与改动",
  failed: "任务未完成，请查看错误和可恢复项",
  cancelled: "任务已取消，历史记录与结果仍可查看",
};
const TERMINAL = ["done", "failed", "cancelled"];
const EXEC_ZH = {
  sandbox: "隔离执行",
  direct: "无隔离 · 直接在仓库工作",
  default: "默认工作区",
};
const MERGE_ZH = { none: "未合入", merged: "已合入", conflicted: "冲突", discarded: "已丢弃" };
const MERGE_CLS = { none: "pending", merged: "done", conflicted: "blocked", discarded: "cancelled" };
const VERIF_ZH = { passed: "通过", failed: "失败", not_run: "未运行", skipped: "跳过" };
const SEGMENTS = [
  ["committed", "已提交未合入"],
  ["staged", "已暂存"],
  ["unstaged", "未暂存"],
  ["untracked", "未跟踪"],
];

function money(total) {
  const cost = total?.llm_cost;
  const calls = total?.llm_calls;
  if (!cost && !calls) return "—";
  return `${calls ?? 0} 次调用 / ¥${(cost ?? 0).toFixed(4)}`;
}

function duration(task) {
  if (!task.started_at) return "—";
  const end = TERMINAL.includes(task.status) ? task.updated_at || task.started_at : Date.now() / 1000;
  let seconds = Math.max(0, Math.round(end - task.started_at));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  seconds %= 60;
  return hours ? `${hours}时${minutes}分` : minutes ? `${minutes}分${seconds}秒` : `${seconds}秒`;
}

function tokens(total) {
  const count = (total?.tokens_in ?? 0) + (total?.tokens_out ?? 0);
  if (!count) return "—";
  return count >= 1e6 ? `${(count / 1e6).toFixed(1)}M`
    : count >= 1e3 ? `${(count / 1e3).toFixed(1)}k` : String(count);
}

function stamp(timestamp) {
  if (!timestamp) return "—";
  const date = new Date(timestamp * 1000);
  const pad = (number) => String(number).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

const shortSha = (sha) => (sha ? String(sha).slice(0, 10) : "");
const fmtTime = (value) => (typeof value === "number" ? stamp(value) : value || "—");
const baseName = (path) => {
  if (!path) return "Facta 当前项目";
  const parts = String(path).replace(/\/$/, "").split("/");
  return parts[parts.length - 1] || path;
};

function fileChunks(text) {
  const chunks = [];
  for (const line of text.split("\n")) {
    if (line.startsWith("diff --git ")) {
      chunks.push({ name: line.split(" b/").pop(), lines: [line] });
    } else if (chunks.length) {
      chunks[chunks.length - 1].lines.push(line);
    } else {
      chunks.push({ name: null, lines: [line] });
    }
  }
  return chunks;
}

function DiffView({ wt }) {
  if (!wt.segments) return <pre class="tp-changes">{wt.changes || "（无改动）"}</pre>;
  return (
    <div data-testid="task-diff">
      {wt.baseline_inferred ? <div class="tp-warn">基线为推断值</div> : null}
      {SEGMENTS.map(([key, label]) => {
        const text = wt.segments[key] || "";
        if (!text) return <div class="detail-muted muted">{label}：（无）</div>;
        return (
          <details key={key} open>
            <summary class="detail-muted">{label}</summary>
            {fileChunks(text).map((chunk, index) =>
              chunk.name ? (
                <details key={index}>
                  <summary class="tp-chip">{chunk.name}</summary>
                  <pre class="tp-changes">{chunk.lines.join("\n")}</pre>
                </details>
              ) : (
                <pre class="tp-changes" key={index}>{chunk.lines.join("\n")}</pre>
              ))}
          </details>
        );
      })}
    </div>
  );
}

function CollaborationGlyph() {
  return (
    <svg viewBox="0 0 24 24" width="21" height="21" aria-hidden="true" focusable="false">
      <circle cx="12" cy="5" r="2.5" fill="none" stroke="currentColor" stroke-width="1.6" />
      <circle cx="5" cy="18" r="2.5" fill="none" stroke="currentColor" stroke-width="1.6" />
      <circle cx="19" cy="18" r="2.5" fill="none" stroke="currentColor" stroke-width="1.6" />
      <path d="M12 8v3M6.8 15.8 10 12h4l3.2 3.8" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
    </svg>
  );
}

function CollaborationSummary({ summary, open, onOpen }) {
  if (summary === null) {
    return (
      <div class="task-collab-summary is-unavailable" data-testid="task-collab-summary">
        <CollaborationGlyph />
        <div><strong>协作摘要暂不可用</strong><span>任务本身不受影响，展开后仍可读取详细状态。</span></div>
      </div>
    );
  }
  if (!summary.total) {
    return (
      <div class="task-collab-summary" data-testid="task-collab-summary" data-total="0">
        <CollaborationGlyph />
        <div><strong>主 Agent 独立处理</strong><span>当前没有并行子任务，发生拆分后会在这里显示分工。</span></div>
        {!open ? <button onClick={onOpen}>查看任务<span aria-hidden="true">→</span></button> : null}
      </div>
    );
  }
  return (
    <div class="task-collab-summary has-subtasks" data-testid="task-collab-summary" data-total={summary.total}>
      <CollaborationGlyph />
      <div class="task-collab-summary__lead">
        <strong>{summary.total} 项 Agent 分工</strong>
        <span>{summary.batches || 1} 批协作 · 结果由主 Agent 统一汇总</span>
      </div>
      <div class="task-collab-summary__counts">
        {summary.completed ? <span class="is-done">{summary.completed} 完成</span> : null}
        {summary.running ? <span class="is-running">{summary.running} 执行中</span> : null}
        {summary.queued ? <span>{summary.queued} 等待</span> : null}
        {summary.attention ? <span class="is-attention">{summary.attention} 待处理</span> : null}
        {!summary.completed && !summary.running && !summary.queued && !summary.attention && summary.cancelled ? (
          <span>{summary.cancelled} 已取消</span>
        ) : null}
      </div>
      {!open ? <button onClick={onOpen}>查看协作<span aria-hidden="true">→</span></button> : null}
    </div>
  );
}

export default function TaskCard({ task, runs, subtaskSummary = null, onChanged }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [steerText, setSteerText] = useState("");
  const [billing, setBilling] = useState(null);
  const [openRun, setOpenRun] = useState(null);
  const [wt, setWt] = useState(null);
  const [settleR, setSettleR] = useState(null);
  const [stale, setStale] = useState(false);
  const [checksOpen, setChecksOpen] = useState(false);

  const lastRunId = task.run_ids?.[task.run_ids.length - 1] || null;
  const steerable = ["running", "waiting-steer"].includes(task.status) && lastRunId;
  const resumable = ["waiting-steer", "blocked"].includes(task.status);
  const needsAction = ["waiting-approval", "waiting-steer", "blocked", "failed"].includes(task.status);

  const act = async (fn) => {
    setBusy(true);
    setErr(null);
    try {
      await fn();
      onChanged?.();
    } catch (error) {
      setErr(error.message);
    } finally {
      setBusy(false);
    }
  };
  const showBilling = () => act(async () => {
    setBilling(billing ? null : await fetchTaskBilling(task.task_id));
  });
  const loadWt = () => act(async () => {
    if (wt !== null) {
      setWt(null);
      return;
    }
    setWt(await fetchTaskWorktree(task.task_id));
  });
  const recheck = () => act(async () => {
    setStale(false);
    setSettleR(null);
    setWt(await fetchTaskWorktree(task.task_id));
  });
  const settleWt = (action) => act(async () => {
    try {
      const result = await settleTaskWorktree(task.task_id, action, wt?.candidate || task.candidate);
      setSettleR(result);
      setStale(false);
      setWt(null);
    } catch (error) {
      if (/重新核验|重新生成预览|确认版本/.test(error.message) || (error.status === 409 && /失效/.test(error.message))) {
        setStale(true);
        setSettleR(null);
        setWt(await fetchTaskWorktree(task.task_id));
        return;
      }
      throw error;
    }
  });

  const verifs = Array.isArray(task.verifications) ? task.verifications : [];
  const passed = verifs.filter((item) => item.result === "passed").length;
  const failed = verifs.filter((item) => item.result === "failed").length;
  const notRun = verifs.length - passed - failed;
  const mergeStatus = task.merge_status || "none";
  const mergeLabel = mergeStatus === "merged"
    ? `已合入${task.merge_commit ? ` ${shortSha(task.merge_commit)}` : ""}`
    : MERGE_ZH[mergeStatus] || mergeStatus;
  const cleanupFailed = (settleR?.status === "merged" && settleR?.cleared === false)
    || /清理失败/.test(`${task.disposition?.status ?? ""}${task.disposition?.detail ?? ""}`);
  const acceptance = acceptanceChip(task);
  const bound = task.repo_root || task.target_branch || task.baseline || task.worktree_branch || task.worktree;
  const execMode = task.exec_mode
    || (task.worktree ? "sandbox" : task.repo_root || task.skill ? "direct" : "default");
  const myRuns = (runs || []).filter((run) => task.run_ids?.includes(run.run_id));
  const primaryLabel = task.status === "waiting-approval" ? "处理确认"
    : task.status === "done" ? "查看交付"
      : task.status === "failed" ? "查看问题"
        : task.status === "running" ? "查看进展" : "查看详情";

  return (
    <article class={`task-item ${needsAction ? "needs-action" : ""}`} data-testid="task-card" data-status={task.status}>
      <button
        type="button"
        class="task-head task-head-button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span class={`task-badge ${task.status}`}>{STATUS_ZH[task.status] || task.status}</span>
        <span class="task-heading">
          <span class="task-title">{task.goal}</span>
          <span class="task-next">{NEXT_ACTION[task.status] || "打开任务查看当前状态"}</span>
        </span>
        {task.status === "waiting-approval" || task.fuse_fired ? (
          <span class="task-head-alerts">
            {task.status === "waiting-approval" ? (
              <span class="task-badge tp-alert" data-testid="pending-badge">待你处理</span>
            ) : null}
            {task.fuse_fired ? <span class="task-badge failed">保险丝已熔断</span> : null}
          </span>
        ) : null}
        <span class="task-caret" aria-hidden="true">{open ? "▾" : "▸"}</span>
      </button>

      <div class="task-context">
        <span title={task.repo_root || "Facta 当前项目"}>{baseName(task.repo_root)}</span>
        <i aria-hidden="true" />
        <span>{task.skill ? `技能 ${task.skill}` : "主 Agent"}</span>
        <i aria-hidden="true" />
        <span>{EXEC_ZH[execMode] || execMode}</span>
        {task.worktree ? (
          <span class="task-context__sandbox" data-testid="sandbox-chip">
            {TERMINAL.includes(task.status) ? "改动待收口" : "隔离执行中"}
          </span>
        ) : null}
      </div>

      <CollaborationSummary summary={subtaskSummary} open={open} onOpen={() => setOpen(true)} />

      <div class="task-state-grid" data-testid="task-tri">
        <div class="task-state">
          <span>执行状态</span>
          <strong class={`is-${task.status}`}>{STATUS_ZH[task.status] || task.status}</strong>
        </div>
        <div class="task-state" data-testid="tri-checks">
          <span>检查结果</span>
          <strong>{verifs.length ? `${passed} 通过 · ${failed} 失败 · ${notRun} 未运行` : "无检查记录"}</strong>
          {verifs.length ? (
            <button disabled={busy} onClick={() => setChecksOpen(!checksOpen)}>
              {checksOpen ? "收起" : "明细"}
            </button>
          ) : null}
        </div>
        <div class="task-state" data-testid="tri-acceptance">
          <span>验收结果</span>
          <strong class={`is-${accClass(acceptance.cls)}`}>{acceptance.label}</strong>
        </div>
        <div class="task-state" data-testid="tri-merge">
          <span>改动合入</span>
          <strong class={`is-${accClass(MERGE_CLS[mergeStatus])}`}>{mergeLabel}</strong>
          {cleanupFailed ? <small>清理失败</small> : null}
        </div>
      </div>

      {checksOpen ? (
        <div class="tp-billing task-checks" data-testid="tri-checks-detail">
          {verifs.map((item, index) => (
            <div class="tp-billing-row" key={index}>
              <span class={`task-badge ${item.result === "passed" ? "done" : item.result === "failed" ? "failed" : "pending"}`}>
                {VERIF_ZH[item.result] || item.result || "未运行"}
              </span>
              <span>{item.name || "（未命名检查）"}</span>
              {item.candidate ? <span class="muted">候选 {shortSha(item.candidate)}</span> : null}
              <span class="muted">{fmtTime(item.time)}</span>
            </div>
          ))}
        </div>
      ) : null}
      {task.blocked_reason ? <div class="tp-blocked task-blocked">暂停原因：{task.blocked_reason}</div> : null}

      <div class="task-actions-main">
        {resumable ? (
          <button class="tp-btn tp-btn-primary" disabled={busy} onClick={() => act(() => resumeTask(task.task_id))}>
            继续任务
          </button>
        ) : (
          <button class="tp-btn tp-btn-primary" onClick={() => setOpen(!open)}>
            {open ? "收起详情" : primaryLabel}
          </button>
        )}
        {resumable ? <button class="tp-btn" onClick={() => setOpen(!open)}>{open ? "收起详情" : "查看详情"}</button> : null}
        {!TERMINAL.includes(task.status) ? (
          <button
            class="tp-btn task-stop-button"
            disabled={busy}
            title={["running", "waiting-approval", "waiting-steer"].includes(task.status)
              ? "协作式打断：当前步收尾后才停；若正在写文件，可能留下半写状态" : undefined}
            onClick={() => act(() => cancelTask(task.task_id))}
          >
            {["running", "waiting-approval", "waiting-steer"].includes(task.status) ? "打断" : "取消任务"}
          </button>
        ) : null}
        <span class="task-updated">更新于 {stamp(task.updated_at)}</span>
      </div>
      {err ? <div class="tp-err" role="alert">{err}</div> : null}

      {open ? (
        <div class="tp-detail task-detail">
          {steerable ? (
            <section class="task-steer-panel">
              <div><strong>给主 Agent 补充指令</strong><span>新指令会在下一次模型调用前生效。</span></div>
              <div class="task-steer-panel__controls">
                <input
                  class="tp-steer"
                  placeholder="例如：优先检查恢复回执是否落盘"
                  value={steerText}
                  onInput={(event) => setSteerText(event.target.value)}
                />
                <button class="tp-btn" disabled={busy || !steerText.trim()} onClick={() => act(() => steerRun(lastRunId, steerText))}>
                  发送指令
                </button>
              </div>
            </section>
          ) : null}

          <ApprovalPanel taskId={task.task_id} updatedAt={task.updated_at} onDecided={onChanged} hideEmpty />
          {task.status === "waiting-approval" && lastRunId ? (
            <ConfirmCard runId={lastRunId} onDecided={onChanged} />
          ) : null}

          <SubtaskPanel
            taskId={task.task_id}
            goal={task.goal}
            parentStatus={task.status}
            updatedAt={`${task.updated_at}-${subtaskSummary?.updated_at || 0}`}
            onChanged={onChanged}
          />

          <details class="task-detail-section" open={acceptance.cls === "failed"}>
            <summary>
              <span><strong>验收与产物</strong><small>检查交付依据、沙箱改动与合入状态</small></span>
              <span class={`task-badge ${acceptance.cls}`}>{acceptance.label}</span>
            </summary>
            <div class="task-detail-section__body">
              <AcceptancePanel task={task} />
              {task.worktree ? (
                <div class="tp-billing" data-testid="task-sandbox">
                  <div class="detail-muted">沙箱改动尚未进入主工作区，确认预览后再合入。</div>
                  <div class="tp-actions">
                    <button class="tp-btn" disabled={busy} onClick={loadWt}>{wt === null ? "查看改动" : "收起改动"}</button>
                    {stale ? (
                      <>
                        <button class="tp-btn" disabled>产物已变化，请重新核验</button>
                        <button class="tp-btn" disabled={busy} onClick={recheck}>重新核验</button>
                      </>
                    ) : (
                      <button class="tp-btn" disabled={busy} onClick={() => settleWt("merge")}>
                        {settleR?.status === "conflict" ? "重试合入" : "合并入库"}
                      </button>
                    )}
                    <button class="tp-btn tp-btn-danger" disabled={busy} onClick={() => settleWt("discard")}>丢弃改动</button>
                  </div>
                  {wt !== null ? <DiffView wt={wt} /> : null}
                </div>
              ) : <p class="task-section-empty">本任务没有独立沙箱产物。</p>}
              {settleR || cleanupFailed ? (
                <div class="detail-muted">
                  沙箱收口：{settleR?.result || "清理失败"}{settleR?.detail ? `（${settleR.detail}）` : ""}
                  {settleR?.status === "conflict" ? " · 冲突可重试，候选已保留" : ""}
                  {cleanupFailed ? <button class="tp-btn" onClick={() => settleWt("merge")}>重试清理</button> : null}
                </div>
              ) : null}
            </div>
          </details>

          <details class="task-detail-section">
            <summary>
              <span><strong>运行记录</strong><small>查看主 Agent 的 Run、计划与过程事件</small></span>
              <span>{myRuns.length} 条</span>
            </summary>
            <div class="task-detail-section__body">
              {myRuns.length === 0 ? <p class="task-section-empty">尚无 Run，任务可能在排队，或创建于旧服务进程。</p> : null}
              {myRuns.map((run) => (
                <div class="tp-run" key={run.run_id}>
                  <button class="task-run-head" onClick={() => setOpenRun(openRun === run.run_id ? null : run.run_id)}>
                    <span class={`task-badge ${run.status}`}>{run.status}</span>
                    <span class="task-title">{run.title || "(无标题)"}</span>
                    <span class="task-caret">{openRun === run.run_id ? "▾" : "▸"}</span>
                  </button>
                  <div class="task-preview">{run.preview || "（无交付摘要）"}</div>
                  {openRun === run.run_id ? <RunDetail runId={run.run_id} /> : null}
                </div>
              ))}
            </div>
          </details>

          <details class="task-detail-section">
            <summary>
              <span><strong>技术详情与用量</strong><small>工作区、授权、Token、账单和任务标识</small></span>
              <span>{tokens(task.billing?.totals)} Token</span>
            </summary>
            <div class="task-detail-section__body task-technical">
              <div class="task-technical__grid">
                <div><span>任务 ID</span><code>{task.task_id}</code></div>
                <div><span>执行方式</span><strong>{EXEC_ZH[execMode] || execMode}</strong></div>
                <div><span>历时</span><strong>{duration(task)}</strong></div>
                <div><span>续跑 / Run</span><strong>{task.continuations} 次 / {task.run_ids?.length ?? 0} 条</strong></div>
                <div><span>Token</span><strong>{tokens(task.billing?.totals)}</strong></div>
                <div><span>账单</span><strong>{money(task.billing?.totals)}</strong></div>
              </div>
              <div class="task-binding" data-testid="task-binding">
                <strong>工作区与授权</strong>
                {task.skill ? <span>技能：{task.skill} · {task.authorization === "write" ? "write（可写）" : "readonly（只读）"}</span> : <span>主 Agent（全工具池）</span>}
                {task.authorized_write ? <span>本任务写操作已授权</span> : null}
                {bound ? (
                  <>
                    {task.repo_root ? <span title={task.repo_root}>项目：{task.repo_root}</span> : null}
                    {task.worktree ? <span title={task.worktree}>沙箱：{task.worktree}</span> : null}
                    {task.target_branch ? <span>目标分支：{task.target_branch}</span> : null}
                    {task.baseline ? <span>基线：{shortSha(task.baseline)}</span> : null}
                    {task.worktree_branch ? <span>工作分支：{task.worktree_branch}</span> : null}
                  </>
                ) : <span>未绑定项目（存量任务）</span>}
              </div>
              <div class="tp-actions">
                <button class="tp-btn" disabled={busy} onClick={showBilling}>{billing ? "收起账单明细" : "查看账单明细"}</button>
              </div>
              {billing ? (
                <div class="tp-billing">
                  <div class="detail-muted">合计：{money(billing.totals)}{billing.approx_runs?.length ? `（${billing.approx_runs.length} 条 Run 为并发近似值）` : ""}</div>
                  {billing.runs?.map((run) => <div class="tp-billing-row" key={run.run_id}><code>{run.run_id.slice(0, 8)}</code>{money(run.usage)}</div>)}
                </div>
              ) : null}
            </div>
          </details>
        </div>
      ) : null}
    </article>
  );
}

function accClass(value) {
  return value || "pending";
}
