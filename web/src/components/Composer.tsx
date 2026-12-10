import { useEffect, useRef, useState } from "react";

import type { RunMode } from "../types";

interface Props {
  disabled: boolean;
  /** 服务端是否配了口令。false = 写接口整体关闭；true 但未登录 = 只是没登录 */
  writeEnabled?: boolean;
  /** 静态演示（没有后端）：文案要说清楚是录像，别让人以为是坏了 */
  demo?: boolean;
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

export function Composer({
  disabled,
  writeEnabled = false,
  demo = false,
  focusToken = 0,
  onCreate,
}: Props) {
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

      <div className="flex flex-wrap items-center gap-2">
        <select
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
          value={workspace}
          onChange={(event) => setWorkspace(event.target.value)}
          placeholder="workspace（相对仓库根，留空 = 根目录）"
          className={`${field} min-w-0 flex-1 basis-full placeholder:text-dim/60 sm:basis-0`}
        />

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
