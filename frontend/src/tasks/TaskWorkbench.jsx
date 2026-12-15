// 工作项工作台（PRD prd-task-detail-workbench 一期）：左栏进度流水 + 右栏三页签
// + 底部追加纠偏。
//
// 事实来源全部是既有端点：Task 视图、/api/runs、/api/tasks/{id}/subtasks、
// /api/approvals、Run 事件流。工具步骤只为最新 Run 订阅事件流——历史 Run
// 要逐 Run 建流，收益（旧工具步骤）不值这个连接成本；历史 Run 仍在流水里
// 有一条可点回看交付摘要的步骤。
import { useEffect, useState } from "preact/hooks";
import { fetchSubtasks, resumeTask, steerRun } from "./api.js";
import ApprovalPanel, { fmtTime } from "./ApprovalPanel.jsx";
import ChangePanel from "./ChangePanel.jsx";
import Markdown from "./Markdown.jsx";
import RunDetail from "./RunDetail.jsx";
import SubtaskCard, { SUBTASK_ZH, sendSubtaskAction } from "./SubtaskCard.jsx";
import { STATUS_ZH } from "./status.js";

const RUN_ZH = {
  running: "执行中",
  done: "完成",
  failed: "失败",
  cancelled: "已取消",
  interrupted: "已中断",
  queued: "排队中",
};
const RUN_CLS = {
  running: "running",
  done: "done",
  failed: "failed",
  cancelled: "cancelled",
  interrupted: "cancelled",
  queued: "pending",
};
const SUBTASK_CLS = {
  queued: "pending",
  running: "running",
  completed: "done",
  failed: "failed",
  interrupted: "blocked",
  cancelled: "cancelled",
};
const APPROVAL_ZH = {
  pending: "待审批",
  unknown_result: "结果未知",
  approved: "已批准",
  rejected: "已拒绝",
  superseded: "已被新版本取代",
};
const APPROVAL_CLS = {
  pending: "pending",
  unknown_result: "waiting-approval",
  approved: "done",
  rejected: "failed",
  superseded: "cancelled",
};
const MARKS = {
  done: "✓",
  running: "▶",
  failed: "✗",
  pending: "○",
  blocked: "○",
  cancelled: "×",
  "waiting-approval": "◐",
};
const KIND_ORDER = { task: 0, run: 1, batch: 2, approval: 3 };
const TABS = [
  ["diff", "变更 diff"],
  ["log", "对话"],
  ["approval", "审批"],
];

const mark = (cls) => MARKS[cls] || "○";
const shortText = (text, max = 80) => {
  const value = String(text || "").replace(/\s+/g, " ").trim();
  return value.length > max ? `${value.slice(0, max)}…` : value;
};

// 工具步骤事件（tool.started / tool.result）：Run 事件流按 seq 顺序重放，
// 这里只按 id 配对，不改写事件内容。终态 Run 的重放流收口后 EventSource
// 会自动重连，没有可等的东西就主动关掉。
function useRunTools(runId) {
  const [tools, setTools] = useState([]);
  useEffect(() => {
    setTools([]);
    if (!runId) return undefined;
    let alive = true;
    let received = 0;
    let terminal = false;
    const payload = (event) => {
      received += 1;
      return JSON.parse(event.data).data || {};
    };
    const es = new EventSource(`/api/runs/${runId}/events`);
    es.addEventListener("tool.started", (event) => {
      try {
        const data = payload(event);
        if (alive) {
          setTools((previous) => [...previous,
            { id: data.id, name: data.name, arguments: data.arguments, result: null }]);
        }
      } catch (err) {
        console.warn("[workbench] 坏事件忽略：", event.type, err);
      }
    });
    es.addEventListener("tool.result", (event) => {
      try {
        const data = payload(event);
        if (alive) {
          setTools((previous) => previous.map(
            (tool) => (tool.id === data.id ? { ...tool, result: data.result } : tool)));
        }
      } catch (err) {
        console.warn("[workbench] 坏事件忽略：", event.type, err);
      }
    });
    const onTerminal = () => { terminal = true; es.close(); };
    ["run.completed", "run.failed", "run.cancelled"].forEach((type) =>
      es.addEventListener(type, onTerminal));
    es.onerror = () => {
      if (terminal || received === 0) es.close();
    };
    return () => {
      alive = false;
      es.close();
    };
  }, [runId]);
  return tools;
}

function StepButton({ step, selected, onSelect, label }) {
  return (
    <button
      type="button"
      class={`task-flow__step${selected ? " is-selected" : ""} is-${step.cls}`}
      aria-current={selected ? "true" : undefined}
      data-testid="flow-step"
      data-kind={step.kind}
      data-status={step.status}
      onClick={() => onSelect(step.key, step.kind)}
    >
      <span class="task-flow__mark" aria-hidden="true">{mark(step.cls)}</span>
      <span class="task-flow__body">
        <span class="task-flow__label">{label}</span>
        {step.meta ? <span class="task-flow__meta">{step.meta}</span> : null}
      </span>
    </button>
  );
}

function StepOutput({ task, step, latestKey, tools, subtaskBusy, onSubtaskAct, subtaskNote }) {
  if (!step) return <p class="task-panel__empty">还没有可回看的输出。</p>;
  if (step.kind === "run") {
    const run = step.run;
    const runTools = step.key === latestKey ? tools : [];
    return (
      <>
        <section class="task-result" aria-label="运行输出">
          <strong>{run.title || "本次运行"}</strong>
          <small class="detail-muted">{RUN_ZH[run.status] || run.status} · {fmtTime(run.created_at)}</small>
          {run.preview
            ? <Markdown text={run.preview} />
            : <p class="muted detail-muted">这次运行没有留下交付摘要。</p>}
        </section>
        {runTools.length ? (
          <div class="task-tools" data-testid="run-tools">
            <div class="detail-muted">本次运行的工具调用（{runTools.length} 次）</div>
            <ul class="task-tools__list">
              {runTools.map((tool, index) => (
                <li key={`${tool.id}-${index}`}>
                  <span class="task-tools__name">{tool.name}</span>
                  <span class={tool.result === null ? "task-tools__state" : "task-tools__state is-done"}>
                    {tool.result === null ? "执行中" : "完成"}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        <RunDetail runId={run.run_id} />
      </>
    );
  }
  if (step.kind === "tool") {
    const tool = step.tool;
    return (
      <div class="task-tool" data-testid="tool-output">
        <div class="tp-meta">
          <span class="detail-muted">工具调用</span>
          <span class="tp-chip">{tool.name}</span>
        </div>
        <div class="detail-muted">参数</div>
        <pre class="tp-changes task-tool__raw">{tool.arguments || "（无参数）"}</pre>
        <div class="detail-muted">返回</div>
        {tool.result === null ? (
          <p class="muted detail-muted" role="status">工具正在执行，还没有返回内容。</p>
        ) : (
          <pre class="tp-changes task-tool__raw">{tool.result || "（无返回内容）"}</pre>
        )}
      </div>
    );
  }
  if (step.kind === "subtask") {
    return (
      <div data-testid="subtask-output">
        {subtaskNote?.error ? <p class="tp-err" role="alert">{subtaskNote.text}</p> : null}
        {subtaskNote && !subtaskNote.error ? (
          <p class="tp-hint" role="status">{subtaskNote.text}</p>
        ) : null}
        <SubtaskCard
          rec={step.rec}
          busy={subtaskBusy === step.rec.subtask_id}
          onAct={onSubtaskAct}
        />
      </div>
    );
  }
  if (step.kind === "approval") {
    return (
      <p class="task-panel__empty">
        审批请求在「审批」页签里裁决：{step.item.tool}（{APPROVAL_ZH[step.item.status] || step.item.status}）。
      </p>
    );
  }
  return (
    <div data-testid="task-output">
      <p class="task-output__goal">{task.goal}</p>
      <p class="muted detail-muted">
        状态：{STATUS_ZH[task.status] || task.status}
        {task.blocked_reason ? ` · ${task.blocked_reason}` : ""}
      </p>
      <p class="muted detail-muted">
        {task.run_ids?.length
          ? "选一条运行或步骤，回看当时的输出。"
          : "还没有运行输出。任务开始执行后，这里会逐条出现。"}
      </p>
    </div>
  );
}

export default function TaskWorkbench({
  task, runs, subtaskSummary, canSettle, readonly, tab, onTab, onChanged,
}) {
  const [subtasks, setSubtasks] = useState(null);
  const [subtaskError, setSubtaskError] = useState("");
  const [subtaskBusy, setSubtaskBusy] = useState("");
  const [subtaskNote, setSubtaskNote] = useState(null);
  const [approvals, setApprovals] = useState(null);
  const [selected, setSelected] = useState("");
  // 追加纠偏：失败时保留输入（PRD §6），成功给一句话回执。
  const [steerText, setSteerText] = useState("");
  const [steerBusy, setSteerBusy] = useState(false);
  const [steerError, setSteerError] = useState("");
  const [steerNote, setSteerNote] = useState("");

  const myRuns = (runs || []).filter((run) => task.run_ids?.includes(run.run_id));
  // /api/runs 是「新的在前」；流水按创建序铺开。
  const ordered = [...myRuns].reverse();
  const lastRun = myRuns[0] || null;
  const latestKey = lastRun ? `run:${lastRun.run_id}` : "";
  const tools = useRunTools(lastRun?.run_id);
  const cancelling = task.cancel_requested && !["done", "failed", "cancelled"].includes(task.status);
  const steerMode = task.status === "running" && lastRun?.status === "running" && !cancelling
    ? "steer"
    : ["waiting-steer", "blocked"].includes(task.status) && !cancelling ? "resume" : "";
  const summaryKey = `${task.updated_at}-${subtaskSummary?.updated_at || 0}`;

  useEffect(() => {
    let alive = true;
    setSubtaskNote(null);
    fetchSubtasks(task.task_id)
      .then((items) => {
        if (!alive) return;
        setSubtasks(items);
        setSubtaskError("");
      })
      .catch((error) => {
        if (!alive) return;
        setSubtasks((value) => value ?? []);
        setSubtaskError(error.message);
      });
    return () => { alive = false; };
  }, [task.task_id, summaryKey]);

  const reloadSubtasks = async () => {
    try {
      setSubtasks(await fetchSubtasks(task.task_id));
      setSubtaskError("");
    } catch (error) {
      setSubtaskError(error.message);
    }
  };

  const actSubtask = async (rec, kind) => {
    if (subtaskBusy) return;
    setSubtaskBusy(rec.subtask_id);
    setSubtaskNote(null);
    try {
      await sendSubtaskAction(task.task_id, rec, kind);
      setSubtaskNote({
        text: `${kind === "resume" ? "继续" : "重试"}请求已提交，只处理子任务 #${rec.ordinal}。`,
      });
      await reloadSubtasks();
      await onChanged?.();
    } catch (error) {
      if (error.status === 409 || error.status === 422) await reloadSubtasks();
      setSubtaskNote({ text: error.message, error: true });
    } finally {
      setSubtaskBusy("");
    }
  };

  // 流水步骤：任务提交 / 各 Run（跟最新 Run 的工具步骤）/ 各批分工 / 审批请求，
  // 按真实时间排；时间相同时按「任务 → 运行 → 分工 → 审批」的固定次序。
  const steps = [];
  steps.push({
    key: "task", kind: "task", at: task.created_at || 0, status: task.status,
    cls: task.status, label: "任务已提交",
    meta: `${STATUS_ZH[task.status] || task.status} · ${fmtTime(task.created_at)}`,
  });
  for (const run of ordered) {
    steps.push({
      key: `run:${run.run_id}`, kind: "run", at: run.created_at || 0, run,
      status: run.status, cls: RUN_CLS[run.status] || "pending",
      label: `运行：${shortText(run.title, 48) || "（无标题）"}`,
      meta: `${RUN_ZH[run.status] || run.status}${run.created_at ? ` · ${fmtTime(run.created_at)}` : ""}`,
    });
  }
  const batches = new Map();
  for (const rec of subtasks || []) {
    const key = rec.batch_id || `solo-${rec.subtask_id}`;
    if (!batches.has(key)) batches.set(key, []);
    batches.get(key).push(rec);
  }
  let batchOrdinal = 0;
  for (const [batchId, records] of batches) {
    batchOrdinal += 1;
    records.sort((a, b) => (a.ordinal ?? 0) - (b.ordinal ?? 0));
    steps.push({
      key: `batch:${batchId}`, kind: "batch",
      at: Math.min(...records.map((rec) => rec.created_at || 0)),
      records, label: `第 ${batchOrdinal} 批分工`,
      meta: `${records.length} 项`,
    });
  }
  for (const item of approvals || []) {
    steps.push({
      key: `approval:${item.id}`, kind: "approval", at: item.created_at || 0, item,
      status: item.status, cls: APPROVAL_CLS[item.status] || "pending",
      label: `审批：${item.tool || "未知工具"}`,
      meta: `${APPROVAL_ZH[item.status] || item.status} · ${fmtTime(item.created_at)}`,
    });
  }
  steps.sort((a, b) => (a.at || 0) - (b.at || 0) || KIND_ORDER[a.kind] - KIND_ORDER[b.kind]);

  // 选中项以 key 记：任务刷新后该步骤还在就保持选中，否则回落到最新一条
  // 运行 / 分工 / 审批（都没有则回落到「任务已提交」）。子任务步骤挂在批次
  // 分组里，查找时要把组内记录一起铺平。
  const byKey = new Map();
  const flat = [];
  for (const step of steps) {
    if (step.kind === "batch") {
      for (const rec of step.records) {
        const child = { key: `subtask:${rec.subtask_id}`, kind: "subtask", rec };
        byKey.set(child.key, child);
        flat.push(child);
      }
    } else {
      byKey.set(step.key, step);
      flat.push(step);
    }
  }
  let active = byKey.get(selected) || null;
  if (!active && selected.startsWith("tool:")) {
    const tool = tools.find((item) => `tool:${item.id}` === selected);
    if (tool) active = { key: selected, kind: "tool", tool };
  }
  if (!active) {
    // 没点过任何步骤时回落到最近一次运行（其次分工、审批），而不是把最新一条
    // 时间线记录默认为选中——页签一打开就该看到「最近发生了什么」。
    const newest = (kind) => [...flat].reverse().find((step) => step.kind === kind);
    active = newest("run") || newest("subtask") || newest("approval") || steps[0];
  }
  const select = (key, kind) => {
    setSelected(key);
    onTab(kind === "approval" ? "approval" : "log");
  };
  const pendingApprovals = (approvals || []).filter(
    (item) => item.status === "pending" || item.status === "unknown_result").length;

  const submitSteer = async (event) => {
    event.preventDefault();
    const text = steerText.trim();
    if (!text || steerBusy) return;
    setSteerBusy(true);
    setSteerError("");
    setSteerNote("");
    try {
      if (steerMode === "resume") {
        await resumeTask(task.task_id, text);
        setSteerNote("已补充说明，任务重新入队。");
      } else {
        await steerRun(lastRun.run_id, text);
        setSteerNote("已送达，会在下一次模型调用前生效。");
      }
      setSteerText("");
      await onChanged?.();
    } catch (error) {
      setSteerError(error.message);
      if (error.status === 409) await onChanged?.();
    } finally {
      setSteerBusy(false);
    }
  };
  const resumeDirectly = async () => {
    if (steerBusy) return;
    setSteerBusy(true);
    setSteerError("");
    setSteerNote("");
    try {
      await resumeTask(task.task_id);
      setSteerNote("已继续，任务重新入队。");
      await onChanged?.();
    } catch (error) {
      setSteerError(error.message);
      if (error.status === 409) await onChanged?.();
    } finally {
      setSteerBusy(false);
    }
  };

  return (
    <div class="task-workbench" id="task-workbench" data-testid="task-workbench">
      <aside class="task-flow" data-testid="task-flow" aria-label="进度流水">
        <header class="task-flow__head">
          <strong>进度流水</strong>
          <small>点击步骤在右侧回看输出（审批步骤直接切到「审批」页签）</small>
        </header>
        {subtaskError ? (
          <div class="tp-err" role="alert" data-testid="flow-subtask-error">
            分工读取失败：{String(subtaskError).replace(/[。.]$/, "")}。
            <button class="tp-btn tp-btn-mini" onClick={reloadSubtasks}>重试</button>
          </div>
        ) : null}
        <ol class="task-flow__list">
          {steps.map((step) => {
            if (step.kind === "batch") {
              return (
                <li class="task-flow__group" key={step.key} data-testid="flow-batch">
                  <div class="task-flow__group-head">
                    <span>{step.label}</span>
                    <span class="task-flow__meta">{step.meta}</span>
                  </div>
                  <ol class="task-flow__list task-flow__children">
                    {step.records.map((rec) => {
                      const child = {
                        key: `subtask:${rec.subtask_id}`, kind: "subtask", rec,
                        status: rec.status, cls: SUBTASK_CLS[rec.status] || "pending",
                        meta: SUBTASK_ZH[rec.status] || rec.status,
                      };
                      return (
                        <li key={child.key}>
                          <StepButton
                            step={child}
                            selected={active?.key === child.key}
                            onSelect={select}
                            label={`子 Agent #${rec.ordinal ?? "—"}：${shortText(rec.task_text, 46) || "未记录任务书"}`}
                          />
                        </li>
                      );
                    })}
                  </ol>
                </li>
              );
            }
            const toolsForRun = step.kind === "run" && step.key === latestKey ? tools : [];
            // 运行已收口而工具没有返回：如实标「未返回结果」，不假装还在执行。
            const runSettled = step.kind === "run"
              && ["done", "failed", "cancelled", "interrupted"].includes(step.run.status);
            return (
              <li key={step.key} class="task-flow__item">
                <StepButton step={step} selected={active?.key === step.key} onSelect={select} label={step.label} />
                {toolsForRun.length ? (
                  <ol class="task-flow__list task-flow__children" data-testid="flow-tools">
                    {toolsForRun.map((tool, index) => {
                      const pending = tool.result === null;
                      const toolStep = {
                        key: `tool:${tool.id}`, kind: "tool",
                        status: pending ? (runSettled ? "missing" : "running") : "done",
                        cls: pending ? (runSettled ? "failed" : "running") : "done",
                        meta: pending ? (runSettled ? "未返回结果" : "执行中") : "完成",
                        tool,
                      };
                      return (
                        <li key={`${tool.id}-${index}`}>
                          <StepButton
                            step={toolStep}
                            selected={active?.key === toolStep.key}
                            onSelect={select}
                            label={tool.name}
                          />
                        </li>
                      );
                    })}
                  </ol>
                ) : null}
              </li>
            );
          })}
        </ol>
        {steps.length === 1 ? (
          <p class="task-flow__empty" data-testid="flow-empty">
            任务开始执行后，运行、分工与审批会在这里逐条出现。
          </p>
        ) : null}
      </aside>

      <section class="task-panel-stack" id="task-workbench-panel" aria-label="任务面板">
        <div class="task-tabs" role="tablist" aria-label="任务面板">
          {TABS.map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              id={`task-tab-${key}`}
              class="task-tab"
              aria-selected={tab === key}
              aria-controls={`task-tabpanel-${key}`}
              data-testid={`task-tab-${key}`}
              onClick={() => onTab(key)}
            >
              {label}{key === "approval" && pendingApprovals ? `（${pendingApprovals}）` : ""}
            </button>
          ))}
        </div>
        <div
          class="task-tabpanel" role="tabpanel" id="task-tabpanel-diff"
          aria-labelledby="task-tab-diff" hidden={tab !== "diff"}
        >
          <ChangePanel
            task={task}
            canSettle={canSettle}
            readonly={readonly}
            onChanged={onChanged}
          />
        </div>
        <div
          class="task-tabpanel" role="tabpanel" id="task-tabpanel-log"
          aria-labelledby="task-tab-log" hidden={tab !== "log"}
          data-testid="task-log"
        >
          {/* 只在页签激活时挂载：RunDetail 会为所选 Run 建事件流，藏着的页签
              不该常驻一条 SSE 连接。 */}
          {tab === "log" ? (
            <StepOutput
              task={task}
              step={active}
              latestKey={latestKey}
              tools={tools}
              subtaskBusy={subtaskBusy}
              onSubtaskAct={actSubtask}
              subtaskNote={subtaskNote}
            />
          ) : null}
        </div>
        <div
          class="task-tabpanel" role="tabpanel" id="task-tabpanel-approval"
          aria-labelledby="task-tab-approval" hidden={tab !== "approval"}
        >
          <ApprovalPanel
            task={task}
            legacyRunId={task.status === "waiting-approval" && !cancelling ? lastRun?.run_id || null : null}
            onDecided={onChanged}
            onLoaded={setApprovals}
          />
        </div>
      </section>

      {steerMode ? (
        <form class="task-steer-bar" id="task-steer" data-testid="task-steer" onSubmit={submitSteer}>
          <label class="task-steer-bar__label" for={`instruction-${task.task_id}`}>
            {steerMode === "resume" ? "补充说明" : "追加纠偏"}
          </label>
          <div class="task-steer-bar__controls">
            <input
              id={`instruction-${task.task_id}`}
              class="tp-steer"
              data-testid="task-instruction"
              placeholder={steerMode === "resume"
                ? "补充说明后任务重新排队；留空可直接继续"
                : "追加一句话纠偏（运行中发送，下一动作前生效）"}
              value={steerText}
              disabled={steerBusy}
              onInput={(event) => setSteerText(event.target.value)}
            />
            <button type="submit" class="tp-btn tp-btn-primary" disabled={steerBusy || !steerText.trim()}>
              {steerBusy ? "提交中…" : steerMode === "resume" ? "补充说明并继续" : "发送指令"}
            </button>
            {steerMode === "resume" ? (
              <button type="button" class="tp-btn" disabled={steerBusy} onClick={resumeDirectly}>
                直接继续
              </button>
            ) : null}
          </div>
          <p class="task-steer-bar__hint" data-testid="task-steer-hint">
            {steerMode === "resume"
              ? "任务已暂停：补充说明会带着这条说明重新排队。"
              : "任务在跑也能发；指令会在下一次模型调用前进入上下文。"}
          </p>
          {steerError ? (
            <p class="tp-err" role="alert" data-testid="task-steer-error">{steerError}</p>
          ) : null}
          {steerNote ? (
            <p class="tp-hint" role="status" data-testid="task-steer-note">{steerNote}</p>
          ) : null}
        </form>
      ) : null}
    </div>
  );
}
