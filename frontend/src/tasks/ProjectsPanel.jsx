// ProjectsPanel（ADR 118 §5）：项目设置**并入 `/tasks` 页的折叠区块**，不新建
// 第八个 FW 入口。唯一操作 = 记忆归属模式切换（PUT /api/projects/{name}），
// 兑现 ADR 114 明裁「切换入口进项目设置」——此前双模式只能 curl 切。
//
// 114 红线：往**工作仓**写目录须显式同意 ⇒ 切到就地式时先出确认行（含
// 「连旧三桶一起搬过去」勾选），点确认才发 PUT。切回集中式不写工作仓，直接发。
import { useState } from "preact/hooks";
import { putProject } from "./api.js";

export const MODE_ZH = {
  centralized: "集中式（data/projects/<名>/learned）",
  "in-repo": "就地式（<工作仓>/.facta/learned）",
};

function actionableSwitchError(message) {
  if (message.includes("项目未登记")) return "项目已不在登记表中，请刷新页面后重试。";
  return `${message.replace(/。$/, "")}。请确认工作仓目录存在且可写，然后重试。`;
}

export default function ProjectsPanel({ projects, onChanged }) {
  // asking = 正在等显式确认的那条项目名；一次只问一个（写工作仓是重动作）
  const [asking, setAsking] = useState(null);
  const [migrate, setMigrate] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  const doSwitch = async (name, mode, opts = {}) => {
    setBusy(true);
    setErr(null);
    try {
      await putProject(name, { memory_mode: mode, ...opts });
      setAsking(null);
      onChanged?.();
    } catch (e) {
      setErr(actionableSwitchError(e.message));   // 400/404 都补下一步，不猜也不静默
    } finally {
      setBusy(false);
    }
  };

  return (
    <details class="tp-projects" data-testid="projects-panel" open>
      <summary>已登记项目（{(projects || []).length}）</summary>
      {err ? <div class="tp-err" role="alert">{err}</div> : null}
      {(projects || []).length === 0 ? (
        <p class="muted">
          还没有登记项目。在下方填写项目名称和本地 Git 仓库目录；登记后，委派任务时可直接选择，并沿用它的项目记忆。
        </p>
      ) : null}
      {(projects || []).map((p) => (
        <div class="tp-project" key={p.name}>
          <div class="tp-project-head">
            <strong>{p.name}</strong>
            <span class="muted">{p.repo_root}</span>
            <span class="tp-chip">{MODE_ZH[p.memory_mode] || p.memory_mode}</span>
          </div>
          <div class="muted tp-project-path">记忆：{p.learned_path}</div>
          <div class="tp-actions">
            <a class="tp-btn" href={`/?${new URLSearchParams({ compose: "task", project: p.name })}`}>委派任务</a>
            <a class="tp-btn" href={`/tasks?${new URLSearchParams({ project: p.name })}`}>查看任务</a>
          </div>

          {p.memory_mode === "centralized" ? (
            asking === p.name ? (
              <div class="tp-confirm-row">
                <div class="tp-warn">
                  切到就地式会把项目记忆写进<strong>工作仓内的 .facta/learned/</strong>（git 可见）。
                  这是写操作，需要你确认；确认后仍可从本页切回集中式，已写入工作仓的文件不会被删除。
                </div>
                <label class="tp-ide">
                  <input
                    type="checkbox"
                    checked={migrate}
                    onChange={(e) => setMigrate(e.target.checked)}
                  />
                  连集中式旧三桶一起搬过去（复制，不删原件）
                </label>
                <div class="tp-actions">
                  <button class="tp-btn" disabled={busy} onClick={() => setAsking(null)}>
                    算了
                  </button>
                  <button
                    class="tp-btn tp-btn-danger"
                    disabled={busy}
                    onClick={() =>
                      doSwitch(p.name, "in-repo", { migrate, confirm_repo_write: true })
                    }
                  >
                    {busy ? "切换中…" : "确认切换"}
                  </button>
                </div>
              </div>
            ) : (
              <button class="tp-btn" disabled={busy} onClick={() => { setAsking(p.name); setMigrate(true); }}>
                切到就地式
              </button>
            )
          ) : (
            <button class="tp-btn" disabled={busy} onClick={() => doSwitch(p.name, "centralized")}>
              切回集中式
            </button>
          )}
        </div>
      ))}
    </details>
  );
}
