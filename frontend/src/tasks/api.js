// API 封装：fetch + 状态检查，错误如实上抛（怎么呈现归调用方）。
//
// ADR 118 §2：本页数据源从 Run 换轨到 Task——`GET /api/tasks` 是一等视图，
// Run 降为任务卡展开后的下钻。写路径大部分复用 M1/M3 既有端点（cancel/resume/
// steer/confirm/tasks）；线五①起新增任务沙箱收口两端点（worktree）。
async function unwrap(resp) {
  if (!resp.ok) {
    // 后端错误体两种形状：HTTPException = {detail:"中文理由"}；
    // pydantic 校验 = {detail:[{...}]}。原样上抛（118 §2：不重写校验文案）。
    let detail = `HTTP ${resp.status}`;
    try {
      const body = await resp.json();
      if (typeof body.detail === "string") detail = body.detail;
      else if (body.detail) detail = JSON.stringify(body.detail);
    } catch {
      /* 非 JSON 响应体：保留状态码文案 */
    }
    const err = new Error(detail);
    err.status = resp.status;   // 调用方按状态码分流（如 settle 409 = 预览失效）
    throw err;
  }
  return resp.json();
}

const get = (url) => fetch(url).then(unwrap);
const post = (url, body) =>
  fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  }).then(unwrap);
const put = (url, body) =>
  fetch(url, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  }).then(unwrap);
const del = (url) => fetch(url, { method: "DELETE" }).then(unwrap);

// ---- 读 ----
export const fetchTasks = () => get("/api/tasks");
export const fetchRuns = () => get("/api/runs");   // Run 下钻摘要（既有契约不动）
export const fetchTaskBilling = (taskId) => get(`/api/tasks/${taskId}/billing`);
export const fetchTaskWorktree = (taskId) => get(`/api/tasks/${taskId}/worktree`);
export const fetchSubtasks = (taskId) => get(`/api/tasks/${taskId}/subtasks`);
export const fetchSubtaskSummaries = () => get("/api/subtask-summaries");
export const fetchProjects = async () => (await get("/api/projects")).projects;
export const fetchSkillCatalog = () => get("/api/skills/catalog");
// P0-05 第三批：Coding 入口页预检仓库路径（只读），失败原因与创建任务同一套。
export const inspectRepo = (path) => get(`/api/repos/inspect?path=${encodeURIComponent(path)}`);

// ---- 写 ----
// ADR 121：Coding 入口页发起任务复用这一个既有端点，不新增执行路径。
export const createTask = (body) => post("/api/tasks", body);
export const cancelTask = (taskId) => post(`/api/tasks/${taskId}/cancel`);
// 归档（PRD prd-task-archive.md）：只对已结束任务开放，幂等；归档不是关闭，
// 恢复只清 archived_at，任务按原状态回到「已结束」。
export const archiveTask = (taskId) => post(`/api/tasks/${taskId}/archive`);
export const restoreTask = (taskId) => post(`/api/tasks/${taskId}/restore`);
export const resumeTask = (taskId, text = "") => post(`/api/tasks/${taskId}/resume`, { text });
export const confirmTaskAcceptance = (task, criterionId, status) =>
  post(`/api/tasks/${task.task_id}/acceptance/${encodeURIComponent(criterionId)}/confirm`, {
    status,
    expected_run_id: task.run_ids?.at(-1) || "",
    expected_candidate: task.candidate || "",
  });
export const steerRun = (runId, text) => post(`/api/runs/${runId}/steer`, { text });
export const confirmRun = (runId, approve) => post(`/api/runs/${runId}/confirm`, { approve });
// P1 审批项（按项裁决，优先于旧布尔端点）：查询按 task/run 过滤；裁决幂等
// （重复裁决回原裁决，异参 409）。带与原项不同的 arguments/target = 编辑后
// 裁决 → 后端生成新待审版本（原项 superseded），返回体 message 注明。
export const fetchApprovals = (taskId, runId) =>
  get(`/api/approvals?${new URLSearchParams({ ...(taskId && { task_id: taskId }), ...(runId && { run_id: runId }) })}`);
// args/target 用 undefined 区分「不改」（缺省不发该键）与「改成空值」（照发）——
// 编辑清空 target 也是一次改参，要走新版本链，不能被当成「没改」
export const decideApproval = (id, approved, args, target) =>
  post(`/api/approvals/${id}/decision`, {
    approved,
    ...(args !== undefined ? { arguments: args } : {}),
    ...(target !== undefined ? { target } : {}),
  });
// settle 带 candidate 钉预览版本（S2-3 候选比对，不一致后端回 409）；缺省不发该键
export const settleTaskWorktree = (taskId, action, candidate) =>
  post(`/api/tasks/${taskId}/worktree`, { action, ...(candidate ? { candidate } : {}) });
export const registerProject = (body) => post("/api/projects", body);
export const putProject = (name, body) => put(`/api/projects/${encodeURIComponent(name)}`, body);
// PROD-12：只移除登记（仅当 repo_root 不存在时后端才接受 409 之外的结果），
// 记忆桶与磁盘数据一概不动；路径恢复后同名重新登记即可继续用原有记忆。
export const deleteProject = (name) => del(`/api/projects/${encodeURIComponent(name)}`);
// R5 PR4a：子任务恢复带 expected_attempt（CAS 防误操作）+ operation_id（幂等键）；
// 409 = 另一操作进行中或状态已变 —— 调用方刷新列表后由人决定是否重试，不自动重发
export const resumeSubtask = (taskId, subtaskId, expectedAttempt, operationId) =>
  post(`/api/tasks/${taskId}/subtasks/${subtaskId}/resume`, {
    expected_attempt: expectedAttempt,
    operation_id: operationId,
  });
export const retrySubtask = (taskId, subtaskId, expectedAttempt, operationId) =>
  post(`/api/tasks/${taskId}/subtasks/${subtaskId}/retry`, {
    expected_attempt: expectedAttempt,
    operation_id: operationId,
  });
