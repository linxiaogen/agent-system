import type { ToolCallBrief } from "../types";

interface Props {
  reason: string;
  calls: ToolCallBrief[];
  resolved?: { decision: string; status: string };
  onDecide: (decision: "approve" | "deny") => void;
  /** 登录 + run 停着的时候才能点 */
  canAct: boolean;
}

export function ApprovalCard({ reason, calls, resolved, onDecide, canAct }: Props) {
  const decided = resolved != null;
  const approved = resolved?.decision === "approve";

  return (
    <div
      className={`rounded-lg border bg-panel2 ${
        decided ? (approved ? "border-ok/40" : "border-err/40") : "border-warn/50"
      }`}
    >
      <div className="flex items-center gap-2 border-b border-line px-3 py-1.5">
        <span className="text-warn">⚠</span>
        <span className="text-[12.5px] text-warn">需要你批准</span>
        <span className="text-[12px] text-dim">{reason}</span>
      </div>

      <div className="space-y-2 px-3 py-2">
        {calls.map((call, index) => (
          <pre
            key={call.call_id ?? index}
            className="overflow-auto whitespace-pre-wrap break-all rounded-md bg-bg p-2 font-mono text-[12px] text-text"
          >
            {call.name === "run_command"
              ? String((call.args as { command?: string }).command ?? "")
              : JSON.stringify(call.args, null, 2)}
          </pre>
        ))}

        <div className="flex items-center gap-2">
          {decided ? (
            <span className={approved ? "text-ok" : "text-err"}>
              {approved ? "✓ 已批准" : "✗ 已拒绝"}
            </span>
          ) : canAct ? (
            <>
              <button
                type="button"
                onClick={() => onDecide("approve")}
                className="rounded-md bg-ok/15 px-3 py-1 text-[12px] text-ok hover:bg-ok/25"
              >
                批准
              </button>
              <button
                type="button"
                onClick={() => onDecide("deny")}
                className="rounded-md bg-err/15 px-3 py-1 text-[12px] text-err hover:bg-err/25"
              >
                拒绝
              </button>
            </>
          ) : (
            <span className="text-[12px] text-dim">登录后可以批准或拒绝</span>
          )}
        </div>
      </div>
    </div>
  );
}
