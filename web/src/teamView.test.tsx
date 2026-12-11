import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import legacyRecording from "../../evals/fixtures/team.jsonl?raw";
import { TeamInvestigation } from "./components/TeamInvestigation";
import { evidenceIndex } from "./evidence";
import { buildTeamView, readReceipt } from "./teamView";
import type { RunEvent } from "./types";

// JSONL predates some typed fields. Exercise the same wire boundary as SSE.
function event(seq: number, type: RunEvent["type"], data: Record<string, unknown>): RunEvent {
  return { run_id: "test", seq, ts: "", type, data } as RunEvent;
}
const render = (events: RunEvent[]) => renderToStaticMarkup(
  <TeamInvestigation events={events} index={evidenceIndex(events)} onEvidence={() => {}}/>
);
const proof = { kind: "source", path: "app.py", id: "abcdef012345", start: 5, end: 6,
  excerpt: "first\nsecond", version: "0123" };
const result = { worker: 0, name: "read_file", ok: true, call_id: "a", output: "raw output" };

describe("Team 协作", () => {
  it("replays real legacy calls by dispatch boundary, including parallel reads without paths", () => {
    const events = legacyRecording.trim().split("\n").map((line) => JSON.parse(line) as RunEvent);
    const { rounds, ended } = buildTeamView(events);
    expect(ended).toBe(true);
    expect(rounds).toHaveLength(1);
    expect(rounds[0]?.workers.map((w) => w.tools.length)).toEqual([7, 7]);
    for (const worker of rounds[0]!.workers) {
      for (const tool of worker.tools) {
        expect(tool.call?.data.call_id).toEqual(tool.result?.data.call_id);
        expect(tool.result?.data.worker).toBe(worker.index);
      }
    }
    expect(render(events)).toContain("team-event-22");
  });

  it("isolates reused call IDs by worker and round, including a late result with explicit provenance", () => {
    const events = [
      event(1, "team.planned", { round: 1, assignments: [{ role: "API" }, { role: "文档" }] }),
      event(2, "worker.tool.call", { worker: 0, call_id: "a", args: { path: "old" } }),
      event(3, "worker.tool.call", { worker: 1, call_id: "a", args: { path: "parallel" } }),
      event(4, "worker.tool.result", { ...result, worker: 1, ok: false }),
      event(5, "team.review", { round: 1, verdict: "revise", feedback: "缺少边界用例" }),
      event(6, "team.revise", { round: 1, assignments: [{ role: "测试", brief: "复查空值" }] }),
      event(7, "worker.tool.call", { round: 2, worker: 0, call_id: "a", args: { path: "new" } }),
      event(8, "worker.tool.result", { ...result, round: 1 }),
      event(9, "worker.tool.result", { ...result, round: 2 }),
      event(10, "team.review", { round: 2, verdict: "revise", feedback: "依然缺少测试" }),
      event(11, "team.accepted", { round: 2, forced: true }),
    ];
    const rounds = buildTeamView([...events].reverse()).rounds;
    expect(rounds.map((r) => r.workers.map((w) => w.tools.map((t) => t.result?.seq)))).toEqual([
      [[8], [4]], [[9]],
    ]);
    expect(rounds[1]?.workers[0]).toMatchObject({ role: "测试", brief: "复查空值" });
    const html = render(events);
    for (const label of ["要求补充调研", "已派发下一轮", "强制收尾", "缺少边界用例", "依然缺少测试", "失败", "已完成"]) {
      expect(html).toContain(label);
    }
  });

  it("keeps pending and unidentified operations distinct from recorded outcomes", () => {
    const events = [
      event(1, "team.planned", { assignments: [{ role: "审查" }] }),
      event(2, "worker.tool.call", { worker: 0, name: "read_file", args: { path: "pending.py" } }),
      event(3, "worker.tool.result", { worker: 0, name: "read_file", output: "raw" }),
      event(4, "worker.tool.result", { name: "list_files", ok: false, output: "ERROR" }),
    ];
    const workers = buildTeamView(events).rounds[0]!.workers;
    expect(workers[0]!.tools.map((t) => [t.call?.seq, t.result?.seq])).toEqual([[2, undefined], [undefined, 3]]);
    expect(workers[1]!.index).toBeNull();
    const html = render(events);
    for (const label of ["待提交结论", "待评审", "等待结果", "状态未记录", "pending.py", "raw", "ERROR"]) {
      expect(html).toContain(label);
    }
    expect(html).not.toContain("已完成");
    expect(render([...events, event(5, "run.failed", { reason: "中断" })])).toContain("缺少结果");
    const revised = buildTeamView([...events, event(5, "team.revise", { assignments: [{ role: "复核" }] })]);
    expect(revised.rounds.map((r) => r.workers[0]?.role)).toEqual(["审查", "复核"]);
  });

  it("links cited lines only to an earlier successful read from the same worker and round", () => {
    const citation = `【读取:${proof.id}:6-6】`;
    const events = [
      event(1, "worker.tool.result", { ...result, round: 1, evidence: proof }),
      event(2, "team.worker", { round: 1, index: 0, text: "已核对" + citation }),
      event(3, "team.worker", { round: 1, index: 1, text: "他人的凭据" + citation }),
      event(4, "team.worker", { round: 2, index: 0, text: "上轮的凭据" + citation }),
      event(5, "worker.tool.result", { ...result, round: 2, evidence: { ...proof, id: "888888888888" } }),
      event(6, "run.summary", { text: "汇总" + citation }),
    ];
    const html = render(events);
    expect(html).toContain("已核对");
    expect(html.match(/aria-label="已读源码 · app.py · L6"/g)).toHaveLength(2);
    expect(html.match(/未匹配的引用/g)).toHaveLength(2);
    expect(html.match(/读取 abcdef012345:6-6/g)).toHaveLength(2);
    expect(html).not.toContain(citation);
    expect(html).toContain('id="team-event-1"');
    expect(html).toContain('id="team-line-1-6"');
    expect(html).toContain("second");
    expect(render([event(1, "team.worker", { round: 1, index: 0, text: citation }),
      event(2, "worker.tool.result", { ...result, round: 1, evidence: proof })]))
      .not.toContain('aria-label="已读源码');
  });

  it("keeps a selected test target distinct from a test read and a later execution", () => {
    const path = "tests/test_dispatch.py";
    const target = path + "::test_reject";
    const events = [
      event(1, "run.started", {selected_files: [path]}),
      event(2, "worker.tool.result", {...result, round: 1, evidence: {...proof, kind: "test_file", path}}),
      event(3, "team.worker", {index: 0, round: 1,
        text: `拒绝后保持原样。【读取:${proof.id}:5-6】【用例:${target}】`}),
    ];
    expect(render(events)).toContain("已读测试");
    expect(render(events)).toContain("本次尚未运行");
    expect(render(events)).not.toContain("未匹配的引用");
    const ran = render([...events, event(4, "tool.result", {name: "run_test", output: "1 failed",
      evidence: {kind: "test_run", node_id: target, status: "failed", command: ["pytest", target], exit_code: 1}})]);
    expect(ran).toContain("后续实际运行 · 失败");
    expect(ran).not.toContain("本次尚未运行");
  });

  it("falls back to original path and output for failures and incomplete receipts", () => {
    const events = [
      event(1, "worker.tool.result", { ...result, path: "failed.py", ok: false, evidence: proof }),
      event(2, "worker.tool.result", { ...result, path: "partial.py", evidence: { ...proof, end: 99 } }),
    ];
    for (const tool of buildTeamView(events).rounds[0]!.workers[0]!.tools) {
      expect(readReceipt(tool)).toBeUndefined();
    }
    const html = render(events);
    for (const text of ["failed.py", "partial.py", "raw output"]) expect(html).toContain(text);
    expect(html).not.toContain("team-line-");
  });
});
