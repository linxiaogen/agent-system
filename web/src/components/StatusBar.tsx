import type { Budget } from "../blocks";
import type { RunSummaryRow } from "../types";

interface Props {
  run: RunSummaryRow | null;
  budget: Budget | null;
  connected: boolean;
  retries: number;
  ended: boolean;
  artifactCount: number;
  artifactsOpen: boolean;
  onCancel: () => void;
  onHistory: () => void;
  onToggleArtifacts: () => void;
}

export function StatusBar({
  run,
  budget,
  connected,
  retries,
  ended,
  artifactCount,
  artifactsOpen,
  onCancel,
  onHistory,
  onToggleArtifacts,
}: Props) {
  const live = run?.status === "running";

  return (
    <div className="flex items-center gap-3 border-b border-line px-4 py-2 text-[12px] text-dim">
      <span className="font-mono text-text">{run?.run_id ?? "—"}</span>
      <span>
        {run?.mode ?? ""} · {run?.status ?? ""}
      </span>

      {budget && (
        <span className="font-mono">
          step {budget.step}/{budget.maxSteps} · tokens {budget.tokensUsed}
        </span>
      )}

      <span className="ml-auto flex items-center gap-2">
        {retries > 0 && !ended && <span className="text-warn">重连中（第 {retries} 次）</span>}
        {!connected && !ended && retries === 0 && <span className="text-warn">连接中…</span>}
        <span
          className={`inline-block h-2 w-2 rounded-full ${
            ended ? "bg-dim" : connected ? "bg-ok" : "bg-warn"
          }`}
          title={ended ? "已结束" : connected ? "已连接" : "未连接"}
        />
      </span>

      {live && (
        <button
          type="button"
          onClick={onCancel}
          className="rounded-md border border-err/40 px-2 py-0.5 text-err hover:bg-err/10"
        >
          取消运行
        </button>
      )}

      <button
        type="button"
        onClick={onToggleArtifacts}
        className={`rounded-md border px-2 py-0.5 hover:bg-panel2 ${
          artifactsOpen ? "border-accent/50 text-accent" : "border-line"
        }`}
      >
        产物 {artifactCount > 0 ? `(${artifactCount})` : ""}
      </button>

      <button
        type="button"
        onClick={onHistory}
        className="rounded-md border border-line px-2 py-0.5 hover:bg-panel2"
      >
        历史快照
      </button>
    </div>
  );
}
