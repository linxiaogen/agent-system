import type { ReadProof, RunEvent, TestProof } from "./types";

export interface Reading extends ReadProof {
  seq: number;
  worker?: number;
  round?: number;
}
export interface Execution extends TestProof {
  seq: number;
  output: string;
}
export interface Claim {
  text: string;
  reads: Reading[];
  targets: string[];
  invalid: boolean;
}

export function evidenceIndex(events: RunEvent[]) {
  const start = events.find((e) => e.type === "run.started");
  const files = start?.data.selected_files ?? [];
  const reads: Reading[] = [];
  const tests: Execution[] = [];
  for (const e of events) {
    if (
      e.run_id !== start?.run_id ||
      (e.type !== "tool.result" && e.type !== "worker.tool.result") ||
      !e.data.evidence
    )
      continue;
    const proof = e.data.evidence;
    if (proof.kind === "test_run") {
      if (
        e.data.name === "run_test" &&
        files.includes(proof.node_id.split("::")[0]!)
      ) {
        tests.push({ ...proof, seq: e.seq, output: e.data.output });
      }
    } else if (
      e.data.name === "read_file" &&
      e.data.ok &&
      files.includes(proof.path)
    ) {
      reads.push({ ...proof, seq: e.seq, ...(e.type === "worker.tool.result" ? {worker:e.data.worker, round:e.data.round} : {}) });
    }
  }
  return { files, reads, tests };
}
export type EvidenceIndex = ReturnType<typeof evidenceIndex>;

export function resolveClaim(
  line: string,
  at: number,
  index: EvidenceIndex,
): Claim {
  const claim: Claim = { text: "", reads: [], targets: [], invalid: false };
  claim.text = line
    .replace(/【(读取|用例):([^】]+)】/g, (_, kind: string, value: string) => {
      if (kind === "用例") {
        if (
          value.includes("::") &&
          index.files.includes(value.split("::")[0]!)
        ) {
          if (!claim.targets.includes(value)) claim.targets.push(value);
        } else claim.invalid = true;
      } else {
        const match = /^([\da-f]{12}):L?(\d+)-L?(\d+)$/.exec(value);
        const proof =
          match && index.reads.find((r) => r.id === match[1] && r.seq < at);
        const first = Number(match?.[2]),
          last = Number(match?.[3]);
        if (
          proof &&
          first >= proof.start &&
          last <= proof.end &&
          last >= first
        ) {
          const excerpt = proof.excerpt
            .split(/\r?\n/)
            .slice(first - proof.start, last - proof.start + 1)
            .join("\n");
          claim.reads.push({ ...proof, start: first, end: last, excerpt });
        } else claim.invalid = true;
      }
      return "";
    })
    .trim();
  return claim;
}

export const resultLabels: Record<TestProof["status"], string> = {
  passed: "通过",
  failed: "失败",
  skipped: "跳过",
  not_collected: "未收集到",
  error: "执行错误",
};
export function lastExecution(index: EvidenceIndex, target: string) {
  return index.tests.filter((t) => t.node_id === target).at(-1);
}
