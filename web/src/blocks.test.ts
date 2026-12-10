import { beforeEach, describe, expect, it } from "vitest";

import { buildTimeline } from "./blocks";
import type { RunEvent } from "./types";

let seq = 0;

beforeEach(() => {
  seq = 0;
});

/** 造一条事件。字段名照服务器实际发出来的写，写错这里也会暴露。 */
function event(
  type: string,
  data: Record<string, unknown>,
  ts = "2026-01-01T00:00:00+00:00",
): RunEvent {
  seq += 1;
  return {
    run_id: "run-test",
    seq,
    ts,
    type,
    data,
  } as unknown as RunEvent;
}

const delta = (text: string) => event("msg.delta", { text, node: "agent" });
const completed = (text: string) =>
  event("msg.completed", { text, node: "agent", tool_calls: [], usage: null });
const call = (callId: string, name: string, args: Record<string, unknown> = {}) =>
  event("tool.call", { call_id: callId, name, args });
const result = (callId: string, name: string, ok: boolean, output: string, ms = 10) =>
  event("tool.result", { call_id: callId, name, ok, output, duration_ms: ms });

describe("消息流", () => {
  it("连续的 msg.delta 合并成一个流式气泡", () => {
    const { blocks } = buildTimeline([delta("你"), delta("好"), delta("呀")]);

    expect(blocks).toHaveLength(1);
    expect(blocks[0]).toMatchObject({ kind: "agent", text: "你好呀", streaming: true });
  });

  it("msg.completed 用完整文本覆盖，并结束流式状态", () => {
    const { blocks } = buildTimeline([delta("你"), delta("好"), completed("你好世界")]);

    expect(blocks).toHaveLength(1);
    expect(blocks[0]).toMatchObject({ kind: "agent", text: "你好世界", streaming: false });
  });

  it("新的 delta 会开一个新气泡，不会接到上一条完成的消息里", () => {
    const { blocks } = buildTimeline([delta("第一"), completed("第一"), delta("第二")]);

    expect(blocks.map((block) => block.kind)).toEqual(["agent", "agent"]);
    expect(blocks[1]).toMatchObject({ text: "第二", streaming: true });
  });

  it("没有文本的 msg.completed（纯工具调用那轮）不产生气泡", () => {
    const { blocks } = buildTimeline([completed("")]);
    expect(blocks).toHaveLength(0);
  });
});

describe("工具调用", () => {
  it("tool.result 按 call_id 配对到 tool.call 上", () => {
    const { blocks } = buildTimeline([call("c1", "read_file"), result("c1", "read_file", true, "文件内容")]);

    expect(blocks).toHaveLength(1);
    expect(blocks[0]).toMatchObject({
      kind: "tool",
      name: "read_file",
      result: { ok: true, output: "文件内容", durationMs: 10 },
    });
  });

  it("结果到达后卡片挪到末尾——否则它会停在调用时的位置，排在审批卡片前面", () => {
    const { blocks } = buildTimeline([
      call("c1", "read_file"),
      completed("读完了"),
      result("c1", "read_file", true, "内容"),
    ]);

    expect(blocks.map((block) => block.kind)).toEqual(["agent", "tool"]);
  });

  it("找不到对应调用时也建一张卡（比如从中间开始回放）", () => {
    const { blocks } = buildTimeline([result("c9", "run_command", false, "boom")]);

    expect(blocks).toHaveLength(1);
    expect(blocks[0]).toMatchObject({ kind: "tool", name: "run_command", result: { ok: false } });
  });
});

describe("审批", () => {
  it("approval.resolved 按 request_id 配回审批卡片", () => {
    const { blocks } = buildTimeline([
      event("approval.requested", {
        request_id: "ap1",
        reason: "删除文件或目录",
        calls: [{ call_id: "c1", name: "run_command", args: { command: "rm -rf x" } }],
      }),
      event("approval.resolved", {
        request_id: "ap1",
        decision: "deny",
        status: "denied",
        kind: "approval",
        reason: "用户拒绝",
        call_ids: ["c1"],
      }),
    ]);

    expect(blocks).toHaveLength(1);
    expect(blocks[0]).toMatchObject({
      kind: "approval",
      reason: "删除文件或目录",
      resolved: { decision: "deny", status: "denied" },
    });
  });

  it("只看到决议（没有原请求）时退化成一行状态，不至于崩", () => {
    const { blocks } = buildTimeline([
      event("approval.resolved", {
        decision: "approve",
        status: "approved",
        kind: "approval",
        reason: "",
        call_ids: [],
      }),
    ]);

    expect(blocks[0]).toMatchObject({ kind: "status", tone: "ok" });
  });
});

describe("预算", () => {
  it("budget.updated 汇总成状态栏要的预算对象（不进时间线）", () => {
    const timeline = buildTimeline([
      event("budget.updated", { step: 3, max_steps: 30, tokens_used: 1234, max_tokens: 200000 }),
    ]);

    expect(timeline.blocks).toHaveLength(0);
    expect(timeline.budget).toEqual({
      step: 3,
      maxSteps: 30,
      tokensUsed: 1234,
      maxTokens: 200000,
    });
  });
});

describe("fanout / team", () => {
  it("fanout：拆任务 + 每路结论 + 收齐", () => {
    const { blocks } = buildTimeline([
      event("fanout.planned", { subtasks: ["看 A", "看 B"], duration_ms: 900 }),
      event("worker.result", {
        index: 0,
        subtask: "看 A",
        text: "A 没问题",
        duration_ms: 1200,
      }),
      event("fanout.joined", { count: 2, duration_ms: 50 }),
    ]);

    expect(blocks.map((block) => block.kind)).toEqual(["fanout", "worker", "status"]);
    expect(blocks[0]).toMatchObject({ subtasks: ["看 A", "看 B"] });
    expect(blocks[1]).toMatchObject({ index: 0, text: "A 没问题", stopped: false });
  });

  it("team：派活 / worker / 评审 / 收尾 各自成块，worker 的 meta 带 steps 和 tools", () => {
    const { blocks } = buildTimeline([
      event("team.planned", {
        round: 1,
        assignments: [{ role: "调研员", brief: "读 README" }],
        duration_ms: 800,
      }),
      event("team.worker", {
        round: 1,
        index: 0,
        role: "调研员",
        brief: "读 README",
        text: "结论 A",
        steps: 5,
        tools: 9,
        stopped: true,
        duration_ms: 3000,
      }),
      event("team.review", { round: 1, verdict: "revise", feedback: "缺 B", duration_ms: 700 }),
      event("team.accepted", { round: 2, forced: true }),
    ]);

    expect(blocks.map((block) => block.kind)).toEqual([
      "teamPlan",
      "worker",
      "teamReview",
      "teamAccepted",
    ]);
    expect(blocks[1]).toMatchObject({
      stopped: true,
      meta: expect.stringContaining("steps=5"),
    });
    expect(blocks[2]).toMatchObject({ verdict: "revise", feedback: "缺 B" });
    expect(blocks[3]).toMatchObject({ forced: true });
  });
});

describe("每轮耗时与 token", () => {
  const started = () =>
    event(
      "run.started",
      {
        mode: "run",
        task: "t",
        model: null,
        workspace: null,
        max_steps: 30,
        max_tokens: 0,
        n: null,
      },
      "2026-01-01T00:00:00+00:00",
    );

  it("run.finished 带上这一轮的时长和 token 增量", () => {
    const { blocks } = buildTimeline([
      started(),
      event(
        "budget.updated",
        { step: 1, max_steps: 30, tokens_used: 500, max_tokens: 0 },
        "2026-01-01T00:00:01+00:00",
      ),
      event("run.finished", { usage: null }, "2026-01-01T00:00:12.4+00:00"),
    ]);

    const status = blocks.find((block) => block.kind === "status");
    expect(status).toMatchObject({ meta: expect.stringContaining("12.4s") });
    expect(status?.kind === "status" ? status.meta : "").toContain("500 tok");
  });

  it("接着聊的那一轮只算自己的 token（累计值要减掉起点）", () => {
    const { blocks } = buildTimeline([
      started(),
      event(
        "budget.updated",
        { step: 1, max_steps: 30, tokens_used: 1000, max_tokens: 0 },
        "2026-01-01T00:00:01+00:00",
      ),
      event("run.finished", { usage: null }, "2026-01-01T00:00:10+00:00"),
      event("run.continued", { text: "接着说", history: 4 }, "2026-01-01T00:01:00+00:00"),
      event(
        "budget.updated",
        { step: 2, max_steps: 30, tokens_used: 1500, max_tokens: 0 },
        "2026-01-01T00:01:02+00:00",
      ),
      event("run.finished", { usage: null }, "2026-01-01T00:01:05+00:00"),
    ]);

    const statuses = blocks.filter((block) => block.kind === "status");
    expect(statuses).toHaveLength(2);
    const second = statuses[1];
    expect(second?.kind === "status" ? second.meta : "").toContain("5.0s");
    expect(second?.kind === "status" ? second.meta : "").toContain("500 tok");
  });

  it("没有 run.started（从中间回放）时不硬算时长", () => {
    const { blocks } = buildTimeline([
      event("msg.delta", { text: "半截", node: "agent" }, "2026-01-01T00:00:05+00:00"),
      event("run.finished", { usage: null }, "2026-01-01T00:00:06+00:00"),
    ]);

    const status = blocks.find((block) => block.kind === "status");
    expect(status?.kind === "status" ? status.meta : "x").toBeUndefined();
  });
});

describe("审批配对", () => {
  const requested = (requestId: string, callId: string) =>
    event("approval.requested", {
      request_id: requestId,
      reason: "删除文件或目录：rm -f x",
      calls: [{ call_id: callId, name: "run_command", args: { command: "rm -f x" } }],
    });

  it("resolved 没有 request_id 时，用 call_ids 配回原来那张卡", () => {
    const { blocks } = buildTimeline([
      requested("req-1", "call-1"),
      event("run.paused", { usage: null }),
      event("approval.resolved", {
        decision: { type: "approve" },
        status: "approved",
        call_ids: ["call-1"],
      }),
    ]);

    const approval = blocks.find((block) => block.kind === "approval");
    expect(approval?.kind === "approval" ? approval.resolved : null).toEqual({
      decision: "approved",
      status: "approved",
    });
    // 配上了就不该再额外插一条"审批已批准"（注意 run.paused 那行里也有"审批"二字）
    expect(
      blocks.some((block) => block.kind === "status" && block.text.startsWith("审批")),
    ).toBe(false);
  });

  it("完全配不上时也不把对象渲染成 [object Object]", () => {
    const { blocks } = buildTimeline([
      event("approval.resolved", {
        decision: { type: "deny" },
        status: "denied",
        call_ids: ["ghost"],
      }),
    ]);

    const status = blocks.find((block) => block.kind === "status");
    expect(status?.kind === "status" ? status.text : "").toBe("审批已拒绝");
  });
});

describe("worker 的工具调用", () => {
  const workerEvent = (index: number, role: string) =>
    event("team.worker", {
      round: 1,
      index,
      role,
      brief: "b",
      text: "结论",
      stopped: false,
      steps: 2,
      tools: 1,
      duration_ms: 12,
    });

  it("按 worker 编号归到对应的卡片上", () => {
    const { blocks } = buildTimeline([
      event("worker.tool.call", { worker: 0, call_id: "c1", name: "read_file", args: {} }),
      event("worker.tool.result", {
        worker: 0,
        call_id: "c1",
        name: "read_file",
        ok: true,
        output: "…",
        duration_ms: 3,
      }),
      event("worker.tool.call", { worker: 1, call_id: "c2", name: "list_files", args: {} }),
      event("worker.tool.result", {
        worker: 1,
        call_id: "c2",
        name: "list_files",
        ok: false,
        output: "ERROR: 不行",
        duration_ms: 1,
      }),
      workerEvent(0, "文档"),
      workerEvent(1, "结构"),
    ]);

    const workers = blocks.filter((block) => block.kind === "worker");
    expect(workers).toHaveLength(2);
    expect(workers[0]?.kind === "worker" ? workers[0].toolCalls : null).toEqual([
      { name: "read_file", ok: true },
    ]);
    expect(workers[1]?.kind === "worker" ? workers[1].toolCalls : null).toEqual([
      { name: "list_files", ok: false },
    ]);
  });

  it("子图事件不会污染主时间线（不生成 tool 卡）", () => {
    const { blocks } = buildTimeline([
      event("worker.tool.call", { worker: 0, call_id: "c1", name: "read_file", args: {} }),
    ]);
    expect(blocks.some((block) => block.kind === "tool")).toBe(false);
  });
});

describe("终态与未知事件", () => {
  it("run.failed 生成失败块", () => {
    const { blocks } = buildTimeline([event("run.failed", { error: "PermissionError: data" })]);

    expect(blocks[0]).toMatchObject({ kind: "failure", text: "PermissionError: data" });
  });

  it("run.finished 生成一行结束状态", () => {
    const { blocks } = buildTimeline([event("run.finished", { usage: null })]);

    expect(blocks[0]).toMatchObject({ kind: "status", tone: "ok" });
  });

  it("不认识的事件被忽略，不影响其他块", () => {
    const { blocks } = buildTimeline([
      event("some.future.event", { anything: 1 }),
      delta("还在"),
    ]);

    expect(blocks).toHaveLength(1);
    expect(blocks[0]).toMatchObject({ kind: "agent", text: "还在" });
  });

  it("run.continued 生成用户气泡（多轮对话）", () => {
    const { blocks } = buildTimeline([
      completed("第一轮回答"),
      event("run.finished", { usage: null }),
      event("run.continued", { text: "接着说", history: 4 }),
      delta("第二轮"),
    ]);

    expect(blocks.map((block) => block.kind)).toEqual(["agent", "status", "user", "agent"]);
    expect(blocks[2]).toMatchObject({ kind: "user", text: "接着说" });
  });

  it("空事件流返回空时间线", () => {
    expect(buildTimeline([])).toEqual({ blocks: [], budget: null, activeMs: 0 });
  });

  it("activeMs 只累计各轮运行时间，不含轮之间的空闲", () => {
    const timeline = buildTimeline([
      event("run.started", { mode: "run", task: "t", model: null, workspace: null, max_steps: 30, max_tokens: 0, n: null }, "2026-01-01T00:00:00+00:00"),
      event("run.finished", { usage: null }, "2026-01-01T00:00:10+00:00"),
      // 中间隔了 10 分钟才开始下一轮
      event("run.continued", { text: "接着", history: 2 }, "2026-01-01T00:10:00+00:00"),
      event("run.finished", { usage: null }, "2026-01-01T00:10:05+00:00"),
    ]);

    expect(timeline.activeMs).toBe(15_000);
  });
});
