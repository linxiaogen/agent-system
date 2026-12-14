export interface Check {
  id: string;
  title: string;
  expected: number | boolean;
  actual: number | boolean | null;
  ok: boolean;
}

export interface Step {
  seq: number;
  time: string;
  kind: string;
  version: string;
  diff?: string;
  checks?: Check[];
  estimate_before?: number;
  estimate_after?: number;
  schema_tokens?: number;
  input_tokens?: number | null;
  output_tokens?: number | null;
  limit?: number;
  messages?: number;
  user_messages?: number;
  changes?: { tool: string; call_id?: string; folded?: number; saved: number }[];
  sources?: { kind: string; name?: string | null; call_id?: string | null }[];
  tool?: string;
  ok?: boolean;
  search?: RuleSearch;
  answer?: RuleAnswer;
  model?: string | null;
  usage?: {input_tokens?:number; output_tokens?:number};
  query_id?: string;
  anchor_seq?: number;
  error?: string;
}

export interface RuleHit {
  id: string; title: string; start: number; end: number; quote: string;
  check_id: string | null; score: number;
}
export interface RuleSearch { query_id: string; question: string; revision: string; hits: RuleHit[] }
export interface RuleAnswer { citations: string[]; partial: boolean }

export interface MemoryNote {
  id: string; text: string; enabled: boolean; revision: number; source_run: string | null; updated_at: string;
}

export interface CollisionCase {
  id: string | null;
  project: string;
  name: string;
  sequence: string;
  expected: number[];
}

export interface Recording {
  id: string;
  status: string;
  model: string;
  steps: Step[];
  versions: Record<string, string>;
  usage: {input_tokens: number; output_tokens: number};
  error?: string;
  question?: string;
  challenge?: {project: string; problem?: CollisionCase; conclusion?: string};
  dispatch?: {worker: string; task: string; file: string; status: "pending" | "approved" | "denied"};
  rule_docs?: Record<string, string>;
  project_memory?: {project: string; notes: MemoryNote[]};
  context_comparison?: {
    step: number; limit: number; estimate_before: number; estimate_after: number;
    changes: { tool: string; saved: number }[];
  } | null;
}

export function milestones(packet: Recording) {
  return packet.steps.filter(s => s.kind === "verification.finished" || s.kind.startsWith("rules.") ||
    (s.kind === "workspace.version" && s.diff));
}

export const stepKey = (step: Step) => [step.seq, step.kind, step.query_id].join(":");

export function stepTitle(step: Step, index: number) {
  if (step.kind === "rules.retrieved") return "检索项目规则";
  if (step.kind === "rules.answered") return step.error ? "问答未完成" : "回答规则问题";
  if (step.kind === "workspace.version") return "修改 game.js";
  if (index === 0) return step.checks?.every(c => c.ok) ? "内置验收通过" : "复现计分异常";
  return step.checks?.every(c => c.ok) ? "独立验收通过" : "独立验收失败";
}
