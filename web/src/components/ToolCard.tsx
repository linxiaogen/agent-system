import { DiffView } from "./DiffView";
import type { ToolResultData } from "../blocks";

interface Props {
  name: string;
  args: unknown;
  result?: ToolResultData;
}

/** 一次工具调用：入参 + 结果。有意做成"调用和结果长在一起"的卡片。 */
export function ToolCard({ name, args, result }: Props) {
  const ok = result?.ok ?? true;
  const hasDiff = Boolean(result && /^(---|\+\+\+|@@)/m.test(result.output));

  return (
    <div className="rounded-lg border border-line bg-panel">
      <div className="flex items-center gap-2 border-b border-line px-3 py-1.5">
        <span className="text-accent">⚙</span>
        <span className="font-mono text-[12.5px] text-text">{name}</span>
        {result ? (
          <span className={ok ? "text-ok" : "text-err"}>{ok ? "✓" : "✗"}</span>
        ) : (
          <span className="text-dim">运行中…</span>
        )}
        <span className="ml-auto text-[11.5px] text-dim">
          {result?.durationMs != null ? `${Math.round(result.durationMs)}ms` : ""}
        </span>
      </div>

      <div className="px-3 py-2">
        <pre className="max-h-[160px] overflow-auto whitespace-pre-wrap break-all rounded-md bg-bg p-2 font-mono text-[12px] text-dim">
          {JSON.stringify(args, null, 2)}
        </pre>

        {result && (
          <div className="mt-2">
            {hasDiff ? (
              <DiffView diff={result.output} />
            ) : (
              <pre className="max-h-[420px] overflow-auto whitespace-pre-wrap break-words rounded-md bg-bg p-2 font-mono text-[12px] text-text">
                {result.output}
              </pre>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
