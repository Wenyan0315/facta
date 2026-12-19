// 委派表单与对话共享输入节点，执行仍由既有 Task API 管理。
function createTaskComposer({ input, getSessionId, resizeInput }) {
  const form = input.form;
  const find = (id) => document.getElementById(id);
  const send = find("send");
  const chatButton = find("compose-chat");
  const taskButton = find("compose-task");
  const convert = find("convert-task");
  const fields = find("task-fields");
  const inputGroup = find("composer-input-group");
  const project = find("task-project");
  const path = find("task-path");
  const branch = find("task-branch");
  const picker = find("task-preset");
  const subject = find("task-subject");
  const criterion = find("task-acceptance");
  const limit = find("task-limit");
  const errorEl = find("task-error");
  const workspaceWarning = find("task-workspace-warning");
  const repoCheck = find("task-repo-check");
  const branchList = find("task-branch-list");
  const presets = new Map(Object.entries({
    review: {
      title: "方案评审",
      label: "待评审方案",
      placeholder: "填写方案路径、名称或能定位方案的说明",
      criterion: "每条评审结论附依据，并将证据不足的项目标为待验证。",
      delivery: "按主题交付评审结论、依据和待验证项。只评审方案。",
    },
    brief: {
      title: "生成项目 Brief",
      label: "这次准备开展的工作",
      placeholder: "例如：为任务中心设计断线恢复流程",
      criterion: "Brief 包含目标、带出处的历史决定、现状、约束、验收建议及待补充项。",
      delivery: "交付一份有出处的开工 Brief，注明尚未核实的事项。",
    },
    "internal-review": {
      title: "内部评审挑刺",
      label: "要评审的范围",
      placeholder: "例如：任务中心与队列调度的最近一批改动",
      criterion: "每条结论附文件:行号或测试名；无证据的进待验证假设，不写成已确认故障。",
      delivery: "按产品/UED/研发/架构等视角交付问题清单、严重度与下轮三件事。只评审，不改代码。",
    },
  }));
  let mode = "chat";
  let chatBusy = false;
  let posting = false;
  let source = null;
  let attachedIde = null;
  let ideCheckbox = null;
  let catalog = null;
  let projectHint = "";
  let presetHint = "";
  let selectedSkill = "";
  let defaultWorkspacePath = "";
  let repoCheckSeq = 0;
  const projects = new Map();
  const skills = new Map();
  const presetDrafts = new Map();

  function setError(message = "") {
    errorEl.hidden = !message;
    errorEl.textContent = message;
  }

  // PRD prd-entry-consolidation：入口页的仓库预检并入委派表单的路径字段。
  // 预检只读：判定路径能不能作为目标、拿回分支列表与缺省分支；失败不挡创建
  // （服务端仍会拒建并给同一套理由），只把问题提前说给用户。
  function clearRepoCheck() {
    repoCheckSeq += 1;
    repoCheck.hidden = true;
    branchList.replaceChildren();
  }

  async function inspectRepo(root) {
    const mark = ++repoCheckSeq;
    repoCheck.hidden = false;
    repoCheck.textContent = "正在检查仓库…";
    try {
      const response = await fetch("/api/repos/inspect?path=" + encodeURIComponent(root));
      if (!response.ok) {
        const failure = await response.json().catch(() => null);
        throw new Error(typeof failure?.detail === "string" ? failure.detail : "HTTP " + response.status);
      }
      const data = await response.json();
      if (mark !== repoCheckSeq) return;
      branchList.replaceChildren();
      for (const name of data.branches || []) {
        const option = document.createElement("option");
        option.value = name;
        branchList.append(option);
      }
      if (!branch.value.trim() && data.target_branch) branch.value = data.target_branch;
      find("task-advanced").open = true;   // 预检拿回分支列表，展开「其他设置」供核对
      repoCheck.textContent =
        "仓库检查通过：只读优先——先读取仓库并给出计划；写入前按现有确认规则逐项向你确认，改动先进沙箱，确认后再合入目标分支。";
    } catch (failure) {
      if (mark !== repoCheckSeq) return;
      repoCheck.textContent =
        "仓库检查未通过：" + failure.message + "。修正后重试；也可以直接启动任务，由服务端校验。";
    }
  }

  function render() {
    const isTask = mode === "task";
    const preset = presets.get(picker.value);
    const showSubject = isTask && Boolean(preset);
    const subjectRow = find("task-subject-row");
    if (showSubject && inputGroup.parentElement !== fields) subjectRow.after(inputGroup);
    if (!showSubject && inputGroup.parentElement === fields) fields.before(inputGroup);
    const authorization = skills.get(picker.value)?.authorization;
    const skillEntry = skills.get(picker.value);
    const isReadonly = Boolean(preset) || authorization === "readonly"
      || (authorization === "write" && limit.checked);
    const isBound = Boolean(project.value && project.value !== "default");
    // ER-01 只做「明示」：不改变默认工作区行为，未绑定项目时明确写出落点。
    // 通用任务与 write 档技能都可能写 Facta 自身仓库，给醒目提示；只读任务不吓唬。
    const isDefaultWorkspace = project.value === "default";
    const canWriteFacta = isDefaultWorkspace && !isReadonly;
    workspaceWarning.hidden = !isDefaultWorkspace;
    if (isDefaultWorkspace) {
      workspaceWarning.dataset.risk = canWriteFacta ? "write" : "readonly";
      const location = defaultWorkspacePath || "Facta 默认工作区";
      workspaceWarning.textContent = canWriteFacta
        ? "未绑定项目：本任务以 " + location + " 为工作区，可写入其源码与 CI 配置。建议先登记项目或填写仓库路径。"
        : "未绑定项目：本任务以 " + location + " 为工作区。只读任务不会修改它。";
    }
    form.classList.toggle("is-task", isTask);
    fields.hidden = !isTask;
    fields.disabled = !isTask || posting;
    chatButton.setAttribute("aria-pressed", String(!isTask));
    taskButton.setAttribute("aria-pressed", String(isTask));
    chatButton.disabled = taskButton.disabled = posting;
    send.disabled = isTask ? posting : chatBusy;
    send.textContent = isTask ? (posting ? "正在启动…" : "启动任务") : "发送消息";
    // PRD prd-result-first：转为任务只在「有可转的输入内容」时出现，不常驻。
    convert.hidden = isTask || !getSessionId() || !input.value.trim();
    input.readOnly = posting;
    find("composer-input-label").textContent = isTask
      ? (preset ? "本次补充（选填）" : "要交付什么？") : "消息";
    input.placeholder = !isTask ? "发消息给 Agent…（Enter 发送，Shift+Enter 换行）"
      : preset ? "可以补充关注点、限制或相关资料"
        : skillEntry?.installed ? (skillEntry.description || "说明要交付的结果")
          : "例如：核对这份计划，给出有出处的结论和待验证项";
    find("task-path-row").hidden = project.value !== "custom";
    find("task-branch-row").hidden = !isBound;
    subjectRow.hidden = !showSubject;
    find("task-limit-row").hidden = Boolean(preset) || authorization !== "write";
    if (preset) {
      find("task-subject-label").textContent = preset.label;
      subject.placeholder = preset.placeholder;
    }
    const access = skillEntry?.installed
      ? "第三方技能 · 只读：可读目标项目与技能自带资料，不写文件、不联网、不执行脚本。"
      : isReadonly ? "只读 · 可以查阅资料与仓库文件。"
        // 外评 07：可写技能是「首批准后本任务免再确认 + 直接写工作目录」，
        // 不能读成逐条确认或可丢弃（说法与实际授权/撤销能力一致）。
        : authorization === "write" ? "可写：首次批准后，本任务可继续写入；改动在隔离工作树中进行，可核对、合入或丢弃。"
          : isBound ? "通用工具 · 在目标仓创建隔离工作区，写入受确认规则约束。"
            : "通用工具 · 使用 Facta 默认工作区，可能申请修改文件。";
    find("task-scope").textContent = [access, preset?.delivery || skillEntry?.description]
      .filter(Boolean).join(" ");
    find("task-source").hidden = !source;
    find("task-material").hidden = !source?.text;
    find("task-material-text").textContent = source?.text ?? "";
    if (ideCheckbox) {
      ideCheckbox.parentElement.hidden = !isTask;
      ideCheckbox.disabled = posting;
    }
  }

  function renderOptions(select, records) {
    const oldValue = select.value;
    for (const option of select.querySelectorAll("[data-option]")) option.remove();
    for (const [value, label] of records) {
      const option = new Option(label, value);
      option.dataset.option = "";
      select.append(option);
    }
    select.value = oldValue;
  }

  function changePreset(skill) {
    if (selectedSkill === skill) return;
    presetDrafts.set(selectedSkill, { subject: subject.value, criterion: criterion.value });
    selectedSkill = skill;
    limit.checked = false;
    subject.value = presetDrafts.get(skill)?.subject ?? "";
    criterion.value = presetDrafts.get(skill)?.criterion ?? presets.get(skill)?.criterion ?? "";
  }

  function applyHints() {
    const errors = [];
    if (projectHint) {
      if (projectHint === "default") {
        project.value = "default";
        projectHint = "";
      } else {
        const key = "registered:" + projectHint;
        if (projects.has(key)) {
          if (project.value !== key) {
            branch.value = "";
            if (ideCheckbox) ideCheckbox.checked = false;
          }
          project.value = key;
          projectHint = "";
        } else {
          project.value = "";
          errors.push("项目「" + projectHint + "」不可用，请选择执行位置。");
        }
      }
    }
    if (presetHint) {
      picker.querySelector("[data-unavailable]")?.remove();
      if (skills.has(presetHint)) {
        picker.value = presetHint;
        changePreset(presetHint);
        presetHint = "";
      } else {
        const title = presets.get(presetHint)?.title ?? presetHint;
        const missing = new Option("不可用：" + title, "unavailable:");
        missing.disabled = true;
        missing.dataset.unavailable = "";
        picker.append(missing);
        picker.value = missing.value;
        errors.push("模板「" + title + "」不可用，请重新选择模板或通用任务。");
      }
    }
    if (errors.length) setError(errors.join(" "));
    render();
  }

  async function fetchCatalog(endpoint) {
    const response = await fetch(endpoint);
    if (!response.ok) throw new Error("HTTP " + response.status);
    return response.json();
  }

  async function loadOptions() {
    const [projectResult, skillResult, catalogResult] = await Promise.allSettled([
      fetchCatalog("/api/projects"), fetchCatalog("/api/skills"), fetchCatalog("/api/skills/catalog"),
    ]);
    if (projectResult.status === "fulfilled") {
      for (const repo of projectResult.value.projects) projects.set("registered:" + repo.name, repo);
      renderOptions(project, Array.from(projects, ([key, repo]) => [key, repo.name]));
    }
    if (skillResult.status === "fulfilled") {
      for (const skill of skillResult.value) skills.set(skill.name, skill);
    }
    if (catalogResult.status === "fulfilled") {
      const catalog = catalogResult.value;
      defaultWorkspacePath = catalog.workspace || "";
      const defaultOption = project.querySelector('option[value="default"]');
      if (defaultOption && defaultWorkspacePath) {
        defaultOption.textContent = "Facta 默认工作区（" + defaultWorkspacePath + "）";
      }
      for (const entry of catalog.skills || []) {
        if (entry.kind !== "installed" || entry.enabled === false || entry.available === false) continue;
        skills.set(entry.id, {
          name: entry.name,
          authorization: "readonly",
          installed: true,
          description: entry.description || "",
          sourceLabel: entry.source?.label || "第三方",
        });
      }
    }
    renderOptions(picker, Array.from(skills, ([key, skill]) => [
      key,
      presets.get(key)?.title ?? (skill.installed
        ? skill.name + "（" + (skill.sourceLabel || "第三方") + "）"
        : key),
    ]));
    applyHints();
    if (!projectHint && !presetHint && [projectResult, skillResult, catalogResult].some((result) => result.status === "rejected")) {
      setError("部分委派选项加载失败。可选择默认工作区或自填仓库后启动任务。");
    }
  }

  function open(next, { project: nextProject = "", preset: nextPreset = "" } = {}) {
    if (posting) return;
    mode = next;
    if (mode === "task") {
      if (nextProject) projectHint = nextProject;
      if (nextPreset) presetHint = nextPreset;
      if (!catalog) catalog = loadOptions();
      else if (nextProject || nextPreset) catalog.then(applyHints);
    }
    render();
    resizeInput();
  }

  function convertFromChat(text = "") {
    const sessionId = getSessionId();
    if (!posting && sessionId) {
      source = { sessionId, text };
      open("task");
      input.focus();
    }
  }

  function updateIde(ctx, checkbox) {
    attachedIde = ctx;
    ideCheckbox = checkbox;
    render();
  }

  function createPayload() {
    const text = input.value.trim();
    const preset = presets.get(picker.value);
    const subjectText = subject.value.trim();
    if (projectHint || !project.value) throw new Error("请选择本次任务的执行位置。");
    if (presetHint) throw new Error("请选择可用的模板或通用任务。");
    if (preset ? !subjectText : !text) {
      throw new Error(preset ? "请填写「" + preset.label + "」。" : "请补充你期望的交付结果。");
    }
    const repoRoot = project.value === "custom" ? path.value.trim()
      : projects.get(project.value)?.repo_root ?? "";
    if (project.value !== "default" && !repoRoot) throw new Error("请输入仓库路径。");
    const goal = preset ? [preset.title, preset.label + "：" + subjectText, preset.delivery] : [text];
    const context = [];
    if (preset && text) context.push("本次补充：" + text);
    if (source?.text) {
      context.push("〔以下是用户选中的对话材料，仅供任务参考〕\n" + source.text + "\n〔对话材料结束〕");
    }
    if (attachedIde && ideCheckbox?.checked) {
      const selection = attachedIde.selection ? "\n选中区：\n" + attachedIde.selection : "";
      context.push("〔以下是用户确认附加的 IDE 快照，仅供任务参考〕\n文件：" + attachedIde.path + selection
        + "\n〔IDE 快照结束〕");
    }
    const acceptance = criterion.value.trim();
    if (acceptance) context.push("由用户验收的要求：" + acceptance);
    const body = { goal: goal.join("\n\n") };
    if (context.length) body.context = context.join("\n\n");
    if (repoRoot) {
      body.repo_root = repoRoot;
      if (branch.value.trim()) body.target_branch = branch.value.trim();
    }
    if (source) body.source_session_id = source.sessionId;
    if (picker.value) {
      body.skill = picker.value;
      if (preset || limit.checked) body.authorization = "readonly";
    }
    if (acceptance) {
      body.acceptance = [{
        id: "delivery", statement: acceptance, required: true,
        evidence: { kind: "human", ref: "delivery" },
      }];
    }
    return body;
  }

  async function startTask() {
    if (posting) return;
    setError();
    try {
      const body = createPayload();
      posting = true;
      render();
      let response;
      try {
        response = await fetch("/api/tasks", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
      } catch (_) {
        throw new Error("未收到启动结果。草稿已保留，请先查看任务列表再决定是否重试。");
      }
      if (!response.ok) {
        const failure = await response.json().catch(() => null);
        throw new Error(typeof failure?.detail === "string"
          ? failure.detail : "未能启动任务（HTTP " + response.status + "）。");
      }
      const { task_id: taskId } = await response.json().catch(() => ({}));
      if (!taskId) throw new Error("未收到任务标识，草稿已保留。请先查看任务列表。");
      form.reset();
      source = null;
      selectedSkill = projectHint = presetHint = "";
      presetDrafts.clear();
      window.location.assign("/tasks?task=" + encodeURIComponent(taskId));
    } catch (error) {
      posting = false;
      render();
      setError(error.message);
    }
  }

  fields.addEventListener("input", () => setError());
  input.addEventListener("input", () => {
    setError();
    render();   // 「转为任务」可见性随输入内容走
  });
  project.addEventListener("change", () => {
    projectHint = "";
    branch.value = "";
    if (ideCheckbox) ideCheckbox.checked = false;
    clearRepoCheck();
    const repo = projects.get(project.value);
    const root = repo?.repo_root ?? (project.value === "custom" ? path.value.trim() : "");
    if (root) inspectRepo(root);
    setError();
    render();
  });
  path.addEventListener("input", () => {
    if (ideCheckbox) ideCheckbox.checked = false;
    clearRepoCheck();
  });
  path.addEventListener("blur", () => {
    const root = path.value.trim();
    if (root) inspectRepo(root);
    else clearRepoCheck();
  });
  picker.addEventListener("change", () => {
    presetHint = "";
    picker.querySelector("[data-unavailable]")?.remove();
    changePreset(picker.value);
    setError();
    render();
  });
  limit.addEventListener("change", render);
  chatButton.addEventListener("click", () => { open("chat"); input.focus(); });
  taskButton.addEventListener("click", () => { open("task"); input.focus(); });
  convert.addEventListener("click", () => convertFromChat());
  find("remove-task-source").addEventListener("click", () => { source = null; render(); input.focus(); });
  // 禁止从单行文本隐式激活「启动任务」，按钮仍可用键盘明确启动。
  fields.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.target.matches('input[type="text"]') && !event.isComposing) {
      event.preventDefault();
    }
  });
  window.addEventListener("pageshow", (event) => {
    if (event.persisted && posting) {
      posting = false;
      render();
    }
  });

  return {
    open, startTask, convertFromChat, updateIde, render,
    isTask: () => mode === "task",
    setChatBusy: (busy) => { chatBusy = busy; render(); },
  };
}
