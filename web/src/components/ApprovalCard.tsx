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
  // 服务端的 decision 是对象（{type:"approve"}），看 status 更靠谱
  const approved = resolved?.status === "approved" || resolved?.decision === "approve";

  const frame = decided
    ? approved
      ? "border-ok/30 bg-ok/[0.05]"
      : "border-err/30 bg-err/[0.05]"
    : "border-warn/35 bg-warn/[0.06]";

  return (
    <div className={`overflow-hidden rounded-lg border ${frame}`}>
      <div className="flex items-center gap-2 px-3.5 py-1.5">
        <span className={decided ? (approved ? "text-ok" : "text-err") : "text-warn"}>
          {decided ? (approved ? "✓" : "✕") : "⚠"}
        </span>
        <span
          className={`text-[11.5px] font-medium tracking-wide ${
            decided ? (approved ? "text-ok" : "text-err") : "text-warn"
          }`}
        >
          {decided ? (approved ? "已批准" : "已拒绝") : "需要你批准"}
        </span>
        <span className="text-[11.5px] text-dim">{reason}</span>
      </div>

      <div className="space-y-2 border-t border-line/60 px-3.5 py-2.5">
        {calls.map((call, index) => (
          <pre
            key={call.call_id ?? index}
            className="overflow-auto whitespace-pre-wrap break-all rounded-md border border-line-soft bg-bg p-2 font-mono text-[11.5px] text-text"
          >
            {call.name === "run_command"
              ? String((call.args as { command?: string }).command ?? "")
              : JSON.stringify(call.args, null, 2)}
          </pre>
        ))}

        <div className="flex items-center gap-2">
          {decided ? null : canAct ? (
            <>
              <button
                type="button"
                onClick={() => onDecide("approve")}
                className="rounded-md border border-ok/40 bg-ok/15 px-3 py-1 text-[12px] text-ok transition-colors hover:bg-ok/25"
              >
                批准并执行
              </button>
              <button
                type="button"
                onClick={() => onDecide("deny")}
                className="rounded-md border border-err/40 px-3 py-1 text-[12px] text-err transition-colors hover:bg-err/10"
              >
                拒绝
              </button>
            </>
          ) : (
            <span className="text-[11.5px] text-dim">登录后可以批准或拒绝</span>
          )}
        </div>
      </div>
    </div>
  );
}
