import { describe, expect, it } from "vitest";
import { evidenceIndex, executionForClaim, resolveClaim } from "./evidence";
import type { ReadProof, RunEvent, TestProof } from "./types";

const source = "server/studio/dispatch.py";
const file = "tests/test_studio_dispatch.py";
const deny = file + "::test_dispatch_from_checkpoint[deny]";
const approve = file + "::test_dispatch_from_checkpoint[approve]";
const common = { run_id: "demo", ts: "" };
const start: RunEvent = {
  ...common,
  seq: 1,
  type: "run.started",
  data: {
    mode: "run",
    task: "read",
    selected_files: [source, file],
    workspace: null,
    model: null,
    n: null,
    max_steps: 10,
    max_tokens: null,
  },
};
const snapshot: ReadProof = {
  id: "123456abcdef",
  kind: "source",
  path: source,
  start: 59,
  end: 61,
  excerpt: 'deny\nreturn END\nreturn "worker"',
  version: "abc",
};

it("按事件、行号和会话核对知识库原文", () => {
  const hit = { ...snapshot, kind: "document" as const, path: "规则.md" };
  const event: RunEvent = {...common, seq: 3, type:"chat.materials", data:{files:[], notes:[], sources:[hit]}};
  const idx = evidenceIndex([start, event]);
  expect(idx.files).not.toContain("规则.md");
  expect(resolveClaim("结论【读取:123456abcdef:60-60】", 4, idx).reads[0]).toMatchObject({kind:"document",excerpt:"return END",seq:3});
  expect(resolveClaim("结论【读取:123456abcdef:60-60】", 2, idx).unmatched).toHaveLength(1);
  expect(resolveClaim("结论【读取:123456abcdef:60-63】", 4, idx).unmatched).toHaveLength(1);
  expect(evidenceIndex([start, {...event, run_id:"other"}]).reads).toHaveLength(0);
});
function result(
  seq: number,
  name: string,
  evidence: ReadProof | TestProof,
  ok = true,
): RunEvent {
  return {
    ...common,
    type: "tool.result",
    seq,
    data: {
      name,
      evidence,
      ok,
      output: "output",
      call_id: String(seq),
      duration_ms: 5,
    },
  };
}
function execution(seq: number, node_id: string, status: TestProof["status"]) {
  return result(
    seq,
    "run_test",
    {
      kind: "test_run",
      node_id,
      command: ["pytest", node_id],
      exit_code: status === "passed" ? 0 : 1,
      status,
    },
    status === "passed",
  );
}

describe("结论引用", () => {
  it("选择、预览、读取失败、其他文件和其他 run 都不能产生本次读取凭据", () => {
    const otherRun = { ...result(3, "read_file", snapshot), run_id: "other" };
    const index = evidenceIndex([
      start,
      result(2, "read_file", snapshot, false),
      otherRun,
      result(4, "preview", snapshot),
      result(5, "read_file", { ...snapshot, path: "other.py" }),
    ]);
    expect(index.files).toEqual([source, file]);
    expect(index.reads).toEqual([]);
    expect(evidenceIndex([result(2, "read_file", snapshot)]).files).toEqual([]);
  });

  it("每条结论只关联自己引用且此前已读的原文", () => {
    const index = evidenceIndex([
      start,
      result(3, "read_file", snapshot),
      result(4, "read_file", {
        ...snapshot,
        id: "223456abcdef",
        kind: "test_file",
        path: file,
      }),
    ]);
    const cited = "拒绝后结束。【读取:123456abcdef:60-60】";
    expect(resolveClaim(cited, 8, index)).toMatchObject({
      text: "拒绝后结束。",
      unmatched: [],
      reads: [{ path: source, start: 60, end: 60, excerpt: "return END" }],
    });
    for (const [line, seq] of [
      [cited, 2],
      [cited.replace("60-60", "58-62"), 8],
      [cited.replace("123456", "999999"), 8],
    ] as const) {
      expect(resolveClaim(line, seq, index)).toMatchObject({
        unmatched: ["读取 " + line.split("【读取:")[1]!.slice(0, -1)],
        reads: [],
      });
    }
  });

  it("批准用例通过、模型自报通过都不能证明拒绝用例通过", () => {
    const index = evidenceIndex([start, execution(5, approve, "passed")]);
    expect(resolveClaim("测试已通过", 6, index).targets).toEqual([]);
    expect(
      resolveClaim("已结束【用例:" + deny + "】", 4, index).targets,
    ).toEqual([deny]);
    expect(executionForClaim(index, deny, 6)).toBeUndefined();
    expect(executionForClaim(index, approve, 6)?.status).toBe("passed");
  });

  it.each(["failed", "skipped", "not_collected", "error", "passed"] as const)(
    "可回放同一目标最后一次真实结果 %s",
    (status) => {
      const index = evidenceIndex([
        start,
        execution(6, deny, "passed"),
        execution(9, deny, status),
      ]);
      expect(executionForClaim(index, deny, 7)?.seq).toBe(6);
      expect(executionForClaim(index, deny, 2)?.seq).toBe(6);
      expect(executionForClaim(index, deny, 10)).toMatchObject({
        status,
        seq: 9,
        output: "output",
      });
    },
  );
});
