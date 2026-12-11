import type { ReadProof, RunEvent, TeamReview, TeamWorker, WorkerToolCall, WorkerToolResult } from "./types";

export interface TeamTool {
  seq: number;
  call?: WorkerToolCall;
  result?: WorkerToolResult;
}

export interface TeamMember {
  seq: number;
  index: number | null;
  role?: string;
  brief?: string;
  finding?: TeamWorker;
  tools: TeamTool[];
}

export interface TeamRound {
  key: number;
  number: number | null;
  workers: TeamMember[];
  review?: TeamReview;
  revised?: boolean;
  accepted?: { forced?: boolean };
}

function integer(value: unknown, min: number): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= min ? value : null;
}

function worker(round: TeamRound, index: number | null, seq: number): TeamMember {
  // Without a worker index two records might belong to different people.
  const existing = index === null ? undefined : round.workers.find((w) => w.index === index);
  if (existing) return existing;
  const member = { seq, index, tools: [] };
  round.workers.push(member);
  return member;
}

function addAssignments(round: TeamRound, assignments: { role: string; brief: string }[], seq: number) {
  if (!Array.isArray(assignments)) return;
  assignments.forEach((item, index) => {
    const member = worker(round, index, seq);
    member.role = item?.role;
    member.brief = typeof item === "string" ? item : item?.brief;
  });
}

function addTool(member: TeamMember, event: WorkerToolCall | WorkerToolResult) {
  if (event.type === "worker.tool.call") {
    member.tools.push({ seq: event.seq, call: event });
    return;
  }
  // Parallel calls can finish in any order. Keep unmatched results inspectable
  // on their own when the ID is missing or ambiguous in a partial replay.
  const id = event.data.call_id;
  const pending = id ? member.tools.filter((t) => !t.result && t.call?.data.call_id === id) : [];
  if (pending.length === 1) pending[0]!.result = event;
  else member.tools.push({ seq: event.seq, result: event });
}

/** Both new Team events and older runs in which only dispatch events marked a round. */
export function buildTeamView(events: RunEvent[]) {
  const rounds: TeamRound[] = [];
  let active: TeamRound | undefined;
  function openRound(number: number | null): TeamRound {
    const existing = number !== null && rounds.find((r) => r.number === number);
    if (existing) return existing;
    const item = { key: rounds.length, number, workers: [] };
    rounds.push(item);
    return item;
  }
  function roundFor(value: unknown) {
    const number = integer(value, 1);
    if (number !== null) return openRound(number);
    return active ??= openRound(null);
  }

  let summary: { text: string; seq: number } | undefined;
  let ended = false;
  let failure: string | undefined;
  const runId = events.find((e) => e.type === "run.started")?.run_id ?? events[0]?.run_id;
  const ordered = events.filter((e) => e.run_id === runId).sort((a, b) => a.seq - b.seq);
  for (const event of ordered) {
    switch (event.type) {
      case "team.planned":
        active = openRound(integer(event.data.round, 1));
        addAssignments(active, event.data.assignments, event.seq);
        break;
      case "team.revise": {
        // team.revise.round is the reviewed round; its assignments are for the next one.
        const previous = roundFor(event.data.round);
        previous.revised = true;
        active = openRound(previous.number === null ? null : previous.number + 1);
        addAssignments(active, event.data.assignments, event.seq);
        break;
      }
      case "team.worker": {
        const item = roundFor(event.data.round);
        const member = worker(item, integer(event.data.index, 0), event.seq);
        member.finding = event;
        member.role ||= event.data.role;
        member.brief ||= event.data.brief;
        break;
      }
      case "worker.tool.call":
      case "worker.tool.result": {
        const item = roundFor(event.data.round);
        addTool(worker(item, integer(event.data.worker, 0), event.seq), event);
        break;
      }
      case "team.review":
        roundFor(event.data.round).review = event;
        break;
      case "team.accepted":
        roundFor(event.data.round).accepted = event.data;
        break;
      case "run.summary":
        summary = { text: event.data.text, seq: event.seq };
        break;
      case "run.failed":
        failure = event.data.error || event.data.reason || "";
        ended = true;
        break;
      case "run.finished":
        ended = true;
        break;
    }
  }

  rounds.sort((a, b) => (a.number ?? Infinity) - (b.number ?? Infinity));
  for (const item of rounds) item.workers.sort((a, b) => (a.index ?? Infinity) - (b.index ?? Infinity));
  return { runId, rounds, summary, ended, failure };
}

/** Only a successful read receipt can supply source line numbers. */
export function readReceipt(tool: TeamTool): ReadProof | undefined {
  const data = tool.result?.data;
  const proof = data?.evidence;
  if (data?.ok !== true || (data.name ?? tool.call?.data.name) !== "read_file" || !proof) return;
  if (
    (proof.kind === "source" || proof.kind === "test_file") &&
    typeof proof.path === "string" && proof.path &&
    integer(proof.start, 1) !== null && integer(proof.end, proof.start) !== null &&
    typeof proof.excerpt === "string" &&
    proof.excerpt.split(/\r?\n/).length === proof.end - proof.start + 1
  ) return proof;
}
