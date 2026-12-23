// 记忆面板主组件（025「护城河可视化」）——FW 新栈第二页。
//
// 与任务视图（只读轮询）相比，本页教学靶心是「状态写路径」：
// ① 状态分层：entries 归 App（全列表一份真相），编辑框/删除确认归
//    Entry 自己（条目级状态放条目组件——谁的状态归谁，不都堆顶层）
// ② 操作后 refetch：改/删成功 → 重新拉全量 → 新状态驱动新 UI，
//    全程没有一行手动 DOM；行号协议自洽（服务端删行后返回新行号）
// ③ 受控组件：编辑框 value 绑定本地 state，输入即状态
import { useEffect, useState } from "preact/hooks";
import { friendlyError } from "../errors.js";
import { deleteEntry, fetchLearned, updateEntry } from "./api.js";

const CATEGORY_ZH = {
  decisions: "决定与理由",
  constraints: "约束与教训",
  other: "其他事实",
  user: "用户级记忆",
};
const CATEGORY_ORDER = ["decisions", "constraints", "other", "user"];
// 041：user.md 住在仓库外（~/.facta/），git 兜不住 → 误删没有
// `git checkout` 那条后路。不可逆性写在 UI 上，而不是假装能撤销。
const CATEGORY_HINT = {
  user: "跨项目生效 · 不进 git，删除不可撤销",
};

function Entry({ entry, onChanged }) {
  // 条目级三态：查看（默认）/ 编辑 / 删除确认——互斥，null = 查看
  const [mode, setMode] = useState(null);
  const [draft, setDraft] = useState("");   // 编辑草稿（受控）
  const [busy, setBusy] = useState(false);  // 请求在途：按钮禁用防双击
  const [err, setErr] = useState(null);     // 上一次写操作的失败（ADR 093）

  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      // 089：按稳定 id 定位；base_content 是乐观锁（GET 时的可见文本原样带回）
      await updateEntry(entry.category, entry.id, draft, entry.content);
      setMode(null);
      await onChanged();   // 成功后由 App 重拉全量（新 id 从新数据来）
    } catch (e) {
      setErr(e);   // 失败不静默：文案来自后端 detail，留在编辑态让用户改/重试
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    setErr(null);
    try {
      await deleteEntry(entry.category, entry.id);
      await onChanged();
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };

  // 失败提示横幅（与 notes 同款）：409/404 是「磁盘版本已变了」，
  // 5xx 是磁盘/权限类阻塞——两类都先重拉再判断；4xx 其余文案如实展示。
  const reload = () => { setErr(null); setMode(null); onChanged(); };
  const errBanner = err && (
    <div class="notes-banner notes-banner-err" role="alert">
      <span>{friendlyError(err, "操作失败")}</span>
      {(err.status === 409 || err.status === 404 || err.status >= 500) && (
        <button onClick={reload}>重新载入</button>
      )}
    </div>
  );

  if (mode === "edit") {
    return (
      <div class="memory-entry editing">
        <textarea
          value={draft}
          onInput={(e) => setDraft(e.target.value)}
          rows={2}
        />
        <div class="memory-actions visible">
          <button onClick={save} disabled={busy || !draft.trim()}>保存</button>
          <button onClick={() => setMode(null)} disabled={busy}>取消</button>
        </div>
        {errBanner}
      </div>
    );
  }

  return (
    <div class="memory-entry">
      <span class="memory-date">{entry.date || "—"}</span>
      <span class="memory-content">{entry.content}</span>
      <span class="memory-actions">
        {mode === "delete" ? (
          <>
            <button class="danger" onClick={remove} disabled={busy}>确认删除</button>
            <button onClick={() => setMode(null)} disabled={busy}>取消</button>
          </>
        ) : (
          <>
            <button onClick={() => { setDraft(entry.content); setMode("edit"); }}>编辑</button>
            <button class="danger" onClick={() => setMode("delete")}>删除</button>
          </>
        )}
      </span>
      {errBanner}
    </div>
  );
}

export default function App() {
  const [state, setState] = useState({ loading: true });

  const load = async () => {
    try {
      const entries = await fetchLearned();
      setState({ entries });
    } catch (e) {
      setState({ error: e.message || "未知错误" });
    }
  };

  const retry = () => {
    setState({ loading: true });
    load();
  };

  useEffect(() => { load(); }, []);   // 挂载即拉一次；记忆是落盘资产，无轮询必要

  if (state.loading) return <p class="muted" role="status">正在加载记忆…</p>;
  if (state.error) {
    return (
      <div class="notes-banner notes-banner-err" role="alert">
        <span>记忆加载失败：{state.error} 请确认服务仍在运行，然后点「重试」。</span>
        <button onClick={retry}>重试</button>
      </div>
    );
  }

  return (
    <div>
      {state.entries.length === 0 && (
        <div class="notes-banner">
          <span>
            还没有记忆。在<a href="/">「对话」</a>里让 Facta 记住结论，或完成一个
            <a href="/tasks">「任务」</a>后，固化出的内容会出现在这里。
          </span>
        </div>
      )}
      {CATEGORY_ORDER.map((category) => {
        const items = state.entries.filter((e) => e.category === category);
        return (
          <section class="memory-group">
            <h3 class="memory-group-title">{CATEGORY_ZH[category]}</h3>
            {CATEGORY_HINT[category] && (
              <p class="muted memory-hint">{CATEGORY_HINT[category]}</p>
            )}
            {items.length === 0 ? (
              <p class="muted">暂无条目</p>
            ) : (
              items.map((entry) => (
                <Entry key={`${entry.category}:${entry.id}`} entry={entry} onChanged={load} />
              ))
            )}
          </section>
        );
      })}
    </div>
  );
}
