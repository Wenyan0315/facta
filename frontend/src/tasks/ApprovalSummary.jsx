// 审批人话摘要（P0-06）：审批项先答「做什么、动哪个文件、为什么需要你批、
// 批了会怎样」，原始参数折叠在详情里——不展开 JSON 也能安全决策。
// 后端契约不变：arguments/target 仍是裁决与执行的真值，本组件只做展示映射。
const TOOL_TEXT = {
  write_file: {
    action: "写入项目文件",
    targetLabel: "动哪个文件",
    reason: "写操作会直接改动项目内容，需要你亲自放行。",
    consequence: "批准后立即按参数写入（覆盖同名文件）；拒绝则本次不写。",
  },
  write_note: {
    action: "写入知识库笔记",
    targetLabel: "动哪个文件",
    reason: "会向知识库新增笔记内容，需要你确认内容来源可信。",
    consequence: "批准后立即写入笔记；拒绝则本次不写。",
  },
  run_command: {
    action: "在受限工作区运行命令",
    targetLabel: "执行命令",
    reason: "命令可能产生副作用（改文件、联网或安装依赖）。",
    consequence: "批准后在沙箱内执行一次；拒绝则不执行。",
  },
  make_plan: {
    action: "创建或修订执行计划",
    targetLabel: "计划",
    reason: "计划决定后续执行步骤，需要你先确认方向。",
    consequence: "批准后按计划继续执行；拒绝则停在计划前。",
  },
  finish_plan: {
    action: "确认计划收尾",
    targetLabel: "计划",
    reason: "收尾后任务将进入交付与验收。",
    consequence: "批准后结束计划步骤；拒绝则继续当前计划。",
  },
  merge_worktree: {
    action: "把子任务改动合回主工作区",
    targetLabel: "任务",
    reason: "合回会改动主工作区内容。",
    consequence: "批准后合并子任务改动；拒绝则丢弃该 worktree 的改动。",
  },
};

const WRITE_TOOLS = ["write_file", "write_note"];

function planTarget(args) {
  const steps = args?.steps;
  if (Array.isArray(steps) && steps.length) return `${steps.length} 步`;
  return "执行计划";
}

// 目标优先取后端投影的 target；老事件没有 target 时按工具语义从参数补。
function targetOf(tool, target, args) {
  if (target) return String(target);
  if (tool === "write_file") return String(args?.path || "");
  if (tool === "write_note") return String(args?.filename || "");
  if (tool === "run_command") return String(args?.command || "");
  if (tool === "merge_worktree") return String(args?.task || "");
  return "";
}

export function summarizeApproval({ tool, target, arguments: args = {}, kind, writeAuthorization } = {}) {
  const base = TOOL_TEXT[tool] || {
    action: `执行工具 ${tool}`,
    targetLabel: "目标",
    reason: "该操作需要人工确认后才能继续。",
    consequence: "批准后执行一次；拒绝则跳过。",
  };
  const writeAuth = kind === "write-auth" || (writeAuthorization && WRITE_TOOLS.includes(tool));
  return {
    action: tool === "make_plan"
      ? `创建或修订执行计划（${planTarget(args)}）`
      : base.action,
    targetLabel: base.targetLabel,
    target: targetOf(tool, target, args),
    reason: writeAuth
      ? "这是写操作：批准同时授权本任务后续写操作，之后不再逐次询问。"
      : base.reason,
    consequence: writeAuth
      ? "批准后立即执行本次写入，并授权本任务后续写入；拒绝则保持只读。"
      : base.consequence,
  };
}

export default function ApprovalSummary({ item, writeAuthorization }) {
  const s = summarizeApproval({ ...item, writeAuthorization });
  return (
    <>
      <div class="approval-summary" data-testid="approval-summary">
        <div>
          <span class="detail-muted">做什么：</span>
          {s.action}
        </div>
        {s.target ? (
          <div data-testid="approval-target">
            <span class="detail-muted">{s.targetLabel}：</span>
            <span style="word-break:break-all">{s.target}</span>
          </div>
        ) : null}
        <div>
          <span class="detail-muted">为什么需要你批：</span>
          {s.reason}
        </div>
        <div>
          <span class="detail-muted">批了会怎样：</span>
          {s.consequence}
        </div>
      </div>
      <details class="approval-raw" data-testid="approval-raw-args">
        <summary class="detail-muted">原始参数（JSON）</summary>
        <pre class="confirm-args">{JSON.stringify(item.arguments || {}, null, 2)}</pre>
      </details>
    </>
  );
}
