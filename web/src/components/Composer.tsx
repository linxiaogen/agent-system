import { useEffect, useRef, useState } from "react";

import type { RunMode } from "../types";
import { FilePicker } from "./FilePicker";
import { TaskField } from "./TaskField";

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
  }) => Promise<boolean>;
}

const MODE_LIMITS: Record<RunMode, [number, number] | null> = {
  run: null,
  fanout: [1, 8],
  team: [1, 4],
};

const field =
  "rounded-md border border-line bg-bg px-2.5 py-1.5 text-[12.5px] outline-none " +
  "transition-colors focus:border-accent/60";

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
  const [selected, setSelected] = useState<string[]>(draft?.files ?? []);
  const [picker,setPicker] = useState<string | null>(null);
  const areaRef = useRef<HTMLTextAreaElement>(null);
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

  return (
    <form
      className="space-y-2 border-t border-line bg-panel/50 px-5 py-3"
      onSubmit={async (event) => {
        event.preventDefault();
        if (!task.trim() || busy) return;
        setBusy(true);
        try {
          const created = await onCreate({
            task: task.trim(),
            workspace: workspace.trim() || null,
            mode,
            n: limit ? n : null,
            ...(mode !== "fanout" && selected.length ? {selected_files:selected} : {}),
          });
          if (created) {
            setTask("");
            setSelected([]);
          }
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
      <TaskField area={areaRef} value={task} onChange={setTask} workspace={workspace}
        mentions={mode !== "fanout" && selected.length < 24}
        onFile={file => setSelected(names => names.includes(file) ? names : [...names, file])}
        className={`${field} w-full resize-y leading-relaxed placeholder:text-dim/60`}
      />

      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="运行模式"
          value={mode}
          onChange={(event) => setMode(event.target.value as RunMode)}
          className={`${field} shrink-0`}
        >
          <option value="run">run · 干活</option>
          <option value="fanout">fanout · 文档级并发评审</option>
          <option value="team">team · 子图 worker 并发调研</option>
        </select>

        {limit && (
          <input
            type="number"
            aria-label="并发路数"
            value={n}
            min={limit[0]}
            max={limit[1]}
            onChange={(event) => setN(Number(event.target.value))}
            title="并发路数"
            className={`${field} tnum w-[68px] shrink-0`}
          />
        )}

        {/* 窄屏把 workspace 换到第二行，否则这个输入框会被挤成一条缝 */}
        <input
          aria-label="工作区路径" autoComplete="off" spellCheck={false}
          value={workspace}
          onChange={(event) => {setWorkspace(event.target.value);changeSelection([]);}}
          placeholder="workspace（相对仓库根，留空 = 根目录）"
          className={`${field} min-w-0 flex-1 basis-full placeholder:text-dim/60 sm:basis-0`}
        />

        {mode !== "fanout" && <button type="button" className={field} onClick={()=>setPicker("")}>选文件</button>}
        <button
          type="submit"
          disabled={busy}
          className="ml-auto shrink-0 rounded-md bg-accent px-4 py-1.5 text-[12.5px] font-medium text-on-accent shadow-[0_0_18px_color-mix(in_srgb,var(--color-accent)_28%,transparent)] transition-all hover:brightness-110 disabled:opacity-50 sm:ml-0"
        >
          {busy ? "发起中…" : "发起"}
        </button>
      </div>
    </form>
  );
}
