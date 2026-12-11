import { useEffect, useRef, useState } from "react";

import type { RunMode } from "../types";
import { modes } from "../runModes";
import { FilePicker } from "./FilePicker";
import { TaskField } from "./TaskField";
import { ChatMaterialsBar, uploadAttachments } from "./ChatMaterials";
import { AttachmentChips, ChatIcon, SendButton } from "./ChatControls";

export interface TaskDraft {
  task: string; workspace: string; mode: RunMode; files: string[];
}

interface Props {
  disabled: boolean;
  /** 服务端是否配了口令。false = 写接口整体关闭；true 但未登录 = 只是没登录 */
  writeEnabled?: boolean;
  /** 静态演示（没有后端）：文案要说清楚是录像，别让人以为是坏了 */
  demo?: boolean;
  /** 递增这个值就聚焦输入框（"新对话"按钮用） */
  focusToken?: number;
  draft?: TaskDraft;
  onCreate: (body: {
    task: string;
    workspace: string | null;
    mode: RunMode;
    n: number | null;
    selected_files?: string[];
    attachment_ids?: string[];
  }) => Promise<boolean>;
}

const MODE_LIMITS: Record<RunMode, [number, number] | null> = {
  run: null,
  fanout: [1, 8],
  team: [1, 4],
};

const modeOrder: RunMode[] = ["run", "team", "fanout"];

export function Composer({
  disabled,
  writeEnabled = false,
  demo = false,
  focusToken = 0,
  draft,
  onCreate,
}: Props) {
  const [task, setTask] = useState(draft?.task ?? "");
  const [mode, setMode] = useState<RunMode>(draft?.mode ?? "run");
  const [n, setN] = useState(2);
  const [workspace, setWorkspace] = useState(draft?.workspace ?? "");
  const [busy, setBusy] = useState(false);
  const [attachments, setAttachments] = useState<File[]>([]);
  const [uploadError, setUploadError] = useState("");
  const [selected, setSelected] = useState<string[]>(draft?.files ?? []);
  const [picker,setPicker] = useState<string | null>(null);
  const areaRef = useRef<HTMLTextAreaElement>(null);
  const settings = useRef<HTMLDialogElement>(null);
  function changeSelection(next: string[]) {
    let text = task;
    for (const path of selected.filter(name => !next.includes(name))) {
      const escaped = path.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      text = text.replace(new RegExp("(^|[\\s\\p{Script=Han}，。；：（(])@" + escaped + "(?=$|[\\s，。；：）)])", "gu"), "$1");
    }
    setTask(text);
    setSelected(next);
  }

  useEffect(() => {
    if (focusToken > 0) areaRef.current?.focus();
  }, [focusToken]);

  if (disabled) {
    // 两种"不能发"是完全不同的原因，混成一句话会让人去查服务端配置
    // （真机上就这样被误导过：口令明明配了，提示却说没配）
    return (
      <div className="border-t border-line bg-panel/50 px-5 py-3 text-[12px] text-dim">
        {demo ? (
          <>
            静态演示：这些是真实运行<strong className="text-text/90">录下来</strong>的回放，
            页面没有后端，不能发起新任务。想真跑，本地 <code className="text-text">agent web</code> 一条命令。
          </>
        ) : writeEnabled ? (
          <>
            只读模式：还没有登录 —— 点右上角<code className="mx-1 text-text">登录</code>
            后就可以发起 run、审批和接着聊。
          </>
        ) : (
          <>
            只读模式：服务端没配 <code className="text-text">AGENT_WEB_PASSWORD</code>，
            写接口整体关闭（只能回放）。
          </>
        )}
      </div>
    );
  }

  const limit = MODE_LIMITS[mode];
  const ready = Boolean(task.trim() || attachments.length);

  return (<>
    <form className="chat-composer"
      onSubmit={async (event) => {
        event.preventDefault();
        if (!ready || busy || event.currentTarget.querySelector("dialog[open]")) return;
        setBusy(true);
        setUploadError("");
        try {
          const ids = await uploadAttachments(workspace, attachments);
          const created = await onCreate({
            task: task.trim() || "请分析附件。",
            attachment_ids: ids,
            workspace: workspace.trim() || null,
            mode,
            n: limit ? n : null,
            ...(mode !== "fanout" && selected.length ? {selected_files:selected} : {}),
          });
          if (created) {
            setTask("");
            setSelected([]);
            setAttachments([]);
          }
        } catch (error) {
          setUploadError(error instanceof Error ? error.message : String(error));
        } finally {
          setBusy(false);
        }
      }}
    >
      {mode !== "fanout" && selected.length > 0 && <div className="work-chips">{selected.map(path =>
        <span key={path} className="work-material">
          <button type="button" aria-label={"预览已选文件 "+path} onClick={() => setPicker(path)}>{path} · 已选择</button>
          <button type="button" aria-label={"移除 "+path} onClick={() => changeSelection(selected.filter(p => p !== path))}>×</button>
        </span>)}</div>}
      {picker !== null && <FilePicker workspace={workspace} selected={selected} setSelected={changeSelection}
        initialPath={picker} close={()=>setPicker(null)}/>}
      <AttachmentChips files={attachments} busy={busy}
        remove={index => setAttachments(files => files.filter((_, i) => i !== index))}/>
      <TaskField area={areaRef} value={task} onChange={setTask} workspace={workspace} busy={busy}
        mentions={mode !== "fanout" && selected.length < 24}
        onFile={file => setSelected(names => names.includes(file) ? names : [...names, file])}
        className="chat-input"
      />

      {uploadError && <p className="chat-error" role="alert">{uploadError}</p>}
      <div className="chat-toolbar">
        <ChatMaterialsBar key={workspace} workspace={workspace} files={attachments} change={setAttachments}
          disabled={busy} showLibrary={mode === "run"}/>
        {mode !== "fanout" && <button type="button" className="chat-action" aria-label="选择工作区文件" title="选择工作区文件"
          disabled={busy} onClick={()=>setPicker("")}><ChatIcon name="folder"/><span>工作区文件</span></button>}
        <button type="button" className="chat-mode" disabled={busy} aria-haspopup="dialog" aria-label={"对话设置，"+modes[mode].label}
          title={"对话设置 · "+(workspace || "仓库根目录")} onClick={() => settings.current?.showModal()}>
          {modes[mode].label}<ChatIcon name="down"/>
        </button>
        <SendButton ready={ready} busy={busy}/>
      </div>
    </form>
    <dialog ref={settings} className="chat-settings" aria-label="对话设置">
      <form method="dialog">
        <h2>对话设置</h2>
        <fieldset className="mode-options"><legend>运行模式</legend>
          {modeOrder.map(next => <label key={next}>
            <input type="radio" name="mode" value={next} checked={mode === next} onChange={() => {
              setMode(next);
              const range = MODE_LIMITS[next];
              if (range) setN(Math.min(n, range[1]));
              setUploadError("");
            }}/>
            <span><strong>{modes[next].label}</strong><small>{modes[next].help}</small></span>
          </label>)}
        </fieldset>
        {limit && <label>{mode === "team" ? "最多几位调研成员" : "最多几个评审角度"}<select value={n} onChange={e => setN(Number(e.target.value))}>
          {Array.from({length:limit[1]}, (_, i) => <option key={i+1}>{i+1}</option>)}
        </select></label>}
        <label>工作区路径<input name="workspace" autoComplete="off" spellCheck={false} value={workspace}
          placeholder="留空使用仓库根目录" onChange={e => {setWorkspace(e.target.value);changeSelection([]);setAttachments([]);setUploadError("");}}/></label>
        <button type="submit">完成</button>
      </form>
    </dialog>
  </>);
}
