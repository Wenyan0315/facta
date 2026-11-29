import { render } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import ProjectsPanel from "../tasks/ProjectsPanel.jsx";
import { fetchProjects, registerProject } from "../tasks/api.js";
import "./projects.css";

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
      setFormError(error.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div class="project-workbench">
      <header>
        <h1>项目</h1>
        <p>登记常用的本地仓库。委派时可直接选择该项目，并沿用它的项目记忆。</p>
      </header>

      {loadError ? (
        <div class="project-workbench__feedback" role="alert">
          <span>项目列表加载失败：{loadError}</span>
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
