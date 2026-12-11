/**
 * 领域事件的类型。
 *
 * 这些字段是照着服务器实际发出来的事件写的（不是照着文档猜的）：
 * ``tool.call`` 是 ``call_id`` 而不是 ``id``，``tool.result`` 是 ``output`` 而不是
 * ``result``，审批里是 ``calls`` 而不是 ``requests``。
 *
 * 好处是写错字段名会当场编译报错，而不是等到运行时界面上一片空白。
 */

export interface Usage {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
}

export interface ToolCallBrief {
  call_id: string | null;
  name: string;
  args: Record<string, unknown>;
}

interface Base {
  run_id: string;
  /** 单调递增，SSE 断线重连靠它去重 */
  seq: number;
  ts: string;
}

export interface RunStarted extends Base {
  type: "run.started";
  data: {
    mode: string;
    task: string;
    model: string | null;
    workspace: string | null;
    max_steps: number;
    max_tokens: number | null;
    n: number | null;
    selected_files?: string[];
  };
}

export interface MsgDelta extends Base {
  type: "msg.delta";
  data: { text: string; node: string | null };
}

export interface MsgCompleted extends Base {
  type: "msg.completed";
  data: {
    text: string;
    node: string | null;
    tool_calls: ToolCallBrief[];
    usage: Usage | null;
  };
}

export interface ToolCall extends Base {
  type: "tool.call";
  data: { call_id: string | null; name: string; args: Record<string, unknown> };
}

export interface ToolResult extends Base {
  type: "tool.result";
  data: {
    call_id: string | null;
    name: string;
    ok: boolean;
    output: string;
    duration_ms: number | null;
    evidence?: ReadProof | TestProof;
  };
}

export interface ReadProof {
  kind: "source" | "test_file"; id: string; path: string; start: number; end: number;
  version: string; excerpt: string;
  truncated?: boolean;
}

export interface TestProof {
  kind: "test_run"; node_id: string; command: string[]; exit_code: number | null;
  status: "passed" | "failed" | "skipped" | "not_collected" | "error";
}

export interface UploadedFile { id: string; name: string; mime: string }
export interface ChatMaterials extends Base {
  type: "chat.materials";
  data: {
    files: UploadedFile[];
    sources: (Omit<ReadProof, "kind"> & { kind: "document" })[];
    notes: { text: string; source_run: string | null }[];
  };
}

export interface ArtifactCreated extends Base {
  type: "artifact.created";
  data: { path: string; kind: string; diff: string };
}

/**
 * team 模式里 worker **子图内部**的工具调用。
 *
 * 单独两种事件而不是复用 tool.call：子图的节点名和主图一样，混在一起的话
 * 前端会把 worker 的过程当成人机对话。带 `worker` 编号，归到对应的 worker 卡里。
 */
export interface WorkerToolCall extends Base {
  type: "worker.tool.call";
  data: { worker: number; round?: number; call_id: string | null; name: string; args: Record<string, unknown> };
}

export interface WorkerToolResult extends Base {
  type: "worker.tool.result";
  data: {
    worker: number;
    round?: number;
    path?: string;
    evidence?: ReadProof;
    call_id: string | null;
    name: string;
    ok: boolean;
    output: string;
    duration_ms: number | null;
  };
}

export interface ApprovalRequested extends Base {
  type: "approval.requested";
  data: { request_id: string; reason: string; calls: ToolCallBrief[] };
}

export interface ApprovalResolved extends Base {
  type: "approval.resolved";
  data: {
    request_id?: string;
    decision: string;
    status: string;
    kind: string;
    reason: string;
    call_ids: string[];
  };
}

export interface AskRequested extends Base {
  type: "ask.requested";
  data: { request_id: string; question: string };
}

export interface BudgetUpdated extends Base {
  type: "budget.updated";
  data: {
    step: number;
    max_steps: number;
    max_tokens: number;
    tokens_used: number;
    /** 这一轮实际发出去的输入（压缩后）；老日志没有 */
    context_tokens?: number;
    /** 这一轮的输入预算 */
    context_limit?: number;
  };
}

export interface BudgetExhausted extends Base {
  type: "budget.exhausted";
  data: { step?: number; max_steps?: number; reason?: string };
}

export interface FanoutPlanned extends Base {
  type: "fanout.planned";
  data: { subtasks: string[]; duration_ms: number | null };
}

export interface WorkerResult extends Base {
  type: "worker.result";
  data: {
    index: number;
    subtask: string;
    text: string;
    duration_ms: number | null;
    stopped?: boolean;
  };
}

export interface FanoutJoined extends Base {
  type: "fanout.joined";
  data: { count: number; duration_ms: number | null };
}

export interface TeamPlanned extends Base {
  type: "team.planned";
  data: {
    round: number;
    assignments: { role: string; brief: string }[];
    duration_ms: number | null;
  };
}

export interface TeamWorker extends Base {
  type: "team.worker";
  data: {
    round: number;
    index: number;
    role: string;
    brief: string;
    text: string;
    steps: number;
    tools: number;
    stopped: boolean;
    duration_ms: number | null;
  };
}

export interface TeamReview extends Base {
  type: "team.review";
  data: {
    round: number;
    verdict: string;
    feedback: string;
    duration_ms: number | null;
  };
}

export interface TeamRevise extends Base {
  type: "team.revise";
  data: { round: number; assignments: { role: string; brief: string }[] };
}

export interface TeamAccepted extends Base {
  type: "team.accepted";
  data: { round: number; forced: boolean };
}

export interface RunSummary extends Base {
  type: "run.summary";
  data: { text: string; findings: number };
}

export interface RunPaused extends Base {
  type: "run.paused";
  data: { usage: Usage | null };
}

export interface RunFinished extends Base {
  type: "run.finished";
  data: { usage: Usage | null; usage_complete?: boolean };
}

export interface RunFailed extends Base {
  type: "run.failed";
  data: { error?: string; reason?: string };
}

/** 用户在已有 run 上接着说了一句（同一个 thread） */
export interface RunContinued extends Base {
  type: "run.continued";
  data: { text: string; history: number };
}

export interface RunReplayed extends Base {
  type: "run.replayed";
  data: { step: number; decision: string; checkpoint_id: string };
}

export interface RunResumed extends Base {
  type: "run.resumed";
  data: { step: number; decision: string; checkpoint_id: string };
}

/** 运行时护栏：结论和验证结果对不上（比如命令失败了却宣称"全部通过"） */
export interface RunAnomaly extends Base {
  type: "run.anomaly";
  data: { kind: string; detail: string };
}

/** 调试用（默认被服务端过滤掉），前端只做兜底展示 */
export interface LlmEvent extends Base {
  type: "llm.request" | "llm.response";
  data: Record<string, unknown>;
}

/**
 * 所有事件。
 *
 * 注意这里**不放** ``type: string`` 的兜底成员：一旦联合里出现宽泛的 string，
 * TypeScript 就再也没法按 ``type`` 收窄，所有分支的 ``event.data`` 都会退化成
 * ``Record<string, unknown>`` —— 那这套类型就白写了。
 * 未来新增的事件在解析处当 ``RunEvent`` 用，渲染时走 ``default`` 分支忽略。
 */
export type RunEvent =
  | RunStarted
  | ChatMaterials
  | MsgDelta
  | MsgCompleted
  | ToolCall
  | ToolResult
  | ArtifactCreated
  | WorkerToolCall
  | WorkerToolResult
  | ApprovalRequested
  | ApprovalResolved
  | AskRequested
  | BudgetUpdated
  | BudgetExhausted
  | FanoutPlanned
  | WorkerResult
  | FanoutJoined
  | TeamPlanned
  | TeamWorker
  | TeamReview
  | TeamRevise
  | TeamAccepted
  | RunSummary
  | RunAnomaly
  | RunPaused
  | RunFinished
  | RunFailed
  | RunContinued
  | RunReplayed
  | RunResumed
  | LlmEvent;

/** 运行模式 */
export type RunMode = "run" | "fanout" | "team";

/** /api/runs 里的一条 */
export interface RunSummaryRow {
  run_id: string;
  has_workspace_files?: boolean;
  studio_session?: boolean;
  mode: string;
  task: string | null;
  model: string | null;
  workspace: string | null;
  events: number;
  status: string;
  updated_at: string | null;
}

export interface Session {
  write_enabled: boolean;
  authenticated: boolean;
}

/** 终态：到了就不该再等事件了 */
export function isTerminal(type: string): boolean {
  return type === "run.finished" || type === "run.failed" || type === "run.paused";
}
