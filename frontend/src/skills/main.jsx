// 技能管理页入口（FW 站）：只负责挂载，状态与 DOM 都归 App。
import { render } from "preact";
import App from "./App.jsx";
import "./skills.css";

render(<App />, document.getElementById("skills-app"));
