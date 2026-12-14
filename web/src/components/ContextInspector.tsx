import { useEffect, useId, useState } from "react";
import { request } from "../api";
import type { RunEvent } from "../types";
import type { HistoryIndex } from "../history";
import { HistorySummary } from "./HistoryRecovery";
import "./context-inspector.css";

interface Props {
  history?: HistoryIndex;
  jump?: (seq:number)=>void;
  runId: string;
  events: RunEvent[];
  authenticated: boolean;
  demo: boolean;
}

interface Call {
  seq: number;
  step: string | number | null;
  mode: string | null;
  worker: number | null;
  round: number | null;
  has_compressed?: boolean;
}

interface Input {
  role: string;
  name?: string | null;
  path?: string;
  call_id?: string | null;
  content: unknown;
  original_output?: string;
  tool_calls?: { id?: string; name?: string; args?: unknown }[];
  form: "compressed" | "digest" | "original" | "unknown";
}

interface Snapshot {
  seq: number;
  messages: Input[] | null;
  requests: { seq: number; text: string }[];
  selected_files: string[];
  selection: { estimate_before?: number; estimate_after?: number; limit?: number } | null;
}

interface Inspection {
  model: string | null;
  calls: Call[];
  selected: Snapshot | null;
}

const number = new Intl.NumberFormat("zh-CN");
const roleLabels: Record<string, string> = {
  system: "系统指令", ai: "助手消息", assistant: "助手消息",
  human: "用户角色消息", user: "用户角色消息", tool: "工具输出", unknown: "消息",
};

function formatCall(call: Call) {
  const parts = [`请求 #${call.seq}`];
  if (call.round != null) parts.push(`第 ${call.round} 轮`);
  if (call.worker != null) parts.push(`Worker ${call.worker + 1}`);
  else if (call.mode === "team" && typeof call.step !== "string") parts.push("执行者未记录");
  if (call.step != null) parts.push(typeof call.step === "number" ? `步骤 ${call.step}` : call.step);
  if (call.has_compressed) parts.push("含压缩");
  return parts.join(" · ");
}

function display(value: unknown) {
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

function messageLabel(message: Input, snapshot: Snapshot) {
  if (message.form === "digest") return "历史摘记";
  if (message.name === "workspace_context") return "工作区资料与记忆";
  if (message.role === "human" && Array.isArray(message.content)) return "用户请求与附件";
  if (message.name === "project_memory") return "项目记忆";
  if (message.role === "tool" && message.name === "read_file") return "读文件输出";
  if (["human", "user"].includes(message.role)
      && snapshot.requests.some(r => r.text === message.content)) return "用户请求";
  return roleLabels[message.role] || message.role;
}

export function ContextSnapshot({ snapshot }: { snapshot: Snapshot }) {
  const { selection, requests, messages, selected_files } = snapshot;
  const base = useId();
  const firstTool = messages?.findIndex(m => m.form === "compressed") ?? -1;
  const firstCompressed = firstTool >= 0 ? firstTool : (messages?.findIndex(m => m.form === "digest") ?? -1);
  const before = selection?.estimate_before;
  const after = selection?.estimate_after;
  const hasEstimates = before != null && after != null;
  return (
    <>
      {firstCompressed >= 0 && <section className="ci-compression">
        <div><h3>本次调用已压缩</h3>
          {hasEstimates && <p>估算输入 <strong>{number.format(before)} → {number.format(after)}</strong> token</p>}
          {selection?.limit != null && <small>输入上限 {number.format(selection.limit)} token</small>}
        </div>
        <button type="button" onClick={() => {
          const row = document.getElementById(base + firstCompressed);
          if (row instanceof HTMLDetailsElement) {
            row.open = true;
            row.querySelector("summary")?.focus({preventScroll: true});
            row.scrollIntoView({block: "start"});
          }
        }}>{firstTool >= 0 ? "查看压缩前后" : "查看历史摘记"}</button>
      </section>}
      {requests.length > 0 && (
        <details className="ci-requests">
          <summary>截至本次调用的用户请求（{requests.length}）</summary>
          {requests.map(r => <div key={r.seq}><small>事件 #{r.seq}</small><pre>{r.text}</pre></div>)}
        </details>
      )}
      {selected_files.length > 0 && (
        <details className="ci-requests">
          <summary>启动时选择的文件（{selected_files.length}）</summary>
          <ul>{selected_files.map(path => <li key={path}><code>{path}</code></li>)}</ul>
        </details>
      )}
      {messages === null ? <p role="status">这次调用没有保存输入消息快照。</p> : (
        <>
          <div className="ci-message-heading">
            <h3>模型输入 <span>（{messages.length} 条）</span></h3>
            {firstCompressed < 0 && hasEstimates && <small>
              估算输入 {number.format(after)} token
              {selection?.limit != null && ` / 上限 ${number.format(selection.limit)}`}
            </small>}
          </div>
          {messages.map((m, index) => {
            const label = messageLabel(m, snapshot);
            return (
              <details className="ci-message" key={index} id={base + index} data-form={m.form}
                open={label === "用户请求" || undefined}>
                <summary>
                  <span className="ci-index">{index + 1}</span> <strong>{label}</strong>
                  {m.name && m.form !== "digest" && <code>{m.name}</code>}
                  {m.path && <code>{m.path}</code>}
                  {m.form === "compressed" && <span className="ci-form ci-compressed">已压缩</span>}
                  {m.form === "digest" && <span className="ci-form ci-compressed">已折叠</span>}
                  {m.form === "unknown" && <span className="ci-form">压缩状态未知</span>}
                </summary>
                {m.call_id && <small>工具调用 ID <code>{m.call_id}</code></small>}
                {m.form === "compressed" ? <div className="ci-receipt">
                  <section><h4>压缩前 · 工具原文</h4>{m.original_output !== undefined
                    ? <pre>{m.original_output || "（空输出）"}</pre> : <p>未记录可对应的原文。</p>}</section>
                  <section><h4>压缩后 · 模型输入</h4><pre>{display(m.content) || "（空输入）"}</pre></section>
                </div> : m.content != null && m.content !== "" && <pre>{display(m.content)}</pre>}
                {m.tool_calls?.map((call, i) => (
                  <div key={i}><small>调用 {call.name} <code>{call.id}</code></small>
                    <pre>{display(call.args)}</pre>
                  </div>
                ))}
                {(m.content == null || m.content === "") && !m.tool_calls?.length && <small>未记录消息正文</small>}
              </details>
            );
          })}
        </>
      )}
    </>
  );
}

// The public stream is only an invalidation signal. Never rebuild a prompt from it.
const refreshEvents = new Set([
  "run.started", "run.continued", "run.resumed", "run.replayed", "context.selected",
  "llm.request", "msg.completed", "team.planned", "team.worker", "team.review",
  "fanout.planned", "worker.result", "fanout.joined", "run.paused", "run.finished", "run.failed",
]);

function PrivateInspection({ runId, events, history, jump }: Omit<Props, "authenticated" | "demo">) {
  const [seq, setSeq] = useState<number | null>(null);
  const [data, setData] = useState<Inspection | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const selector = useId();
  let revision = 0;
  for (let i = events.length - 1; i >= 0; i--) {
    const event = events[i]!;
    if (event.run_id === runId && refreshEvents.has(event.type)) {
      revision = event.seq;
      break;
    }
  }
  useEffect(() => {
    const controller = new AbortController();
    const url = `/api/runs/${encodeURIComponent(runId)}/context${seq === null ? "" : `?seq=${seq}`}`;
    const timer = window.setTimeout(() => {
      request<Inspection>(url, { signal: controller.signal, cache: "no-store" })
        .then(result => {
          if (!controller.signal.aborted) { setData(result); setError(""); }
        })
        .catch((cause: Error) => {
          if (!controller.signal.aborted) { setData(null); setError(cause.message || "读取失败"); }
        });
    }, 120);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [runId, seq, revision, retry]);

  if (error) return <p role="alert">{error} <button type="button" onClick={() => {
    setError(""); setRetry(n => n + 1);
  }}>重试</button></p>;
  if (!data) return <p role="status">正在读取调用记录…</p>;
  if (!data.calls.length) return <p role="status">这份日志里没有模型请求快照。</p>;
  const selected = data.selected;
  const recentCompressed = data.calls.filter(call => call.has_compressed).at(-1);
  return (
    <>
      {history && <HistorySummary index={history} calls={data.calls} select={setSeq} jump={jump}/>}
      <div className="ci-picker">
        <label htmlFor={selector}>模型调用</label>
        <select id={selector} value={seq ?? selected?.seq ?? ""} onChange={e => setSeq(Number(e.target.value))}>
          {data.calls.map(call => <option key={call.seq} value={call.seq}>{formatCall(call)}</option>)}
        </select>
        {recentCompressed && !data.calls.find(c => c.seq === (seq ?? selected?.seq))?.has_compressed &&
          <button type="button" onClick={() => setSeq(recentCompressed.seq)}>定位最近的压缩调用</button>}
        {data.model && <small>运行模型 {data.model}</small>}
      </div>
      {selected && (seq === null || selected.seq === seq)
        ? <ContextSnapshot key={selected.seq} snapshot={selected} />
        : <p role="status">正在读取所选调用…</p>}
    </>
  );
}

export function ContextInspector({ runId, events, authenticated, demo, history, jump }: Props) {
  const title = useId();
  return (
    <section className="context-inspector" aria-labelledby={title}>
      <h2 id={title}>上下文检查器</h2>
      {demo ? <p>演示回放仅提供公开事件，模型请求快照需在运行服务中登录查看。</p>
        : !authenticated ? <p>登录后可查看每次模型调用的输入。</p>
        : <PrivateInspection key={runId} runId={runId} events={events} history={history} jump={jump}/>}
    </section>
  );
}
