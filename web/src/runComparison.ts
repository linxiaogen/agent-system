import { demoEvents } from "./demo";
import { evidenceIndex, resolveClaim } from "./evidence";
import type { Claim, EvidenceIndex } from "./evidence";
import type { RunEvent, RunSummaryRow, Usage } from "./types";

const modeNames: Record<string, string> = { run: "单 Agent", team: "团队", fanout: "并行分派" };
export const modeName = (mode: string) => modeNames[mode] ?? (mode || "未知模式");

export function taskMatch(a: Pick<RunSummaryRow, "task">, b: Pick<RunSummaryRow, "task">) {
  const left = a.task?.trim();
  const right = b.task?.trim();
  if (!left || !right) return "任务未记录";
  return left === right ? "起始任务相同" : "不同任务";
}

export function comparisonCandidates(current: RunSummaryRow, runs: RunSummaryRow[], authenticated: boolean) {
  const opposite = current.mode === "run" ? "team" : current.mode === "team" ? "run" : null;
  const rank = (run: RunSummaryRow) =>
    (run.has_workspace_files && !authenticated ? 8 : 0) +
    (taskMatch(current, run) === "起始任务相同" ? 0 : 4) +
    (run.mode === opposite ? 0 : 2) + (run.status === "finished" ? 0 : 1);
  // The run list already supplies newest first within each rank.
  return runs.filter(r => r.run_id !== current.run_id && r.events !== 0).sort((a, b) => rank(a) - rank(b));
}

export const privateNotice = "登录后可查看含工作区文件的运行记录。";

function publicEvents(runId: string, events: RunEvent[]) {
  const seen = new Set<number>();
  return events.filter(e => {
    const kind: string = e?.type;
    if (e?.run_id !== runId || !Number.isSafeInteger(e.seq) || seen.has(e.seq) ||
        !e.data || typeof kind !== "string" || kind.startsWith("llm.") || kind === "memory.loaded") return false;
    seen.add(e.seq);
    return true;
  }).sort((a, b) => a.seq - b.seq);
}

export async function loadComparisonEvents(
  runId: string, demo: boolean, signal: AbortSignal,
): Promise<RunEvent[]> {
  if (demo) {
    const events = demoEvents(runId);
    if (!events) throw new Error("静态演示中缺少这次运行的录像。");
    return publicEvents(runId, events);
  }
  const response = await fetch(`/api/runs/${encodeURIComponent(runId)}/events?follow=false`, {
    signal, credentials: "same-origin", headers: { Accept: "text/event-stream" }, cache: "no-store",
  });
  if (response.status === 401 || response.status === 403) throw new Error(privateNotice);
  if (response.status === 404) throw new Error("找不到这次运行的记录。");
  if (!response.ok) throw new Error(`读取记录失败（HTTP ${response.status}）。`);
  if (!response.headers.get("content-type")?.toLowerCase().startsWith("text/event-stream")) {
    throw new Error("服务未返回运行事件。");
  }
  const frames = (await response.text()).replace(/\r\n?/g, "\n").split(/\n\n+/);
  const events: RunEvent[] = [];
  for (const frame of frames) {
    const lines = frame.split("\n").filter(line => line.startsWith("data:"));
    if (!lines.length) continue;
    try {
      events.push(JSON.parse(lines.map(line => line.slice(5).replace(/^ /, "")).join("\n")));
    } catch {
      throw new Error("事件记录不完整，请重新读取。");
    }
  }
  return publicEvents(runId, events);
}

export type SnapshotResult = { events: RunEvent[] } | { error: string };

export function readComparisonSnapshot(runId: string, demo: boolean, receive: (result: SnapshotResult) => void) {
  const controller = new AbortController();
  loadComparisonEvents(runId, demo, controller.signal).then(
    events => { if (!controller.signal.aborted) receive({ events }); },
    (cause: unknown) => {
      if (!controller.signal.aborted) receive({ error: cause instanceof Error ? cause.message : "读取运行记录失败。" });
    },
  );
  return () => controller.abort();
}

type Result = Extract<RunEvent, { type: "tool.result" | "worker.tool.result" }>;
type Call = Extract<RunEvent, { type: "tool.call" | "worker.tool.call" }>;
export interface FileRead {
  seq: number;
  worker?: number;
  round?: number;
  output: string;
  range?: string;
  version?: string;
  truncated?: boolean;
}

function callKey(e: Call | Result) {
  const worker = "worker" in e.data ? [e.data.round, e.data.worker] : [];
  return JSON.stringify([...worker, e.data.name, e.data.call_id]);
}

function recordedReads(events: RunEvent[]) {
  const calls = new Map<string, Call>();
  const reads = new Map<string, FileRead[]>();
  for (const e of events) {
    if (e.type === "tool.call" || e.type === "worker.tool.call") {
      if (e.data.call_id && e.data.name === "read_file") calls.set(callKey(e), e);
      continue;
    }
    if (e.type !== "worker.tool.result" && e.type !== "tool.result") continue;
    const proof = e.data.evidence;
    if (e.data.name !== "read_file" || e.data.ok !== true) continue;
    const read = proof?.kind === "source" || proof?.kind === "test_file" ? proof : undefined;
    const call = calls.get(callKey(e));
    const path = read?.path ?? ("path" in e.data ? e.data.path : undefined) ?? call?.data.args?.path;
    if (typeof path !== "string" || !path.trim()) continue;
    const key = path.replace(/\\/g, "/").replace(/^(\.\/)+/, "");
    const entries = reads.get(key) ?? [];
    entries.push({
      seq: e.seq, output: e.data.output ?? read?.excerpt ?? "",
      worker: e.type === "worker.tool.result" ? e.data.worker : undefined,
      round: e.type === "worker.tool.result" ? e.data.round : undefined,
      range: read ? `L${read.start}–${read.end}` : undefined,
      version: read?.version, truncated: read?.truncated,
    });
    reads.set(key, entries);
  }
  return reads;
}

const begins = new Set(["run.started", "run.continued", "run.resumed", "run.replayed"]);
const ends = new Set(["run.finished", "run.paused", "run.failed"]);

// A new CLI invocation has its own usage accumulator. Pauses and continuations
// can be hours apart in the same JSONL file.
function segmentsOf(events: RunEvent[]) {
  const segments: RunEvent[][] = [];
  let segment: RunEvent[] = [];
  for (const e of events) {
    if (begins.has(e.type) && segment.length) {
      segments.push(segment);
      segment = [];
    }
    segment.push(e);
    if (ends.has(e.type)) {
      segments.push(segment);
      segment = [];
    }
  }
  if (segment.length) segments.push(segment);
  return segments;
}

function measuredDuration(segment: RunEvent[]) {
  const first = segment[0]!;
  if (!begins.has(first.type) || segment.length < 2) return null;
  const span = Date.parse(segment.at(-1)!.ts) - Date.parse(first.ts);
  return Number.isFinite(span) && span >= 0 ? span : null;
}

function reportedTokens(usage?: Usage | null) {
  const total = usage?.total_tokens;
  return typeof total === "number" && Number.isSafeInteger(total) && total > 0 ? total : null;
}

function segmentTokens(segment: RunEvent[], mode: string, dispatch: boolean) {
  const last = segment.at(-1)!;
  const receipt = last.type === "run.paused" || last.type === "run.finished" ? last.data : null;
  const complete = receipt && "usage_complete" in receipt ? receipt.usage_complete : undefined;
  const total = reportedTokens(receipt?.usage);
  if (complete === true || complete === false) return complete ? total : null;
  // Historical generic team receipts counted the supervisor only.
  if (mode === "team" && !dispatch) return null;
  const messages = segment.filter(e => e.type === "msg.completed");
  const messageTotals = messages.map(e => reportedTokens(e.data.usage));
  if (messageTotals.some(n => n === null)) return null;
  if (total !== null) return total;
  // All-zero accumulators are also emitted when the provider supplies no usage.
  if (!messages.length || mode === "fanout" || !receipt) return null;
  return messageTotals.reduce<number>((sum, n) => sum + (n ?? 0), 0);
}

function sumMeasurements(values: (number | null)[]) {
  if (!values.length || values.includes(null)) return null;
  return values.reduce<number>((sum, n) => sum + (n ?? 0), 0);
}

function finalConclusion(segment: RunEvent[], mode: string, dispatch: boolean) {
  if (segment.at(-1)?.type !== "run.finished") return null;
  const summary = segment.filter(e => e.type === "run.summary").at(-1);
  if (summary?.data.text?.trim()) return summary;
  if (mode !== "run" && !dispatch) return null;
  for (let i = segment.length - 2; i >= 0; i--) {
    const e = segment[i]!;
    if (e.type === "msg.completed") {
      return Array.isArray(e.data.tool_calls) && !e.data.tool_calls.length && e.data.text?.trim() ? e : null;
    }
    if (e.type === "msg.delta" || e.type === "tool.call" || e.type === "tool.result" || e.type === "budget.exhausted") break;
  }
  return null;
}

export function summarizeComparison(row: RunSummaryRow, input: RunEvent[], authenticated: boolean) {
  if (!authenticated && row.has_workspace_files) return null;
  const events = publicEvents(row.run_id, input);
  const start = events.find(e => e.type === "run.started");
  const files = Array.isArray(start?.data.selected_files) ? start.data.selected_files : [];
  if (!authenticated && files.length) return null;
  const mode = start?.data.mode ?? row.mode;
  const dispatch = start?.data && "breakout_dispatch" in start.data && start.data.breakout_dispatch === true;
  const segments = segmentsOf(events);
  const latest = segments.at(-1) ?? [];
  const last = latest.at(-1);
  const firstFollowUp = segments.findIndex(s => s[0]?.type === "run.continued");
  const initialTurn = firstFollowUp > 0 ? segments[firstFollowUp - 1] : undefined;
  const index = evidenceIndex(events);
  const status = last?.type === "run.finished" ? "finished" : last?.type === "run.failed" ? "failed" :
    last?.type === "run.paused" ? "waiting" : row.status;
  return {
    mode, status, hasEvents: events.length > 0, files: [...new Set(files)].sort(),
    hasStart: !!start, workspace: start?.data.workspace ?? row.workspace, task: start?.data.task ?? row.task,
    failure: last?.type === "run.failed" ? last.data.error ?? last.data.reason : null,
    followUps: events.filter(e => e.type === "run.continued").map(e => ({ seq: e.seq, text: e.data.text })),
    conclusion: finalConclusion(latest, mode, !!dispatch),
    initialConclusion: initialTurn ? finalConclusion(initialTurn, mode, !!dispatch) : null,
    duration: sumMeasurements(segments.map(measuredDuration)),
    tokens: sumMeasurements(segments.map(segment => segmentTokens(segment, mode, !!dispatch))),
    reads: recordedReads(events), tests: index.tests, index,
  };
}

export type ComparisonSummary = NonNullable<ReturnType<typeof summarizeComparison>>;

type AnswerPart = { text: string; claim?: Claim };

export function answerParts(text: string, seq: number, index: EvidenceIndex) {
  const parts: AnswerPart[] = [];
  for (const line of text.split(/\r?\n/)) {
    if (/【(?:读取|用例):/.test(line)) {
      const claim = resolveClaim(line, seq, index);
      parts.push({ text: claim.text, claim });
    } else {
      const last = parts.at(-1);
      if (last && !last.claim) last.text += "\n" + line;
      else parts.push({ text: line });
    }
  }
  return parts;
}
