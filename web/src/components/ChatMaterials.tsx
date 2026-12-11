import { useEffect, useRef, useState } from "react";
import { request } from "../api";
import type { UploadedFile } from "../types";
import { ChatIcon } from "./ChatControls";
import "./chat-materials.css";

interface Note { id: string; text: string; enabled: boolean; revision: number; source_run: string | null }
interface Inventory { documents: UploadedFile[]; notes: Note[] }
const documents = ".txt,.md,.rst,.csv,.tsv,.log,.pdf,.docx,.js,.mjs,.cjs,.jsx,.ts,.tsx,.py,.java,.sql,.go,.rs,.c,.cpp,.h,.css,.html,.vue,.sh,.ps1,.toml,.json,.yaml,.yml,.xml,.ini";
const images = ".png,.jpg,.jpeg,.webp";
const describe = (err: unknown) => err instanceof Error ? err.message : String(err);

function endpoint(workspace: string, path = "", params: Record<string,string> = {}) {
  return "/api/chat-materials" + path + "?" + new URLSearchParams({workspace: workspace.trim(), ...params});
}

function upload(workspace: string, file: File, library: boolean) {
  if (file.size === 0 || file.size > 6 * 1024 * 1024) throw new Error("单个文件需大于 0 字节且不超过 6 MiB。");
  return request<UploadedFile>(endpoint(workspace, "/upload", {name: file.name, library: String(library)}), {
    method: "POST", headers: {"Content-Type": "application/octet-stream"}, body: file,
  });
}

export async function uploadAttachments(workspace: string, files: File[]) {
  const ids: string[] = [];
  for (const file of files) ids.push((await upload(workspace, file, false)).id);
  return ids.length ? ids : undefined;
}

function Library({workspace, runId, close}: {workspace: string; runId?: string; close: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [data, setData] = useState<Inventory>();
  const [note, setNote] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const el = dialog.current!;
    let active = true;
    el.showModal();
    request<Inventory>(endpoint(workspace)).then(d => { if (active) setData(d); })
      .catch(e => { if (active) setError(describe(e)); });
    return () => { active = false; el.close(); };
  }, [workspace]);
  async function update(action: () => Promise<unknown>) {
    setWorking(true);
    setError("");
    try {
      await action();
      setData(await request<Inventory>(endpoint(workspace)));
    } catch (err) { setError(describe(err)); }
    finally { setWorking(false); }
  }
  return <dialog ref={dialog} className="chat-library" aria-labelledby="library-title" onCancel={close}>
    <header><div><h2 id="library-title">工作区资料与记忆</h2><small>{workspace || "仓库根目录"}</small></div>
      <button type="button" onClick={close}>关闭</button></header>
    <fieldset disabled={working || !data}>
      <section><h3>知识库</h3><p>同工作区的对话会按问题检索文档，回答中的引用可以点开查看原文。</p>
        {data?.documents.map(doc => <div className="library-row" key={doc.id}><span>{doc.name}</span>
          <button type="button" onClick={() => void update(() => request(endpoint(workspace, "/documents/"+doc.id), {method:"DELETE"}))}>移除</button></div>)}
        <label className="upload-action">加入知识库<input type="file" accept={documents} aria-label="加入知识库"
          onChange={e => { const file = e.target.files?.[0]; e.target.value = "";
            if (file) void update(() => upload(workspace, file, true)); }}/></label>
      </section>
      <section><h3>项目记忆</h3><p>把以后还要沿用的约定保存在这里。每轮对话会载入已启用的条目。</p>
        {data?.notes.map(n => <div className="library-row" key={n.id}>
          <label><input type="checkbox" checked={n.enabled} onChange={() => void update(() =>
            request(endpoint(workspace, "/notes/"+n.id), {method:"PATCH",body:JSON.stringify({enabled:!n.enabled, revision:n.revision})}))}/>
            <span>{n.text}<small>{n.source_run || "工作区设置"}</small></span></label>
          <button type="button" onClick={() => void update(() => request(endpoint(workspace, "/notes/"+n.id, {revision:String(n.revision)}), {method:"DELETE"}))}>删除</button>
        </div>)}
        <textarea aria-label="新项目记忆" maxLength={500} rows={2} value={note} placeholder="例如：所有金额按人民币展示。"
          onChange={e => setNote(e.target.value)}/>
        <button type="button" disabled={!note.trim()} onClick={() => void update(async () => {
          await request(endpoint(workspace, "/notes"), {method:"POST",body:JSON.stringify({text:note.trim(),source_run:runId})});
          setNote("");
        })}>保存记忆</button>
      </section>
    </fieldset>
    {!data && !error && <small role="status">正在读取工作区…</small>}
    {error && <p className="chat-error" role="alert">{error}</p>}
  </dialog>;
}

export function ChatMaterialsBar({workspace, runId, files, change, disabled, showLibrary = true}: {
  workspace: string; runId?: string; files: File[]; change: (files: File[]) => void; disabled: boolean; showLibrary?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  return <>
    <label className="chat-action chat-upload" title="添加文件或图片（最多 6 个，每个最多 6 MiB）"><ChatIcon name="attach"/><span>附件</span><input type="file" aria-label="添加文件或图片" multiple disabled={disabled}
      accept={documents+","+images} onChange={e => {
        const added = Array.from(e.target.files || []);
        e.target.value = "";
        if (files.length + added.length > 6) { setError("每条消息最多 6 个附件。"); return; }
        if (added.some(f => !f.size || f.size > 6*1024*1024)) { setError("单个文件需大于 0 字节且不超过 6 MiB。"); return; }
        setError(""); change([...files, ...added]);
      }}/></label>
    {showLibrary && <button type="button" className="chat-action chat-library-trigger" aria-label="工作区资料与记忆" title="工作区资料与记忆" disabled={disabled}
      onClick={() => setOpen(true)}><ChatIcon name="book"/><span>资料与记忆</span></button>}
    {error && <small className="chat-error" role="alert">{error}</small>}
    {open && <Library workspace={workspace} runId={runId} close={() => setOpen(false)}/>}
  </>;
}
