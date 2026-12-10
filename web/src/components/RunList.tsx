import { groupByDay } from "../groupRuns";
import type { RunSummaryRow } from "../types";

interface Props {
  runs: RunSummaryRow[];
  currentRun: string | null;
  onSelect: (run: RunSummaryRow) => void;
}

const dotClass: Record<string, string> = {
  running: "bg-accent dot-live",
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
  if (runs.length === 0) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 px-4 text-center">
        <div className="text-[12.5px] text-text/70">还没有 run</div>
        <div className="text-[11px] leading-relaxed text-dim/70">
          在下面的输入框发起第一个任务，
          <br />
          跑起来后这里会出现记录
        </div>
      </div>
    );
  }

  const groups = groupByDay(runs);

  return (
    <div className="h-full overflow-y-auto">
      {groups.map((group) => (
        <section key={group.label}>
          {/* 分组头吸顶：滚很多条也还知道自己在哪一天 */}
          <div className="sticky top-0 z-10 flex items-center gap-2 border-b border-line-soft bg-panel/95 px-3.5 py-1 text-[10.5px] tracking-wider text-dim/70 backdrop-blur">
            <span>{group.label}</span>
            <span className="text-dim/40">{group.runs.length}</span>
          </div>

          {group.runs.map((run) => {
            const active = run.run_id === currentRun;
            return (
              <button
                key={run.run_id}
                type="button"
                onClick={() => onSelect(run)}
                className={`relative block w-full border-b border-line-soft px-3.5 py-2.5 text-left transition-colors ${
                  active ? "bg-panel2" : "hover:bg-panel2/50"
                }`}
              >
                {active && <span className="absolute inset-y-0 left-0 w-[2px] bg-accent" />}

                <div className="flex items-center gap-2 text-[11px] text-dim">
                  <span
                    className={`inline-block h-1.5 w-1.5 rounded-full ${
                      dotClass[run.status] ?? "bg-dim/50"
                    }`}
                  />
                  <span className="tracking-wide">{run.mode}</span>
                  <span className="text-dim/50">·</span>
                  <span className="tnum">{run.events} 事件</span>
                </div>

                <div
                  className={`mt-1 truncate text-[12.5px] ${active ? "text-text" : "text-text/85"}`}
                  title={run.task ?? undefined}
                >
                  {run.task || "（无任务描述）"}
                </div>

                <div className="tnum mt-0.5 text-[10.5px] text-dim/70">
                  {formatTime(run.updated_at)}
                </div>
              </button>
            );
          })}
        </section>
      ))}
    </div>
  );
}
