import type { RunSummaryRow } from "../types";

interface Props {
  runs: RunSummaryRow[];
  currentRun: string | null;
  onSelect: (run: RunSummaryRow) => void;
}

const dotClass: Record<string, string> = {
  running: "bg-accent",
  waiting: "bg-warn",
  finished: "bg-ok",
  failed: "bg-err",
};

function formatTime(iso: string | null): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`;
}

export function RunList({ runs, currentRun, onSelect }: Props) {
  return (
    <div className="h-full overflow-y-auto">
      {runs.length === 0 && <div className="p-4 text-[12.5px] text-dim">还没有 run。</div>}
      {runs.map((run) => {
        const active = run.run_id === currentRun;
        return (
          <button
            key={run.run_id}
            type="button"
            onClick={() => onSelect(run)}
            className={`block w-full border-b border-line px-3 py-2 text-left hover:bg-panel2 ${
              active ? "bg-panel2" : ""
            }`}
          >
            <div className="flex items-center gap-2 text-[11.5px] text-dim">
              <span
                className={`inline-block h-2 w-2 rounded-full ${
                  dotClass[run.status] ?? "bg-dim"
                }`}
              />
              <span>{run.mode}</span>
              <span>{run.events} 事件</span>
            </div>
            <div className="mt-0.5 truncate text-[12.5px] text-text">
              {run.task || "（无任务描述）"}
            </div>
            <div className="mt-0.5 text-[11px] text-dim">{formatTime(run.updated_at)}</div>
          </button>
        );
      })}
    </div>
  );
}
