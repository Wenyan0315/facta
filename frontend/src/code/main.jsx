// Coding 入口页（ADR 121 第一批）：默认落地，只做「仓库 → 目标 → 变更」的导航层，
// 创建任务仍走既有 POST /api/tasks，不新增执行路径。
import { render } from "preact";
import App from "./App.jsx";
import "./code.css";

render(<App />, document.getElementById("code-entry"));
