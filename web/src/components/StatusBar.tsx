import { formatDuration } from "../blocks";
import { modeName } from "../runModes";
import type { Budget } from "../blocks";
import type { RunSummaryRow } from "../types";

interface Props {
  run: RunSummaryRow | null;
  showRunId: boolean;
  /** 实时状态（来自事件流）；为空时退回 run.status */
  status?: string | null;
  budget: Budget | null;
  connected: boolean;
  retries: number;
  ended: boolean;
  elapsedMs: number | null;
  showTools: boolean;
  artifactCount: number;
  artifactsOpen: boolean;
  onCancel: () => void;
  onToggleTools: () => void;
  onToggleArtifacts: () => void;
}

const buttonClass =
  "rounded-md border border-line px-2 py-0.5 text-[11.5px] text-dim transition-colors " +
  "hover:border-dim/40 hover:text-text";

export function StatusBar({
  run,
  showRunId,
  status,
  budget,
  connected,
  retries,
  ended,
  elapsedMs,
  showTools,
  artifactCount,
  artifactsOpen,
  onCancel,
  onToggleTools,
  onToggleArtifacts,
}: Props) {
  // 状态优先用事件流推出来的那个（列表里的快照可能已经过期）
  const shown = status ?? run?.status ?? null;
  const live = shown === "running";
  const paused = shown === "waiting";

  // 没选 run 时别显示"连接中…"和"— | ·"，那是在描述一个不存在的东西
  if (!run) {
    return (
      <div className="flex h-10 shrink-0 items-center gap-3 border-b border-line px-5 text-[11.5px] text-dim">
        <span className="text-dim/70">没有选中的 run</span>
        <span className="ml-auto text-dim/50">左边列表点一个，或在下面发起新的</span>
      </div>
    );
  }

  // 状态灯要能区分「跑着」「等你操作」「结束」
  let dotClass = "bg-line";
  if (paused) dotClass = "bg-warn dot-live";
  else if (live) dotClass = connected ? "bg-accent dot-live" : "bg-warn";
  else if (!ended) dotClass = connected ? "bg-ok" : "bg-warn";

  return (
    <div className="flex h-10 shrink-0 items-center gap-2 overflow-hidden border-b border-line px-3 text-[11.5px] text-dim sm:gap-3 sm:px-5">
      {/* 窄屏只留尾部：完整 run_id 会把右边的按钮挤出屏幕 */}
      {showRunId && <><span className="max-w-[86px] truncate font-mono text-[12px] text-text sm:max-w-none">
        {run.run_id}
      </span>

      <span className="hidden h-3 w-px bg-line sm:block" /></>}
      <span className={`tnum shrink-0 whitespace-nowrap ${paused ? "text-warn" : ""}`}>
        {modeName(run.mode)}
        <span className="text-dim/50"> · </span>
        {shown}
      </span>

      {paused && (
        <span className="hidden shrink-0 whitespace-nowrap rounded border border-warn/40 bg-warn/10 px-1.5 py-0.5 text-[10.5px] text-warn sm:inline-block">
          等你审批 / 回答
        </span>
      )}

      {budget && (
        <span className="hidden shrink-0 items-center gap-3 sm:flex">
          <span className="h-3 w-px bg-line" />
          <span className="tnum whitespace-nowrap font-mono">
            step {budget.step}/{budget.maxSteps}
          </span>
          {/* 这一轮实际发出去多少 / 预算多少：快压满时变色，免得"聊到突然卡住" */}
          {budget.contextTokens != null && budget.contextLimit ? (
            <span
              className={`tnum whitespace-nowrap font-mono ${
                budget.contextTokens / budget.contextLimit >= 0.9
                  ? "text-warn"
                  : budget.contextTokens / budget.contextLimit >= 0.7
                    ? "text-text/80"
                    : "text-dim/80"
              }`}
              title={`第 ${budget.step} 轮输入约 ${Math.round(budget.contextTokens / 1000)}k / 预算 ${Math.round(budget.contextLimit / 1000)}k`}
            >
              ctx {Math.round(budget.contextTokens / 1000)}k/{Math.round(budget.contextLimit / 1000)}k
            </span>
          ) : null}
          <span className="tnum whitespace-nowrap font-mono text-dim/80">{budget.tokensUsed} tok</span>
        </span>
      )}

      {elapsedMs != null && (
        <>
          <span className="hidden h-3 w-px bg-line sm:block" />
          <span className="tnum shrink-0 whitespace-nowrap font-mono text-dim/80">
            {formatDuration(elapsedMs / 1000)}
          </span>
        </>
      )}

      <div className="ml-auto flex shrink-0 items-center gap-2">
        {retries > 0 && !ended && (
          <span className="hidden whitespace-nowrap text-warn sm:inline">重连中 · {retries}</span>
        )}
        {!connected && !ended && retries === 0 && (
          <span className="hidden whitespace-nowrap text-warn sm:inline">连接中…</span>
        )}

        <span
          className={`inline-block h-1.5 w-1.5 shrink-0 rounded-full ${dotClass}`}
          title={ended ? "已结束" : connected ? "已连接" : "未连接"}
        />

        <button
          type="button"
          onClick={onToggleTools}
          className={`${buttonClass} hidden whitespace-nowrap sm:inline`}
        >
          {showTools ? "隐藏工具" : "显示工具"}
        </button>

        <button
          type="button"
          onClick={onToggleArtifacts}
          className={
            artifactsOpen
              ? "whitespace-nowrap rounded-md border border-accent/40 bg-accent/10 px-2 py-0.5 text-[11.5px] text-accent transition-colors hover:bg-accent/20"
              : `${buttonClass} whitespace-nowrap`
          }
        >
          产物{artifactCount > 0 ? ` ${artifactCount}` : ""}
        </button>

        {live && (
          <button
            type="button"
            onClick={onCancel}
            className="whitespace-nowrap rounded-md border border-err/40 px-2 py-0.5 text-[11.5px] text-err transition-colors hover:bg-err/10"
          >
            取消<span className="hidden sm:inline">运行</span>
          </button>
        )}
      </div>
    </div>
  );
}
