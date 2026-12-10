// 用户可见状态：done 只是「执行结束」，不等于交付已验收。
// 只读任务没有可交付产物，单独标注，也不再计入任务中心的「执行结束」指标。
export const isVerifiedDone = (task) =>
  task.status === "done" && task.outcome_evidence === "verified";

export function doneStatusLabel(task) {
  if (isVerifiedDone(task)) return "已验收";
  if (task.authorization === "readonly") return "执行结束（只读）";
  return "执行结束（未验收）";
}
