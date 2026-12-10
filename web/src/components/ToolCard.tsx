import { useEffect, useRef, useState } from "react";

import { DiffView } from "./DiffView";
import type { ToolResultData } from "../blocks";

interface Props {
  name: string;
  args: unknown;
  result?: ToolResultData;
  /** run 停在审批上：这张卡不是"在跑"，是"等你点头" */
  pending?: boolean;
}

/** 超过这个长度默认折叠——一次 `dir` 或 `pytest` 的输出能占好几屏 */
const COLLAPSE_OVER = 420;

/** 一次工具调用：入参 + 结果，可折叠。 */
export function ToolCard({ name, args, result, pending = false }: Props) {
  const [open, setOpen] = useState(true);
  const autoCollapsed = useRef(false);

  // 结果到达时再决定要不要折叠（挂载时还没有 result）
  useEffect(() => {
    if (!result || autoCollapsed.current) return;
    autoCollapsed.current = true;
    if (result.output.length > COLLAPSE_OVER) setOpen(false);
  }, [result]);

  const ok = result?.ok ?? true;
  const hasDiff = Boolean(result && /^(---|\+\+\+|@@)/m.test(result.output));
  const lines = result ? result.output.split("\n").length : 0;

  return (
    <div className="rounded-lg border border-line bg-panel">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="flex w-full items-center gap-2 px-3.5 py-1.5 text-left transition-colors hover:bg-panel2/60"
      >
        <span className="text-[10px] text-dim/70">{open ? "▾" : "▸"}</span>
        <span className="text-accent">⚙</span>
        <span className="font-mono text-[12px] text-text">{name}</span>
        {result ? (
          <span className={ok ? "text-ok" : "text-err"}>{ok ? "✓" : "✗"}</span>
        ) : pending ? (
          <span className="rounded border border-warn/40 bg-warn/10 px-1.5 text-[10.5px] text-warn">
            等待审批
          </span>
        ) : (
          <span className="text-[11.5px] text-dim">运行中…</span>
        )}
        <span className="tnum ml-auto flex items-center gap-2 text-[11px] text-dim">
          {result && !open && <span>{lines} 行</span>}
          <span>{result?.durationMs != null ? `${Math.round(result.durationMs)}ms` : ""}</span>
        </span>
      </button>

      {open && (
        <div className="space-y-2 border-t border-line/60 px-3.5 py-2.5">
          <pre className="max-h-[160px] overflow-auto whitespace-pre-wrap break-all rounded-md border border-line-soft bg-bg p-2 font-mono text-[11.5px] text-dim">
            {JSON.stringify(args, null, 2)}
          </pre>

          {result && (
            <div>
              {hasDiff ? (
                <DiffView diff={result.output} />
              ) : (
                <pre className="max-h-[420px] overflow-auto whitespace-pre-wrap break-words rounded-md border border-line-soft bg-bg p-2.5 font-mono text-[11.5px] text-text">
                  {result.output}
                </pre>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
