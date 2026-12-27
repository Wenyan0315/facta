// 用户可见状态：done 只是「执行结束」，不等于交付已验收。
// 只读任务没有可交付产物，单独标注，也不再计入任务中心的「执行结束」指标。
export const isVerifiedDone = (task) =>
  task.status === "done" && task.outcome_evidence === "verified";

// 当前候选上有没有失败的检查（评测 P2-1）：有就不许只写「已验收」——「已验收」
// 与「检查 1 通过 2 失败」同屏读起来自相矛盾。旧候选上的失败不算（那是上一版
// 的现场，检查面板另有「旧版本检查」一栏）。任务没有候选时不切分（历史数据）。
export const hasFailedCurrentCheck = (task) => {
  const current = task.candidate || "";
  return (Array.isArray(task.verifications) ? task.verifications : []).some(
    (item) => item.result === "failed"
      && (!current || !item.candidate || item.candidate === current),
  );
};

// 主 Agent 任务（未选技能）服务端恒报 readonly，但写入由逐次确认把关——
// 它可写、可能产生交付物，不能按只读任务标注或计数（外评 2026-12-23 B5）。
// 只读只认「选了技能且档位是只读」。
export const isReadonlyTask = (task) =>
  Boolean(task.skill) && task.authorization === "readonly";

export function doneStatusLabel(task) {
  if (isVerifiedDone(task)) {
    return hasFailedCurrentCheck(task) ? "已验收（有检查失败）" : "已验收";
  }
  if (isReadonlyTask(task)) return "执行结束（只读）";
  return "执行结束（未验收）";
}
