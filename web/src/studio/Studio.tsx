import { lazy, Suspense, useEffect, useState } from "react";
import { api } from "../api";
import { LoginForm } from "../components/LoginForm";
import { DiffView } from "../components/DiffView";
import type { Session } from "../types";
import featured from "./featured.json";
import GamePreview from "./GamePreview";
import ChallengePanel from "./ChallengePanel";
import RulesPanel from "./RulesPanel";
import ProjectMemory from "./ProjectMemory";
import { milestones, stepKey, stepTitle } from "./recording";
import type { Recording, Step } from "./recording";
import "./studio.css";

const sample: Recording = featured;
const ContextComparison = lazy(() => import("./ContextComparison"));
type Tab = "checks" | "diff" | "context" | "tools" | "rules";
const tabs: {id: Tab; title: string}[] = [
  {id:"checks",title:"验收"}, {id:"diff",title:"代码差异"},
  {id:"rules",title:"规则依据"}, {id:"context",title:"上下文"}, {id:"tools",title:"工具"},
];
const format = (n?: number) => n?.toLocaleString("zh-CN") ?? "—";
const statusLabel: Record<string,string> = {running:"正在运行", finished:"已结束", failed:"运行失败", paused:"等待确认"};

function evidenceTab(step?: Step): Tab {
  if (step?.kind.startsWith("rules.")) return "rules";
  return step?.kind === "workspace.version" ? "diff" : "checks";
}

function elapsedLabel(start: string, current: string) {
  const seconds = Math.max(0, Math.floor((Date.parse(current) - Date.parse(start)) / 1000));
  if (!Number.isFinite(seconds)) return "";
  return [Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, "0")).join(":");
}

async function request<T>(url: string, method = "GET"): Promise<T> {
  const res = await fetch(url, { method });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `请求失败 (${res.status})`);
  return res.json();
}

function Evidence({ packet, step, tab }: { packet: Recording; step: Step; tab: Tab }) {
  const events = packet.steps.filter(s => s.version === step.version);
  const [contextSeq, setContextSeq] = useState<number | null>(null);
  if (tab === "diff") {
    const diff = events.find(s => s.kind === "workspace.version")?.diff;
    return diff ? <div className="studio-diff"><DiffView diff={diff.trimEnd()}/></div>
      : <p className="studio-empty">这是初始版本。选择后面的修改步骤可查看 game.js 的差异。</p>;
  }
  if (tab === "context") {
    const contexts = events.filter(s => s.kind === "context.selected");
    const ctx = contexts.find(s => s.seq === contextSeq) ?? contexts[0];
    if (!ctx) return <p className="studio-empty">此版本尚无模型调用记录。</p>;
    return <div className="studio-context">
      <label className="studio-context-picker">此版本的模型调用 <select value={ctx.seq} onChange={e => setContextSeq(Number(e.target.value))}>
        {contexts.map(s => <option key={s.seq} value={s.seq}>事件 #{s.seq}</option>)}
      </select></label>
      <div className="studio-context-budget">
        <p><strong>{format(ctx.estimate_after)}</strong> / {format(ctx.limit)} token</p>
        <meter aria-label="估算输入占可用窗口的比例" min={0} max={ctx.limit || 1}
          value={ctx.estimate_after ?? 0} />
        <small>估算输入 · 选择前 {format(ctx.estimate_before)}，工具定义约 {format(ctx.schema_tokens)}</small>
      </div>
      <dl className="studio-usage">
        <div><dt>实报输入</dt><dd>{format(ctx.input_tokens ?? undefined)} tok</dd></div>
        <div><dt>实报输出</dt><dd>{format(ctx.output_tokens ?? undefined)} tok</dd></div>
        <div><dt>用户消息</dt><dd>{format(ctx.user_messages)} 条</dd></div>
      </dl>
      <details><summary>查看输入来源（含系统指令）</summary>
        <ul><li>系统指令 · 打砖块工程任务</li>{ctx.sources?.map((s,i) =>
          <li key={i}>{s.name === "context_digest" ? "历史摘记" : s.name === "project_memory" ? "用户保存的项目约定" : s.kind === "human" ? "用户任务与约束" : s.kind === "ai" ? "模型回复与工具请求" : s.name || s.kind}
            {s.call_id && <small> · {s.call_id}</small>}</li>)}</ul></details>
      {ctx.changes?.length ? <ul>{ctx.changes.map(c => <li key={c.call_id ?? c.tool}>
        {c.folded ? `历史摘记 · 折叠 ${c.folded} 轮` : c.tool} · 约节省 {c.saved} token</li>)}</ul>
        : <p>本次输入完整保留。</p>}
      {packet.context_comparison && <details><summary>同一段历史的离线压缩试算</summary>
        <p>用第 {packet.context_comparison.step} 轮的真实输入离线试算。可用窗口缩至 {format(packet.context_comparison.limit)}，
          估算输入从 {format(packet.context_comparison.estimate_before)} 降至 {format(packet.context_comparison.estimate_after)} token。</p>
        <ul>{packet.context_comparison.changes.map((c,i) => <li key={i}>{c.tool} · 收起历史结果，约节省 {c.saved} token</li>)}</ul>
        <p>这组数字只衡量输入选择。上方平台用量来自原始模型调用。</p>
      </details>}
    </div>;
  }
  if (tab === "tools") {
    const tools = events.filter(s => s.kind === "tool.result" || s.kind === "worker.tool.result");
    return tools.length ? <ul className="studio-tools">{tools.map(s => <li key={s.seq}><code>{s.tool}</code><span>{s.ok ? "调用成功" : "调用失败"} · #{s.seq}</span></li>)}</ul>
      : <p className="studio-empty">此版本尚无工具结果。</p>;
  }
  const checks = events.filter(s => s.kind === "verification.finished" && s.seq <= step.seq).at(-1)?.checks;
  if (!checks) return <p className="studio-empty">已冻结修改后的文件。选择后续验收步骤查看实测结果。</p>;
  return <ul className="studio-checks">{checks.map(c =>
    <li key={c.id} className={c.ok ? "" : "studio-check-failed"}>
      <div><strong>{c.title}</strong>
        {typeof c.expected === "number" || !c.ok
          ? <small>预期 {String(c.expected)}<span aria-hidden="true"> / </span>实测 <b>{String(c.actual ?? "执行失败")}</b></small>
          : null}
      </div><span className={c.ok ? "pass" : "fail"}>{c.ok ? "通过" : "失败"}</span>
    </li>)}</ul>;
}

export default function Studio() {
  const params = new URLSearchParams(location.search);
  const live = params.get("studioRun");
  const requested = params.get("question");
  const initialAnswer = !live && requested
    ? sample.steps.find(s => s.kind === "rules.answered" && s.query_id === requested) : undefined;
  const [packet,setPacket] = useState<Recording | null>(live ? null : sample);
  const [session,setSession] = useState<Session | null>(null);
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const [selected,setSelected] = useState<string | null>(initialAnswer ? stepKey(initialAnswer) : null);
  const [tab,setTab] = useState<Tab>(params.get("panel") === "context" ? "context" : initialAnswer ? "rules" : "checks");
  const [playing,setPlaying] = useState(false);
  const [text,setText] = useState("");
  const [login,setLogin] = useState(false);
  const [memoryOpen,setMemoryOpen] = useState(params.get("memory") === "1");
  const [project,setProject] = useState("打砖块");
  const [revision,refresh] = useState(0);
  const steps = packet ? milestones(packet) : [];
  const selectedIndex = selected === null ? -1 : steps.findIndex(s => stepKey(s) === selected);
  const index = selectedIndex < 0 ? (live ? steps.length-1 : 0) : selectedIndex;
  const step = steps[index];
  const versions = Object.keys(packet?.versions ?? {});
  const initial = versions[0];
  const version = step?.version ?? initial;

  useEffect(() => {
    const url = new URL(location.href);
    if (tab === "context") url.searchParams.set("panel", "context");
    else {
      url.searchParams.delete("panel");
      if (url.hash === "#context-comparison") url.hash = "";
    }
    if (url.href !== location.href) history.replaceState(history.state, "", url);
  }, [tab]);
  useEffect(() => { void api.session().then(setSession).catch(() => {}); }, []);
  useEffect(() => {
    if (!live || !session?.authenticated) return;
    let disposed = false;
    let timer: number;
    const poll = async () => {
      try {
        const data = await request<Recording>(`/api/studio/runs/${encodeURIComponent(live)}`);
        if (disposed) return;
        setPacket(data); setError("");
        if (data.status === "running") timer = window.setTimeout(poll, 1000);
      } catch (e) {
        if (!disposed) {setError(String(e)); timer = window.setTimeout(poll, 4000);}
      }
    };
    void poll();
    return () => {disposed = true; window.clearTimeout(timer);};
  }, [live,session?.authenticated,revision]);
  useEffect(() => {
    if (!playing || steps.length < 2) return;
    const timer = window.setTimeout(() => {
      if (index + 1 >= steps.length) {setPlaying(false); return;}
      setSelected(stepKey(steps[index+1]!)); setTab(evidenceTab(steps[index+1]));
    }, 2400);
    return () => window.clearTimeout(timer);
  }, [playing,index,steps.length]);

  function choose(i: number, compareVersion = false) {
    setPlaying(false); setSelected(stepKey(steps[i]!));
    if (!compareVersion || tab !== "rules") setTab(evidenceTab(steps[i]));
  }
  function showDiff(id: string) {
    const i = steps.map(s => s.kind === "workspace.version" && s.version === id).lastIndexOf(true);
    if (i >= 0) choose(i);
  }
  async function showAnswer(id: string, focus: boolean) {
    const data = await request<Recording>(`/api/studio/runs/${encodeURIComponent(live!)}`);
    setPacket(data); refresh(n => n+1);
    if (focus) {
      const answer = data.steps.find(s => s.query_id === id && s.kind === "rules.answered");
      setSelected(answer ? stepKey(answer) : null); setPlaying(false); setTab("rules");
    }
  }
  async function start(dispatch = false, challenge = false) {
    if (!session?.authenticated) {setLogin(true); return;}
    setBusy(true); setError("");
    try {
      const name = packet?.project_memory?.project ?? project;
      const data = await request<{run_id:string}>(`/api/studio/runs?project=${encodeURIComponent(live ? name : project)}&dispatch=${dispatch}&challenge=${challenge}`,"POST");
      location.assign(`?studioRun=${encodeURIComponent(data.run_id)}${memoryOpen ? "&memory=1" : ""}`);
    } catch(e) {setError(String(e)); setBusy(false);}
  }
  async function decide(approve: boolean) {
    if (!live || busy) return;
    setBusy(true); setError("");
    try {
      await api.resume(live, approve ? {approve: true} : {deny: true});
      setPacket(prev => prev ? {...prev, status: "running"} : null);
    } catch (e) {setError(String(e));}
    finally {setBusy(false); refresh(n => n+1);}
  }
  async function send() {
    if (!live || !text.trim() || busy) return;
    setBusy(true); setError("");
    try {
      if (packet?.status === "paused" && packet.question) {
        await api.resume(live, {answer: text.trim()});
      } else {
        await api.send(live,text.trim());
      }
      setText(""); setSelected(null);
      setPacket(prev => prev ? {...prev,status:"running"} : null);
      refresh(n => n+1);
    } catch(e) {setError(String(e));} finally {setBusy(false);}
  }
  return <main className="studio-shell">
    <a className="studio-skip" href="#studio-preview">跳到作品预览</a>
    <nav className="studio-nav" aria-label="工作台导航">
      <a className="studio-brand" href="./"><span aria-hidden="true" className="studio-mark"/>Agent Studio</a>
      <span className="studio-location">{live ? "本机实时修复" : "精选修复回放"}</span>
      <a className="studio-history" href="?view=runs">运行历史 <span aria-hidden="true">↗</span></a>
    </nav>
    <header className="studio-heading"><div><h1>打砖块<span> / </span>重复计分</h1>
      <p>同一块砖只应计 10 分。切换版本，用同一次碰撞验证修复结果。</p></div>
      <div className="studio-actions">{live ? <a href="./">返回精选案例</a> : <>
        <button
          className="studio-primary"
          onClick={() => start()}
          // 没有写入口时（静态演示 / 服务端没配口令）就别让它点了：点了只会 404/403
          disabled={busy || Boolean(session && !session.write_enabled)}
          title={session && !session.write_enabled ? "没有后端：精选回放可以试玩，实时修复要在本机跑 agent web" : undefined}
        >{busy ? "正在创建副本…" : project === "打砖块" ? "在新副本中修复" : `在「${project}」中修复`}</button>
        <button className="studio-secondary" disabled={busy || Boolean(session && !session.write_enabled)}
          onClick={() => start(true)}>派单给 worker</button></>}</div>
    </header>
    {(login || (live && session && !session.authenticated)) && <div className="studio-login">
      {session?.write_enabled ? <LoginForm onLogin={async password => {await api.login(password);setSession(await api.session());setLogin(false);}}/>
      : <p>实时修复需在本机配置模型、Node.js 和 Web 登录口令。精选回放可直接试玩。</p>}
    </div>}
    {error && <p role="alert" className="studio-error">{error}</p>}
    {live && packet?.dispatch && <section className="studio-dispatch" aria-label="派单审批">
      <div><strong>{packet.dispatch.worker}</strong><p>{packet.dispatch.task}</p>
        <small>允许修改的文件 · 本次副本 / <code>{packet.dispatch.file}</code></small></div>
      {packet.dispatch.status === "pending" && packet.status === "paused"
        ? <div className="studio-actions"><button className="studio-primary" disabled={busy} onClick={() => decide(true)}>批准派单</button>
          <button className="studio-secondary" disabled={busy} onClick={() => decide(false)}>拒绝派单</button></div>
        : <strong role="status">{{approved:"已批准派单", denied:"已拒绝，worker 未启动", pending:"正在处理派单"}[packet.dispatch.status]}</strong>}
    </section>}
    <div className="memory-toggle"><button aria-expanded={memoryOpen} onClick={()=>setMemoryOpen(v=>!v)}>
      项目记忆 <span aria-hidden="true">{memoryOpen ? "▴" : "▾"}</span></button></div>
    {memoryOpen && <ProjectMemory project={live ? packet?.project_memory?.project ?? "打砖块" : project}
      selectProject={setProject} live={live} packet={packet} session={session} login={()=>setLogin(true)}/>}
    <div className="studio-workbench">
      <section className="studio-stage" id="studio-preview" tabIndex={-1}>
        <div className="studio-section-title"><h2>作品预览</h2><code className="studio-version">{version ? `v${versions.indexOf(version)} · ${version.slice(0,7)}` : "等待版本"}</code></div>
        {packet && version ? <GamePreview key={version} source={packet.versions[version]!}/> :
          <p>{packet?.status === "failed" ? "运行在生成作品前已中断。" : "等待案例版本…"}</p>}
        <div className="studio-comparison"><span>版本对照</span><div className="studio-switch">{versions.map((v,i) =>
          <button key={v} aria-pressed={version === v} onClick={() => {
            const at = steps.findIndex(s => s.version === v && s.kind === "verification.finished");
            if (at >= 0) choose(at, true);
          }}><code>v{i}</code> {i === 0 ? "初始" : "修改后"}</button>)}</div></div>
        {!packet?.challenge && <div className="challenge-launch"><button className="studio-secondary"
          disabled={busy || Boolean(session && !session.write_enabled)} onClick={() => start(false,true)}>给 Agent 出题</button></div>}
        {live && packet?.project_memory && version && (packet.challenge
          ? <ChallengePanel key={packet.id} packet={packet} version={version}
              onDispatch={() => {setSelected(null); setPacket(p => p && {...p, status:"running"}); refresh(n => n+1);}}
              onDiff={showDiff}/>
          : <details className="collision-saved"><summary>项目回归用例</summary>
              <ChallengePanel packet={packet} version={version} onDiff={showDiff}/></details>)}
      </section>
      <section className="studio-timeline">
        <div className="studio-section-title"><h2>修复过程</h2>{steps.length > 1 && !live &&
          <button onClick={() => {if (!playing && index === steps.length-1) choose(0);setPlaying(!playing);}}>
            {playing ? "暂停回放" : "播放回放"}</button>}</div>
        <ol>{steps.map((s,i) => <li key={stepKey(s)}><button className="studio-step" aria-pressed={index === i} onClick={() => choose(i)}>
          <span className="studio-number">{i+1}</span>
          <span><strong>{stepTitle(s,i)}</strong><small>{s.search?.question ?? (s.answer ? `${s.answer.citations.length} 条引用` :
            s.checks ? `${s.checks.filter(c => c.ok).length} / ${s.checks.length} 项通过` : "game.js · 文件差异")}</small></span>
          <span className="studio-time" title="距首次验收">{elapsedLabel(steps[0]!.time, s.time)}</span>
        </button></li>)}</ol>
        {live && <p className="studio-run-status" aria-live="polite">{packet?.challenge && packet.question ? "等待选择碰撞题目" : statusLabel[packet?.status ?? "running"]} {selected !== null && <button onClick={() => setSelected(null)}>跟随最新步骤</button>}</p>}
        {packet?.error && <p className="studio-error">{packet.error}</p>}
        {step && packet && <><div className="studio-tabs" role="group" aria-label="步骤证据">{tabs.map(t =>
          <button key={t.id} aria-pressed={t.id === tab} onClick={() => {
            setPlaying(false);setTab(t.id); if (live && t.id === "rules") setSelected(stepKey(step));
          }}>{t.title}</button>)}</div>
          {tab === "context" && <Suspense fallback={<p role="status">正在加载实测对照…</p>}><ContextComparison/></Suspense>}
          {tab === "rules" ? <RulesPanel key={live ? stepKey(step) : packet.id} packet={packet} step={step} live={live} onAnswered={showAnswer}/>
            : <Evidence packet={packet} step={step} tab={tab}/>}</>}
      </section>
    </div>
    {live && !packet?.challenge && packet?.status === "paused" && packet.question && <p>{packet.question}</p>}
    {live && !packet?.challenge && !packet?.dispatch && (packet?.status === "finished" || (packet?.status === "paused" && packet.question)) && <form className="studio-followup" onSubmit={e => {e.preventDefault();void send();}}>
      <input name="message" autoComplete="off" aria-label={packet.status === "paused" ? "回答 Agent" : "继续修改游戏规则"}
        placeholder={packet.status === "paused" ? "输入回答…" : "继续修改这一版的游戏规则…"} value={text} onChange={e => setText(e.target.value)}/>
      <button disabled={busy || !text.trim()}>发送</button></form>}
    {packet && <footer className="studio-receipt"><div><strong>{live ? "本次运行" : "真实模型录制"}</strong><span>{packet.model || "等待模型"}</span></div>
      <div><span>输入 <b>{format(packet.usage.input_tokens)}</b> tok</span><span>输出 <b>{format(packet.usage.output_tokens)}</b> tok</span></div></footer>}
  </main>;
}
