import type { ReadProof, RunEvent, TestProof } from "./types";

export interface Reading extends Omit<ReadProof, "kind"> {
  kind: ReadProof["kind"] | "document";
  seq: number;
  worker?: number;
  round?: number;
}
export interface Execution extends TestProof {
  seq: number;
  output: string;
}
export interface Claim {
  at: number;
  text: string;
  reads: Reading[];
  targets: string[];
  unmatched: string[];
}

export function evidenceIndex(events: RunEvent[]) {
  const start = events.find((e) => e.type === "run.started");
  const files = start?.data.selected_files ?? [];
  const reads: Reading[] = [];
  const tests: Execution[] = [];
  for (const e of events) {
    if (e.type === "chat.materials" && e.run_id === start?.run_id) {
      reads.push(...e.data.sources.map(source => ({ ...source, seq: e.seq })));
      continue;
    }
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
  const claim: Claim = { at, text: "", reads: [], targets: [], unmatched: [] };
  claim.text = line
    .replace(/【(读取|用例):([^】]*)】/g, (_, kind: string, value: string) => {
      if (kind === "用例") {
        if (
          value.includes("::") &&
          index.files.includes(value.split("::")[0]!)
        ) {
          if (!claim.targets.includes(value)) claim.targets.push(value);
        } else claim.unmatched.push(`用例 ${value}`);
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
        } else claim.unmatched.push(`读取 ${value}`);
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
export function executionForClaim(index: EvidenceIndex, target: string, at: number) {
  const matching = index.tests.filter(t => t.node_id === target);
  // Prefer what was known at the time. Otherwise show the first later verification.
  return matching.filter(t => t.seq <= at).at(-1) ?? matching[0];
}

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
