import { useEffect, useRef, useState } from "react";

import type { RunMode } from "../types";

interface Props {
  disabled: boolean;
  /** 递增这个值就聚焦输入框（"新对话"按钮用） */
  focusToken?: number;
  onCreate: (body: {
    task: string;
    workspace: string | null;
    mode: RunMode;
    n: number | null;
  }) => Promise<void>;
}

const MODE_LIMITS: Record<RunMode, [number, number] | null> = {
  run: null,
  fanout: [1, 8],
  team: [1, 4],
};

const field =
  "rounded-md border border-line bg-bg px-2.5 py-1.5 text-[12.5px] outline-none " +
  "transition-colors focus:border-accent/60";

export function Composer({ disabled, focusToken = 0, onCreate }: Props) {
  const [task, setTask] = useState("");
  const [mode, setMode] = useState<RunMode>("run");
  const [n, setN] = useState(2);
  const [workspace, setWorkspace] = useState("");
  const [busy, setBusy] = useState(false);
  const areaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (focusToken > 0) areaRef.current?.focus();
  }, [focusToken]);

  if (disabled) {
    return (
      <div className="border-t border-line bg-panel/50 px-5 py-3 text-[12px] text-dim">
        只读模式：服务端没配 <code className="text-text">AGENT_WEB_PASSWORD</code>，或者你还没登录。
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
          await onCreate({
            task: task.trim(),
            workspace: workspace.trim() || null,
            mode,
            n: limit ? n : null,
          });
          setTask("");
        } finally {
          setBusy(false);
        }
      }}
    >
      <textarea
        ref={areaRef}
        value={task}
        onChange={(event) => setTask(event.target.value)}
        rows={2}
        placeholder="要 agent 做什么？例如：修好 .tmp\work 里失败的测试"
        className={`${field} w-full resize-y leading-relaxed placeholder:text-dim/60`}
      />

      <div className="flex items-center gap-2">
        <select
          value={mode}
          onChange={(event) => setMode(event.target.value as RunMode)}
          className={field}
        >
          <option value="run">run · 干活</option>
          <option value="fanout">fanout · 文档级并发评审</option>
          <option value="team">team · 子图 worker 并发调研</option>
        </select>

        {limit && (
          <input
            type="number"
            value={n}
            min={limit[0]}
            max={limit[1]}
            onChange={(event) => setN(Number(event.target.value))}
            title="并发路数"
            className={`${field} tnum w-[68px]`}
          />
        )}

        <input
          value={workspace}
          onChange={(event) => setWorkspace(event.target.value)}
          placeholder="workspace（相对仓库根，留空 = 根目录）"
          className={`${field} flex-1 placeholder:text-dim/60`}
        />

        <button
          type="submit"
          disabled={busy}
          className="rounded-md bg-accent px-4 py-1.5 text-[12.5px] font-medium text-on-accent shadow-[0_0_18px_color-mix(in_srgb,var(--color-accent)_28%,transparent)] transition-all hover:brightness-110 disabled:opacity-50"
        >
          {busy ? "发起中…" : "发起"}
        </button>
      </div>
    </form>
  );
}
