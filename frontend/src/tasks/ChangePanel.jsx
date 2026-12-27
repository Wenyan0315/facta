// 变更面板（P0-06）：把 diff 从「验收与产物」折叠区提升为详情主内容。
//
// 数据仍来自 `GET /api/tasks/{id}/worktree` 与 Task 既有字段；不新增接口，
// 也不推断「无改动」——没有 diff 数据时如实说明缺什么，合入／丢弃与 diff
// 同处一块，候选警示（基线推断／预览失效／归属冲突）不藏到别处。
// 收口语义全部由服务端决定（候选 409、幂等处置、清理独立重试），前端只转述。
import { useState } from "preact/hooks";
import { fetchTaskWorktree, settleTaskWorktree } from "./api.js";

const SEGMENTS = [
  ["committed", "已提交未合入"],
  ["staged", "已暂存"],
  ["unstaged", "未暂存"],
  ["untracked", "未跟踪"],
];
const MERGE_ZH = { none: "未合入", merged: "已合入", conflicted: "冲突", discarded: "已丢弃" };
const MERGE_CLS = { none: "pending", merged: "done", conflicted: "blocked", discarded: "cancelled" };

const sha = (value) => (value ? String(value).slice(0, 10) : "");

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

export function DiffView({ wt }) {
  if (!wt.segments) return <pre class="tp-changes">{wt.changes || "（无改动）"}</pre>;
  return (
    <div data-testid="task-diff">
      {wt.baseline_inferred ? <div class="tp-warn" data-testid="diff-baseline-inferred">基线为推断值</div> : null}
      {SEGMENTS.map(([key, label]) => {
        const text = wt.segments[key] || "";
        if (!text) return <div class="detail-muted muted" key={key}>{label}：（无）</div>;
        return (
          <details key={key} open>
            <summary class="detail-muted">{label}</summary>
            {fileChunks(text).map((chunk, index) =>
              chunk.name ? (
                <details key={index} data-testid="diff-file">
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

export default function ChangePanel({ task, canSettle, readonly, onChanged }) {
  const [wt, setWt] = useState(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [settleR, setSettleR] = useState(null);
  const [stale, setStale] = useState(false);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");

  const mergeStatus = task.merge_status || "none";
  const mergeLabel = mergeStatus === "merged"
    ? `已合入${task.merge_commit ? ` ${sha(task.merge_commit)}` : ""}`
    : MERGE_ZH[mergeStatus] || mergeStatus;
  // 清理失败可能来自本次收口或上次处置；两处都只读服务端原文，不在前端推断。
  const cleanupFailed = /清理失败/.test(`${task.disposition?.status ?? ""}${task.disposition?.detail ?? ""}`)
    || (settleR?.status === "merged" && settleR?.cleared === false);
  const canRebind = Boolean(
    wt?.recovery?.includes("rebind")
    || settleR?.status === "conflict"
    || /归属冲突/.test(`${task.blocked_reason || ""}${actionError || ""}`),
  );
  const dispositionStatus = task.disposition?.status || "";
  const merged = mergeStatus === "merged" || dispositionStatus === "merged";
  const discarded = mergeStatus === "discarded" || dispositionStatus === "discarded";
  const settled = merged || discarded || dispositionStatus === "empty";
  // 丢弃是不可恢复动作：单击只展开行内确认，确认后才调用收口接口（外评 1223 B4）。
  const [confirmingDiscard, setConfirmingDiscard] = useState(false);

  async function load() {
    if (loading) return;
    setLoading(true);
    setLoadError("");
    try {
      setWt(await fetchTaskWorktree(task.task_id));
    } catch (error) {
      setLoadError(error.message);
    } finally {
      setLoading(false);
    }
  }

  async function run(fn) {
    if (busy) return;
    setBusy(true);
    setActionError("");
    try {
      await fn();
    } catch (error) {
      setActionError(error.message);
      if (error.status === 409) onChanged?.();
    } finally {
      setBusy(false);
    }
  }

  const toggleDiff = () => {
    if (wt !== null) {
      setWt(null);
      setLoadError("");
      return;
    }
    run(load);
  };
  const recheck = () => run(async () => {
    setStale(false);
    setSettleR(null);
    await load();
  });
  const settle = (action) => run(async () => {
    try {
      const result = await settleTaskWorktree(
        task.task_id, action, wt?.candidate || task.candidate);
      setSettleR(result);
      setStale(false);
      setWt(null);
      setConfirmingDiscard(false);
      onChanged?.();
    } catch (error) {
      if (/重新核验|重新生成预览|确认版本/.test(error.message)
        || (error.status === 409 && /失效/.test(error.message))) {
        setStale(true);
        setSettleR(null);
        await load();
        return;
      }
      throw error;
    }
  });

  function emptyCopy() {
    if (readonly) {
      return (
        <p class="task-panel__empty" data-testid="change-readonly">
          只读任务不会修改仓库文件。<a href="/?compose=task">去发起一次可写任务</a>
        </p>
      );
    }
    if (settled) {
      // 已收口先说清「改动去哪了」，再单独说「还有没有遗留」——两件事不能合成
      // 「无沙箱改动」一句：那既可读成「没有改动」，也可读成「没有未处理改动」。
      const summary = merged
        ? `改动已合入${task.merge_commit ? ` ${sha(task.merge_commit)}` : ""}。`
        : discarded ? "改动已丢弃。" : "沙箱里没有产生改动。";
      return (
        <div class="task-panel__empty" data-testid="change-settled">
          <p data-testid="change-settled-summary">{summary}</p>
          {merged || discarded ? (
            <p data-testid="change-settled-leftover">沙箱已清理，没有遗留待合内容。</p>
          ) : null}
        </div>
      );
    }
    if (["queued", "running"].includes(task.status)) {
      // 还没开工：没有 worktree 是正常中间态，不写成「无法判断」。
      return (
        <p class="task-panel__empty" data-testid="change-not-started">
          任务还没开工，还没有可核对的改动。
        </p>
      );
    }
    if (!task.repo_root) {
      // 默认工作区任务（ADR 127）：没有可核对的 diff 是机制事实，说清是什么、
      // 下一步怎么拿到可核对的东西——旧文案「暂时无法判断变更状态」两头都不答。
      return (
        <p class="task-panel__empty" data-testid="change-default-workspace">
          本任务在 Facta 默认工作区执行（未绑定项目）：没有可核对的隔离工作树，
          改动无法与基线比对。要看可核对的 diff，请先登记项目或填写仓库路径再发起任务。
        </p>
      );
    }
    // 已绑项目：沙箱收口后没有遗留改动（不是「无法判断」，也不是「没有改动」）。
    return (
      <p class="task-panel__empty" data-testid="change-no-worktree">
        任务结束后沙箱已清理：没有留下改动，也没有可核对或合入的内容。
      </p>
    );
  }

  return (
    <section class="task-panel task-changes" id="task-changes" data-testid="task-changes"
      aria-labelledby="task-changes-title">
      <header class="task-panel__head">
        <div>
          <strong id="task-changes-title">文件变更</strong>
          <small>合并会按预览时的候选版本核验；产物一变就要重新核验。</small>
        </div>
        {mergeStatus !== "none" ? (
          <span class={`task-badge ${MERGE_CLS[mergeStatus] || "pending"}`}>{mergeLabel}</span>
        ) : task.worktree ? (
          <span class="task-badge pending">{canSettle ? "待收口" : "隔离工作区"}</span>
        ) : null}
      </header>
      <div class="task-panel__body">
        {!task.worktree ? emptyCopy() : (
          <>
            {busy && !loading ? <p class="detail-muted" role="status">正在处理…</p> : null}
            {canRebind ? (
              <div class="tp-actions">
                <button class="tp-btn" disabled={busy} onClick={() => settle("rebind")}>按现场重新绑定</button>
              </div>
            ) : null}
            {stale ? (
              <div class="tp-warn" data-testid="change-stale" role="status">
                产物已变化，请重新核验
                <button class="tp-btn tp-btn-mini" disabled={busy} onClick={recheck}>重新核验</button>
              </div>
            ) : null}
            <div class="tp-actions">
              <button class="tp-btn" disabled={busy || loading} onClick={toggleDiff}>
                {wt === null ? "查看文件变更" : "收起 diff"}
              </button>
              {stale ? (
                <button class="tp-btn" disabled>产物已变化，请重新核验</button>
              ) : (
                <button class="tp-btn tp-btn-primary" disabled={busy || !canSettle || wt === null}
                  title={wt === null ? "先查看文件变更，再决定合入。" : undefined}
                  onClick={() => settle("merge")}>
                  {settleR?.status === "conflict" ? "重试合入" : "合并入库"}
                </button>
              )}
              {!confirmingDiscard ? (
                <button class="tp-btn tp-btn-danger" disabled={busy || !canSettle}
                  onClick={() => setConfirmingDiscard(true)}>丢弃改动</button>
              ) : null}
              {cleanupFailed ? (
                <button class="tp-btn" disabled={busy} onClick={() => settle("merge")}>重试清理</button>
              ) : null}
            </div>
            {confirmingDiscard ? (
              <div class="tp-confirm-row" data-testid="discard-confirm">
                <div class="tp-warn">丢弃后沙箱改动不可恢复，确认丢弃？</div>
                <div class="tp-actions">
                  <button class="tp-btn" disabled={busy} onClick={() => setConfirmingDiscard(false)}>
                    算了
                  </button>
                  <button class="tp-btn tp-btn-danger" disabled={busy}
                    onClick={() => settle("discard")}>
                    {busy ? "丢弃中…" : "确认丢弃"}
                  </button>
                </div>
              </div>
            ) : null}
            {!canSettle ? (
              <p class="detail-muted">任务停止后可核对和收口沙箱改动。</p>
            ) : wt === null && !loading ? (
              <p class="detail-muted" data-testid="change-unloaded">还没有加载文件变更。</p>
            ) : null}
            {loading ? (
              <p class="detail-muted" role="status" data-testid="change-loading">正在读取文件变更…</p>
            ) : loadError ? (
              <div class="tp-err" role="alert" data-testid="change-load-error">
                变更预览读取失败：{String(loadError).replace(/[。.]$/, "")}。
                <button class="tp-btn" disabled={loading} onClick={() => run(load)}>重试</button>
              </div>
            ) : wt !== null ? (
              wt.state && wt.state !== "ok" ? (
                <p class="tp-warn" data-testid="change-state-warning">{wt.changes}</p>
              ) : (
                <DiffView wt={wt} />
              )
            ) : null}
            {settleR || cleanupFailed ? (
              <p class="detail-muted" data-testid="change-settle-result">
                沙箱收口：{settleR?.result || task.disposition?.detail || "清理失败"}
                {settleR?.status === "conflict" ? " · 冲突：候选已保留，可重试合入" : ""}
              </p>
            ) : null}
            {actionError ? <p class="tp-err" role="alert">{actionError}</p> : null}
          </>
        )}
      </div>
    </section>
  );
}
