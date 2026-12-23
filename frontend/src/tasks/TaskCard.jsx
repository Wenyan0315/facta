import { useState } from "preact/hooks";
import {
  archiveTask,
  cancelTask,
  fetchTaskBilling,
  restoreTask,
  resumeTask,
  steerRun,
} from "./api.js";
import { friendlyError } from "../errors.js";
import ApprovalPanel from "./ApprovalPanel.jsx";
import AcceptancePanel, { acceptanceChip, awaitingAcceptance } from "./AcceptancePanel.jsx";
import ChangePanel from "./ChangePanel.jsx";
import ChecksPanel from "./ChecksPanel.jsx";
import Markdown from "./Markdown.jsx";
import RunDetail from "./RunDetail.jsx";
import SubtaskPanel from "./SubtaskPanel.jsx";
import { doneStatusLabel, isVerifiedDone } from "./status.js";

const STATUS_ZH = {
  queued: "排队中",
  running: "执行中",
  "waiting-approval": "待你处理",
  "waiting-steer": "待补充",
  blocked: "需要你",
  done: "完成",
  failed: "执行中断",
  cancelled: "已取消",
};
const NEXT_ACTION = {
  queued: "已进入队列，等待执行资源",
  running: "Facta 正在推进任务",
  "waiting-approval": "需要你确认一项操作，处理后任务才会继续",
  "waiting-steer": "补充说明后继续，或按现有计划继续",
  blocked: "执行已暂停，请查看原因后决定是否继续",
  done: "查看交付物、检查与验收记录",
  failed: "任务未完成，可查看原因后继续处理，或新建任务",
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

const shortSha = (sha) => (sha ? String(sha).slice(0, 10) : "");
const baseName = (path) => {
  if (!path) return "Facta 当前项目";
  const parts = String(path).replace(/\/$/, "").split("/");
  return parts[parts.length - 1] || path;
};

export default function TaskCard({
  task, runs, detail, projectName, subtaskSummary = null, onChanged, onNotice,
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [steerText, setSteerText] = useState("");
  const [billing, setBilling] = useState(null);
  const [openRun, setOpenRun] = useState(null);
  // 调整方向 / 补充说明默认收起为一行（复审 §6.1）：用户主动展开才渲染输入区，
  // 避免每次打开详情都铺一块输入面板；默认焦点仍留在当前进展上。
  const [steerOpen, setSteerOpen] = useState(false);

  const taskHref = "/tasks?" + new URLSearchParams({
    task: task.task_id,
    ...(projectName && { project: projectName }),
  });
  const lastRunId = task.run_ids?.[task.run_ids.length - 1] || null;
  const myRuns = (runs || []).filter((run) => task.run_ids?.includes(run.run_id));
  const lastRun = myRuns.find((run) => run.run_id === lastRunId);
  const recentResult = myRuns.find((run) => run.preview);
  const cancelling = task.cancel_requested && !TERMINAL.includes(task.status);
  const steerable = task.status === "running" && lastRun?.status === "running" && !cancelling;
  // 合入是交付终点（PRD prd-task-block-resume-after-merge.md）：已合入任务不再
  // 提供继续入口，追加内容走新任务；验收确认入口不受影响。
  // failed 也可继续（评测 D2b 硬失败 H3）：模型自述没做成时任务按 failed 收口，
  // 若这里不给续跑，用户只剩「新建任务」一条路。
  const resumable = ["waiting-steer", "blocked", "failed"].includes(task.status)
    && task.merge_status !== "merged" && !cancelling;
  const stopAllowed = !TERMINAL.includes(task.status) && !cancelling;
  const waitingApproval = task.status === "waiting-approval" && !cancelling;
  const needsAction = ["waiting-approval", "waiting-steer", "blocked", "failed"].includes(task.status);

  const act = async (fn) => {
    if (busy) return;
    setBusy(true);
    setErr(null);
    try {
      await fn();
      onChanged?.();
    } catch (error) {
      setErr(error.message);
      if (error.status === 409) onChanged?.();
    } finally {
      setBusy(false);
    }
  };
  const showBilling = () => act(async () => {
    setBilling(billing ? null : await fetchTaskBilling(task.task_id));
  });
  // 归档/恢复（PRD prd-task-archive.md）：动作成功后卡片通常立刻离场，回执只能
  // 交给列表（onNotice）显示；失败也走同一处，列表视图没有详情区的红字位。
  const archive = () => act(async () => {
    try {
      await archiveTask(task.task_id);
      onNotice?.({ text: "已归档，可在「已归档」中恢复。" });
    } catch (error) {
      onNotice?.({ text: friendlyError(error, "归档失败"), error: true });
      throw error;
    }
  });
  const restore = () => act(async () => {
    try {
      await restoreTask(task.task_id);
      onNotice?.({ text: "已恢复。" });
    } catch (error) {
      onNotice?.({ text: friendlyError(error, "恢复失败"), error: true });
      throw error;
    }
  });
  const sendInstruction = (event) => {
    event.preventDefault();
    const text = steerText.trim();
    if (!text || (!resumable && !steerable)) return;
    act(async () => {
      if (resumable) await resumeTask(task.task_id, text);
      else await steerRun(lastRunId, text);
      setSteerText("");
    });
  };

  const mergeStatus = task.merge_status || "none";
  const mergeLabel = mergeStatus === "merged"
    ? `已合入${task.merge_commit ? ` ${shortSha(task.merge_commit)}` : ""}`
    : MERGE_ZH[mergeStatus] || mergeStatus;
  const cleanupFailed = /清理失败/.test(`${task.disposition?.status ?? ""}${task.disposition?.detail ?? ""}`);
  const canSettle = !["queued", "running", "waiting-approval"].includes(task.status) && !cancelling;
  const hasMergeState = mergeStatus !== "none" || cleanupFailed || (task.worktree && canSettle);
  const acceptance = acceptanceChip(task);
  const needsAcceptance = awaitingAcceptance(task);
  const hasRuns = myRuns.length > 0;
  // 状态网格只留「需要关注」的信号；检查与验收事实由交付主列的两个面板承担，
  // 这里不再重复一句话摘要（P0-06）。合入这类执行结果仍留一行摘要。
  const stateChips = [];
  const otherStates = [];
  if (needsAcceptance || acceptance.cls === "failed") {
    stateChips.push({
      key: "acceptance", label: "验收结果", value: acceptance.label,
      cls: accClass(acceptance.cls),
    });
  }
  if (hasMergeState) {
    if (cleanupFailed || mergeStatus === "conflicted" || mergeStatus === "failed") {
      stateChips.push({
        key: "merge", label: "改动合入", value: mergeLabel,
        cls: accClass(MERGE_CLS[mergeStatus]), extra: cleanupFailed ? "清理失败" : "",
      });
    } else {
      otherStates.push(`改动${mergeLabel}`);
    }
  }
  const bound = task.repo_root || task.target_branch || task.baseline || task.worktree_branch || task.worktree;
  const execMode = task.exec_mode
    || (task.worktree ? "sandbox"
      : task.skill ? (task.authorization === "write" ? "sandbox" : "direct")
      : task.repo_root ? "direct" : "default");
  // Coding 外壳（P0-05 第二批）：首屏回答「改哪个仓库、哪条分支、我能写吗」。
  // 主 Agent 任务不消费技能授权档（服务端恒报 readonly），不能标成只读。
  // ADR 126：可写技能 = 沙箱任务，改动在隔离工作树中进行——说明与行为一致
  // （外评 07：不能承诺「不保留沙箱副本」），可核对、合入或丢弃。
  // ADR 127：默认工作区任务（未绑定项目）补首写确认——批准一次后本任务免确认；
  // 它没有可核对的隔离工作树，说明里不再承诺「核对、合入或丢弃」（B5 实测：
  // 旧文案承诺了面板给不出的动作）。
  const defaultWorkspaceTask = !task.skill && !task.repo_root;
  const permission = !task.skill
    ? (defaultWorkspaceTask
      ? (task.authorized_write ? "可写 · 已授权" : "可写 · 首次批准后免确认")
      : "可写 · 逐次确认")
    : task.authorization === "write"
      ? (task.authorized_write ? "可写 · 已授权" : "可写 · 首次批准后免确认")
      : "只读";
  const permissionNote = permission === "只读"
    ? "只读任务不会修改仓库文件，只读取内容并给出方案与检查结果。"
    : task.skill
      ? (task.authorized_write
        ? "首次写操作已获批准，本任务后续写入不再逐次确认。改动在隔离工作树中进行，可在「文件变更」里核对、合入或丢弃。"
        : "首次写入前会向你确认；批准后本任务后续写入不再逐次确认。改动在隔离工作树中进行，可在「文件变更」里核对、合入或丢弃。")
      : defaultWorkspaceTask
        ? (task.authorized_write
          ? "首次写入已获批准，本任务后续写入不再逐次确认。未绑定项目时改的是 Facta 默认工作区，没有可核对的 diff。"
          : "首次写入前会向你确认一次；批准后本任务后续写入不再逐次确认。未绑定项目时改的是 Facta 默认工作区，没有可核对的 diff。")
        : task.authorized_write
          ? "本任务的写操作已获授权，后续写入不再逐次确认；改动仍可在「文件变更」里核对、合入或丢弃。"
          : "写入前会逐个操作向你确认；产生的改动可在「文件变更」里核对、合入或丢弃。";
  const primaryLabel = waitingApproval ? "去确认"
    : task.status === "done" ? "查看结果"
      : task.status === "failed" ? (resumable ? "继续处理" : "查看问题")
        : needsAcceptance ? "核对并确认"
          : resumable ? "继续处理"
          : task.status === "running" ? "查看进展" : "查看任务";
  // IR-20261201-16：「调整方向」折叠成一行后，提示区与主按钮相邻，服务端的
  // blocked_reason 与本次操作错误会并排成两条红字。合并成一处：blocked_reason
  // 来自服务端、带具体位置与归属信息，优先保留；操作错误只在它缺席时补位，
  // 两者内容不同才附在同一块的括号里，同一事实不重复说两遍。
  const redHint = (() => {
    const blocked = (task.blocked_reason || "").trim();
    const failure = (err || "").trim();
    if (!blocked) return failure;
    if (!failure || blocked.includes(failure) || failure.includes(blocked)) return blocked;
    return `${blocked}（本次操作：${failure}）`;
  })();
  // 唯一主行动只做页内跳转，落到既有区块；对应区块不存在时不渲染空链接。
  const primaryHref = waitingApproval ? "#task-pending"
    : needsAcceptance ? "#task-delivery"
      : task.status === "done" ? "#task-delivery"
        : task.status === "failed"
          // failed 先给续跑出口（右侧「文件变更」等区块照常展开）；没有
          // 继续区（已合入）时退回原因/运行记录。
          ? (resumable ? "#task-steer" : redHint ? "#task-red-hint" : hasRuns ? "#task-runs" : "")
          : resumable ? "#task-steer"
            : hasRuns ? "#task-runs" : "";
  const Heading = detail ? "div" : "a";
  const Title = detail ? "h1" : "span";
  const TitleWrap = detail ? "div" : "span";

  return (
    <article class={`task-item ${needsAction && !cancelling ? "needs-action" : ""}`} data-testid="task-card"
      data-task-id={task.task_id} data-status={task.status}>
      <Heading class={`task-head task-head-button${detail ? " task-detail-heading" : ""}`} href={detail ? undefined : taskHref}>
        <span class={`task-badge ${task.status === "done" ? (isVerifiedDone(task) ? "done" : "finished") : task.status}`}>
          {cancelling ? "正在取消" : task.status === "done" ? doneStatusLabel(task) : STATUS_ZH[task.status] || task.status}
        </span>
        <TitleWrap class="task-heading">
          <Title class="task-title">{task.goal}</Title>
          {detail ? <span class="task-next">{cancelling ? "正在等待执行停止" : needsAcceptance ? "这条任务需要带证据才算完成：核对结果后确认或标记未通过" : NEXT_ACTION[task.status] || "查看当前任务状态"}</span> : null}
        </TitleWrap>
        {!detail ? <span class="task-caret" aria-hidden="true">›</span> : null}
      </Heading>

      <div class="task-context">
        <span title={task.repo_root || "Facta 当前项目"}>{baseName(task.repo_root)}</span>
        {detail && task.target_branch ? (
          <>
            <i aria-hidden="true" />
            <span data-testid="task-context-branch">目标分支 {task.target_branch}</span>
          </>
        ) : null}
        {detail ? (
          <>
            <i aria-hidden="true" />
            <span>{EXEC_ZH[execMode] || execMode}</span>
            <i aria-hidden="true" />
            <span data-testid="task-context-permission">权限：{permission}</span>
          </>
        ) : null}
        {task.worktree && detail ? (
          <span class="task-context__sandbox" data-testid="sandbox-chip">
            {canSettle ? "改动待收口" : "隔离工作区"}
          </span>
        ) : null}
        {subtaskSummary?.total ? (
          <span class="task-context__subtasks">
            {detail ? `${subtaskSummary.total} 项分工` : `${subtaskSummary.completed}/${subtaskSummary.total} 项分工`}
          </span>
        ) : null}
      </div>

      {detail ? (
        <p class="task-permission" data-testid="task-permission-note">
          {permissionNote}
          {permission === "只读" ? <a href="/?compose=task">去发起一次可写任务</a> : null}
        </p>
      ) : null}

      {detail ? (
        <>
          {stateChips.length ? (
            <div class="task-state-grid" data-testid="task-tri">
              {stateChips.map((chip) => (
                <div class="task-state" data-testid={`tri-${chip.key}`} key={chip.key}>
                  <span>{chip.label}</span>
                  <strong class={`is-${chip.cls}`}>{chip.value}</strong>
                  {chip.extra ? <small>{chip.extra}</small> : null}
                </div>
              ))}
            </div>
          ) : null}
          {otherStates.length ? (
            <p class="task-state-others" data-testid="task-other-states">
              其他状态：{otherStates.join(" · ")}
            </p>
          ) : null}
        </>
      ) : null}

      {detail && redHint ? (
        // 只有本次操作刚失败时才用 role="alert"（读屏即时播报）；
        // 页面加载就存在的 blocked_reason 不当作新告警打断读屏。
        <div class="tp-err task-blocked" id="task-red-hint" data-testid="task-red-hint" role={err ? "alert" : undefined}>{redHint}</div>
      ) : null}
      <div class="task-actions-main">
        {!detail ? <a class="tp-btn tp-btn-primary" href={taskHref}>{primaryLabel}</a> : null}
        {detail && primaryHref ? (
          <a class="tp-btn tp-btn-primary" data-testid="task-primary-action" href={primaryHref}>{primaryLabel}</a>
        ) : null}
        {/* 失败任务的第二条出口（评测 D2b H3）：续跑走上面的「继续处理」，
            不想修旧任务就直接去发起面新建一条。 */}
        {detail && task.status === "failed" ? (
          <a class="tp-btn" data-testid="task-new-after-failure" href="/?compose=task">新建任务</a>
        ) : null}
        {detail && task.session_id ? (
          <a class="tp-btn" href={`/chat?${new URLSearchParams({ session: task.session_id, task: task.task_id })}`}>查看执行对话</a>
        ) : null}
        {detail && task.source_session_id && task.source_session_id !== task.session_id ? (
          <a class="tp-btn" href={`/chat?session=${encodeURIComponent(task.source_session_id)}`}>查看原对话</a>
        ) : null}
        {TERMINAL.includes(task.status) ? (
          task.archived_at ? (
            <button type="button" class="tp-btn" data-testid="task-restore"
              disabled={busy} onClick={restore}>恢复</button>
          ) : (
            <button type="button" class="tp-btn" data-testid="task-archive"
              disabled={busy} onClick={archive}>归档</button>
          )
        ) : null}
      </div>

      {detail ? (
        <div class="tp-detail task-detail">
          {steerable || resumable ? (
            <section class="task-steer" data-testid="task-steer" id="task-steer">
              <button
                type="button"
                class="task-steer__toggle"
                aria-expanded={steerOpen}
                aria-controls={steerOpen ? `steer-panel-${task.task_id}` : undefined}
                data-testid="steer-toggle"
                onClick={() => setSteerOpen(!steerOpen)}
              >
                <span class="task-steer__toggle-main">
                  <strong>{resumable ? "补充说明" : "调整方向"}</strong>
                  <small>{resumable ? "任务将带着这条说明重新排队。" : "指令将在下一次模型调用前生效。"}</small>
                </span>
                <span class="task-caret" aria-hidden="true">{steerOpen ? "▾" : "▸"}</span>
              </button>
              {steerOpen ? (
                <form class="task-steer-panel" id={`steer-panel-${task.task_id}`} onSubmit={sendInstruction}>
                  <label class="task-steer-panel__label" for={`instruction-${task.task_id}`}>说明内容</label>
                  <div class="task-steer-panel__controls">
                    <input
                      id={`instruction-${task.task_id}`}
                      class="tp-steer"
                      data-testid="task-instruction"
                      placeholder="例如：优先检查恢复回执是否落盘"
                      value={steerText}
                      disabled={busy}
                      onInput={(event) => setSteerText(event.target.value)}
                    />
                    <button type="submit" class="tp-btn tp-btn-primary" disabled={busy || !steerText.trim()}>
                      {resumable ? "补充说明并继续" : "发送指令"}
                    </button>
                  </div>
                  {resumable ? (
                    <button type="button" class="tp-btn tp-btn-mini" disabled={busy || !!steerText.trim()}
                      onClick={() => act(() => resumeTask(task.task_id))}>直接继续</button>
                  ) : null}
                </form>
              ) : null}
            </section>
          ) : null}

          <ApprovalPanel task={task} legacyRunId={waitingApproval ? lastRunId : null} onDecided={onChanged} />
          {recentResult ? (
            <section class="task-result" aria-label="最近运行摘要">
              <strong>最近运行摘要</strong>
              <Markdown text={recentResult.preview} />
            </section>
          ) : null}

          {/* 交付主列（P0-06）：变更 → 检查 → 验收按顺序铺开，不再收进折叠区。
              每个面板自己承担空／加载／失败／写入受限四态，不拿空面板充数。 */}
          <div class="task-delivery" id="task-delivery" data-testid="task-detail-delivery">
            <ChangePanel
              task={task}
              canSettle={canSettle}
              readonly={permission === "只读"}
              onChanged={onChanged}
            />
            <ChecksPanel task={task} hasRuns={hasRuns} />
            <AcceptancePanel task={task} onChanged={onChanged} />
          </div>

          <SubtaskPanel
            taskId={task.task_id}
            goal={task.goal}
            parentStatus={task.status}
            summary={subtaskSummary}
            updatedAt={`${task.updated_at}-${subtaskSummary?.updated_at || 0}`}
            onChanged={onChanged}
          />

          {hasRuns ? (
          <details class="task-detail-section" data-testid="task-detail-runs" id="task-runs">
            <summary>
              <span><strong>运行记录</strong><small>查看主 Agent 的 Run、计划与过程事件</small></span>
              <span>{myRuns.length} 条</span>
            </summary>
            <div class="task-detail-section__body">
              {myRuns.map((run) => (
                <div class="tp-run" key={run.run_id}>
                  <button class="task-run-head" onClick={() => setOpenRun(openRun === run.run_id ? null : run.run_id)}>
                    <span class={`task-badge ${run.status}`}>{run.status}</span>
                    <span class="task-title">{run.title || "(无标题)"}</span>
                    <span class="task-caret">{openRun === run.run_id ? "▾" : "▸"}</span>
                  </button>
                  <div class="task-preview">
                    {run.preview ? <Markdown text={run.preview} /> : "（无交付摘要）"}
                  </div>
                  {openRun === run.run_id ? <RunDetail runId={run.run_id} /> : null}
                </div>
              ))}
            </div>
          </details>
          ) : null}

          <details class="task-detail-section">
            <summary>
              <span><strong>技术详情</strong><small>沙箱、基线与任务标识</small></span>
              <span>展开</span>
            </summary>
            <div class="task-detail-section__body task-technical">
              <div class="task-technical__grid">
                <div><span>任务 ID</span><code>{task.task_id}</code></div>
                <div><span>历时</span><strong>{duration(task)}</strong></div>
                <div><span>续跑 / Run</span><strong>{task.continuations} 次 / {task.run_ids?.length ?? 0} 条</strong></div>
              </div>
              {/* 仓库、目标分支、执行方式、权限已在首屏上下文栏说明（P0-05 第二批），
                  这里只留排障需要的沙箱路径与基线，避免同一事实两处各说一遍。 */}
              <div class="task-binding" data-testid="task-binding">
                <strong>工作区细节</strong>
                {task.skill ? <span>技能：{task.skill}</span> : <span>主 Agent（全工具池）</span>}
                {task.worktree ? <span title={task.worktree}>沙箱：{task.worktree}</span> : null}
                {task.baseline ? <span>基线：{shortSha(task.baseline)}</span> : null}
                {task.worktree_branch ? <span>工作分支：{task.worktree_branch}</span> : null}
                {bound ? null : <span>未绑定项目（存量任务）</span>}
              </div>
              <div class="tp-actions">
                <button class="tp-btn" disabled={busy} onClick={showBilling}>{billing ? "收起账单明细" : "查看账单明细"}</button>
              </div>
              {billing ? (
                <div class="tp-billing">
                  {/* PRD prd-result-first：用量数字默认不出现，点开账单明细才显示。 */}
                  <div class="detail-muted">Token：{tokens(billing.totals)}</div>
                  <div class="detail-muted">合计：{money(billing.totals)}{billing.approx_runs?.length ? `（${billing.approx_runs.length} 条 Run 为并发近似值）` : ""}</div>
                  {billing.runs?.map((run) => <div class="tp-billing-row" key={run.run_id}><code>{run.run_id.slice(0, 8)}</code>{money(run.usage)}</div>)}
                </div>
              ) : null}
            </div>
          </details>
          {stopAllowed ? (
            <div class="task-stop">
              <button type="button" class="tp-btn task-stop-button" disabled={busy} onClick={() => act(() => cancelTask(task.task_id))}>
                取消任务
              </button>
              <span>{steerable || waitingApproval ? "等待当前操作停止。已产生的结果仍可查看。" : "已产生的结果仍可查看。"}</span>
            </div>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}

function accClass(value) {
  return value || "pending";
}
