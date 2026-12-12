// AcceptancePanel（R2/R3 前端验收展示）：任务卡里的「验收结果」区块。
//
// 数据源全部来自 `Task.to_dict` 既有字段：`acceptance`（契约：items 里有
// id/statement/required/evidence.kind）、`acceptance_results`（逐条判定行）、
// `risk_level`、`outcome_evidence`。前端只做呈现与 join，不重算判定——
// 门的三分（pass/fail/pending）与候选失效铁律在服务端。
//
// 文案铁律（p1-spec-acceptance-verifier §5 / R3 组合规则 4）：
// - 无契约任务明示「未设置验收」，存量 done 任务不得显示成「验收通过」；
// - 「证据不足 / 未运行」与「失败」分开显示，不折叠成同一种红；
// - 面板里的状态只陈述后端判定，不根据运行状态推断验收结论。
import { useState } from "preact/hooks";
import { confirmTaskAcceptance } from "./api.js";

const STATUS_ZH = {
  passed: "通过",
  failed: "失败",
  insufficient_evidence: "证据不足",
  not_run: "未运行",
};
// 徽标配色沿用 task-badge 既有变体：通过=done，失败=failed，证据不足=blocked，未运行=pending
const STATUS_CLS = {
  passed: "done",
  failed: "failed",
  insufficient_evidence: "blocked",
  not_run: "pending",
};
const KIND_ZH = {
  command: "命令",
  file: "文件",
  candidate: "候选",
  artifact: "产物",
  human: "人工",
};

// IR-20261201-15：顺序以服务端为唯一真值源——契约 `items` 与
// `acceptance_results` 都由服务端按契约 ordinal 返回，前端按返回顺序逐条渲染，
// 不再在展示层重排（只有一套顺序，API 读数与界面读数一致，导出也不会分叉）。

// 验收结论（三态分列里的「验收结果」）：只读 outcome_evidence，不自行推导
export function acceptanceChip(task) {
  if (!task.acceptance) {
    return task.outcome_evidence === "legacy_unverified"
      ? { label: "未设置验收（存量任务）", cls: "pending" }
      : { label: "未设置验收", cls: "pending" };
  }
  const ev = task.outcome_evidence || "";
  // R3 补：派生契约的结论用「证据」措辞，与用户显式设置的验收区分开
  if (task.acceptance.derived) {
    if (ev === "verified") return { label: "证据已确认", cls: "done" };
    if (ev === "unverified:failed") return { label: "证据未通过", cls: "failed" };
    return { label: "需确认证据", cls: "pending" };
  }
  if (ev === "verified") return { label: "通过", cls: "done" };
  if (ev === "unverified:failed") return { label: "未通过", cls: "failed" };
  if (ev === "unverified:incomplete") return { label: "未完成", cls: "pending" };
  return { label: "待判定", cls: "pending" };
}

export function awaitingAcceptance(task) {
  return task.status === "waiting-steer" && (
    task.outcome_evidence === "unverified:incomplete" || task.outcome_evidence === "unverified:failed"
  );
}

export default function AcceptancePanel({ task, onChanged }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const contract = task.acceptance;
  const results = Array.isArray(task.acceptance_results) ? task.acceptance_results : [];
  const items = contract?.items || [];
  const derived = Boolean(contract?.derived);
  const byId = new Map(results.map((r) => [r.criterion_id, r]));
  const chip = acceptanceChip(task);
  const pending = chip.label === "未完成";
  const awaiting = awaitingAcceptance(task);
  const showRows = open || awaiting;

  async function decide(criterion, status) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await confirmTaskAcceptance(task, criterion, status);
      await onChanged?.();
    } catch (failure) {
      setError(failure.message);
      if (failure.status === 409) await onChanged?.();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div class="tp-billing" data-testid="acceptance-panel">
      <div class="tp-meta" style="align-items:center">
        <span class="detail-muted">交付验收</span>
        <span class={`task-badge ${chip.cls}`} data-testid="acceptance-verdict">
          {chip.label}
        </span>
        <span class="tp-chip">风险 {task.risk_level || "—"}</span>
        {derived ? (
          <span class="tp-chip" data-testid="acceptance-derived-mark">自动要求证据</span>
        ) : null}
        {items.length && !awaiting ? (
          <button
            class="tp-btn tp-btn-mini"
            onClick={() => setOpen(!open)}
            data-testid="acceptance-toggle"
          >
            {open ? "收起验收明细" : "验收明细"}
          </button>
        ) : null}
      </div>

      {/* 无契约：如实说「未设置」，不拿运行完成冒充验收通过 */}
      {!contract ? (
        <p class="muted detail-muted" data-testid="acceptance-none">
          本任务未设置验收要求。
        </p>
      ) : null}
      {/* 有契约但尚未判定（在飞）：只陈述「待判定」，不预判结果 */}
      {contract && !results.length ? (
        <p class="muted detail-muted" data-testid="acceptance-unjudged">
          验收尚未判定（任务仍在运行或未到收尾）。
        </p>
      ) : null}
      {derived ? (
        <div class="tp-hint" data-testid="acceptance-derived-hint">
          <strong>这条任务需要带证据才算完成。</strong>
          {" "}本任务风险等级为 V2（涉及写入、命令执行或合入），系统已自动要求一次人工确认。
          请先核对上方检查记录和交付物：结果正确就点下方「确认通过」；
          结果不对就点「标记未通过」并说明原因，任务会保持待处理。
        </div>
      ) : pending ? (
        <div class="tp-hint" data-testid="acceptance-incomplete">
          结果已生成，核对下方判据和已有证据后可完成验收。
        </div>
      ) : null}

      {error ? <p class="tp-err" role="alert">{error}</p> : null}
      {showRows
        ? items.map((item) => {
            const row = byId.get(item.id) || {};
            const status = row.status;
            const canDecide = awaiting && item.evidence?.kind === "human" && status && status !== "passed";
            return (
              <div
                class="tp-billing-row"
                data-testid="acceptance-row"
                data-status={status || "unjudged"}
                key={item.id}
              >
                <span class={`task-badge ${STATUS_CLS[status] || "pending"}`}>
                  {item.evidence?.kind === "human" && status === "not_run"
                    ? "待确认"
                    : STATUS_ZH[status] || "待判定"}
                </span>
                <span>
                  {item.id} · {item.required ? "必需" : "可选"} ·{" "}
                  {KIND_ZH[item.evidence?.kind] || item.evidence?.kind || "—"}
                </span>
                <span class="muted" style="word-break:break-all">{item.statement}</span>
                <span class="muted" style="word-break:break-all">
                  {row.detail || "尚未判定"}
                  {row.source && row.source !== "legacy" ? `（${row.source}）` : ""}
                </span>
                {canDecide ? (
                  <div class="tp-actions task-acceptance-actions">
                    <button class="tp-btn tp-btn-primary" type="button" disabled={busy}
                      onClick={() => decide(item.id, "passed")}>确认通过</button>
                    <button class="tp-btn" type="button" disabled={busy || status === "failed"}
                      onClick={() => decide(item.id, "failed")}>标记未通过</button>
                  </div>
                ) : null}
              </div>
            );
          })
        : null}
    </div>
  );
}
