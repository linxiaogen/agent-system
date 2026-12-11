import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import recordingText from "../public/demo.json?raw";
import { RunComparison } from "./components/RunComparison";
import { loadDemo, resetDemoForTests } from "./demo";
import type { DemoData } from "./demo";
import {
  comparisonCandidates, loadComparisonEvents, privateNotice, readComparisonSnapshot, summarizeComparison, taskMatch,
} from "./runComparison";
import type { RunEvent, RunSummaryRow } from "./types";

const row: RunSummaryRow = {
  run_id: "A", task: "核对派单逻辑", mode: "run", workspace: "/repo", events: 10,
  status: "finished", updated_at: null, model: null,
};
const usage = (total_tokens: number) => ({ total_tokens });
function event(seq: number, type: string, data: object = {}, seconds = seq): RunEvent {
  return { seq, type, data, ts: new Date(seconds * 1000).toISOString(), run_id: "A" } as RunEvent;
}
const start = event(1, "run.started", { selected_files: ["src.py", "test_src.py", "unused.py"] });
const final = (seq: number, text: string, tokens: number | null = 5) =>
  event(seq, "msg.completed", { text, tool_calls: [], usage: tokens === null ? null : usage(tokens) });
const finished = (seq: number, tokens?: number) => event(seq, "run.finished", { usage: tokens == null ? null : usage(tokens) });
const inspect = (events: RunEvent[], mode = "run") => summarizeComparison({ ...row, mode }, events, true)!;
const replay = (id = "A", demo = false) => loadComparisonEvents(id, demo, new AbortController().signal);
const recording = JSON.parse(recordingText) as DemoData;

afterEach(() => {
  vi.unstubAllGlobals();
  resetDemoForTests();
});

describe("选择对照记录", () => {
  it("同题优先，其次单 Agent 对团队，排除自身与未落盘的记录", () => {
    const runs = [
      row, { ...row, run_id: "different", mode: "team", task: "另一道题" },
      { ...row, run_id: "same" }, { ...row, run_id: "cross", mode: "team" },
      { ...row, run_id: "pending", events: 0 },
    ];
    expect(comparisonCandidates(row, runs, true).map(r => r.run_id)).toEqual(["cross", "same", "different"]);
    expect(runs[0]).toBe(row);
    expect(taskMatch(row, runs[1]!)).toBe("不同任务");
    expect(taskMatch({ ...row, task: null }, row)).toBe("任务未记录");
    expect(comparisonCandidates(row, [{ ...runs[3]!, has_workspace_files: true }, runs[1]!], false)[0]).toBe(runs[1]);
  });
});

describe("运行结论、轮次与计量", () => {
  it("单 Agent 只显示最新已结束轮次的终答，保留追加指令，排除等待时间并累加各段回执", () => {
    const events = [start, final(2, "第一轮结论"), finished(3, 5),
      event(4, "run.continued", { text: "请执行 pytest" }, 600),
      event(5, "run.paused", { usage: usage(7) }, 601),
      event(6, "run.resumed", {}, 1000),
      event(7, "msg.completed", { text: "准备调用工具", tool_calls: [{}], usage: usage(3) }, 1001),
      event(8, "msg.completed", { text: "目标用例失败", tool_calls: [], usage: usage(6) }, 1002),
      event(9, "run.finished", { usage: usage(9) }, 1003)];
    expect(inspect(events)).toMatchObject({
      duration: 6000, tokens: 21, followUps: [{ seq: 4, text: "请执行 pytest" }],
      conclusion: { seq: 8, data: { text: "目标用例失败" } },
    });
    for (const end of [5, 6, 7, 8]) expect(inspect(events.slice(0, end)).conclusion).toBeNull();
    expect(inspect([start, event(2, "msg.completed", { text: "即将执行", tool_calls: [{}] }), finished(3)]).conclusion).toBeNull();
  });

  it("团队与并行分派以 run.summary 为终答，不提升 worker 稿或评审意见", () => {
    const draft = [start, final(2, "临时回答"), event(3, "team.worker", { text: "草稿" }),
      event(4, "team.review", { feedback: "重查" })];
    for (const mode of ["team", "fanout"]) {
      expect(inspect([...draft, finished(5, 50)], mode).conclusion).toBeNull();
      expect(inspect([...draft, event(5, "run.summary", { text: "汇总结论" }), finished(6, 50)], mode).conclusion?.seq).toBe(5);
    }
    expect(inspect([...draft, finished(5, 50)], "team").tokens).toBeNull();
    expect(inspect([...draft, event(5, "run.finished", { usage_complete: true, usage: usage(70) })], "team").tokens).toBe(70);
  });

  it("失败保留原因与实际耗时，旧记录、脚本零值、未上报或缺了一段用量都显示未知", () => {
    const failed = inspect([start, final(2, "未交付的文本"), event(3, "run.failed", { reason: "超时" })]);
    expect(failed).toMatchObject({ status: "failed", failure: "超时", duration: 2000, tokens: null, conclusion: null });
    expect(inspect([finished(1)])).toMatchObject({ tokens: null, conclusion: null, duration: null });
    expect(inspect([start, event(2, "budget.updated", { tokens_used: 99999 }), finished(3, 0)]).tokens).toBeNull();
    expect(inspect([start, final(2, "脚本回答", 0), finished(3, 0)]).tokens).toBeNull();
    expect(inspect([start, final(2, "部分用量", null), finished(3, 6)]).tokens).toBeNull();
    expect(inspect([start, final(2, "终答", 11), finished(3)]).tokens).toBe(11);
    expect(inspect([start, finished(2), event(3, "run.continued"), final(4, "终答"), finished(5, 5)]).tokens).toBeNull();
  });
});

describe("证据覆盖", () => {
  it("按实际读成功的路径去重，保留每次原文，旧 worker 调用按编号与轮次匹配", () => {
    const call = (seq: number, worker: number, path: string) => event(seq, "worker.tool.call", {
      worker, round: 1, name: "read_file", call_id: "same", args: { path },
    });
    const result = (seq: number, worker: number, ok = true, round = 1) => event(seq, "worker.tool.result", {
      worker, round, name: "read_file", call_id: "same", ok, output: "原文 " + seq,
    });
    const data = inspect([start, call(2, 0, "./src.py"), call(3, 1, "test_src.py"), result(4, 1),
      result(5, 0), call(6, 0, "src.py"), result(7, 0), call(8, 0, "unused.py"), result(9, 0, false),
      result(10, 0, true, 2), { ...result(11, 1), run_id: "other" }]);
    expect(data.files).toEqual(["src.py", "test_src.py", "unused.py"]);
    expect([...data.reads.keys()]).toEqual(["test_src.py", "src.py"]);
    expect(data.reads.get("test_src.py")?.[0]?.kind).toBeUndefined();
    expect(data.reads.get("src.py")?.map(r => [r.seq, r.output])).toEqual([[5, "原文 5"], [7, "原文 7"]]);
  });

  it("保留同一用例每次真实回执，阅读测试或回答自称通过都不产生回执", () => {
    const node_id = "test_src.py::test_deny";
    const receipt = (seq: number, status: string) => event(seq, "tool.result", {
      name: "run_test", ok: status === "passed", output: status, evidence: {
        kind: "test_run", node_id, command: ["pytest", node_id], status, exit_code: status === "passed" ? 0 : 1,
      },
    });
    const data = inspect([start, event(2, "tool.result", {
      ok: true, name: "read_file", output: "assert denied", evidence: {
        kind: "test_file", path: "test_src.py", start: 3, end: 3, version: "hash", excerpt: "assert denied",
      },
    }), receipt(3, "failed"), receipt(4, "passed"), final(5, "其他用例也通过")]);
    expect(data.reads.get("test_src.py")?.[0]).toMatchObject({ kind: "test_file", range: "L3–3", version: "hash" });
    expect(data.tests.map(t => [t.seq, t.status, t.output])).toEqual([[3, "failed", "failed"], [4, "passed", "passed"]]);
  });

  it("结论内的引用可直接展开到指定原文，只展示回答时已执行的测试", () => {
    const target = "test_src.py::test_deny";
    const text = "拒绝时结束。【读取:123456abcdef:8-8】【用例:" + target + "】";
    const events = [start, event(2, "worker.tool.result", {
      worker: 1, round: 2, name: "read_file", ok: true, output: "full output",
      evidence: { kind: "source", id: "123456abcdef", path: "src.py", start: 7, end: 9,
        excerpt: "before\nreturn END\nafter", version: "abc" },
    }), final(3, text), finished(4, 5), event(5, "run.continued", { text: "请实际运行测试" }),
    event(6, "tool.result", { name: "run_test", ok: false, output: "assertion failed",
      evidence: { kind: "test_run", node_id: target, command: ["pytest", target], exit_code: 1, status: "failed" },
    }), final(7, "测试失败。【用例:" + target + "】【读取:ffffffffffff:1-1】"), finished(8, 5)];
    const html = renderToStaticMarkup(<RunComparison current={row} runs={[row, { ...row, run_id: "B" }]}
      events={events} authenticated demo={false} />);
    expect(html).toContain("拒绝时结束。");
    expect(html).toContain("查看本条依据");
    expect(html).toContain("8  return END");
    expect(html).not.toContain("7  before");
    expect(html).toContain("作答时尚无该用例的执行回执");
    expect(html).toContain("有引用未能匹配");
    expect(html).toContain("测试事件 #6");
    expect(html).not.toMatch(/【读取:|【用例:/);
  });
});

describe("有限回放与权限", () => {
  it("按同源会话读取有限 SSE，支持 CRLF、忽略调试事件、其他 run 和重复重放", async () => {
    const events = [finished(7, 5), event(2, "llm.request"), event(3, "memory.loaded"),
      { ...event(4, "tool.result"), run_id: "B" }, start, start];
    const sse = events.map(e => "id: " + e.seq + "\r\ndata: " + JSON.stringify(e) + "\r\n\r\n").join("");
    const fetchMock = vi.fn(async () => new Response(sse, { headers: { "Content-Type": "text/event-stream" } }));
    vi.stubGlobal("fetch", fetchMock);
    expect((await replay()).map(e => e.seq)).toEqual([1, 7]);
    expect(fetchMock).toHaveBeenCalledWith("/api/runs/A/events?follow=false", expect.objectContaining({ credentials: "same-origin" }));
  });

  it.each([401, 403, 404, 500])("显示回放错误 HTTP %d", async status => {
    vi.stubGlobal("fetch", async () => new Response(null, { status }));
    await expect(replay()).rejects.toThrow(status <= 403 ? privateNotice : status === 404 ? "找不到" : "HTTP 500");
  });

  it("释放后迟到的响应无法覆盖新选择，即使传输忽略了取消", async () => {
    let finish!: (response: Response) => void;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(resolve => { finish = resolve; })));
    const receive = vi.fn();
    const release = readComparisonSnapshot("A", false, receive);
    release();
    finish(new Response("", { headers: { "Content-Type": "text/event-stream" } }));
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(receive).not.toHaveBeenCalled();
  });

  it("读取仓库内真实静态录像，无需请求后端", async () => {
    const fetchMock = vi.fn(async () => Response.json(recording));
    vi.stubGlobal("fetch", fetchMock);
    await loadDemo();
    fetchMock.mockClear();
    const r = recording.runs.find(r => r.mode === "run" && r.status === "finished" &&
      recording.events[r.run_id]?.some(e => e.type === "tool.result" && e.data.name === "read_file" && e.data.ok))!;
    const events = await replay(r.run_id, true);
    const data = summarizeComparison(r, events, true)!;
    expect(data.reads.size).toBeGreaterThan(0);
    expect(data.conclusion?.data.text).toBeTruthy();
    await expect(replay("absent", true)).rejects.toThrow("缺少");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("隐藏私有内容、切换时旧运行的事件，以及没有对照记录时的选择框", () => {
    const right = { ...row, run_id: "B", has_workspace_files: true, task: "私有任务" };
    const props = { current: row, runs: [row, right], events: [start, final(2, "私有答案"), finished(3, 5)], authenticated: false, demo: false };
    const html = renderToStaticMarkup(<RunComparison {...props} />);
    expect(html).toContain(privateNotice);
    expect(html).not.toMatch(/私有答案|私有任务|src\.py/);
    const switched = summarizeComparison(right, props.events, true)!;
    expect(switched.hasEvents).toBe(false);
    expect(switched.conclusion).toBeNull();
    expect(renderToStaticMarkup(<RunComparison {...props} runs={[row]} />)).toContain("还没有其他运行记录");
  });
});
