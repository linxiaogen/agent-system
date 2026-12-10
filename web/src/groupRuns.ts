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

/** 一个时间戳属于哪一组：「今天」/「昨天」/「MM-DD」/「时间未知」 */
export function dayLabel(iso: string | null, now: Date = new Date()): string {
  const key = dayKey(iso);
  if (key === null) return "时间未知";

  if (key === dayKey(now.toISOString())) return "今天";

  const yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);
  if (key === dayKey(yesterday.toISOString())) return "昨天";

  return key.slice(5); // MM-DD
}

/** 左栏实际要显示的 run：去掉归档的，再按搜索词过滤（任务描述或 run_id） */
export function filterRuns(
  runs: RunSummaryRow[],
  archived: string[],
  query: string,
): RunSummaryRow[] {
  const archivedSet = new Set(archived);
  const needle = query.trim().toLowerCase();

  return runs.filter((run) => {
    if (archivedSet.has(run.run_id)) return false;
    if (!needle) return true;
    return (
      (run.task ?? "").toLowerCase().includes(needle) ||
      run.run_id.toLowerCase().includes(needle)
    );
  });
}

/**
 * 按「今天 / 昨天 / 更早的日期」分组，保持传入顺序（新的在前）。
 *
 * 抽成纯函数是为了能测：跨月、跨年、时区边界这些边界情况肉眼很难验，
 * 但分组一旦错了，左栏看着就会很怪。
 */
export function groupByDay(runs: RunSummaryRow[], now: Date = new Date()): RunGroup[] {
  const groups: RunGroup[] = [];
  const index = new Map<string, RunGroup>();

  for (const run of runs) {
    const label = dayLabel(run.updated_at, now);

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
