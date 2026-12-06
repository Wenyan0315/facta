// 技能管理页 API：目录/精选/预览/安装/来源。错误如实上抛，409 带任务清单。
async function unwrap(resp) {
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    let taskIds = [];
    try {
      const body = await resp.json();
      if (typeof body.detail === "string") detail = body.detail;
      else if (body.detail?.message) {
        detail = body.detail.message;
        taskIds = body.detail.task_ids || [];
      } else if (body.detail) detail = JSON.stringify(body.detail);
    } catch {
      /* 非 JSON：保留状态码 */
    }
    const error = new Error(detail);
    error.status = resp.status;
    error.taskIds = taskIds;
    throw error;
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
const del = (url) => fetch(url, { method: "DELETE" }).then(unwrap);

export const fetchCatalog = () => get("/api/skills/catalog");
export const fetchMarket = () => get("/api/skills/market");

export const uploadZip = (file) =>
  fetch("/api/skills/upload", {
    method: "POST",
    headers: { "Content-Type": "application/zip", "X-Filename": file.name },
    body: file,
  }).then(unwrap);

export const previewSource = (source) => post("/api/skills/preview", { source });
export const installSkill = (previewId, mode) =>
  post("/api/skills/install", { preview_id: previewId, mode });
export const enableSkill = (id) => post(`/api/skills/${encodeURIComponent(id)}/enable`);
export const disableSkill = (id) => post(`/api/skills/${encodeURIComponent(id)}/disable`);
export const uninstallSkill = (id) => del(`/api/skills/${encodeURIComponent(id)}`);

export const addSource = (url, label = "") => post("/api/skills/sources", { url, label });
export const setSourceEnabled = (id, enabled) =>
  post("/api/skills/sources", { id, enabled });
export const deleteSource = (id) => del(`/api/skills/sources/${encodeURIComponent(id)}`);
