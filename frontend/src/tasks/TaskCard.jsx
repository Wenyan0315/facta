import { useEffect, useState } from "preact/hooks";
import { archiveTask, cancelTask, fetchTaskBilling, restoreTask } from "./api.js";
import AcceptancePanel, { acceptanceChip, awaitingAcceptance } from "./AcceptancePanel.jsx";
import ChecksPanel from "./ChecksPanel.jsx";
import TaskWorkbench from "./TaskWorkbench.jsx";
import { STATUS_ZH, doneStatusLabel, isVerifiedDone } from "./status.js";

const NEXT_ACTION = {
  queued: "已进入队列，等待执行资源",
  running: "Facta 正在推进任务",
  "waiting-approval": "需要你确认一项操作，处理后任务才会继续",
  "waiting-steer": "补充说明后继续，或按现有计划继续",
  blocked: "执行已暂停，请查看原因后决定是否继续",
  done: "查看交付物、检查与验收记录",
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
// 首屏进度行只在「还没轮到人动手」的状态出现（PRD prd-workbench-phase2 §3.1）。
const LIVE_STATUS = ["queued", "running", "waiting-approval", "waiting-steer"];

function relativeTime(at) {
  if (!at) return "";
  const seconds = Math.max(0, Math.round(Date.now() / 1000 - at));
  if (seconds < 60) return "刚刚";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.round(minutes / 60);
  return hours < 24 ? `${hours} 小时前` : `${Math.round(hours / 24)} 天前`;
}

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
// 首屏变更摘要按 PRD prd-workbench-phase2 §5 用 sha8（详情页仍用 10 位）。
const shortCommit = (sha) => (sha ? String(sha).slice(0, 8) : "");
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
  const [billing, setBilling] = useState(null);
  // 工作台页签由卡片持有：首屏主行动要能把用户送到对应页签（如「去确认」→ 审批）。
  // 待审批任务直接落在「审批」页签——用户点开就是为了处理那一下确认；页面上
  // 等到审批挂起时也自动切过去（用户自己点过页签就不再抢）。
  const [tab, setTab] = useState(() => (task.status === "waiting-approval" ? "approval" : "diff"));
  const [tabPicked, setTabPicked] = useState(false);
  useEffect(() => {
    if (!tabPicked && task.status === "waiting-approval") setTab("approval");
  }, [task.status, tabPicked]);
  const pickTab = (next) => {
    setTabPicked(true);
    setTab(next);
  };

  const taskHref = "/tasks?" + new URLSearchParams({
    task: task.task_id,
    ...(projectName && { project: projectName }),
  });
  const myRuns = (runs || []).filter((run) => task.run_ids?.includes(run.run_id));
  const cancelling = task.cancel_requested && !TERMINAL.includes(task.status);
  const resumable = ["waiting-steer", "blocked"].includes(task.status) && !cancelling;
  const stopAllowed = !TERMINAL.includes(task.status) && !cancelling;
  const waitingApproval = task.status === "waiting-approval" && !cancelling;
  const needsAction = ["waiting-approval", "waiting-steer", "blocked", "failed"].includes(task.status);
  const hasRuns = myRuns.length > 0;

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
      onNotice?.({ text: `归档失败。${error.message}`, error: true });
      throw error;
    }
  });
  const restore = () => act(async () => {
    try {
      await restoreTask(task.task_id);
      onNotice?.({ text: "已恢复。" });
    } catch (error) {
      onNotice?.({ text: `恢复失败。${error.message}`, error: true });
      throw error;
    }
  });
  // 页签跳转：主行动指向的区块若在非活动页签里，先把页签切过去再滚到面板。
  const focusTab = (next) => {
    pickTab(next);
    requestAnimationFrame(() => {
      document.getElementById("task-workbench-panel")?.scrollIntoView({ block: "start" });
    });
  };

  const mergeStatus = task.merge_status || "none";
  const mergeLabel = mergeStatus === "merged"
    ? `已合入${task.merge_commit ? ` ${shortSha(task.merge_commit)}` : ""}`
    : MERGE_ZH[mergeStatus] || mergeStatus;
  // 工作台化二期（PRD prd-workbench-phase2 §3.1）：首屏两行只拼既有真值——
  // 状态词 + 分工计数 + 最新 Run 的 last_action；不订阅 Run 事件流、不拉 diff。
  const subtasks = subtaskSummary?.total ? subtaskSummary : null;
  const lastAction = myRuns.reduce(
    (latest, run) => (run.last_action?.at > (latest?.at || 0) ? run.last_action : latest), null);
  const progressLabel = task.status === "queued"
    ? "排队中 · 等待执行资源"
    : [STATUS_ZH[task.status] || task.status,
      subtasks ? `分工 ${subtasks.completed}/${subtasks.total}` : ""].filter(Boolean).join(" · ");
  const showProgress = !detail && LIVE_STATUS.includes(task.status)
    && (task.status === "queued" || subtasks || lastAction?.tool);
  const changeSummary = mergeStatus === "merged"
    ? `已合入${task.merge_commit ? ` ${shortCommit(task.merge_commit)}` : ""}`
    : mergeStatus === "discarded" ? "已丢弃"
      : mergeStatus === "conflicted" ? "冲突"
        : `改动待收口${task.changed_files ? ` · ${task.changed_files} 个文件` : ""}`;
  // 合入/丢弃后沙箱已清理，但「改了什么」的结论仍要留在首屏（成功路径第 3 步）。
  const showChangeSummary = !detail && (Boolean(task.worktree) || mergeStatus !== "none");
  const cleanupFailed = /清理失败/.test(`${task.disposition?.status ?? ""}${task.disposition?.detail ?? ""}`);
  const canSettle = !["queued", "running", "waiting-approval"].includes(task.status) && !cancelling;
  const hasMergeState = mergeStatus !== "none" || cleanupFailed || (task.worktree && canSettle);
  const acceptance = acceptanceChip(task);
  const needsAcceptance = awaitingAcceptance(task);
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
    || (task.worktree ? "sandbox" : task.repo_root || task.skill ? "direct" : "default");
  // Coding 外壳（P0-05 第二批）：首屏回答「改哪个仓库、哪条分支、我能写吗」。
  // 主 Agent 任务不消费技能授权档（服务端恒报 readonly），写操作由逐次确认把关，
  // 不能把主 Agent 任务标成只读。
  const permission = !task.skill ? "可写 · 逐次确认"
    : task.authorization === "write"
      ? (task.authorized_write ? "可写 · 已授权" : "可写 · 逐次确认")
      : "只读";
  const permissionNote = permission === "只读"
    ? "只读任务不会修改仓库文件，只读取内容并给出方案与检查结果。"
    : task.authorized_write
      ? "本任务的写操作已获授权，后续写入不再逐次确认；改动仍可在「文件变更」里核对、合入或丢弃。"
      : "写入前会逐个操作向你确认；产生的改动可在「文件变更」里核对、合入或丢弃。";
  // 主行动指向既有区块：页签内的目标（审批 / 对话）用按钮切换页签，
  // 页面常驻的区块（交付、红字原因、底部纠偏）沿用页内锚点。
  const primary = waitingApproval ? { label: "去确认", onClick: () => focusTab("approval") }
    : task.status === "done" ? { label: "查看结果", href: "#task-delivery" }
      : task.status === "failed"
        ? (redHintText(task, err) ? { label: "查看问题", href: "#task-red-hint" }
          : hasRuns ? { label: "查看问题", onClick: () => focusTab("log") } : null)
        : needsAcceptance ? { label: "核对并确认", href: "#task-delivery" }
          : resumable ? { label: "继续处理", href: "#task-steer" }
            : task.status === "running" && hasRuns
              ? { label: "查看进展", onClick: () => focusTab("log") } : null;
  // IR-20261201-16：「调整方向」折叠成一行后，提示区与主按钮相邻，服务端的
  // blocked_reason 与本次操作错误会并排成两条红字。合并成一处：blocked_reason
  // 来自服务端、带具体位置与归属信息，优先保留；操作错误只在它缺席时补位，
  // 两者内容不同才附在同一块的括号里，同一事实不重复说两遍。
  const redHint = redHintText(task, err);
  // 列表卡的主按钮文案保持原口径（详情的「查看问题」在没有红字与运行时无处可去，
  // 列表卡仍给出统一的入口）。
  const listLabel = waitingApproval ? "去确认"
    : task.status === "done" ? "查看结果"
      : task.status === "failed" ? "查看问题"
        : needsAcceptance ? "核对并确认"
          : resumable ? "继续处理"
            : task.status === "running" ? "查看进展" : "查看任务";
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
        {/* 列表的分工计数挪进进度行（不重复说两遍）；详情仍在这里报总量。 */}
        {detail && subtaskSummary?.total ? (
          <span class="task-context__subtasks">{subtaskSummary.total} 项分工</span>
        ) : null}
      </div>

      {/* 首屏进度与变更（PRD prd-workbench-phase2 §3.1）：列表卡最多两行，
          只读事实；没有真值的那一行不渲染，不写 0/0 也不猜文件数。 */}
      {!detail && (showProgress || showChangeSummary) ? (
        <div class="task-live">
          {showProgress ? (
            <p class="task-live__progress" data-testid="task-progress">
              <span>{progressLabel}</span>
              {lastAction?.tool ? (
                <span class="task-live__action" data-testid="task-last-action">
                  进度：{lastAction.tool} · {relativeTime(lastAction.at)}
                </span>
              ) : null}
            </p>
          ) : null}
          {showChangeSummary ? (
            <p class="task-live__change" data-testid="task-change-summary">{changeSummary}</p>
          ) : null}
        </div>
      ) : null}

      {detail ? (
        <p class="task-permission" data-testid="task-permission-note">
          {permissionNote}
          {permission === "只读" ? <a href="/compose">去发起一次可写任务</a> : null}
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
        {!detail ? <a class="tp-btn tp-btn-primary" href={taskHref}>{listLabel}</a> : null}
        {detail && primary ? (
          primary.href ? (
            <a class="tp-btn tp-btn-primary" data-testid="task-primary-action" href={primary.href}>{primary.label}</a>
          ) : (
            <button type="button" class="tp-btn tp-btn-primary" data-testid="task-primary-action"
              onClick={primary.onClick}>{primary.label}</button>
          )
        ) : null}
        {detail && task.session_id ? (
          <a class="tp-btn" href={`/chat?${new URLSearchParams({ session: task.session_id, task: task.task_id })}`}>查看执行对话</a>
        ) : null}
        {detail && task.source_session_id && task.source_session_id !== task.session_id ? (
          <a class="tp-btn" href={`/chat?session=${encodeURIComponent(task.source_session_id)}`}>查看原对话</a>
        ) : null}
        {detail && stopAllowed ? (
          <button type="button" class="tp-btn task-stop-button" data-testid="task-cancel"
            disabled={busy} onClick={() => act(() => cancelTask(task.task_id))}>
            取消任务
          </button>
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
          <TaskWorkbench
            task={task}
            runs={runs}
            subtaskSummary={subtaskSummary}
            canSettle={canSettle}
            readonly={permission === "只读"}
            tab={tab}
            onTab={pickTab}
            onChanged={onChanged}
          />

          {/* 交付主列（P0-06）：检查 → 验收按顺序铺开，不随页签切换消失——
              签收是终局动作，不能藏在工作台某页里。每个面板自己承担空／加载／
              失败／写入受限四态，不拿空面板充数。 */}
          <div class="task-delivery" id="task-delivery" data-testid="task-detail-delivery">
            <ChecksPanel task={task} hasRuns={hasRuns} />
            <AcceptancePanel task={task} onChanged={onChanged} />
          </div>

          <details class="task-detail-section">
            <summary>
              <span><strong>技术详情与用量</strong><small>沙箱、基线、Token、账单和任务标识</small></span>
              <span>展开</span>
            </summary>
            <div class="task-detail-section__body task-technical">
              <div class="task-technical__grid">
                <div><span>任务 ID</span><code>{task.task_id}</code></div>
                <div><span>历时</span><strong>{duration(task)}</strong></div>
                <div><span>续跑 / Run</span><strong>{task.continuations} 次 / {task.run_ids?.length ?? 0} 条</strong></div>
                <div><span>Token</span><strong>{tokens(task.billing?.totals)}</strong></div>
                <div><span>账单</span><strong>{money(task.billing?.totals)}</strong></div>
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

function redHintText(task, err) {
  const blocked = (task.blocked_reason || "").trim();
  const failure = (err || "").trim();
  if (!blocked) return failure;
  if (!failure || blocked.includes(failure) || failure.includes(blocked)) return blocked;
  return `${blocked}（本次操作：${failure}）`;
}

function accClass(value) {
  return value || "pending";
}
