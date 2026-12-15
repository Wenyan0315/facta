// Facta Web 壳（S2b v1）——对话视图前端，零构建链

const messagesEl = document.getElementById("messages");
const inputEl = document.getElementById("input");
const cancelEl = document.getElementById("cancel");
const sessionListEl = document.getElementById("session-list");
const newSessionBtn = document.getElementById("new-session");
const ideCtxEl = document.getElementById("ide-ctx");
const taskComposer = createTaskComposer({ input: inputEl, getSessionId: () => currentSessionId, resizeInput });

let ideCtx = null;            // 服务端 IDE 信箱现值（null = 空槽）；「所见即所送」的唯一凭据
let ideReadVersion = 0;

let currentSessionId = null;  // 「当前会话」是前端概念（S8a）：后端不再有 active 特例
let currentRunId = null;      // 可见会话的 in-flight Run；切走即脱钩，Run 在后端照跑
let currentSource = null;     // 当前 EventSource
let sessionBusy = false;      // 会话切换 in-flight：防双击造成回放交错
let sendingChat = false;
let sessionMetas = [];        // 最近一次 /api/sessions 结果（running 标记要查它）
let pendingText = "";         // 当前 assistant 回合累积的流式文本
let currentTextEl = null;     // 当前正在累积文本的元素（工具卡片后会重置）
let rafPending = false;

// ---- 渲染基础 ----

function scrollBottom() { messagesEl.scrollTop = messagesEl.scrollHeight; }

function escapeHtml(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

// ---- Markdown 渲染 ----
// 流式中用 textContent（快，pre-wrap 保换行）；终态渲染一次 md。
// 用户输入与工具结果永远 textContent——不可信内容不进 innerHTML。
// XSS 修复（评审修复轮）：assistant 消息同样是不可信内容（模型可能复述
// 外部网页/用户输入里的恶意 HTML——assistant 身份≠内容安全）。两道防线：
// ① escape-before-parse：HTML 标签全部变文本（md 语法不受影响），
//    script/onerror 注入面结构性消失；② 渲染后 <a> 协议白名单，
//    挡 javascript: 链接（escape 不影响 href 内容）。零新依赖。
if (window.marked) marked.setOptions({ gfm: true, breaks: true });

function sanitizeLinks(el) {
  el.querySelectorAll("a[href]").forEach((a) => {
    const href = a.getAttribute("href") || "";
    if (!/^(https?:|mailto:|#)/i.test(href)) a.removeAttribute("href");
  });
}

function renderMarkdown(el, text) {
  if (window.marked && text) {
    el.innerHTML = marked.parse(escapeHtml(text));
    sanitizeLinks(el);
    el.classList.add("md-rendered");   // 关掉 pre-wrap：换行交给 md 的 <br>
  } else el.textContent = text || "";
}

function scheduleRender() {
  // rAF 节流：网络高频收 text.delta，界面一帧合并画一次
  if (rafPending) return;
  rafPending = true;
  requestAnimationFrame(() => {
    rafPending = false;
    if (currentTextEl) currentTextEl.textContent = pendingText;
    scrollBottom();
  });
}

function newTextEl(turn) {
  const el = document.createElement("div");
  el.className = "bubble assistant";
  turn.appendChild(el);
  currentTextEl = el;
  pendingText = "";
  return el;
}

function addUser(text) {
  messagesEl.querySelector(".empty-hint")?.remove();
  const el = document.createElement("div");
  el.className = "bubble user";
  el.textContent = text;
  addTaskMaterialAction(el, text);
  messagesEl.appendChild(el);
  scrollBottom();
}

function addTaskMaterialAction(bubble, text) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "message-task-action";
  button.textContent = "用作任务材料";
  button.addEventListener("click", () => taskComposer.convertFromChat(text));
  bubble.appendChild(button);
}

function addAssistantTurn() {
  const turn = document.createElement("div");
  turn.className = "assistant-turn";
  messagesEl.appendChild(turn);
  newTextEl(turn);
  return turn;
}

function addToolCard(turn, name, rawArgs) {
  currentTextEl = null;   // 工具卡片会打断文本流，之后文本另起新元素
  const card = document.createElement("div");
  card.className = "tool-card";

  let title = name;
  try {
    const args = JSON.parse(rawArgs || "{}");
    if (name === "write_note" || name.includes("write")) title = `写入文件 ${args.filename || ""}`;
  } catch (_) { /* arguments 非 JSON 时保持原名 */ }

  const nameEl = document.createElement("div");
  nameEl.className = "tool-name";
  nameEl.textContent = "🔧 " + title;
  const resultEl = document.createElement("div");
  resultEl.className = "tool-result";
  card.appendChild(nameEl);
  card.appendChild(resultEl);
  turn.appendChild(card);
  scrollBottom();
  return resultEl;
}

// ---- 事件源与 Run 生命周期 ----

// ---- L2 确认弹窗（S4b）----
const confirmModal = document.getElementById("confirm-modal");
const confirmToolEl = document.getElementById("confirm-tool");
const confirmArgsEl = document.getElementById("confirm-args");

// kind（ADR 118 §3）：确认的语义类别，来自 confirm.request 事件载荷。
// 缺省空串 = 普通确认（run_command 动态停 / make_plan 人审），文案区直接隐藏 ⇒
// 既有确认逐像素不变；write 档任务首写停传 "write-auth"，多一行授权语义说明
// （117 观察 3：此前用户批准时不知道「批准的是本任务的写授权」）。
const CONFIRM_KIND_NOTE = {
  "write-auth": "本任务写授权：批准后本任务后续写操作免停（拒绝则保持只读）。",
};

function showConfirm(runId, tool, args, kind = "") {
  confirmToolEl.textContent = "工具：" + tool;
  const kindEl = document.getElementById("confirm-kind");
  const note = CONFIRM_KIND_NOTE[kind] || "";
  kindEl.textContent = note;
  kindEl.hidden = !note;
  // 事件里的 arguments 已是对象（SSE JSON 解析过）；字符串形态仅防御性兜底。
  // 验收踩坑：拿对象去 JSON.parse → 异常 → catch 里对象直进 textContent →
  // 弹窗显示 [object Object]，命令全文没露给用户（裁决依据缺失）
  let obj = args;
  if (typeof args === "string") {
    try { obj = JSON.parse(args || "{}"); } catch (_) { obj = { command: args }; }
  }
  const pretty = (obj && obj.command) || JSON.stringify(obj ?? {}, null, 2);
  confirmArgsEl.textContent = pretty;
  confirmModal.classList.remove("hidden");
  document.getElementById("confirm-approve").onclick = () => decideConfirm(runId, true);
  document.getElementById("confirm-reject").onclick = () => decideConfirm(runId, false);
}

function hideConfirm() {
  confirmModal.classList.add("hidden");
}

async function decideConfirm(runId, approve) {
  hideConfirm();   // 先收窗：裁决已落子，后端 resolved 事件随后也会到（幂等）
  await fetch(`/api/runs/${runId}/confirm`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approve }),
  });
}

function detachStream() {
  // 脱钩可见会话的事件流（收尾、切会话都走这里）。Run 在后端照跑——
  // 切回来时按 session 查 in-flight Run 重挂，SSE 从 seq 0 全量重放本轮。
  if (currentSource) { currentSource.close(); currentSource = null; }
  currentRunId = null;
  hideConfirm();
  cancelEl.disabled = false;
  cancelEl.textContent = "取消";
  cancelEl.classList.add("hidden");
  updateChatAvailability();
}

function onDone() {
  detachStream();
  loadSessions();   // 标题是收尾时才补的（settle_session），Run 结束要刷清单
}

function setupEventSource(runId, turn) {
  const source = new EventSource(`/api/runs/${runId}/events`);
  currentSource = source;
  let pendingResultEl = null;
  // 收尾提示（S8a）：补标题 + 增量固化都要调 LLM，终态前有几秒静默——
  // 显式说出来，别让人以为是卡死。终态到达即撤掉。
  let settlingEl = null;
  const clearSettling = () => { if (settlingEl) { settlingEl.remove(); settlingEl = null; } };

  source.addEventListener("text.delta", (e) => {
    pendingText += JSON.parse(e.data).data.delta || "";
    scheduleRender();
  });

  source.addEventListener("tool.started", (e) => {
    const d = JSON.parse(e.data).data;
    pendingResultEl = addToolCard(turn, d.name, d.arguments);
  });

  source.addEventListener("tool.result", (e) => {
    const d = JSON.parse(e.data).data;
    if (pendingResultEl) pendingResultEl.textContent = d.result || "";
    pendingResultEl = null;
    newTextEl(turn);   // 工具结果之后，模型继续说话从新文本开始
  });

  source.addEventListener("max_rounds", () => {
    const el = document.createElement("div");
    el.className = "tool-card";
    el.textContent = "已达到工具调用轮数上限，强制结束本轮";
    turn.appendChild(el);
    scrollBottom();
  });

  source.addEventListener("stuck", () => {
    const el = document.createElement("div");
    el.className = "tool-card";
    el.textContent = "检测到原地重复调用，已停止本轮——可换个说法或缩小任务重试";
    turn.appendChild(el);
    scrollBottom();
  });

  // L2 确认（S4b）：request 弹窗 → resolved 收窗。事件按 seq 序到达，
  // 断线重放时 request 无 resolved 配对则弹窗自然重现（确认不丢）。
  source.addEventListener("confirm.request", (e) => {
    const d = JSON.parse(e.data).data;
    showConfirm(runId, d.tool, d.arguments, d.kind);   // 118 §3：kind 承载授权语义文案
  });
  source.addEventListener("confirm.resolved", () => hideConfirm());

  source.addEventListener("error", (e) => {
    if (!e.data) return;   // 原生 EventSource 网络错误（无 data），交给 onerror
    const d = JSON.parse(e.data).data;
    const el = document.createElement("div");
    el.className = "tool-card";
    el.style = "background:#fee2e2;border-color:#fecaca;";
    el.textContent = "[模型不可用] " + (d.message || "");
    turn.appendChild(el);
    scrollBottom();
  });

  source.addEventListener("run.settling", () => {
    settlingEl = document.createElement("div");
    settlingEl.className = "tool-card";
    settlingEl.textContent = "正在整理这段对话…";
    turn.appendChild(settlingEl);
    scrollBottom();
  });

  // ADR 122：崩溃恢复的系统分隔（独立灰条，不伪装成用户消息）。
  // run.resumed 在 heal 之后、本轮文本之前到达；刷新后由历史加载的
  // 「继续」提示条复原，不依赖事件重放。
  source.addEventListener("run.resumed", (e) => {
    const d = JSON.parse(e.data).data || {};
    const el = document.createElement("div");
    el.className = "tool-card";
    el.style = "background:#f1f5f9;border-color:#e2e8f0;color:#475569;";
    const attempt = Number(d.attempt) || 1;
    el.textContent = `上次执行被中断，已从中断处继续（第 ${attempt} 次恢复）。已完成的操作不会重做。`;
    turn.appendChild(el);
    scrollBottom();
  });

  source.addEventListener("run.completed", () => {
    // 终态渲染 markdown：流式中纯文本，收尾一次性成稿
    if (currentTextEl && pendingText) {
      renderMarkdown(currentTextEl, pendingText);
      addTaskMaterialAction(currentTextEl, pendingText);
    }
    clearSettling();
    onDone();
  });
  source.addEventListener("run.failed", () => { clearSettling(); onDone(); });
  source.addEventListener("run.cancelled", () => {
    clearSettling();
    const el = document.createElement("div");
    el.className = "tool-card";
    el.textContent = "已取消本轮";
    turn.appendChild(el);
    scrollBottom();
    onDone();
  });
  source.onerror = () => { clearSettling(); onDone(); };   // EventSource 网络层错误（与业务 error 事件区分）
}

function updateChatAvailability() {
  taskComposer.setChatBusy(Boolean(sendingChat || sessionBusy || currentRunId));
}

function showSendError(message) {
  const error = document.createElement("div");
  error.className = "tool-card";
  error.setAttribute("role", "alert");
  error.textContent = message;
  messagesEl.appendChild(error);
  scrollBottom();
}

async function send() {
  const draft = inputEl.value;
  const text = draft.trim();
  // 可见会话的 Run 串行，切换到其他会话或委派可以独立工作。
  if (!text || sendingChat || sessionBusy || currentRunId) return;
  const context = ideCtx;
  const payload = currentSessionId ? { text, session_id: currentSessionId } : { text };
  payload.ide_context = context !== null;
  sendingChat = true;
  updateChatAvailability();
  try {
    const resp = await fetch("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const body = await resp.json().catch(() => null);
      showSendError(typeof body?.detail === "string" ? body.detail : "消息发送失败，请重试。");
      return;
    }
    const data = await resp.json();
    currentRunId = data.run_id;
    currentSessionId = data.session_id;
    rememberSessionUrl(currentSessionId);
    if (!taskComposer.isTask() && inputEl.value === draft) {
      inputEl.value = "";
      resizeInput();
    }
    if (context && context === ideCtx) setIdeCtx(null);
    document.querySelectorAll(".resume-hint").forEach((el) => el.remove());   // ADR 122：用户已用新消息接管
    addUser(text);
    cancelEl.classList.remove("hidden");
    setupEventSource(data.run_id, addAssistantTurn());
    loadSessions();
  } catch (_) {
    showSendError("未收到发送结果。草稿已保留，请查看对话后决定是否重试。");
  } finally {
    sendingChat = false;
    updateChatAvailability();
  }
}

// ---- 会话列表 / 切回 / 新会话 / 历史加载 ----

async function loadSessions() {
  try {
    sessionMetas = await (await fetch("/api/sessions")).json();
    sessionListEl.innerHTML = "";
    if (sessionMetas.length === 0) {
      sessionListEl.innerHTML = '<li class="muted">暂无历史会话</li>';
      return [];
    }
    for (const s of sessionMetas) {
      const li = document.createElement("li");
      const isCurrent = s.id === currentSessionId;
      if (isCurrent) {
        li.classList.add("current");   // 当前会话高亮（纯前端概念，后端不存 active）
        li.title = "当前会话";
      } else {
        li.title = "点击切到此会话";
        li.addEventListener("click", () => selectSession(s.id));
      }
      const titleEl = document.createElement("div");
      titleEl.className = "session-title";
      // ▶ = 该会话有 Run 在跑（多会话并发：切走的那段可能还在后台跑）
      titleEl.textContent = (isCurrent ? "● " : "") + (s.running ? "▶ " : "") + s.title;
      li.appendChild(titleEl);
      if (s.time) {   // 时间标签由 id（时间戳）解析：小字第二行
        const timeEl = document.createElement("div");
        timeEl.className = "session-time";
        timeEl.textContent = s.time;
        li.appendChild(timeEl);
      }
      // 行内操作（2026-09-17 体验轮）：fork、重命名、删除。S8a 起没有
      // 「active 不能删」的特例，但在跑的会话后端会 409（worker 独占这段
      // 对话）⇒ 重命名/删除按钮直接不给；fork 只读源、快照安全（085），
      // running 会话也给（ADR 093）。按钮 stopPropagation，不触发 li 的切换
      const actions = document.createElement("div");
      actions.className = "session-actions";
      const forkBtn = document.createElement("button");
      forkBtn.type = "button";
      forkBtn.textContent = "⎇";
      forkBtn.title = "fork 副本（换个思路重来）";
      forkBtn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const resp = await fetch(`/api/sessions/${encodeURIComponent(s.id)}/fork`, { method: "POST" });
        if (!resp.ok) return;   // 404/409 等：清单下次刷新自然跟上，不打扰
        const { id } = await resp.json();
        await loadSessions();
        await selectSession(id);   // fork 是为了换思路，切过去才符合直觉
      });
      actions.appendChild(forkBtn);
      if (!s.running) {
        const renameBtn = document.createElement("button");
        renameBtn.type = "button";
        renameBtn.textContent = "✎";
        renameBtn.title = "重命名";
        renameBtn.addEventListener("click", (e) => { e.stopPropagation(); startSessionRename(li, s); });
        actions.appendChild(renameBtn);
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.textContent = "×";
        delBtn.title = "删除";
        delBtn.addEventListener("click", async (e) => {
          e.stopPropagation();
          if (!confirm(`删除会话「${s.title}」？不可恢复。`)) return;
          await fetch(`/api/sessions/${encodeURIComponent(s.id)}`, { method: "DELETE" });
          if (s.id === currentSessionId) {   // 删的是眼前这段：视图回空态
            detachStream();
            currentSessionId = null;
            rememberSessionUrl(null);
            loadTaskBacklink(null);
            taskComposer.render();
            emptyHint("开始新的对话吧");
          }
          loadSessions();
        });
        actions.appendChild(delBtn);
      }
      li.appendChild(actions);
      sessionListEl.appendChild(li);
    }
    return sessionMetas;
  } catch (_) {
    sessionListEl.innerHTML = '<li class="muted">加载会话失败</li>';
    return [];
  }
}

function startSessionRename(li, s) {
  // 行内编辑（与待办同款交互）：标题换成输入框，Enter 保存 / Esc 取消 / 失焦保存
  const titleEl = li.querySelector(".session-title");
  if (!titleEl) return;
  const editor = document.createElement("input");
  editor.type = "text";
  editor.className = "session-edit";
  editor.value = s.title;
  titleEl.replaceWith(editor);
  editor.focus();
  editor.select();
  let done = false;
  const finish = async (save) => {
    if (done) return;
    done = true;
    const value = editor.value.trim();
    if (save && value && value !== s.title) {
      await fetch(`/api/sessions/${encodeURIComponent(s.id)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: value }),
      });
    }
    loadSessions();   // 重新渲染（无论存否都还原为列表态）
  };
  editor.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { e.preventDefault(); finish(false); }
  });
  editor.addEventListener("blur", () => finish(true));
}

function emptyHint(text) {
  messagesEl.innerHTML = "";
  const el = document.createElement("div");
  el.className = "muted empty-hint";
  el.textContent = text;
  messagesEl.appendChild(el);
}

async function loadMessages(sid) {  // 历史回放：指定会话的 user/assistant 轮（system/tool 轮后端已过滤）
  try {
    const response = await fetch(`/api/sessions/${encodeURIComponent(sid)}/messages`);
    if (!response.ok) throw new Error("会话不可用");
    const msgs = await response.json();
    messagesEl.innerHTML = "";
    for (const m of msgs) {
      if (m.role === "user") addUser(m.content);
      else {
        const turn = addAssistantTurn();
        const bubble = turn.querySelector(".bubble");
        renderMarkdown(bubble, m.content);
        addTaskMaterialAction(bubble, m.content);
      }
    }
    if (msgs.length === 0) emptyHint("开始新的对话吧");
    scrollBottom();
  } catch (_) {
    emptyHint("历史加载失败，可直接开始新对话");
  }
}

// ADR 122：最新一次执行是「已中断」时，在中断位置给提示条与「继续」。
// 文案对齐 PRD §4/§5（关闭灰度时说「未开启」，有放弃原因时如实带上）。
async function maybeShowResumeHint(sid) {
  try {
    const runs = await (await fetch(`/api/runs?session_id=${encodeURIComponent(sid)}`)).json();
    const latest = runs[0];
    if (!latest || latest.status !== "interrupted") return;
    const bar = document.createElement("div");
    bar.className = "tool-card resume-hint";
    bar.style = "background:#f1f5f9;border-color:#e2e8f0;color:#475569;display:flex;gap:8px;align-items:center;";
    const span = document.createElement("span");
    const reason = (latest.resume && latest.resume.reason) || "";
    span.textContent = reason.includes("未开启")
      ? "自动续跑未开启；上次执行被中断，可手动继续。"
      : `上次执行被中断。${reason ? reason + "，" : ""}可手动继续。`;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = "继续";
    btn.addEventListener("click", () => resumeRun(latest.run_id, bar, btn));
    bar.appendChild(span);
    bar.appendChild(btn);
    messagesEl.appendChild(bar);
    scrollBottom();
  } catch (_) { /* 提示条是增强：清单不可读时不打扰用户 */ }
}

async function resumeRun(runId, bar, btn) {
  btn.disabled = true;
  try {
    const resp = await fetch(`/api/runs/${runId}/resume`, { method: "POST" });
    const body = await resp.json().catch(() => null);
    if (!resp.ok) {
      btn.disabled = false;
      showSendError(typeof body?.detail === "string" ? body.detail : "继续失败，请重试。");
      return;
    }
    bar.remove();
    const note = document.createElement("div");
    note.className = "tool-card";
    note.textContent = "已继续上次执行。";
    messagesEl.appendChild(note);
    currentRunId = body.run_id;
    cancelEl.classList.remove("hidden");
    setupEventSource(body.run_id, addAssistantTurn());
    loadSessions();
  } catch (_) {
    btn.disabled = false;
    showSendError("未收到继续结果，请稍后重试。");
  }
}

function rememberSessionUrl(sid) {
  const url = new URL(window.location.href);
  if (url.searchParams.get("session") !== sid) url.searchParams.delete("task");
  if (sid) url.searchParams.set("session", sid);
  else url.searchParams.delete("session");
  window.history.replaceState(null, "", url);
}

async function loadTaskBacklink(sid) {
  const context = document.getElementById("chat-task-context");
  context.hidden = true;
  const taskId = new URLSearchParams(window.location.search).get("task");
  if (!taskId || !sid) return;
  try {
    const response = await fetch("/api/tasks/" + encodeURIComponent(taskId));
    if (!response.ok) return;
    const task = await response.json();
    if (task.session_id === sid && currentSessionId === sid) {
      document.getElementById("back-to-task").href = "/tasks?task=" + encodeURIComponent(taskId);
      context.hidden = false;
    }
  } catch (_) { /* 任务不可用时保留普通会话。 */ }
}

// 切换会话（S8a）：纯前端换视图，后端没有 switch 端点了——「当前会话」不再
// 是服务端状态，切走的那段若在跑就让它后台跑完（这就是多会话并发的意义）。
async function selectSession(sid) {
  if (sid === currentSessionId) return;
  if (sessionBusy || sendingChat) return;
  sessionBusy = true;
  updateChatAvailability();
  try {
    detachStream();             // 旧流脱钩（Run 不受影响），新会话从零开始渲染
    currentSessionId = sid;
    rememberSessionUrl(sid);
    loadTaskBacklink(sid);
    await loadMessages(sid);
    await loadSessions();       // 高亮跟上，running 标记也刷新一次
    await attachIfRunning(sid);
    await maybeShowResumeHint(sid);   // ADR 122：已中断的最新执行可手动继续
  } finally {
    sessionBusy = false;
    updateChatAvailability();
  }
}

// 切到一个仍在跑的会话：查它的 in-flight Run 并重挂事件流。新建的 EventSource
// 不带 Last-Event-ID ⇒ 后端从 seq 0 全量重放，本轮内容一件不落。
const IN_FLIGHT = ["pending", "running", "waiting_approval"];

async function attachIfRunning(sid) {
  const meta = sessionMetas.find((s) => s.id === sid);
  if (!meta || !meta.running) return;
  try {
    const runs = await (await fetch(`/api/runs?session_id=${encodeURIComponent(sid)}`)).json();
    const live = runs.find((r) => IN_FLIGHT.includes(r.status));
    if (!live) return;
    currentRunId = live.run_id;
    cancelEl.classList.remove("hidden");
    setupEventSource(live.run_id, addAssistantTurn());
  } catch (_) { /* 重挂失败：历史已在屏，不打断用户 */ }
}

async function newSession() {
  if (sessionBusy || sendingChat) return;
  sessionBusy = true;
  updateChatAvailability();
  try {
    // 不再需要「有任务在跑就不许新开」的守卫：旧会话的 Run 后台照跑
    const resp = await fetch("/api/sessions", { method: "POST" });
    if (!resp.ok) { alert(await resp.text()); return; }
    const id = (await resp.json()).id;
    detachStream();
    currentSessionId = id;
    rememberSessionUrl(id);
    loadTaskBacklink(id);
    taskComposer.open("chat");
    emptyHint("开始新的对话吧");
    await loadSessions();       // 空会话也进清单（刚点的新建不该凭空消失）
  } finally {
    sessionBusy = false;
    updateChatAvailability();
  }
}

// ---- 键盘习惯 ----
// 对话 Enter 发送；委派保留换行，通过显式按钮启动。
inputEl.addEventListener("keydown", (e) => {
  if (!taskComposer.isTask() && e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    send();
  }
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !taskComposer.isTask() && currentRunId) cancelEl.click();
});

// 多行自适应（2026-09-17 体验轮）：随内容长高，封顶后内部滚动。
// 先 height:auto 再读 scrollHeight——不归零会取到旧高度的较大值，只增不减
function resizeInput() {
  inputEl.style.height = "auto";
  inputEl.style.height = Math.min(inputEl.scrollHeight, 160) + "px";
}
inputEl.addEventListener("input", resizeInput);

// ---- 待办（014：任务=个人待办；与 agent 工具共用同一 store） ----

const todoListEl = document.getElementById("todo-list");
const todoFormEl = document.getElementById("todo-form");
const todoInputEl = document.getElementById("todo-input");

async function loadTodos() {
  try {
    const todos = await (await fetch("/api/todos")).json();
    todoListEl.innerHTML = "";
    for (const t of todos) {
      const li = document.createElement("li");
      li.className = "todo-item" + (t.done ? " done" : "");
      li.dataset.id = t.id;
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = t.done;
      box.disabled = t.done;   // 已完成不可点（勾销语义单向，与工具一致）
      box.addEventListener("change", async () => {
        await fetch(`/api/todos/${t.id}/complete`, { method: "POST" });
        loadTodos();
      });
      const label = document.createElement("span");
      label.textContent = t.text;
      label.title = "双击编辑";
      label.addEventListener("dblclick", () => startTodoEdit(li, t));
      const del = document.createElement("button");
      del.className = "todo-del";
      del.textContent = "×";
      del.title = "删除";
      del.addEventListener("click", async () => {
        await fetch(`/api/todos/${t.id}`, { method: "DELETE" });
        loadTodos();
      });
      li.appendChild(box);
      li.appendChild(label);
      li.appendChild(del);
      todoListEl.appendChild(li);
    }
    if (!todos.length) {
      todoListEl.innerHTML = '<li class="muted" style="cursor:default;">（无待办）</li>';
    }
  } catch (_) { /* 面板加载失败静默——不该挡住聊天主功能 */ }
}

function startTodoEdit(li, todo) {
  // 双击进入行内编辑：span 换成输入框，Enter 保存 / Esc 取消 / 失焦保存
  const label = li.querySelector("span");
  if (!label) return;
  const editor = document.createElement("input");
  editor.type = "text";
  editor.className = "todo-edit";
  editor.value = todo.text;
  label.replaceWith(editor);
  editor.focus();
  editor.select();
  let done = false;
  const finish = async (save) => {
    if (done) return;
    done = true;
    if (save && editor.value.trim() && editor.value.trim() !== todo.text) {
      await fetch(`/api/todos/${todo.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: editor.value.trim() }),
      });
    }
    loadTodos();   // 重新渲染（无论存否都还原为列表态）
  };
  editor.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { e.preventDefault(); finish(false); }
  });
  editor.addEventListener("blur", () => finish(true));
}

todoFormEl.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = todoInputEl.value.trim();
  if (!text) return;
  todoInputEl.value = "";
  await fetch("/api/todos", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  loadTodos();
});

// Run 结束时刷新待办——agent 可能在对话里动了待办（add/complete）
const _origOnDone = onDone;
onDone = function () { _origOnDone(); loadTodos(); };

// ---- 初始化 ----

document.getElementById("composer").addEventListener("submit", (e) => {
  e.preventDefault();
  if (taskComposer.isTask()) {
    if (e.submitter?.id === "send") taskComposer.startTask();
  } else send();
});

cancelEl.addEventListener("click", async () => {
  if (!currentRunId) return;
  cancelEl.disabled = true;          // 即时反馈：不等下一个检查点，按钮先变
  cancelEl.textContent = "取消中…";
  try {
    await fetch(`/api/runs/${currentRunId}/cancel`, { method: "POST" });
  } catch (_) { /* 网络失败：onDone 兜底恢复按钮 */ }
});

newSessionBtn.addEventListener("click", newSession);

// 环境徽章（ADR 093）：配置档与实际后端分开展示；拉取失败静默——徽章是
// 便利，不该挡聊天主流程
async function loadEnvBadge() {
  try {
    const st = await (await fetch("/api/status")).json();
    // 118 §6：版本号进徽章——「跑的是哪个版本」在网页上可观测（此前只活在 pyproject/CLI）
    const badge = document.getElementById("env-badge");
    const parts = [
      `v${st.version ?? "?"}`,
      `沙箱 ${st.sandbox_level}/${st.sandbox_backend ?? "无"}`,
      `确认 ${st.approval_policy}`,
    ];
    // ER-13：检索降级与沙箱后端同等对待——rag_reason 非空就是真降级，
    // 词袋模式直接写进徽章；教学 provider（mock/echo）reason 为 null，不冒充异常。
    if (st.rag_mode === "semantic") {
      parts.push("检索 语义");
    } else if (st.rag_reason) {
      parts.push("检索 词袋（降级）");
      badge.classList.add("env-badge-degraded");
      badge.title = `语义检索降级：${st.rag_reason}`;
    }
    badge.textContent = parts.join(" · ");
  } catch (_) { /* 服务没起来或端点缺席：徽章留空 */ }
}

// IDE 上下文 chip（ADR 107）：VS Code 壳把「当前文件 + 选中区」投进服务端
// 单槽信箱，这里读出来给用户看，让他知道这一轮会带上什么。
// 拉取时机 = focus（用户从 IDE 切回来那一刻）。不轮询——全站零轮询是既有
// 口径；也不用 SSE 推——它严格 per-Run，结构性承载不了「发送前」的全局通知。
async function loadIdeContext() {
  const read = ++ideReadVersion;
  try {
    const response = await fetch("/api/ide/context");
    if (!response.ok) return;
    const context = await response.json();
    if (read === ideReadVersion) setIdeCtx(context);
  } catch (_) { /* 信箱端点缺席或服务没起来：chip 保持现状，不挡聊天 */ }
}

function setIdeCtx(ctx) {
  if (ctx && ideCtx?.path === ctx.path && ideCtx?.selection === ctx.selection) return;
  ideCtx = ctx;
  ideCtxEl.innerHTML = "";
  if (!ctx) {
    ideCtxEl.classList.add("hidden");
    taskComposer.updateIde(null, null);
    return;
  }
  const label = document.createElement("span");
  label.textContent = `📎 正在看 ${ctx.path}` + (ctx.lines ? `（选中 ${ctx.lines} 行）` : "");
  const drop = document.createElement("button");
  drop.type = "button";
  drop.textContent = "×";
  drop.title = "丢弃这份 IDE 上下文（这一轮就不带了）";
  drop.addEventListener("click", dropIdeContext);
  const attach = document.createElement("input");
  attach.type = "checkbox";
  const attachLabel = document.createElement("label");
  attachLabel.append(attach, "附到任务");
  ideCtxEl.append(label, attachLabel, drop);
  ideCtxEl.classList.remove("hidden");
  taskComposer.updateIde(ctx, attach);
}

async function dropIdeContext() {
  ideReadVersion++;
  setIdeCtx(null);   // 先清 UI：chip 一消失，下一轮就不认领信箱了
  try {
    await fetch("/api/ide/context", { method: "DELETE" });
  } catch (_) { /* 删失败也只是信箱里留着一份没人认领的件 */ }
}

inputEl.addEventListener("focus", loadIdeContext);
window.addEventListener("focus", loadIdeContext);

// 启动：默认落在最近改动的会话（清单已按最后修改时刻降序）——后端不再有
// active 概念，「打开看到哪一段」纯粹是前端的选择。
(async function init() {
  const query = new URLSearchParams(window.location.search);
  const requested = query.get("session");
  // 独立委派页（PRD web-ia-cleanup）：/compose 与对话壳共用 DOM，按 pathname 切形态——
  // 隐藏会话区（CSS），表单置委派模式，顶部给「返回」；旧深链由服务端 307 到此。
  const isComposePage = window.location.pathname === "/compose";
  const startsTask = isComposePage || query.get("compose") === "task";
  if (isComposePage) {
    document.body.classList.add("compose-only");
    const back = document.getElementById("compose-back");
    back.hidden = false;
    const referrer = document.referrer ? new URL(document.referrer) : null;
    back.href = referrer && referrer.origin === window.location.origin
      && referrer.pathname !== "/compose" ? referrer.href : "/tasks";
  }
  taskComposer.open(startsTask ? "task" : "chat", {
    project: query.get("project") || "",
    preset: query.get("preset") || "",
  });
  sessionBusy = true;
  updateChatAvailability();
  const sessions = await loadSessions();
  sessionBusy = false;
  if (requested && sessions.some((session) => session.id === requested)) await selectSession(requested);
  else if (requested) {
    emptyHint("这段对话已不可用。请选择左侧的会话，或新建对话。");
    messagesEl.querySelector(".empty-hint")?.classList.add("chat-link-error");
  } else if (!startsTask && sessions.length) await selectSession(sessions[0].id);
  else emptyHint(startsTask ? "描述要交付的结果，启动后在任务中心跟进。" : "开始新的对话吧");
  updateChatAvailability();
  loadTodos();
  loadEnvBadge();
})();
