/**
 * 事件 → 时间线块。
 *
 * 这层是**纯函数**：给一串事件，返回要渲染的块。好处是可测（`blocks.test.ts`），
 * 也不必让每个组件自己从事件流里找上下文。
 *
 * 关键规则：
 * - 连续 ``msg.delta`` 合并成一个「正在流式输出」的气泡；
 *   ``msg.completed`` 用完整文本覆盖它，并结束流式状态
 * - ``tool.call`` / ``tool.result`` 按 ``call_id`` 配对
 * - ``approval.requested`` / ``approval.resolved`` 按 ``request_id`` 配对
 */

import type { ChatMaterials, RunEvent, ToolCallBrief } from "./types";

export type Tone = "ok" | "warn" | "err" | "info";

export interface ToolResultData {
  seq?: number;
  ok: boolean;
  output: string;
  durationMs: number | null;
}

export type Block =
  | { kind: "agent"; id: number; text: string; streaming: boolean }
  | { kind: "user"; id: number; text: string }
  | { kind: "materials"; id: number; data: ChatMaterials["data"] }
  | {
      kind: "tool";
      id: number;
      callId: string | null;
      name: string;
      args: unknown;
      result?: ToolResultData;
    }
  | {
      kind: "approval";
      id: number;
      requestId: string;
      reason: string;
      calls: ToolCallBrief[];
      resolved?: { decision: string; status: string };
    }
  | { kind: "ask"; id: number; requestId: string; question: string }
  | {
      /** 运行时护栏命中的问题：结论和验证结果对不上 */
      kind: "anomaly";
      id: number;
      detail: string;
    }
  | { kind: "status"; id: number; text: string; tone: Tone; meta?: string }
  | { kind: "fanout"; id: number; subtasks: string[] }
  | {
      kind: "worker";
      id: number;
      index: number;
      title: string;
      text: string;
      meta: string;
      stopped: boolean;
      /** worker 子图内部调过的工具（来自 worker.tool.* 事件） */
      toolCalls: { name: string; ok: boolean | null }[];
    }
  | {
      kind: "teamPlan";
      id: number;
      round: number;
      assignments: { role: string; brief: string }[];
    }
  | { kind: "teamReview"; id: number; round: number; verdict: string; feedback: string }
  | { kind: "teamAccepted"; id: number; round: number; forced: boolean }
  | { kind: "summary"; id: number; text: string; findings: number }
  | { kind: "artifact"; id: number; path: string; artifactKind: string; diff: string }
  | { kind: "failure"; id: number; text: string };

export interface Budget {
  step: number;
  maxSteps: number;
  tokensUsed: number;
  maxTokens: number;
  /** 本轮实际发出的输入 token（压缩后）。老日志没有这两个字段 */
  contextTokens?: number;
  contextLimit?: number;
}

export interface Timeline {
  blocks: Block[];
  budget: Budget | null;
  /** 各轮运行时长之和（毫秒）；轮与轮之间的空闲不算 */
  activeMs: number;
}

export function buildTimeline(events: RunEvent[]): Timeline {
  const blocks: Block[] = [];
  const byCallId = new Map<string, Block>();
  const byRequestId = new Map<string, Block>();
  // approval.resolved 不带 request_id，靠 call_id 或"最后一个没处理的审批"配对
  type ApprovalBlock = Extract<Block, { kind: "approval" }>;
  const approvalByCallId = new Map<string, ApprovalBlock>();
  const pendingApprovals: ApprovalBlock[] = [];
  // worker 的工具调用先到、worker 结论后到（team.worker），所以先按编号攒着
  const workerTools = new Map<number, { name: string; ok: boolean | null; callId: string | null }[]>();
  let budget: Budget | null = null;
  let streaming: Block | null = null;

  // 一轮对话的起点：用来算这一轮花了多久、多少 token
  let turnStartTs: number | null = null;
  let turnStartTokens = 0;
  /** 各轮运行时长之和（不含轮与轮之间的空闲时间） */
  let activeMs = 0;

  const beginTurn = (ts: string) => {
    turnStartTs = Date.parse(ts);
    turnStartTokens = budget?.tokensUsed ?? 0;
  };

  /** 结束当前这一轮，返回时长（秒）；顺便累计进 activeMs */
  const endTurn = (ts: string): number | null => {
    const end = Date.parse(ts);
    if (turnStartTs === null || Number.isNaN(end)) return null;
    const span = end - turnStartTs;
    turnStartTs = null;
    if (span < 0) return null;
    activeMs += span;
    return span / 1000;
  };

  const turnMeta = (seconds: number | null): string | undefined => {
    if (seconds === null) return undefined;
    const tokens = Math.max(0, (budget?.tokensUsed ?? 0) - turnStartTokens);
    return `${formatDuration(seconds)}${tokens > 0 ? ` · ${formatTokens(tokens)} tok` : ""}`;
  };

  const closeStream = () => {
    streaming = null;
  };

  /** 取走某个 worker 攒下的工具调用（worker 结论到达时调用） */
  const takeWorkerTools = (index: number) => {
    const list = workerTools.get(index) ?? [];
    workerTools.delete(index);
    return list.map((item) => ({ name: item.name, ok: item.ok }));
  };

  for (const event of events) {
    const id = event.seq;

    switch (event.type) {
      case "chat.materials":
        blocks.push({kind: "materials", id, data: event.data});
        break;
      case "run.started":
      case "run.continued": {
        beginTurn(event.ts);
        if (event.type === "run.continued") {
          closeStream();
          blocks.push({ kind: "user", id, text: event.data.text });
        }
        break;
      }

      case "msg.delta": {
        if (streaming && streaming.kind === "agent") {
          streaming.text += event.data.text;
          break;
        }
        const block: Block = { kind: "agent", id, text: event.data.text, streaming: true };
        blocks.push(block);
        streaming = block;
        break;
      }

      case "msg.completed": {
        const text = event.data.text ?? "";
        if (streaming && streaming.kind === "agent") {
          if (text) streaming.text = text;
          streaming.streaming = false;
        } else if (text) {
          blocks.push({ kind: "agent", id, text, streaming: false });
        }
        closeStream();
        break;
      }

      case "worker.tool.call": {
        const list = workerTools.get(event.data.worker) ?? [];
        list.push({ name: event.data.name, ok: null, callId: event.data.call_id });
        workerTools.set(event.data.worker, list);
        break;
      }

      case "worker.tool.result": {
        const list = workerTools.get(event.data.worker) ?? [];
        // 同一个 worker 可能并行调好几个工具，按 call_id 对上；对不上就取最后一个
        const target =
          [...list].reverse().find((item) => item.ok === null && item.callId === event.data.call_id) ??
          [...list].reverse().find((item) => item.ok === null);
        if (target) target.ok = event.data.ok;
        workerTools.set(event.data.worker, list);
        break;
      }

      case "tool.call": {
        closeStream();
        const block: Block = {
          kind: "tool",
          id,
          callId: event.data.call_id,
          name: event.data.name,
          args: event.data.args,
        };
        blocks.push(block);
        if (block.callId) byCallId.set(block.callId, block);
        break;
      }

      case "tool.result": {
        closeStream();
        const target = event.data.call_id ? byCallId.get(event.data.call_id) : undefined;
        const result: ToolResultData = {
          ...(event.data.evidence || ["search_history","read_history","recall_tool_result"].includes(event.data.name) ? {seq:id} : {}),
          ok: event.data.ok,
          output: event.data.output,
          durationMs: event.data.duration_ms,
        };
        if (target && target.kind === "tool") {
          target.result = result;
          // 结果到了就把卡片挪到末尾：不然它会停在调用时的位置，
          // 排在后面的审批卡片看起来像是「先执行后审批」
          blocks.splice(blocks.indexOf(target), 1);
          blocks.push(target);
        } else {
          blocks.push({
            kind: "tool",
            id,
            callId: event.data.call_id,
            name: event.data.name,
            args: {},
            result,
          });
        }
        break;
      }

      case "artifact.created": {
        closeStream();
        blocks.push({
          kind: "artifact",
          id,
          path: event.data.path,
          artifactKind: event.data.kind,
          diff: event.data.diff,
        });
        break;
      }

      case "approval.requested": {
        closeStream();
        const block: ApprovalBlock = {
          kind: "approval",
          id,
          requestId: event.data.request_id,
          reason: event.data.reason,
          calls: event.data.calls,
        };
        blocks.push(block);
        byRequestId.set(block.requestId, block);
        pendingApprovals.push(block);
        for (const call of event.data.calls) {
          if (call.call_id) approvalByCallId.set(call.call_id, block);
        }
        break;
      }

      case "approval.resolved": {
        // 服务端的 resolved 事件里**没有** request_id（那是 LangGraph 的 Interrupt.id，
        // 恢复时拿不到），但带着 call_ids —— 用它配对；再退一步用"最后一个还没处理的"。
        const requestId = event.data.request_id;
        const byRequest = requestId ? byRequestId.get(requestId) : undefined;
        const callIds = event.data.call_ids ?? [];
        const byCall = callIds.map((callId) => approvalByCallId.get(callId)).find(Boolean);
        const fallback = [...pendingApprovals].reverse().find((item) => !item.resolved);

        const fromRequest = byRequest?.kind === "approval" ? byRequest : undefined;
        const target: ApprovalBlock | undefined = fromRequest ?? byCall ?? fallback;
        const status = event.data.status ?? "";
        if (target) {
          target.resolved = {
            decision: typeof event.data.decision === "string" ? event.data.decision : status,
            status,
          };
          const index = pendingApprovals.indexOf(target);
          if (index >= 0) pendingApprovals.splice(index, 1);
        } else {
          // 找不到对应的请求（比如日志从中间回放）：至少别把对象渲染成 [object Object]
          const label = status === "approved" ? "已批准" : status === "denied" ? "已拒绝" : "已处理";
          blocks.push({ kind: "status", id, text: `审批${label}`, tone: status === "approved" ? "ok" : "warn" });
        }
        break;
      }

      case "ask.requested": {
        closeStream();
        blocks.push({
          kind: "ask",
          id,
          requestId: event.data.request_id,
          question: event.data.question,
        });
        break;
      }

      case "budget.updated": {
        budget = {
          step: event.data.step,
          maxSteps: event.data.max_steps,
          tokensUsed: event.data.tokens_used,
          maxTokens: event.data.max_tokens,
          contextTokens: event.data.context_tokens,
          contextLimit: event.data.context_limit,
        };
        break;
      }

      case "budget.exhausted": {
        closeStream();
        blocks.push({
          kind: "status",
          id,
          text: event.data.reason ? `预算耗尽：${event.data.reason}` : "预算耗尽",
          tone: "warn",
        });
        break;
      }

      case "fanout.planned": {
        closeStream();
        blocks.push({ kind: "fanout", id, subtasks: event.data.subtasks });
        break;
      }

      case "worker.result": {
        closeStream();
        blocks.push({
          kind: "worker",
          id,
          index: event.data.index,
          title: event.data.subtask,
          text: event.data.text,
          meta: formatMs(event.data.duration_ms),
          stopped: event.data.stopped ?? false,
          toolCalls: takeWorkerTools(event.data.index),
        });
        break;
      }

      case "fanout.joined": {
        closeStream();
        blocks.push({
          kind: "status",
          id,
          text: `└ 收齐 ${event.data.count} 路结论`,
          tone: "info",
        });
        break;
      }

      case "team.planned": {
        closeStream();
        blocks.push({
          kind: "teamPlan",
          id,
          round: event.data.round,
          assignments: event.data.assignments,
        });
        break;
      }

      case "team.worker": {
        closeStream();
        const data = event.data;
        blocks.push({
          kind: "worker",
          id,
          index: data.index,
          title: `${data.role}（第 ${data.round} 轮）`,
          text: data.text,
          meta: `steps=${data.steps} tools=${data.tools} ${formatMs(data.duration_ms)}`,
          stopped: data.stopped,
          toolCalls: takeWorkerTools(data.index),
        });
        break;
      }

      case "team.review": {
        closeStream();
        blocks.push({
          kind: "teamReview",
          id,
          round: event.data.round,
          verdict: event.data.verdict,
          feedback: event.data.feedback,
        });
        break;
      }

      case "team.revise": {
        closeStream();
        blocks.push({
          kind: "status",
          id,
          text: `↻ 再派 ${event.data.assignments.length} 份补充调研（第 ${event.data.round} 轮）`,
          tone: "warn",
        });
        break;
      }

      case "team.accepted": {
        closeStream();
        blocks.push({
          kind: "teamAccepted",
          id,
          round: event.data.round,
          forced: event.data.forced,
        });
        break;
      }

      case "run.summary": {
        closeStream();
        blocks.push({
          kind: "summary",
          id,
          text: event.data.text,
          findings: event.data.findings,
        });
        break;
      }

      case "run.failed": {
        closeStream();
        const reason = event.data.error ?? event.data.reason ?? "未知原因";
        blocks.push({ kind: "failure", id, text: reason });
        break;
      }

      case "run.anomaly": {
        // 不影响流的收尾：后面还会跟 run.finished，所以这里不 closeStream
        blocks.push({
          kind: "anomaly",
          id,
          detail: String(event.data.detail ?? "结论与验证结果不一致"),
        });
        break;
      }

      case "run.paused": {
        closeStream();
        blocks.push({
          kind: "status",
          id,
          text: "— 已暂停，等你审批或回答 —",
          tone: "warn",
          meta: turnMeta(endTurn(event.ts)),
        });
        break;
      }

      case "run.finished": {
        closeStream();
        blocks.push({
          kind: "status",
          id,
          text: "— run 结束 —",
          tone: "ok",
          meta: turnMeta(endTurn(event.ts)),
        });
        break;
      }

      // run.started / run.resumed / run.replayed / llm.* 不进时间线
      default:
        break;
    }
  }

  // 最后一轮还没结束（run 正在跑）：把它到当前为止的时长也算进去
  if (turnStartTs !== null) {
    const last = events[events.length - 1];
    const end = last ? Date.parse(last.ts) : Number.NaN;
    if (!Number.isNaN(end) && end >= turnStartTs) activeMs += end - turnStartTs;
  }

  return { blocks, budget, activeMs };
}

function formatMs(value: number | null | undefined): string {
  if (value == null) return "";
  if (value < 1000) return `${Math.round(value)}ms`;
  return `${(value / 1000).toFixed(1)}s`;
}

export function formatDuration(seconds: number): string {
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const minutes = Math.floor(seconds / 60);
  return `${minutes}m${Math.round(seconds % 60)}s`;
}

export function formatTokens(count: number): string {
  if (count < 1000) return String(count);
  return `${(count / 1000).toFixed(1)}k`;
}
