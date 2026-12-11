// 任务摘要渲染：模型最后一条回复常带 Markdown，直接铺纯文本会把标题/列表/
// 代码块压成一段。marked 由 tasks.html 从 /vendor 加载；输出先过白名单清洗，
// 不让模型（或仓库内容经模型转述）注入 script / 事件属性 / javascript: 链接。
const ALLOWED_TAGS = new Set([
  "P", "BR", "STRONG", "B", "EM", "I", "DEL", "S", "CODE", "PRE", "BLOCKQUOTE",
  "UL", "OL", "LI", "H1", "H2", "H3", "H4", "H5", "H6", "HR",
  "TABLE", "THEAD", "TBODY", "TR", "TH", "TD", "A",
]);
const ALLOWED_ATTRS = {
  A: new Set(["href", "title"]),
  CODE: new Set(["class"]),
};
const DROP_TAGS = new Set([
  "SCRIPT", "STYLE", "IFRAME", "OBJECT", "EMBED", "FORM", "INPUT", "BUTTON",
  "TEXTAREA", "SELECT", "SVG", "MATH", "LINK", "META",
]);
const SAFE_HREF = /^(https?:\/\/|mailto:|#|\/(?!\/))/i;

function cleanNode(node) {
  if (node.nodeType === Node.COMMENT_NODE) {
    node.remove();
    return;
  }
  if (node.nodeType !== Node.ELEMENT_NODE) return;
  const tag = node.tagName;
  if (DROP_TAGS.has(tag)) {
    node.remove();
    return;
  }
  if (!ALLOWED_TAGS.has(tag)) {
    const children = Array.from(node.childNodes);
    node.replaceWith(...children);
    children.forEach(cleanNode);
    return;
  }
  for (const attr of Array.from(node.attributes)) {
    const name = attr.name.toLowerCase();
    const allowed = ALLOWED_ATTRS[tag]?.has(name);
    if (!allowed || (name === "href" && !SAFE_HREF.test(attr.value.trim()))) {
      node.removeAttribute(attr.name);
    }
  }
  // 外链明确走新标签页：任务摘要里的链接指向模型给出的外部资料，点击
  // 不应把用户带离任务详情；站内相对链接（/tasks、#锚点、mailto）留在原标签页。
  if (tag === "A") {
    const href = (node.getAttribute("href") || "").trim();
    node.setAttribute("rel", "noopener noreferrer");
    if (/^https?:\/\//i.test(href)) node.setAttribute("target", "_blank");
    else node.removeAttribute("target");
  }
  Array.from(node.childNodes).forEach(cleanNode);
}

function sanitize(html) {
  const doc = new DOMParser().parseFromString(html, "text/html");
  Array.from(doc.body.childNodes).forEach(cleanNode);
  return doc.body.innerHTML;
}

export default function Markdown({ text }) {
  const source = String(text || "");
  if (!window.marked?.parse) return <div class="task-markdown">{source}</div>;
  let html = "";
  try {
    html = sanitize(window.marked.parse(source, { breaks: true, gfm: true }));
  } catch {
    return <div class="task-markdown">{source}</div>;
  }
  return <div class="task-markdown" dangerouslySetInnerHTML={{ __html: html }} />;
}
