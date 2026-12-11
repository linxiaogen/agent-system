import { useEffect, useState } from "react";
import { request } from "../api";
import type { Session } from "../types";
import type { MemoryNote, Recording } from "./recording";
import demo from "./memory-demo.json";

function Source({note}: {note: MemoryNote}) {
  return <small>来源 · {note.source_run
    ? <a href={`?studioRun=${encodeURIComponent(note.source_run)}&memory=1`}>会话 {note.source_run}</a>
    : "项目设置"} · v{note.revision}</small>;
}

function Editor({project, run}: {project:string; run:string | null}) {
  const url = `/api/studio/projects/${encodeURIComponent(project)}/memory`;
  const [notes,setNotes] = useState<MemoryNote[]>([]);
  const [editing,setEditing] = useState<MemoryNote | null>(null);
  const [text,setText] = useState("");
  const [confirm,setConfirm] = useState("");
  const [error,setError] = useState("");
  const [pending,setPending] = useState(true);
  const [reload,setReload] = useState(0);
  useEffect(() => {
    let active = true;
    request<MemoryNote[]>(url).then(data => {if (active) setNotes(data);})
      .catch(e => {if (active) setError(String(e));}).finally(() => {if (active) setPending(false);});
    return () => {active=false;};
  },[url,reload]);

  async function change(method:string, suffix:string, body?:object) {
    if (pending) return;
    setPending(true);setError("");
    try {
      await request(url+suffix,{method,body:body && JSON.stringify(body)});
      if (method === "POST" || (editing && suffix.startsWith("/"+editing.id))) {
        setEditing(null);setText("");
      }
    } catch(e) {setError(e instanceof Error ? e.message : "保存失败");}
    finally {setConfirm("");setReload(n=>n+1);}
  }

  return <section aria-label="管理项目约定"><h3>当前约定 · {project}</h3>
    {!notes.length && <p>{pending ? "正在读取约定…" : "这个项目还没有保存约定。"}</p>}
    <ul>{notes.map(note=><li key={note.id}>
      <div><strong>{note.text}</strong>{!note.enabled && <span> · 已停用</span>}<Source note={note}/></div>
      <div className="memory-actions">
        <button disabled={pending} onClick={()=>{setEditing(note);setText(note.text);setConfirm("");}}>修改</button>
        <button disabled={pending} onClick={()=>void change("PATCH","/"+note.id,{revision:note.revision,enabled:!note.enabled})}>{note.enabled?"停用":"启用"}</button>
        {confirm !== note.id ? <button disabled={pending} onClick={()=>setConfirm(note.id)}>删除</button> :
          <><button disabled={pending} onClick={()=>void change("DELETE",`/${note.id}?revision=${note.revision}`)}>确认删除</button>
            <button onClick={()=>setConfirm("")}>取消</button></>}
      </div>
    </li>)}</ul>
    <form onSubmit={e=>{e.preventDefault();if(text.trim()) void (editing
      ? change("PATCH","/"+editing.id,{text:text.trim(),revision:editing.revision})
      : change("POST","",{text:text.trim(),source_run:run}));}}>
      <label>{editing?"修改约定":"添加约定"}<input required maxLength={500} value={text}
        onChange={e=>setText(e.target.value)} placeholder="例如：新玩法要支持触屏"/></label>
      <button disabled={pending || !text.trim()}>保存约定</button>
      {editing && <button type="button" onClick={()=>{setEditing(null);setText("");}}>取消修改</button>}
    </form>
    {error && <p role="alert" className="studio-error">{error}</p>}
    <small>启用的约定会随下一个新会话载入。</small>
  </section>;
}

function IsolationDemo() {
  const [index,setIndex] = useState(0);
  const row = demo[index]!;
  return <section className="memory-demo"><h3>跨会话读取演示</h3>
    <p>在「打砖块」的第一个会话保存“新玩法要支持触屏”。下面是脚本模型在两个新会话中实际收到的项目约定。</p>
    <div className="studio-switch">{demo.map((item,i)=><button key={item.run} aria-pressed={i===index}
      onClick={()=>setIndex(i)}>{i===0?"同项目":"其他项目"} · {item.project}</button>)}</div>
    <div className="memory-observation" aria-live="polite"><strong>{row.received.length ? row.received[0]!.text : "未载入项目约定"}</strong>
      <small>读取会话 · {row.run}{row.received.map(note=>"　来源 · "+note.source_run).join("")}</small></div>
  </section>;
}

export default function ProjectMemory({project,selectProject,live,packet,session,login}:{
  project:string;selectProject:(v:string)=>void;live:string | null;packet:Recording | null;
  session:Session | null;login:()=>void;
}) {
  const [draft,setDraft] = useState(project);
  const [projects,setProjects] = useState<string[]>([]);
  const [error,setError] = useState("");
  useEffect(()=>{
    let active=true;
    if (session?.authenticated) request<string[]>("/api/studio/projects").then(data=>{if(active)setProjects(data);})
      .catch(e=>{if(active)setError(String(e));});
    return ()=>{active=false;};
  },[session?.authenticated,project]);
  const snapshot=packet?.project_memory;
  return <section className="studio-memory" id="studio-memory" aria-label="项目记忆">
    {live && <div><h3>本次会话载入的约定</h3>
      {snapshot ? <><small>项目 · {snapshot.project}</small>{snapshot.notes.length ? <ul>{snapshot.notes.map(note=>
        <li key={note.id}><strong>{note.text}</strong><Source note={note}/></li>)}</ul> : <p>启动时没有启用的约定。</p>}</>
        : <p>{packet ? "此会话没有项目记忆快照。" : "等待读取会话…"}</p>}
    </div>}
    {!live && <IsolationDemo/>}
    {session?.authenticated && (!live || snapshot) ? <div>
      {!live && <form className="memory-project" onSubmit={e=>{e.preventDefault();selectProject(draft.trim());}}>
        <label>新会话所属项目<input value={draft} list="studio-projects" required maxLength={40}
          pattern="[\p{L}\p{N}_\-]+" title="项目名可用汉字、字母、数字、下划线和短横线"
          onChange={e=>setDraft(e.target.value)}/></label>
        <datalist id="studio-projects">{[...new Set(["打砖块",project,...projects])].map(p=><option key={p} value={p}/>)}</datalist>
        <button disabled={!draft.trim() || draft.trim()===project}>切换项目</button>
      </form>}
      <Editor key={project} project={project} run={live}/>
    </div> : !live && session?.write_enabled && <button onClick={login}>登录管理项目约定</button>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
