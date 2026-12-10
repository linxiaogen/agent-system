import { useEffect, useRef, useState } from "react";

import { DiffView } from "./DiffView";
import { CopyButton } from "./CopyButton";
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
  // 必须同时有 hunk 头（@@ -a,b +c,d @@）和 +++ 文件头才算 unified diff。
  // 只看"以 --- 开头"会把 run_command 的输出当成 diff——它的结果正是
  // `exit_code: 0` 后面跟 `--- stdout ---`，会被错标成新增/删除。
  const hasDiff = Boolean(
    result &&
      /^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@/m.test(result.output) &&
      /^\+\+\+ /m.test(result.output),
  );
  const lines = result ? result.output.split("\n").length : 0;

  return (
    <div className="rounded-lg border border-line bg-panel">
      {/* 折叠按钮和复制按钮是兄弟节点：button 不能嵌套 button，
          否则点复制会连带把卡片收起 */}
      <div className="flex items-center gap-2 px-3.5 py-1.5">
        <button
          type="button"
          onClick={() => setOpen((value) => !value)}
          className="flex min-w-0 flex-1 items-center gap-2 text-left transition-colors hover:text-text"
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
          <span className="tnum ml-auto flex shrink-0 items-center gap-2 text-[11px] text-dim">
            {result && !open && <span>{lines} 行</span>}
            <span>{result?.durationMs != null ? `${Math.round(result.durationMs)}ms` : ""}</span>
          </span>
        </button>

        <CopyButton
          text={
            // run_command 复制命令本身；其他工具复制入参 JSON
            name === "run_command" && typeof (args as { command?: unknown }).command === "string"
              ? String((args as { command: string }).command)
              : JSON.stringify(args, null, 2)
          }
        />
      </div>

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
