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

const buttonClass =
  "rounded-md border border-line px-2 py-0.5 text-[11.5px] text-dim transition-colors " +
  "hover:border-dim/40 hover:text-text";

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
  const dotClass = ended
    ? "bg-line"
    : connected
      ? live
        ? "bg-accent dot-live"
        : "bg-ok"
      : "bg-warn";

  return (
    <div className="flex h-10 shrink-0 items-center gap-3 border-b border-line px-5 text-[11.5px] text-dim">
      <span className="font-mono text-[12px] text-text">{run?.run_id ?? "—"}</span>

      <span className="h-3 w-px bg-line" />
      <span className="tnum">
        {run?.mode ?? ""}
        <span className="text-dim/50"> · </span>
        {run?.status ?? ""}
      </span>

      {budget && (
        <>
          <span className="h-3 w-px bg-line" />
          <span className="tnum font-mono">
            step {budget.step}/{budget.maxSteps}
          </span>
          <span className="tnum font-mono text-dim/80">{budget.tokensUsed} tok</span>
        </>
      )}

      <div className="ml-auto flex items-center gap-2">
        {retries > 0 && !ended && <span className="text-warn">重连中 · {retries}</span>}
        {!connected && !ended && retries === 0 && <span className="text-warn">连接中…</span>}

        <span
          className={`inline-block h-1.5 w-1.5 rounded-full ${dotClass}`}
          title={ended ? "已结束" : connected ? "已连接" : "未连接"}
        />

        <button
          type="button"
          onClick={onToggleArtifacts}
          className={
            artifactsOpen
              ? "rounded-md border border-accent/40 bg-accent/10 px-2 py-0.5 text-[11.5px] text-accent transition-colors hover:bg-accent/20"
              : buttonClass
          }
        >
          产物{artifactCount > 0 ? ` ${artifactCount}` : ""}
        </button>

        <button type="button" onClick={onHistory} className={buttonClass}>
          历史快照
        </button>

        {live && (
          <button
            type="button"
            onClick={onCancel}
            className="rounded-md border border-err/40 px-2 py-0.5 text-[11.5px] text-err transition-colors hover:bg-err/10"
          >
            取消运行
          </button>
        )}
      </div>
    </div>
  );
}
