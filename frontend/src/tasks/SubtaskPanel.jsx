// SubtaskPanel（R5 PR4a）：任务详情内的 Durable 子任务卡片列表。
//
// 数据源 `GET /api/tasks/{id}/subtasks`（SubtaskRecord 全字段，服务端已按 ordinal
// 排序）；操作 resume/retry 带 `expected_attempt`（CAS）+ `operation_id`（幂等键）。
// 契约（p1-spec-durable-ui-evidence §1）：
// - 只按后端状态决定可用操作；queued/running 不给按钮，completed/cancelled 终态；
// - `recovery_operation_id` 非空 = 「恢复已排队」，**不得显示成「已恢复」**；
//   只有新 attempt 的 active_run_id 出现且状态 running 才算恢复完成，由列表刷新体现；
// - 409/422 = 状态已变：刷新列表后就地报错，不自动重发（避免用户无感重复执行）；
// - 字段缺失显示「—」，不猜测、不沿用上一任务的值。
import { useEffect, useState } from "preact/hooks";
import { fetchSubtasks, resumeSubtask, retrySubtask } from "./api.js";

const STATUS_ZH = {
  queued: "排队中",
  running: "运行中",
  completed: "完成",
  failed: "失败",
  interrupted: "已中断",
  cancelled: "已取消",
};
// 徽标配色沿用 task-badge 既有变体（不新造色）
const STATUS_CLS = {
  queued: "pending",
  running: "running",
  completed: "done",
  failed: "failed",
  interrupted: "blocked",
  cancelled: "cancelled",
};

const shortId = (id) => (id ? String(id).slice(0, 8) : "");
const clip = (text, n = 60) => {
  const s = String(text || "");
  return s.length > n ? `${s.slice(0, n)}…` : s;
};

// 幂等键：同一次点击只发一个 operation；点击即新键（重复点击是两个不同操作，
// 后端 409 挡住第二个并让人看见状态已变）
function newOperationId() {
  const c = globalThis.crypto;
  if (c?.randomUUID) return c.randomUUID();
  return `op-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

// 可用操作（p1-spec-durable-ui-evidence §1.2）：恢复已排队时一律不给按钮
function actionFor(rec) {
  if (rec.recovery_operation_id) return null;
  if (rec.status === "interrupted") return "resume";
  if (rec.status === "failed") return "retry";
  return null;
}

function SubtaskCard({ rec, busy, onAct }) {
  const action = actionFor(rec);
  const runId = rec.active_run_id || rec.origin_run_id;
  const ownerLabel = rec.active_run_id ? "Run" : "原 Run";
  return (
    <div class="tp-billing" data-testid="subtask-card" data-status={rec.status}>
      <div class="tp-meta" style="align-items:center">
        <span class={`task-badge ${STATUS_CLS[rec.status] || "pending"}`}>
          {STATUS_ZH[rec.status] || rec.status}
        </span>
        <span class="tp-chip">#{rec.ordinal}</span>
        <span class="task-title" title={rec.task_text || ""}>{clip(rec.task_text)}</span>
        <span class="tp-chip">第 {rec.attempt} 次尝试</span>
        {rec.attempt > 1 ? <span class="task-badge tp-alert">新执行段</span> : null}
      </div>

      <div class="tp-meta">
        <span class="tp-chip" title={runId || ""}>
          {ownerLabel} {shortId(runId) || "—"}
        </span>
        <span class="tp-chip">
          轮次 {rec.rounds_used ?? 0}/{rec.max_rounds ?? "—"}
        </span>
        <span class="tp-chip">产物 {(rec.artifact_refs || []).length} 个</span>
        {rec.read_only ? <span class="tp-chip">只读</span> : null}
        {rec.recovery_operation_id ? (
          <span class="tp-chip tp-alert" data-testid="subtask-recovery-queued">
            恢复已排队（operation {shortId(rec.recovery_operation_id)}）
          </span>
        ) : null}
      </div>

      {/* 结果只在 completed 展示；空摘要如实说「无摘要」，不拿错误信息冒充结果 */}
      {rec.status === "completed" ? (
        <div class="detail-muted">{rec.result_summary || "无摘要"}</div>
      ) : null}
      {/* 错误只在 failed 展示；缺 error 就说缺，不编造原因 */}
      {rec.status === "failed" ? (
        <div class="tp-err" data-testid="subtask-error">
          {rec.error?.message || rec.error?.code || "失败（无错误详情）"}
        </div>
      ) : null}

      {action ? (
        <div class="tp-actions">
          <button
            class="tp-btn"
            disabled={busy}
            data-testid={`subtask-${action}`}
            onClick={() => onAct(rec, action)}
          >
            {action === "resume" ? "续跑（原 attempt）" : "重试（新 attempt）"}
          </button>
        </div>
      ) : null}
    </div>
  );
}

export default function SubtaskPanel({ taskId, updatedAt, onChanged }) {
  const [items, setItems] = useState(null);   // null = 加载中
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [note, setNote] = useState(null);

  const load = async () => {
    try {
      setItems(await fetchSubtasks(taskId));
      setErr(null);
    } catch (e) {
      setItems((v) => v ?? []);
      setErr(e.message);
    }
  };

  useEffect(() => {
    setNote(null);
    load();
  }, [taskId, updatedAt]);

  const act = async (rec, kind) => {
    setBusy(true);
    setErr(null);
    setNote(null);
    try {
      const send = kind === "resume" ? resumeSubtask : retrySubtask;
      await send(taskId, rec.subtask_id, rec.attempt, newOperationId());
      // 文案只到「已排队」为止：是否真的恢复由列表刷新后的状态说话
      setNote("恢复请求已排队，等待新 Run 消费（状态以列表为准）");
      await load();
      onChanged?.();
    } catch (e) {
      if (e.status === 409 || e.status === 422) await load();   // 状态已变：刷新，不重发
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div class="tp-billing" data-testid="subtask-panel">
      <div class="detail-muted">子任务（Durable fan-out · 状态/尝试/所属 Run）</div>
      {err ? <div class="tp-err">{err}</div> : null}
      {note ? <div class="tp-hint" data-testid="subtask-note">{note}</div> : null}
      {items === null ? (
        <p class="muted detail-muted">加载中…</p>
      ) : items.length === 0 ? (
        <p class="muted detail-muted" data-testid="subtask-empty">本任务没有子任务</p>
      ) : (
        items.map((rec) => (
          <SubtaskCard rec={rec} busy={busy} onAct={act} key={rec.subtask_id} />
        ))
      )}
    </div>
  );
}