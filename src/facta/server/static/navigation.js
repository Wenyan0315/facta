// The legacy chat shell and Preact pages share ordinary same-origin links.
const mainLinks = [
  ["tasks", "/tasks", "任务"],
  ["skills", "/skills", "技能"],
  ["chat", "/", "对话"],
  ["projects", "/projects", "项目"],
];

const knowledgeLinks = [
  ["notes", "/notes", "资料"],
  ["memory", "/memory", "记忆"],
  ["graph", "/graph", "关系视图"],
];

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
        <a class="facta-nav__delegate" data-facta-delegate href="/?compose=task">＋ 委派任务</a>
        ${mainLinks.map(link).join("")}
        ${group("知识", knowledgeLinks)}
        ${group("设置", [["mcp", "/mcp", "工具连接"]])}
      </nav>`;
  }
}

customElements.define("facta-navigation", FactaNavigation);
