// 检查面板（P0-06）：把检查从状态网格的折叠明细提升为交付主列的一块。
//
// 数据只读 `task.verifications`（服务端记录的命令、结果、候选与时间）；
// 前端不跑命令、不补日志、不推断失败原因。文案铁律：只有「有记录且全部
// passed」才写「检查已通过」，未运行／跳过／部分通过一律回显真实汇总。
const VERIF_ZH = { passed: "通过", failed: "失败", not_run: "未运行", skipped: "跳过" };

function stamp(timestamp) {
  if (!timestamp) return "—";
  const date = new Date(timestamp * 1000);
  const pad = (number) => String(number).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

const fmtTime = (value) => (typeof value === "number" ? stamp(value) : value || "—");
const short = (value) => (value ? String(value).slice(0, 10) : "");

export default function ChecksPanel({ task, hasRuns = false }) {
  const verifs = Array.isArray(task.verifications) ? task.verifications : [];
  const counts = Object.entries(VERIF_ZH).map(([result, label]) =>
    [label, verifs.filter((item) => item.result === result).length]);
  const summary = counts.filter(([, count]) => count).map(([label, count]) => `${count} ${label}`).join(" · ");
  const failed = verifs.some((item) => item.result === "failed");
  const allPassed = verifs.length > 0 && verifs.every((item) => item.result === "passed");
  const label = verifs.length === 0 ? "未记录检查"
    : allPassed ? "检查已通过"
      : summary ? `检查：${summary}` : "检查结果未知";
  const cls = failed ? "failed" : allPassed ? "done" : "pending";

  return (
    <section class="task-panel task-checks-panel" id="task-checks" data-testid="task-checks"
      aria-labelledby="task-checks-title">
      <header class="task-panel__head">
        <div>
          <strong id="task-checks-title">检查与测试</strong>
          <small>命令与结果来自任务记录；未运行或跳过不会写成通过。</small>
        </div>
        <span class={`task-badge ${cls}`} data-testid="task-check-summary">{label}</span>
      </header>
      <div class="task-panel__body">
        {verifs.length ? verifs.map((item, index) => (
          <div class="tp-billing-row task-check-row" data-testid="task-check-row"
            data-result={item.result || "not_run"} key={index}>
            <span class={`task-badge ${item.result === "passed" ? "done" : item.result === "failed" ? "failed" : "pending"}`}>
              {VERIF_ZH[item.result] || item.result || "未运行"}
            </span>
            <span>{item.name || "（未命名检查）"}</span>
            {item.candidate ? <span class="muted">候选 {short(item.candidate)}</span> : null}
            <span class="muted">{fmtTime(item.time)}</span>
          </div>
        )) : (
          <p class="task-panel__empty" data-testid="task-check-empty">
            未记录检查。本任务没有留下检查或测试命令记录。
            {hasRuns ? <a href="#task-runs">查看运行记录</a> : null}
          </p>
        )}
      </div>
    </section>
  );
}
