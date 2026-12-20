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
  const all = Array.isArray(task.verifications) ? task.verifications : [];
  // 验收/交付只对当前候选负责（评测 P2-1）：旧候选上的检查记录不算本次交付的
  // 检查——否则「已验收」会与上一版留下的 2 条失败同屏，读起来自相矛盾。
  // 任务没有候选（历史数据）时不做新旧切分，行为与旧版一致。
  const currentCandidate = task.candidate || "";
  const isStale = (item) =>
    Boolean(currentCandidate && item.candidate && item.candidate !== currentCandidate);
  const verifs = all.filter((item) => !isStale(item));
  const stale = all.filter(isStale);
  const counts = Object.entries(VERIF_ZH).map(([result, label]) =>
    [label, verifs.filter((item) => item.result === result).length]);
  const summary = counts.filter(([, count]) => count).map(([label, count]) => `${count} ${label}`).join(" · ");
  const failed = verifs.some((item) => item.result === "failed");
  const allPassed = verifs.length > 0 && verifs.every((item) => item.result === "passed");
  const label = verifs.length === 0
    ? (stale.length ? "本版本未记录检查" : "未记录检查")
    : allPassed ? "检查已通过"
      : summary ? `检查：${summary}` : "检查结果未知";
  const cls = failed ? "failed" : allPassed ? "done" : "pending";

  return (
    <section class="task-panel task-checks-panel" id="task-checks" data-testid="task-checks"
      aria-labelledby="task-checks-title">
      <header class="task-panel__head">
        <div>
          <strong id="task-checks-title">检查与测试</strong>
          <small>命令与结果来自任务记录；未运行或跳过不会写成通过，只读巡检（git status 等）不算检查。</small>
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
            {stale.length ? "本版本还没有检查记录。" : "未记录检查。本任务没有留下检查或测试命令记录。"}
            {hasRuns ? <a href="#task-runs">查看运行记录</a> : null}
          </p>
        )}
        {stale.length ? (
          <div data-testid="task-check-stale">
            <p class="muted" data-testid="task-check-stale-note">
              旧版本检查（{stale.length} 条，不代表本次交付）：
            </p>
            {stale.map((item, index) => (
              <div class="tp-billing-row task-check-row" data-testid="task-check-stale-row"
                data-result={item.result || "not_run"} key={index}>
                <span class={`task-badge ${item.result === "passed" ? "done" : item.result === "failed" ? "failed" : "pending"}`}>
                  {VERIF_ZH[item.result] || item.result || "未运行"}
                </span>
                <span>{item.name || "（未命名检查）"}</span>
                <span class="muted">旧版本 {short(item.candidate)}</span>
                <span class="muted">{fmtTime(item.time)}</span>
              </div>
            ))}
          </div>
        ) : null}
      </div>
    </section>
  );
}
