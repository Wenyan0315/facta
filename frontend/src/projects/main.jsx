import { render } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import ProjectsPanel from "../tasks/ProjectsPanel.jsx";
import { fetchProjects, registerProject } from "../tasks/api.js";
import "./projects.css";

// 后端 400/409 是「能改」的失败：在原文后补下一步动作，避免只看到原因。
const PROJECT_ERROR_HINTS = [
  ["不是 Git 仓库", "请选择 Git 仓库的根目录，或先在该目录执行 git init 后再登记。"],
  ["禁止登记为项目", "请选择其他仓库；Facta 本仓恒走全局记忆。"],
  ["该仓库已登记为其他项目", "请直接使用已登记的项目，或换一个仓库目录。"],
  ["项目已登记", "换个项目名后再登记。"],
  ["repo_root 不存在", "请填写本机存在且可访问的目录。"],
];

function actionableProjectError(message) {
  const hint = PROJECT_ERROR_HINTS.find(([needle]) => message.includes(needle))?.[1]
    ?? "请检查项目名称与仓库目录后重试。";
  return `${message.replace(/。$/, "")}。${hint}`;
}

function Projects() {
  const [projects, setProjects] = useState(null);
  const [name, setName] = useState("");
  const [path, setPath] = useState("");
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [formError, setFormError] = useState("");
  const loadVersion = useRef(0);

  async function loadProjects() {
    const version = ++loadVersion.current;
    setLoadError("");
    try {
      const entries = await fetchProjects();
      if (version === loadVersion.current) setProjects(entries);
    } catch (error) {
      if (version === loadVersion.current) setLoadError(error.message);
    }
  }

  useEffect(() => { loadProjects(); }, []);

  async function register(event) {
    event.preventDefault();
    if (busy || projects === null || !name.trim() || !path.trim()) return;
    setBusy(true);
    setFormError("");
    try {
      const { project } = await registerProject({
        name: name.trim(),
        repo_root: path.trim(),
        require_git_workspace: true,
      });
      setProjects((previous) => [...(previous || []), project]);
      setName("");
      setPath("");
      await loadProjects();
    } catch (error) {
      setFormError(actionableProjectError(error.message));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div class="project-workbench">
      <header>
        <h1>项目</h1>
        <p>项目 = 本地 Git 仓库的登记名。任务在它的沙箱分支里干活，记忆按项目分开。登记后委派时可直接选择该项目，并沿用它的项目记忆。</p>
      </header>

      {loadError ? (
        <div class="project-workbench__feedback" role="alert">
          <span>项目列表加载失败：{loadError} 请确认服务仍在运行，然后点「重试」。</span>
          <button class="tp-btn" type="button" onClick={loadProjects}>重试</button>
        </div>
      ) : null}
      {projects === null && !loadError ? <p role="status">正在加载项目…</p> : null}
      {projects !== null ? <ProjectsPanel projects={projects} onChanged={loadProjects} /> : null}

      <form class="project-workbench__form" onSubmit={register} aria-labelledby="register-project-title">
        <h2 id="register-project-title">登记项目</h2>
        <div class="project-workbench__fields">
          <label>
            项目名称
            <input name="name" required value={name} onInput={(event) => setName(event.currentTarget.value)} />
          </label>
          <label>
            本地 Git 仓库目录
            <input name="repo_root" required value={path} onInput={(event) => setPath(event.currentTarget.value)} />
          </label>
        </div>
        {formError ? <p class="project-workbench__error" role="alert">{formError}</p> : null}
        <button class="tp-btn tp-btn-primary" type="submit" disabled={busy || projects === null || !name.trim() || !path.trim()}>
          {busy ? "正在登记…" : "登记项目"}
        </button>
      </form>
    </div>
  );
}

render(<Projects />, document.getElementById("projects-root"));
