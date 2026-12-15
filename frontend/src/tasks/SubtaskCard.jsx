// SubtaskCard：一张子任务卡（PRD prd-task-detail-workbench 一期）。
//
// 改造前是「Agent 协作」折叠面板；改造后子任务在左栏流水里是一条步骤，点开
// 在「对话」页签回看这张卡——分工、结果、失败原因、技术详情与继续/重试入口
// 都跟着卡走，不再整块重复铺在详情页上。
// 操作契约不变：resume/retry 携带 expected_attempt（CAS）+ operation_id（幂等键）。
import { resumeSubtask, retrySubtask } from "./api.js";

const STATUS_ZH = {
  queued: "等待开始",
  running: "正在执行",
  completed: "已完成",
  failed: "需要重试",
  interrupted: "可继续",
  cancelled: "已取消",
};
export const SUBTASK_ZH = STATUS_ZH;
const STATUS_CLS = {
  queued: "pending",
  running: "running",
  completed: "done",
  failed: "failed",
  interrupted: "blocked",
  cancelled: "cancelled",
};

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

function subtaskActionFor(rec) {
  if (recoveryPending(rec)) return null;
  if (rec.status === "interrupted") return "resume";
  if (rec.status === "failed") return "retry";
  return null;
}

// 子任务操作（工作台里唯一的写路径，与列表页共用）：成功与否都由调用方
// 重新拉取分工真值，不在这里乐观改状态。
export async function sendSubtaskAction(taskId, rec, kind) {
  const send = kind === "resume" ? resumeSubtask : retrySubtask;
  return send(taskId, rec.subtask_id, rec.attempt, newOperationId());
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

export default function SubtaskCard({ rec, busy, onAct }) {
  const action = subtaskActionFor(rec);
  const pending = recoveryPending(rec);
  const error = rec.error?.message || rec.error?.code || "执行失败，但没有返回错误详情。";

  return (
    <article class="agent-card" data-testid="subtask-card" data-status={rec.status}>
      <div class="agent-card__head">
        <div class="agent-card__identity">
          <span class="agent-card__number">{String(rec.ordinal ?? "—").padStart(2, "0")}</span>
          <span>子 Agent #{rec.ordinal ?? "—"}</span>
        </div>
        <span class={`task-badge ${STATUS_CLS[rec.status] || "pending"}`}>
          {STATUS_ZH[rec.status] || rec.status || "未知状态"}
        </span>
      </div>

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
    </article>
  );
}
