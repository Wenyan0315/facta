// 技能管理页（Spec C）：上传 ZIP / 已安装。精选、链接安装与来源设置随后续 PR 接入。
// 所有「能否安装 / 能否运行 / 权限边界」的判定都在后端；本页只做诚实呈现，
// 不把 skill 正文当 HTML 渲染（<pre> 文本），也不把 allowed-tools 当授权。
import { useEffect, useState } from "preact/hooks";
import {
  disableSkill,
  enableSkill,
  fetchCatalog,
  installSkill,
  uninstallSkill,
  uploadZip,
} from "./api.js";

const TABS = [
  ["discover", "发现技能"],
  ["installed", "已安装"],
];

function bytes(size) {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}

function PreviewModal({ preview, busy, error, onInstall, onClose }) {
  return (
    <div class="skill-modal" id="skill-preview" role="dialog" aria-modal="true" aria-labelledby="skill-preview-title">
      <div class="skill-modal__card">
        <header>
          <div>
            <h2 id="skill-preview-title">{preview.name}</h2>
            <p>{preview.description}</p>
          </div>
          <button class="tp-btn" type="button" onClick={onClose} aria-label="关闭预览">关闭</button>
        </header>

        <dl class="skill-meta">
          <div><dt>来源</dt><dd>{preview.source?.label || preview.source?.kind || "未知"}</dd></div>
          <div><dt>版本</dt><dd>{preview.version}</dd></div>
          <div><dt>文件</dt><dd>{preview.files?.length || 0} 个</dd></div>
          <div><dt>技能资源</dt><dd>{preview.resources?.length ? preview.resources.join("、") : "无"}</dd></div>
        </dl>

        <section class="skill-permissions">
          <h3>运行权限（Facta 固定授予）</h3>
          <ul>{(preview.permissions || []).map((item) => <li>{item}</li>)}</ul>
          {preview.requested_tools?.length ? (
            <p class="skill-note">
              包内 allowed-tools 声明：{preview.requested_tools.join("、")}（只展示，不授予权限）
            </p>
          ) : null}
          {preview.dependencies?.length ? (
            <p class="skill-warn">运行依赖：{preview.dependencies.join("、")}（首版不执行）</p>
          ) : null}
          {preview.compatible ? (
            <p class="skill-ok">兼容性检查通过：可启用并创建只读任务。</p>
          ) : (
            <p class="skill-warn" role="alert">
              不兼容：{preview.compatibility_reason}。可以仅安装并保持停用，安装后不会运行。
            </p>
          )}
        </section>

        <details class="skill-md">
          <summary>查看 SKILL.md 原文</summary>
          <pre>{preview.skill_md}</pre>
        </details>

        {error ? <p class="skill-error" role="alert">{error}</p> : null}
        <footer>
          <button
            class="tp-btn tp-btn-primary"
            id="skill-install-enable"
            type="button"
            disabled={busy || !preview.compatible}
            onClick={() => onInstall("enable")}
          >安装并启用</button>
          <button
            class="tp-btn"
            id="skill-install-disabled"
            type="button"
            disabled={busy}
            onClick={() => onInstall("disable_only")}
          >仅安装，先停用</button>
        </footer>
      </div>
    </div>
  );
}

export default function App() {
  const [tab, setTab] = useState("discover");
  const [catalog, setCatalog] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState(null);
  const [previewError, setPreviewError] = useState("");

  async function refresh() {
    setError("");
    try {
      setCatalog(await fetchCatalog());
    } catch (err) {
      setError(err.message);
    }
  }

  useEffect(() => { refresh(); }, []);

  const installed = (catalog?.skills || []).filter((item) => item.kind === "installed");
  const enabledInstalled = installed.filter((item) => item.enabled && item.available);
  const limits = catalog?.limits || {};

  async function run(action, successText) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await action();
      if (successText) setNotice(successText);
      await refresh();
      return result;
    } catch (err) {
      setError(err.taskIds?.length
        ? `${err.message}（任务：${err.taskIds.join("、")}）`
        : err.message);
      throw err;
    } finally {
      setBusy(false);
    }
  }

  async function handleUpload(event) {
    const file = event.currentTarget.files?.[0];
    if (!file) return;
    setPreviewError("");
    try {
      setPreview(await run(() => uploadZip(file)));
    } catch {
      /* run 已呈现错误 */
    } finally {
      event.currentTarget.value = "";
    }
  }

  async function handleInstall(mode) {
    if (!preview) return;
    setPreviewError("");
    try {
      const entry = await run(
        () => installSkill(preview.preview_id, mode),
        mode === "enable" ? "已安装并启用。" : "已安装，保持停用。",
      );
      setPreview(null);
      setTab("installed");
      if (entry?.already_installed) setNotice("该来源与内容已安装，未重复登记。");
    } catch (err) {
      setPreviewError(err.message);
    }
  }

  async function handleToggle(entry) {
    await run(
      () => (entry.enabled ? disableSkill(entry.id) : enableSkill(entry.id)),
      entry.enabled ? "已停用。" : "已启用。",
    ).catch(() => {});
  }

  async function handleUninstall(entry) {
    if (!window.confirm(`卸载「${entry.name}」？已结束任务的历史仍保留名称/来源/版本。`)) return;
    try {
      await run(() => uninstallSkill(entry.id), "已卸载。");
    } catch {
      setTab("installed");
    }
  }

  return (
    <div class="skill-workbench">
      <header class="skill-workbench__head">
        <div>
          <h1>技能</h1>
          <p>安装标准 SKILL.md 技能包。第三方技能只能读目标项目与自带资料，不写文件、不联网、不执行脚本。</p>
        </div>
        <a class="tp-btn" id="skill-sample" href="/api/skills/sample.zip">下载示例 ZIP</a>
      </header>

      <nav class="skill-tabs" aria-label="技能管理分区">
        {TABS.map(([key, label]) => (
          <button
            key={key}
            type="button"
            class={tab === key ? "active" : ""}
            aria-current={tab === key ? "page" : undefined}
            onClick={() => setTab(key)}
          >{label}{key === "installed" && installed.length ? `（${installed.length}）` : ""}</button>
        ))}
      </nav>

      {error ? <p class="skill-error" role="alert">{error}</p> : null}
      {notice ? <p class="skill-ok" role="status">{notice}</p> : null}
      {catalog === null && !error ? <p role="status">正在加载技能目录…</p> : null}

      {tab === "discover" ? (
        <section class="skill-discover">
          <div class="skill-panel">
            <h2>上传 ZIP</h2>
            <p class="skill-note">
              包内根目录或唯一顶层目录需有 SKILL.md。压缩 ≤ {bytes(limits.zip_bytes || 0)}，
              解包 ≤ {bytes(limits.unpacked_bytes || 0)}，条目 ≤ {limits.entries || 0} 个。
            </p>
            <label class="tp-btn" for="skill-upload">
              选择 ZIP 并预览
              <input id="skill-upload" type="file" accept=".zip,application/zip"
                hidden onChange={handleUpload} disabled={busy} />
            </label>
          </div>
        </section>
      ) : null}

      {tab === "installed" ? (
        <section class="skill-installed">
          {!installed.length ? (
            <div class="skill-panel">
              <p>还没有安装第三方技能。先去「发现技能」上传 ZIP 预览安装。</p>
              <button class="tp-btn" type="button" onClick={() => setTab("discover")}>去发现技能</button>
            </div>
          ) : installed.map((entry) => (
            <article class="skill-panel skill-installed__row" key={entry.id} data-skill-id={entry.id}>
              <div>
                <div class="skill-card__title">
                  <h2>{entry.name}</h2>
                  <span class={entry.enabled ? "skill-badge ok" : "skill-badge"}>
                    {entry.enabled ? "已启用" : "已停用"}
                  </span>
                  {!entry.available ? <span class="skill-badge warn">文件缺失</span> : null}
                </div>
                <p>{entry.description}</p>
                <p class="skill-note">
                  来源：{entry.source?.label || "未知"}
                  {entry.source?.commit ? ` · 提交 ${entry.source.commit.slice(0, 12)}` : ""}
                  {" · "}版本：{entry.version} · 文件：{entry.files?.length || 0} 个
                </p>
                <p class="skill-note">权限：{(entry.permissions || []).join("；")}</p>
              </div>
              <div class="skill-actions">
                <button class="tp-btn" type="button" disabled={busy}
                  data-action={entry.enabled ? "disable" : "enable"}
                  onClick={() => handleToggle(entry)}>{entry.enabled ? "停用" : "启用"}</button>
                {entry.enabled && entry.available ? (
                  <a class="tp-btn tp-btn-primary" data-action="create-task"
                    href={`/?compose=task&preset=${encodeURIComponent(entry.id)}`}>用此技能创建任务</a>
                ) : null}
                <button class="tp-btn danger" type="button" data-action="uninstall" disabled={busy}
                  onClick={() => handleUninstall(entry)}>卸载</button>
              </div>
            </article>
          ))}
          {enabledInstalled.length ? (
            <p class="skill-note">启用中的第三方技能会出现在任务表单的技能选择里。</p>
          ) : null}
        </section>
      ) : null}

      {preview ? (
        <PreviewModal
          preview={preview}
          busy={busy}
          error={previewError}
          onInstall={handleInstall}
          onClose={() => { setPreview(null); setPreviewError(""); }}
        />
      ) : null}
    </div>
  );
}
