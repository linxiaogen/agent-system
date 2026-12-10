import type { RunSummaryRow } from "./types";

export interface RunGroup {
  label: string;
  runs: RunSummaryRow[];
}

const pad = (value: number) => String(value).padStart(2, "0");

function dayKey(iso: string | null): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/**
 * 按「今天 / 昨天 / 更早的日期」分组，保持传入顺序（新的在前）。
 *
 * 抽成纯函数是为了能测：跨月、跨年、时区边界这些边界情况肉眼很难验，
 * 但分组一旦错了，左栏看着就会很怪。
 */
export function groupByDay(runs: RunSummaryRow[], now: Date = new Date()): RunGroup[] {
  const today = dayKey(now.toISOString());
  const yesterdayDate = new Date(now);
  yesterdayDate.setDate(yesterdayDate.getDate() - 1);
  const yesterday = dayKey(yesterdayDate.toISOString());

  const groups: RunGroup[] = [];
  const index = new Map<string, RunGroup>();

  for (const run of runs) {
    const key = dayKey(run.updated_at);
    let label: string;
    if (key === null) label = "时间未知";
    else if (key === today) label = "今天";
    else if (key === yesterday) label = "昨天";
    else label = key.slice(5); // MM-DD

    let group = index.get(label);
    if (!group) {
      group = { label, runs: [] };
      index.set(label, group);
      groups.push(group);
    }
    group.runs.push(run);
  }

  return groups;
}
