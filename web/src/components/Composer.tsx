import { useState } from "react";

import type { RunMode } from "../types";

interface Props {
  disabled: boolean;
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

export function Composer({ disabled, onCreate }: Props) {
  const [task, setTask] = useState("");
  const [mode, setMode] = useState<RunMode>("run");
  const [n, setN] = useState(2);
  const [workspace, setWorkspace] = useState("");
  const [busy, setBusy] = useState(false);

  if (disabled) {
    return (
      <div className="border-t border-line px-4 py-3 text-[12px] text-dim">
        只读模式：服务端没配 <code className="text-text">AGENT_WEB_PASSWORD</code>，
        或者你还没登录。
      </div>
    );
  }

  const limit = MODE_LIMITS[mode];

  return (
    <form
      className="space-y-2 border-t border-line px-4 py-3"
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
        value={task}
        onChange={(event) => setTask(event.target.value)}
        rows={2}
        placeholder="要 agent 做什么？例如：修好 .tmp\work 里失败的测试"
        className="w-full resize-y rounded-md border border-line bg-bg px-2 py-1.5 text-[13px] outline-none focus:border-accent"
      />

      <div className="flex items-center gap-2">
        <select
          value={mode}
          onChange={(event) => setMode(event.target.value as RunMode)}
          className="rounded-md border border-line bg-bg px-2 py-1 text-[12.5px] outline-none focus:border-accent"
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
            className="w-[72px] rounded-md border border-line bg-bg px-2 py-1 text-[12.5px] outline-none focus:border-accent"
          />
        )}

        <input
          value={workspace}
          onChange={(event) => setWorkspace(event.target.value)}
          placeholder="workspace（相对仓库根，留空 = 根目录）"
          className="flex-1 rounded-md border border-line bg-bg px-2 py-1 text-[12.5px] outline-none focus:border-accent"
        />

        <button
          type="submit"
          disabled={busy}
          className="rounded-md bg-accent px-4 py-1.5 text-[12.5px] font-medium text-bg disabled:opacity-50"
        >
          {busy ? "发起中…" : "发起"}
        </button>
      </div>
    </form>
  );
}
