// The legacy chat shell and Preact pages share ordinary same-origin links.
// ADR 121：Coding 入口是默认场景（第一条），对话壳平移到 /chat，其余入口不动。
// 工作台化二期（PRD prd-workbench-phase2 §3.3）：「对话」不再占一级入口，
// /chat 保留为「快速问答」，入口在任务页头。
// 信息架构整理第二批：代码交付 / 任务合并为一个一级入口「任务」，默认落地 /；
// 委派入口统一在 /compose（导航「＋ 委派任务」与任务页头）。
const mainLinks = [
  ["tasks", "/", "任务"],
  ["projects", "/projects", "项目"],
];

const knowledgeLinks = [
  ["notes", "/notes", "资料"],
  ["memory", "/memory", "记忆"],
  ["graph", "/graph", "关系视图"],
];

// 教学/演示档不是真实模型；徽章要在所有页面持续可见（产品评审 P0）。
const FAKE_PROVIDERS = new Set(["mock", "echo", "repeat"]);

class FactaNavigation extends HTMLElement {
  connectedCallback() {
    if (this.firstElementChild) return;
    const area = this.dataset.area;
    const link = ([key, path, label]) =>
      `<a href="${path}"${key === area ? ' aria-current="page"' : ""}>${label}</a>`;
    const group = (label, links) => `
      <details${links.some(([key]) => key === area) ? " open" : ""}>
        <summary>${label}</summary>
        <div class="facta-nav__group">${links.map(link).join("")}</div>
      </details>`;
    this.innerHTML = `
      <a class="facta-nav__brand" href="/"><span aria-hidden="true">F</span> Facta</a>
      <nav class="facta-nav__links" aria-label="Facta 主导航">
        <a class="facta-nav__delegate" href="/compose">＋ 委派任务</a>
        ${mainLinks.map(link).join("")}
        ${group("知识", knowledgeLinks)}
        ${group("设置", [["skills", "/skills", "技能"], ["mcp", "/mcp", "工具连接"]])}
      </nav>
      <div class="facta-nav__mode" data-testid="mock-badge" hidden></div>`;
    this._loadModeBadge();
  }

  async _loadModeBadge() {
    try {
      const response = await fetch("/api/status");
      if (!response.ok) return;
      const status = await response.json();
      if (!FAKE_PROVIDERS.has(status.provider) || !this.isConnected) return;
      const badge = this.querySelector('[data-testid="mock-badge"]');
      if (!badge) return;
      badge.textContent = "演示模式 · 模拟输出";
      badge.title = "当前未调用真实模型，页面内容为模拟结果";
      badge.hidden = false;
    } catch (_) { /* 状态端点不可用：不挡导航，也不冒充真实模型 */ }
  }
}

customElements.define("facta-navigation", FactaNavigation);
