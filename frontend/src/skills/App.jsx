// 技能管理页（Spec C）：上传 ZIP / 精选 / 链接安装 / 已安装 / 来源设置。
// 所有「能否安装 / 能否运行 / 权限边界」的判定都在后端；本页只做诚实呈现，
// 不把 skill 正文当 HTML 渲染（<pre> 文本），也不把 allowed-tools 当授权。
import { useEffect, useState } from "preact/hooks";
import {
  addSource,
  deleteSource,
  disableSkill,
  enableSkill,
  fetchCatalog,
  fetchMarket,
  installSkill,
  previewSource,
  setSourceEnabled,
  uninstallSkill,
  uploadZip,
} from "./api.js";

const TABS = [
  ["discover", "发现技能"],
  ["installed", "已安装"],
  ["sources", "来源设置"],
];

const SOURCE_LABEL = {
  curated: "精选",
  skills_sh: "skills.sh",
  github: "GitHub",
};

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
  const [market, setMarket] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [busyText, setBusyText] = useState("");
  const [query, setQuery] = useState("");
  const [link, setLink] = useState("");
  const [candidates, setCandidates] = useState(null);
  const [candidatePath, setCandidatePath] = useState("");
  const [preview, setPreview] = useState(null);
  const [previewError, setPreviewError] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [sourceLabel, setSourceLabel] = useState("");

  async function refresh() {
    setError("");
    try {
      const [nextCatalog, nextMarket] = await Promise.all([fetchCatalog(), fetchMarket()]);
      setCatalog(nextCatalog);
      setMarket(nextMarket);
    } catch (err) {
      setError(`技能目录加载失败：${err.message}。请刷新页面重试。`);
    }
  }

  useEffect(() => { refresh(); }, []);

  const installed = (catalog?.skills || []).filter((item) => item.kind === "installed");
  const enabledInstalled = installed.filter((item) => item.enabled && item.available);
  const curated = (market?.curated || []).filter(
    (item) => !query.trim() || `${item.name} ${item.description}`.toLowerCase().includes(query.trim().toLowerCase()),
  );
  const limits = catalog?.limits || market?.limits || {};

  async function run(action, successText, busyLabel = "正在处理…") {
    setBusy(true);
    setBusyText(busyLabel);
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
      setBusyText("");
    }
  }

  async function handleUpload(event) {
    const file = event.currentTarget.files?.[0];
    if (!file) return;
    setPreviewError("");
    try {
      const next = await run(() => uploadZip(file), "", "正在解析 ZIP…");
      setPreview(next);
      setCandidates(null);
    } catch {
      /* run 已呈现错误 */
    } finally {
      event.currentTarget.value = "";
    }
  }

  async function handlePreviewLink() {
    if (!link.trim()) return;
    setPreviewError("");
    try {
      const next = await run(
        () => previewSource({ kind: "github", url: link.trim() }), "", "正在预览链接…");
      if (next.candidates?.length) {
        setCandidates(next);
        setCandidatePath(next.candidates[0]?.path || "");
        setPreview(null);
      } else {
        setCandidates(null);
        setPreview(next);
      }
    } catch {
      /* run 已呈现错误 */
    }
  }

  async function handleCandidatePreview() {
    try {
      const next = await run(
        () => previewSource({ kind: "github", url: link.trim(), path: candidatePath }),
        "", "正在预览所选目录…");
      if (next.candidates?.length) {
        setCandidates(next);
      } else {
        setPreview(next);
        setCandidates(null);
      }
    } catch {
      /* run 已呈现错误 */
    }
  }

  async function handleInstall(mode) {
    if (!preview) return;
    setPreviewError("");
    try {
      const entry = await run(
        () => installSkill(preview.preview_id, mode),
        mode === "enable" ? "已安装并启用。" : "已安装，保持停用。",
        mode === "enable" ? "正在安装并启用…" : "正在安装…",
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
      entry.enabled ? "正在停用技能…" : "正在启用技能…",
    ).catch(() => {});
  }

  async function handleUninstall(entry) {
    if (!window.confirm(`卸载「${entry.name}」？已结束任务的历史仍保留名称/来源/版本。`)) return;
    try {
      await run(() => uninstallSkill(entry.id), "已卸载。", "正在卸载技能…");
    } catch {
      setTab("installed");
    }
  }

  async function handleAddSource(event) {
    event.preventDefault();
    if (!sourceUrl.trim()) return;
    try {
      await run(
        () => addSource(sourceUrl.trim(), sourceLabel.trim()), "来源已添加。", "正在保存来源…");
      setSourceUrl("");
      setSourceLabel("");
    } catch {
      /* run 已呈现错误 */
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
      {busyText ? <p class="skill-note" role="status">{busyText}</p> : null}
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

          <div class="skill-panel">
            <h2>从链接安装</h2>
            <p class="skill-note">支持 GitHub 技能目录（…/tree/&lt;分支&gt;/&lt;目录&gt;）和可唯一映射的 skills.sh 条目。</p>
            <div class="skill-inline">
              <input id="skill-link" value={link} placeholder="https://github.com/owner/repo/tree/main/skills/foo"
                onInput={(event) => setLink(event.currentTarget.value)} />
              <button class="tp-btn tp-btn-primary" id="skill-preview-link" type="button"
                disabled={busy || !link.trim()} onClick={handlePreviewLink}>预览</button>
            </div>
            {candidates ? (
              <div class="skill-candidates" role="group" aria-label="选择技能目录">
                <p>仓库里找到多个技能目录，请选择要预览的一个：</p>
                {candidates.candidates.map((item) => (
                  <label key={item.path}>
                    <input type="radio" name="candidate" value={item.path}
                      checked={candidatePath === item.path}
                      onChange={() => setCandidatePath(item.path)} />
                    <strong>{item.name}</strong>
                    <span>{item.path}</span>
                  </label>
                ))}
                <button class="tp-btn" type="button" disabled={busy || !candidatePath}
                  onClick={handleCandidatePreview}>预览所选目录</button>
              </div>
            ) : null}
          </div>

          <div class="skill-panel">
            <div class="skill-inline">
              <h2>精选</h2>
              <input id="skill-search" value={query} placeholder="按名称/用途筛选"
                onInput={(event) => setQuery(event.currentTarget.value)} />
            </div>
            <div class="skill-cards">
              {curated.map((item) => (
                <article class="skill-card" key={item.id} data-skill-id={item.id}>
                  <div class="skill-card__title">
                    <h3>{item.name}</h3>
                    <span class={item.verified ? "skill-badge ok" : "skill-badge"} id={`curated-${item.id}`}>
                      {item.verified ? "离线示例已验证" : "兼容性待验证"}
                    </span>
                  </div>
                  <p>{item.description}</p>
                  <p class="skill-note">来源：{item.source?.label} · 许可：{item.license || "未知"}</p>
                  {item.verified ? (
                    <button class="tp-btn tp-btn-primary" type="button" disabled={busy}
                      onClick={() => run(
                        () => previewSource({ kind: "curated", id: item.id }),
                        "", "正在载入精选预览…",
                      ).then(setPreview).catch(() => {})}>预览安装</button>
                  ) : (
                    <a class="tp-btn" href={item.source?.url} target="_blank" rel="noreferrer">去仓库查看</a>
                  )}
                </article>
              ))}
              {!curated.length ? (
                <div class="skill-note">
                  <span>没有匹配的精选条目。</span>
                  {query.trim() ? (
                    <button class="tp-btn" type="button" onClick={() => setQuery("")}>清空筛选</button>
                  ) : null}
                </div>
              ) : null}
            </div>
          </div>
        </section>
      ) : null}

      {tab === "installed" ? (
        <section class="skill-installed">
          {!installed.length ? (
            <div class="skill-panel">
              <p>还没有安装第三方技能。先去「发现技能」上传 ZIP 或从链接预览。</p>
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
                {!entry.available ? (
                  <p class="skill-note">
                    技能文件缺失，当前无法启用或创建任务；请卸载后重新安装。
                  </p>
                ) : null}
              </div>
              <div class="skill-actions">
                {entry.available ? (
                  <button class="tp-btn" type="button" disabled={busy}
                    data-action={entry.enabled ? "disable" : "enable"}
                    onClick={() => handleToggle(entry)}>{entry.enabled ? "停用" : "启用"}</button>
                ) : null}
                {entry.enabled && entry.available ? (
                  <a class="tp-btn tp-btn-primary" data-action="create-task"
                    href={`/chat?compose=task&preset=${encodeURIComponent(entry.id)}`}>用此技能创建任务</a>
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

      {tab === "sources" ? (
        <section class="skill-sources">
          <div class="skill-panel">
            <h2>来源</h2>
            <p class="skill-note">内置来源可停用；自定义来源只接受公开 GitHub 仓库地址。</p>
            <ul class="skill-source-list">
              {(market?.sources || []).map((source) => (
                <li key={source.id} data-source-id={source.id}>
                  <div>
                    <strong>{source.label}</strong>
                    <span class="skill-note"> · {SOURCE_LABEL[source.kind] || source.kind}
                      {source.url ? ` · ${source.url}` : ""}</span>
                  </div>
                  <div class="skill-actions">
                    <button class="tp-btn" type="button" disabled={busy}
                      onClick={() => run(() => setSourceEnabled(source.id, !source.enabled),
                        source.enabled ? "来源已停用。" : "来源已启用。",
                        "正在更新来源…").catch(() => {})}>
                      {source.enabled ? "停用" : "启用"}
                    </button>
                    {source.builtin ? null : (
                      <button class="tp-btn danger" type="button" disabled={busy}
                        onClick={() => run(() => deleteSource(source.id), "来源已删除。",
                          "正在删除来源…").catch(() => {})}>删除</button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          </div>
          <form class="skill-panel" onSubmit={handleAddSource}>
            <h2>添加 GitHub 来源</h2>
            <div class="skill-inline">
              <input id="source-url" value={sourceUrl} required
                placeholder="https://github.com/owner/repo"
                onInput={(event) => setSourceUrl(event.currentTarget.value)} />
              <input id="source-label" value={sourceLabel} placeholder="显示名（可选）"
                onInput={(event) => setSourceLabel(event.currentTarget.value)} />
              <button class="tp-btn tp-btn-primary" type="submit" disabled={busy || !sourceUrl.trim()}>添加</button>
            </div>
          </form>
          <div class="skill-panel">
            <h2>外部目录</h2>
            <p class="skill-note">想浏览更多社区技能？可从外部目录找到 GitHub 链接后回来粘贴安装。</p>
            <a class="tp-btn" href={market?.external_url || "https://skills.sh"} target="_blank" rel="noreferrer">
              打开 skills.sh
            </a>
          </div>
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
