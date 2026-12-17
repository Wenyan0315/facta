// 任务状态的中文原文：列表卡、详情页头与进度流水共用一套，避免三处各写一份。
export const STATUS_ZH = {
  queued: "排队中",
  running: "执行中",
  "waiting-approval": "待你处理",
  "waiting-steer": "待补充",
  blocked: "需要你",
  done: "完成",
  failed: "执行中断",
  cancelled: "已取消",
};

// 用户可见状态：done 只是「执行结束」，不等于交付已验收。
// 只读任务没有可交付产物，单独标注，也不再计入任务中心的「执行结束」指标。
export const isVerifiedDone = (task) =>
  task.status === "done" && task.outcome_evidence === "verified";

// 主 Agent 任务（未选技能）服务端恒报 readonly，但写入由逐次确认把关——
// 它可写、可能产生交付物，不能按只读任务计数或标注。只读只认技能档位。
export const isReadonlyTask = (task) =>
  Boolean(task.skill) && task.authorization === "readonly";

export function doneStatusLabel(task) {
  if (isVerifiedDone(task)) return "已验收";
  if (isReadonlyTask(task)) return "执行结束（只读）";
  return "执行结束（未验收）";
}
