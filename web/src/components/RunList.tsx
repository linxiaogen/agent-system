import { useEffect, useRef, useState } from "react";

import { dayLabel, filterRuns, groupByDay } from "../groupRuns";
import type { RunSummaryRow } from "../types";

interface Props {
  runs: RunSummaryRow[];
  currentRun: string | null;
  onSelect: (run: RunSummaryRow) => void;
  /** 归档的 run_id：默认不显示，收在底部 */
  archived: string[];
  onArchive: (runId: string) => void;
  onUnarchive: (runId: string) => void;
  /** 递增即展开当前选中项所在的组（新建 run 时用） */
  expandSignal?: number;
  query: string;
  onQueryChange: (value: string) => void;
  /** 递增即聚焦搜索框（⌘K） */
  focusSignal?: number;
}

const dotClass: Record<string, string> = {
  running: "bg-accent dot-live",
  waiting: "bg-warn",
  finished: "bg-ok",
  failed: "bg-err",
};

/** 每组默认只显示这么多条，剩下的点「显示其余 N 条」 */
const PREVIEW = 6;

function formatTime(iso: string | null): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`;
}

function loadMap(key: string): Record<string, boolean> {
  try {
    return JSON.parse(localStorage.getItem(key) ?? "{}") as Record<string, boolean>;
  } catch {
    return {};
  }
}

function saveMap(key: string, value: Record<string, boolean>): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* 隐私模式忽略 */
  }
}

export function RunList({
  runs,
  currentRun,
  onSelect,
  archived,
  onArchive,
  onUnarchive,
  expandSignal = 0,
  query,
  onQueryChange,
  focusSignal = 0,
}: Props) {
  // 今天/昨天默认展开，更早的日期默认收起；展开后每组只显示 6 条
  const [openState, setOpenState] = useState<Record<string, boolean>>(() => loadMap("groupOpen"));
  const [showAll, setShowAll] = useState<Record<string, boolean>>(() => loadMap("groupAll"));
  const [showArchived, setShowArchived] = useState(false);
  const lastSignal = useRef(expandSignal);
  const searchRef = useRef<HTMLInputElement>(null);

  useEffect(() => saveMap("groupOpen", openState), [openState]);
  useEffect(() => saveMap("groupAll", showAll), [showAll]);

  useEffect(() => {
    if (focusSignal > 0) searchRef.current?.focus();
  }, [focusSignal]);

  // 新建 run 时自动展开它所在的组并显示完整列表，否则刚起的任务找不到
  useEffect(() => {
    if (expandSignal === lastSignal.current) return;
    lastSignal.current = expandSignal;
    const run = runs.find((row) => row.run_id === currentRun);
    if (!run) return;
    const label = dayLabel(run.updated_at);
    setOpenState((prev) => (prev[label] ? prev : { ...prev, [label]: true }));
    setShowAll((prev) => (prev[label] ? prev : { ...prev, [label]: true }));
    // 只在信号变化时处理
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [expandSignal]);

  const archivedSet = new Set(archived);
  const hidden = runs.filter((run) => archivedSet.has(run.run_id));
  const visible = filterRuns(runs, archived, query);
  const searching = query.trim().length > 0;
  const groups = groupByDay(visible);

  const isOpen = (label: string) => openState[label] ?? (label === "今天" || label === "昨天");
  const isAll = (label: string) => showAll[label] ?? false;
  const toggle = (label: string) =>
    setOpenState((prev) => ({ ...prev, [label]: !isOpen(label) }));

  const renderItem = (run: RunSummaryRow) => {
    const active = run.run_id === currentRun;
    return (
      <div
        key={run.run_id}
        className={`group relative border-b border-line-soft ${
          active ? "bg-panel2" : "hover:bg-panel2/50"
        }`}
      >
        {active && <span className="absolute inset-y-0 left-0 w-[2px] bg-accent" />}

        {/* 选中和归档是两个按钮，不能嵌套 */}
        <button
          type="button"
          onClick={() => onSelect(run)}
          className="block w-full px-3.5 py-2.5 pr-9 text-left"
        >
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

          <div className="tnum mt-0.5 text-[10.5px] text-dim/70">{formatTime(run.updated_at)}</div>
        </button>

        <button
          type="button"
          onClick={() => onArchive(run.run_id)}
          title="归档（从列表里收起来，随时可恢复）"
          className={`absolute right-2 top-2 rounded border border-line px-1.5 text-[10px] text-dim transition-opacity hover:text-text ${
            active ? "opacity-100" : "opacity-0 group-hover:opacity-100"
          }`}
        >
          归档
        </button>
      </div>
    );
  };

  return (
    <div className="flex h-full flex-col">
      <div className="shrink-0 border-b border-line px-2.5 py-1.5">
        <input
          ref={searchRef}
          value={query}
          onChange={(event) => onQueryChange(event.target.value)}
          placeholder="搜索任务…（⌘K）"
          className="w-full rounded-md border border-line bg-bg px-2 py-1 text-[11.5px] outline-none transition-colors placeholder:text-dim/50 focus:border-accent/60"
        />
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {/* 搜索时平铺结果，不分组——找东西时分组反而是干扰 */}
        {searching ? (
          visible.length > 0 ? (
            <div>
              <div className="px-3.5 py-1 text-[10.5px] tracking-wider text-dim/70">
                匹配 {visible.length} 条
              </div>
              {visible.map(renderItem)}
            </div>
          ) : (
            <div className="p-3 text-[11.5px] text-dim/70">没有匹配的 run。</div>
          )
        ) : runs.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 px-4 text-center">
            <div className="text-[12.5px] text-text/70">还没有 run</div>
            <div className="text-[11px] leading-relaxed text-dim/70">
              在下面的输入框发起第一个任务，
              <br />
              跑起来后这里会出现记录
            </div>
          </div>
        ) : (
          groups.map((group) => {
            const open = isOpen(group.label);
            return (
              <section key={group.label}>
                <button
                  type="button"
                  onClick={() => toggle(group.label)}
                  className="sticky top-0 z-10 flex w-full items-center gap-2 border-b border-line-soft bg-panel/95 px-3.5 py-1 text-left text-[10.5px] tracking-wider text-dim/70 backdrop-blur transition-colors hover:text-text"
                >
                  <span className="text-[9px]">{open ? "▾" : "▸"}</span>
                  <span className="shrink-0">{group.label}</span>
                  <span className="shrink-0 text-dim/40">{group.runs.length}</span>
                  {/* 收起时给一行"最近一条"，不展开也知道这组里有什么 */}
                  {!open && group.runs[0] && (
                    <span className="ml-auto min-w-0 truncate text-[10px] text-dim/45">
                      {group.runs[0].task || group.runs[0].run_id}
                    </span>
                  )}
                </button>

                {open &&
                  (isAll(group.label) ? group.runs : group.runs.slice(0, PREVIEW)).map(renderItem)}

                {open && !isAll(group.label) && group.runs.length > PREVIEW && (
                  <button
                    type="button"
                    onClick={() => setShowAll((prev) => ({ ...prev, [group.label]: true }))}
                    className="w-full border-b border-line-soft px-3.5 py-1.5 text-left text-[10.5px] text-dim/60 transition-colors hover:text-text"
                  >
                    ▾ 显示其余 {group.runs.length - PREVIEW} 条
                  </button>
                )}
              </section>
            );
          })
        )}

        {!searching && visible.length === 0 && hidden.length > 0 && (
          <div className="p-3 text-[11.5px] text-dim/70">全部归档了，下面可以展开查看。</div>
        )}
      </div>

      {hidden.length > 0 && (
        <div className="shrink-0 border-t border-line">
          <button
            type="button"
            onClick={() => setShowArchived((value) => !value)}
            className="flex w-full items-center gap-2 px-3.5 py-1.5 text-[10.5px] tracking-wider text-dim/70 transition-colors hover:text-text"
          >
            <span className="text-[9px]">{showArchived ? "▾" : "▸"}</span>
            <span>已归档</span>
            <span className="text-dim/40">{hidden.length}</span>
          </button>

          {showArchived && (
            <div className="max-h-[220px] overflow-y-auto border-t border-line-soft">
              {hidden.map((run) => (
                <div
                  key={run.run_id}
                  className="flex items-center gap-2 border-b border-line-soft px-3.5 py-1.5"
                >
                  <span
                    className="min-w-0 flex-1 truncate text-[11.5px] text-dim"
                    title={run.task ?? ""}
                  >
                    {run.task || run.run_id}
                  </span>
                  <button
                    type="button"
                    onClick={() => onUnarchive(run.run_id)}
                    className="shrink-0 rounded border border-line px-1.5 text-[10px] text-dim transition-colors hover:text-text"
                  >
                    恢复
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
